"use strict";

/**
 * browser-rail.cjs -- the Aither Browser's left rail: the avatar docked at the top,
 * every Aither page under it, and the layer strip at the bottom.
 *
 * Owner, 2026-10-04: "it doesn't have all the proper ways to navigate to the various
 * pages that we collapsed from the Aither Console into this ... the awdesk avatar
 * should be attached to the Aither Browser and the browser just forms around it like
 * a shell, and then AitherDesktop forms around that dynamically ... multiple layers:
 * awsh -> awdesk/avatar -> browser -> AitherOS Online overlay".
 *
 * Until then the aither:// pages were reachable only by typing the scheme into the
 * address bar or from the three pinned tabs; the console's rail had been deleted with
 * the console. This module is that rail again, generic over console-window.cjs PANES
 * (a pane added there appears here with no edit) plus the OS apps the command
 * registry already declares.
 *
 * Pure (no electron at module load): every rectangle and row is asserted under
 * `node --test`. browser-window.cjs lays the views out from railLayout(), and main
 * docks the avatar window onto avatarSlotRect().
 */

const launchModes = require("./launch-modes.cjs");
const agentCookies = require("./browser-agent-cookies.cjs");
const agyShell = require("./browser-agy-shell.cjs");

/**
 * The rail shows at most this many rows per section (the five law: cap every visible
 * list at five, then "+N more" that RETAINS the rest). SECTION_PAGE is a presentation
 * page, never a data cut -- railView keeps `total` so nothing is dropped.
 */
const SECTION_PAGE = 5;
/**
 * The destinations that are ALWAYS on the rail: six calm daily surfaces.
 * Platform (ops/infra/admin), Worlds, Build, and any destination added later live
 * behind ONE "More destinations" control (and spatially in UprizeOS Rings/BeadSpace),
 * so the left column never becomes a 50-row wall.
 */
const PRIMARY_SECTIONS = Object.freeze(["Today", "Agents", "Talk", "Work", "Create", "Know"]);
/**
 * Browser chrome utility panes moved out of the default OS rail into the Browser
 * context action verbs / menu (history, bookmarks, downloads, permissions, clear-data).
 */
const BROWSER_UTILITY_PANES = Object.freeze(new Set([
  "history", "bookmarks", "downloads", "permissions", "clear-data",
]));
const RAIL_WIDTH = 248;
const RAIL_COLLAPSED_WIDTH = 56;
/** Drag limits (owner, 2026-10-04: "side bars need to be draggable/customizable"). */
const RAIL_MIN = 180;
const RAIL_MAX = 420;
const PANEL_MIN = 260;
const PANEL_MAX = 640;
/** The Rooms pane (roomsRects): the company room's channel list + one conversation. */
const ROOMS_MIN = 280;
const ROOMS_MAX = 720;
const ROOMS_WIDTH = 380;
/** The grab strip between rail|page and page|panel: the chrome page draws the handle there. */
const GUTTER = 6;
/** The living desktop's taskbar along the bottom (Veil's <Taskbar/>, EDGE_ROOT h-14). */
const TASKBAR_HEIGHT = 56;
/**
 * The terminal dock (owner, 2026-10-28: "an always active bottom 'terminal' bar"): an
 * aither://terminal/?dock=1 view under the page and panel, above the taskbar. Closed it
 * is still a strip -- the session tabs and the running count -- so it never disappears.
 */
const DOCK_STRIP_HEIGHT = 32;
const DOCK_MIN = 120;
const DOCK_MAX = 1200;
const DOCK_HEIGHT = 300;
/** What the page keeps when the dock is dragged tall: the dock gives way, not the page. */
const PAGE_MIN_HEIGHT = 120;
/** Minimum readable width for the center page before sidebars step aside responsively. */
const PAGE_MIN_WIDTH = 380;
/** Window width below which an expanded left rail auto-collapses to icon width (56 px). */
const NARROW_RAIL_BREAKPOINT = 960;
/** The brand row: the Aither button that opens THE menu (the tray's), and the collapse toggle. */
const BRAND_HEIGHT = 44;
/** The avatar's slot, portrait like the floating window's default (430 x 680). */
const AVATAR_SLOT_HEIGHT = 360;
/** The layer strip at the bottom: awsh, Avatar, Browser, Online. */
const LAYERS_HEIGHT = 92;

/**
 * Commands the rail may run, by registry id. The rail is a page: it sends an id
 * back, and main refuses any id not on this list (the same fence the bead rail has).
 */
const RAIL_COMMANDS = Object.freeze([
  "osapp.family", "osapp.learn", "osapp.sprite", "osapp.academy", "osapp.spaces",
  "avatar.dock", "desktop.overlay.toggle",
  "voice.talk", "voice.mute", "voice.mute-all",
]);

/**
 * Voice in the browser (owner, 2026-10-04: "awvoice / aithervoice"): the desk's own
 * voice commands, plus Read aloud (the selection, else the page) in AitherVoice.
 */
const VOICE_ROWS = Object.freeze([
  Object.freeze({ kind: "command", id: "voice.talk", label: "Talk", hint: "Push to talk to Aither (Ctrl+Shift+Space)" }),
  Object.freeze({ kind: "browser", id: "read-aloud", label: "Read aloud", hint: "The selection, else this page, in AitherVoice" }),
  Object.freeze({ kind: "command", id: "voice.mute", label: "Mute my mic", hint: "Stop listening (Ctrl+Shift+M)" }),
  Object.freeze({ kind: "command", id: "voice.mute-all", label: "Voices on / off", hint: "Every agent voice (Ctrl+Alt+M)" }),
]);

