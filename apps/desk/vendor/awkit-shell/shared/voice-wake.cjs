"use strict";

const fs = require("node:fs");
const path = require("node:path");

const DEFAULT_MANIFEST = Object.freeze({
  version: 1,
  canonical: "aither",
  greetings: ["hey", "hi", "ok", "okay", "yo", "hello", "hay"],
  aliases: ["aither", "aether", "ether", "ayther", "eyther", "eather", "ather", "aithor", "aithur", "ither"],
  greeting_only_aliases: ["either", "third"],
  extra_phrases: ["hey fairy"],
});

function loadVoiceWakeManifest() {
  const candidates = [
    path.join(__dirname, "voice-wake-manifest.json"),
    path.resolve(__dirname, "..", "..", "..", "packages", "awkit-shell", "shared", "voice-wake-manifest.json"),
  ];
  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) {
        const parsed = JSON.parse(fs.readFileSync(p, "utf8"));
        if (parsed && Array.isArray(parsed.aliases) && parsed.aliases.length) {
          return parsed;
        }
      }
    } catch { /* fallback */ }
  }
  return DEFAULT_MANIFEST;
}

const MANIFEST = loadVoiceWakeManifest();
const WAKE_GREETINGS_ALT = (MANIFEST.greetings || DEFAULT_MANIFEST.greetings).join("|");
const AITHER_ALIASES_ALT = (MANIFEST.aliases || DEFAULT_MANIFEST.aliases).join("|");

module.exports = {
  MANIFEST,
  WAKE_GREETINGS_ALT,
  AITHER_ALIASES_ALT,
  loadVoiceWakeManifest,
};
