"use strict";

/** The Aitheros Online surface as a REAL desktop overlay — not a browser tab.
 *
 *  History, so nobody rebuilds the failures:
 *  - Attempt 1 loaded the old portal host in a framed BrowserWindow and rendered
 *    BLANK WHITE: portal. is auth-gated, a fresh webContents has no cookies, and the
 *    login redirect renders nothing.
 *  - Attempt 2 punted to shell.openExternal — explicitly rejected by the owner ("I don't
 *    want it opening a browser window, I want a desktop overlay").
 *  - This version loads the PUBLIC Aitheros Online shell at https://aitherium.com/?mode=overlay
 *    (the GitHub Pages static export — renders with NO session, and `mode=overlay` is
 *    the shell's own first-party transparent mode, the exact one AitherConnect embeds
 *    in-browser) into a full-work-area frameless transparent window, so the Aitheros Online
 *    chrome floats over the real Windows desktop.
 *
 *  Session: partition "persist:living-desktop" — any login done inside the shell's own
 *  iframed app windows (portal./relay./…) persists across restarts. One login, kept.
 *
 *  Verification is honest by construction: did-fail-load and a capturePage uniformity
 *  probe are appended to %TEMP%/desk-living-desktop.log on the one real window the
 *  owner opens. No extra diagnostic windows are ever spawned (owner-banned).
 */

const path = require("node:path");
const os = require("node:os");
const fs = require("node:fs");
const { BrowserWindow, ipcMain, screen, session, shell } = require("electron");

const deskTenant = require("./desk-tenant.cjs");
const chatPopout = require("./chat-popout.cjs");

//: Tenant mode (desk-tenant.cjs): a validated tenant host replaces the apex; no tenant
//: config -> the apex, unchanged. LIVING_DESKTOP_URL stays the developer override.
//: overlayBaseUrl, NOT baseUrl: only a first-party (*.aitherium.com) tenant may become the
//: overlay origin -- this webContents holds the host bearer, daemon relay and host-page
//: planes (fromOverlay), so an allowed_hosts tenant stays browser/tray-only.
let TENANT = deskTenant.currentTenant();
let BASE_URL = process.env.LIVING_DESKTOP_URL || deskTenant.overlayBaseUrl(TENANT, "https://aitherium.com/os/");
const LOG_FILE = path.join(os.tmpdir(), "desk-living-desktop.log");

/** `?mode=overlay` is Aitheros Online's OWN first-party overlay mode (Veil
 *  `src/components/os/overlay-mode.ts` — the exact mode AitherConnect embeds): it skips
 *  the boot greeter, sets `html.aither-os-overlay` whose CSS is
 *  `background: transparent !important`, and goes straight to the desktop stage. No
 *  hand-rolled wallpaper-strip CSS needed — the shell renders transparent by design. */
function urlFor(transparent) {
  try {
    const url = new URL(BASE_URL);
    if (transparent) url.searchParams.set("mode", "overlay");
    else url.searchParams.delete("mode");
    if (shellId) url.searchParams.set("shell", shellId);
    else url.searchParams.delete("shell");
    return url.href;
  } catch {
    return BASE_URL;
  }
}

/** The Aitheros Online swappable-shell plane (Veil shell-registry.tsx): the overlay can run
 *  any registered shell. Unknown ids fall back to the Aitheros Online server-side, so a
 *  stale entry here degrades gracefully rather than blanking the overlay. */
const SHELL_CHOICES = [
  { id: null, label: "Aitheros Online (default)" },
  { id: "aither-desktop", label: "Desktop Anywhere" },
  { id: "aither-shell", label: "AitherShell cockpit" },
  { id: "gobbonet", label: "GobboNet" },
];
let shellId = null;

function setShell(id) {
  shellId = id;
  if (isOpen()) void desktopWin.loadURL(urlFor(transparentMode));
  else showLivingDesktop();
}

const PARTITION = "persist:living-desktop";
//: The apex, not the old `portal.` host: that one is RETIRED and 301s here
//: (measured 2026-09-19). Loading the redirect costs a round trip and leaves a
//: dead hostname in the one window the owner signs in through.
const PORTAL_LOGIN_URL = "https://aitherium.com/login";

let desktopWin = null; // the singleton overlay window
let transparentMode = true; // owner-facing toggle; survives close/reopen within a run
let ghostMode = true; // click-through everywhere the Aitheros Online isn't drawing

// ── Ghost mode (click-through) ─────────────────────────────────────────────────
// The overlay page reports its interactive hit-rects (see living-desktop-preload.cjs);
// a main-process poll flips setIgnoreMouseEvents by cursor position (overlay-hit.cjs).
// It used to fail INTERACTIVE: with no fresh report the whole window took every click,
// and on a customer's tenant page (which never reports) his real Windows desktop could
// not be clicked or hovered at all (Garg, 2026-10-16). Now a stale report keeps its last
// known layout, the preload's own point probe answers any page, and with nothing at all
// only a bottom dock band is clickable.
const overlayHit = require("./overlay-hit.cjs");
const hitState = { regions: [], dock: null, reportedAt: 0 };
let pointProbe = null; // { x, y, at, chain } from the preload, window DIP
let ghostTimer = null;
let ignoringMouse = false;

ipcMain.on("living-desktop:regions", (event, payload) => {
  if (!isOpen() || event.sender !== desktopWin.webContents) return;
  hitState.regions = payload.regions;
  hitState.dock = payload.dock;
  hitState.reportedAt = Date.now();
});
// The preload's probe at the cursor (forwarded mousemove reaches the page even while the
// window ignores the mouse): what the element under the cursor paints, for pages that send
// no hit-areas. Bounded: at most 12 ancestors, numbers and short strings only.
ipcMain.on("living-desktop:point", (event, payload) => {
  if (!isOpen() || event.sender !== desktopWin.webContents) return;
  const p = payload && typeof payload === "object" ? payload : {};
  if (!Number.isFinite(p.x) || !Number.isFinite(p.y) || !Array.isArray(p.chain)) return;
  pointProbe = { x: p.x, y: p.y, at: Date.now(), chain: p.chain.slice(0, 12) };
});

// ── The overlay as a HOST for AitherOS Online (overlay-browser-host.cjs) ────────
// AitherOS Online's overlay-host.ts asks its host to read and drive a page. The
// desk answers with the Aither Browser. Handlers are injected by main (it owns the
// browser); only OUR overlay and app windows may call them.
let overlayHost = null;
function setOverlayHost(handlers) {
  overlayHost = handlers || null;
}
// The Aither Browser's pinned AitherOS Online tab is a desk host too (owner, 2026-10-04:
// "full context experience"): the same preload, the same planes. main names its
// webContents; nothing else is let in.
let extraHosts = () => [];
function setExtraHosts(fn) {
  extraHosts = typeof fn === "function" ? fn : () => [];
}
function extraHostContents() {
  try { return (extraHosts() || []).filter((wc) => wc && !wc.isDestroyed()); } catch { return []; }
}
function fromOverlay(event) {
  const senders = [desktopWin, appWin].filter((w) => w && !w.isDestroyed()).map((w) => w.webContents);
  return senders.includes(event.sender) || extraHostContents().includes(event.sender);
}
ipcMain.handle("living-desktop:host-page", async (event, msg) => {
  if (!fromOverlay(event)) return { ok: false, error: "not the AitherOS Online overlay" };
  if (!overlayHost || typeof overlayHost.page !== "function") return { ok: false, error: "the desk has no browser host wired" };
  return overlayHost.page(msg && typeof msg === "object" ? msg : {});
});
ipcMain.handle("living-desktop:host-context", async (event) => {
  if (!fromOverlay(event) || !overlayHost || typeof overlayHost.context !== "function") return null;
  return overlayHost.context();
});
// ONE identity (aither-host/1 identity + token planes): the desk-hosted OS asks for the
// Online session's platform bearer, the same one awconnect's overlay frames get. Fenced
// like the planes above. Never the local daemon token or a harness token.
ipcMain.handle("living-desktop:host-token", async (event) => {
  if (!fromOverlay(event) || !overlayHost || typeof overlayHost.token !== "function") return {};
  try {
    const token = await overlayHost.token();
    return { token: typeof token === "string" && token ? token : null };
  } catch {
    return {};
  }
});
// Identity: the OS verifies who is signed in with its own session; the desk only says
// SIGNED OUT ({identity:null}). Signed in = {} (no key), so the OS keeps what it verified.
ipcMain.handle("living-desktop:host-identity", async (event) => {
  if (!fromOverlay(event) || !overlayHost || typeof overlayHost.token !== "function") return {};
  try {
    return (await overlayHost.token()) ? {} : { identity: null };
  } catch {
    return {};
  }
});
// awsh's Shell tab and local-node calls from a desk-hosted OS page (aither-host/1 daemon
// plane). target "harness" -> harness-relay.cjs (AitherShell's routes, :8362); anything
// else -> the awconnect overlay's local-node allowlist (overlayHost.local). Tokens stay here.
ipcMain.handle("living-desktop:daemon-call", async (event, msg) => {
  if (!fromOverlay(event)) return { ok: false, error: "not the AitherOS Online overlay" };
  const m = msg && typeof msg === "object" ? msg : {};
  if (m.target === "harness") return require("./harness-relay.cjs").relayHarness(m);
  // "Start on this PC": the desk's own node supervisor (local-node.cjs), not a relay.
  if (m.target === "supervisor") {
    if (!overlayHost || typeof overlayHost.supervisor !== "function") return { ok: false, error: "the desk has no node supervisor wired" };
    return overlayHost.supervisor({ method: m.method, path: m.path });
  }
  if (!overlayHost || typeof overlayHost.local !== "function") return { ok: false, error: "the desk has no local-node relay wired" };
  return overlayHost.local({ type: "daemon-call", method: m.method, path: m.path, body: m.body });
});

