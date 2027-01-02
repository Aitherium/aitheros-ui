"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");

const appIdentity = require("./app-identity.cjs");
const onboarding = require("./onboarding-state.cjs");

test("app-identity resolves canonical com.aitherium.aitheros and migrates legacy userData once", () => {
  assert.equal(
    appIdentity.resolveAppUserModelId({ isPackaged: true, internalAppName: "AitherDeskDev" }),
    "com.aitherium.aitheros",
  );
  assert.equal(
    appIdentity.resolveAppUserModelId({ isPackaged: false, internalAppName: "AitherDeskDev" }),
    "AitherDeskDev",
  );

  const root = fs.mkdtempSync(path.join(os.tmpdir(), "desk-id-"));
  const legacyDir = path.join(root, "awdesk");
  const canonicalDir = path.join(root, "aitheros");
  fs.mkdirSync(legacyDir, { recursive: true });
  fs.writeFileSync(path.join(legacyDir, "prefs.json"), '{"theme":"darkglass"}', "utf8");

  const first = appIdentity.migrateLegacyUserData({ legacyDir, canonicalDir });
  assert.equal(first.migrated, true);
  assert.equal(first.copied, 1);
  assert.equal(fs.readFileSync(path.join(canonicalDir, "prefs.json"), "utf8"), '{"theme":"darkglass"}');

  // Idempotent on second call
  const second = appIdentity.migrateLegacyUserData({ legacyDir, canonicalDir });
  assert.equal(second.migrated, false);
  assert.equal(second.reason, "already_migrated");
});

test("onboarding-state.v1 round-trips and merges completed_steps atomically", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "oobe-state-"));
  const statePath = path.join(root, "onboarding-state.v1.json");
  const initial = onboarding.readOnboardingState(statePath, "desktop");
  assert.equal(initial.schema_version, "onboarding-state.v1");

  onboarding.writeOnboardingState(statePath, { completed_steps: ["welcome", "edition"], edition: "aitheros" });
  const merged = onboarding.writeOnboardingState(statePath, { completed_steps: ["edition", "pair_phone"] });
  assert.deepEqual(merged.completed_steps, ["welcome", "edition", "pair_phone"]);
  assert.equal(merged.edition, "aitheros");
});
