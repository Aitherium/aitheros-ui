"use strict";

/**
 * relay-messenger.cjs -- AitherRelay AOL-style Messenger, Forums, DMs & AitherChat
 * client for AitherDesk (`aither://business` & bridge-server `/business/relay/*`).
 *
 * Reuses the exact same identity & transport conventions as `relay-feed.cjs`:
 *   - Bearer token from env `AWRELAY_TOKEN`/`AITHER_RELAY_TOKEN`, `~/.aither/session-bearer`, or `~/.aither/auth.json`
 *   - Optional `X-Door-Attestation` from `~/.aither/humanity-attestation`
 *   - Pure Node (zero Electron import at load) so every path is unit-tested under `node --test`.
 */

const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const os = require("node:os");
const path = require("node:path");

const DEFAULT_RELAY_URL = "https://relay.aitherium.com/api/relay/v1";
const AIM_STATUSES = Object.freeze(["online", "away", "busy"]);

const SAFE_NICK_RE = /^[A-Za-z0-9._-]{1,64}$/;
const SAFE_ID_RE = /^[A-Za-z0-9._-]{1,96}$/;
const SAFE_CHANNEL_RE = /^#?[A-Za-z0-9._-]{1,64}$/;

const BUILTIN_FORUM_CATEGORIES = Object.freeze([
  Object.freeze({ id: "general", name: "General", description: "Company & community announcements" }),
  Object.freeze({ id: "ideas", name: "Ideas", description: "Proposals, workflows, and improvements" }),
  Object.freeze({ id: "support", name: "Support", description: "Questions and troubleshooting" }),
  Object.freeze({ id: "agents", name: "Agents", description: "AI staff coordination and reviews" }),
]);

function resolveAitherHome(override) {
  if (override) return path.resolve(String(override));
  if (process.env.AITHER_HOME && process.env.AITHER_HOME.trim()) {
    return path.resolve(process.env.AITHER_HOME.trim());
  }
  return path.join(os.homedir(), ".aither");
}

function normalizeRelayBase(raw) {
  const clean = String(raw || "").trim().replace(/\/+$/, "");
  if (!clean) return "";
  if (/\/api\/relay$/i.test(clean)) return `${clean}/v1`;
  return clean;
}

function resolveRelayUrl(opts = {}) {
  if (opts.relayUrl) return normalizeRelayBase(opts.relayUrl);
  for (const key of ["AWRELAY_URL", "AITHER_RELAY_URL"]) {
    const val = normalizeRelayBase(process.env[key]);
    if (val) return val;
  }
  const home = resolveAitherHome(opts.aitherHome);
  try {
    const cfg = JSON.parse(fs.readFileSync(path.join(home, "relay.json"), "utf8"));
    const u = normalizeRelayBase(cfg?.url || cfg?.relay_url);
    if (u) return u;
  } catch {
    // default
  }
  return DEFAULT_RELAY_URL;
}

function resolveRelayToken(opts = {}) {
  if (typeof opts.token === "string") return opts.token.trim();
  for (const key of ["AWRELAY_TOKEN", "AITHER_RELAY_TOKEN"]) {
    const val = (process.env[key] || "").trim();
    if (val) return val;
  }
  const home = resolveAitherHome(opts.aitherHome);
  try {
    const bearer = fs.readFileSync(path.join(home, "session-bearer"), "utf8").trim();
    if (bearer) return bearer;
  } catch {
    // fallback to auth.json
  }
  try {
    const auth = JSON.parse(fs.readFileSync(path.join(home, "auth.json"), "utf8"));
    for (const k of ["relay_token", "access_token", "token", "bearer"]) {
      const v = String(auth?.[k] || "").trim();
      if (v) return v;
    }
  } catch {
    // none
  }
  return "";
}

function resolveRelayNick(opts = {}) {
  if (opts.nick && SAFE_NICK_RE.test(String(opts.nick).trim())) {
    return String(opts.nick).trim();
  }
  for (const key of ["AWRELAY_NICK", "AITHER_RELAY_NICK"]) {
    const val = (process.env[key] || "").trim();
    if (val && SAFE_NICK_RE.test(val)) return val;
  }
  const home = resolveAitherHome(opts.aitherHome);
  try {
    const auth = JSON.parse(fs.readFileSync(path.join(home, "auth.json"), "utf8"));
    for (const k of ["nick", "username", "handle"]) {
      const v = String(auth?.[k] || "").trim();
      if (v && SAFE_NICK_RE.test(v)) return v;
    }
  } catch {
    // fallback
  }
  const raw = String(process.env.USER || process.env.USERNAME || "operator").trim();
  return raw.replace(/[^A-Za-z0-9._-]/g, "-").slice(0, 32) || "operator";
}

