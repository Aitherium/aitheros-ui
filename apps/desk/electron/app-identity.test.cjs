"use strict";

// Product rename 2026-10-15 (Desk -> Aither) + 2027 bundle ID migration (com.aitherium.aitheros).

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const appIdentity = require("./app-identity.cjs");
const { PRODUCT_NAME, INTERNAL_APP_NAME, userDataDirFor } = appIdentity;
const { badgeTooltip } = require("./badge.cjs");
const deskTenant = require("./desk-tenant.cjs");
const onboarding = require("./onboarding-state.cjs");

const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");

test("the userData dir is unchanged by the rename: <appData>/Desk", () => {
  assert.equal(INTERNAL_APP_NAME, "Desk");
  const appData = path.join("C:", "Users", "x", "AppData", "Roaming");
  assert.equal(userDataDirFor(appData), path.join(appData, "Desk"));
});

test("main.cjs names the app by its INTERNAL name and pins userData before anything reads it", () => {
  assert.ok(!/app\.setName\(\s*["'`]/.test(mainSrc), "app.setName() must take INTERNAL_APP_NAME, never a literal");
  const setName = mainSrc.indexOf("app.setName(INTERNAL_APP_NAME)");
  const setPath = mainSrc.indexOf('app.setPath("userData", userDataDirFor(app.getPath("appData")))');
  assert.ok(setName > 0 && setPath > setName, "setName(INTERNAL_APP_NAME) then setPath(userData)");
  const ready = mainSrc.indexOf("app.whenReady()");
  assert.ok(ready === -1 || setPath < ready, "userData must be pinned before ready");
});

test("cast-config's out-of-Electron fallback agrees with the pinned dir", () => {
  const src = fs.readFileSync(path.join(__dirname, "cast-config.cjs"), "utf8");
  assert.match(src, /require\("\.\/app-identity\.cjs"\)\.INTERNAL_APP_NAME/);
});

test("customers see AitherOS: product name, tray tooltip, window titles, About, notices", () => {
  assert.equal(PRODUCT_NAME, "AitherOS");
  assert.equal(badgeTooltip(0, 0), "AitherOS");
  assert.match(badgeTooltip(1, 1), /^AitherOS — /);
  assert.equal(deskTenant.decorateTitle(PRODUCT_NAME, { name: "GARG" }), "AitherOS · GARG");
  assert.ok(!/title: "Desk"/.test(mainSrc), "a window title still says Desk");
  assert.ok(!/About Desk/.test(mainSrc), "About still says Desk");
  assert.ok(!/`Desk \$\{/.test(mainSrc), "an update notice still says Desk");
  const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
  assert.match(html, /<title>AitherOS<\/title>/);
});

test("app-identity resolves canonical com.aitherium.aitheros and migrates legacy userData once", () => {
  assert.equal(
    appIdentity.resolveAppUserModelId({ isPackaged: true, internalAppName: INTERNAL_APP_NAME }),
    "com.aitherium.aitheros",
  );
  assert.equal(
    appIdentity.resolveAppUserModelId({ isPackaged: false, internalAppName: INTERNAL_APP_NAME }),
    INTERNAL_APP_NAME,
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
