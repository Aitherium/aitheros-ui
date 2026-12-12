"use strict";

let electron = null;
try {
  const mod = require("electron");
  if (mod && typeof mod === "object") electron = mod;
} catch {
  // Running outside Electron (e.g. node --test)
}

const contextBridge = electron && electron.contextBridge;
const ipcRenderer = electron && electron.ipcRenderer;
const webFrame = electron && electron.webFrame;

const DESK_SESSION_IPC = "aither-shell:desk-session";
const HARNESS_TOKEN_IPC = "aither-shell:awcopilot-harness-token";

const IPC_CHANNELS = Object.freeze({
  run: "aither-shell:run",
  deskSession: DESK_SESSION_IPC,
  harnessToken: HARNESS_TOKEN_IPC,
  harnessHealth: "aither-shell:harness-health",
  harnessSessions: "aither-shell:harness-sessions",
  harnessSwarms: "aither-shell:harness-swarms",
  harnessSpawn: "aither-shell:harness-spawn",
  harnessSteer: "aither-shell:harness-steer",
  harnessInterrupt: "aither-shell:harness-interrupt",
  harnessEvents: "aither-shell:harness-events",
  awStackProbe: "aither-shell:aw-stack-probe",
  awVerb: "aither-shell:aw-verb",
});

const AWCOPILOT_BRIDGE_META = Object.freeze({
  version: 2,
  harness: true,
  awStack: true,
});

const AWSTACK_ACTIONS = Object.freeze([
  Object.freeze({ id: "adk-doctor", label: "adk doctor", type: "verb", verb: "aw-doctor" }),
  Object.freeze({ id: "awgit", label: "awgit", type: "verb", verb: "aw-git" }),
  Object.freeze({ id: "awsettings", label: "awsettings", type: "verb", verb: "aw-settings" }),
  Object.freeze({ id: "awtunnel", label: "awtunnel", type: "verb", verb: "aw-tunnel" }),
  Object.freeze({ id: "awnode", label: "awnode", type: "verb", verb: "aw-node" }),
  Object.freeze({ id: "awrepl", label: "awrepl", type: "verb", verb: "aw-repl" }),
  Object.freeze({ id: "awpredict", label: "awpredict", type: "verb", verb: "aw-predict" }),
  Object.freeze({ id: "awrelay", label: "awrelay", type: "verb", verb: "aw-relay" }),
  Object.freeze({ id: "harness", label: "Harness", type: "cmd", cmd: "shell.harness" }),
]);

async function fetchDeskSession(ipc = ipcRenderer) {
  try {
    if (!ipc || typeof ipc.invoke !== "function") return {};
    const res = await ipc.invoke(DESK_SESSION_IPC);
    return res && typeof res === "object" ? res : {};
  } catch {
    return {};
  }
}

async function fetchHarnessToken(ipc = ipcRenderer) {
  try {
    if (!ipc || typeof ipc.invoke !== "function") return "";
    const res = await ipc.invoke(HARNESS_TOKEN_IPC);
    return (res && res.ok && typeof res.token === "string") ? res.token : "";
  } catch {
    return "";
  }
}

function createAitherShellBridge(ipc = ipcRenderer) {
  return {
    run: (cmd, arg) => ipc.send(IPC_CHANNELS.run, { cmd: String(cmd || ""), arg }),
    deskSession: () => fetchDeskSession(ipc),
    harnessToken: () => fetchHarnessToken(ipc),
    getHarnessHealth: () => ipc.invoke(IPC_CHANNELS.harnessHealth),
    listHarnessSessions: () => ipc.invoke(IPC_CHANNELS.harnessSessions),
    listSwarms: () => ipc.invoke(IPC_CHANNELS.harnessSwarms),
    spawnHarnessSession: (opts) => ipc.invoke(IPC_CHANNELS.harnessSpawn, opts || {}),
    steerHarnessSession: (sessionId, text, daemon = "") => ipc.invoke(IPC_CHANNELS.harnessSteer, {
      sessionId: String(sessionId || ""),
      text: String(text || ""),
      ...(daemon ? { daemon: String(daemon) } : {}),
    }),
    interruptHarnessSession: (sessionId, daemon = "") => ipc.invoke(IPC_CHANNELS.harnessInterrupt, {
      sessionId: String(sessionId || ""),
      ...(daemon ? { daemon: String(daemon) } : {}),
    }),
    pollHarnessEvents: (sessionId, since = 0, daemon = "") => ipc.invoke(IPC_CHANNELS.harnessEvents, {
      sessionId: String(sessionId || ""),
      since: Number(since) || 0,
      ...(daemon ? { daemon: String(daemon) } : {}),
    }),
    probeAwStack: () => ipc.invoke(IPC_CHANNELS.awStackProbe),
    runAwVerb: (verb, arg = "") => ipc.invoke(IPC_CHANNELS.awVerb, {
      verb: String(verb || ""),
      arg: String(arg || ""),
    }),
  };
}

