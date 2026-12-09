"use strict";

/** Preload for the Aitheros Online overlay window.
 *
 *  The Aitheros Online shell in `?mode=overlay` publishes its interactive hit-rects every
 *  ~60ms as `postMessage({ __aither: 'os-regions', regions, dock }, '*')` to its parent
 *  (Veil `src/components/os/os-client.tsx` — the same protocol AitherConnect's browser
 *  overlay consumes to clip its iframe). Loaded TOP-LEVEL here, `window.parent` IS the
 *  window, so the page posts to itself and this listener receives it. We forward the
 *  rects to the main process, which flips `setIgnoreMouseEvents` per cursor position —
 *  that is what makes the real Windows desktop clickable THROUGH the overlay everywhere
 *  Aitheros Online isn.t drawing a window/dock. */

const { ipcRenderer, contextBridge } = require("electron");

// window.aitherDeskVerbs (version 1) -- the Veil Ctrl+K palette shows the desk's verbs
// only when this exists (aitherone-canvas desk.ts deskVerbs()). Every call needs a
// HUMAN gesture moments ago (a page script cannot pin or start ink on its own), and
// main validates the card through pin-item.cjs before anything is pinned.
function humanGesture() {
  const activation = navigator.userActivation;
  return Boolean(activation && activation.isActive);
}
function deskVerb(verb, extra) {
  if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs a click or key press" });
  return ipcRenderer.invoke("living-desktop:desk-verb", { verb, ...extra })
    .catch((error) => ({ ok: false, error: String((error && error.message) || error) }));
}
try {
  contextBridge.exposeInMainWorld("aitherDeskVerbs", Object.freeze({
    version: 1,
    pin: (item) => {
      const i = item && typeof item === "object" ? item : {};
      // Only the card's own fields cross; main re-reads them through normalizePinItem.
      const card = {
        kind: String(i.kind || ""), src: String(i.src || "").slice(0, 20000), title: String(i.title || "").slice(0, 160),
        ...(i.widget ? { widget: String(i.widget).slice(0, 40) } : {}),
        ...(i.bounds && typeof i.bounds === "object" ? { bounds: {
          x: Number(i.bounds.x) || 0, y: Number(i.bounds.y) || 0,
          width: Number(i.bounds.width) || 0, height: Number(i.bounds.height) || 0 } } : {}),
      };
      return deskVerb("pin", { item: card });
    },
    ink: () => { void deskVerb("ink", {}); },
    gif: (query) => { void deskVerb("gif", { query: String(query || "").slice(0, 100) }); },
    canvas: () => { void deskVerb("canvas", {}); },
  }));
} catch { /* contextIsolation off (an old host): the page simply sees no desk verbs */ }

// Right click on the workspace's own companion (`[data-companion]`, GARG's goblin):
// the desk's companion menu -- Hide this, Hide all, Show all, the doors, quiet, quit
// (owner 2026-11-13). Capture phase, so the page's own handler never eats it.
window.addEventListener("contextmenu", (event) => {
  const target = event && event.target;
  const hit = target && typeof target.closest === "function" ? target.closest("[data-companion]") : null;
  if (!hit) return;
  event.preventDefault();
  event.stopPropagation();
  // Where the click was, so the menu opens AT the companion (screen DIP).
  ipcRenderer.send("living-desktop:companion-menu", { x: Number(event.screenX) || 0, y: Number(event.screenY) || 0 });
}, true);

// Dragging the companion: the overlay keeps the mouse from press to release, so the
// click-through loop cannot drop the drag halfway (owner 2026-11-13: "the goblin can't
// be dragged or moved properly").
window.addEventListener("pointerdown", (event) => {
  const target = event && event.target;
  const hit = target && typeof target.closest === "function" ? target.closest("[data-companion]") : null;
  if (hit) ipcRenderer.send("living-desktop:companion-hold", true);
}, true);
for (const name of ["pointerup", "pointercancel", "blur"]) {
  window.addEventListener(name, () => ipcRenderer.send("living-desktop:companion-hold", false), true);
}

let lastRegionsAt = 0;
window.addEventListener("message", (event) => {
  const data = event && event.data;
  if (!data || data.__aither !== "os-regions") return;
  lastRegionsAt = Date.now();
  ipcRenderer.send("living-desktop:regions", {
    regions: Array.isArray(data.regions) ? data.regions : [],
    dock: data.dock && typeof data.dock === "object" ? data.dock : null,
  });
});