/* ══════════════════════════════════════════════════════════════════════════════
   THE CATALOGUE — one grouping, generated from Veil, never hand-listed here.

   Owner, 2026-10-29: "THIS SHIT IS SO DAMN INCONSISTENT! NAVIGATION FUNCTIONALITY,
   DUPLICATE PAGES/APPS." Measured on this tree the same morning: 97 rows in 16
   sections, Tunnel under Observability AND Platform, Pulse under Observability AND
   Planes, and lyra/atlas/vera/hera/demi as five rows that all open the Agents window.

   Two things fixed it, and neither is a list in this file:

     1. desk-apps.generated.json, written by AitherOS/dev/tools/gen_desk_apps.py
        from Veil's app-registry.tsx + nav-destinations.ts. Every app's label, hint
        and ONE destination come from there; `--check` fails if this file is stale.
     2. railSections() groups by DESTINATION and dedupes by what a click OPENS, so
        two rows for one window collapse no matter which section either came from.

   The nine destinations are the unified surface plan's (S1): Today, Talk, Work,
   Know, Agents, Create, Worlds, Build, Platform.
   ══════════════════════════════════════════════════════════════════════════════ */
const catalogue = require("./desk-apps.generated.json");

const DESTINATIONS = Object.freeze(catalogue.destinations.map((d) => Object.freeze({ ...d })));
const DESTINATION_ORDER = Object.freeze(DESTINATIONS.map((d) => d.id));
const DESTINATION_LABEL = new Map(DESTINATIONS.map((d) => [d.id, d.label]));
const ALIAS_TO = Object.freeze(catalogue.aliasTo || {});
const APPS_BY_ID = new Map(catalogue.apps.map((a) => [a.id, a]));
/** The pane's destination, from nav-destinations.ts (the generator emits it). */
const PANE_DESTINATION = new Map(catalogue.panes.map((p) => [p.id, p.destination]));

/** The generated catalogue's rail set for one destination (curation lives in Veil). */
function railAppsFor(destination) {
  return catalogue.apps
    .filter((a) => a.rail && a.destination === destination)
    .map((a) => Object.freeze({ app: a.id, label: a.label, hint: a.hint }));
}

/** The window an id opens: an alias lands on its canonical app, everything else itself. */
function canonicalId(id) {
  return ALIAS_TO[String(id || "")] || String(id || "");
}

/** The destination filed for an app id (alias-resolved), or null when nobody filed it. */
function destinationOf(appId) {
  const app = APPS_BY_ID.get(canonicalId(appId));
  return app ? app.destination : null;
}

/**
 * The OS apps (they open inside AitherOS Online, never as new installables).
 * `destination` is the catalogue's own filing for that app id -- the desk command
 * lands where the app lands, so there is one answer.
 */
const OS_APP_ROWS = Object.freeze([
  Object.freeze({ command: "osapp.family", app: "family", label: "Family", hint: "The household, devices and kids", icon: "home" }),
  Object.freeze({ command: "osapp.learn", app: "learn", label: "Learn", hint: "Lessons and the tutor", icon: "book" }),
  Object.freeze({ command: "osapp.sprite", app: "sprite", label: "Sprite", hint: "Make and animate sprites", icon: "image" }),
  Object.freeze({ command: "osapp.academy", app: "classroom", label: "Academy", hint: "Courses and classes", icon: "book" }),
  Object.freeze({ command: "osapp.spaces", app: "spaces", label: "Spaces", hint: "Shared spaces and boards", icon: "grid" }),
]);

/** The agent apps the rail carries (catalogue: destination "agents"). */
const AGENT_APPS = Object.freeze(railAppsFor("agents"));
const SPACE_APPS = Object.freeze(railAppsFor("worlds"));
const PLATFORM_APPS = Object.freeze(railAppsFor("platform"));
/** Kept as an exported name: Sentry is filed under Platform now, so this is empty. */
const SECURITY_APPS = Object.freeze([]);

/**
 * The workspace (owner, 2026-10-04: "the old /workspace surface / UI / apps =
 * BusinessPilot + Aitherium managed agents + ... + local fleet config + MDM for
 * phones / tablets / laptops ... anything that runs awdk"). Pages of the signed-in
 * Workspace (app.aitherium.com), opened in the pinned Workspace tab. Paths are a fixed
 * list; the workspace's own auth decides what each shows. Each row names its
 * destination, because these are ROUTES, not Veil windows.
 */
const WORKSPACE_PAGES = Object.freeze([
  // Mail (MAIL-3, 2026-10-29): the desk had no mail surface at all. /workspace/mail is the
  // route-map door onto the mail view (/workspace/one?tab=mail), which reads the owner's
  // real mailbox (aitheros-mail); the site's RBAC decides who may open it.
  Object.freeze({ path: "/workspace/mail", label: "Mail", hint: "Your inbox: the real mail, unread first", destination: "talk" }),
  // Pages (one-app plan slice 3, owner 2026-11-24 "slack + notion"): AitherOne's docs,
  // canvas, brain and roadmap, in the pinned Workspace tab like every row here.
  Object.freeze({ path: "/workspace/one", label: "Pages", hint: "AitherOne: docs, canvas, brain and roadmap", destination: "work" }),
  Object.freeze({ path: "/workspace/members", label: "Members", hint: "People in your workspace", destination: "work" }),
  Object.freeze({ path: "/workspace/business", label: "BusinessPilot", hint: "Your business, run by agents", destination: "work" }),
  Object.freeze({ path: "/workspace/agents", label: "Managed agents", hint: "Your Aitherium-managed agents", destination: "agents" }),
  Object.freeze({ path: "/workspace/routines", label: "Routines", hint: "What runs on a schedule", destination: "build" }),
  Object.freeze({ path: "/workspace/runs", label: "Runs", hint: "Every agent run", destination: "build" }),
  Object.freeze({ path: "/workspace/skills", label: "Skills", hint: "Installed, learned and community skills", destination: "build" }),
  Object.freeze({ path: "/workspace/fleet", label: "Fleet instances", hint: "Your agent fleet: instances and telemetry", destination: "platform" }),
  Object.freeze({ path: "/workspace/fleet/provision", label: "Provision", hint: "Stand up a new instance", destination: "platform" }),
  Object.freeze({ path: "/workspace/nodes", label: "Nodes", hint: "Every machine running awdk", destination: "platform" }),
  Object.freeze({ path: "/workspace/infrastructure", label: "Infrastructure", hint: "Nodes, tunnels, the stack", destination: "platform" }),
  Object.freeze({ path: "/settings/connected-devices", label: "Devices", hint: "Phones, tablets and laptops you connected", destination: "platform" }),
  Object.freeze({ path: "/settings/wallet", label: "Wallet", hint: "Link your Solana wallet (you sign; no key leaves it)", destination: "platform" }),
  Object.freeze({ path: "/workspace/self-host", label: "Self-host", hint: "Run it on your own machines", destination: "platform" }),
  Object.freeze({ path: "/workspace/packs/licenses", label: "Licenses", hint: "Your packs and licenses", destination: "platform" }),
]);