// ONE THREAD (aither-host/1 thread plane): a desk-hosted OS page moved the shared thread,
// or asks which it is. Fenced like every plane; the id is re-checked in desk-thread.cjs.
ipcMain.on("living-desktop:thread", (event, threadId) => {
  if (!fromOverlay(event) || !overlayHost || typeof overlayHost.thread !== "function") return;
  overlayHost.thread().set(String(threadId || ""), "os");
});
ipcMain.handle("living-desktop:thread-get", async (event) => {
  if (!fromOverlay(event) || !overlayHost || typeof overlayHost.thread !== "function") return { threadId: null };
  return { threadId: overlayHost.thread().get() };
});
// The Aither Browser as an OS window (aither-host/1 desk-window, browser-in-online.cjs).
// From the OVERLAY window only: the app window and the browser's own Online tab never
// frame the browser. main lays the browser over the rect, in this window's coordinates.
ipcMain.on("living-desktop:desk-window", (event, msg) => {
  if (!isOpen() || event.sender !== desktopWin.webContents) return;
  if (!overlayHost || typeof overlayHost.window !== "function") return;
  overlayHost.window(msg && typeof msg === "object" ? msg : {}, desktopWin);
});
ipcMain.on("living-desktop:desk-command", (event, id) => {
  if (!fromOverlay(event) || !overlayHost || typeof overlayHost.command !== "function") return;
  overlayHost.command(String(id || ""));
});
// window.aitherDeskVerbs (2026-11-07, the aitherone-canvas lane's contract): Veil asks
// the desk to pin a card, start ink, open the GIF picker or the canvas. Fenced like
// every plane; the preload adds the human-gesture check; main validates the card.
const DESK_VERBS = new Set(["pin", "ink", "gif", "canvas"]);
ipcMain.handle("living-desktop:desk-verb", async (event, msg) => {
  if (!fromOverlay(event)) return { ok: false, error: "not the AitherOS Online overlay" };
  const m = msg && typeof msg === "object" ? msg : {};
  const verb = String(m.verb || "");
  if (!DESK_VERBS.has(verb)) return { ok: false, error: `unknown desk verb ${verb.slice(0, 40)}` };
  if (!overlayHost || typeof overlayHost.deskVerb !== "function") return { ok: false, error: "the desk has no verbs wired" };
  try {
    return (await overlayHost.deskVerb(verb, m)) || { ok: true };
  } catch (error) {
    return { ok: false, error: String((error && error.message) || error).slice(0, 200) };
  }
});
// aither-host/1 desk-browse: the OS's Browser app opens a URL in a NEW OWNER tab of the
// Aither Browser (the same act as the bridge's POST /browser/open). Fenced like every
// plane; main sanitizes the URL. Always answered so the page can fall back at once.
ipcMain.handle("living-desktop:browse", async (event, url) => {
  if (!fromOverlay(event)) return { ok: false, error: "not the AitherOS Online overlay" };
  if (!overlayHost || typeof overlayHost.browse !== "function") return { ok: false, error: "the desk has no browser wired" };
  try {
    return await overlayHost.browse(String(url || "").slice(0, 4096));
  } catch (error) {
    return { ok: false, error: String((error && error.message) || error) };
  }
});

function cursorOverInteractive() {
  const verdict = overlayHit.hitVerdict({
    now: Date.now(), bounds: desktopWin.getContentBounds(), cursor: screen.getCursorScreenPoint(),
    hit: hitState, point: pointProbe,
  });
  return verdict.interactive;
}

/** Is the cursor over OS chrome of THIS overlay right now? Any window but the open
 *  overlay answers false, and so does a throw, so a blur with no answer still sweeps. */
function cursorOnChrome(win) {
  if (!win || win !== desktopWin || !isOpen()) return false;
  try { return cursorOverInteractive(); } catch { return false; }
}

let lastGhostKey = "";
function applyGhostTick() {
  if (!isOpen() || !desktopWin.isVisible()) return;
  const cursor = screen.getCursorScreenPoint();
  const key = `${cursor.x},${cursor.y}|${hitState.reportedAt}|${pointProbe ? pointProbe.at : 0}|${forceInteractive ? 1 : 0}|${ghostMode ? 1 : 0}|${transparentMode ? 1 : 0}`;
  if (key === lastGhostKey) return;
  lastGhostKey = key;
  // Interact mode (toolkit.cjs, Ctrl+Alt+Y): the desk holds the mouse until Esc.
  const shouldInteract = forceInteractive || !ghostMode || !transparentMode || cursorOverCompanion() || cursorOverInteractive();
  const shouldIgnore = !shouldInteract;
  if (shouldIgnore !== ignoringMouse) {
    ignoringMouse = shouldIgnore;
    // forward:true keeps mousemove flowing to the page while ignored, so Aitheros Online
    // hover states still track even in the pass-through areas.
    desktopWin.setIgnoreMouseEvents(shouldIgnore, { forward: true });
  }
}

let forceInteractive = false;
/** toolkit.cjs interact mode: true = this overlay takes every click until it is turned off. */
function setForceInteractive(on) {
  forceInteractive = Boolean(on);
  lastGhostKey = "";
  try { applyGhostTick(); } catch { /* the 60 ms loop applies it */ }
}

function startGhostLoop() {
  lastGhostKey = "";
  startCompanionWatch(); // idempotent: it returns when its own timer exists
  if (ghostTimer) return;
  ghostTimer = setInterval(applyGhostTick, 60);
}

function stopGhostLoop() {
  lastGhostKey = "";
  if (ghostTimer) {
    clearInterval(ghostTimer);
    ghostTimer = null;
  }
  if (isOpen() && ignoringMouse) {
    ignoringMouse = false;
    desktopWin.setIgnoreMouseEvents(false);
  }
}

// ── The tenant's own companion and the fairy never share a spot ─────────────────
// A tenant site may draw its own companion on every page (`[data-companion]`; GARG's
// goblin, bottom-right). The fairy is a native window above this one and rested on the
// same corner. Every few seconds the overlay is asked where that element is; the fairy
// keeps out of the box (orb-window setReservedBox). No element, a hidden one, or a
// closed overlay: no box, and the fairy is where the owner left it.
const COMPANION_PROBE = "(function(){try{var e=document.querySelector('[data-companion]');if(!e)return null;"
  + "var r=e.getBoundingClientRect();if(!(r.width>0&&r.height>0))return null;"
  + "return{x:r.left,y:r.top,width:r.width,height:r.height}}catch(_){return null}})()";
