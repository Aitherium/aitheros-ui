"use strict";

/**
 * context-envelope.cjs -- bounded, secret-scrubbed `aither.context.v1` envelope
 * shared across Desk intent-bar, launcher, MCP, and OS control.
 *
 * Guarantees:
 *   - Deterministic `recent_steps` ring buffer capped at <= 6 entries
 *   - TTL expiry + automatic isolation on session_id / os_tier / workspace_id change
 *   - Secret detection & inline redaction via clipboard-sync.cjs (`looksSecret`)
 *   - Total serialized summary & screen-context budget <= 4000 chars
 *
 * Pure Node (zero Electron dependencies).
 */

const fs = require("node:fs");
const path = require("node:path");
const {
  SECRET_PATTERNS,
  looksLikeKeyToken,
  looksSecret: defaultLooksSecret,
} = require("./clipboard-sync.cjs");

const CONTEXT_SCHEMA = "aither.context.v1";
const OS_TIERS = Object.freeze(["homeos", "aitheros", "uprizeos", "fairies"]);
const MAX_RECENT_STEPS = 6;
const MAX_CONTEXT_CHARS = 4000;
const DEFAULT_STEP_TTL_MS = 15 * 60 * 1000;

const GLOBAL_SECRET_PATTERNS = Object.freeze([
  /-----BEGIN [A-Z0-9 ]*-----[\s\S]*?-----END [A-Z0-9 ]*-----/g,
  /-----BEGIN [A-Z0-9 ]*-----[\s\S]*/g,
  ...SECRET_PATTERNS.map((re) => new RegExp(re.source, re.flags.includes("g") ? re.flags : `${re.flags}g`)),
  /\bBearer\s+[A-Za-z0-9._~+/-]{12,}=*/gi,
]);

function normalizeOsTier(raw) {
  const s = String(raw || "").trim().toLowerCase();
  if (s === "homeos" || s === "hearth" || s === "family" || s === "seed" || s === "home") return "homeos";
  if (s === "uprizeos" || s === "uprize" || s === "enterprise" || s === "activity") return "uprizeos";
  if (s === "fairies") return "fairies";
  return "aitheros";
}

function hasSecret(text, looksSecret = defaultLooksSecret) {
  const s = String(text == null ? "" : text);
  if (!s.trim()) return false;
  if (/-----BEGIN [A-Z0-9 ]*-----/.test(s)) return true;
  if (defaultLooksSecret(s)) return true;
  if (typeof looksSecret === "function" && looksSecret !== defaultLooksSecret) {
    try {
      if (looksSecret(s)) return true;
    } catch { /* fail safe */ }
  }
  return false;
}

