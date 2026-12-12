"use strict";

/**
 * harness-bridge.cjs — unified, fail-closed backend bridge for the local
 * awdk/awsh harness daemons (WSL loopback :8362 + Windows RC loopback :8363).
 *
 * Reuses sessions-client.cjs and command-harness.cjs so auth resolution,
 * session verb verdicts, transcript tailing, and @agent / /skill addressing
 * stay single-sourced across Electron main-process surfaces.
 *
 * Failure is ALWAYS a rendered state ({ ok: false, error/note }) — no exported
 * function rejects or throws to its caller.
 */

const {
  tailTranscript,
  harnessToken,
  withActions,
  withFocusAsync,
} = require("./sessions-client.cjs");

const {
  parseAddress,
  runHarnessCommand,
  DEFAULT_HARNESS,
} = require("./command-harness.cjs");

const DEFAULT_PRIMARY_DAEMON = "http://127.0.0.1:8362";
const FALLBACK_DAEMONS = Object.freeze(["http://127.0.0.1:8363"]);
const DEFAULT_HEALTH_TIMEOUT_MS = 4000;
const DEFAULT_REQUEST_TIMEOUT_MS = 6000;
const DEFAULT_SPAWN_TIMEOUT_MS = 15000;

/** Maps sessionId -> owning daemon base URL discovered via listUnifiedSessions / spawnSession. */
const sessionDaemonMap = new Map();

function normalizeBaseUrl(url) {
  return String(url || "").trim().replace(/\/+$/, "");
}

function defaultDaemon(override) {
  if (override !== undefined && override !== null && String(override).trim()) {
    return normalizeBaseUrl(override);
  }
  return normalizeBaseUrl(process.env.AITHER_HARNESS_URL || DEFAULT_PRIMARY_DAEMON);
}

/**
 * Resolve the deduplicated list of daemon base URLs to fan out across.
 * Defaults to [process.env.AITHER_HARNESS_URL || "http://127.0.0.1:8362", "http://127.0.0.1:8363"].
 */
function resolveDaemonList({ daemons, daemon, fallbackDaemons = FALLBACK_DAEMONS } = {}) {
  const candidates = [];
  const pushUnique = (raw) => {
    const normalized = normalizeBaseUrl(raw);
    if (normalized && !candidates.includes(normalized)) {
      candidates.push(normalized);
    }
  };

  if (Array.isArray(daemons)) {
    for (const d of daemons) pushUnique(d);
    return candidates;
  }

  pushUnique(defaultDaemon(daemon));
  if (Array.isArray(fallbackDaemons)) {
    for (const fb of fallbackDaemons) pushUnique(fb);
  }
  return candidates;
}

/**
 * Map a daemon URL to its execution lane: :8363 -> "win", :8362 -> "wsl", else "local".
 */
function laneForUrl(url) {
  const raw = String(url || "").trim();
  if (!raw) return "local";
  try {
    const parsed = new URL(raw);
    if (parsed.port === "8363") return "win";
    if (parsed.port === "8362") return "wsl";
    return "local";
  } catch {
    if (/:8363(?:\/|$)/.test(raw)) return "win";
    if (/:8362(?:\/|$)/.test(raw)) return "wsl";
    return "local";
  }
}