let companionTimer = null;
let companionBox = null; // the last answer, for /desktop/status
/** The page's own fairy (Veil os-fairy.tsx) is the SECOND cluster the owner saw. Inside
 *  the desk's windows the desk fairy is the one cluster, so the page's is not drawn. */
const HIDE_PAGE_FAIRY_CSS = "[data-os-fairy-root]{display:none !important}";
const pageFairyHidden = new WeakSet(); // webContents with the rule in this page load
function hidePageFairy(win) {
  try {
    const wc = win.webContents;
    if (pageFairyHidden.has(wc)) return; // one rule per load (it was one per 2.5 s: ~1,400 an hour)
    pageFairyHidden.add(wc);
    void wc.insertCSS(HIDE_PAGE_FAIRY_CSS).catch(() => { pageFairyHidden.delete(wc); });
  } catch { /* window gone */ }
}
/** A new page load drops inserted rules: the next hidePageFairy inserts again. */
function forgetPageFairy(win) {
  try { pageFairyHidden.delete(win.webContents); } catch { /* window gone */ }
}
/** The AitherOS window the fairy rides: the app window while it is up, else none. */
function rideWindow() {
  return isAppOpen() && appWin.isVisible() && !appWin.isMinimized() ? appWin : null;
}
// The workspace's own companion (GARG's goblin) is HIDDEN until the person shows it
// (owner 2026-11-13: "hide them by default"; the switch is orb.json tenantCompanion,
// companion-menu.cjs). One inserted rule per page load, removed when it is shown.
const HIDE_TENANT_COMPANION_CSS = "[data-companion]{display:none !important}";
const tenantCssKeys = new WeakMap(); // webContents -> insertCSS key
function tenantCompanionVisible() {
  try { return require("./orb-window.cjs").tenantCompanionVisible(); } catch { return false; }
}
// One chain per page: an insert and a remove never interleave, and each step re-reads
// what is WANTED after its await (a Hide then a Show inside one insert lands shown).
const tenantCssChains = new WeakMap();
function applyTenantCompanion(win) {
  if (!win || win.isDestroyed()) return Promise.resolve();
  const wc = win.webContents;
  const next = (tenantCssChains.get(wc) || Promise.resolve()).then(async () => {
    if (win.isDestroyed()) return;
    const key = tenantCssKeys.get(wc);
    try {
      if (tenantCompanionVisible()) {
        if (key) {
          tenantCssKeys.delete(wc);
          await wc.removeInsertedCSS(key);
        }
      } else if (!key) {
        const inserted = await wc.insertCSS(HIDE_TENANT_COMPANION_CSS);
        if (!win.isDestroyed()) tenantCssKeys.set(wc, inserted);
        if (tenantCompanionVisible()) await applyTenantCompanionNow(win);
      }
    } catch { /* the page is loading or gone: the next load applies it */ }
  });
  tenantCssChains.set(wc, next);
  return next;
}
/** The wanted state changed while an insert was in flight: undo it in the same step. */
async function applyTenantCompanionNow(win) {
  const wc = win.webContents;
  const key = tenantCssKeys.get(wc);
  if (key && tenantCompanionVisible()) {
    tenantCssKeys.delete(wc);
    try { await wc.removeInsertedCSS(key); } catch { /* gone */ }
  }
}
/** A page load drops every inserted rule: forget the key, then apply again. */
function reapplyTenantCompanion(win) {
  if (!win || win.isDestroyed()) return;
  ensureCompanionListener();
  const wc = win.webContents;
  tenantCssChains.set(wc, (tenantCssChains.get(wc) || Promise.resolve()).then(() => { tenantCssKeys.delete(wc); }));
  void applyTenantCompanion(win);
}
function syncTenantCompanion() {
  if (isOpen()) void applyTenantCompanion(desktopWin);
  if (isAppOpen()) void applyTenantCompanion(appWin);
}
let companionListening = false;
function ensureCompanionListener() {
  if (companionListening) return;
  companionListening = true;
  try { require("./orb-window.cjs").onCompanionsChange(() => syncTenantCompanion()); } catch { /* no fairy in this process */ }
}

// Right click on the workspace's own companion: the desk's companion menu (the
// preload sends this only for a `[data-companion]` element, from our own windows).
ipcMain.on("living-desktop:companion-menu", (event, point) => {
  const own = (isOpen() && event.sender === desktopWin.webContents) || (isAppOpen() && event.sender === appWin.webContents);
  if (!own) return;
  const p = point && typeof point === "object" ? point : {};
  const at = Number.isFinite(p.x) && Number.isFinite(p.y) && (p.x || p.y) ? { x: p.x, y: p.y } : screen.getCursorScreenPoint();
  try { require("./orb-window.cjs").openCompanionMenu("tenant", { at }); } catch { /* no fairy in this process */ }
});

// A press on the companion holds the overlay interactive until release (10 s at most),
// and the companion's own box always takes the mouse: the goblin drags and clicks.
let companionHoldUntil = 0;
ipcMain.on("living-desktop:companion-hold", (event, on) => {
  if (!isOpen() || event.sender !== desktopWin.webContents) return;
  companionHoldUntil = on === true ? Date.now() + 10_000 : 0;
});
function cursorOverCompanion() {
  if (Date.now() < companionHoldUntil) return true;
  const box = companionBox;
  if (!box || !tenantCompanionVisible()) return false;
  const c = screen.getCursorScreenPoint();
  return c.x >= box.x && c.x <= box.x + box.width && c.y >= box.y && c.y <= box.y + box.height;
}

function syncFairyDock() {
  try { void require("./orb-window.cjs").setDockWindow(rideWindow()); } catch { /* no fairy in this process */ }
}
async function probeCompanion() {
  let box = null;
  // The companion is asked of the window the fairy rides, else of the overlay.
  const host = rideWindow() || (isOpen() && desktopWin.isVisible() ? desktopWin : null);
  if (host) {
    try {
      const rect = await host.webContents.executeJavaScript(COMPANION_PROBE, false);
      if (!host.isDestroyed()) box = require("./orb-core.cjs").pageRectOnScreen(rect, host.getContentBounds());
    } catch { /* the page is loading or gone: no box this round */ }
  }
  companionBox = box;
  try { require("./orb-window.cjs").setReservedBox(box); } catch { /* no fairy in this process */ }
  return box;
}
function startCompanionWatch() {
  if (companionTimer) return;
  companionTimer = setInterval(() => {
    if (isOpen()) hidePageFairy(desktopWin); // idempotent: the same rule again changes nothing
    void probeCompanion();
  }, 2500);
  if (typeof companionTimer.unref === "function") companionTimer.unref();
}

// ── Session (why the shell shows "sign in" instead of user@) ─────────────────────
// This window is its OWN browser profile (the persist: partition) — the login living in
// the owner's normal Chrome never reaches it. desk-session.cjs decides what the
// partition's aither_auth_token should be: the cookie it holds if Identity still
// accepts it, else the user's own login from ~/.aither/auth.json (adk login / Set up
// Aither), else the vault's portal token (the owner box's last resort). A cookie is
// never trusted on presence alone: a revoked one used to block every refresh.
const deskSession = require("./desk-session.cjs");

/** Who the windows are signed in as. Never carries a token. */
let account = { signedIn: false, username: "", source: "", state: "unknown", checkedAt: 0 };
const ACCOUNT_RECHECK_MS = 5 * 60 * 1000;
const accountListeners = new Set();
function setAccount(next) {
  const changed = next.signedIn !== account.signedIn || next.username !== account.username;
  account = { ...next, checkedAt: Date.now() };
  if (changed) {
    for (const fn of accountListeners) {
      try {
        fn(accountStatus());
      } catch {
        /* a listener must never break the session plane */
      }
    }
  }
}
function accountStatus() {
  return {
    signedIn: account.signedIn, username: account.username, source: account.source, state: account.state,
    line: deskSession.accountLine(account),
  };
}
function onAccountChange(fn) {
  accountListeners.add(fn);
  return () => accountListeners.delete(fn);
}

