"use strict";

/**
 * fairy-context-reader.cjs — Privacy-safe Active-Context Reading & Perch Geometry for Aither Fairy.
 *
 * Uses the warm UIA worker (assist-caret.cjs) to read the active window's caret,
 * selection, and editable field text WITHOUT sending keys or touching the clipboard.
 *
 * Strict privacy gate: password / sensitive fields are NEVER cached, NEVER flown over,
 * and always return { ok: false, sensitive: true, reason: "sensitive" }.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const SENSITIVE_LABEL_RE = /\b(password|passcode|pin\s*code|secret\s*key|cvv|security\s*code)\b/i;
const DEFAULT_MAX_TEXT = 4000;
const DEFAULT_THROTTLE_MS = 8000;

function contextCachePath(homeDir = os.homedir()) {
  return path.join(homeDir, ".aither", "fairy-active-context.json");
}

function isSensitiveSnapshot(raw) {
  if (!raw || typeof raw !== "object") return false;
  if (raw.sensitive === true) return true;
  const label = String(raw.fieldLabel || "").trim();
  if (label && SENSITIVE_LABEL_RE.test(label)) return true;
  return false;
}

/**
 * Compute a non-blocking perch point beside the active caret/selection,
 * clamped strictly inside the display workArea so the fairy hovers near
 * the text without obscuring the cursor.
 */
function computePerchPoint({
  caret,
  workArea = { x: 0, y: 0, width: 1920, height: 1040 },
  orbSize = 73,
  margin = 16,
} = {}) {
  if (!caret || !Number.isFinite(Number(caret.x)) || !Number.isFinite(Number(caret.y))) {
    return null;
  }
  const wa = {
    x: Number(workArea?.x) || 0,
    y: Number(workArea?.y) || 0,
    width: Math.max(200, Number(workArea?.width) || 1920),
    height: Math.max(200, Number(workArea?.height) || 1040),
  };
  const size = Math.max(32, Number(orbSize) || 73);
  const pad = Math.max(4, Number(margin) || 16);
  const cx = Number(caret.x);
  const cy = Number(caret.y);
  const ch = Math.max(0, Number(caret.h) || 18);

  const minX = wa.x + pad;
  const maxX = Math.max(minX, wa.x + wa.width - size - pad);
  const minY = wa.y + pad;
  const maxY = Math.max(minY, wa.y + wa.height - size - pad);

  // Prefer hovering slightly right of the caret so we never cover typed text;
  // flip to the left if near the right monitor edge.
  let x = cx + 36;
  if (x > maxX) x = cx - size - 24;
  x = Math.max(minX, Math.min(maxX, Math.round(x)));

  let y = Math.round(cy + ch / 2 - size * 0.55);
  y = Math.max(minY, Math.min(maxY, y));

  return {
    x,
    y,
    centerX: Math.round(x + size / 2),
    centerY: Math.round(y + size / 2),
  };
}

function shapeActiveContext(raw, { now = Date.now(), maxText = DEFAULT_MAX_TEXT } = {}) {
  if (!raw || typeof raw !== "object") {
    return { ok: false, reason: "unreadable" };
  }
  if (isSensitiveSnapshot(raw)) {
    return { ok: false, sensitive: true, reason: "sensitive" };
  }
  if (raw.ok === false) {
    return { ok: false, reason: String(raw.reason || raw.error || "unreadable") };
  }
  const selection = String(raw.selection || "").trim().slice(0, maxText);
  const field = String(raw.field || "").trim().slice(0, maxText);
  const text = (selection || field).slice(0, maxText);
  const caret = raw.caret && Number.isFinite(Number(raw.caret.x)) && Number.isFinite(Number(raw.caret.y))
    ? {
        x: Math.round(Number(raw.caret.x)),
        y: Math.round(Number(raw.caret.y)),
        h: Math.max(0, Math.round(Number(raw.caret.h) || 0)),
        ...(raw.caret.via ? { via: String(raw.caret.via) } : {}),
      }
    : null;

  return {
    ok: true,
    sensitive: false,
    text,
    selection,
    field,
    fieldLabel: String(raw.fieldLabel || "").trim().slice(0, 120),
    editable: Boolean(raw.editable),
    app: String(raw.app || "").trim().slice(0, 80),
    title: String(raw.title || "").trim().slice(0, 200),
    hwnd: Number(raw.hwnd) || 0,
    pid: Number(raw.pid) || 0,
    caret,
    at: new Date(now).toISOString(),
    ts: now,
  };
}

