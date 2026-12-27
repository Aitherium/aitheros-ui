"use strict";

/**
 * aitherone-desktop.cjs — Cross-OS local-first AitherOne desktop launcher for Windows/Electron.
 *
 * Ensures the canonical local AitherOne server (`awnix-aitherone-server` on
 * http://127.0.0.1:8224/) is running before opening the native Electron window,
 * with clean fallback to https://one.aitherium.com/ if Python is unavailable.
 */

const fs = require("fs");
const http = require("http");
const path = require("path");
const { spawn } = require("child_process");

const AITHERONE_PORT = Number(process.env.AITHERONE_PORT || process.env.AITHER_ONE_PORT || 8224);
const AITHERONE_LOCAL_URL = `http://127.0.0.1:${AITHERONE_PORT}/`;
const AITHERONE_HEALTH_URL = `http://127.0.0.1:${AITHERONE_PORT}/health`;
const AITHERONE_REMOTE_FALLBACK = "https://one.aitherium.com/";

function resolveServerScript() {
  const envUiDir = (process.env.AITHEROS_UI_DIR || "").trim();
  const candidates = [
    path.resolve(__dirname, "..", "linux", "awnix-aitherone-server"),
    envUiDir ? path.join(envUiDir, "desktop", "linux", "awnix-aitherone-server") : "",
    process.env.AITHER_UI_ROOT ? path.join(process.env.AITHER_UI_ROOT, "desktop", "linux", "awnix-aitherone-server") : "",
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
    const req = http.get(AITHERONE_HEALTH_URL, { timeout: timeoutMs }, (res) => {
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
        env: { ...process.env, AITHERONE_PORT: String(AITHERONE_PORT) },
      });
      child.on("error", () => {});
      child.unref();
      return true;
    } catch (_) {}
  }
  return false;
}

function buildAitherOneUrl(baseUrl, tab) {
  const cleanTab = typeof tab === "string" ? tab.trim() : "";
  if (!cleanTab) return baseUrl;
  const u = new URL(baseUrl);
  u.searchParams.set("tab", cleanTab);
  return u.toString();
}

async function ensureAitherOneUrl({ waitMs = 3500, tab, fallbackUrl } = {}) {
  const remoteFallback = (typeof fallbackUrl === "string" && fallbackUrl.trim())
    ? fallbackUrl.trim()
    : AITHERONE_REMOTE_FALLBACK;

  if (await probeHealth(450)) {
    return buildAitherOneUrl(AITHERONE_LOCAL_URL, tab);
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
      return buildAitherOneUrl(AITHERONE_LOCAL_URL, tab);
    }
  }
  return remoteFallback;
}

module.exports = {
  AITHERONE_PORT,
  AITHERONE_LOCAL_URL,
  AITHERONE_HEALTH_URL,
  AITHERONE_REMOTE_FALLBACK,
  resolveServerScript,
  probeHealth,
  spawnLocalServer,
  buildAitherOneUrl,
  ensureAitherOneUrl,
};
