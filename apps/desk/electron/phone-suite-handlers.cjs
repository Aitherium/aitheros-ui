"use strict";

/**
 * phone-suite-handlers.cjs -- Core 6 desktop suite handlers for DeskLink (:47938).
 *
 * Bridges awmobile (Android phone / XR / Wear) to the 6 local desktop services
 * over the existing Ed25519-authenticated DeskLink pipe without relaxing
 * Android's `cleartextTrafficPermitted="false"` invariant:
 *   1. AitherOne   (http://127.0.0.1:8224) -- docs list/create + ArtCraft bridge
 *   2. AitherStrata(http://127.0.0.1:9445) -- objects list + bounded file upload
 *   3. AitherNexus (http://127.0.0.1:8225) -- search/memories + ingest
 *   4. Lockbox     (secrets-client.cjs)    -- STRICTLY METADATA-ONLY (names + masked hints)
 *   5. AitherRelay (relay-messenger.cjs)   -- channel messages fetch/send
 *   6. ArtCraft    (http://127.0.0.1:12345)-- status/models + image generate
 *
 * Pure Node (zero Electron imports) so every handler is unit-testable without Electron.
 */

const http = require("node:http");
const https = require("node:https");
const { MAX_FILE_BODY, SUITE_ACTIONS, safeFileName } = require("./phone-link.cjs");
const { createSecretsClient, sanitiseEntry } = require("./secrets-client.cjs");
const { project: projectSecrets, safeError, ENTRY_FIELDS } = require("./secrets-window.cjs");
const defaultRelayMessenger = require("./relay-messenger.cjs");

const DEFAULT_SUITE_URLS = Object.freeze({
  aitherone: "http://127.0.0.1:8224",
  strata: "http://127.0.0.1:9445",
  nexus: "http://127.0.0.1:8225",
  artcraft: "http://127.0.0.1:12345",
});

const DEFAULT_TIMEOUT_MS = 4000;
const DEFAULT_PROBE_TIMEOUT_MS = 1500;
const DEFAULT_GENERATE_TIMEOUT_MS = 15000;
const MAX_RESPONSE_BYTES = 4 * 1024 * 1024;

function normalizeBase(url, fallback) {
  const clean = String(url || fallback || "").trim().replace(/\/+$/, "");
  return clean || fallback;
}

function resolveSuiteUrls(overrides = {}) {
  return {
    aitherone: normalizeBase(overrides.aitherone || process.env.AWDESK_AITHERONE_URL, DEFAULT_SUITE_URLS.aitherone),
    strata: normalizeBase(overrides.strata || process.env.AWDESK_STRATA_URL, DEFAULT_SUITE_URLS.strata),
    nexus: normalizeBase(overrides.nexus || process.env.AWDESK_NEXUS_URL, DEFAULT_SUITE_URLS.nexus),
    artcraft: normalizeBase(overrides.artcraft || process.env.AWDESK_ARTCRAFT_URL, DEFAULT_SUITE_URLS.artcraft),
  };
}

function clampInt(raw, fallback, min, max) {
  const n = Number(raw);
  if (!Number.isFinite(n)) return fallback;
  return Math.max(min, Math.min(max, Math.trunc(n)));
}

function extractError(data, fallback) {
  if (!data) return fallback;
  if (typeof data === "string") return data.slice(0, 300);
  if (typeof data === "object") {
    const err = data.error;
    if (typeof err === "string" && err.trim()) return err.trim().slice(0, 300);
    if (err && typeof err === "object" && typeof err.message === "string" && err.message.trim()) {
      return err.message.trim().slice(0, 300);
    }
    if (typeof data.detail === "string" && data.detail.trim()) return data.detail.trim().slice(0, 300);
    if (typeof data.message === "string" && data.message.trim()) return data.message.trim().slice(0, 300);
  }
  return fallback;
}

/**
 * Local loopback HTTP helper that fails soft with `{ ok: false, offline: true, status: 0, error }`
 * instead of throwing on ECONNREFUSED / timeout.
 */