// The point probe (2026-10-16): a page that sends no os-regions (a tenant's workspace
// page) used to make the whole overlay swallow the customer's desktop. While the window
// ignores the mouse, Windows still forwards mousemove here; this reports what the element
// under the cursor PAINTS (it and up to 11 ancestors), and main's overlay-hit.cjs decides
// whether that is UI (take the click) or bare backdrop (let Windows have it).
// Skip completely while the page IS actively reporting os-regions (avoids 25 Hz forced
// getComputedStyle layout recalcs on AitherOS Online).
const alphaOf = (color) => {
  const m = /rgba?\(([^)]+)\)/.exec(String(color || ""));
  if (!m) return String(color || "") === "transparent" ? 0 : 1;
  const parts = m[1].split(/[\s,/]+/).filter(Boolean);
  return parts.length >= 4 ? Number(parts[3]) || 0 : 1;
};
let lastPointAt = 0;
window.addEventListener("mousemove", (event) => {
  const now = Date.now();
  if (lastRegionsAt && now - lastRegionsAt < 1500) return;
  if (now - lastPointAt < 80) return;
  lastPointAt = now;
  try {
    const vw = Math.max(1, window.innerWidth);
    const vh = Math.max(1, window.innerHeight);
    const chain = [];
    let el = document.elementFromPoint(event.clientX, event.clientY);
    while (el && el !== document.body && el !== document.documentElement && chain.length < 12) {
      const cs = window.getComputedStyle(el);
      const r = el.getBoundingClientRect();
      chain.push({
        tag: String(el.tagName || "").toLowerCase().slice(0, 16),
        role: String(el.getAttribute("role") || "").slice(0, 16),
        bgAlpha: alphaOf(cs.backgroundColor),
        bgImage: cs.backgroundImage !== "none",
        borderWidth: parseFloat(cs.borderTopWidth) || 0,
        borderAlpha: alphaOf(cs.borderTopColor),
        opacity: Number(cs.opacity),
        pointerEvents: cs.pointerEvents,
        area: Math.min(1, (Math.max(0, r.width) * Math.max(0, r.height)) / (vw * vh)),
      });
      el = el.parentElement;
    }
    ipcRenderer.send("living-desktop:point", { x: event.clientX, y: event.clientY, chain });
  } catch {
    /* a page mid-teardown */
  }
}, { passive: true, capture: true });

// Desk -> Aitheros Online state channel (2026-08-25): main pushes the Desk snapshot
// (decision cards, avatar slots, agents, relay feed) and this forwards it into the
// page as a postMessage the Veil shell can listen for — the same family as the
// os-regions protocol above, so the shell treats the overlay as a connected host
// rather than a dumb window.
ipcRenderer.on("living-desktop:desk-state", (_event, payload) => {
  window.postMessage(Object.assign({ __aither: "desk-state" }, payload), "*");
});

// Desk -> Aitheros Online OS focus (2026-10-06): "attention left the overlay"
// (the window blurred -- another app or the bare Windows desktop has focus) and
// its return. Same shape as the channels above; the Veil shell answers it with
// the Stage Manager collapse / restore (overlay-host.ts subscribeHostFocus).
// Anything but an explicit false reads as focused: a garbled send never hides windows.
ipcRenderer.on("living-desktop:host-focus", (_event, focused) => {
  window.postMessage({ __aither: "os-host-focus", focused: focused !== false }, "*");
});

// ONE identity (2026-10-09): the Online session signed in or out. Out reaches the OS as
// token:null + identity:null (contract C2: every surface drops the bearer); in, as a
// fresh bearer from main. Posted only to this window, pinned to its origin.
ipcRenderer.on("living-desktop:auth", async (_event, signedIn) => {
  const origin = window.location.origin;
  if (signedIn !== true) {
    window.postMessage({ __aither: "os-token", token: null }, origin);
    window.postMessage({ __aither: "os-identity", identity: null }, origin);
    return;
  }
  const res = await ipcRenderer.invoke("living-desktop:host-token").catch(() => null);
  if (res && typeof res.token === "string" && res.token) window.postMessage({ __aither: "os-token", token: res.token }, origin);
});

// ONE THREAD: main moved the shared thread (another OS page, the overlay, the connect panel).
ipcRenderer.on("living-desktop:thread", (_event, threadId) => {
  if (typeof threadId !== "string" || !threadId) return;
  window.postMessage({ __aither: "os-thread", threadId, source: "desk" }, window.location.origin);
});

