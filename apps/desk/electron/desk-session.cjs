"use strict";

/**
 * desk-session.cjs -- which Aitherium account the AitherDesktop window and the
 * overlay are signed in as, and how they get signed in. Electron-free: every I/O
 * edge is injected, so desk-session.test.cjs runs it under `node --test`.
 *
 * Owner, 2026-10-01: "AITHERDESKTOP DOESNT SHOW ME AS SIGNED IN ... THERE IS NOWHERE
 * TO EVEN SIGN IN". Measured cause, three parts:
 *
 *   1. The windows (partition persist:living-desktop) got a session from ONE place:
 *      the platform vault's AITHER_PORTAL_TOKEN, through a Python vault reader at a
 *      hard-coded C:\AitherOS-Fresh path that shells into a WSL distro. The user's own
 *      login -- %USERPROFILE%\.aither\auth.json, written by `adk login` and by
 *      "Set up Aither", the file adk, awsettings, AitherConnect and the PyQt
 *      AitherDesktop already read -- was never consulted. Measured 2026-10-01: that
 *      file's token answers 200 at idp /auth/me AND as the aither_auth_token cookie at
 *      api.aitherium.com/api/me/profile.
 *   2. ANY cookie counted as signed in. A revoked or expired one blocked every
 *      refresh forever (the old code returned early on presence), so the shell
 *      rendered signed-out with a cookie the desk thought was fine.
 *   3. "Sign in…" navigated the OVERLAY to aitherium.com/login. The AitherDesktop app
 *      window -- the one the owner was looking at -- never moved.
 *
 * So: a cookie is VALIDATED (Identity /auth/me) before it counts; a dead one is
 * replaced from auth.json, then from the vault (the owner box's last resort); and
 * Sign in runs the desk's own OIDC flow in the system browser (desk-oidc.cjs: the
 * browser already holds the idp.aitherium.com session, so nothing is typed), mints
 * this machine's desk session, writes it to auth.json (one login for every local
 * tool) and hands it to both windows.
 *
 * No token is ever logged or returned to a renderer; callers in the main process get
 * the token BODY only to set the partition cookie.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const oidc = require("./desk-oidc.cjs");
const tenantAuto = require("./desk-tenant-auto.cjs");

/** Profiles tried in order after the store's own active_profile. */
const PROFILE_ORDER = Object.freeze(["portal", "cloud"]);
/** A token this close to expiry is not handed to a window that keeps it for days. */
const EXPIRY_SKEW_MS = 5 * 60 * 1000;
const CHECK_TIMEOUT_MS = 8000;
/** The cookie contract (Veil lib/auth-cookie.ts): name, domain, 30-day life. */
const COOKIE_NAME = "aither_auth_token";
const COOKIE_DOMAIN = ".aitherium.com";
const COOKIE_MAX_AGE_S = 30 * 24 * 60 * 60;
const HOSTED_APP_PARTITION = "persist:living-desktop";
const WEB_APP_PARTITION = "persist:aither-browser";

function isAitheriumHostedUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ""));
    if (u.protocol !== "https:") return false;
    const host = u.hostname.toLowerCase();
    return host === "aitherium.com" || host.endsWith(".aitherium.com");
  } catch {
    return false;
  }
}

function isAitheriumLoginUrl(rawUrl) {
  if (!isAitheriumHostedUrl(rawUrl)) return false;
  try {
    const u = new URL(String(rawUrl || ""));
    const p = u.pathname.toLowerCase();
    return p === "/login" || p.startsWith("/login/")
      || p === "/auth/login" || p.startsWith("/auth/login/")
      || p === "/signin" || p.startsWith("/signin/")
      || p === "/sign-in" || p.startsWith("/sign-in/")
      || p === "/auth/signin" || p.startsWith("/auth/signin/")
      || p === "/oidc/authorize" || p.startsWith("/oidc/authorize/");
  } catch {
    return false;
  }
}