/**
 * Security (owner, 2026-10-04: "aitherfirewall / sentinel / sentry / chaos + awfirewall /
 * awtunnel"). Sentry is an Online app (filed under Platform); Chaos is a page of the
 * signed-in site. The firewall and tunnel BRICKS (awwall, awtunnel) are on the Bricks
 * page with the rest of the stack.
 */
const SECURITY_PAGES = Object.freeze([
  Object.freeze({ path: "/chaos", label: "Chaos", hint: "Chaos drills: break it on purpose, watch it heal", destination: "platform" }),
]);

/**
 * Observability, the owner's (owner, 2026-10-04: "tunnel / pulse / grafana integrated for
 * my entitlements"). Grafana and Prometheus run on THIS machine's fleet, on loopback, and
 * open as web tabs. They are PLATFORM rows: the separate "Observability" heading was
 * where Tunnel and Pulse were listed a second time (2026-10-29). Shown only when the
 * desk is linked as the platform owner (adk link role).
 */
const OWNER_LOCAL = Object.freeze([
  Object.freeze({ url: "http://127.0.0.1:3002/", label: "Grafana", hint: "Live dashboards: models, tools, GPU, end to end", destination: "platform" }),
  Object.freeze({ url: "http://127.0.0.1:9090/prometheus/", label: "Prometheus", hint: "Every scrape target and series", destination: "platform" }),
]);

/**
 * Command & control, the platform owner's (owner, 2026-10-04: "command / control all of
 * my platform tenants / customer workspaces / users ..."). Pages of the signed-in
 * site; shown, and opened, only when the desk is linked as owner -- and the site's own
 * RBAC still decides each page.
 */
const ADMIN_PAGES = Object.freeze([
  // Each row opens the page that actually renders it (audited 2026-10-10): the /admin/*
  // spellings are retired redirects (route-map.yaml), and the desktop boot turned every
  // /admin/* into the generic admin hub, so Users, Security and the rest landed on an
  // empty desktop. The canonical Mission Control views open straight in place.
  Object.freeze({ path: "/mission-control?tab=tenants", label: "Tenants", hint: "Every customer workspace", destination: "platform" }),
  Object.freeze({ path: "/mission-control?tab=tenants&view=users", label: "People & customers", hint: "Users, tenants and paying customers, joined", destination: "platform" }),
  Object.freeze({ path: "/mission-control?tab=tenants&view=entitlements", label: "Entitlements", hint: "Who may use what", destination: "platform" }),
  Object.freeze({ path: "/mission-control?tab=tenants&view=licensing", label: "Licensing", hint: "Licenses and packs", destination: "platform" }),
  Object.freeze({ path: "/mission-control?tab=moderation&view=spaces", label: "Moderation", hint: "Reported spaces and Relay messages", destination: "platform" }),
  // Support and feedback are forum boards (Relay categories `support`, `ideas`): one
  // surface with the community boards, not two rows (owner, 2026-10-10).
  Object.freeze({ path: "/?channel=people&board=support", label: "Support & forums", hint: "Support, feedback and the community boards", destination: "talk" }),
  Object.freeze({ path: "/mission-control?tab=support", label: "Support desk", hint: "Tickets, requests and the outbox", destination: "platform" }),
  Object.freeze({ path: "/relay", label: "Relay", hint: "AitherRelay: channels, DMs, rooms", destination: "talk" }),
  Object.freeze({ path: "/mission-control?tab=moderation&view=marketplace", label: "Marketplace review", hint: "Packs and apps waiting for review", destination: "platform" }),
  Object.freeze({ path: "/mission-control?tab=tenants&view=registrations", label: "Registrations", hint: "New sign-ups", destination: "platform" }),
  Object.freeze({ path: "/mission-control?tab=platform&view=security", label: "Security", hint: "Platform security posture", destination: "platform" }),
  // GPU (owner 2026-10-29: "MAKE SURE IT'S ALL TRANSPARENT"): who holds the card, why a
  // lease waited or was refused, the last 20 decisions. Read-only.
  Object.freeze({ path: "/mission-control?tab=platform&view=gpu", label: "GPU", hint: "Who holds the card, and every grant, refusal and eviction", destination: "platform" }),
  Object.freeze({ path: "/mission-control", label: "Platform", hint: "Mission Control: the platform admin home", destination: "platform" }),
]);

function isAdminPage(p) {
  return ADMIN_PAGES.some((a) => a.path === String(p || ""));
}

function isOwnerLocal(url) {
  return OWNER_LOCAL.some((o) => o.url === String(url || ""));
}

function isWorkspacePage(p) {
  const want = String(p || "");
  return WORKSPACE_PAGES.some((w) => w.path === want) || SECURITY_PAGES.some((w) => w.path === want);
}

/** May the desk open `id` as an Online app? The rail's catalogue is the fence. */
function isAgentApp(id) {
  const want = canonicalId(id);
  return catalogue.apps.some((a) => a.rail && a.id === want);
}

/**
 * The layers, innermost first. Each row says what it is and the ONE thing a click
 * does, so the stack the owner described is visible instead of implied.
 */
