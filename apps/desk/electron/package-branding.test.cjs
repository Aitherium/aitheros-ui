"use strict";

// Desk ships to customers from github.com/Aitherium/aitheros-ui. The package metadata
// still named the upstream fork (author/homepage/repository/bugs = xikhar/persona),
// which electron-builder stamps into the Windows exe CompanyName, the uninstall
// entry's Publisher, the deb maintainer and the mac copyright.
//
// appId stays "com.xikhar.awdesk" ON PURPOSE. electron-builder derives the NSIS
// APP_GUID from appId, and that GUID keys the install + uninstall registry entries
// (Software\<guid>, ...\Uninstall\<guid>); main.cjs also sets it as the Windows
// AppUserModelId that toasts and taskbar pins bind to. Changing it would make the
// next installer treat every existing install as a different app: a second copy,
// orphaned shortcuts and pins.
//
// Product rename 2026-10-15: Desk -> Aither. productName is "Aither" (installer title,
// Start menu, uninstall entry, Dock/menu bar), but win/mac.executableName pins the
// FILES to "Desk": Desk.exe, the Programs\Desk install dir (electron-builder's
// APP_FILENAME = productFilename), "Uninstall Desk.exe" (3268_Install-Desk.ps1 keys on
// it) and Desk.app (desk-update.cjs swaps that bundle). userData stays "Desk" through
// app.setName(INTERNAL_APP_NAME) -- see app-identity.test.cjs. electron-builder renames
// the old "Aither Desk.lnk" shortcut to "Aither.lnk" on upgrade (oldShortcutName).

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "package.json"), "utf8"));

function urlOf(v) {
  return typeof v === "string" ? v : (v && v.url) || "";
}

test("customer-facing metadata names Aitherium, not the upstream fork", () => {
  const author = typeof pkg.author === "string" ? pkg.author : JSON.stringify(pkg.author || {});
  for (const [field, value] of [
    ["author", author],
    ["homepage", pkg.homepage || ""],
    ["repository", urlOf(pkg.repository)],
    ["bugs", urlOf(pkg.bugs)],
    ["description", pkg.description || ""],
    ["build.copyright", pkg.build.copyright || ""],
  ]) {
    assert.ok(!/xikhar|persona/i.test(value), `${field} still names the upstream fork: ${value}`);
  }
  assert.equal(pkg.author.name, "Aitherium");
  // FpmTarget refuses to build the .deb without an author email (or linux.maintainer).
  assert.ok(pkg.author.email || (pkg.build.linux && pkg.build.linux.maintainer), "deb needs a maintainer email");
  assert.match(pkg.homepage, /^https:\/\/github\.com\/Aitherium\/aitheros-ui\b/);
  assert.match(urlOf(pkg.repository), /github\.com\/Aitherium\/aitheros-ui\.git$/);
  assert.match(urlOf(pkg.bugs), /^https:\/\/github\.com\/Aitherium\/aitheros-ui\/issues$/);
  assert.match(pkg.build.copyright, /Aitherium/);
});

test("install identity keeps appId so existing installs upgrade in place, while binaries & metadata name AitherOS", () => {
  assert.equal(pkg.build.appId, "com.aitherium.aitheros");
  assert.equal(pkg.name, "aitheros");
  assert.equal(pkg.build.win.executableName, "AitherOS");
  assert.equal(pkg.build.mac.executableName, "AitherOS");
  assert.equal(pkg.build.linux.executableName, "aitheros");
  assert.equal(pkg.desktopName, "aitheros.desktop");
  const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const appIdentity = require("./app-identity.cjs");
  assert.equal(appIdentity.CANONICAL_APP_ID, pkg.build.appId);
  assert.ok(mainSrc.includes('require("./app-identity.cjs")'), "main.cjs must use app-identity.cjs");
});

test("the product is called AitherOS everywhere a customer looks", () => {
  assert.equal(pkg.build.productName, "AitherOS");
  assert.equal(pkg.build.nsis.shortcutName, "AitherOS");
  assert.equal(pkg.build.nsis.uninstallDisplayName, "AitherOS");
  assert.match(pkg.description, /^AitherOS:/);
});

test("release asset names carry the AitherOS brand (desk-update.cjs and adk match AitherOS-<ver>-... and legacy Desk-<ver>-...)", () => {
  assert.equal(pkg.build.win.artifactName, "AitherOS-${version}-windows-${arch}-setup.${ext}");
  assert.equal(pkg.build.mac.artifactName, "AitherOS-${version}-macos-${arch}.${ext}");
  assert.equal(pkg.build.linux.artifactName, "AitherOS-${version}-linux-${arch}.${ext}");
});
