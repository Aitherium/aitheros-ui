"use strict";

/**
 * search-client.cjs -- search, deep research and Media Forge for the Aither Browser
 * (owner, 2026-10-04: "and maybe integrating awfind/awsearch/aithersearch and deep
 * research + media-forge!").
 *
 * Each capability goes through the tool that already owns it on this machine; the
 * desk adds no second search stack:
 *
 *   search      `awfind --json q|deep|answer` -- AitherSearch (the service at
 *               ~/.aither/awfind.json's url, 127.0.0.1:8114 here): ranked web +
 *               platform results; `answer` reads pages and cites them.
 *   images      gateway MCP `search_images` (keyless image search).
 *   videos      gateway MCP `search_videos` (keyless video search, same URL rules).
 *   research    `awresearch --output json` -- a cited report: claims, each pinned to
 *               numbered sources. Minutes long, so a JOB: started, listed, read back.
 *   Media Forge its own UI (mediaforge_status -> base) opens as a browser tab.
 *   discover    `adk discover query --json` -- the agents, tools, skills, packs and
 *               lanes this machine already indexed (adk/discovery). The universal
 *               search box (universal-search.cjs, Alt+Space) reads its fourth group
 *               here, so the desk keeps ONE caller of each tool.
 *
 * Runners are injected (execFile, spawn, callTool), so every verb is asserted under
 * node --test without Python or a gateway.
 */

const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const os = require("node:os");
const path = require("node:path");
const { randomBytes } = require("node:crypto");

const DEFAULT_SEARCH_URL = "http://127.0.0.1:8114";
const DEFAULT_BROWSER_URL = "http://127.0.0.1:3000";
const MODES = Object.freeze(["q", "deep", "answer"]);
const WEB_URL = /^https?:\/\//i;
const SECURE_URL = /^https:\/\//i;
const MAX_QUERY = 500;
const SEARCH_TIMEOUT_MS = Object.freeze({ q: 45_000, deep: 120_000, answer: 120_000 });
const BROWSE_TIMEOUT_MS = 25_000;
const RESEARCH_TIMEOUT_MS = 30 * 60_000;
const DEPTHS = Object.freeze(["standard", "deep"]);
const DISCOVER_TIMEOUT_MS = 10_000;
const DISCOVER_DOMAINS = Object.freeze(["agents", "tools", "skills", "packs", "lanes"]);
const AWFIND_NO_URL_RE = /no service url|unresolved|awfind\.json|awfind config set|AWFIND_URL/i;

// ── the resident discovery worker ───────────────────────────────────────────
//
// Measured 2026-11-01 on the owner's box: `adk discover query` costs 5.9 s per call
// (Python start + adk import + index load), so the Alt+Space agents group always
// arrived last. Warm, the SAME ranking (adk.discovery.rank.query, live=False) answers
// in ~47 ms after a one-time 0.56 s import. So one hidden `python -u` stays resident,
// reads one JSON request per line and answers one JSON line; it is adk's own code,
// nothing is re-implemented here. Any failure (no python, adk not importable, a
// wedged or dead worker, a reply past DISCOVER_WORKER_MS) falls back to the CLI.
const DISCOVER_WORKER_MS = 4_000;
const DISCOVER_WORKER_IDLE_MS = 10 * 60_000;
const DISCOVER_WORKER_SCRIPT = [
  "import json, sys",
  "try:",
  "    from adk.discovery import rank",
  "    print(json.dumps({'ready': True}), flush=True)",
  "except Exception as e:",
  "    print(json.dumps({'ready': False, 'error': str(e)[:300]}), flush=True)",
  "    sys.exit(3)",
  "for line in sys.stdin:",
  "    rid = None",
  "    try:",
  "        req = json.loads(line)",
  "        rid = req.get('id')",
  "        res = rank.query(str(req.get('q', '')), k=int(req.get('k', 10)), live=False)",
  "        print(json.dumps({'id': rid, 'ok': True, 'cards': res.get('cards', [])}, default=str), flush=True)",
  "    except Exception as e:",
  "        print(json.dumps({'id': rid, 'ok': False, 'error': str(e)[:300]}), flush=True)",
].join("\n");

/**
 * One resident discovery process. query(q, k) resolves {ok, cards} | {ok:false, error};
 * never rejects. A worker that dies, refuses to import adk or misses the deadline is
 * dropped, and `broken` stays true for a minute so the caller uses the CLI meanwhile.
 */
