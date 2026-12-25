"use strict";

// Preload for the popped-out tab header bar (browser-popout-bar.html).
// Minimal bridge with only dock, close, and title updates for that window.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aitherPopout", {
  dock: () => ipcRenderer.invoke("desk:browser-popout-dock"),
  close: () => ipcRenderer.invoke("desk:browser-popout-close"),
  onTitle: (fn) => {
    if (typeof fn !== "function") return () => {};
    const handler = (_event, title) => fn(String(title || ""));
    ipcRenderer.on("desk:browser-popout-title", handler);
    return () => ipcRenderer.removeListener("desk:browser-popout-title", handler);
  },
});
