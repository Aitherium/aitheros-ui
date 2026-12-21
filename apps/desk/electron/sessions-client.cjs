"use strict";

/**
 * sessions-client.cjs — the Sessions pane's backend: the awdk harness daemon's
 * unified session directory (loopback :8362), read-only.
 *
 * WHY (2026-09-12, owner: "a proper interactive awsh/aithershell"): the daemon
 * already merges daemon-owned sessions with DISCOVERED interactive Claude Code
 * tabs (pid + start-time, so no cooperation is needed from the tab), and every
 * row carries the daemon's own verdict on what may be done to it (`actions` +
 * `why_not`, from adk.harnesses.session_verbs.row_actions). Slice 1 of COCKPIT-DESIGN.md is
 * read-only — "stop tab-cycling to check on things" — and this pane IS that
 * view: list + live tail, saying what it cannot do instead of pretending.
 *
 * Auth: Bearer from AITHER_HARNESS_TOKEN or ~/.aither/harness_token (the same
 * resolution order harness-client.ts documents). The token never leaves the
 * main process — the pane's frame only ever sees session rows and file tails.
 *
 * Failure is a RENDERED STATE: daemon down / no token -> { ok:false, note }
 * with the reason — never a thrown error, and never a fabricated empty list.
 * "Could not look" and "nothing is running" must not read the same.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

function resolveDaemonUrl(env = process.env) {
  const explicit = String((env && env.AWDESK_HARNESS_URL) || "").trim().replace(/\/+$/, "");
  if (explicit) return explicit;
  const raw = String((env && env.AITHER_HARNESS_URL) || "").trim().replace(/\/+$/, "");
  // Never let bootc's legacy read-only :10002 unit hijack awdesk away from canonical :8362
  // (adk-harness.service, which serves /context/live, /shell, and shared awcopilot sessions).
  if (raw && (!/:10002$/.test(raw) || (env && env.AWDESK_ALLOW_LEGACY_10002 === "1"))) return raw;
  return "http://127.0.0.1:8362";
}

const DAEMON = resolveDaemonUrl();

function harnessToken() {
  if (process.env.AITHER_HARNESS_TOKEN) return process.env.AITHER_HARNESS_TOKEN.trim();
  try {
    return fs.readFileSync(path.join(os.homedir(), ".aither", "harness_token"), "utf8").trim();
  } catch {
    return "";
  }
}

const FOCUS_ROOT = process.env.AITHER_FOCUS_DIR || path.join(os.homedir(), ".aither", "focus");
const FOCUS_INDEX_TTL_MS = 30_000;
const focusIndexByRoot = new Map(); // root -> { at, bySid: Map<string, string>, inflight: Promise|null }
const focusRecordCache = new Map(); // file -> { mtimeMs, value }

function parseFocusRecord(rec) {
  if (!rec || typeof rec !== "object") return null;
  return { goal: rec.first_ask || "", latest: rec.last_ask || "", next: rec.next || "", ended: rec.report || "" };
}

/** The goal / next step a Claude Code session left behind (written by the
 *  session-focus.py Stop hook as <FOCUS_ROOT>/<project>/<session_id>.json).
 *  A row that says WHAT it was doing is what makes resume pick the right one.
 *  Missing or unreadable -> null, never a thrown error. */
function focusFor(sessionId, root = FOCUS_ROOT, projectsOverride = null) {
  const sid = String(sessionId || "");
  if (!sid || /[\\/]|\.\./.test(sid)) return null;
  let projects = projectsOverride;
  if (!Array.isArray(projects)) {
    try {
      projects = fs.readdirSync(root);
    } catch {
      return null;
    }
  }
  for (const proj of projects) {
    try {
      const rec = JSON.parse(fs.readFileSync(path.join(root, proj, `${sid}.json`), "utf8"));
      const parsed = parseFocusRecord(rec);
      if (parsed) return parsed;
    } catch {
      // not in this project dir, or unreadable: keep looking
    }
  }
  return null;
}

function withFocus(sessions, root = FOCUS_ROOT) {
  let projects = null;
  try {
    projects = fs.readdirSync(root);
  } catch {
    return sessions;
  }
  return sessions.map((s) => {
    const focus = focusFor(s.harness_session_id || s.session_id || s.id, root, projects);
    return focus ? { ...s, focus } : s;
  });
}