const preloadShellBridge = ipcRenderer ? createAitherShellBridge(ipcRenderer) : null;

if (contextBridge && typeof contextBridge.exposeInMainWorld === "function" && preloadShellBridge) {
  contextBridge.exposeInMainWorld("aitherShell", preloadShellBridge);
}

function installAwcopilotShim(deskSessionBridge, harnessTokenBridge) {
  window.__AWCOPILOT_DESK_BRIDGE__ = { version: 2, harness: true, awStack: true };
  const c = (window.chrome = window.chrome || {});
  const HARNESS_KEY = "awc_harness_token";
  let seedingHarness = false;
  const seedHarnessToken = async () => {
    if (seedingHarness) return;
    const area = c?.storage?.local;
    if (!area || typeof area.get !== "function" || typeof area.set !== "function") return;
    seedingHarness = true;
    try {
      const existing = await new Promise((resolve) => {
        try {
          const maybe = area.get(HARNESS_KEY, (items) => resolve(items || {}));
          if (maybe && typeof maybe.then === "function") maybe.then((v) => resolve(v || {}), () => resolve({}));
        } catch { resolve({}); }
      });
      if (existing && typeof existing[HARNESS_KEY] === "string" && existing[HARNESS_KEY]) return;
      const fn = typeof harnessTokenBridge === "function"
        ? harnessTokenBridge
        : (window.aitherShell && typeof window.aitherShell.harnessToken === "function"
          ? window.aitherShell.harnessToken
          : null);
      if (!fn) return;
      const tok = await fn();
      if (typeof tok === "string" && tok) {
        await new Promise((resolve) => {
          try {
            const maybe = area.set({ [HARNESS_KEY]: tok }, () => resolve());
            if (maybe && typeof maybe.then === "function") maybe.then(() => resolve(), () => resolve());
          } catch { resolve(); }
        });
      }
    } catch { /* ignore */ } finally {
      seedingHarness = false;
    }
  };
  void seedHarnessToken();
  try {
    if (c?.storage?.onChanged?.addListener) {
      c.storage.onChanged.addListener((changes, areaName) => {
        if (areaName === "local" && changes && HARNESS_KEY in changes && !changes[HARNESS_KEY]?.newValue) {
          setTimeout(() => { void seedHarnessToken(); }, 250);
        }
      });
    }
  } catch { /* ignore */ }
  const aitherDeskSession = async () => {
    try {
      const fn = typeof deskSessionBridge === "function"
        ? deskSessionBridge
        : (window.aitherShell && typeof window.aitherShell.deskSession === "function"
          ? window.aitherShell.deskSession
          : null);
      if (!fn) return {};
      const res = await fn();
      return res && typeof res === "object" ? res : {};
    } catch {
      return {};
    }
  };
  const fallbackIdentity = {
    getRedirectURL: (p) => "https://aitherium.com/callback/" + String(p || ""),
    launchWebAuthFlow: async () => "",
    aitherDeskSession,
  };
  if (!c.identity) {
    c.identity = fallbackIdentity;
  } else {
    try {
      if (typeof c.identity.getRedirectURL !== "function") {
        c.identity.getRedirectURL = fallbackIdentity.getRedirectURL;
      }
      if (typeof c.identity.launchWebAuthFlow !== "function") {
        c.identity.launchWebAuthFlow = fallbackIdentity.launchWebAuthFlow;
      }
      c.identity.aitherDeskSession = aitherDeskSession;
    } catch {
      try {
        c.identity = Object.assign({}, c.identity, { aitherDeskSession });
      } catch { /* ignore */ }
    }
  }
  if (!c.tabs) {
    c.tabs = {
      query: async () => [],
      create: async ({ url } = {}) => { if (url) window.open(url, "_blank"); return {}; },
      onActivated: { addListener() {}, removeListener() {} },
      onUpdated: { addListener() {}, removeListener() {} },
    };
  }
}

