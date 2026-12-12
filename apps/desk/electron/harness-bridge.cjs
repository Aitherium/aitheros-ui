"use strict";

/**
 * harness-bridge.cjs — unified, fail-closed backend bridge for the local
 * awdk/awsh harness daemon (primary loopback :8362, Windows RC fallback :8363).
 *
 * Reuses sessions-client.cjs and command-harness.cjs so auth resolution,
 * session verb verdicts, transcript tailing, and @agent / /skill addressing
 * stay single-sourced across Electron main-process surfaces.
 *
 * Failure is ALWAYS a rendered state ({ ok: false, error/note }) — no exported
 * function rejects or throws to its caller.
 */

const {
  listSessions,
  tailTranscript,
  harnessToken,
  DAEMON,
} = require("./sessions-client.cjs");

const {
  parseAddress,
  runHarnessCommand,
  DEFAULT_HARNESS,
} = require("./command-harness.cjs");

const FALLBACK_DAEMONS = Object.freeze(["http://127.0.0.1:8363"]);
const DEFAULT_HEALTH_TIMEOUT_MS = 4000;
const DEFAULT_REQUEST_TIMEOUT_MS = 6000;
const DEFAULT_SPAWN_TIMEOUT_MS = 15000;

function normalizeBaseUrl(url) {
  return String(url || "").trim().replace(/\/+$/, "");
}

function defaultDaemon(override) {
  if (override !== undefined && override !== null && String(override).trim()) {
    return normalizeBaseUrl(override);
  }
  return normalizeBaseUrl(process.env.AITHER_HARNESS_URL || DAEMON);
}

function resolveToken(token) {
  if (token !== undefined) return String(token || "").trim();
  return harnessToken();
}

async function detailOf(res) {
  try {
    const body = await res.json();
    return (body && (body.detail || body.error || body.message)) || `HTTP ${res.status}`;
  } catch {
    return `HTTP ${res.status}`;
  }
}

function formatFetchError(error, timeoutMs, url) {
  if (error && error.name === "AbortError") {
    return `daemon did not answer within ${Math.max(1, Math.round(timeoutMs / 1000))}s${url ? ` (${url})` : ""}`;
  }
  const msg = (error && error.message) || String(error);
  const cause = error && error.cause && error.cause.code ? ` (${error.cause.code})` : "";
  return `daemon unreachable${cause}${url ? ` at ${url}` : ""} — start it: adk harness serve — ${msg}`;
}