function resolveSessionDaemon(sessionId, override) {
  if (override !== undefined && override !== null && String(override).trim()) {
    return normalizeBaseUrl(override);
  }
  if (sessionId && sessionDaemonMap.has(sessionId)) {
    return sessionDaemonMap.get(sessionId);
  }
  return defaultDaemon();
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

function extractSessionCount(value) {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (value && typeof value === "object" && typeof value.active === "number" && Number.isFinite(value.active)) {
    return value.active;
  }
  return null;
}

function healthPriorityScore(entry) {
  const count = typeof entry.sessions === "number" && Number.isFinite(entry.sessions) ? entry.sessions : 0;
  const linked = Boolean(entry.node_link && entry.node_link.connected);
  return (count > 0 ? 2 : 0) + (linked ? 1 : 0);
}

/**
 * Probe GET /health across ALL configured daemons in parallel and merge results.
 */
async function getHarnessHealth({
  daemons,
  daemon,
  fallbackDaemons = FALLBACK_DAEMONS,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_HEALTH_TIMEOUT_MS,
} = {}) {
  const candidates = resolveDaemonList({ daemons, daemon, fallbackDaemons });
  const primary = candidates[0] || defaultDaemon(daemon);

  const failed = (note, url = primary, daemonSummaries = []) => ({
    ok: false,
    url,
    service: null,
    harnesses_installed: [],
    sessions: null,
    swarm_capacity: null,
    well: null,
    daemons: daemonSummaries,
    note,
  });

  if (typeof fetchImpl !== "function") {
    return failed("fetch implementation is unavailable");
  }
  if (!candidates.length) {
    return failed("no harness daemon URL configured", "");
  }

  const probeOne = async (url) => {
    const lane = laneForUrl(url);
    const failEntry = (note) => ({
      summary: {
        url,
        lane,
        ok: false,
        service: null,
        sessions: null,
        harnesses_installed: [],
        node_link: null,
        note,
      },
      swarm_capacity: null,
      well: null,
    });

    try {
      const res = await fetchWithTimeout(fetchImpl, `${url}/health`, { method: "GET" }, timeoutMs);
      if (!res.ok) {
        const detail = await detailOf(res);
        return failEntry(`daemon answered ${res.status} at ${url}: ${detail}`);
      }
      let body;
      try {
        body = await res.json();
      } catch {
        return failEntry(`daemon returned invalid JSON at ${url}/health`);
      }
      if (!body || typeof body !== "object") {
        return failEntry(`daemon returned empty health payload at ${url}`);
      }
      const harnesses = Array.isArray(body.harnesses_installed) ? body.harnesses_installed : [];
      const sessions = extractSessionCount(body.sessions);
      const nodeLink = body.node_link ?? null;
      const note = (typeof body.note === "string" && body.note) || `healthy (${url})`;
      return {
        summary: {
          url,
          lane,
          ok: true,
          service: body.service ?? null,
          sessions,
          harnesses_installed: harnesses,
          node_link: nodeLink,
          note,
        },
        swarm_capacity: body.swarm_capacity ?? null,
        well: body.well ?? null,
      };
    } catch (error) {
      return failEntry(formatFetchError(error, timeoutMs, url));
    }
  };

  const results = await Promise.all(candidates.map(probeOne));
  const daemonSummaries = results.map((r) => r.summary);
  const healthy = results.filter((r) => r.summary.ok);

  if (!healthy.length) {
    const lastNote = daemonSummaries[daemonSummaries.length - 1]?.note || "daemon unreachable";
    return failed(lastNote, primary, daemonSummaries);
  }

  let best = healthy[0];
  let bestScore = healthPriorityScore(best.summary);
  for (let i = 1; i < healthy.length; i += 1) {
    const candidate = healthy[i];
    const score = healthPriorityScore(candidate.summary);
    const candSessions = typeof candidate.summary.sessions === "number" ? candidate.summary.sessions : 0;
    const bestSessions = typeof best.summary.sessions === "number" ? best.summary.sessions : 0;
    if (score > bestScore || (score === bestScore && candSessions > bestSessions)) {
      best = candidate;
      bestScore = score;
    }
  }

  const harnessSet = new Set();
  let totalSessions = 0;
  let hasNumericSessions = false;
  for (const r of healthy) {
    for (const h of r.summary.harnesses_installed) {
      if (h !== undefined && h !== null && String(h).trim()) {
        harnessSet.add(h);
      }
    }
    if (typeof r.summary.sessions === "number" && Number.isFinite(r.summary.sessions)) {
      totalSessions += r.summary.sessions;
      hasNumericSessions = true;
    }
  }

  const firstNonNullWell = best.well !== null
    ? best.well
    : (healthy.find((r) => r.well !== null)?.well ?? null);

  return {
    ok: true,
    url: best.summary.url,
    service: best.summary.service,
    harnesses_installed: Array.from(harnessSet),
    sessions: hasNumericSessions ? totalSessions : null,
    swarm_capacity: best.swarm_capacity,
    well: firstNonNullWell,
    daemons: daemonSummaries,
    note: best.summary.note,
  };
}

function sessionRowScore(row) {
  if (!row || typeof row !== "object") return 0;
  let score = 0;
  if (row.owned === true || row.source === "daemon" || row.origin === "daemon") score += 8;
  const actions = row.actions && typeof row.actions === "object" ? row.actions : null;
  if (actions) {
    if (actions.message === true) score += 2;
    if (actions.interrupt === true) score += 2;
    if (actions.input === true) score += 1;
    if (actions.focus === true) score += 1;
  }
  if (row.status === "working") score += 3;
  else if (row.status === "waiting-input") score += 2;
  else if (row.status === "idle") score += 1;
  if (row.last_activity_summary) score += 1;
  if (row.transcript_path) score += 1;
  return score;
}

/**
 * Query GET /sessions/unified across ALL configured daemons in parallel,
 * enrich with focus + action verdicts, tag each row with daemon_url & lane,
 * deduplicate by id, and remember sessionId -> daemon_url for routing.
 */
async function listUnifiedSessions({
  daemons,
  daemon,
  fallbackDaemons = FALLBACK_DAEMONS,
  token,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
} = {}) {
  try {
    const bearer = resolveToken(token);
    if (!bearer) {
      return { ok: false, sessions: [], note: "no harness token (~/.aither/harness_token) — daemon never ran here?" };
    }
    if (typeof fetchImpl !== "function") {
      return { ok: false, sessions: [], note: "fetch implementation is unavailable" };
    }
    const targets = resolveDaemonList({ daemons, daemon, fallbackDaemons });
    if (!targets.length) {
      return { ok: false, sessions: [], note: "no harness daemon URL configured" };
    }

    const queryOne = async (baseUrl) => {
      const lane = laneForUrl(baseUrl);
      try {
        const res = await fetchWithTimeout(
          fetchImpl,
          `${baseUrl}/sessions/unified`,
          { method: "GET", headers: { Authorization: `Bearer ${bearer}` } },
          timeoutMs,
        );
        if (res.status === 401 || res.status === 403) {
          return {
            ok: false,
            url: baseUrl,
            sessions: [],
            note: `daemon refused the token (${res.status}) — restart it: adk harness serve`,
          };
        }
        if (!res.ok) {
          return {
            ok: false,
            url: baseUrl,
            sessions: [],
            note: `daemon answered ${res.status}: ${await detailOf(res)}`,
          };
        }
        const body = await res.json();
        const rawRows = Array.isArray(body && body.sessions)
          ? body.sessions
          : (Array.isArray(body) ? body : []);
        const focused = await withFocusAsync(rawRows);
        const sessions = focused.map((row) => ({
          ...withActions(row),
          daemon_url: baseUrl,
          lane,
        }));
        return { ok: true, url: baseUrl, sessions, note: `${sessions.length} session(s)` };
      } catch (error) {
        return {
          ok: false,
          url: baseUrl,
          sessions: [],
          note: formatFetchError(error, timeoutMs, baseUrl),
        };
      }
    };

    const results = await Promise.all(targets.map(queryOne));
    const succeeded = results.filter((r) => r.ok);
    if (!succeeded.length) {
      return {
        ok: false,
        sessions: [],
        note: results[0]?.note || "daemon unreachable",
      };
    }

    const byId = new Map();
    const anonymous = [];
    for (const res of succeeded) {
      for (const row of res.sessions) {
        const sid = row && row.id != null ? String(row.id).trim() : "";
        if (!sid) {
          anonymous.push(row);
          continue;
        }
        const existing = byId.get(sid);
        if (!existing || sessionRowScore(row) > sessionRowScore(existing)) {
          byId.set(sid, row);
        }
      }
    }

    const merged = [...byId.values(), ...anonymous];
    for (const row of merged) {
      const sid = row && row.id != null ? String(row.id).trim() : "";
      if (sid && row.daemon_url) {
        sessionDaemonMap.set(sid, row.daemon_url);
      }
    }

    return { ok: true, sessions: merged, note: `${merged.length} session(s)` };
  } catch (error) {
    return {
      ok: false,
      sessions: [],
      note: `failed to list sessions: ${(error && error.message) || String(error)}`,
    };
  }
}

/**
 * Query GET /swarms across ALL configured daemons in parallel with Bearer auth,
 * tagging each swarm with daemon_url and lane.
 */
async function listSwarms({
  daemons,
  daemon,
  fallbackDaemons = FALLBACK_DAEMONS,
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
  const targets = resolveDaemonList({ daemons, daemon, fallbackDaemons });
  if (!targets.length) {
    return { ok: false, swarms: [], note: "no harness daemon URL configured" };
  }

  const queryOne = async (baseUrl) => {
    const lane = laneForUrl(baseUrl);
    try {
      const res = await fetchWithTimeout(
        fetchImpl,
        `${baseUrl}/swarms`,
        { method: "GET", headers: { Authorization: `Bearer ${bearer}` } },
        timeoutMs,
      );
      if (res.status === 401 || res.status === 403) {
        return {
          ok: false,
          swarms: [],
          note: `daemon refused the token (${res.status}) — restart it: adk harness serve`,
        };
      }
      if (!res.ok) {
        return {
          ok: false,
          swarms: [],
          note: `daemon answered ${res.status}: ${await detailOf(res)}`,
        };
      }
      const body = await res.json();
      const rawSwarms = Array.isArray(body) ? body : (Array.isArray(body && body.swarms) ? body.swarms : []);
      const swarms = rawSwarms.map((sw) => (
        sw && typeof sw === "object"
          ? { ...sw, daemon_url: baseUrl, lane }
          : { value: sw, daemon_url: baseUrl, lane }
      ));
      return { ok: true, swarms, note: `${swarms.length} swarm(s)` };
    } catch (error) {
      return { ok: false, swarms: [], note: formatFetchError(error, timeoutMs, baseUrl) };
    }
  };

  const results = await Promise.all(targets.map(queryOne));
  const succeeded = results.filter((r) => r.ok);
  if (!succeeded.length) {
    return { ok: false, swarms: [], note: results[0]?.note || "daemon unreachable" };
  }

  const byId = new Map();
  const anonymous = [];
  for (const res of succeeded) {
    for (const sw of res.swarms) {
      const sid = sw && sw.id != null ? String(sw.id).trim() : "";
      if (!sid) {
        anonymous.push(sw);
      } else if (!byId.has(sid)) {
        byId.set(sid, sw);
      }
    }
  }
  const swarms = [...byId.values(), ...anonymous];
  return { ok: true, swarms, note: `${swarms.length} swarm(s)` };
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
  sessionDaemonMap.set(String(sessionId), base);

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

  const base = resolveSessionDaemon(sid, daemon);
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
 * Automatically routes to the daemon recorded in sessionDaemonMap when opts.daemon is omitted.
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

  const base = resolveSessionDaemon(sid, daemon);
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
 * Poll incremental session events via GET <daemon>/sessions/<id>/events?since=<since>.
 * Automatically routes to the daemon recorded in sessionDaemonMap when opts.daemon is omitted.
 * Never throws; returns { ok, sessionId, daemon_url, state, cursor, events, error }.
 */
async function pollSessionEvents(sessionId, {
  since = 0,
  daemon,
  token,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
} = {}) {
  const sid = sessionId == null ? "" : String(sessionId).trim();
  const sinceNum = Number.isFinite(Number(since)) && Number(since) >= 0 ? Math.floor(Number(since)) : 0;
  const base = resolveSessionDaemon(sid, daemon);

  const failed = (error, id = sid || null) => ({
    ok: false,
    sessionId: id,
    daemon_url: base,
    state: null,
    cursor: sinceNum,
    events: [],
    error,
  });

  if (!sid) {
    return failed("sessionId is required", null);
  }
  const bearer = resolveToken(token);
  if (!bearer) {
    return failed("no harness token (~/.aither/harness_token) — start it: adk harness serve");
  }
  if (typeof fetchImpl !== "function") {
    return failed("fetch implementation is unavailable");
  }

  try {
    const res = await fetchWithTimeout(
      fetchImpl,
      `${base}/sessions/${encodeURIComponent(sid)}/events?since=${encodeURIComponent(String(sinceNum))}`,
      { method: "GET", headers: { Authorization: `Bearer ${bearer}` } },
      timeoutMs,
    );
    if (!res.ok) {
      return failed(`daemon refused events (${res.status}): ${await detailOf(res)}`);
    }
    const body = await res.json();
    const events = Array.isArray(body && body.events)
      ? body.events
      : (Array.isArray(body) ? body : []);
    const state = (body && typeof body.state === "string") ? body.state : null;

    let cursor = sinceNum;
    if (body && typeof body.cursor === "number" && Number.isFinite(body.cursor)) {
      cursor = Math.max(sinceNum, body.cursor);
    } else if (events.length > 0) {
      let maxSeq = null;
      for (const ev of events) {
        if (ev && typeof ev.seq === "number" && Number.isFinite(ev.seq)) {
          maxSeq = maxSeq === null ? ev.seq : Math.max(maxSeq, ev.seq);
        }
      }
      cursor = maxSeq !== null ? Math.max(sinceNum, maxSeq) : sinceNum + events.length;
    }

    return {
      ok: true,
      sessionId: sid,
      daemon_url: base,
      state,
      cursor,
      events,
      error: null,
    };
  } catch (error) {
    return failed(formatFetchError(error, timeoutMs, base));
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
  pollSessionEvents,
  getSessionTail,
  dispatchPrompt,
  resolveDaemonList,
  laneForUrl,
  sessionDaemonMap,
  FALLBACK_DAEMONS,
};