const PLATFORM_SHADOW_HOSTS = new Set([
  "aitherium.com",
  "www.aitherium.com",
  "api.aitherium.com",
  "app.aitherium.com",
]);

function isCanonicalPlatformCookie(c) {
  return Boolean(
    c
    && String(c.domain || "").toLowerCase() === deskSession.COOKIE_DOMAIN
    && (c.path || "/") === "/"
    && c.httpOnly === false
    && c.value,
  );
}

function isPlatformShadowCookie(c) {
  const dom = String(c?.domain || "").toLowerCase();
  return Boolean(c && PLATFORM_SHADOW_HOSTS.has(dom));
}

async function partitionCookieState() {
  try {
    const ses = session.fromPartition(PARTITION);
    const cookies = await ses.cookies.get({ name: deskSession.COOKIE_NAME });
    // Strict canonical match: ONLY Domain=.aitherium.com (httpOnly:false, path:"/").
    // A host-only cookie on idp.aitherium.com (httpOnly:true) or apex aitherium.com
    // is NOT sent to app.aitherium.com and must NEVER satisfy the platform cookie check.
    const hit = cookies.find(isCanonicalPlatformCookie);
    const hasShadow = cookies.some(isPlatformShadowCookie);
    let hasSignedOut = false;
    try {
      const markers = await ses.cookies.get({ name: "aither_signed_out" });
      hasSignedOut = Array.isArray(markers) && markers.some((c) => {
        const d = String(c?.domain || "").toLowerCase();
        return d === deskSession.COOKIE_DOMAIN || PLATFORM_SHADOW_HOSTS.has(d);
      });
    } catch { /* ignore */ }
    return { token: hit ? hit.value : "", dirty: Boolean(hasShadow || hasSignedOut) };
  } catch (err) {
    log(`cookie check failed: ${err}`);
    return { token: "", dirty: false };
  }
}

async function partitionCookieToken() {
  return (await partitionCookieState()).token;
}

async function hasSessionCookie() {
  return Boolean(await partitionCookieToken());
}

let localGpuCorsWired = false;
function ensureLocalGpuCors() {
  if (localGpuCorsWired) return;
  localGpuCorsWired = true;
  try {
    const ses = session.fromPartition(PARTITION);
    const urls = [
      "http://127.0.0.1:8126/*", "http://localhost:8126/*",
      "http://127.0.0.1:8000/*", "http://localhost:8000/*",
      "http://127.0.0.1:8098/*", "http://localhost:8098/*",
      "http://127.0.0.1:10000/*", "http://localhost:10000/*",
    ];
    ses.webRequest.onHeadersReceived({ urls }, (details, callback) => {
      const headers = { ...(details.responseHeaders || {}) };
      let origin = "*";
      try {
        if (details.initiator && details.initiator.startsWith("https://")) origin = details.initiator;
        else if (details.referrer) origin = new URL(details.referrer).origin;
      } catch { /* fallback '*' */ }
      headers["Access-Control-Allow-Origin"] = [origin];
      headers["Access-Control-Allow-Methods"] = ["GET, POST, OPTIONS"];
      headers["Access-Control-Allow-Headers"] = ["Content-Type, Authorization"];
      headers["Access-Control-Allow-Private-Network"] = ["true"];
      if (details.method === "OPTIONS" && details.statusCode === 404) {
        callback({ statusLine: "HTTP/1.1 204 No Content", responseHeaders: headers });
        return;
      }
      callback({ responseHeaders: headers });
    });
  } catch { /* session optional in unit tests */ }
}

async function setPartitionToken(token, expiresAt = null) {
  const ses = session.fromPartition(PARTITION);
  // Evict stale host-only shadows and signed-out markers so the canonical
  // Domain=.aitherium.com cookie is the single slot Veil reads (lib/auth-cookie.ts).
  for (const url of ["https://aitherium.com", "https://www.aitherium.com", "https://api.aitherium.com",
    "https://app.aitherium.com"]) {
    try { await ses.cookies.remove(url, deskSession.COOKIE_NAME); } catch { /* not there */ }
  }
  for (const url of ["https://aitherium.com", "https://app.aitherium.com"]) {
    try { await ses.cookies.remove(url, "aither_signed_out"); } catch { /* not there */ }
  }
  await ses.cookies.set(deskSession.cookieDetails(token, { expiresAt }));
}

async function clearPartitionToken() {
  const ses = session.fromPartition(PARTITION);
  // Every variant: the apex host-only shadow and the canonical domain cookie.
  // app.aitherium.com is the page host since 2026-10-04: a host-only shadow there would
  // survive Sign out and still read as signed in (partitionCookieToken matches any
  // *.aitherium.com cookie).
  for (const url of ["https://aitherium.com", "https://www.aitherium.com", "https://api.aitherium.com",
    "https://app.aitherium.com"]) {
    try {
      await ses.cookies.remove(url, deskSession.COOKIE_NAME);
    } catch {
      /* not there */
    }
  }
}

