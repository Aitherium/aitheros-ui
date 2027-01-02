"use strict";

/**
 * browser-agy-shell.cjs — Canonical openAW + AitherBrowser AGY Shell module (MAX 3 PANES EVER).
 *
 * Implements the `#509` architecture:
 *   1. `openAW` (`https://www.openaw.org/`) is the primary Home shell experience.
 *   2. 4 authentic `@aither/agy-shell` neutral surfaces (`obsidian` default `#09090B`/`#0D0D10`
 *      + `#38BDF8`, `grey`, `papyrus`, `white`).
 *   3. Smart Auto-Collapse — MAX 3 PANES EVER (zero 5-pane duplication):
 *        - Rule A: Auto-collapse the far-left `browser-rail.cjs` pane (`effectiveRailWidth = 0`)
 *          on `openaw.org`, `eusyra.com`, and all 14 canonical `aitherium.com` AGY routes unless
 *          the user explicitly opened it for the current session.
 *        - Rule B: Auto-hide the docked right `awcopilot` sidepanel (`effectivePanelWidth = 0`)
 *          on `openaw.org` unless the user explicitly clicked the `awcopilot` toggle; auto-dock
 *          `awcopilot` inside the right `.agy-resizer` pane on external web tabs (GitHub, Gmail,
 *          Stripe, localhost, etc.).
 *   4. All 14 canonical AGY Agent Workbenches from `workforce-roster.ts` (Iris folded cleanly
 *      into `Eusyra (Iris)` -> `https://eusyra.com`) plus `openAW` + `AGY Hub`.
 *
 * Pure (no electron, no fs): every URL classifier, smart pane posture rule, surface token,
 * agent entry, power-dock target, and layout geometry invariant is unit-tested under `node --test`.
 */

const SHELL_MODES = Object.freeze(["agy", "classic"]);
const DEFAULT_SHELL_MODE = "agy";

const AGY_SURFACES = Object.freeze(["obsidian", "grey", "papyrus", "white"]);
const DEFAULT_SURFACE = "obsidian";

/**
 * Authentic `@aither/agy-shell` 4 neutral surfaces.
 * Default `obsidian` matches `#09090B` chrome / `#0D0D10` inset stage + `#38BDF8` accent.
 */
const AGY_SURFACE_TOKENS = Object.freeze({
  obsidian: Object.freeze({
    id: "obsidian",
    label: "Obsidian",
    scheme: "dark",
    swatch: "#09090B",
    chrome: "#09090B",
    canvas: "#0D0D10",
    card: "#121216",
    card2: "#17171C",
    popover: "#16161B",
    hover: "rgba(255, 255, 255, 0.055)",
    active: "rgba(255, 255, 255, 0.09)",
    hairline: "rgba(255, 255, 255, 0.075)",
    lineStrong: "rgba(255, 255, 255, 0.13)",
    ink: "#ECECEF",
    ink2: "#C8C8D2",
    muted: "#84848F",
    dim: "#64646E",
    accent: "#38BDF8",
    accentInk: "#04131E",
    accentSoft: "rgba(56, 189, 248, 0.13)",
    accentLine: "rgba(56, 189, 248, 0.36)",
    gold: "#E6B84C",
    goldSoft: "rgba(230, 184, 76, 0.12)",
    danger: "#F06A76",
    dangerSoft: "rgba(240, 106, 118, 0.12)",
  }),
  grey: Object.freeze({
    id: "grey",
    label: "Grey",
    scheme: "dark",
    swatch: "#1B1F27",
    chrome: "#111317",
    canvas: "#15181E",
    card: "#1B1F27",
    card2: "#222732",
    popover: "#1D212A",
    hover: "rgba(255, 255, 255, 0.065)",
    active: "rgba(255, 255, 255, 0.11)",
    hairline: "rgba(255, 255, 255, 0.095)",
    lineStrong: "rgba(255, 255, 255, 0.17)",
    ink: "#F5F6FA",
    ink2: "#D4DBE7",
    muted: "#939DB0",
    dim: "#737E92",
    accent: "#38BDF8",
    accentInk: "#04131E",
    accentSoft: "rgba(56, 189, 248, 0.14)",
    accentLine: "rgba(56, 189, 248, 0.38)",
    gold: "#E6B84C",
    goldSoft: "rgba(230, 184, 76, 0.13)",
    danger: "#F06A76",
    dangerSoft: "rgba(240, 106, 118, 0.13)",
  }),
  papyrus: Object.freeze({
    id: "papyrus",
    label: "Papyrus",
    scheme: "light",
    swatch: "#E9E2D2",
    chrome: "#E9E2D2",
    canvas: "#F4EFE4",
    card: "#FAF7F0",
    card2: "#EFE8D9",
    popover: "#FAF7F0",
    hover: "rgba(24, 22, 18, 0.055)",
    active: "rgba(24, 22, 18, 0.095)",
    hairline: "rgba(24, 22, 18, 0.10)",
    lineStrong: "rgba(24, 22, 18, 0.19)",
    ink: "#171614",
    ink2: "#3A352D",
    muted: "#686054",
    dim: "#82796B",
    accent: "#0284C7",
    accentInk: "#FFFFFF",
    accentSoft: "rgba(2, 132, 199, 0.11)",
    accentLine: "rgba(2, 132, 199, 0.35)",
    gold: "#9A5B08",
    goldSoft: "rgba(154, 91, 8, 0.11)",
    danger: "#B42318",
    dangerSoft: "rgba(180, 35, 24, 0.10)",
  }),
  white: Object.freeze({
    id: "white",
    label: "White",
    scheme: "light",
    swatch: "#FFFFFF",
    chrome: "#F7F7F9",
    canvas: "#FFFFFF",
    card: "#FFFFFF",
    card2: "#F2F3F6",
    popover: "#FFFFFF",
    hover: "rgba(17, 17, 19, 0.05)",
    active: "rgba(17, 17, 19, 0.085)",
    hairline: "rgba(17, 17, 19, 0.09)",
    lineStrong: "rgba(17, 17, 19, 0.17)",
    ink: "#111113",
    ink2: "#343740",
    muted: "#636773",
    dim: "#828796",
    accent: "#0284C7",
    accentInk: "#FFFFFF",
    accentSoft: "rgba(2, 132, 199, 0.10)",
    accentLine: "rgba(2, 132, 199, 0.34)",
    gold: "#9A5B08",
    goldSoft: "rgba(154, 91, 8, 0.10)",
    danger: "#B42318",
    dangerSoft: "rgba(180, 35, 24, 0.09)",
  }),
});

