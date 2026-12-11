"use strict";

/**
 * desktop-preload.cjs -- Host-protocol preload injected into the AitherOS
 * Living Desktop WebContentsView (`https://aitherium.com/` / shells / tenant).
 *
 * Implements:
 *   - `window.aitherUnifiedHost` (morph, openTab, toggleOverlay, status)
 *   - `window.aitherDeskVerbs` (v1 compatible: pin, ink, gif, canvas, openBrowser, shrinkToAvatar, openWorkbench)
 *   - `aither-host/1` protocol (`data-aither-host="desk"`, `os-hello` -> `host-hello`,
 *     `os-daemon-call` -> :8362 harness/supervisor relay, `desk-browse`, `desk-command`)
 *   with strict human-gesture gating and zero setIgnoreMouseEvents click-through loops.
 */

const { contextBridge, ipcRenderer } = require("electron");

const HOST_PROTOCOL = "aither-host/1";
const DESK_PLANES = Object.freeze(["desk", "daemon", "command", "focus"]);

function humanGesture() {
  const activation = typeof navigator !== "undefined" ? navigator.userActivation : null;
  return Boolean(activation && activation.isActive);
}

function markHost() {
  const d = typeof document !== "undefined" ? document.documentElement : null;
  if (!d) return;
  d.setAttribute("data-aither-host", "desk");
}

markHost();
if (typeof window !== "undefined") {
  window.addEventListener("DOMContentLoaded", markHost);
  window.addEventListener("load", markHost);
}

try {
  contextBridge.exposeInMainWorld(
    "aitherUnifiedHost",
    Object.freeze({
      version: 1,
      morph: (mode) => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "morph", mode });
      },
      openTab: (url) => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "open-tab", url });
      },
      toggleOverlay: () => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "toggle-overlay" });
      },
      status: () => ipcRenderer.invoke("unified:desktop-host-action", { action: "status" }),
    }),
  );

  contextBridge.exposeInMainWorld(
    "aitherDeskVerbs",
    Object.freeze({
      version: 1,
      openBrowser: (url) => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "open-tab", url });
      },
      shrinkToAvatar: () => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "morph", mode: "avatar" });
      },
      openWorkbench: () => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "morph", mode: "workbench" });
      },
      pin: (item) => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "desk-verb", verb: "pin", item });
      },
      ink: () => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "desk-verb", verb: "ink" });
      },
      gif: (query) => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "desk-verb", verb: "gif", query: String(query || "").slice(0, 100) });
      },
      canvas: () => {
        if (!humanGesture()) return Promise.resolve({ ok: false, error: "needs user gesture" });
        return ipcRenderer.invoke("unified:desktop-host-action", { action: "desk-verb", verb: "canvas" });
      },
    }),
  );
} catch {
  /* contextIsolation disabled fallback */
}

// aither-host/1 message bus so AitherOS Online (https://aitherium.com/) sees this
// Living Desktop WebContentsView as a first-class connected desktop host.
if (typeof window !== "undefined") {
  window.addEventListener("message", async (event) => {
    if (event.source !== window || event.origin !== window.location.origin) return;
    const data = event.data;
    if (!data || typeof data.__aither !== "string") return;
    const reply = (payload) => window.postMessage(payload, window.location.origin);

    if (data.__aither === "os-hello") {
      reply({
        __aither: "host-hello",
        protocol: HOST_PROTOCOL,
        host: "desk",
        planes: DESK_PLANES.slice(),
        chrome: { taskbar: "os" },
      });
    } else if (data.__aither === "os-daemon-call") {
      const target = data.target === "harness" || data.target === "supervisor" ? data.target : "node";
      const method = String(data.method || "GET").toUpperCase();
      const res =
        target === "supervisor" && method !== "GET" && !humanGesture()
          ? { ok: false, status: 403, error: "starting the node takes a click" }
          : await ipcRenderer
              .invoke("unified:desktop-host-action", {
                action: "daemon-call",
                target,
                method,
                path: data.path,
                body: data.body,
              })
              .catch((err) => ({ ok: false, error: String(err?.message || err) }));
      reply(Object.assign({}, res && typeof res === "object" ? res : { ok: false }, { __aither: "os-daemon-result", reqId: data.reqId }));
    } else if (data.__aither === "desk-browse") {
      const reqId = typeof data.reqId === "string" ? data.reqId.slice(0, 80) : "";
      const url = typeof data.url === "string" ? data.url.slice(0, 4096) : "";
      const res = !humanGesture()
        ? { ok: false, error: "opening the Aither Browser needs a click or key press" }
        : await ipcRenderer
            .invoke("unified:desktop-host-action", { action: "open-tab", url })
            .catch((err) => ({ ok: false, error: String(err?.message || err) }));
      const r = res && typeof res === "object" ? res : {};
      reply({
        __aither: "desk-browse-result",
        reqId,
        ok: r.ok === true,
        url: typeof r.url === "string" ? r.url : "",
        error: typeof r.error === "string" ? r.error : "",
      });
    } else if (data.__aither === "desk-command") {
      if (!humanGesture()) return;
      void ipcRenderer.invoke("unified:desktop-host-action", { action: "desk-command", id: String(data.id || "") });
    }
  });
}
