"use strict";

/**
 * Canonical Desk application identity & one-time legacy userData migration (Action #079).
 *
 * Migrates packaged Desk installs cleanly from the historical `com.xikhar.awdesk`
 * bundle ID to `com.aitherium.aitheros` without losing existing user data.
 */

const fs = require("node:fs");
const path = require("node:path");

const CANONICAL_APP_ID = "com.aitherium.aitheros";
const LEGACY_APP_ID = "com.xikhar.awdesk";
const MIGRATION_SENTINEL = ".migrated-from-awdesk";

/**
 * Resolve the Windows AUMID / desktop application identifier.
 */
function resolveAppUserModelId({ isPackaged, internalAppName }) {
  return isPackaged ? CANONICAL_APP_ID : String(internalAppName || CANONICAL_APP_ID);
}

/**
 * Copy legacy userData directory contents into the new canonical userData directory
 * once, if the legacy directory exists and the canonical directory has not yet been
 * migrated or populated. Never deletes the legacy directory so rollback remains safe.
 */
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
  CANONICAL_APP_ID,
  LEGACY_APP_ID,
  MIGRATION_SENTINEL,
  resolveAppUserModelId,
  migrateLegacyUserData,
};