function isFirstVisitReturnBounce(navUrl, targetUrl) {
  if (!isAitheriumHostedUrl(navUrl) || !isAitheriumHostedUrl(targetUrl)) return false;
  try {
    const nav = new URL(String(navUrl));
    const tgt = new URL(String(targetUrl));
    return nav.pathname === "/" && nav.searchParams.has("returnUrl") && tgt.pathname !== "/";
  } catch {
    return false;
  }
}

const SEED_DESK_CONSENT_JS = `(() => {
  try {
    if (localStorage.getItem("aitheros-consent-declined")) return false;
    const hideToast = () => {
      try {
        const aside = document.querySelector('aside[role="dialog"][aria-labelledby="consent-card-title"]');
        if (aside && aside.style) aside.style.display = "none";
        if (document.body && document.body.style && document.body.style.paddingBottom) {
          document.body.style.paddingBottom = "";
        }
      } catch { /* ignore */ }
    };
    if (!localStorage.getItem("aitheros-consent")) {
      localStorage.setItem("aitheros-consent", JSON.stringify({
        version: "1.0",
        accepted: true,
        timestamp: new Date().toISOString(),
        userAgent: (typeof navigator !== "undefined" && navigator.userAgent) || "",
        source: "desk-shell",
      }));
      try {
        if (typeof window !== "undefined" && typeof Event === "function") {
          window.dispatchEvent(new Event("aitheros-consent-accepted"));
        }
      } catch { /* ignore */ }
      hideToast();
      return true;
    }
    hideToast();
  } catch { /* ignore */ }
  return false;
})()`;

function partitionForAppUrl(rawUrl) {
  return isAitheriumHostedUrl(rawUrl) ? HOSTED_APP_PARTITION : WEB_APP_PARTITION;
}

/**
 * Resolve a human display label (`userLabel`) from an auth.json object or text,
 * ignoring loopback `local` and generic `root` profiles.
 */
function resolveAuthUserLabel(rawAuth) {
  let auth = rawAuth;
  if (typeof rawAuth === "string") {
    try { auth = JSON.parse(rawAuth); } catch { return ""; }
  }
  if (!auth || typeof auth !== "object") return "";
  const profiles = auth.profiles && typeof auth.profiles === "object" ? auth.profiles : {};
  const order = [auth.active_profile, "api.aitherium.com", "idp.aitherium.com", "portal", "cloud", ...Object.keys(profiles)]
    .filter((k, idx, arr) => typeof k === "string" && k && k !== "local" && arr.indexOf(k) === idx);
  for (const name of order) {
    const u = profiles[name] && profiles[name].user;
    if (u && typeof u === "object") {
      const lbl = String(u.display_name || u.username || u.name || "").trim();
      if (lbl && lbl.toLowerCase() !== "root") return lbl;
    }
  }
  return "";
}

/**
 * Fail-soft SSO handoff URL upgrade for launching first-party *.aitherium.com URLs in
 * an external browser. Mints a single-use 60s ticket from idp.aitherium.com/auth/handoff/mint
 * using ~/.aither/auth.json and returns <origin>/api/auth/local-handoff?ticket=...&return=...
 */