const LAYERS = Object.freeze([
  Object.freeze({ key: "shell", label: "awsh", hint: "The shell: terminal tabs, Claude Code, Aither, Codex", page: "terminal" }),
  Object.freeze({ key: "avatar", label: "Avatar", hint: "Dock it here, or float it on the desktop", command: "avatar.dock" }),
  Object.freeze({ key: "browser", label: "Browser", hint: "This window: pages, tabs, the agent panel" }),
  // In the browser, the Online layer is AitherOS Online drawn OVER the page (awconnect's
  // overlay, browser-overlay.cjs; Alt+O). Around the whole screen stays in the Aither menu.
  // Its ⇱ detaches it onto the real desktop (the desk's click-through overlay window);
  // a click on the layer brings it back over the page.
  Object.freeze({ key: "online", label: "Online", hint: "AitherOS Online over this page (Alt+O); ⇱ detaches it onto your desktop", action: "overlay", detach: "overlay-detach" }),
]);

/**
 * Every rail row, grouped BY DESTINATION. A row is a PAGE (opens aither://<id>), a
 * COMMAND (an id from RAIL_COMMANDS), an ONLINE app (opens in the pinned Online tab)
 * or a WEB page (workspace/admin/local).
 *
 * DEDUPE: the key is what a click OPENS -- `kind:canonical` for an app, the id for a
 * pane, the path for a page, the url for a loopback page. Two rows with one key are
 * one row. When the duplicates disagree on which id to show, the canonical id wins
 * (so the Agents window is "Agents", never "Lyra").
 *
 * @param {Array<object>} panes console-window.cjs PANES
 * @param {{activePane?: string|null}} [opts]
 */
/**
 * The identity of a row: what a click OPENS. Two rows with one key are one row.
 * Exported so a test can assert it CAN collide (a duplicated row is detected) and
 * that today's rail has no collision -- a dedupe nobody can show failing is a comment.
 */
function railRowKeys(row) {
  const idKey = `${row.kind}:${row.canonical}`;
  // The owner reads LABELS: "Files" as a pane and "Files" as an Online app in the same
  // destination is the same complaint as Tunnel twice under two headings.
  const labelKey = `${row.destination}|${String(row.label || "").trim().toLowerCase()}`;
  return [idKey, labelKey];
}

function railSections(panes, { activePane = null, signedIn = true, owner = false, modes = {} } = {}) {
  const rows = [];
  const seen = new Map();

  const push = (row) => {
    const keys = railRowKeys(row);
    const at = keys.map((k) => seen.get(k)).find((i) => i != null);
    if (at != null) {
      // Prefer the canonical id's own row; otherwise keep the first (generation order).
      const existing = rows[at];
      if (existing.id !== existing.canonical && row.id === row.canonical) rows[at] = row;
      for (const k of keys) if (!seen.has(k)) seen.set(k, at);
      return;
    }
    const at2 = rows.length;
    for (const k of keys) seen.set(k, at2);
    rows.push(row);
  };

  for (const pane of panes || []) {
    if (!pane || typeof pane.id !== "string") continue;
    // Browser utilities (history, bookmarks, downloads, site permissions, clear data)
    // live in the Browser context action verbs / menu, not the OS left rail.
    if (BROWSER_UTILITY_PANES.has(pane.id)) continue;
    push({
      kind: "page", id: pane.id, canonical: pane.id, label: pane.label || pane.id,
      hint: pane.hint || "", icon: pane.icon || null, active: pane.id === activePane,
      destination: PANE_DESTINATION.get(pane.id) || "platform",
      tabOf: pane.tabOf || null,
    });
  }
  // VOICE_ROWS (Talk, Read aloud, Mute my mic, Voices on / off) are action verbs —
  // they stay exported and allowlisted in RAIL_COMMANDS for shortcuts/hotbar/UprizeOS
  // chat & browser verb strips, rather than masquerading as sidebar navigation rows.
  // Rooms (one-app plan slice 3): the company room docked left of the page; the row toggles it.
  push({ kind: "browser", id: "rooms", canonical: "rooms", label: "Rooms", icon: null, active: false,
    hint: "The company room beside the page: channels, DMs and Aither", destination: "talk" });
  // Canonical AGY Workbenches & Hubs under Agents: `openAW`, `AGY Hub`, and all 14
  // canonical workbenches (folding standalone Iris cleanly into `Eusyra (Iris)` -> eusyra.com).
  for (const hub of agyShell.AGY_HUB_LINKS) {
    push({
      kind: "agy", id: hub.id, canonical: hub.id, label: hub.name,
      hint: `${hub.role} (${hub.url})`, icon: hub.icon || "globe", accent: hub.accent || null,
      url: hub.url, active: false, destination: "agents",
    });
  }
  for (const ag of agyShell.AGY_AGENTS) {
    push({
      kind: "agy", id: ag.id, canonical: ag.id, label: ag.name,
      hint: `${ag.role} (${ag.url})`, icon: ag.icon || "agents", accent: ag.accent || null,
      url: ag.url, department: ag.departmentLabel, active: false, destination: "agents",
    });
  }
  // Online apps BEFORE the osapp.* commands: where both exist for one window (Sprite,
  // Spaces), the app row carries the launch-mode chip and the richer door, so it wins
  // the dedupe and the command collapses into it. Retire standalone `builder` ("Iris")
  // in the rendered rail now that Iris is folded into `Eusyra (Iris)` (`https://eusyra.com`).
  const online = (apps) => {
    for (const a of apps) {
      if (a.app === "builder") continue;
      push({ kind: "online", id: a.app, canonical: canonicalId(a.app), label: a.label,
        hint: signedIn ? a.hint : `${a.hint} (sign in to AitherOS Online first)`, icon: null, active: false,
        locked: !signedIn, launch: launchModes.launchModeFor(modes, a.app),
        destination: destinationOf(a.app) || "platform" });
    }
  };
  for (const destination of DESTINATION_ORDER) online(railAppsFor(destination));
  for (const app of OS_APP_ROWS) {
    push({ kind: "command", id: app.command, canonical: app.command, label: app.label, hint: app.hint,
      icon: app.icon, active: false, destination: destinationOf(app.app) || "platform" });
  }
  const pages = (list) => {
    for (const w of list) {
      push({ kind: "workspace", id: w.path, canonical: w.path, label: w.label,
        hint: signedIn ? w.hint : `${w.hint} (sign in to AitherOS Online first)`, icon: null,
        active: false, locked: !signedIn, destination: w.destination || "work" });
    }
  };
  pages(WORKSPACE_PAGES);
  pages(SECURITY_PAGES);
  if (owner) {
    pages(ADMIN_PAGES);
    for (const o of OWNER_LOCAL) {
      push({ kind: "local", id: o.url, canonical: o.url, label: o.label, hint: o.hint, icon: null,
        active: false, destination: o.destination || "platform" });
    }
  }

  const groups = new Map(DESTINATION_ORDER.map((id) => [id, []]));
  for (const row of rows) {
    const dest = groups.has(row.destination) ? row.destination : "platform";
    row.destination = dest;
    groups.get(dest).push(row);
  }
  return DESTINATION_ORDER
    .filter((id) => groups.get(id).length > 0)
    .map((id) => ({ id, name: DESTINATION_LABEL.get(id) || id, rows: groups.get(id) }));
}

