"use strict";

/**
 * Bridge for `aither://business` (`business.html`): Aither Business Desk 4-screen onboarding,
 * local AitherCore model sizing, .WORKFORCE Managed Agent Twin planner & local Claude migration.
 */
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aitherBusiness", {
  status: (params) => ipcRenderer.invoke("desk:business-status", params || {}),
  configure: (patch) => ipcRenderer.invoke("desk:business-configure", patch || {}),
  planTwin: (params) => ipcRenderer.invoke("desk:business-plan-twin", params || {}),
  migrateClaude: (payload) => ipcRenderer.invoke("desk:business-migrate-claude", payload || {}),
});
