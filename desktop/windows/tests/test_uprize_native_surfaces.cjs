"use strict";

/**
 * test_uprize_native_surfaces.cjs — Offline verification suite for UprizeOS native Windows
 * surfaces (aither-beadspace.html + uprizeos-shell.html) and awkit-shell parity.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const WIN_DIR = path.resolve(__dirname, "..");
const UI_ROOT = path.resolve(WIN_DIR, "..", "..");
const SURFACES_DIR = path.join(UI_ROOT, "packages", "awkit-shell", "surfaces");
const DESK_ELECTRON_DIR = path.join(UI_ROOT, "apps", "desk", "electron");
const VENDOR_SURFACES_DIR = path.join(UI_ROOT, "apps", "desk", "vendor", "awkit-shell", "surfaces");
const awkit = require(path.join(UI_ROOT, "packages", "awkit-shell", "index.cjs"));

const FORBIDDEN_BRAND = "Ae" + "ther";
const LEGACY_BEADSPACE = "ae" + "ther-beadspace.html";

function assertValidInlineScripts(html, label) {
  const scripts = [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/gi)];
  assert.ok(scripts.length > 0, `${label} must contain an inline <script>`);
  for (const [, code] of scripts) {
    assert.doesNotThrow(() => new Function(code), `${label} inline script must parse cleanly`);
  }
}

test("aither-beadspace.html renamed cleanly across all synced locations with zero forbidden spelling", () => {
  for (const dir of [SURFACES_DIR, WIN_DIR, DESK_ELECTRON_DIR, VENDOR_SURFACES_DIR]) {
    assert.equal(fs.existsSync(path.join(dir, LEGACY_BEADSPACE)), false, `Legacy file still exists in ${dir}`);
    assert.equal(fs.existsSync(path.join(dir, "aither-beadspace.html")), true, `Missing aither-beadspace.html in ${dir}`);
  }
  const canonical = fs.readFileSync(path.join(SURFACES_DIR, "aither-beadspace.html"));
  for (const dir of [WIN_DIR, DESK_ELECTRON_DIR, VENDOR_SURFACES_DIR]) {
    const copy = fs.readFileSync(path.join(dir, "aither-beadspace.html"));
    assert.equal(Buffer.compare(canonical, copy), 0, `aither-beadspace.html drifted in ${dir}`);
  }

  const txt = canonical.toString("utf8");
  assert.equal(txt.includes(FORBIDDEN_BRAND), false, "aither-beadspace.html must contain zero forbidden spelling");
  assert.match(txt, /127\.0\.0\.1:8150/, "aither-beadspace.html must poll local :8150 router");
  assert.match(txt, /127\.0\.0\.1:8126/, "aither-beadspace.html must poll local :8126 AitherZeal");
  assert.match(txt, /127\.0\.0\.1:8362/, "aither-beadspace.html must poll local :8362 awsh");
  assert.match(txt, /127\.0\.0\.1:8240/, "aither-beadspace.html must poll local :8240 AitherNet");
  assert.match(txt, /FALLBACK_GLOBE_PINS/, "aither-beadspace.html must include offline fallback globe pins");
  assert.match(txt, /renderPlanetEarth/, "aither-beadspace.html must render 3D Planet Earth globe");
  assert.match(txt, /selectGlobePin/, "aither-beadspace.html must support clickable 3D globe pins");
  assertValidInlineScripts(txt, "aither-beadspace.html");

  // awkit-shell index.cjs resolves both canonical and legacy filename safely
  assert.equal(awkit.SURFACE_MAP.aitherBeadspace, "aither-beadspace.html");
  assert.ok(awkit.resolveSurfacePath("aitherBeadspace").endsWith("aither-beadspace.html"));
  assert.ok(awkit.resolveSurfacePath(LEGACY_BEADSPACE).endsWith("aither-beadspace.html"));
});

test("uprizeos-shell.html provides native Windows UprizeOS shell parity alongside gargbot-shell.html", () => {
  for (const dir of [SURFACES_DIR, WIN_DIR, DESK_ELECTRON_DIR, VENDOR_SURFACES_DIR]) {
    assert.equal(fs.existsSync(path.join(dir, "uprizeos-shell.html")), true, `Missing uprizeos-shell.html in ${dir}`);
  }
  const syncTool = require(path.join(UI_ROOT, "packages", "awkit-shell", "sync-awkit-shell.cjs"));
  const canonical = fs.readFileSync(path.join(SURFACES_DIR, "uprizeos-shell.html"));
  for (const [dir, group] of [
    [WIN_DIR, "ui-windows"],
    [DESK_ELECTRON_DIR, "desk-electron"],
    [VENDOR_SURFACES_DIR, "vendor-surfaces"],
  ]) {
    const expected = syncTool.transformSurfaceForTarget("uprizeos-shell.html", group, canonical);
    const copy = fs.readFileSync(path.join(dir, "uprizeos-shell.html"));
    assert.equal(Buffer.compare(expected, copy), 0, `uprizeos-shell.html drifted in ${dir}`);
  }

  const html = canonical.toString("utf8");
  assert.equal(html.includes(FORBIDDEN_BRAND), false, "uprizeos-shell.html must contain zero forbidden spelling");
  assert.equal(html.includes("Aitherium"), false, "uprizeos-shell.html reskin must have zero Aitherium branding");
  assert.equal(html.includes("AitherOS"), false, "uprizeos-shell.html reskin must have zero AitherOS branding");
  assert.equal(html.includes("uprize.aitherium.com"), false, "uprizeos-shell.html must not wrap remote uprize.aitherium.com");
  assert.equal(html.includes("app.aitherium.com"), false, "uprizeos-shell.html must not wrap remote app.aitherium.com");

  // Compact viewport clamping parity with gargbot-shell.html
  assert.match(html, /overflow-y:\s*auto/i, "uprizeos-shell.html must scroll cleanly on compact heights");
  assert.match(html, /@media\s*\(max-height:\s*600px\)/i, "uprizeos-shell.html must clamp <=600px heights");

  // 3 Concentric Rings + Adaptive F1-F10 contexts + Dynamic AI Window (:9452) + aw* stack
  for (const token of [
    "Ring 1",
    "Ring 2",
    "Ring 3",
    "BeadSpace",
    "Planet Earth",
    "ZeroAuthy",
    "SalesCompel",
    "AwCode",
    "Dynamic AI Window",
    "aither-beadspace.html",
    "http://127.0.0.1:9452/spawn",
    'data-cmd="aw.settings.sync"',
    'data-cmd="aw.recover.list"',
    'data-cmd="aw.share.status"',
  ]) {
    assert.ok(html.includes(token), `uprizeos-shell.html missing ${token}`);
  }
  for (const ctx of ["browser", "code", "terminal", "files", "media", "chat", "desktop"]) {
    assert.match(html, new RegExp(`\\b${ctx}:\\s*\\[`), `uprizeos-shell.html missing adaptive context ${ctx}`);
  }
  assertValidInlineScripts(html, "uprizeos-shell.html");

  assert.equal(awkit.SURFACE_MAP.uprizeos, "uprizeos-shell.html");
  assert.ok(awkit.resolveSurfacePath("uprizeos").endsWith("uprizeos-shell.html"));
});