/**
 * What the rail RENDERS from railSections(): each section gains `primary`, a capped
 * `rows` page, `hidden` (how many are behind "+N more") and `total` (the real count).
 *
 * The cap is presentation only -- `total` is the uncapped length, so a section with 12
 * rows renders 5 and still says 12. `expanded` is the set of section names the owner
 * unfolded; `page` is the page size. Inside Today the Inbox row (`id === "cards"`) is
 * hoisted to index 0: it is the owner's primary destination and carries the badge.
 *
 * @param {Array<object>} sections railSections() output (or any {name, rows} list)
 * @param {{expanded?: string[], page?: number, primary?: string[]}} [opts]
 */
function railView(sections, { expanded = [], page = SECTION_PAGE, primary = PRIMARY_SECTIONS } = {}) {
  const show = new Set(Array.isArray(primary) ? primary : []);
  const open = new Set(Array.isArray(expanded) ? expanded : []);
  const size = Number.isFinite(Number(page)) && Number(page) > 0 ? Math.floor(Number(page)) : SECTION_PAGE;
  return (Array.isArray(sections) ? sections : []).map((sec) => {
    let rows = Array.isArray(sec.rows) ? sec.rows : [];
    if (sec.name === "Today") {
      const at = rows.findIndex((row) => row && row.id === "cards");
      if (at > 0) rows = [rows[at], ...rows.slice(0, at), ...rows.slice(at + 1)];
    }
    const total = rows.length;
    const visible = open.has(sec.name) ? rows : rows.slice(0, size);
    return { ...sec, rows: visible, primary: show.has(sec.name), hidden: Math.max(0, total - visible.length), total };
  });
}

/** May the rail run this command id? */
/**
 * Is what the owner typed into the address bar a SEARCH rather than an address? Words
 * with a space, or one word with no dot, no scheme and no port. "localhost:3000",
 * "example.com" and "aither://x" are addresses.
 */
function isSearchText(text) {
  const t = String(text || "").trim();
  if (!t || t.length > 500) return false;
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(t)) return false;
  if (/\s/.test(t)) return true;
  return !/[.:/]/.test(t);
}

function railMayRun(id) {
  return RAIL_COMMANDS.includes(String(id || ""));
}

/** The layer strip's rows with live state. */
function layerRows({ docked = false, overlayVisible = false, browserOpen = true, overPages = false } = {}) {
  return LAYERS.map((layer) => ({
    ...layer,
    on: layer.key === "avatar" ? Boolean(docked)
      : layer.key === "online" ? Boolean(overPages || overlayVisible)
        : layer.key === "browser" ? Boolean(browserOpen) : true,
    state: layer.key === "avatar" ? (docked ? "docked" : "floating")
      : layer.key === "online" ? (overPages ? "over pages" : overlayVisible ? "around you" : "off")
        : layer.key === "browser" ? "here" : "ready",
  }));
}

function clamp(value, min, max, fallback) {
  if (value == null || value === "") return fallback;
  const n = Number(value);
  return Number.isFinite(n) ? Math.round(Math.min(max, Math.max(min, n))) : fallback;
}

/**
 * Browser chrome UI density / compactness presets (tab strip, toolbar, bookmarks bar,
 * left rail). `default` matches the original 78 px chrome (34 px tabs + 44 px toolbar)
 * + 30 px bookmarks bar; `auto` picks `comfortable` on 2560+ XWayland HiDPI panels
 * (matching defaultBrowserZoom) and `large` on 4K so tabs stay readable without manual
 * tweaking, while explicit presets persist in browser-layout.json.
 */
const UI_DENSITY_ORDER = Object.freeze(["compact", "default", "comfortable", "large"]);
const UI_DENSITIES = Object.freeze({
  compact: Object.freeze({
    id: "compact", label: "Compact",
    tabbarHeight: 30, tabHeight: 26, tabControlHeight: 22, tabMinWidth: 108, tabMaxWidth: 196, tabFontSize: 11.5, tabCloseSize: 16,
    toolbarHeight: 38, controlHeight: 26, fontSize: 12,
    bookmarksBarHeight: 26, railRowHeight: 26, railIconSize: 20,
    chromeHeight: 68,
  }),
  default: Object.freeze({
    id: "default", label: "Default",
    tabbarHeight: 34, tabHeight: 30, tabControlHeight: 26, tabMinWidth: 120, tabMaxWidth: 220, tabFontSize: 12, tabCloseSize: 18,
    toolbarHeight: 44, controlHeight: 30, fontSize: 13,
    bookmarksBarHeight: 30, railRowHeight: 30, railIconSize: 22,
    chromeHeight: 78,
  }),
  comfortable: Object.freeze({
    id: "comfortable", label: "Comfortable",
    tabbarHeight: 42, tabHeight: 38, tabControlHeight: 32, tabMinWidth: 160, tabMaxWidth: 270, tabFontSize: 13.5, tabCloseSize: 22,
    toolbarHeight: 52, controlHeight: 36, fontSize: 14,
    bookmarksBarHeight: 34, railRowHeight: 36, railIconSize: 26,
    chromeHeight: 94,
  }),
  large: Object.freeze({
    id: "large", label: "Large",
    tabbarHeight: 50, tabHeight: 46, tabControlHeight: 38, tabMinWidth: 192, tabMaxWidth: 320, tabFontSize: 15, tabCloseSize: 24,
    toolbarHeight: 60, controlHeight: 42, fontSize: 15.5,
    bookmarksBarHeight: 40, railRowHeight: 42, railIconSize: 28,
    chromeHeight: 110,
  }),
});

