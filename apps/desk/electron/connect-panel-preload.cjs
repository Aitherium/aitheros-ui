"use strict";

// Preload for the Aither Browser's RIGHT PANEL (real awcopilot sidepanel OR
// connect-panel.html fallback). Main checks the sender of every call (fromPanel).
const { contextBridge, ipcRenderer } = require("electron");

const tabListeners = new Set();
ipcRenderer.on("desk:browser-state", (_event, payload) => {
  for (const fn of tabListeners) {
    try { fn(payload); } catch { /* listener error isolated */ }
  }
});

const copilotBridge = {
  queryTabs: (q) => ipcRenderer.invoke("desk:copilot-tabs-query", q || {}),
  createTab: (opts) => ipcRenderer.invoke("desk:copilot-tab-create", opts || {}),
  readTab: (tabId) => ipcRenderer.invoke("desk:copilot-read-tab", tabId == null ? null : Number(tabId)),
  captureTab: () => ipcRenderer.invoke("desk:copilot-capture-tab"),
  deskSession: () => ipcRenderer.invoke("desk:copilot-desk-session"),
  onTabsChanged: (cb) => {
    if (typeof cb === "function") tabListeners.add(cb);
  },
};

function installAwcopilotBridge(b) {
  const loc = globalThis.location;
  const href = String((loc && loc.href) || "");
  const isLoopbackCopilot = /^http:\/\/127\.0\.0\.1:(9446|47931)\/copilot\//i.test(href);
  const isExtensionPanel = /^chrome-extension:\/\/[a-p]{32}\//i.test(href);
  if (!isLoopbackCopilot && !isExtensionPanel) return;
  if (!b) return;
  const c = globalThis.chrome = globalThis.chrome || {};
  if (c.__aitherBrowserNativeCopilot) return;
  function mkEvent() {
    const ls = [];
    return {
      addListener(fn) { if (typeof fn === "function" && !ls.includes(fn)) ls.push(fn); },
      removeListener(fn) { const i = ls.indexOf(fn); if (i >= 0) ls.splice(i, 1); },
      hasListener(fn) { return ls.includes(fn); },
      _emit(...args) { ls.slice().forEach((fn) => { try { fn(...args); } catch { /* ignore */ } }); },
    };
  }
  const onUpdated = mkEvent();
  const onActivated = mkEvent();
  const onRemoved = mkEvent();
  let lastActiveId = null;
  let lastUrl = "";
  let lastTitle = "";
  let lastAgent = "";
  if (typeof b.onTabsChanged === "function") {
    b.onTabsChanged((st) => {
      if (st && st.agy && st.agy.surface && globalThis.document && globalThis.document.documentElement) {
        globalThis.document.documentElement.dataset.surface = st.agy.surface;
      }
      const active = Array.isArray(st && st.tabs) ? st.tabs.find((t) => t && t.active) : null;
      if (!active) return;
      const curUrl = st.url || active.url || "";
      const curTitle = st.title || active.title || "";
      const curAgent = (st.agy && st.agy.activeAgent) || "";
      const changed = active.id !== lastActiveId || curUrl !== lastUrl || curTitle !== lastTitle || curAgent !== lastAgent;
      if (active.id !== lastActiveId) {
        lastActiveId = active.id;
        onActivated._emit({ tabId: active.id, windowId: 1 });
      }
      if (curUrl && (curUrl !== lastUrl || curTitle !== lastTitle)) {
        lastUrl = curUrl;
        lastTitle = curTitle;
        onUpdated._emit(active.id, { status: st.loading ? "loading" : "complete", url: curUrl, title: curTitle }, {
          id: active.id, windowId: 1, active: true, url: curUrl, title: curTitle, status: st.loading ? "loading" : "complete",
        });
      }
      if (changed) {
        lastAgent = curAgent;
        const detail = {
          tabId: active.id,
          url: curUrl,
          title: curTitle,
          loading: Boolean(st.loading),
          by: active.by || "you",
          activeAgent: curAgent,
          surface: (st.agy && st.agy.surface) || "obsidian",
          shellMode: (st.agy && st.agy.shellMode) || "agy",
          contextPushEnabled: Boolean(!st.agy || st.agy.contextPushEnabled !== false),
        };
        globalThis.__aitherBrowserActiveTab = detail;
        try {
          if (typeof globalThis.dispatchEvent === "function" && typeof globalThis.CustomEvent === "function") {
            globalThis.dispatchEvent(new globalThis.CustomEvent("aither:active-tab", { detail }));
          }
          if (typeof globalThis.postMessage === "function") {
            globalThis.postMessage({ type: "aither:active-tab", ...detail }, "*");
          }
        } catch { /* isolated */ }
      }
    });
  }
  c.tabs = {
    query(queryInfo, cb) {
      const p = Promise.resolve(b.queryTabs(queryInfo || {})).then((rows) => (Array.isArray(rows) ? rows : []));
      if (typeof cb === "function") p.then((rows) => { try { cb(rows); } catch { /* ignore */ } });
      return p;
    },
    create(opts, cb) {
      const p = Promise.resolve(b.createTab(opts || {})).then((tab) => tab || { id: 1, url: (opts && opts.url) || "" });
      if (typeof cb === "function") p.then((tab) => { try { cb(tab); } catch { /* ignore */ } });
      return p;
    },
    remove(_id, cb) { if (typeof cb === "function") cb(); return Promise.resolve(); },
    captureVisibleTab(_winId, _opts, cb) {
      const callback = typeof _opts === "function" ? _opts : typeof cb === "function" ? cb : null;
      const p = Promise.resolve(b.captureTab()).then((dataUrl) => {
        if (!dataUrl) throw new Error("no visible tab to capture");
        return dataUrl;
      });
      if (callback) p.then((u) => callback(u), () => callback(undefined));
      return p;
    },
    onUpdated,
    onActivated,
    onRemoved,
  };
  c.scripting = {
    getRegisteredContentScripts: () => Promise.resolve([]),
    registerContentScripts: () => Promise.resolve(),
    unregisterContentScripts: () => Promise.resolve(),
    executeScript(injection) {
      const tabId = injection && injection.target ? injection.target.tabId : null;
      return Promise.resolve(b.readTab(tabId)).then((res) => [{
        frameId: 0,
        result: res && typeof res === "object" ? res : { ok: false, reason: "tab-unreadable" },
      }]);
    },
  };
  c.windows = c.windows || {
    WINDOW_ID_CURRENT: -2,
    getCurrent(cb) { const w = { id: 1, focused: true }; if (typeof cb === "function") cb(w); return Promise.resolve(w); },
    getAll(cb) { const ws = [{ id: 1, focused: true }]; if (typeof cb === "function") cb(ws); return Promise.resolve(ws); },
    onFocusChanged: mkEvent(),
  };
  c.identity = c.identity || {};
  c.identity.aitherDeskSession = () => Promise.resolve(b.deskSession()).catch(() => ({}));
  c.runtime = c.runtime || {};
  if (!c.runtime.onMessage) c.runtime.onMessage = mkEvent();
  if (!isExtensionPanel || typeof c.runtime.sendMessage !== "function") {
    c.runtime.sendMessage = (msg, cb) => {
      const type = msg && typeof msg === "object" ? String(msg.type || "") : "";
      const p = type === "ux:context:list"
        ? Promise.resolve(b.queryTabs({ currentWindow: true })).then((rows) => ({
          ok: true,
          handles: (Array.isArray(rows) ? rows : []).map((t) => ({
            id: `tab:${t.id}`,
            tabId: t.id,
            kind: "tab",
            title: t.title || t.url || "Tab",
            url: t.url || "",
            active: Boolean(t.active),
          })),
        }))
        : Promise.resolve({ ok: false, standalone: true });
      if (typeof cb === "function") p.then((res) => { try { cb(res); } catch { /* ignore */ } });
      return p;
    };
  }
  c.__aitherBrowserNativeCopilot = true;
}

