"use strict";

/**
 * terminal-window.cjs -- main's half of aither://terminal (the awsh layer).
 *
 * The page asks; this answers over terminal-client.cjs and streams each attached
 * session's events back to the ONE webContents that attached it. Every handler
 * refuses a sender that is not an aither://terminal page: a shell is the most
 * powerful thing the desk can hand out, so no other pane, web tab or window may
 * reach these channels even if a preload were mis-wired.
 */

const path = require("node:path");
const {
  installHyprlandMinimizeBridge,
  restoreHyprlandWindow,
} = require("./hyprland-minimize.cjs");
const { createTerminalClient } = require("./terminal-client.cjs");
const { DAEMON } = require("./sessions-client.cjs");

function electron() {
  return require("electron");
}

let wired = false;
let clientImpl = null;
let termWin = null;
/**
 * The browser window's dock verbs (browser-window.cjs installs {run(action, arg)}):
 * open/close/toggle the bottom dock, pop a session out to a full terminal tab.
 */
let dockHost = null;
function setDockHost(host) {
  dockHost = host && typeof host.run === "function" ? host : null;
}
/**
 * Who hears about a session being attached or detached: the browser window records the
 * ids on the STAGE that was active (browser-window.cjs), so a stage remembers the shells
 * it was working in. Optional; absent everywhere but the browser.
 */
let sessionWatcher = null;
function setSessionWatcher(fn) {
  sessionWatcher = typeof fn === "function" ? fn : null;
}
/** `${webContentsId}:${sessionId}` -> AbortController of its stream. */
const streams = new Map();

function client() {
  if (!clientImpl) clientImpl = createTerminalClient();
  return clientImpl;
}

/** Is this sender the terminal page? (aither://terminal/, any path or query) */
function fromTerminalPage(sender) {
  try {
    const url = new URL(sender.getURL());
    return url.protocol === "aither:" && url.hostname === "terminal";
  } catch {
    return false;
  }
}

function stopStream(key) {
  const ctl = streams.get(key);
  if (ctl) ctl.abort();
  streams.delete(key);
}

const MIN_ZOOM = 0.7;
const MAX_ZOOM = 2.5;
const ZOOM_STEP = 0.1;

/**
 * Default zoom factor for standalone AitherShell windows.
 * On Linux XWayland with Hyprland `force_zero_scaling = true` on HiDPI panels
 * (e.g. 2560x1600 @ 1.333x reported to Electron as width>=2200, scaleFactor=1),
 * 1.0 renders tiny 1:1 physical pixels — default to 1.35 so UI + xterm match native scale.
 */
function defaultTerminalZoom({ platform = process.platform, displayWidth = 0, scaleFactor = 1 } = {}) {
  const sf = Number(scaleFactor) || 1;
  const w = Number(displayWidth) || 0;
  if (platform === "linux" && sf <= 1.05 && w >= 2200) {
    return w >= 3200 ? 1.6 : 1.35;
  }
  return 1.0;
}

function clampZoom(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return 1.0;
  return Math.round(Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, n)) * 100) / 100;
}

function nextZoomFactor(current, action, base = 1.0) {
  const cur = clampZoom(Number.isFinite(Number(current)) ? Number(current) : base);
  const act = String(action || "").trim().toLowerCase();
  if (act === "in" || act === "plus" || act === "+") return clampZoom(cur + ZOOM_STEP);
  if (act === "out" || act === "minus" || act === "-") return clampZoom(cur - ZOOM_STEP);
  if (act === "reset" || act === "0") return clampZoom(base);
  const parsed = Number(act);
  if (Number.isFinite(parsed) && parsed > 0) return clampZoom(parsed);
  return cur;
}