const AITHERIUM_ORIGIN = "https://aitherium.com";
const OPENAW_ORIGIN = "https://www.openaw.org";
const OPENAW_HOME_URL = `${OPENAW_ORIGIN}/`;
const EUSYRA_URL = "https://eusyra.com";
const A30_SEARCH_ORIGIN = "https://a30.sh";

/**
 * Canonical `aitherium.com` AGY routes that render their own internal left navigation chrome.
 * Opening any of these (or `openaw.org` / `eusyra.com`) triggers Rule A (auto-collapse far-left rail).
 */
const AGY_SELF_CHROME_PATHS = Object.freeze([
  "/agy",
  "/agents",
  "/workforce",
  "/atlas",
  "/themis",
  "/lyra",
  "/vera",
  "/hera",
  "/saga",
  "/plutus",
  "/prospero",
  "/demiurge",
  "/code",
  "/hydra",
  "/microsec",
  "/athena",
  "/prometheus",
]);

/** 6 canonical departments matching AitherVeil `workforce-roster.ts`. */
const AGY_DEPARTMENTS = Object.freeze([
  Object.freeze({ id: "executive", label: "Executive & Ops" }),
  Object.freeze({ id: "research", label: "Research & Knowledge" }),
  Object.freeze({ id: "growth", label: "Growth & Content" }),
  Object.freeze({ id: "revenue", label: "Finance & Revenue" }),
  Object.freeze({ id: "engineering", label: "Engineering & QA" }),
  Object.freeze({ id: "security", label: "Security & Infra" }),
]);

const VALID_DEPT_IDS = Object.freeze(new Set(AGY_DEPARTMENTS.map((d) => d.id)));

function makeAgent(spec) {
  const url = spec.url || `${AITHERIUM_ORIGIN}${spec.agyPath}`;
  return Object.freeze({
    id: spec.id,
    name: spec.name,
    role: spec.role,
    department: spec.department,
    departmentLabel: spec.departmentLabel,
    url,
    agyPath: spec.agyPath || url,
    icon: spec.icon,
    accent: spec.accent,
    mcpUrl: spec.mcpUrl || `${AITHERIUM_ORIGIN}/api/mcp`,
    a2aCardUrl: `${OPENAW_ORIGIN}/.well-known/a2a/aitherium/${spec.id}/agent.json`,
    openawWorkforceUrl: `${OPENAW_ORIGIN}/workforce?agent=${spec.id}`,
    packInstallCmd: `adk hire ${spec.id}`,
    authPolicy: spec.authPolicy || "public_workbench",
    isCorePack: spec.isCorePack !== false,
    aliases: Object.freeze(Array.isArray(spec.aliases) ? spec.aliases.slice() : []),
  });
}

/**
 * All 14 canonical AGY Agent Workbenches (12 core openAW workforce/v1 AgentPacks
 * + `aither` HomeOS Prime + `themis` Governance), with Iris folded cleanly into
 * `Eusyra (Iris)` -> `https://eusyra.com`.
 */