function localHttp(method, fullUrl, {
  jsonBody = undefined,
  rawBody = undefined,
  headers = {},
  timeoutMs = DEFAULT_TIMEOUT_MS,
  httpImpl = http,
  httpsImpl = https,
} = {}) {
  return new Promise((resolve) => {
    let parsed;
    try {
      parsed = new URL(fullUrl);
    } catch (err) {
      resolve({ ok: false, offline: true, status: 0, data: null, error: String((err && err.message) || err) });
      return;
    }
    const isHttps = parsed.protocol === "https:";
    const mod = isHttps ? httpsImpl : httpImpl;
    const reqHeaders = {
      accept: "application/json",
      "user-agent": "aitherdesk-desklink-suite/1.0",
      ...headers,
    };
    let payload = null;
    if (rawBody !== undefined && rawBody !== null) {
      payload = Buffer.isBuffer(rawBody) ? rawBody : Buffer.from(rawBody);
      if (!reqHeaders["content-type"]) reqHeaders["content-type"] = "application/octet-stream";
      reqHeaders["content-length"] = String(payload.length);
    } else if (jsonBody !== undefined) {
      payload = Buffer.from(JSON.stringify(jsonBody), "utf8");
      reqHeaders["content-type"] = "application/json";
      reqHeaders["content-length"] = String(payload.length);
    }

    let settled = false;
    const finish = (out) => {
      if (settled) return;
      settled = true;
      resolve(out);
    };

    const req = mod.request(
      {
        protocol: parsed.protocol,
        hostname: parsed.hostname,
        port: parsed.port || (isHttps ? 443 : 80),
        path: `${parsed.pathname}${parsed.search}`,
        method,
        headers: reqHeaders,
        timeout: timeoutMs,
      },
      (res) => {
        const chunks = [];
        let total = 0;
        res.on("data", (chunk) => {
          total += chunk.length;
          if (total <= MAX_RESPONSE_BYTES) chunks.push(chunk);
        });
        res.on("end", () => {
          const text = Buffer.concat(chunks).toString("utf8");
          let data = null;
          if (text.trim()) {
            try { data = JSON.parse(text); } catch { data = { raw: text.slice(0, 1000) }; }
          }
          const status = Number(res.statusCode || 0);
          const ok = status >= 200 && status < 300;
          finish({
            ok,
            offline: false,
            status,
            data,
            error: ok ? "" : extractError(data, `HTTP ${status}`),
          });
        });
        res.on("error", (err) => {
          finish({ ok: false, offline: true, status: 0, data: null, error: String((err && err.message) || err) });
        });
      },
    );
    req.on("timeout", () => {
      req.destroy(new Error("timeout"));
    });
    req.on("error", (err) => {
      finish({ ok: false, offline: true, status: 0, data: null, error: String((err && err.message) || err) });
    });
    if (payload) req.write(payload);
    req.end();
  });
}

function buildQuery(params) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) {
    if (v === undefined || v === null) continue;
    const s = String(v).trim();
    if (s) qs.set(k, s);
  }
  const str = qs.toString();
  return str ? `?${str}` : "";
}

/**
 * Belt-and-braces metadata-only sanitizer for Lockbox listings:
 * every entry is rebuilt via `sanitiseEntry` (masking hints & dropping unknown keys)
 * and then projected via `secrets-window.cjs#project` (stripping non-allowlisted
 * fields and masking any token/secret-shaped text in error messages).
 */
function sanitiseLockboxListing(rawListing) {
  const rawSources = Array.isArray(rawListing && rawListing.sources) ? rawListing.sources : [];
  const normalisedSources = rawSources.map((src) => {
    if (!src || typeof src !== "object") return { ok: false, error: "invalid source" };
    const copy = {
      id: src.id,
      label: src.label,
      tool: src.tool,
      ok: Boolean(src.ok),
      error: src.error,
      count: src.count,
    };
    if (Array.isArray(src.entries)) {
      const cleanEntries = [];
      for (const item of src.entries) {
        const clean = sanitiseEntry(item);
        if (clean) cleanEntries.push(clean);
      }
      copy.entries = cleanEntries;
      copy.count = cleanEntries.length;
    }
    return copy;
  });
  return projectSecrets({
    at: (rawListing && rawListing.at) || new Date().toISOString(),
    failed: normalisedSources.filter((s) => !s.ok).length,
    sources: normalisedSources,
  });
}