function normalizeUiDensity(raw) {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (s === "auto" || Object.prototype.hasOwnProperty.call(UI_DENSITIES, s)) return s;
  return "auto";
}

function resolveUiDensity(pref = "auto", { baseZoom = 1.0 } = {}) {
  const mode = normalizeUiDensity(pref);
  if (mode !== "auto") return UI_DENSITIES[mode];
  const z = Number(baseZoom) || 1.0;
  if (z >= 1.45) return UI_DENSITIES.large;
  if (z >= 1.2) return UI_DENSITIES.comfortable;
  return UI_DENSITIES.default;
}

function chromeHeightForDensity(densityMetrics, bookmarksBar = false) {
  const m = densityMetrics && typeof densityMetrics === "object" ? densityMetrics : UI_DENSITIES.default;
  return m.chromeHeight + (bookmarksBar ? m.bookmarksBarHeight : 0);
}

/**
 * The owner's layout, sanitized: what browser-layout.json may hold. Anything
 * unknown or out of range falls back, so a hand-edited file cannot wedge the window.
 */
function normalizeLayout(raw = {}) {
  const r = raw && typeof raw === "object" ? raw : {};
  return {
    railWidth: clamp(r.railWidth, RAIL_MIN, RAIL_MAX, RAIL_WIDTH),
    panelWidth: clamp(r.panelWidth, PANEL_MIN, PANEL_MAX, 340),
    // Default collapsed (MAX 3 PANES / zero legacy bloated double-rail chrome); Ctrl+B or ◫ opens on demand.
    railCollapsed: r.railCollapsed !== false,
    panelCollapsed: Boolean(r.panelCollapsed),
    // UI compactness / size preset for browser chrome (tabs, toolbar, bookmarks bar, rail).
    uiDensity: normalizeUiDensity(r.uiDensity),
    // The AitherOS actionbar / taskbar strip is ON by default (users can hide it via Settings).
    taskbar: r.taskbar !== false,
    // The terminal dock: open (dragged height) or its strip; present unless switched off.
    dock: r.dock !== false,
    dockOpen: r.dockOpen === true,
    dockHeight: clamp(r.dockHeight, DOCK_MIN, DOCK_MAX, DOCK_HEIGHT),
    // AitherOS Online drawn over web pages (browser-overlay.cjs): off until asked for.
    overlay: r.overlay === true,
    collapsedSections: Array.isArray(r.collapsedSections)
      ? [...new Set(r.collapsedSections.filter((n) => typeof n === "string" && n.length <= 40))].slice(0, 20) : [],
    // Sections the owner unfolded past the five-row page (railView): same shape, same
    // clamp, so a hand-edited file cannot ask for an unbounded render. Read as a set by
    // railView, so a repeat is harmless and the cap is the only bound that matters.
    expandedSections: Array.isArray(r.expandedSections)
      ? r.expandedSections.filter((n) => typeof n === "string" && n.length <= 40).slice(0, 20) : [],
    // The rail's "More destinations" reveal. It MUST be here: getPrefs() runs the file
    // through this function on every read, so a pref omitted from this object is
    // dropped the moment it is written and the control becomes a dead button.
    railAllSections: r.railAllSections === true,
    // Edge parity toggles in the more-menu. Both default on, and both must be listed
    // here for the reason above: restoreSession was written by the menu and dropped on
    // the next read, so "Reopen my tabs" could never be switched off.
    restoreSession: r.restoreSession !== false,
    translateOffer: r.translateOffer !== false,
    // Where each Online app opens: tab (default) | window | desktop (launch-modes.cjs).
    launchModes: launchModes.normalizeLaunchModes(r.launchModes),
    // The sites whose sign-in the agent may ride (BROWSER-M3, browser-agent-cookies.cjs):
    // empty -- the agent keeps its own session -- until the owner allows a site.
    agentCookieSites: agentCookies.normalizeSites(r.agentCookieSites),
    // The bookmarks bar under the toolbar (Ctrl+Shift+B): off until asked for.
    bookmarksBar: r.bookmarksBar === true,
    // Rooms (one-app plan slice 3): the company room docked LEFT of the page, kept open
    // across restarts until the owner closes it. Off until asked for.
    roomsOpen: r.roomsOpen === true,
    // Which room that pane shows: Relay's company room, or the World (AitherNet).
    // One pane, one sidebar; the source survives a restart like its width.
    roomsSource: ["world", "net"].includes(r.roomsSource) ? r.roomsSource : "relay",
    roomsWidth: clamp(r.roomsWidth, ROOMS_MIN, ROOMS_MAX, ROOMS_WIDTH),
    // Unified AGY 3-Pane Browser Shell prefs (default "agy"; optional "classic" fallback).
    shellMode: agyShell.normalizeShellMode(r.shellMode),
    agySurface: agyShell.normalizeSurface(r.agySurface),
    agyActiveAgent: agyShell.normalizeAgentId(r.agyActiveAgent),
    agyLeftWidth: agyShell.clampLeftWidth(r.agyLeftWidth),
    agyCollapsedDepts: agyShell.normalizeCollapsedDepts(r.agyCollapsedDepts),
    agyContextPushEnabled: r.agyContextPushEnabled !== false,
    // The rest of the layout document (desk-layout.cjs): pane sides, the rail's own
    // arrangement, layer order, presets, detached-window bounds and the canvas boards.
    // Same file, one more key -- never a second store. Required here, not at the top:
    // desk-layout requires this module.
    desk: require("./desk-layout.cjs").normalizeDesk(r.desk),
  };
}