const AGY_AGENTS = Object.freeze([
  // Executive & Ops
  makeAgent({
    id: "aither",
    name: "Aither",
    role: "HomeOS Prime & Living OS Shell",
    department: "executive",
    departmentLabel: "Executive & Ops",
    agyPath: "/agy",
    icon: "zap",
    accent: "#F5A642",
    aliases: ["agy", "homeos", "/homeos", "/agy"],
    isCorePack: false,
  }),
  makeAgent({
    id: "atlas",
    name: "Atlas",
    role: "Platform Brain & Executive Orchestrator",
    department: "executive",
    departmentLabel: "Executive & Ops",
    agyPath: "/atlas",
    icon: "globe",
    accent: "#60A5FA",
    aliases: ["civic", "genesis", "orchestrator"],
  }),
  makeAgent({
    id: "themis",
    name: "Themis",
    role: "Governance, Legal & Decision Cards",
    department: "executive",
    departmentLabel: "Executive & Ops",
    agyPath: "/themis",
    icon: "shield",
    accent: "#818CF8",
    aliases: ["governance", "legal", "decisions"],
    isCorePack: false,
  }),

  // Research & Knowledge
  makeAgent({
    id: "lyra",
    name: "Lyra",
    role: "Research & Knowledge Synthesis Lead",
    department: "research",
    departmentLabel: "Research & Knowledge",
    agyPath: "/lyra",
    icon: "search",
    accent: "#38BDF8",
    aliases: ["research", "knowledge"],
  }),
  makeAgent({
    id: "vera",
    name: "Vera",
    role: "Technical Documentation & Release Writer",
    department: "research",
    departmentLabel: "Research & Knowledge",
    agyPath: "/vera",
    icon: "book",
    accent: "#34D399",
    aliases: ["docs", "scribe", "herald"],
  }),

  // Growth & Content
  makeAgent({
    id: "iris",
    name: "Eusyra (Iris)",
    role: "Visual Artisan & Eusyra Creative Director",
    department: "growth",
    departmentLabel: "Growth & Content",
    url: EUSYRA_URL,
    agyPath: EUSYRA_URL,
    mcpUrl: `${EUSYRA_URL}/mcp`,
    icon: "image",
    accent: "#FB7185",
    aliases: ["eusyra", "iris", "iris media studio", "eusyra studio", "umbra"],
  }),
  makeAgent({
    id: "hera",
    name: "Hera",
    role: "Chief Marketing Officer & Newsroom Wire",
    department: "growth",
    departmentLabel: "Growth & Content",
    agyPath: "/hera",
    icon: "bell",
    accent: "#F5A642",
    aliases: ["wire", "cmo", "marketing"],
  }),
  makeAgent({
    id: "saga",
    name: "Saga",
    role: "Storytelling, Narrative & World Director",
    department: "growth",
    departmentLabel: "Growth & Content",
    agyPath: "/saga",
    icon: "layers",
    accent: "#F5A642",
    aliases: ["storytelling", "narrative"],
  }),

  // Finance & Revenue
  makeAgent({
    id: "plutus",
    name: "Plutus",
    role: "Chief Finance Officer & Financial Governance",
    department: "revenue",
    departmentLabel: "Finance & Revenue",
    agyPath: "/plutus",
    icon: "wallet",
    accent: "#34D399",
    authPolicy: "owner_gated",
    aliases: ["cfo", "finance", "treasury"],
  }),
  makeAgent({
    id: "prospero",
    name: "Prospero",
    role: "VP Sales & Revenue Pipeline",
    department: "revenue",
    departmentLabel: "Finance & Revenue",
    agyPath: "/prospero",
    icon: "chart",
    accent: "#FACC15",
    aliases: ["sales", "pipeline", "crm"],
  }),

  // Engineering & QA
  makeAgent({
    id: "demiurge",
    name: "Demiurge",
    role: "Code Architect & Software Craftsman",
    department: "engineering",
    departmentLabel: "Engineering & QA",
    agyPath: "/demiurge",
    icon: "terminal",
    accent: "#38BDF8",
    aliases: ["code", "/code", "demi", "ignis"],
  }),
  makeAgent({
    id: "hydra",
    name: "Hydra",
    role: "QA & Code Review Guardian",
    department: "engineering",
    departmentLabel: "Engineering & QA",
    agyPath: "/hydra",
    icon: "activity",
    accent: "#10B981",
    aliases: ["qa", "review"],
  }),

  // Security & Infra
  makeAgent({
    id: "athena",
    name: "Athena",
    role: "Security & Compliance Oracle (MicroSec SOC)",
    department: "security",
    departmentLabel: "Security & Infra",
    agyPath: "/microsec",
    icon: "shield",
    accent: "#34D399",
    aliases: ["microsec", "/microsec", "/athena", "chaos", "soc"],
  }),
  makeAgent({
    id: "prometheus",
    name: "Prometheus",
    role: "Infrastructure & DevOps Titan",
    department: "security",
    departmentLabel: "Security & Infra",
    agyPath: "/prometheus",
    icon: "server",
    accent: "#FB7185",
    aliases: ["apollo", "terra", "aeros", "infra", "devops"],
  }),
]);

