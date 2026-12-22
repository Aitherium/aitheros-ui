"use strict";

/**
 * business-window.cjs -- main-process IPC handler for `aither://business` (`business.html`).
 * Answers ONLY `aither://business/` or this desk's own `file://.../business.html` frame.
 */

const path = require("node:path");
const { fileURLToPath } = require("node:url");
const business = require("./business-flavor.cjs");
const relayMessenger = require("./relay-messenger.cjs");

const OWN_HTML = path.join(__dirname, "business.html").toLowerCase();

function fromBusinessPage(sender) {
  const raw = typeof sender?.getURL === "function" ? String(sender.getURL() || "") : "";
  if (!raw) return false;
  try {
    const u = new URL(raw);
    if (u.protocol === "aither:" && u.hostname.toLowerCase() === "business") return true;
    if (u.protocol === "file:") {
      return path.resolve(fileURLToPath(u)).toLowerCase() === OWN_HTML;
    }
  } catch {
    return false;
  }
  return false;
}

function businessHandlers(opts = {}) {
  const guard = (fn) => (event, ...args) => {
    if (!fromBusinessPage(event?.sender)) {
      throw new Error("forbidden: desk:business-* channels are only exposed to aither://business");
    }
    return fn(...args);
  };

  return {
    "desk:business-status": guard((params) =>
      business.getBusinessStatus({
        aitherHome: opts.aitherHome || null,
        ramGb: params?.ramGb ?? null,
        vramGb: params?.vramGb ?? null,
      })
    ),
    "desk:business-configure": guard((patch) =>
      business.configureBusiness(patch || {}, { aitherHome: opts.aitherHome || null })
    ),
    "desk:business-plan-twin": guard((params) =>
      business.buildTwinDeploymentPlan({
        platformId: params?.platformId || "desktop_self_hosted",
        businessName: params?.businessName || "My Business",
        workspaceSlug: params?.workspaceSlug || "",
        departments: params?.departments || null,
        privacyMode: params?.privacyMode || "sovereign",
        cloudProvider: params?.cloudProvider || "hetzner",
      })
    ),
    "desk:business-migrate-claude": guard((payload) =>
      business.migrateClaudeInline(payload || {}, { aitherHome: opts.aitherHome || null })
    ),
    "desk:business-relay-buddies": guard(() =>
      relayMessenger.fetchBuddyList({ aitherHome: opts.aitherHome || null, ...(opts.relayOpts || {}) })
    ),
    "desk:business-relay-presence": guard((payload) =>
      relayMessenger.setAimPresence(payload || {}, { aitherHome: opts.aitherHome || null, ...(opts.relayOpts || {}) })
    ),
    "desk:business-relay-messages": guard((params) =>
      relayMessenger.fetchChannelMessages(params?.channel || "#general", {
        aitherHome: opts.aitherHome || null,
        limit: params?.limit,
        ...(opts.relayOpts || {}),
      })
    ),
    "desk:business-relay-send": guard((payload) =>
      relayMessenger.sendChannelMessage(payload?.channel || "#general", payload?.content || "", {
        aitherHome: opts.aitherHome || null,
        ...(opts.relayOpts || {}),
      })
    ),
    "desk:business-relay-dms": guard((params) => {
      const rOpts = { aitherHome: opts.aitherHome || null, ...(opts.relayOpts || {}) };
      if (params?.partner) {
        return relayMessenger.fetchDmMessages(params.partner, { ...rOpts, limit: params?.limit });
      }
      return relayMessenger.listDmPartners(rOpts);
    }),
    "desk:business-relay-send-dm": guard((payload) =>
      relayMessenger.sendDm(payload?.partner || payload?.to_nick || "", payload?.content || "", {
        aitherHome: opts.aitherHome || null,
        ...(opts.relayOpts || {}),
      })
    ),
    "desk:business-relay-forum-categories": guard(() =>
      relayMessenger.listForumCategories({ aitherHome: opts.aitherHome || null, ...(opts.relayOpts || {}) })
    ),
    "desk:business-relay-forum-threads": guard((params) =>
      relayMessenger.listForumThreads(params?.category_id || params?.category || "general", {
        aitherHome: opts.aitherHome || null,
        ...(opts.relayOpts || {}),
      })
    ),
    "desk:business-relay-forum-read": guard((params) =>
      relayMessenger.readForumThread(params?.thread_id || "", {
        aitherHome: opts.aitherHome || null,
        ...(opts.relayOpts || {}),
      })
    ),
    "desk:business-relay-forum-create": guard((payload) =>
      relayMessenger.createForumThread(payload || {}, {
        aitherHome: opts.aitherHome || null,
        ...(opts.relayOpts || {}),
      })
    ),
    "desk:business-relay-forum-reply": guard((payload) =>
      relayMessenger.replyForumThread(payload?.thread_id || "", payload?.content || "", {
        aitherHome: opts.aitherHome || null,
        ...(opts.relayOpts || {}),
      })
    ),
    "desk:business-aitherchat": guard((payload) =>
      relayMessenger.sendAitherChat(payload || {}, {
        aitherHome: opts.aitherHome || null,
        ...(opts.relayOpts || {}),
      })
    ),
  };
}

let registered = false;
function ensureBusinessIpc(opts = {}) {
  if (registered) return;
  const { ipcMain } = require("electron");
  for (const [channel, handler] of Object.entries(businessHandlers(opts))) {
    ipcMain.handle(channel, handler);
  }
  registered = true;
}

module.exports = {
  businessHandlers,
  ensureBusinessIpc,
  fromBusinessPage,
};