function createDiscoveryWorker({
  spawn = require("node:child_process").spawn,
  python = process.env.AWDESK_DISCOVER_PYTHON || (process.platform === "win32" ? "python" : "python3"),
  timeoutMs = DISCOVER_WORKER_MS,
  idleMs = DISCOVER_WORKER_IDLE_MS,
  now = () => Date.now(),
} = {}) {
  let child = null;
  let ready = null;
  let buffer = "";
  let seq = 0;
  let brokenUntil = 0;
  let idleTimer = null;
  const pending = new Map();

  function drop(why) {
    const c = child;
    child = null;
    ready = null;
    buffer = "";
    for (const [, w] of pending) w({ ok: false, error: why });
    pending.clear();
    if (c) { try { c.kill(); } catch { /* already gone */ } }
  }

  function start() {
    if (child) return ready;
    let c;
    try {
      c = spawn(python, ["-u", "-c", DISCOVER_WORKER_SCRIPT], {
        windowsHide: true, stdio: ["pipe", "pipe", "pipe"],
        env: { ...process.env, PYTHONIOENCODING: "utf-8" },
      });
    } catch (error) {
      brokenUntil = now() + 60_000;
      return Promise.resolve({ ok: false, error: String((error && error.message) || error) });
    }
    child = c;
    let resolveReady;
    ready = new Promise((r) => { resolveReady = r; });
    c.stdout.setEncoding("utf8");
    c.stdout.on("data", (chunk) => {
      buffer += chunk;
      let nl;
      while ((nl = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, nl).trim();
        buffer = buffer.slice(nl + 1);
        let msg;
        try { msg = JSON.parse(line); } catch { continue; }
        if (msg && "ready" in msg) {
          if (!msg.ready) brokenUntil = now() + 60_000;
          resolveReady(msg.ready ? { ok: true } : { ok: false, error: `adk not importable: ${msg.error || "?"}` });
          continue;
        }
        const w = msg && pending.get(String(msg.id));
        if (!w) continue;
        pending.delete(String(msg.id));
        w(msg.ok ? { ok: true, cards: Array.isArray(msg.cards) ? msg.cards : [] } : { ok: false, error: String(msg.error || "worker error") });
      }
    });
    if (c.stderr) c.stderr.on("data", () => { /* warnings; verdicts come on stdout */ });
    const gone = (why) => {
      if (child !== c) return;
      brokenUntil = now() + 60_000;
      resolveReady({ ok: false, error: why });
      drop(why);
    };
    c.on("exit", (code) => gone(`discovery worker exited (code ${code})`));
    c.on("error", (error) => gone(`discovery worker failed to start: ${error.message}`));
    if (c.stdin && typeof c.stdin.on === "function") c.stdin.on("error", () => gone("discovery worker closed its input"));
    return ready;
  }

  function touch() {
    if (idleTimer) clearTimeout(idleTimer);
    idleTimer = setTimeout(() => drop("idle"), idleMs);
    if (idleTimer.unref) idleTimer.unref();
  }

  async function query(q, k = 10) {
    if (now() < brokenUntil) return { ok: false, error: "discovery worker unavailable" };
    let timer;
    const deadline = new Promise((r) => { timer = setTimeout(() => r({ ok: false, error: "deadline", late: true }), timeoutMs); });
    const answer = (async () => {
      const r = await start();
      if (!r || !r.ok) return { ok: false, error: (r && r.error) || "discovery worker unavailable" };
      const id = `d${++seq}`;
      const got = new Promise((resolve) => pending.set(id, resolve));
      touch();
      try { child.stdin.write(`${JSON.stringify({ id, q, k })}\n`); } catch (error) {
        pending.delete(id);
        return { ok: false, error: String((error && error.message) || error) };
      }
      return got;
    })();
    const out = await Promise.race([answer, deadline]);
    clearTimeout(timer);
    if (out && out.late) { brokenUntil = now() + 60_000; drop("missed its deadline"); }
    return out;
  }

  return { query, start, stop: () => drop("stopped"), get running() { return Boolean(child); } };
}

function cleanQuery(text) {
  // eslint-disable-next-line no-control-regex
  const q = String(text == null ? "" : text).replace(/[\u0000-\u001f\u007f]/g, " ").trim();
  return q.slice(0, MAX_QUERY);
}