/** Primary AGY & openAW Hub links accessible from the rail & compact Library popover. */
const AGY_HUB_LINKS = Object.freeze([
  Object.freeze({
    id: "openaw",
    name: "openAW",
    role: "Open Agentic Web & AgentPacks",
    url: OPENAW_HOME_URL,
    icon: "network",
    accent: "#34D399",
  }),
  Object.freeze({
    id: "agy-hub",
    name: "AGY Hub",
    role: "All 14 AGY Agent Workbenches",
    url: `${AITHERIUM_ORIGIN}/agents`,
    icon: "agents",
    accent: "#38BDF8",
  }),
]);

/**
 * Compact AitherBrowser Library / Power Dock actions surfaced in the topbar Tools popover.
 * Each entry wires directly to an existing AitherBrowser IPC or `aither://` library page.
 */
const AGY_POWER_DOCK = Object.freeze([
  Object.freeze({ id: "bookmarks", label: "Bookmarks", icon: "folder", hint: "Bookmarks & folders (Ctrl+Shift+O)" }),
  Object.freeze({ id: "history", label: "History", icon: "book", hint: "Browsing & agent history (Ctrl+H)" }),
  Object.freeze({ id: "downloads", label: "Downloads", icon: "archive", hint: "Downloaded files (Ctrl+J)" }),
  Object.freeze({ id: "adblock", label: "Shield", icon: "shield", hint: "Adblock & tracker shield (browser-adblock)" }),
  Object.freeze({ id: "extensions", label: "Extensions", icon: "layers", hint: "Extensions & awcopilot (aither://extensions)" }),
  Object.freeze({ id: "edge-import", label: "Edge Import", icon: "globe", hint: "Import bookmarks & history from Edge / Chromium" }),
  Object.freeze({ id: "canvas", label: "Canvas", icon: "grid", hint: "Spatial boards & live app cards (aither://canvas)" }),
  Object.freeze({ id: "audit", label: "Audit Log", icon: "eye", hint: "Workspace policy audit spool (browser-audit)" }),
]);

/** Right AGY Agent Companion quick action chips. */
const AGY_COMPANION_CHIPS = Object.freeze([
  Object.freeze({ id: "snapshot", label: "Snapshot", hint: "Capture interactive elements on the active page" }),
  Object.freeze({ id: "ask", label: "Ask Page", hint: "Focus awcopilot to ask about the current page" }),
  Object.freeze({ id: "search-a30", label: "a30.sh", hint: "Search the active page topic on a30.sh" }),
  Object.freeze({ id: "eusyra", label: "Eusyra", hint: "Launch or focus Eusyra (Iris) creative studio" }),
  Object.freeze({ id: "mcp", label: "awcopilot", hint: "Dock or reconnect awcopilot & MCP bridge" }),
]);

// ── Layout Geometry Constants ─────────────────────────────────────────────────
const AGY_LEFT_WIDTH = 220;
const AGY_LEFT_MIN = 180;
const AGY_LEFT_MAX = 360;
const AGY_RIGHT_WIDTH = 340;
const AGY_RIGHT_MIN = 260;
const AGY_RIGHT_MAX = 640;
const AGY_TABBAR_HEIGHT = 34;
const AGY_TOPBAR_HEIGHT = 44;
const AGY_CHROME_HEIGHT = AGY_TABBAR_HEIGHT + AGY_TOPBAR_HEIGHT; // 78px default (matches browser-chrome #top)
const AGY_BOOKMARKS_BAR_HEIGHT = 30;
const AGY_STAGE_INSET = 4;
const AGY_RESIZER_WIDTH = 6;
const AGY_COMPANION_HEADER_HEIGHT = 96;
const AGY_CENTER_MIN_WIDTH = 360;
const AGY_PAGE_MIN_HEIGHT = 120;
const AGY_DOCK_STRIP_HEIGHT = 32;
const AGY_NARROW_BREAKPOINT = 860;

function clampInt(value, min, max, fallback) {
  if (value == null || value === "") return fallback;
  const n = Number(value);
  return Number.isFinite(n) ? Math.round(Math.min(max, Math.max(min, n))) : fallback;
}

function normalizeShellMode(raw) {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  return s === "classic" ? "classic" : DEFAULT_SHELL_MODE;
}

function normalizeSurface(raw) {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  return Object.prototype.hasOwnProperty.call(AGY_SURFACE_TOKENS, s) ? s : DEFAULT_SURFACE;
}