function writeContextCache(ctx, { homeDir = os.homedir(), fsImpl = fs } = {}) {
  if (!ctx || ctx.ok !== true || ctx.sensitive === true) return false;
  const target = contextCachePath(homeDir);
  const dir = path.dirname(target);
  const tmp = `${target}.${process.pid}.${Date.now()}.tmp`;
  const payload = JSON.stringify({
    ok: true,
    text: ctx.text || "",
    selection: ctx.selection || "",
    field: ctx.field || "",
    fieldLabel: ctx.fieldLabel || "",
    editable: Boolean(ctx.editable),
    app: ctx.app || "",
    title: ctx.title || "",
    caret: ctx.caret || null,
    at: ctx.at || new Date().toISOString(),
  }, null, 2) + "\n";
  try {
    fsImpl.mkdirSync(dir, { recursive: true, mode: 0o700 });
    fsImpl.writeFileSync(tmp, payload, { encoding: "utf8", mode: 0o600 });
    fsImpl.renameSync(tmp, target);
    try { fsImpl.chmodSync(target, 0o600); } catch { /* windows */ }
    return true;
  } catch {
    try { fsImpl.unlinkSync(tmp); } catch { /* ignore */ }
    return false;
  }
}

function readContextCache({ homeDir = os.homedir(), fsImpl = fs } = {}) {
  const target = contextCachePath(homeDir);
  try {
    if (!fsImpl.existsSync(target)) return null;
    const parsed = JSON.parse(fsImpl.readFileSync(target, "utf8"));
    if (parsed && typeof parsed === "object" && parsed.ok === true && !parsed.sensitive) {
      return parsed;
    }
  } catch { /* ignore */ }
  return null;
}

function shouldAutoReadContext({
  prevKey = "",
  nextKey = "",
  lastReadAt = 0,
  now = Date.now(),
  throttleMs = DEFAULT_THROTTLE_MS,
} = {}) {
  if (!nextKey) return false;
  if (lastReadAt && (now - lastReadAt) < throttleMs) return false;
  if (nextKey === prevKey && lastReadAt && (now - lastReadAt) < throttleMs * 3) return false;
  return true;
}

function createFairyContextReader({
  caretClient = null,
  homeDir = os.homedir(),
  fsImpl = fs,
  now = () => Date.now(),
  maxText = DEFAULT_MAX_TEXT,
} = {}) {
  let client = caretClient;
  let lastActiveContext = null;

  function ensureClient() {
    if (client) return client;
    client = require("./assist-caret.cjs").createCaret();
    return client;
  }

  async function read({ workArea, orbSize = 73, margin = 16 } = {}) {
    let raw;
    try {
      raw = await ensureClient().snapshot();
    } catch (err) {
      return { ok: false, reason: String(err?.message || err || "snapshot-failed") };
    }
    const shaped = shapeActiveContext(raw, { now: now(), maxText });
    if (!shaped.ok) {
      // Never overwrite lastActiveContext with sensitive data; return immediately.
      return shaped;
    }
    const perch = computePerchPoint({ caret: shaped.caret, workArea, orbSize, margin });
    const full = { ...shaped, perch };
    lastActiveContext = full;
    writeContextCache(full, { homeDir, fsImpl });
    return full;
  }

  function getLast() {
    if (lastActiveContext) return lastActiveContext;
    const cached = readContextCache({ homeDir, fsImpl });
    return cached || { ok: false, reason: "empty" };
  }

  function stop() {
    try { client?.stop?.(); } catch { /* ignore */ }
  }

  return { read, getLast, stop };
}

module.exports = {
  DEFAULT_MAX_TEXT,
  DEFAULT_THROTTLE_MS,
  contextCachePath,
  isSensitiveSnapshot,
  computePerchPoint,
  shapeActiveContext,
  writeContextCache,
  readContextCache,
  shouldAutoReadContext,
  createFairyContextReader,
};
