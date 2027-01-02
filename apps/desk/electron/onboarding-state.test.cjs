"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const {
  mergeAuthStore,
  readOnboardingState,
  writeOnboardingState,
  sanitizeOnboardingState,
} = require("./setup-wizard.cjs");

test("#023 mergeAuthStore preserves AuthStore v2 sibling profiles and entitlement_envelope", () => {
  const existing = JSON.stringify({
    version: 2,
    active_profile: "awsh",
    entitlement_envelope: "signed_env.sig64",
    profiles: {
      awsh: { access_token: "aither_pat_keep_me", scopes: ["read"] },
    },
  });
  const merged = JSON.parse(
    mergeAuthStore(
      existing,
      { access_token: "tok_portal", user: { email: "u@example.com" } },
      "https://idp.aitherium.com"
    )
  );
  assert.equal(merged.version, 2);
  assert.equal(merged.active_profile, "portal");
  assert.equal(merged.entitlement_envelope, "signed_env.sig64");
  assert.equal(merged.profiles.awsh.access_token, "aither_pat_keep_me");
  assert.equal(merged.profiles.portal.access_token, "tok_portal");
});

test("#075 onboarding-state.v1.json writes atomically, allows local_only, and rejects secret keys", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-onboard-"));
  const stateFile = path.join(tmpDir, "onboarding-state.v1.json");
  try {
    const written = writeOnboardingState(
      {
        surface: "desktop",
        tier: "homeos",
        mode: "local_only",
        stages: { welcome: { status: "done", updated_at: "2027-01-02T00:00:00Z" } },
      },
      { file: stateFile }
    );
    assert.equal(written.schema_version, 1);
    assert.equal(written.mode, "local_only");
    const reread = readOnboardingState({ file: stateFile });
    assert.equal(reread.tier, "homeos");
    assert.equal(reread.stages.welcome.status, "done");

    assert.throws(
      () => sanitizeOnboardingState({ tier: "homeos", pairing: { device_code: "secret_dc" } }),
      /forbidden secret key/
    );
    assert.throws(
      () => sanitizeOnboardingState({ tier: "homeos", access_token: "tok_leak" }),
      /forbidden secret key/
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
