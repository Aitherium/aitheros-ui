"use strict";

/**
 * mission-control-desktop.cjs — Cross-OS local-first Mission Control & Six Pillars Brain
 * launcher for Windows/Electron (matches awnix's http://127.0.0.1:9446/brain).
 */

const fs = require("fs");
const http = require("http");
const path = require("path");
const { spawn } = require("child_process");

const MC_PORT = Number(process.env.AWNIX_MC_PORT || 9446);
const MC_LOCAL_BASE = `http://127.0.0.1:${MC_PORT}`;
const MC_HEALTH_URL = `${MC_LOCAL_BASE}/brain`;
const MC_REMOTE_FALLBACK = "https://app.aitherium.com/workspace/brain";
const MC_STUDIO_FALLBACK = "https://app.aitherium.com/studio?mode=media";

function resolveServerScript() {
  const envUiDir = (process.env.AITHEROS_UI_DIR || "").trim();
  const candidates = [
    path.resolve(__dirname, "..", "linux", "awnix-mission-control-server"),
    envUiDir ? path.join(envUiDir, "desktop", "linux", "awnix-mission-control-server") : "",
    process.env.AITHER_UI_ROOT ? path.join(process.env.AITHER_UI_ROOT, "desktop", "linux", "awnix-mission-control-server") : "",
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
    const req = http.get(MC_HEALTH_URL, { timeout: timeoutMs }, (res) => {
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
        env: { ...process.env, AWNIX_MC_PORT: String(MC_PORT) },
      });
      child.on("error", () => {});
      child.unref();
      return true;
    } catch (_) {}
  }
  return false;
}

async function ensureMissionControlUrl({ waitMs = 3500, route = "/brain", fallbackUrl } = {}) {
  const remoteFallback = (typeof fallbackUrl === "string" && fallbackUrl.trim())
    ? fallbackUrl.trim()
    : MC_REMOTE_FALLBACK;
  const cleanRoute = route && route.startsWith("/") ? route : `/${String(route || "brain")}`;
  if (await probeHealth(450)) {
    return `${MC_LOCAL_BASE}${cleanRoute}`;
  }
  const scriptPath = resolveServerScript();
  if (!scriptPath || !spawnLocalServer(scriptPath)) {
    return remoteFallback;
  }
  const deadline = Date.now() + waitMs;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 250));
    if (await probeHealth(400)) {
      return `${MC_LOCAL_BASE}${cleanRoute}`;
    }
  }
  return remoteFallback;
}

function ensureStudioUrl({ waitMs = 3500, tab = "" } = {}) {
  const qs = tab ? `?tab=${encodeURIComponent(tab)}` : "";
  const fb = tab ? `${MC_STUDIO_FALLBACK}&tab=${encodeURIComponent(tab)}` : MC_STUDIO_FALLBACK;
  return ensureMissionControlUrl({ waitMs, route: `/studio${qs}`, fallbackUrl: fb });
}

module.exports = {
  MC_PORT,
  MC_LOCAL_BASE,
  MC_STUDIO_FALLBACK,
  ensureStudioUrl,
  MC_HEALTH_URL,
  MC_REMOTE_FALLBACK,
  resolveServerScript,
  probeHealth,
  spawnLocalServer,
  ensureMissionControlUrl,
};
