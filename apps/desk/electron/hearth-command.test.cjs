"use strict";

/**
 * Hearth on the desk: one registry row, one runCommand arm, and a desktop-app URL
 * that opens the `hearth` window on arrival. Removing any of the three fails here.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { COMMANDS } = require("./command-registry.cjs");

const read = (f) => fs.readFileSync(path.join(__dirname, f), "utf8");

test("the registry lists Hearth on the tray and the palette", () => {
  const row = COMMANDS.find((c) => c.id === "hearth.open");
  assert.ok(row, "hearth.open is not in the command registry");
  // Palette only since 2026-10-03 (tray cut to where-to-go rows).
  assert.deepEqual([...row.surfaces], ["palette"]);
});

test("runCommand opens the desktop app on the hearth window", () => {
  assert.match(read("main.cjs"), /case "hearth\.open":[\s\S]{0,200}openHomeOsShell\(\)[\s\S]{0,80}showDesktopApp\(\{ app: "hearth" \}\)/);
});

test("the desktop app URL carries ?app= and the first load uses it", () => {
  const src = read("living-desktop-window.cjs");
  assert.match(src, /if \(app\) url\.searchParams\.set\("app", app\);/);
  // Computed after the session sync (it may move the base to the workspace host).
  assert.match(src, /appWin\.loadURL\(desktopAppUrl\(app\)\)/);
});