/**
 * Non-blocking focus enrichment for listSessions() (runs every 6s on main).
 * Previously withFocus() synchronously scanned every project dir (200+ dirs)
 * per session on the main thread (~2.5s stall per poll). Build a sid -> path
 * index asynchronously with a 30s TTL and cache parsed records by mtimeMs.
 */
async function ensureFocusIndex(root = FOCUS_ROOT) {
  const now = Date.now();
  let entry = focusIndexByRoot.get(root);
  if (entry && entry.bySid && now - entry.at < FOCUS_INDEX_TTL_MS) return entry.bySid;
  if (entry && entry.inflight) return entry.inflight;
  const inflight = (async () => {
    const bySid = new Map();
    let projects;
    try {
      projects = await fs.promises.readdir(root);
    } catch {
      focusIndexByRoot.set(root, { at: Date.now(), bySid, inflight: null });
      return bySid;
    }
    const BATCH = 24;
    for (let i = 0; i < projects.length; i += BATCH) {
      const slice = projects.slice(i, i + BATCH);
      await Promise.all(slice.map(async (proj) => {
        const dir = path.join(root, proj);
        try {
          const files = await fs.promises.readdir(dir);
          for (const f of files) {
            if (!f.endsWith(".json")) continue;
            const sid = f.slice(0, -5);
            if (!bySid.has(sid)) bySid.set(sid, path.join(dir, f));
          }
        } catch {
          // not a directory or unreadable
        }
      }));
    }
    focusIndexByRoot.set(root, { at: Date.now(), bySid, inflight: null });
    return bySid;
  })();
  focusIndexByRoot.set(root, { at: entry ? entry.at : 0, bySid: entry ? entry.bySid : null, inflight });
  return inflight;
}

async function readFocusCachedAsync(file) {
  try {
    const st = await fs.promises.stat(file);
    const cached = focusRecordCache.get(file);
    if (cached && cached.mtimeMs === st.mtimeMs) return cached.value;
    const raw = await fs.promises.readFile(file, "utf8");
    const parsed = parseFocusRecord(JSON.parse(raw));
    focusRecordCache.set(file, { mtimeMs: st.mtimeMs, value: parsed });
    if (focusRecordCache.size > 512) {
      const firstKey = focusRecordCache.keys().next().value;
      if (firstKey !== undefined) focusRecordCache.delete(firstKey);
    }
    return parsed;
  } catch {
    focusRecordCache.delete(file);
    return null;
  }
}

async function withFocusAsync(sessions, root = FOCUS_ROOT) {
  if (!Array.isArray(sessions) || !sessions.length) return [];
  const bySid = await ensureFocusIndex(root);
  if (!bySid || bySid.size === 0) return sessions;
  return Promise.all(sessions.map(async (s) => {
    const sid = String((s && (s.harness_session_id || s.session_id || s.id)) || "");
    if (!sid || /[\\/]|\.\./.test(sid)) return s;
    const file = bySid.get(sid);
    if (!file) return s;
    const focus = await readFocusCachedAsync(file);
    return focus ? { ...s, focus } : s;
  }));
}

/** The verbs the daemon decides per row (adk.harnesses.session_verbs.VERBS). */
const VERBS = ["message", "interrupt", "focus", "input"];
const NO_VERDICT = "the daemon did not say what this session allows (older adk -- update it)";

/**
 * Lift the daemon's per-row verdict (`row.actions` = {verb: bool, why_not:
 * {verb: reason}}) to `actions` + `why_not`, and DROP `steer_capability`.
 * The daemon's row_actions() is the one rule set for what a row can do; the
 * pane used to map steer_capability to its own "steerable / steer @ turn /
 * watch only" label, a third rule set that disagreed with the other two.
 * A row with no verdict gets every verb off with a reason -- never a guess.
 */
function withActions(row) {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars -- dropped on purpose (rest omits it)
  const { steer_capability: _dropped, actions: raw, ...rest } = row || {};
  const given = raw && typeof raw === "object" ? raw : null;
  const whyIn = given && given.why_not && typeof given.why_not === "object" ? given.why_not : {};
  const actions = {};
  const whyNot = {};
  for (const verb of VERBS) {
    actions[verb] = given ? given[verb] === true : false;
    if (!actions[verb]) whyNot[verb] = given ? String(whyIn[verb] || "not offered for this session") : NO_VERDICT;
  }
  return { ...rest, actions, why_not: whyNot };
}

