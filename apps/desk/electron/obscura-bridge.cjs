"use strict";

/**
 * obscura-bridge.cjs -- native loopback bridge from awdesk to local Obscura MCP (:3000).
 *
 * Why awdesk bridges Obscura:
 *   - Obscura (`obscura mcp --http --host 127.0.0.1 --port 3000`) rejects browser
 *     `Origin: chrome-extension://...` headers with HTTP 403 (`origin not allowed`),
 *     while allowing native clients that send NO `Origin` header.
 *   - awdesk ALREADY trusts the pinned awcopilot extension origins
 *     (`hlmfknhcfhjjngckfpacgleffckpmphe` and `peeojgjhjficedkncdejbfnacooodbak`)
 *     and local loopback callers.
 *   - When the legacy Electron AitherBrowser window is retired
 *     (`AITHER_USE_LEGACY_ELECTRON_BROWSER !== "1"`), awdesk's `browser_*` MCP
 *     tools route seamlessly to Obscura through `browserFallback()`, uniting
 *     awcopilot + Obscura + AitherBrowser on one loopback surface.
 *
 * Pure Node (node:http, node:fs, node:os, node:path). Zero Electron dependencies.
 */

const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const DEFAULT_OBSCURA_URL = "http://127.0.0.1:3000";
const MCP_PROTOCOL_VERSION = "2024-11-05";
const DEFAULT_MAX_CHARS = 200_000;

const ALLOWED_CALL_TOOLS = new Set([
  "browser_navigate",
  "browser_snapshot",
  "browser_markdown",
  "browser_links",
  "browser_interactive_elements",
  "browser_click",
  "browser_fill",
  "browser_type",
  "browser_press_key",
  "browser_select_option",
  "browser_scroll",
  "browser_evaluate",
  "browser_wait_for",
  "browser_wait_for_text",
  "browser_network_requests",
  "browser_console_messages",
  "browser_tab_new",
  "browser_tab_list",
  "browser_tab_switch",
  "browser_tab_close",
  "browser_screenshot",
  "browser_back",
  "browser_forward",
  "browser_reload",
  "browser_close",
]);

const SAME_SITE_MAP = Object.freeze({
  none: "None",
  no_restriction: "None",
  lax: "Lax",
  strict: "Strict",
  unspecified: "Lax",
});

function domainMatches(candidate, target) {
  const cand = String(candidate || "").trim().toLowerCase().replace(/^\.+/, "");
  const want = String(target || "").trim().toLowerCase().replace(/^\.+/, "");
  if (!cand || !want) return false;
  return cand === want || cand.endsWith(`.${want}`);
}

function normalizeKvPairs(entries) {
  if (Array.isArray(entries)) {
    const out = [];
    for (const item of entries) {
      if (Array.isArray(item) && item.length === 2) {
        out.push([String(item[0]), String(item[1])]);
      } else if (item && typeof item === "object" && "name" in item) {
        out.push([String(item.name), String(item.value ?? "")]);
      }
    }
    return out;
  }
  if (entries && typeof entries === "object") {
    return Object.entries(entries).map(([k, v]) => [String(k), String(v ?? "")]);
  }
  return [];
}

/**
 * Normalize Chrome extension, Playwright, or Obscura storage state into
 * Obscura 0.2.9's exact `browser_set_storage_state` wire shape.
 */