if (contextBridge && typeof contextBridge.executeInMainWorld === "function") {
  try {
    contextBridge.executeInMainWorld({ func: installAwcopilotBridge, args: [copilotBridge] });
  } catch { /* fallback shim handles non-bridge environments */ }
}

contextBridge.exposeInMainWorld("aitherAssist", {
  state: () => ipcRenderer.invoke("desk:browser-state"),
  /** Chat about the page on screen: the question, plus {selection, history:[{q,a}]}. */
  ask: (question, extra) => ipcRenderer.invoke("desk:browser-ask", String(question ?? ""), extra || {}),
  /** What the owner has selected on the page on screen. */
  selection: () => ipcRenderer.invoke("desk:browser-selection"),
  /** Hand a task on this page to an agent (it works in its own tab). */
  task: (instruction) => ipcRenderer.invoke("desk:browser-task", String(instruction ?? "")),
  /** The page on screen, in the owner's own browser (their signed-in Chrome/Chromium). */
  openExternal: () => ipcRenderer.invoke("desk:browser-open-external"),
  /** Open the active page in stealth Obscura (:3000), Rust/Blitz Chuzz, Proton, or desktop awcopilot. */
  openObscura: () => ipcRenderer.invoke("desk:browser-open-obscura"),
  openChuzz: () => ipcRenderer.invoke("desk:browser-open-chuzz"),
  openProton: (service = "mail") => ipcRenderer.invoke("desk:browser-open-proton", String(service || "mail")),
  openCopilot: () => ipcRenderer.invoke("desk:browser-open-copilot"),
  /** One-click Chromium import (bookmarks, history, v10 cookies & saved logins). */
  importChromium: (opts = {}) => ipcRenderer.invoke("desk:browser-import-chromium", opts || {}),
  /** The Agents tab: AGENTS_VIEW v1 (agents-panel.cjs) -- live sessions, open cards, the room. */
  agents: () => ipcRenderer.invoke("desk:browser-agents"),
  /** Answer an open card with one of ITS option keys (main re-checks both, then the Inbox's path). */
  /** Notes and memory about the page on screen: "related" | "save" | "remember" (knowledge-client.cjs). */
  knowledge: (action, args) => ipcRenderer.invoke("desk:browser-knowledge", String(action ?? ""),
    { comment: String((args && args.comment) || "").slice(0, 4000) }),
  answerCard: (id, choice) => ipcRenderer.invoke("desk:browser-agents-answer", String(id ?? ""), String(choice ?? "")),
  clearDownloads: () => ipcRenderer.send("desk:browser-downloads-clear"),
  showDownload: (id) => ipcRenderer.send("desk:browser-download-show", Number(id)),
  /** The owner asked about this page by VOICE: {q, a: null} while it thinks, then {q, a, ok}. */
  onVoice: (listener) => {
    const handler = (_event, payload) => listener(payload);
    ipcRenderer.on("desk:browser-voice", handler);
    return () => ipcRenderer.off("desk:browser-voice", handler);
  },
  onState: (listener) => {
    const handler = (_event, payload) => listener(payload);
    ipcRenderer.on("desk:browser-state", handler);
    return () => ipcRenderer.off("desk:browser-state", handler);
  },
});