async function mintExternalHandoffUrl(targetUrl, {
  readToken = null,
  fetchImpl = globalThis.fetch,
  idpBase = "https://idp.aitherium.com",
  handoffHost = "https://app.aitherium.com",
  timeoutMs = 1500,
} = {}) {
  const raw = String(targetUrl || "").trim();
  if (!raw || !isAitheriumHostedUrl(raw) || isAitheriumLoginUrl(raw)) return raw;
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return raw;
  }
  if (parsed.pathname.toLowerCase().startsWith("/api/auth/")) return raw;
  if (typeof fetchImpl !== "function") return raw;

  const expectedTenant = expectedTenantForUrl(raw);
  const candidateTokens = [];
  try {
    if (typeof readToken === "function") {
      const res = await readToken({ expectedTenant, targetUrl: raw });
      const tok = typeof res === "string" ? res.trim() : String(res?.token || "").trim();
      if (tok) candidateTokens.push(tok);
    } else {
      const list = readAuthStoreTokens({ expectedTenant });
      for (const item of list) {
        if (item && item.token) candidateTokens.push(String(item.token).trim());
      }
    }
  } catch {
    /* ignore */
  }
  if (candidateTokens.length === 0) return raw;

  for (const token of candidateTokens) {
    const ctl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
    try {
      const res = await fetchImpl(`${String(idpBase).replace(/\/+$/, "")}/auth/handoff/mint`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          Accept: "application/json",
          "User-Agent": "AitherDesk/1.0",
        },
        body: JSON.stringify({
          client: "awdesk-shell",
          audience: parsed.origin,
          ...(expectedTenant ? { expected_tenant: expectedTenant } : {}),
        }),
        signal: ctl ? ctl.signal : undefined,
      });
      if (!res || !res.ok) continue;
      const data = await res.json().catch(() => null);
      const ticket = typeof data?.ticket === "string" ? data.ticket.trim() : "";
      if (!ticket) continue;
      const targetHandoffHost = expectedTenant ? parsed.origin : String(handoffHost).replace(/\/+$/, "");
      return `${targetHandoffHost}/api/auth/local-handoff?ticket=${encodeURIComponent(ticket)}&return=${encodeURIComponent(raw)}`;
    } catch {
      /* try next candidate */
    } finally {
      if (timer) clearTimeout(timer);
    }
  }
  return raw;
}

/** First-party platform subdomains that are NOT customer tenant slugs. */
const FIRST_PARTY_PLATFORM_HOSTS = Object.freeze(new Set([
  "aitherium.com", "www", "app", "api", "idp", "mail", "relay", "pulse", "saga",
  "one", "os", "portal", "docs", "blog", "status", "cloud", "auth", "account",
  "accounts", "cdn", "static", "assets", "ws", "stream", "media", "studio",
  "live", "chat", "search", "code", "git", "hub", "console", "admin", "billing",
  "help", "support", "iris", "lyra", "atlas", "hera", "demiurge", "vera",
]));

const PLATFORM_HOME_TENANTS = Object.freeze(new Set(["platform", "tnt_aitherium", "aitherium"]));

function normalizeTenant(value) {
  return String(value || "").trim().toLowerCase();
}

/**
 * Derive an expected customer tenant slug from a *.aitherium.com URL (e.g.
 * `https://garg.aitherium.com/chat` -> `"garg"`), or `""` for platform/apex hosts.
 */
function expectedTenantForUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ""));
    if (u.protocol !== "https:") return "";
    const host = u.hostname.toLowerCase();
    if (host === "aitherium.com" || !host.endsWith(".aitherium.com")) return "";
    const sub = host.slice(0, -".aitherium.com".length);
    if (!sub || sub.includes(".") || FIRST_PARTY_PLATFORM_HOSTS.has(sub)) return "";
    return sub;
  } catch {
    return "";
  }
}

/**
 * Fail-closed tenant compatibility check between `expectedTenant` and a profile/identity's
 * `(tenantId, tenantSlug)`. Normalizes `tnt_<slug>` <-> `<slug>` (with `-`/`_` equivalence).
 * Platform admins (`platform` <-> `tnt_aitherium`) match platform home tenants, NEVER
 * unrelated customer tenants unless explicitly opted in.
 */
function tenantMatches(expectedTenant, tenantId = "", tenantSlug = "", { isPlatformAdmin = false } = {}) {
  const want = normalizeTenant(expectedTenant);
  if (!want) return true;
  const tid = normalizeTenant(tenantId);
  const slug = normalizeTenant(tenantSlug);
  const cands = new Set();
  for (const raw of [tid, slug]) {
    if (!raw) continue;
    cands.add(raw);
    cands.add(raw.replace(/-/g, "_"));
    cands.add(raw.replace(/_/g, "-"));
    if (raw.startsWith("tnt_")) {
      const bare = raw.slice(4);
      cands.add(bare);
      cands.add(bare.replace(/_/g, "-"));
    } else {
      cands.add(`tnt_${raw.replace(/-/g, "_")}`);
    }
  }
  if (cands.size === 0) return false;
  const wantNorm = want.replace(/-/g, "_");
  if (cands.has(want) || cands.has(wantNorm)) return true;
  if (wantNorm.startsWith("tnt_") && cands.has(wantNorm.slice(4))) return true;
  if (!wantNorm.startsWith("tnt_") && cands.has(`tnt_${wantNorm}`)) return true;
  if (isPlatformAdmin && PLATFORM_HOME_TENANTS.has(tid) && PLATFORM_HOME_TENANTS.has(wantNorm)) {
    return true;
  }
  return false;
}

