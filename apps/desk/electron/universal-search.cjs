"use strict";

/**
 * universal-search.cjs -- the desk's Start-search replacement (owner, 2026-11-01:
 * Windows' own utilities are bad). ONE box (Alt+Space, or the "This PC" mode of
 * aither://search), ranked groups, five rows each with "+N more":
 *
 *   osapps       AitherOS apps: the command-registry rows that OPEN an Aither app
 *                (every `osApp` row -- Sprite, Academy, Spaces, Image Studio -- and the
 *                desk's own app windows: Strata storage, Files, Notebooks, Fleet).
 *                Their own labelled group, ranked ahead of a host app of the same
 *                name; run through the same action runner as a desk action.
 *   apps         the HOST OS apps ("Apps on this PC"). Start-menu shortcuts (.lnk / .url / .appref-ms) under %AppData% and
 *                %ProgramData% Microsoft\Windows\Start Menu\Programs. Launched by
 *                main with shell.openPath -- the shortcut, never its target string.
 *                Plus Store/packaged apps (Get-StartApps), which have no shortcut;
 *                those launch as explorer.exe shell:AppsFolder\<AppID>.
 *   actions      the desk's own commands (command-registry.cjs paletteRows, read only).
 *   files        the Windows Search index over OLE DB (Search.CollatorDSO, SYSTEMINDEX)
 *                through Windows PowerShell; when the index does not answer, a BOUNDED
 *                walk of the Files page's roots (files-access.cjs).
 *   screenshots  the snipping tool's own folder (snip-capture.cjs screenshotDir).
 *   clipboard    a provider slot: clipboard-sync.cjs mirrors to Strata and keeps no
 *                local history, so a history ring is offered (createClipHistory) for
 *                main to feed; the clipboard as it is right now is read through an
 *                injected reader. Credential-shaped text is never listed.
 *   agents       agents, tools, skills, packs, lanes -- search-client.cjs discover
 *                (`adk discover query`), the same caller the search page uses.
 *
 * THE PROVIDER REGISTRY is the extension point: register({id, label, priority,
 * fast, search}) -> unregister. A provider that throws, times out or answers
 * {ok:false, reason} costs only its own group: the run still answers, and the
 * failure comes back as an `errors` row the page renders "<count> <thing> -- <remedy>".
 *
 * 🚩 SQL. Windows Search's OLE DB provider takes no bound parameters, so the term is
 * escaped HERE (single quotes doubled, LIKE wildcards bracketed, control characters
 * dropped) and the finished statement reaches PowerShell through an ENVIRONMENT
 * variable, never the command line: the script is a constant and the user's text
 * crosses no shell or PowerShell parser. windowsSearchSql() is pure so the test can
 * prove an injection attempt stays one literal.
 *
 * Electron-free: fs, execFile, the platform and the clock are injected, so
 * universal-search.test.cjs runs it under `node --test`. Same contract as every desk
 * module: {ok:false, reason}, never a throw across the bridge.
 */

const fs = require("node:fs");
const path = require("node:path");
const { createHash } = require("node:crypto");

const MAX_TERM = 200;
const SHOW = 5;
const SHORTCUT_EXT = /\.(lnk|url|appref-ms)$/i;
const SHORTCUT_NOISE = /\b(uninstall|uninst|readme|release notes|license)\b/i;
const APP_CACHE_MS = 2 * 60_000;
const PROVIDER_TIMEOUT_MS = Object.freeze({ fast: 3_000, slow: 16_000 });
// Measured 2026-11-01 on the owner's loaded host: 13-20 s for TOP 50 (a bare
// powershell.exe start alone is ~3 s). The files group runs in the "all" phase, so
// apps / actions paint first; past this bound the bounded walk answers instead.
const WSEARCH_TIMEOUT_MS = 10_000;
const WALK_LIMITS = Object.freeze({ maxDepth: 4, maxEntries: 4_000, maxMs: 2_500 });
const WALK_SKIP = /^(\.|node_modules$|\$recycle\.bin$|appdata$|system volume information$|__pycache__$)/i;
const WSEARCH_ENV = "AWDESK_WSEARCH_SQL";
const DEFAULT_NEXUS_URL = "http://127.0.0.1:8225";
const DEFAULT_MAIL_URL = "http://127.0.0.1:8205";
const MEMORY_TIMEOUT_MS = 2_000;
const GRAPH_TIMEOUT_MS = 2_500;
const PROTON_TIMEOUT_MS = 1_800;
const DEFAULT_BREAKGLASS_VAULT = "Aither-Breakglass";

/** The groups in their tie-break order (lower first when two groups score alike). */
const GROUPS = Object.freeze([
  // `boost` lifts a GROUP's place (never an item's score) the way Start does: an app
  // or desk action matching a word leads a file matching a prefix.
  // AitherOS apps vs host OS apps (owner 2026-11-13): two labelled groups. On a name
  // tie the AitherOS app leads -- a higher boost, and the earlier priority.
  Object.freeze({ id: "osapps", label: "AitherOS apps", priority: -1, boost: 30 }),
  Object.freeze({ id: "apps", label: "Apps on this PC", priority: 0, boost: 25 }),
  Object.freeze({ id: "actions", label: "Desk actions", priority: 1, boost: 15 }),
  Object.freeze({ id: "files", label: "Files", priority: 2 }),
  Object.freeze({ id: "screenshots", label: "Screenshots", priority: 3 }),
  Object.freeze({ id: "clipboard", label: "Clipboard", priority: 4 }),
  Object.freeze({ id: "agents", label: "Agents, tools & skills", priority: 5 }),
  Object.freeze({ id: "memory", label: "Memory & Brain", priority: 6 }),
  Object.freeze({ id: "graph", label: "Code Graph", priority: 7 }),
  Object.freeze({ id: "proton", label: "Proton Suite", priority: 8 }),
  Object.freeze({ id: "backends", label: "Inference Backends", priority: 9 }),
]);

const ROUTING_MODE_LABELS = Object.freeze({
  local_only: "Local Only ($0)",
  local_first: "Local First",
  hybrid_fusion: "Hybrid Fusion",
  cloud_primary: "Cloud Primary",
});

/** Static inference backend & routing-mode quick actions surfaced in Alt+Space. */
const BACKEND_ROUTING_ACTIONS = Object.freeze([
  Object.freeze({ id: "local_only", title: "Routing Mode: Local Only ($0)", subtitle: "Enforce 100% local sovereign inference (AITHER_OFFLINE=1)", target: "backend:mode:local_only", keywords: "backend routing mode local only offline sovereign zero cost" }),
  Object.freeze({ id: "local_first", title: "Routing Mode: Local First", subtitle: "Prefer local awzeal/AitherCore, fall back to configured peer/cloud", target: "backend:mode:local_first", keywords: "backend routing mode local first fallback" }),
  Object.freeze({ id: "hybrid_fusion", title: "Routing Mode: Hybrid Fusion", subtitle: "Combine local $0 models with cloud/BYOK frontier escalation", target: "backend:mode:hybrid_fusion", keywords: "backend routing mode hybrid fusion local cloud" }),
  Object.freeze({ id: "cloud_primary", title: "Routing Mode: Cloud Primary", subtitle: "Route inference primarily to configured cloud/BYOK backend", target: "backend:mode:cloud_primary", keywords: "backend routing mode cloud primary byok remote" }),
]);

const BACKEND_SWITCH_PRESETS = Object.freeze([
  Object.freeze({ id: "awzeal-local", label: "awzeal Local (AitherCore)", kind: "local", subtitle: "Local $0 · awzeal / AitherCore (:10000/v1)", keywords: "backend switch local awzeal aithercore 10000 sovereign llm" }),
  Object.freeze({ id: "aither-router", label: "AitherRouter (:8150)", kind: "local", subtitle: "Local $0 · AitherRouter (:8150/v1)", keywords: "backend switch local aither router 8150 llm" }),
  Object.freeze({ id: "ollama", label: "Ollama Local", kind: "local", subtitle: "Local $0 · Ollama (:11434/v1)", keywords: "backend switch local ollama 11434 llm" }),
  Object.freeze({ id: "proton-lumo", label: "Proton Lumo", kind: "cloud", subtitle: "Sovereign Privacy AI · Proton Lumo", keywords: "backend switch proton lumo private cloud ai" }),
  Object.freeze({ id: "aitherium-cloud", label: "Aitherium Cloud", kind: "cloud", subtitle: "Managed Cloud · Aitherium Cloud", keywords: "backend switch aitherium cloud managed llm" }),
  Object.freeze({ id: "deepseek", label: "DeepSeek (BYOK)", kind: "cloud", subtitle: "BYOK Cloud · DeepSeek API", keywords: "backend switch deepseek byok cloud llm" }),
  Object.freeze({ id: "anthropic", label: "Anthropic (BYOK)", kind: "cloud", subtitle: "BYOK Cloud · Anthropic Claude API", keywords: "backend switch anthropic claude byok cloud llm" }),
  Object.freeze({ id: "openai", label: "OpenAI (BYOK)", kind: "cloud", subtitle: "BYOK Cloud · OpenAI API", keywords: "backend switch openai gpt byok cloud llm" }),
  Object.freeze({ id: "gemini", label: "Gemini (BYOK)", kind: "cloud", subtitle: "BYOK Cloud · Google Gemini API", keywords: "backend switch gemini google byok cloud llm" }),
  Object.freeze({ id: "openrouter", label: "OpenRouter (BYOK)", kind: "cloud", subtitle: "BYOK Cloud · OpenRouter API", keywords: "backend switch openrouter byok cloud llm" }),
  Object.freeze({ id: "moonshot", label: "Moonshot (BYOK)", kind: "cloud", subtitle: "BYOK Cloud · Moonshot Kimi API", keywords: "backend switch moonshot kimi byok cloud llm" }),
]);

