"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const rail = require("./browser-rail.cjs");

test("normalizeUiDensity sanitizes valid, case-insensitive, and invalid inputs", () => {
  assert.equal(rail.normalizeUiDensity(undefined), "auto");
  assert.equal(rail.normalizeUiDensity(null), "auto");
  assert.equal(rail.normalizeUiDensity("huge"), "auto");
  assert.equal(rail.normalizeUiDensity("AUTO"), "auto");
  assert.equal(rail.normalizeUiDensity(" Compact "), "compact");
  assert.equal(rail.normalizeUiDensity("default"), "default");
  assert.equal(rail.normalizeUiDensity("comfortable"), "comfortable");
  assert.equal(rail.normalizeUiDensity("LARGE"), "large");
});

test("resolveUiDensity maps auto to HiDPI zoom tiers and honors explicit presets", () => {
  assert.equal(rail.resolveUiDensity("auto", { baseZoom: 1.0 }).id, "default");
  assert.equal(rail.resolveUiDensity("auto", { baseZoom: 1.25 }).id, "comfortable");
  assert.equal(rail.resolveUiDensity("auto", { baseZoom: 1.5 }).id, "large");

  // Explicit presets override HiDPI auto-detection.
  assert.equal(rail.resolveUiDensity("compact", { baseZoom: 1.5 }).id, "compact");
  assert.equal(rail.resolveUiDensity("default", { baseZoom: 1.25 }).id, "default");
  assert.equal(rail.resolveUiDensity("large", { baseZoom: 1.0 }).id, "large");
});

test("density metrics scale strictly monotonically and stay algebraically consistent", () => {
  const ordered = rail.UI_DENSITY_ORDER.map((id) => rail.UI_DENSITIES[id]);
  assert.deepEqual(rail.UI_DENSITY_ORDER, ["compact", "default", "comfortable", "large"]);
  for (const m of ordered) {
    assert.equal(m.chromeHeight, m.tabbarHeight + m.toolbarHeight, `${m.id} chromeHeight = tabbar + toolbar`);
    assert.equal(rail.chromeHeightForDensity(m, false), m.chromeHeight);
    assert.equal(rail.chromeHeightForDensity(m, true), m.chromeHeight + m.bookmarksBarHeight);
    assert.ok(m.tabHeight < m.tabbarHeight, `${m.id} tab fits inside tabbar`);
    assert.ok(m.controlHeight < m.toolbarHeight, `${m.id} toolbar controls fit inside toolbar`);
    assert.ok(m.tabMinWidth < m.tabMaxWidth, `${m.id} tabMinWidth < tabMaxWidth`);
  }
  for (let i = 1; i < ordered.length; i += 1) {
    const prev = ordered[i - 1];
    const cur = ordered[i];
    assert.ok(cur.tabbarHeight > prev.tabbarHeight, `${cur.id} tabbarHeight > ${prev.id}`);
    assert.ok(cur.tabHeight > prev.tabHeight, `${cur.id} tabHeight > ${prev.id}`);
    assert.ok(cur.tabMinWidth > prev.tabMinWidth, `${cur.id} tabMinWidth > ${prev.id}`);
    assert.ok(cur.tabFontSize > prev.tabFontSize, `${cur.id} tabFontSize > ${prev.id}`);
    assert.ok(cur.toolbarHeight > prev.toolbarHeight, `${cur.id} toolbarHeight > ${prev.id}`);
    assert.ok(cur.chromeHeight > prev.chromeHeight, `${cur.id} chromeHeight > ${prev.id}`);
    assert.ok(cur.railRowHeight > prev.railRowHeight, `${cur.id} railRowHeight > ${prev.id}`);
  }
});

test("normalizeLayout preserves uiDensity in browser-layout.json", () => {
  assert.equal(rail.normalizeLayout({}).uiDensity, "auto");
  assert.equal(rail.normalizeLayout({ uiDensity: "comfortable" }).uiDensity, "comfortable");
  assert.equal(rail.normalizeLayout({ uiDensity: "compact" }).uiDensity, "compact");
  assert.equal(rail.normalizeLayout({ uiDensity: "bogus" }).uiDensity, "auto");
});

test("browser-chrome.html and browser-window.cjs wire density CSS vars, #opt-density, and menus", () => {
  const html = fs.readFileSync(path.join(__dirname, "browser-chrome.html"), "utf8");
  const winSrc = fs.readFileSync(path.join(__dirname, "browser-window.cjs"), "utf8");
  for (const cssVar of [
    "--tabbar-h", "--tab-h", "--tab-ctl-h", "--tab-min-w", "--tab-max-w",
    "--tab-fs", "--tab-x-sz", "--toolbar-h", "--ctl-h", "--ui-fs",
    "--bmbar-h", "--rail-row-h", "--rail-ic-sz",
  ]) {
    assert.ok(html.includes(cssVar), `browser-chrome.html defines and uses ${cssVar}`);
  }
  assert.match(html, /id="opt-density"/);
  assert.match(html, /function renderDensity\(/);
  assert.match(html, /verb\("ui-density"/);
  assert.match(winSrc, /if \(action === "ui-density"\) return setUiDensity\(arg\);/);
  assert.match(winSrc, /UI Size \(\$\{uiDensityMetrics\(\)\.label\}\)/);
  // Both moreMenu and tabMenu expose the UI Size submenu.
  const menuMatches = winSrc.match(/submenu: uiDensityMenuItems\(\)/g) || [];
  assert.ok(menuMatches.length >= 2, `expected UI Size submenu in both moreMenu and tabMenu, got ${menuMatches.length}`);
});