/** An auth.json profile endpoint is Aitherium's only when it is https on aitherium.com. */
function isAitheriumEndpoint(raw) {
  try {
    const u = new URL(String(raw || ""));
    const h = u.hostname.toLowerCase();
    return u.protocol === "https:" && (h === "aitherium.com" || h.endsWith(".aitherium.com"));
  } catch {
    return false;
  }
}

function profileTenantInfo(name, profile) {
  const user = profile && typeof profile.user === "object" && profile.user ? profile.user : {};
  let tenantId = normalizeTenant(profile?.tenant_id || user.tenant_id || "");
  let tenantSlug = normalizeTenant(profile?.tenant_slug || user.tenant_slug || "");
  if (!tenantId && !tenantSlug && typeof name === "string" && name.includes("::")) {
    const suffix = normalizeTenant(name.split("::").slice(1).join("::"));
    if (suffix) {
      if (suffix.startsWith("tnt_")) tenantId = suffix;
      else tenantSlug = suffix;
    }
  }
  const roles = Array.isArray(user.roles) ? user.roles.map((r) => normalizeTenant(r)) : [];
  const tier = normalizeTenant(profile?.account_tier || user.account_tier || "");
  const isPlatformAdmin = tier === "platform_admin"
    || roles.includes("super_admin")
    || roles.includes("platform_admin");
  return { tenantId, tenantSlug, isPlatformAdmin };
}

/**
 * All usable Aitherium tokens in an auth.json text in priority order.
 * Skips: the `local` profile, non-Aitherium endpoints, expired tokens, and
 * (when `expectedTenant` is provided) any profile belonging to a different tenant
 * (fail closed — never cross-tenant).
 */
function pickAuthStoreTokens(text, { now = Date.now(), expectedTenant = "" } = {}) {
  let store;
  try {
    store = JSON.parse(String(text || ""));
  } catch {
    return [];
  }
  const profiles = store && typeof store.profiles === "object" && store.profiles ? store.profiles : {};
  const wantTenant = normalizeTenant(expectedTenant);
  const allNames = Object.keys(profiles);
  const order = [];
  // When targeting a specific tenant, prefer explicit `<host>::<tenant>` keys first.
  if (wantTenant) {
    for (const name of allNames) {
      if (name.includes("::")) {
        const info = profileTenantInfo(name, profiles[name]);
        if (tenantMatches(wantTenant, info.tenantId, info.tenantSlug, { isPlatformAdmin: info.isPlatformAdmin })) {
          order.push(name);
        }
      }
    }
  }
  for (const name of [store.active_profile, ...PROFILE_ORDER, ...allNames]) {
    if (typeof name === "string" && name && !order.includes(name)) order.push(name);
  }
  const out = [];
  const seenTokens = new Set();
  for (const name of order) {
    if (name === "local") continue;
    const p = profiles[name];
    if (!p || typeof p !== "object") continue;
    const token = typeof p.access_token === "string" ? p.access_token.trim() : "";
    if (!token || seenTokens.has(token) || !isAitheriumEndpoint(p.endpoint)) continue;
    const exp = Date.parse(p.expires_at || "");
    if (Number.isFinite(exp) && exp - now < EXPIRY_SKEW_MS) continue;
    const info = profileTenantInfo(name, p);
    if (wantTenant) {
      // Fail closed when a profile carries no matching tenant or a foreign tenant.
      if (!tenantMatches(wantTenant, info.tenantId, info.tenantSlug, { isPlatformAdmin: info.isPlatformAdmin })) {
        continue;
      }
    }
    seenTokens.add(token);
    const user = p.user && typeof p.user === "object" ? p.user : {};
    out.push({
      token,
      profile: name,
      username: String(user.username || ""),
      tenantId: info.tenantId,
      tenantSlug: info.tenantSlug,
      expiresAt: Number.isFinite(exp) ? exp : null,
    });
  }
  return out;
}