async function fetchWithTimeout(fetchImpl, url, init, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetchImpl(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Probe GET /health on the primary daemon, falling back to fallbackDaemons
 * (default: http://127.0.0.1:8363) when the primary is unreachable.
 */
async function getHarnessHealth({
  daemon,
  fallbackDaemons = FALLBACK_DAEMONS,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_HEALTH_TIMEOUT_MS,
} = {}) {
  const primary = defaultDaemon(daemon);
  const candidates = [];
  if (primary) candidates.push(primary);
  if (Array.isArray(fallbackDaemons)) {
    for (const fb of fallbackDaemons) {
      const normalized = normalizeBaseUrl(fb);
      if (normalized && !candidates.includes(normalized)) candidates.push(normalized);
    }
  }

  const failed = (note, url = primary) => ({
    ok: false,
    url,
    service: null,
    harnesses_installed: [],
    sessions: null,
    swarm_capacity: null,
    well: null,
    note,
  });

  if (typeof fetchImpl !== "function") {
    return failed("fetch implementation is unavailable");
  }
  if (!candidates.length) {
    return failed("no harness daemon URL configured", "");
  }

  let lastNote = "daemon unreachable";
  for (const url of candidates) {
    try {
      const res = await fetchWithTimeout(fetchImpl, `${url}/health`, { method: "GET" }, timeoutMs);
      if (!res.ok) {
        const detail = await detailOf(res);
        lastNote = `daemon answered ${res.status} at ${url}: ${detail}`;
        continue;
      }
      let body;
      try {
        body = await res.json();
      } catch {
        lastNote = `daemon returned invalid JSON at ${url}/health`;
        continue;
      }
      if (!body || typeof body !== "object") {
        lastNote = `daemon returned empty health payload at ${url}`;
        continue;
      }
      return {
        ok: true,
        url,
        service: body.service ?? null,
        harnesses_installed: Array.isArray(body.harnesses_installed) ? body.harnesses_installed : [],
        sessions: body.sessions ?? null,
        swarm_capacity: body.swarm_capacity ?? null,
        well: body.well ?? null,
        note: (typeof body.note === "string" && body.note) || `healthy (${url})`,
      };
    } catch (error) {
      lastNote = formatFetchError(error, timeoutMs, url);
    }
  }

  return failed(lastNote, primary);
}

/**
 * Wrap sessions-client.listSessions(opts) with fail-closed error handling.
 */
async function listUnifiedSessions(opts = {}) {
  try {
    return await listSessions(opts);
  } catch (error) {
    return {
      ok: false,
      sessions: [],
      note: `failed to list sessions: ${(error && error.message) || String(error)}`,
    };
  }
}

/**
 * Query GET /swarms with Bearer auth.
 */
async function listSwarms({
  daemon,
  token,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
} = {}) {
  const bearer = resolveToken(token);
  if (!bearer) {
    return { ok: false, swarms: [], note: "no harness token (~/.aither/harness_token) — daemon never ran here?" };
  }
  if (typeof fetchImpl !== "function") {
    return { ok: false, swarms: [], note: "fetch implementation is unavailable" };
  }
  const base = defaultDaemon(daemon);
  try {
    const res = await fetchWithTimeout(
      fetchImpl,
      `${base}/swarms`,
      { method: "GET", headers: { Authorization: `Bearer ${bearer}` } },
      timeoutMs,
    );
    if (res.status === 401 || res.status === 403) {
      return { ok: false, swarms: [], note: `daemon refused the token (${res.status}) — restart it: adk harness serve` };
    }
    if (!res.ok) {
      return { ok: false, swarms: [], note: `daemon answered ${res.status}: ${await detailOf(res)}` };
    }
    const body = await res.json();
    const swarms = Array.isArray(body) ? body : (Array.isArray(body && body.swarms) ? body.swarms : []);
    return { ok: true, swarms, note: `${swarms.length} swarm(s)` };
  } catch (error) {
    return { ok: false, swarms: [], note: formatFetchError(error, timeoutMs, base) };
  }
}

/**
 * Spawn a session via POST /sessions and optionally submit an initial prompt
 * via POST /sessions/:id/submit.
 */
async function spawnSession({
  harness = "awdk",
  agent = "",
  skill = "",
  prompt = "",
  cwd,
  title,
  modelProfile,
  daemon,
  token,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_SPAWN_TIMEOUT_MS,
} = {}) {
  const failed = (error, extra = {}) => ({
    ok: false,
    sessionId: null,
    session: null,
    submitted: false,
    error,
    ...extra,
  });

  const bearer = resolveToken(token);
  if (!bearer) {
    return failed("no harness token (~/.aither/harness_token) — start it: adk harness serve");
  }
  if (typeof fetchImpl !== "function") {
    return failed("fetch implementation is unavailable");
  }

  const base = defaultDaemon(daemon);
  const headers = {
    Authorization: `Bearer ${bearer}`,
    "Content-Type": "application/json",
  };

  const payload = {
    harness: harness || DEFAULT_HARNESS(),
    owner: "desk",
  };
  if (agent) payload.agent = String(agent);
  if (skill) {
    payload.skill = String(skill);
    if (prompt && String(prompt).trim()) payload.skill_arguments = String(prompt);
  }
  if (cwd) payload.cwd = String(cwd);
  if (title) payload.title = String(title);
  if (modelProfile) payload.model_profile = String(modelProfile);

  let session;
  try {
    const res = await fetchWithTimeout(
      fetchImpl,
      `${base}/sessions`,
      { method: "POST", headers, body: JSON.stringify(payload) },
      timeoutMs,
    );
    if (!res.ok) {
      return failed(`daemon refused the session (${res.status}): ${await detailOf(res)}`);
    }
    session = await res.json();
  } catch (error) {
    return failed(formatFetchError(error, timeoutMs, base));
  }

  const sessionId = (session && (session.id || session.session_id)) || null;
  if (!sessionId) {
    return failed("daemon created no session id", { session: session || null });
  }

  const promptText = prompt == null ? "" : String(prompt);
  if (!promptText.trim()) {
    return { ok: true, sessionId, session, submitted: false, error: null };
  }

  try {
    const submitRes = await fetchWithTimeout(
      fetchImpl,
      `${base}/sessions/${encodeURIComponent(sessionId)}/submit`,
      { method: "POST", headers, body: JSON.stringify({ text: promptText, submit: true }) },
      timeoutMs,
    );
    if (!submitRes.ok) {
      return failed(
        `daemon refused the turn (${submitRes.status}): ${await detailOf(submitRes)}`,
        { sessionId, session, submitted: false },
      );
    }
    return { ok: true, sessionId, session, submitted: true, error: null };
  } catch (error) {
    return failed(formatFetchError(error, timeoutMs, base), { sessionId, session, submitted: false });
  }
}

/**
 * Send follow-up text/input to an existing session via POST /sessions/:id/submit.
 */
async function steerSession(sessionId, text, {
  submit = true,
  daemon,
  token,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
} = {}) {
  const sid = sessionId == null ? "" : String(sessionId).trim();
  if (!sid) {
    return { ok: false, sessionId: null, error: "sessionId is required" };
  }
  const bodyText = text == null ? "" : String(text);
  if (!bodyText.length) {
    return { ok: false, sessionId: sid, error: "text is required" };
  }
  const bearer = resolveToken(token);
  if (!bearer) {
    return { ok: false, sessionId: sid, error: "no harness token (~/.aither/harness_token) — start it: adk harness serve" };
  }
  if (typeof fetchImpl !== "function") {
    return { ok: false, sessionId: sid, error: "fetch implementation is unavailable" };
  }

  const base = defaultDaemon(daemon);
  const headers = {
    Authorization: `Bearer ${bearer}`,
    "Content-Type": "application/json",
  };
  try {
    const res = await fetchWithTimeout(
      fetchImpl,
      `${base}/sessions/${encodeURIComponent(sid)}/submit`,
      { method: "POST", headers, body: JSON.stringify({ text: bodyText, submit: Boolean(submit) }) },
      timeoutMs,
    );
    if (!res.ok) {
      return { ok: false, sessionId: sid, error: `daemon refused steer (${res.status}): ${await detailOf(res)}` };
    }
    return { ok: true, sessionId: sid, error: null };
  } catch (error) {
    return { ok: false, sessionId: sid, error: formatFetchError(error, timeoutMs, base) };
  }
}

/**
 * Interrupt a running session via POST /sessions/:id/interrupt.
 */
async function interruptSession(sessionId, {
  daemon,
  token,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
} = {}) {
  const sid = sessionId == null ? "" : String(sessionId).trim();
  if (!sid) {
    return { ok: false, sessionId: null, error: "sessionId is required" };
  }
  const bearer = resolveToken(token);
  if (!bearer) {
    return { ok: false, sessionId: sid, error: "no harness token (~/.aither/harness_token) — start it: adk harness serve" };
  }
  if (typeof fetchImpl !== "function") {
    return { ok: false, sessionId: sid, error: "fetch implementation is unavailable" };
  }

  const base = defaultDaemon(daemon);
  try {
    const res = await fetchWithTimeout(
      fetchImpl,
      `${base}/sessions/${encodeURIComponent(sid)}/interrupt`,
      { method: "POST", headers: { Authorization: `Bearer ${bearer}` } },
      timeoutMs,
    );
    if (!res.ok) {
      return { ok: false, sessionId: sid, error: `daemon refused interrupt (${res.status}): ${await detailOf(res)}` };
    }
    return { ok: true, sessionId: sid, error: null };
  } catch (error) {
    return { ok: false, sessionId: sid, error: formatFetchError(error, timeoutMs, base) };
  }
}

/**
 * Wrap sessions-client.tailTranscript(transcriptPath, opts) with fail-closed
 * error handling.
 */
function getSessionTail(transcriptPath, opts) {
  try {
    return tailTranscript(transcriptPath, opts);
  } catch (error) {
    return {
      ok: false,
      lines: [],
      note: `cannot read transcript: ${(error && error.message) || String(error)}`,
    };
  }
}

/**
 * Route a prompt to the harness daemon when it begins with @agent or /skill,
 * or when opts.forceHarness is true.
 */
async function dispatchPrompt(text, opts = {}) {
  const addr = parseAddress(text);
  const force = Boolean(opts && opts.forceHarness);
  if (!addr.agent && !addr.skill && !force) {
    return { ok: false, routed: "none", reason: "no-harness-address" };
  }
  try {
    const res = await runHarnessCommand(text, opts);
    return {
      ok: Boolean(res && res.ok),
      routed: "harness",
      reply: res ? res.reply : "",
      session: res ? res.session : null,
      verdict: res ? res.verdict : { ok: false, error: "no response from harness" },
    };
  } catch (error) {
    const msg = (error && error.message) || String(error);
    return {
      ok: false,
      routed: "harness",
      reply: msg,
      session: null,
      verdict: { ok: false, error: msg },
    };
  }
}

module.exports = {
  getHarnessHealth,
  listUnifiedSessions,
  listSwarms,
  spawnSession,
  steerSession,
  interruptSession,
  getSessionTail,
  dispatchPrompt,
  FALLBACK_DAEMONS,
};