function zoomActionForInput(input) {
  if (!input || input.type !== "keyDown") return null;
  if (!(input.control || input.meta) || input.alt) return null;
  const key = String(input.key || "");
  const code = String(input.code || "");
  if (key === "=" || key === "+" || code === "Equal" || code === "NumpadAdd") return "in";
  if (key === "-" || key === "_" || code === "Minus" || code === "NumpadSubtract") return "out";
  if (key === "0" || code === "Digit0" || code === "Numpad0") return "reset";
  return null;
}

/**
 * Tab management shortcuts for standalone AitherShell windows so Chromium never
 * hijacks Ctrl+W (window close) or Ctrl+Tab before the tab strip handles them.
 * @returns {null | {action: string, arg?: number}}
 */
function tabShortcutForInput(input) {
  if (!input || input.type !== "keyDown") return null;
  if (!(input.control || input.meta) || input.alt) return null;
  const key = String(input.key || "");
  const lower = key.toLowerCase();
  if (key === "Tab") return { action: input.shift ? "prev-tab" : "next-tab" };
  if (input.shift) {
    if (lower === "t") return { action: "reopen-closed" };
    if (lower === "a") return { action: "tab-search" };
    if (lower === "w") return { action: "close-tab" };
    return null;
  }
  if (lower === "t") return { action: "new-tab" };
  if (lower === "w") return { action: "close-tab" };
  if (/^[1-9]$/.test(key)) return { action: "tab-index", arg: Number(key) };
  return null;
}

function resolveSenderBaseZoom() {
  try {
    const scr = electron().screen;
    const disp = scr && typeof scr.getPrimaryDisplay === "function" ? scr.getPrimaryDisplay() : null;
    if (disp) {
      return defaultTerminalZoom({
        platform: process.platform,
        displayWidth: (disp.size && disp.size.width) || 0,
        scaleFactor: disp.scaleFactor || 1,
      });
    }
  } catch { /* headless / tests */ }
  return 1.0;
}

function applyTerminalZoom(webContents, action, base = resolveSenderBaseZoom()) {
  if (!webContents || (typeof webContents.isDestroyed === "function" && webContents.isDestroyed())) {
    return { ok: false, error: "terminal window unavailable" };
  }
  const cur = typeof webContents.getZoomFactor === "function" ? webContents.getZoomFactor() : base;
  const next = nextZoomFactor(cur, action, base);
  if (typeof webContents.setZoomFactor === "function") webContents.setZoomFactor(next);
  const pct = Math.round((next / (base || 1.0)) * 100);
  try {
    if (typeof webContents.send === "function") {
      webContents.send("desk:terminal-zoom-changed", { factor: next, base, pct });
    }
  } catch { /* ignore */ }
  return { ok: true, factor: next, base, pct };
}