/**
 * The Rooms pane's place: a strip on the LEFT of the page area, the page keeps the rest.
 * The pane never takes more than half the page, and gives way entirely (width 0) when
 * the page area is too narrow to hold both (a phone-width window keeps its page).
 *
 * Args:
 *   page: the page rect from railLayout().
 *   opts.open: the owner's roomsOpen pref.
 *   opts.width: the owner's roomsWidth pref.
 * Returns {rooms, page}: rooms is {x,y,width:0,...} when it is not shown.
 */
function roomsRects(page, { open = false, width = ROOMS_WIDTH } = {}) {
  const p = page && typeof page === "object" ? page : { x: 0, y: 0, width: 0, height: 0 };
  const shut = { rooms: { x: p.x, y: p.y, width: 0, height: p.height }, page: { ...p } };
  if (!open || p.width < ROOMS_MIN * 2 + GUTTER) return shut;
  const w = Math.min(clamp(width, ROOMS_MIN, ROOMS_MAX, ROOMS_WIDTH), Math.floor((p.width - GUTTER) / 2));
  return {
    rooms: { x: p.x, y: p.y, width: w, height: p.height },
    page: { x: p.x + w + GUTTER, y: p.y, width: p.width - w - GUTTER, height: p.height },
  };
}

/** The dock's wanted height from the owner's layout: 0 off, the strip closed, the drag open. */
function dockHeightFor({ dock = true, dockOpen = false, dockHeight = DOCK_HEIGHT } = {}) {
  if (!dock) return 0;
  return dockOpen ? clamp(dockHeight, DOCK_MIN, DOCK_MAX, DOCK_HEIGHT) : DOCK_STRIP_HEIGHT;
}

/**
 * A drag of the dock's edge to `pointerY` (content coordinates): the height it asks
 * for, before railLayout fits it. Dragged past the strip = closed. A dock at the BOTTOM
 * grows upward from above the taskbar; a dock at the TOP grows downward from under the
 * chrome (`top` is where the dock starts: the chrome height).
 */
function dockHeightFromDrag(pointerY, { height, taskbarHeight = 0, side = "bottom", top = 0 }) {
  const y = Number(pointerY || 0);
  const want = Math.round(side === "top" ? y - Number(top || 0) : height - taskbarHeight - y);
  if (!Number.isFinite(want) || want < DOCK_MIN / 2) return { dockOpen: false };
  return { dockOpen: true, dockHeight: clamp(want, DOCK_MIN, DOCK_MAX, DOCK_HEIGHT) };
}

function railWidth(collapsed, width = RAIL_WIDTH) {
  return collapsed ? RAIL_COLLAPSED_WIDTH : clamp(width, RAIL_MIN, RAIL_MAX, RAIL_WIDTH);
}

/**
 * Where every view goes inside the window's content area. Defaults (the owner can move
 * each pane, desk-layout.cjs SIDES):
 *
 *   rail | gutter | page | gutter | panel     (top: chrome, bottom: taskbar)
 *        |        ------ gutter ------
 *        |        dock (page + panel width)
 *
 * `railSide` puts the rail on the left or right edge; `panelSide` puts the panel on
 * either side of the page (always inside the rail: the rail is the window's edge
 * chrome); `dockSide` puts the dock under the page (VS Code's bottom panel) or above
 * it, under the chrome. The dock spans page AND panel; the rail keeps its full height.
 * A tall dock gives way before the page drops under PAGE_MIN_HEIGHT.
 * The gutters are the chrome page's own pixels: the drag handles live there.
 *
 * @param {{width: number, height: number}} content the window's content size
 */
function railLayout(content, { collapsed = false, docked = false, chromeHeight, panelWidth = 340,
  railWidth: wantRail = RAIL_WIDTH, panelCollapsed = false, taskbarHeight = 0, dockHeight = 0,
  bottomInset = 0,
  railSide = "left", panelSide = "right", dockSide = "bottom", avatarSide = "top", layersSide = "bottom",
  layersVisible = true, avatarOrder = 0, layersOrder = 1 }) {
  const width = Math.max(0, Math.floor(content.width || 0));
  const insetB = Math.max(0, Math.floor(Number(bottomInset) || 0));
  const height = Math.max(0, Math.floor(content.height || 0) - insetB);
  const railRight = railSide === "right";
  const effectiveCollapsed = collapsed || (width > 0 && width < NARROW_RAIL_BREAKPOINT);
  const railW = Math.min(railWidth(effectiveCollapsed, wantRail), width);
  const railX = railRight ? width - railW : 0;
  // The inner area: everything that is not the rail, minus the rail's gutter.
  const innerX = railRight ? 0 : railW + GUTTER;
  const innerW = Math.max(0, width - railW - GUTTER);
  const rawPanelW = panelCollapsed ? 0 : Math.min(clamp(panelWidth, PANEL_MIN, PANEL_MAX, 340), Math.floor(innerW / 2));
  // Never crush the center page below PAGE_MIN_WIDTH (e.g. a 720px floating window):
  // when both sidebars cannot leave a readable page, fold the assistant panel away.
  const panelW = (rawPanelW > 0 && innerW - (rawPanelW + GUTTER) < PAGE_MIN_WIDTH) ? 0 : rawPanelW;
  const taskH = Math.min(Math.max(0, taskbarHeight), Math.max(0, height - chromeHeight));
  const room = Math.max(0, height - chromeHeight - taskH);
  const wantDock = Math.max(0, Math.floor(Number(dockHeight) || 0));
  // The strip always fits when there is room for it; an open dock stops at the page's floor.
  const dockH = wantDock ? Math.max(Math.min(wantDock, room - GUTTER - PAGE_MIN_HEIGHT),
    Math.min(DOCK_STRIP_HEIGHT, Math.max(0, room - GUTTER)), 0) : 0;
  const bodyH = Math.max(0, room - (dockH ? dockH + GUTTER : 0));
  const dockTop = dockSide === "top";
  const bodyY = dockTop && dockH ? chromeHeight + dockH + GUTTER : chromeHeight;
  const panelLeft = panelSide === "left";
  const pageW = Math.max(0, innerW - (panelW ? panelW + GUTTER : 0));
  const pageX = panelLeft && panelW ? innerX + panelW + GUTTER : innerX;
  const panelX = panelLeft ? innerX : innerX + innerW - panelW;
  const railRect = { x: railX, y: 0, width: railW, height: height - taskH };
  return {
    rail: railRect,
    page: { x: pageX, y: bodyY, width: pageW, height: bodyH },
    panel: { x: panelX, y: bodyY, width: panelW, height: bodyH },
    taskbar: { x: 0, y: height - taskH, width, height: taskH },
    dock: { x: innerX, y: dockTop ? chromeHeight : height - taskH - dockH, width: innerW, height: dockH },
    avatar: avatarSlot({ width, height: height - taskH }, { collapsed: effectiveCollapsed, docked, railWidth: railW, railX,
      avatarSide, layersSide, layersVisible, avatarOrder, layersOrder }),
    sides: { rail: railRight ? "right" : "left", panel: panelLeft ? "left" : "right", dock: dockTop ? "top" : "bottom" },
  };
}

