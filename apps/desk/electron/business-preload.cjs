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
  relayBuddies: () => ipcRenderer.invoke("desk:business-relay-buddies"),
  relayPresence: (payload) => ipcRenderer.invoke("desk:business-relay-presence", payload || {}),
  relayMessages: (params) => ipcRenderer.invoke("desk:business-relay-messages", params || {}),
  relaySendMessage: (payload) => ipcRenderer.invoke("desk:business-relay-send", payload || {}),
  relayDms: (params) => ipcRenderer.invoke("desk:business-relay-dms", params || {}),
  relaySendDm: (payload) => ipcRenderer.invoke("desk:business-relay-send-dm", payload || {}),
  relayForumCategories: () => ipcRenderer.invoke("desk:business-relay-forum-categories"),
  relayForumThreads: (params) => ipcRenderer.invoke("desk:business-relay-forum-threads", params || {}),
  relayForumRead: (params) => ipcRenderer.invoke("desk:business-relay-forum-read", params || {}),
  relayForumCreate: (payload) => ipcRenderer.invoke("desk:business-relay-forum-create", payload || {}),
  relayForumReply: (payload) => ipcRenderer.invoke("desk:business-relay-forum-reply", payload || {}),
  aitherChat: (payload) => ipcRenderer.invoke("desk:business-aitherchat", payload || {}),
});