// ── Vault rung (owner-approved 2026-08-25) ────────────────────────────────────────
// On the owner's own fleet box the vault holds the platform's portal session token
// (AITHER_PORTAL_TOKEN). It is now the LAST rung -- after the cookie and the user's own
// auth.json -- and runs only when both are missing or dead. Materialized with the
// sanctioned vault reader (--to-file, never stdout) into a temp file read and deleted
// here; the value never reaches a transcript, a log, or an env var. On a machine with
// no monorepo checkout the reader is absent and this rung yields nothing.
const PORTAL_TOKEN_FILE = path.join(os.tmpdir(), "desk-portal-token");
// The vault reader executes in the DISTRO (WSL) and refuses Windows-style --to-file
// targets ("C:/... is a relative directory named C:") — hand it the same physical
// file via its /mnt/c spelling; main reads and deletes it by the Windows path.
const PORTAL_TOKEN_FILE_DISTRO =
  "/mnt/c/" + PORTAL_TOKEN_FILE.replace(/\\/g, "/").replace(/^[A-Za-z]:\//, "");
const VAULT_READER = (process.env.AITHER_SECRET_TOOL || "").trim();
async function readVaultPortalToken() {
  if (!VAULT_READER || !fs.existsSync(VAULT_READER)) return "";
  // Cap the reader wait: opening a window must never stall on a slow/hung vault.
  await new Promise((resolve) => {
    const { spawn } = require("node:child_process");
    const child = spawn(
      "python",
      [VAULT_READER, "AITHER_PORTAL_TOKEN", "--to-file", PORTAL_TOKEN_FILE_DISTRO],
      { stdio: "ignore", windowsHide: true },
    );
    const cap = setTimeout(() => {
      log("portal token reader exceeded 5s — skipping the vault rung this time");
      try {
        child.kill();
      } catch {
        /* already gone */
      }
      resolve();
    }, 5000);
    child.on("exit", () => {
      clearTimeout(cap);
      resolve();
    });
    child.on("error", () => {
      clearTimeout(cap);
      resolve();
    });
  });
  try {
    const token = fs.readFileSync(PORTAL_TOKEN_FILE, "utf-8").trim();
    fs.unlinkSync(PORTAL_TOKEN_FILE);
    return token;
  } catch {
    try {
      fs.unlinkSync(PORTAL_TOKEN_FILE);
    } catch {
      /* already gone */
    }
    return "";
  }
}

/**
 * Make the partition signed-in if any rung can, and record who it is. `force`
 * re-validates even a cookie checked a moment ago (Sign in, an explicit reload).
 */
// An explicit Sign out holds until an explicit Sign in: without this the next window
// open would re-link auth.json and the owner could never leave. (In-run only; a desk
// restart links again, the way every other local tool reads auth.json.)
let userSignedOut = false;

async function syncPortalSessionCookie({ force = false, useVault = true } = {}) {
  const { token: cookieToken, dirty: cookieDirty } = await partitionCookieState();
  if (userSignedOut && !force) return accountStatus();
  if (!force && !cookieDirty && cookieToken && account.signedIn && Date.now() - account.checkedAt < ACCOUNT_RECHECK_MS) {
    return accountStatus();
  }
  let verdict;
  try {
    verdict = await deskSession.resolveSession({
      cookieToken,
      authStore: () => deskSession.readAuthStoreToken(),
      authStores: () => deskSession.readAuthStoreTokens(),
      vault: useVault ? readVaultPortalToken : async () => "",
      check: (t) => deskSession.checkToken(t),
    });
  } catch (err) {
    log(`session resolve failed: ${err}`);
    return accountStatus();
  }
  try {
    if (verdict.action === "set") {
      await setPartitionToken(verdict.token, verdict.expiresAt);
      log(`session set in the window partition from ${verdict.source} (${verdict.state})`);
    } else if (verdict.action === "keep") {
      if ((force || cookieDirty) && cookieToken) {
        // Evict any stale host-only shadows (e.g. on app.aitherium.com) and re-assert the
        // canonical Domain=.aitherium.com cookie so a shadow cannot bounce Veil to /login.
        await setPartitionToken(cookieToken);
      } else {
        const ses = session.fromPartition(PARTITION);
        for (const u of ["https://aitherium.com", "https://app.aitherium.com"]) {
          try { await ses.cookies.remove(u, "aither_signed_out"); } catch { /* not there */ }
        }
      }
    } else if (verdict.action === "clear") {
      await clearPartitionToken();
      log("the window partition's session was rejected by Identity and nothing replaced it — cleared");
    }
  } catch (err) {
    log(`session write failed: ${err}`);
  }
  const signedIn = verdict.action === "keep" || verdict.action === "set";
  setAccount({ signedIn, username: verdict.username || "", source: verdict.source, state: verdict.state });
  if (signedIn && verdict.identity) await adoptWorkspaceHost(verdict.identity);
  return accountStatus();
}

// ── The user's own workspace (desk-tenant-auto.cjs) ─────────────────────────────
// The signed-in account belongs to a workspace whose host declares it: Desk moves there
// with no desk-tenant.json to write by hand. The adopter is shared with main (the Online
// tab's own sign-in reaches it too); every window follows its ONE change notice below.
const deskTenantAuto = require("./desk-tenant-auto.cjs");
const APEX_BASE_URL = "https://aitherium.com/";
async function adoptWorkspaceHost(identity) {
  if (process.env.LIVING_DESKTOP_URL || !identity) return false;
  const result = await deskTenantAuto.adoptIdentity(identity);
  return Boolean(result.adopted || result.cleared);
}
/** The tenant changed (adopted, replaced, or forgotten): move the base, then the windows. */
function followTenant() {
  TENANT = deskTenant.currentTenant();
  if (process.env.LIVING_DESKTOP_URL) return false;
  const next = deskTenant.overlayBaseUrl(TENANT, APEX_BASE_URL);
  if (next === BASE_URL) return false;
  BASE_URL = next;
  log(`workspace host is now ${new URL(BASE_URL).hostname} (from the signed-in account)`);
  // A window already showing a page moves now; one still opening loads the new base.
  if (isOpen() && desktopWin.webContents.getURL()) void desktopWin.loadURL(urlFor(transparentMode)).catch(() => {});
  if (isAppOpen() && appWin.webContents.getURL()) void appWin.loadURL(desktopAppUrl()).catch(() => {});
  return true;
}
deskTenantAuto.onWorkspaceChange(() => followTenant());

/** Reload every open window so the shell re-reads the session it now has. */
function reloadSignedInWindows() {
  if (isOpen()) void desktopWin.loadURL(urlFor(transparentMode));
  if (isAppOpen()) void appWin.loadURL(desktopAppUrl());
}

let signInRunning = null;
/**
 * "Sign in…" -- for BOTH windows, the AitherDesktop app as much as the overlay.
 * 1. A login this machine already has (auth.json / vault) is used with no browser.
 * 2. Otherwise the desk's own OIDC sign-in opens in the SYSTEM browser, which already
 *    holds the idp.aitherium.com session, so nothing is typed; the new desk session
 *    goes to auth.json and into the windows.
 * 3. If that cannot run, the old in-window aitherium.com/login page, in the window
 *    the owner is looking at, with a cookie watch that returns him to the desktop.
 */
function beginSignIn() {
  if (signInRunning) return signInRunning;
  userSignedOut = false;
  signInRunning = (async () => {
    try {
      const now = await syncPortalSessionCookie({ force: true });
      if (now.signedIn) {
        log(`sign-in: already signed in (${now.source}) — reloading the windows`);
        if (!isOpen() && !isAppOpen()) showDesktopApp();
        else reloadSignedInWindows();
        return now;
      }
      log("sign-in: no usable login on this machine — opening the browser sign-in");
      const got = await deskSession.signInWithBrowser({ openExternal: (url) => shell.openExternal(url) });
      await setPartitionToken(got.token, got.expiresAt);
      const checked = await deskSession.checkToken(got.token);
      got.token = null;
      setAccount({ signedIn: true, username: got.username, source: `browser:${got.via}`, state: "valid" });
      if (checked.identity) await adoptWorkspaceHost(checked.identity);
      log(`sign-in: signed in via the browser (${got.via}); auth.json updated`);
      if (!isOpen() && !isAppOpen()) showDesktopApp();
      else reloadSignedInWindows();
      return accountStatus();
    } catch (err) {
      log(`sign-in: browser sign-in did not complete (${err && err.code ? err.code : err}) — in-window login`);
      signInInWindow();
      return accountStatus();
    } finally {
      signInRunning = null;
    }
  })();
  return signInRunning;
}

let signInPoll = null;
function signInInWindow() {
  const target = isAppOpen() ? appWin : showLivingDesktop();
  void target.loadURL(PORTAL_LOGIN_URL);
  // Portal's open-redirect guard strips foreign returnUrls, so instead of trusting a
  // bounce-back we watch for the cookie to appear and return to the desktop ourselves.
  if (signInPoll) clearInterval(signInPoll);
  const startedAt = Date.now();
  signInPoll = setInterval(async () => {
    if ((!isOpen() && !isAppOpen()) || Date.now() - startedAt > 10 * 60 * 1000) {
      clearInterval(signInPoll);
      signInPoll = null;
      return;
    }
    if (await hasSessionCookie()) {
      clearInterval(signInPoll);
      signInPoll = null;
      log("sign-in detected (aither_auth_token set in partition) — returning to the desktop");
      await syncPortalSessionCookie({ force: true, useVault: false });
      reloadSignedInWindows();
    }
  }, 2000);
}

/** Sign the WINDOWS out (the partition cookie). auth.json is adk's; it stays. */
async function signOut() {
  userSignedOut = true;
  await clearPartitionToken();
  // A workspace that sign-in picked goes with the account (a hand-written one stays).
  deskTenantAuto.signedOut();
  setAccount({ signedIn: false, username: "", source: "", state: "signed-out" });
  log("signed out of the window partition");
  reloadSignedInWindows();
  return accountStatus();
}

function log(line) {
  try {
    fs.appendFileSync(LOG_FILE, `[${new Date().toISOString()}] ${line}\n`);
  } catch {
    /* logging must never break the overlay */
  }
}

/** What a popped-out Chat window shares with the desktop that opened it (chat-popout.cjs). */
function popoutBase() {
  return { partition: PARTITION, preload: path.join(__dirname, "living-desktop-preload.cjs") };
}

function isAitheriumFamily(rawUrl) {
  try {
    const { protocol, hostname } = new URL(rawUrl);
    if (protocol !== "https:") return false;
    return hostname === "aitherium.com" || hostname.endsWith(".aitherium.com");
  } catch {
    return false;
  }
}

function isOpen() {
  return Boolean(desktopWin && !desktopWin.isDestroyed());
}

/** Blank-page probe on the REAL window: capture and measure pixel spread. The attempt-1
 *  failure mode was a uniformly white page that every "did it load" signal called
 *  healthy — only looking at the pixels separates "rendered the Aitheros Online" from
 *  "rendered nothing". Appended to the log, never popped up anywhere. */
async function probeRendered(win) {
  try {
    const image = await win.webContents.capturePage();
    const { width, height } = image.getSize();
    if (!width || !height) {
      log("PROBE: capturePage returned an empty image — cannot judge");
      return;
    }
    const bitmap = image.toBitmap(); // BGRA
    let min = 255;
    let max = 0;
    let opaque = 0;
    const stride = 4 * 97; // sample ~1/97 of pixels — cheap and plenty
    for (let i = 0; i + 3 < bitmap.length; i += stride) {
      const lum = (bitmap[i] + bitmap[i + 1] + bitmap[i + 2]) / 3;
      if (lum < min) min = lum;
      if (lum > max) max = lum;
      if (bitmap[i + 3] > 8) opaque += 1;
    }
    const spread = max - min;
    const verdict =
      spread < 8 && opaque > 0
        ? `SUSPECT-BLANK (uniform lum ${min.toFixed(0)}..${max.toFixed(0)})`
        : `RENDERED (lum spread ${spread.toFixed(0)}, sampled opaque px ${opaque})`;
    log(`PROBE ${win.webContents.getURL()} -> ${verdict}`);
  } catch (err) {
    log(`PROBE failed: ${err}`);
  }
}

/** ── Stage Manager: OS focus of this window IS attention on the overlay ────────
 *  When the user clicks another app or the bare Windows desktop, this window LOSES OS
 *  FOCUS -- the same gesture awconnect's bridge reports from a page click for the
 *  browser overlay (living-os-bridge.js posts os-host-focus on a background
 *  pointerdown). Forward it to the Veil shell (`os-host-focus`, via the preload),
 *  which collapses its windows into the stage strip and brings them back on refocus
 *  (overlay-host.ts subscribeHostFocus -> desktop.tsx). Ghost mode keeps the pixels
 *  below clickable; this keeps the WINDOWS honest about where attention actually is.
 *  Its own function so a unit test can drive it with a fake window. */
function wireHostFocus(win, { onChrome = () => cursorOnChrome(win) } = {}) {
  const send = (focused) => {
    if (win.isDestroyed()) return;
    try { win.webContents.send("living-desktop:host-focus", focused); } catch { /* closing */ }
  };
  // A click into a window this one OWNS (the Aither Browser inside Online,
  // browser-in-online.cjs) is attention staying in the OS, not leaving it: sweeping the
  // windows aside would hide the very browser the owner just clicked.
  const children = () => {
    try { return typeof win.getChildWindows === "function" ? win.getChildWindows() : []; } catch { return []; }
  };
  win.on("blur", () => {
    // A native <select> popup, a file picker or an IME window takes OS focus from this
    // window while the click that opened it landed on OS chrome. That is attention
    // staying in the OS: sweeping the windows aside closed the Documents window every
    // time a customer opened its "Move to" dropdown (customer report, 2026-10-20).
    if (onChrome()) return;
    if (!children().length) return send(false);
    setTimeout(() => {
      if (win.isDestroyed()) return;
      const inside = children().some((c) => c && !c.isDestroyed() && c.isFocused());
      if (!inside) send(false);
    }, 60);
  });
  win.on("focus", () => send(true));
}

function createWindow() {
  const { workArea } = screen.getPrimaryDisplay();
  const win = new BrowserWindow({
    x: workArea.x,
    y: workArea.y,
    width: workArea.width,
    height: workArea.height,
    frame: false,
    transparent: true,
    backgroundColor: "#00000000",
    hasShadow: false,
    roundedCorners: false,
    // NOT alwaysOnTop: the avatar windows are alwaysOnTop and must float ABOVE the
    // Aitheros Online, the way they float above everything else.
    skipTaskbar: false, // a real surface the owner alt-tabs to and can close from the taskbar
    title: deskTenant.decorateTitle("AitherOS Aitheros Online", TENANT),
    webPreferences: {
      partition: PARTITION,
      preload: path.join(__dirname, "living-desktop-preload.cjs"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  // Keep the overlay inside the aitherium family; anything else goes to the system
  // browser instead of hijacking the overlay surface.
  // Preserve stable window title on Linux so Hyprland transparent/noblur windowrules never drop off.
  if (process.platform === "linux") {
    win.on("page-title-updated", (event) => event.preventDefault());
  }
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isAitheriumFamily(url)) return chatPopout.openHandlerAnswer(url, popoutBase());
    void shell.openExternal(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, targetUrl) => {
    if (!isAitheriumFamily(targetUrl)) {
      event.preventDefault();
      void shell.openExternal(targetUrl);
    }
  });

  // A new page has not said where its UI is yet: forget the last page's layout.
  win.webContents.on("did-navigate", () => {
    hitState.regions = [];
    hitState.dock = null;
    hitState.reportedAt = 0;
    pointProbe = null;
  });
  win.webContents.on("did-fail-load", (_e, code, desc, failedUrl, isMainFrame) => {
    if (isMainFrame) log(`did-fail-load ${failedUrl}: ${code} ${desc}`);
  });
  win.webContents.on("did-finish-load", () => {
    forgetPageFairy(win);
    hidePageFairy(win);
    reapplyTenantCompanion(win);
    // Local-node probing consent (owner-approved 2026-08-25): the shell's detector
    // (Veil local-node-optin.ts) only probes loopback after an explicit opt-in, and
    // this overlay partition starts with none — so the owner's own shell "detects no
    // local services" while the fleet runs on the same box. Desk is the owner's own
    // installed app on the owner's own machine: opening the Aitheros Online FROM Desk
    // is the explicit act, so grant it here per load. (The probes still need the
    // adk/awnode loopback ports to be UP; granting only removes the consent gate, it
    // cannot invent a service.)
    win.webContents
      .executeJavaScript(
        "try{localStorage.setItem('aither-local-node-probe-optin','1')}catch(e){}; true;",
      )
      .catch(() => {});
    setTimeout(() => {
      if (!win.isDestroyed()) void probeRendered(win);
    }, 4000);
    // Push the Desk snapshot once the shell has booted its listeners.
    setTimeout(() => {
      if (!win.isDestroyed()) pushDeskState();
    }, 2000);
  });

  // Frameless window needs a way out that doesn't depend on the page: Esc hides it.
  win.webContents.on("before-input-event", (_event, input) => {
    if (input.type === "keyDown" && input.key === "Escape") hideLivingDesktop();
  });

  win.on("closed", () => {
    stopGhostLoop();
    desktopWin = null;
    notifyVisibility();
  });
  win.on("show", () => { startGhostLoop(); notifyVisibility(); });
  win.on("hide", () => { stopGhostLoop(); notifyVisibility(); });
  wireHostFocus(win);

  log(`opening ${urlFor(transparentMode)} (transparent=${transparentMode}, ghost=${ghostMode})`);
  // Link the session BEFORE the first paint so the shell never flashes signed-out.
  void (async () => {
    const acct = await syncPortalSessionCookie();
    if (win.isDestroyed()) return;
    // Computed AFTER the sync: it may have adopted the account's workspace host.
    await win.loadURL(urlFor(transparentMode));
    log(acct.signedIn
      ? `session linked (${acct.source}) — shell will see ${acct.username || "the signed-in account"}`
      : "NO usable session — shell renders signed-out; use Sign in from the tray or the AitherOS Online menu");
  })();
  startGhostLoop();
  return win;
}

// The overlay came up or went away: the Aither Browser's strip steps aside while it is
// up (browser-taskbar.cjs stripOwner -- one taskbar on screen, the overlay's dock).
const visibilityListeners = new Set();
function onVisibilityChange(fn) {
  if (typeof fn !== "function") return () => {};
  visibilityListeners.add(fn);
  return () => visibilityListeners.delete(fn);
}
function notifyVisibility() {
  for (const fn of visibilityListeners) {
    try { fn(); } catch (e) { log(`visibility listener: ${(e && e.message) || e}`); }
  }
}

function showLivingDesktop() {
  if (isOpen()) {
    desktopWin.show();
    desktopWin.focus();
    return desktopWin;
  }
  desktopWin = createWindow();
  return desktopWin;
}

/**
 * Bring an ALREADY-OPEN overlay forward without taking focus (a notification, when the
 * user allowed that -- overlay-policy.cjs). Never creates the window: a notice must not
 * be the thing that opens a full-screen surface. @returns {boolean} raised
 */
function raiseLivingDesktop() {
  if (!isOpen()) return false;
  if (!desktopWin.isVisible()) desktopWin.showInactive();
  if (typeof desktopWin.moveTop === "function") desktopWin.moveTop();
  return true;
}

function hideLivingDesktop() {
  if (isOpen()) desktopWin.hide();
}

function toggleLivingDesktop() {
  if (isOpen() && desktopWin.isVisible()) {
    hideLivingDesktop();
  } else {
    showLivingDesktop();
  }
}

function setSolidBackground(solid) {
  transparentMode = !solid;
  // Overlay-vs-solid is the page's own `?mode=overlay` switch, so flipping it is a
  // reload with the other URL — not a CSS patch that drifts with Veil deploys.
  if (isOpen()) void desktopWin.loadURL(urlFor(transparentMode));
}

// The overlay's menu rows are RECORDS in command-registry.cjs (group `desktop`),
// rendered onto the tray, every body's menu and the palette. This module used to
// export a hand-built menu fragment for them; the 09-13 consolidation deleted its
// two call sites and it sat here with zero callers for a week, which is how the
// overlay became unreachable by hand. What stays here is the STATE those rows
// read (desktopStatus) and the setters they call.
function setGhostMode(on) {
  ghostMode = Boolean(on);
  applyGhostTick();
}

function reloadLivingDesktop() {
  if (isOpen()) desktopWin.webContents.reload();
}

// ── Desk -> Aitheros Online state channel ──────────────────────────────────────────────
// main.cjs registers a snapshot provider (decision cards, avatar slots, agents,
// relay feed); the overlay receives the latest snapshot on every load and whenever
// main calls pushDeskState(). The page-side listener is the Veil OS
// (overlay-host/os-client listens for { __aither: 'desk-state' } postMessages —
// the same family as the os-regions protocol the preload already relays).
let deskStateProvider = null;
function setDeskStateProvider(fn) {
  deskStateProvider = fn;
}
/**
 * The overlay frames an open browser as an OS window (browser-in-online.cjs): only its
 * copy of the snapshot says `browser.frame`. The browser's own pinned Online tab gets the
 * plain snapshot, so it never frames the window it lives in.
 */
function framedForOverlay(snapshot) {
  const b = snapshot && snapshot.browser;
  if (!b || typeof b !== "object" || !b.open) return snapshot;
  return { ...snapshot, browser: { ...b, frame: true } };
}
function pushDeskState() {
  if (typeof deskStateProvider !== "function") return;
  const targets = [...(isOpen() ? [desktopWin.webContents] : []), ...extraHostContents()];
  if (!targets.length) return;
  const snapshot = deskStateProvider();
  if (!snapshot) return;
  const overlayWc = isOpen() ? desktopWin.webContents : null;
  for (const wc of targets) {
    try { wc.send("living-desktop:desk-state", wc === overlayWc && desktopWin.isVisible() ? framedForOverlay(snapshot) : snapshot); } catch { /* gone mid-push */ }
  }
}

/**
 * The Online session signed in or out: tell every desk-hosted OS page. The preload turns
 * a sign-out into os-token {token:null} + os-identity {identity:null} (contract C2) and a
 * sign-in into a fresh os-token.
 */
function pushHostAuth(signedIn) {
  const own = [desktopWin, appWin].filter((w) => w && !w.isDestroyed()).map((w) => w.webContents);
  for (const wc of [...own, ...extraHostContents()]) {
    try { wc.send("living-desktop:auth", Boolean(signedIn)); } catch { /* gone mid-push */ }
  }
}

/** The shared thread moved: every desk-hosted OS page follows (the preload posts os-thread). */
/** Ask every desk-hosted OS page to run an os-command (Veil allowlists it: awsh.open). */
function pushOsCommand(id, args = {}) {
  const own = [desktopWin, appWin].filter((w) => w && !w.isDestroyed()).map((w) => w.webContents);
  for (const wc of [...own, ...extraHostContents()]) {
    try { wc.send("living-desktop:os-command", { id: String(id || ""), args }); } catch { /* gone mid-push */ }
  }
}

function pushHostThread(threadId) {
  const own = [desktopWin, appWin].filter((w) => w && !w.isDestroyed()).map((w) => w.webContents);
  for (const wc of [...own, ...extraHostContents()]) {
    try { wc.send("living-desktop:thread", String(threadId || "")); } catch { /* gone mid-push */ }
  }
}

// ── The AitherDesktop APP window ────────────────────────────────────────────────────
// Shell Reconciliation Phase 1 (2026-12-21): NEVER force legacy `?shell=aither-desktop`
// (which booted broken DesktopTerminal `Failed to fetch` + fake FileManagerPro inside
// a real OS). Load the canonical Living OS / App Hub with `?host=awnix|desk` so
// duplicate taskbars step aside and Terminal/Files delegate to the native host.
const DESKTOP_APP_SHELL = "";
let appWin = null;

function nativeHostId() {
  if (process.platform === "linux" && (process.env.HYPRLAND_INSTANCE_SIGNATURE || process.env.AWNIX_HOST === "1")) {
    return "awnix";
  }
  return "desk";
}

/** "" on reconciled apex/tenant shells (no legacy ?shell=aither-desktop override). */
function desktopAppShell() {
  return deskTenant.appWindowShell(TENANT, BASE_URL, DESKTOP_APP_SHELL);
}

// `app` opens one window on arrival; `?host=awnix|desk` tells Veil a local host owns OS chrome.
function desktopAppUrl(app = "") {
  try {
    const url = new URL(BASE_URL);
    url.searchParams.delete("mode");
    const shellForApp = desktopAppShell();
    if (shellForApp) url.searchParams.set("shell", shellForApp);
    else url.searchParams.delete("shell");
    if (!url.searchParams.get("host")) url.searchParams.set("host", nativeHostId());
    if (app) url.searchParams.set("app", app);
    return url.href;
  } catch {
    return BASE_URL;
  }
}

function isAppOpen() {
  return appWin != null && !appWin.isDestroyed();
}

function showDesktopApp({ app = "" } = {}) {
  if (isAppOpen()) {
    if (appWin.isMinimized()) appWin.restore();
    // The shells read `?app=` once per load, so a named app needs a navigation.
    if (app) void appWin.loadURL(desktopAppUrl(app));
    appWin.show();
    appWin.focus();
    return appWin;
  }
  ensureLocalGpuCors();
  const { workArea, size, scaleFactor } = screen.getPrimaryDisplay();
  const termWinMod = require("./terminal-window.cjs");
  const appZoom = typeof termWinMod.defaultTerminalZoom === "function"
    ? termWinMod.defaultTerminalZoom({ platform: process.platform, displayWidth: (size && size.width) || 0, scaleFactor: scaleFactor || 1 })
    : 1.0;
  const hostMode = nativeHostId();
  appWin = new BrowserWindow({
    width: Math.min(1440, workArea.width - 80),
    height: Math.min(900, workArea.height - 80),
    minWidth: 960,
    minHeight: 600,
    show: false,
    frame: true,
    autoHideMenuBar: true,
    backgroundColor: "#0b0d12",
    title: deskTenant.decorateTitle("AitherOS Hub", TENANT),
    webPreferences: {
      partition: PARTITION,
      preload: path.join(__dirname, "living-desktop-preload.cjs"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      zoomFactor: appZoom,
    },
  });
  appWin.webContents.on("dom-ready", () => {
    if (!appWin || appWin.isDestroyed()) return;
    try { appWin.webContents.setZoomFactor(appZoom); } catch { /* ignore */ }
    // Stamp data-host="desk" (and sessionStorage) pre-hydration so Veil immediately drops
    // duplicate web taskbars & marketing chrome even before awnix-specific Veil builds deploy.
    appWin.webContents
      .executeJavaScript(
        `try{document.documentElement.setAttribute('data-host',${JSON.stringify(hostMode)});` +
          `sessionStorage.setItem('aither-host',${JSON.stringify(hostMode)});}catch(e){};true;`,
      )
      .catch(() => {});
    appWin.webContents
      .insertCSS("[data-os-dock],[data-site-nav],[data-site-footer],[data-chrome='ticker']{display:none !important;}:root{--os-dock-h:0px !important;}")
      .catch(() => {});
  });
  appWin.webContents.setWindowOpenHandler(({ url }) => {
    if (isAitheriumFamily(url)) return chatPopout.openHandlerAnswer(url, popoutBase());
    void shell.openExternal(url);
    return { action: "deny" };
  });
  appWin.webContents.on("will-navigate", (event, targetUrl) => {
    if (!isAitheriumFamily(targetUrl)) {
      event.preventDefault();
      void shell.openExternal(targetUrl);
    }
  });
  appWin.webContents.on("did-fail-load", (_e, code, desc, failedUrl, isMainFrame) => {
    if (isMainFrame) log(`[app] did-fail-load ${failedUrl}: ${code} ${desc}`);
  });
  // The apex boots through a landing ("AI that runs on hardware you own" / Enter
  // the OS) unless THIS TAB already reached the desktop this session — Veil's
  // os-client.tsx keys that on sessionStorage 'aither-os-session'. A fresh
  // Electron window is a fresh tab, so the owner got the marketing hero instead
  // of the desktop (screenshot, 2026-09-08 09:40). Mark the session booted on
  // the first load and reload ONCE; the second load lands on the desktop stage.
  let bootSkipped = false;
  appWin.webContents.on("did-finish-load", () => {
    appWin.webContents
      .executeJavaScript(
        "try{localStorage.setItem('aither-local-node-probe-optin','1')}catch(e){};" +
          "(function(){try{if(sessionStorage.getItem('aither-os-session'))return 'booted';" +
          "sessionStorage.setItem('aither-os-session','1');return 'marked'}catch(e){return 'no-storage'}})();",
      )
      .then((state) => {
        if (state === "marked" && !bootSkipped && appWin && !appWin.isDestroyed()) {
          bootSkipped = true;
          log("[app] first load reached the landing; session marked booted, reloading to the desktop stage");
          appWin.webContents.reload();
        }
      })
      .catch(() => {});
  });
  appWin.once("ready-to-show", () => {
    appWin.maximize();
    appWin.show();
    appWin.focus();
  });
  // On Windows 11 with auto-hide taskbar, a maximized window extends flush to the
  // physical bottom edge so the popped-up Windows taskbar clips the bottom ~32px of
  // the Living OS dock. Reserve --sab so dock.tsx's pb-[var(--sab)] lifts the bar above it.
  let winAutoHideCssKey = null;
  const syncWinAutoHideDockInset = () => {
    if (process.platform !== "win32" || !appWin || appWin.isDestroyed()) return;
    let need = false;
    try {
      if (appWin.isMaximized()) {
        const disp = screen.getDisplayMatching(appWin.getBounds());
        if (disp && disp.bounds && disp.workArea) {
          need = disp.workArea.y + disp.workArea.height >= disp.bounds.y + disp.bounds.height - 2;
        }
      }
    } catch { /* display metrics optional */ }
    const wc = appWin.webContents;
    if (need && !winAutoHideCssKey) {
      wc.insertCSS(":root{--sab:40px !important;--os-dock-h:calc(3.5rem + 40px) !important;}")
        .then((k) => { winAutoHideCssKey = k; })
        .catch(() => {});
    } else if (!need && winAutoHideCssKey) {
      const k = winAutoHideCssKey;
      winAutoHideCssKey = null;
      wc.removeInsertedCSS(k).catch(() => {});
    }
  };
  appWin.webContents.on("did-finish-load", () => {
    winAutoHideCssKey = null;
    forgetPageFairy(appWin);
    hidePageFairy(appWin);
    reapplyTenantCompanion(appWin);
    syncWinAutoHideDockInset();
  });
  for (const event of ["maximize", "unmaximize", "restore", "moved"]) {
    appWin.on(event, syncWinAutoHideDockInset);
  }
  for (const event of ["show", "hide", "minimize", "restore"]) appWin.on(event, () => syncFairyDock());
  appWin.on("closed", () => {
    appWin = null;
    syncFairyDock();
  });
  log(`[app] opening ${desktopAppUrl(app)}`);
  void (async () => {
    await syncPortalSessionCookie();
    // Computed AFTER the sync: it may have adopted the account's workspace host.
    if (appWin && !appWin.isDestroyed()) await appWin.loadURL(desktopAppUrl(app));
  })();
  return appWin;
}

/** Which of the two surfaces are up — for the deck rows, MCP and the bridge. */
function desktopStatus() {
  return {
    overlay: { open: isOpen(), visible: isOpen() && desktopWin.isVisible(), shell: shellId, ghost: ghostMode, transparent: transparentMode },
    app: { open: isAppOpen(), visible: isAppOpen() && appWin.isVisible(), shell: desktopAppShell() || "workspace" },
    url: BASE_URL,
    companion: companionBox, // where the tenant site draws its own companion, screen DIP
    companionShown: tenantCompanionVisible(),
    fairyDock: (() => { try { return require("./orb-window.cjs").__dock(); } catch { return null; } })(),
    shells: SHELL_CHOICES.map((c) => ({ id: c.id, label: c.label })),
  };
}

/** Close the AitherDesktop app window (the console's "reattach"). No-op when absent. */
function closeDesktopApp() {
  if (appWin && !appWin.isDestroyed()) appWin.close();
}

/**
 * Make the shared partition signed-in if it can be, and say whether it is.
 *
 * For any surface that shows aitherium.com from this partition WITHOUT being the
 * overlay window -- today the console's AitherOS Online pane. The overlay ran
 * syncPortalSessionCookie() before its own load; the pane ran nothing, so with no
 * cookie already in the partition it loaded the apex signed-out and the owner got
 * the marketing landing page inside his own console (screenshot, 2026-09-20).
 */
async function ensureDesktopSession({ force = false, useVault = true } = {}) {
  const acct = await syncPortalSessionCookie({ force, useVault });
  return acct.signedIn;
}

/** Refresh who the windows are signed in as WITHOUT opening one (tray label at boot).
 *  Cookie and auth.json only: the vault rung waits until a window actually opens. */
function refreshAccount() {
  return syncPortalSessionCookie({ useVault: false });
}

module.exports = {
  setForceInteractive,
  ensureDesktopSession,
  portalLoginUrl: () => PORTAL_LOGIN_URL,
  openLivingDesktop: showLivingDesktop, // kept for older callers
  closeDesktopApp,
  showLivingDesktop,
  showDesktopApp,
  desktopStatus,
  desktopAppUrl,
  isAppOpen,
  setShell,
  SHELL_CHOICES,
  DESKTOP_APP_SHELL,
  hideLivingDesktop,
  raiseLivingDesktop,
  toggleLivingDesktop,
  setSolidBackground,
  setGhostMode,
  reloadLivingDesktop,
  beginSignIn,
  signOut,
  accountStatus,
  onAccountChange,
  refreshAccount,
  setDeskStateProvider,
  setOverlayHost,
  setExtraHosts,
  pushDeskState,
  framedForOverlay,
  pushHostAuth,
  pushHostThread,
  pushOsCommand,
  isOpen,
  /** The overlay is up and on screen (browser-in-online.cjs: inside Online only then). */
  isOverlayVisible: () => isOpen() && desktopWin.isVisible(),
  onVisibilityChange,
  wireHostFocus,
  LOG_FILE,
};