/** Static Proton Suite sovereign app & service actions surfaced in Alt+Space. */
const PROTON_ACTIONS = Object.freeze([
  Object.freeze({ title: "Proton Mail", subtitle: "Proton Suite · Sovereign E2E email client (awnix-proton-mail)", target: "proton:app:mail", keywords: "proton mail email inbox message bridge" }),
  Object.freeze({ title: "AitherMail", subtitle: "Proton Suite · Local mail hub & Proton Bridge (:8205)", target: "proton:service:aithermail", keywords: "aithermail mail bridge imap smtp inbox" }),
  Object.freeze({ title: "Proton Pass", subtitle: "Proton Suite · Zero-knowledge vault manager (SoD enforced)", target: "proton:app:pass", keywords: "proton pass vault password manager sod" }),
  Object.freeze({ title: "Proton Drive Escrow", subtitle: "Proton Suite · Encrypted Drive & RKE004/SK004 key escrow", target: "proton:app:drive", keywords: "proton drive escrow rke004 sk004 backup files" }),
  Object.freeze({ title: "Proton Calendar", subtitle: "Proton Suite · Encrypted schedule & calendar", target: "proton:app:calendar", keywords: "proton calendar schedule events" }),
  Object.freeze({ title: "Proton VPN", subtitle: "Proton Suite · Sovereign WireGuard VPN tunnel", target: "proton:app:vpn", keywords: "proton vpn wireguard privacy tunnel" }),
  Object.freeze({ title: "Proton Lumo", subtitle: "Proton Suite · Private zero-log AI assistant", target: "proton:app:lumo", keywords: "proton lumo ai private assistant" }),
]);

/** What the host OS's apps are called on a row ("Windows app · Accessories"). */
function hostAppLabel(platform = process.platform) {
  return platform === "win32" ? "Windows app" : platform === "darwin" ? "Mac app" : "Linux app";
}

/**
 * The kinds a discover card becomes, by its domain. Each row says which it is (the
 * badge on the right), and every one of them goes to chat the same way (DISCOVER_KINDS).
 */
const DISCOVER_KIND = Object.freeze({ agents: "agent", tools: "tool", skills: "skill", packs: "pack", lanes: "lane" });
const DISCOVER_KINDS = Object.freeze(new Set(Object.values(DISCOVER_KIND)));

/** The term as a search: control characters to spaces, trimmed, capped. */
function cleanTerm(text) {
  // eslint-disable-next-line no-control-regex
  return String(text == null ? "" : text).replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim().slice(0, MAX_TERM);
}

function norm(text) {
  return String(text || "").toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "");
}

/**
 * How well `text` answers `query`, 0..100. Exact 100, prefix 80, a word starting
 * with the query 60, a substring 40, every typed word present 30, the letters in
 * order (initials: "vsc" -> "Visual Studio Code") 15, else 0.
 *
 * @param {string} text
 * @param {string} query
 * @returns {number}
 */
function matchScore(text, query) {
  const t = norm(text).trim();
  const q = norm(cleanTerm(query));
  if (!t || !q) return 0;
  if (t === q) return 100;
  if (t.startsWith(q)) return 80;
  const words = t.split(/[^a-z0-9]+/).filter(Boolean);
  if (words.some((w) => w.startsWith(q))) return 60;
  if (t.includes(q)) return 40;
  const parts = q.split(/\s+/).filter(Boolean);
  if (parts.length > 1 && parts.every((p) => t.includes(p))) return 30;
  const initials = words.map((w) => w[0]).join("");
  if (q.length >= 2 && initials.startsWith(q.replace(/\s+/g, ""))) return 20;
  // Letters in order, but anchored on a word that starts with the first typed
  // letter: "ntpd" finds "Notepad", "code" does not find "Inference ops widget".
  const from = words.findIndex((w) => w[0] === q[0]);
  if (q.length < 3 || from < 0) return 0;
  let i = 0;
  for (const ch of words.slice(from).join(" ")) if (ch === q[i]) i += 1;
  return i === q.length ? 15 : 0;
}

/** A stable opaque key for an item: the renderer launches BY KEY, never by path. */
function itemKey(kind, target) {
  return createHash("sha1").update(`${kind}\u0000${target}`).digest("hex").slice(0, 16);
}

/**
 * One provider's rows -> ranked items. A row: {title, subtitle?, kind, target, score?}.
 * The score is the better of the title's match and the provider's own (a semantic
 * hit from adk discover, or a file the index matched by its body). Zero is dropped.
 */
function rankItems(rows, query, group) {
  const out = [];
  const seen = new Set();
  for (const r of Array.isArray(rows) ? rows : []) {
    if (!r || !r.title || r.target == null) continue;
    const kind = String(r.kind || group);
    const target = String(r.target);
    const key = itemKey(kind, target);
    if (seen.has(key)) continue;
    seen.add(key);
    const own = Number.isFinite(Number(r.score)) ? Math.max(0, Math.min(100, Number(r.score))) : 0;
    const score = Math.max(matchScore(r.title, query), own);
    if (score <= 0) continue;
    out.push({ key, group, kind, title: clipLabel(r.title, 200), subtitle: String(r.subtitle || "").slice(0, 300),
      target, score, own });
  }
  // Ties go to the provider's own order (newest screenshot, best discover card), then
  // the shorter title, then alphabetical.
  out.sort((a, b) => b.score - a.score || b.own - a.own || a.title.length - b.title.length || a.title.localeCompare(b.title));
  for (const it of out) delete it.own;
  return out;
}

/**
 * Merge every provider's ranked items into the page's groups. Groups order by their
 * best item, then GROUPS priority; an empty group is absent. Every item is RETAINED
 * (the page caps at five and reveals the rest on "+N more"); `total` is the real count.
 */
function mergeGroups(byGroup, providers = GROUPS) {
  const meta = new Map(providers.map((p) => [p.id, p]));
  const groups = [];
  for (const [id, items] of Object.entries(byGroup || {})) {
    if (!Array.isArray(items) || !items.length) continue;
    const m = meta.get(id) || { id, label: id, priority: 99 };
    const known = GROUPS.find((g) => g.id === id) || {};
    const boost = Number(m.boost != null ? m.boost : known.boost) || 0;
    groups.push({ id, label: m.label, priority: Number(m.priority) || 0, top: items[0].score + boost, total: items.length, items });
  }
  groups.sort((a, b) => b.top - a.top || a.priority - b.priority);
  return groups;
}

/**
 * {shown, more, total}: the five a list shows and how many "+N more" reveals. Never
 * drops data. Same contract as recorder-core.cjs capList (ux-shape law 4).
 */
function capList(items, cap = SHOW) {
  const list = Array.isArray(items) ? items : [];
  return { shown: list.slice(0, cap), more: Math.max(0, list.length - cap), total: list.length };
}

/** A label clipped at a word boundary with an ellipsis (ux-shape: truncation is never silent). */
function clipLabel(text, max = 120) {
  const t = String(text || "").replace(/\s+/g, " ").trim();
  if (t.length <= max) return t;
  const cut = t.slice(0, max - 1);
  const space = cut.lastIndexOf(" ");
  return `${space > max / 2 ? cut.slice(0, space) : cut}…`;
}

/** The status line's error sentence: "<count> <thing> -- <remedy>". */
function errorLine(errors) {
  const list = Array.isArray(errors) ? errors : [];
  if (!list.length) return "";
  const n = list.length;
  const what = list.map((e) => `${e.label}: ${e.reason}`).join("; ");
  return `${n} source${n === 1 ? "" : "s"} down — ${what}`;
}

// ── the registry ─────────────────────────────────────────────────────────────

/**
 * Providers by id. register() replaces a same-id provider (a reload must not stack
 * two clipboard groups) and returns its unregister.
 */
function createProviderRegistry() {
  const providers = new Map();
  function register(provider) {
    const p = provider || {};
    const id = String(p.id || "");
    if (!/^[a-z][a-z0-9-]{0,31}$/.test(id)) throw new Error(`provider id ${JSON.stringify(id)} is not a lowercase slug`);
    if (typeof p.search !== "function") throw new Error(`provider ${id} has no search()`);
    const known = GROUPS.find((g) => g.id === id);
    const entry = Object.freeze({
      id, label: String(p.label || (known && known.label) || id),
      priority: Number.isFinite(Number(p.priority)) ? Number(p.priority) : (known ? known.priority : 50),
      fast: p.fast !== false, search: p.search,
    });
    providers.set(id, entry);
    return () => { if (providers.get(id) === entry) providers.delete(id); };
  }
  const list = () => [...providers.values()].sort((a, b) => a.priority - b.priority);
  return { register, list, has: (id) => providers.has(String(id)), get: (id) => providers.get(String(id)) || null };
}

/** The reason every provider answers when a newer query aborted its run. */
const SUPERSEDED = "superseded by a newer search";

/** True when `error` is what execFile / AbortController raise for an aborted signal. */
function isAbort(error) {
  return Boolean(error && (error.name === "AbortError" || error.code === "ABORT_ERR"));
}

/**
 * `promise`, or {ok:false, reason} when `ms` passes first, or {ok:false, reason:
 * SUPERSEDED} the moment `signal` aborts -- a superseded run stops WAITING at once
 * even when a provider ignores the signal.
 */
