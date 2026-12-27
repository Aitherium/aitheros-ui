"use strict";

// A customer's PC is not the owner's PC (Garg, 2026-10-16: Desk at 31.6 % CPU and 7 GB,
// killed from Task Manager). The tuning measured on the owner's fleet box -- above-normal
// priority, software present, no renderer backgrounding, Lend memory on -- must not ship
// to a workspace install.

const test = require("node:test");
const assert = require("node:assert/strict");
const os = require("node:os");
const { deskPosture } = require("./desk-posture.cjs");
const { wantedPriority } = require("./process-priority.cjs");
const { presentPolicy } = require("./present-policy.cjs");
const { normalize, KvLend } = require("./kv-lend.cjs");

const GARG = { host: "garg.aitherium.com", firstParty: true };

test("a workspace (tenant) install is a customer desk; the apex and no tenant are the owner's", () => {
  assert.equal(deskPosture({ env: {}, tenant: GARG }).customer, true);
  assert.equal(deskPosture({ env: {}, tenant: null }).customer, false);
  assert.equal(deskPosture({ env: {}, tenant: { host: "aitherium.com" } }).customer, false);
  assert.equal(deskPosture({ env: {}, tenant: { host: "app.aitherium.com" } }).customer, false);
});

test("the owner looking into a customer workspace from his own box keeps the owner posture", () => {
  // desk-tenant.json { host: "garg.aitherium.com", source: "owner-switch" } -> tenant.ownerSwitch
  const looking = deskPosture({ env: {}, tenant: { ...GARG, ownerSwitch: true } });
  assert.equal(looking.customer, false);
  assert.match(looking.reason, /owner's box, looking into garg\.aitherium\.com/);
  assert.equal(looking.priority, "normal");
  assert.equal(looking.lendByDefault, true);
  // a real workspace install (no owner-switch) is still a customer desk, and the override still wins
  assert.equal(deskPosture({ env: {}, tenant: { ...GARG, ownerSwitch: false } }).customer, true);
  assert.equal(deskPosture({ env: { AWDESK_POSTURE: "customer" }, tenant: { ...GARG, ownerSwitch: true } }).customer, true);
  // and the budget that follows: the owner's, not the 3000 MB one that restarted the fleet box
  const { BUDGETS } = require("./resource-watchdog.cjs");
  assert.equal((looking.customer ? BUDGETS.customer : BUDGETS.owner).totalHardMb, 12000);
});

test("AWDESK_POSTURE overrides the guess both ways", () => {
  assert.equal(deskPosture({ env: { AWDESK_POSTURE: "owner" }, tenant: GARG }).customer, false);
  assert.equal(deskPosture({ env: { AWDESK_POSTURE: "customer" }, tenant: null }).customer, true);
  assert.equal(deskPosture({ env: { AWDESK_POSTURE: "junk" }, tenant: GARG }).customer, true);
});

test("a customer desk: normal priority, Chromium throttling on, Lend memory off, GPU present", () => {
  const p = deskPosture({ env: {}, tenant: GARG });
  assert.equal(p.priority, "normal");
  assert.equal(p.present, "gpu", "nothing polls a customer's adapter: software compositing is a GPU→CPU copy per frame");
  assert.equal(p.throttle, true);
  assert.equal(p.lendByDefault, false);
  const o = deskPosture({ env: {}, tenant: null });
  assert.equal(o.priority, "normal");
  assert.equal(o.present, "gpu", "owner defaults to GPU present too; DESK_PRESENT=software opts in");
  assert.equal(o.throttle, true);
  assert.equal(o.lendByDefault, true);
});

test("process priority: both customer and owner stay at normal unless DESK_PRIORITY=above asks", () => {
  const customer = deskPosture({ env: {}, tenant: GARG });
  assert.equal(wantedPriority({}, customer), null);
  assert.equal(wantedPriority({ DESK_PRIORITY: "above" }, customer), os.constants.priority.PRIORITY_ABOVE_NORMAL);
  assert.equal(wantedPriority({}), os.constants.priority.PRIORITY_ABOVE_NORMAL, "no posture still allows default");
});

test("present policy: the posture's own ask reaches the GPU branch; DESK_PRESENT still wins", () => {
  const customer = deskPosture({ env: {}, tenant: GARG });
  // S1 (2026-11-18): this assertion is the bug being fixed — desk-posture returned "auto"
  // while present-policy read `posture.present === "gpu"`, so the GPU branch was dead.
  assert.equal(presentPolicy({ env: {}, platform: "win32", posture: customer }).present, "gpu");
  assert.equal(presentPolicy({ env: { DESK_PRESENT: "software" }, platform: "win32", posture: customer }).present, "software",
    "an explicit software override still wins");
  assert.equal(presentPolicy({ env: { DESK_PRESENT: "gpu" }, platform: "win32", posture: customer }).present, "gpu");
  const owner = deskPosture({ env: {}, tenant: null });
  assert.equal(presentPolicy({ env: {}, platform: "win32", posture: owner }).present, "gpu");
  assert.equal(presentPolicy({ env: { DESK_PRESENT: "software" }, platform: "win32", posture: owner }).present, "software");
  assert.equal(presentPolicy({ env: {}, platform: "win32" }).present, "gpu", "no posture: auto presents on the GPU");
});

test("main.cjs: a customer desk skips the DX12 info process, excises the floating avatar overlay, and a 2nd launch opens the workspace", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "main.cjs"), "utf8");
  assert.match(src, /if \(deskPostureState\.customer\) \{\s*app\.commandLine\.appendSwitch\("disable-gpu-process-for-dx12-info-collection"\);/);
  assert.match(src, /if \(deskPostureState\.customer \|\| process\.argv\.includes\("--tenant-shell"\)\) return;/);
  assert.match(src, /if \(!startInBackground && !deskPostureState\.customer && !process\.argv\.includes\("--tenant-shell"\) && companionMode\(\) === "avatar"\)/);
  assert.match(src, /if \(deskPostureState\.customer\) showDesktopApp\(\);\s*else showOverlay\(\{ focus: true \}\);/);
  assert.match(src, /if \(!deskPostureState\.throttle\) \{\s*app\.commandLine\.appendSwitch\("disable-renderer-backgrounding"\);/);
});

test("Lend memory: off by default on a customer desk, still on by default for the owner, and a saved choice wins", () => {
  assert.equal(normalize(null).enabled, true);
  assert.equal(normalize(null, { enabled: false }).enabled, false);
  assert.equal(normalize({ enabled: true }, { enabled: false }).enabled, true, "the user turned it on: on");
  const lend = new KvLend({ identity: { enrolled: () => null }, settingsFile: "Z:/nope/kv-lend.json",
    makeWindow: () => ({}), probe: () => ({}), defaults: { enabled: false } });
  assert.equal(lend.settings().enabled, false);
});