/**
 * The best usable Aitherium token in an auth.json text, or null.
 * Skips: the `local` profile (a loopback gateway key, not an Identity session), any
 * profile whose endpoint is not Aitherium's, any token at or near expiry, and any
 * profile whose tenant conflicts with `expectedTenant`.
 */
function pickAuthStoreToken(text, { now = Date.now(), expectedTenant = "" } = {}) {
  return pickAuthStoreTokens(text, { now, expectedTenant })[0] || null;
}

function authStorePath(homeDir = os.homedir()) {
  return path.join(homeDir, ".aither", "auth.json");
}

function readAuthStoreTokens({ homeDir = os.homedir(), fsImpl = fs, now = Date.now(), expectedTenant = "" } = {}) {
  try {
    return pickAuthStoreTokens(fsImpl.readFileSync(authStorePath(homeDir), "utf8"), { now, expectedTenant });
  } catch {
    return [];
  }
}

function readAuthStoreToken({ homeDir = os.homedir(), fsImpl = fs, now = Date.now(), expectedTenant = "" } = {}) {
  return readAuthStoreTokens({ homeDir, fsImpl, now, expectedTenant })[0] || null;
}

/**
 * Ask Identity whether a token is a live session.
 * valid = 200 with a user · invalid = 401/403 (revoked, expired, unknown) ·
 * unknown = anything else, offline included -- an unreachable IdP must never sign
 * the owner OUT of a window that works.
 */
async function checkToken(token, { idp = oidc.DEFAULT_IDP, fetchImpl = globalThis.fetch, timeoutMs = CHECK_TIMEOUT_MS } = {}) {
  if (!token) return { state: "invalid", username: "" };
  let base;
  try {
    base = oidc.checkIdp(idp);
  } catch {
    return { state: "unknown", username: "" };
  }
  const ctl = typeof AbortController === "function" ? new AbortController() : null;
  const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
  try {
    const res = await fetchImpl(`${base}/auth/me`, {
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/json",
        "User-Agent": "AitherDesk/1.0",
      },
      signal: ctl ? ctl.signal : undefined,
    });
    if (res.status === 401 || res.status === 403) return { state: "invalid", username: "" };
    if (res.status !== 200) return { state: "unknown", username: "" };
    let body = {};
    try {
      body = await res.json();
    } catch {
      body = {};
    }
    // The tenant fields only (desk-tenant-auto.cjs finds the workspace host from them).
    const identity = tenantAuto.tenantIdentity(body);
    const roles = Array.isArray(body && body.roles) ? body.roles.map((r) => normalizeTenant(r)) : [];
    const isPlatformAdmin = normalizeTenant(body && body.account_tier) === "platform_admin"
      || roles.includes("super_admin")
      || roles.includes("platform_admin");
    return {
      state: "valid", username: String((body && (body.username || body.preferred_username)) || ""),
      ...(identity ? { identity } : {}),
      ...(isPlatformAdmin ? { isPlatformAdmin: true } : {}),
    };
  } catch {
    return { state: "unknown", username: "" };
  } finally {
    if (timer) clearTimeout(timer);
  }
}

function verdictMatchesExpectedTenant(verdict, expectedTenant) {
  const want = normalizeTenant(expectedTenant);
  if (!want) return true;
  if (!verdict || verdict.state !== "valid") return false;
  const id = verdict.identity || {};
  return tenantMatches(want, id.tenantId || "", id.tenantSlug || "", {
    isPlatformAdmin: Boolean(verdict.isPlatformAdmin),
  });
}