function normalizeStorageState(raw, { domainFilter = "" } = {}) {
  let rawCookies;
  let rawOrigins = [];
  if (Array.isArray(raw)) {
    rawCookies = raw;
  } else if (raw && typeof raw === "object") {
    const inner = raw.state && typeof raw.state === "object" && !Array.isArray(raw.cookies) ? raw.state : raw;
    rawCookies = Array.isArray(inner.cookies) ? inner.cookies : [];
    rawOrigins = Array.isArray(inner.origins) ? inner.origins : [];
  } else {
    throw new Error("storage state must be a JSON object or cookie array");
  }

  const filter = String(domainFilter || "").trim();
  const cookies = [];
  for (const c of rawCookies) {
    if (!c || typeof c !== "object") continue;
    const name = String(c.name || "").trim();
    const domain = String(c.domain || "").trim();
    if (!name || !domain) continue;
    if (filter && !domainMatches(domain, filter)) continue;
    const rawExp = "expires" in c ? c.expires : c.expirationDate;
    const expires = typeof rawExp === "number" && Number.isFinite(rawExp) && rawExp > 0
      ? Math.floor(rawExp)
      : null;
    const rawSs = String(c.same_site || c.sameSite || "Lax").trim().toLowerCase();
    const sameSite = SAME_SITE_MAP[rawSs] || "Lax";
    const httpOnly = Boolean("http_only" in c ? c.http_only : c.httpOnly);
    cookies.push({
      name,
      value: String(c.value ?? ""),
      domain,
      path: String(c.path || "/"),
      secure: c.secure !== false,
      http_only: httpOnly,
      same_site: sameSite,
      expires,
    });
  }

  const origins = [];
  for (const o of rawOrigins) {
    if (!o || typeof o !== "object") continue;
    const origin = String(o.origin || "").trim();
    if (!origin) continue;
    if (filter) {
      let host;
      try { host = new URL(origin).hostname; } catch { host = ""; }
      if (!domainMatches(host, filter)) continue;
    }
    origins.push({
      origin,
      localStorage: normalizeKvPairs(o.localStorage),
      sessionStorage: normalizeKvPairs(o.sessionStorage),
    });
  }

  return { cookies, origins };
}

function parseTabList(text) {
  const tabs = [];
  for (const line of String(text || "").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    const active = trimmed.startsWith("*");
    const body = active ? trimmed.slice(1).trim() : trimmed;
    const m = /^(tab-\d+)\s+(\S+)(?:\s+"(.*)")?$/.exec(body);
    if (m) {
      const idNum = Number(m[1].replace("tab-", ""));
      tabs.push({
        id: Number.isFinite(idNum) ? idNum : tabs.length + 1,
        tabId: m[1],
        by: "agent",
        active,
        agentTarget: active,
        url: m[2],
        title: m[3] || "",
      });
    }
  }
  return tabs;
}

function parseCookieDomains(text) {
  const counts = {};
  const namesByDomain = {};
  for (const line of String(text || "").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed === "No cookies.") continue;
    try {
      const c = JSON.parse(trimmed);
      if (c && typeof c === "object" && c.domain) {
        const dom = String(c.domain).toLowerCase().replace(/^\.+/, "");
        counts[dom] = (counts[dom] || 0) + 1;
        if (!namesByDomain[dom]) namesByDomain[dom] = new Set();
        if (c.name && c.value) namesByDomain[dom].add(String(c.name));
      }
    } catch { /* ignore non-json lines */ }
  }
  const hasCookieOn = (domains, name) => Object.entries(namesByDomain).some(
    ([dom, set]) => domains.some((d) => dom === d || dom.endsWith(`.${d}`)) && set.has(name),
  );
  return {
    counts,
    hasXSession: hasCookieOn(["x.com", "twitter.com"], "auth_token")
      && hasCookieOn(["x.com", "twitter.com"], "ct0"),
    hasGrokSession: Object.keys(counts).some((dom) => dom === "grok.com" || dom.endsWith(".grok.com")),
  };
}

function parseSnapshot(text) {
  const raw = String(text || "");
  const lines = raw.split("\n");
  let url = "";
  let title = "";
  if (lines[0] && lines[0].startsWith("URL: ")) url = lines[0].slice(5).trim();
  if (lines[1] && lines[1].startsWith("Title: ")) title = lines[1].slice(7).trim();
  const splitAt = raw.indexOf("\n\n");
  let body = splitAt >= 0 ? raw.slice(splitAt + 2) : raw;
  const marker = "interactive element(s) registered.";
  const idx = body.lastIndexOf(marker);
  if (idx >= 0) {
    const cut = body.lastIndexOf("\n\n", idx);
    if (cut >= 0) body = body.slice(0, cut);
  }
  return { url, title, text: body.trim() };
}

function parseInteractiveElements(text) {
  const raw = String(text || "").trim();
  if (!raw || raw === "No interactive elements on this page.") return [];
  const re = /^ref=(\S+)\s+(.+?)\s+"(.*?)"(?:\s+name="(.*)")?\s*$/;
  const out = [];
  for (const line of raw.split(/\r?\n/)) {
    const t = line.trim();
    if (!t) continue;
    const m = re.exec(t);
    if (m) out.push({ ref: m[1], tag: m[2].trim(), label: m[3], name: m[4] || "" });
    else out.push({ line: t });
  }
  return out;
}