function withTimeout(promise, ms, what, signal = null) {
  let timer;
  let onAbort = null;
  const timeout = new Promise((resolve) => {
    timer = setTimeout(() => resolve({ ok: false, reason: `${what} took over ${Math.round(ms / 1000)} s` }), ms);
    if (signal) {
      onAbort = () => resolve({ ok: false, reason: SUPERSEDED });
      if (signal.aborted) onAbort();
      else signal.addEventListener("abort", onAbort, { once: true });
    }
  });
  return Promise.race([promise, timeout]).finally(() => {
    clearTimeout(timer);
    if (signal && onAbort) signal.removeEventListener("abort", onAbort);
  });
}

/**
 * Run the registry against one query.
 *
 * @param {ReturnType<typeof createProviderRegistry>} registry
 * @param {string} text
 * @param {{phase?: "fast"|"all", timeouts?: {fast: number, slow: number}, now?: () => number,
 *   signal?: AbortSignal, only?: string[], scope?: object}} [opts]
 *   `only` narrows the run to those provider ids (the launcher's `app`, `file`, `tool`,
 *   `skill`, `mem`, `web` words); `scope` reaches each provider as search(query,
 *   {scope}) so one that answers several kinds (agents) can keep only the asked one.
 *   `fast` runs only the providers that answer as the owner types (apps, actions,
 *   screenshots, clipboard); the page asks `fast` first, then `all`. `signal` reaches
 *   every provider as search(query, {signal}), so the slow ones (Windows Search's
 *   powershell.exe, `adk discover`) kill their child when a newer query supersedes
 *   this run (search-window.cjs aborts it).
 * @returns {Promise<{ok: true, query: string, phase: string, groups: object[], errors: object[], notes: object[],
 *   total: number, tookMs: number} | {ok: false, reason: string, superseded?: true}>}
 */
async function runProviders(registry, text, { phase = "all", timeouts = PROVIDER_TIMEOUT_MS, now = () => Date.now(),
  signal = null, only = null, scope = null } = {}) {
  const query = cleanTerm(text);
  if (!query) return { ok: false, reason: "type something to search for" };
  if (signal && signal.aborted) return { ok: false, reason: SUPERSEDED, superseded: true };
  const started = now();
  const wanted = Array.isArray(only) && only.length ? new Set(only.map(String)) : null;
  const chosen = registry.list().filter((p) => (phase !== "fast" || p.fast) && (!wanted || wanted.has(p.id)));
  const byGroup = {};
  const errors = [];
  const notes = [];
  await Promise.all(chosen.map(async (p) => {
    let answer;
    try {
      answer = await withTimeout(Promise.resolve().then(() => p.search(query, { signal, scope })),
        p.fast ? timeouts.fast : timeouts.slow, p.label, signal);
    } catch (error) {
      answer = { ok: false, reason: String((error && error.message) || error).slice(0, 200) };
    }
    if (Array.isArray(answer)) answer = { ok: true, items: answer };
    if (!answer || answer.ok === false) {
      errors.push({ group: p.id, label: p.label, reason: String((answer && answer.reason) || "no answer") });
      return;
    }
    if (answer.note) notes.push({ group: p.id, label: p.label, note: String(answer.note) });
    byGroup[p.id] = rankItems(answer.items, query, p.id);
  }));
  if (signal && signal.aborted) return { ok: false, reason: SUPERSEDED, superseded: true };
  const groups = mergeGroups(byGroup, chosen);
  errors.sort((a, b) => a.label.localeCompare(b.label));
  return { ok: true, query, phase, groups, errors, notes, total: groups.reduce((n, g) => n + g.total, 0), tookMs: now() - started };
}

// ── apps: the Start menu ─────────────────────────────────────────────────────

/** The two Start-menu Programs folders, the user's first (their copy of a name wins). */
function startMenuDirs(env = process.env) {
  const out = [];
  if (env.APPDATA) out.push(path.join(env.APPDATA, "Microsoft", "Windows", "Start Menu", "Programs"));
  const common = env.ProgramData || env.PROGRAMDATA || env.ALLUSERSPROFILE;
  if (common) out.push(path.join(common, "Microsoft", "Windows", "Start Menu", "Programs"));
  return out;
}

/**
 * Every shortcut under `dirs`, bounded (depth 6, 5,000 entries). One row per display
 * name; uninstallers and readmes are not apps. Never throws: an unreadable folder is
 * skipped.
 *
 * @param {string[]} dirs
 * @param {{fsImpl?: typeof fs, maxDepth?: number, maxEntries?: number}} [opts]
 * @returns {{name: string, path: string, folder: string}[]}
 */
function scanShortcuts(dirs, { fsImpl = fs, maxDepth = 6, maxEntries = 5_000 } = {}) {
  const out = [];
  const names = new Set();
  let visited = 0;
  const walk = (dir, depth, folder) => {
    if (depth > maxDepth || visited >= maxEntries) return;
    let entries;
    try { entries = fsImpl.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      if (++visited > maxEntries) return;
      const full = path.join(dir, e.name);
      if (e.isDirectory()) { walk(full, depth + 1, folder ? `${folder}\\${e.name}` : e.name); continue; }
      if (!e.isFile() || !SHORTCUT_EXT.test(e.name)) continue;
      const name = e.name.replace(SHORTCUT_EXT, "");
      if (!name || SHORTCUT_NOISE.test(name) || /^desktop\.ini$/i.test(e.name)) continue;
      const key = name.toLowerCase();
      if (names.has(key)) continue;
      names.add(key);
      out.push({ name, path: full, folder });
    }
  };
  for (const d of Array.isArray(dirs) ? dirs : []) walk(d, 0, "");
  return out.sort((a, b) => a.name.localeCompare(b.name));
}

// ── apps: Store / packaged apps (Get-StartApps) ─────────────────────────────
//
// Measured 2026-11-01 on the owner's box: "notepad" found NOTHING. Windows 11's
// Notepad, Calculator, Settings, Terminal and every Store app have no .lnk under the
// Start-menu folders -- they live only in shell:AppsFolder. Get-StartApps lists every
// Start entry with its AppID (2.4 s cold), so the list is loaded in the BACKGROUND,
// cached ten minutes, and merged under the shortcuts; the first keystroke never waits.

/** The launch target for an AppsFolder entry; search-window opens it via explorer.exe. */
const APPS_FOLDER_PREFIX = "shell:AppsFolder\\";
const START_APPS_CACHE_MS = 10 * 60_000;
// An AppID is a path-ish or PackageFamilyName!App token. Anything with a quote, a
// control character or a shell metacharacter is dropped: it reaches explorer.exe as ONE
// argv entry (no shell), and a strange id is not worth reasoning about.
const SAFE_APP_ID = /^[A-Za-z0-9{}()[\]._\-!\\: ~+,@']{1,300}$/;
const START_APPS_SCRIPT = "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress";

/** Get-StartApps JSON (an array, or ONE object when only one app) -> [{name, appId}]. */
function parseStartApps(text) {
  let data;
  try { data = JSON.parse(String(text || "").trim() || "[]"); } catch { return []; }
  const rows = Array.isArray(data) ? data : (data && typeof data === "object" ? [data] : []);
  const out = [];
  const seen = new Set();
  for (const r of rows) {
    const name = typeof r?.Name === "string" ? r.Name.trim() : "";
    const appId = typeof r?.AppID === "string" ? r.AppID.trim() : "";
    if (!name || !appId || !SAFE_APP_ID.test(appId) || SHORTCUT_NOISE.test(name)) continue;
    const key = name.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ name, appId });
  }
  return out;
}

/** Load the Start apps once; resolves [] (never rejects) off Windows or on any failure. */
function loadStartApps({ execFile = require("node:child_process").execFile, platform = process.platform,
  timeoutMs = 15_000 } = {}) {
  if (platform !== "win32") return Promise.resolve([]);
  return new Promise((resolve) => {
    try {
      execFile("powershell.exe", ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-EncodedCommand", encodedCommand(START_APPS_SCRIPT)],
      { timeout: timeoutMs, windowsHide: true, maxBuffer: 4 * 1024 * 1024 },
      (error, stdout) => resolve(error ? [] : parseStartApps(stdout)));
    } catch {
      resolve([]);
    }
  });
}

/**
 * The apps provider: Start-menu shortcuts (scan cached two minutes; a Start menu
 * changes on install) plus, when `startApps` is given, the AppsFolder entries no
 * shortcut already names. `startApps` is a () => Promise<[{name, appId}]> loader; it
 * is started at creation and refreshed in the background. A search awaits it ONLY
 * while it has never landed, and then for at most `firstWaitMs`: measured live
 * 2026-11-01, the first query after a desk restart missed Notepad because the
 * universal search is created by that query and the 2.4 s load had not landed.
 */