function readHumanityAttestation(opts = {}) {
  const home = resolveAitherHome(opts.aitherHome);
  try {
    return fs.readFileSync(path.join(home, "humanity-attestation"), "utf8").trim();
  } catch {
    return "";
  }
}

function normalizeChannel(channel) {
  const raw = String(channel || "").trim();
  if (!raw || !SAFE_CHANNEL_RE.test(raw)) {
    throw new Error(`invalid channel: ${String(channel || "")}`);
  }
  return raw.startsWith("#") ? raw : `#${raw}`;
}

function validateNick(nick) {
  const clean = String(nick || "").trim().replace(/^@+/, "");
  if (!clean || !SAFE_NICK_RE.test(clean)) {
    throw new Error(`invalid nick: ${String(nick || "")}`);
  }
  return clean;
}

function validateId(value, label = "id") {
  const clean = String(value || "").trim();
  if (!clean || !SAFE_ID_RE.test(clean)) {
    throw new Error(`invalid ${label}: ${String(value || "")}`);
  }
  return clean;
}

function boardForChannel(channel) {
  const slug = String(channel || "").trim().replace(/^[#@]+/, "").toLowerCase();
  const base = slug.endsWith("-forum") ? slug.slice(0, -6) : slug;
  const known = new Set([
    "general", "ideas", "support", "agents",
    "awnix", "awdk", "awsh", "awconnect", "awstack",
    "showcase", "rfc", "devagents", "ainews", "technews", "projects",
  ]);
  return known.has(base) ? base : "general";
}

function loadAimPresence(opts = {}) {
  const home = resolveAitherHome(opts.aitherHome);
  try {
    const parsed = JSON.parse(fs.readFileSync(path.join(home, "relay_presence.json"), "utf8"));
    const st = String(parsed?.status || "online").toLowerCase();
    return {
      status: AIM_STATUSES.includes(st) ? st : "online",
      away_message: String(parsed?.away_message || "").slice(0, 160),
      updated_at: Number(parsed?.updated_at || 0),
    };
  } catch {
    return { status: "online", away_message: "", updated_at: 0 };
  }
}

function saveAimPresence(status, awayMessage = "", opts = {}) {
  const clean = String(status || "online").trim().toLowerCase();
  if (!AIM_STATUSES.includes(clean)) {
    throw new Error(`status must be one of: ${AIM_STATUSES.join(", ")}`);
  }
  const home = resolveAitherHome(opts.aitherHome);
  fs.mkdirSync(home, { recursive: true });
  const payload = {
    status: clean,
    away_message: String(awayMessage || "").trim().slice(0, 160),
    updated_at: Date.now() / 1000,
  };
  const target = path.join(home, "relay_presence.json");
  const tmp = path.join(home, `.relay_presence.${process.pid}.${Date.now()}.tmp`);
  fs.writeFileSync(tmp, JSON.stringify(payload, null, 2), { mode: 0o600 });
  fs.renameSync(tmp, target);
  return payload;
}

function isLoopbackHost(hostname) {
  const h = String(hostname || "").toLowerCase();
  return h === "127.0.0.1" || h === "localhost" || h === "::1" || h === "[::1]";
}

function httpJson(method, fullUrl, { body = null, headers = {}, timeoutMs = 4000 } = {}) {
  return new Promise((resolve) => {
    let parsed;
    try {
      parsed = new URL(fullUrl);
    } catch (err) {
      resolve({ ok: false, status: 0, data: { detail: String(err.message || err) } });
      return;
    }
    const isHttps = parsed.protocol === "https:";
    const mod = isHttps ? https : http;
    const rawBody = body !== null ? Buffer.from(JSON.stringify(body), "utf8") : null;
    const reqHeaders = {
      accept: "application/json",
      "user-agent": "aitherdesk-relay-messenger/1.0",
      ...headers,
    };
    if (rawBody) {
      reqHeaders["content-type"] = "application/json";
      reqHeaders["content-length"] = String(rawBody.length);
    }
    const reqOpts = {
      protocol: parsed.protocol,
      hostname: parsed.hostname,
      port: parsed.port || (isHttps ? 443 : 80),
      path: `${parsed.pathname}${parsed.search}`,
      method,
      headers: reqHeaders,
      timeout: timeoutMs,
    };
    if (isHttps && isLoopbackHost(parsed.hostname)) {
      reqOpts.rejectUnauthorized = false;
    }
    const req = mod.request(reqOpts, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        const text = Buffer.concat(chunks).toString("utf8");
        let data;
        try {
          data = text.trim() ? JSON.parse(text) : {};
        } catch {
          data = { detail: text };
        }
        const status = Number(res.statusCode || 0);
        resolve({ ok: status >= 200 && status < 300, status, data });
      });
    });
    req.on("timeout", () => {
      req.destroy(new Error("timeout"));
    });
    req.on("error", (err) => {
      resolve({ ok: false, status: 0, data: { detail: String(err.message || err) } });
    });
    if (rawBody) req.write(rawBody);
    req.end();
  });
}

