"use strict";

const { contextBridge, ipcRenderer, webFrame } = require("electron");

const DESK_SESSION_IPC = "aither-shell:desk-session";
const HARNESS_TOKEN_IPC = "aither-shell:awcopilot-harness-token";

async function fetchDeskSession() {
  try {
    const res = await ipcRenderer.invoke(DESK_SESSION_IPC);
    return res && typeof res === "object" ? res : {};
  } catch {
    return {};
  }
}

async function fetchHarnessToken() {
  try {
    const res = await ipcRenderer.invoke(HARNESS_TOKEN_IPC);
    return (res && res.ok && typeof res.token === "string") ? res.token : "";
  } catch {
    return "";
  }
}

contextBridge.exposeInMainWorld("aitherShell", {
  run: (cmd, arg) => ipcRenderer.send("aither-shell:run", { cmd: String(cmd || ""), arg }),
  deskSession: fetchDeskSession,
  harnessToken: fetchHarnessToken,
});

function installAwcopilotShim(deskSessionBridge, harnessTokenBridge) {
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
if (typeof contextBridge.executeInMainWorld === "function") {
  try {
    contextBridge.executeInMainWorld({ func: installAwcopilotShim, args: [] });
    installedSync = true;
  } catch { /* fallback below */ }
}
if (!installedSync) {
  try {
    void webFrame.executeJavaScript(`(${installAwcopilotShim.toString()})();`);
  } catch { /* ignore */ }
}

// Inject a slim Obsidian drag handle at the top of awcopilot sidepanel.html so the panel can be dragged/undocked.
function installDragGrip() {
  try {
    if (document.getElementById("aither-desk-drag-grip")) return;
    const bar = document.createElement("div");
    bar.id = "aither-desk-drag-grip";
    bar.setAttribute("style", [
      "height:20px",
      "min-height:20px",
      "width:100%",
      "display:flex",
      "align-items:center",
      "justify-content:space-between",
      "padding:0 8px",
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
    bar.innerHTML = "<span style='letter-spacing:0.06em'>⋮⋮ AWCOPILOT · DRAG TO UNDOCK</span><button id='aither-desk-grip-close' title='Hide awcopilot' style='all:unset;cursor:pointer;-webkit-app-region:no-drag;color:#94A3B8;padding:0 5px;font-size:11px'>✕</button>";
    if (document.body) {
      document.body.prepend(bar);
      const cls = document.getElementById("aither-desk-grip-close");
      if (cls) {
        cls.addEventListener("click", () => {
          try { window.aitherShell?.run?.("shell.sidecar-close"); } catch { /* ignore */ }
        });
      }
    }
  } catch { /* ignore */ }
}
if (typeof window !== "undefined") {
  window.addEventListener("DOMContentLoaded", installDragGrip, { once: true });
}