function surfaceTokens(surface = DEFAULT_SURFACE) {
  return AGY_SURFACE_TOKENS[normalizeSurface(surface)];
}

function clampLeftWidth(value) {
  return clampInt(value, AGY_LEFT_MIN, AGY_LEFT_MAX, AGY_LEFT_WIDTH);
}

function clampRightWidth(value) {
  return clampInt(value, AGY_RIGHT_MIN, AGY_RIGHT_MAX, AGY_RIGHT_WIDTH);
}

function parseHttpUrl(raw) {
  const text = String(raw || "").trim();
  if (!text) return null;
  try {
    const u = new URL(text);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    return u;
  } catch {
    return null;
  }
}

/**
 * True when `url` is `openaw.org` (including `www.openaw.org` and subdomains).
 * Used by Rule B to auto-hide the docked right `awcopilot` sidepanel so `openaw.org`
 * stays clean in 3-pane mode with zero duplicate chat boxes.
 */
function isOpenAwUrl(url) {
  const u = parseHttpUrl(url);
  if (!u) return false;
  const host = u.hostname.toLowerCase().replace(/\.+$/, "");
  return host === "openaw.org" || host.endsWith(".openaw.org");
}

/**
 * True when `url` is a self-chrome AGY web app that already renders its own left navigation
 * sidebar: `openaw.org`, `eusyra.com`, and all 14 canonical `aitherium.com` AGY routes.
 * Used by Rule A to auto-collapse the far-left `browser-rail.cjs` pane (`effectiveRailWidth = 0`)
 * so AitherBrowser NEVER stacks two left sidebars.
 */
function isSelfChromeAppUrl(url) {
  if (isOpenAwUrl(url)) return true;
  const u = parseHttpUrl(url);
  if (!u) return false;
  const host = u.hostname.toLowerCase().replace(/\.+$/, "");
  if (host === "eusyra.com" || host.endsWith(".eusyra.com")) return true;
  if (host === "aitherium.com" || host === "www.aitherium.com") {
    const p = u.pathname.toLowerCase().replace(/\/+$/, "") || "/";
    return AGY_SELF_CHROME_PATHS.some((route) => p === route || p.startsWith(`${route}/`));
  }
  return false;
}

/**
 * Resolve the startup Home URL for a fresh browser window:
 *   - Explicit `DESK_BROWSER_HOME` env always wins (preserving test & admin contracts).
 *   - In AGY mode (`shellMode === "agy"`), defaults to `openAW` (`https://www.openaw.org/`).
 *   - In Classic mode, returns `fallbackHomeUrl` (`aither://search/`).
 */
function startupHomeUrl({ shellMode = DEFAULT_SHELL_MODE, env = {}, fallbackHomeUrl = "aither://search/" } = {}) {
  const custom = env && typeof env.DESK_BROWSER_HOME === "string" ? env.DESK_BROWSER_HOME.trim() : "";
  if (custom) return fallbackHomeUrl;
  return normalizeShellMode(shellMode) === "agy" ? OPENAW_HOME_URL : fallbackHomeUrl;
}

/**
 * Smart Auto-Collapse & Contextual Docking resolver — MAX 3 PANES EVER.
 *
 * Rules (in `shellMode === "agy"`):
 *   - Rule A: If `isSelfChromeAppUrl(url)` (`openaw.org`, `eusyra.com`, or any of the 14
 *     canonical `aitherium.com` AGY routes), auto-collapse far-left rail (`leftCollapsed = true`,
 *     width 0) unless `sessionOverrides.rail === "open"`.
 *   - Rule B: If `isOpenAwUrl(url)`, auto-hide right `awcopilot` sidepanel (`rightCollapsed = true`,
 *     width 0) unless `sessionOverrides.panel === "open"`. On external web tabs (`http(s)` not
 *     matching `isSelfChromeAppUrl`), auto-dock `awcopilot` (`rightCollapsed = false`) unless
 *     detached, explicitly closed in this session (`sessionOverrides.panel === "closed"`), or
 *     persisted collapsed by the user (`prefs.panelCollapsed === true`).
 */