// Electron's partial MV3 extension runtime omits chrome.identity; install synchronously before sidepanel.html executes.
// Note: contextBridge.executeInMainWorld uses structured clone for args, so never pass functions in args —
// installAwcopilotShim reads window.aitherShell.deskSession / harnessToken (already exposed synchronously above).
let installedSync = false;
if (contextBridge && typeof contextBridge.executeInMainWorld === "function") {
  try {
    contextBridge.executeInMainWorld({ func: installAwcopilotShim, args: [] });
    installedSync = true;
  } catch { /* fallback below */ }
}
if (!installedSync && webFrame && typeof webFrame.executeJavaScript === "function") {
  try {
    void webFrame.executeJavaScript(`(${installAwcopilotShim.toString()})();`);
  } catch { /* ignore */ }
}

function formatAwshPillState(health, sessions) {
  const online = Boolean(
    health &&
    (health.ok === true ||
      health.alive === true ||
      health.healthy === true ||
      health.status === "ok" ||
      health.status === "healthy")
  );
  if (!online) {
    return { online: false, count: 0, label: "○ awsh" };
  }
  let list = [];
  if (Array.isArray(sessions)) {
    list = sessions;
  } else if (sessions && Array.isArray(sessions.sessions)) {
    list = sessions.sessions;
  } else if (sessions && Array.isArray(sessions.items)) {
    list = sessions.items;
  } else if (sessions && Array.isArray(sessions.data)) {
    list = sessions.data;
  }
  const count = list.length;
  return { online: true, count, label: `● awsh ${count}` };
}

function formatAwVerbResult(label, res) {
  const title = (res && typeof res.title === "string" && res.title) ? res.title : String(label || "aw*");
  if (!res || typeof res !== "object") {
    return { ok: false, title, text: "No response from Desk aw* bridge." };
  }
  const ok = Boolean(res.ok);
  const body = typeof res.text === "string" && res.text.trim()
    ? res.text.trim()
    : (typeof res.output === "string" && res.output.trim()
      ? res.output.trim()
      : (typeof res.error === "string" && res.error.trim()
        ? res.error.trim()
        : (ok ? `${title}: ok` : `${title}: failed`)));
  return { ok, title, text: body };
}

