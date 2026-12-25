"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn: defaultSpawn } = require("node:child_process");

const DEFAULT_FILES_COOLDOWN_MS = 15_000;
const MAX_COOLDOWN_MS = 120_000;
const MAX_LOG_ENTRIES = 200;

function sanitizeText(value, maxLen = 256) {
  if (typeof value !== "string") return "";
  // Remove ASCII control characters (including CR/LF) so log lines stay single-line and clean.
  let out = "";
  for (let i = 0; i < value.length && out.length < maxLen; i += 1) {
    const code = value.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) continue;
    out += value[i];
  }
  return out.trim();
}

function sanitizeUrlOriginPath(value, maxLen = 512) {
  const cleaned = sanitizeText(value, maxLen * 2);
  if (!cleaned) return "";
  try {
    const parsed = new URL(cleaned);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:" && parsed.protocol !== "chrome-extension:") {
      return "";
    }
    return sanitizeText(`${parsed.origin}${parsed.pathname}`, maxLen);
  } catch {
    return "";
  }
}

function sanitizeCallerMeta(meta) {
  const src = meta && typeof meta === "object" ? meta : {};
  return {
    origin: sanitizeText(src.origin, 256),
    referer: sanitizeUrlOriginPath(src.referer, 512),
    userAgent: sanitizeText(src.userAgent, 256),
    secFetchSite: sanitizeText(src.secFetchSite, 64),
    secFetchMode: sanitizeText(src.secFetchMode, 64),
    remoteAddress: sanitizeText(src.remoteAddress, 64),
    source: sanitizeText(src.source, 64),
  };
}

function resolveCooldownMs(overrideMs, env = process.env) {
  if (overrideMs !== undefined && overrideMs !== null && overrideMs !== "") {
    const n = Number(overrideMs);
    if (Number.isFinite(n) && n >= 0) return Math.min(MAX_COOLDOWN_MS, Math.floor(n));
  }
  const rawEnv = env && env.AITHER_FILES_CMD_COOLDOWN_MS;
  if (rawEnv !== undefined && String(rawEnv).trim() !== "") {
    const n = Number(rawEnv);
    if (Number.isFinite(n) && n >= 0) return Math.min(MAX_COOLDOWN_MS, Math.floor(n));
  }
  return DEFAULT_FILES_COOLDOWN_MS;
}

function resolveStateLogPath({ env = process.env, homedir = os.homedir() } = {}) {
  const stateRoot = (env && typeof env.XDG_STATE_HOME === "string" && env.XDG_STATE_HOME.trim())
    ? env.XDG_STATE_HOME.trim()
    : path.join(homedir, ".local", "state");
  return path.join(stateRoot, "awnix", "desk-cmd-files.log");
}

function appendJsonlBounded(logPath, record, maxEntries = MAX_LOG_ENTRIES) {
  if (!logPath) return false;
  try {
    const dir = path.dirname(logPath);
    fs.mkdirSync(dir, { recursive: true });
    let lines = [];
    if (fs.existsSync(logPath)) {
      try {
        lines = fs.readFileSync(logPath, "utf8").split(/\r?\n/).filter(Boolean);
      } catch {
        lines = [];
      }
    }
    lines.push(JSON.stringify(record));
    if (lines.length > maxEntries) lines = lines.slice(-maxEntries);
    const tmp = `${logPath}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, `${lines.join("\n")}\n`, "utf8");
    fs.renameSync(tmp, logPath);
    return true;
  } catch {
    return false;
  }
}

/**
 * Guard and attribute `POST /cmd { action: "files" }` invocations.
 * Prevents rapid duplicate spawns of `awnix-strata-files` (such as repeated
 * fallback/retry bursts) and records sanitized caller metadata so unexpected
 * invocations identify their HTTP caller instead of stopping at the awdesk PID.
 */
function createFilesCmdHandler({
  platform = process.platform,
  homedir = os.homedir(),
  existsSync = fs.existsSync,
  spawnFn = defaultSpawn,
  openPathFn = null,
  now = () => Date.now(),
  cooldownMs = undefined,
  logPath = undefined,
  maxLogEntries = MAX_LOG_ENTRIES,
  env = process.env,
  logger = null,
} = {}) {
  const effectiveCooldownMs = resolveCooldownMs(cooldownMs, env);
  const effectiveLogPath = logPath === undefined ? resolveStateLogPath({ env, homedir }) : logPath;
  let lastSpawnAt = 0;

  function emitRecord(record) {
    appendJsonlBounded(effectiveLogPath, record, maxLogEntries);
    if (typeof logger === "function") {
      try { logger("cmd /files", record); } catch { /* ignore */ }
    }
  }

  return function handleFilesCmd(req, meta) {
    const nowMs = Number(now());
    const cwd = typeof (req && req.cwd) === "string" ? req.cwd.trim() : "";
    const caller = sanitizeCallerMeta(meta);
    const baseRecord = {
      ts: new Date(Number.isFinite(nowMs) ? nowMs : Date.now()).toISOString(),
      action: "files",
      hasCwd: Boolean(cwd),
      ...caller,
    };

    if (effectiveCooldownMs > 0 && lastSpawnAt > 0 && Number.isFinite(nowMs)) {
      const elapsed = nowMs - lastSpawnAt;
      if (elapsed >= 0 && elapsed < effectiveCooldownMs) {
        const retryAfterMs = Math.max(0, Math.ceil(effectiveCooldownMs - elapsed));
        emitRecord({ ...baseRecord, outcome: "throttled", cooldownMs: effectiveCooldownMs, retryAfterMs });
        return {
          ok: true,
          action: "files",
          throttled: true,
          cooldownMs: effectiveCooldownMs,
          retryAfterMs,
        };
      }
    }

    if (platform === "linux") {
      const strata = path.join(homedir, ".local", "bin", "awnix-strata-files");
      const hasStrata = Boolean(existsSync(strata));
      const cmd = hasStrata ? strata : "xdg-open";
      const args = hasStrata ? [] : [cwd || homedir];
      try {
        const child = spawnFn(cmd, args, { detached: true, stdio: "ignore" });
        if (child && typeof child.unref === "function") child.unref();
        lastSpawnAt = Number.isFinite(nowMs) ? nowMs : Date.now();
        const via = hasStrata ? "strata" : "xdg-open";
        emitRecord({ ...baseRecord, outcome: hasStrata ? "spawn" : "xdg-open", via });
        return { ok: true, action: "files", via };
      } catch (err) {
        const message = sanitizeText(String((err && err.message) || err), 256);
        emitRecord({ ...baseRecord, outcome: "error", error: message });
        return { ok: false, error: message };
      }
    }

    try {
      if (typeof openPathFn === "function") {
        openPathFn(cwd || homedir);
      }
      lastSpawnAt = Number.isFinite(nowMs) ? nowMs : Date.now();
      emitRecord({ ...baseRecord, outcome: "open-path", via: "shell.openPath" });
      return { ok: true, action: "files", via: "shell.openPath" };
    } catch (err) {
      const message = sanitizeText(String((err && err.message) || err), 256);
      emitRecord({ ...baseRecord, outcome: "error", error: message });
      return { ok: false, error: message };
    }
  };
}

module.exports = {
  DEFAULT_FILES_COOLDOWN_MS,
  MAX_COOLDOWN_MS,
  MAX_LOG_ENTRIES,
  sanitizeText,
  sanitizeUrlOriginPath,
  sanitizeCallerMeta,
  resolveCooldownMs,
  resolveStateLogPath,
  appendJsonlBounded,
  createFilesCmdHandler,
};