function resolveSmartPanePosture({
  url = "",
  prefs = {},
  sessionOverrides = {},
  panelDetached = false,
  shellMode = DEFAULT_SHELL_MODE,
} = {}) {
  const mode = normalizeShellMode(shellMode);
  const selfChromeApp = isSelfChromeAppUrl(url);
  const isOpenAw = isOpenAwUrl(url);
  const isWeb = parseHttpUrl(url) !== null;
  const isExternalWeb = isWeb && !selfChromeApp;
  const p = prefs && typeof prefs === "object" ? prefs : {};
  const ov = sessionOverrides && typeof sessionOverrides === "object" ? sessionOverrides : {};

  if (mode !== "agy") {
    return {
      selfChromeApp,
      isOpenAw,
      isExternalWeb,
      leftCollapsed: Boolean(p.railCollapsed),
      leftAutoCollapsed: false,
      rightCollapsed: Boolean(p.panelCollapsed || panelDetached),
      rightAutoHidden: false,
      rightAutoDocked: false,
    };
  }

  // Rule A — Far-left browser rail auto-collapses on openaw.org & all 14 AGY workbenches.
  let leftCollapsed = Boolean(p.railCollapsed);
  let leftAutoCollapsed = false;
  if (selfChromeApp) {
    if (ov.rail === "open") {
      leftCollapsed = false;
    } else {
      leftCollapsed = true;
      leftAutoCollapsed = true;
    }
  } else if (ov.rail === "open") {
    leftCollapsed = false;
  } else if (ov.rail === "closed") {
    leftCollapsed = true;
  }

  // Rule B — Right awcopilot auto-hides on openaw.org + all 14 AGY workbenches (zero duplicate chat boxes)
  // and auto-docks inside the window on external web tabs (GitHub, Gmail, Stripe, localhost, etc.).
  let rightCollapsed = Boolean(p.panelCollapsed);
  let rightAutoHidden = false;
  let rightAutoDocked = false;
  if (panelDetached) {
    rightCollapsed = true;
  } else if (selfChromeApp) {
    if (ov.panel === "open") {
      rightCollapsed = false;
    } else {
      rightCollapsed = true;
      rightAutoHidden = true;
    }
  } else if (isExternalWeb) {
    if (ov.panel === "closed") {
      rightCollapsed = true;
    } else if (ov.panel === "open") {
      rightCollapsed = false;
    } else {
      rightCollapsed = Boolean(p.panelCollapsed);
      rightAutoDocked = !rightCollapsed;
    }
  } else if (ov.panel === "open") {
    rightCollapsed = false;
  } else if (ov.panel === "closed") {
    rightCollapsed = true;
  }

  return {
    selfChromeApp,
    isOpenAw,
    isExternalWeb,
    leftCollapsed,
    leftAutoCollapsed,
    rightCollapsed,
    rightAutoHidden,
    rightAutoDocked,
  };
}

function findAgyAgent(idOrAlias) {
  const key = String(idOrAlias || "").trim().toLowerCase();
  if (!key) return null;
  for (const agent of AGY_AGENTS) {
    if (agent.id === key || agent.name.toLowerCase() === key) return agent;
    if (agent.agyPath.toLowerCase() === key || agent.agyPath.toLowerCase() === `/${key}`) return agent;
    if (agent.aliases.some((a) => a.toLowerCase() === key)) return agent;
  }
  return null;
}

function resolveAgyTarget(idOrAlias) {
  const key = String(idOrAlias || "").trim().toLowerCase();
  if (!key) return null;
  for (const hub of AGY_HUB_LINKS) {
    if (hub.id === key || hub.name.toLowerCase() === key) return hub;
  }
  return findAgyAgent(key);
}

function normalizeAgentId(raw) {
  const hit = findAgyAgent(raw);
  return hit ? hit.id : "aither";
}

function normalizeCollapsedDepts(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  for (const item of raw) {
    const id = typeof item === "string" ? item.trim().toLowerCase() : "";
    if (id && VALID_DEPT_IDS.has(id) && !out.includes(id)) out.push(id);
  }
  return out;
}

function getAgyByDepartment() {
  return AGY_DEPARTMENTS.map((dept) => ({
    id: dept.id,
    label: dept.label,
    agents: AGY_AGENTS.filter((a) => a.department === dept.id),
  }));
}

function normalizeUrlForMatch(raw) {
  try {
    const u = new URL(String(raw || ""));
    const host = u.hostname.replace(/^www\./, "").toLowerCase();
    const pathname = u.pathname.replace(/\/+$/, "").toLowerCase() || "/";
    return `${host}${pathname}`;
  } catch {
    return "";
  }
}

/** Find an already-open tab matching an AGY agent or hub URL so clicks focus rather than duplicate. */
function findTabForAgyTarget(tabList, targetUrl) {
  const want = normalizeUrlForMatch(targetUrl);
  if (!want || !Array.isArray(tabList)) return null;
  return tabList.find((t) => t && !t.private && normalizeUrlForMatch(t.url) === want) || null;
}

/** Build an instant a30.sh search URL for omnibox or companion search chips. */
function buildA30SearchUrl(query) {
  const q = String(query || "").trim().slice(0, 500);
  if (!q) return `${A30_SEARCH_ORIGIN}/`;
  return `${A30_SEARCH_ORIGIN}/?q=${encodeURIComponent(q)}`;
}

/** Parse explicit `a30 <query>` / `? <query>` omnibox prefix for direct a30.sh search. */
function parseA30OmniboxQuery(input) {
  const s = String(input || "").trim();
  const m = /^(?:a30|\?)\s+(.+)$/i.exec(s);
  return m ? m[1].trim() : null;
}