// awsh from anywhere: main asks the OS to open a surface (the Aither Browser's Ctrl+K).
// Only the fixed ids Veil's os-command.ts accepts mean anything; Veil re-checks.
ipcRenderer.on("living-desktop:os-command", (_event, cmd) => {
  const id = cmd && typeof cmd.id === "string" ? cmd.id : "";
  if (!id) return;
  const args = cmd.args && typeof cmd.args === "object" ? cmd.args : {};
  window.postMessage({ __aither: "os-command", id, args, source: "desk" }, window.location.origin);
});

// The desk as an overlay HOST (2026-10-03, overlay-browser-host.cjs). Veil's
// overlay-host.ts only spoke to a FRAMING parent (awconnect's iframe); this window
// loads AitherOS Online top-level, so it marks the document and answers the same
// protocol on the page's own window. Only messages the page posts to ITSELF, from
// its own origin, are relayed; replies go back pinned to that origin.
//
// ONE taskbar owner per context (2026-10-09, browser-taskbar.cjs stripOwner). Only the
// HOSTED BROWSER TAB -- the pinned Online tab, launched with DESK_TAB_ARG by
// browser-internal.cjs withDeskHost -- is also marked data-host="desk": the browser's
// strip owns the taskbar there, so Veil drops its dock. The desktop overlay window
// (Ctrl+Shift+D) loads this preload WITHOUT the argument and keeps its dock. The session
// key is what Veil's markHostChrome re-reads after hydration strips the attribute;
// browser-window.cjs clears both if the strip is switched off.
const DESK_TAB_ARG = "--aither-desk-surface=browser-tab";
const browserTab = typeof process === "object" && process && Array.isArray(process.argv)
  && process.argv.includes(DESK_TAB_ARG);
function markHost() {
  const d = document.documentElement;
  if (!d) return;
  d.setAttribute("data-aither-host", "desk");
  if (!browserTab) return;
  let ours = true;
  try {
    const stored = sessionStorage.getItem("aither-host");
    if (stored === null) sessionStorage.setItem("aither-host", "desk");
    else ours = stored === "desk"; // main cleared it (strip off) or another host owns it
  } catch { /* storage blocked: the attribute still holds this document */ }
  if (ours) d.setAttribute("data-host", "desk");
}
markHost();

// aither-host/1 (aither-host-protocol.json beside this file; the same bytes as Veil's
// and awconnect's copies). The OS says os-hello; the desk answers host-hello with the
// planes it serves and who draws the taskbar: the browser's strip in the hosted tab
// (DESK_TAB_ARG), the OS's own dock in the desktop overlay window. Kept inline: a
// sandboxed preload cannot require a local file. host-protocol.test.cjs pins it.
const HOST_PROTOCOL = "aither-host/1";
const DESK_PLANES = Object.freeze(["regions", "page", "context", "focus", "desk", "identity", "token", "thread",
  "daemon", "command"]);
function hostHello() {
  return { __aither: "host-hello", protocol: HOST_PROTOCOL, host: "desk", planes: DESK_PLANES.slice(),
    chrome: { taskbar: browserTab ? "host" : "os" } };
}
window.addEventListener("DOMContentLoaded", markHost);
window.addEventListener("load", markHost);

