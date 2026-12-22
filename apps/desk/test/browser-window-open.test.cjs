"use strict";

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const ELECTRON_DIR = path.resolve(__dirname, "..", "electron");

describe("AitherBrowser default-open regression guard (zero xdg-open infinite loop)", () => {
  it("browser-window.cjs does not block createBrowserWindow with AITHER_USE_LEGACY_ELECTRON_BROWSER or shell.openExternal loop", () => {
    const src = fs.readFileSync(path.join(ELECTRON_DIR, "browser-window.cjs"), "utf8");
    const fnStart = src.indexOf("function createBrowserWindow(");
    assert.ok(fnStart > 0, "createBrowserWindow must exist");
    const head = src.slice(fnStart, fnStart + 800).replace(/\/\/[^\n]*/g, "");
    assert.doesNotMatch(
      head,
      /AITHER_USE_LEGACY_ELECTRON_BROWSER\s*!==\s*["']1["']/,
      "createBrowserWindow must not disable Electron AitherBrowser by default",
    );
    assert.doesNotMatch(
      head,
      /shell\.openExternal\(/,
      "createBrowserWindow must not bounce back into shell.openExternal (triggers xdg-open loop when AitherBrowser is default)",
    );
  });

  it("main.cjs browserHandler and browser.open report opened:true/false honestly", () => {
    const src = fs.readFileSync(path.join(ELECTRON_DIR, "main.cjs"), "utf8");
    assert.match(src, /case "browser\.open":\s*\{\s*const opened = Boolean\(browserWindow\.createBrowserWindow/);
    assert.match(src, /browserHandler:\s*\(url\)\s*=>\s*\{[\s\S]{0,400}if \(!bw\) return \{ ok: false, opened: false/);
  });
});
