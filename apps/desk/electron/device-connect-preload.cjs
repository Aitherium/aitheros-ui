"use strict";

// The "Connect this computer" window's only door to main: RFC 8628 device flow,
// legacy pairing code fallback, open auth page, and non-secret connection state.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("deskConnect", {
  startDeviceFlow: () => ipcRenderer.invoke("device-connect:start-device-flow"),
  onFlowCode: (cb) => ipcRenderer.on("device-connect:flow-code", (_e, info) => cb(info)),
  enroll: (code) => ipcRenderer.invoke("device-connect:enroll", String(code || "")),
  openPage: (kind) => ipcRenderer.invoke("device-connect:open-page", kind),
  state: () => ipcRenderer.invoke("device-connect:state"),
});