async function listSessions({ fetchImpl = globalThis.fetch, timeoutMs = 6000 } = {}) {
  const token = harnessToken();
  if (!token) {
    return { ok: false, sessions: [], note: "no harness token (~/.aither/harness_token) — daemon never ran here?" };
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetchImpl(`${DAEMON}/sessions/unified`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    });
    if (res.status === 401 || res.status === 403) {
      return { ok: false, sessions: [], note: `daemon refused the token (${res.status}) — restart it: adk harness serve` };
    }
    if (!res.ok) return { ok: false, sessions: [], note: `daemon answered ${res.status}` };
    const body = await res.json();
    const focused = await withFocusAsync(Array.isArray(body.sessions) ? body.sessions : []);
    const sessions = focused.map(withActions);
    return { ok: true, sessions, note: `${sessions.length} session(s)` };
  } catch (error) {
    const why = error && error.name === "AbortError"
      ? `daemon did not answer within ${Math.round(timeoutMs / 1000)}s`
      : "daemon unreachable (start it: adk harness serve)";
    return { ok: false, sessions: [], note: why };
  } finally {
    clearTimeout(timer);
  }
}

/** The last `maxLines` lines of a transcript, capped by BYTES so a huge JSONL
 *  cannot stall the pane, and read from the END — a tail is all this view
 *  shows, and reading a 200 MB file to print its last page is how a live view
 *  becomes the slowest pane in the window. */
function tailTranscript(transcriptPath, { maxLines = 60, maxBytes = 512 * 1024 } = {}) {
  const p = String(transcriptPath || "");
  if (!p) return { ok: false, lines: [], note: "session has no transcript_path" };
  let fd = null;
  try {
    const size = fs.statSync(p).size;
    const start = Math.max(0, size - maxBytes);
    fd = fs.openSync(p, "r");
    const len = size - start;
    const buf = Buffer.alloc(len);
    fs.readSync(fd, buf, 0, len, start);
    let text = buf.toString("utf8");
    // A byte-window can open mid-multibyte or mid-line; drop the partial first line.
    if (start > 0) text = text.slice(text.indexOf("\n") + 1);
    const lines = text.split("\n").filter((l) => l.trim());
    return {
      ok: true,
      lines: lines.slice(-maxLines),
      truncated: start > 0 || lines.length > maxLines,
      note: "",
    };
  } catch (error) {
    return { ok: false, lines: [], note: `cannot read transcript: ${(error && error.message) || error}` };
  } finally {
    if (fd != null) {
      try { fs.closeSync(fd); } catch { /* already closed */ }
    }
  }
}

const STATUS_ORDER = { working: 0, "waiting-input": 1, idle: 2 };

function clip(text, n) {
  const s = String(text || "").replace(/\s+/g, " ").trim();
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

/**
 * A short, prompt-sized brief of the owner's live sessions for the Command
 * agent (owner, 2026-09-22: "have context of all of my active sessions and
 * work"). Working sessions first. "Could not look" is said as such -- never an
 * empty list, which would read as "nothing is running".
 */
function sessionsBrief(result, { max = 15 } = {}) {
  if (!result || !result.ok) {
    return `The owner's active sessions: unknown right now (${(result && result.note) || "no answer"}).`;
  }
  const rows = [...result.sessions].sort(
    (a, b) => (STATUS_ORDER[a.status] ?? 3) - (STATUS_ORDER[b.status] ?? 3),
  );
  if (!rows.length) return "The owner has no active agent sessions right now.";
  const lines = rows.slice(0, max).map((s) => {
    const summary = s.last_activity_summary ? ` -- ${clip(s.last_activity_summary, 90)}` : "";
    return `- [${s.status || "?"}] ${s.harness || "?"} ${String(s.id || "").slice(0, 12)}: ${clip(s.title, 70)}${summary}`;
  });
  const more = rows.length > max ? `\n(+${rows.length - max} more)` : "";
  return (
    `The owner's active agent sessions right now (${rows.length}), from the harness daemon:\n` +
    `${lines.join("\n")}${more}\n` +
    "When the owner asks about ongoing work, answer from these; to message or steer one, " +
    "use the awsh MCP tools (awsh_send / awsh_say) with its id."
  );
}

module.exports = { listSessions, tailTranscript, harnessToken, sessionsBrief, focusFor, withFocus, withFocusAsync, withActions, VERBS, DAEMON, resolveDaemonUrl };
