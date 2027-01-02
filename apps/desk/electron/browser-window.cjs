"use strict";

/**
 * browser-window.cjs -- the Aither Browser: a browser window INSIDE awdesk (not a
 * Chromium fork) where an agent browses while the owner watches and can take
 * over, and where the owner can simply browse.
 *
 * Three surfaces in one BrowserWindow, each with the least privilege it needs:
 *
 *   window webContents  browser-chrome.html + browser-chrome-preload.cjs: URL bar,
 *                       back/forward/reload, the "Agent is driving" banner and
 *                       the Take over / Let the agent continue button.
 *   page views          ONE WebContentsView PER TAB. A WEB tab lives in the
 *                       browser's OWN partition, contextIsolation, sandbox, no
 *                       node, and NO preload -- web content gets no bridge into
 *                       the desk at all. Tabs belong to whoever opened them
 *                       (browser-tabs.cjs): an agent drives only its own tabs.
 *   aither:// tabs      THE CONSOLE (plan slices 8+9). Every Aither Console pane is
 *                       a page, aither://<pane> (browser-internal.cjs), in its own
 *                       INTERNAL partition -- the only session that resolves the
 *                       scheme -- with ONLY that pane's preload. A web tab can
 *                       neither navigate to nor frame one, and an internal tab
 *                       sends any web link to a new web tab. Hosted panes
 *                       (AitherOS Online) open as HOSTED tabs in the pane's own
 *                       signed-in partition. Inbox, AitherOS Online and Workspace
 *                       are pinned at the front of the strip.
 *   panel view          ONE self-contained, swappable assistant view, created by
 *                       createAssistantPanel() -- the Connect panel,
 *                       connect-panel.html (awconnect's side panel in the desk:
 *                       chat about the page with history, quick actions, "Do it"
 *                       for an agent, Open in Chrome, downloads, and the Agents
 *                       tab: live sessions, open cards answerable in place, the
 *                       room -- agents-panel.cjs). It hands the
 *                       page, fenced as untrusted data, to the desk's one
 *                       CommandAgent. Swapping it changes ASSISTANT_PANEL and
 *                       nothing else. Take over lives on the toolbar, not the
 *                       panel, so a swapped panel cannot lose it.
 *
 * Every decision (URL scheme, permissions, the take-over gate, the ask prompt)
 * lives in browser-policy.cjs so it is tested without a window; this module is
 * the Electron wiring. Agent control arrives through mcp-server.cjs's browser_*
 * tools -> browserAgent() -> the gate -> the driver below.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const policy = require("./browser-policy.cjs");
const internal = require("./browser-internal.cjs");
const contextPush = require("./browser-context-push.cjs");
const { TabSet, agentTabView } = require("./browser-tabs.cjs");
const libraryMod = require("./browser-library.cjs");
const { createLibrary } = libraryMod;
// The library pages (aither://history, bookmarks, downloads, permissions, clear-data) and
// the per-site permission prompt. Both pure; this module installs their host.
const libraryPages = require("./browser-library-pages.cjs");
const sitePermissions = require("./browser-permissions.cjs");
// The high-impact Edge gaps (2026-11-13): a plain Chrome user agent, page full screen and
// Copy buttons, popups that keep their opener, and links that open another app.
const browserUa = require("./browser-user-agent.cjs");
const quietGrants = require("./browser-quiet-grants.cjs");
const fullscreenMod = require("./browser-fullscreen.cjs");
const popups = require("./browser-popups.cjs");
const externalApps = require("./browser-external-apps.cjs");
const pageErrors = require("./browser-page-errors.cjs");
const { createDownloads } = require("./browser-downloads.cjs");
const agentsPanel = require("./agents-panel.cjs");
const rail = require("./browser-rail.cjs");
const agyShell = require("./browser-agy-shell.cjs");
const launchModes = require("./launch-modes.cjs");
const taskbar = require("./browser-taskbar.cjs");
const extensions = require("./browser-extensions.cjs");
const overlayMod = require("./browser-overlay.cjs");
const deskTenant = require("./desk-tenant.cjs");
const tenantApps = require("./tenant-apps.cjs");
const tabDiscard = require("./tab-discard.cjs");
// Split panes ("stages"): the pure layout math for two or three side-by-side pages.
const panes = require("./browser-panes.cjs");
const terminalWindow = require("./terminal-window.cjs");
// Dock terminals and folders INTO the container (the split pane, the "+" picker, drops):
// the pure decisions live there; this file owns only the views and the window.
const dockIn = require("./dock-in-model.cjs");
const agentSessions = require("./browser-agent-cookies.cjs");
// The layout document (pane sides, presets, the rail's arrangement, detached bounds,
// canvas boards) -- one more key of browser-layout.json, never a second store.
const deskLayout = require("./desk-layout.cjs");
// Edge parity (owner 2026-11-13, "close the gaps"): keys, right-click, find, zoom, print,
// InPrivate, session restore, translate, DRM hand-off. The pure parts live there.
const everyday = require("./browser-everyday.cjs");
// Protected video and music (Widevine): the castLabs build installs the CDM; this module
// is the only one that touches Electron's `components`, and it is inert on stock Electron.
const widevineMod = require("./browser-widevine.cjs");
const workspaceMod = require("./browser-workspace.cjs");
// STAGES: a named, saved arrangement of this window's tabs (and, later, its splits and
// terminal sessions) bound to one workspace. Its own file, userData/stages.json --
// browser-layout.json drops any key it does not name, so a stage document written there
// would vanish on the next read. Pure model and store: browser-stages.cjs.
const browserStages = require("./browser-stages.cjs");
const { createSurfaceState } = require("./surface-state.cjs");
let knowledgeImpl = null;
function knowledgeClient() {
  if (!knowledgeImpl) knowledgeImpl = require("./knowledge-client.cjs").createKnowledgeClient();
  return knowledgeImpl;
}

const PARTITION = "persist:aither-browser";
/** The agent's OWN session (BROWSER-M3, browser-agent-cookies.cjs): its tabs ride this. */
const AGENT_PARTITION = agentSessions.AGENT_PARTITION;
const CHROME_HEIGHT = 78; // tab strip (34) + toolbar (44, the agent indicator lives in it); browser-chrome.html matches
/** The bookmarks bar under the toolbar (Ctrl+Shift+B, off by default); browser-chrome.html #bmbar matches. */
const BOOKMARKS_BAR_HEIGHT = 30;
// The assistant panel: one HTML file + one preload. Point these at the awkit
// Connect panel to swap it (see createAssistantPanel).
const ASSISTANT_PANEL = Object.freeze({
  // The Connect panel (2026-10-03): awconnect's side panel, in the desk's browser --
  // chat about the page with history, quick actions, "have an agent do it", open in
  // Chrome, and the downloads shelf.
  html: "connect-panel.html",
  preload: "connect-panel-preload.cjs",
});
// Page scripts run in an isolated world: the page's own JS cannot patch
// querySelector/click under the agent (they share the DOM, not the globals).
const ISOLATED_WORLD_ID = 1017;
const READ_TEXT_CHARS = 20_000;
const READ_LINKS = 60;
const IDLE_WAIT_MS = 10_000;
/** browser_snapshot lists at most this many elements; `truncated` says when it cut. */
const SNAPSHOT_MAX = 200;
/** A page that settles is pushed to AitherDesktop once, this long after it stops loading. */
const CONTEXT_PUSH_DELAY_MS = 1500;
/** browser_screenshot is scaled down to this width so one image stays readable in a turn. */
const SCREENSHOT_MAX_WIDTH = 1280;
/** PRESSABLE_KEYS (browser-policy) -> Electron sendInputEvent keyCode. */
const KEY_CODES = Object.freeze({
  Enter: "Enter", Tab: "Tab", Escape: "Escape", Space: "Space", Backspace: "Backspace", Delete: "Delete",
  ArrowUp: "Up", ArrowDown: "Down", ArrowLeft: "Left", ArrowRight: "Right",
  PageUp: "PageUp", PageDown: "PageDown", Home: "Home", End: "End",
});

function electron() {
  return require("electron");
}

let win = null;
/** tab id -> its WebContentsView. The TabSet decides; this map only holds the views. */
const views = new Map();
let tabs = new TabSet();
let panelView = null;
let ipcWired = false;
let internalReady = false;
/** What main injects so aither:// pages resolve (configureInternal). */
let internalConfig = { rendererUrl: "", hostedUrl: null, hostedPrepare: null, beforeInternal: null,
  workspaceUrl: null, modelFile: null, homeFor: null };
/** The inbox count, shown on the pinned Inbox tab and the taskbar button. */
let inbox = { count: 0, image: null, tooltip: "" };
let askAgent = null;
let agentHandle = null;
/**
 * The Connect panel's Agents tab: {view(), check(id, choice), answer(id, choice, win)}.
 * main installs it (setAgentsHost) because the sources -- the session directory,
 * the open cards, the room feed and the ONE answer path the Inbox uses -- live there.
 */
let agentsHost = null;
/**
 * The layers around the browser (owner, 2026-10-04: "awsh -> awdesk/avatar -> browser
 * -> AitherOS Online overlay"). main installs it (setShellHost): whether the avatar is
 * docked in the rail, whether the Online overlay is up, the ONE menu (the tray's) and
 * the rail's allowlisted commands. {docked(), overlayVisible(), popupMenu(win), run(id)}
 */
let shellHost = null;
/**
 * The owner's layout (owner, 2026-10-04: "side bars need to be draggable/customizable"):
 * rail and panel widths, either collapsed, which rail sections are folded, whether the
 * taskbar shows. browser-layout.json in userData; normalizeLayout() sanitizes it.
 */
let prefs = null;
function layoutFile() {
  return path.join(electron().app.getPath("userData"), "browser-layout.json");
}
function getPrefs() {
  if (prefs) return prefs;
  let raw = {};
  try { raw = JSON.parse(require("node:fs").readFileSync(layoutFile(), "utf8")); } catch { /* defaults */ }
  prefs = rail.normalizeLayout(raw);
  return prefs;
}
let prefsTimer = null;
function setPrefs(patch) {
  prefs = rail.normalizeLayout({ ...getPrefs(), ...patch });
  clearTimeout(prefsTimer);
  // A drag sends a width per frame; the file is written once it settles.
  prefsTimer = setTimeout(() => {
    try {
      require("node:fs").mkdirSync(path.dirname(layoutFile()), { recursive: true });
      require("node:fs").writeFileSync(layoutFile(), JSON.stringify(prefs, null, 2));
    } catch { /* best-effort: the next open uses the defaults */ }
  }, 400);
  return prefs;
}
/** A gutter is being dragged: page views are hidden so the chrome page keeps the mouse. */
let dragging = false;
/**
 * Edit-layout mode (the Customize panel's "Edit layout", the palette's layout.edit):
 * every page view steps aside, exactly as during a gutter drag, so the chrome page can
 * draw the panes as labelled boxes with drop zones and handles over the whole window.
 * Not persisted: a restart never comes back in edit mode.
 */
let editingLayout = false;
/**
/**
 * The stage switcher's panel is open (the chrome's stage button). Page views are native
 * children drawn OVER the chrome page, so the panel needs the page area to itself -- the
 * same step-aside a gutter drag and edit-layout use. Not persisted. (A "Stage" in the UI
 * is a saved ARRANGEMENT of tabs, browser-stages.cjs; the identifier `stage` below is the
 * SPLIT of the page area. They are different things.)
 */
let stagingMenu = false;
/** The Tab Manager / Search popover (#tabmanager) is open: page views step aside so it stays above them. */
let tabManagerOpen = false;
/** An AGY inspector popover (Audit Log / Snapshot & Inspect / Library Tools) is open: page views step aside cleanly. */
let agyPopoverOpen = false;
/** Per-session user pane toggle overrides (`"open"` | `"closed"` | `null`) for Rule A & Rule B smart auto-collapse. */
let sessionPaneOverrides = { rail: null, panel: null };
/** Safe data: favicons per tab id, captured from Chromium's page-favicon-updated event. */
const tabFavicons = new Map();
/**
 * A tab is being dragged onto the page area to split it (browser-chrome.html's tab
 * drag). The page views step aside for the gesture -- a view under the cursor would
 * swallow the drop -- and the chrome page draws the left/right drop zones.
 */
let stageDragging = false;
/** Page views give the chrome page the whole window (a drag, edit-layout, a split drag, the stage/tab manager/AGY popover). */
function viewsAside() {
  return dragging || editingLayout || stageDragging || stagingMenu
    || (typeof tabManagerOpen !== "undefined" && tabManagerOpen)
    || (typeof agyPopoverOpen !== "undefined" && agyPopoverOpen);
}

/**
 * The split ("stage") of the page area -- owner, 2026-11-18: "one container with
 * tabs and splits". `null` is the ordinary window: exactly one page, exactly as
 * before. Otherwise `{axis, tabs: [tabId], sizes: [fraction], focus: index}`:
 * `tabs[i]` is the tab pane i shows, `sizes` are its shares of the page area
 * (browser-panes.cjs owns the math) and `focus` is the pane the address bar and
 * the tab strip follow. Every pane is its own WebContentsView; layout() gives each
 * the rect of its pane and hides every tab outside the stage.
 */
let stage = null;
/** The last layoutPanes() answer: state() and the divider drag read one geometry. */
let splitGeometry = null;

/**
 * Panes in their own windows (desk-layout DETACHABLE: the assistant panel, the terminal
 * dock, the taskbar). surface-state.cjs owns WHERE each one is -- the same single owner
 * the console's panes have -- and the pane windows are the oracle it is reconciled
 * against, so a window closed from its own title bar reattaches instead of leaving a
 * hole the layout still reserves.
 */
const paneSurfaces = createSurfaceState(deskLayout.DETACHABLE);
/** pane -> its own BrowserWindow, while detached. */
const paneWindows = new Map();
/** Current right-panel attachment posture ("desk" | "edge" | "float"), reported on /health. */
let panelDetachMode = "desk";
/** The browser window is closing: pane windows go with it and stay "open" for next time. */
let closingBrowser = false;
function paneDetached(pane) {
  return paneSurfaces.presentationOf(pane) === "detached";
}
/** The canvas host (browser-canvas.cjs), made on first use. */
let canvasHost = null;
/** The living desktop's taskbar (browser-taskbar.cjs): its view, and whether its menu is open. */
let taskbarView = null;
let taskbarOpen = false;
/** The taskbar page's open/closed signal, rate-limited (browser-taskbar.cjs createOpenSignal). */
let openSignal = null;
let taskbarStatus = "off";
/**
 * The terminal dock (owner, 2026-10-28): aither://terminal/?dock=1 along the bottom of
 * every page, above the taskbar. It IS the terminal page, so terminal-window.cjs's
 * sender check passes it and nothing else. "off" | "loading" | "ok" | "unavailable".
 */
let dockView = null;
let dockStatus = "off";
const DOCK_URL = "aither://terminal/?dock=1";
/**
 * The SPLIT PANE (dock-in slice 2): one second pane beside the active tab, so a docked
 * terminal can be moved INTO the container instead of opening a whole new tab. It is a
 * WebContentsView of an aither:// page (dockIn.moveToSplitUrl / asSplitUrl) placed by
 * layout()'s splitRects. `axis` splits left/right or top/bottom; `ratio` is the active
 * tab's share. One pane is enough to be useful and small enough to merge.
 */
let splitView = null;
const dockSplitState = { axis: "vertical", ratio: 0.5 };
/**
 * Popped-out tabs (owner, 2026-10-04: "pop out any screen into its own floating window").
 * tab id -> its own BrowserWindow. The tab stays in the TabSet (same owner, same agent
 * rules); only its VIEW lives in the pop window. Closing that window docks it back.
 */
const POPOUT_BAR_HEIGHT = 30;
const popped = new Map();
const poppedMeta = new Map();
/** awconnect loaded into the web partition (browser-extensions.cjs): {ok, id, version} | {ok: false, error}. */
let awconnect = { ok: false, error: "not loaded yet" };
let awconnectLoading = null;
function ensureAwconnect() {
  if (awconnect.ok || awconnectLoading) return awconnectLoading;
  const ses = electron().session.fromPartition(PARTITION);
  awconnectLoading = extensions.loadAwconnect(ses).then((result) => {
    awconnect = result;
    awconnectLoading = null;
    if (result && result.ok && getPrefs().shellMode === "agy" && alive(panelView) && panelSurfaceMode === "connect") {
      void dockAwcopilotInRightPane(panelView, result).catch(() => {});
    }
    pushState();
    return result;
  });
  return awconnectLoading;
}

/** Is `url` a page of an extension loaded into the web session (awconnect or one you added)? */
function isLoadedExtensionPage(url) {
  try {
    const parsed = new URL(String(url || ""));
    if (parsed.protocol !== "chrome-extension:") return false;
    const ses = electron().session.fromPartition(PARTITION);
    const api = ses.extensions || ses;
    return Boolean(typeof api.getExtension === "function" && api.getExtension(parsed.hostname));
  } catch {
    return false;
  }
}

/** An extension's own page (side panel, else popup) as a tab of yours, reusing one open on it. */
function openExtensionUi(id) {
  const ses = electron().session.fromPartition(PARTITION);
  const api = ses.extensions || ses;
  const ext = typeof api.getExtension === "function" ? api.getExtension(String(id || "")) : null;
  if (!ext) return { ok: false, error: "no such extension" };
  const url = extensions.uiUrl(ext.id, extensions.uiPath(ext.manifest));
  const open = tabs.tabs.find((t) => t.kind === "extension" && (viewOf(t.id) || { webContents: { getURL: () => "" } })
    .webContents.getURL().startsWith(`chrome-extension://${ext.id}/`));
  if (open) {
    showTab(open.id);
    return { ok: true };
  }
  const opened = openTab("you", url, { kind: "extension", label: ext.name || "extension" });
  return opened.ok ? { ok: true } : { ok: false, error: opened.error };
}

/**
 * Open awconnect / awcopilot's UI.
 * In unified AGY 3-Pane mode (`shellMode === "agy"`), docks `chrome-extension://<id>/sidepanel.html`
 * directly inside the right `.agy-resizer` companion WebContentsView beside the active web tab
 * (falling back cleanly to loopback `/copilot/` or the built-in AGY Companion view when unstaged).
 * In Classic mode (or `asTab: true`), preserves `openExtensionUi(loaded.id)` tab opening cleanly.
 */
async function openAwconnect({ asTab = false } = {}) {
  const loaded = awconnect.ok ? awconnect : await ensureAwconnect();
  if (getPrefs().shellMode === "agy" && !asTab && win && !win.isDestroyed() && alive(panelView)) {
    sessionPaneOverrides.panel = "open";
    if (getPrefs().panelCollapsed) setPrefs({ panelCollapsed: false });
    if (paneDetached("panel")) attachPane("panel");
    const docked = await dockAwcopilotInRightPane(panelView, loaded);
    layout();
    pushState();
    if (alive(panelView)) {
      try { panelView.webContents.focus(); } catch { /* ignore */ }
    }
    if (docked && docked.ok) return docked;
    // Built-in AGY Companion view stays live in panelView even when extension isn't staged.
    return {
      ok: true,
      docked: true,
      mode: panelSurfaceMode,
      fallback: true,
      note: (loaded && loaded.error) || "awcopilot extension not staged; using built-in AGY Companion",
    };
  }
  if (!loaded || !loaded.ok) return { ok: false, error: (loaded && loaded.error) || "awconnect is not loaded" };
  return openExtensionUi(loaded.id);
}
/** Told whenever the window moves, resizes, hides or closes (main re-seats the docked avatar). */
const geometryListeners = new Set();
function notifyGeometry(reason) {
  for (const listener of geometryListeners) {
    try { listener(reason); } catch { /* one listener never stops the others */ }
  }
}
/** Is the desk linked as the platform OWNER? Unknown counts as no: the owner-only rows stay hidden. */
function hostOwner() {
  try { return Boolean(shellHost && typeof shellHost.isOwner === "function" && shellHost.isOwner()); } catch { return false; }
}
/** Is the Online partition signed in (the desk's account)? Unknown counts as yes: the platform still gates. */
function hostSignedIn() {
  try { return !shellHost || typeof shellHost.signedIn !== "function" || Boolean(shellHost.signedIn()); } catch { return true; }
}
let engineBridges = { obscura: null, chuzz: null, proton: null };
function setEngineBridges(bridges = {}) {
  engineBridges = {
    obscura: bridges && bridges.obscura ? bridges.obscura : engineBridges.obscura,
    chuzz: bridges && bridges.chuzz ? bridges.chuzz : engineBridges.chuzz,
    proton: bridges && bridges.proton ? bridges.proton : engineBridges.proton,
  };
}

/**
 * True when the Linux/Hyprland compositor explicitly mutes awdesk's separate
 * `AitherOS` avatar window into `special:desk-nudge-muted` (or AWDESK_DISABLE_ORB=1).
 * In that case reserving a 360px top-left avatar slot leaves a giant empty void.
 */
function isAvatarHiddenByOs({
  env = process.env,
  platform = process.platform,
  fsImpl = fs,
  home = os.homedir(),
} = {}) {
  if (platform !== "linux") return false;
  if (env && String(env.AWDESK_FORCE_DOCKED_AVATAR || "").trim() === "1") return false;
  const orbRaw = env && env.AWDESK_DISABLE_ORB;
  if (orbRaw != null && ["1", "true", "yes", "on"].includes(String(orbRaw).trim().toLowerCase())) {
    return true;
  }
  try {
    const ruleFile = path.join(home, ".config", "hypr", "conf.d", "72-desk-avatar-clickthrough.conf");
    if (fsImpl.existsSync(ruleFile)) {
      const txt = fsImpl.readFileSync(ruleFile, "utf8");
      if (/special:desk-nudge-muted/.test(txt) && /title:\^\(Aither\|AitherOS\)\$/.test(txt)) {
        return true;
      }
    }
  } catch { /* ignore */ }
  return false;
}

/**
 * Default zoom factor for AitherBrowser subviews (web pages, Connect panel, terminal dock).
 * Under Linux XWayland + Hyprland `force_zero_scaling = true` on HiDPI panels
 * (e.g. 2560x1600 @ 1.33x reported as width>=2200, scaleFactor=1), 1.0 renders tiny.
 */
function defaultBrowserZoom({ platform = process.platform, displayWidth = 0, scaleFactor = 1 } = {}) {
  const sf = Number(scaleFactor) || 1;
  const w = Number(displayWidth) || 0;
  if (platform === "linux" && sf <= 1.05 && w >= 2200) {
    return w >= 3200 ? 1.5 : 1.25;
  }
  return 1.0;
}

function resolveBrowserBaseZoom() {
  try {
    const scr = electron().screen;
    const disp = scr && typeof scr.getPrimaryDisplay === "function" ? scr.getPrimaryDisplay() : null;
    if (disp) {
      return defaultBrowserZoom({
        platform: process.platform,
        displayWidth: (disp.size && disp.size.width) || 0,
        scaleFactor: disp.scaleFactor || 1,
      });
    }
  } catch { /* headless / tests */ }
  return 1.0;
}

function applyDefaultViewZoom(wc) {
  if (!wc || (typeof wc.isDestroyed === "function" && wc.isDestroyed())) return;
  const z = resolveBrowserBaseZoom();
  if (z <= 1.01) return;
  const apply = () => {
    try {
      if (!wc.isDestroyed() && typeof wc.setZoomFactor === "function") wc.setZoomFactor(z);
    } catch { /* closing */ }
  };
  apply();
  if (typeof wc.on === "function") {
    wc.on("dom-ready", apply);
  }
}

function hostDocked() {
  if (isAvatarHiddenByOs()) return false;
  try { return Boolean(shellHost && shellHost.docked()); } catch { return false; }
}
let pushTimer = null;
/** History + bookmarks (browser-library.json in userData), opened on first use. */
let library = null;
function getLibrary() {
  if (!library) library = createLibrary({ file: path.join(electron().app.getPath("userData"), "browser-library.json") });
  return library;
}
/** The downloads shelf: every download is a row, including one an agent was refused. */
const downloads = createDownloads();
/** The last AitherDesktop push: {ok, status, url, at} -- shown in state() so a dead feed is visible. */
let lastContextPush = null;
const gate = new policy.AgentGate();
gate.on("change", (snap) => {
  pushState();
  // An agent handing the wheel over must be SEEN: raise the window and flash it.
  if (snap && snap.handoff && win && !win.isDestroyed()) {
    win.show();
    win.focus();
    win.flashFrame(true);
  }
});

/** The home page / new tab: the search page (aither://search), unless DESK_BROWSER_HOME
 *  names another. The tenant's site stays the pinned Online tab (followTenant). */
function homeUrl() {
  return internal.homeUrlFor(process.env, (u) => policy.sanitizeUrl(u));
}

/**
 * The account's workspace host was adopted (or forgotten) mid-run (desk-tenant-auto.cjs):
 * the pinned AitherOS Online tab and the taskbar move to it now, so the owner is not left
 * on the platform OS until the next launch. A tab already on that origin is left alone
 * (its open windows stay). Returns what moved.
 */
function followTenant() {
  const moved = { online: false, taskbar: false };
  if (!win || win.isDestroyed()) return moved;
  try { win.setTitle(deskTenant.decorateTitle("Aither Browser", deskTenant.currentTenant())); } catch { /* closing */ }
  const target = internal.onlineUrl();
  const online = tabs.byKey("online");
  const view = online ? viewOf(online.id) : null;
  if (alive(view)) {
    let here = "";
    try { here = new URL(view.webContents.getURL()).origin; } catch { /* not loaded yet */ }
    if (here && here !== new URL(target).origin) {
      void loadHostedTab(view, target).catch(() => {});
      moved.online = true;
    }
  }
  if (alive(taskbarView)) {
    let here = "";
    try { here = new URL(taskbarView.webContents.getURL()).origin; } catch { /* not loaded yet */ }
    const next = taskbar.taskbarUrl(target);
    if (next && here && here !== new URL(next).origin) {
      void taskbarView.webContents.loadURL(next).catch(() => {});
      moved.taskbar = true;
    }
  }
  return moved;
}

function alive(view) {
  return Boolean(view && view.webContents && !view.webContents.isDestroyed());
}

function viewOf(id) {
  const view = id == null ? null : views.get(id);
  return alive(view) ? view : null;
}

/** The tab on screen (the owner's toolbar, Ask about this page, the context push). */
function activeView() {
  return viewOf(tabs.active);
}

/**
 * The tabs of the ACTIVE stage, with what the strip shows. This is the OWNER's view (the
 * strip, the panel); an agent gets agentTabView(tabList()), which withholds the owner's
 * tabs. A suspended stage's tabs are not here: they are not on screen, not clickable and
 * not what the agent is looking at. Switching stages is what brings them back.
 */
function tabList() {
  const snap = tabs.snapshot();
  const ownerSession = electron().session.fromPartition(PARTITION);
  const active = activeStageId();
  return snap.tabs.filter((t) => tabStage(t.id) === active).map((t) => {
    const view = viewOf(t.id);
    const tab = tabs.get(t.id) || {};
    const url = view ? view.webContents.getURL() : (discarded.get(t.id) || {}).url || "";
    let audible = false;
    try { audible = Boolean(view && view.webContents.isCurrentlyAudible()); } catch { /* gone */ }
    return {
      id: t.id,
      by: t.by,
      kind: t.kind || "web",
      pinned: Boolean(t.pinned),
      systemPinned: Boolean(t.pinned && tab.key),
      label: tab.label || "",
      badge: tab.key === "inbox" && inbox.count > 0 ? inbox.count : 0,
      active: t.id === snap.active,
      agentTarget: t.id === snap.agentTarget,
      url,
      title: view ? view.webContents.getTitle() : (discarded.get(t.id) || {}).title || "",
      favicon: tabFavicons.get(t.id) || "",
      loading: view ? view.webContents.isLoading() : false,
      audible,
      popped: popped.has(t.id),
      // The split pane this tab shows in (0, 1, 2), or -1 when the page is not split
      // or this tab is not one of its panes.
      pane: stageHas(t.id) ? stage.tabs.indexOf(t.id) : -1,
      shared: t.by === "you" && tabs.isShared(t.id, url),
      // An AGENT tab riding the OWNER's cookies because its site is allowed
      // (BROWSER-M3): read from the live session, not from the prefs, so a tab
      // opened before the allow shows where it really is.
      agentSignIn: t.by === "agent" && Boolean(view) && view.webContents.session === ownerSession,
      private: Boolean(tab.private),
    };
  });
}

function state() {
  const view = activeView();
  if (!win || win.isDestroyed() || !view) return { open: false, agent: gate.snapshot(), tabs: [] };
  const wc = view.webContents;
  const history = wc.navigationHistory;
  return {
    open: true,
    url: wc.getURL(),
    title: wc.getTitle(),
    loading: wc.isLoading(),
    canGoBack: history ? history.canGoBack() : false,
    canGoForward: history ? history.canGoForward() : false,
    agent: gate.snapshot(),
    contextPush: lastContextPush,
    tabs: tabList(),
    recentlyClosed: closedTabs.list(),
    // The stage switcher (left of the strip): every stage, the one you are in, and what
    // its workspace binding really means right now (stageScope().live / .reason).
    stages: { list: browserStages.list(getStages()), active: activeStageId(),
      scope: stageScope(), warnings: stagesWarn },
    bookmarked: getLibrary().isBookmarked(wc.getURL()),
    // The chrome page's own height (scales with UI density + bookmarks bar) and density tokens.
    chromeHeight: chromeHeight(),
    uiDensity: uiDensityState(),
    bookmarksBar: getPrefs().bookmarksBar ? libraryMod.barModel(getLibrary().bookmarks()) : null,
    downloads: downloads.list(),
    rail: railState(),
    agy: agyState(),
    // The split, if there is one: each pane's rect and the dividers between them
    // (content coordinates, the same space the chrome page draws in), with the
    // page area beside it so a tab dragged to an edge can size its drop zones.
    split: splitState(),
    pageRect: currentRects().page,
    // "Let the agent use my sign-in" for the page on screen (BROWSER-M3): its site,
    // whether the agent may ride the owner's session there, and every allowed site.
    agentSignIn: agentSessions.stateFor(getPrefs().agentCookieSites, wc.getURL()),
    ...everydayState(wc),
  };
}

/**
 * Send the strip/panel state, at most once per PUSH_MIN_MS (the latest state wins).
 *
 * Every tab event (title, navigation, load start/stop) calls this. A page that rewrites
 * its own title thousands of times a second (two title watchers fighting, measured on a
 * customer's workspace 2026-10-16) turned each write into a full state build plus two
 * IPC sends; the renderers could not drain them and the main process grew without bound.
 */
const PUSH_MIN_MS = 100;
let pushPending = null;
let lastPushAt = 0;
function pushState() {
  if (pushPending) return;
  const wait = Math.max(0, lastPushAt + PUSH_MIN_MS - Date.now());
  pushPending = setTimeout(() => {
    pushPending = null;
    lastPushAt = Date.now();
    pushStateNow();
  }, wait);
}
function pushStateNow() {
  if (win && !win.isDestroyed() && sessionRestored && getPrefs().restoreSession !== false) getSessionStore().save(tabList());
  const payload = state();
  if (win && !win.isDestroyed()) win.webContents.send("desk:browser-state", payload);
  if (alive(panelView)) panelView.webContents.send("desk:browser-state", payload);
}

/**
 * Deny-by-default permissions and agent-time downloads on EVERY page partition:
 * the owner's (PARTITION) and the agent's own (AGENT_PARTITION, BROWSER-M3). The
 * guard is per session -- one hardened session must not leave the next one open.
 */
const hardenedSessions = new WeakSet();
function hardenSession(ses, { owner = false } = {}) {
  if (!ses || hardenedSessions.has(ses)) return;
  hardenedSessions.add(ses);
  // Sites see plain Chrome, not "Electron/39" (browser-user-agent.cjs): this session, and
  // the app-wide fallback a popup and a service worker read.
  browserUa.install(ses, electron().app);
  // Deny by default (policy.allowPermission). Five permissions ASK the owner instead, on
  // the owner's own web tab only, and remember the answer per site (browser-permissions.cjs).
  // `owner` is true for the owner's persistent session only: there, protected media
  // (mediaKeySystem) is granted unasked to the owner's own web tab (standingGrant).
  const grant = { owner: owner === true };
  ses.setPermissionRequestHandler((wc, permission, callback, details) => requestPermission(wc, permission, callback, details, grant));
  ses.setPermissionCheckHandler((wc, permission, origin, details) => checkPermission(wc, permission, origin, details, grant));
  if (typeof ses.setDevicePermissionHandler === "function") ses.setDevicePermissionHandler(() => false);
  // Ads and trackers are cancelled at the network layer (browser-adblock.cjs).
  // The InPrivate session is told apart: a pause chosen there lives in memory only.
  try {
    const inPrivate = ses === electron().session.fromPartition(everyday.INPRIVATE_PARTITION);
    // The workspace policy's request guard rides the same (one per session) listener.
    getAdblock().attach(ses, { onBlocked: () => pushState(), private: inPrivate, guard: (details) => getWorkspace().cancelsRequest(details) });
  } catch {
    // No ad blocking: browsing still works, and the policy's guard still stands.
    try {
      ses.webRequest.onBeforeRequest({ urls: ["http://*/*", "https://*/*", "ws://*/*", "wss://*/*"] },
        (details, callback) => callback({ cancel: getWorkspace().cancelsRequest(details) }));
    } catch { /* a session with no webRequest */ }
  }
  // A download an AGENT triggers lands on the owner's disk unseen; while the agent
  // drives (and the owner has not taken over) downloads are cancelled. The owner
  // takes over to download. Either way it is a ROW on the shelf (browser-downloads):
  // a silent cancel read as "the download button is broken".
  ses.on("will-download", (_event, item, wc) => {
    // A workspace app whose policy turns downloads off: cancelled, said and audited there.
    if (getWorkspace().blocksDownload(item, wc)) return;
    const g = gate.snapshot();
    const meta = { filename: item.getFilename(), url: item.getURL(), total: item.getTotalBytes() };
    if (g.driving && !g.paused) {
      item.cancel();
      downloads.start({ ...meta, blocked: true });
      pushState();
      libraryChanged();
      return;
    }
    const id = downloads.start(meta);
    item.on("updated", (_e, st) => {
      downloads.update(id, { received: item.getReceivedBytes(), total: item.getTotalBytes(),
        state: st === "interrupted" ? "interrupted" : "progressing" });
      pushState();
      libraryChanged();
    });
    item.once("done", (_e, st) => {
      downloads.update(id, { state: st, received: item.getReceivedBytes(), path: item.getSavePath() });
      pushState();
      libraryChanged();
    });
    pushState();
    libraryChanged();
  });
}

async function loadInView(view, url) {
  // `.aither` addresses resolve through the AitherNet Index (aither-address.cjs); a
  // failure anywhere shows a dark page with the reason, never a blank white view
  // (owner 2026-11-08: "why blank white page, I hate it").
  const addr = require("./aither-address.cjs");
  // A workspace app opens in its work tab or not at all (browser-workspace.cjs beforeLoad).
  if (await getWorkspace().beforeLoad(view, url)) return;
  let target;
  try {
    target = await addr.resolveAitherUrl(url);
  } catch (error) {
    if (alive(view)) await view.webContents.loadURL(addr.errorPageUrl(url, String((error && error.message) || error))).catch(() => {});
    throw error;
  }
  // This load shows its own error page below; the tab's did-fail-load must not show a second.
  const wc = view.webContents;
  loaderBusy.add(wc);
  try {
    await view.webContents.loadURL(target);
  } catch (error) {
    // A redirect or a client-side navigation aborts the first load (-3); the
    // page still arrives. Anything else is a real failure.
    if (/ERR_ABORTED|\(-3\)/.test(String(error && error.message))) return;
    if (alive(view) && /^https?:/i.test(String(target))) {
      await view.webContents.loadURL(addr.errorPageUrl(url, String((error && error.message) || error))).catch(() => {});
    }
    throw error;
  } finally {
    loaderBusy.delete(wc);
  }
}
const loaderBusy = new WeakSet(); // pages loadInView is loading right now

// What each view was last given, so an unchanged layout touches no native window. Measured
// on Garg's tenant 2026-10-16: re-setting identical bounds on every pass (and re-seating
// the docked avatar after each) was where a title storm turned into 6 GB of native memory.
const lastBounds = new WeakMap();
const lastVisible = new WeakMap();
let lastLayoutKey = "";
let chromeViewport = null;
let showLayoutTimers = [];

/** Reconcile Electron's getContentBounds() with the rendered chrome viewport.
 *  Under Hyprland/XWayland with force_zero_scaling, BrowserWindow.getContentBounds()
 *  can briefly or persistently report minWidth x minHeight (e.g. 720x480) after map
 *  while browser-chrome.html already fills the full mapped window. */
function reconcileContentBounds(bounds, viewport = null) {
  const b = bounds && typeof bounds === "object"
    ? { x: Number(bounds.x) || 0, y: Number(bounds.y) || 0, width: Math.max(0, Math.floor(Number(bounds.width) || 0)), height: Math.max(0, Math.floor(Number(bounds.height) || 0)) }
    : { x: 0, y: 0, width: 0, height: 0 };
  if (!viewport || typeof viewport !== "object") return b;
  const vw = Math.max(0, Math.floor(Number(viewport.width) || 0));
  const vh = Math.max(0, Math.floor(Number(viewport.height) || 0));
  if (vw > 0 && vh > 0 && (vw > b.width || vh > b.height)) {
    return { x: b.x, y: b.y, width: Math.max(b.width, vw), height: Math.max(b.height, vh) };
  }
  return b;
}

function effectiveContentBounds() {
  if (!win || win.isDestroyed()) return { x: 0, y: 0, width: 0, height: 0 };
  return reconcileContentBounds(win.getContentBounds(), chromeViewport);
}

function clearShowLayoutTimers() {
  for (const t of showLayoutTimers) clearTimeout(t);
  showLayoutTimers = [];
}

function schedulePostShowLayout() {
  clearShowLayoutTimers();
  for (const delay of [80, 300]) {
    const t = setTimeout(() => {
      if (win && !win.isDestroyed()) {
        layout();
        pushState();
      }
    }, delay);
    if (typeof t.unref === "function") t.unref();
    showLayoutTimers.push(t);
  }
}
/** Keep a child WebContentsView filling a popped-out / detached BrowserWindow reliably,
 *  even under Hyprland XWayland (`force_zero_scaling`) where `getContentBounds()` can lag
 *  or clamp to initial/minimum dimensions while the mapped X11 window is larger. */
function attachChildWindowResizer(hostWin, childView, { onResize = null, topInset = 0 } = {}) {
  const inset = Math.max(0, Math.floor(Number(topInset) || 0));
  let lastViewport = null;
  const timers = [];
  const clearTimers = () => {
    while (timers.length) clearTimeout(timers.pop());
  };
  const applyBounds = (vp = lastViewport) => {
    if (!hostWin || hostWin.isDestroyed() || !alive(childView)) return;
    let raw = hostWin.getContentBounds();
    try {
      const cs = typeof hostWin.getContentSize === "function" ? hostWin.getContentSize() : null;
      if (Array.isArray(cs) && cs.length >= 2) {
        raw = {
          ...raw,
          width: Math.max(Number(raw.width) || 0, Number(cs[0]) || 0),
          height: Math.max(Number(raw.height) || 0, Number(cs[1]) || 0),
        };
      }
    } catch { /* ignore */ }
    const rect = reconcileContentBounds(raw, vp);
    if (rect.width <= 0 || rect.height <= 0) return;
    forgetPlacement(childView);
    if (typeof childView.setVisible === "function") childView.setVisible(true);
    childView.setBounds({ x: 0, y: inset, width: rect.width, height: Math.max(1, rect.height - inset) });
  };
  const probeAndFit = () => {
    if (!hostWin || hostWin.isDestroyed() || !alive(childView)) return;
    applyBounds();
    const wc = hostWin.webContents;
    if (wc && typeof wc.isDestroyed === "function" && !wc.isDestroyed() && typeof wc.executeJavaScript === "function") {
      Promise.resolve(wc.executeJavaScript("({width:window.innerWidth||0,height:window.innerHeight||0})", true))
        .then((vp) => {
          if (vp && Number(vp.width) > 0 && Number(vp.height) > 0) {
            lastViewport = { width: Math.floor(Number(vp.width)), height: Math.floor(Number(vp.height)) };
            applyBounds(lastViewport);
          }
        })
        .catch(() => {});
    }
  };
  const scheduleSettle = () => {
    clearTimers();
    for (const delay of [60, 180, 450]) {
      const t = setTimeout(probeAndFit, delay);
      if (typeof t.unref === "function") t.unref();
      timers.push(t);
    }
  };
  const onEvt = () => {
    lastViewport = null;
    probeAndFit();
    if (typeof onResize === "function") onResize();
  };
  probeAndFit();
  scheduleSettle();
  for (const ev of ["resize", "resized", "show", "ready-to-show", "maximize", "unmaximize", "enter-full-screen", "leave-full-screen"]) {
    hostWin.on(ev, onEvt);
  }
  if (hostWin.webContents && typeof hostWin.webContents.on === "function") {
    hostWin.webContents.on("did-finish-load", () => {
      probeAndFit();
      scheduleSettle();
    });
  }
  hostWin.on("closed", clearTimers);
  return { fit: probeAndFit, dispose: clearTimers };
}

function placeView(view, visible, rect) {
  if (lastVisible.get(view) !== visible) {
    lastVisible.set(view, visible);
    view.setVisible(visible);
  }
  if (!visible || !rect) return;
  const prev = lastBounds.get(view);
  if (prev && prev.x === rect.x && prev.y === rect.y && prev.width === rect.width && prev.height === rect.height) return;
  lastBounds.set(view, { x: rect.x, y: rect.y, width: rect.width, height: rect.height });
  view.setBounds(rect);
}

/** Something else placed this view (a pop-out window): the next layout sets it afresh. */
function forgetPlacement(view) {
  lastBounds.delete(view);
  lastVisible.delete(view);
}

function layout() {
  syncPageTaskbars();
  if (!win || win.isDestroyed()) return;
  // The strip and the page area are the ACTIVE arrangement's ("Stage" in the UI). A path
  // outside the strip can still make a suspended tab "active" (a background popup's tab,
  // an agent switching to its own hidden tab); hand the window back to a tab that is
  // really on screen rather than leaving an empty page under a strip with no active row.
  if (tabs.active != null && !inActiveStage(tabs.active)) {
    const visible = tabs.tabs.find((t) => tabStage(t.id) === activeStageId() && !popped.has(t.id));
    if (visible) tabs.activate(visible.id);
  }
  // A split whose tab closed or popped out settles first: a stage of one pane is
  // no stage, and the tab it keeps becomes the page (no half-split left behind).
  stageSettle();
  // The tab made active outside the split takes the focused pane, so the page area
  // and the address bar never disagree. (After the hand-back above, so a suspended
  // arrangement's tab never lands in this arrangement's split.)
  stageAdoptActive();
  // A discarded tab put on screen gets its renderer back first (tab-discard.cjs).
  if (stage) for (const id of stage.tabs) restoreDiscarded(id);
  else restoreDiscarded(tabs.active);
  // The rail (avatar slot, every Aither page, the layer strip) is the chrome page's
  // own left column; page views and the panel sit to its right (browser-rail.cjs).
  // A page in full screen (a video) takes the whole window instead (browser-fullscreen.cjs).
  endStaleFullscreen();
  const contentBounds = effectiveContentBounds();
  const rects = htmlFullscreen.rects(currentRects(), contentBounds, tabs.active);
  // Rooms takes the left of the page area; a page in full screen takes it all back.
  const pageFullscreen = htmlFullscreen.tab() != null && htmlFullscreen.tab() === tabs.active;
  const roomsCut = rail.roomsRects(rects.page, {
    open: Boolean(getPrefs().roomsOpen) && alive(roomsView) && !pageFullscreen, width: getPrefs().roomsWidth,
  });
  rects.page = roomsCut.page;
  if (alive(roomsView)) placeView(roomsView, !viewsAside() && roomsCut.rooms.width > 0, roomsCut.rooms);
  placeFullscreenHint();
  const now = Date.now();
  // A pane in page full screen owns the whole window: the rest of the split hides.
  const fullId = htmlFullscreen.tab();
  if (stage && !(fullId != null && stage.tabs.includes(fullId))) {
    // One geometry for every pane, reused by state() and the divider drag.
    const geo = panes.layoutPanes(rects.page, stage.sizes, stage.axis);
    splitGeometry = geo;
    const inStage = new Set(stage.tabs);
    const paneShown = browserStages.splitPanesShown(stage, inActiveStage, viewsAside());
    for (let i = 0; i < stage.tabs.length; i += 1) {
      const id = stage.tabs[i];
      const view = viewOf(id);
      if (!alive(view) || popped.has(id)) continue;
      // Only panes whose tab is in the ACTIVE arrangement: a suspended arrangement's
      // split is never drawn over this one's.
      const shown = paneShown[i];
      if (shown) { shownAt.set(id, now); thawTab(id); }
      placeView(view, shown, geo.panes[i]);
    }
    // Every tab outside the stage is off screen (its place and address stay); a
    // suspended arrangement's views stay alive, placed hidden.
    for (const [id, view] of views) if (!inStage.has(id)) placeView(view, false);
  } else {
    splitGeometry = null;
    for (const [id, view] of views) {
      if (!alive(view) || popped.has(id)) continue;
      // Only the ACTIVE arrangement's active tab is on screen. A suspended arrangement's
      // views stay alive but placed hidden -- switching back is a filter change, not a reload.
      const shown = id === tabs.active && !viewsAside() && inActiveStage(id);
      if (shown) { shownAt.set(id, now); thawTab(id); }
      placeView(view, shown, rects.page);
    }
  }
  // The split pane (dock-in slice 2): the active tab takes the primary rect and the
  // pane the secondary one. Hidden with the pages when a full-screen page takes over.
  const split = splitShown();
  if (split) {
    const fullscreen = htmlFullscreen.tab() != null && htmlFullscreen.tab() === tabs.active;
    const roomy = !viewsAside() && !fullscreen && rects.page.width >= 360 && rects.page.height >= 240;
    if (roomy) {
      const parts = dockIn.splitRects(rects.page, dockSplitState);
      const activeView = views.get(tabs.active);
      if (alive(activeView) && !popped.has(tabs.active) && inActiveStage(tabs.active)) placeView(activeView, true, parts.primary);
      placeView(split, true, parts.secondary);
    } else {
      placeView(split, false, null);
    }
  }
  // A detached pane lives in its own window (detachPane): this layout leaves it alone.
  if (alive(panelView) && !paneDetached("panel")) placeView(panelView, !viewsAside() && rects.panel.width > 0, rects.panel);
  if (alive(taskbarView) && !paneDetached("taskbar")) {
    const shown = !viewsAside() && rects.taskbar.height > 0;
    // Its Start menu and tray popovers open UPWARD: while one is open the view grows
    // over the page (the page is still there underneath; closing it shrinks back).
    placeView(taskbarView, shown, taskbarOpen ? taskbar.expandedRect(rects) : rects.taskbar);
  }
  if (alive(dockView) && !paneDetached("dock")) placeView(dockView, !viewsAside() && rects.dock.height > 0, rects.dock);
  // The canvas's live app cards follow its tab (shown, hidden, moved, popped out).
  if (canvasHost) canvasHost.relayout();
  // The watermark over a workspace app, and the capture guard, follow the tab on screen.
  getWorkspace().sync();
  // The docked avatar follows the rail only when the rail really moved.
  const key = JSON.stringify([rects.avatar || null, rects.page, win.getContentBounds()]);
  const layoutChanged = key !== lastLayoutKey;
  lastLayoutKey = key;
  if (layoutChanged) notifyGeometry("layout");
}

// ── Split panes: one page area, two or three side-by-side views ──────────────────
// The owner's "one container with tabs and splits" (2026-11-18). A stage is a list
// of tab ids, one per pane; every pane is that tab's existing WebContentsView, so a
// pane keeps the page's state and its sender checks. Nothing about the tab model,
// the agent rules or session storage changes: a pane is a tab.

/** Is this tab one of the stage's panes? */
function stageHas(id) {
  return Boolean(stage && stage.tabs.includes(id));
}

/** The page area the panes divide (content coordinates). */
function stagePageRect() {
  return htmlFullscreen.rects(currentRects(), win.getContentBounds(), tabs.active).page;
}

/**
 * Drop panes whose tab is gone (closed, popped out); a stage of one pane is no
 * stage. The tab it keeps becomes the page, so a split never leaves a dead pane.
 */
function stageSettle() {
  if (!stage) return;
  const focusTab = stage.tabs[stage.focus];
  const keep = [];
  const shares = [];
  stage.tabs.forEach((id, i) => {
    if (!tabs.get(id)) return;
    keep.push(id);
    shares.push(Number(stage.sizes[i]) || 1 / stage.tabs.length);
  });
  if (keep.length === stage.tabs.length && stage.sizes.length === keep.length) {
    const at = keep.indexOf(focusTab);
    if (at >= 0) stage.focus = at;
    return;
  }
  if (keep.length < 2) {
    stage = null;
    splitGeometry = null;
    if (keep.length === 1) tabs.activate(keep[0]);
    return;
  }
  const at = keep.indexOf(focusTab);
  stage.tabs = keep;
  stage.sizes = panes.normalizeSizes(shares, keep.length);
  stage.focus = at >= 0 ? at : Math.min(stage.focus, keep.length - 1);
  tabs.activate(stage.tabs[stage.focus]);
}

/**
 * The page area shows only the stage's panes. Anything that makes another tab the
 * active one (a strip click, a link in a new tab, an agent switching to its tab)
 * therefore takes the focused pane rather than leaving the address bar and the
 * screen disagreeing.
 */
function stageAdoptActive() {
  if (!stage) return;
  const id = tabs.active;
  if (id == null || stageHas(id)) return;
  stage.tabs[stage.focus] = id;
  splitGeometry = null;
}

/** Clicking a pane focuses it: the address bar, the strip and the agent follow. */
function stageFocusTab(id) {
  if (!stage) return false;
  const at = stage.tabs.indexOf(id);
  if (at < 0 || at === stage.focus) return false;
  stage.focus = at;
  tabs.activate(id);
  pushState();
  return true;
}

/** What the chrome page draws for the split: pane rects, dividers and the focus. */
function splitState() {
  if (!stage) return null;
  const fullId = htmlFullscreen.tab();
  if (fullId != null && stage.tabs.includes(fullId)) return null; // one pane is full screen
  const rect = currentRects().page;
  const geo = splitGeometry || panes.layoutPanes(rect, stage.sizes, stage.axis);
  return {
    axis: stage.axis,
    focus: stage.focus,
    panes: stage.tabs.map((id, i) => ({ tabId: id, rect: geo.panes[i] || null })),
    dividers: geo.dividers,
  };
}

/**
 * Split: show a tab in a new pane beside the focused one. From the one-page window
 * the page on screen keeps its place and `id` becomes the new pane; when `id` IS
 * the page on screen (or null) a fresh home tab fills the new pane instead, so
 * "Split right" on the only tab still gives you two panes.
 */
function splitTab(id, side = "right") {
  if (!win || win.isDestroyed()) return { ok: false, error: "The Aither Browser is not open." };
  const direction = side === "left" ? "left" : "right";
  const at = stage ? stage.focus : 0;
  let show = id == null ? null : Number(id);
  if (show != null && !tabs.get(show)) return { ok: false, error: `no tab ${show}` };
  if (show != null && popped.has(show)) return { ok: false, error: "dock that tab into the browser first" };
  if (stage && show != null && stage.tabs.includes(show)) return { ok: false, error: "that tab is already in the split" };
  if (stage && stage.tabs.length >= panes.MAX_PANES) {
    return { ok: false, error: `a page splits into ${panes.MAX_PANES} panes at most; close one first` };
  }
  const base = stage ? stage.tabs[stage.focus] : tabs.active;
  if (base == null || !tabs.get(base)) {
    // Nothing on screen to split beside: open the page instead of a second empty pane.
    const opened = openTab("you", homeUrl(), { activate: true });
    return opened.ok ? { ok: true, panes: [opened.id], tab: opened.id } : opened;
  }
  if (show == null || show === base) {
    // The pane beside the page on screen has nothing of its own to show yet.
    const opened = openTab("you", homeUrl(), { activate: false });
    if (!opened.ok) return opened;
    show = opened.id;
  }
  if (!stage) {
    stage = { axis: "horizontal", tabs: direction === "left" ? [show, base] : [base, show],
      sizes: panes.defaultSizes(2), focus: direction === "left" ? 0 : 1 };
  } else {
    const insertAt = direction === "left" ? at : at + 1;
    stage.tabs.splice(insertAt, 0, show);
    stage.sizes = panes.insertPane(stage.sizes, insertAt);
    stage.focus = insertAt;
  }
  tabs.activate(show);
  layout();
  pushState();
  return { ok: true, panes: stage.tabs.slice(), tab: show };
}

/** Close one pane; its tab stays open in the strip. One pane left collapses the split. */
function closePane(index) {
  if (!stage) return { ok: false, error: "this page is not split" };
  const at = Math.max(0, Math.min(stage.tabs.length - 1, Math.floor(Number(index) || 0)));
  const wasFocus = stage.focus;
  const [id] = stage.tabs.splice(at, 1);
  stage.sizes = panes.removePane(stage.sizes, at);
  if (stage.tabs.length < 2) {
    const keep = stage.tabs[0];
    stage = null;
    splitGeometry = null;
    if (keep != null) tabs.activate(keep);
  } else {
    // Closing a pane the owner was NOT in never moves them off their pane.
    stage.focus = panes.focusAfterRemove(wasFocus, at, stage.tabs.length);
    tabs.activate(stage.tabs[stage.focus]);
  }
  layout();
  pushState();
  return { ok: true, closed: id, panes: stage ? stage.tabs.slice() : [] };
}

/** Remove a tab's pane when the tab closes or pops out; the split settles after. */
function stageRemoveTab(id) {
  const at = stage ? stage.tabs.indexOf(id) : -1;
  if (at < 0) return false;
  const wasFocus = stage.focus;
  stage.tabs.splice(at, 1);
  stage.sizes = panes.removePane(stage.sizes, at);
  if (stage.tabs.length < 2) {
    const keep = stage.tabs[0];
    stage = null;
    splitGeometry = null;
    if (keep != null) tabs.activate(keep);
  } else {
    // The focused pane follows its TAB, not its index: closing another pane (a tab's
    // X in the strip, a pop-out) never steals the owner's focus.
    stage.focus = panes.focusAfterRemove(wasFocus, at, stage.tabs.length);
    tabs.activate(stage.tabs[stage.focus]);
  }
  return true;
}

/** Close the whole split: the focused pane keeps the page area. */
function unsplitStage() {
  if (!stage) return { ok: true };
  const keep = stage.tabs[stage.focus] != null ? stage.tabs[stage.focus] : stage.tabs[0];
  stage = null;
  splitGeometry = null;
  if (keep != null) tabs.activate(keep);
  layout();
  pushState();
  return { ok: true };
}

/**
 * A divider drag: `index` is the divider between pane index and index+1, `x` the
 * pointer in content coordinates. Only the two neighbours trade width; the rest
 * keep their shares. Nothing is pushed mid-drag (the chrome page moves the divider
 * element itself); the state follows when the drag ends.
 */
function stageResize(index, x) {
  if (!stage) return { ok: false, error: "this page is not split" };
  const rect = stagePageRect();
  const horizontal = stage.axis !== "vertical";
  const nth = Math.floor(Number(index));
  const geo = panes.layoutPanes(rect, stage.sizes, stage.axis);
  const divider = geo.dividers.find((d) => d.index === nth) || null;
  if (!divider) return { ok: false, error: "no such divider" };
  const pointer = Number(x);
  if (!Number.isFinite(pointer)) return { ok: false, error: "no pointer position" };
  const delta = Math.round(pointer - (horizontal ? divider.x : divider.y));
  const next = panes.resize(stage.sizes, nth, delta, rect, stage.axis);
  if (!next) return { ok: true, sizes: stage.sizes };
  stage.sizes = next;
  layout();
  return { ok: true, sizes: stage.sizes };
}

// ── Hidden tabs give their renderer back (tab-discard.cjs) ─────────────────────────
const shownAt = new Map(); // tab id -> when it was last on screen
const discarded = new Map(); // tab id -> { url, title }
const frozen = new Map(); // tab id -> { attached: we attached the debugger to freeze it }
let discardTimer = null;

function tabFacts() {
  return tabs.tabs.map((t) => {
    const view = views.get(t.id);
    let audible = false;
    try { audible = alive(view) && view.webContents.isCurrentlyAudible(); } catch { /* gone */ }
    let pid = 0;
    try { pid = alive(view) ? Number(view.webContents.getOSProcessId()) || 0 : 0; } catch { /* gone */ }
    return { id: t.id, by: t.by, kind: t.kind, pinned: t.pinned, active: t.id === tabs.active || stageHas(t.id),
      popped: popped.has(t.id), pid, frozen: frozen.has(t.id),
      audible, discarded: discarded.has(t.id), shownAt: shownAt.get(t.id) || 0,
      // Never discarded: a site that may notify the owner, a page with the camera or microphone.
      notifies: alive(view) && siteNotifies(view.webContents.getURL(), t), capturing: mediaTabs.has(t.id) };
  });
}

/** The owner allowed this page's site to show notifications (remembered, never InPrivate). */
function siteNotifies(url, tab) {
  if (!tab || tab.private) return false;
  const origin = sitePermissions.promptableOrigin(url);
  try { return Boolean(origin) && getPermissionStore().get(origin, "notifications") === "allow"; } catch { return false; }
}

/** Ask the tab's page, in its isolated world, whether it holds text the owner typed and has not sent. */
function pageHasUnsaved(id) {
  const view = views.get(id);
  return alive(view) ? isolated(view.webContents, tabDiscard.UNSAVED_SCRIPT) : Promise.resolve(false);
}

/**
 * Close the renderers of hidden tabs nobody is looking at; their place and address stay.
 * Each one is first asked whether it holds unsaved input (tab-discard UNSAVED_SCRIPT);
 * a page that does is kept. Returns how many tabs were picked (the checks are async).
 */
function discardHiddenTabs({ pressure = false } = {}) {
  if (!win || win.isDestroyed() || !tabs) return 0;
  const picked = tabDiscard.pickDiscards(tabFacts(), { now: Date.now(), pressure });
  if (!picked.length) return 0;
  void tabDiscard.discardUnlessUnsaved(picked, pageHasUnsaved, (id) => {
    const view = views.get(id);
    // Shown, closed or popped out while its page was being asked: it stays.
    if (!alive(view) || !win || win.isDestroyed() || id === tabs.active || stageHas(id) || popped.has(id)) return;
    const wc = view.webContents;
    discarded.set(id, { url: wc.getURL(), title: wc.getTitle() });
    views.delete(id);
    try { win.contentView.removeChildView(view); } catch { /* already detached */ }
    try { wc.close(); } catch { /* already closing */ }
  }).then((r) => { if (r.discarded.length) pushState(); });
  return picked.length;
}

/** A discarded tab is about to be shown: give it a renderer and reload its address. */
function restoreDiscarded(id) {
  const gone = id == null ? null : discarded.get(id);
  if (!gone || !win || win.isDestroyed()) return;
  const tab = tabs.get(id);
  discarded.delete(id);
  if (!tab || !tab.viewSpec) return;
  const spec = tab.viewSpec;
  // The same session the tab was opened in (an agent tab comes back on its own
  // AGENT_PARTITION, not on the owner's because it was restored).
  const view = createPageView(spec.kind, { paneId: spec.paneId, partition: spec.partition }, null, spec.webPartition || PARTITION);
  views.set(id, view);
  wirePage(view.webContents, id);
  win.contentView.addChildView(view);
  if (alive(panelView)) win.contentView.addChildView(panelView);
  if (alive(taskbarView)) win.contentView.addChildView(taskbarView);
  if (spec.kind === "hosted") void loadHostedTab(view, gone.url || spec.url).catch(() => {});
  else void loadInView(view, gone.url || spec.url).catch(() => {});
}

/**
 * A protected hidden tab (pinned, notifies, unsaved, agent, aither://) whose renderer stays
 * hot is FROZEN rather than discarded: the Page lifecycle "frozen" state stops its timers,
 * animation frames and tasks, and keeps the page and its state. thawTab undoes it the
 * moment the tab is on screen again (layout/pop-out call it). tab-discard.cjs pickCpuActions.
 */
function freezeTab(id) {
  const view = views.get(id);
  if (!alive(view) || frozen.has(id) || id === tabs.active || stageHas(id) || popped.has(id)) return false;
  const dbg = view.webContents.debugger;
  let attached = false;
  try {
    if (!dbg.isAttached()) { dbg.attach("1.3"); attached = true; }
  } catch { return false; }
  frozen.set(id, { attached });
  dbg.sendCommand("Page.setWebLifecycleState", { state: "frozen" }).catch(() => {
    frozen.delete(id);
    try { if (attached && dbg.isAttached()) dbg.detach(); } catch { /* gone */ }
  });
  return true;
}

function thawTab(id) {
  const was = frozen.get(id);
  if (!was) return;
  frozen.delete(id);
  const view = views.get(id);
  if (!alive(view)) return;
  const dbg = view.webContents.debugger;
  try {
    if (!dbg.isAttached()) return; // detached elsewhere: Chromium thaws a page it can no longer reach
    void dbg.sendCommand("Page.setWebLifecycleState", { state: "active" })
      .catch(() => {})
      .finally(() => { try { if (was.attached && dbg.isAttached()) dbg.detach(); } catch { /* gone */ } });
  } catch { /* gone */ }
}

/**
 * CPU runaway guard (main.cjs, resource-watchdog.cjs cpuReclaim): renderers that stayed hot
 * for a minute. Hidden discardable tabs on them are discarded (unsaved input still kept),
 * protected ones frozen. Returns what was picked.
 */
function relieveBusyRenderers(busyPids) {
  if (!win || win.isDestroyed() || !tabs) return { discard: [], freeze: [] };
  const picked = tabDiscard.pickCpuActions(tabFacts(), { now: Date.now(), busyPids });
  const frozenNow = picked.freeze.filter((id) => freezeTab(id));
  if (picked.discard.length) {
    void tabDiscard.discardUnlessUnsaved(picked.discard, pageHasUnsaved, (id) => {
      const view = views.get(id);
      if (!alive(view) || !win || win.isDestroyed() || id === tabs.active || stageHas(id) || popped.has(id)) return;
      const wc = view.webContents;
      discarded.set(id, { url: wc.getURL(), title: wc.getTitle() });
      views.delete(id);
      frozen.delete(id);
      try { win.contentView.removeChildView(view); } catch { /* already detached */ }
      try { wc.close(); } catch { /* already closing */ }
    }).then((r) => { if (r.discarded.length) pushState(); });
  }
  return { discard: picked.discard, freeze: frozenNow };
}

/** Which tab each renderer paints (for /health and the CPU guard's log). */
function tabRenderers() {
  if (!tabs) return [];
  return tabFacts().filter((t) => t.pid).map((t) => {
    const view = views.get(t.id);
    let url = "";
    try { url = alive(view) ? String(view.webContents.getURL()).slice(0, 120) : ""; } catch { /* gone */ }
    return { id: t.id, pid: t.pid, url, active: t.active, frozen: t.frozen, pinned: Boolean(t.pinned) };
  });
}

/**
 * THE page-view builder: every tab's view (a new tab, a discarded tab coming back) is made
 * here. Web content gets NO preload (tabPreferences("web")); an aither:// tab gets the one
 * internal preload, which hands the page only its own pane's bridge. awconnect's own page
 * gets the compat shim its worker has (withCompat adds a preload for kind "extension"
 * ONLY). The pinned AitherOS Online tab is a DESK HOST (internal.withDeskHost).
 *
 * `webPartition` is which WEB session the tab rides: the owner's PARTITION, or the
 * agent's own AGENT_PARTITION (BROWSER-M3) -- the caller picks it with
 * agentSessions.partitionFor, so no view is ever created without that decision.
 */
function createPageView(kind, target, hostedPartition, webPartition = PARTITION) {
  const { WebContentsView } = electron();
  const view = new WebContentsView({
    webPreferences: internal.withDeskHost(kind, target.paneId, extensions.withCompat(kind, internal.tabPreferences(kind === "extension" ? "web" : kind, {
      webPartition, hostedPartition: target.partition || hostedPartition,
    }))),
  });
  applyDefaultViewZoom(view.webContents);
  return view;
}

function currentRects() {
  return currentRectsFor(effectiveContentBounds(), hostDocked());
}

/** The rail's avatar slot in screen DIP, or null (no window, rail collapsed, avatar floating). */
function avatarSlotRect() {
  if (!win || win.isDestroyed() || win.isMinimized() || !win.isVisible()) return null;
  const bounds = win.getContentBounds();
  const slot = currentRectsFor(bounds, true).avatar;
  return slot ? { x: bounds.x + slot.x, y: bounds.y + slot.y, width: slot.width, height: slot.height } : null;
}
/** The strip is enabled and its route is served (it may still step aside, below).
 *  Suppressed inside awnix Linux Hyprland (which already renders native Waybar + MMO Hotbar)
 *  unless explicitly overridden with `AWDESK_FORCE_INNER_TASKBAR=1`. */
function isInnerTaskbarSuppressedByOs(env = process.env, platform = process.platform) {
  if (platform !== "linux") return false;
  if (env && String(env.AWDESK_FORCE_INNER_TASKBAR || "").trim() === "1") return false;
  const orbRaw = env && env.AWDESK_DISABLE_ORB;
  const orbOff = orbRaw != null && ["1", "true", "yes", "on"].includes(String(orbRaw).trim().toLowerCase());
  return Boolean((env && env.HYPRLAND_INSTANCE_SIGNATURE) || orbOff);
}

function stripEnabled() {
  if (isInnerTaskbarSuppressedByOs()) return false;
  return Boolean(getPrefs().taskbar) && taskbarStatus !== "unavailable";
}
/** Who owns the browser's taskbar right now (browser-taskbar.cjs stripOwner). */
function currentStripOwner() {
  const encasingUp = Boolean(typeof internalConfig.isEncasingShellActive === "function" && internalConfig.isEncasingShellActive());
  return taskbar.stripOwner({
    overlayUp: overlayOnDesktop() || encasingUp,
    tabOverlay: Boolean(getPrefs().overlay),
  });
}

/** Called when the OS-level Encasing Shell toggles: drop duplicate inner taskbar & refit into AppBar workArea. */
function syncEncasingShell(shellActive) {
  if (!win || win.isDestroyed()) return;
  try {
    if (shellActive) {
      const { screen } = electron();
      const wa = screen.getDisplayMatching(win.getBounds()).workArea;
      if (win.isMaximized()) {
        win.unmaximize();
        win.setBounds(wa);
        win.maximize();
      } else {
        const b = win.getBounds();
        const nx = Math.max(wa.x, Math.min(b.x, wa.x + Math.max(0, wa.width - 960)));
        const ny = Math.max(wa.y, Math.min(b.y, wa.y + Math.max(0, wa.height - 620)));
        const nw = Math.min(b.width, wa.width);
        const nh = Math.min(b.height, wa.height);
        win.setBounds({ x: nx, y: ny, width: nw, height: nh });
      }
    }
  } catch { /* display metrics optional in headless tests */ }
  layout();
  pushState();
}
/** The strip is on screen: enabled, and no desktop overlay owns the taskbar. */
function stripShown() {
  return stripEnabled() && currentStripOwner() === "host";
}

// One taskbar: while the strip is enabled, a page that draws its own (AitherOS Online,
// the dock-shell pages) is marked data-host="desk" and Veil drops its dock (the same
// rule is inserted here for a Veil build that predates host "desk"). While the desktop
// overlay owns the taskbar the strip hides and the page's dock STAYS hidden: the
// overlay's dock is the screen's one taskbar. Per page document: { css, flag }.
const pageTaskbarCss = new WeakMap();
function syncPageTaskbar(wc) {
  if (!wc || wc.isDestroyed()) return;
  const want = stripEnabled() && taskbar.pageHasOwnTaskbar(wc.getURL());
  const state = pageTaskbarCss.get(wc) || { css: null, flag: null };
  pageTaskbarCss.set(wc, state);
  if (state.flag !== want) {
    state.flag = want;
    void wc.executeJavaScriptInIsolatedWorld(ISOLATED_WORLD_ID, [{ code: taskbar.hostFlagScript(want) }])
      .catch(() => { if (pageTaskbarCss.get(wc) === state) state.flag = null; });
  }
  if (want && !state.css) {
    state.css = "pending";
    wc.insertCSS(taskbar.HOST_DOCK_CSS).then((k) => { state.css = k; }, () => { state.css = null; });
  } else if (!want && state.css && state.css !== "pending") {
    const key = state.css;
    state.css = null;
    void wc.removeInsertedCSS(key).catch(() => {});
  }
}
// AitherOS Online over web pages (browser-overlay.cjs), one per window's web tabs.
let overlay = null;
function getOverlay() {
  if (!overlay) {
    overlay = overlayMod.createOverlay({
      dir: () => extensions.awconnectDir(),
      thread: () => getDeskThread(),
      session: () => { try { return electron().session.fromPartition(onlinePartition()); } catch { return null; } },
    });
  }
  return overlay;
}
/** A local-node / compose / adapter answer, exactly as the overlay over a web tab gets it. */
function overlayAnswer(msg) {
  return getOverlay().answer(msg);
}

/** Ctrl+K (Cmd+K on macOS), no other modifier: the browser's awsh key. Pure. */
function isAwshKey(input) {
  if (!input || input.type !== "keyDown" || input.alt || input.shift) return false;
  if (!(input.control || input.meta)) return false;
  return String(input.key || "").toLowerCase() === "k";
}

/**
 * awsh from anywhere (aither-host/1 os-command): raise the pinned AitherOS Online tab and
 * ask it to open awsh. The tab's desk-host preload turns the IPC into os-command.
 */
function openAwsh(args = {}) {
  if (!win || win.isDestroyed()) createBrowserWindow({ url: null, home: false });
  ensurePinned();
  const online = tabs.byKey("online");
  if (!online) return false;
  showTab(online.id);
  const view = viewOf(online.id);
  if (!alive(view)) return false;
  try { view.webContents.send("living-desktop:os-command", { id: "awsh.open", args }); } catch { return false; }
  return true;
}

/** ONE THREAD (desk-thread.cjs): the conversation every surface shares, the desk's copy. */
let deskThread = null;
function getDeskThread() {
  if (!deskThread) deskThread = require("./desk-thread.cjs").createDeskThread({ token: () => onlineToken() });
  return deskThread;
}
/**
 * ONE identity: the Online partition's platform bearer, the same one the OS overlay gets.
 * The desk-hosted OS pages (living-desktop-window host-token) and the built-in awconnect
 * (awconnect-webauth desk-session) read it here; never a local daemon or harness token.
 */
function onlineToken() {
  return getOverlay().token();
}
/** Follow the Online session's sign-in/out (cookie jar verdict, debounced). */
function watchOnlineAuth(fn) {
  getOverlay().watchAuth();
  return getOverlay().onAuth(fn);
}
/**
 * The desk session for an extension, only for the awconnect build the desk staged and
 * loaded (its path is browser-extensions awconnectDir); any other extension gets {}.
 */
async function awconnectDeskSession(id, ses) {
  const api = ses && (ses.extensions || ses);
  let ext;
  try { ext = api && typeof api.getExtension === "function" ? api.getExtension(id) : null; } catch { ext = null; }
  const dir = extensions.awconnectDir();
  if (!ext || !dir || require("node:path").resolve(String(ext.path || "")) !== require("node:path").resolve(dir)) return {};
  return { token: await onlineToken() };
}
function overlayWanted(tabId) {
  const tab = tabs.get(tabId);
  return Boolean(getPrefs().overlay && tab && tab.kind === "web");
}
/** Bring a web tab's overlay in line with the pref (on its new document, or on a toggle). */
function syncOverlay(tabId) {
  const view = viewOf(tabId);
  if (!alive(view)) return;
  const wc = view.webContents;
  if (overlayWanted(tabId) && overlayMod.overlayAllowed(wc.getURL())) {
    // Once per session (idempotent): a sign-out in Online reaches the OS over pages.
    getOverlay().watchAuth();
    void getOverlay().inject(wc).catch(() => {});
  } else void getOverlay().remove(wc);
}
function setOverlay(on) {
  setPrefs({ overlay: Boolean(on) });
  for (const id of views.keys()) syncOverlay(id);
  pushState();
  return true;
}
// Read aloud: the selection, else the page's main text, from the tab on screen. Read in
// the isolated world (a web tab has no preload); the page never sees the call.
const READ_ALOUD_SCRIPT = `(() => {
  const sel = String(getSelection ? getSelection() : "").trim();
  if (sel) return sel;
  const main = document.querySelector("article, main, [role=main]") || document.body;
  return main ? String(main.innerText || "").replace(/\\s+/g, " ").trim() : "";
})()`;
async function readAloud() {
  if (!shellHost || typeof shellHost.speak !== "function") return { ok: false, error: "the desk has no voice wired" };
  const view = activeView();
  if (!alive(view)) return { ok: false, error: "no page" };
  // It reads the selection first: that is a copy as much as a capture.
  if (getWorkspace().blocksRead(tabs.active, "selection")) return { ok: false, error: "the workspace policy does not let this page be read" };
  let text;
  try { text = await view.webContents.executeJavaScriptInIsolatedWorld(ISOLATED_WORLD_ID, [{ code: READ_ALOUD_SCRIPT }]); } catch { text = ""; }
  text = String(text || "").slice(0, 2000);
  if (!text) return { ok: false, error: "nothing to read on this page" };
  void Promise.resolve(shellHost.speak(text)).catch(() => {});
  return { ok: true, chars: text.length };
}

// ================================================================== Edge parity
// Owner, 2026-11-13: "close the gaps" (what switching from Edge would lose). Everything
// here acts for the OWNER only: an agent tab never gets a password, a fill, an InPrivate
// tab or a session entry. Page work runs in the isolated world (web tabs have no preload).

const closedTabs = everyday.createClosedTabs();
const tabNotices = new Map(); // tab id -> { kind, text, actions: [{id, label}], data, keep }
const findResults = new Map(); // tab id -> { text, matches, active }
const pwFilled = new Map(); // tab id -> the URL already autofilled (once per page)
// tab id -> { key, prev }: the capture key of the document on screen and of the one before
// (its submit message can land just after the next document starts). browser-passwords.cjs.
const pwKeys = new Map();
const drmStay = new Set(); // hosts the owner chose to keep here this run
const cosmeticSheets = new Map(); // webContents id -> Promise<key> of the ad-box style sheet in its document
const translateMuted = new Set(); // hosts the owner answered "Not now" on, this run
const translateAsked = new Map(); // tab id -> the URL its language was already read on
let translateBackendsOverride = null; // the smoke's fake model
let sessionRestored = false;

function userDataPath(...parts) {
  return path.join(electron().app.getPath("userData"), ...parts);
}

/* ── stages: the window's tab arrangement, bound to a workspace ─────────────────── */

/**
 * Stages are the owner's arrangements (browser-stages.cjs): each holds its own tab
 * strip. A tab carries `tab.stage` -- the stage it was opened in -- and the strip, the
 * page area and every "the active tab" read only see the ACTIVE stage's tabs. Switching
 * is therefore a filter change, not a teardown: the outgoing stage's views stay alive in
 * `views`, detached from the window and invisible (layout() places them off), so
 * switching back is instant and nothing reloads. A stage whose tabs are not live yet
 * (first switch this run, or after a restart) is opened from the document on demand.
 *
 * The document is userData/stages.json, never browser-layout.json (see the module header).
 */
let stagesDoc = null;
let stagesWarn = [];
let stagesSaveTimer = null;
/**
 * stage id -> saved tab descriptors the window's 30-tab cap would not let open on the
 * first switch (a suspended tab is still a tab). They are retried the next time the stage
 * is shown and put back by captureStage, so a cap never deletes a saved tab.
 */
const stagesShortfall = new Map();
/**
 * Each SUSPENDED arrangement's live split (`stage`, browser-panes.cjs) while another
 * arrangement is on screen. The module-level `stage` is always the ACTIVE arrangement's
 * split; switching parks it here and takes the incoming one's back, so a split survives
 * a round trip with its tabs, sizes and axis (browser-stages.createSplitShelf).
 */
const splitShelf = browserStages.createSplitShelf();
/** The live split of arrangement `stageId`: the one on screen, or the one parked. */
function arrangementSplit(stageId) {
  return stageId === activeStageId() ? stage : splitShelf.peek(stageId);
}
function stagesFile() {
  return userDataPath(browserStages.FILE_NAME);
}
function getStages() {
  if (stagesDoc) return stagesDoc;
  const read = browserStages.load(stagesFile());
  stagesDoc = read.doc;
  stagesWarn = read.warnings;
  return stagesDoc;
}
/** Persist the document (debounced: a switch and a close come in bursts). */
function saveStagesSoon() {
  clearTimeout(stagesSaveTimer);
  stagesSaveTimer = setTimeout(() => {
    stagesSaveTimer = null;
    const r = browserStages.save(stagesFile(), getStages());
    if (!r.ok) stagesWarn = [`stages: could not be saved (${r.error})`];
  }, 600);
  if (typeof stagesSaveTimer.unref === "function") stagesSaveTimer.unref();
}
/** Write now (the window is closing: a debounced timer would never fire). */
function flushStages() {
  clearTimeout(stagesSaveTimer);
  stagesSaveTimer = null;
  const r = browserStages.save(stagesFile(), getStages());
  if (!r.ok) stagesWarn = [`stages: could not be saved (${r.error})`];
  return r;
}
function setStages(doc) {
  stagesDoc = browserStages.normalizeDoc(doc);
  saveStagesSoon();
  return stagesDoc;
}
function activeStageId() {
  return getStages().active;
}
/** The stage a tab belongs to. A tab opened before stages existed belongs to the active one. */
function tabStage(id) {
  const tab = id == null ? null : tabs.get(id);
  return (tab && tab.stage) || activeStageId();
}
function inActiveStage(id) {
  return tabStage(id) === activeStageId();
}

/**
 * The workspace this desk is in, as a slug the owner would type ("garg", "aitherium").
 * The signed workspace POLICY wins (it is the thing that can create a partition); without
 * one, the desk tenant's own subdomain is the workspace the pages come from, and the
 * apex is aitherium.
 */
function signedWorkspace() {
  try {
    const fromPolicy = String(getWorkspace().policy.tenantId() || "").toLowerCase();
    if (/^[a-z0-9][a-z0-9._-]{0,63}$/.test(fromPolicy)) return fromPolicy;
  } catch { /* no policy: fall through to the desk tenant */ }
  try {
    const tenant = deskTenant.currentTenant();
    const host = tenant && tenant.host ? String(tenant.host).toLowerCase() : "";
    // The apex IS the aitherium workspace; no tenant config is the same desk.
    if (!host || host === deskTenant.APEX_HOST) return "aitherium";
    if (host.endsWith(`.${deskTenant.APEX_HOST}`)) {
      const slug = host.slice(0, -(deskTenant.APEX_HOST.length + 1)).split(".").pop();
      if (/^[a-z0-9][a-z0-9._-]{0,63}$/.test(slug)) return slug;
    }
  } catch { /* treated as no tenant */ }
  return "";
}

/** Which session the ACTIVE stage's tabs load under (browser-stages.resolveScope). */
function stageScope() {
  const arrangement = browserStages.activeStage(getStages());
  let workPartition;
  try { workPartition = getWorkspace().policy.partition() || null; } catch { workPartition = null; }
  return browserStages.resolveScope(arrangement.workspace, { signed: signedWorkspace(), workPartition, ownerPartition: PARTITION });
}

/** A tab descriptor for the document: what openTab needs to bring the tab back. */
function tabDescriptor(id) {
  const tab = tabs.get(id);
  if (!tab || tab.private) return null; // InPrivate is never remembered
  const view = viewOf(id);
  const parked = discarded.get(id) || {};
  const url = view ? view.webContents.getURL() : parked.url || (tab.viewSpec || {}).url || "";
  if (!url) return null;
  return {
    url,
    title: view ? view.webContents.getTitle() : parked.title || "",
    kind: tab.kind || "web",
    by: tab.by,
    pinned: Boolean(tab.pinned),
    key: tab.key || null,
    label: tab.label || "",
  };
}

/** Write a stage's LIVE strip back into the document (before leaving it, or on close). */
function captureStage(stageId = activeStageId()) {
  const ids = tabs.tabs.filter((t) => tabStage(t.id) === stageId).map((t) => t.id);
  let list = ids.map(tabDescriptor).filter(Boolean);
  // A stage that could not be fully restored (the tab cap) keeps the tabs that never
  // opened: overwriting the document with the short strip would delete them for good.
  // Two panes of the split on the same address both survive: the later ones get a twin
  // number, so the saved list does not fold them into one tab.
  const splitTabs = (arrangementSplit(stageId) || {}).tabs || [];
  const twins = new Map();
  list = list.map((d, i) => {
    if (!splitTabs.includes(ids[i])) return d;
    const n = twins.get(d.url) || 0;
    twins.set(d.url, n + 1);
    return n ? { ...d, twin: n } : d;
  });
  const short = stagesShortfall.get(stageId);
  if (short && short.length) {
    const saved = (browserStages.find(getStages(), stageId) || {}).tabs || [];
    list = browserStages.mergeUnopened(list, saved, short);
  }
  // The split is saved by INDEX into the saved tabs (ids are per run): each saved tab's
  // live id is the first live tab of the arrangement with that address.
  list = browserStages.normalizeTabs(list);
  const twinOf = new Map();
  const live = ids.map((id) => {
    const d = browserStages.normalizeTabs([tabDescriptor(id)])[0];
    if (!d) return null;
    let twin = 0;
    if (splitTabs.includes(id)) { twin = twinOf.get(d.url) || 0; twinOf.set(d.url, twin + 1); }
    return { id, key: browserStages.tabKey({ url: d.url, twin }) };
  }).filter(Boolean);
  const savedIds = list.map((d) => {
    const hit = live.find((x) => x.key === browserStages.tabKey(d)) || live.find((x) => x.key === d.url);
    return hit ? hit.id : null;
  });
  const split = browserStages.splitToSaved(arrangementSplit(stageId), savedIds);
  const r = browserStages.setTabs(getStages(), stageId, list, { split });
  if (r.ok) setStages(r.doc);
  return r.ok;
}

/** Open ONE tab descriptor from the document into `stageId` (never activating it). */
function openSavedTab(stageId, d) {
  const by = d.by === "agent" ? "agent" : "you";
  return openTab(by, d.url, { stage: stageId, activate: false, pinned: d.pinned, key: d.key || null,
    label: d.label || "", hostedPartition: d.kind === "hosted" ? onlinePartition() : null });
}

/**
 * Bring a stage's saved tabs back. A live tab is the tab, and re-opening it would fork
 * its history, so this runs only when the stage has no live tab at all. Tabs the tab cap
 * refuses are remembered in `stagesShortfall` (and retried by fillStageShortfall).
 * Returns the id of the last one opened (the one to show), or null.
 */
function openStageTabs(stageId) {
  const arrangement = browserStages.find(getStages(), stageId);
  if (!arrangement) return null;
  let lastId = null;
  const failed = [];
  const openedIds = [];
  for (const d of arrangement.tabs) {
    const r = openSavedTab(stageId, d);
    if (r.ok) lastId = r.id;
    else failed.push(d);
    openedIds.push(r.ok ? r.id : null);
  }
  if (failed.length) stagesShortfall.set(stageId, failed);
  else stagesShortfall.delete(stageId);
  // The saved split comes back with its tabs: parked, so the switch takes it on screen.
  const split = browserStages.splitFromSaved(arrangement.split, openedIds);
  if (split) {
    splitShelf.park(stageId, split);
    lastId = split.tabs[split.focus];
  }
  return lastId;
}

/** Retry a stage's unopened saved tabs (room may have appeared since the first switch). */
function fillStageShortfall(stageId) {
  const short = stagesShortfall.get(stageId);
  if (!short || !short.length) return;
  const left = [];
  for (const d of short) {
    if (!openSavedTab(stageId, d).ok) left.push(d);
  }
  if (left.length) stagesShortfall.set(stageId, left);
  else stagesShortfall.delete(stageId);
}

/**
 * Make `stageId` the stage on screen: its live tabs if it has any (they were suspended,
 * not closed), its saved tabs if it has never been shown this run, or a home page if it
 * is empty. Returns how many tabs it has. Another stage's popped-out windows come home
 * first -- a popped tab is its own window, and what it shows must not outlive its stage.
 */
function showStage(stageId) {
  for (const id of [...popped.keys()]) {
    if (tabStage(id) !== stageId) dockTab(id, { quiet: true });
  }
  const collect = () => tabs.tabs.filter((t) => tabStage(t.id) === stageId && !popped.has(t.id)).map((t) => t.id);
  let live = collect();
  let pick = null;
  if (!live.length) {
    pick = openStageTabs(stageId);
    live = collect();
  } else if (stagesShortfall.has(stageId)) {
    fillStageShortfall(stageId);
    live = collect();
  }
  if (!live.length) {
    const home = openTab("you", homeUrl(), { stage: stageId });
    if (home.ok) { live = [home.id]; pick = home.id; }
  }
  const anyLive = live.length ? live : tabs.tabs.filter((t) => tabStage(t.id) === stageId).map((t) => t.id);
  const show = pick != null && anyLive.includes(pick) ? pick : anyLive[0];
  if (show != null) tabs.activate(show);
  return anyLive.length;
}

/**
 * Switch the window to another stage. The outgoing strip is written to the document,
 * its views are suspended (still alive, off the window), the incoming stage's live tabs
 * are shown again -- or, the first time, opened from the document. Nothing is destroyed,
 * so switching back is instant.
 */
function switchStage(stageId) {
  const doc = getStages();
  const target = browserStages.find(doc, stageId);
  if (!target) return { ok: false, error: `no stage called ${stageId}` };
  if (doc.active === stageId) return { ok: true, changed: false };
  captureStage(doc.active);
  const set = browserStages.setActive(getStages(), stageId);
  if (!set.ok) return set;
  // The outgoing arrangement's split is parked with its tabs (still alive, hidden) BEFORE
  // the incoming tabs activate -- else stageAdoptActive would pull them into it.
  leaveSplit(doc.active);
  setStages(set.doc);
  const count = showStage(stageId);
  enterSplit(stageId);
  layout();
  pushState();
  return { ok: true, changed: true, active: stageId, tabs: count };
}

/** Park the on-screen split as arrangement `stageId`'s; the page area is unsplit after. */
function leaveSplit(stageId) {
  splitShelf.park(stageId, stage);
  stage = null;
  splitGeometry = null;
}

/** Put arrangement `stageId`'s parked split back on screen (panes whose tab closed drop). */
function enterSplit(stageId) {
  stage = splitShelf.take(stageId);
  splitGeometry = null;
  if (!stage) return;
  stage.tabs = stage.tabs.filter((id) => tabs.get(id) && tabStage(id) === stageId && !popped.has(id));
  stageSettle();
  if (stage) tabs.activate(stage.tabs[stage.focus]);
}

/**
 * The switcher's verbs (the chrome's stage button, the palette). Same shape as
 * layoutAction: null when the action is not one of ours, {ok} otherwise.
 */
function stageAction(action, arg) {
  const parse = () => {
    if (arg && typeof arg === "object") return arg;
    try { return JSON.parse(String(arg || "")); } catch { return null; }
  };
  const done = (result) => {
    if (!result || !result.ok) return result || { ok: false, error: "refused" };
    layout();
    pushState();
    return { ok: true };
  };
  switch (action) {
    case "menu":
      // The chrome's stage panel opened or closed: the page views step aside (they are
      // native children drawn over the chrome page, so a panel would be under them).
      stagingMenu = arg === true || arg === "true";
      layout();
      return { ok: true, open: stagingMenu };
    case "switch":
      return switchStage(String(arg || ""));
    case "create": {
      const o = parse() || {};
      captureStage();
      const leaving = activeStageId();
      const r = browserStages.create(getStages(), { name: o.name, workspace: o.workspace, at: o.at });
      if (!r.ok) return r;
      // The new stage starts EMPTY -- no tabs are inherited from the one you left -- but a
      // blank window reads as broken: it opens its home page, like a fresh window does.
      leaveSplit(leaving);
      setStages(r.doc);
      const home = openTab("you", homeUrl(), { stage: r.stage.id });
      if (home.ok) tabs.activate(home.id);
      return done({ ok: true });
    }
    case "rename": {
      const o = parse() || {};
      const r = browserStages.rename(getStages(), o.id || activeStageId(), o.name);
      if (!r.ok) return r;
      setStages(r.doc);
      return done(r);
    }
    case "delete": {
      const id = String(arg || "");
      const wasActive = id === activeStageId();
      const r = browserStages.remove(getStages(), id);
      if (!r.ok) return r;
      // Point `active` at the neighbour FIRST: a tab opened while the closing runs (the
      // last tab of the window opens a home page) then lands in a stage that exists,
      // instead of an invisible orphan of the one being deleted.
      setStages(r.doc);
      stagesShortfall.delete(id);
      splitShelf.forget(id);
      // The deleted arrangement's split goes with it (its tabs are closing).
      if (wasActive) { stage = null; splitGeometry = null; }
      const target = activeStageId();
      // The stage's views go with it: nothing hidden keeps a page alive. A pinned tab
      // cannot be closed (the strip's own rule) and the pinned front is the desk's, so
      // it moves to the surviving stage instead of dying with a stage that is gone.
      for (const tab of [...tabs.tabs]) {
        if (tabStage(tab.id) !== id) continue;
        if (tab.pinned) { tab.stage = target; continue; }
        closeTab(tab.id, "you");
      }
      // Deleting the stage you were in lands you on the neighbour, tabs and all.
      if (wasActive) { showStage(target); enterSplit(target); }
      return done({ ok: true });
    }
    case "move": {
      const o = parse() || {};
      const r = browserStages.move(getStages(), o.id || activeStageId(), { index: o.index == null ? null : Number(o.index), by: Number(o.by) || 0 });
      if (!r.ok) return r;
      setStages(r.doc);
      return done(r);
    }
    case "assign": {
      const o = parse() || {};
      // The binding decides the session of the tabs opened FROM NOW ON; a tab already open
      // keeps the session it loaded in (its cookies cannot be moved between partitions).
      const r = browserStages.assignWorkspace(getStages(), o.id || activeStageId(), o.workspace);
      if (!r.ok) return r;
      setStages(r.doc);
      return done(r);
    }
    default:
      return null;
  }
}

// The managed browser (browser-workspace.cjs, docs/WORKSPACE-POLICY.md): the signed
// workspace policy, its work partition, the mesh door, the watermark and the audit spool.
// `workspaceSeam` is the smoke's (a test key, a local policy source); never set in the app.
let workspaceImpl = null;
let workspaceSeam = null;
function getWorkspace() {
  if (workspaceImpl) return workspaceImpl;
  const seam = workspaceSeam || {};
  workspaceImpl = workspaceMod.createWorkspace({
    electron, userData: () => userDataPath(), window: () => (win && !win.isDestroyed() ? win : null),
    tab: (id) => tabs.get(id) || null, tabIds: () => tabs.tabs.map((t) => t.id), activeId: () => tabs.active,
    tabIdOf: tabIdOfContents, pageOf: pageWc,
    activeBounds: () => { const v = activeView(); return v && !viewsAside() && !popped.has(tabs.active) ? v.getBounds() : null; },
    setNotice, isolated, hardenSession: (ses) => hardenSession(ses), openTab: (by, url, opts) => openTab(by, url, opts),
    blockedPage: (url, reason) => require("./aither-address.cjs").errorPageUrl(url, reason),
    keys: seam.keys || null,
    allowLoopbackTargets: seam.allowLoopbackTargets === true,
    // Remote debugging (CDP) on this launch: workspace apps stay closed while it is.
    debugDoor: () => (typeof seam.debugDoor === "function" ? seam.debugDoor()
      : workspaceMod.debugDoor({ commandLine: electron().app.commandLine, env: process.env, inspectorUrl: require("node:inspector").url() || "" })),
    accountTenant: async () => {
      if (seam.accountTenant) return seam.accountTenant();
      const bearer = await onlineToken();
      if (!bearer) return "";
      const who = await require("./desk-session.cjs").checkToken(bearer);
      return who && who.state === "valid" && who.identity ? who.identity.tenantId : "";
    },
    remote: { origin: () => seam.origin || internal.platformOrigin(), token: async () => (seam.token ? seam.token() : onlineToken()),
      fetchImpl: (url, init) => electron().net.fetch(url, init) },
    account: async () => {
      if (seam.account) return seam.account();
      const bearer = await onlineToken();
      return bearer ? syncAccount(bearer) : "";
    },
  });
  return workspaceImpl;
}

let adblockImpl = null;
function getAdblock() {
  if (!adblockImpl) {
    adblockImpl = require("./browser-adblock.cjs").createAdblock({ dir: userDataPath("adblock") });
    adblockImpl.loadCached();
    void adblockImpl.refresh().catch(() => {});
  }
  return adblockImpl;
}

/**
 * Hide the boxes blocked ads leave behind: the lists' element hiding rules for this
 * page's host, as a user style sheet (a page's own `!important` cannot undo it). One
 * sheet per document; taken out again when blocking is paused. Web tabs only: never a
 * console pane, an extension page or the pinned AitherOS Online tab.
 */
function syncCosmetics(wc, id) {
  if (!wc || wc.isDestroyed()) return;
  const tab = tabs.get(id) || {};
  let css;
  try { css = tab.kind === "web" && !tab.pinned && adblockImpl ? adblockImpl.cssFor(wc.getURL(), { private: Boolean(tab.private) }) : ""; } catch { css = ""; }
  const have = cosmeticSheets.get(wc.id);
  if (css && !have) {
    cosmeticSheets.set(wc.id, wc.insertCSS(css, { cssOrigin: "user" }).catch(() => null));
  } else if (!css && have) {
    cosmeticSheets.delete(wc.id);
    void have.then((key) => (key && !wc.isDestroyed() ? wc.removeInsertedCSS(key) : null)).catch(() => {});
  }
}

/** Blocking was switched on or off everywhere: every open page gains or loses its sheet. */
function syncAllCosmetics() {
  for (const [id, view] of views) {
    if (alive(view)) syncCosmetics(view.webContents, id);
  }
}

let vaultImpl = null;
function passwordsMod() { return require("./browser-passwords.cjs"); }
function getVault() {
  if (!vaultImpl) {
    const pm = passwordsMod();
    const storage = typeof pm.createSovereignSafeStorage === "function"
      ? pm.createSovereignSafeStorage(electron().safeStorage, userDataPath("browser-vault.key"))
      : electron().safeStorage;
    vaultImpl = pm.createVault({ file: userDataPath("browser-passwords.json"), safeStorage: storage });
  }
  return vaultImpl;
}

let sessionStoreImpl = null;
function getSessionStore() {
  if (!sessionStoreImpl) sessionStoreImpl = everyday.createSessionStore({ file: userDataPath("browser-session.json") });
  return sessionStoreImpl;
}

// Sync (browser-sync.cjs): bookmarks, history and the owner's open tabs follow the
// account through the platform's per-user preferences store, with the Online session's
// bearer. OFF until the owner turns it on. InPrivate and agent tabs never leave.
let syncImpl = null;
let syncSeam = null; // the smoke's store and token; never set in the app
let syncWho = null;
function syncMod() { return require("./browser-sync.cjs"); }
// The store is the platform's, never the page host: in tenant mode the desk's pages come
// from the tenant's site, which has no store and must never be sent the Online bearer.
function syncOrigin() {
  return (syncSeam && syncSeam.origin) || internal.platformOrigin();
}
/**
 * Whose bearer this is, so one account's bookmarks never reach another's store: the
 * username Identity answers for the Online bearer (asked once per bearer). Unknown,
 * and sync sends nothing.
 */
async function syncAccount(bearer) {
  if (syncSeam && syncSeam.account) return syncSeam.account(bearer);
  if (!syncWho) syncWho = syncMod().createAccountResolver({ check: (b) => require("./desk-session.cjs").checkToken(b) });
  return syncWho(bearer);
}
/** The owner's own web tabs as sync sees them (it drops InPrivate, agent and non-web ones). */
function syncTabs() {
  return tabs.snapshot().tabs.map((t) => {
    const tab = tabs.get(t.id) || {};
    const view = views.get(t.id);
    const parked = discarded.get(t.id) || {};
    return { by: tab.by, kind: tab.kind, private: Boolean(tab.private),
      url: alive(view) ? view.webContents.getURL() : parked.url || "",
      title: alive(view) ? view.webContents.getTitle() : parked.title || "" };
  });
}
function getSync() {
  if (!syncImpl) {
    const seam = syncSeam || {};
    syncImpl = syncMod().createBrowserSync({
      file: userDataPath("browser-sync.json"), library: getLibrary(), tabs: syncTabs,
      transport: syncMod().createPrefsTransport({
        origin: () => { try { return syncOrigin(); } catch { return ""; } },
        token: async () => (seam.token ? seam.token() : onlineToken()),
        account: syncAccount,
        fetchImpl: (url, init) => electron().net.fetch(url, init),
      }),
      onChange: (st) => {
        pushState();
        // Another account signed in: sync turned itself off before sending anything. Say so once.
        if (st && st.state === "account-changed") {
          try { setNotice(tabs.active, { kind: "info", text: "Sync is off: a different AitherOS account signed in. Nothing was sent to it. Turn \"Sync this browser\" on again to add this computer's bookmarks to that account." }); } catch { /* no tab to say it in */ }
        }
      },
    });
  }
  return syncImpl;
}
/** Something sync carries changed (a visit, a bookmark, a closed tab). A no-op while it is off. */
function touchSync() {
  try { getSync().touch(); } catch { /* sync never breaks browsing */ }
}
/** The menu's switch. Says what happened in the tab's notice bar. */
async function setSyncEnabled(on) {
  const id = tabs.active;
  const st = await getSync().setEnabled(on);
  setNotice(id, { kind: "info", text: !on
    ? "Sync is off. Nothing was removed from this computer."
    : st.state === "ok"
      ? "Sync is on: bookmarks, history and open tabs follow your AitherOS account. Passwords stay on this computer."
      : `Sync is on, but not synced yet. ${syncMod().statusLine(st)}` });
  return st;
}
function syncMenuItems() {
  const sync = getSync();
  return syncMod().menuItems(sync.status(), sync.otherDevices(), {
    toggle: (on) => { void setSyncEnabled(on); },
    syncNow: () => { void sync.syncNow(); },
    open: (url) => { openTab("you", url); },
  });
}

/** Reopen last time's tabs. Returns how many came back. Saving starts only after this. */
function restoreSession() {
  let n = 0;
  try {
    const saved = getSessionStore().load();
    const opened = [];
    saved.forEach((t) => {
      const r = openTab("you", t.url, { activate: false });
      if (r.ok) { n += 1; opened.push({ entry: t, id: r.id }); }
    });
    // Split panes come back when at least two of them are tabs that restore. A
    // console page (aither://) and an InPrivate tab never do, so a mixed split
    // restores its web panes and opens as a plain page otherwise.
    const built = panes.stageFromSession(opened.map((o) => ({ id: o.id, pane: o.entry.pane })));
    const activeEntry = opened.find((o) => o.entry.active) || opened[opened.length - 1] || null;
    if (built) {
      stage = built;
      const at = activeEntry ? stage.tabs.indexOf(activeEntry.id) : -1;
      stage.focus = at >= 0 ? at : 0;
      tabs.activate(stage.tabs[stage.focus]);
    } else if (activeEntry) {
      tabs.activate(activeEntry.id);
    }
  } catch { /* a broken file restores nothing */ }
  sessionRestored = true;
  return n;
}

function forgetTabExtras(id) {
  dropPermissionPrompts(id);
  permGranted.delete(id);
  forgetPageGrants(id, { closed: true });
  translateAsked.delete(id);
  tabNotices.delete(id);
  findResults.delete(id);
  pwFilled.delete(id);
  pwKeys.delete(id);
  tabFavicons.delete(id);
}

/** An InPrivate tab: the in-memory partition, hardened like the others, no history. */
function openPrivateTab(url, { activate = true, after = null, stage: arrangementId = null } = {}) {
  const { session } = electron();
  hardenSession(session.fromPartition(everyday.INPRIVATE_PARTITION));
  const added = tabs.add("you", { activate, after, kind: "web" });
  if (!added.ok) return added;
  const tab = tabs.get(added.id);
  tab.private = true;
  tab.stage = arrangementId || activeStageId();
  tab.label = "";
  tab.viewSpec = { kind: "web", paneId: null, partition: null, webPartition: everyday.INPRIVATE_PARTITION, url };
  const view = createPageView("web", { paneId: null }, null, everyday.INPRIVATE_PARTITION);
  views.set(added.id, view);
  wirePage(view.webContents, added.id);
  win.contentView.addChildView(view);
  if (alive(panelView)) win.contentView.addChildView(panelView);
  if (alive(taskbarView)) win.contentView.addChildView(taskbarView);
  layout();
  pushState();
  void loadInView(view, url).catch(() => {});
  return { ok: true, id: added.id, view };
}

/** The last InPrivate tab closed: its cookies, cache and storage go with it. */
function clearPrivateIfLast() {
  const anyLeft = tabs.snapshot().tabs.some((t) => (tabs.get(t.id) || {}).private);
  if (anyLeft) return;
  if (adblockImpl) adblockImpl.clearPrivate(); // the sites paused from InPrivate tabs
  try {
    const ses = electron().session.fromPartition(everyday.INPRIVATE_PARTITION);
    void ses.clearStorageData().catch(() => {});
    void ses.clearCache().catch(() => {});
  } catch { /* nothing to clear */ }
}

function privateHomeUrl() {
  const home = homeUrl();
  const c = classify(home);
  return c.kind === "web" ? c.url : "https://duckduckgo.com/";
}

function setNotice(id, notice) {
  // A question raised under a full-screen page (the toolbar is covered) cannot be
  // answered until the page has left full screen and the question has been seen.
  if (notice && fullscreenMod.needsEyes(notice) && htmlFullscreen.tab() === id) {
    notice = fullscreenMod.heldNotice(notice);
    leavePageFullscreen(id);
  }
  // A site waiting on Allow / Block keeps its question up; another notice follows it.
  const shown = tabNotices.get(id);
  if (shown && shown.kind === "permission" && permPrompts.pending(id) && (!notice || notice.kind !== "permission")) {
    if (notice) noticeBehind.set(id, { keep: false, ...notice });
    return;
  }
  if (notice) tabNotices.set(id, { keep: false, ...notice });
  else tabNotices.delete(id);
  pushState();
}

/** The parity facts of the tab on screen, merged into state(). */
function everydayState(wc) {
  const id = tabs.active;
  const tab = tabs.get(id) || {};
  const url = wc.getURL();
  const notice = tabNotices.get(id);
  let saved = 0;
  try {
    if (!tab.private && tab.by === "you" && passwordsMod().shouldOffer({ tabBy: tab.by, url })) saved = getVault().forOrigin(url).length;
  } catch { /* vault unavailable: no key icon */ }
  const ab = adblockImpl;
  return {
    private: Boolean(tab.private),
    zoom: Math.round((wc.getZoomFactor() || 1) * 100),
    find: findResults.get(id) || null,
    notice: notice ? { kind: notice.kind, text: notice.text, title: notice.title || notice.text, actions: notice.actions || [] } : null,
    passwords: saved,
    adblock: ab ? { enabled: ab.enabled(), siteOff: ab.siteOff(url, { private: Boolean(tab.private) }), blocked: ab.blockedOn(wc.id),
      web: tab.kind === "web" && !tab.pinned && /^https?:/i.test(url) } : null,
    widevine: widevineMod.getWidevine().snapshot(),
  };
}

function isolated(wc, code) {
  return wc.executeJavaScriptInIsolatedWorld(ISOLATED_WORLD_ID, [{ code }]).catch(() => null);
}

/** May this tab's page get password capture and fill? The owner's own, saved-able page only. */
function passwordsAllowed(id, wc) {
  const tab = tabs.get(id);
  if (!tab || tab.private || tab.by !== "you") return false;
  try { return passwordsMod().shouldOffer({ tabBy: tab.by, url: wc.getURL() }); } catch { return false; }
}

/** A login the page just submitted: offer to save it (never when it is already saved as is). */
async function collectLogin(id, wc) {
  if (!passwordsAllowed(id, wc)) return;
  const got = await isolated(wc, passwordsMod().PENDING_SCRIPT);
  offerLogin(id, wc, got);
}

/** A login the page submitted (from the console channel or the pending read): offer to save it. */
function offerLogin(id, wc, got) {
  if (!got || !got.password || !passwordsAllowed(id, wc)) return;
  const P = passwordsMod();
  const shown = tabNotices.get(id);
  if (shown && shown.kind === "password-save" && shown.data && shown.data.origin === got.origin
    && shown.data.username === got.username && shown.data.password === got.password) return;
  if (got.origin !== P.normalizeOrigin(wc.getURL())) return;
  try {
    const vault = getVault();
    const same = vault.forOrigin(got.origin).find((e) => e.username === (got.username || ""));
    if (same && vault.reveal(same.id) === got.password) return;
    const host = new URL(got.origin).host;
    setNotice(id, {
      kind: "password-save", keep: true, data: got,
      text: same ? `Update the saved password for ${got.username || "this account"} on ${host}?`
        : `Save the password for ${got.username || "this account"} on ${host}?`,
      actions: [{ id: "password-save", label: same ? "Update" : "Save" }, { id: "dismiss", label: "Not now" }],
    });
  } catch { /* no vault: nothing offered */ }
}

/**
 * A login form with saved accounts: OFFER the fill, never fill unasked. A password put
 * into the DOM on load is readable by every script on the page (Chromium hides an
 * autofilled value from scripts until the user interacts; a page here cannot), so the
 * owner's click is the gesture: the notice's Fill, or the key icon.
 */
async function autofill(id, wc) {
  if (!passwordsAllowed(id, wc)) return;
  const url = wc.getURL();
  // One capture listener per document, with that document's own key.
  const keys = pwKeys.get(id) || { key: null, prev: null };
  if (!keys.key) {
    keys.key = passwordsMod().newCaptureKey();
    pwKeys.set(id, keys);
    void isolated(wc, passwordsMod().captureScriptFor(keys.key));
  }
  let entries;
  try { entries = getVault().forOrigin(url); } catch { return; }
  pushState();
  if (!entries.length || pwFilled.get(id) === url || tabNotices.has(id)) return;
  const hasLogin = await isolated(wc, passwordsMod().DETECT_LOGIN_SCRIPT);
  if (!hasLogin || pageWc(id) !== wc || wc.getURL() !== url) return;
  const one = entries.length === 1 ? entries[0] : null;
  setNotice(id, {
    kind: "password-fill", data: { url, entryId: one ? one.id : null },
    text: one ? `Sign in as ${one.username || "your saved account"}?` : `${entries.length} saved accounts for this site.`,
    actions: one ? [{ id: "password-fill", label: "Fill" }, { id: "dismiss", label: "Not now" }]
      : [{ id: "password-pick", label: "Choose…" }, { id: "dismiss", label: "Not now" }],
  });
}

async function fillAccount(id, wc, entryId) {
  if (!passwordsAllowed(id, wc)) return { ok: false };
  const vault = getVault();
  const entry = vault.forOrigin(wc.getURL()).find((e) => e.id === entryId);
  if (!entry) return { ok: false };
  pwFilled.set(id, wc.getURL());
  const r = await isolated(wc, passwordsMod().fillScript(entry.username, vault.reveal(entry.id),
    passwordsMod().normalizeOrigin(wc.getURL())));
  return { ok: Boolean(r && r.filled) };
}

/** Load-time hooks for one page: right-click, find results, logins, DRM, ad counter. */
function wireEveryday(wc, id) {
  wc.on("context-menu", (_event, params) => showContextMenu(id, wc, params));
  wc.on("found-in-page", (_event, result) => {
    const prev = findResults.get(id) || { text: "" };
    findResults.set(id, { text: prev.text, matches: result.matches || 0, active: result.activeMatchOrdinal || 0 });
    pushState();
  });
  wc.on("did-start-navigation", (details, legacyUrl, legacyInPlace, legacyMain) => {
    const isMain = details && typeof details.isMainFrame === "boolean" ? details.isMainFrame : legacyMain;
    const same = details && typeof details.isSameDocument === "boolean" ? details.isSameDocument : legacyInPlace;
    if (!isMain || same) return;
    // The page that asked for a permission is leaving: it is denied, nothing remembered.
    dropPermissionPrompts(id);
    permGranted.delete(id);
    // The old document's isolated world still holds a login it just submitted.
    void collectLogin(id, wc);
    if (adblockImpl) adblockImpl.resetCount(wc.id);
    findResults.delete(id);
  });
  // A login submitted in the isolated world arrives here before the page unloads.
  wc.on("console-message", (details, legacyLevel, legacyMessage) => {
    const message = details && typeof details.message === "string" ? details.message : legacyMessage;
    if (typeof message !== "string" || !message.startsWith(passwordsMod().CHANNEL)) return;
    const keys = pwKeys.get(id);
    if (!keys) return;
    const got = passwordsMod().decodeCaptured(message, keys.key) || passwordsMod().decodeCaptured(message, keys.prev);
    if (got) offerLogin(id, wc, got);
  });
  // Ad boxes: a new document starts without the sheet; it goes in as soon as the DOM is there.
  wc.on("did-navigate", () => cosmeticSheets.delete(wc.id));
  wc.on("dom-ready", () => syncCosmetics(wc, id));
  wc.once("destroyed", () => cosmeticSheets.delete(wc.id));
  wc.on("did-navigate", (_event, url) => {
    const k = pwKeys.get(id);
    if (k) pwKeys.set(id, { key: null, prev: k.key || k.prev });
    // A prompt the old document raised while it was leaving goes with it.
    dropPermissionPrompts(id);
    permGranted.delete(id);
    forgetPageGrants(id);
    const n = tabNotices.get(id);
    if (n && n.keep) n.keep = false;
    else if (n) tabNotices.delete(id);
    const tab = tabs.get(id);
    offerDrm(id, wc, url);
    const store = require("./browser-webstore.cjs").parseExtensionId(url);
    if (tab && tab.by === "you" && !tab.private && store.ok && /\/detail\//.test(url)) {
      setNotice(id, {
        kind: "extension", data: { url },
        text: "Install this extension in the Aither Browser (the store's own button asks for Chrome).",
        actions: [{ id: "extension-install", label: "Add to Aither" }, { id: "dismiss", label: "Not now" }],
      });
    }
  });
  wc.on("did-stop-loading", () => {
    void collectLogin(id, wc).then(() => autofill(id, wc)).then(() => offerTranslation(id, wc)).catch(() => {});
  });
}

/** What a DRM page is told, from the Widevine state (browser-widevine.cjs decides). */
function drmNoticeFor(id, url) {
  const tab = tabs.get(id);
  let host = "";
  try { host = new URL(url).hostname; } catch { /* not a URL */ }
  return widevineMod.drmNotice({
    needsDrm: everyday.needsDrm(url), tabBy: tab ? tab.by : "", snap: widevineMod.getWidevine().snapshot(),
    hasEdge: Boolean(everyday.edgeExecutable()), stayed: drmStay.has(host), url, host,
  });
}

/**
 * A DRM site just loaded in an owner tab. Widevine ready: nothing, the page plays.
 * Still installing (the first seconds of a first run): a wait line, then one reload so
 * the player sees the CDM. Missing or failed: the Open in Edge fallback.
 */
function offerDrm(id, wc, url) {
  const notice = drmNoticeFor(id, url);
  if (!notice) return;
  setNotice(id, notice);
  if (notice.kind !== "drm-wait") return;
  void widevineMod.getWidevine().ensure().then((snap) => {
    const now = tabNotices.get(id);
    if (!now || now.kind !== "drm-wait" || wc.isDestroyed() || wc.getURL() !== url) return;
    setNotice(id, snap.state === "ready" ? null : drmNoticeFor(id, url));
    if (snap.state === "ready") wc.reload();
  });
}

/** The more-menu's Widevine line was clicked: retry a failed install, then say what happened. */
function widevineCheck() {
  const id = tabs.active;
  const wv = widevineMod.getWidevine();
  void wv.ensure({ retry: true }).then((snap) => {
    setNotice(id, { kind: "info", text: snap.state === "failed" ? `Protected playback did not install: ${snap.error}` : widevineMod.widevineMenuLabel(snap) });
  });
  return true;
}

/** Open Edge on `url` (only Edge: shell.openExternal would come back here once Aither is the default). */
function openInEdge(url) {
  const exe = everyday.edgeExecutable();
  if (!exe) return { ok: false, error: "Microsoft Edge is not installed" };
  const target = String(url || "");
  if (!/^(https?|edge):/i.test(target)) return { ok: false, error: "only web pages open in Edge" };
  // A workspace app stays in the managed browser: Edge has no policy, watermark or audit.
  if (getWorkspace().policy.governs(target)) return { ok: false, error: "1 workspace app stays in this browser — your workspace policy does not let it open in Edge" };
  try {
    const child = require("node:child_process").spawn(exe, [target], { detached: true, stdio: "ignore", windowsHide: false });
    if (child && typeof child.on === "function") child.on("error", () => {});
    if (child && typeof child.unref === "function") child.unref();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: String((error && error.message) || error) };
  }
}

/** The tab's page, if it is a live web page. */
function pageWc(id) {
  const view = viewOf(id);
  return alive(view) ? view.webContents : null;
}

function translateMod() { return require("./browser-translate.cjs"); }

/** The language the owner reads: the app's locale, by name ("English"). */
function translateTarget() {
  let locale = "en";
  try { locale = electron().app.getLocale() || "en"; } catch { /* English */ }
  return { locale, name: translateMod().languageName(locale) || "English" };
}

/**
 * Who can translate, in the order they are asked (browser-translate.cjs has the
 * measurements behind it): the fleet's MicroScheduler, the local node, the bundled
 * local model, then the desk's agent. Every one is on this machine or its own fleet
 * except the last, which is whatever the owner's desk already talks to.
 */
function translateBackends() {
  if (translateBackendsOverride) return translateBackendsOverride;
  const T = translateMod();
  const prefer = String(process.env.AWDESK_TRANSLATE_MODEL || "");
  const base = String(process.env.AITHER_MICROSCHEDULER_URL || "https://127.0.0.1:8150").replace(/\/+$/, "");
  const out = [
    T.schedulerBackend({ base, prefer, http: T.createJsonHttp({ tls: require("./internal-ca.cjs").internalCaOptions() }) }),
    T.nodeBackend({ answer: (msg) => overlayAnswer(msg), prefer }),
    T.bonsaiLocalBackend({ chat: (messages) => require("./local-ai.cjs").createLocalAi().chat(messages) }),
  ];
  if (typeof askAgent === "function") out.push(T.agentBackend({ askAgent }));
  return out;
}

/**
 * Translate the page in place. The text goes to the first model that answers (see
 * translateBackends) and the notice names it; nothing goes to a translation service.
 */
async function translatePage(id) {
  const wc = pageWc(id);
  if (!wc) return { ok: false };
  if (getWorkspace().blocks(id, "capture")) return { ok: false };
  const T = translateMod();
  const target = translateTarget().name;
  const url = wc.getURL();
  const got = await isolated(wc, everyday.TRANSLATE_COLLECT_SCRIPT);
  const texts = got && Array.isArray(got.texts) ? got.texts : [];
  if (!texts.length) { setNotice(id, { kind: "info", text: "Nothing on this page to translate." }); return { ok: false }; }
  const here = () => pageWc(id) === wc && !wc.isDestroyed() && wc.getURL() === url;
  const original = [{ id: "show-original", label: "Show original" }];
  const r = await T.createTranslator({ backends: translateBackends() }).translate({
    texts, target,
    apply: (start, out) => isolated(wc, everyday.translateApplyScript(start, out)),
    stillWanted: here,
    onProgress: ({ done, total, backend }) => {
      if (!here()) return;
      setNotice(id, { kind: "info", actions: original, text: backend
        ? `Translating into ${target} with ${backend}… ${done}/${total}`
        : `Translating into ${target}: asking a model this machine can reach…` });
    },
  }).catch((error) => ({ ok: false, changed: 0, backend: null, tried: [{ id: "error", label: "translate", ok: false, error: String((error && error.message) || error) }] }));
  if (here()) {
    setNotice(id, r.ok
      ? { kind: "info", text: `Translated into ${target} by ${r.backend.label}.`, actions: original }
      : { kind: "info", text: `Not translated: no model answered. ${T.describeTried(r.tried) || "None is set up (see aither://local-ai)."}` });
  }
  return r;
}

/**
 * "This page is in German. Translate?" -- asked once per page, on the owner's own web
 * tabs. Never InPrivate and never on an agent's tab (browser-translate shouldOffer);
 * only the page's language is worked out here, nothing is sent to a model until asked.
 */
async function offerTranslation(id, wc) {
  const tab = tabs.get(id);
  if (!tab || tab.by !== "you" || tab.private || tab.kind !== "web" || tab.pinned) return;
  if (getPrefs().translateOffer === false || wc.isDestroyed()) return;
  const url = wc.getURL();
  if (!/^https?:/i.test(url) || tabNotices.has(id) || translateAsked.get(id) === url) return;
  translateAsked.set(id, url);
  const T = translateMod();
  const got = await isolated(wc, T.LANGUAGE_SAMPLE_SCRIPT);
  if (!got || pageWc(id) !== wc || wc.isDestroyed() || wc.getURL() !== url || tabNotices.has(id)) return;
  const lang = T.pageLanguage({ htmlLang: got.lang, text: got.text });
  let host = "";
  try { host = new URL(url).hostname.toLowerCase(); } catch { /* not a URL */ }
  const target = translateTarget();
  if (!T.shouldOffer({ pageLang: lang, appLang: target.locale, tab: { by: tab.by, private: Boolean(tab.private), kind: tab.kind },
    host, muted: translateMuted })) return;
  setNotice(id, {
    kind: "translate-offer", data: { url, host, lang },
    text: `This page is in ${T.languageName(lang)}. Translate it into ${target.name}?`,
    actions: [{ id: "translate", label: "Translate" }, { id: "translate-mute", label: "Not now" }],
  });
}

/** The shield in the toolbar: what was blocked here, pause on this site, pause everywhere. */
function shieldFacts(id = tabs.active) {
  const wc = pageWc(id);
  const tab = tabs.get(id) || {};
  const url = wc ? wc.getURL() : "";
  const ab = getAdblock();
  let host = "";
  try { host = new URL(url).hostname; } catch { /* no page */ }
  return { wc, url, ab, tab, facts: { enabled: ab.enabled(), siteOff: ab.siteOff(url, { private: Boolean(tab.private) }), blocked: wc ? ab.blockedOn(wc.id) : 0, host,
    web: tab.kind === "web" && !tab.pinned && /^https?:/i.test(url) } };
}

/**
 * One shield menu choice. The page reloads so the owner sees the difference at once.
 * From an InPrivate tab, "pause on this site" is kept in memory and never saved: the
 * settings file must not name a site that was only ever visited InPrivate.
 */
function shieldAction(actionId, checked, id = tabs.active) {
  const { wc, url, ab, tab } = shieldFacts(id);
  if (actionId === "pause-site") {
    if (!/^https?:/i.test(url)) return { ok: false };
    ab.setSiteOff(url, Boolean(checked), { private: Boolean(tab.private) });
  } else if (actionId === "pause-all") {
    ab.setEnabled(!checked);
    syncAllCosmetics();
  } else {
    return { ok: false };
  }
  if (wc) wc.reload();
  pushState();
  return { ok: true };
}

function shieldMenu() {
  if (!win || win.isDestroyed()) return { ok: false };
  const { Menu } = electron();
  const id = tabs.active;
  const spec = require("./browser-adblock.cjs").shieldMenuSpec(shieldFacts(id).facts);
  const template = spec.map((item) => (item.type === "separator" ? { type: "separator" } : {
    label: item.label, enabled: item.enabled !== false,
    ...(item.checked === undefined ? {} : { type: "checkbox", checked: item.checked }),
    click: (menuItem) => shieldAction(item.id, menuItem.checked, id),
  }));
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true };
}

function zoomTo(wc, dir) {
  if (!wc) return false;
  wc.setZoomFactor(everyday.nextZoom(wc.getZoomFactor(), dir));
  pushState();
  return true;
}

function sendToChrome(channel, payload) {
  if (!win || win.isDestroyed()) return false;
  win.webContents.focus();
  win.webContents.send(channel, payload);
  return true;
}

/**
 * One place every standard key, menu item and right-click lands. Returns true when it
 * was a browser action (so the key is not passed to the page).
 */
function runBrowserAction(action, arg, id = tabs.active) {
  const wc = pageWc(id);
  const tab = tabs.get(id) || {};
  const history = wc && wc.navigationHistory;
  // Ctrl+Tab / Ctrl+1..9 walk the ACTIVE stage's strip, never a suspended stage's tab
  // (showing one would leave the page area with nothing on screen).
  const order = tabs.tabs.filter((t) => inActiveStage(t.id)).map((t) => t.id);
  const at = order.indexOf(tabs.active);
  // Print, translate and read aloud on a workspace app whose policy turns them off.
  if (getWorkspace().blocksAction(id, action)) return true;
  switch (action) {
    case "new-tab": return openTab("you", homeUrl()).ok || true;
    case "close-tab": closeTab(id != null && popped.has(id) ? id : tabs.active, "you"); return true;
    case "focus-address": return sendToChrome("desk:browser-focus-address");
    case "find": return sendToChrome("desk:browser-find-open", (findResults.get(id) || {}).text || "");
    case "find-next":
    case "find-prev": {
      const text = (findResults.get(id) || {}).text;
      if (wc && text) wc.findInPage(text, { forward: action === "find-next", findNext: true });
      return true;
    }
    case "print": if (wc) wc.print({ printBackground: true }, () => {}); return true;
    case "zoom-in": return zoomTo(wc, 1);
    case "zoom-out": return zoomTo(wc, -1);
    case "zoom-reset": return zoomTo(wc, 0);
    case "inprivate": return openTab("you", arg || privateHomeUrl(), { private: true }).ok || true;
    case "reopen-closed": {
      const last = closedTabs.pop();
      if (last) openTab("you", last.url);
      return true;
    }
    case "tab-search": {
      if (win && !win.isDestroyed()) {
        try { win.webContents.focus(); } catch { /* ignore */ }
      }
      return sendToChrome("desk:browser-tab-search-toggle");
    }
    case "next-tab": case "prev-tab": {
      if (order.length > 1) showTab(order[(at + (action === "next-tab" ? 1 : -1) + order.length) % order.length]);
      return true;
    }
    case "tab-index": {
      const n = Number(arg);
      const pick = n === 9 ? order[order.length - 1] : order[n - 1];
      if (pick != null) showTab(pick);
      return true;
    }
    case "reload": if (wc) wc.reload(); return true;
    case "back": if (history && history.canGoBack()) history.goBack(); return true;
    case "forward": if (history && history.canGoForward()) history.goForward(); return true;
    case "home": if (wc) void loadInView(viewOf(id), homeUrl()).catch(() => {}); return true;
    case "fullscreen": if (win && !win.isDestroyed()) win.setFullScreen(!win.isFullScreen()); return true;
    case "bookmark":
      if (wc && !tab.private) getLibrary().toggleBookmark(wc.getURL(), wc.getTitle());
      touchSync();
      pushState();
      libraryChanged();
      return true;
    case "save-to-page":
      // pages.save: the tab as an AitherOne page. Private tabs are never captured --
      // InPrivate's promise is that the page goes nowhere, and a saved document is
      // somewhere.
      if (tab.private) {
        setNotice(id, { kind: "info", text: "InPrivate pages are never saved to AitherOne." });
        return false;
      }
      void saveTabToPage().then((r) => {
        setNotice(id, r.ok
          ? { kind: "info", text: "Saved to AitherOne — it is in Workspace › One › Pages." }
          : { kind: "info", text: `Not saved: ${r.error || "the page could not be read"}` });
        if (r.ok) pushState();
      }).catch(() => setNotice(id, { kind: "info", text: "Not saved: AitherOne did not answer." }));
      return true;
    case "history":
    case "downloads":
    case "bookmarks":
    case "permissions":
    case "clear-data": return openInternal(action, null) !== false;
    case "bookmarks-bar": setBookmarksBar(!getPrefs().bookmarksBar); return true;
    case "toggle-sidebar": {
      const posture = currentSmartPosture();
      const nextCollapsed = !posture.leftCollapsed;
      sessionPaneOverrides.rail = nextCollapsed ? "closed" : "open";
      setPrefs({ railCollapsed: nextCollapsed });
      layout();
      pushState();
      return true;
    }
    case "translate": void translatePage(id); return true;
    case "read-aloud": void readAloud(); return true;
    case "open-edge": return openInEdge(wc ? wc.getURL() : "").ok;
    case "widevine-check": return widevineCheck();
    default: return false;
  }
}

/** The page's right-click menu (Electron draws none). */
function showContextMenu(id, wc, params) {
  const { Menu, clipboard, dialog } = electron();
  const history = wc.navigationHistory;
  const tab = tabs.get(id) || {};
  const spec = everyday.contextMenuSpec(params, {
    canGoBack: history ? history.canGoBack() : false,
    canGoForward: history ? history.canGoForward() : false,
    private: Boolean(tab.private),
  });
  const run = (item) => {
    // Copy, paste, save, print, inspect: each row a workspace policy can turn off.
    if (getWorkspace().blocksMenu(id, item.id)) return;
    switch (item.id) {
      case "spell-replace": wc.replaceMisspelling(item.arg); break;
      case "spell-add": wc.session.addWordToSpellCheckerDictionary(item.arg); break;
      case "link-new-tab": openTab(tab.private ? "you" : (tab.by || "you"), item.arg,
        { activate: false, after: id, private: Boolean(tab.private) }); break;
      case "link-inprivate": openTab("you", item.arg, { private: true }); break;
      case "copy-text": clipboard.writeText(String(item.arg || "")); break;
      case "image-save": wc.downloadURL(item.arg); break;
      case "image-copy": wc.copyImageAt(params.x, params.y); break;
      case "undo": wc.undo(); break;
      case "redo": wc.redo(); break;
      case "cut": wc.cut(); break;
      case "copy": wc.copy(); break;
      case "paste": wc.paste(); break;
      case "paste-plain": wc.pasteAndMatchStyle(); break;
      case "select-all": wc.selectAll(); break;
      case "search": openSearch(item.arg); break;
      case "save-page":
        void dialog.showSaveDialog(win, { defaultPath: `${(wc.getTitle() || "page").replace(/[\\/:*?"<>|]+/g, " ").slice(0, 80)}.html`,
          filters: [{ name: "Web page, complete", extensions: ["html"] }] })
          .then((r) => { if (!r.canceled && r.filePath) return wc.savePage(r.filePath, "HTMLComplete"); return null; })
          .catch(() => {});
        break;
      case "inspect": wc.inspectElement(params.x, params.y); break;
      default: runBrowserAction(item.id, item.arg, id);
    }
  };
  const template = spec.map((item) => (item.type === "separator" ? { type: "separator" }
    : { label: item.label, enabled: item.enabled !== false, click: () => run(item) }));
  Menu.buildFromTemplate(template).popup({ window: win });
}

/** A notice button (save password, open in Edge, add extension...). */
async function noticeAction(actionId) {
  const id = tabs.active;
  const notice = tabNotices.get(id);
  const wc = pageWc(id);
  if (!notice) return { ok: false };
  if (externalApps.isAction(actionId)) return answerExternalApp(id, notice, actionId);
  switch (actionId) {
    case "password-save": {
      const d = notice.data || {};
      tabNotices.delete(id);
      let r;
      try { r = getVault().add({ origin: d.origin, username: d.username || "", password: d.password }); } catch (error) { r = { ok: false, error: String(error.message) }; }
      setNotice(id, r && r.ok ? null : { kind: "info", text: `The password was not saved: ${(r && r.error) || "the vault refused"}` });
      return r;
    }
    case "open-edge": {
      const r = openInEdge((notice.data && notice.data.url) || (wc ? wc.getURL() : ""));
      setNotice(id, r.ok ? null : { kind: "info", text: r.error });
      return r;
    }
    case "password-fill": {
      const d = notice.data || {};
      setNotice(id, null);
      if (!wc || wc.getURL() !== d.url || !d.entryId) return { ok: false };
      return fillAccount(id, wc, d.entryId);
    }
    case "password-pick": setNotice(id, null); return passwordMenu();
    case "drm-stay": drmStay.add((notice.data && notice.data.host) || ""); setNotice(id, null); return { ok: true };
    case "extension-install": return installExtensionFrom(id, (notice.data && notice.data.url) || (wc ? wc.getURL() : ""));
    case "show-original": setNotice(id, null); if (wc) wc.reload(); return { ok: true };
    case "crash-reload": setNotice(id, null); if (wc) wc.reload(); return { ok: true };
    case "permission-allow":
      // A prompt that only just appeared may sit under a click meant for something else.
      if (!sitePermissions.armed(notice.at, Date.now())) return { ok: false, early: true };
      return answerPermission(id, true, true);
    case "permission-block": return answerPermission(id, false, true);
    case "translate": return translatePage(id);
    case "translate-mute":
      if (notice.data && notice.data.host) translateMuted.add(notice.data.host);
      setNotice(id, null);
      return { ok: true };
    case "delete-file": {
      const file = notice.data && notice.data.file;
      try { if (file) require("node:fs").unlinkSync(file); setNotice(id, { kind: "info", text: "The CSV file is deleted." }); } catch (error) {
        setNotice(id, { kind: "info", text: `Could not delete ${file}: ${error.message}` });
      }
      return { ok: true };
    }
    default:
      // "Not now" on a permission prompt: the site is denied this once, nothing remembered.
      if (notice.kind === "permission") return answerPermission(id, false, false);
      setNotice(id, null);
      return { ok: true };
  }
}

/** Add a Chrome Web Store / Edge Add-ons extension (its page's URL) to the browser. */
async function installExtensionFrom(id, url) {
  setNotice(id, { kind: "info", text: "Downloading the extension…" });
  const store = require("./browser-webstore.cjs");
  const r = await store.installFromStore(url, { dir: userDataPath("extensions-store") }).catch((error) => ({ ok: false, error: String(error.message || error) }));
  if (!r || !r.ok) { setNotice(id, { kind: "info", text: `The extension was not installed: ${(r && r.error) || "unknown error"}` }); return r; }
  // Show what it may touch BEFORE it loads into the owner's session (review 2026-11-13).
  // Unpacked to disk is inert; it runs only after this confirm.
  const reach = extensionReach(r.path);
  const { dialog } = electron();
  const ask = await dialog.showMessageBox(win, {
    type: "warning", buttons: ["Add extension", "Cancel"], defaultId: 1, cancelId: 1, noLink: true,
    message: `Add "${r.name}" ${r.version}?`,
    detail: `It will be able to:\n${reach.join("\n") || "- (asks for no special permissions)"}`,
  });
  if (ask.response !== 0) {
    try { require("node:fs").rmSync(r.path, { recursive: true, force: true }); } catch { /* inert files */ }
    setNotice(id, { kind: "info", text: `${r.name} was not added.` });
    return { ok: false, error: "cancelled" };
  }
  const ew = require("./extensions-window.cjs");
  ew.saveDirs([...ew.savedDirs(), r.path]);
  try {
    const ses = electron().session.fromPartition(PARTITION);
    const api = ses.extensions || ses;
    for (const e of (api.getAllExtensions ? api.getAllExtensions() : [])) if (e.id === r.id) api.removeExtension(e.id);
    await api.loadExtension(r.path, { allowFileAccess: false });
  } catch (error) {
    setNotice(id, { kind: "info", text: `${r.name} is installed but did not load: ${error.message}` });
    return { ok: false, error: error.message };
  }
  const warn = Array.isArray(r.warnings) && r.warnings.length ? ` Some parts may not work here (${r.warnings.join(", ")}).` : "";
  setNotice(id, { kind: "info", text: `${r.name} ${r.version} is added.${warn}` });
  return r;
}

/** What an unpacked extension asks to reach, in plain lines, from its manifest. */
function extensionReach(dir) {
  let m;
  try { m = JSON.parse(require("node:fs").readFileSync(path.join(dir, "manifest.json"), "utf8")); } catch { return ["- (manifest unreadable)"]; }
  const hosts = new Set([...(Array.isArray(m.host_permissions) ? m.host_permissions : []),
    ...(Array.isArray(m.permissions) ? m.permissions.filter((p) => /[:/*]/.test(String(p))) : []),
    ...(Array.isArray(m.content_scripts) ? m.content_scripts.flatMap((c) => (Array.isArray(c.matches) ? c.matches : [])) : [])]);
  const perms = (Array.isArray(m.permissions) ? m.permissions : []).filter((p) => !/[:/*]/.test(String(p)));
  const out = [];
  const all = [...hosts].some((h) => /<all_urls>|^\*:\/\/\*\/|^https?:\/\/\*\//.test(String(h)));
  if (all) out.push("- Read and change everything on every website you visit");
  else if (hosts.size) out.push(`- Read and change: ${[...hosts].slice(0, 8).join(", ")}${hosts.size > 8 ? ` (+${hosts.size - 8} more)` : ""}`);
  if (perms.length) out.push(`- Use: ${perms.slice(0, 12).join(", ")}${perms.length > 12 ? " ..." : ""}`);
  return out;
}

async function importPasswordsCsv() {
  const { dialog } = electron();
  const id = tabs.active;
  const pick = await dialog.showOpenDialog(win, { title: "Passwords CSV exported from Edge", properties: ["openFile"],
    filters: [{ name: "CSV", extensions: ["csv"] }] });
  if (pick.canceled || !pick.filePaths[0]) return { ok: false };
  const file = pick.filePaths[0];
  let r;
  try {
    const text = require("node:fs").readFileSync(file, "utf8");
    r = await require("./browser-edge-import.cjs").importPasswordCsv({ text, vault: getVault() });
  } catch (error) {
    r = { ok: false, error: String(error.message) };
  }
  setNotice(id, r && r.ok
    ? { kind: "info", text: `Imported ${r.added} passwords${r.skipped ? ` (${r.skipped} skipped)` : ""}. The CSV holds them in plain text: delete it now.`, data: { file },
      actions: [{ id: "delete-file", label: "Delete the CSV" }, { id: "dismiss", label: "Keep it" }] }
    : { kind: "info", text: `No passwords imported: ${(r && r.error) || "unreadable file"}` });
  return r;
}

async function importFromEdgeProfile(dir) {
  const id = tabs.active;
  setNotice(id, { kind: "info", text: "Importing from Edge…" });
  const r = await require("./browser-edge-import.cjs").importFromEdge({ profileDir: dir, library: getLibrary() })
    .catch((error) => ({ ok: false, bookmarks: 0, history: 0, errors: [String(error.message)] }));
  setNotice(id, { kind: "info", text: `From Edge: ${r.bookmarks} bookmarks and ${r.history} history entries added.`
    + `${r.errors && r.errors.length ? ` Not imported: ${r.errors.join("; ")}.` : ""} Passwords: export them from Edge and import the CSV (menu > Passwords).` });
  return r;
}

async function importFromChromiumProfile({
  profileDir = "",
  importCookies = true,
  importPasswords = true,
  syncObscura = false,
  domainFilter = "",
} = {}) {
  const id = tabs ? tabs.active : null;
  if (id != null) setNotice(id, { kind: "info", text: "Importing Chromium bookmarks, history, cookies & logins…" });
  let ses = null;
  try { ses = electron().session.fromPartition(PARTITION); } catch { /* headless */ }
  let vault = null;
  try { vault = getVault(); } catch { /* headless */ }
  const r = await require("./browser-edge-import.cjs").importFromChromium({
    profileDir: profileDir || undefined,
    library: getLibrary(),
    electronSession: ses,
    vault,
    obscuraBridge: engineBridges.obscura,
    importCookies: importCookies !== false,
    importPasswords: importPasswords !== false,
    syncObscura: Boolean(syncObscura),
    domainFilter: String(domainFilter || ""),
  }).catch((error) => ({
    ok: false,
    bookmarks: 0,
    history: 0,
    cookiesImported: 0,
    passwordsImported: 0,
    errors: [String((error && error.message) || error)],
  }));
  if (id != null) {
    setNotice(id, {
      kind: "info",
      text: `Chromium import: ${r.bookmarks || 0} bookmarks, ${r.history || 0} history, `
        + `${r.cookiesImported || 0} cookies (${r.domains || 0} sites), ${r.passwordsImported || 0} saved logins`
        + `${r.obscuraSynced ? " · synced to Obscura" : ""}`
        + `${r.errors && r.errors.length ? ` · warnings: ${r.errors.join("; ")}` : ""}.`,
    });
  }
  pushState();
  return r;
}

/**
 * Reconcile AitherBrowser's internal rails with the OS shell mode (Zen vs Command).
 * - Command mode: OS owns Left Rail (Avatar + Needs You) & Right Rail (awcopilot),
 *   so AitherBrowser collapses its duplicate inner left rail, right panel & terminal dock.
 * - Zen mode: AitherBrowser restores its self-contained workspace rails.
 */
let savedZenRails = null;
let lastShellMode = "zen";
function setRailsState({ railCollapsed, panelCollapsed, dockOpen, shellMode } = {}) {
  const p = getPrefs();
  const patch = {};
  const mode = typeof shellMode === "string" ? shellMode.trim().toLowerCase() : "";
  if (mode === "command" || mode === "desktop") {
    if (lastShellMode !== "command") {
      savedZenRails = {
        railCollapsed: Boolean(p.railCollapsed),
        panelCollapsed: Boolean(p.panelCollapsed),
        dockOpen: Boolean(p.dockOpen),
      };
    }
    lastShellMode = "command";
    patch.railCollapsed = railCollapsed != null ? Boolean(railCollapsed) : true;
    patch.panelCollapsed = panelCollapsed != null ? Boolean(panelCollapsed) : true;
    patch.dockOpen = dockOpen != null ? Boolean(dockOpen) : false;
  } else if (mode === "zen" || mode === "minimal") {
    lastShellMode = "zen";
    const restore = savedZenRails || { railCollapsed: false, panelCollapsed: false, dockOpen: false };
    patch.railCollapsed = railCollapsed != null ? Boolean(railCollapsed) : restore.railCollapsed;
    patch.panelCollapsed = panelCollapsed != null ? Boolean(panelCollapsed) : restore.panelCollapsed;
    patch.dockOpen = dockOpen != null ? Boolean(dockOpen) : false;
  } else {
    if (typeof railCollapsed === "boolean") patch.railCollapsed = railCollapsed;
    if (typeof panelCollapsed === "boolean") patch.panelCollapsed = panelCollapsed;
    if (typeof dockOpen === "boolean") patch.dockOpen = dockOpen;
  }
  if (Object.keys(patch).length) setPrefs(patch);
  if (win && !win.isDestroyed()) {
    layout();
    pushState();
    sendDockState();
  }
  const now = getPrefs();
  return {
    ok: true,
    shellMode: mode || lastShellMode,
    railCollapsed: Boolean(now.railCollapsed),
    panelCollapsed: Boolean(now.panelCollapsed),
    dockOpen: Boolean(now.dockOpen),
  };
}

let panelSurfaceMode = "connect";
let panelDockedExtensionUrl = null;

/**
 * Dock the auto-loaded unpacked `awcopilot` MV3 extension's sidepanel (`chrome-extension://<id>/sidepanel.html`)
 * directly inside the right `.agy-resizer` companion WebContentsView beside the active web tab.
 */
async function dockAwcopilotInRightPane(view = panelView, loadedHint = null) {
  if (!alive(view)) return { ok: false, mode: panelSurfaceMode, error: "companion pane not ready" };
  const loaded = (loadedHint && loadedHint.ok) ? loadedHint : (awconnect.ok ? awconnect : await ensureAwconnect());
  if (!loaded || !loaded.ok || !loaded.id) {
    return { ok: false, mode: panelSurfaceMode, error: (loaded && loaded.error) || "awcopilot extension not staged" };
  }
  const extUrl = extensions.uiUrl(loaded.id, loaded.ui || extensions.UI_PAGE);
  if (!extUrl) return { ok: false, mode: panelSurfaceMode, error: "invalid awcopilot extension URL" };
  const host = require("./copilot-panel-host.cjs");
  const wc = view.webContents;
  const currentUrl = typeof wc.getURL === "function" ? String(wc.getURL() || "") : "";
  wc.removeAllListeners("will-navigate");
  wc.on("will-navigate", (event, nextUrl) => {
    if (extensions.isExtensionPage(nextUrl, loaded.id) || host.isCopilotPanelUrl(nextUrl)) return;
    event.preventDefault();
    if (/^https?:\/\//i.test(String(nextUrl || ""))) openTab("you", nextUrl, { activate: true });
  });
  wc.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(String(url || ""))) openTab("you", url, { activate: true });
    return { action: "deny" };
  });
  if (extensions.isExtensionPage(currentUrl, loaded.id)) {
    panelSurfaceMode = "awcopilot-extension";
    panelDockedExtensionUrl = currentUrl;
    pushState();
    return { ok: true, docked: true, mode: "awcopilot-extension", url: currentUrl, reused: true };
  }
  const copilotZoom = resolveBrowserBaseZoom() > 1.05 ? 1.05 : 1.0;
  const applyZoom = () => {
    try { if (!wc.isDestroyed()) wc.setZoomFactor(copilotZoom); } catch { /* closing */ }
  };
  wc.on("dom-ready", applyZoom);
  try {
    await wc.loadURL(extUrl);
    applyZoom();
    panelSurfaceMode = "awcopilot-extension";
    panelDockedExtensionUrl = extUrl;
    pushState();
    return { ok: true, docked: true, mode: "awcopilot-extension", url: extUrl };
  } catch (error) {
    panelDockedExtensionUrl = null;
    return { ok: false, mode: panelSurfaceMode, error: String((error && error.message) || error) };
  }
}

/**
 * Upgrade the right-hand assistant panel to the real full awcopilot UI:
 *   1. In AGY mode, dock the auto-loaded MV3 extension (`chrome-extension://<id>/sidepanel.html`)
 *      directly inside the right `.agy-resizer` pane (zero extra tab stealing focus).
 *   2. Fallback to loopback `:9446/copilot/` or `:47931/copilot/` when MV3 isn't staged.
 *   3. Keep ASSISTANT_PANEL as the instant zero-dependency built-in AGY Companion fallback.
 */
async function mountAwcopilotPanel(view) {
  if (!alive(view)) return { ok: false, mode: "connect" };
  if (getPrefs().shellMode === "agy" && String(process.env.DESK_SIMPLE_PANEL || "") !== "1") {
    const dockedExt = await dockAwcopilotInRightPane(view).catch(() => null);
    if (dockedExt && dockedExt.ok) return dockedExt;
  }
  const host = require("./copilot-panel-host.cjs");
  const bridgePort = Number(process.env.DESK_BRIDGE_PORT || 47931);
  const targetUrl = await host.resolveAwcopilotUrl({ env: process.env, bridgePort }).catch(() => null);
  if (!targetUrl || !alive(view)) return { ok: false, mode: "connect" };
  const wc = view.webContents;
  // Allow loopback /copilot/ navigations; route external links straight into a new AitherBrowser tab!
  wc.removeAllListeners("will-navigate");
  wc.on("will-navigate", (event, nextUrl) => {
    if (host.isCopilotPanelUrl(nextUrl)) return;
    event.preventDefault();
    if (/^https?:\/\//i.test(String(nextUrl || ""))) openTab("you", nextUrl, { activate: true });
  });
  wc.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//i.test(String(url || ""))) openTab("you", url, { activate: true });
    return { action: "deny" };
  });
  // awcopilot's 6-tab bar looks crisp at 1.05x on HiDPI without clipping tab titles.
  const copilotZoom = resolveBrowserBaseZoom() > 1.05 ? 1.05 : 1.0;
  const applyZoom = () => {
    try { if (!wc.isDestroyed()) wc.setZoomFactor(copilotZoom); } catch { /* closing */ }
  };
  wc.on("dom-ready", applyZoom);
  try {
    await wc.loadURL(targetUrl);
    applyZoom();
    panelSurfaceMode = "awcopilot";
    pushState();
    return { ok: true, mode: "awcopilot", url: targetUrl };
  } catch {
    panelSurfaceMode = "connect";
    return { ok: false, mode: "connect" };
  }
}

function getActiveTabInfo() {
  const view = activeView();
  if (!view) return { open: Boolean(win && !win.isDestroyed()), url: "", title: "", panelMode: panelSurfaceMode };
  return {
    open: true,
    url: view.webContents.getURL() || "",
    title: view.webContents.getTitle() || "",
    panelMode: panelSurfaceMode,
  };
}

function launchExternalChromium(url) {
  const cp = require("node:child_process");
  const target = String(url || "").trim();
  if (process.platform === "linux") {
    const helper = path.join(os.homedir(), ".local", "bin", "awnix-open-browser");
    if (fs.existsSync(helper)) {
      const child = cp.spawn(helper, ["--chromium", target], {
        detached: true,
        stdio: "ignore",
        env: { ...process.env, AWNIX_BROWSER_REENTRY: "1" },
      });
      if (child && typeof child.on === "function") child.on("error", () => {});
      if (child && typeof child.unref === "function") child.unref();
      return { ok: true, url: target, via: "awnix-open-browser --chromium" };
    }
    const pathDirs = String(process.env.PATH || "/usr/local/bin:/usr/bin:/bin").split(":").filter(Boolean);
    for (const bin of ["chromium", "chromium-browser", "google-chrome"]) {
      const found = pathDirs.map((d) => path.join(d, bin)).find((p) => {
        try { return fs.existsSync(p) && fs.statSync(p).isFile(); } catch { return false; }
      });
      if (!found) continue;
      try {
        const child = cp.spawn(found, [target], {
          detached: true,
          stdio: "ignore",
          env: { ...process.env, AWNIX_BROWSER_REENTRY: "1" },
        });
        if (child && typeof child.on === "function") child.on("error", () => {});
        if (child && typeof child.unref === "function") child.unref();
        return { ok: true, url: target, via: bin };
      } catch { /* next */ }
    }
  }
  return electron().shell.openExternal(target).then(() => ({ ok: true, url: target, via: "shell.openExternal" }));
}

function triggerDesktopCopilotRail() {
  const postCmd = (port) => new Promise((resolve) => {
    const http = require("node:http");
    const body = Buffer.from(JSON.stringify({ action: "copilot" }));
    const req = http.request(`http://127.0.0.1:${port}/cmd`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "Content-Length": body.length },
      timeout: 1200,
    }, (res) => {
      res.resume();
      res.on("end", () => resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, port }));
    });
    req.on("timeout", () => { req.destroy(); resolve({ ok: false, error: `port ${port} timed out` }); });
    req.on("error", () => resolve({ ok: false, error: `port ${port} unreachable` }));
    req.end(body);
  });

  const primaryPort = process.platform === "linux" ? 47935 : (Number(process.env.AITHER_DESK_PORT) || 47931);
  const fallbackPort = primaryPort === 47935 ? (Number(process.env.AITHER_DESK_PORT) || 47931) : 47935;

  return postCmd(primaryPort).then((first) => {
    if (first.ok) return first;
    return postCmd(fallbackPort).then((second) => {
      if (second.ok) return second;
      // Fallback: spawn awnix-shell-mode copilot directly on Linux
      if (process.platform === "linux") {
        const bin = path.join(os.homedir(), ".local", "bin", "awnix-shell-mode");
        if (fs.existsSync(bin)) {
          try {
            const c = require("node:child_process").spawn(bin, ["copilot"], { detached: true, stdio: "ignore" });
            if (c && typeof c.on === "function") c.on("error", () => {});
            if (c && typeof c.unref === "function") c.unref();
            return { ok: true, via: "awnix-shell-mode" };
          } catch { /* ignore */ }
        }
      }
      return { ok: false, error: "desktop awcopilot rail is not running" };
    });
  });
}

async function makeDefaultBrowser() {
  const { app, shell } = electron();
  const id = tabs.active;
  const r = await require("./browser-default.cjs").createDefaultBrowser({
    exe: process.execPath, appArgs: app.isPackaged ? [] : [app.getAppPath()], openExternal: (u) => shell.openExternal(u),
  }).register();
  setNotice(id, r.ok
    ? { kind: "info", text: "Aither Browser is registered. In the Settings window that opened, click \"Set default\" next to Aither Browser." }
    : { kind: "info", text: `Could not register: ${r.error}` });
  return r;
}

/**
 * The saved-passwords rows: one per account (copy, delete), then import. ONE list for
 * the ⋯ menu's Passwords submenu and the desk's "Saved passwords…" command.
 */
function savedPasswordItems(clipboard) {
  let accounts = [];
  try { accounts = getVault().list(); } catch { /* no vault */ }
  const rows = accounts.slice(0, 40).map((a) => ({
    label: `${a.origin.replace(/^https:\/\//, "")}  ${a.username || "(no name)"}`,
    submenu: [
      { label: "Copy password", click: () => { clipboard.writeText(getVault().reveal(a.id) || ""); setTimeout(() => clipboard.clear(), 30000); } },
      { label: "Copy username", click: () => clipboard.writeText(a.username || "") },
      { label: "Delete", click: () => { getVault().remove(a.id); pushState(); } },
    ],
  }));
  return { accounts, items: [
    ...(rows.length ? rows : [{ label: "No saved passwords yet", enabled: false }]),
    { type: "separator" },
    { label: "Import passwords from a CSV…", click: () => { void importPasswordsCsv(); } },
    { label: "Export them from Edge first…", enabled: Boolean(everyday.edgeExecutable()), click: () => openInEdge("edge://settings/passwords") },
  ] };
}

/** The ⋯ menu: everything Edge keeps in its own. */
function browserMenu() {
  if (!win || win.isDestroyed()) return { ok: false };
  const { Menu, clipboard } = electron();
  const id = tabs.active;
  const wc = pageWc(id);
  const url = wc ? wc.getURL() : "";
  const ab = getAdblock();
  const zoom = wc ? Math.round(wc.getZoomFactor() * 100) : 100;
  let edgeProfiles = [];
  try { edgeProfiles = require("./browser-edge-import.cjs").edgeProfileDirs(); } catch { /* no Edge */ }
  let chromiumProfiles = [];
  try { chromiumProfiles = require("./browser-edge-import.cjs").chromiumProfileDirs(); } catch { /* no Chromium */ }
  const store = require("./browser-webstore.cjs").parseExtensionId(url);
  const { accounts, items: pwSubmenu } = savedPasswordItems(clipboard);
  const template = [
    { label: "New tab", accelerator: "CmdOrCtrl+T", registerAccelerator: false, click: () => runBrowserAction("new-tab") },
    { label: "New InPrivate tab", accelerator: "CmdOrCtrl+Shift+N", registerAccelerator: false, click: () => runBrowserAction("inprivate") },
    { label: "Reopen closed tab", accelerator: "CmdOrCtrl+Shift+T", registerAccelerator: false, enabled: closedTabs.list().length > 0, click: () => runBrowserAction("reopen-closed") },
    { type: "separator" },
    { label: "History", accelerator: "CmdOrCtrl+H", registerAccelerator: false, click: () => runBrowserAction("history") },
    { label: "Bookmarks", accelerator: "CmdOrCtrl+Shift+O", registerAccelerator: false, click: () => runBrowserAction("bookmarks") },
    { label: "Show the bookmarks bar", type: "checkbox", checked: Boolean(getPrefs().bookmarksBar), accelerator: "CmdOrCtrl+Shift+B",
      registerAccelerator: false, click: (item) => setBookmarksBar(item.checked) },
    { label: "Downloads", accelerator: "CmdOrCtrl+J", registerAccelerator: false, click: () => runBrowserAction("downloads") },
    { type: "separator" },
    { label: `Zoom (${zoom}%)`, submenu: [
      { label: "Zoom in", accelerator: "CmdOrCtrl+=", registerAccelerator: false, click: () => runBrowserAction("zoom-in") },
      { label: "Zoom out", accelerator: "CmdOrCtrl+-", registerAccelerator: false, click: () => runBrowserAction("zoom-out") },
      { label: "Reset to 100%", accelerator: "CmdOrCtrl+0", registerAccelerator: false, click: () => runBrowserAction("zoom-reset") },
    ] },
    { label: `UI Size (${uiDensityMetrics().label})`, submenu: uiDensityMenuItems() },
    { label: `Shell Mode (${getPrefs().shellMode === "classic" ? "Classic" : "AGY 3-Pane"})`, submenu: [
      { label: "AGY 3-Pane (Default)", type: "radio", checked: getPrefs().shellMode !== "classic", click: () => setShellMode("agy") },
      { label: "Classic", type: "radio", checked: getPrefs().shellMode === "classic", click: () => setShellMode("classic") },
    ] },
    { label: `AGY Surface (${agyShell.surfaceTokens(getPrefs().agySurface).label})`, submenu: agyShell.AGY_SURFACES.map((sid) => ({
      label: agyShell.AGY_SURFACE_TOKENS[sid].label,
      type: "radio",
      checked: getPrefs().agySurface === sid,
      click: () => setAgySurface(sid),
    })) },
    { label: "Find on page", accelerator: "CmdOrCtrl+F", registerAccelerator: false, click: () => runBrowserAction("find") },
    { label: "Print…", accelerator: "CmdOrCtrl+P", registerAccelerator: false, click: () => runBrowserAction("print") },
    { label: "Translate page", click: () => runBrowserAction("translate") },
    { label: "Offer to translate pages in other languages", type: "checkbox", checked: getPrefs().translateOffer !== false,
      click: (item) => setPrefs({ translateOffer: item.checked }) },
    { label: "Read aloud", click: () => runBrowserAction("read-aloud") },
    { label: "Open in Edge", enabled: /^https?:/i.test(url) && Boolean(everyday.edgeExecutable()), click: () => runBrowserAction("open-edge") },
    { label: "Open in Obscura (Stealth)", enabled: /^https?:/i.test(url) && Boolean(engineBridges.obscura), click: () => {
      if (engineBridges.obscura) void engineBridges.obscura.call("browser_navigate", { url }).catch(() => {});
    } },
    { label: "Open in Chuzz (Rust/Blitz)", enabled: /^https?:/i.test(url) && Boolean(engineBridges.chuzz), click: () => {
      if (engineBridges.chuzz) engineBridges.chuzz.openUrl(url);
    } },
    { label: "Proton", submenu: [
      { label: "Proton Mail", click: () => openTab("you", "https://mail.proton.me") },
      { label: "Proton Pass", click: () => openTab("you", "https://pass.proton.me") },
      { label: "Proton Drive", click: () => openTab("you", "https://drive.proton.me") },
      { label: "Proton Calendar", click: () => openTab("you", "https://calendar.proton.me") },
      { type: "separator" },
      { label: "Sync Proton Pass CLI → Vault", click: () => {
        if (!engineBridges.proton) return;
        void engineBridges.proton.syncPassToVault({ vault: getVault() }).then((r) => {
          setNotice(id, { kind: "info", text: r.ok ? `Proton Pass: ${r.imported} logins synced to vault (${r.skipped} already saved).` : (r.error || "Proton Pass sync unavailable") });
        });
      } },
    ] },
    { label: widevineMod.widevineMenuLabel(widevineMod.getWidevine().snapshot()), click: () => runBrowserAction("widevine-check") },
    { type: "separator" },
    { label: "Block ads and trackers", type: "checkbox", checked: ab.enabled(), click: (item) => { ab.setEnabled(item.checked); syncAllCosmetics(); pushState(); } },
    { label: "Allow ads on this site", type: "checkbox", enabled: ab.enabled() && /^https?:/i.test(url), checked: shieldFacts(id).facts.siteOff,
      click: (item) => { shieldAction("pause-site", item.checked, id); } },
    { label: "Remove tracking from links (utm_*, fbclid, gclid…)", type: "checkbox", checked: ab.stripParams(),
      click: (item) => { ab.setStripParams(item.checked); } },
    { label: "Tell sites not to sell or share my data (GPC — may trigger WAF checks)", type: "checkbox", checked: ab.gpc(),
      click: (item) => { ab.setGpc(item.checked); } },
    { label: `Update the block lists (${ab.hostCount().toLocaleString()} hosts, ${ab.stats().rules.toLocaleString()} rules, ${ab.stats().cosmetic.toLocaleString()} hidden boxes)`,
      click: () => { void ab.refresh({ force: true }).then(() => pushState()); } },
    { type: "separator" },
    { label: `Passwords (${accounts.length})`, submenu: pwSubmenu },
    { label: "Import from Chromium (bookmarks, history, cookies & logins)", submenu: chromiumProfiles.length
      ? chromiumProfiles.map((p) => ({ label: p.name, click: () => { void importFromChromiumProfile({ profileDir: p.dir, importCookies: true, importPasswords: true }); } }))
      : [{ label: "No Chromium/Chrome profile found", enabled: false }] },
    { label: "Import from Edge", submenu: edgeProfiles.length
      ? edgeProfiles.map((p) => ({ label: `${p.name}: bookmarks and history`, click: () => { void importFromEdgeProfile(p.dir); } }))
      : [{ label: "No Edge profile found", enabled: false }] },
    { label: "Extensions", submenu: [
      { label: "Add this extension to Aither", enabled: store.ok, click: () => { void installExtensionFrom(id, url); } },
      { label: "Open the Chrome Web Store", click: () => openTab("you", "https://chromewebstore.google.com/") },
      { label: "Open Edge Add-ons", click: () => openTab("you", "https://microsoftedge.microsoft.com/addons") },
      { label: "Manage extensions", click: () => openInternal("extensions", null) },
    ] },
    { label: "Site permissions", click: () => runBrowserAction("permissions") },
    { label: "Clear browsing data…", accelerator: "CmdOrCtrl+Shift+Delete", registerAccelerator: false, click: () => runBrowserAction("clear-data") },
    { type: "separator" },
    ...syncMenuItems(),
    { type: "separator" },
    { label: "Reopen my tabs when the browser starts", type: "checkbox", checked: getPrefs().restoreSession !== false,
      click: (item) => setPrefs({ restoreSession: item.checked }) },
    { label: "Make Aither your default browser…", visible: process.platform === "win32", click: () => { void makeDefaultBrowser(); } },
  ];
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true };
}

/** The key icon: fill one of this site's saved accounts. */
function passwordMenu() {
  const id = tabs.active;
  const wc = pageWc(id);
  if (!wc || !passwordsAllowed(id, wc)) return { ok: false };
  const { Menu } = electron();
  const entries = getVault().forOrigin(wc.getURL());
  const template = entries.map((e) => ({ label: `Fill ${e.username || "(no name)"}`, click: () => { void fillAccount(id, wc, e.id); } }));
  if (!template.length) return { ok: false };
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true };
}

// ---------------------------------------------------------------- site permissions
// Camera, microphone, location, notifications, clipboard: the OWNER is asked once per
// site, in the toolbar's notice, and the answer is remembered (browser-permissions.cjs).
// An agent's tab is never asked and never allowed, and neither is a tab the agent is
// driving right now. InPrivate asks every time and writes nothing.

const permPrompts = sitePermissions.createPrompts();
const permGranted = new Map(); // tab id -> Set("origin kind") allowed for the page on screen
const noticeBehind = new Map(); // tab id -> the notice that waits behind a permission prompt
let permStoreImpl = null;
function getPermissionStore() {
  if (!permStoreImpl) permStoreImpl = sitePermissions.createPermissionStore({ file: userDataPath("browser-permissions.json") });
  return permStoreImpl;
}

function tabIdOfContents(wc) {
  if (!wc) return null;
  for (const [id, view] of views) if (alive(view) && view.webContents === wc) return id;
  return null;
}

function grantedNow(id, origin, kinds) {
  const set = permGranted.get(id);
  return Boolean(set) && kinds.length > 0 && kinds.every((kind) => set.has(`${origin} ${kind}`));
}

/** The agent holds this tab right now (it is driving and the owner has not taken over). */
function agentDrives(id) {
  const g = gate.snapshot();
  return Boolean(g.driving && !g.paused && tabs.snapshot().agentTarget === id);
}

function judgePermission(wc, permission, details, url) {
  const id = tabIdOfContents(wc);
  const tab = id == null ? null : tabs.get(id);
  let store = null;
  try { store = getPermissionStore(); } catch { /* no store: every site is asked */ }
  return { id, ...sitePermissions.decide({ permission, details: details || {}, url, tab, store }) };
}

/** An agent's tab is on the owner's session right now (a site the owner let agents sign in to). */
function agentRidesOwnerSession() {
  const ownerSession = electron().session.fromPartition(PARTITION);
  for (const [id, view] of views) {
    const tab = tabs.get(id);
    if (tab && tab.by === "agent" && alive(view) && view.webContents.session === ownerSession) return true;
  }
  return false;
}

/**
 * The grant nobody is asked about (protected media on the owner's session), for THIS
 * sender: the owner's own web tab gets it, an agent's tab never does even when it rides
 * the owner's session (browser-policy allowPermissionFor). `grant` is the session's.
 */
function standingGrant(wc, permission, grant) {
  if (!grant || !policy.allowPermission(permission, grant)) return false;
  const id = tabIdOfContents(wc);
  const tab = id == null ? null : tabs.get(id) || null;
  return policy.allowPermissionFor(permission, { owner: grant.owner === true, tab, agentOnSession: agentRidesOwnerSession() });
}

/** Electron's permission REQUEST (getUserMedia, Notification.requestPermission, geolocation...). */
function requestPermission(wc, permission, callback, details, grant) {
  // A Copy button / a clipboard read on a workspace app whose policy turns it off.
  if (getWorkspace().blocksPermission(wc, permission)) return callback(false);
  if (standingGrant(wc, permission, grant)) return callback(true);
  // Full screen, a Copy button and app links are not owner prompts (answerQuietly).
  if (answerQuietly(wc, permission, callback, details)) return undefined;
  let url = details && details.requestingUrl;
  try { if (!url && wc) url = wc.getURL(); } catch { url = ""; }
  const verdict = judgePermission(wc, permission, details, url);
  if (verdict.verdict === "allow") return callback(noteMedia(verdict, !agentDrives(verdict.id)));
  if (verdict.verdict === "deny" || agentDrives(verdict.id)) return callback(false);
  if (grantedNow(verdict.id, verdict.origin, verdict.kinds)) return callback(noteMedia(verdict, true));
  permPrompts.ask(verdict.id, verdict, callback);
  showPermissionPrompt(verdict.id);
  return undefined;
}

/** Electron's permission CHECK (Notification.permission, device labels): never prompts. */
function checkPermission(wc, permission, origin, details, grant) {
  if (getWorkspace().blocksPermission(wc, permission, { quiet: true })) return false;
  if (standingGrant(wc, permission, grant)) return true;
  const quiet = checkQuietly(wc, permission, details);
  if (quiet != null) return quiet;
  let url = origin || (details && (details.requestingUrl || details.securityOrigin));
  try { if (!url && wc) url = wc.getURL(); } catch { url = ""; }
  const verdict = judgePermission(wc, permission, details, url);
  if (verdict.verdict === "allow") return !agentDrives(verdict.id);
  return verdict.verdict === "prompt" && grantedNow(verdict.id, verdict.origin, verdict.kinds);
}

function showPermissionPrompt(id) {
  const head = permPrompts.head(id);
  if (!head) return;
  const shown = tabNotices.get(id);
  // The notice the prompt covers (a save-password offer...) waits behind it and comes back.
  if (shown && shown.kind !== "permission") noticeBehind.set(id, shown);
  // The same question asked again keeps its clock; a new one starts the Allow delay over.
  const same = shown && shown.kind === "permission" && shown.data && shown.data.origin === head.origin
    && shown.data.kinds.join() === head.kinds.join();
  setNotice(id, {
    kind: "permission", keep: true, data: head, text: head.text, at: same ? shown.at : Date.now(),
    title: `${head.origin} — ${head.text}`,
    actions: [{ id: "permission-allow", label: "Allow" }, { id: "permission-block", label: "Block" }, { id: "dismiss", label: "Not now" }],
  });
}

/** The owner answered the prompt on screen. `remember` false = "Not now": denied once. */
function answerPermission(id, allow, remember) {
  const head = permPrompts.head(id);
  if (!head) { tabNotices.delete(id); pushState(); return { ok: false }; }
  const tab = tabs.get(id) || {};
  if (allow) {
    const set = permGranted.get(id) || new Set();
    for (const kind of head.kinds) set.add(`${head.origin} ${kind}`);
    permGranted.set(id, set);
    noteMedia({ id, kinds: head.kinds }, true);
  }
  // InPrivate never writes: the answer lives as long as the page does.
  if (remember && !tab.private) {
    try { getPermissionStore().set(head.origin, head.kinds, allow ? "allow" : "block"); } catch { /* asked again next time */ }
    libraryChanged();
  }
  permPrompts.answer(id, allow);
  afterPermissionPrompt(id);
  return { ok: true, allowed: Boolean(allow), origin: head.origin, kinds: head.kinds };
}

/** The next waiting prompt, else the notice that waited behind, else nothing. */
function afterPermissionPrompt(id) {
  tabNotices.delete(id);
  if (permPrompts.pending(id)) { showPermissionPrompt(id); return; }
  const behind = noticeBehind.get(id);
  noticeBehind.delete(id);
  if (behind) tabNotices.set(id, behind);
  pushState();
}

/**
 * An answer was taken back on aither://permissions: the open pages lose it now, not at
 * their next navigation. A prompt that is waiting stays; it was never answered.
 */
function revokePermission(origin, kind) {
  const n = sitePermissions.revokeGranted(permGranted, origin, kind);
  if (n) pushState();
  return n;
}

/** The page left or its tab closed: whatever it asked for is denied and nothing is kept. */
function dropPermissionPrompts(id) {
  const behind = noticeBehind.get(id);
  noticeBehind.delete(id);
  permPrompts.cancel(id);
  const shown = tabNotices.get(id);
  if (!shown || shown.kind !== "permission") return;
  // The notice the prompt covered is on screen again, as if the prompt had never been.
  if (behind) tabNotices.set(id, behind);
  else tabNotices.delete(id);
}

// ---------------------------------------------------------------- the high-impact Edge gaps
// Page full screen and Copy buttons (browser-quiet-grants.cjs, browser-fullscreen.cjs),
// popups that keep their opener (browser-popups.cjs), links that open another app
// (browser-external-apps.cjs) and the tabs a discard must leave alone (tab-discard.cjs).
// The modules decide; this is the wiring. None of it reaches an agent's tab.

const htmlFullscreen = fullscreenMod.createFullscreen();
const popupLedger = popups.createPopupLedger();
const mediaTabs = new Set(); // tab ids whose page on screen was given the camera or the microphone
let externalStoreImpl = null;
let openExternalImpl = null; // the smoke's stand-in for shell.openExternal
const externalAutoAt = new Map(); // tab id -> when a remembered "Always" last opened an app unasked
const navFrom = new WeakMap(); // a page's webContents -> the address its main-frame navigation is on (who redirects)
let hintView = null; // the "<site> is full screen - press Esc" view, main's own, on top of the page
let hintTimer = null;

function getExternalStore() {
  if (!externalStoreImpl) externalStoreImpl = externalApps.createExternalStore({ file: userDataPath("browser-external-apps.json") });
  return externalStoreImpl;
}

/** The camera or the microphone was given to this tab's page (tab-discard keeps it). Returns `allowed`. */
function noteMedia(verdict, allowed) {
  const media = verdict && (verdict.kinds || []).some((kind) => kind === "camera" || kind === "microphone");
  if (allowed && media && verdict.id != null) mediaTabs.add(verdict.id);
  return allowed;
}

/** The page left (or its tab closed): what was granted to it is gone. */
function forgetPageGrants(id, { closed = false } = {}) {
  mediaTabs.delete(id);
  if (!closed) return;
  popupLedger.forget(id);
  externalAutoAt.delete(id);
  // A tab closed while its page was full screen: the window comes back out of full screen.
  if (htmlFullscreen.leave(id) && win && !win.isDestroyed() && win.isFullScreen()) win.setFullScreen(false);
}

/**
 * The exit hint (browser-fullscreen.cjs): every time a page enters full screen, main
 * shows whose page it is and how to leave, for a few seconds, in a view of its own on
 * top of the page. Page content cannot reach it: its own in-memory session, sandboxed,
 * no preload, no script, a document main wrote.
 */
function showFullscreenHint(id) {
  const page = viewOf(id);
  if (!page || !win || win.isDestroyed()) return;
  hideFullscreenHint();
  const { WebContentsView } = electron();
  const hint = new WebContentsView({ webPreferences: { partition: "aither-fullscreen-hint", sandbox: true, contextIsolation: true,
    nodeIntegration: false, javascript: false } });
  hint.setBackgroundColor("#00000000");
  hint.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  hint.webContents.on("will-navigate", (event) => event.preventDefault());
  hintView = hint;
  void hint.webContents.loadURL(fullscreenMod.hintPage(page.webContents.getURL())).catch(() => {});
  placeFullscreenHint();
  hintTimer = setTimeout(hideFullscreenHint, fullscreenMod.HINT_MS);
}

/** The hint stays the TOP child view and follows the window as it grows into full screen. */
function placeFullscreenHint() {
  if (!hintView || !win || win.isDestroyed()) return;
  win.contentView.addChildView(hintView);
  hintView.setBounds(fullscreenMod.hintRect(win.getContentBounds()));
}

function hideFullscreenHint() {
  clearTimeout(hintTimer);
  hintTimer = null;
  const hint = hintView;
  hintView = null;
  if (!hint) return;
  try { if (win && !win.isDestroyed()) win.contentView.removeChildView(hint); } catch { /* already detached */ }
  try { hint.webContents.close(); } catch { /* already gone */ }
}

/** End tab `id`'s page full screen from main; the window is forced out if the page does not answer. */
function leavePageFullscreen(id) {
  const view = viewOf(id);
  if (view) void isolated(view.webContents, fullscreenMod.EXIT_SCRIPT);
  setTimeout(() => {
    if (htmlFullscreen.tab() !== id) return;
    htmlFullscreen.leave(id);
    if (win && !win.isDestroyed() && win.isFullScreen()) win.setFullScreen(false);
    afterPageFullscreen(id);
  }, 1500);
}

/** The page left full screen: a question that waited in the covered toolbar starts its half second now. */
function afterPageFullscreen(id) {
  hideFullscreenHint();
  const now = Date.now();
  fullscreenMod.restamp(tabNotices.get(id), now);
  fullscreenMod.restamp(noticeBehind.get(id), now);
  layout();
}

/** Another tab was put on screen while a page was full screen: that page leaves full screen. */
function endStaleFullscreen() {
  const id = htmlFullscreen.stale(tabs.active);
  if (id == null) return;
  htmlFullscreen.leave(id);
  const view = viewOf(id);
  if (view) void isolated(view.webContents, fullscreenMod.EXIT_SCRIPT);
}

/**
 * Permission REQUESTS that are not owner prompts. Returns true when it answered.
 *   fullscreen / clipboard write: the owner's web tab only (browser-quiet-grants.cjs);
 *     a Copy needs the owner's click, read from the page's isolated world.
 *   openExternal: an app link Chromium could not follow by itself (a frame's, a
 *     script's). It is never launched from here: the owner is asked (offerExternalApp).
 */
function answerQuietly(wc, permission, callback, details) {
  const id = tabIdOfContents(wc);
  const answer = (allow) => { try { callback(Boolean(allow)); } catch { /* the page is gone */ } };
  if (permission === "openExternal") {
    answer(false);
    void offerExternalApp(id, details && details.externalURL, { via: "frame", requestingUrl: details && details.requestingUrl });
    return true;
  }
  const verdict = quietGrants.decide({ permission, details: details || {}, tab: id == null ? null : tabs.get(id), agentDriving: agentDrives(id) });
  if (!verdict) return false;
  if (!verdict.allow || !verdict.gesture) { answer(verdict.allow); return true; }
  void isolated(wc, quietGrants.GESTURE_SCRIPT).then((active) => answer(active === true));
  return true;
}

/** The same for a permission CHECK (navigator.permissions.query). null = not one of these. */
function checkQuietly(wc, permission, details) {
  if (permission === "openExternal") return false;
  const id = tabIdOfContents(wc);
  const verdict = quietGrants.decide({ permission, details: details || {}, tab: id == null ? null : tabs.get(id), agentDriving: agentDrives(id) });
  return verdict ? verdict.allow : null;
}

/** Full screen follows the page; a page that crashed or did not load says so (browser-page-errors.cjs). */
function wirePageGaps(wc, id) {
  wc.on("enter-html-full-screen", () => { htmlFullscreen.enter(id); layout(); showFullscreenHint(id); });
  wc.on("leave-html-full-screen", () => { htmlFullscreen.leave(id); afterPageFullscreen(id); });
  // Where the tab's navigation is right now: the site named when it redirects to an app link.
  wc.on("did-start-navigation", (details) => {
    if (details && details.isMainFrame && !details.isSameDocument) navFrom.set(wc, String(details.url || ""));
  });
  wc.on("render-process-gone", (_event, details) => {
    const notice = pageErrors.crashNotice(details);
    if (notice && tabs.get(id)) setNotice(id, notice);
  });
  // A followed link that did not load: the same dark page a typed address gets.
  wc.on("did-fail-load", (_event, code, desc, url, isMainFrame) => {
    const failed = pageErrors.failedLoad({ code, desc, url, isMainFrame });
    if (!failed || loaderBusy.has(wc)) return;
    // After Chromium has committed its own (empty) error document, not during it.
    setTimeout(() => {
      if (wc.isDestroyed() || loaderBusy.has(wc)) return;
      void wc.loadURL(require("./aither-address.cjs").errorPageUrl(failed.url, failed.reason)).catch(() => {});
    }, 50);
  });
}

/**
 * window.open() from tab `id` (browser-popups.cjs). A web tab's popup is ADOPTED: it is
 * a tab beside its opener that keeps window.opener, owned by the opener's owner and in
 * the opener's session. Everything else opens the old way or is refused.
 */
function openFromPage(id, details) {
  const opener = tabs.get(id);
  const url = String((details && details.url) || "");
  // An agent tab the owner let ride their session is never adopted from (its popup's session is picked again).
  const from = opener ? { ...opener, ownerSession: opener.by === "agent" && (opener.viewSpec || {}).webPartition === PARTITION } : null;
  // The burst is counted against the ROOT of the opener chain, for both ways of opening.
  const root = popups.rootOf(opener, id);
  const verdict = popups.popupVerdict({ opener: from, url, disposition: details && details.disposition, recent: popupLedger.count(root),
    isInternalUrl: internal.isInternalUrl, isHostedSite: internal.isHostedSite });
  if (verdict.action === "deny") return { action: "deny" };
  popupLedger.note(root);
  if (verdict.action === "tab") {
    // A new tab belongs to the stage its opener lives in: a link from a suspended
    // stage's page must not surface in the strip the owner is looking at.
    const opened = openTab(verdict.by, url, { activate: true, after: id, stage: tabStage(id) });
    if (opened.ok && tabs.get(opened.id)) tabs.get(opened.id).popupRoot = root;
    return { action: "deny" };
  }
  return { action: "allow", outlivesOpener: true, createWindow: (options) => adoptPopup(id, verdict, options, url, root) };
}

/** Electron's createWindow for an adopted popup: show the popup's OWN page as a tab. */
function adoptPopup(openerId, verdict, options, url, root = openerId) {
  const guest = options.webContents;
  const refuse = () => { setImmediate(() => { try { guest.close(); } catch { /* already gone */ } }); return guest; };
  try {
    const opener = tabs.get(openerId);
    if (!opener || !win || win.isDestroyed()) return refuse();
    const added = tabs.add(verdict.by, {
      // A popup from a SUSPENDED stage's page lands there, not on screen: it must not
      // hand the window a tab the strip is not showing.
      activate: verdict.activate && tabStage(openerId) === activeStageId(),
      after: openerId, kind: "web",
    });
    // No room for another tab: the popup's page is closed at once.
    if (!added.ok) return refuse();
    const tab = tabs.get(added.id);
    tab.label = "";
    tab.popup = true;
    tab.popupRoot = root;
    // A popup belongs to the stage that opened it, whatever stage is active by the time
    // it lands (a link from a suspended stage's page must not appear in another's strip).
    tab.stage = tabStage(openerId);
    if (verdict.private) tab.private = true;
    // Chromium made the popup in its opener's session; a discarded popup comes back in the same one.
    tab.viewSpec = { kind: "web", paneId: null, partition: null, webPartition: (opener.viewSpec || {}).webPartition || PARTITION,
      url: url || "about:blank" };
    const { WebContentsView } = electron();
    const view = new WebContentsView({ webContents: guest });
    views.set(added.id, view);
    wirePage(guest, added.id);
    wirePopupClose(guest, added.id, view);
    win.contentView.addChildView(view);
    if (alive(panelView)) win.contentView.addChildView(panelView);
    if (alive(taskbarView)) win.contentView.addChildView(taskbarView);
    layout();
    pushState();
    return guest;
  } catch {
    return refuse();
  }
}

/** window.close() from a popup (or its opener closing it) closes that tab. */
function wirePopupClose(wc, id, view) {
  wc.once("destroyed", () => {
    // Closed by the browser itself (the tab's X, a discard, the window going): already handled.
    if (views.get(id) !== view || !win || win.isDestroyed()) return;
    try { win.contentView.removeChildView(view); } catch { /* already detached */ }
    const tab = tabs.get(id);
    if (tab) closeTab(id, tab.by);
  });
}

/** The origin of the frame that started a navigation (will-navigate's event.initiator), or null. */
function initiatorOriginOf(event) {
  try { return event && event.initiator ? String(event.initiator.origin || "") || null : null; } catch { return null; }
}

function launchExternal(url) {
  const open = openExternalImpl || ((target) => electron().shell.openExternal(target));
  try { return Promise.resolve(open(url)).catch(() => {}); } catch { return Promise.resolve(); }
}

/**
 * A link to another app (mailto:, tel:, Zoom...) followed in tab `id`
 * (browser-external-apps.cjs). The owner's tab and the allow-list only: the toolbar asks
 * "Open <App>?", or a remembered "Always for this site" opens it on a page the owner
 * has used, at most once every few seconds. An agent's tab and every other scheme get nothing.
 *
 * `source` says WHO asked (externalApps.whoAsks): {via: "navigate", initiatorOrigin} for a
 * navigation in the tab, {via: "redirect", redirectFrom} for a web address that redirected
 * to the link, {via: "frame", requestingUrl} for a frame's or a script's. Only the page
 * itself asking can use or set "Always".
 */
async function offerExternalApp(id, url, source = {}) {
  const tab = id == null ? null : tabs.get(id);
  const wc = id == null ? null : pageWc(id);
  if (!tab || !wc) return false;
  let store = null;
  try { store = getExternalStore(); } catch { /* no store: asked every time */ }
  const ask = { url, tab, pageUrl: wc.getURL(), via: source.via, initiatorOrigin: source.initiatorOrigin, redirectFrom: source.redirectFrom,
    requestingUrl: source.requestingUrl, store, sinceAuto: Date.now() - (externalAutoAt.get(id) || 0) };
  let verdict = externalApps.judge({ ...ask, gesture: true });
  if (verdict.verdict === "deny") return false;
  if (verdict.verdict === "open" && (await isolated(wc, externalApps.INTERACTED_SCRIPT)) !== true) verdict = externalApps.judge({ ...ask, gesture: false });
  if (verdict.verdict === "open") {
    externalAutoAt.set(id, Date.now());
    void launchExternal(verdict.url);
    return true;
  }
  // keep: the page that asked often moves on to a "launching..." page right away.
  setNotice(id, { ...externalApps.noticeFor(verdict), keep: true });
  return true;
}

/** Open / Always for this site on the "Open <App>?" notice. */
function answerExternalApp(id, notice, actionId) {
  if (notice.kind !== "external-app") return { ok: false };
  // A question that only just appeared may sit under a click meant for something else.
  if (!sitePermissions.armed(notice.at, Date.now())) return { ok: false, early: true };
  const data = notice.data || {};
  const link = externalApps.launchable(data.url);
  const tab = tabs.get(id);
  setNotice(id, null);
  if (!link || !tab || tab.by !== "you") return { ok: false };
  const always = actionId === "external-always" && Boolean(data.canAlways) && !tab.private;
  if (always) {
    try { getExternalStore().allow(data.origin, link.scheme); } catch { /* asked again next time */ }
    libraryChanged();
  }
  void launchExternal(link.url);
  return { ok: true, opened: link.url, always };
}

// ---------------------------------------------------------------- the library pages
// aither://history, bookmarks, downloads, permissions, clear-data, the bookmarks bar
// and "Clear browsing data". browser-library-pages.cjs owns the channels and the fence;
// this is the host it calls.

function uiDensityMetrics() {
  return rail.resolveUiDensity(getPrefs().uiDensity, { baseZoom: resolveBrowserBaseZoom() });
}

function uiDensityState() {
  const baseZoom = resolveBrowserBaseZoom();
  const pref = rail.normalizeUiDensity(getPrefs().uiDensity);
  const effective = rail.resolveUiDensity(pref, { baseZoom });
  const auto = rail.resolveUiDensity("auto", { baseZoom });
  return {
    pref,
    effective: effective.id,
    auto: auto.id,
    autoLabel: auto.label,
    metrics: effective,
    options: rail.UI_DENSITY_ORDER.map((id) => ({ id, label: rail.UI_DENSITIES[id].label })),
  };
}

function setUiDensity(density) {
  const next = rail.normalizeUiDensity(density);
  setPrefs({ uiDensity: next });
  layout();
  pushState();
  return { ok: true, pref: next, effective: uiDensityMetrics().id, chromeHeight: chromeHeight() };
}

function uiDensityMenuItems() {
  const st = uiDensityState();
  return [
    {
      label: `Auto (${st.autoLabel})`,
      type: "radio",
      checked: st.pref === "auto",
      click: () => setUiDensity("auto"),
    },
    { type: "separator" },
    ...rail.UI_DENSITY_ORDER.map((id) => ({
      label: rail.UI_DENSITIES[id].label,
      type: "radio",
      checked: st.pref === id,
      click: () => setUiDensity(id),
    })),
  ];
}

function chromeHeight() {
  if (getPrefs().shellMode === "agy") return agyShell.agyTopbarHeight(Boolean(getPrefs().bookmarksBar));
  return rail.chromeHeightForDensity(uiDensityMetrics(), Boolean(getPrefs().bookmarksBar));
}

function setBookmarksBar(on) {
  setPrefs({ bookmarksBar: Boolean(on) });
  layout();
  pushState();
  libraryChanged();
  return Boolean(getPrefs().bookmarksBar);
}

/** Tell the open library pages their data moved (at most a few times a second). */
let libraryChangedTimer = null;
function libraryChanged() {
  if (libraryChangedTimer) return;
  libraryChangedTimer = setTimeout(() => {
    libraryChangedTimer = null;
    for (const t of tabs.tabs) {
      if (t.kind !== "internal" || !libraryPages.PAGES.includes(t.paneId)) continue;
      const view = viewOf(t.id);
      if (view) {
        try { view.webContents.send("desk:library-changed"); } catch { /* a page mid-navigation */ }
      }
    }
  }, 250);
  if (typeof libraryChangedTimer.unref === "function") libraryChangedTimer.unref();
}

/** A click on the bookmarks bar: the address must be one of the owner's bookmarks. */
function openBookmark(url) {
  if (!getLibrary().isBookmarked(url)) return { ok: false, error: "not a bookmark" };
  const id = tabs.active;
  const tab = tabs.get(id) || {};
  const view = viewOf(id);
  // In place on the owner's own web tab (as Edge does); a console page keeps its tab.
  if (view && tab.by === "you" && (tab.kind || "web") === "web") {
    void loadInView(view, url).catch(() => {});
    return { ok: true, id };
  }
  const opened = openTab("you", url);
  return opened.ok ? { ok: true, id: opened.id } : opened;
}

/** A folder on the bookmarks bar: its bookmarks (and its subfolders') as a menu. */
function bookmarkFolderMenu(name) {
  if (!win || win.isDestroyed()) return { ok: false };
  const folder = libraryMod.normFolder(name);
  const rows = getLibrary().bookmarks().filter((b) => b.folder === folder || b.folder.startsWith(`${folder}/`));
  if (!folder || !rows.length) return { ok: false };
  const { Menu } = electron();
  const template = rows.slice(0, 60).map((b) => {
    const sub = b.folder === folder ? "" : `${b.folder.slice(folder.length + 1)} / `;
    return { label: `${sub}${(b.title || b.url).slice(0, 70)}`.replace(/&/g, "&&"), click: () => { openBookmark(b.url); } };
  });
  template.push({ type: "separator" }, { label: "Manage bookmarks", click: () => { runBrowserAction("bookmarks"); } });
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true };
}

/** The smoke run answers the confirm itself; the owner gets a real dialog. */
let confirmImpl = null;
async function confirmWithOwner({ message, detail = "", button = "OK" } = {}) {
  if (confirmImpl) return Boolean(await confirmImpl({ message, detail, button }));
  if (!win || win.isDestroyed()) return false;
  const r = await electron().dialog.showMessageBox(win, {
    type: "warning", buttons: [String(button), "Cancel"], defaultId: 1, cancelId: 1, noLink: true,
    message: String(message), detail: String(detail),
  });
  return r.response === 0;
}

/**
 * "Clear browsing data", for the OWNER's profile only (PARTITION): never the agent's
 * session, never the Online sign-in. `plan` is browser-library-pages clearPlan().
 * Cookies, site data and the cache go whole: Electron exposes no time range for them.
 */
async function clearBrowsingData(plan) {
  const out = { errors: [] };
  const ses = electron().session.fromPartition(PARTITION);
  if (plan.history) {
    const lib = getLibrary();
    const before = lib.historyPage({ limit: 0 }).total;
    lib.clearHistory({ since: plan.since });
    // All of it: sync must not hand it back from the account's store (browser-sync.cjs).
    if (!plan.since) noteHistoryCleared();
    out.history = before - lib.historyPage({ limit: 0 }).total;
  }
  const wipe = async (label, dataTypes, fallback) => {
    try {
      // clearData leaves extensions' own storage alone (awconnect keeps working).
      if (typeof ses.clearData === "function") await ses.clearData({ dataTypes });
      else await fallback();
      return true;
    } catch (error) {
      out.errors.push(`${label}: ${(error && error.message) || error}`);
      return false;
    }
  };
  if (plan.cookies) {
    out.cookies = await wipe("cookies and site data",
      ["cookies", "localStorage", "indexedDB", "fileSystems", "serviceWorkers", "webSQL", "backgroundFetch"],
      () => ses.clearStorageData({ storages: ["cookies", "localstorage", "indexdb", "filesystem", "serviceworkers", "websql", "cachestorage"] }));
  }
  if (plan.cache) out.cache = await wipe("cache", ["cache"], () => ses.clearCache());
  if (plan.passwords) {
    try {
      const vault = getVault();
      const gone = vault.list().filter((e) => !plan.since || (Number(e.at) || 0) >= plan.since);
      for (const e of gone) vault.remove(e.id);
      out.passwords = gone.length;
    } catch (error) {
      out.errors.push(`passwords: ${(error && error.message) || error}`);
    }
  }
  pushState();
  return out;
}

/** The owner cleared ALL history: sync drops it on every device instead of restoring it here. */
function noteHistoryCleared() {
  try { getSync().noteHistoryCleared(); } catch { /* sync never breaks browsing */ }
}

const libraryHost = Object.freeze({
  library: () => getLibrary(),
  downloads: () => downloads,
  // The remembered "Always open <App>" answers are listed and taken back with the rest.
  permissions: () => externalApps.withExternal(getPermissionStore(), getExternalStore()),
  revokePermission,
  open: (url) => openTab("you", url).ok,
  goto: (pane) => openInternal(pane, null) !== false,
  openFile: (file) => electron().shell.openPath(file),
  showFile: (file) => electron().shell.showItemInFolder(file),
  /** Ask for a file again, in the owner's session (will-download makes it a row). */
  download: (url) => {
    if (!policy.isNavigable(url)) return false;
    electron().session.fromPartition(PARTITION).downloadURL(url);
    return true;
  },
  confirm: confirmWithOwner,
  pickSave: async ({ title, name }) => {
    const { app, dialog } = electron();
    const r = await dialog.showSaveDialog(win, { title, defaultPath: path.join(app.getPath("documents"), name),
      filters: [{ name: "Bookmarks HTML", extensions: ["html"] }] });
    return r.canceled || !r.filePath ? null : r.filePath;
  },
  pickOpen: async ({ title }) => {
    const r = await electron().dialog.showOpenDialog(win, { title, properties: ["openFile"],
      filters: [{ name: "Bookmarks HTML", extensions: ["html", "htm"] }] });
    return r.canceled || !r.filePaths[0] ? null : r.filePaths[0];
  },
  clearData: clearBrowsingData,
  passwordCount: () => { try { return getVault().count(); } catch { return 0; } },
  bar: () => Boolean(getPrefs().bookmarksBar),
  setBar: (on) => setBookmarksBar(on),
  historyCleared: noteHistoryCleared,
  // A bookmark added, renamed or deleted on a library page is a change sync carries.
  changed: () => { pushState(); libraryChanged(); touchSync(); },
});
// ============================================================== end Edge parity

/** AitherOS Online is hovering on the real desktop (the desk's overlay window). */
function overlayOnDesktop() {
  try { return Boolean(shellHost && shellHost.overlayVisible()); } catch { return false; }
}

/** The OS frame of the overlay on the tab on screen, when there is one. */
function activeOverlayFrame() {
  const view = activeView();
  return getPrefs().overlay && alive(view) ? getOverlay().osFrame(view.webContents) : null;
}

function syncPageTaskbars() {
  for (const view of views.values()) if (alive(view)) syncPageTaskbar(view.webContents);
}

/** Reserve clearance above Windows' auto-hide taskbar when maximized to full screen height. */
function winAutoHideBottomInset() {
  if (process.platform !== "win32" || !win || win.isDestroyed() || !win.isMaximized()) return 0;
  try {
    const { screen } = electron();
    const disp = screen.getDisplayMatching(win.getBounds());
    if (!disp || !disp.bounds || !disp.workArea) return 0;
    const dispBottom = disp.bounds.y + disp.bounds.height;
    const waBottom = disp.workArea.y + disp.workArea.height;
    // Only when Windows auto-hide taskbar leaves workArea flush with the physical bottom edge
    if (waBottom >= dispBottom - 2) return 40;
  } catch { /* display metrics optional in headless tests */ }
  return 0;
}

function activeTabUrl() {
  const view = activeView();
  if (view) return view.webContents.getURL() || "";
  const tab = tabs.get(tabs.active);
  return (tab && tab.viewSpec && tab.viewSpec.url) || "";
}

function currentSmartPosture() {
  const p = getPrefs();
  return agyShell.resolveSmartPanePosture({
    url: activeTabUrl(),
    prefs: p,
    sessionOverrides: sessionPaneOverrides,
    panelDetached: paneDetached("panel"),
    shellMode: p.shellMode,
  });
}

function currentRectsFor(bounds, docked) {
  const p = getPrefs();
  const panes = p.desk.panes;
  if (p.shellMode === "agy") {
    const posture = currentSmartPosture();
    return agyShell.agyLayout(bounds, {
      leftSidebarWidth: p.agyLeftWidth,
      leftCollapsed: posture.leftCollapsed,
      rightPaneWidth: p.panelWidth,
      rightCollapsed: posture.rightCollapsed,
      chromeHeight: chromeHeight(),
      bookmarksBar: Boolean(p.bookmarksBar),
      taskbarHeight: stripShown() && !paneDetached("taskbar") ? rail.TASKBAR_HEIGHT : 0,
      dockHeight: dockShown() && !paneDetached("dock") ? rail.dockHeightFor(p) : 0,
      bottomInset: winAutoHideBottomInset(),
      dockSide: panes.dock.side,
    });
  }
  // A detached pane takes no room here: its window holds it.
  return rail.railLayout(bounds, {
    collapsed: p.railCollapsed, docked, chromeHeight: chromeHeight(), railWidth: p.railWidth,
    panelWidth: p.panelWidth, panelCollapsed: p.panelCollapsed || paneDetached("panel"),
    taskbarHeight: stripShown() && !paneDetached("taskbar") ? rail.TASKBAR_HEIGHT : 0,
    dockHeight: dockShown() && !paneDetached("dock") ? rail.dockHeightFor(p) : 0,
    bottomInset: winAutoHideBottomInset(),
    railSide: panes.rail.side, panelSide: panes.panel.side, dockSide: panes.dock.side,
    avatarSide: panes.avatar.side, layersSide: panes.layers.side, layersVisible: panes.layers.visible,
    avatarOrder: panes.avatar.order, layersOrder: panes.layers.order,
  });
}

/** The dock takes its strip: enabled, and its page did not fail to load. */
function dockShown() {
  return Boolean(getPrefs().dock) && dockStatus !== "unavailable";
}

/** Ctrl+` (Cmd+` on macOS), no other modifier: the terminal dock's key (VS Code's). Pure. */
function isDockKey(input) {
  if (!input || input.type !== "keyDown" || input.alt || input.shift) return false;
  if (!(input.control || input.meta)) return false;
  return input.code === "Backquote" || input.key === "`";
}

/** Tell the dock page whether it is open, so its strip draws the right chevron. */
function sendDockState() {
  sendTaskbarState();
  if (!alive(dockView)) return;
  const p = getPrefs();
  try {
    dockView.webContents.send("desk:terminal-dock-state", { open: Boolean(p.dockOpen), height: p.dockHeight });
  } catch { /* the page is going away */ }
}

/**
 * The taskbar strip's desk-state (browser-taskbar-preload.cjs): the commands it may offer
 * (Veil draws the terminal button only when "terminal-dock.toggle" is listed) and the
 * dock's open state. The strip is a different document from the dock, so it is told too.
 */
const TASKBAR_COMMANDS = Object.freeze(["terminal-dock.toggle"]);
let lastTaskbarStateKey = "";
function sendTaskbarState({ force = false } = {}) {
  if (!alive(taskbarView)) return;
  const p = getPrefs();
  const commands = p.dock && dockStatus !== "unavailable" ? TASKBAR_COMMANDS.slice() : [];
  const open = Boolean(p.dockOpen);
  const key = `${commands.join(",")}|${open ? 1 : 0}`;
  if (!force && key === lastTaskbarStateKey) return;
  lastTaskbarStateKey = key;
  try {
    taskbarView.webContents.send("desk:taskbar-state", { commands, terminalDock: { open } });
  } catch { /* the page is going away */ }
}

/** Open, close (or flip, when `open` is undefined) the dock; opening focuses it. */
function setDockOpen(open) {
  const want = open === undefined ? !getPrefs().dockOpen : Boolean(open);
  setPrefs({ dockOpen: want, dock: true });
  ensureDock();
  layout();
  pushState();
  sendDockState();
  if (want && alive(dockView)) dockView.webContents.focus();
  return { ok: true, open: want };
}

/** What the dock page may ask of the window (terminal-window.cjs desk:terminal-dock). */
function dockAction(action, arg) {
  if (action === "toggle") return setDockOpen(undefined);
  if (action === "open") return setDockOpen(true);
  if (action === "close") return setDockOpen(false);
  if (action === "state") return { ok: true, open: Boolean(getPrefs().dockOpen) };
  if (action === "split-close") return closeSplit();
  // "Move to split" (was "popout"): the session opens BESIDE this page in the same
  // window, not in a whole new tab. "popout" stays an alias for an older dock page.
  if (action === "split" || action === "popout") {
    const url = dockIn.moveToSplitUrl(arg);
    if (!url) return { ok: false, error: "bad session id" };
    const opened = openSplit(url);
    return opened && opened.ok ? { ok: true, split: true } : (opened || { ok: false, error: "the split pane is not available" });
  }
  return { ok: false, error: `no dock action ${action}` };
}
terminalWindow.setDockHost({ run: dockAction });

/**
 * A shell came or went in the terminal page: record the id on the STAGE that is active,
 * so switching stages (now or after a restart) says which sessions that stage was using.
 * The dock itself is one page per window -- the record is what makes it a stage's.
 */
function noteStageTerminal(sessionId, action) {
  const id = String(sessionId || "");
  if (!id) return;
  const arrangement = browserStages.find(getStages(), activeStageId());
  if (!arrangement) return;
  const set = new Set(arrangement.terminals);
  if (action === "attach") set.add(id); else set.delete(id);
  const r = browserStages.setContext(getStages(), activeStageId(), { terminals: [...set] });
  if (r.ok) setStages(r.doc);
}
terminalWindow.setSessionWatcher(noteStageTerminal);

/** The split pane's view, when it is alive. */
function splitShown() {
  return alive(splitView) ? splitView : null;
}

/**
 * Open `url` (an aither:// page) in a split pane of this window beside the active tab.
 * One pane per window: opening another replaces it. Answers the failure, never throws.
 */
function openSplit(url) {
  if (!win || win.isDestroyed()) return { ok: false, error: "the browser is not open" };
  const address = dockIn.asSplitUrl(url);
  const parsed = address && internal.parseInternalUrl(address);
  if (!parsed) return { ok: false, error: "only an Aither page can open in a split pane" };
  if (!internal.paneById(parsed.paneId)) return { ok: false, error: `no Aither page called ${parsed.paneId}` };
  closeSplit();
  ensureInternalSession();
  ensurePinned();
  splitView = createPageView("internal", { paneId: parsed.paneId, partition: null }, null);
  const view = splitView;
  const wc = view.webContents;
  // The pane never leaves its page: a web link opens as a tab, like the dock.
  wc.setWindowOpenHandler(({ url: next }) => {
    if (/^https?:/i.test(String(next))) openTab("you", next, { activate: true });
    return { action: "deny" };
  });
  wc.on("will-navigate", (event, next) => {
    if (!String(next).startsWith("aither://")) event.preventDefault();
  });
  wc.on("before-input-event", (event, input) => {
    if (isDockKey(input)) { event.preventDefault(); setDockOpen(undefined); }
    if (isBringInKey(input)) { event.preventDefault(); void bringInMenu(); }
  });
  wc.on("render-process-gone", () => {
    if (splitView !== view) return;
    closeSplit();
  });
  win.contentView.addChildView(view);
  if (alive(panelView)) win.contentView.addChildView(panelView);
  if (alive(taskbarView)) win.contentView.addChildView(taskbarView);
  layout();
  pushState();
  void loadInView(view, address).catch(() => {
    if (splitView !== view) return;
    closeSplit();
  });
  return { ok: true };
}

/** Take the split pane away (its page is closed; nothing else is touched). */
function closeSplit() {
  const view = splitView;
  splitView = null;
  if (!view) return { ok: true, closed: false };
  try { if (win && !win.isDestroyed()) win.contentView.removeChildView(view); } catch { /* already detached */ }
  try { if (alive(view)) view.webContents.close(); } catch { /* closing */ }
  forgetPlacement(view);
  layout();
  pushState();
  return { ok: true, closed: true };
}

/** Ctrl+Shift+` : bring a terminal INTO the container (the picker). Pure. */
function isBringInKey(input) {
  if (!input || input.type !== "keyDown" || input.alt) return false;
  if (!(input.control || input.meta) || !input.shift) return false;
  return input.code === "Backquote" || input.key === "`" || input.key === "~";
}

/** The awsh client the picker reads /sessions/unified with (the daemon's bearer stays here). */
let dockInClient = null;
function terminalClient() {
  if (!dockInClient) dockInClient = require("./terminal-client.cjs").createTerminalClient();
  return dockInClient;
}

/** Resume a DISCOVERED Claude tab under the daemon, then move the new session into the pane. */
async function resumeIntoPane(row) {
  const r = await terminalClient().resume(row.id, { cwd: row.cwd });
  if (!r || !r.ok || !r.session) return { ok: false, error: (r && r.error) || "the daemon could not resume it" };
  return openSplit(dockIn.moveToSplitUrl(r.session.id));
}

/** "Raise that Windows Terminal tab": focus it (it is not ours; nothing is typed). */
async function raiseExternalTab(row) {
  try {
    return await require("./tui-answer.cjs").typeIntoSession(row.label, "");
  } catch (error) {
    return { ok: false, error: String((error && error.message) || error) };
  }
}

/**
 * The "Bring in a terminal" picker: the daemon's sessions attach directly; a Claude Code
 * tab running under Windows Terminal cannot be attached (its pty is WT's), so it is
 * offered as "Resume here" with the honest copy, plus the option to raise that WT tab.
 */
async function bringInMenu() {
  if (!win || win.isDestroyed()) return { ok: false, error: "the browser is not open" };
  const { Menu } = electron();
  const client = terminalClient();
  // The ONE directory the picker lists: /sessions/unified, split by origin. An older
  // daemon without the route falls back to its two endpoints (same rows, same decision).
  let directory = await client.unified();
  if (!directory || !directory.ok) {
    const [list, external] = await Promise.all([client.list(), client.external()]);
    directory = {
      ok: Boolean((list && list.ok) || (external && external.ok)),
      sessions: (list && list.ok && list.sessions) || [],
      external: (external && external.ok && external.sessions) || [],
    };
  }
  const rows = dockIn.pickerRows({ sessions: directory.sessions, external: directory.external });
  const template = [];
  if (!rows.length) {
    template.push({ label: directory.ok ? "No sessions to bring in" : "The awsh daemon did not answer", enabled: false });
  }
  for (const row of rows) {
    if (row.kind === "daemon") {
      template.push({ label: `Attach ${row.label}`, click: () => openSplit(dockIn.moveToSplitUrl(row.id)) });
      continue;
    }
    template.push({
      label: `Resume here — ${row.label}`,
      submenu: [
        { label: "Resume here", click: () => void resumeIntoPane(row) },
        { label: row.detail, enabled: false },
        { type: "separator" },
        { label: "Raise the Windows Terminal tab (answer it there)", click: () => void raiseExternalTab(row) },
      ],
    });
  }
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true, rows: rows.length };
}

/** The tab strip's "+" menu: a new tab, or a terminal brought INTO the container. */
function newTabMenu() {
  if (!win || win.isDestroyed()) return { ok: false, error: "the browser is not open" };
  const { Menu } = electron();
  const template = [
    { label: "New tab", click: () => runBrowserAction("new-tab") },
    { label: "New InPrivate tab", click: () => runBrowserAction("inprivate") },
    { type: "separator" },
    { label: "Bring in a terminal…", accelerator: "CmdOrCtrl+Shift+`", registerAccelerator: false,
      click: () => void bringInMenu() },
  ];
  // An open split pane needs a way out from anywhere (its page fills the pane, and a
  // WebContentsView carries no chrome of its own).
  if (splitShown()) template.push({ type: "separator" }, { label: "Close the split pane", click: () => closeSplit() });
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true };
}

/** A dropped path's kind, judged by MAIN (the renderer never decides a path's kind). */
function droppedEntries(paths) {
  const fs = require("node:fs");
  const out = [];
  for (const p of Array.isArray(paths) ? paths.slice(0, 20) : []) {
    const raw = String(p || "");
    if (!raw) continue;
    // Never stat a path on another machine: it blocks on the SMB timeout and can
    // hand a share's host an NTLM challenge. dockDrop refuses these before here.
    if (dockIn.isNetworkPath(raw)) continue;
    try {
      out.push({ path: raw, dir: fs.statSync(raw).isDirectory() });
    } catch { /* vanished, or not on this machine: dropRouting refuses an empty list */ }
  }
  return out;
}

/**
 * A folder (or file) dropped on the tab strip or the split pane opens in Files: a
 * folder as its own root; a file in its folder with the file selected. `where: "split"`
 * puts it in the split pane, anything else opens a tab.
 */
function dockDrop(payload) {
  const p = payload && typeof payload === "object" ? payload : {};
  const paths = Array.isArray(p.paths) ? p.paths : [];
  // A share on another machine is not a Files folder: say so rather than stat it.
  if (paths.some((one) => dockIn.isNetworkPath(one))) {
    return { ok: false, error: "that folder is on another machine — Files opens folders on this PC" };
  }
  const route = dockIn.dropRouting(droppedEntries(paths));
  if (route.kind !== "files") return { ok: false, error: route.reason };
  const params = new URLSearchParams({ root: route.root });
  if (route.select) params.set("select", route.select);
  const url = `aither://files/?${params.toString()}`;
  if (p.where === "split") return openSplit(url);
  // An already-open Files tab takes the drop (a deep link navigates it); else a new tab.
  const existing = tabForPane("files");
  if (existing) {
    showTab(existing.id);
    const view = viewOf(existing.id);
    if (alive(view)) void loadInView(view, url).catch(() => {});
    return { ok: true, tab: existing.id };
  }
  const opened = openTab("you", url);
  return opened.ok ? { ok: true, tab: opened.id } : opened;
}

/** A drop must come from this window's chrome, or from the split pane's own page. */
function fromSplitPane(event) {
  const view = splitShown();
  return Boolean(view && event && event.sender === view.webContents);
}

/** The terminal dock along the bottom (an aither://terminal page), created once per window. */
function ensureDock() {
  if (!win || win.isDestroyed() || alive(dockView) || !getPrefs().dock) return;
  ensureInternalSession();
  dockView = createPageView("internal", { paneId: "terminal", partition: null }, null);
  dockStatus = "loading";
  const view = dockView;
  const wc = view.webContents;
  // The dock never leaves the terminal page: a web link opens as a tab.
  wc.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(String(url))) openTab("you", url, { activate: true });
    return { action: "deny" };
  });
  wc.on("will-navigate", (event, url) => {
    if (!String(url).startsWith("aither://terminal/")) event.preventDefault();
  });
  wc.on("before-input-event", (event, input) => {
    if (isDockKey(input)) { event.preventDefault(); setDockOpen(undefined); }
    if (isBringInKey(input)) { event.preventDefault(); void bringInMenu(); }
  });
  wc.on("did-finish-load", () => { dockStatus = "ok"; sendDockState(); });
  wc.on("did-fail-load", (_e, code, desc, _url, isMain) => {
    if (!isMain || code === -3) return;
    console.warn(`[desk] terminal dock did not load: ${desc} (${code})`);
    dockStatus = "unavailable";
    layout();
    pushState();
  });
  wc.on("render-process-gone", () => {
    // A crashed dock comes back rather than leaving a hole above the taskbar.
    if (dockView !== view) return;
    try { win.contentView.removeChildView(view); } catch { /* already detached */ }
    dockView = null;
    dockStatus = "off";
    setTimeout(() => { ensureDock(); layout(); }, 1000);
  });
  win.contentView.addChildView(view);
  // The taskbar's menus open upward over the dock: keep the taskbar on top.
  if (alive(taskbarView)) win.contentView.addChildView(taskbarView);
  void loadInView(view, DOCK_URL).catch(() => {
    if (dockView !== view) return;
    dockStatus = "unavailable";
    layout();
    pushState();
  });
}

/** awconnect, built in: a row under Online that opens its own UI (browser-extensions.cjs). */
function withAwconnectRow(sections, active) {
  const row = {
    kind: "browser", id: "awconnect", label: "awcopilot", icon: "globe", active: Boolean(active && active.kind === "extension"),
    hint: awconnect.ok ? `awcopilot ${awconnect.version}, built into AitherBrowser`
      : `awcopilot is not loaded: ${awconnect.error}`,
  };
  const online = sections.find((sec) => sec.name === "Online");
  if (online) {
    online.rows = [...online.rows, row];
    online.total = (online.total || 0) + 1;
    online.hidden = Math.max(0, online.total - online.rows.length);
  } else {
    // A destination the catalogue did not file (awconnect is the browser's own): it
    // rides behind "More destinations", like every non-primary section.
    sections.push({ name: "Online", primary: false, rows: [row], hidden: 0, total: 1 });
  }
  // Media Forge: its own UI, in a tab (images, clips, 3D, avatars on the fleet GPU).
  const apps = sections.find((sec) => sec.name === "Apps");
  const forge = { kind: "browser", id: "forge", label: "Media Forge", icon: "image", active: false,
    hint: "Media Forge: images, clips, 3D and avatars on the fleet's GPU" };
  if (apps) apps.rows = [forge, ...apps.rows];
  return sections;
}

/** Switch between unified AGY 3-Pane shell ("agy", default) and optional "classic" shell. */
function setShellMode(mode) {
  const next = agyShell.normalizeShellMode(mode);
  setPrefs({ shellMode: next });
  layout();
  pushState();
  return { ok: true, shellMode: next };
}

/** Persist one of the 4 authentic @aither/agy-shell neutral surfaces (obsidian | grey | papyrus | white). */
function setAgySurface(surface) {
  const next = agyShell.normalizeSurface(surface);
  setPrefs({ agySurface: next });
  if (win && !win.isDestroyed() && typeof win.setBackgroundColor === "function") {
    try { win.setBackgroundColor(agyShell.surfaceTokens(next).chrome); } catch { /* ignore */ }
  }
  pushState();
  return { ok: true, surface: next };
}

/** Open or focus any of the 14 canonical AGY Agent Workbenches or AGY Hub / openAW in a real live Chromium tab. */
function openAgyTarget(idOrAlias) {
  const target = agyShell.resolveAgyTarget(idOrAlias);
  if (!target) return { ok: false, error: `unknown AGY target: ${String(idOrAlias || "")}` };
  if (agyShell.findAgyAgent(target.id)) {
    setPrefs({ agyActiveAgent: target.id });
  }
  const existing = agyShell.findTabForAgyTarget(tabList(), target.url);
  if (existing) {
    showTab(existing.id);
    return { ok: true, id: target.id, url: target.url, tabId: existing.id, reused: true };
  }
  const opened = openTab("you", target.url, { activate: true, label: target.name });
  if (!opened || !opened.ok) {
    return { ok: false, error: (opened && opened.error) || "could not open AGY workbench tab" };
  }
  return { ok: true, id: target.id, url: target.url, tabId: opened.id, reused: false };
}

/** Execute a Folded AitherBrowser Power Dock utility action cleanly through existing browser-*.cjs IPCs. */
async function runAgyDockAction(actionId) {
  const id = String(actionId || "").trim().toLowerCase();
  switch (id) {
    case "bookmarks":
      return { ok: runBrowserAction("bookmarks") !== false, action: id, url: "aither://bookmarks/" };
    case "history":
      return { ok: runBrowserAction("history") !== false, action: id, url: "aither://history/" };
    case "downloads":
      return { ok: runBrowserAction("downloads") !== false, action: id, url: "aither://downloads/" };
    case "adblock":
      return shieldMenu();
    case "extensions":
      return openInternal("extensions", null)
        ? { ok: true, action: id, url: "aither://extensions/" }
        : { ok: false, error: "extensions page is unavailable" };
    case "awconnect":
      return openAwconnect();
    case "edge-import": {
      const edgeRes = await browserCommand("browser.import-edge");
      if (edgeRes && edgeRes.ok) return { ...edgeRes, action: id };
      let chromiumProfiles = [];
      try { chromiumProfiles = require("./browser-edge-import.cjs").chromiumProfileDirs(); } catch { /* none */ }
      if (chromiumProfiles.length) {
        const chromRes = await importFromChromiumProfile({ profileDir: chromiumProfiles[0].dir, importCookies: true, importPasswords: true });
        return { ...(chromRes || { ok: false }), action: id, source: "chromium" };
      }
      return edgeRes || { ok: false, error: "no Edge or Chromium profiles found" };
    }
    case "canvas":
      return openInternal("canvas", null)
        ? { ok: true, action: id, url: "aither://canvas/" }
        : { ok: false, error: "canvas page is unavailable" };
    case "audit": {
      try {
        const ws = getWorkspace();
        const audit = ws && ws.audit;
        const rows = audit && typeof audit.read === "function" ? audit.read({ limit: 40 }) : [];
        const stats = audit && typeof audit.stats === "function" ? audit.stats() : { written: 0, dropped: 0, queued: 0 };
        return { ok: true, action: id, rows, stats };
      } catch (error) {
        return { ok: false, action: id, error: String((error && error.message) || error), rows: [], stats: { written: 0, dropped: 0, queued: 0 } };
      }
    }
    case "audit-chronicle":
      return openInternal("chronicle", null)
        ? { ok: true, action: id, url: "aither://chronicle/" }
        : { ok: false, error: "chronicle page is unavailable" };
    default:
      return { ok: false, error: `unknown AGY dock action: ${id}` };
  }
}

/** Execute a Right AGY Agent Companion quick action chip. */
async function runAgyCompanionAction(actionId) {
  const id = String(actionId || "").trim().toLowerCase();
  const view = activeView();
  const url = view ? view.webContents.getURL() : "";
  const title = view ? view.webContents.getTitle() : "";
  switch (id) {
    case "snapshot": {
      const snap = await runInPage("snapshot", {}, "owner").catch((error) => ({
        ok: false,
        error: String((error && error.message) || error),
      }));
      if (!snap || snap.ok === false) {
        return { ok: false, action: id, error: (snap && snap.error) || "could not snapshot this page", url, title };
      }
      const items = Array.isArray(snap.items) ? snap.items.slice(0, 40) : [];
      return {
        ok: true,
        action: id,
        url: snap.url || url,
        title: snap.title || title,
        count: Number(snap.count) || items.length,
        items,
      };
    }
    case "ask": {
      sessionPaneOverrides.panel = "open";
      if (getPrefs().panelCollapsed) setPrefs({ panelCollapsed: false });
      layout();
      pushState();
      if (alive(panelView)) {
        try { panelView.webContents.focus(); } catch { /* ignore */ }
      }
      return { ok: true, action: id, url, title };
    }
    case "search-a30": {
      let query = title;
      if (!query && url) {
        try { query = new URL(url).hostname.replace(/^www\./, ""); } catch { query = ""; }
      }
      const targetUrl = agyShell.buildA30SearchUrl(query);
      const opened = openTab("you", targetUrl, { activate: true, label: "a30.sh Search" });
      return opened && opened.ok ? { ok: true, action: id, url: targetUrl, tabId: opened.id }
        : { ok: false, action: id, error: (opened && opened.error) || "could not open a30.sh" };
    }
    case "eusyra":
      return openAgyTarget("iris");
    case "mcp": {
      const res = await openAwconnect();
      if (res && res.ok) return { ...res, action: id };
      return openInternal("extensions", null)
        ? { ok: true, action: id, url: "aither://extensions/" }
        : (res || { ok: false, error: "MCP / Connect is unavailable" });
    }
    default:
      return { ok: false, error: `unknown AGY companion action: ${id}` };
  }
}

/** Unified AGY 3-Pane shell state shipped on every desk:browser-state push. */
function agyState() {
  const p = getPrefs();
  const isAgy = p.shellMode === "agy";
  const view = activeView();
  const activeTab = tabs.get(tabs.active) || {};
  const wc = view ? view.webContents : null;
  const url = wc ? wc.getURL() : "";
  const rawRects = win && !win.isDestroyed() ? currentRects() : null;
  const contentBounds = win && !win.isDestroyed() ? effectiveContentBounds() : { x: 0, y: 0, width: 0, height: 0 };
  const fullscreen = htmlFullscreen.tab() != null && htmlFullscreen.tab() === tabs.active;
  const rects = rawRects ? htmlFullscreen.rects(rawRects, contentBounds, tabs.active) : null;
  const ab = adblockImpl;
  const blockedCount = ab && wc ? ab.blockedOn(wc.id) : 0;
  let auditWritten = 0;
  try {
    const ws = workspaceImpl;
    if (ws && ws.audit && typeof ws.audit.stats === "function") auditWritten = Number(ws.audit.stats().written) || 0;
  } catch { /* best-effort */ }
  const dlCount = downloads.list().length;
  const scope = stageScope();
  const profile = activeTab.private
    ? "InPrivate"
    : activeTab.by === "agent"
      ? "Agent"
      : (scope && scope.live && scope.workspace)
        ? `Work · ${scope.workspace}`
        : "Owner";
  const posture = currentSmartPosture();
  return {
    shellMode: p.shellMode,
    surface: p.agySurface,
    surfaces: agyShell.AGY_SURFACES.map((id) => ({
      id,
      label: agyShell.AGY_SURFACE_TOKENS[id].label,
      swatch: agyShell.AGY_SURFACE_TOKENS[id].swatch,
      scheme: agyShell.AGY_SURFACE_TOKENS[id].scheme,
    })),
    activeAgent: p.agyActiveAgent,
    leftWidth: rects ? rects.rail.width : (posture.leftCollapsed ? 0 : p.agyLeftWidth),
    leftCollapsed: posture.leftCollapsed,
    rightWidth: rects ? rects.panel.width : (posture.rightCollapsed ? 0 : p.panelWidth),
    rightCollapsed: posture.rightCollapsed,
    posture,
    companionHeaderHeight: isAgy && rects && rects.companionHeader && !fullscreen ? rects.companionHeader.height : 0,
    fullscreen,
    departments: agyShell.getAgyByDepartment(),
    agents: agyShell.AGY_AGENTS,
    hubs: agyShell.AGY_HUB_LINKS,
    collapsedDepts: p.agyCollapsedDepts || [],
    dock: agyShell.AGY_POWER_DOCK.map((item) => ({
      ...item,
      badge: item.id === "adblock" ? blockedCount
        : item.id === "downloads" ? dlCount
          : item.id === "audit" ? auditWritten
            : 0,
      active: item.id === "extensions" ? Boolean(awconnect.ok)
        : item.id === "adblock" ? Boolean(ab && ab.enabled())
          : false,
    })),
    chips: agyShell.AGY_COMPANION_CHIPS,
    engineBadges: {
      obscuraAvailable: Boolean(engineBridges.obscura),
      chuzzAvailable: Boolean(engineBridges.chuzz),
      stealth: Boolean(activeTab.private || engineBridges.obscura),
      profile,
      inPrivate: Boolean(activeTab.private),
      web: activeTab.kind === "web" && /^https?:/i.test(url),
    },
    contextPush: lastContextPush,
    contextPushEnabled: p.agyContextPushEnabled !== false,
    panelSurface: panelSurfaceMode,
    panelDockedExtensionUrl,
    rects: rects && isAgy ? {
      left: fullscreen ? { x: 0, y: 0, width: 0, height: 0 } : rects.left,
      leftResizer: fullscreen ? { x: 0, y: 0, width: 0, height: 0 } : rects.leftResizer,
      topbar: fullscreen ? { x: 0, y: 0, width: 0, height: 0 } : rects.topbar,
      stageFrame: fullscreen ? rects.page : rects.stageFrame,
      page: rects.page,
      resizer: fullscreen ? { x: 0, y: 0, width: 0, height: 0 } : rects.resizer,
      companionHeader: fullscreen ? { x: 0, y: 0, width: 0, height: 0 } : rects.companionHeader,
      panel: rects.panel,
      dock: rects.dock,
      taskbar: rects.taskbar,
    } : null,
  };
}

/** What the rail shows: sections of pages and apps, the layer strip, collapsed or not. */
function railState() {
  const active = tabs.get(tabs.active);
  let overlayVisible = false;
  try { overlayVisible = Boolean(shellHost && shellHost.overlayVisible()); } catch { /* off */ }
  const docked = hostDocked();
  const p = getPrefs();
  const posture = currentSmartPosture();
  const rects = win && !win.isDestroyed() ? currentRects() : null;
  const effRailCollapsed = p.shellMode === "agy" ? posture.leftCollapsed : p.railCollapsed;
  const effPanelCollapsed = p.shellMode === "agy" ? posture.rightCollapsed : p.panelCollapsed;
  return {
    collapsed: effRailCollapsed,
    width: rects ? rects.rail.width : (p.shellMode === "agy" ? (effRailCollapsed ? 0 : p.agyLeftWidth) : rail.railWidth(p.railCollapsed, p.railWidth)),
    gutter: rail.GUTTER,
    panel: rects ? { x: rects.panel.x, width: rects.panel.width, collapsed: effPanelCollapsed } : null,
    taskbar: { on: p.taskbar, status: taskbarStatus, height: rects ? rects.taskbar.height : 0, owner: currentStripOwner() },
    dock: { on: p.dock, open: p.dockOpen, status: dockStatus, rect: rects ? rects.dock : null },
    collapsedSections: p.collapsedSections,
    expandedSections: p.expandedSections || [],
    // The page size the rail caps at, so the chrome never hard-codes the five law.
    sectionPage: rail.SECTION_PAGE,
    // Reveal the non-primary destinations (the rail's "More destinations").
    allSections: Boolean(p.railAllSections),
    docked,
    avatarHiddenByOs: isAvatarHiddenByOs(),
    slot: rects ? rects.avatar : null,
    // The owner's arrangement (desk-layout arrangeRail) BEFORE the five-row cap, so
    // "+N more" applies to the rail they arranged. Pinned is always a primary section.
    sections: withAwconnectRow(rail.railView(arrangedSections(active),
      { expanded: p.expandedSections || [], primary: [deskLayout.PINNED_SECTION, ...rail.PRIMARY_SECTIONS] }), active),
    awconnect: awconnect.ok ? { ok: true, version: awconnect.version } : { ok: false, error: awconnect.error },
    layers: deskLayout.orderLayers(rail.layerRows({ docked, overlayVisible, browserOpen: true, overPages: getPrefs().overlay }),
      p.desk.layerOrder),
    // Every pane's rectangle: the grips, the edit-layout schematic and the chrome's own
    // columns are placed from these, never from a second copy of the geometry.
    rects: rects ? { rail: rects.rail, page: rects.page, panel: rects.panel, dock: rects.dock, taskbar: rects.taskbar } : null,
    layout: layoutState(),
  };
}

/** railSections() in the owner's arrangement (pins, moved and removed rows, section order). */
function arrangedSections(active = tabs.get(tabs.active)) {
  const p = getPrefs();
  return deskLayout.arrangeRail(rail.railSections(require("./console-window.cjs").PANES,
    { activePane: active && active.by === "you" ? active.paneId || null : null, signedIn: hostSignedIn(),
      owner: hostOwner(), modes: p.launchModes }), p.desk.rail);
}

/** What the Customize panel and edit-layout mode render: sides, presets, what is detached. */
function layoutState() {
  const desk = getPrefs().desk;
  return {
    editing: editingLayout,
    sides: Object.fromEntries(Object.entries(desk.panes).map(([id, pane]) => [id, pane.side])),
    layersVisible: desk.panes.layers.visible,
    avatarOrder: desk.panes.avatar.order,
    layersOrder: desk.panes.layers.order,
    allowed: deskLayout.SIDES,
    labels: deskLayout.PANE_LABELS,
    detachable: deskLayout.DETACHABLE,
    detached: paneSurfaces.snapshot(),
    presets: deskLayout.presetList(desk),
    activePreset: desk.activePreset,
    hiddenRows: desk.rail.hidden.length,
    pinnedRows: desk.rail.pinned.length,
  };
}

/**
 * What a URL opens as: a web page, an aither:// page (internal), or a hosted pane
 * (AitherOS Online in its own signed-in partition). Unknown aither:// pages refuse.
 */
function classify(url) {
  const parsed = internal.parseInternalUrl(url);
  if (!parsed) return { kind: "web", url, paneId: null, partition: null };
  const route = internal.resolveRequest(url, { rendererUrl: internalConfig.rendererUrl,
    hostedUrl: internalConfig.hostedUrl });
  if (route.type === "hosted") return { kind: "hosted", url: route.url, paneId: parsed.paneId, partition: route.partition };
  if (route.type === "missing" && route.status === 404) return { kind: "refused", error: route.reason };
  return { kind: "internal", url, paneId: parsed.paneId, partition: null };
}

/** The aither:// handler, on the internal session only, once. */
function ensureInternalSession() {
  if (internalReady) return;
  const { session } = electron();
  const ses = session.fromPartition(internal.INTERNAL_PARTITION);
  internal.installInternalProtocol(ses, {
    rendererUrl: () => (typeof internalConfig.rendererUrl === "function"
      ? internalConfig.rendererUrl() : internalConfig.rendererUrl),
    hostedUrl: internalConfig.hostedUrl,
    // Read at request time: main may configure after the session exists.
    modelFile: (name) => (typeof internalConfig.modelFile === "function" ? internalConfig.modelFile(name) : null),
  });
  // The microphone, for an aither: page only -- the grant the console's default
  // session gave its panes (Inbox dictation, Settings "Grant mic"). Web tabs live
  // in another session and keep policy.allowPermission's deny-all.
  internal.installInternalPermissions(ses);
  internalReady = true;
}

/** A hosted tab is signed in BEFORE it loads, the way the console's hosted pane is. */
async function loadHostedTab(view, url) {
  const prepare = internalConfig.hostedPrepare;
  if (typeof prepare === "function") {
    try { await prepare(); } catch { /* it still loads; the site shows its own sign-in */ }
  }
  if (alive(view)) await loadInView(view, url);
}

/** AitherOS Online's signed-in partition (the hosted pane's), which the taskbar shares. */
function onlinePartition() {
  const hosted = require("./console-window.cjs").PANES.find((pane) => pane && pane.kind === "hosted");
  return (hosted && hosted.partition) || PARTITION;
}

/**
 * What the tenant workspace this desk sits in grants (tenant-apps.cjs), read with the owner's
 * signed-in partition so the answer is the one Veil's own page reads. Made on first use: the apex
 * and a customer's desk never pay for it.
 */
let tenantEntitlement = null;
function tenantEntitlementStore() {
  if (!tenantEntitlement) {
    tenantEntitlement = tenantApps.createEntitlementStore({
      fetchImpl: (url, init) => electron().session.fromPartition(onlinePartition()).fetch(url, init),
      log: (line) => console.warn(line),
    });
  }
  return tenantEntitlement;
}

/** Ask the owner's switched workspace what it grants as the browser opens, so the first rail click knows. */
function warmTenantEntitlement() {
  try {
    const tenant = deskTenant.currentTenant();
    if (tenant && tenant.ownerSwitch === true) void tenantEntitlementStore().refresh(tenant.host);
  } catch { /* an app still opens where it always did */ }
}

/**
 * Where Online app `id` opens in `mode` right now: the tenant host, or the platform for an app the
 * owner's workspace switch does not grant (tenant.aitherium.com/solo/?app=aeon, owner 2026-11-17).
 * Never waits: an answer not read yet means the tenant, as before.
 */
function placeOnlineApp(id, mode) {
  const tenant = deskTenant.currentTenant();
  return tenantApps.plan(id, mode, {
    tenant,
    entry: tenant && tenant.ownerSwitch === true ? tenantEntitlementStore().peek(tenant.host) : null,
    tenantBase: internal.onlineUrl(),
    platformBase: internal.platformOrigin(),
  });
}

/** A page the taskbar asked for: an aitherium.com page in the pinned Online tab, else a web tab. */
function openFromTaskbar(url) {
  const route = taskbar.routeFor(url);
  if (route === "web") return void openTab("you", url);
  if (route !== "online") return;
  // A window on a desktop already on screen, never a page load (browser-taskbar.cjs
  // inPlaceTargets): the overlay over the page, then the tab on screen when it is an
  // AitherOS page itself, then the pinned Online tab.
  const id = taskbar.spawnIdOf(url);
  const over = activeOverlayFrame();
  const active = activeView();
  const targets = taskbar.inPlaceTargets({
    spawnId: id, overlay: Boolean(over), activeUrl: alive(active) ? active.webContents.getURL() : "",
  });
  const tryAt = (i) => {
    const kind = targets[i];
    if (kind === "online" || !kind) return openFromOnlineTab(url);
    const runner = kind === "overlay" ? over : active.webContents;
    runner.executeJavaScript(taskbar.openAppScript(id), true)
      .then((answer) => { if (taskbar.nextAfterAnswer(kind, answer) === "next") tryAt(i + 1); })
      .catch(() => tryAt(i + 1));
  };
  tryAt(0);
}

function openFromOnlineTab(url) {
  openInternal("desktop", null);
  const tab = tabForPane("desktop");
  const view = tab ? viewOf(tab.id) : null;
  if (!view) return;
  const wc = view.webContents;
  const id = taskbar.spawnIdOf(url);
  let here = null;
  try { here = new URL(wc.getURL()); } catch { /* not loaded yet */ }
  // The desktop is already up: open the app in it, no reload (its windows stay open).
  // Any path: /workspace/* boots the same desktop, and it answers desk-open-app too.
  if (id && here && here.origin === new URL(url).origin && !wc.isLoading()) {
    // A refusal is final: a reload applies the same gates and loses the open windows.
    wc.executeJavaScript(taskbar.openAppScript(id), true)
      .then((answer) => {
        if (taskbar.nextAfterAnswer("online", answer) === "reload" && alive(view)) return loadHostedTab(view, url);
      })
      .catch(() => {});
    return;
  }
  if (wc.getURL() !== url) void loadHostedTab(view, url).catch(() => {});
}

/** Close the taskbar strip's page and hide the strip until the browser is opened again. */
function unloadTaskbar(why) {
  setImmediate(() => {
    const view = taskbarView;
    if (!alive(view)) return;
    console.warn(`[desk] taskbar strip unloaded: ${why}`);
    taskbarView = null;
    taskbarOpen = false;
    taskbarStatus = "unavailable";
    if (openSignal) openSignal.dispose();
    openSignal = null;
    try { if (win && !win.isDestroyed()) win.contentView.removeChildView(view); } catch { /* detached */ }
    try { view.webContents.close(); } catch { /* closing */ }
    layout();
    pushState();
  });
}

/** The living desktop's taskbar along the bottom (browser-taskbar.cjs), created once per window. */
function ensureTaskbar() {
  if (!win || win.isDestroyed() || alive(taskbarView) || !getPrefs().taskbar) return;
  const url = taskbar.taskbarUrl(internal.onlineUrl());
  if (!url) return;
  const { WebContentsView } = electron();
  taskbarView = new WebContentsView({
    webPreferences: { ...internal.tabPreferences("hosted", { webPartition: PARTITION, hostedPartition: onlinePartition() }),
      preload: path.join(__dirname, "browser-taskbar-preload.cjs") },
  });
  if (typeof taskbarView.setBackgroundColor === "function") taskbarView.setBackgroundColor("#00000000");
  // Its ONE bridge: the desk plane, for the terminal button (browser-taskbar-preload.cjs).
  // Re-told every few seconds: Veil mounts its listener after hydration, whenever that is.
  const stateTimer = setInterval(() => sendTaskbarState(), 5000);
  taskbarView.webContents.once("destroyed", () => clearInterval(stateTimer));
  taskbarView.webContents.on("did-finish-load", () => {
    for (const ms of [0, 1500, 4000]) setTimeout(() => sendTaskbarState({ force: true }), ms);
  });
  taskbarStatus = "loading";
  taskbarOpen = false;
  const wc = taskbarView.webContents;
  // Only a CLICK on a loaded taskbar opens a tab. A redirect, or a page script moving
  // itself while it loads (a route that is not deployed, a sign-in bounce), never
  // does: it would open AitherOS Online on its own and take the screen. Measured in
  // browser-tabs-smoke 2026-10-04 -- the pinned Online tab stole an agent's popup focus.
  let loadedAt = 0;
  const clicked = () => taskbarStatus === "ok" && loadedAt && Date.now() - loadedAt > taskbar.SETTLE_MS;
  wc.on("did-finish-load", () => { loadedAt = Date.now(); });
  wc.setWindowOpenHandler(({ url: target }) => {
    if (clicked()) openFromTaskbar(target);
    return { action: "deny" };
  });
  wc.on("will-navigate", (event, target) => {
    if (taskbar.routeFor(target) === "stay") return;
    event.preventDefault();
    if (clicked()) openFromTaskbar(target);
  });
  wc.on("will-redirect", (event, target) => {
    if (taskbar.routeFor(target) === "stay") return;
    // Bounced elsewhere (not deployed, signed out): there is no taskbar to show.
    event.preventDefault();
    taskbarStatus = "unavailable";
    layout();
    pushState();
  });
  wc.on("did-navigate", (_event, _url, httpResponseCode) => {
    taskbarStatus = taskbar.isUnavailable(httpResponseCode) ? "unavailable" : "ok";
    layout();
    pushState();
  });
  wc.on("did-fail-load", (_event, code, _desc, _url, isMainFrame) => {
    if (!isMainFrame || code === -3) return;
    taskbarStatus = "unavailable";
    layout();
    pushState();
  });
  // The title is the page's open/closed signal (Start, the tray). Rate-limited and
  // flap-proof (browser-taskbar.cjs createOpenSignal): a title fight on the page must
  // never become a layout storm here.
  if (openSignal) openSignal.dispose();
  openSignal = taskbar.createOpenSignal({
    apply: (open) => {
      if (open === taskbarOpen) return;
      taskbarOpen = open;
      layout();
    },
    // A page whose title fights itself burns its own renderer whatever Desk does with the
    // signal: unload the strip (the browser works without it; the next open retries).
    onFlap: () => unloadTaskbar("its title is fighting itself"),
  });
  wc.on("page-title-updated", (_event, title) => {
    if (openSignal) openSignal.title(title);
  });
  win.contentView.addChildView(taskbarView);
  layout();
  void loadHostedTab(taskbarView, url).catch(() => {
    taskbarStatus = "unavailable";
    layout();
    pushState();
  });
}

/**
 * Open a tab owned by `by` ("you" | "agent") and load `url` in it.
 * @returns {{ok: true, id: number, view: object} | {ok: false, error: string}}
 */
function openTab(by, url, { activate = true, after = null, pinned = false, key = null, label = "",
  hostedPartition = null, kind: wantKind = null, private: inPrivate = false, stage: arrangementId = null } = {}) {
  if (!win || win.isDestroyed()) return { ok: false, error: "The Aither Browser is not open." };
  // InPrivate: the owner's, web pages only, on the in-memory partition (nothing on disk,
  // no history, no passwords, no session restore). An agent never opens one.
  if (inPrivate) {
    if (by !== "you") return { ok: false, error: "only you open InPrivate tabs" };
    const privTarget = classify(url);
    if (privTarget.kind !== "web" && privTarget.kind !== "hosted") return { ok: false, error: "InPrivate opens web pages only" };
    return openPrivateTab(privTarget.url, { activate, after, stage: arrangementId });
  }
  // Aitherium's own apps open natively (owner 2026-11-08): an aitherium.com URL a pane
  // declares in `web` becomes its aither:// page. Owner tabs only -- an agent never gets
  // an internal pane (browser-internal.upgradeToInternal; null = load the web page).
  if (by === "you" && !wantKind) url = internal.upgradeToInternal(url) || url;
  // Main wires the pane's handlers (and where the bundle and AitherOS Online are)
  // BEFORE the page is classified or loads: a pane talks to main the moment it loads.
  if (by === "you" && internal.isInternalUrl(url) && typeof internalConfig.beforeInternal === "function") {
    try { internalConfig.beforeInternal(); } catch { /* the page shows its own error */ }
  }
  // awconnect's own pages: only the owner, only the loaded extension's id.
  const extensionTab = wantKind === "extension";
  if (extensionTab && (by !== "you" || !isLoadedExtensionPage(url))) {
    return { ok: false, error: "not a page of a loaded extension" };
  }
  // (a chrome-extension: URL classifies as "web"; extensionTab below makes it its own kind)
  const target = classify(url);
  if (target.kind === "refused") return { ok: false, error: target.error };
  // An aitherium.com page the OWNER opens (Family, a pinned Workspace, a link) is hosted:
  // the same signed-in partition as Online, signed in before it loads. An agent's tab
  // never rides the owner's session (browser-internal.ownerHostedPartition).
  const signedInPartition = target.kind === "web" && !extensionTab
    ? internal.ownerHostedPartition(by, url, { explicit: hostedPartition, online: onlinePartition() })
    : null;
  if (signedInPartition) hostedPartition = signedInPartition;
  const kind = extensionTab ? "extension" : signedInPartition ? "hosted" : target.kind;
  // WHICH session the tab rides (BROWSER-M3): the owner's PARTITION for every owner
  // tab; an agent tab gets its OWN session unless the owner allowed this site ("Let
  // the agent use my sign-in"). One picker, so no view is ever built without it.
  // A workspace app (browser-workspace.cjs): the owner's tab rides the tenant's work
  // partition; an agent asking for a private app is refused before a tab exists.
  const work = kind === "web" ? getWorkspace().gateOpen({ by, url: target.url }) : {};
  if (work.error) return { ok: false, error: work.error };
  // The ACTIVE STAGE's workspace binding decides the session an owner web tab rides
  // (stages): a stage bound to the workspace this desk is signed into, with a policy in
  // force, loads its tabs in that workspace's partition -- separate cookies, separate
  // history -- and `stageScope().live` says whether that is really what happened. An
  // unbound stage, another workspace, or no policy all land on the owner's own session.
  const scope = by === "you" && kind === "web" ? stageScope() : null;
  const webPartition = work.partition || (kind === "extension" ? PARTITION : scope && scope.live && scope.workspace
    ? scope.partition
    : agentSessions.partitionFor({
      by, url: target.url, sites: getPrefs().agentCookieSites, ownerPartition: PARTITION, agentPartition: AGENT_PARTITION,
    }));
  // The tab's stage decides whether it may become the one on screen: a tab opened into
  // a suspended stage (a popup from a hidden page) must never steal the page area.
  const stageId = arrangementId || activeStageId();
  const added = tabs.add(by, { activate: activate && stageId === activeStageId(), after, kind, pinned, key });
  if (!added.ok) return added;
  const tab = tabs.get(added.id);
  tab.stage = stageId;
  tab.paneId = target.paneId;
  tab.label = label;
  if (kind === "internal") ensureInternalSession();
  // The view comes from the ONE page-view builder (createPageView: no preload for web
  // content). viewSpec lets a discarded tab be rebuilt the same way (tab-discard.cjs),
  // and carries the session so a restored tab rides the one it was opened in.
  tab.viewSpec = { kind, paneId: target.paneId, partition: target.partition || hostedPartition, webPartition, url: target.url };
  const view = createPageView(kind, target, hostedPartition, webPartition);
  views.set(added.id, view);
  wirePage(view.webContents, added.id);
  win.contentView.addChildView(view);
  // The panel and the taskbar stay on top of every page view (an open Start menu
  // grows over the page).
  if (alive(panelView)) win.contentView.addChildView(panelView);
  if (alive(taskbarView)) win.contentView.addChildView(taskbarView);
  layout();
  pushState();
  if (kind === "hosted") void loadHostedTab(view, target.url).catch(() => {});
  else void loadInView(view, target.url).catch(() => {});
  return { ok: true, id: added.id, view };
}

/** aither://search/?q=<text> in the owner's search tab (reused), which runs the query. */
function openSearch(text) {
  if (!openInternal("search", null)) return false;
  const tab = tabForPane("search");
  const view = tab ? viewOf(tab.id) : null;
  if (!view) return false;
  void loadInView(view, `aither://search/?q=${encodeURIComponent(String(text).slice(0, 500))}`).catch(() => {});
  return true;
}

/**
 * A rail Online app (browser-rail AGENT_APPS, SPACE_APPS, ...). The platform's own gate
 * (ACTA / sign-in / owner) decides what opens; the desk refuses only an id that is not
 * on its list. WHERE it opens is the owner's per-app launch mode (launch-modes.cjs).
 */
function openAgentApp(id) {
  if (!rail.isAgentApp(id)) return { ok: false, error: "not an agent app" };
  return openOnlineApp(id);
}

/**
 * Open AitherOS Online app `id` in its launch mode (owner, 2026-10-13: Sprite, Academy
 * and Spaces all booted the FULL Living Desktop; "we need to be able to configure this"):
 *   tab      <online>/solo?app=<id> in its own signed-in tab, reused when already open
 *   window   that tab popped out into its own window
 *   desktop  <online>/?spawn=<id> on the pinned Online desktop (the old behaviour)
 * Callers vet `id` (the rail's list, main's command registry); this checks only its shape.
 */
function openOnlineApp(id) {
  if (!launchModes.isAppId(id)) return { ok: false, error: "not an app id" };
  if (!win || win.isDestroyed()) createBrowserWindow({ url: null, home: false });
  const placed = placeOnlineApp(id, launchModes.launchModeFor(getPrefs().launchModes, id));
  const mode = placed.mode;
  const url = launchModes.appUrl(placed.base, id, placed.mode);
  if (!url) return { ok: false, error: "no AitherOS Online address" };
  if (mode === "desktop") {
    openFromTaskbar(url);
    return { ok: true, mode };
  }
  const key = placed.key;
  let tab = tabs.byKey(key);
  if (!tab || !viewOf(tab.id)) {
    const opened = openTab("you", url, { key, hostedPartition: onlinePartition() });
    if (!opened.ok) return { ok: false, error: opened.error };
    tab = tabs.get(opened.id);
  } else if (!popped.has(tab.id)) {
    showTab(tab.id);
  }
  if (mode === "window") return { ...popOutTab(tab.id), mode };
  // Asked for a tab and it is popped out: bring that window forward rather than steal the view.
  if (popped.has(tab.id)) return { ...popOutTab(tab.id), mode };
  return { ok: true, mode };
}

/** A workspace page (browser-rail WORKSPACE_PAGES) in the pinned, signed-in Workspace tab. */
function openWorkspacePage(pagePath) {
  // Command & control pages open only for the owner (the site's RBAC still decides).
  const admin = rail.isAdminPage(pagePath);
  if (admin && !hostOwner()) return { ok: false, error: "owner only" };
  if (!admin && !rail.isWorkspacePage(pagePath)) return { ok: false, error: "not a workspace page" };
  const url = new URL(pagePath, internal.onlineUrl()).href;
  createBrowserWindow({ url: null, home: false });
  ensurePinned();
  const tab = tabs.byKey("workspace");
  const view = tab ? viewOf(tab.id) : null;
  if (!view) return { ok: false, error: "the Workspace tab is not open" };
  showTab(tab.id);
  void loadHostedTab(view, url).catch(() => {});
  return { ok: true };
}

// ── Rooms: the company room docked LEFT of the page (one-app plan slice 3) ──────────
// Owner 2026-11-24: "make slack + notion". The pane is AitherOS Online's own
// /companyroom SPA (channels, DMs, the Aither DM, the composer) on the Online tab's
// signed-in partition -- the same session the pinned Online tab rides, never a second
// sign-in and never a second store. Open/closed and its width live in browser-layout.json
// (rail.normalizeLayout roomsOpen / roomsWidth) and survive a restart.

let roomsView = null;

/** /companyroom on the Online host (DESK_ONLINE_URL / the tenant's host / the apex). */
function roomsUrl() {
  return new URL("/companyroom", internal.onlineUrl()).href;
}

/**
 * The World room: AitherNet's own OSINT board (formerly ShadowBroker), in the SAME pane.
 * One sidebar, two rooms, not two windows. The desk frames it (its frame-ancestors
 * allowlist is what makes that work) and reads its public map through world-client.cjs.
 */
const WORLD_URL = "https://aithernet.aitherium.com/";
// The AitherNet universe: every mesh, live (Veil /aithernet behind arc.aitherium.com).
// Public and anonymous by design -- the owner's view is decided by the API on his session.
const NET_URL = "https://arc.aitherium.com/";

/** Where the Rooms pane is pointed: the owner's `roomsSource` preference. */
function roomsTarget() {
  const source = getPrefs().roomsSource;
  if (source === "world") return WORLD_URL;
  if (source === "net") return NET_URL;
  return roomsUrl();
}

function ensureRoomsView() {
  if (alive(roomsView) || !win || win.isDestroyed()) return roomsView;
  const partition = onlinePartition();
  const view = createPageView("hosted", { paneId: null, partition }, partition);
  roomsView = view;
  const wc = view.webContents;
  // Read per navigation, never captured: switching rooms changes the pane's own origin
  // and a captured one would treat the new room as a foreign link and tab it away.
  const homeOrigin = () => { try { return new URL(roomsTarget()).origin; } catch { return ""; } };
  // The pane stays on the room: a link in a message opens as a tab of yours.
  wc.setWindowOpenHandler(({ url: next }) => {
    if (/^https?:/i.test(String(next))) openTab("you", next, { activate: true });
    return { action: "deny" };
  });
  wc.on("will-navigate", (event, next) => {
    let origin = "";
    try { origin = new URL(String(next)).origin; } catch { /* not a URL */ }
    if (origin === homeOrigin()) return;
    event.preventDefault();
    if (/^https?:/i.test(String(next))) openTab("you", String(next), { activate: true });
  });
  wc.on("render-process-gone", () => {
    if (roomsView !== view) return;
    roomsView = null;
    layout();
  });
  win.contentView.addChildView(view);
  // The panel and the taskbar stay above it (their popovers open over the page area).
  if (alive(panelView)) win.contentView.addChildView(panelView);
  if (alive(taskbarView)) win.contentView.addChildView(taskbarView);
  void loadHostedTab(view, roomsTarget()).catch(() => {});
  return view;
}

function closeRoomsView() {
  const view = roomsView;
  roomsView = null;
  if (!view) return;
  try { if (win && !win.isDestroyed()) win.contentView.removeChildView(view); } catch { /* detached */ }
  try { view.webContents.close(); } catch { /* gone */ }
}

/**
 * Show or hide the Rooms pane (`want` undefined toggles). Raises the browser when it
 * is closed. Remembered in the layout document.
 */
function setRoomsOpen(want) {
  const open = want === undefined ? !getPrefs().roomsOpen : Boolean(want);
  setPrefs({ roomsOpen: open });
  if (!win || win.isDestroyed()) createBrowserWindow({ url: null, home: false });
  if (open) ensureRoomsView();
  else closeRoomsView();
  layout();
  pushState();
  return { ok: true, open };
}

/**
 * Switch what the Rooms pane is pointed at: "relay" (the company room) or "world"
 * (ShadowBroker). Opening the Rooms pane if it is closed -- asking for the World and
 * getting nothing is what an unopened pane looks like.
 */
function setRoomsSource(source) {
  const want = source === "world" || source === "net" ? source : "relay";
  setPrefs({ roomsSource: want });
  if (!getPrefs().roomsOpen) return setRoomsOpen(true);
  const view = ensureRoomsView();
  if (alive(view)) void loadHostedTab(view, roomsTarget()).catch(() => {});
  pushState();
  return { ok: true, source: want, url: roomsTarget() };
}

/** AitherOne (/workspace/one) in the pinned Workspace tab: the rail's Pages row. */
function openPages() {
  return openWorkspacePage("/workspace/one");
}

/** Media Forge's own UI in a web tab of yours (search-client forgeUrl finds where it runs). */
async function openForge() {
  const where = await require("./search-window.cjs").client().forgeUrl();
  if (!where.ok) return where;
  const opened = openTab("you", where.url);
  return opened.ok ? { ok: true } : { ok: false, error: opened.error };
}

/** The pinned front of the strip: Inbox, AitherOS Online, Workspace -- opened once each. */
function ensurePinned() {
  for (const pin of internal.pinnedTabs({ workspaceUrl: internalConfig.workspaceUrl })) {
    if (tabs.byKey(pin.key)) continue;
    openTab("you", pin.url, { activate: false, pinned: true, key: pin.key, label: pin.label,
      hostedPartition: pin.hostedPartition || null });
  }
}

/** The owner's tab already showing a pane (aither://<pane>), or null. */
function tabForPane(paneId) {
  return tabs.tabs.find((t) => t.paneId === paneId && t.by === "you") || null;
}

/**
 * THE console door (plan slice 9): raise the browser on aither://<pane>, with the
 * pinned tabs in place. Reuses the pane's tab; `param` (a card id) reloads it on
 * that card. Returns false for a pane that does not exist.
 */
function openInternal(paneId, param = null, opts = {}) {
  if (process.env.AITHER_DISABLE_ELECTRON_BROWSER === "1") {
    return false;
  }
  const pane = internal.paneById(paneId);
  if (!pane) return false;
  return showInternal(pane, internal.internalUrl(pane, param), param != null, opts);
}

/**
 * Open a full aither:// address (a BeadSpace deep link: aither://space/?focus=next).
 * Reuses the pane's tab and loads the address into it when it differs. Callers hand
 * a URL they built or re-built themselves (space-home.cjs), never a page's raw string.
 */
function openInternalUrl(url, opts = {}) {
  const parsed = internal.parseInternalUrl(url);
  if (process.env.AITHER_DISABLE_ELECTRON_BROWSER === "1") {
    return false;
  }
  const pane = parsed && internal.paneById(parsed.paneId);
  if (!pane) return false;
  // "always": a deep link is read once when the page mounts, so the same link clicked
  // again (after the owner wandered off inside the pane) must reload to refocus.
  return showInternal(pane, String(url), "always", opts);
}

function showInternal(pane, url, reload, opts) {
  createBrowserWindow({ ...opts, url: null, home: false });
  ensurePinned();
  const existing = tabForPane(pane.id);
  if (existing) {
    showTab(existing.id);
    const view = viewOf(existing.id);
    if (reload && view && existing.kind === "internal"
        && (reload === "always" || view.webContents.getURL() !== url)) {
      void loadInView(view, url).catch(() => {});
    }
  } else {
    const opened = openTab("you", url, { activate: true });
    if (!opened.ok) return false;
  }
  return true;
}

/** Main's hooks for aither:// pages: where the renderer bundle and hosted panes are. */
function configureInternal(config = {}) {
  internalConfig = { ...internalConfig, ...config };
}

/** Every internal tab hears a broadcast (the theme changing, say). */
function sendToInternalTabs(channel, payload) {
  for (const t of tabs.tabs) {
    if (t.kind !== "internal") continue;
    const view = viewOf(t.id);
    if (view) {
      try { view.webContents.send(channel, payload); } catch { /* a page mid-navigation */ }
    }
  }
}

/**
 * A pane's own "close" (Esc, its close button) from an aither:// tab closes THAT tab,
 * never the browser. True when the sender was an internal tab.
 */
function closeInternalTabOf(sender) {
  for (const t of tabs.tabs) {
    const view = viewOf(t.id);
    if (view && view.webContents === sender && t.kind === "internal") {
      if (!t.pinned) closeTab(t.id, "you");
      return true;
    }
  }
  return false;
}

/** The inbox count on the pinned Inbox tab and the browser's taskbar button. */
function setInboxBadge({ count = 0, image = null, tooltip = "" } = {}) {
  inbox = { count: Number(count) || 0, image, tooltip };
  if (win && !win.isDestroyed()) {
    try {
      win.setOverlayIcon(inbox.count > 0 ? inbox.image : null, inbox.count > 0 ? inbox.tooltip : "");
    } catch { /* not every platform draws overlays; the tab still carries the number */ }
  }
  pushState();
}

/** Close a tab (the owner, or the agent for its own). The last tab closing opens a fresh home tab. */
function closeTab(id, by = "you") {
  const before = tabs.get(id);
  const beforeView = views.get(id);
  const beforeUrl = alive(beforeView) ? beforeView.webContents.getURL() : (discarded.get(id) || {}).url || "";
  const closed = tabs.close(id, by);
  if (!closed.ok) return closed;
  if (before) {
    closedTabs.push({ by: before.by, private: before.private, url: beforeUrl,
      title: alive(beforeView) ? beforeView.webContents.getTitle() : "" });
  }
  forgetTabExtras(id);
  // A closed tab's pane goes with it (a split settles to one pane if that was its last).
  stageRemoveTab(id);
  cleanupPopped(id, { destroyWindow: true });
  const view = views.get(id);
  views.delete(id);
  discarded.delete(id);
  shownAt.delete(id);
  if (alive(view)) {
    if (win && !win.isDestroyed()) {
      try { win.contentView.removeChildView(view); } catch { /* not attached */ }
    }
    view.webContents.close();
  }
  if (before && before.private) clearPrivateIfLast();
  // The strip is the ACTIVE stage's: closing the last tab of one stage must not hand the
  // window to a tab in another (TabSet picks the next tab in the whole list).
  if (!inActiveStage(tabs.active)) {
    const next = tabs.tabs.find((t) => tabStage(t.id) === activeStageId() && !popped.has(t.id));
    if (next) tabs.activate(next.id);
  }
  const hasActiveStageTab = tabs.tabs.some((t) => tabStage(t.id) === activeStageId());
  if ((tabs.tabs.length === 0 || !hasActiveStageTab) && win && !win.isDestroyed()) {
    openTab("you", homeUrl(), { activate: true, stage: activeStageId() });
  }
  // The document follows the strip: a closed tab is not brought back by a later switch.
  captureStage(before && before.stage ? before.stage : activeStageId());
  layout();
  pushState();
  if (before && before.by === "you" && !before.private) touchSync();
  return { ok: true, closed: id, active: tabs.active };
}

/** Reorder a tab in the strip relative to `targetId` ("before" | "after"), respecting pinned tabs. */
function reorderTab(id, targetId, position = "before") {
  const res = tabs.moveRelative(Number(id), Number(targetId), position === "after" ? "after" : "before");
  if (!res.ok) return res;
  captureStage();
  pushState();
  return res;
}

/** Pin or unpin an owner tab (built-in console tabs with `key` remain pinned). */
function pinTab(id, pinned = true) {
  const tab = tabs.get(Number(id));
  if (!tab) return { ok: false, error: `no tab ${id}` };
  if (!pinned && tab.key) return { ok: false, error: "built-in console tabs stay pinned" };
  const res = tabs.pin(Number(id), Boolean(pinned));
  if (!res.ok) return res;
  captureStage();
  layout();
  pushState();
  return res;
}

/** Duplicate a tab right beside itself in the active stage. */
function duplicateTab(id) {
  const tab = tabs.get(Number(id));
  if (!tab) return { ok: false, error: `no tab ${id}` };
  const view = viewOf(tab.id);
  const url = (view ? view.webContents.getURL() : (discarded.get(tab.id) || {}).url) || homeUrl();
  const opened = openTab("you", url, { activate: true, after: tab.id, private: Boolean(tab.private) });
  return opened.ok ? { ok: true, id: opened.id } : opened;
}

/** Bulk close ("left" | "right" | "others" | "all") unpinned tabs in the active stage.
 *  If zero tabs remain in the active stage, spawns 1 fresh home tab rather than killing the window. */
function closeTabsBulk(kind, anchorId = null) {
  const stageId = activeStageId();
  const ids = tabs.closeIdsFor(String(kind || ""), anchorId == null ? null : Number(anchorId), {
    filter: (t) => tabStage(t.id) === stageId,
    by: "you",
  });
  const closed = [];
  for (const tid of ids) {
    const r = closeTab(tid, "you");
    if (r && r.ok) closed.push(tid);
  }
  const remaining = tabs.tabs.some((t) => tabStage(t.id) === stageId);
  if (!remaining && win && !win.isDestroyed()) {
    openTab("you", homeUrl(), { activate: true, stage: stageId });
  }
  return { ok: true, closed, active: tabs.active };
}

/** Reopen a recently closed tab by index (0 = most recent, Ctrl+Shift+T). */
function reopenClosedTab(index = 0) {
  const idx = Math.max(0, Math.floor(Number(index) || 0));
  const entry = idx === 0 ? closedTabs.pop() : closedTabs.popAt(idx);
  if (!entry) return { ok: false, error: "no recently closed tab" };
  const opened = openTab("you", entry.url, { activate: true });
  pushState();
  return opened.ok ? { ok: true, id: opened.id, url: entry.url } : opened;
}

/** Find the popped-out tab id owned by a popout header bar's WebContents sender. */
function poppedTabIdForSender(sender) {
  if (!sender) return null;
  for (const [id, pop] of popped.entries()) {
    if (pop && !pop.isDestroyed() && pop.webContents === sender) return id;
  }
  return null;
}

/** Disarm listeners, detach the tab view, and optionally destroy a popped-out window. */
function cleanupPopped(id, { destroyWindow = false } = {}) {
  const pop = popped.get(id);
  const meta = poppedMeta.get(id);
  popped.delete(id);
  poppedMeta.delete(id);
  const view = views.get(id);
  if (meta) {
    try { if (meta.resizer && typeof meta.resizer.dispose === "function") meta.resizer.dispose(); } catch { /* ignore */ }
    if (alive(view) && meta.retitle && typeof view.webContents.removeListener === "function") {
      try { view.webContents.removeListener("page-title-updated", meta.retitle); } catch { /* ignore */ }
    }
    if (pop && typeof pop.removeListener === "function") {
      try {
        if (meta.onClose) pop.removeListener("close", meta.onClose);
        if (meta.onClosed) pop.removeListener("closed", meta.onClosed);
      } catch { /* ignore */ }
    }
    if (pop && pop.webContents && typeof pop.webContents.removeListener === "function" && meta.retitle) {
      try { pop.webContents.removeListener("did-finish-load", meta.retitle); } catch { /* ignore */ }
    }
  }
  try {
    if (pop && !pop.isDestroyed() && alive(view)) pop.contentView.removeChildView(view);
  } catch { /* already detached or tearing down */ }
  if (destroyWindow && pop && !pop.isDestroyed()) {
    try { pop.destroy(); } catch { /* already gone */ }
  }
  return pop;
}

/** Move a tab's view into its own window (a floating pane you can put on any monitor). */
function popOutTab(id) {
  const view = viewOf(id);
  const tab = tabs.get(id);
  if (!view || !tab || !win || win.isDestroyed()) return { ok: false, error: "no such tab" };
  // A workspace app stays under the browser window's watermark and capture guard.
  if (getWorkspace().policy.governs(view.webContents.getURL())) return { ok: false, error: "a workspace app stays in the browser window" };
  const existing = popped.get(id);
  if (existing && !existing.isDestroyed()) { existing.show(); existing.focus(); return { ok: true }; }
  // A pane that leaves the window leaves the split; the rest re-flow.
  stageRemoveTab(id);
  const { BrowserWindow } = electron();
  const main = win.getBounds();
  const initialTitle = view.webContents.getTitle() || "Aither";
  const pop = new BrowserWindow({
    width: 1200, height: 820, x: main.x + 60, y: main.y + 60, minWidth: 640, minHeight: 420,
    title: `${initialTitle} \u2014 popped out`, autoHideMenuBar: true, backgroundColor: "#0f1218",
    webPreferences: {
      preload: path.join(__dirname, "browser-popout-preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  pop.loadFile(path.join(__dirname, "browser-popout-bar.html")).catch(() => {});
  win.contentView.removeChildView(view);
  pop.contentView.addChildView(view);
  const resizer = attachChildWindowResizer(pop, view, { topInset: POPOUT_BAR_HEIGHT });
  const retitle = () => {
    if (pop.isDestroyed()) return;
    const title = (alive(view) ? view.webContents.getTitle() : "") || "Aither";
    pop.setTitle(`${title} \u2014 popped out`);
    if (pop.webContents && !pop.webContents.isDestroyed()) {
      try { pop.webContents.send("desk:browser-popout-title", title); } catch { /* ignore */ }
    }
  };
  view.webContents.on("page-title-updated", retitle);
  pop.webContents.once("did-finish-load", retitle);
  retitle();
  let docking = false;
  const finishPop = () => {
    if (docking) return;
    docking = true;
    dockTab(id, { closing: true });
  };
  const onClose = () => finishPop();
  const onClosed = () => finishPop();
  pop.on("close", onClose);
  pop.on("closed", onClosed);
  popped.set(id, pop);
  poppedMeta.set(id, { pop, retitle, resizer, onClose, onClosed });
  thawTab(id); // a popped-out tab is on screen: never frozen
  // The strip moves on to another tab OF THIS STAGE; the popped one keeps its place in
  // the list (a suspended stage's tab must not come on screen under this strip).
  const next = tabs.tabs.find((t) => t.id !== id && !popped.has(t.id) && tabStage(t.id) === activeStageId());
  if (next && tabs.active === id) tabs.activate(next.id);
  layout();
  pushState();
  return { ok: true };
}

/** Bring a popped-out tab's view back into the browser and close its window. */
function dockTab(id, { closing = false, quiet = false } = {}) {
  if (!popped.has(id) && !poppedMeta.has(id)) return { ok: true };
  cleanupPopped(id, { destroyWindow: !closing });
  const view = views.get(id);
  if (alive(view) && win && !win.isDestroyed()) {
    forgetPlacement(view);
    try { win.contentView.addChildView(view); } catch { /* already attached or closing */ }
    if (alive(panelView)) try { win.contentView.addChildView(panelView); } catch { /* ignore */ }
    if (alive(taskbarView)) try { win.contentView.addChildView(taskbarView); } catch { /* ignore */ }
    // `quiet` is the stage switch bringing another stage's popped tab home: it must not
    // become the tab on screen (layout() keeps a suspended stage's views hidden).
    if (!quiet) tabs.activate(id);
  }
  layout();
  pushState();
  return { ok: true };
}

function showTab(id) {
  // A popped-out tab lives in its own window: clicking it on the strip summons that window.
  const pop = popped.get(id);
  if (pop && !pop.isDestroyed()) {
    pop.show();
    pop.focus();
    return { ok: true };
  }
  // A tab of a suspended arrangement (the pinned front, an Aither pane, an extension
  // page) is not on the strip you are looking at: showing it means switching to its
  // arrangement first, or the click silently does nothing (layout() keeps a suspended
  // arrangement's view hidden). The switch brings that arrangement's split back with it.
  const home = tabStage(id);
  if (tabs.get(id) && home !== activeStageId() && browserStages.find(getStages(), home)) {
    const switched = switchStage(home);
    if (!switched.ok) return switched;
  }
  // A tab that IS a pane: showing it focuses that pane (the split itself does not change).
  if (stageHas(id)) {
    stage.focus = stage.tabs.indexOf(id);
    const shown = tabs.activate(id);
    layout();
    pushState();
    if (shown.ok) scheduleContextPush(id);
    return shown;
  }
  const shown = tabs.activate(id);
  if (shown.ok) {
    layout();
    if (getPrefs().shellMode === "agy" && !currentSmartPosture().rightCollapsed && alive(panelView) && panelSurfaceMode === "connect" && awconnect.ok) {
      void dockAwcopilotInRightPane(panelView).catch(() => {});
    }
    pushState();
    const v = viewOf(id);
    if (win && !win.isDestroyed() && win.isFocused() && v && !viewsAside() && !popped.has(id)) {
      try { v.webContents.focus(); } catch { /* closing */ }
    }
    scheduleContextPush(id);
  }
  return shown;
}

function wirePage(wc, id) {
  const kindOf = () => (tabs.get(id) || {}).kind || "web";
  // Split panes: clicking into a pane focuses it, so the address bar, the strip and
  // the agent's page all follow the pane the owner is actually looking at.
  wc.on("focus", () => { if (stageHas(id)) stageFocusTab(id); });
  // A popup becomes a TAB beside its opener, owned by the opener's owner (an agent
  // page's popup is still the agent's), never a second window. A web page may only
  // open web pages; an aither:// page may open another Aither page or a web tab.
  // A WEB tab's popup keeps its opener (sign-in and payment popups): openFromPage.
  wc.setWindowOpenHandler((details) => openFromPage(id, details));
  wirePageGaps(wc, id);
  getWorkspace().wire(wc, id);
  // Navigation is judged per tab KIND (browser-internal navigationVerdict): a web
  // tab never reaches aither://; an internal tab sends a web link to a web tab.
  // An extension tab stays on ITS extension's pages (never hops to another extension's).
  const sameExtension = (url) => {
    try {
      return new URL(url).protocol === "chrome-extension:" && new URL(url).hostname === new URL(wc.getURL()).hostname
        && isLoadedExtensionPage(url);
    } catch {
      return false;
    }
  };
  const verdictFor = (url, opts) => (kindOf() === "extension"
    // awconnect's pages stay on awconnect; a web link from it opens a web tab.
    ? (sameExtension(url) ? "allow" : (opts && opts.frame) ? "deny"
      : internal.navigationVerdict("web", url) === "allow" ? "web-tab" : "deny")
    : internal.navigationVerdict(kindOf(), url, opts));
  const guard = (event, url) => {
    if (getWorkspace().onNavigate(id, url, event)) return;
    const verdict = verdictFor(url);
    if (verdict === "allow") return;
    event.preventDefault();
    const opener = tabs.get(id);
    if (verdict === "web-tab" && opener) openTab(opener.by, url, { activate: true, after: id });
    // mailto:, tel:, Zoom...: the owner is asked "Open <App>?" (never an agent's tab).
    else void offerExternalApp(id, url, { via: "navigate", initiatorOrigin: initiatorOriginOf(event) });
  };
  wc.on("will-navigate", guard);
  // A redirect cannot be split into another tab: anything but "allow" stops it.
  wc.on("will-redirect", (event, url) => {
    if (event.isMainFrame !== false && getWorkspace().onNavigate(id, url, event)) return;
    if (verdictFor(url) === "allow") {
      if (event.isMainFrame !== false) navFrom.set(wc, String(url || ""));
      return;
    }
    event.preventDefault();
    // A web address that redirected to an app link: always asked, and the redirecting site is named.
    if (event.isMainFrame !== false) void offerExternalApp(id, url, { via: "redirect", redirectFrom: navFrom.get(wc) || null });
  });
  // Frames: a web page cannot frame aither:// (its session has no handler either).
  wc.on("will-frame-navigate", (details) => {
    if (!details || details.isMainFrame) return;
    if (getWorkspace().onNavigate(id, details.url, details, { frame: true })) return;
    const verdict = kindOf() === "extension" ? verdictFor(details.url, { frame: true })
      : internal.navigationVerdict(kindOf(), details.url, { frame: true });
    if (verdict !== "allow") details.preventDefault();
  });
  wc.on("will-attach-webview", (event) => event.preventDefault());
  for (const name of ["did-navigate", "did-navigate-in-page", "page-title-updated", "did-start-loading", "did-stop-loading"]) {
    wc.on(name, () => {
      if ((name === "did-navigate" || name === "did-navigate-in-page") && id === tabs.active && getPrefs().shellMode === "agy") {
        layout();
        if (!currentSmartPosture().rightCollapsed && alive(panelView) && panelSurfaceMode === "connect" && awconnect.ok) {
          void dockAwcopilotInRightPane(panelView).catch(() => {});
        }
      }
      pushState();
    });
  }
  // Onto an AitherOS Online page: mark it data-host="desk" so ITS taskbar drops, the strip stays (one taskbar).
  wc.on("did-navigate", () => { pageTaskbarCss.delete(wc); if (overlay) overlay.forget(wc); }); // a new document drops both
  wc.on("dom-ready", () => { if (overlayWanted(id)) syncOverlay(id); });
  // The in-tab overlay's own taskbar drops while the strip is enabled (one taskbar, over
  // pages too): the OS frame is marked data-host="desk", the same flag as the Online tab.
  wc.on("did-frame-finish-load", (_e, isMain, processId, routingId) => {
    if (isMain || !overlayWanted(id) || !stripEnabled()) return;
    let frame = null;
    try { frame = electron().webFrameMain.fromId(processId, routingId); } catch { /* gone */ }
    if (!frame || frame.origin !== overlayMod.OS_ORIGIN) return;
    const css = JSON.stringify(taskbar.HOST_DOCK_CSS);
    void frame.executeJavaScript(`(() => { ${taskbar.hostFlagScript(true)}; const s = document.createElement("style"); s.textContent = ${css}; document.head.append(s); })()`).catch(() => {});
  });
  wireEveryday(wc, id);
  // Alt+O, awconnect's own key for the overlay.
  wc.on("before-input-event", (event, input) => {
    const act = everyday.keyAction(input);
    if (act && runBrowserAction(act.action, act.arg, id)) {
      event.preventDefault();
      return;
    }
    if (input.type === "keyDown" && input.alt && !input.control && !input.meta && String(input.key).toLowerCase() === "o") {
      event.preventDefault();
      setOverlay(!getPrefs().overlay);
      return;
    }
    // Ctrl+`: the terminal dock, from any tab.
    if (isDockKey(input)) {
      event.preventDefault();
      setDockOpen(undefined);
      return;
    }
    // Ctrl+Shift+`: bring a terminal INTO the container (the "+" picker).
    if (isBringInKey(input)) {
      event.preventDefault();
      void bringInMenu();
      return;
    }
    // Ctrl+K: awsh from any tab (os-command). Console pages keep their own palette key.
    if (isAwshKey(input) && kindOf() !== "internal") {
      event.preventDefault();
      openAwsh();
    }
  });
  for (const name of ["dom-ready", "did-navigate-in-page"]) wc.on(name, () => syncPageTaskbar(wc));
  wc.on("page-favicon-updated", (_e, favicons) => {
    const safe = (Array.isArray(favicons) ? favicons : [])
      .find((u) => typeof u === "string" && /^data:image\/(?:png|jpeg|jpg|webp|svg\+xml|x-icon|gif);base64,/i.test(u) && u.length <= 16_384);
    if (safe && tabFavicons.get(id) !== safe) {
      tabFavicons.set(id, safe);
      pushState();
    }
  });
  wc.on("did-stop-loading", () => scheduleContextPush(id));
  // History: the finished page, remembered with WHO opened its tab.
  wc.on("did-stop-loading", () => {
    const tab = tabs.get(id);
    // Console pages are not "history": the address bar suggests them by name instead.
    if (tab && tab.kind === "web" && !tab.private && getLibrary().visit(wc.getURL(), wc.getTitle(), tab.by)) libraryChanged();
    if (tab && tab.kind === "web" && !tab.private && tab.by === "you") touchSync();
  });
}

/** May an agent see tab `id` as it is now: its own, or an owner tab shared on this page's origin. */
function agentMaySee(id) {
  const tab = tabs.get(id);
  if (!tab) return false;
  if (tab.by === "agent") return true;
  const view = viewOf(id);
  return tabs.isShared(id, view ? view.webContents.getURL() : "");
}

/** The owner's "Share with agent" toggle on one of their tabs (the strip's button). */
function shareTab(id, on) {
  const view = viewOf(id);
  // A workspace app is never handed to an agent.
  if (on && view && getWorkspace().policy.governs(view.webContents.getURL())) return { ok: false, error: "a workspace app is not shared with an agent" };
  const result = tabs.share(id, on ? (view ? view.webContents.getURL() : "") : null);
  if (result.ok && result.shared) scheduleContextPush(id);
  pushState();
  return result;
}

/**
 * Rebuild one agent tab's view in the session it should ride now (the toolbar's
 * "Let the agent use my sign-in" granted or revoked for its site). The tab keeps its
 * id, its place in the strip and its address; the page reloads in the other session.
 * A POPPED-OUT tab is left alone (its view lives in another window) -- it moves the
 * next time it is opened.
 */
function rebuildAgentView(id) {
  const tab = tabs.get(id);
  const view = viewOf(id);
  if (!tab || !view || popped.has(id)) return false;
  const url = view.webContents.getURL();
  const spec = tab.viewSpec || {};
  const webPartition = agentSessions.partitionFor({
    by: "agent", url, sites: getPrefs().agentCookieSites, ownerPartition: PARTITION, agentPartition: AGENT_PARTITION,
  });
  try { win.contentView.removeChildView(view); } catch { /* already detached */ }
  views.delete(id);
  try { view.webContents.close(); } catch { /* already closing */ }
  tab.viewSpec = { ...spec, kind: tab.kind, paneId: tab.paneId, url, webPartition };
  const next = createPageView(tab.kind, { paneId: tab.paneId, partition: spec.partition }, spec.partition, webPartition);
  views.set(id, next);
  wirePage(next.webContents, id);
  win.contentView.addChildView(next);
  if (alive(panelView)) win.contentView.addChildView(panelView);
  if (alive(taskbarView)) win.contentView.addChildView(taskbarView);
  layout();
  void loadInView(next, url).catch(() => {});
  return true;
}

/** Move every agent tab on `host` into the session the prefs now pick for it. */
function rehomeAgentTabs(host) {
  let moved = 0;
  for (const tab of tabs.tabs) {
    if (tab.by !== "agent" || tab.kind !== "web") continue;
    const view = viewOf(tab.id);
    if (!view || agentSessions.hostOf(view.webContents.getURL()) !== host) continue;
    if (rebuildAgentView(tab.id)) moved += 1;
  }
  return moved;
}

/**
 * The owner's "Let the agent use my sign-in" switch for the site on screen
 * (BROWSER-M3). Granting lets the agent's tabs for that site ride the OWNER's
 * session (his logins work); granting or revoking moves the agent tabs already open
 * on that site, so the switch takes effect at once -- a revoke is not a promise.
 * Default is off for every site.
 */
function agentSignIn(url, on) {
  const result = on
    ? agentSessions.allow(getPrefs().agentCookieSites, url)
    : agentSessions.revoke(getPrefs().agentCookieSites, url);
  if (!result.ok) return result;
  setPrefs({ agentCookieSites: result.sites });
  if (win && !win.isDestroyed()) rehomeAgentTabs(result.host);
  pushState();
  return { ok: true, host: result.host, on: Boolean(on), sites: result.sites };
}

/**
 * Tell AitherDesktop what this window has open (browser-context-push.cjs): the
 * page's machine layer, never its text or a field value. Debounced, so a page
 * that redirects twice is pushed once.
 */
function scheduleContextPush(id) {
  if (!contextPush.enabled() || id !== tabs.active) return;
  if (getPrefs().agyContextPushEnabled === false) return;
  // Only WEB pages are "what the user is browsing"; a console page or the signed-in
  // desktop is the desk itself.
  if ((tabs.get(id) || {}).kind !== "web") return;
  // Always mirror lightweight active-tab metadata (URL + title, zero DOM/field scraping)
  // to the local awsh context bus (:8362/context/browser) so desktop awcopilot & AitherShell
  // stay reconciled with AitherBrowser without needing duplicate sidebars.
  const activeViewNow = viewOf(id);
  if (activeViewNow) {
    const rawUrl = activeViewNow.webContents.getURL();
    if (contextPush.pushable(rawUrl)) {
      try {
        const parsed = new URL(rawUrl);
        void contextPush.postHarnessContext(contextPush.buildPush({
          url: parsed.href,
          origin: parsed.origin,
          pathname: parsed.pathname,
          title: activeViewNow.webContents.getTitle() || parsed.hostname,
        }, { trigger: "active_tab" })).catch(() => {});
      } catch { /* ignore malformed url */ }
    }
  }
  // BROWSER-5: full machine-layer push (OpenGraph, JSON-LD, forms) feeds every agent's
  // browser_context / browser_context_history, so an OWNER tab goes only when shared.
  if (!agentMaySee(id)) return;
  clearTimeout(pushTimer);
  pushTimer = setTimeout(async () => {
    // Only the tab on screen is "what the user is looking at".
    if (id !== tabs.active) return;
    const view = viewOf(id);
    if (!view) return;
    const wc = view.webContents;
    const url = wc.getURL();
    if (!contextPush.pushable(url) || !agentMaySee(id)) return;
    try {
      const page = await wc.executeJavaScriptInIsolatedWorld(ISOLATED_WORLD_ID, [{ code: contextPush.CONTEXT_SCRIPT }], false);
      const verdict = await contextPush.postPush(contextPush.buildPush(page, { trigger: "page_loaded" }));
      lastContextPush = { ...verdict, url, at: Date.now() };
    } catch (error) {
      lastContextPush = { ok: false, status: 0, reason: String(error && error.message || error).slice(0, 200), url, at: Date.now() };
    }
    pushState();
  }, CONTEXT_PUSH_DELAY_MS);
}

/**
 * Open (or raise) the Aither Browser.
 * @param {{askAgent?: (prompt: string) => Promise<{ok?: boolean, reply?: string}>, url?: string}} [opts]
 */
function createBrowserWindow({ askAgent: ask = null, url = null, home = true } = {}) {
  // Native Electron AitherBrowser is enabled by default so awnix-open-browser &
  // default-web-browser (`aither-browser.desktop`) open a real browser window
  // instead of looping back into `shell.openExternal()` -> `xdg-open` forever.
  // Opt out explicitly with AITHER_DISABLE_ELECTRON_BROWSER=1 (returns null so
  // callers report opened:false and fall back cleanly without spawning a loop).
  if (process.env.AITHER_DISABLE_ELECTRON_BROWSER === "1") {
    return null;
  }
  if (typeof ask === "function") askAgent = ask;
  wireIpc();
  const target = url ? policy.sanitizeUrl(url) : null;
  if (win && !win.isDestroyed()) {
    if (win.isMinimized()) win.restore();
    win.show();
    win.focus();
    // A link the OWNER opened from elsewhere in the desk: a new tab of theirs.
    if (target && target.ok) openTab("you", target.url);
    return win;
  }
  const { BrowserWindow, WebContentsView, session } = electron();
  // Widevine: main started this at app ready; a caller that did not still gets it here.
  void widevineMod.getWidevine().ensure();
  hardenSession(session.fromPartition(PARTITION), { owner: true });
  // The agent's own session is hardened the same way (deny-by-default permissions,
  // an agent's download cancelled), and gets NO owner extension: awconnect is loaded
  // into PARTITION only, so an agent tab cannot reach the desk's signed-in bridges.
  hardenSession(session.fromPartition(AGENT_PARTITION));
  void ensureAwconnect();
  // Extensions you added on aither://extensions load with the browser.
  void require("./extensions-window.cjs").loadSaved(session.fromPartition(PARTITION)).catch(() => {});

  win = new BrowserWindow({
    width: 1320,
    height: 880,
    minWidth: 960,
    minHeight: 620,
    show: false,
    title: deskTenant.decorateTitle("Aither Browser", deskTenant.currentTenant()),
    backgroundColor: agyShell.surfaceTokens(getPrefs().agySurface).chrome,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "browser-chrome-preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (event) => event.preventDefault());
  win.webContents.on("before-input-event", (event, input) => {
    if (isDockKey(input)) { event.preventDefault(); setDockOpen(undefined); return; }
    if (isBringInKey(input)) { event.preventDefault(); void bringInMenu(); return; }
    // The standard keys work with the toolbar focused too (the address bar keeps its
    // own editing keys: none of them is a browser action).
    const act = everyday.keyAction(input);
    if (act && runBrowserAction(act.action, act.arg, tabs.active)) event.preventDefault();
  });
  // Session restore: what was open is written as the window closes (before the views go).
  win.on("close", () => {
    // Both stores take what the window holds: every stage with a live tab (a popup can
    // have landed in a suspended one) and the ACTIVE stage's strip (session restore), so
    // a switch back after a restart finds each stage as it was.
    for (const arrangement of getStages().stages) {
      if (tabs.tabs.some((t) => tabStage(t.id) === arrangement.id)) captureStage(arrangement.id);
    }
    captureStage();
    flushStages();
    if (getPrefs().restoreSession !== false) getSessionStore().flush(tabList());
  });

  tabs = new TabSet();
  stage = null;
  splitGeometry = null;
  stageDragging = false;
  tabManagerOpen = false;
  agyPopoverOpen = false;
  sessionPaneOverrides = { rail: null, panel: null };
  tabFavicons.clear();
  sweepZombieAssistantPanels({ keepWindow: null });
  panelView = createAssistantPanel(WebContentsView);
  win.contentView.addChildView(panelView);
  void mountAwcopilotPanel(panelView);
  win.on("resize", layout);
  win.on("resized", layout);
  // A docked avatar is an owned window: it follows the browser, so every geometry
  // change re-seats it (main listens through onGeometry). Surface-size transitions
  // also re-run layout() so Hyprland/XWayland never traps WebContentsViews at minSize.
  const relayoutEvents = new Set(["restore", "show", "maximize", "unmaximize", "enter-full-screen", "leave-full-screen"]);
  const { installHyprlandMinimizeBridge } = require("./hyprland-minimize.cjs");
  installHyprlandMinimizeBridge(win, { matchTitle: "AitherBrowser", matchClass: "Desk" });
  for (const evt of ["move", "minimize", "restore", "show", "hide", "maximize", "unmaximize", "enter-full-screen", "leave-full-screen"]) {
    win.on(evt, () => {
      if (relayoutEvents.has(evt)) {
        layout();
        if (evt === "show") schedulePostShowLayout();
      }
      notifyGeometry(evt);
    });
  }
  win.once("ready-to-show", () => {
    sweepZombieAssistantPanels();
    // Reconcile initial rail visibility with awnix OS layout mode (Command vs Zen) so
    // launching AitherBrowser in Command mode never duplicates the OS Left/Right rails.
    if (process.platform === "linux") {
      try {
        const cfgFile = path.join(os.homedir(), ".config", "awnix", "desktop.json");
        if (fs.existsSync(cfgFile)) {
          const dcfg = JSON.parse(fs.readFileSync(cfgFile, "utf8"));
          const lm = String((dcfg && dcfg.layout_mode) || "").trim().toLowerCase();
          if (lm === "command" || lm === "desktop") {
            setRailsState({ shellMode: "command" });
          }
        }
      } catch { /* optional on non-awnix hosts */ }
    }
    ensureDock();
    ensureTaskbar();
    warmTenantEntitlement();
    // Never auto-re-detach the Assistant panel on startup (especially into Linux edge-pinned mode);
    // dock it cleanly inside AitherBrowser by default and clear stale detached.panel.open state.
    const savedPanel = getPrefs().desk.detached && getPrefs().desk.detached.panel;
    if (savedPanel && savedPanel.open) {
      setPrefs({ desk: deskLayout.withDetached(getPrefs().desk, "panel", { open: false }) });
    }
    // Non-panel panes the owner left in their own windows come back there, where they were.
    for (const pane of deskLayout.DETACHABLE) {
      if (pane === "panel") continue;
      const was = getPrefs().desk.detached[pane];
      if (was && was.open) detachPane(pane);
    }
    win.show();
    win.focus();
    layout();
    schedulePostShowLayout();
    setInboxBadge(inbox);
  });
  if (discardTimer) clearInterval(discardTimer);
  discardTimer = setInterval(() => discardHiddenTabs(), 60 * 1000);
  if (typeof discardTimer.unref === "function") discardTimer.unref();
  win.on("closed", () => {
    if (syncImpl) syncImpl.stop();
    if (workspaceImpl) workspaceImpl.windowClosed();
    // Pane windows close with the browser, but stay "open" in the layout for next time.
    closingBrowser = true;
    for (const [, w] of paneWindows) destroyDetachedPaneWindow(w);
    paneWindows.clear();
    sweepZombieAssistantPanels({ keepWindow: null });
    paneSurfaces.reconcile(Object.fromEntries(deskLayout.DETACHABLE.map((pane) => [pane, false])));
    closingBrowser = false;
    editingLayout = false;
    if (discardTimer) clearInterval(discardTimer);
    discardTimer = null;
    if (openSignal) openSignal.dispose();
    openSignal = null;
    discarded.clear();
    shownAt.clear();
    htmlFullscreen.leave(null);
    hideFullscreenHint();
    mediaTabs.clear();
    lastLayoutKey = "";
    chromeViewport = null;
    clearShowLayoutTimers();
    for (const view of [...views.values(), panelView, taskbarView, dockView, splitView, roomsView]) {
      if (alive(view)) view.webContents.close();
    }
    roomsView = null;
    dockView = null;
    dockStatus = "off";
    splitView = null;
    taskbarView = null;
    taskbarOpen = false;
    taskbarStatus = "off";
    for (const [, pop] of popped) if (pop && !pop.isDestroyed()) pop.destroy();
    popped.clear();
    views.clear();
    tabs = new TabSet();
    stage = null;
    splitGeometry = null;
    stageDragging = false;
    tabManagerOpen = false;
    agyPopoverOpen = false;
    sessionPaneOverrides = { rail: null, panel: null };
    tabFavicons.clear();
    panelSurfaceMode = "connect";
    panelDockedExtensionUrl = null;
    win = null;
    panelView = null;
    gate.release();
    notifyGeometry("closed");
  });

  void win.loadFile(path.join(__dirname, "browser-chrome.html"));
  // `home: false` is the console door (openInternal): it opens its own pane tab,
  // so a home page underneath it would be one more tab nobody asked for.
  // Continue where you left off (Edge's default): the owner's tabs from last time come
  // back first, then the page this open asked for. Nothing saved: the home page.
  const restored = getPrefs().restoreSession === false ? 0 : restoreSession();
  if (target && target.ok) openTab("you", target.url);
  else if (home && !restored) {
    const initialHome = agyShell.startupHomeUrl({
      shellMode: getPrefs().shellMode,
      env: process.env,
      fallbackHomeUrl: homeUrl(),
    });
    const isOpenAwHome = agyShell.isOpenAwUrl(initialHome);
    openTab("you", initialHome, isOpenAwHome ? { pinned: true, label: "openAW" } : {});
  }
  // Rooms comes back where the owner left it (browser-layout.json roomsOpen).
  if (getPrefs().roomsOpen) { ensureRoomsView(); layout(); }
  // Sync runs while the browser is open, and only if the owner turned it on.
  try { getSync().start(); } catch { /* sync never blocks the browser */ }
  // The workspace policy: read from userData now, then asked of the platform.
  try { getWorkspace().start(); } catch { /* no policy: ordinary browsing */ }
  return win;
}

/**
 * The ONE loader for the assistant panel: builds the view, locks it down and
 * loads ASSISTANT_PANEL. Swapping in the awkit Connect panel means changing
 * ASSISTANT_PANEL (or this function) only -- the window, page view, toolbar,
 * take-over gate and MCP tools do not know which panel is mounted. The panel
 * speaks only the three desk:browser-state / desk:browser-ask channels.
 * @param {typeof import("electron").WebContentsView} WebContentsView
 */
function createAssistantPanel(WebContentsView, panel = ASSISTANT_PANEL) {
  const view = new WebContentsView({
    webPreferences: {
      partition: PARTITION,
      preload: path.join(__dirname, panel.preload),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  view.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  view.webContents.on("will-navigate", (event) => event.preventDefault());
  applyDefaultViewZoom(view.webContents);
  void view.webContents.loadFile(path.join(__dirname, panel.html));
  return view;
}

function waitForIdle(wc, timeoutMs = IDLE_WAIT_MS) {
  if (!wc.isLoading()) return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(done, timeoutMs);
    function done() {
      clearTimeout(timer);
      wc.removeListener("did-stop-loading", done);
      resolve();
    }
    wc.once("did-stop-loading", done);
  });
}

// Shared by every page script. Pure strings; nothing here reads an argument.
const PAGE_HELPERS = `
  const clean = (t, n = 120) => String(t == null ? "" : t).replace(/\\s+/g, " ").trim().slice(0, n);
  const labelOf = (el) => {
    const aria = el.getAttribute("aria-label");
    if (aria && clean(aria)) return clean(aria);
    const by = el.getAttribute("aria-labelledby");
    if (by) {
      const t = by.split(/\\s+/).map((id) => document.getElementById(id)).filter(Boolean).map((n) => n.innerText).join(" ");
      if (clean(t)) return clean(t);
    }
    if (el.id) {
      try {
        const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
        if (l && clean(l.innerText)) return clean(l.innerText);
      } catch (e) { /* an id CSS.escape cannot handle */ }
    }
    const wrap = el.closest("label");
    if (wrap) {
      // The label's OWN words: a <select> inside its label would otherwise lend it
      // every option ("Support topic 1. Multiplayer Other").
      const copy = wrap.cloneNode(true);
      copy.querySelectorAll("select, textarea, input, button, option").forEach((n) => n.remove());
      if (clean(copy.textContent)) return clean(copy.textContent);
    }
    if (el.placeholder) return clean(el.placeholder);
    const tag = el.tagName;
    if (tag === "A" || tag === "BUTTON" || tag === "SUMMARY" || el.getAttribute("role")) {
      const t = clean(el.innerText || el.value);
      if (t) return t;
    }
    if (el.title) return clean(el.title);
    if (el.name) return clean(el.name);
    return "";
  };
`;

/**
 * The page-side script for one agent action. Pure; every argument is embedded
 * with JSON.stringify so a selector, ref or text can never break out of its literal.
 *
 * Element actions take a TARGET: {ref} from the last browser_snapshot (the map
 * lives in the isolated world, so page JS can neither read nor forge it, and a
 * navigation clears it), or {selector}.
 */
/** Pure: does an editor's innerText hold what was typed? innerText adds a
 *  trailing newline in some editors and renders NBSP for runs of spaces. */
function editorKept(now, want) {
  const NBSP = String.fromCharCode(160);
  const LF = String.fromCharCode(10);
  const norm = (v) => {
    let t = String(v ?? "").split(NBSP).join(" ");
    while (t.endsWith(LF)) t = t.slice(0, -1);
    return t;
  };
  return norm(now) === norm(want);
}

function scriptFor(action, args = {}) {
  if (action === "read") {
    return `(() => ({ ok: true, url: location.href, title: document.title,
      text: (document.body ? document.body.innerText : "").slice(0, ${READ_TEXT_CHARS}),
      links: Array.from(document.querySelectorAll("a[href]")).slice(0, ${READ_LINKS})
        .map((a) => ({ text: (a.innerText || "").trim().slice(0, 120), href: a.href })) }))()`;
  }
  if (action === "selection") {
    return `(() => ({ ok: true, text: String(window.getSelection ? window.getSelection() : "").slice(0, 4000) }))()`;
  }
  if (action === "overview") {
    // What the overlay host shows AitherOS Online about the tab on screen.
    return `(() => { const clean = (t, n) => String(t == null ? "" : t).replace(/\\s+/g, " ").trim().slice(0, n);
      const meta = document.querySelector('meta[name="description"], meta[property="og:description"]');
      return { ok: true, url: location.href, title: document.title,
        description: meta ? clean(meta.getAttribute("content"), 300) : "",
        headings: Array.from(document.querySelectorAll("h1, h2, h3")).slice(0, 20).map((h) => clean(h.innerText, 160)),
        text: (document.body ? document.body.innerText : "").slice(0, ${READ_TEXT_CHARS}) }; })()`;
  }
  if (action === "snapshot") {
    return `(() => { ${PAGE_HELPERS}
      const refs = new Map();
      window.__aitherRefs = refs;
      const SELECTOR = 'input:not([type=hidden]), textarea, select, button, a[href], summary, [contenteditable=""], '
        + '[contenteditable="true"], [role=button], [role=link], [role=checkbox], [role=radio], [role=switch], '
        + '[role=tab], [role=menuitem], [role=option], [role=combobox], [role=textbox]';
      const visible = (el) => {
        const r = el.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return false;
        const cs = getComputedStyle(el);
        return cs.visibility !== "hidden" && cs.display !== "none";
      };
      const elements = [];
      let total = 0;
      for (const el of document.querySelectorAll(SELECTOR)) {
        if (!visible(el)) continue;
        total += 1;
        if (elements.length >= ${SNAPSHOT_MAX}) continue;
        const ref = "e" + (elements.length + 1);
        refs.set(ref, el);
        const tag = el.tagName.toLowerCase();
        const role = el.getAttribute("role");
        const item = { ref, tag, label: labelOf(el) };
        if (role) item.role = role;
        if (tag === "input") item.type = String(el.type || "text").toLowerCase();
        if (el.disabled) item.disabled = true;
        if (el.required) item.required = true;
        const box = item.type === "checkbox" || item.type === "radio" || role === "checkbox" || role === "radio" || role === "switch";
        if (box) {
          item.checked = typeof el.checked === "boolean" ? el.checked : el.getAttribute("aria-checked") === "true";
        } else if (tag === "select") {
          const chosen = el.options[el.selectedIndex];
          item.value = chosen ? clean(chosen.text, 80) : "";
          item.options = Array.from(el.options).slice(0, 30).map((o) => clean(o.text, 80));
        } else if (tag === "input" || tag === "textarea") {
          // A password's VALUE never leaves the page; only whether it is filled.
          item.value = item.type === "password" ? (el.value ? "(filled)" : "") : clean(el.value, 160);
        } else if (el.isContentEditable) {
          item.value = clean(el.innerText, 160);
        }
        if (tag === "a") item.href = String(el.href).slice(0, 200);
        elements.push(item);
      }
      const frames = document.querySelectorAll("iframe").length;
      const out = { ok: true, url: location.href, title: document.title, count: elements.length, total,
        truncated: total > elements.length, elements };
      if (frames) {
        out.frames = frames;
        out.note = "Elements inside iframes (captchas, embedded sign-in, card fields) are not listed. "
          + "Hand those steps to the owner with browser_hand_to_owner.";
      }
      return out; })()`;
  }
  const target = args.target && typeof args.target === "object" ? args.target : { selector: String(args.selector || "") };
  const find = `${PAGE_HELPERS}
      const target = ${JSON.stringify({ ref: target.ref || null, selector: target.selector || null })};
      const el = (() => {
        if (target.ref) {
          const map = window.__aitherRefs;
          const hit = map && map.get(target.ref);
          return hit && hit.isConnected ? hit : { stale: true };
        }
        try { return document.querySelector(target.selector); }
        catch (e) { return { invalid: String(e && e.message || e) }; }
      })();
      if (!el) return { ok: false, error: "no element matches the selector" };
      if (el.stale) return { ok: false, error: "ref " + target.ref + " is stale (the page changed or navigated); call browser_snapshot again" };
      if (el.invalid) return { ok: false, error: "invalid selector: " + el.invalid };
      const label = labelOf(el);`;
  if (action === "click") {
    return `(() => { ${find}
      el.scrollIntoView({ block: "center" }); el.click();
      return { ok: true, clicked: el.tagName.toLowerCase(), label, text: clean(el.innerText || el.value) }; })()`;
  }
  if (action === "type") {
    return `(() => { ${find}
      const text = ${JSON.stringify(String(args.text ?? ""))};
      el.scrollIntoView({ block: "center" });
      el.focus();
      let now;
      if (el.isContentEditable) {
        // A rich editor (Discord's Slate, Lexical, ProseMirror) keeps its OWN model
        // and redraws from it: textContent shows the words while the model stays
        // empty, so Enter sends nothing (measured 2026-11-09, three Enters into a
        // Discord DM). Select the editor's contents here; the main process then
        // inserts the text as real input (webContents.insertText), which every
        // editor handles through beforeinput, and reads it back.
        const range = document.createRange();
        range.selectNodeContents(el);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        return { ok: true, editable: true, into: el.tagName.toLowerCase(), label };
      }
      else if (el.tagName === "INPUT" || el.tagName === "TEXTAREA") {
        const desc = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value");
        if (desc && desc.set) desc.set.call(el, text); else el.value = text;
        now = el.value;
      } else { return { ok: false, error: "element is not a text field (" + el.tagName.toLowerCase() + ")", label }; }
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      // Read it back: a field that rewrote or refused the text says so here.
      return { ok: now === text, typed: text.length, into: el.tagName.toLowerCase(), label,
        error: now === text ? undefined : "the field did not keep the text (it holds " + String(now).length + " characters)" }; })()`;
  }
  if (action === "select") {
    return `(() => { ${find}
      if (el.tagName !== "SELECT") return { ok: false, error: "element is not a <select> (" + el.tagName.toLowerCase() + "); click it and its options instead", label };
      const want = ${JSON.stringify(String(args.option ?? ""))};
      const options = Array.from(el.options);
      let i = options.findIndex((o) => o.value === want);
      if (i < 0) i = options.findIndex((o) => clean(o.text) === clean(want));
      if (i < 0) i = options.findIndex((o) => clean(o.text).toLowerCase().includes(clean(want).toLowerCase()));
      if (i < 0) return { ok: false, error: "no option matches", label, options: options.slice(0, 30).map((o) => clean(o.text, 80)) };
      const desc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
      if (desc && desc.set) desc.set.call(el, options[i].value); else el.value = options[i].value;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      const chosen = el.options[el.selectedIndex];
      return { ok: el.selectedIndex === i, selected: chosen ? clean(chosen.text, 80) : "", label }; })()`;
  }
  if (action === "check") {
    return `(() => { ${find}
      const want = ${JSON.stringify(Boolean(args.checked))};
      const read = () => (typeof el.checked === "boolean" ? el.checked : el.getAttribute("aria-checked") === "true");
      const isBox = el.type === "checkbox" || el.type === "radio" || ["checkbox", "radio", "switch"].includes(el.getAttribute("role"));
      if (!isBox) return { ok: false, error: "element is not a checkbox, radio or switch", label };
      if (read() !== want) { el.scrollIntoView({ block: "center" }); el.click(); }
      const now = read();
      return { ok: now === want, checked: now, label,
        error: now === want ? undefined : "the box did not change (the page may handle it elsewhere; click its label)" }; })()`;
  }
  if (action === "highlight") {
    return `(() => { ${find}
      el.scrollIntoView({ block: "center" });
      el.style.outline = "3px solid #a855f7";
      el.style.outlineOffset = "3px";
      return { ok: true, label }; })()`;
  }
  if (action === "readback") {
    return `(() => { ${find}
      return { ok: true, now: el.isContentEditable ? el.innerText : el.value, label }; })()`;
  }
  if (action === "focus") {
    return `(() => { ${find}
      el.scrollIntoView({ block: "center" }); el.focus();
      return { ok: true, label }; })()`;
  }
  throw new Error(`no page script for ${action}`);
}

/**
 * The view an action runs in. The AGENT acts in its target tab only (never one of
 * the owner's); the owner's own read ("Ask about this page") uses the tab on screen.
 */
function viewFor(who) {
  if (!win || win.isDestroyed()) return { ok: false, error: "The Aither Browser is not open; call browser_open first." };
  if (who === "owner") {
    const view = activeView();
    return view ? { ok: true, view } : { ok: false, error: "no tab is open" };
  }
  const target = tabs.target();
  if (!target.ok) return target;
  const view = viewOf(target.id);
  return view ? { ok: true, view, id: target.id } : { ok: false, error: "the agent's tab is gone; call browser_open" };
}

async function runInPage(action, args, who = "agent") {
  const picked = viewFor(who);
  if (!picked.ok) return { ok: false, error: picked.error };
  const wc = picked.view.webContents;
  // A workspace app whose policy forbids capturing it is not read -- by "Ask about this
  // page", by an agent's tool, by anyone; its selection also not when copying is forbidden.
  if (getWorkspace().blocksRead(who === "owner" ? tabs.active : picked.id, action)) return { ok: false, error: "the workspace policy does not let this page be read" };
  await waitForIdle(wc);
  const result = await wc.executeJavaScriptInIsolatedWorld(ISOLATED_WORLD_ID, [{ code: scriptFor(action, args) }], false);
  return result && typeof result === "object" ? result : { ok: false, error: "page returned nothing" };
}

const driver = {
  /**
   * Open a page in the agent's tab (a new agent tab when it has none, or when
   * newTab is set). The tab is SHOWN, so the owner watches where the agent went.
   */
  async open(url, { newTab = false } = {}) {
    createBrowserWindow({ url: null });
    const target = tabs.target();
    let id;
    let view;
    if (target.ok && !newTab) {
      id = target.id;
      view = viewOf(id);
      tabs.agentSwitch(id);
      layout();
      pushState();
      await loadInView(view, url);
    } else {
      const opened = openTab("agent", url);
      if (!opened.ok) return opened;
      id = opened.id;
      view = opened.view;
      await waitForIdle(view.webContents);
    }
    return { ok: true, tab: id, url: view.webContents.getURL(), title: view.webContents.getTitle() };
  },
  // BROWSER-5: the agent sees its own tabs whole, the owner's as ids and a count.
  tabs: async () => ({ ok: true, ...agentTabView(tabList()) }),
  async switchTab(id) {
    const switched = tabs.agentSwitch(id);
    if (!switched.ok) return switched;
    layout();
    pushState();
    const view = viewOf(id);
    return { ok: true, tab: id, url: view ? view.webContents.getURL() : "", title: view ? view.webContents.getTitle() : "" };
  },
  closeTab: async (id) => closeTab(id, "agent"),
  read: () => runInPage("read", {}),
  snapshot: () => runInPage("snapshot", {}),
  click: (target) => runInPage("click", { target }),
  async type(target, text) {
    const first = await runInPage("type", { target, text });
    if (!first || !first.editable) return first;
    // A contenteditable: the page selected its contents; insert as real input.
    const picked = viewFor("agent");
    if (!picked.ok) return { ok: false, error: picked.error };
    const wc = picked.view.webContents;
    wc.focus();
    const want = String(text ?? "");
    if (want) await wc.insertText(want);
    else wc.delete();
    const back = await runInPage("readback", { target });
    const now = back && back.ok ? String(back.now ?? "") : "";
    const kept = editorKept(now, want);
    return { ok: kept, typed: want.length, into: first.into, label: first.label,
      error: kept ? undefined : `the editor did not keep the text (it holds ${now.length} characters)` };
  },
  select: (target, option) => runInPage("select", { target, option }),
  check: (target, checked) => runInPage("check", { target, checked }),
  highlight: (target) => runInPage("highlight", { target }),
  /** A key goes to whatever has focus in the page, as a real input event. */
  async press(key) {
    const picked = viewFor("agent");
    if (!picked.ok) return { ok: false, error: picked.error };
    const keyCode = KEY_CODES[key];
    if (!keyCode) return { ok: false, error: `no key mapping for ${key}` };
    const wc = picked.view.webContents;
    await waitForIdle(wc);
    wc.focus();
    wc.sendInputEvent({ type: "keyDown", keyCode });
    if (key === "Enter" || key === "Space") wc.sendInputEvent({ type: "char", keyCode: key === "Enter" ? "\r" : " " });
    wc.sendInputEvent({ type: "keyUp", keyCode });
    return { ok: true, pressed: key };
  },
  /** The page as a PNG, scaled to SCREENSHOT_MAX_WIDTH. */
  async screenshot() {
    const picked = viewFor("agent");
    if (!picked.ok) return { ok: false, error: picked.error };
    const wc = picked.view.webContents;
    if (getWorkspace().blocks(picked.id, "capture")) return { ok: false, error: "the workspace policy does not let this page be captured" };
    await waitForIdle(wc);
    let image = await wc.capturePage();
    const size = image.getSize();
    if (size.width > SCREENSHOT_MAX_WIDTH) image = image.resize({ width: SCREENSHOT_MAX_WIDTH });
    const out = image.getSize();
    return { ok: true, url: wc.getURL(), title: wc.getTitle(), width: out.width, height: out.height,
      png: image.toPNG().toString("base64") };
  },
};

/** The dispatcher the MCP browser_* tools call (gate first, then the driver). */
function browserAgent({ askAgent: ask = null } = {}) {
  if (typeof ask === "function") askAgent = ask;
  if (!agentHandle) agentHandle = policy.createBrowserAgent({ gate, driver });
  return agentHandle;
}

function fromChrome(event) {
  return Boolean(win && !win.isDestroyed() && event.sender === win.webContents);
}

function fromPanel(event) {
  return Boolean(alive(panelView) && event.sender === panelView.webContents);
}

function wireIpc() {
  if (ipcWired) return;
  ipcWired = true;
  const { ipcMain } = electron();
  // Every handler checks its sender: only OUR chrome/panel pages may drive
  // these, never the page view (which has no preload anyway) or another window.
  ipcMain.handle("desk:browser-state", (event) => (fromChrome(event) || fromPanel(event) ? state() : null));
  ipcMain.on("desk:browser-chrome-viewport", (event, width, height) => {
    if (!fromChrome(event)) return;
    const w = Math.max(0, Math.floor(Number(width) || 0));
    const h = Math.max(0, Math.floor(Number(height) || 0));
    if (w < 200 || h < 200) return;
    if (chromeViewport && chromeViewport.width === w && chromeViewport.height === h) return;
    chromeViewport = { width: w, height: h };
    layout();
    pushState();
  });
  // The rail: open an Aither page, run an allowlisted command, pop THE menu, collapse.
  ipcMain.handle("desk:browser-tab-popout", (event, id) => (fromChrome(event) ? popOutTab(Number(id)) : { ok: false }));
  // The taskbar strip's terminal button: its own webContents only, its one command only.
  ipcMain.on("desk:taskbar-command", (event, id) => {
    if (!alive(taskbarView) || event.sender !== taskbarView.webContents) return;
    if (id === "terminal-dock.toggle") setDockOpen(undefined);
  });
  ipcMain.on("desk:taskbar-hello", (event) => {
    if (alive(taskbarView) && event.sender === taskbarView.webContents) sendTaskbarState();
  });
  ipcMain.handle("desk:browser-tab-dock", (event, id) => (fromChrome(event) ? dockTab(Number(id)) : { ok: false }));
  ipcMain.handle("desk:browser-popout-dock", (event) => {
    const pane = detachedPaneForSender(event.sender);
    if (pane) return attachPane(pane);
    const id = poppedTabIdForSender(event.sender);
    return id == null ? { ok: false } : dockTab(id);
  });
  ipcMain.handle("desk:browser-popout-close", (event) => {
    const pane = detachedPaneForSender(event.sender);
    if (pane) {
      attachPane(pane);
      if (pane === "panel") {
        sessionPaneOverrides.panel = "closed";
        setPrefs({ panelCollapsed: true });
        layout();
        pushState();
      }
      return { ok: true };
    }
    const id = poppedTabIdForSender(event.sender);
    return id == null ? { ok: false } : closeTab(id, "you");
  });
  // Split panes (the owner's "one container with tabs and splits"): split a tab into
  // a new pane, drop a dragged tab on an edge, focus or close a pane, drag a divider,
  // or put the page back together. browser-panes.cjs owns the geometry.
  ipcMain.handle("desk:browser-split", (event, op) => {
    if (!fromChrome(event)) return { ok: false, error: "not the browser's own chrome" };
    const o = parseArg(op) || {};
    switch (o.op) {
      case "split":
      case "drop": {
        // A drop ends the tab drag even when the dragend event never arrives.
        if (o.op === "drop") stageDragging = false;
        const splitResult = splitTab(o.id == null ? null : Number(o.id), o.side === "left" ? "left" : "right");
        // A REFUSED split (the stage is full, the tab is already a pane) must still put
        // the views back: splitTab lays out only on success, so the drag's hidden views
        // would otherwise leave the page area (and panel, dock and taskbar) blank until
        // some unrelated action happened to re-lay the window out.
        if (!splitResult.ok) { layout(); pushState(); }
        return splitResult;
      }
      case "close": return closePane(Math.floor(Number(o.index)));
      case "unsplit": return unsplitStage();
      case "focus": {
        const at = Math.floor(Number(o.index));
        if (!stage || !(at >= 0 && at < stage.tabs.length)) return { ok: false, error: "no such pane" };
        stage.focus = at;
        tabs.activate(stage.tabs[at]);
        pushState();
        return { ok: true };
      }
      case "resize": return stageResize(Math.floor(Number(o.index)), Number(o.x));
      case "drag": {
        const on = o.on === true;
        if (on !== stageDragging) { stageDragging = on; layout(); pushState(); }
        return { ok: true };
      }
      default: return { ok: false, error: `no split op ${o.op}` };
    }
  });
  ipcMain.handle("desk:browser-rail", (event, action, arg) => {
    if (!fromChrome(event)) return { ok: false, error: "not the browser's own chrome" };
    const relayout = () => { layout(); pushState(); return { ok: true }; };
    if (action === "collapse") {
      const wantCollapsed = Boolean(arg);
      sessionPaneOverrides.rail = wantCollapsed ? "closed" : "open";
      setPrefs({ railCollapsed: wantCollapsed });
      return relayout();
    }
    if (action === "panel") {
      const wantCollapsed = Boolean(arg);
      // Hiding a panel that floats in its own window brings it home first.
      if (wantCollapsed && paneDetached("panel")) attachPane("panel");
      sessionPaneOverrides.panel = wantCollapsed ? "closed" : "open";
      setPrefs({ panelCollapsed: wantCollapsed });
      if (!wantCollapsed && getPrefs().shellMode === "agy" && alive(panelView) && panelSurfaceMode === "connect") {
        void mountAwcopilotPanel(panelView).catch(() => {});
      }
      return relayout();
    }
    if (action === "overlay") {
      // Back from the desktop (or off): the desk's overlay window steps down first.
      if (overlayOnDesktop()) shellHost.run("desktop.overlay.toggle");
      setOverlay(Boolean(arg));
      setTimeout(() => { layout(); pushState(); }, 150);
      return { ok: true };
    }
    if (action === "overlay-detach") {
      // Detach (owner, 2026-10-04): Online leaves the page and hovers on the real desktop
      // -- the desk's click-through overlay window (living-desktop), the same OS.
      if (!shellHost) return { ok: false, error: "the desk is still starting" };
      setOverlay(false);
      if (!overlayOnDesktop()) shellHost.run("desktop.overlay.toggle");
      setTimeout(() => { layout(); pushState(); }, 150);
      return { ok: true };
    }
    if (action === "taskbar") {
      setPrefs({ taskbar: Boolean(arg) });
      if (arg) ensureTaskbar();
      return relayout();
    }
    if (action === "ui-density") return setUiDensity(arg);
    if (action === "shell-mode") return setShellMode(arg);
    if (action === "agy-surface") return setAgySurface(arg);
    if (action === "agy-agent") return openAgyTarget(arg);
    if (action === "agy-active-agent") {
      setPrefs({ agyActiveAgent: agyShell.normalizeAgentId(arg) });
      pushState();
      return { ok: true, activeAgent: getPrefs().agyActiveAgent };
    }
    if (action === "agy-dept") {
      const id = String(arg || "").trim().toLowerCase();
      const set = new Set(getPrefs().agyCollapsedDepts || []);
      if (set.has(id)) set.delete(id); else set.add(id);
      setPrefs({ agyCollapsedDepts: [...set] });
      pushState();
      return { ok: true, collapsedDepts: getPrefs().agyCollapsedDepts };
    }
    if (action === "agy-left-width") {
      sessionPaneOverrides.rail = "open";
      return setPrefs({ agyLeftWidth: agyShell.clampLeftWidth(arg), railCollapsed: false }) && relayout();
    }
    if (action === "agy-dock") return runAgyDockAction(arg);
    if (action === "agy-companion") return runAgyCompanionAction(arg);
    if (action === "agy-context-toggle") {
      const next = getPrefs().agyContextPushEnabled === false;
      setPrefs({ agyContextPushEnabled: next });
      if (next && tabs.active != null) scheduleContextPush(tabs.active);
      pushState();
      return { ok: true, enabled: next };
    }
    if (action === "agy-popover") {
      const want = arg === true || arg === "true";
      if (want !== agyPopoverOpen) {
        agyPopoverOpen = want;
        layout();
      }
      return { ok: true, open: agyPopoverOpen };
    }
    if (action === "agy-obscura") {
      const view = activeView();
      const curUrl = view ? view.webContents.getURL() : "";
      if (engineBridges.obscura && policy.isNavigable(curUrl)) {
        return engineBridges.obscura.call("browser_navigate", { url: curUrl });
      }
      return runBrowserAction("inprivate", policy.isNavigable(curUrl) ? curUrl : undefined)
        ? { ok: true, mode: "inprivate" }
        : { ok: false, error: "could not open stealth tab" };
    }
    if (action === "section") {
      const name = String(arg || "");
      const folded = new Set(getPrefs().collapsedSections);
      if (folded.has(name)) folded.delete(name); else folded.add(name);
      return setPrefs({ collapsedSections: [...folded] }) && relayout();
    }
    // The five law's own controls: un-fold ONE section's "+N more", or reveal the
    // non-primary destinations behind "More destinations".
    if (action === "section-all") {
      const name = String(arg || "");
      const open = new Set(getPrefs().expandedSections);
      if (open.has(name)) open.delete(name); else open.add(name);
      return setPrefs({ expandedSections: [...open] }) && relayout();
    }
    if (action === "sections-all") {
      const on = arg == null ? !getPrefs().railAllSections : Boolean(arg);
      return setPrefs({ railAllSections: on }) && relayout();
    }
    if (action === "reset-layout") return resetLayout();
    // The terminal dock: on/off for good, open/closed, and a drag of its top edge.
    if (action === "dock-on") {
      if (!arg && paneDetached("dock")) attachPane("dock");
      setPrefs({ dock: Boolean(arg) });
      if (arg) ensureDock();
      else if (alive(dockView)) placeView(dockView, false, null);
      return relayout();
    }
    if (action === "dock") return setDockOpen(arg == null ? undefined : Boolean(arg));
    if (action === "dock-drag") {
      const bounds = win.getContentBounds();
      setPrefs(rail.dockHeightFromDrag(Number(arg), { height: bounds.height,
        taskbarHeight: stripShown() ? rail.TASKBAR_HEIGHT : 0, side: getPrefs().desk.panes.dock.side, top: chromeHeight() }));
      sendDockState();
      return relayout();
    }
    // A gutter drag: "drag" true/false brackets it, "rail-width"/"panel-width" carry the size.
    if (action === "drag") {
      dragging = Boolean(arg);
      return relayout();
    }
    if (action === "rail-width") {
      sessionPaneOverrides.rail = "open";
      return setPrefs({ railWidth: Number(arg), railCollapsed: false }) && relayout();
    }
    if (action === "panel-width") {
      sessionPaneOverrides.panel = "open";
      return setPrefs({ panelWidth: Number(arg), panelCollapsed: false }) && relayout();
    }
    if (action === "page") {
      // Main may send a door somewhere else (space-home.cjs: Inbox/Fleet -> BeadSpace
      // when overlay.spaceHome is on). null = the pane itself, exactly as before.
      const home = typeof internalConfig.homeFor === "function" ? internalConfig.homeFor(String(arg || "")) : null;
      if (home && openInternalUrl(home)) return { ok: true };
      const ok = openInternal(String(arg || ""), null);
      return ok ? { ok: true } : { ok: false, error: `no Aither page called ${arg}` };
    }
    if (action === "command") {
      if (!rail.railMayRun(arg)) return { ok: false, error: "the rail cannot run that" };
      if (!shellHost) return { ok: false, error: "the desk is still starting" };
      shellHost.run(String(arg));
      setTimeout(() => { layout(); pushState(); }, 150);
      return { ok: true };
    }
    if (action === "online") return openAgentApp(String(arg || ""));
    // "<id>:<mode>" -- the rail row's mode chip (launch-modes.cjs). Persisted per app.
    if (action === "launch-mode") {
      const want = launchModes.parseModeArg(arg);
      if (!want || !rail.isAgentApp(want.id)) return { ok: false, error: "not an app launch mode" };
      setPrefs({ launchModes: launchModes.withMode(getPrefs().launchModes, want.id, want.mode) });
      pushState();
      return { ok: true, mode: want.mode };
    }
    if (action === "workspace") return openWorkspacePage(String(arg || ""));
    if (action === "local") {
      // The owner's loopback tools (Grafana, Prometheus): owner-only, fixed URLs.
      if (!hostOwner() || !rail.isOwnerLocal(arg)) return { ok: false, error: "not available" };
      const opened = openTab("you", String(arg));
      return opened.ok ? { ok: true } : { ok: false, error: opened.error };
    }
    if (action === "browser") {
      if (arg === "awconnect") return openAwconnect();
      if (arg === "forge") return openForge();
      if (arg === "read-aloud") return readAloud();
      if (arg === "rooms") return setRoomsOpen(undefined);
      return { ok: false, error: "unknown browser action" };
    }
    if (action === "menu") {
      if (!shellHost) return { ok: false, error: "the desk is still starting" };
      shellHost.popupMenu(win);
      return { ok: true };
    }
    // The layout document (desk-layout.cjs): edit mode, sides, detach, presets, the
    // rail's arrangement, layer order, export/import. Every one is also a palette
    // command (layoutCommand) -- no capability is gesture-only.
    const layoutVerdict = layoutAction(action, arg);
    if (layoutVerdict) return layoutVerdict;
    return { ok: false, error: "unknown rail action" };
  });
  // A tab's right-click: Activate, Duplicate, Pin/Unpin, Split, Pop out, Bulk close, Reopen closed.
  ipcMain.handle("desk:browser-tab-menu", (event, id) => (fromChrome(event) ? tabMenu(Number(id)) : { ok: false }));
  // The all-tabs button beside +: the way to any tab once the strip scrolls.
  ipcMain.handle("desk:browser-tabs-menu", (event) => (fromChrome(event) ? tabsMenu() : { ok: false }));
  ipcMain.handle("desk:browser-tab-reorder", (event, id, targetId, position) =>
    (fromChrome(event) ? reorderTab(Number(id), Number(targetId), String(position || "before")) : { ok: false }));
  ipcMain.handle("desk:browser-tab-pin", (event, id, pinned) =>
    (fromChrome(event) ? pinTab(Number(id), Boolean(pinned)) : { ok: false }));
  ipcMain.handle("desk:browser-tab-duplicate", (event, id) =>
    (fromChrome(event) ? duplicateTab(Number(id)) : { ok: false }));
  ipcMain.handle("desk:browser-tab-close-bulk", (event, kind, anchorId) =>
    (fromChrome(event) ? closeTabsBulk(String(kind || ""), anchorId == null ? null : Number(anchorId)) : { ok: false }));
  ipcMain.handle("desk:browser-tab-reopen-closed", (event, index) =>
    (fromChrome(event) ? reopenClosedTab(Number(index) || 0) : { ok: false }));
  ipcMain.handle("desk:browser-tab-manager", (event, open) => {
    if (!fromChrome(event)) return { ok: false };
    const want = open === true || open === "true";
    if (want !== tabManagerOpen) {
      tabManagerOpen = want;
      layout();
    }
    return { ok: true, open: tabManagerOpen };
  });
  // The stage switcher left of the strip (browser-stages.cjs): switch / create / rename /
  // move / delete / assign workspace. Only the browser's own chrome, like the strip.
  ipcMain.handle("desk:browser-stage", (event, action, arg) => {
    if (!fromChrome(event)) return { ok: false, error: "not the browser's own chrome" };
    const verdict = stageAction(String(action || ""), arg);
    return verdict || { ok: false, error: "unknown stage action" };
  });
  // "+": a new tab, or a terminal brought INTO the container (dock-in slice 2).
  ipcMain.handle("desk:browser-newtab-menu", (event) => (fromChrome(event) ? newTabMenu() : { ok: false }));
  ipcMain.handle("desk:browser-terminal-picker", (event) => (fromChrome(event) ? bringInMenu() : { ok: false }));
  // A folder/file dropped on the tab strip (chrome) or the split pane (its own page).
  ipcMain.handle("desk:browser-drop", (event, payload) =>
    (fromChrome(event) || fromSplitPane(event) ? dockDrop(payload) : { ok: false, error: "not a drop target of this window" }));
  // aither://canvas: its boards, widgets and live app cards (browser-canvas.cjs).
  getCanvas().wire(ipcMain);
  ipcMain.handle("desk:browser-navigate", async (event, input) => {
    if (!fromChrome(event)) return { ok: false, reason: "not the browser toolbar" };
    // The OWNER typing aither://<pane> into the address bar opens that console page.
    // Only here: sanitizeUrl (what agents and links pass through) still refuses it.
    const typed = typeof input === "string" ? input.trim() : "";
    const a30Query = agyShell.parseA30OmniboxQuery(typed);
    if (a30Query) {
      const a30Url = agyShell.buildA30SearchUrl(a30Query);
      const view = activeView();
      const active = tabs.get(tabs.active);
      if (view && (!active || internal.navigationVerdict(active.kind, a30Url) === "allow")) {
        void loadInView(view, a30Url).catch(() => {});
        return { ok: true, url: a30Url };
      }
      const opened = openTab("you", a30Url);
      return opened.ok ? { ok: true, url: a30Url, tab: opened.id } : { ok: false, reason: opened.error };
    }
    const page = internal.parseInternalUrl(typed);
    if (page) {
      // A deep link (aither://space/?at=<id>) keeps its validated keys; nothing else rides.
      const link = internal.deepLinkOf(page);
      return openInternal(page.paneId, link) ? { ok: true, url: internal.internalUrl(page.paneId, link) }
        : { ok: false, reason: `no Aither page called ${page.paneId}` };
    }
    const verdict = policy.sanitizeUrl(input);
    // Plain words are a search (aither://search), not an error: "not a web address"
    // was all the address bar said to "best local llm" (owner, 2026-10-04).
    if (!verdict.ok && rail.isSearchText(typed)) {
      return openSearch(typed) ? { ok: true, url: "aither://search/" } : { ok: false, reason: "search is not available" };
    }
    const view = activeView();
    if (!verdict.ok || !view) return verdict.ok ? { ok: false, reason: "browser closed" } : verdict;
    // A console page or a signed-in hosted tab never turns into an arbitrary web
    // page: the address opens in a new web tab instead.
    const active = tabs.get(tabs.active);
    if (active && internal.navigationVerdict(active.kind, verdict.url) !== "allow") {
      const opened = openTab("you", verdict.url);
      return opened.ok ? { ok: true, url: verdict.url, tab: opened.id } : { ok: false, reason: opened.error };
    }
    void loadInView(view, verdict.url).catch(() => {});
    return { ok: true, url: verdict.url };
  });
  // Tabs: the OWNER's strip. They may show or close any tab; a new one is theirs.
  ipcMain.handle("desk:browser-tab-new", (event) => {
    if (!fromChrome(event)) return { ok: false, reason: "not the browser toolbar" };
    const opened = openTab("you", homeUrl());
    return opened.ok ? { ok: true, id: opened.id } : opened;
  });
  // History + bookmarks: the OWNER's toolbar only. No agent tool reads them.
  ipcMain.handle("desk:browser-suggest", (event, text) => {
    if (!fromChrome(event)) return [];
    const q = typeof text === "string" ? text.slice(0, 200) : "";
    // The console's pages first ("settings", "aither://fle"), then bookmarks and history.
    const pages = internal.suggestInternal(q).slice(0, 4);
    return [...pages, ...getLibrary().suggest(q, Math.max(0, 8 - pages.length))];
  });
  ipcMain.handle("desk:browser-bookmark", (event) => {
    const view = activeView();
    if (!fromChrome(event) || !view) return { ok: false };
    const on = getLibrary().toggleBookmark(view.webContents.getURL(), view.webContents.getTitle());
    touchSync();
    pushState();
    libraryChanged();
    return { ok: true, bookmarked: on };
  });
  // The bookmarks bar: a bookmark opens only when it IS one; a folder's menu is drawn here.
  ipcMain.handle("desk:browser-bookmark-open", (event, url) => (fromChrome(event) ? openBookmark(String(url || "")) : { ok: false }));
  ipcMain.handle("desk:browser-bookmark-folder", (event, name) => (fromChrome(event) ? bookmarkFolderMenu(String(name || "")) : { ok: false }));
  // The library pages (aither://history, bookmarks, downloads, permissions, clear-data).
  libraryPages.setLibraryHost(libraryHost);
  libraryPages.ensureLibraryIpc();
  // Edge parity: the ⋯ menu, the key icon, a notice's buttons, find on page, zoom badge.
  ipcMain.handle("desk:browser-menu", (event) => (fromChrome(event) ? browserMenu() : { ok: false }));
  ipcMain.handle("desk:browser-passwords", (event) => (fromChrome(event) ? passwordMenu() : { ok: false }));
  ipcMain.handle("desk:browser-shield", (event) => (fromChrome(event) ? shieldMenu() : { ok: false }));
  ipcMain.handle("desk:browser-notice", (event, action) => (fromChrome(event) ? noticeAction(String(action || "")) : { ok: false }));
  ipcMain.on("desk:browser-find", (event, text, forward) => {
    const wc = pageWc(tabs.active);
    if (!fromChrome(event) || !wc) return;
    const q = typeof text === "string" ? text.slice(0, 500) : "";
    const prev = findResults.get(tabs.active) || {};
    if (!q) { wc.stopFindInPage("clearSelection"); findResults.delete(tabs.active); pushState(); return; }
    findResults.set(tabs.active, { text: q, matches: prev.text === q ? prev.matches : 0, active: prev.text === q ? prev.active : 0 });
    wc.findInPage(q, { forward: forward !== false, findNext: prev.text === q });
  });
  ipcMain.on("desk:browser-find-stop", (event) => {
    const wc = pageWc(tabs.active);
    if (!fromChrome(event) || !wc) return;
    wc.stopFindInPage("keepSelection");
    findResults.delete(tabs.active);
    pushState();
    wc.focus();
  });
  ipcMain.on("desk:browser-action", (event, action) => {
    if (fromChrome(event)) runBrowserAction(String(action || ""), null, tabs.active);
  });
  // The Connect panel: what the owner has selected, an agent task, and "Open in Chrome".
  // Notes and memory about the page on screen (knowledge-client.cjs). The PANEL asks;
  // main supplies the page's title and address and the owner's selection itself.
  ipcMain.handle("desk:browser-knowledge", async (event, action, args) => {
    if (!fromPanel(event)) return { ok: false, error: "not the side panel" };
    const view = activeView();
    const page = view ? { title: view.webContents.getTitle(), url: view.webContents.getURL() } : { title: "", url: "" };
    const kc = knowledgeClient();
    const comment = String((args && args.comment) || "");
    if (action === "related") return kc.related(page);
    if (action !== "save" && action !== "remember") return { ok: false, error: "unknown notes action" };
    const sel = await runInPage("selection", {}, "owner").catch(() => ({ text: "" }));
    const selection = String((sel && sel.text) || "");
    if (action === "save") return kc.savePage({ ...page, selection, comment });
    return kc.rememberText({ text: [selection, comment].filter(Boolean).join("\n\n"), ...page });
  });
  ipcMain.handle("desk:browser-selection", async (event) => {
    if (!fromPanel(event)) return { ok: false, text: "" };
    return runInPage("selection", {}, "owner").catch(() => ({ ok: false, text: "" }));
  });
  ipcMain.handle("desk:browser-task", async (event, instruction) => {
    if (!fromPanel(event)) return { ok: false, reply: "not the browser panel" };
    if (typeof askAgent !== "function") return { ok: false, reply: "The desk's agent is not wired to this window." };
    const text = typeof instruction === "string" ? instruction.trim() : "";
    if (!text) return { ok: false, reply: "Say what the agent should do." };
    const view = activeView();
    if (!view) return { ok: false, reply: "No tab is open." };
    const prompt = policy.buildTaskPrompt({ url: view.webContents.getURL(), title: view.webContents.getTitle(), instruction: text });
    try {
      const result = await askAgent(prompt);
      return { ok: result?.ok !== false, reply: String(result?.reply || "") };
    } catch (error) {
      return { ok: false, reply: String(error?.message || error) };
    }
  });
  ipcMain.handle("desk:browser-open-external", async (event) => {
    if (!fromPanel(event)) return { ok: false };
    const view = activeView();
    const url = view ? view.webContents.getURL() : "";
    if (!policy.isNavigable(url)) return { ok: false, error: "only http(s) pages open in Chromium" };
    return launchExternalChromium(url);
  });
  ipcMain.handle("desk:browser-open-obscura", async (event) => {
    if (!fromPanel(event)) return { ok: false };
    if (!engineBridges.obscura) return { ok: false, error: "Obscura bridge unavailable" };
    const view = activeView();
    const url = view ? view.webContents.getURL() : "";
    if (!policy.isNavigable(url)) return { ok: false, error: "open an http(s) page first" };
    return engineBridges.obscura.call("browser_navigate", { url });
  });
  ipcMain.handle("desk:browser-open-chuzz", async (event) => {
    if (!fromPanel(event)) return { ok: false };
    if (!engineBridges.chuzz) return { ok: false, error: "Chuzz bridge unavailable" };
    const view = activeView();
    const url = view ? view.webContents.getURL() : "";
    return engineBridges.chuzz.openUrl(policy.isNavigable(url) ? url : "");
  });
  ipcMain.handle("desk:browser-open-proton", async (event, service) => {
    if (!fromPanel(event)) return { ok: false };
    const targetUrl = engineBridges.proton
      ? engineBridges.proton.serviceUrl(service)
      : "https://mail.proton.me";
    const opened = openTab("you", targetUrl, { activate: true });
    return opened && opened.ok ? { ok: true, url: targetUrl } : { ok: false, error: (opened && opened.error) || "could not open Proton" };
  });
  ipcMain.handle("desk:browser-open-copilot", async (event) => {
    if (!fromPanel(event)) return { ok: false };
    const res = await triggerDesktopCopilotRail();
    if (res && res.ok) setRailsState({ panelCollapsed: true });
    return res;
  });
  ipcMain.handle("desk:browser-import-chromium", async (event, opts) => {
    if (!fromPanel(event)) return { ok: false };
    return importFromChromiumProfile(opts && typeof opts === "object" ? opts : {});
  });
  // Native awcopilot panel bridge (connect-panel-preload.cjs -> window.chrome.tabs / scripting / identity)
  ipcMain.handle("desk:copilot-tabs-query", (event, queryInfo) => {
    if (!fromPanel(event)) return [];
    const host = require("./copilot-panel-host.cjs");
    const list = tabs ? tabs.tabs.map((t) => {
      const v = viewOf(t.id);
      return {
        id: t.id,
        active: t.id === tabs.active,
        pinned: Boolean(t.pinned),
        url: alive(v) ? (v.webContents.getURL() || "") : "",
        title: alive(v) ? (v.webContents.getTitle() || t.label || "") : (t.label || ""),
        loading: alive(v) ? Boolean(v.webContents.isLoading()) : false,
      };
    }) : [];
    return host.formatChromeTabs(list, { activeOnly: Boolean(queryInfo && queryInfo.active) });
  });
  ipcMain.handle("desk:copilot-tab-create", (event, opts) => {
    if (!fromPanel(event)) return { ok: false };
    const raw = String((opts && opts.url) || "").trim();
    if (!policy.isNavigable(raw)) return { ok: false, error: "only http(s) URLs may open in a tab" };
    const opened = openTab("you", raw, { activate: !(opts && opts.active === false) });
    return opened && opened.ok ? { id: opened.id, url: raw, active: true, windowId: 1 } : { ok: false };
  });
  ipcMain.handle("desk:copilot-read-tab", async (event, tabId) => {
    if (!fromPanel(event)) return { ok: false, reason: "not the browser panel" };
    const id = tabId != null && Number.isFinite(Number(tabId)) ? Number(tabId) : (tabs ? tabs.active : null);
    const view = id != null ? viewOf(id) : activeView();
    if (!alive(view)) return { ok: false, reason: "no active tab" };
    const url = view.webContents.getURL() || "";
    const title = view.webContents.getTitle() || "";
    if (!policy.isNavigable(url)) return { ok: true, url, title, text: "", selection: "" };
    try {
      const readCode = `(() => {
        const sel = String(window.getSelection ? window.getSelection() : "").trim().slice(0, 8000);
        const raw = document.body ? String(document.body.innerText || "") : "";
        const text = raw.replace(/\\n{3,}/g, "\\n\\n").trim().slice(0, 24000);
        return { ok: true, url: location.href, title: document.title || "", text, selection: sel };
      })()`;
      const result = await view.webContents.executeJavaScriptInIsolatedWorld(ISOLATED_WORLD_ID, [{ code: readCode }], false);
      return result && typeof result === "object" ? result : { ok: true, url, title, text: "", selection: "" };
    } catch (err) {
      return { ok: false, reason: String((err && err.message) || err) };
    }
  });
  ipcMain.handle("desk:copilot-capture-tab", async (event) => {
    if (!fromPanel(event)) return null;
    const view = activeView();
    if (!alive(view)) return null;
    try {
      const img = await view.webContents.capturePage();
      if (!img || img.isEmpty()) return null;
      return img.toDataURL();
    } catch {
      return null;
    }
  });
  ipcMain.handle("desk:copilot-desk-session", async (event) => {
    if (!fromPanel(event)) return {};
    try {
      const tok = await onlineToken();
      const { harnessToken } = require("./sessions-client.cjs");
      return {
        authenticated: Boolean(tok),
        token: tok || "",
        harness_token: typeof harnessToken === "function" ? (harnessToken() || "") : "",
      };
    } catch {
      return {};
    }
  });
  // Downloads: the panel shows the shelf; "Show" opens only a FINISHED file's folder.
  ipcMain.on("desk:browser-downloads-clear", (event) => {
    if (!fromPanel(event)) return;
    downloads.clearFinished();
    pushState();
  });
  ipcMain.on("desk:browser-download-show", (event, id) => {
    if (!fromPanel(event)) return;
    const row = downloads.get(Number(id));
    if (row && row.state === "completed" && row.path) electron().shell.showItemInFolder(row.path);
  });
  ipcMain.handle("desk:browser-tab-share", (event, id, on) => (fromChrome(event) ? shareTab(Number(id), Boolean(on)) : { ok: false }));
  // BROWSER-M3: "Let the agent use my sign-in" on the site on screen, and the
  // revoke list's rows (a bare host, no page). Only the browser's own chrome asks.
  ipcMain.handle("desk:browser-agent-signin", (event, url, on) => (fromChrome(event)
    ? agentSignIn(String(url ?? ""), Boolean(on)) : { ok: false, error: "not the browser's own chrome" }));
  ipcMain.on("desk:browser-tab-activate", (event, id) => {
    if (fromChrome(event)) showTab(Number(id));
  });
  ipcMain.on("desk:browser-tab-close", (event, id) => {
    if (fromChrome(event)) closeTab(Number(id), "you");
  });
  ipcMain.on("desk:browser-nav", (event, verb) => {
    const view = activeView();
    if (!fromChrome(event) || !view) return;
    const wc = view.webContents;
    const history = wc.navigationHistory;
    if (verb === "back" && history.canGoBack()) history.goBack();
    else if (verb === "forward" && history.canGoForward()) history.goForward();
    else if (verb === "reload") wc.reload();
    else if (verb === "stop") wc.stop();
  });
  ipcMain.on("desk:browser-takeover", (event) => {
    if (fromChrome(event)) gate.takeOver();
  });
  ipcMain.on("desk:browser-handback", (event) => {
    if (fromChrome(event)) gate.handBack();
  });
  // The Agents tab: live sessions, the open cards and the room, read-only except for
  // answering a card with one of its OWN options through main's answer path.
  ipcMain.handle("desk:browser-agents", async (event) => {
    if (!fromPanel(event)) return null;
    if (!agentsHost) return agentsPanel.unavailableView("the desk has not wired the Agents tab");
    try {
      return await agentsHost.view();
    } catch (error) {
      return agentsPanel.unavailableView(String(error?.message || error));
    }
  });
  ipcMain.handle("desk:browser-agents-answer", async (event, id, choice) => {
    if (!fromPanel(event)) return { ok: false, error: "not the browser panel" };
    if (!agentsHost) return { ok: false, error: "the desk has not wired the Agents tab" };
    const verdict = agentsHost.check(id, choice);
    if (!verdict.ok) return verdict;
    try {
      return await agentsHost.answer(id, choice, win && !win.isDestroyed() ? win : null);
    } catch (error) {
      return { ok: false, error: String(error?.message || error) };
    }
  });
  ipcMain.handle("desk:browser-ask", async (event, question, extra) => {
    if (!fromPanel(event)) return { ok: false, reply: "not the browser panel" };
    return askAboutPage(question, extra);
  });
}

/**
 * Ask about the page on screen: the panel's chat, and the owner's VOICE while the browser
 * has focus (main desk:voice-heard -> voiceAsk). The OWNER's read of the page, their notes
 * and memories as graph-RAG context, one agent answer.
 */
async function askAboutPage(question, extra) {
  if (typeof askAgent !== "function") return { ok: false, reply: "The desk's agent is not wired to this window." };
  // The OWNER's read: not an agent tool call, so it does not pass the gate.
  const page = await runInPage("read", {}, "owner").catch((error) => ({ ok: false, error: String(error.message || error) }));
  if (!page || page.ok === false) return { ok: false, reply: `Could not read the page: ${page && page.error}` };
  const opts = extra && typeof extra === "object" ? extra : {};
  // Graph RAG, the owner's half: their notes and memories that match this page ride
  // along (knowledge-client related()), bounded so a slow memory never stalls an answer.
  const related = await Promise.race([
    knowledgeClient().related({ title: page.title, url: page.url }).catch(() => null),
    new Promise((resolve) => setTimeout(() => resolve(null), 4000)),
  ]);
  const knowledge = related ? [
    ...(related.notes || []).map((n) => ({ kind: "note", text: `${n.title}: ${n.snippet}` })),
    ...(related.memories || []).map((m) => ({ kind: "memory", text: m.text })),
  ] : [];
  const prompt = policy.buildConnectPrompt({
    knowledge,
    url: page.url, title: page.title, text: page.text, question: typeof question === "string" ? question.slice(0, 2000) : "",
    selection: typeof opts.selection === "string" ? opts.selection : "",
    history: Array.isArray(opts.history) ? opts.history : [],
  });
  try {
    const result = await askAgent(prompt);
    const ok = result?.ok !== false;
    const reply = String(result?.reply || "");
    // ONE THREAD: the local brain's answer joins the shared server thread, so awconnect and
    // AitherOS Online see it too. Fire-and-forget: a signed-out desk keeps it local only.
    if (ok && reply) void getDeskThread().persistTurn(question, reply).catch(() => null);
    return { ok, reply };
  } catch (error) {
    return { ok: false, reply: String(error?.message || error) };
  }
}

/** The browser (or a page popped out of it) has focus: the owner's voice is about this page. */
function hasVoiceFocus() {
  if (win && !win.isDestroyed() && win.isFocused()) return true;
  for (const pop of popped.values()) if (pop && !pop.isDestroyed() && pop.isFocused()) return true;
  return false;
}

/** A spoken question about the page: answered by askAboutPage, shown in the panel's chat too. */
async function voiceAsk(said) {
  const question = String(said || "").slice(0, 2000);
  const sendPanel = (payload) => { if (alive(panelView)) panelView.webContents.send("desk:browser-voice", payload); };
  sendPanel({ q: question, a: null });
  const result = await askAboutPage(question, {});
  sendPanel({ q: question, a: result.reply, ok: result.ok });
  return result;
}

/**
 * The tab on screen, for the overlay host (overlay-browser-host.cjs decides what of
 * it AitherOS Online may see). The OWNER's read, so it does not pass the agent gate.
 */
async function screenPage() {
  const view = activeView();
  if (!view) return { page: null, by: null };
  const tab = tabs.get(tabs.active);
  const page = await runInPage("overview", {}, "owner").catch(() => null);
  return { page, by: tab ? tab.by : null };
}

/** main installs the Agents tab's sources + answer path (see agentsHost). */
// ── the layout document: detach, presets, the rail's arrangement, the canvas ──────
// Owner, 2026-11-07: "resize and detach/reattach, reorganize and rearrange, and have
// access to a canvas for pinning apps and widgets." The pure rules live in
// desk-layout.cjs and canvas-model.cjs; this block is the electron half.

/** The view a detachable pane is. */
function paneView(pane) {
  return pane === "panel" ? panelView : pane === "dock" ? dockView : pane === "taskbar" ? taskbarView : null;
}

/** Ask the pane windows (the oracle) and fold the answer into paneSurfaces. */
function observePanes() {
  const observed = {};
  for (const pane of deskLayout.DETACHABLE) {
    const w = paneWindows.get(pane);
    observed[pane] = Boolean(w && !w.isDestroyed());
  }
  return paneSurfaces.reconcile(observed);
}

/** Default size of a pane's own window, before the owner moves it. */
const PANE_WINDOW_SIZE = Object.freeze({
  panel: { width: 420, height: 760 }, dock: { width: 960, height: 380 }, taskbar: { width: 960, height: 120 },
});

/** Compute target bounds for a detached Assistant panel ("edge" pinned right strip vs "float" inset window). */
function computePanelModeBounds(mode, workArea, savedBounds, fallback, { fromEdge = false, areas = null } = {}) {
  const wa = workArea && Number(workArea.width) > 0 && Number(workArea.height) > 0
    ? {
        x: Math.round(Number(workArea.x) || 0),
        y: Math.round(Number(workArea.y) || 0),
        width: Math.round(Number(workArea.width)),
        height: Math.round(Number(workArea.height)),
      }
    : { x: 0, y: 0, width: 1920, height: 1080 };
  if (mode === "edge") {
    const width = Math.max(360, Math.min(440, Math.round(wa.width / 4)));
    const height = Math.max(480, wa.height);
    return { x: wa.x + Math.max(0, wa.width - width), y: wa.y, width, height };
  }
  const fw = Math.max(400, Math.min(460, Math.round(wa.width / 4)));
  const fh = Math.max(560, Math.min(860, Math.round(wa.height * 0.76)));
  const inset = {
    x: wa.x + Math.max(24, wa.width - fw - 48),
    y: wa.y + Math.max(24, Math.round((wa.height - fh) / 2)),
    width: fw,
    height: fh,
  };
  if (fromEdge) return inset;
  const candidateAreas = Array.isArray(areas) && areas.length ? areas : [wa];
  return deskLayout.fitBounds(savedBounds, candidateAreas, fallback || inset);
}

const ASSISTANT_PANEL_WINDOW_TITLE = "Assistant panel — Aither";

/**
 * On Linux/Hyprland, `setVisibleOnAllWorkspaces(true)` turns a detached panel into a
 * `pin=True` inescapable wall across every desktop/app. Only allow all-workspace pinning
 * on non-Linux hosts.
 */
function mayPinDetachedPanelOnAllWorkspaces(platform = process.platform) {
  return platform !== "linux";
}

/**
 * Unpin, clear always-on-top, hide, and hard-destroy a detached pane BrowserWindow so an
 * empty `#0f1218` `about:blank` frame can NEVER survive if `close()` stalls (#511).
 */
function destroyDetachedPaneWindow(w) {
  if (!w || (typeof w.isDestroyed === "function" && w.isDestroyed())) return false;
  try { if (typeof w.setVisibleOnAllWorkspaces === "function") w.setVisibleOnAllWorkspaces(false); } catch { /* ignore */ }
  try { if (typeof w.setAlwaysOnTop === "function") w.setAlwaysOnTop(false); } catch { /* ignore */ }
  try { if (typeof w.hide === "function") w.hide(); } catch { /* ignore */ }
  try {
    if (typeof w.destroy === "function") w.destroy();
    else if (typeof w.close === "function") w.close();
  } catch { /* ignore */ }
  return true;
}

/**
 * Sweep any stray `"Assistant panel — Aither"` BrowserWindows that are not the active
 * tracked `paneWindows.get("panel")` window -> unpin & destroy immediately (#511).
 */
function sweepZombieAssistantPanels({ BrowserWindow: BW = null, keepWindow = paneWindows.get("panel") } = {}) {
  let ctor = BW;
  if (!ctor) {
    try { ctor = electron().BrowserWindow; } catch { return 0; }
  }
  if (!ctor || typeof ctor.getAllWindows !== "function") return 0;
  let swept = 0;
  for (const cand of ctor.getAllWindows()) {
    if (!cand || cand === keepWindow || cand === win) continue;
    if (typeof cand.isDestroyed === "function" && cand.isDestroyed()) continue;
    let title = "";
    try { title = String(cand.getTitle?.() || "").trim(); } catch { /* ignore */ }
    if (title !== ASSISTANT_PANEL_WINDOW_TITLE) continue;
    if (destroyDetachedPaneWindow(cand)) swept += 1;
  }
  return swept;
}

function detachedPaneForSender(sender) {
  if (!sender) return null;
  for (const [pane, w] of paneWindows) {
    if (w && !w.isDestroyed() && w.webContents === sender) return pane;
  }
  return null;
}

function getPanelMode() {
  return paneDetached("panel") ? panelDetachMode : "desk";
}

/**
 * Pop a pane into its own window (put it on any monitor). Same move as a popped-out
 * tab: the VIEW changes window, so the page keeps its state and its IPC sender is
 * still the one main checks. Its bounds are remembered per pane and reused next time
 * -- unless that monitor is gone (desk-layout.fitBounds).
 *
 * For `panel`, accepts `"panel"`, `"panel:float"`, or `"panel:edge"` and ALWAYS renders
 * a visible `Dock back` + `× Close` header bar (`browser-popout-bar.html`) so the user
 * is never trapped in a frameless floating panel. On Linux, never pins across all workspaces.
 */
function detachPane(paneArg, opts = {}) {
  const [pane, rawMode] = String(paneArg || "").trim().toLowerCase().split(":");
  const mode = pane === "panel"
    ? ((rawMode === "edge" || opts.mode === "edge") ? "edge" : "float")
    : "float";
  if (!deskLayout.DETACHABLE.includes(pane)) {
    return { ok: false, error: `${deskLayout.PANE_LABELS[pane] || pane} cannot leave the window (it is the window's own chrome)` };
  }
  if (!win || win.isDestroyed()) return { ok: false, error: "The Aither Browser is not open." };
  if (pane === "dock") { if (!getPrefs().dock) setPrefs({ dock: true }); ensureDock(); }
  if (pane === "taskbar") { if (!getPrefs().taskbar) setPrefs({ taskbar: true }); ensureTaskbar(); }
  if (pane === "panel") {
    sweepZombieAssistantPanels({ keepWindow: paneWindows.get("panel") });
    if (getPrefs().panelCollapsed) setPrefs({ panelCollapsed: false });
  }
  const view = paneView(pane);
  if (!alive(view)) return { ok: false, error: `${deskLayout.PANE_LABELS[pane]} is not running` };
  const { BrowserWindow, screen } = electron();
  const main = win.getBounds();
  const size = PANE_WINDOW_SIZE[pane];
  const fallback = { x: main.x + 80, y: main.y + 80, ...size };
  let areas = [];
  let workArea = null;
  try {
    areas = screen.getAllDisplays().map((d) => d.workArea);
    const disp = typeof screen.getDisplayMatching === "function"
      ? screen.getDisplayMatching(main)
      : (typeof screen.getPrimaryDisplay === "function" ? screen.getPrimaryDisplay() : null);
    workArea = (disp && disp.workArea) || areas[0] || null;
  } catch { /* no screen yet */ }
  const saved = getPrefs().desk.detached[pane];

  const existing = paneWindows.get(pane);
  if (existing && !existing.isDestroyed()) {
    if (pane === "panel") {
      const prevMode = panelDetachMode;
      if (mode === "edge") {
        if (prevMode === "float") {
          setPrefs({ desk: deskLayout.withDetached(getPrefs().desk, pane, { bounds: existing.getBounds(), open: true }) });
        }
        existing.setBounds(computePanelModeBounds("edge", workArea, null, fallback, { areas }));
        try { existing.setAlwaysOnTop(true, "floating"); } catch { /* platform optional */ }
        if (mayPinDetachedPanelOnAllWorkspaces()) {
          try { existing.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true }); } catch { /* platform optional */ }
        } else {
          try { existing.setVisibleOnAllWorkspaces(false); } catch { /* platform optional */ }
        }
        panelDetachMode = "edge";
      } else {
        try { existing.setAlwaysOnTop(false); } catch { /* platform optional */ }
        try { existing.setVisibleOnAllWorkspaces(false); } catch { /* platform optional */ }
        if (prevMode === "edge") {
          existing.setBounds(computePanelModeBounds("float", workArea, saved && saved.bounds, fallback, { fromEdge: true, areas }));
        }
        panelDetachMode = "float";
      }
    }
    existing.show();
    existing.focus();
    return { ok: true, ...(pane === "panel" ? { mode: panelDetachMode } : {}) };
  }

  const bounds = pane === "panel"
    ? computePanelModeBounds(mode, workArea, saved && saved.bounds, fallback, { areas })
    : deskLayout.fitBounds(saved && saved.bounds, areas, fallback);
  const usePopoutBar = pane === "panel";
  const w = new BrowserWindow({
    ...bounds,
    minWidth: pane === "panel" ? 360 : 240,
    minHeight: pane === "panel" ? 480 : 100,
    title: `${deskLayout.PANE_LABELS[pane]} — Aither`,
    alwaysOnTop: pane === "panel" && mode === "edge",
    autoHideMenuBar: true, backgroundColor: "#0f1218",
    webPreferences: {
      ...(usePopoutBar ? { preload: path.join(__dirname, "browser-popout-preload.cjs") } : {}),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  if (pane === "panel" && mode === "edge") {
    try { w.setAlwaysOnTop(true, "floating"); } catch { /* platform optional */ }
    if (mayPinDetachedPanelOnAllWorkspaces()) {
      try { w.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true }); } catch { /* platform optional */ }
    } else {
      try { w.setVisibleOnAllWorkspaces(false); } catch { /* platform optional */ }
    }
  }
  if (usePopoutBar) {
    w.loadFile(path.join(__dirname, "browser-popout-bar.html")).catch(() => {});
    w.webContents.once("did-finish-load", () => {
      try { if (!w.isDestroyed()) w.webContents.send("desk:browser-popout-title", "awcopilot — Assistant panel"); } catch { /* ignore */ }
    });
  } else {
    w.loadURL("about:blank").catch(() => {});
  }
  try { win.contentView.removeChildView(view); } catch { /* not a child */ }
  w.contentView.addChildView(view);
  let saveTimer = null;
  const remember = () => {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      if (w.isDestroyed()) return;
      if (pane === "panel" && panelDetachMode === "edge") return;
      setPrefs({ desk: deskLayout.withDetached(getPrefs().desk, pane, { bounds: w.getBounds() }) });
    }, 300);
  };
  attachChildWindowResizer(w, view, { onResize: remember, topInset: usePopoutBar ? POPOUT_BAR_HEIGHT : 0 });
  w.on("move", remember);
  // Closed from its own title bar: the pane comes home (the window is the oracle).
  w.on("closed", () => { clearTimeout(saveTimer); attachPane(pane, { closing: true }); });
  paneWindows.set(pane, w);
  if (pane === "panel") panelDetachMode = mode;
  setPrefs({
    desk: deskLayout.withDetached(
      getPrefs().desk,
      pane,
      pane === "panel" && mode === "edge"
        ? { open: true }
        : { bounds: w.getBounds(), open: true },
    ),
  });
  observePanes();
  layout();
  pushState();
  return { ok: true, ...(pane === "panel" ? { mode: panelDetachMode } : {}) };
}

/** Bring a detached pane back into the browser and hard-destroy its detached window (#511). */
function attachPane(pane) {
  if (!deskLayout.DETACHABLE.includes(pane)) return { ok: false, error: `${pane} is not a detachable pane` };
  if (pane === "panel") panelDetachMode = "desk";
  const w = paneWindows.get(pane);
  paneWindows.delete(pane);
  const view = paneView(pane);
  if (w && !w.isDestroyed() && alive(view)) {
    try { w.contentView.removeChildView(view); } catch { /* already gone */ }
  }
  if (pane === "panel") {
    sweepZombieAssistantPanels({ keepWindow: null });
  }
  if (alive(view) && win && !win.isDestroyed() && !closingBrowser) {
    forgetPlacement(view);
    win.contentView.addChildView(view);
    // The taskbar stays on top (its menus open upward over the page).
    if (pane !== "taskbar" && alive(taskbarView) && !paneDetached("taskbar")) win.contentView.addChildView(taskbarView);
  }
  // A browser that is closing keeps "open": non-panel panes come back detached next time.
  if (!closingBrowser) setPrefs({ desk: deskLayout.withDetached(getPrefs().desk, pane, { open: false }) });
  if (w && !w.isDestroyed()) destroyDetachedPaneWindow(w);
  observePanes();
  layout();
  pushState();
  return { ok: true };
}

/** Reset layout: geometry, sides, layer order and the rail's section/row order. Pins, presets and boards stay. */
function resetLayout() {
  for (const pane of deskLayout.DETACHABLE) if (paneDetached(pane)) attachPane(pane);
  const desk = getPrefs().desk;
  const fresh = deskLayout.normalizeDesk({});
  setPrefs({ railWidth: null, panelWidth: null, railCollapsed: false,
    panelCollapsed: false, uiDensity: "auto", taskbar: true, collapsedSections: [], expandedSections: [], railAllSections: false,
    dock: true, dockOpen: false, dockHeight: null,
    desk: { ...desk, panes: fresh.panes, layerOrder: fresh.layerOrder, activePreset: null,
      rail: { ...fresh.rail, pinned: desk.rail.pinned } } });
  ensureDock();
  ensureTaskbar();
  layout();
  pushState();
  return { ok: true };
}

/** A structured argument from the chrome page (the preload stringifies everything). */
function parseArg(arg) {
  if (arg && typeof arg === "object") return arg;
  try { return JSON.parse(String(arg || "")); } catch { return null; }
}

/** Apply a prefs patch from desk-layout and re-lay the window. */
function applyPatch(result) {
  if (!result || !result.ok) return result || { ok: false, error: "refused" };
  setPrefs(result.patch);
  if (getPrefs().dock) ensureDock();
  if (getPrefs().taskbar) ensureTaskbar();
  if (canvasHost && result.patch.desk && result.patch.desk.boards) canvasHost.broadcast();
  layout();
  pushState();
  sendDockState();
  return { ok: true };
}

/** One edit of the rail's arrangement (desk-layout.editRail), judged against what is on screen. */
function railEdit(op) {
  const result = deskLayout.editRail(getPrefs().desk.rail, op, arrangedSections());
  if (!result.ok) return result;
  setPrefs({ desk: { ...getPrefs().desk, rail: result.custom } });
  layout();
  pushState();
  return { ok: true };
}

/** Every rail row as the owner sees it now, flat, with the section it shows in. */
function railRows() {
  const out = [];
  for (const sec of arrangedSections()) for (const row of sec.rows) out.push({ row, section: sec.name });
  return out;
}

/** A row's address, for "Pin to canvas" (null: a command row opens nothing to pin). */
function rowUrl(row) {
  if (!row) return null;
  try {
    if (row.kind === "page") return internal.internalUrl(internal.paneById(row.id), null);
    if (row.kind === "workspace") return new URL(row.id, internal.onlineUrl()).href;
    if (row.kind === "local") return String(row.id);
    if (row.kind === "online") { const placed = placeOnlineApp(row.id, "tab"); return launchModes.appUrl(placed.base, row.id, placed.mode); }
  } catch { /* not addressable */ }
  return null;
}

/** A rail row's right-click: pin / remove / move, and Pin to canvas. Keyboard: the context-menu key. */
function rowMenu(key) {
  if (!win || win.isDestroyed()) return { ok: false };
  const { Menu } = electron();
  const all = railRows();
  const hit = all.find((x) => deskLayout.railRowKey(x.row) === key);
  if (!hit) return { ok: false, error: "that row is not on the rail" };
  const custom = getPrefs().desk.rail;
  const pinned = custom.pinned.includes(key);
  const sections = arrangedSections().map((s) => s.name).filter((n) => n !== deskLayout.PINNED_SECTION);
  const url = rowUrl(hit.row);
  const template = [
    pinned ? { label: "Unpin from rail", click: () => railEdit({ op: "unpin", key }) }
      : { label: "Pin to rail", click: () => railEdit({ op: "pin", key }) },
    { label: "Remove from rail", click: () => railEdit({ op: "hide", key }) },
    { type: "separator" },
    { label: "Move up", accelerator: "Alt+Up", click: () => railEdit({ op: "nudge-row", key, by: -1 }) },
    { label: "Move down", accelerator: "Alt+Down", click: () => railEdit({ op: "nudge-row", key, by: 1 }) },
    { label: "Move to section", submenu: sections.filter((n) => n !== hit.section)
      .map((name) => ({ label: name, click: () => railEdit({ op: "move-row", key, section: name, index: 0 }) })) },
    { type: "separator" },
    { label: "Pin to canvas", enabled: Boolean(url), click: () => pinToCanvas(url, hit.row.label) },
  ];
  if (custom.hidden.length) {
    template.push({ type: "separator" },
      { label: `Restore removed rows (${custom.hidden.length})`, click: () => railEdit({ op: "restore" }) });
  }
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true };
}

/** A tab's right-click (also the context-menu key on a focused tab). */
function tabMenu(id) {
  if (!win || win.isDestroyed()) return { ok: false };
  const tab = tabs.get(id);
  const view = viewOf(id);
  if (!tab) return { ok: false, error: "no such tab" };
  const { Menu } = electron();
  const url = view ? view.webContents.getURL() : (discarded.get(id) || {}).url || "";
  const title = view ? view.webContents.getTitle() : "";
  const pinnable = Boolean(canvasModelUrl(url)) && tab.by === "you";
  // "Pin this tab to desktop" is desk-pins-ink's `pins.tab` command (a card on the real
  // desktop); the row is live only once the registry carries it.
  const desktopPin = Boolean(require("./command-registry.cjs").byId("pins.tab")) && Boolean(shellHost);
  const stageFilter = (t) => tabStage(t.id) === activeStageId();
  const leftIds = tabs.closeIdsFor("left", id, { filter: stageFilter });
  const rightIds = tabs.closeIdsFor("right", id, { filter: stageFilter });
  const otherIds = tabs.closeIdsFor("others", id, { filter: stageFilter });
  const allIds = tabs.closeIdsFor("all", id, { filter: stageFilter });
  const hasClosed = closedTabs.list().length > 0;
  const template = [
    tabs.active !== id ? { label: "Activate tab", click: () => showTab(id) } : null,
    { label: "Duplicate tab", click: () => duplicateTab(id) },
    { label: tab.pinned ? "Unpin tab" : "Pin tab", enabled: tab.by === "you" && !tab.key,
      click: () => pinTab(id, !tab.pinned) },
    { type: "separator" },
    { label: "Pin to canvas", enabled: pinnable, click: () => void pinToCanvas(url, title) },
    { label: "Save to AitherOne page", enabled: Boolean(url) && !tab.private,
      click: () => { tabs.activate(id); void runBrowserAction("save-to-page", "", id); } },
    { label: "Pin this tab to desktop", enabled: desktopPin && pinnable,
      click: () => shellHost.run("pins.tab", id) },
    { type: "separator" },
    // Split panes: this tab becomes a pane beside the focused one (a new home tab
    // fills the pane when this tab IS the page on screen). A third pane is the limit.
    { label: "Split right", enabled: !popped.has(id) && (!stage || stage.tabs.length < panes.MAX_PANES),
      click: () => splitTab(id, "right") },
    { label: "Split left", enabled: !popped.has(id) && (!stage || stage.tabs.length < panes.MAX_PANES),
      click: () => splitTab(id, "left") },
    stageHas(id) ? { label: "Close pane", click: () => closePane(stage.tabs.indexOf(id)) } : null,
    stage ? { label: "Unsplit", click: () => unsplitStage() } : null,
    { type: "separator" },
    popped.has(id) ? { label: "Dock back into the browser", click: () => dockTab(id) }
      : { label: "Pop out to new window", click: () => popOutTab(id) },
    { label: `UI Size (${uiDensityMetrics().label})`, submenu: uiDensityMenuItems() },
    { type: "separator" },
    { label: "Close tab", enabled: !tab.pinned, click: () => closeTab(id) },
    { label: "Close tabs to the left", enabled: leftIds.length > 0, click: () => closeTabsBulk("left", id) },
    { label: "Close tabs to the right", enabled: rightIds.length > 0, click: () => closeTabsBulk("right", id) },
    { label: "Close other tabs", enabled: otherIds.length > 0, click: () => closeTabsBulk("others", id) },
    { label: "Close all tabs", enabled: allIds.length > 0, click: () => closeTabsBulk("all", id) },
    { type: "separator" },
    { label: "Reopen last closed tab", accelerator: "CmdOrCtrl+Shift+T", enabled: hasClosed,
      click: () => reopenClosedTab(0) },
  ].filter(Boolean);
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true };
}

/** The all-tabs button beside +: every tab by name, the active one checked (browser-tabs.cjs). */
function tabsMenu() {
  if (!win || win.isDestroyed()) return { ok: false };
  const { Menu } = electron();
  const rows = require("./browser-tabs.cjs").allTabsMenuRows(tabList());
  if (!rows.length) return { ok: false, error: "no tabs" };
  const template = rows.map((row) => ({ label: row.label, type: "checkbox", checked: row.checked, click: () => showTab(row.id) }));
  Menu.buildFromTemplate(template).popup({ window: win });
  return { ok: true };
}

function canvasModelUrl(url) {
  return require("./canvas-model.cjs").appUrl(url);
}

/** "Export layout": the layout model, the owner's presets and boards, as one JSON file. */
async function exportLayout() {
  const { dialog } = electron();
  const doc = deskLayout.exportDoc(getPrefs());
  const pick = await dialog.showSaveDialog(win && !win.isDestroyed() ? win : undefined, {
    title: "Export the browser layout", defaultPath: "aither-layout.json",
    filters: [{ name: "Aither layout", extensions: ["json"] }],
  });
  if (pick.canceled || !pick.filePath) return { ok: false, canceled: true };
  require("node:fs").writeFileSync(pick.filePath, JSON.stringify(doc, null, 2));
  return { ok: true, path: pick.filePath };
}

/** "Import layout": strict (desk-layout.importDoc) -- a bad file says why and changes nothing. */
async function importLayout() {
  const { dialog } = electron();
  const pick = await dialog.showOpenDialog(win && !win.isDestroyed() ? win : undefined, {
    title: "Import a browser layout", properties: ["openFile"],
    filters: [{ name: "Aither layout", extensions: ["json"] }],
  });
  if (pick.canceled || !pick.filePaths || !pick.filePaths[0]) return { ok: false, canceled: true };
  const fs = require("node:fs");
  const file = pick.filePaths[0];
  if (fs.statSync(file).size > 2 * 1024 * 1024) return { ok: false, error: "that file is over 2 MB; a layout is a few KB" };
  const result = deskLayout.importDoc(getPrefs(), fs.readFileSync(file, "utf8"));
  if (!result.ok) return { ok: false, error: result.errors.slice(0, 5).join("; ") };
  return applyPatch(result);
}

/**
 * The rail/customize actions of the layout document. Returns null for an action that
 * is not one of these (the caller keeps looking).
 */
function layoutAction(action, arg) {
  const relayout = () => { layout(); pushState(); return { ok: true }; };
  switch (action) {
    case "edit-layout":
      editingLayout = typeof arg === "boolean" ? arg : !editingLayout;
      return relayout();
    case "pane-side": {
      const want = deskLayout.parsePaneSide(arg);
      if (!want) return { ok: false, error: "say a pane and a side: panel:left" };
      return applyPatch(deskLayout.setPaneSide(getPrefs(), want.pane, want.side));
    }
    case "pane-detach":
      return detachPane(String(arg || ""));
    case "pane-attach":
      return attachPane(String(arg || ""));
    case "layers-visible": {
      const desk = JSON.parse(JSON.stringify(getPrefs().desk));
      desk.panes.layers.visible = typeof arg === "boolean" ? arg : !desk.panes.layers.visible;
      desk.activePreset = null;
      setPrefs({ desk });
      return relayout();
    }
    case "preset":
      return applyPatch(deskLayout.applyPreset(getPrefs(), String(arg || "")));
    case "preset-save":
      return applyPatch(deskLayout.savePreset(getPrefs(), String(arg || "")));
    case "preset-rename": {
      const o = parseArg(arg) || {};
      return applyPatch(deskLayout.renamePreset(getPrefs(), o.from, o.to));
    }
    case "preset-delete":
      return applyPatch(deskLayout.deletePreset(getPrefs(), String(arg || "")));
    case "layout-export":
      return exportLayout();
    case "layout-import":
      return importLayout();
    case "rail-edit":
      return railEdit(parseArg(arg));
    case "row-menu":
      return rowMenu(String(arg || ""));
    case "layer-move": {
      const o = parseArg(arg) || {};
      const moved = deskLayout.moveLayer(getPrefs().desk.layerOrder, String(o.key || ""),
        { index: o.index == null ? null : Number(o.index), by: Number(o.by) || 0 });
      if (!moved.ok) return moved;
      setPrefs({ desk: { ...getPrefs().desk, layerOrder: moved.order } });
      return relayout();
    }
    default:
      return null;
  }
}

/* ── the canvas (aither://canvas) ─────────────────────────────────────────────── */

/**
 * The live view behind an app card: the browser's ONE page-view builder, the session a
 * tab of that address would ride (the owner's; an aitherium.com page signed in), and
 * the same navigation rules a tab of that kind has.
 */
function makeCardView(url) {
  const target = classify(url);
  if (target.kind === "refused") return { ok: false, error: target.error };
  let kind = target.kind;
  let address = target.url;
  let hostedPartition = target.partition || null;
  if (kind === "web") {
    const verdict = policy.sanitizeUrl(url);
    if (!verdict.ok) return { ok: false, error: verdict.reason };
    address = verdict.url;
    const signedIn = internal.ownerHostedPartition("you", address, { explicit: null, online: onlinePartition() });
    if (signedIn) { kind = "hosted"; hostedPartition = signedIn; }
  }
  if (kind === "internal") {
    if (target.paneId === "canvas") return { ok: false, error: "the canvas does not hold itself" };
    if (typeof internalConfig.beforeInternal === "function") {
      try { internalConfig.beforeInternal(); } catch { /* the page shows its own error */ }
    }
    ensureInternalSession();
  }
  const view = createPageView(kind, { ...target, partition: hostedPartition }, hostedPartition, PARTITION);
  guardCardView(view.webContents, kind);
  if (kind === "hosted") void loadHostedTab(view, address).catch(() => {});
  else void loadInView(view, address).catch(() => {});
  return { ok: true, view, kind };
}

/** A card's page obeys its kind's navigation rules; a popup or a foreign link becomes an owner tab. */
function guardCardView(wc, kind) {
  wc.setWindowOpenHandler(({ url }) => {
    if (policy.isNavigable(url)) openTab("you", url, { activate: true });
    else if (kind === "internal" && internal.isInternalUrl(url)) openTab("you", url, { activate: true });
    return { action: "deny" };
  });
  const verdict = (url, opts) => internal.navigationVerdict(kind, url, opts);
  wc.on("will-navigate", (event, url) => {
    const v = verdict(url);
    if (v === "allow") return;
    event.preventDefault();
    if (v === "web-tab") openTab("you", url, { activate: true });
  });
  wc.on("will-redirect", (event, url) => { if (verdict(url) !== "allow") event.preventDefault(); });
  wc.on("will-frame-navigate", (details) => {
    if (!details || details.isMainFrame) return;
    if (verdict(details.url, { frame: true }) !== "allow") details.preventDefault();
  });
  wc.on("will-attach-webview", (event) => event.preventDefault());
}

/** Which window holds the canvas page `wc`, where its page area starts, and is it on screen. */
function canvasHostOf(wc) {
  let id = null;
  for (const [tabId, view] of views) if (alive(view) && view.webContents === wc) { id = tabId; break; }
  if (id == null || !win || win.isDestroyed()) return null;
  const pop = popped.get(id);
  if (pop && !pop.isDestroyed()) return { window: pop, origin: { x: 0, y: 0 }, shown: pop.isVisible() };
  // A canvas that IS a split pane draws its live cards inside that pane, not across
  // the whole page area (browser-canvas.cjs places card views relative to this origin).
  const at = stageHas(id) ? stage.tabs.indexOf(id) : -1;
  const paneRect = at >= 0 && splitGeometry ? splitGeometry.panes[at] : null;
  if (paneRect) return { window: win, origin: { x: paneRect.x, y: paneRect.y }, shown: !viewsAside() };
  const rects = currentRects();
  return { window: win, origin: { x: rects.page.x, y: rects.page.y }, shown: id === tabs.active && !viewsAside() };
}

let termClient = null;
let aitheroneClient = null;
function getCanvas() {
  if (canvasHost) return canvasHost;
  canvasHost = require("./browser-canvas.cjs").createCanvasHost({
    // ONE store: the canvas is a desk whiteboard (boards-core / boards-window).
    store: require("./boards-window.cjs"),
    // The layout document only says WHICH board the canvas shows.
    getActive: () => getPrefs().desk.canvasBoard,
    setActive: (id) => setPrefs({ desk: { ...getPrefs().desk, canvasBoard: id || null } }),
    // AitherOne: the Online site's /api/docs/* (the routes Veil's canvas uses), with
    // the desk's existing Online session bearer. No new credential path.
    aitherone: () => {
      let base;
      try { base = internal.onlineUrl(); } catch { base = null; }
      if (!base) return null;
      if (!aitheroneClient || aitheroneClient.base !== base) {
        aitheroneClient = { base, client: require("./aitherone-link.cjs").createClient({
          base, token: async () => onlineToken(), fetchImpl: (url, init) => electron().net.fetch(url, init) }) };
      }
      return aitheroneClient;
    },
    makeView: (url) => makeCardView(url),
    hostOf: (wc) => canvasHostOf(wc),
    openTab: (url) => {
      if (internal.isInternalUrl(url)) return openInternalUrl(url) ? { ok: true } : { ok: false, error: "no such Aither page" };
      const opened = openTab("you", url, { activate: true });
      return opened.ok ? { ok: true } : { ok: false, error: opened.error };
    },
    // Read-only sources for the widgets (canvas-widgets/*.cjs): the same numbers the
    // tray badge, the terminal page and the Inference Ops window show.
    widgetCtx: {
      inbox: () => inbox.count,
      sessions: () => {
        if (!termClient) termClient = require("./terminal-client.cjs").createTerminalClient();
        return termClient.list();
      },
      inference: () => require("./inference-window.cjs").getInferenceOpsWidget().poll(),
    },
  });
  return canvasHost;
}

/** Pin an address onto the active board (as the kind it is: pin-item.pinItemFromUrl). */
async function pinToCanvas(url, title = "") {
  const result = await getCanvas().pin(String(url || ""), String(title || ""));
  if (result.ok) pushState();
  return result.ok ? { ok: true, card: result.pin } : result;
}

/**
 * The AitherOne page client (pages-client.cjs): a plain document written through the
 * same /api/docs/* routes and Online bearer the canvas uses. No second store.
 */
let pagesClient = null;
function getPagesClient() {
  let base;
  try { base = internal.onlineUrl(); } catch { base = null; }
  if (!base) return null;
  if (!pagesClient || pagesClient.base !== base) {
    pagesClient = { base, client: require("./aitherone-link.cjs").createClient({
      base, token: async () => onlineToken(), fetchImpl: (url, init) => electron().net.fetch(url, init) }) };
  }
  return pagesClient.client;
}

/**
 * Save the ACTIVE tab into AitherOne (one-app plan: "save to page"). The body is the
 * page's own reading text, the selection first -- the same text "read aloud" uses, so
 * what lands on the page is what the owner could have copied.
 */
async function saveTabToPage() {
  const view = activeView();
  if (!alive(view)) return { ok: false, error: "no tab to save" };
  const wc = view.webContents;
  if (getWorkspace().blocksRead(tabs.active, "selection")) {
    return { ok: false, error: "the workspace policy does not let this page be read" };
  }
  let text;
  try {
    text = await wc.executeJavaScriptInIsolatedWorld(ISOLATED_WORLD_ID, [{ code: READ_ALOUD_SCRIPT }]);
  } catch { text = ""; }
  const client = getPagesClient();
  if (!client) return { ok: false, error: "sign in to AitherOS Online first (the desk's own sign-in)" };
  const title = wc.getTitle() || "";
  const url = wc.getURL() || "";
  const markdown = `${text ? `# ${title}\n\n${text}\n` : `# ${title}\n`}`;
  return require("./pages-client.cjs").savePage(client, { title, markdown, sourceUrl: url });
}

/** A rail row by what the owner typed: its label (case-insensitive) or its key. */
function rowByName(text) {
  const want = String(text || "").trim().toLowerCase();
  if (!want) return null;
  const rows = railRows();
  return rows.find((x) => deskLayout.railRowKey(x.row).toLowerCase() === want)
    || rows.find((x) => String(x.row.label || "").toLowerCase() === want) || null;
}

/**
 * The registry's layout commands (command-registry records carrying `layout`), so every
 * gesture has a palette path. `arg` is the palette's typed text for a `prompt` record.
 */
function layoutCommand(verb, arg = "") {
  const v = String(verb || "");
  const text = String(arg == null ? "" : arg).trim();
  if (!win || win.isDestroyed()) createBrowserWindow({ url: null, home: true });
  if (v.startsWith("preset:")) return layoutAction("preset", v.slice("preset:".length));
  switch (v) {
    case "edit": return layoutAction("edit-layout", undefined);
    case "save": return layoutAction("preset-save", text);
    case "load": return layoutAction("preset", text);
    case "export": return exportLayout();
    case "import": return importLayout();
    case "reset": return resetLayout();
    case "side": {
      // "panel left", "dock top", "rail right"
      const [pane, side] = text.toLowerCase().split(/[\s:]+/);
      return layoutAction("pane-side", `${pane || ""}:${side || ""}`);
    }
    case "detach": return detachPane(text.toLowerCase());
    case "attach": return attachPane(text.toLowerCase());
    case "layers": return layoutAction("layers-visible", undefined);
    case "rail.pin":
    case "rail.remove": {
      const hit = rowByName(text);
      if (!hit) return { ok: false, error: `no rail row called ${text}` };
      return railEdit({ op: v === "rail.pin" ? "pin" : "hide", key: deskLayout.railRowKey(hit.row) });
    }
    case "rail.restore": return railEdit({ op: "restore" });
    case "rail.move": {
      // "Files up" | "Files down" | "Files to Work"
      const m = /^(.+?)\s+(up|down|to\s+(.+))$/i.exec(text);
      const hit = m && rowByName(m[1]);
      if (!hit) return { ok: false, error: "say a row and up, down, or 'to <section>'" };
      const key = deskLayout.railRowKey(hit.row);
      if (m[3]) {
        const section = arrangedSections().map((s) => s.name).find((n) => n.toLowerCase() === m[3].trim().toLowerCase());
        if (!section) return { ok: false, error: `no section called ${m[3]}` };
        return railEdit({ op: "move-row", key, section, index: 0 });
      }
      return railEdit({ op: "nudge-row", key, by: m[2].toLowerCase() === "up" ? -1 : 1 });
    }
    case "canvas.open":
      return openInternal("canvas", null) ? { ok: true } : { ok: false, error: "the canvas page is missing" };
    case "canvas.pin-tab": {
      const view = activeView();
      if (!view) return { ok: false, error: "no tab to pin" };
      return pinToCanvas(view.webContents.getURL(), view.webContents.getTitle());
    }
    case "canvas.pin-url":
      return pinToCanvas(/^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : `https://${text}`, "");
    default:
      return { ok: false, error: `no layout command ${v}` };
  }
}

// ---------------------------------------------------------------- desk commands
// The browser from OUTSIDE the browser (owner, 2026-11-13: "and integrate with the
// Alt+Space hot key and whatnot?"): the registry's `browser.*` rows -- the palette, the
// tray's Browser menu and Alt+Space (browser-verbs.cjs) -- all land in browserCommand.
// Two rules hold for every verb:
//   1. it opens the browser when it is closed and brings it forward when it is not;
//   2. it acts for the OWNER. A page verb (find, print, translate, bookmark, open in
//      Edge, pause ads here) takes the tab on screen only when that tab is the owner's;
//      while an agent's tab is showing it is refused, never run on the agent's page.

/** The tab on screen when it is the OWNER's; null while an agent's tab is showing. */
function ownerActiveTab() {
  const tab = tabs.get(tabs.active);
  return tab && tab.by === "you" ? tab : null;
}

/** The owner's own open tabs (agent and InPrivate tabs left out), for Alt+Space `tab <words>`. */
function ownerTabs() {
  if (!win || win.isDestroyed()) return [];
  return tabList().filter((t) => t.by === "you" && !t.private)
    .map((t) => ({ id: t.id, url: t.url, title: t.label || t.title, active: t.active }));
}

/**
 * Pages the OWNER visited whose title or address holds every word, newest first.
 * An agent's visits are left out; InPrivate pages were never recorded (wirePage).
 */
function ownerHistory(words, limit = 8) {
  const { matchEntries } = require("./browser-verbs.cjs");
  const first = String(words || "").trim().split(/\s+/)[0] || "";
  const out = [];
  for (let offset = 0; out.length < limit; offset += 1000) {
    const got = getLibrary().historyPage({ q: first, by: "you", limit: 1000, offset });
    out.push(...matchEntries(got.entries, words));
    if (!got.entries.length || offset + 1000 >= got.total) break;
  }
  return out.slice(0, limit).map((h) => ({ url: h.url, title: h.title || "", at: h.at }));
}

/** The owner's bookmarks whose title or address holds every word. */
function ownerBookmarks(words, limit = 8) {
  const { matchEntries } = require("./browser-verbs.cjs");
  return matchEntries(getLibrary().bookmarks(), words).slice(0, limit)
    .map((b) => ({ url: b.url, title: b.title || "", folder: b.folder || "" }));
}

/**
 * What the `browser.*` rows' labels read (command-registry ctx.browser): which way the
 * sync and ad-blocking switches go, the site on screen, whether it is bookmarked.
 * A switch nobody has opened this run stays null: reading it here would start the
 * block-list download and the sync engine from a tray repaint.
 */
function commandFacts() {
  const open = Boolean(win && !win.isDestroyed());
  const facts = { open, syncOn: null, adsOn: null, siteAllowed: null, host: "", bookmarked: null, closedTabs: closedTabs.list().length };
  try { if (syncImpl) facts.syncOn = Boolean(syncImpl.status().enabled); } catch { /* unknown */ }
  try { if (adblockImpl) facts.adsOn = Boolean(adblockImpl.enabled()); } catch { /* unknown */ }
  const tab = open ? ownerActiveTab() : null;
  const wc = tab ? pageWc(tab.id) : null;
  if (!wc) return facts;
  try {
    if (adblockImpl) {
      const shield = shieldFacts(tab.id).facts;
      if (shield.web) { facts.siteAllowed = Boolean(shield.siteOff); facts.host = shield.host; }
    }
    if (!tab.private && tab.kind === "web") facts.bookmarked = Boolean(getLibrary().isBookmarked(wc.getURL()));
  } catch { /* a closing tab */ }
  return facts;
}

/** Verbs another PROGRAM (POST /commands/run: awsh /desk, an agent) may not run for the owner. */
const OWNER_HAND_ONLY = new Set(["sync", "ads-all", "ads-site", "import-edge"]);

/**
 * One `browser.*` registry row. `verb` is the row's `browser` field, `arg` the typed
 * argument (an address, words, "#<tab id>"). Returns a verdict ({ok, ...} | {ok:false,
 * error}) or a promise of one, so the palette and the launcher can say why not.
 */
function browserCommand(verb, arg = "", { askAgent: ask = null, surface = "menu" } = {}) {
  const v = String(verb || "");
  const text = String(arg == null ? "" : arg).trim().slice(0, 2048);
  if (surface === "bridge" && OWNER_HAND_ONLY.has(v)) {
    return { ok: false, error: `1 browser command refused — "${v}" changes what this browser keeps or sends; run it from the desk itself` };
  }
  const wasOpen = Boolean(win && !win.isDestroyed());
  /** Open the browser (last time's tabs, else the home page), or bring it forward. */
  const raise = ({ home = true } = {}) => createBrowserWindow({ askAgent: ask, url: null, home });
  /** The owner's page on screen, or the sentence that says why there is none. */
  const ownerPage = () => {
    raise();
    const tab = ownerActiveTab();
    if (!tab) return { error: "1 tab on screen is the agent's — switch to one of your own tabs first" };
    const wc = pageWc(tab.id);
    if (!wc) return { error: "0 pages open in your active tab — open a page first" };
    return { tab, id: tab.id, wc, url: wc.getURL(), web: tab.kind === "web" && /^https?:/i.test(wc.getURL()) };
  };
  switch (v) {
    case "go": {
      if (!text) return { ok: false, error: "0 addresses given — type one (example.com)" };
      // The OWNER typing aither://<pane> opens that page, as in the address bar.
      const page = internal.parseInternalUrl(text);
      if (page) {
        const link = internal.deepLinkOf(page);
        return openInternal(page.paneId, link, { askAgent: ask }) ? { ok: true, url: internal.internalUrl(page.paneId, link) }
          : { ok: false, error: `no Aither page called ${page.paneId}` };
      }
      const verdict = policy.sanitizeUrl(text);
      if (!verdict.ok) return rail.isSearchText(text) ? browserCommand("search", text, { askAgent: ask, surface }) : { ok: false, error: verdict.reason };
      // Closed: the window opens ON this address (after last time's tabs), no home tab beside it.
      if (!wasOpen) { createBrowserWindow({ askAgent: ask, url: verdict.url }); return { ok: true, url: verdict.url, tab: tabs.active }; }
      raise();
      const opened = openTab("you", verdict.url);
      return opened.ok ? { ok: true, url: verdict.url, tab: opened.id } : { ok: false, error: opened.error };
    }
    case "search":
      if (!text) return { ok: false, error: "0 words to search for" };
      if (!wasOpen) raise({ home: false });
      return openSearch(text) ? { ok: true, url: "aither://search/" } : { ok: false, error: "search is not available" };
    case "new-tab": {
      raise({ home: false });
      const opened = openTab("you", homeUrl());
      return opened.ok ? { ok: true, tab: opened.id } : { ok: false, error: opened.error };
    }
    case "inprivate": {
      let url = privateHomeUrl();
      if (text) {
        const verdict = policy.sanitizeUrl(text);
        if (!verdict.ok) return { ok: false, error: verdict.reason };
        url = verdict.url;
      }
      raise({ home: false });
      const opened = openTab("you", url, { private: true });
      return opened.ok ? { ok: true, tab: opened.id, private: true } : { ok: false, error: opened.error };
    }
    case "reopen-closed": {
      raise();
      const last = closedTabs.pop();
      if (!last) return { ok: false, error: "0 closed tabs to reopen" };
      const opened = openTab("you", last.url);
      return opened.ok ? { ok: true, url: last.url, tab: opened.id } : { ok: false, error: opened.error };
    }
    case "tab": {
      if (!wasOpen) raise();
      const mine = ownerTabs();
      const byId = /^#(\d+)$/.exec(text);
      const hit = byId ? mine.find((t) => t.id === Number(byId[1]))
        : require("./browser-verbs.cjs").matchEntries(mine, text)[0];
      if (!text || !hit) return { ok: false, error: text ? `0 of your open tabs match “${text.slice(0, 60)}”` : "0 tabs named — type words from its title or address" };
      raise();
      const shown = showTab(hit.id);
      return shown.ok ? { ok: true, tab: hit.id, url: hit.url } : { ok: false, error: shown.error || "the tab is gone" };
    }
    case "history":
    case "bookmarks":
    case "downloads":
    case "permissions":
    case "clear-data":
      return openInternal(v, null, { askAgent: ask }) ? { ok: true, url: `aither://${v}/` } : { ok: false, error: `the ${v} page is missing` };
    case "passwords": {
      raise();
      const { Menu, clipboard } = electron();
      // Inside the browser's own window, under the toolbar: the pointer may be anywhere.
      Menu.buildFromTemplate(savedPasswordItems(clipboard).items).popup({ window: win, x: 24, y: chromeHeight() + 8 });
      return { ok: true };
    }
    case "import-chromium": {
      raise();
      return importFromChromiumProfile({ importCookies: true, importPasswords: true });
    }
    case "import-edge": {
      raise();
      let profiles = [];
      try { profiles = require("./browser-edge-import.cjs").edgeProfileDirs(); } catch { /* no Edge */ }
      if (!profiles.length) return { ok: false, error: "0 Edge profiles found on this computer" };
      const named = text ? profiles.find((p) => String(p.name).toLowerCase() === text.toLowerCase()) : null;
      if (text && !named) return { ok: false, error: `no Edge profile called ${text.slice(0, 60)} — there is ${profiles.map((p) => p.name).join(", ")}` };
      const one = named || (profiles.length === 1 ? profiles[0] : null);
      if (one) return importFromEdgeProfile(one.dir).then((r) => ({ ...r, ok: !r || r.ok !== false }));
      // Several profiles: the owner picks, as in the ⋯ menu.
      const { Menu } = electron();
      Menu.buildFromTemplate(profiles.map((p) => ({ label: `${p.name}: bookmarks and history`, click: () => { void importFromEdgeProfile(p.dir); } })))
        .popup({ window: win, x: 24, y: chromeHeight() + 8 });
      return { ok: true, asked: profiles.map((p) => p.name) };
    }
    case "import-passwords":
      raise();
      // No file chosen is not a failure.
      return importPasswordsCsv().then((r) => (r && (r.ok || r.error) ? r : { ok: true, imported: 0 }));
    case "default":
      raise();
      return makeDefaultBrowser();
    case "sync": {
      raise();
      const on = !getSync().status().enabled;
      // The first sync is a network round trip: the tab's notice reports it, the caller is not kept waiting.
      void setSyncEnabled(on).catch(() => {});
      return { ok: true, enabled: on };
    }
    case "ads-all": {
      raise();
      const pausing = getAdblock().enabled();
      const tab = ownerActiveTab();
      shieldAction("pause-all", pausing, tab ? tab.id : null);
      return { ok: true, blocking: !pausing };
    }
    case "ads-site": {
      const p = ownerPage();
      if (p.error) return { ok: false, error: p.error };
      if (!p.web) return { ok: false, error: "0 web pages on screen — ad blocking pauses per site, on a web page" };
      const pausing = !shieldFacts(p.id).facts.siteOff;
      const done = shieldAction("pause-site", pausing, p.id);
      return done.ok ? { ok: true, paused: pausing, host: shieldFacts(p.id).facts.host } : { ok: false, error: "ad blocking could not be changed for this page" };
    }
    case "translate": {
      const p = ownerPage();
      if (p.error) return { ok: false, error: p.error };
      if (!p.web) return { ok: false, error: "0 web pages on screen — only a web page is translated" };
      // A workspace app whose policy forbids capturing it: said, audited, and the caller is told.
      if (getWorkspace().blocks(p.id, "capture")) return { ok: false, error: "1 page not translated — your workspace policy turns that off on this site" };
      void translatePage(p.id);
      return { ok: true };
    }
    case "find": {
      const p = ownerPage();
      if (p.error) return { ok: false, error: p.error };
      if (!text) return runBrowserAction("find", null, p.id) ? { ok: true } : { ok: false, error: "the browser's toolbar is not up yet" };
      const q = text.slice(0, 500);
      findResults.set(p.id, { text: q, matches: 0, active: 0 });
      p.wc.findInPage(q);
      // The find bar opens ON these words (true: replace what it held), so Enter / F3 carry on.
      win.webContents.send("desk:browser-find-open", q, true);
      return { ok: true, text: q };
    }
    case "print": {
      const p = ownerPage();
      if (p.error) return { ok: false, error: p.error };
      if (getWorkspace().blocks(p.id, "print")) return { ok: false, error: "1 page not printed — your workspace policy turns printing off on this site" };
      runBrowserAction("print", null, p.id);
      return { ok: true };
    }
    case "open-edge": {
      const p = ownerPage();
      if (p.error) return { ok: false, error: p.error };
      return openInEdge(p.url);
    }
    case "bookmark": {
      const p = ownerPage();
      if (p.error) return { ok: false, error: p.error };
      if (p.tab.private) return { ok: false, error: "1 InPrivate page is not bookmarked — open it in an ordinary tab first" };
      if (!p.web) return { ok: false, error: "0 web pages on screen — only a web page is bookmarked" };
      runBrowserAction("bookmark", null, p.id);
      return { ok: true, bookmarked: Boolean(getLibrary().isBookmarked(p.url)), url: p.url };
    }
    case "save-to-page": {
      const p = ownerPage();
      if (p.error) return { ok: false, error: p.error };
      if (p.tab.private) return { ok: false, error: "1 InPrivate page is not saved — its promise is that it goes nowhere" };
      if (!p.web) return { ok: false, error: "0 web pages on screen — only a web page is saved" };
      return saveTabToPage();
    }
    case "extension": {
      raise();
      let url = text;
      if (!url) {
        const tab = ownerActiveTab();
        const wc = tab ? pageWc(tab.id) : null;
        url = wc ? wc.getURL() : "";
      }
      if (!require("./browser-webstore.cjs").parseExtensionId(url).ok) {
        return { ok: false, error: "1 address is not a Chrome Web Store or Edge Add-ons extension page" };
      }
      return installExtensionFrom(tabs.active, url);
    }
    default:
      return { ok: false, error: `no browser command ${v}` };
  }
}


function setAgentsHost(host) {
  const ok = host && typeof host.view === "function" && typeof host.check === "function"
    && typeof host.answer === "function";
  agentsHost = ok ? host : null;
}

require("./extensions-window.cjs").setExtensionsHost({
  session: () => electron().session.fromPartition(PARTITION),
  awconnectId: () => (awconnect.ok ? awconnect.id : null),
  openExtensionUi: (id) => openExtensionUi(id),
});

/** main installs the layers around the browser (see shellHost). */
function setShellHost(host) {
  const ok = host && typeof host.docked === "function" && typeof host.overlayVisible === "function"
    && typeof host.popupMenu === "function" && typeof host.run === "function";
  shellHost = ok ? host : null;
}

/** Re-lay the window and re-send its state (the dock or the overlay changed outside). */
function refreshShell() {
  layout();
  pushState();
}

function closeBrowserWindow() {
  if (win && !win.isDestroyed()) win.close();
}

function isBrowserWindowOpen() {
  return Boolean(win && !win.isDestroyed());
}

module.exports = {
  /** Memory pressure (resource-watchdog.cjs): close hidden tabs' renderers now. */
  discardHiddenTabs,
  /** CPU runaway (resource-watchdog.cjs cpuReclaim): discard/freeze hidden tabs on hot renderers. */
  relieveBusyRenderers,
  tabRenderers,
  ASSISTANT_PANEL,
  CHROME_HEIGHT,
  classify,
  closeInternalTabOf,
  configureInternal,
  syncEncasingShell,
  openInternal,
  openInternalUrl,
  sendToInternalTabs,
  setInboxBadge,
  ISOLATED_WORLD_ID,
  KEY_CODES,
  /** Dock-in slice 2 (smoke/tests): the split pane, the picker and its keys. */
  bringInMenu,
  closeSplit,
  dockDrop,
  isBringInKey,
  newTabMenu,
  openSplit,
  __splitPaneUrlForTest: () => (alive(splitView) ? splitView.webContents.getURL() : null),
  PARTITION,
  /** The agent's own session (BROWSER-M3); its tabs ride this unless a site is allowed. */
  AGENT_PARTITION,
  browserAgent,
  closeBrowserWindow,
  createAssistantPanel,
  createBrowserWindow,
  openOnlineApp,
  /** Rooms docked left (one-app plan slice 3): toggle / open / close; and the Pages row. */
  setRoomsOpen,
  setRoomsSource,
  openPages,
  roomsUrl,
  __roomsOpenForTest: () => alive(roomsView),
  getGate: () => gate,
  getTabs: () => tabs,
  getState: () => state(),
  getLibrary,
  screenPage,
  /** Edge parity: a standard key / menu action by name, a notice button, and their pieces (smoke). */
  runBrowserAction,
  noticeAction,
  browserMenu,
  /** The toolbar shield's menu choices (pause-site / pause-all), and page translation (smoke). */
  shieldAction,
  translatePage,
  __setTranslateBackendsForTest: (list) => { translateBackendsOverride = Array.isArray(list) ? list : null; },
  getAdblock,
  getVault,
  /** The library pages and site permissions (browser-parity-smoke.cjs). */
  getPermissionStore,
  getDownloads: () => downloads,
  BOOKMARKS_BAR_HEIGHT,
  __setConfirmForTest: (fn) => { confirmImpl = typeof fn === "function" ? fn : null; },
  /** The high-impact gaps (browser-parity-smoke.cjs): app links, page full screen, the discard pass. */
  getExternalStore,
  __setOpenExternalForTest: (fn) => { openExternalImpl = typeof fn === "function" ? fn : null; },
  __viewBoundsForTest: (id) => { const v = viewOf(id); return v ? v.getBounds() : null; },
  __fullscreenTabForTest: () => htmlFullscreen.tab(),
  /** The exit hint: where it is, whether it is the top child view, and the document main wrote for it. */
  __fullscreenHintForTest: () => {
    if (!hintView || !win || win.isDestroyed()) return null;
    const children = win.contentView.children;
    return { bounds: hintView.getBounds(), top: children[children.length - 1] === hintView, url: hintView.webContents.getURL(),
      ownSession: hintView.webContents.session !== electron().session.fromPartition(PARTITION) };
  },
  __tabFactsForTest: () => tabFacts(),
  __pageHasUnsavedForTest: (id) => pageHasUnsaved(id),
  /** What a tab's page is answered for a permission, through the handlers its session has (smoke). */
  __permissionForTest: (id, permission) => {
    const wc = pageWc(id);
    if (!wc) return null;
    const grant = { owner: wc.session === electron().session.fromPartition(PARTITION) };
    let request = null;
    requestPermission(wc, permission, (ok) => { request = ok; }, { requestingUrl: wc.getURL(), isMainFrame: true }, grant);
    return { owner: grant.owner, request, check: checkPermission(wc, permission, wc.getURL(), { requestingUrl: wc.getURL(), isMainFrame: true }, grant) };
  },
  /** Sync (browser-sync.cjs): the engine, and for the smoke its menu rows and a local store. */
  getSync,
  __syncMenuForTest: () => syncMenuItems(),
  __syncOriginForTest: () => syncOrigin(),
  __syncTabsForTest: () => syncTabs(),
  /** The managed browser (browser-workspace.cjs); the seam is the smoke's test key and policy source. */
  getWorkspace,
  __workspaceSeamForTest: async (seam) => {
    if (workspaceImpl) await workspaceImpl.dispose();
    workspaceImpl = null;
    workspaceSeam = seam || null;
    const ws = getWorkspace();
    if (win && !win.isDestroyed()) ws.start();
    return ws;
  },
  __syncSeamForTest: (seam) => { if (syncImpl) syncImpl.stop(); syncImpl = null; syncSeam = seam || null; return getSync(); },
  __pageForTest: (id) => pageWc(id),
  __noticeForTest: (id) => tabNotices.get(id) || null,
  /** The owner clicking a tab, for browser-tabs-smoke.cjs (the strip's IPC needs a real sender). */
  __showTabForTest: (id) => showTab(id),
  /**
   * BROWSER-M3, for browser-tabs-smoke.cjs: the live Session a tab's view rides, and
   * the toolbar's "Let the agent use my sign-in" switch (the IPC needs a real sender).
   */
  __tabSessionForTest: (id) => { const v = viewOf(id); return v ? v.webContents.session : null; },
  __agentSignInForTest: (url, on) => agentSignIn(String(url ?? ""), Boolean(on)),
  /** AitherOS Online over web pages (browser-overlay.cjs): the Online layer / Alt+O. */
  setOverlay,
  /** One identity: the Online session's bearer, its sign-in/out, and awconnect's view of it. */
  onlineToken,
  followTenant,
  watchOnlineAuth,
  getDeskThread,
  overlayAnswer,
  /** awsh from anywhere: raise Online and open awsh there (Ctrl+K in the browser). */
  openAwsh,
  isAwshKey,
  /** Ctrl+`: the terminal dock; and the dock page's verbs (open/close/toggle/popout). */
  isDockKey,
  dockAction,
  /** A linked phone opening one of the owner's tabs (phone-link.cjs tab.show). */
  showTab: (id) => showTab(String(id || "")),
  awconnectDeskSession,
  /** Read the selection, else the page, aloud (the Voice section's Read aloud). */
  readAloud,
  /** The owner's voice, while the browser has focus, goes to the page's agent (main desk:voice-heard). */
  hasVoiceFocus,
  voiceAsk,
  /** The pinned Online tab(s) carrying the desk-host preload, for living-desktop-window's fence. */
  deskHostContents: () => tabs ? tabs.tabs.filter((t) => t.kind === "hosted" && t.paneId === "desktop")
    .map((t) => viewOf(t.id)).filter(alive).map((v) => v.webContents) : [],
  /** A tab the owner opened, for overlay-smoke.cjs. */
  __openTabForTest: (url) => openTab("you", url),
  isBrowserWindowOpen,
  /** The registry's layout.* / rail.* / canvas.* commands (command-registry `layout` field). */
  layoutCommand,
  /** Current right-panel posture ("desk" | "edge" | "float") and pure bounds helper for tests. */
  getPanelMode,
  computePanelModeBounds,
  /** The registry's browser.* commands (command-registry `browser` field), their labels' facts, and Alt+Space's lists. */
  browserCommand,
  commandFacts,
  ownerTabs,
  ownerHistory,
  ownerBookmarks,
  /** "Pin to canvas" from outside the browser (main, a phone): an address onto the active board. */
  pinToCanvas,
  /** The floating board window's pin door (boards-window.cjs): same cards, same live views. */
  pinHost: () => getCanvas().boardWindow,
  scriptFor,
  editorKept,
  setAgentsHost,
  setShellHost,
  refreshShell,
  ensureInternalSession,
  avatarSlotRect,
  getWindow: () => (win && !win.isDestroyed() ? win : null),
  /** Popped-out tab windows, for the window manager: key pop:<host> -> window. */
  poppedWindows: () => {
    const out = {};
    for (const [id, pop] of popped) {
      if (!pop || pop.isDestroyed()) continue;
      const view = views.get(id);
      let host = String(id);
      try { host = new URL(view.webContents.getURL()).host || host; } catch { /* keep the id */ }
      out[`pop:${host}`] = () => pop;
    }
    return out;
  },
  onGeometry: (listener) => {
    geometryListeners.add(listener);
    return () => geometryListeners.delete(listener);
  },
  POPOUT_BAR_HEIGHT,
  reconcileContentBounds,
  attachChildWindowResizer,
  isAvatarHiddenByOs,
  defaultBrowserZoom,
  uiDensityMetrics,
  uiDensityState,
  setUiDensity,
  setEngineBridges,
  setRailsState,
  importFromChromiumProfile,
  getActiveTabInfo,
  agyShell,
  getPrefs,
  setPrefs,
  currentRectsFor,
  setShellMode,
  setAgySurface,
  openAgyTarget,
  runAgyDockAction,
  runAgyCompanionAction,
  openAwconnect,
  dockAwcopilotInRightPane,
  ASSISTANT_PANEL_WINDOW_TITLE,
  mayPinDetachedPanelOnAllWorkspaces,
  destroyDetachedPaneWindow,
  sweepZombieAssistantPanels,
};