/** The "Dock the avatar here" row under (or over) the slot: 30 px button + its margins. */
const DOCKROW_HEIGHT = 40;

/**
 * The avatar slot inside the content area, or null when there is none: the rail is
 * collapsed (56 px cannot hold a body) or the avatar is floating. Portrait, as wide
 * as the rail. The slot never eats the layer strip: on a short window it shrinks,
 * and below 160 px it is gone.
 *
 * The slot sits at the TOP of the rail (under the brand row) or at its BOTTOM; the
 * layer strip likewise. When both share a side, `order` says which is nearer the
 * edge (0 = outermost). A hidden layer strip takes no height.
 */
function avatarSlot(content, { collapsed = false, docked = false, railWidth: w = RAIL_WIDTH, railX = 0,
  avatarSide = "top", layersSide = "bottom", layersVisible = true, avatarOrder = 0, layersOrder = 1 } = {}) {
  if (collapsed || !docked) return null;
  const layersH = layersVisible ? LAYERS_HEIGHT : 0;
  const room = Math.floor((content.height || 0) - BRAND_HEIGHT - layersH - 120);
  const width = railWidth(false, w);
  const height = Math.min(Math.round(width * (AVATAR_SLOT_HEIGHT / RAIL_WIDTH)), room);
  if (height < 160) return null;
  const sameSide = layersVisible && layersSide === avatarSide;
  const layersOuter = sameSide && layersOrder < avatarOrder;
  if (avatarSide === "bottom") {
    const below = (layersOuter ? layersH : 0) + DOCKROW_HEIGHT;
    return { x: railX, y: Math.floor((content.height || 0) - below - height), width, height };
  }
  return { x: railX, y: BRAND_HEIGHT + (layersOuter ? layersH : 0), width, height };
}

/**
 * The slot in SCREEN coordinates, for main to put the avatar window on. `contentBounds`
 * is BrowserWindow#getContentBounds() (DIP, screen space), so this is one offset.
 */
function avatarSlotRect(contentBounds, opts) {
  if (!contentBounds) return null;
  const slot = avatarSlot(contentBounds, opts);
  if (!slot) return null;
  return {
    x: Math.round(contentBounds.x + slot.x),
    y: Math.round(contentBounds.y + slot.y),
    width: slot.width,
    height: slot.height,
  };
}

module.exports = {
  AGENT_APPS,
  SPACE_APPS,
  PLATFORM_APPS,
  WORKSPACE_PAGES,
  SECURITY_APPS,
  SECURITY_PAGES,
  OWNER_LOCAL,
  isOwnerLocal,
  ADMIN_PAGES,
  isAdminPage,
  isWorkspacePage,
  isAgentApp,
  GUTTER,
  PANEL_MAX,
  PANEL_MIN,
  RAIL_MAX,
  RAIL_MIN,
  TASKBAR_HEIGHT,
  DOCK_STRIP_HEIGHT,
  DOCK_MIN,
  DOCK_MAX,
  DOCK_HEIGHT,
  PAGE_MIN_HEIGHT,
  PAGE_MIN_WIDTH,
  NARROW_RAIL_BREAKPOINT,
  ROOMS_MAX,
  ROOMS_MIN,
  ROOMS_WIDTH,
  roomsRects,
  dockHeightFor,
  dockHeightFromDrag,
  UI_DENSITY_ORDER,
  UI_DENSITIES,
  normalizeUiDensity,
  resolveUiDensity,
  chromeHeightForDensity,
  normalizeLayout,
  OS_APP_ROWS,
  AVATAR_SLOT_HEIGHT,
  BRAND_HEIGHT,
  LAYERS,
  LAYERS_HEIGHT,
  DOCKROW_HEIGHT,
  RAIL_COLLAPSED_WIDTH,
  RAIL_COMMANDS,
  RAIL_WIDTH,
  canonicalId,
  destinationOf,
  avatarSlot,
  avatarSlotRect,
  layerRows,
  railLayout,
  railMayRun,
  isSearchText,
  railSections,
  railView,
  railRowKeys,
  railAppsFor,
  SECTION_PAGE,
  PRIMARY_SECTIONS,
  BROWSER_UTILITY_PANES,
  VOICE_ROWS,
  DESTINATIONS,
  DESTINATION_ORDER,
  railWidth,
};