// Inject a slim Obsidian drag handle + live awsh pill + collapsible aw* Stack quick-action strip.
function installDragGrip(opts = {}) {
  try {
    const doc = opts.document || (typeof document !== "undefined" ? document : null);
    const win = opts.window || (typeof window !== "undefined" ? window : null);
    if (!doc || !doc.body) return null;
    if (doc.getElementById("aither-desk-drag-grip")) return null;

    const getShell = () => opts.shell || (win && win.aitherShell) || preloadShellBridge;

    const bar = doc.createElement("div");
    bar.id = "aither-desk-drag-grip";
    bar.setAttribute("style", [
      "height:22px",
      "min-height:22px",
      "width:100%",
      "display:flex",
      "align-items:center",
      "justify-content:space-between",
      "gap:6px",
      "padding:0 6px 0 8px",
      "background:#080B12",
      "border-bottom:1px solid #182235",
      "color:#64748B",
      "font:600 10px/1 'JetBrains Mono',Consolas,monospace",
      "-webkit-app-region:drag",
      "cursor:grab",
      "user-select:none",
      "box-sizing:border-box",
      "position:sticky",
      "top:0",
      "z-index:2147483647",
    ].join(";"));

    const titleEl = doc.createElement("span");
    titleEl.textContent = "⋮⋮ AWCOPILOT";
    titleEl.setAttribute("style", "letter-spacing:0.06em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis");
    bar.appendChild(titleEl);

    const controls = doc.createElement("div");
    controls.setAttribute("style", "display:flex;align-items:center;gap:4px;-webkit-app-region:no-drag;flex-shrink:0");

    const awshPill = doc.createElement("button");
    awshPill.id = "aither-desk-grip-awsh";
    awshPill.type = "button";
    awshPill.title = "Open Harness Cockpit";
    awshPill.textContent = "○ awsh";
    awshPill.setAttribute("style", [
      "all:unset",
      "cursor:pointer",
      "-webkit-app-region:no-drag",
      "padding:2px 6px",
      "border-radius:999px",
      "border:1px solid #1E293B",
      "background:#0F172A",
      "color:#64748B",
      "font:600 9px/1 'JetBrains Mono',Consolas,monospace",
      "white-space:nowrap",
    ].join(";"));
    awshPill.addEventListener("click", () => {
      try { getShell()?.run?.("shell.harness"); } catch { /* ignore */ }
    });
    controls.appendChild(awshPill);

    const awstackBtn = doc.createElement("button");
    awstackBtn.id = "aither-desk-grip-awstack";
    awstackBtn.type = "button";
    awstackBtn.title = "Toggle aw* Stack quick actions";
    awstackBtn.setAttribute("aria-expanded", "false");
    awstackBtn.textContent = "aw* ▾";
    awstackBtn.setAttribute("style", [
      "all:unset",
      "cursor:pointer",
      "-webkit-app-region:no-drag",
      "padding:2px 6px",
      "border-radius:4px",
      "border:1px solid #1E293B",
      "background:#0F172A",
      "color:#94A3B8",
      "font:600 9px/1 'JetBrains Mono',Consolas,monospace",
      "white-space:nowrap",
    ].join(";"));
    controls.appendChild(awstackBtn);

    const closeBtn = doc.createElement("button");
    closeBtn.id = "aither-desk-grip-close";
    closeBtn.type = "button";
    closeBtn.title = "Hide awcopilot";
    closeBtn.textContent = "✕";
    closeBtn.setAttribute("style", "all:unset;cursor:pointer;-webkit-app-region:no-drag;color:#94A3B8;padding:0 5px;font-size:11px");
    closeBtn.addEventListener("click", () => {
      try { getShell()?.run?.("shell.sidecar-close"); } catch { /* ignore */ }
    });
    controls.appendChild(closeBtn);

    bar.appendChild(controls);

    // Collapsible Obsidian quick-action strip right below drag grip
    const stackBar = doc.createElement("div");
    stackBar.id = "aither-desk-awstack-bar";
    stackBar.setAttribute("style", [
      "display:none",
      "align-items:center",
      "flex-wrap:wrap",
      "gap:4px",
      "width:100%",
      "padding:4px 6px",
      "background:#0B101B",
      "border-bottom:1px solid #182235",
      "box-sizing:border-box",
      "position:sticky",
      "top:22px",
      "z-index:2147483646",
      "font:600 10px/1 'JetBrains Mono',Consolas,monospace",
    ].join(";"));

    // Compact dismissible output toast right under the strip
    const toast = doc.createElement("div");
    toast.id = "aither-desk-awstack-toast";
    toast.setAttribute("style", [
      "display:none",
      "width:100%",
      "background:#0D1424",
      "border-bottom:1px solid #1E293B",
      "color:#CBD5E1",
      "box-sizing:border-box",
      "padding:5px 8px",
      "font:500 10px/1.35 'JetBrains Mono',Consolas,monospace",
      "z-index:2147483645",
    ].join(";"));

    const toastHead = doc.createElement("div");
    toastHead.setAttribute("style", "display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:3px");

    const toastTitle = doc.createElement("span");
    toastTitle.id = "aither-desk-awstack-toast-title";
    toastTitle.setAttribute("style", "font-weight:700;color:#93C5FD");
    toastHead.appendChild(toastTitle);

    const toastClose = doc.createElement("button");
    toastClose.id = "aither-desk-awstack-toast-close";
    toastClose.type = "button";
    toastClose.title = "Dismiss output";
    toastClose.textContent = "✕";
    toastClose.setAttribute("style", "all:unset;cursor:pointer;color:#94A3B8;padding:0 4px;font-size:10px");
    toastClose.addEventListener("click", () => {
      toast.style.display = "none";
    });
    toastHead.appendChild(toastClose);

    const toastBody = doc.createElement("pre");
    toastBody.id = "aither-desk-awstack-toast-body";
    toastBody.setAttribute("style", "margin:0;white-space:pre-wrap;word-break:break-word;max-height:132px;overflow:auto;color:#CBD5E1;font:inherit");

    toast.appendChild(toastHead);
    toast.appendChild(toastBody);

    const showToast = (title, text, ok = true) => {
      toastTitle.textContent = String(title || "aw*");
      toastTitle.style.color = ok ? "#34D399" : "#F87171";
      toastBody.textContent = String(text || "");
      toast.style.display = "block";
    };

    for (const action of AWSTACK_ACTIONS) {
      const btn = doc.createElement("button");
      btn.type = "button";
      btn.id = `aither-desk-awstack-btn-${action.id}`;
      btn.textContent = action.label;
      btn.setAttribute("style", [
        "all:unset",
        "cursor:pointer",
        "padding:3px 6px",
        "border-radius:4px",
        "border:1px solid #1E293B",
        "background:#111827",
        "color:#CBD5E1",
        "font:600 9.5px/1 'JetBrains Mono',Consolas,monospace",
        "white-space:nowrap",
      ].join(";"));
      btn.addEventListener("click", async () => {
        const sh = getShell();
        if (!sh) return;
        if (action.type === "cmd") {
          try { sh.run?.(action.cmd); } catch { /* ignore */ }
          return;
        }
        showToast(action.label, `Running ${action.label}…`, true);
        try {
          const res = await sh.runAwVerb?.(action.verb, "");
          const formatted = formatAwVerbResult(action.label, res);
          showToast(formatted.title, formatted.text, formatted.ok);
        } catch (err) {
          showToast(action.label, String((err && err.message) || err || "Failed to run verb"), false);
        }
      });
      stackBar.appendChild(btn);
    }

    let stackOpen = false;
    awstackBtn.addEventListener("click", () => {
      stackOpen = !stackOpen;
      stackBar.style.display = stackOpen ? "flex" : "none";
      awstackBtn.setAttribute("aria-expanded", stackOpen ? "true" : "false");
      awstackBtn.textContent = stackOpen ? "aw* ▴" : "aw* ▾";
      awstackBtn.style.borderColor = stackOpen ? "#38BDF8" : "#1E293B";
      awstackBtn.style.color = stackOpen ? "#E0F2FE" : "#94A3B8";
    });

    // Insert in visual order at the very top: drag grip -> aw* stack bar -> output toast
    doc.body.prepend(toast);
    doc.body.prepend(stackBar);
    doc.body.prepend(bar);

    let pendingPoll = null;
    const refreshAwshPill = () => {
      if (pendingPoll) return pendingPoll;
      const sh = getShell();
      if (!sh || typeof sh.getHarnessHealth !== "function") return Promise.resolve();
      pendingPoll = (async () => {
        try {
          const [health, sessions] = await Promise.all([
            Promise.resolve().then(() => sh.getHarnessHealth()).catch(() => null),
            typeof sh.listHarnessSessions === "function"
              ? Promise.resolve().then(() => sh.listHarnessSessions()).catch(() => [])
              : Promise.resolve([]),
          ]);
          const state = formatAwshPillState(health, sessions);
          awshPill.textContent = state.label;
          awshPill.style.color = state.online ? "#34D399" : "#64748B";
          awshPill.style.borderColor = state.online ? "#065F46" : "#1E293B";
          awshPill.style.background = state.online ? "#052E24" : "#0F172A";
        } catch {
          awshPill.textContent = "○ awsh";
          awshPill.style.color = "#64748B";
        } finally {
          pendingPoll = null;
        }
      })();
      return pendingPoll;
    };

    void refreshAwshPill();
    const pollMs = typeof opts.pollMs === "number" ? opts.pollMs : 10000;
    let pollTimer = null;
    if (pollMs > 0) {
      pollTimer = setInterval(() => { void refreshAwshPill(); }, pollMs);
      if (pollTimer && typeof pollTimer.unref === "function") pollTimer.unref();
    }
    if (win && typeof win.addEventListener === "function") {
      win.addEventListener("unload", () => {
        if (pollTimer) clearInterval(pollTimer);
      }, { once: true });
    }

    return { bar, awshPill, awstackBtn, closeBtn, stackBar, toast, refreshAwshPill, stopPolling: () => { if (pollTimer) clearInterval(pollTimer); } };
  } catch {
    return null;
  }
}

if (typeof window !== "undefined") {
  window.addEventListener("DOMContentLoaded", () => { installDragGrip(); }, { once: true });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    DESK_SESSION_IPC,
    HARNESS_TOKEN_IPC,
    IPC_CHANNELS,
    AWCOPILOT_BRIDGE_META,
    AWSTACK_ACTIONS,
    fetchDeskSession,
    fetchHarnessToken,
    createAitherShellBridge,
    installAwcopilotShim,
    formatAwshPillState,
    formatAwVerbResult,
    installDragGrip,
  };
}