function scrubText(text, { looksSecret = defaultLooksSecret, maxLen = 1000, singleLine = false } = {}) {
  // eslint-disable-next-line no-control-regex -- explicitly strip NUL and control bytes
  let out = String(text == null ? "" : text).replace(/\u0000/g, "");
  if (singleLine) out = out.replace(/[\r\n\t]+/g, " ");
  if (!out.trim()) return "";

  for (const re of GLOBAL_SECRET_PATTERNS) {
    re.lastIndex = 0;
    out = out.replace(re, "[REDACTED]");
  }

  out = out.replace(/\S+/g, (tok) => {
    const cleanTok = tok.replace(/^["'`([{<]+|["'`)\]}>,;:.!?]+$/g, "");
    if (!cleanTok) return tok;
    if (looksLikeKeyToken(cleanTok)) return "[REDACTED]";
    if (typeof looksSecret === "function" && looksSecret !== defaultLooksSecret) {
      try {
        if (looksSecret(cleanTok)) return "[REDACTED]";
      } catch { /* ignore */ }
    }
    return tok;
  });

  if (typeof looksSecret === "function") {
    try {
      if (!out.includes("[REDACTED]") && looksSecret(out)) {
        out = "[REDACTED]";
      }
    } catch { /* ignore */ }
  }

  out = out.trim();
  if (out.length > maxLen) out = out.slice(0, maxLen);
  return out;
}

function scrubObject(value, opts = {}, depth = 0) {
  if (value == null) return value;
  if (typeof value === "string") return scrubText(value, { ...opts, maxLen: 240 });
  if (typeof value !== "object") return value;
  if (depth >= 3) return "[truncated]";
  if (Array.isArray(value)) return value.slice(0, 12).map((v) => scrubObject(v, opts, depth + 1));
  const out = {};
  for (const [k, v] of Object.entries(value).slice(0, 20)) {
    if (/^(?:password|passwd|secret|token|api_?key|authorization|cookie)$/i.test(k)) {
      out[k] = "[REDACTED]";
    } else {
      out[k] = scrubObject(v, opts, depth + 1);
    }
  }
  return out;
}

function normalizeActiveWindow({ captured = null, host = null, activeWindow = null, looksSecret = defaultLooksSecret } = {}) {
  const c = captured && captured.ctx ? captured.ctx : null;
  if (captured && (captured.refused || (c && c.sensitive))) {
    return { id: "", title: "", app_id: "", backend: "refused:sensitive" };
  }
  const srcWin = activeWindow && typeof activeWindow === "object" ? activeWindow : null;
  const hostOk = host && host.ok !== false;
  const id = String((hostOk && host.windowId) || (c && c.windowId) || (srcWin && srcWin.id) || "").slice(0, 80);
  const rawApp = (c && c.app) || (hostOk && host.app) || (srcWin && (srcWin.app_id || srcWin.app)) || "";
  const rawTitle = (c && c.title) || (hostOk && host.title) || (srcWin && srcWin.title) || "";
  const backend = String((hostOk && host.backend) || (srcWin && srcWin.backend) || (c ? "capture" : "") || "").slice(0, 60);
  return {
    id,
    title: scrubText(rawTitle, { looksSecret, maxLen: 240, singleLine: true }),
    app_id: scrubText(rawApp, { looksSecret, maxLen: 120, singleLine: true }),
    backend,
  };
}

function createContextEnvelope({
  sessionId = "desk-default",
  osTier = "aitheros",
  workspaceId = "default",
  privacyTier = "standard",
  tokenBudget = MAX_CONTEXT_CHARS,
  now = Date.now,
  ttlMs = DEFAULT_STEP_TTL_MS,
  looksSecret = defaultLooksSecret,
  persistPath = "",
  fsImpl = fs,
} = {}) {
  const budget = Math.max(256, Math.min(Number(tokenBudget) || MAX_CONTEXT_CHARS, MAX_CONTEXT_CHARS));
  const state = {
    session_id: String(sessionId || "desk-default").slice(0, 120),
    os_tier: normalizeOsTier(osTier),
    workspace_id: String(workspaceId || "default").slice(0, 120),
    active_window: { id: "", title: "", app_id: "", backend: "" },
    active_verb: "",
    recent_steps: [],
    token_budget: budget,
    privacy_tier: String(privacyTier || "standard"),
    pinned: false,
    updated_at: new Date(now()).toISOString(),
  };

  function persist() {
    if (!persistPath) return;
    try {
      fsImpl.mkdirSync(path.dirname(persistPath), { recursive: true });
      fsImpl.writeFileSync(persistPath, JSON.stringify(snapshot(), null, 2));
    } catch { /* non-fatal */ }
  }

  function pruneExpired() {
    const t = now();
    if (!Number.isFinite(ttlMs) || ttlMs <= 0) return;
    state.recent_steps = state.recent_steps.filter((s) => t - s.ts <= ttlMs);
  }

  function resetForIsolation() {
    state.active_window = { id: "", title: "", app_id: "", backend: "" };
    state.recent_steps = [];
    state.active_verb = "";
    state.pinned = false;
  }

  function update(patch = {}) {
    pruneExpired();
    if (!patch || typeof patch !== "object") return snapshot();

    const nextSession = patch.sessionId != null ? String(patch.sessionId || "").trim().slice(0, 120) : "";
    const nextTier = patch.osTier != null ? normalizeOsTier(patch.osTier) : "";
    const explicitWorkspace = patch.workspaceId != null ? String(patch.workspaceId || "").trim().slice(0, 120) : "";
    const hostWorkspace = (!explicitWorkspace && patch.host && patch.host.ok && patch.host.workspaceId)
      ? String(patch.host.workspaceId).trim().slice(0, 120)
      : "";
    const nextWorkspace = explicitWorkspace || hostWorkspace;

    let isolated = false;
    if (nextSession && nextSession !== state.session_id) {
      state.session_id = nextSession;
      isolated = true;
    }
    if (nextTier && nextTier !== state.os_tier) {
      state.os_tier = nextTier;
      isolated = true;
    }
    if (nextWorkspace && nextWorkspace !== state.workspace_id) {
      state.workspace_id = nextWorkspace;
      isolated = true;
    }
    if (isolated) {
      resetForIsolation();
    }

    if (patch.captured || patch.host || patch.activeWindow) {
      state.active_window = normalizeActiveWindow({
        captured: patch.captured || null,
        host: patch.host || null,
        activeWindow: patch.activeWindow || null,
        looksSecret,
      });
    }
    if (patch.activeVerb != null) {
      state.active_verb = scrubText(patch.activeVerb, { looksSecret, maxLen: 80, singleLine: true });
    }
    if (patch.captured && (patch.captured.refused || (patch.captured.ctx && patch.captured.ctx.sensitive))) {
      state.privacy_tier = "strict";
    } else if (patch.privacyTier) {
      state.privacy_tier = String(patch.privacyTier).slice(0, 40);
    }
    if (typeof patch.pinned === "boolean") {
      state.pinned = patch.pinned;
    }

    state.updated_at = new Date(now()).toISOString();
    persist();
    return snapshot();
  }

  function recordStep({ tool, verb, summary = "", ok = true, surface = "desk", args = {} } = {}) {
    pruneExpired();
    const cleanTool = scrubText(tool || "unknown", { looksSecret, maxLen: 80, singleLine: true }) || "unknown";
    const cleanVerb = scrubText(verb || cleanTool, { looksSecret, maxLen: 80, singleLine: true }) || cleanTool;
    const cleanSummary = scrubText(summary, { looksSecret, maxLen: 240, singleLine: true });
    const cleanArgs = scrubObject(args, { looksSecret });
    const t = now();
    state.recent_steps.push({
      tool: cleanTool,
      verb: cleanVerb,
      summary: cleanSummary,
      ok: ok !== false,
      surface: String(surface || "desk").slice(0, 40),
      args: cleanArgs,
      ts: t,
      at: new Date(t).toISOString(),
    });
    if (state.recent_steps.length > MAX_RECENT_STEPS) {
      state.recent_steps = state.recent_steps.slice(-MAX_RECENT_STEPS);
    }
    state.active_verb = cleanVerb;
    state.updated_at = new Date(t).toISOString();
    persist();
    return snapshot();
  }

  function pin(on = true) {
    state.pinned = Boolean(on);
    state.updated_at = new Date(now()).toISOString();
    persist();
    return snapshot();
  }

  function clear() {
    resetForIsolation();
    state.updated_at = new Date(now()).toISOString();
    persist();
    return snapshot();
  }

  function snapshot() {
    pruneExpired();
    return {
      schema: CONTEXT_SCHEMA,
      session_id: state.session_id,
      os_tier: state.os_tier,
      workspace_id: state.workspace_id,
      active_window: { ...state.active_window },
      active_verb: state.active_verb,
      recent_steps: state.recent_steps.slice(-MAX_RECENT_STEPS).map((s) => ({
        tool: s.tool,
        verb: s.verb,
        summary: s.summary,
        ok: s.ok,
        surface: s.surface,
        at: s.at,
      })),
      token_budget: state.token_budget,
      privacy_tier: state.privacy_tier,
      pinned: state.pinned,
      scrubbed: true,
      updated_at: state.updated_at,
    };
  }

  function formatSummary(maxChars = state.token_budget) {
    const cap = Math.max(64, Math.min(Number(maxChars) || MAX_CONTEXT_CHARS, MAX_CONTEXT_CHARS));
    const snap = snapshot();
    const header = [
      `schema=${snap.schema} tier=${snap.os_tier} workspace=${snap.workspace_id} session=${snap.session_id} privacy=${snap.privacy_tier}${snap.pinned ? " pinned=true" : ""}`,
    ];
    if (snap.active_window.app_id || snap.active_window.title) {
      header.push(`window=${snap.active_window.app_id}${snap.active_window.title ? ` — ${snap.active_window.title}` : ""}${snap.active_window.backend ? ` [${snap.active_window.backend}]` : ""}`);
    }
    if (snap.active_verb) header.push(`active_verb=${snap.active_verb}`);

    const stepLines = snap.recent_steps.map(
      (s, i) => `${i + 1}. ${s.tool} (${s.ok ? "ok" : "err"})${s.summary ? `: ${s.summary}` : ""}`,
    );

    // Trim oldest steps first until the full summary fits within cap.
    let kept = stepLines.slice();
    let text = [...header, ...(kept.length ? ["recent_steps:", ...kept] : [])].join("\n");
    while (text.length > cap && kept.length > 0) {
      kept = kept.slice(1);
      text = [...header, ...(kept.length ? ["recent_steps:", ...kept] : [])].join("\n");
    }
    if (text.length > cap) text = text.slice(0, cap);
    return text;
  }

  return {
    update,
    recordStep,
    pin,
    clear,
    snapshot,
    formatSummary,
    isPinned: () => state.pinned,
  };
}

module.exports = {
  CONTEXT_SCHEMA,
  OS_TIERS,
  MAX_RECENT_STEPS,
  MAX_CONTEXT_CHARS,
  DEFAULT_STEP_TTL_MS,
  normalizeOsTier,
  hasSecret,
  scrubText,
  scrubObject,
  normalizeActiveWindow,
  createContextEnvelope,
};