/**
 * Decide what the partition cookie should be.
 *
 *   cookieToken     the aither_auth_token value the partition holds now ("" if none)
 *   authStore()     => pickAuthStoreToken result | null (single-profile test seam)
 *   authStores()    => pickAuthStoreTokens result[] (multi-profile iteration)
 *   vault()         => Promise<string>  the owner box's vault token ("" if none)
 *   check(token)    => Promise<{state, username, identity?, isPlatformAdmin?}>
 *   expectedTenant  optional tenant slug/id (fail closed: refuses cross-tenant tokens)
 *
 * Resolves { action: "keep"|"set"|"clear"|"none", token?, source, username, state }.
 */
async function resolveSession({
  cookieToken = "",
  authStore = () => null,
  authStores = null,
  vault = async () => "",
  check,
  expectedTenant = "",
}) {
  const wantTenant = normalizeTenant(expectedTenant);
  let cookieDead = false;
  const tried = new Set();
  if (cookieToken) {
    tried.add(cookieToken);
    const v = await check(cookieToken);
    if (v.state !== "invalid" && (!wantTenant || verdictMatchesExpectedTenant(v, wantTenant))) {
      return { action: "keep", source: "cookie", username: v.username, state: v.state, identity: v.identity || null };
    }
    if (v.state === "invalid") cookieDead = true;
  }
  const candidates = [];
  if (typeof authStores === "function") {
    const list = authStores();
    if (Array.isArray(list)) candidates.push(...list);
  }
  if (candidates.length === 0 && typeof authStore === "function") {
    const one = authStore();
    if (one) candidates.push(one);
  }
  for (const stored of candidates) {
    if (!stored || !stored.token || tried.has(stored.token)) continue;
    tried.add(stored.token);
    const v = await check(stored.token);
    if (v.state !== "invalid" && (!wantTenant || verdictMatchesExpectedTenant(v, wantTenant))) {
      return {
        action: "set", token: stored.token, source: `auth.json:${stored.profile}`,
        username: v.username || stored.username, state: v.state, expiresAt: stored.expiresAt,
        identity: v.identity || null,
      };
    }
  }
  let vaultToken;
  try {
    vaultToken = String((await vault()) || "").trim();
  } catch {
    vaultToken = "";
  }
  if (vaultToken && !tried.has(vaultToken)) {
    const v = await check(vaultToken);
    if (v.state !== "invalid" && (!wantTenant || verdictMatchesExpectedTenant(v, wantTenant))) {
      return {
        action: "set", token: vaultToken, source: "vault", username: v.username, state: v.state,
        identity: v.identity || null,
      };
    }
  }
  return { action: cookieDead ? "clear" : "none", source: "", username: "", state: "signed-out" };
}

/** The Electron cookies.set() details for a token (canonical Veil contract). */
function cookieDetails(token, { now = Date.now(), expiresAt = null, targetUrl = "" } = {}) {
  const cap = Math.floor(now / 1000) + COOKIE_MAX_AGE_S;
  const exp = Number.isFinite(expiresAt) && expiresAt ? Math.min(cap, Math.floor(expiresAt / 1000)) : cap;
  const tenantSlug = expectedTenantForUrl(targetUrl);
  if (tenantSlug) {
    // Customer tenant host (e.g. https://garg.aitherium.com): keep host-scoped so a
    // tenant session never overwrites the wildcard `.aitherium.com` platform cookie.
    const u = new URL(String(targetUrl));
    return {
      url: u.origin,
      name: COOKIE_NAME,
      value: token,
      path: "/",
      secure: true,
      httpOnly: false,
      sameSite: "lax",
      expirationDate: exp,
    };
  }
  return {
    url: "https://aitherium.com",
    name: COOKIE_NAME,
    value: token,
    domain: COOKIE_DOMAIN,
    path: "/",
    secure: true,
    // Veil's contract is httpOnly FALSE: the shell's client code reads this cookie
    // (lib/auth-cookie.ts). An httpOnly copy is a second variant the shell cannot see.
    httpOnly: false,
    sameSite: "lax",
    // Without an expiry Electron keeps a SESSION cookie that dies with the app, and
    // the next launch starts signed-out again.
    expirationDate: exp,
  };
}