function persistLocalXSessionIfPresent(normalized, { home = os.homedir(), sessionFile = null } = {}) {
  const xCookies = (normalized.cookies || []).filter(
    (c) => domainMatches(c.domain, "x.com") || domainMatches(c.domain, "twitter.com"),
  );
  const names = new Set(xCookies.filter((c) => c.value).map((c) => c.name));
  if (!names.has("auth_token") || !names.has("ct0")) return false;
  const target = sessionFile || path.join(home, ".aither", "social", "x_session_state.json");
  const pwState = {
    cookies: xCookies.map((c) => ({
      name: c.name,
      value: c.value,
      domain: c.domain,
      path: c.path || "/",
      secure: c.secure !== false,
      httpOnly: Boolean(c.http_only),
      sameSite: c.same_site || "Lax",
      ...(c.expires ? { expires: c.expires } : {}),
    })),
    origins: (normalized.origins || []).filter((o) => {
      try {
        const h = new URL(o.origin).hostname;
        return domainMatches(h, "x.com") || domainMatches(h, "twitter.com");
      } catch {
        return false;
      }
    }),
  };
  try {
    fs.mkdirSync(path.dirname(target), { recursive: true });
    const tmp = `${target}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(pwState, null, 2), { mode: 0o600 });
    fs.renameSync(tmp, target);
    return true;
  } catch {
    return false;
  }
}

function createObscuraBridge({
  baseUrl = process.env.AWDESK_OBSCURA_URL || process.env.OBSCURA_MCP_URL || DEFAULT_OBSCURA_URL,
  timeoutMs = 30_000,
  home = os.homedir(),
  sessionFile = null,
} = {}) {
  const cleanBase = String(baseUrl || DEFAULT_OBSCURA_URL).trim().replace(/\/+$/, "");
  let rpcId = 0;
  let initialized = false;

  function rpc(method, params, customTimeoutMs = timeoutMs) {
    rpcId += 1;
    const payload = JSON.stringify({
      jsonrpc: "2.0",
      id: rpcId,
      method,
      params: params || {},
    });
    const parsed = new URL(`${cleanBase}/mcp`);
    return new Promise((resolve, reject) => {
      const req = http.request(
        {
          hostname: parsed.hostname,
          port: parsed.port || 80,
          path: parsed.pathname,
          method: "POST",
          headers: {
            "content-type": "application/json",
            accept: "application/json, text/event-stream",
            "content-length": Buffer.byteLength(payload),
          },
          timeout: customTimeoutMs,
        },
        (res) => {
          const chunks = [];
          res.on("data", (chunk) => chunks.push(chunk));
          res.on("end", () => {
            const raw = Buffer.concat(chunks).toString("utf8").trim();
            if (res.statusCode && res.statusCode >= 400) {
              reject(new Error(`obscura HTTP ${res.statusCode}: ${raw.slice(0, 200)}`));
              return;
            }
            let obj;
            try {
              obj = JSON.parse(raw);
            } catch (err) {
              reject(new Error(`obscura non-JSON response: ${err.message}`));
              return;
            }
            if (obj.error) {
              reject(new Error(`obscura RPC error: ${obj.error.message || JSON.stringify(obj.error)}`));
              return;
            }
            resolve(obj.result || {});
          });
        },
      );
      req.on("timeout", () => req.destroy(new Error(`obscura timeout after ${customTimeoutMs}ms`)));
      req.on("error", reject);
      req.write(payload);
      req.end();
    });
  }

  async function ensureInit(customTimeoutMs) {
    if (initialized) return;
    await rpc("initialize", {
      protocolVersion: MCP_PROTOCOL_VERSION,
      capabilities: {},
      clientInfo: { name: "awdesk-obscura-bridge", version: "1.0" },
    }, customTimeoutMs);
    initialized = true;
  }

  async function callRaw(tool, args = {}, customTimeoutMs = timeoutMs) {
    await ensureInit(customTimeoutMs);
    const result = await rpc("tools/call", { name: tool, arguments: args || {} }, customTimeoutMs);
    const content = Array.isArray(result.content) ? result.content : [];
    const text = content.filter((b) => b && b.type === "text").map((b) => b.text || "").join("");
    const image = content.find((b) => b && b.type === "image")?.data || null;
    if (result.isError) {
      return { ok: false, error: text || `obscura ${tool} failed`, engine: "obscura" };
    }
    return { ok: true, text, ...(image ? { png: image } : {}), engine: "obscura" };
  }

  async function call(tool, args = {}) {
    const name = String(tool || "").trim();
    if (!ALLOWED_CALL_TOOLS.has(name)) {
      return { ok: false, error: `obscura tool not allowed: ${name}` };
    }
    try {
      return await callRaw(name, args);
    } catch (err) {
      initialized = false;
      return { ok: false, error: String(err && err.message ? err.message : err), engine: "obscura" };
    }
  }

  async function status() {
    try {
      await ensureInit(2500);
      const listRes = await rpc("tools/list", {}, 2500);
      const tools = Array.isArray(listRes.tools) ? listRes.tools : [];
      const [tabsRes, cookiesRes] = await Promise.all([
        callRaw("browser_tab_list", {}, 2500).catch(() => ({ ok: false, text: "" })),
        callRaw("browser_get_cookies", {}, 2500).catch(() => ({ ok: false, text: "" })),
      ]);
      const tabs = tabsRes.ok ? parseTabList(tabsRes.text) : [];
      const cookieSummary = cookiesRes.ok
        ? parseCookieDomains(cookiesRes.text)
        : { counts: {}, hasXSession: false, hasGrokSession: false };
      return {
        ok: true,
        reachable: true,
        url: cleanBase,
        toolsCount: tools.length,
        tabs,
        cookieDomains: cookieSummary.counts,
        hasXSession: cookieSummary.hasXSession,
        hasGrokSession: cookieSummary.hasGrokSession,
      };
    } catch (err) {
      initialized = false;
      return {
        ok: true,
        reachable: false,
        url: cleanBase,
        toolsCount: 0,
        tabs: [],
        cookieDomains: {},
        hasXSession: false,
        hasGrokSession: false,
        error: String(err && err.message ? err.message : err),
      };
    }
  }

  async function syncSession(rawState, { domainFilter = "", verifyUrl = "", persistLocal = true } = {}) {
    let normalized;
    try {
      normalized = normalizeStorageState(rawState, { domainFilter });
    } catch (err) {
      return { ok: false, error: String(err && err.message ? err.message : err) };
    }
    if (normalized.cookies.length === 0 && normalized.origins.length === 0) {
      return { ok: false, error: "no cookies or storage origins to sync" };
    }
    try {
      const imp = await callRaw("browser_set_storage_state", { state: normalized });
      if (!imp.ok) return imp;
      const savedLocal = persistLocal
        ? persistLocalXSessionIfPresent(normalized, { home, sessionFile })
        : false;
      const out = {
        ok: true,
        engine: "obscura",
        cookiesImported: normalized.cookies.length,
        originsImported: normalized.origins.length,
        savedLocal,
        message: imp.text || "Session imported into Obscura.",
      };
      if (verifyUrl && /^https?:\/\//i.test(String(verifyUrl))) {
        const opened = await callRaw("browser_tab_new", { url: String(verifyUrl) });
        const tabMatch = /\b(tab-\d+)\b/.exec(opened.text || "");
        try {
          const probe = await callRaw("browser_evaluate", {
            expression: `(() => {
              const has = s => !!document.querySelector(s);
              const sw = document.querySelector('button[data-testid="SideNav_AccountSwitcher_Button"]');
              const hm = sw ? (sw.innerText || '').match(/@([A-Za-z0-9_]{1,15})/) : null;
              return JSON.stringify({
                url: location.href,
                loggedIn: has('button[data-testid="SideNav_AccountSwitcher_Button"]')
                  || has('div[data-testid="tweetTextarea_0"]')
                  || has('a[data-testid="SideNav_NewTweet_Button"]'),
                handle: hm ? hm[1] : null
              });
            })()`,
          });
          if (probe.ok) {
            const parsed = JSON.parse(probe.text || "{}");
            out.verified = true;
            out.loggedIn = Boolean(parsed.loggedIn);
            out.handle = parsed.handle || null;
            out.verifyUrl = parsed.url || verifyUrl;
          }
        } catch {
          out.verified = false;
        } finally {
          if (tabMatch) {
            await callRaw("browser_tab_close", { tab_id: tabMatch[1] }).catch(() => {});
          }
        }
      }
      return out;
    } catch (err) {
      initialized = false;
      return { ok: false, error: String(err && err.message ? err.message : err) };
    }
  }

  /**
   * Drop-in fallback for awdesk's `browser_*` MCP tools when legacy Electron
   * AitherBrowser is disabled (`AITHER_USE_LEGACY_ELECTRON_BROWSER !== "1"`).
   */
  async function browserFallback(action, args = {}) {
    try {
      switch (String(action || "")) {
        case "open": {
          const rawUrl = String(args.url || "").trim();
          const url = /^https?:\/\//i.test(rawUrl) ? rawUrl : `https://${rawUrl}`;
          const tool = args.new_tab ? "browser_tab_new" : "browser_navigate";
          const res = await callRaw(tool, tool === "browser_navigate" ? { url, waitUntil: "load" } : { url });
          if (!res.ok) return res;
          const tabMatch = /\b(tab-\d+)\b/.exec(res.text || "");
          return {
            ok: true,
            engine: "obscura",
            url,
            tab: tabMatch ? Number(tabMatch[1].replace("tab-", "")) : 1,
            detail: res.text,
          };
        }
        case "tabs": {
          const res = await callRaw("browser_tab_list", {});
          if (!res.ok) return res;
          return {
            ok: true,
            engine: "obscura",
            tabs: parseTabList(res.text),
            owner: { count: 0, shared: 0, withheld: 0 },
          };
        }
        case "switch_tab": {
          const tabId = `tab-${Number(args.tab) || 1}`;
          const res = await callRaw("browser_tab_switch", { tab_id: tabId });
          return { ...res, tab: Number(args.tab) || 1 };
        }
        case "close_tab": {
          const tabId = `tab-${Number(args.tab) || 1}`;
          const res = await callRaw("browser_tab_close", { tab_id: tabId });
          return { ...res, tab: Number(args.tab) || 1 };
        }
        case "read": {
          const snap = await callRaw("browser_snapshot", { max_chars: DEFAULT_MAX_CHARS });
          if (!snap.ok) return snap;
          const parsed = parseSnapshot(snap.text);
          const linksRes = await callRaw("browser_links", {}).catch(() => ({ ok: false, text: "" }));
          const links = [];
          if (linksRes.ok) {
            for (const line of String(linksRes.text || "").split(/\r?\n/).slice(0, 60)) {
              try {
                const l = JSON.parse(line);
                if (l && l.href) links.push({ text: String(l.text || ""), href: String(l.href) });
              } catch { /* ignore */ }
            }
          }
          return { ok: true, engine: "obscura", ...parsed, links };
        }
        case "snapshot": {
          const [snap, elems] = await Promise.all([
            callRaw("browser_snapshot", { max_chars: DEFAULT_MAX_CHARS }),
            callRaw("browser_interactive_elements", {}),
          ]);
          if (!snap.ok) return snap;
          const parsed = parseSnapshot(snap.text);
          const elements = elems.ok ? parseInteractiveElements(elems.text) : [];
          return {
            ok: true,
            engine: "obscura",
            url: parsed.url,
            title: parsed.title,
            count: elements.length,
            elements,
          };
        }
        case "screenshot": {
          const res = await callRaw("browser_screenshot", {});
          return res.ok ? { ok: true, engine: "obscura", png: res.png } : res;
        }
        case "click": {
          const target = args.ref ? { ref: String(args.ref) } : { selector: String(args.selector || "") };
          return await callRaw("browser_click", target);
        }
        case "type": {
          const target = args.ref ? { ref: String(args.ref) } : { selector: String(args.selector || "") };
          return await callRaw("browser_fill", { ...target, value: String(args.text ?? "") });
        }
        case "select": {
          return await callRaw("browser_select_option", {
            selector: String(args.selector || args.ref || ""),
            value: String(args.option || ""),
          });
        }
        case "check": {
          const target = args.ref ? { ref: String(args.ref) } : { selector: String(args.selector || "") };
          return await callRaw("browser_click", target);
        }
        case "press": {
          const payload = { key: String(args.key || "Enter") };
          if (args.selector) payload.selector = String(args.selector);
          return await callRaw("browser_press_key", payload);
        }
        default:
          return { ok: false, engine: "obscura", error: `unsupported browser action: ${action}` };
      }
    } catch (err) {
      initialized = false;
      return { ok: false, engine: "obscura", error: String(err && err.message ? err.message : err) };
    }
  }

  return {
    baseUrl: cleanBase,
    status,
    call,
    syncSession,
    browserFallback,
  };
}

module.exports = {
  ALLOWED_CALL_TOOLS,
  DEFAULT_OBSCURA_URL,
  createObscuraBridge,
  normalizeStorageState,
  parseCookieDomains,
  parseInteractiveElements,
  parseSnapshot,
  parseTabList,
};
