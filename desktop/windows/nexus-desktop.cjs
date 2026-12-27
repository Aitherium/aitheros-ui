"use strict";

/**
 * nexus-desktop.cjs — Cross-OS local-first AitherNexus desktop launcher for Windows/Electron.
 *
 * Ensures the canonical local AitherNexus server (`awnix-nexus-server` on
 * http://127.0.0.1:8225/nexus) is running before opening the native Electron window,
 * with clean fallback to https://app.aitherium.com/workspace/one?tab=knowledge if Python is unavailable.
 */

const fs = require("fs");
const http = require("http");
const path = require("path");
const { spawn } = require("child_process");

const NEXUS_PORT = Number(process.env.AITHER_NEXUS_PORT || process.env.AWNIX_NEXUS_PORT || process.env.NEXUS_PORT || 8225);
const NEXUS_LOCAL_URL = `http://127.0.0.1:${NEXUS_PORT}/nexus`;
const NEXUS_HEALTH_URL = `http://127.0.0.1:${NEXUS_PORT}/health`;
const NEXUS_REMOTE_FALLBACK = "https://app.aitherium.com/workspace/one?tab=knowledge";

function resolveServerScript() {
  const envUiDir = (process.env.AITHEROS_UI_DIR || "").trim();
  const candidates = [
    path.resolve(__dirname, "..", "linux", "awnix-nexus-server"),
    envUiDir ? path.join(envUiDir, "desktop", "linux", "awnix-nexus-server") : "",
    process.env.AITHER_UI_ROOT ? path.join(process.env.AITHER_UI_ROOT, "desktop", "linux", "awnix-nexus-server") : "",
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
    const req = http.get(NEXUS_HEALTH_URL, { timeout: timeoutMs }, (res) => {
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
        env: { ...process.env, AITHER_NEXUS_PORT: String(NEXUS_PORT) },
      });
      child.on("error", () => {});
      child.unref();
      return true;
    } catch (_) {}
  }
  return false;
}

function buildNexusUrl(baseUrl, tab) {
  const cleanTab = typeof tab === "string" ? tab.trim() : "";
  if (!cleanTab) return baseUrl;
  const u = new URL(baseUrl);
  u.searchParams.set("tab", cleanTab);
  return u.toString();
}

async function ensureNexusUrl({ waitMs = 3500, tab, fallbackUrl } = {}) {
  const remoteFallback = (typeof fallbackUrl === "string" && fallbackUrl.trim())
    ? fallbackUrl.trim()
    : NEXUS_REMOTE_FALLBACK;

  if (await probeHealth(450)) {
    return buildNexusUrl(NEXUS_LOCAL_URL, tab);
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
      return buildNexusUrl(NEXUS_LOCAL_URL, tab);
    }
  }
  return remoteFallback;
}

module.exports = {
  NEXUS_PORT,
  NEXUS_LOCAL_URL,
  NEXUS_HEALTH_URL,
  NEXUS_REMOTE_FALLBACK,
  resolveServerScript,
  probeHealth,
  spawnLocalServer,
  buildNexusUrl,
  ensureNexusUrl,
};
