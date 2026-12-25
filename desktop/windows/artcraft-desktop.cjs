"use strict";

/**
 * artcraft-desktop.cjs — Cross-OS local-first ArtCraft Studio launcher for Linux/Windows/Electron.
 *
 * Ensures the local ArtCraft AI Bridge (`aither-artcraft-bridge` on http://127.0.0.1:12345)
 * is probed and launches:
 *   - Linux with native `~/.local/bin/artcraft` installed: native ArtCraft Studio desktop binary
 *   - Windows/macOS or Linux without native AppRun: local Mission Control Studio Craft tab
 *     (`http://127.0.0.1:9446/studio?tab=craft`) with fallback to `https://iris.aitherium.com/studio?mode=media`
 */

const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const ARTCRAFT_BRIDGE_PORT = Number(process.env.AITHER_ARTCRAFT_PORT || 12345);
const ARTCRAFT_HEALTH_URL = `http://127.0.0.1:${ARTCRAFT_BRIDGE_PORT}/health`;
const ARTCRAFT_STATUS_URL = `http://127.0.0.1:${ARTCRAFT_BRIDGE_PORT}/v1/aither/status`;
const ARTCRAFT_MC_FALLBACK = "http://127.0.0.1:9446/studio?tab=craft";
const ARTCRAFT_REMOTE_FALLBACK = "https://iris.aitherium.com/studio?mode=media";

function resolveNativeArtCraftBin() {
  if (process.platform === "win32") return null;
  const home = os.homedir();
  const candidates = [
    path.join(home, ".local", "bin", "artcraft"),
    "/usr/local/bin/artcraft",
    "/usr/bin/artcraft",
  ];
  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) return p;
    } catch (_) {}
  }
  return null;
}

function probeBridgeHealth(timeoutMs = 600) {
  return new Promise((resolve) => {
    const req = http.get(ARTCRAFT_HEALTH_URL, { timeout: timeoutMs }, (res) => {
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

function spawnNativeArtCraft(binPath) {
  try {
    const child = spawn(binPath, [], {
      detached: true,
      stdio: "ignore",
      env: {
        ...process.env,
        AITHER_ARTCRAFT_PORT: String(ARTCRAFT_BRIDGE_PORT),
        ARTCRAFT_API_BASE: `http://127.0.0.1:${ARTCRAFT_BRIDGE_PORT}`,
      },
    });
    child.on("error", () => {});
    child.unref();
    return true;
  } catch (_) {
    return false;
  }
}

async function launchOrResolveArtCraft({ preferNative = true, fallbackUrl } = {}) {
  const bridgeUp = await probeBridgeHealth(600);
  if (preferNative) {
    const nativeBin = resolveNativeArtCraftBin();
    if (nativeBin && spawnNativeArtCraft(nativeBin)) {
      return { launchedNative: true, bridgeUp, url: null, bin: nativeBin };
    }
  }
  const url = (typeof fallbackUrl === "string" && fallbackUrl.trim())
    ? fallbackUrl.trim()
    : ARTCRAFT_MC_FALLBACK;
  return { launchedNative: false, bridgeUp, url, fallback: ARTCRAFT_REMOTE_FALLBACK };
}

module.exports = {
  ARTCRAFT_BRIDGE_PORT,
  ARTCRAFT_HEALTH_URL,
  ARTCRAFT_STATUS_URL,
  ARTCRAFT_MC_FALLBACK,
  ARTCRAFT_REMOTE_FALLBACK,
  resolveNativeArtCraftBin,
  probeBridgeHealth,
  spawnNativeArtCraft,
  launchOrResolveArtCraft,
};