/** Topbar chrome height in AGY mode (34px horizontal tab strip + 44px minimalist omnibox bar + optional 30px bookmarks bar). */
function agyTopbarHeight(bookmarksBar = false) {
  return AGY_CHROME_HEIGHT + (bookmarksBar ? AGY_BOOKMARKS_BAR_HEIGHT : 0);
}

/**
 * Pure AGY MAX-3-PANES layout geometry calculator.
 *
 * Layout topology:
 *   [ Optional Left Rail (0px on openaw.org & AGY workbenches) ] | [ Top Bar: Tabs + Minimalist Omnibox ]
 *                                                                | [ Center Inset Stage ] | [ Right awcopilot (0px on openaw.org) ]
 *                                                                | [ Optional Terminal Dock ]
 *   [ Optional AitherOS Taskbar ]
 *
 * Guarantees across ALL viewport sizes (including 0x0, narrow, split, bookmarks bar, dock, taskbar):
 *   1. Auto-collapsed left rail (`leftCollapsed: true`) occupies 0px (zero double sidebars!).
 *   2. Auto-hidden right `awcopilot` (`rightCollapsed: true`) occupies 0px (zero duplicate chat!).
 *   3. Top bar spans the full inner width (`innerX .. width`) so tabs & omnibox stay spacious.
 *   4. Center inset Chromium stage (`page`) sits strictly below topbar with zero overlap against
 *      rail, `.agy-resizer`, `companionHeader`, `panel`, `dock`, and `taskbar`.
 *   5. No rectangle ever has negative width/height or exceeds the window content bounds.
 */
function agyLayout(content = {}, opts = {}) {
  const width = Math.max(0, Math.floor(Number(content && content.width) || 0));
  const insetB = Math.max(0, Math.floor(Number(opts.bottomInset) || 0));
  const height = Math.max(0, Math.floor(Number(content && content.height) || 0) - insetB);

  const bookmarksBar = Boolean(opts.bookmarksBar);
  const customChromeH = Number(opts.chromeHeight);
  const rawTopH = Number.isFinite(customChromeH) && customChromeH > 0
    ? Math.floor(customChromeH)
    : agyTopbarHeight(bookmarksBar);
  const topH = Math.min(height, rawTopH);
  const taskH = Math.min(Math.max(0, Math.floor(Number(opts.taskbarHeight) || 0)), Math.max(0, height - topH));
  const mainH = Math.max(0, height - taskH);

  // Far-left rail: 0px when collapsed/auto-collapsed or narrow viewport (ZERO 56px dead strip on openaw.org!).
  const autoCollapseLeft = width > 0 && width < AGY_NARROW_BREAKPOINT;
  const leftCollapsed = Boolean(opts.leftCollapsed) || autoCollapseLeft;
  const rawLeftW = leftCollapsed ? 0 : clampLeftWidth(opts.leftSidebarWidth ?? opts.railWidth);
  const leftW = Math.min(rawLeftW, Math.max(0, width - AGY_CENTER_MIN_WIDTH));
  const leftGutter = leftW > 0 && width > leftW + AGY_RESIZER_WIDTH ? AGY_RESIZER_WIDTH : 0;

  // Inner space to the right of the left rail (+ optional left resizer gutter).
  const innerX = leftW + leftGutter;
  const innerW = Math.max(0, width - innerX);

  // Right contextual awcopilot pane: 0px when collapsed/auto-hidden/detached or narrow.
  const rightCollapsed = Boolean(opts.rightCollapsed || opts.panelCollapsed);
  const wantRightW = rightCollapsed
    ? 0
    : Math.min(clampRightWidth(opts.rightPaneWidth ?? opts.panelWidth), Math.floor(innerW / 2));
  const rightW = (wantRightW > 0 && innerW - wantRightW - AGY_RESIZER_WIDTH >= AGY_CENTER_MIN_WIDTH)
    ? wantRightW
    : 0;
  const rightGutter = rightW > 0 ? AGY_RESIZER_WIDTH : 0;

  // Horizontal columns below the top bar
  const centerX = innerX;
  const centerW = Math.max(0, innerW - rightW - rightGutter);
  const resizerX = centerX + centerW;
  const rightX = resizerX + rightGutter;

  // Optional terminal dock along bottom (or top) of the inner area
  const room = Math.max(0, mainH - topH);
  const wantDock = Math.max(0, Math.floor(Number(opts.dockHeight) || 0));
  const dockH = wantDock
    ? Math.max(
      Math.min(wantDock, room - AGY_RESIZER_WIDTH - AGY_PAGE_MIN_HEIGHT),
      Math.min(AGY_DOCK_STRIP_HEIGHT, Math.max(0, room - AGY_RESIZER_WIDTH)),
      0,
    )
    : 0;
  const dockTop = opts.dockSide === "top";
  const bodyH = Math.max(0, room - (dockH ? dockH + AGY_RESIZER_WIDTH : 0));
  const bodyY = dockTop && dockH ? topH + dockH + AGY_RESIZER_WIDTH : topH;

  // Inset rounded Chromium stage inside the center column
  const insetX = centerW > AGY_STAGE_INSET * 2 + 40 ? AGY_STAGE_INSET : 0;
  const insetY = bodyH > AGY_STAGE_INSET * 2 + 40 ? AGY_STAGE_INSET : 0;
  const stageFrame = {
    x: centerX + insetX,
    y: bodyY + insetY,
    width: Math.max(0, centerW - insetX * 2),
    height: Math.max(0, bodyH - insetY * 2),
  };
  const borderPad = stageFrame.width > 4 && stageFrame.height > 4 ? 1 : 0;
  const pageRect = {
    x: stageFrame.x + borderPad,
    y: stageFrame.y + borderPad,
    width: Math.max(0, stageFrame.width - borderPad * 2),
    height: Math.max(0, stageFrame.height - borderPad * 2),
  };

  // Right contextual awcopilot column sits cleanly below the top bar beside the stage
  const companionHeaderH = rightW > 0
    ? Math.min(AGY_COMPANION_HEADER_HEIGHT, Math.max(0, bodyH - 60))
    : 0;
  const companionHeader = {
    x: rightX,
    y: bodyY,
    width: rightW,
    height: companionHeaderH,
  };
  const panelRect = {
    x: rightX,
    y: bodyY + companionHeaderH,
    width: rightW,
    height: Math.max(0, bodyH - companionHeaderH),
  };

  const leftRect = { x: 0, y: 0, width: leftW, height: mainH };
  const leftResizerRect = { x: leftW, y: 0, width: leftGutter, height: mainH };
  const resizerRect = { x: resizerX, y: bodyY, width: rightGutter, height: bodyH };
  // Minimalist topbar spans the full inner width so horizontal tabs & omnibox stay spacious!
  const topbarRect = { x: innerX, y: 0, width: innerW, height: topH };
  const dockRect = {
    x: innerX,
    y: dockTop ? topH : mainH - dockH,
    width: innerW,
    height: dockH,
  };
  const taskbarRect = { x: 0, y: height - taskH, width, height: taskH };

  return {
    mode: "agy",
    rail: leftRect,
    left: leftRect,
    leftResizer: leftResizerRect,
    topbar: topbarRect,
    stageFrame,
    page: pageRect,
    resizer: resizerRect,
    companionHeader,
    panel: panelRect,
    dock: dockRect,
    taskbar: taskbarRect,
    avatar: null,
    sides: { rail: "left", panel: "right", dock: dockTop ? "top" : "bottom" },
  };
}