function appsProvider({ dirs = () => startMenuDirs(), fsImpl = fs, now = () => Date.now(), startApps = null,
  firstWaitMs = 2_000, platform = process.platform,
  exclusionRules = () => require("./search-exclusions.cjs").loadRules() } = {}) {
  // Every row says it is a HOST app, so it cannot be read as an AitherOS one.
  const host = hostAppLabel(platform);
  let cache = null;
  let at = 0;
  let packaged = [];
  let packagedAt = -Infinity;
  let loading = null;
  const refreshPackaged = () => {
    if (!startApps || loading || now() - packagedAt < START_APPS_CACHE_MS) return loading;
    loading = Promise.resolve()
      .then(() => startApps())
      .then((list) => { if (Array.isArray(list) && list.length) packaged = list; packagedAt = now(); })
      .catch(() => { packagedAt = now(); })
      .finally(() => { loading = null; });
    return loading;
  };
  refreshPackaged();
  return {
    id: "apps", fast: true,
    ready: () => loading || Promise.resolve(),
    search: async () => {
      if (!cache || now() - at > APP_CACHE_MS) { cache = scanShortcuts(dirs(), { fsImpl }); at = now(); }
      const pending = refreshPackaged();
      if (pending && packagedAt === -Infinity && firstWaitMs > 0) {
        let timer;
        await Promise.race([pending, new Promise((r) => { timer = setTimeout(r, firstWaitMs); })]);
        clearTimeout(timer);
      }
      // The subtitle is the Start-menu FOLDER until the exclusions have read it
      // (search-exclusions.cjs hides a game by its folder: "Steam"); only the rows
      // that survive are relabelled "<host> app · <folder>".
      const rows = cache.map((a) => ({ title: a.name, subtitle: a.folder || "Start menu", kind: "app", target: a.path }));
      const named = new Set(cache.map((a) => a.name.toLowerCase()));
      for (const p of packaged) {
        if (named.has(p.name.toLowerCase())) continue;
        rows.push({ title: p.name, subtitle: "App", kind: "app", target: `${APPS_FOLDER_PREFIX}${p.appId}` });
      }
      // Default exclusions (owner 2026-11-06: games and adult titles showed in the
      // launcher). Read per search so an edit to ~/.aither/search-exclusions.json
      // applies on the next keystroke, no restart. Safe defaults if the file is bad.
      // `!private` + Windows Hello / Touch ID opens a 5-minute reveal (private-reveal.cjs).
      const labelled = (list) => list.map((r) => ({ ...r, subtitle: r.subtitle === "App" ? host : `${host} · ${r.subtitle}` }));
      if (require("./private-reveal.cjs").sharedReveal().active()) return labelled(rows);
      return labelled(require("./search-exclusions.cjs").applyExclusions(rows, exclusionRules()).rows);
    },
  };
}

// ── files: Windows Search, else a bounded walk ───────────────────────────────

/** A T-SQL style string literal: wrapped in single quotes, every single quote doubled. */
function sqlString(text) {
  return `'${String(text).replace(/'/g, "''")}'`;
}

