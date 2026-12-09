"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aitherRadial", {
  run: (cmd) => ipcRenderer.send("aither-radial:run", String(cmd || "")),
  close: () => ipcRenderer.send("aither-radial:close"),
  onState: (cb) => ipcRenderer.on("aither-radial:state", (_e, payload) => cb(payload)),
});
