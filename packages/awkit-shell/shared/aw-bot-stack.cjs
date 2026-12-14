"use strict";

const fs = require("node:fs");
const path = require("node:path");

function loadBotStackManifest() {
  const candidates = [
    path.join(__dirname, "aw-bot-stack-manifest.json"),
    path.resolve(__dirname, "..", "..", "..", "packages", "awkit-shell", "shared", "aw-bot-stack-manifest.json"),
  ];
  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) {
        const parsed = JSON.parse(fs.readFileSync(p, "utf8"));
        if (parsed && parsed.capabilities && typeof parsed.capabilities === "object") {
          return parsed;
        }
      }
    } catch { /* fallback */ }
  }
  return { version: 1, modes: ["selfhosted", "platform", "hybrid"], capabilities: {}, reference_bots: {} };
}

const BOT_STACK_MANIFEST = loadBotStackManifest();

function getBotProfile(slug = "gargbot") {
  const key = String(slug || "gargbot").trim().toLowerCase();
  const bots = BOT_STACK_MANIFEST.reference_bots || {};
  return bots[key] || {
    tenant_id: `tnt_${key}`,
    slug: key,
    brand: key,
    required_capabilities: Object.keys(BOT_STACK_MANIFEST.capabilities || {}),
    snapshot_paths: ["data/uploads", "data/exports"],
  };
}

module.exports = {
  BOT_STACK_MANIFEST,
  loadBotStackManifest,
  getBotProfile,
};