/** The handler table, pure over an injected client so it is testable without Electron. */
function terminalHandlers(c = client(), { isTerminal = fromTerminalPage, dock = () => dockHost, onSession = () => sessionWatcher } = {}) {
  const guard = (fn) => async (event, ...args) => {
    if (!event || !event.sender || !isTerminal(event.sender)) return { ok: false, error: "not the terminal page" };
    try {
      return await fn(event, ...args);
    } catch (error) {
      return { ok: false, error: String((error && error.message) || error) };
    }
  };
  /** Tell the watcher (the active stage's record) that a session came or went. Never breaks a session. */
  const note = (id, action) => {
    const watch = onSession();
    if (typeof watch !== "function") return;
    try { watch(String(id || ""), action); } catch { /* recording is bookkeeping, never terminal I/O */ }
  };
  return {
    "desk:terminal-harnesses": guard(() => c.harnesses()),
    /** Machines a node shell can open (ssh_config aliases + online tailnet peers). */
    "desk:terminal-nodes": guard(() => c.nodes()),
    "desk:terminal-list": guard(() => c.list()),
    /** Claude Code tabs the daemon DISCOVERED (not its own): resumable here, never typed into. */
    "desk:terminal-external": guard(() => c.external()),
    "desk:terminal-resume": guard((_e, id, cwd) => c.resume(id, { cwd })),
    /** The bottom dock's window verbs; a terminal page with no browser window gets a refusal. */
    "desk:terminal-dock": guard((_e, action, arg) => {
      const host = dock();
      if (!host) return { ok: false, error: "no browser window holds a terminal dock" };
      return host.run(String(action || ""), arg == null ? null : String(arg));
    }),
    "desk:terminal-create": guard((_e, opts) => c.create(opts || {})),
    "desk:terminal-input": guard((_e, id, text) => c.input(id, text)),
    "desk:terminal-resize": guard((_e, id, rows, cols) => c.resize(id, rows, cols)),
    "desk:terminal-interrupt": guard((_e, id) => c.interrupt(id)),
    "desk:terminal-close": guard(async (event, id) => {
      stopStream(`${event.sender.id}:${id}`);
      const closed = await c.close(id);
      // Only a session that really closed leaves the stage's list; a refusal keeps it.
      if (closed && closed.ok) note(id, "detach");
      return closed;
    }),
    /** Attach: stream events to this page from `since`; detach on page close or re-attach. */
    "desk:terminal-attach": guard((event, id, since) => {
      const sender = event.sender;
      const key = `${sender.id}:${id}`;
      stopStream(key);
      const ctl = new AbortController();
      streams.set(key, ctl);
      if (typeof sender.once === "function") sender.once("destroyed", () => stopStream(key));
      const send = (payload) => {
        if (!sender.isDestroyed || !sender.isDestroyed()) sender.send("desk:terminal-event", id, payload);
      };
      note(id, "attach");
      void c.stream(id, since, (ev) => send({ type: "event", event: ev }), ctl.signal).then((r) => {
        if (streams.get(key) === ctl) streams.delete(key);
        if (!ctl.signal.aborted) send({ type: "end", ok: Boolean(r && r.ok), error: r && r.error });
      });
      return { ok: true };
    }),
    "desk:terminal-detach": guard((event, id) => {
      stopStream(`${event.sender.id}:${id}`);
      note(id, "detach");
      return { ok: true };
    }),
    "desk:terminal-context-live": guard(() => c.contextLive({ compact: true })),
    "desk:terminal-capture-mode": guard((_e, patch) => c.setCaptureMode(patch || {})),
    "desk:terminal-zoom": guard((event, action) => {
      const act = String(action || "get").trim().toLowerCase();
      const base = resolveSenderBaseZoom();
      if (act === "get") {
        const cur = typeof event.sender.getZoomFactor === "function" ? event.sender.getZoomFactor() : base;
        return { ok: true, factor: clampZoom(cur), base, pct: Math.round((clampZoom(cur) / (base || 1.0)) * 100) };
      }
      return applyTerminalZoom(event.sender, act, base);
    }),
    "desk:terminal-open-in-browser": guard((_e, id) => {
      const cleanId = String(id || "").trim();
      const target = cleanId
        ? `${DAEMON}/shell?attach=${encodeURIComponent(cleanId)}`
        : `${DAEMON}/shell`;
      try {
        void electron().shell.openExternal(target);
        return { ok: true, url: target };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    }),
  };
}

function ensureTerminalIpc() {
  if (wired) return;
  wired = true;
  const { ipcMain } = electron();
  for (const [channel, handler] of Object.entries(terminalHandlers())) ipcMain.handle(channel, handler);
}

/**
 * Open or focus the dedicated native Electron AitherShell window (`aither://terminal/`).
 * Bypasses `browser-window.cjs` shell.openExternal punts so the owner always gets a real,
 * multi-tab obsidian xterm.js desktop terminal backed by :8362.
 */
function openTerminalWindow({ harness = "", cwd = "", attach = "", newTab = false } = {}) {
  ensureTerminalIpc();
  const { BrowserWindow } = electron();
  const internal = require("./browser-internal.cjs");
  const browserWindow = require("./browser-window.cjs");
  if (typeof browserWindow.ensureInternalSession === "function") {
    browserWindow.ensureInternalSession();
  }

  const cleanHarness = String(harness || "").trim();
  const cleanCwd = String(cwd || "").trim();
  const cleanAttach = String(attach || "").trim();
  const wantNewTab = Boolean(newTab);

  if (termWin && !termWin.isDestroyed()) {
    if (termWin.isMinimized()) termWin.restore();
    termWin.show();
    termWin.focus();
    restoreHyprlandWindow({ matchTitle: "AitherShell", matchClass: "Desk" });
    try { termWin.webContents.focus(); } catch { /* ignore */ }
    try {
      termWin.webContents.send("desk:terminal-command", {
        attach: cleanAttach,
        harness: cleanHarness,
        cwd: cleanCwd,
        newTab: wantNewTab,
        ensureLive: !cleanAttach && !cleanHarness && !wantNewTab,
      });
    } catch { /* window still loading */ }
    return { ok: true, reused: true, windowId: termWin.id };
  }

  const params = new URLSearchParams();
  if (cleanAttach) params.set("attach", cleanAttach);
  else if (cleanHarness) params.set("harness", cleanHarness);
  else if (wantNewTab) params.set("harness", "terminal");
  else params.set("autostart", "terminal");
  if (cleanCwd) params.set("cwd", cleanCwd);
  const url = `aither://terminal/${params.toString() ? "?" + params.toString() : ""}`;

  const baseZoom = resolveSenderBaseZoom();
  const win = new BrowserWindow({
    title: "AitherShell",
    width: 1280,
    height: 820,
    minWidth: 640,
    minHeight: 420,
    frame: true,
    resizable: true,
    maximizable: true,
    minimizable: true,
    backgroundColor: "#07090f",
    autoHideMenuBar: true,
    show: true,
    webPreferences: {
      partition: internal.INTERNAL_PARTITION,
      preload: path.join(__dirname, "terminal-preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      zoomFactor: baseZoom,
    },
  });
  termWin = win;
  installHyprlandMinimizeBridge(win, { matchTitle: "AitherShell", matchClass: "Desk" });
  win.webContents.on("before-input-event", (event, input) => {
    const zAct = zoomActionForInput(input);
    if (zAct) {
      event.preventDefault();
      applyTerminalZoom(win.webContents, zAct, baseZoom);
      return;
    }
    const tAct = tabShortcutForInput(input);
    if (tAct) {
      event.preventDefault();
      try {
        win.webContents.send("desk:terminal-command", { tabAction: tAct.action, arg: tAct.arg });
      } catch { /* window still loading */ }
    }
  });
  win.on("focus", () => {
    if (!win.isDestroyed()) {
      try { win.webContents.focus(); } catch { /* ignore */ }
    }
  });
  win.webContents.once("dom-ready", () => {
    if (!win.isDestroyed()) {
      try { win.webContents.setZoomFactor(baseZoom); } catch { /* ignore */ }
    }
  });
  win.webContents.once("did-finish-load", () => {
    if (!win.isDestroyed()) {
      win.focus();
      try { win.webContents.focus(); } catch { /* ignore */ }
    }
  });
  win.on("closed", () => {
    if (termWin === win) termWin = null;
  });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  void win.loadURL(url).catch(() => {});
  return { ok: true, reused: false, windowId: win.id, url };
}

function getTerminalWindow() {
  return termWin && !termWin.isDestroyed() ? termWin : null;
}

module.exports = {
  applyTerminalZoom,
  defaultTerminalZoom,
  ensureTerminalIpc,
  fromTerminalPage,
  getTerminalWindow,
  nextZoomFactor,
  openTerminalWindow,
  setDockHost,
  setSessionWatcher,
  tabShortcutForInput,
  terminalHandlers,
  zoomActionForInput,
};
