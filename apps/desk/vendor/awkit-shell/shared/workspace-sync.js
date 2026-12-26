/* global window, module */
(function (root, factory) {
  "use strict";
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root && typeof root === "object") {
    root.AwkitWorkspaceSync = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this), function () {
  "use strict";

  const DEFAULT_PORTAL_URL = "https://app.aitherium.com";
  const DEFAULT_API_BASE_URL = "https://api.aitherium.com";
  const DEFAULT_OIDC_ISSUER = "https://idp.aitherium.com";

  const STATUS_VALUES = Object.freeze(["online", "local-only", "unauthenticated", "error"]);

  const STATE_FILES = Object.freeze({
    aither_workspace: "~/.aither/workspace.json",
    awnix_workspace: "~/.config/awnix/workspace.json",
    sync_state: "~/.config/awnix/workspace-sync.json",
    auth: "~/.aither/auth.json",
    active_workspace_legacy: "~/.aither/active-workspace.json",
    desk_tenant: "~/.aither/desk-tenant.json",
    desktop_config: "~/.config/awnix/desktop.json",
  });

  const RESPONSE_FIELDS = Object.freeze([
    "status",
    "authenticated",
    "user_label",
    "active_workspace",
    "workspaces",
    "portal_url",
    "last_synced_at",
    "pending_changes",
    "error",
  ]);

  const CONTRACT = Object.freeze({
    schema_version: 1,
    statuses: STATUS_VALUES,
    portal_url: DEFAULT_PORTAL_URL,
    api_base_url: DEFAULT_API_BASE_URL,
    oidc_issuer: DEFAULT_OIDC_ISSUER,
    state_files: STATE_FILES,
    fields: RESPONSE_FIELDS,
  });

  const TOKEN_KEY_RE = /(token|secret|password|authorization|cookie)/i;

  function collectAuthSecrets(authDoc) {
    const out = new Set();
    const walk = (obj) => {
      if (!obj || typeof obj !== "object") return;
      if (Array.isArray(obj)) {
        for (const item of obj) walk(item);
        return;
      }
      for (const [k, v] of Object.entries(obj)) {
        if (typeof v === "string" && v.trim().length >= 8 && TOKEN_KEY_RE.test(String(k))) {
          out.add(v.trim());
        } else if (v && typeof v === "object") {
          walk(v);
        }
      }
    };
    walk(authDoc);
    return Array.from(out).sort((a, b) => b.length - a.length);
  }

  function sanitizeError(msg, secrets = []) {
    let text = String(msg || "").trim();
    if (!text) return null;
    if (Array.isArray(secrets)) {
      for (const sec of secrets) {
        if (sec && text.includes(sec)) {
          text = text.split(sec).join("[REDACTED]");
        }
      }
    }
    text = text.replace(/(bearer\s+)[A-Za-z0-9._\-~+/=]+/gi, "$1[REDACTED]");
    return text.slice(0, 240);
  }

  function extractAuthPresence(authDoc) {
    if (!authDoc || typeof authDoc !== "object") {
      return { authenticated: false, user_label: "", workspaces: [], secrets: [] };
    }
    const secrets = collectAuthSecrets(authDoc);
    let hasToken = Boolean(String(authDoc.access_token || authDoc.token || "").trim());
    let userLabel = "";
    const workspaces = [];

    const profiles = authDoc.profiles && typeof authDoc.profiles === "object" ? authDoc.profiles : {};
    const activeName = String(authDoc.active_profile || "").trim();
    const order = activeName ? [activeName, ...Object.keys(profiles)] : Object.keys(profiles);
    const seenProf = new Set();

    for (const name of order) {
      if (!name || seenProf.has(name) || name.toLowerCase() === "local") continue;
      seenProf.add(name);
      const prof = profiles[name];
      if (!prof || typeof prof !== "object") continue;
      if (!hasToken && String(prof.access_token || prof.token || "").trim()) {
        hasToken = true;
      }
      if (!userLabel && prof.user && typeof prof.user === "object") {
        const lbl = String(prof.user.display_name || prof.user.email || prof.user.username || prof.user.name || "").trim();
        if (lbl && !/^(local|root)$/i.test(lbl)) userLabel = lbl;
      }
      const tid = String(prof.tenant_id || "").trim();
      const slug = String(prof.tenant_slug || prof.slug || "").trim();
      if (tid || slug) {
        workspaces.push({
          id: String(prof.workspace_id || slug || tid),
          slug: slug || tid,
          name: String(prof.tenant_name || prof.name || slug || tid),
          tenant_id: tid,
          portal_url: String(prof.portal_url || ""),
        });
      }
    }

    if (!userLabel) {
      for (const obj of [authDoc, authDoc.user && typeof authDoc.user === "object" ? authDoc.user : {}]) {
        for (const k of ["email", "username", "name"]) {
          const val = String(obj[k] || "").trim();
          if (val && !/^(local|root)$/i.test(val)) {
            userLabel = val;
            break;
          }
        }
        if (userLabel) break;
      }
    }

    if (Array.isArray(authDoc.workspaces)) {
      for (const w of authDoc.workspaces) {
        if (w && typeof w === "object") workspaces.push(w);
      }
    }

    const authenticated = Boolean(
      hasToken
      || String(authDoc.refresh_token || "").trim()
      || String(authDoc.email || "").trim()
      || (authDoc.user && typeof authDoc.user === "object" && String(authDoc.user.email || "").trim()),
    );

    return {
      authenticated,
      user_label: userLabel,
      workspaces,
      secrets,
    };
  }

  function parseIsoEpoch(raw) {
    const s = String(raw || "").trim();
    if (!s) return 0;
    const ms = Date.parse(s);
    return Number.isFinite(ms) ? ms / 1000 : 0;
  }

  function workspaceIdentityKey(ws) {
    if (!ws || typeof ws !== "object") return "|||false";
    return [
      String(ws.id || "").trim(),
      String(ws.slug || "").trim().toLowerCase(),
      String(ws.tenant_id || "").trim(),
      String(Boolean(ws.standalone)),
    ].join("|");
  }

  function pickAuthoritativeWorkspaceDoc(aitherDoc, cfgDoc) {
    if (!aitherDoc && !cfgDoc) return { doc: null, diverged: false };
    if (!aitherDoc) return { doc: cfgDoc, diverged: true };
    if (!cfgDoc) return { doc: aitherDoc, diverged: true };
    const diverged = workspaceIdentityKey(aitherDoc) !== workspaceIdentityKey(cfgDoc);
    if (!diverged) return { doc: aitherDoc, diverged: false };
    const tsA = parseIsoEpoch(aitherDoc.updated_at);
    const tsB = parseIsoEpoch(cfgDoc.updated_at);
    if (tsB > tsA) return { doc: cfgDoc, diverged: true };
    return { doc: aitherDoc, diverged: true };
  }

  function computeWorkspaceSyncStatus({
    errors = [],
    authenticated = false,
    activeWorkspace = null,
    syncDoc = null,
    secrets = [],
  } = {}) {
    const errList = Array.isArray(errors) ? errors.filter(Boolean) : [];
    const lastSyncStatus = String((syncDoc && syncDoc.last_sync_status) || "").trim().toLowerCase();
    const lastSyncError = sanitizeError(syncDoc && syncDoc.error, secrets);
    const isStandalone = Boolean(activeWorkspace && activeWorkspace.standalone);

    if (errList.length > 0) {
      return { status: "error", error: sanitizeError(errList.join("; "), secrets) };
    }
    if (!authenticated) {
      return { status: "unauthenticated", error: lastSyncError };
    }
    if (isStandalone) {
      return { status: "local-only", error: lastSyncError };
    }
    if (lastSyncStatus === "unauthenticated") {
      return { status: "unauthenticated", error: lastSyncError };
    }
    if (lastSyncStatus === "online" && !lastSyncError) {
      return { status: "online", error: null };
    }
    if (lastSyncStatus === "error") {
      return { status: "error", error: lastSyncError };
    }
    return { status: "local-only", error: lastSyncError };
  }

  function buildWorkspaceSyncEnvelope({
    errors = [],
    authDoc = null,
    aitherDoc = null,
    cfgDoc = null,
    syncDoc = null,
    activeWorkspace = null,
    workspaces = [],
    portalUrl = DEFAULT_PORTAL_URL,
  } = {}) {
    const authInfo = extractAuthPresence(authDoc);
    const picked = pickAuthoritativeWorkspaceDoc(aitherDoc, cfgDoc);
    const effectiveWs = activeWorkspace || picked.doc || null;
    const computed = computeWorkspaceSyncStatus({
      errors,
      authenticated: authInfo.authenticated,
      activeWorkspace: effectiveWs,
      syncDoc,
      secrets: authInfo.secrets,
    });
    const lastSyncedAt = String((syncDoc && syncDoc.last_synced_at) || "").trim() || null;
    const pendingChanges = Boolean(picked.diverged || (syncDoc && syncDoc.pending_changes));
    const cleanPortal = String(
      (effectiveWs && effectiveWs.portal_url) || portalUrl || DEFAULT_PORTAL_URL,
    ).trim() || DEFAULT_PORTAL_URL;

    return {
      status: computed.status,
      authenticated: authInfo.authenticated,
      user_label: authInfo.user_label,
      active_workspace: effectiveWs,
      workspaces: Array.isArray(workspaces) ? workspaces : [],
      portal_url: cleanPortal,
      last_synced_at: lastSyncedAt,
      pending_changes: pendingChanges,
      error: computed.error,
    };
  }

  function formatWorkspaceSyncBadge(state) {
    const st = String((state && state.status) || "local-only").toLowerCase();
    if (st === "online") {
      return { status: "online", label: "Synced", tone: "ok" };
    }
    if (st === "unauthenticated") {
      return { status: "unauthenticated", label: "Sign in", tone: "warn" };
    }
    if (st === "error") {
      return { status: "error", label: "Sync error", tone: "danger" };
    }
    return { status: "local-only", label: "Local only", tone: "muted" };
  }

  return {
    CONTRACT,
    DEFAULT_PORTAL_URL,
    DEFAULT_API_BASE_URL,
    DEFAULT_OIDC_ISSUER,
    STATUS_VALUES,
    STATE_FILES,
    RESPONSE_FIELDS,
    collectAuthSecrets,
    sanitizeError,
    extractAuthPresence,
    parseIsoEpoch,
    pickAuthoritativeWorkspaceDoc,
    computeWorkspaceSyncStatus,
    buildWorkspaceSyncEnvelope,
    formatWorkspaceSyncBadge,
  };
});
