"use strict";

/**
 * Unified cross-device OOBE & pairing state (`onboarding-state.v1.json`) helper (Action #075).
 */

const fs = require("node:fs");
const path = require("node:path");

const SCHEMA_VERSION = "onboarding-state.v1";

function defaultOnboardingState(surface = "desktop") {
  return {
    schema_version: SCHEMA_VERSION,
    surface,
    completed_steps: [],
    paired_devices: [],
    edition: "hearth",
    updated_at: new Date().toISOString(),
  };
}

function readOnboardingState(filePath, surface = "desktop") {
  if (!filePath || !fs.existsSync(filePath)) {
    return defaultOnboardingState(surface);
  }
  const raw = JSON.parse(fs.readFileSync(filePath, "utf8"));
  if (raw.schema_version !== SCHEMA_VERSION) {
    throw new Error(`Unsupported onboarding state schema: ${raw.schema_version}`);
  }
  return {
    ...defaultOnboardingState(surface),
    ...raw,
    completed_steps: Array.isArray(raw.completed_steps) ? raw.completed_steps : [],
    paired_devices: Array.isArray(raw.paired_devices) ? raw.paired_devices : [],
  };
}

function writeOnboardingState(filePath, patch, surface = "desktop") {
  const current = readOnboardingState(filePath, surface);
  const nextSteps = Array.from(
    new Set([...current.completed_steps, ...(patch.completed_steps || [])]),
  );
  const next = {
    ...current,
    ...patch,
    schema_version: SCHEMA_VERSION,
    completed_steps: nextSteps,
    updated_at: new Date().toISOString(),
  };
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  const tmp = `${filePath}.tmp-${process.pid}`;
  fs.writeFileSync(tmp, JSON.stringify(next, null, 2) + "\n", "utf8");
  fs.renameSync(tmp, filePath);
  return next;
}

module.exports = {
  SCHEMA_VERSION,
  defaultOnboardingState,
  readOnboardingState,
  writeOnboardingState,
};