/** One awfind/search result, as the page renders it. Only http(s) links survive. */
function resultRow(r) {
  const url = String((r && r.url) || "");
  if (!/^https?:\/\//i.test(url)) return null;
  return {
    title: String((r && r.title) || url).slice(0, 300),
    url,
    snippet: String((r && (r.snippet || r.text)) || "").slice(0, 600),
    source: String((r && r.source) || ""),
    score: Number.isFinite(Number(r && r.score)) ? Number(r.score) : null,
  };
}

/** One `adk discover` card, as the universal search renders it. Unknown domains are dropped. */
function discoverCard(c) {
  const domain = String((c && c.domain) || "");
  const name = String((c && c.name) || "").slice(0, 200);
  if (!DISCOVER_DOMAINS.includes(domain) || !name) return null;
  const score = Number(c && c.score);
  return {
    domain, name,
    oneLine: String((c && (c.one_line || c.summary)) || "").slice(0, 300),
    hosting: String((c && c.hosting) || ""),
    howToInvoke: String((c && c.how_to_invoke) || "").slice(0, 200),
    score: Number.isFinite(score) ? Math.max(0, Math.min(1, score)) : 0,
  };
}

/** Parse the first JSON value on stdout (a CLI may print a banner line first). */
function parseJsonOut(stdout) {
  const text = String(stdout || "");
  const start = text.search(/[[{]/);
  if (start < 0) throw new Error("no JSON in the output");
  return JSON.parse(text.slice(start));
}

function readJsonFileSafe(filePath, fsImpl = fs) {
  try {
    if (!filePath || !fsImpl.existsSync(filePath)) return null;
    const raw = JSON.parse(fsImpl.readFileSync(filePath, "utf8"));
    return raw && typeof raw === "object" ? raw : null;
  } catch {
    return null;
  }
}

/**
 * Resolve the local AitherSearch origin: explicit override -> AWFIND_URL ->
 * ~/.aither/awfind.json (or AWFIND_CONFIG) -> http://127.0.0.1:8114.
 */
function resolveSearchUrl({
  explicit = "",
  env = process.env,
  configPath = null,
  fsImpl = fs,
  defaultUrl = DEFAULT_SEARCH_URL,
} = {}) {
  const pick = (v) => (typeof v === "string" && WEB_URL.test(v.trim()) ? v.trim().replace(/\/+$/, "") : "");
  const fromExplicit = pick(explicit);
  if (fromExplicit) return { url: fromExplicit, source: "explicit" };
  const fromEnv = pick(env && env.AWFIND_URL);
  if (fromEnv) return { url: fromEnv, source: "env" };
  const cfgPath = configPath || (env && env.AWFIND_CONFIG) || path.join(os.homedir(), ".aither", "awfind.json");
  const cfg = readJsonFileSafe(cfgPath, fsImpl);
  if (cfg) {
    const accName = (env && env.AWFIND_ACCOUNT) || cfg.default_account;
    const accUrl = accName && cfg.accounts && cfg.accounts[accName] ? pick(cfg.accounts[accName].url) : "";
    if (accUrl) return { url: accUrl, source: "config-account" };
    const topUrl = pick(cfg.url);
    if (topUrl) return { url: topUrl, source: "config" };
  }
  return { url: pick(defaultUrl) || DEFAULT_SEARCH_URL, source: "default" };
}

/**
 * Resolve the local Obscura / awbrowse origin: explicit -> AWBROWSE_URL ->
 * AWFIND_BROWSER_URL -> ~/.aither/awbrowse.json -> ~/.aither/awfind.json -> http://127.0.0.1:3000.
 */
function resolveBrowserUrl({
  explicit = "",
  env = process.env,
  awbrowseConfigPath = null,
  awfindConfigPath = null,
  fsImpl = fs,
  defaultUrl = DEFAULT_BROWSER_URL,
} = {}) {
  const pick = (v) => (typeof v === "string" && WEB_URL.test(v.trim()) ? v.trim().replace(/\/+$/, "") : "");
  const fromExplicit = pick(explicit);
  if (fromExplicit) return { url: fromExplicit, source: "explicit" };
  const fromEnv = pick(env && (env.AWBROWSE_URL || env.AWFIND_BROWSER_URL));
  if (fromEnv) return { url: fromEnv, source: "env" };
  const browseCfg = readJsonFileSafe(
    awbrowseConfigPath || path.join(os.homedir(), ".aither", "awbrowse.json"),
    fsImpl,
  );
  if (browseCfg && pick(browseCfg.url)) return { url: pick(browseCfg.url), source: "awbrowse-config" };
  const findCfg = readJsonFileSafe(
    awfindConfigPath || (env && env.AWFIND_CONFIG) || path.join(os.homedir(), ".aither", "awfind.json"),
    fsImpl,
  );
  if (findCfg && pick(findCfg.browser_url)) return { url: pick(findCfg.browser_url), source: "awfind-config" };
  return { url: pick(defaultUrl) || DEFAULT_BROWSER_URL, source: "default" };
}

/** Pure-Node JSON POST helper for loopback AitherSearch fallback (no Electron deps). */
function postJson(urlStr, body, { timeoutMs = 15_000, signal = null } = {}) {
  return new Promise((resolve, reject) => {
    if (signal && signal.aborted) {
      reject(Object.assign(new Error("aborted"), { name: "AbortError", code: "ABORT_ERR" }));
      return;
    }
    let parsed;
    try { parsed = new URL(urlStr); } catch (err) { reject(err); return; }
    const transport = parsed.protocol === "https:" ? https : http;
    const payload = Buffer.from(JSON.stringify(body || {}), "utf8");
    const req = transport.request({
      hostname: parsed.hostname,
      port: parsed.port || (parsed.protocol === "https:" ? 443 : 80),
      path: `${parsed.pathname}${parsed.search}`,
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Content-Length": String(payload.length),
        Accept: "application/json",
      },
      timeout: timeoutMs,
    }, (res) => {
      const chunks = [];
      let total = 0;
      res.on("data", (c) => {
        total += c.length;
        if (total <= 4 * 1024 * 1024) chunks.push(c);
      });
      res.on("end", () => {
        const text = Buffer.concat(chunks).toString("utf8");
        let data = null;
        try { data = JSON.parse(text); } catch { /* non-json */ }
        if (res.statusCode >= 400) {
          const detail = (data && (data.detail || data.error)) || text.slice(0, 200);
          reject(new Error(`HTTP ${res.statusCode}: ${detail}`));
          return;
        }
        if (!data || typeof data !== "object") {
          reject(new Error("AitherSearch answered non-JSON"));
          return;
        }
        resolve(data);
      });
    });
    const onAbort = () => {
      req.destroy(Object.assign(new Error("aborted"), { name: "AbortError", code: "ABORT_ERR" }));
    };
    if (signal) signal.addEventListener("abort", onAbort, { once: true });
    req.on("timeout", () => req.destroy(new Error(`AitherSearch request timed out after ${timeoutMs} ms`)));
    req.on("error", (err) => {
      if (signal) signal.removeEventListener("abort", onAbort);
      reject(err);
    });
    req.on("close", () => {
      if (signal) signal.removeEventListener("abort", onAbort);
    });
    req.write(payload);
    req.end();
  });
}

/** Pure-Node JSON GET helper for loopback services (AitherMail :8205, etc.). */
function getJson(urlStr, { timeoutMs = 5_000, signal = null } = {}) {
  return new Promise((resolve, reject) => {
    if (signal && signal.aborted) {
      reject(Object.assign(new Error("aborted"), { name: "AbortError", code: "ABORT_ERR" }));
      return;
    }
    let parsed;
    try { parsed = new URL(urlStr); } catch (err) { reject(err); return; }
    const transport = parsed.protocol === "https:" ? https : http;
    const req = transport.request({
      hostname: parsed.hostname,
      port: parsed.port || (parsed.protocol === "https:" ? 443 : 80),
      path: `${parsed.pathname}${parsed.search}`,
      method: "GET",
      headers: { Accept: "application/json" },
      timeout: timeoutMs,
    }, (res) => {
      const chunks = [];
      let total = 0;
      res.on("data", (c) => {
        total += c.length;
        if (total <= 4 * 1024 * 1024) chunks.push(c);
      });
      res.on("end", () => {
        const text = Buffer.concat(chunks).toString("utf8");
        let data = null;
        try { data = JSON.parse(text); } catch { /* non-json */ }
        if (res.statusCode >= 400) {
          const detail = (data && (data.detail || data.error)) || text.slice(0, 200);
          reject(new Error(`HTTP ${res.statusCode}: ${detail}`));
          return;
        }
        if (data == null || typeof data !== "object") {
          reject(new Error("service answered non-JSON"));
          return;
        }
        resolve(data);
      });
    });
    const onAbort = () => {
      req.destroy(Object.assign(new Error("aborted"), { name: "AbortError", code: "ABORT_ERR" }));
    };
    if (signal) signal.addEventListener("abort", onAbort, { once: true });
    req.on("timeout", () => req.destroy(new Error(`request timed out after ${timeoutMs} ms`)));
    req.on("error", (err) => {
      if (signal) signal.removeEventListener("abort", onAbort);
      reject(err);
    });
    req.on("close", () => {
      if (signal) signal.removeEventListener("abort", onAbort);
    });
    req.end();
  });
}

function normalizeHttpSearchAnswer(mode, q, data) {
  const rawResults = Array.isArray(data && data.results)
    ? data.results
    : (Array.isArray(data && data.sources) ? data.sources : []);
  const results = rawResults.map(resultRow).filter(Boolean);
  let answer = null;
  if (data && typeof data.answer === "string" && data.answer.trim()) {
    answer = data.answer.trim();
  } else if (data && typeof data.result === "string" && data.result.trim()) {
    answer = data.result.replace(/^\s*\[WEB_RESEARCH:[^\]]*\][^\n]*\n?/, "").trim();
  }
  return { ok: true, mode, query: q, answer, results };
}

/** The research report, validated to the shape the page renders. */
function reportView(raw) {
  const r = raw && typeof raw === "object" ? raw : {};
  const sources = (Array.isArray(r.sources) ? r.sources : []).map((s) => ({
    url: /^https?:\/\//i.test(String((s && s.url) || "")) ? String(s.url) : "",
    title: String((s && (s.title || s.url)) || "source").slice(0, 300),
    domain: String((s && s.domain) || ""),
    trust: Number.isFinite(Number(s && s.trust)) ? Number(s.trust) : null,
  }));
  const claims = (Array.isArray(r.claims) ? r.claims : []).map((c) => ({
    text: String((c && c.text) || ""),
    sources: (Array.isArray(c && c.sources) ? c.sources : [])
      .map(Number).filter((n) => Number.isInteger(n) && n >= 1 && n <= sources.length),
    unsourcedReason: c && c.unsourced_reason ? String(c.unsourced_reason) : null,
  })).filter((c) => c.text);
  return { question: String(r.question || ""), depth: String(r.research_depth || ""), claims, sources };
}

function createSearchClient({
  execFile = require("node:child_process").execFile,
  spawn = require("node:child_process").spawn,
  callTool = (...args) => require("./gateway-mcp.cjs").callTool(...args),
  httpPostJson = postJson,
  obscuraBridge = null,
  searchUrl = "",
  browserUrl = "",
  awfindConfigPath = null,
  awbrowseConfigPath = null,
  env = process.env,
  fsImpl = fs,
  dataDir = null,
  now = () => Date.now(),
  discoveryWorker = null,
} = {}) {
  // The resident worker only where a real spawn exists; tests inject one or get none.
  const worker = discoveryWorker || null;
  // `signal` (optional) goes to execFile: an abort kills the child (a superseded `adk discover`).
  const run = (cmd, args, timeout, signal = null, extraEnv = null) => new Promise((resolve) => {
    const opts = { timeout, windowsHide: true, maxBuffer: 8 * 1024 * 1024 };
    if (extraEnv) opts.env = { ...env, ...extraEnv };
    if (signal) opts.signal = signal;
    execFile(cmd, args, opts, (error, stdout, stderr) => {
      resolve({ error, stdout: String(stdout || ""), stderr: String(stderr || "") });
    });
  });

  const getSearchEndpoint = () => resolveSearchUrl({
    explicit: searchUrl,
    env,
    configPath: awfindConfigPath,
    fsImpl,
  });

  const getBrowserEndpoint = () => resolveBrowserUrl({
    explicit: browserUrl,
    env,
    awbrowseConfigPath,
    awfindConfigPath,
    fsImpl,
  });

  /** Direct HTTP query against local AitherSearch (:8114). */
  async function searchHttp(mode, text, { limit = 12, signal = null } = {}) {
    if (!MODES.includes(mode)) return { ok: false, error: `unknown search mode ${mode}` };
    const q = cleanQuery(text);
    if (!q) return { ok: false, error: "type something to search for" };
    const base = getSearchEndpoint().url;
    const cap = Math.max(1, Math.min(30, Number(limit) || 12));
    const endpoint = mode === "answer"
      ? `${base}/web/research`
      : mode === "deep"
        ? `${base}/search/deep`
        : `${base}/search/quick`;
    const body = mode === "answer"
      ? { question: q, max_sources: 4, synthesize: true }
      : { query: q, mode: mode === "deep" ? "deep" : "quick", limit: cap, include_answer: mode === "deep", auto_learn: false, synthesize: false };
    try {
      const data = await httpPostJson(endpoint, body, { timeoutMs: SEARCH_TIMEOUT_MS[mode], signal });
      return { ...normalizeHttpSearchAnswer(mode, q, data), via: "http" };
    } catch (error) {
      if (error && (error.name === "AbortError" || error.code === "ABORT_ERR")) {
        return { ok: false, error: "superseded by a newer search" };
      }
      return { ok: false, error: String((error && error.message) || error) };
    }
  }

  // `signal` (optional) kills the awfind child: the Alt+Space launcher supersedes a
  // web query the moment a newer one is typed, and its own 15 s deadline aborts too.
  async function search(mode, text, { limit = 12, signal = null } = {}) {
    if (!MODES.includes(mode)) return { ok: false, error: `unknown search mode ${mode}` };
    const q = cleanQuery(text);
    if (!q) return { ok: false, error: "type something to search for" };
    const args = ["--json", mode];
    if (mode === "answer") args.push("--sources", "4");
    else args.push("--limit", String(Math.max(1, Math.min(30, Number(limit) || 12))));
    args.push("--", q);
    let out = await run("awfind", args, SEARCH_TIMEOUT_MS[mode], signal);
    let via = null;
    if (out.error && !out.stdout) {
      if (out.error.name === "AbortError" || out.error.code === "ABORT_ERR") {
        return { ok: false, error: "superseded by a newer search" };
      }
      const noUrlConfigured = AWFIND_NO_URL_RE.test(out.stderr) || AWFIND_NO_URL_RE.test(String(out.error.message || ""));
      if (noUrlConfigured) {
        const resolved = getSearchEndpoint().url;
        const retry = await run("awfind", ["--url", resolved, ...args], SEARCH_TIMEOUT_MS[mode], signal);
        if (!retry.error || retry.stdout) {
          out = retry;
          via = "auto-url";
        } else {
          const direct = await searchHttp(mode, q, { limit, signal });
          if (direct.ok) return { ...direct, via: "http-fallback" };
          out = retry;
        }
      }
    }
    if (out.error && !out.stdout) {
      if (out.error.name === "AbortError" || out.error.code === "ABORT_ERR") {
        return { ok: false, error: "superseded by a newer search" };
      }
      const tail = out.stderr.trim().split("\n").pop() || String(out.error.message);
      // A half-installed editable awfind (its console script exists, its import does
      // not) used to surface only the truncated Python traceback, which named no
      // fix. Say which lane repairs it: the package's own editable install.
      const broken = /ModuleNotFoundError/i.test(out.stderr) && /\bawfind\b/i.test(out.stderr);
      const why = out.error.code === "ENOENT" ? "awfind is not installed (pip install -e the awfind package)"
        : out.error.killed ? "the search took too long"
          : broken ? "awfind is installed but its package is broken; reinstall it in its own lane: python -m pip install -e packages/awfind"
            : tail;
      return { ok: false, error: why };
    }
    let data;
    try { data = parseJsonOut(out.stdout); } catch (e) { return { ok: false, error: `awfind answered something unreadable: ${e.message}` }; }
    const res = {
      ok: true, mode, query: q,
      answer: data && data.answer ? String(data.answer) : null,
      results: (Array.isArray(data && data.results) ? data.results : []).map(resultRow).filter(Boolean),
    };
    if (via) res.via = via;
    return res;
  }

  /**
   * Fetch and extract readable page text via `awbrowse` -> fallback to Obscura MCP (:3000).
   * Only http(s) URLs are permitted.
   */
  async function browsePage(url, { mode = "text", timeoutMs = BROWSE_TIMEOUT_MS, signal = null } = {}) {
    const u = String(url == null ? "" : url).trim();
    if (!WEB_URL.test(u)) return { ok: false, error: "only http(s) URLs can be browsed" };
    const formatFlag = mode === "markdown" ? "--markdown" : "--text";
    const resolvedBrowser = getBrowserEndpoint().url;
    const out = await run("awbrowse", ["--url", resolvedBrowser, "get", u, formatFlag], timeoutMs, signal);
    if (!out.error && out.stdout && out.stdout.trim()) {
      const text = out.stdout.trim().slice(0, 200_000);
      const firstLine = text.split("\n").find((l) => l.trim()) || "";
      const title = firstLine.replace(/^#+\s*/, "").slice(0, 240);
      return { ok: true, url: u, title, text, via: "awbrowse" };
    }
    if (out.error && (out.error.name === "AbortError" || out.error.code === "ABORT_ERR")) {
      return { ok: false, error: "browse aborted" };
    }
    const cliErr = out.error
      ? (out.stderr.trim().split("\n").pop() || String(out.error.message))
      : "awbrowse returned empty content";

    // Fallback to Obscura MCP directly on :3000 (via obscura-bridge.cjs or injected bridge).
    try {
      const bridge = obscuraBridge || require("./obscura-bridge.cjs").createObscuraBridge({
        baseUrl: resolvedBrowser,
        timeoutMs,
      });
      await bridge.callTool("browser_navigate", { url: u });
      const snapTool = mode === "markdown" ? "browser_markdown" : "browser_snapshot";
      const snap = await bridge.callTool(snapTool, {});
      const rawText = (snap && typeof snap.text === "string" && snap.text)
        || (snap && Array.isArray(snap.content) ? snap.content.map((c) => c && c.text).filter(Boolean).join("\n") : "");
      const cleaned = String(rawText || "").trim().slice(0, 200_000);
      if (!cleaned) return { ok: false, error: `Obscura returned empty page text (awbrowse: ${cliErr})` };
      const titleMatch = cleaned.match(/^Title:\s*(.+)$/m);
      const title = titleMatch ? titleMatch[1].trim().slice(0, 240) : (cleaned.split("\n")[0] || "").replace(/^#+\s*/, "").slice(0, 240);
      return { ok: true, url: u, title, text: cleaned, via: "obscura" };
    } catch (err) {
      return { ok: false, error: `browse failed (awbrowse: ${cliErr}; obscura: ${String((err && err.message) || err)})` };
    }
  }

  async function images(text) {
    const q = cleanQuery(text);
    if (!q) return { ok: false, error: "type something to search for" };
    try {
      const raw = await callTool("search_images", { query: q, limit: 24 });
      const data = typeof raw === "string" ? JSON.parse(raw) : raw;
      const rows = (Array.isArray(data && data.images) ? data.images : [])
        .filter((i) => /^https:\/\//i.test(String(i.thumbnail_url || "")) && /^https?:\/\//i.test(String(i.source_url || i.url || "")))
        .map((i) => ({ title: String(i.title || ""), thumb: String(i.thumbnail_url), url: String(i.source_url || i.url) }));
      return { ok: true, query: q, images: rows };
    } catch (error) {
      return { ok: false, error: String((error && error.message) || error) };
    }
  }

  /**
   * Videos from the web: gateway MCP `search_videos` (AitherSearch, keyless). Only
   * http(s) watch URLs survive and only https thumbnails are shown, the rule images()
   * keeps. A provider failure (a rate limit) is an error, never "no videos".
   */
  async function videos(text) {
    const q = cleanQuery(text);
    if (!q) return { ok: false, error: "type something to search for" };
    try {
      const raw = await callTool("search_videos", { query: q, limit: 20 });
      const data = typeof raw === "string" ? JSON.parse(raw) : raw;
      const list = Array.isArray(data && data.videos) ? data.videos : [];
      if (data && data.error && !list.length) return { ok: false, error: String(data.error) };
      const rows = list
        .filter((v) => WEB_URL.test(String(v.url || "")) && String(v.title || "").trim())
        .map((v) => ({
          title: String(v.title),
          url: String(v.url),
          thumb: SECURE_URL.test(String(v.thumbnail_url || "")) ? String(v.thumbnail_url) : "",
          duration: String(v.duration || ""),
          publisher: String(v.publisher || ""),
          published: String(v.published || "").slice(0, 10),
        }));
      return { ok: true, query: q, videos: rows };
    } catch (error) {
      return { ok: false, error: String((error && error.message) || error) };
    }
  }

  /**
   * "Send to room" on a result (one-app plan slice 2): one line into a relay room
   * through the gateway's `relay_send`, never a second store. The URL rides in the
   * payload too, so an agent in the room can open it. http(s) links only.
   *
   * @param {{url: string, title?: string, kind?: string}} item  the result
   * @param {string} channel  the room, e.g. "#agents"
   */
  async function sendToRoom(item, channel) {
    const url = String((item && item.url) || "").trim();
    if (!WEB_URL.test(url)) return { ok: false, error: "only a web link can be sent to a room" };
    const room = String(channel || "").trim();
    if (!/^#[\w-]{1,64}$/.test(room)) return { ok: false, error: "no room to send to" };
    const title = cleanQuery(String((item && item.title) || "")).slice(0, 200);
    const what = ["video", "image", "page"].includes(item && item.kind) ? item.kind : "page";
    const text = (title ? `${title} - ${url}` : url).slice(0, 600);
    try {
      const raw = await callTool("relay_send", {
        channel: room, text, kind: "MESSAGE", payload: { url, title, source: "aither-search", what },
      });
      const data = typeof raw === "string" ? (() => { try { return JSON.parse(raw); } catch { return { ok: true }; } })() : raw;
      if (data && (data.error || data.ok === false)) return { ok: false, error: String(data.error || "the room refused it") };
      return { ok: true, channel: room };
    } catch (error) {
      return { ok: false, error: String((error && error.message) || error) };
    }
  }

  /**
   * Agents, tools, skills, packs and lanes for a task, from the local discovery
   * index (`adk discover query <task> --json --no-live`). `--no-live` keeps it
   * fast enough to run as the owner types; the index already holds the gateway's
   * tool list from its last build.
   *
   * @param {string} text   the task, as typed
   * @param {{k?: number, signal?: AbortSignal}} [opts]  an aborted `signal` kills the child
   * @returns {Promise<{ok: true, query: string, cards: object[]} | {ok: false, error: string}>}
   */
  async function discover(text, { k = 10, signal = null } = {}) {
    const q = cleanQuery(text);
    if (!q) return { ok: false, error: "type something to search for" };
    if (signal && signal.aborted) return { ok: false, error: "superseded by a newer search" };
    const n = String(Math.max(1, Math.min(30, Number(k) || 10)));
    if (worker) {
      const fast = await worker.query(q, Number(n));
      if (signal && signal.aborted) return { ok: false, error: "superseded by a newer search" };
      if (fast && fast.ok) return { ok: true, query: q, cards: fast.cards.map(discoverCard).filter(Boolean), via: "worker" };
      // fall through to the CLI: same index, same ranking, only slower
    }
    const out = await run("adk", ["discover", "query", "--json", "--no-live", "--k", n, "--", q], DISCOVER_TIMEOUT_MS, signal);
    if (out.error && (out.error.name === "AbortError" || out.error.code === "ABORT_ERR")) {
      return { ok: false, error: "superseded by a newer search" };
    }
    if (out.error && !out.stdout) {
      const why = out.error.code === "ENOENT" ? "adk is not installed (pip install -e awdk)"
        : out.error.killed ? "adk discover took too long (run `adk discover build`)"
          : (out.stderr.trim().split("\n").pop() || String(out.error.message));
      return { ok: false, error: why };
    }
    let data;
    try { data = parseJsonOut(out.stdout); } catch (e) { return { ok: false, error: `adk discover answered something unreadable: ${e.message}` }; }
    return { ok: true, query: q, cards: (Array.isArray(data && data.cards) ? data.cards : []).map(discoverCard).filter(Boolean) };
  }

  // ── research jobs ────────────────────────────────────────────────────────
  const jobs = new Map();
  const dir = () => {
    const d = dataDir || path.join(require("node:os").homedir(), ".aither", "desk-research");
    fs.mkdirSync(d, { recursive: true });
    return d;
  };
  const publicJob = (j) => ({ id: j.id, question: j.question, depth: j.depth, state: j.state,
    startedAt: j.startedAt, endedAt: j.endedAt || null, error: j.error || null });

  function startResearch(question, depth = "standard") {
    const q = cleanQuery(question);
    if (!q) return { ok: false, error: "ask a research question" };
    const d = DEPTHS.includes(depth) ? depth : "standard";
    const id = randomBytes(6).toString("hex");
    const file = path.join(dir(), `${id}.json`);
    const job = { id, question: q, depth: d, state: "running", startedAt: now(), file };
    jobs.set(id, job);
    let child;
    try {
      const childEnv = { ...env };
      if (!childEnv.AWFIND_URL) childEnv.AWFIND_URL = getSearchEndpoint().url;
      if (!childEnv.AWBROWSE_URL) childEnv.AWBROWSE_URL = getBrowserEndpoint().url;
      child = spawn("awresearch", ["--question", q, "--depth", d, "--output", "json", "--out-file", file],
        { windowsHide: true, stdio: ["ignore", "ignore", "pipe"], env: childEnv });
    } catch (error) {
      job.state = "failed";
      job.error = String((error && error.message) || error);
      return { ok: false, error: job.error };
    }
    let stderr = "";
    if (child.stderr) child.stderr.on("data", (b) => { stderr = (stderr + b).slice(-4000); });
    const timer = setTimeout(() => { try { child.kill(); } catch { /* gone */ } }, RESEARCH_TIMEOUT_MS);
    if (timer.unref) timer.unref();
    child.on("error", (error) => {
      job.state = "failed";
      job.error = error.code === "ENOENT" ? "awresearch is not installed" : String(error.message);
      job.endedAt = now();
    });
    child.on("exit", (code) => {
      clearTimeout(timer);
      if (job.state !== "running") return;
      job.endedAt = now();
      if (code === 0 && fs.existsSync(file)) job.state = "done";
      else {
        job.state = "failed";
        job.error = stderr.trim().split("\n").pop() || `awresearch exited ${code}`;
      }
    });
    return { ok: true, job: publicJob(job) };
  }

  function listResearch() {
    return { ok: true, jobs: [...jobs.values()].sort((a, b) => b.startedAt - a.startedAt).map(publicJob) };
  }

  function readResearch(id) {
    const job = jobs.get(String(id || ""));
    if (!job) return { ok: false, error: "no such research job" };
    if (job.state !== "done") return { ok: true, job: publicJob(job), report: null };
    try {
      return { ok: true, job: publicJob(job), report: reportView(JSON.parse(fs.readFileSync(job.file, "utf8"))) };
    } catch (error) {
      return { ok: false, error: `the report could not be read: ${error.message}` };
    }
  }

  // ── Media Forge ─────────────────────────────────────────────────────────
  async function forgeUrl() {
    if (process.env.DESK_MEDIA_FORGE_URL) return { ok: true, url: String(process.env.DESK_MEDIA_FORGE_URL) };
    try {
      const raw = await callTool("mediaforge_status", {});
      const data = typeof raw === "string" ? JSON.parse(raw) : raw;
      const base = String((data && data.base) || "");
      if (!data || !data.reachable || !/^https?:\/\//i.test(base)) {
        return { ok: false, error: "Media Forge is not reachable right now" };
      }
      return { ok: true, url: new URL("/", base).href, busy: Boolean(data.gpu_busy) };
    } catch (error) {
      return { ok: false, error: String((error && error.message) || error) };
    }
  }

  return { search, searchHttp, browsePage, images, videos, sendToRoom, discover, startResearch, listResearch, readResearch, forgeUrl };
}

module.exports = {
  DEFAULT_SEARCH_URL, DEFAULT_BROWSER_URL, DEPTHS, DISCOVER_DOMAINS, MODES, cleanQuery, createDiscoveryWorker,
  createSearchClient, discoverCard, getJson, parseJsonOut, postJson, reportView, resolveBrowserUrl, resolveSearchUrl,
  resultRow, DISCOVER_WORKER_SCRIPT,
};
