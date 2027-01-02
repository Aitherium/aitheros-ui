"use strict";

/**
 * app-identity -- the two names this app carries, kept apart on purpose, plus
 * canonical `com.aitherium.aitheros` bundle ID & one-time legacy migration (#079).
 */

const fs = require("node:fs");
const path = require("node:path");

const PRODUCT_NAME = "AitherOS";
const INTERNAL_APP_NAME = "Desk";
const CANONICAL_APP_ID = "com.aitherium.aitheros";
const LEGACY_APP_ID = "com.xikhar.awdesk";
const MIGRATION_SENTINEL = ".migrated-from-awdesk";

/** The userData dir under Electron's appData dir. Pure; main.cjs pins it with
 *  app.setPath("userData", ...) so a later setName() cannot move it. */
function userDataDirFor(appDataDir) {
  return path.join(appDataDir, INTERNAL_APP_NAME);
}

/** Resolve Windows AUMID / packaged app identifier. */
function resolveAppUserModelId({ isPackaged, internalAppName }) {
  return isPackaged ? CANONICAL_APP_ID : String(internalAppName || INTERNAL_APP_NAME);
}

/** One-time idempotent copy of legacy userData into canonical directory (non-destructive). */
function migrateLegacyUserData({ legacyDir, canonicalDir }) {
  if (!legacyDir || !canonicalDir || legacyDir === canonicalDir) {
    return { migrated: false, reason: "same_or_missing_path" };
  }
  const sentinel = path.join(canonicalDir, MIGRATION_SENTINEL);
  if (fs.existsSync(sentinel)) {
    return { migrated: false, reason: "already_migrated" };
  }
  if (!fs.existsSync(legacyDir)) {
    return { migrated: false, reason: "no_legacy_dir" };
  }
  fs.mkdirSync(canonicalDir, { recursive: true });
  let copied = 0;
  for (const entry of fs.readdirSync(legacyDir)) {
    const src = path.join(legacyDir, entry);
    const dst = path.join(canonicalDir, entry);
    if (!fs.existsSync(dst)) {
      fs.cpSync(src, dst, { recursive: true });
      copied += 1;
    }
  }
  fs.writeFileSync(
    sentinel,
    JSON.stringify({ from: LEGACY_APP_ID, to: CANONICAL_APP_ID, copied }, null, 2) + "\n",
    "utf8",
  );
  return { migrated: true, copied };
}

module.exports = {
  PRODUCT_NAME,
  INTERNAL_APP_NAME,
  CANONICAL_APP_ID,
  LEGACY_APP_ID,
  MIGRATION_SENTINEL,
  userDataDirFor,
  resolveAppUserModelId,
  migrateLegacyUserData,
};