module.exports = {
  SHELL_MODES,
  DEFAULT_SHELL_MODE,
  AGY_SURFACES,
  DEFAULT_SURFACE,
  AGY_SURFACE_TOKENS,
  AITHERIUM_ORIGIN,
  OPENAW_ORIGIN,
  OPENAW_HOME_URL,
  EUSYRA_URL,
  A30_SEARCH_ORIGIN,
  AGY_SELF_CHROME_PATHS,
  AGY_DEPARTMENTS,
  AGY_AGENTS,
  AGY_HUB_LINKS,
  AGY_POWER_DOCK,
  AGY_COMPANION_CHIPS,
  AGY_LEFT_WIDTH,
  AGY_LEFT_MIN,
  AGY_LEFT_MAX,
  AGY_RIGHT_WIDTH,
  AGY_RIGHT_MIN,
  AGY_RIGHT_MAX,
  AGY_TABBAR_HEIGHT,
  AGY_TOPBAR_HEIGHT,
  AGY_CHROME_HEIGHT,
  AGY_BOOKMARKS_BAR_HEIGHT,
  AGY_STAGE_INSET,
  AGY_RESIZER_WIDTH,
  AGY_COMPANION_HEADER_HEIGHT,
  AGY_CENTER_MIN_WIDTH,
  AGY_PAGE_MIN_HEIGHT,
  AGY_NARROW_BREAKPOINT,
  normalizeShellMode,
  normalizeSurface,
  surfaceTokens,
  clampLeftWidth,
  clampRightWidth,
  isOpenAwUrl,
  isSelfChromeAppUrl,
  startupHomeUrl,
  resolveSmartPanePosture,
  findAgyAgent,
  resolveAgyTarget,
  normalizeAgentId,
  normalizeCollapsedDepts,
  getAgyByDepartment,
  findTabForAgyTarget,
  buildA30SearchUrl,
  parseA30OmniboxQuery,
  agyTopbarHeight,
  agyLayout,
};