/** LIKE wildcards as literals (Windows Search honours [x] sets): %, _ and [ bracketed. */
function likeEscape(text) {
  return String(text).replace(/[[%_]/g, (c) => `[${c}]`);
}

/**
 * The SYSTEMINDEX statement for a file-name search. The term is the ONLY variable
 * part and it goes through cleanTerm -> likeEscape -> sqlString; the limit is an
 * integer clamped to 1..200.
 *
 * @param {string} term
 * @param {{limit?: number}} [opts]
 * @returns {string|null} null for an empty term
 */
function windowsSearchSql(term, { limit = 50 } = {}) {
  const q = cleanTerm(term);
  if (!q) return null;
  const n = Math.max(1, Math.min(200, Math.trunc(Number(limit)) || 50));
  // Measured 2026-11-01 on the owner's index: `LIKE '%term%'` is a full scan,
  // 8-16 s per query (and the 10 s bound then fell back to the walk). The name's
  // PREFIX (`LIKE 'term%'`, 1.1-2.0 s) OR a word inside it (`CONTAINS(...,
  // '"term*"')`, 0.7-0.9 s, the full-text index) answers what a person types.
  // CONTAINS takes a quoted phrase: double quotes are dropped from the term so it
  // stays ONE phrase, and the clause is only added when the term has a word char
  // (a punctuation-only phrase is a CONTAINS syntax error).
  const prefix = `System.FileName LIKE ${sqlString(`${likeEscape(q)}%`)}`;
  const phrase = q.replace(/"/g, " ").replace(/\s+/g, " ").trim();
  const where = /[\p{L}\p{N}]/u.test(phrase)
    ? `(${prefix} OR CONTAINS(System.FileName, ${sqlString(`"${phrase}*"`)}))`
    : prefix;
  return `SELECT TOP ${n} System.ItemPathDisplay, System.ItemNameDisplay, System.DateModified, System.Size `
    + `FROM SYSTEMINDEX WHERE SCOPE='file:' AND ${where} `
    + "ORDER BY System.DateModified DESC";
}

/**
 * The PowerShell half: a CONSTANT script that reads its statement from the
 * environment. Windows PowerShell 5.1 (powershell.exe) ships System.Data.OleDb;
 * PowerShell 7 does not, which is why this never picks pwsh.
 */
const WSEARCH_SCRIPT = [
  "$ErrorActionPreference = 'Stop'",
  "$ProgressPreference = 'SilentlyContinue'",
  "[Console]::OutputEncoding = [Text.Encoding]::UTF8",
  `$sql = $env:${WSEARCH_ENV}`,
  "$c = New-Object System.Data.OleDb.OleDbConnection \"Provider=Search.CollatorDSO;Extended Properties='Application=Windows';\"",
  "$c.Open()",
  "try {",
  "  $cmd = $c.CreateCommand(); $cmd.CommandText = $sql; $r = $cmd.ExecuteReader()",
  "  $rows = New-Object System.Collections.ArrayList",
  "  while ($r.Read()) {",
  "    $m = $null; if (-not $r.IsDBNull(2)) { $m = ([datetime]$r.GetValue(2)).ToString('o') }",
  "    $z = $null; if (-not $r.IsDBNull(3)) { $z = [int64]$r.GetValue(3) }",
  "    [void]$rows.Add([pscustomobject]@{ path = [string]$r.GetValue(0); name = [string]$r.GetValue(1); modified = $m; size = $z })",
  "  }",
  "  ConvertTo-Json -InputObject @($rows) -Compress -Depth 3",
  "} finally { $c.Close() }",
].join("\n");

/**
 * PowerShell's stderr as one line. A -EncodedCommand child writes CLIXML
 * ("#< CLIXML <Objs ...>") when stderr is a pipe; keep only the error strings.
 */
function readableStderr(stderr) {
  const text = String(stderr || "");
  const errors = [...text.matchAll(/<S S="Error">([^<]*)<\/S>/g)].map((m) => m[1]).join("");
  const plain = (errors || text.replace(/#< CLIXML/g, "").replace(/<[^>]+>/g, " "))
    .replace(/_x000D__x000A_/g, " ").replace(/\s+/g, " ").trim();
  return plain.slice(0, 200);
}

function encodedCommand(script) {
  return Buffer.from(script, "utf16le").toString("base64");
}

/**
 * Query the Windows Search index. {ok, items:[{path, name, modified, size}]} | {ok:false, reason}.
 *
 * @param {string} term
 * @param {{execFile?: Function, env?: object, limit?: number, timeoutMs?: number, signal?: AbortSignal}} [opts]
 *   `signal` goes to execFile, which kills powershell.exe when a newer query aborts it.
 */
function queryWindowsSearch(term, { execFile = require("node:child_process").execFile, env = process.env, limit = 50,
  timeoutMs = WSEARCH_TIMEOUT_MS, signal = null } = {}) {
  const sql = windowsSearchSql(term, { limit });
  if (!sql) return Promise.resolve({ ok: false, reason: "type something to search for" });
  if (signal && signal.aborted) return Promise.resolve({ ok: false, reason: SUPERSEDED });
  const opts = { timeout: timeoutMs, windowsHide: true, maxBuffer: 4 * 1024 * 1024, env: { ...env, [WSEARCH_ENV]: sql } };
  if (signal) opts.signal = signal;
  return new Promise((resolve) => {
    execFile("powershell.exe", ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encodedCommand(WSEARCH_SCRIPT)],
      opts,
      (error, stdout, stderr) => {
        if (error) {
          if (isAbort(error)) return resolve({ ok: false, reason: SUPERSEDED });
          const why = error.killed ? "Windows Search took too long"
            : readableStderr(stderr) || String(error.message || "").split("\n")[0] || "Windows Search failed";
          return resolve({ ok: false, reason: why.slice(0, 200) });
        }
        try {
          const text = String(stdout || "").trim();
          const parsed = text ? JSON.parse(text) : [];
          const rows = (Array.isArray(parsed) ? parsed : [parsed]).filter((r) => r && r.path);
          resolve({ ok: true, items: rows.map((r) => ({ path: String(r.path), name: String(r.name || path.basename(String(r.path))),
            modified: r.modified ? String(r.modified) : null, size: Number.isFinite(Number(r.size)) ? Number(r.size) : null })) });
        } catch (e) {
          resolve({ ok: false, reason: `Windows Search answered something unreadable: ${e.message}` });
        }
      });
  });
}

/**
 * A bounded breadth-first walk of `roots` for names containing `term`: depth 4,
 * 4,000 entries and 2.5 s in total, dot-folders / node_modules / AppData skipped.
 * `truncated` says the bound stopped it, so the page can say the list is partial.
 */
async function walkFiles(roots, term, { fsImpl = fs, limit = 50, maxDepth = WALK_LIMITS.maxDepth,
  maxEntries = WALK_LIMITS.maxEntries, maxMs = WALK_LIMITS.maxMs, now = () => Date.now() } = {}) {
  const q = norm(cleanTerm(term));
  if (!q) return { items: [], truncated: false };
  const deadline = now() + maxMs;
  const queue = (Array.isArray(roots) ? roots : []).map((r) => ({ dir: r, depth: 0 }));
  const items = [];
  const seen = new Set();
  let visited = 0;
  let truncated = false;
  while (queue.length) {
    if (visited >= maxEntries || now() > deadline || items.length >= limit) { truncated = true; break; }
    const { dir, depth } = queue.shift();
    let entries;
    try { entries = await fsImpl.promises.readdir(dir, { withFileTypes: true }); } catch { continue; }
    for (const e of entries) {
      visited += 1;
      const full = path.join(dir, e.name);
      if (norm(e.name).includes(q) && !seen.has(full.toLowerCase())) {
        seen.add(full.toLowerCase());
        items.push({ path: full, name: e.name, dir: e.isDirectory() });
        if (items.length >= limit) break;
      }
      if (e.isDirectory() && depth < maxDepth && !WALK_SKIP.test(e.name)) queue.push({ dir: full, depth: depth + 1 });
    }
  }
  return { items, truncated };
}

/** The files provider: the index first, the walk when the index does not answer. */
function filesProvider({ platform = process.platform, wsearch = (q) => queryWindowsSearch(q), roots = () => [],
  walk = (r, q) => walkFiles(r, q) } = {}) {
  const row = (f) => ({ title: f.name, subtitle: path.dirname(f.path), kind: "file", target: f.path, score: 40 });
  return {
    id: "files", fast: false,
    search: async (q, { signal = null } = {}) => {
      let why = platform === "win32" ? null : "Windows Search exists only on Windows";
      if (!why) {
        const r = await wsearch(q, { signal });
        // Superseded: no fallback walk for a query nobody is waiting on.
        if (signal && signal.aborted) return { ok: false, reason: SUPERSEDED };
        if (r && r.ok) return { ok: true, items: r.items.map(row) };
        why = (r && r.reason) || "Windows Search did not answer";
      }
      let dirs;
      try { dirs = (await roots()) || []; } catch { dirs = []; }
      if (!dirs.length) return { ok: false, reason: `${why} — add a folder on the Files page to search it` };
      const w = await walk(dirs, q);
      const n = dirs.length;
      return { ok: true, items: w.items.map(row),
        note: `${why} — walked ${n} Files folder${n === 1 ? "" : "s"}${w.truncated ? " (stopped at the bound; partial)" : ""}` };
    },
  };
}

/** The Files page's roots that exist (files-access.cjs), as absolute paths. */
function filesRoots(access = null) {
  try {
    const a = access || require("./files-access.cjs").createFilesAccess();
    return a.roots().roots.filter((r) => r.exists).map((r) => r.path);
  } catch {
    return [];
  }
}

// ── screenshots + clipboard ──────────────────────────────────────────────────

/**
 * The snipping tool's folder, newest first. A query naming the kind ("screenshot",
 * "snip") lists the latest; anything else matches the file name (its date).
 */
function screenshotsProvider({ dir = () => require("./snip-capture.cjs").screenshotDir(), fsImpl = fs, limit = 50,
  fallbackDir = () => require("./snip-capture.cjs").fallbackCaptureDir("Screenshots") } = {}) {
  return {
    id: "screenshots", fast: true,
    search: (q) => {
      // Both the Pictures folder and the fallback a Controlled-Folder-Access refusal
      // sends captures to (snip-capture.cjs writableDir).
      const files = [];
      const seen = new Set();
      for (const d of [dir(), fallbackDir && fallbackDir()].filter(Boolean)) {
        const key = path.resolve(d).toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        let names;
        try { names = fsImpl.readdirSync(d).filter((n) => /\.(png|jpe?g)$/i.test(n)); } catch { continue; }
        for (const n of names) files.push({ n, d });
      }
      files.sort((a, b) => (a.n < b.n ? 1 : a.n > b.n ? -1 : 0)); // "Screenshot YYYY-MM-DD HHMMSS": newest first
      const wantsAll = matchScore("screenshot", q) >= 60 || matchScore("snip", q) >= 60;
      // Asking for the kind lists the newest `limit`; any other term is matched on
      // the name, which rankItems scores (0 drops it).
      return files.slice(0, wantsAll ? limit : 2_000)
        // Newest first survives ranking: each older shot scores a hair lower.
        .map(({ n, d }, i) => ({ title: n.replace(/\.(png|jpe?g)$/i, ""), subtitle: path.basename(d), kind: "screenshot",
          target: path.join(d, n), score: wantsAll ? 50 - i / 1000 : 0 }));
    },
  };
}

/**
 * The clipboard's local history ring. clipboard-sync.cjs keeps none, so main feeds
 * this from the same reader (remember(text)); credential-shaped text is refused at
 * the door (clipboard-sync looksSecret), so a key never becomes a search row.
 */
function createClipHistory({ max = 50, looksSecret = (t) => require("./clipboard-sync.cjs").looksSecret(t),
  now = () => Date.now() } = {}) {
  const ring = [];
  function remember(text) {
    const t = String(text == null ? "" : text);
    if (!t.trim() || t.length > 64 * 1024) return false;
    let secret;
    try { secret = looksSecret(t); } catch { secret = true; }
    if (secret) return false;
    const at = ring.findIndex((r) => r.text === t);
    if (at >= 0) ring.splice(at, 1);
    ring.unshift({ text: t, at: now() });
    if (ring.length > max) ring.length = max;
    return true;
  }
  return { remember, entries: () => ring.map((r) => ({ ...r })), size: () => ring.length };
}

/** The clipboard provider: the history ring plus what is on the clipboard now. */
function clipboardProvider({ history = null, current = () => "", looksSecret = (t) => require("./clipboard-sync.cjs").looksSecret(t) } = {}) {
  const preview = (t) => clipLabel(t, 120);
  return {
    id: "clipboard", fast: true,
    search: (q) => {
      const rows = [];
      let now;
      try { now = String(current() || ""); } catch { now = ""; }
      let nowSecret;
      try { nowSecret = !now.trim() || looksSecret(now); } catch { nowSecret = true; }
      const qn = norm(q);
      if (!nowSecret) {
        rows.push({ title: preview(now), subtitle: "On the clipboard now", kind: "clip", target: now,
          score: norm(now).includes(qn) ? 45 : (matchScore("clipboard", q) >= 60 ? 45 : 0) });
      }
      for (const e of history ? history.entries() : []) {
        if (e.text === now) continue;
        rows.push({ title: preview(e.text), subtitle: "Copied earlier", kind: "clip", target: e.text,
          score: norm(e.text).includes(qn) ? 40 : (matchScore("clipboard", q) >= 60 ? 35 : 0) });
      }
      return rows;
    },
  };
}

// ── actions + agents ─────────────────────────────────────────────────────────

/** Is this palette row an AitherOS app (command-registry.cjs isAitherApp)? */
function registryIsApp(id) {
  const registry = require("./command-registry.cjs");
  return registry.isAitherApp(registry.byId(id));
}

/**
 * Desk commands (command-registry.cjs paletteRows). A command that prompts for text is
 * the palette's; a row that opens an AitherOS app is the osapps group's, not listed twice.
 */
function actionsProvider({ rows = () => require("./command-registry.cjs").paletteRows({}), isApp = registryIsApp } = {}) {
  return {
    id: "actions", fast: true,
    search: () => (rows() || []).filter((r) => r && r.id && !r.prompt && !isApp(r.id))
      .map((r) => ({ title: String(r.label), subtitle: "Desk action", kind: "action", target: String(r.id) })),
  };
}

/** "Sprite…" / "Files…  (Ctrl+Alt+F)" -> the app's NAME, so "sprite" is an exact match. */
function appTitle(label) {
  return String(label || "").replace(/\s+\([^()]*\)\s*$/, "").replace(/\s*(…|\.\.\.)\s*$/, "").trim();
}

/**
 * AitherOS apps: the palette rows that open an Aither app (command-registry.cjs
 * isAitherApp -- every `osApp` row plus the desk's own app windows). The target is the
 * command id and the row runs through the SAME action runner a desk action does
 * (search-window.cjs launchItem), so nothing new becomes launchable here.
 */
function aitherAppsProvider({ rows = () => require("./command-registry.cjs").paletteRows({}), isApp = registryIsApp,
  where = (id) => { const c = require("./command-registry.cjs").byId(id); return c && c.osApp ? "AitherOS Online" : "this desk"; } } = {}) {
  return {
    id: "osapps", fast: true,
    search: () => (rows() || []).filter((r) => r && r.id && !r.prompt && isApp(r.id))
      .map((r) => ({ title: appTitle(r.label) || String(r.label), subtitle: `AitherOS app · ${where(r.id)}`, kind: "osapp", target: String(r.id) })),
  };
}

/**
 * Agents, tools, skills, packs, lanes from search-client.cjs discover (adk discover).
 * Each row's kind is its own (agent / tool / skill / pack / lane). `scope.domains`
 * (the launcher's `tool <words>`, `skill <words>`, `agent <words>`) keeps only those
 * domains; the index is asked for more cards then, since most are filtered away.
 */
function agentsProvider({ discover }) {
  const singular = { agents: "Agent", tools: "Tool", skills: "Skill", packs: "Pack", lanes: "Lane" };
  return {
    id: "agents", fast: false,
    search: async (q, { signal = null, scope = null } = {}) => {
      const domains = scope && Array.isArray(scope.domains) && scope.domains.length ? scope.domains : null;
      const r = await discover(q, domains ? { signal, k: 30 } : { signal });
      if (!r || !r.ok) return { ok: false, reason: (r && r.error) || "adk discover did not answer" };
      return r.cards.filter((c) => !domains || domains.includes(c.domain)).map((c) => ({
        title: c.name, subtitle: `${singular[c.domain] || c.domain}${c.oneLine ? ` · ${c.oneLine}` : ""}`,
        kind: DISCOVER_KIND[c.domain] || "agent", target: `${c.domain}:${c.name}`, score: Math.round(25 + c.score * 45),
      }));
    },
  };
}

// ── memory (AitherNexus :8225 + awm) & graph (awgraph) ───────────────────────

function scaleScore(raw, fallback = 55) {
  const n = Number(raw);
  if (!Number.isFinite(n) || n <= 0) return fallback;
  return n <= 1 ? Math.round(35 + n * 55) : Math.min(95, Math.round(n));
}

function execJsonCli(execFile, cmd, args, { timeoutMs, signal = null, env = process.env } = {}) {
  if (signal && signal.aborted) return Promise.resolve({ ok: false, aborted: true, reason: SUPERSEDED });
  return new Promise((resolve) => {
    const opts = { timeout: timeoutMs, windowsHide: true, maxBuffer: 4 * 1024 * 1024, env };
    if (signal) opts.signal = signal;
    try {
      execFile(cmd, args, opts, (error, stdout, stderr) => {
        if (error) {
          if (isAbort(error)) return resolve({ ok: false, aborted: true, reason: SUPERSEDED });
          const tail = String(stderr || "").trim().split("\n").pop() || String(error.message || `${cmd} failed`);
          return resolve({ ok: false, reason: tail.slice(0, 180) });
        }
        const text = String(stdout || "").trim();
        if (!text) return resolve({ ok: true, data: [] });
        const start = text.search(/[[{]/);
        if (start < 0) return resolve({ ok: false, reason: `${cmd} returned non-JSON` });
        try {
          return resolve({ ok: true, data: JSON.parse(text.slice(start)) });
        } catch (err) {
          return resolve({ ok: false, reason: `${cmd} JSON parse error: ${err.message}` });
        }
      });
    } catch (err) {
      resolve({ ok: false, reason: String((err && err.message) || err) });
    }
  });
}

/**
 * Local memory provider: fuses AitherNexus (:8225 /api/nexus/search personal+company)
 * with `awm recall --json`. Both halves are fail-soft with tight timeouts so Alt+Space
 * never blocks when Nexus or awm is offline.
 */
function memoryProvider({
  nexusUrl = DEFAULT_NEXUS_URL,
  httpPostJson = (...a) => require("./search-client.cjs").postJson(...a),
  execFile = require("node:child_process").execFile,
  env = process.env,
  scope = "*:*:*",
  timeoutMs = MEMORY_TIMEOUT_MS,
  limit = 8,
} = {}) {
  const base = String(nexusUrl || DEFAULT_NEXUS_URL).replace(/\/+$/, "");
  return {
    id: "memory", fast: false,
    search: async (q, { signal = null } = {}) => {
      if (signal && signal.aborted) return { ok: false, reason: SUPERSEDED };
      const notes = [];
      const nexusTask = (async () => {
        try {
          const data = await httpPostJson(
            `${base}/api/nexus/search`,
            { query: q, scopes: ["personal", "company"], limit },
            { timeoutMs, signal },
          );
          const rows = Array.isArray(data && data.results) ? data.results : [];
          return rows.map((r, idx) => {
            const sc = String((r && r.scope) || "personal").toLowerCase();
            const badge = sc === "company" ? "Company Brain" : "Personal Brain";
            const ws = r && r.workspace ? ` · ${r.workspace}` : "";
            const body = clipLabel((r && (r.snippet || r.content || r.summary || r.text)) || "", 110);
            const title = String((r && (r.title || r.name || r.key || r.id)) || body || "Memory");
            return {
              title,
              subtitle: `${badge}${ws}${body ? ` · ${body}` : ""}`,
              kind: "memory",
              target: `nexus:${sc}:${String((r && (r.id || r.key || title)) || idx)}`,
              score: scaleScore(r && r.score, 62),
            };
          });
        } catch (err) {
          if (isAbort(err)) return { aborted: true };
          notes.push(`AitherNexus unavailable (${clipLabel((err && err.message) || err, 80)})`);
          return [];
        }
      })();

      const awmTask = (async () => {
        const res = await execJsonCli(
          execFile,
          "awm",
          ["recall", "--scope", String(scope || "*:*:*"), "--query", q, "--limit", String(limit), "--json"],
          { timeoutMs, signal, env },
        );
        if (res.aborted) return { aborted: true };
        if (!res.ok) {
          notes.push(`awm unavailable (${clipLabel(res.reason, 80)})`);
          return [];
        }
        const raw = Array.isArray(res.data) ? res.data : (Array.isArray(res.data && res.data.results) ? res.data.results : []);
        return raw.map((r, idx) => {
          const key = String((r && (r.key || r.subject || r.title)) || "").trim();
          const val = clipLabel((r && (r.value || r.fact || r.content)) || "", 110);
          const sc = String((r && r.scope) || scope || "*:*:*");
          return {
            title: key || val || `Memory ${idx + 1}`,
            subtitle: `awm (${sc})${val && val !== key ? ` · ${val}` : ""}`,
            kind: "memory",
            target: `awm:${sc}:${key || String((r && r.id) || idx)}`,
            score: scaleScore(r && r.score, 58),
          };
        });
      })();

      const [nexusItems, awmItems] = await Promise.all([nexusTask, awmTask]);
      if ((nexusItems && nexusItems.aborted) || (awmItems && awmItems.aborted) || (signal && signal.aborted)) {
        return { ok: false, reason: SUPERSEDED };
      }
      const items = [...(Array.isArray(nexusItems) ? nexusItems : []), ...(Array.isArray(awmItems) ? awmItems : [])];
      return { ok: true, items, ...(notes.length ? { note: notes.join("; ") } : {}) };
    },
  };
}

/**
 * Local code graph provider: queries `awgraph query --json` with a tight timeout.
 * Fail-soft so Alt+Space never blocks when awgraph or a repo index is absent.
 */
function graphProvider({
  execFile = require("node:child_process").execFile,
  env = process.env,
  graphPath = null,
  timeoutMs = GRAPH_TIMEOUT_MS,
  limit = 8,
} = {}) {
  return {
    id: "graph", fast: false,
    search: async (q, { signal = null } = {}) => {
      if (signal && signal.aborted) return { ok: false, reason: SUPERSEDED };
      const resolvedPath = typeof graphPath === "function"
        ? graphPath()
        : (graphPath || (env && env.AWGRAPH_PATH) || process.cwd());
      const args = ["query", "--json", "-k", String(limit)];
      if (resolvedPath) args.push("--path", String(resolvedPath));
      args.push("--", q);
      const res = await execJsonCli(execFile, "awgraph", args, { timeoutMs, signal, env });
      if (res.aborted || (signal && signal.aborted)) return { ok: false, reason: SUPERSEDED };
      if (!res.ok) return { ok: true, items: [], note: `awgraph unavailable (${clipLabel(res.reason, 100)})` };
      const raw = Array.isArray(res.data)
        ? res.data
        : (Array.isArray(res.data && res.data.results) ? res.data.results : []);
      const items = raw.filter((r) => r && (r.name || r.title || r.id)).map((r, idx) => {
        const name = String(r.name || r.title || r.id);
        const type = r.type ? `[${r.type}] ` : "";
        const loc = r.path ? `${r.path}${r.line ? `:${r.line}` : ""}` : "";
        const sig = r.signature ? ` · ${clipLabel(r.signature, 90)}` : "";
        return {
          title: name,
          subtitle: `${type}${loc}${sig}`.trim() || "Code Graph",
          kind: "graph",
          target: `awgraph:${loc || idx}:${name}`,
          score: scaleScore(r.score, 58),
        };
      });
      return { ok: true, items };
    },
  };
}

/** Read configured breakglass vault name from ~/.aither/proton.json (metadata only). */
function readBreakglassVault(configPath = null, fsImpl = fs) {
  try {
    const p = configPath || path.join(require("node:os").homedir(), ".aither", "proton.json");
    if (!fsImpl.existsSync(p)) return DEFAULT_BREAKGLASS_VAULT;
    const raw = JSON.parse(fsImpl.readFileSync(p, "utf8"));
    const bg = raw && typeof raw.breakglass_vault === "string" ? raw.breakglass_vault.trim() : "";
    return bg || DEFAULT_BREAKGLASS_VAULT;
  } catch {
    return DEFAULT_BREAKGLASS_VAULT;
  }
}

/** True when a vault name is the breakglass vault (hard-excluded by SoD). */
function isBreakglassVault(name, breakglassName = DEFAULT_BREAKGLASS_VAULT) {
  const n = norm(name).trim();
  if (!n) return true;
  const bg = norm(breakglassName || DEFAULT_BREAKGLASS_VAULT).trim();
  return n === bg || n === "aither-breakglass" || n.includes("breakglass");
}

/**
 * Fail-soft Proton Suite provider:
 *   1. Proton Suite app/service actions (Mail, AitherMail, Pass, Drive Escrow, Calendar, VPN, Lumo).
 *   2. Live AitherMail (:8205) inbox search when reachable (fail-soft, tight timeout).
 *   3. Safe Proton Pass vault metadata via `pass-cli vault list --output json`:
 *      - Metadata ONLY (name + item count); NEVER secret/password/token/note values.
 *      - Hard-excludes `Aither-Breakglass` (and any configured `breakglass_vault`).
 *      - Drops any text flagged as credential-shaped by `looksSecret`.
 */
function protonProvider({
  mailUrl = DEFAULT_MAIL_URL,
  httpGetJson = (...a) => require("./search-client.cjs").getJson(...a),
  execFile = require("node:child_process").execFile,
  env = process.env,
  fsImpl = fs,
  protonConfigPath = null,
  looksSecret = (t) => require("./clipboard-sync.cjs").looksSecret(t),
  timeoutMs = PROTON_TIMEOUT_MS,
  limit = 15,
} = {}) {
  const baseMail = String(mailUrl || DEFAULT_MAIL_URL).replace(/\/+$/, "");
  const safeText = (t) => {
    const s = String(t == null ? "" : t);
    if (!s.trim()) return "";
    try { return looksSecret(s) ? "" : s; } catch { return ""; }
  };

  return {
    id: "proton", fast: false,
    search: async (q, { signal = null } = {}) => {
      if (signal && signal.aborted) return { ok: false, reason: SUPERSEDED };
      const qn = norm(q);
      const notes = [];
      const items = [];

      // 1. Proton Suite app & service actions (always available offline)
      for (const act of PROTON_ACTIONS) {
        const titleScore = matchScore(act.title, q);
        const kwScore = matchScore(act.keywords, q);
        const score = Math.max(titleScore, kwScore > 0 ? Math.min(55, kwScore) : 0);
        if (score > 0) {
          items.push({
            title: act.title,
            subtitle: act.subtitle,
            kind: "proton-app",
            target: act.target,
            score,
          });
        }
      }

      // 2. Live AitherMail (:8205) inbox search (fail-soft)
      const mailTask = (async () => {
        try {
          const data = await httpGetJson(
            `${baseMail}/mail/inbox?limit=${encodeURIComponent(String(limit))}`,
            { timeoutMs, signal },
          );
          const rows = Array.isArray(data)
            ? data
            : (Array.isArray(data && data.messages) ? data.messages
              : (Array.isArray(data && data.items) ? data.items : []));
          const out = [];
          for (let i = 0; i < rows.length; i += 1) {
            const m = rows[i];
            if (!m || typeof m !== "object") continue;
            const subj = safeText(m.subject || m.title || "(no subject)");
            const from = safeText(m.sender || m.from || m.from_email || "");
            const preview = safeText(m.snippet || m.preview || "");
            if (!subj) continue;
            const hay = norm(`${subj} ${from} ${preview}`);
            const direct = matchScore(subj, q);
            const matched = direct > 0 || hay.includes(qn) || matchScore("proton mail inbox", q) >= 60;
            if (!matched) continue;
            const id = String(m.id || m.message_id || i);
            out.push({
              title: clipLabel(subj, 160),
              subtitle: `Proton Mail${from ? ` · ${clipLabel(from, 60)}` : ""}${preview ? ` · ${clipLabel(preview, 90)}` : ""}`,
              kind: "proton-mail",
              target: `proton:mail:${id}`,
              score: Math.max(direct, hay.includes(qn) ? 58 : 42),
            });
          }
          return out;
        } catch (err) {
          if (isAbort(err)) return { aborted: true };
          notes.push(`AitherMail unavailable (${clipLabel((err && err.message) || err, 80)})`);
          return [];
        }
      })();

      // 3. Safe Proton Pass vault metadata (NEVER secrets, hard-excluding Aither-Breakglass)
      const passTask = (async () => {
        const res = await execJsonCli(
          execFile,
          "pass-cli",
          ["vault", "list", "--output", "json"],
          { timeoutMs, signal, env },
        );
        if (res.aborted) return { aborted: true };
        if (!res.ok) {
          notes.push(`Proton Pass unavailable (${clipLabel(res.reason, 80)})`);
          return [];
        }
        const breakglass = readBreakglassVault(protonConfigPath, fsImpl);
        const vaults = Array.isArray(res.data)
          ? res.data
          : (Array.isArray(res.data && res.data.vaults) ? res.data.vaults : []);
        const out = [];
        for (let i = 0; i < vaults.length; i += 1) {
          const v = vaults[i];
          if (!v || typeof v !== "object") continue;
          const rawName = String(v.name || v.title || "").trim();
          if (!rawName || isBreakglassVault(rawName, breakglass)) continue;
          const name = safeText(rawName);
          if (!name) continue;
          const count = Number.isFinite(Number(v.item_count)) ? Number(v.item_count)
            : (Number.isFinite(Number(v.items_count)) ? Number(v.items_count) : null);
          const wantsPass = matchScore("proton pass vault", q) >= 60 || matchScore("vault", q) >= 60;
          const nameScore = matchScore(name, q);
          const score = Math.max(nameScore, wantsPass ? 48 : 0);
          if (score <= 0) continue;
          const vid = String(v.vault_id || v.share_id || v.id || name);
          out.push({
            title: clipLabel(name, 140),
            subtitle: `Proton Pass Vault · metadata only${count != null ? ` · ${count} item${count === 1 ? "" : "s"}` : ""}`,
            kind: "proton-vault",
            target: `proton:vault:${vid}`,
            score,
          });
        }
        return out;
      })();

      const [mailItems, passItems] = await Promise.all([mailTask, passTask]);
      if ((mailItems && mailItems.aborted) || (passItems && passItems.aborted) || (signal && signal.aborted)) {
        return { ok: false, reason: SUPERSEDED };
      }
      items.push(...(Array.isArray(mailItems) ? mailItems : []), ...(Array.isArray(passItems) ? passItems : []));
      return { ok: true, items, ...(notes.length ? { note: notes.join("; ") } : {}) };
    },
  };
}

/** Strip any embedded credentials from a URL before surfacing it in metadata. */
function safeOriginDisplay(urlStr) {
  const s = String(urlStr || "").trim();
  if (!/^https?:\/\//i.test(s)) return "";
  try {
    const u = new URL(s);
    u.username = "";
    u.password = "";
    return `${u.protocol}//${u.host}${u.pathname === "/" ? "" : u.pathname}`;
  } catch {
    return "";
  }
}

/**
 * Read non-secret inference backend metadata from `~/.aither/backends.json` and
 * `~/.aither/config.json`. Fail-soft on absent/malformed files; NEVER reads or
 * returns API keys, tokens, or passwords.
 */
function readBackendMetadata({
  backendsConfigPath = null,
  aitherConfigPath = null,
  fsImpl = fs,
  looksSecret = (t) => require("./clipboard-sync.cjs").looksSecret(t),
} = {}) {
  const homeDir = require("node:os").homedir();
  const bPath = backendsConfigPath || path.join(homeDir, ".aither", "backends.json");
  const cPath = aitherConfigPath || path.join(homeDir, ".aither", "config.json");
  const safeStr = (v, max = 120) => {
    const s = String(v == null ? "" : v).trim();
    if (!s) return "";
    try { return looksSecret(s) ? "" : s.slice(0, max); } catch { return ""; }
  };
  const readObj = (p) => {
    try {
      if (!p || !fsImpl.existsSync(p)) return null;
      const parsed = JSON.parse(fsImpl.readFileSync(p, "utf8"));
      return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
    } catch {
      return null;
    }
  };

  const bCfg = readObj(bPath) || {};
  const aCfg = readObj(cPath) || {};

  let activeId = safeStr(bCfg.active_backend_id || bCfg.active_backend || "", 64);
  const inferUrl = safeOriginDisplay(aCfg.inference_url || aCfg.llm_url || "");
  if (!activeId && inferUrl) {
    if (/:10000\b/.test(inferUrl)) activeId = "awzeal-local";
    else if (/:8150\b/.test(inferUrl)) activeId = "aither-router";
    else if (/:11434\b/.test(inferUrl)) activeId = "ollama";
    else if (/lumo/i.test(inferUrl)) activeId = "proton-lumo";
    else activeId = "custom";
  }
  if (!activeId) activeId = "awzeal-local";

  const rawMode = safeStr(bCfg.routing_mode || "", 32).toLowerCase();
  const routingMode = Object.prototype.hasOwnProperty.call(ROUTING_MODE_LABELS, rawMode) ? rawMode : "local_first";
  const activeModel = safeStr(bCfg.active_model || aCfg.model || aCfg.default_model || "", 120);
  const fallbackId = safeStr(bCfg.fallback_backend_id || "", 64);

  const custom = [];
  const rawCustom = bCfg.custom && typeof bCfg.custom === "object" && !Array.isArray(bCfg.custom)
    ? Object.entries(bCfg.custom).map(([id, v]) => ({ id, ...(v && typeof v === "object" ? v : {}) }))
    : (Array.isArray(bCfg.custom)
      ? bCfg.custom
      : (Array.isArray(bCfg.custom_backends)
        ? bCfg.custom_backends
        : (bCfg.custom_backends && typeof bCfg.custom_backends === "object"
          ? Object.entries(bCfg.custom_backends).map(([id, v]) => ({ id, ...(v && typeof v === "object" ? v : {}) }))
          : (bCfg.backends && typeof bCfg.backends === "object" && !Array.isArray(bCfg.backends)
            ? Object.entries(bCfg.backends).map(([id, v]) => ({ id, ...(v && typeof v === "object" ? v : {}) }))
            : []))));
  const builtinIds = new Set(BACKEND_SWITCH_PRESETS.map((p) => p.id));
  const seen = new Set();
  for (const entry of rawCustom) {
    if (!entry || typeof entry !== "object") continue;
    const id = safeStr(entry.id || entry.backend_id || "", 64);
    if (!id || seen.has(id) || builtinIds.has(id)) continue;
    seen.add(id);
    const label = safeStr(entry.label || entry.name || id, 100);
    if (!label) continue;
    custom.push({
      id,
      label,
      baseUrl: safeOriginDisplay(entry.base_url || entry.url || ""),
      model: safeStr(entry.model || entry.default_model || "", 100),
      kind: safeStr(entry.kind || "custom", 24) || "custom",
      keyConfigured: Boolean(entry.key_configured),
    });
  }

  return { activeId, activeModel, routingMode, fallbackId, custom };
}

/**
 * Fail-soft Inference Backends provider: reads metadata only from `~/.aither/backends.json`
 * and `~/.aither/config.json` (zero secrets!) and surfaces active routing mode + quick
 * switch actions for Local (awzeal/AitherCore/Ollama), Hybrid Fusion, Proton Lumo,
 * Cloud/BYOK, and custom endpoints. Pure local read (fast: true), never blocks Alt+Space.
 */
function backendsProvider({
  backendsConfigPath = null,
  aitherConfigPath = null,
  fsImpl = fs,
  looksSecret = (t) => require("./clipboard-sync.cjs").looksSecret(t),
} = {}) {
  return {
    id: "backends", fast: true,
    search: (q) => {
      const meta = readBackendMetadata({ backendsConfigPath, aitherConfigPath, fsImpl, looksSecret });
      const modeLabel = ROUTING_MODE_LABELS[meta.routingMode] || meta.routingMode;
      const items = [];

      // 1. Active backend & routing status row
      const statusTitle = `Active Backend: ${meta.activeId} (${modeLabel})`;
      const statusKw = `backend active routing mode inference llm local cloud hybrid ${meta.activeId} ${meta.activeModel} ${modeLabel}`;
      const statusScore = Math.max(matchScore(statusTitle, q), matchScore(statusKw, q) > 0 ? Math.min(72, matchScore(statusKw, q) + 12) : 0);
      if (statusScore > 0) {
        const subParts = [`Routing: ${modeLabel}`];
        if (meta.activeModel) subParts.push(`Model: ${meta.activeModel}`);
        if (meta.fallbackId) subParts.push(`Fallback: ${meta.fallbackId}`);
        items.push({
          title: clipLabel(statusTitle, 160),
          subtitle: subParts.join(" · "),
          kind: "backend-status",
          target: `backend:status:${meta.activeId}`,
          score: statusScore,
        });
      }

      // 2. Routing mode quick actions
      for (const act of BACKEND_ROUTING_ACTIONS) {
        const isCurrent = meta.routingMode === act.id;
        const score = Math.max(matchScore(act.title, q), matchScore(act.keywords, q) > 0 ? Math.min(58, matchScore(act.keywords, q)) : 0);
        if (score > 0) {
          items.push({
            title: isCurrent ? `${act.title} [Active]` : act.title,
            subtitle: act.subtitle,
            kind: "backend-mode",
            target: act.target,
            score: isCurrent ? Math.min(90, score + 6) : score,
          });
        }
      }

      // 3. Built-in Local / Proton Lumo / Cloud BYOK quick-switch presets
      for (const preset of BACKEND_SWITCH_PRESETS) {
        const isCurrent = meta.activeId === preset.id;
        const title = `Switch Backend: ${preset.label}${isCurrent ? " [Active]" : ""}`;
        const score = Math.max(
          matchScore(preset.label, q),
          matchScore(title, q),
          matchScore(preset.keywords, q) > 0 ? Math.min(56, matchScore(preset.keywords, q)) : 0,
        );
        if (score > 0) {
          items.push({
            title,
            subtitle: preset.subtitle,
            kind: "backend-switch",
            target: `backend:switch:${preset.id}`,
            score: isCurrent ? Math.min(88, score + 5) : score,
          });
        }
      }

      // 4. Custom endpoints from ~/.aither/backends.json (metadata only, zero secrets)
      for (const c of meta.custom) {
        const isCurrent = meta.activeId === c.id;
        const title = `Switch Backend: ${c.label}${isCurrent ? " [Active]" : ""}`;
        const kw = `backend switch custom endpoint ${c.id} ${c.label} ${c.model} ${c.kind}`;
        const score = Math.max(matchScore(c.label, q), matchScore(title, q), matchScore(kw, q) > 0 ? Math.min(55, matchScore(kw, q)) : 0);
        if (score > 0) {
          const parts = ["Custom Backend"];
          if (c.baseUrl) parts.push(c.baseUrl);
          if (c.model) parts.push(c.model);
          items.push({
            title: clipLabel(title, 160),
            subtitle: parts.join(" · "),
            kind: "backend-switch",
            target: `backend:switch:${c.id}`,
            score: isCurrent ? Math.min(88, score + 5) : score,
          });
        }
      }

      return { ok: true, items };
    },
  };
}

/** The chat prompt for a query, optionally about one discovered card. */
function chatPrompt(query, item = null) {
  const q = cleanTerm(query);
  if (item && DISCOVER_KINDS.has(item.kind)) {
    const [domain, ...rest] = String(item.target).split(":");
    const name = rest.join(":");
    return q ? `${q}\n\n(Use the ${domain.replace(/s$/, "")} "${name}".)` : `Use the ${domain.replace(/s$/, "")} "${name}".`;
  }
  return q;
}

/**
 * The desk's universal search: the registry pre-loaded with the eleven providers
 * (including local memory via AitherNexus+awm, code graph via awgraph,
 * sovereign Proton Suite via AitherMail+pass-cli metadata, and Local/Hybrid/Cloud
 * inference backends metadata).
 * Every dependency is injectable; main passes the Electron clipboard reader and the
 * live palette context.
 */
function createUniversalSearch({
  searchClient = null,
  execFile = require("node:child_process").execFile,
  httpPostJson = (...a) => require("./search-client.cjs").postJson(...a),
  httpGetJson = (...a) => require("./search-client.cjs").getJson(...a),
  nexusUrl = DEFAULT_NEXUS_URL,
  mailUrl = DEFAULT_MAIL_URL,
  protonConfigPath = null,
  backendsConfigPath = null,
  aitherConfigPath = null,
  memoryScope = "*:*:*",
  graphPath = null,
  platform = process.platform,
  env = process.env,
  fsImpl = fs,
  readClipboard = () => "",
  actionRows,
  roots = () => filesRoots(),
  screenshotDir,
  history = createClipHistory(),
} = {}) {
  const registry = createProviderRegistry();
  const client = searchClient || require("./search-client.cjs").createSearchClient({ execFile });
  registry.register(aitherAppsProvider(actionRows ? { rows: actionRows } : {}));
  registry.register(appsProvider({ dirs: () => startMenuDirs(env), fsImpl, platform,
    startApps: () => loadStartApps({ execFile, platform }) }));
  registry.register(actionsProvider(actionRows ? { rows: actionRows } : {}));
  registry.register(filesProvider({ platform, roots, wsearch: (q, o) => queryWindowsSearch(q, { execFile, env, signal: (o && o.signal) || null }),
    walk: (r, q) => walkFiles(r, q, { fsImpl }) }));
  registry.register(screenshotsProvider({ fsImpl, ...(screenshotDir ? { dir: screenshotDir } : {}) }));
  registry.register(clipboardProvider({ history, current: readClipboard }));
  registry.register(agentsProvider({ discover: (q, o) => client.discover(q, { signal: (o && o.signal) || null, ...(o && o.k ? { k: o.k } : {}) }) }));
  registry.register(memoryProvider({ nexusUrl, httpPostJson, execFile, env, scope: memoryScope }));
  registry.register(graphProvider({ execFile, env, graphPath }));
  registry.register(protonProvider({ mailUrl, httpGetJson, execFile, env, fsImpl, protonConfigPath }));
  registry.register(backendsProvider({ backendsConfigPath, aitherConfigPath, fsImpl }));
  return {
    registry,
    history,
    register: (p) => registry.register(p),
    run: (text, opts) => runProviders(registry, text, opts),
  };
}

module.exports = {
  GROUPS, SHOW, SUPERSEDED, WSEARCH_ENV, WSEARCH_SCRIPT, PROVIDER_TIMEOUT_MS, APPS_FOLDER_PREFIX, DISCOVER_KIND, DISCOVER_KINDS,
  DEFAULT_NEXUS_URL, DEFAULT_MAIL_URL, DEFAULT_BREAKGLASS_VAULT, MEMORY_TIMEOUT_MS, GRAPH_TIMEOUT_MS, PROTON_TIMEOUT_MS, PROTON_ACTIONS,
  ROUTING_MODE_LABELS, BACKEND_ROUTING_ACTIONS, BACKEND_SWITCH_PRESETS,
  aitherAppsProvider, appTitle, hostAppLabel, appsProvider, loadStartApps, parseStartApps, actionsProvider, agentsProvider,
  memoryProvider, graphProvider, protonProvider, readBreakglassVault, isBreakglassVault,
  backendsProvider, readBackendMetadata, safeOriginDisplay,
  capList, chatPrompt, clipLabel, cleanTerm, clipboardProvider, createClipHistory,
  createProviderRegistry, createUniversalSearch, encodedCommand, errorLine, isAbort, filesProvider, filesRoots, itemKey,
  likeEscape, matchScore, mergeGroups, readableStderr, queryWindowsSearch, rankItems, runProviders, scanShortcuts, screenshotsProvider,
  sqlString, startMenuDirs, walkFiles, windowsSearchSql,
};