window.addEventListener("message", async (event) => {
  if (event.source !== window || event.origin !== window.location.origin) return;
  const data = event.data;
  if (!data || typeof data.__aither !== "string") return;
  const reply = (payload) => window.postMessage(payload, window.location.origin);
  if (data.__aither === "os-hello") {
    reply(hostHello());
    // ONE THREAD: tell the OS which shared conversation the desk is in, if it knows one.
    const t = await ipcRenderer.invoke("living-desktop:thread-get").catch(() => null);
    if (t && typeof t.threadId === "string" && t.threadId) reply({ __aither: "os-thread", threadId: t.threadId, source: "desk" });
  } else if (data.__aither === "os-daemon-call") {
    // awsh's Shell tab (target "harness" -> :8362) or a local-node call (the awconnect
    // overlay's allowlist), relayed by main, which holds every token. Always answered.
    // target "supervisor": the desk's own node supervisor (local-node.cjs, "Start on this
    // PC"). Reading its status is free; starting or stopping processes takes a real click.
    const target = data.target === "harness" || data.target === "supervisor" ? data.target : "node";
    const activation = navigator.userActivation;
    const res = target === "supervisor" && String(data.method || "GET").toUpperCase() !== "GET"
      && !(activation && activation.isActive)
      ? { ok: false, status: 403, error: "starting the node takes a click" }
      : await ipcRenderer.invoke("living-desktop:daemon-call", {
        target, method: data.method, path: data.path, body: data.body,
      }).catch((error) => ({ ok: false, error: String((error && error.message) || error) }));
    reply(Object.assign({}, res && typeof res === "object" ? res : { ok: false }, { __aither: "os-daemon-result", reqId: data.reqId }));
  } else if (data.__aither === "os-thread") {
    // The OS moved the thread. Our own post (source "desk") comes back here too: not news.
    if (data.source !== "desk" && typeof data.threadId === "string") ipcRenderer.send("living-desktop:thread", data.threadId);
  } else if (data.__aither === "os→page") {
    const result = await ipcRenderer.invoke("living-desktop:host-page", {
      action: data.action, selector: data.selector, text: data.text, key: data.key,
    }).catch((error) => ({ ok: false, error: String((error && error.message) || error) }));
    reply(Object.assign({}, result, { __aither: "page→os", reqId: data.reqId }));
  } else if (data.__aither === "os-token-request") {
    // ONE identity: the Online session's platform bearer, from main (the same source
    // as browser-overlay.cjs). {token:null} = signed out; an IPC failure posts nothing.
    const res = await ipcRenderer.invoke("living-desktop:host-token").catch(() => null);
    if (res && "token" in res) reply({ __aither: "os-token", token: res.token || null });
  } else if (data.__aither === "os-identity-request") {
    // The OS verifies WHO with its own session; the desk only ever says signed OUT.
    const res = await ipcRenderer.invoke("living-desktop:host-identity").catch(() => null);
    if (res && "identity" in res && res.identity === null) reply({ __aither: "os-identity", identity: null });
  } else if (data.__aither === "os-page-context-request") {
    const context = await ipcRenderer.invoke("living-desktop:host-context").catch(() => null);
    if (context) reply({ __aither: "os-page-context", context });
  } else if (data.__aither === "desk-window") {
    // The browser as an OS window (browser-in-online.cjs): where the OS drew its frame's
    // body, or that the frame went away. The overlay only -- the browser's own Online tab
    // never frames itself. Shaped here; main re-checks it and takes it from the overlay
    // window alone. No user gesture needed: the frame follows drags and the window manager.
    if (browserTab || data.id !== "browser") return;
    const state = ["shown", "hidden", "detached"].includes(data.state) ? data.state : "";
    if (!state) return;
    const r = data.rect && typeof data.rect === "object" ? data.rect : null;
    const rect = r && [r.x, r.y, r.w, r.h].every((n) => typeof n === "number" && Number.isFinite(n))
      ? { x: r.x, y: r.y, w: r.w, h: r.h } : null;
    // OS windows stacked above the browser's frame (z-order); at most 64, rects only.
    const occluders = Array.isArray(data.occluders) ? data.occluders.slice(0, 64)
      .filter((o) => o && [o.x, o.y, o.w, o.h].every((n) => typeof n === "number" && Number.isFinite(n)))
      .map((o) => ({ x: o.x, y: o.y, w: o.w, h: o.h })) : [];
    ipcRenderer.send("living-desktop:desk-window", { state, rect, focus: data.focus === true, occluders });
  } else if (data.__aither === "desk-browse") {
    // The OS's Browser app opening a URL in the desk's NATIVE Aither Browser (a new
    // owner tab -- never an agent's), instead of a remote session. Like desk-command it
    // opens a window, so it needs a HUMAN gesture moments ago; always answered, so the
    // page falls back to its remote session at once instead of waiting out a timeout.
    // main re-checks the URL (browser-policy sanitizeUrl: http/https only).
    const reqId = typeof data.reqId === "string" ? data.reqId.slice(0, 80) : "";
    const url = typeof data.url === "string" ? data.url.slice(0, 4096) : "";
    const activation = navigator.userActivation;
    const res = !activation || !activation.isActive
      ? { ok: false, error: "opening the Aither Browser needs a click or key press" }
      : await ipcRenderer.invoke("living-desktop:browse", url)
        .catch((error) => ({ ok: false, error: String((error && error.message) || error) }));
    const r = res && typeof res === "object" ? res : {};
    reply({ __aither: "desk-browse-result", reqId, ok: r.ok === true,
      url: typeof r.url === "string" ? r.url : "", error: typeof r.error === "string" ? r.error : "" });
  } else if (data.__aither === "desk-command") {
    // A HUMAN click only. "Let the agent continue" lifts the owner's pause, so a
    // page script must not be able to send it on its own: the page's transient
    // user activation is set only by a real click or key press, moments ago.
    const activation = navigator.userActivation;
    if (!activation || !activation.isActive) return;
    ipcRenderer.send("living-desktop:desk-command", String(data.id || ""));
  }
});