function createSuiteHandlers({
  urls: urlOverrides = {},
  secretsClient = null,
  relayMessenger = defaultRelayMessenger,
  relayOpts = {},
  relayProbe = null,
  requestImpl = localHttp,
  maxFileBytes = MAX_FILE_BODY,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  probeTimeoutMs = DEFAULT_PROBE_TIMEOUT_MS,
  generateTimeoutMs = DEFAULT_GENERATE_TIMEOUT_MS,
} = {}) {
  const urls = resolveSuiteUrls(urlOverrides);
  let cachedSecrets = secretsClient;
  const getSecretsClient = () => {
    if (!cachedSecrets) cachedSecrets = createSecretsClient();
    return cachedSecrets;
  };

  async function probeHttp(url) {
    const res = await requestImpl("GET", url, { timeoutMs: probeTimeoutMs });
    return {
      ok: res.ok,
      online: res.ok,
      status: res.status,
      url,
      ...(res.ok ? {} : { offline: Boolean(res.offline), error: res.error || "unreachable" }),
    };
  }

  async function probeLockbox() {
    try {
      const projected = sanitiseLockboxListing(await getSecretsClient().list());
      const okSources = projected.sources.filter((s) => s.ok);
      const count = okSources.reduce((acc, s) => acc + (Array.isArray(s.entries) ? s.entries.length : Number(s.count) || 0), 0);
      const online = okSources.length > 0;
      return {
        ok: online,
        online,
        metadata_only: true,
        count,
        sources_total: projected.sources.length,
        failed: projected.failed,
        ...(online ? {} : { error: safeError(projected.sources.find((s) => s.error)?.error || "lockbox unavailable") }),
      };
    } catch (err) {
      return {
        ok: false,
        online: false,
        metadata_only: true,
        count: 0,
        sources_total: 0,
        failed: 1,
        error: safeError((err && err.message) || err),
      };
    }
  }

  async function probeRelay() {
    if (typeof relayProbe === "function") {
      try {
        const custom = await relayProbe();
        const online = Boolean(custom && (custom.online !== undefined ? custom.online : custom.ok));
        return { ok: online, online, ...(custom && typeof custom === "object" ? custom : {}) };
      } catch (err) {
        return { ok: false, online: false, offline: true, error: String((err && err.message) || err) };
      }
    }
    const base = relayMessenger.resolveRelayUrl(relayOpts);
    const nick = relayMessenger.resolveRelayNick(relayOpts);
    const token = relayMessenger.resolveRelayToken(relayOpts);
    const headers = token ? { authorization: `Bearer ${token}` } : {};
    const res = await relayMessenger.httpJson("GET", `${base}/channels`, {
      headers,
      timeoutMs: probeTimeoutMs,
    });
    return {
      ok: res.ok,
      online: res.ok,
      status: res.status,
      url: base,
      nick,
      ...(res.ok ? {} : { offline: res.status === 0, error: extractError(res.data, `HTTP ${res.status}`) }),
    };
  }

  return {
    "suite.status": async () => {
      const [aitherone, strata, nexus, artcraftRes, lockbox, relay] = await Promise.all([
        probeHttp(`${urls.aitherone}/health`),
        probeHttp(`${urls.strata}/health`),
        probeHttp(`${urls.nexus}/health`),
        requestImpl("GET", `${urls.artcraft}/v1/aither/status`, { timeoutMs: probeTimeoutMs }),
        probeLockbox(),
        probeRelay(),
      ]);
      const artcraft = {
        ok: artcraftRes.ok,
        online: artcraftRes.ok,
        status: artcraftRes.status,
        url: `${urls.artcraft}/v1/aither/status`,
        ...(artcraftRes.ok
          ? { mode: (artcraftRes.data && artcraftRes.data.mode) || "sovereign_local" }
          : { offline: Boolean(artcraftRes.offline), error: artcraftRes.error || "unreachable" }),
      };
      return {
        ok: true,
        at: new Date().toISOString(),
        services: { aitherone, strata, nexus, lockbox, relay, artcraft },
      };
    },

    "aitherone.docs": async (args = {}) => {
      const qs = buildQuery({
        project: args.project,
        q: args.q ?? args.query,
        limit: args.limit !== undefined ? clampInt(args.limit, 50, 1, 200) : undefined,
      });
      const res = await requestImpl("GET", `${urls.aitherone}/api/one/docs${qs}`, { timeoutMs });
      if (!res.ok) {
        return { ok: false, offline: Boolean(res.offline), status: res.status, docs: [], error: res.error };
      }
      const docs = Array.isArray(res.data?.docs) ? res.data.docs : Array.isArray(res.data) ? res.data : [];
      return {
        ok: true,
        project: (res.data && res.data.project) || String(args.project || ""),
        docs,
        count: docs.length,
        data: res.data,
      };
    },

    "aitherone.create": async (args = {}) => {
      const title = String(args.title || "").trim();
      if (!title) return { ok: false, status: 400, error: "title is required" };
      const content_md = args.content_md !== undefined
        ? String(args.content_md)
        : (args.content !== undefined ? String(args.content) : "");
      const project = String(args.project || "aitherium").trim() || "aitherium";
      const res = await requestImpl("POST", `${urls.aitherone}/api/one/docs`, {
        jsonBody: { title, content_md, project },
        timeoutMs,
      });
      if (!res.ok) {
        return { ok: false, offline: Boolean(res.offline), status: res.status, error: res.error };
      }
      return {
        ok: true,
        doc: (res.data && res.data.doc) || res.data,
        data: res.data,
      };
    },

    "strata.list": async (args = {}) => {
      const qs = buildQuery({
        q: args.q ?? args.query,
        workspace: args.workspace,
        limit: args.limit !== undefined ? clampInt(args.limit, 100, 1, 500) : undefined,
      });
      const res = await requestImpl("GET", `${urls.strata}/api/objects${qs}`, { timeoutMs });
      if (!res.ok) {
        return { ok: false, offline: Boolean(res.offline), status: res.status, objects: [], error: res.error };
      }
      const objects = Array.isArray(res.data?.objects) ? res.data.objects : Array.isArray(res.data) ? res.data : [];
      return {
        ok: true,
        workspace: (res.data && res.data.workspace) || String(args.workspace || ""),
        objects,
        count: objects.length,
        data: res.data,
      };
    },

    "strata.upload": async (args = {}) => {
      const safeName = safeFileName(args.filename || args.name);
      if (!safeName) return { ok: false, status: 400, error: "bad file name" };
      const tier = String(args.tier || "hot").trim().slice(0, 32) || "hot";

      const b64 = typeof args.content_b64 === "string"
        ? args.content_b64
        : (typeof args.data === "string" ? args.data : null);
      let payload;
      if (b64 !== null) {
        if (!b64) return { ok: false, status: 400, error: "empty file" };
        if (b64.length > Math.ceil((maxFileBytes * 4) / 3) + 1024) {
          return { ok: false, status: 413, error: "file exceeds MAX_FILE_BODY limit" };
        }
        payload = Buffer.from(b64, "base64");
      } else if (typeof args.content === "string") {
        if (!args.content) return { ok: false, status: 400, error: "empty file" };
        payload = Buffer.from(args.content, "utf8");
      } else {
        return { ok: false, status: 400, error: "content or content_b64 is required" };
      }

      if (payload.length === 0) return { ok: false, status: 400, error: "empty file" };
      if (payload.length > maxFileBytes) {
        return { ok: false, status: 413, error: "file exceeds MAX_FILE_BODY limit" };
      }

      const qs = buildQuery({ name: safeName, tier });
      const res = await requestImpl("POST", `${urls.strata}/api/upload${qs}`, {
        rawBody: payload,
        headers: {
          "content-type": String(args.mime || "application/octet-stream").slice(0, 120),
          "x-strata-tier": tier,
          "x-strata-filename": safeName,
        },
        timeoutMs: Math.max(timeoutMs, 10000),
      });
      if (!res.ok) {
        return { ok: false, offline: Boolean(res.offline), status: res.status, error: res.error };
      }
      return {
        ok: true,
        name: safeName,
        filename: safeName,
        tier,
        bytes: payload.length,
        ...(res.data && typeof res.data === "object" ? res.data : {}),
        data: res.data,
      };
    },

    "nexus.search": async (args = {}) => {
      const q = String(args.q ?? args.query ?? "").trim();
      const limit = clampInt(args.limit, 20, 1, 100);
      const endpoint = q ? "/api/search" : "/api/nexus/memories";
      const qs = buildQuery({
        ...(q ? { q } : {}),
        limit,
        tier: args.tier,
        scope: args.scope,
        workspace: args.workspace,
      });
      const res = await requestImpl("GET", `${urls.nexus}${endpoint}${qs}`, { timeoutMs });
      if (!res.ok) {
        return { ok: false, offline: Boolean(res.offline), status: res.status, q, results: [], memories: [], error: res.error };
      }
      const items = Array.isArray(res.data?.results)
        ? res.data.results
        : Array.isArray(res.data?.memories)
          ? res.data.memories
          : Array.isArray(res.data)
            ? res.data
            : [];
      return {
        ok: true,
        q,
        results: items,
        memories: items,
        count: items.length,
        data: res.data,
      };
    },

    "nexus.ingest": async (args = {}) => {
      const title = String(args.title || "").trim();
      const content = String(args.content ?? args.text ?? "").trim();
      if (!title && !content) {
        return { ok: false, status: 400, error: "title or content is required" };
      }
      const source = String(args.source || "awmobile").trim().slice(0, 64) || "awmobile";
      const tier = String(args.tier || "L1").trim().slice(0, 16) || "L1";
      let tags = [];
      if (Array.isArray(args.tags)) {
        tags = args.tags.map((t) => String(t || "").trim()).filter(Boolean).slice(0, 24);
      } else if (typeof args.tags === "string") {
        tags = args.tags.split(",").map((t) => t.trim()).filter(Boolean).slice(0, 24);
      }
      const payload = {
        title,
        content,
        source,
        tier,
        tags,
        ...(args.scope ? { scope: String(args.scope).trim() } : {}),
        ...(args.collection ? { collection: String(args.collection).trim() } : {}),
      };
      const res = await requestImpl("POST", `${urls.nexus}/api/nexus/ingest`, {
        jsonBody: payload,
        timeoutMs,
      });
      if (!res.ok) {
        return { ok: false, offline: Boolean(res.offline), status: res.status, error: res.error };
      }
      return {
        ok: true,
        memory: (res.data && res.data.memory) || res.data,
        data: res.data,
      };
    },

    "lockbox.list": async (args = {}) => {
      try {
        const projected = sanitiseLockboxListing(await getSecretsClient().list());
        const q = String(args.q ?? args.query ?? "").trim().toLowerCase();
        const sources = projected.sources.map((src) => {
          if (!Array.isArray(src.entries)) return src;
          const entries = q
            ? src.entries.filter((e) => (
              (e.name && e.name.toLowerCase().includes(q))
              || (e.description && e.description.toLowerCase().includes(q))
              || (Array.isArray(e.tags) && e.tags.some((t) => t.toLowerCase().includes(q)))
            ))
            : src.entries;
          return { ...src, entries, count: entries.length };
        });
        const entries = [];
        for (const src of sources) {
          for (const e of src.entries || []) {
            const row = { scope: src.id };
            for (const f of ENTRY_FIELDS) row[f] = e[f];
            entries.push(row);
          }
        }
        return {
          ok: true,
          metadata_only: true,
          at: projected.at,
          failed: projected.failed,
          sources,
          entries,
          count: entries.length,
        };
      } catch (err) {
        return {
          ok: false,
          metadata_only: true,
          sources: [],
          entries: [],
          count: 0,
          error: safeError((err && err.message) || err),
        };
      }
    },

    "relay.messages": async (args = {}) => {
      const channel = String(args.channel || "#general").trim();
      const limit = clampInt(args.limit, 40, 1, 100);
      try {
        const res = await relayMessenger.fetchChannelMessages(channel, { ...relayOpts, limit });
        return {
          ...res,
          offline: !res.ok && /ECONNREFUSED|timeout|ENOTFOUND|ENETUNREACH|HTTP 0/i.test(String(res.error || "")),
        };
      } catch (err) {
        return { ok: false, channel, messages: [], error: String((err && err.message) || err) };
      }
    },

    "relay.send": async (args = {}) => {
      const channel = String(args.channel || "#general").trim();
      const content = String(args.content ?? args.message ?? args.text ?? "").trim();
      if (!content) return { ok: false, status: 400, error: "message content cannot be empty" };
      try {
        const res = await relayMessenger.sendChannelMessage(channel, content, relayOpts);
        return {
          ...res,
          offline: !res.ok && /ECONNREFUSED|timeout|ENOTFOUND|ENETUNREACH|HTTP 0/i.test(String(res.error || "")),
        };
      } catch (err) {
        return { ok: false, channel, error: String((err && err.message) || err) };
      }
    },

    "artcraft.status": async () => {
      const [statusRes, modelsRes] = await Promise.all([
        requestImpl("GET", `${urls.artcraft}/v1/aither/status`, { timeoutMs }),
        requestImpl("GET", `${urls.artcraft}/v1/omni_gen/models/image`, { timeoutMs }),
      ]);
      const models = modelsRes.ok
        ? (Array.isArray(modelsRes.data?.models)
          ? modelsRes.data.models
          : Array.isArray(modelsRes.data)
            ? modelsRes.data
            : [])
        : [];
      if (!statusRes.ok) {
        return {
          ok: false,
          online: false,
          offline: Boolean(statusRes.offline),
          status: null,
          models,
          model_count: models.length,
          url: urls.artcraft,
          error: statusRes.error,
        };
      }
      return {
        ok: true,
        online: true,
        status: statusRes.data,
        models,
        model_count: models.length,
        url: urls.artcraft,
      };
    },

    "artcraft.generate": async (args = {}) => {
      const prompt = String(args.prompt || "").trim();
      if (!prompt) return { ok: false, status: 400, error: "prompt is required" };
      const target = String(args.target || "doc").trim() || "doc";
      let image_b64;
      if (args.image_b64 !== undefined && args.image_b64 !== null && args.image_b64 !== "") {
        image_b64 = String(args.image_b64);
        if (image_b64.length > Math.ceil((maxFileBytes * 4) / 3) + 1024) {
          return { ok: false, status: 413, error: "image_b64 exceeds MAX_FILE_BODY limit" };
        }
      }
      const payload = {
        prompt,
        target,
        ...(image_b64 ? { image_b64 } : {}),
        ...(args.style ? { style: String(args.style).trim() } : {}),
        ...(args.model ? { model: String(args.model).trim() } : {}),
        ...(args.aspect_ratio ? { aspect_ratio: String(args.aspect_ratio).trim() } : {}),
        ...(args.workspace_id || args.project
          ? { workspace_id: String(args.workspace_id || args.project).trim() }
          : {}),
      };

      let res1 = null;
      if (args.via !== "bridge") {
        res1 = await requestImpl("POST", `${urls.aitherone}/api/artcraft/generate`, {
          jsonBody: payload,
          timeoutMs: generateTimeoutMs,
        });
        if (res1.ok) {
          return {
            ok: true,
            via: "aitherone",
            ...(res1.data && typeof res1.data === "object" ? res1.data : {}),
            data: res1.data,
          };
        }
      }

      const bridgePayload = {
        prompt,
        target,
        model: String(args.model || "flux_1_dev").trim() || "flux_1_dev",
        ...(args.aspect_ratio ? { aspect_ratio: String(args.aspect_ratio).trim() } : {}),
        ...(image_b64 ? { image_b64 } : {}),
      };
      const res2 = await requestImpl("POST", `${urls.artcraft}/v1/omni_gen/generate/image`, {
        jsonBody: bridgePayload,
        timeoutMs: generateTimeoutMs,
      });
      if (res2.ok) {
        return {
          ok: true,
          via: "artcraft-bridge",
          ...(res2.data && typeof res2.data === "object" ? res2.data : {}),
          data: res2.data,
        };
      }
      return {
        ok: false,
        offline: Boolean((!res1 || res1.offline) && res2.offline),
        status: res2.status || (res1 && res1.status) || 0,
        error: res2.error || (res1 && res1.error) || "ArtCraft generation unavailable",
      };
    },
  };
}

module.exports = {
  DEFAULT_SUITE_URLS,
  SUITE_ACTION_NAMES: SUITE_ACTIONS,
  createSuiteHandlers,
  localHttp,
  resolveSuiteUrls,
  sanitiseLockboxListing,
};