function relayHeaders(opts = {}, extra = {}) {
  const token = resolveRelayToken(opts);
  const h = { ...extra };
  if (token) h.authorization = `Bearer ${token}`;
  return h;
}

async function fetchBuddyList(opts = {}) {
  const base = resolveRelayUrl(opts);
  const nick = resolveRelayNick(opts);
  const pres = loadAimPresence(opts);
  const headers = relayHeaders(opts);

  const [chRes, dmRes, presRes, catRes] = await Promise.all([
    httpJson("GET", `${base}/channels`, { headers }),
    httpJson("GET", `${base}/dms/partners?nick=${encodeURIComponent(nick)}`, { headers }),
    httpJson("GET", `${base}/presence`, { headers, timeoutMs: 2500 }),
    httpJson("GET", `${base}/forum/categories`, { headers }),
  ]);

  const rawChannels = Array.isArray(chRes.data?.channels) ? chRes.data.channels : Array.isArray(chRes.data) ? chRes.data : [];
  const channels = rawChannels
    .map((c) => {
      if (typeof c === "string") return { name: c.startsWith("#") ? c : `#${c}`, here: 0, topic: "" };
      const name = String(c?.name || c?.channel || "").trim();
      if (!name) return null;
      return {
        name: name.startsWith("#") ? name : `#${name}`,
        topic: String(c?.topic || ""),
        here: Number(c?.here || c?.member_count || c?.online || 0),
      };
    })
    .filter(Boolean);

  const dmPartners = Array.isArray(dmRes.data?.partners) ? dmRes.data.partners : [];
  const rawCats = Array.isArray(catRes.data?.categories) && catRes.data.categories.length
    ? catRes.data.categories
    : [...BUILTIN_FORUM_CATEGORIES];

  const people = [];
  const agents = [];
  const seenPeople = new Set([nick.toLowerCase()]);
  const seenAgents = new Set();

  const rawUsers = presRes.ok
    ? (Array.isArray(presRes.data?.users)
      ? presRes.data.users
      : presRes.data?.users && typeof presRes.data.users === "object"
        ? Object.entries(presRes.data.users).map(([k, v]) => ({ nick: k, ...(typeof v === "object" ? v : { status: v }) }))
        : [])
    : [];

  for (const u of rawUsers) {
    const n = String(u?.nick || u?.name || "").trim();
    if (!n) continue;
    const isAgent = Boolean(u?.is_agent || u?.agent || u?.kind === "agent");
    const status = String(u?.status || (u?.online === false ? "offline" : "online")).toLowerCase();
    const row = { nick: n, status, online: status !== "offline", is_agent: isAgent, unread: 0 };
    if (isAgent) {
      if (!seenAgents.has(n.toLowerCase())) { seenAgents.add(n.toLowerCase()); agents.push(row); }
    } else if (!seenPeople.has(n.toLowerCase())) {
      seenPeople.add(n.toLowerCase());
      people.push(row);
    }
  }

  for (const pt of dmPartners) {
    const n = String(pt?.nick || pt?.partner || "").trim();
    if (!n) continue;
    const isAgent = Boolean(pt?.is_agent || pt?.agent);
    const row = {
      nick: n,
      status: pt?.online ? "online" : "offline",
      online: Boolean(pt?.online),
      is_agent: isAgent,
      unread: Number(pt?.unread || 0),
    };
    if (isAgent) {
      if (!seenAgents.has(n.toLowerCase())) { seenAgents.add(n.toLowerCase()); agents.push(row); }
    } else if (!seenPeople.has(n.toLowerCase())) {
      seenPeople.add(n.toLowerCase());
      people.push(row);
    }
  }

  people.sort((a, b) => Number(b.online) - Number(a.online) || a.nick.localeCompare(b.nick));
  agents.sort((a, b) => Number(b.online) - Number(a.online) || a.nick.localeCompare(b.nick));

  return {
    ok: chRes.ok || dmRes.ok || catRes.ok,
    online: chRes.ok || dmRes.ok || catRes.ok,
    relay_url: base,
    nick,
    aim_status: pres.status,
    away_message: pres.away_message,
    channels,
    people,
    agents,
    dm_partners: dmPartners,
    forum_categories: rawCats,
    error: chRes.ok || dmRes.ok || catRes.ok ? "" : String(chRes.data?.detail || "AitherRelay unreachable"),
  };
}

