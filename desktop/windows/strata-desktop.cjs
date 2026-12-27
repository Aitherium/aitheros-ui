"use strict";

/**
 * strata-desktop.cjs — Cross-OS local-first AitherStrata desktop launcher for Windows/Electron.
 *
 * Ensures the canonical local AitherStrata server (`awnix-strata-server` on
 * http://127.0.0.1:9445/) is running before opening the native Electron window,
 * with clean fallback to https://app.aitherium.com/workspace/storage if Python is unavailable.
 */

const fs = require("fs");
const http = require("http");
const path = require("path");
const { spawn } = require("child_process");

const STRATA_PORT = Number(process.env.AWNIX_STRATA_PORT || process.env.STRATA_PORT || 9445);
const STRATA_LOCAL_URL = `http://127.0.0.1:${STRATA_PORT}/`;
const STRATA_HEALTH_URL = `http://127.0.0.1:${STRATA_PORT}/health`;
const STRATA_REMOTE_FALLBACK = "https://app.aitherium.com/workspace/storage";

function resolveServerScript() {
  const envUiDir = (process.env.AITHEROS_UI_DIR || "").trim();
  const candidates = [
    path.resolve(__dirname, "..", "linux", "awnix-strata-server"),
    envUiDir ? path.join(envUiDir, "desktop", "linux", "awnix-strata-server") : "",
    process.env.AITHER_UI_ROOT ? path.join(process.env.AITHER_UI_ROOT, "desktop", "linux", "awnix-strata-server") : "",
  ].filter(Boolean);
  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) return p;
    } catch (_) {}
  }
  return null;
}

function probeHealth(timeoutMs = 500) {
  return new Promise((resolve) => {
    const req = http.get(STRATA_HEALTH_URL, { timeout: timeoutMs }, (res) => {
      res.resume();
      resolve(res.statusCode >= 200 && res.statusCode < 300);
    });
    req.on("timeout", () => {
      req.destroy();
      resolve(false);
    });
    req.on("error", () => resolve(false));
  });
}

function spawnLocalServer(scriptPath) {
  const bins = process.platform === "win32"
    ? [["python", [scriptPath]], ["py", ["-3", scriptPath]], ["python3", [scriptPath]]]
    : [["python3", [scriptPath]], ["python3.11", [scriptPath]]];

  for (const [cmd, args] of bins) {
    try {
      const child = spawn(cmd, args, {
        detached: true,
        stdio: "ignore",
        windowsHide: true,
        env: { ...process.env, AWNIX_STRATA_PORT: String(STRATA_PORT) },
      });
      child.on("error", () => {});
      child.unref();
      return true;
    } catch (_) {}
  }
  return false;
}

function buildStrataUrl(baseUrl, initialPath) {
  const cleanPath = typeof initialPath === "string" ? initialPath.trim() : "";
  if (!cleanPath) return baseUrl;
  const u = new URL(baseUrl);
  u.searchParams.set("path", cleanPath);
  return u.toString();
}

async function ensureStrataUrl({ waitMs = 3500, path: initialPath, fallbackUrl } = {}) {
  const remoteFallback = (typeof fallbackUrl === "string" && fallbackUrl.trim())
    ? fallbackUrl.trim()
    : STRATA_REMOTE_FALLBACK;

  if (await probeHealth(450)) {
    return buildStrataUrl(STRATA_LOCAL_URL, initialPath);
  }
  const scriptPath = resolveServerScript();
  if (!scriptPath) {
    return remoteFallback;
  }
  if (!spawnLocalServer(scriptPath)) {
    return remoteFallback;
  }
  const deadline = Date.now() + waitMs;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 250));
    if (await probeHealth(400)) {
      return buildStrataUrl(STRATA_LOCAL_URL, initialPath);
    }
  }
  return remoteFallback;
}

module.exports = {
  STRATA_PORT,
  STRATA_LOCAL_URL,
  STRATA_HEALTH_URL,
  STRATA_REMOTE_FALLBACK,
  resolveServerScript,
  probeHealth,
  spawnLocalServer,
  buildStrataUrl,
  ensureStrataUrl,
};