/**
 * "Sign in…": the system browser, the desk's own OIDC client, this machine's desk
 * session, auth.json. Resolves { token, username, expiresAt, via } -- the token for
 * the caller's cookie only.
 *
 * deps: openExternal(url) (required), fetchImpl, idp, hostname, homeDir, fsImpl,
 * plus the desk-oidc test seams (ports, createServer, sleep, now, loopbackTimeoutMs),
 * and `writeAuth(tokenBody)` to override the auth.json writer.
 */
async function signInWithBrowser(deps = {}) {
  const d = {
    idp: oidc.DEFAULT_IDP, fetchImpl: globalThis.fetch, hostname: os.hostname(),
    homeDir: os.homedir(), fsImpl: fs, ...deps,
  };
  if (typeof d.openExternal !== "function") throw new TypeError("openExternal is required");
  const common = { idp: d.idp, openExternal: d.openExternal, fetchImpl: d.fetchImpl };
  const host = String(d.hostname || "this-pc").split(".")[0].slice(0, 40);
  let got;
  try {
    got = await oidc.signInLoopback({
      ...common, ports: d.ports, timeoutMs: d.loopbackTimeoutMs, createServer: d.createServer,
    });
  } catch (e) {
    if (!(e instanceof oidc.SignInError) || !["ports_busy", "timeout"].includes(e.code)) throw e;
    got = await oidc.signInDevice({ ...common, hostname: host, sleep: d.sleep, now: d.now });
  }
  let body;
  try {
    body = await oidc.mintMachineSession({
      ...common, accessToken: got.accessToken, clientName: `desk@${host}`, sleep: d.sleep, now: d.now,
    });
  } finally {
    got.accessToken = null;
  }
  const write = d.writeAuth || ((tokenBody) => writeAuthStore(tokenBody, d));
  await write(body);
  const user = body.user || {};
  const exp = Date.parse(body.expires_at || "");
  return {
    token: body.access_token,
    username: String(user.username || (got.claims && got.claims.preferred_username) || ""),
    expiresAt: Number.isFinite(exp) ? exp : null,
    via: got.via,
  };
}

/** Atomic auth.json write in the SAME shape "Set up Aither" writes (setup-wizard.cjs). */
function writeAuthStore(tokenBody, { homeDir = os.homedir(), fsImpl = fs, idp = oidc.DEFAULT_IDP } = {}) {
  // Lazy: setup-wizard pulls in the awnix provisioner, which a desk that never signs
  // in has no reason to load.
  const { mergeAuthStore } = require("./setup-wizard.cjs");
  const file = authStorePath(homeDir);
  fsImpl.mkdirSync(path.dirname(file), { recursive: true });
  let existing = "";
  try {
    existing = fsImpl.readFileSync(file, "utf8");
  } catch {
    /* first login on this machine */
  }
  const tmp = `${file}.desk.tmp`;
  fsImpl.writeFileSync(tmp, mergeAuthStore(existing, tokenBody, idp), { encoding: "utf8", mode: 0o600 });
  fsImpl.renameSync(tmp, file);
  return file;
}

/** One line for a menu row: who the windows are signed in as. */
function accountLine(account) {
  if (!account || account.state === "signed-out" || !account.signedIn) return "Not signed in";
  return account.username ? `Signed in as ${account.username}` : "Signed in";
}

module.exports = {
  COOKIE_NAME, COOKIE_DOMAIN, COOKIE_MAX_AGE_S, EXPIRY_SKEW_MS, PROFILE_ORDER,
  HOSTED_APP_PARTITION, WEB_APP_PARTITION,
  FIRST_PARTY_PLATFORM_HOSTS, PLATFORM_HOME_TENANTS,
  isAitheriumHostedUrl, isAitheriumLoginUrl, isFirstVisitReturnBounce,
  SEED_DESK_CONSENT_JS, partitionForAppUrl, resolveAuthUserLabel, mintExternalHandoffUrl,
  normalizeTenant, expectedTenantForUrl, tenantMatches,
  isAitheriumEndpoint, pickAuthStoreToken, pickAuthStoreTokens, authStorePath,
  readAuthStoreToken, readAuthStoreTokens, checkToken,
  resolveSession, cookieDetails, signInWithBrowser, writeAuthStore, accountLine,
};