async function setAimPresence({ status, away_message = "" } = {}, opts = {}) {
  const saved = saveAimPresence(status, away_message, opts);
  const base = resolveRelayUrl(opts);
  const nick = resolveRelayNick(opts);
  const res = await httpJson("POST", `${base}/presence`, {
    headers: relayHeaders(opts),
    body: { nick, status: saved.status, away_message: saved.away_message },
    timeoutMs: 2500,
  });
  return { ok: true, synced: res.ok, presence: saved };
}

async function fetchChannelMessages(channel, opts = {}) {
  const ch = normalizeChannel(channel);
  const limit = Math.max(1, Math.min(Number(opts.limit || 40), 100));
  const base = resolveRelayUrl(opts);
  const res = await httpJson(
    "GET",
    `${base}/channels/${encodeURIComponent(ch)}/messages?limit=${limit}`,
    { headers: relayHeaders(opts) },
  );
  return {
    ok: res.ok,
    channel: ch,
    board_id: boardForChannel(ch),
    messages: Array.isArray(res.data?.messages) ? res.data.messages : [],
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function sendChannelMessage(channel, content, opts = {}) {
  const ch = normalizeChannel(channel);
  const text = String(content || "").trim();
  if (!text) throw new Error("message content cannot be empty");
  const base = resolveRelayUrl(opts);
  const nick = resolveRelayNick(opts);
  const extra = {};
  const att = readHumanityAttestation(opts);
  if (att) extra["x-door-attestation"] = att;
  const res = await httpJson("POST", `${base}/channels/${encodeURIComponent(ch)}/messages`, {
    headers: relayHeaders(opts, extra),
    body: { nick, content: text },
  });
  return {
    ok: res.ok,
    channel: ch,
    data: res.data,
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function listDmPartners(opts = {}) {
  const base = resolveRelayUrl(opts);
  const nick = resolveRelayNick(opts);
  const res = await httpJson("GET", `${base}/dms/partners?nick=${encodeURIComponent(nick)}`, {
    headers: relayHeaders(opts),
  });
  return {
    ok: res.ok,
    partners: Array.isArray(res.data?.partners) ? res.data.partners : [],
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function fetchDmMessages(partner, opts = {}) {
  const target = validateNick(partner);
  const base = resolveRelayUrl(opts);
  const nick = resolveRelayNick(opts);
  const limit = Math.max(1, Math.min(Number(opts.limit || 50), 100));
  const res = await httpJson(
    "GET",
    `${base}/dms/${encodeURIComponent(target)}?nick=${encodeURIComponent(nick)}&limit=${limit}`,
    { headers: relayHeaders(opts) },
  );
  return {
    ok: res.ok,
    partner: target,
    messages: Array.isArray(res.data?.messages) ? res.data.messages : [],
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function sendDm(partner, content, opts = {}) {
  const target = validateNick(partner);
  const text = String(content || "").trim();
  if (!text) throw new Error("DM content cannot be empty");
  const base = resolveRelayUrl(opts);
  const nick = resolveRelayNick(opts);
  const res = await httpJson("POST", `${base}/dms?nick=${encodeURIComponent(nick)}`, {
    headers: relayHeaders(opts),
    body: { to_nick: target, content: text },
  });
  return {
    ok: res.ok,
    partner: target,
    data: res.data,
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function listForumCategories(opts = {}) {
  const base = resolveRelayUrl(opts);
  const res = await httpJson("GET", `${base}/forum/categories`, { headers: relayHeaders(opts) });
  const categories = Array.isArray(res.data?.categories) && res.data.categories.length
    ? res.data.categories
    : [...BUILTIN_FORUM_CATEGORIES];
  return { ok: res.ok, categories, error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`) };
}

async function listForumThreads(categoryId, opts = {}) {
  const cat = validateId(categoryId, "category_id");
  const base = resolveRelayUrl(opts);
  const res = await httpJson("GET", `${base}/forum/categories/${encodeURIComponent(cat)}/threads`, {
    headers: relayHeaders(opts),
  });
  return {
    ok: res.ok,
    category_id: cat,
    threads: Array.isArray(res.data?.threads) ? res.data.threads : [],
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function readForumThread(threadId, opts = {}) {
  const tid = validateId(threadId, "thread_id");
  const base = resolveRelayUrl(opts);
  const res = await httpJson("GET", `${base}/forum/threads/${encodeURIComponent(tid)}`, {
    headers: relayHeaders(opts),
  });
  return {
    ok: res.ok,
    thread: res.data?.thread || (res.ok ? res.data : {}),
    posts: Array.isArray(res.data?.posts) ? res.data.posts : [],
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function createForumThread({ category_id, title, content } = {}, opts = {}) {
  const cat = validateId(category_id, "category_id");
  const cleanTitle = String(title || "").trim();
  const cleanBody = String(content || "").trim();
  if (!cleanTitle || !cleanBody) throw new Error("title and content are required");
  const base = resolveRelayUrl(opts);
  const nick = resolveRelayNick(opts);
  const res = await httpJson("POST", `${base}/forum/threads`, {
    headers: relayHeaders(opts),
    body: { category_id: cat, title: cleanTitle, content: cleanBody, author: nick },
  });
  return {
    ok: res.ok,
    data: res.data,
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function replyForumThread(threadId, content, opts = {}) {
  const tid = validateId(threadId, "thread_id");
  const cleanBody = String(content || "").trim();
  if (!cleanBody) throw new Error("reply content cannot be empty");
  const base = resolveRelayUrl(opts);
  const nick = resolveRelayNick(opts);
  const res = await httpJson("POST", `${base}/forum/threads/${encodeURIComponent(tid)}/posts`, {
    headers: relayHeaders(opts),
    body: { content: cleanBody, author: nick },
  });
  return {
    ok: res.ok,
    data: res.data,
    error: res.ok ? "" : String(res.data?.detail || `HTTP ${res.status}`),
  };
}

async function sendAitherChat({ prompt, history = [], model = "" } = {}, opts = {}) {
  const text = String(prompt || "").trim();
  if (!text) throw new Error("prompt cannot be empty");
  const nick = resolveRelayNick(opts);
  const headers = relayHeaders(opts);

  const genesisBase = String(opts.genesisUrl || process.env.AITHER_GENESIS_URL || "http://127.0.0.1:8182")
    .trim()
    .replace(/\/+$/, "");
  const res1 = await httpJson("POST", `${genesisBase}/v1/chat`, {
    headers,
    body: { message: text, nick, history: Array.isArray(history) ? history : [] },
    timeoutMs: 12000,
  });
  if (res1.ok) {
    const reply = String(res1.data?.reply || res1.data?.response || res1.data?.content || "").trim();
    if (reply) return { ok: true, source: "aitherchat", reply };
  }

  const routerBase = String(opts.routerUrl || process.env.AITHER_ROUTER_URL || "http://127.0.0.1:8150")
    .trim()
    .replace(/\/+$/, "")
    .replace(/\/v1$/, "");
  const messages = [...(Array.isArray(history) ? history : []), { role: "user", content: text }];
  const res2 = await httpJson("POST", `${routerBase}/v1/chat/completions`, {
    headers,
    body: { model: model || "aither-orchestrator", messages, stream: false },
    timeoutMs: 15000,
  });
  if (res2.ok) {
    const reply = String(res2.data?.choices?.[0]?.message?.content || "").trim();
    if (reply) return { ok: true, source: "local-router", reply };
  }
  return {
    ok: false,
    source: "offline",
    reply: "",
    error: String(res2.data?.detail || res1.data?.detail || "AitherChat & local router unavailable"),
  };
}

module.exports = {
  AIM_STATUSES,
  BUILTIN_FORUM_CATEGORIES,
  DEFAULT_RELAY_URL,
  boardForChannel,
  createForumThread,
  fetchBuddyList,
  fetchChannelMessages,
  fetchDmMessages,
  listDmPartners,
  listForumCategories,
  listForumThreads,
  loadAimPresence,
  normalizeChannel,
  readForumThread,
  replyForumThread,
  resolveRelayNick,
  resolveRelayToken,
  resolveRelayUrl,
  saveAimPresence,
  sendAitherChat,
  sendChannelMessage,
  sendDm,
  setAimPresence,
  validateId,
  validateNick,
};
