"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const {
  buildLuaCommands,
  calculateWindowPosition,
  clampPositionToMonitor,
  findHyprlandClient,
  logicalMonitorRect,
} = require("./hyprland-window.cjs");

test("findHyprlandClient matches the app class and process", () => {
  const clients = [
    { class: "desk", pid: 42, address: "0xabc" },
    { class: "desk", pid: 77, address: "0xdef" },
  ];

  assert.equal(findHyprlandClient(clients, 77)?.address, "0xdef");
  assert.equal(findHyprlandClient(clients, 99), undefined);
});

test("calculateWindowPosition uses the monitor work area", () => {
  const monitor = {
    x: 0,
    y: 0,
    width: 1920,
    height: 1080,
    reserved: [0, 34, 0, 0],
  };

  assert.deepEqual(calculateWindowPosition(monitor, 430, 680, 24), {
    x: 1466,
    y: 376,
  });
});

test("buildLuaCommands enables stable floating and pinned properties", () => {
  const commands = buildLuaCommands(
    {
      address: "0xabc",
      floating: false,
      pinned: false,
      size: [1904, 1030],
    },
    { x: 0, y: 0, width: 1920, height: 1080, reserved: [0, 34, 0, 0] },
    430,
    680,
  ).join("\n");

  assert.match(commands, /float\(\{ action = "on"/);
  assert.match(commands, /resize\(\{ x = 430, y = 680/);
  assert.match(commands, /move\(\{ x = 1466, y = 376/);
  assert.match(commands, /pin\(\{ action = "on"/);
  assert.match(commands, /alter_zorder/);
  assert.match(commands, /prop = "no_blur"/);
  assert.match(commands, /prop = "decorate"/);
  assert.match(commands, /prop = "opacity", value = "1"/);
  assert.match(commands, /prop = "opacity_inactive_override", value = "1"/);
  assert.match(commands, /prop = "opacity_fullscreen_override", value = "1"/);
});

test("buildLuaCommands can refresh compositor properties without moving the window", () => {
  const commands = buildLuaCommands(
    {
      address: "0xabc",
      floating: true,
      pinned: true,
      size: [430, 680],
    },
    { x: 0, y: 0, width: 1920, height: 1080, reserved: [0, 34, 0, 0] },
    430,
    680,
    24,
    { reposition: false },
  ).join("\n");

  assert.doesNotMatch(commands, /window\.move/);
  assert.doesNotMatch(commands, /window\.pin/);
  assert.match(commands, /alter_zorder/);
  assert.match(commands, /prop = "no_blur"/);
  assert.match(commands, /prop = "opacity_override", value = "1"/);
});

test("buildLuaCommands restores an explicitly saved position", () => {
  const commands = buildLuaCommands(
    {
      address: "0xabc",
      floating: true,
      pinned: true,
      size: [430, 680],
    },
    { x: 0, y: 0, width: 1920, height: 1080, reserved: [0, 34, 0, 0] },
    430,
    680,
    24,
    { position: { x: 321, y: 234 }, reposition: true },
  ).join("\n");

  assert.match(commands, /window\.move\(\{ x = 321, y = 234/);
});

test("findHyprlandClient matches capitalized Desk class and prefers avatar title over AitherBrowser", () => {
  const clients = [
    {
      class: "Desk",
      initialClass: "Desk",
      title: "AWXR — Spatial Control — AitherBrowser",
      initialTitle: "AWXR — Spatial Control — AitherBrowser",
      pid: 3868484,
      floating: false,
      address: "0xbrowser",
    },
    {
      class: "Desk",
      initialClass: "Desk",
      title: "AitherOS",
      initialTitle: "AitherOS",
      pid: 3868484,
      floating: true,
      address: "0xavatar",
    },
  ];

  assert.equal(findHyprlandClient(clients, 3868484)?.address, "0xavatar");
});

test("calculateWindowPosition converts HiDPI physical monitor pixels using scale to logical bounds", () => {
  const hidpiMonitor = {
    x: 0,
    y: 0,
    width: 2560,
    height: 1600,
    scale: 1.33,
    transform: 0,
    reserved: [8, 32, 0, 56],
  };

  const rect = logicalMonitorRect(hidpiMonitor);
  assert.equal(rect.width, 1920);
  assert.equal(rect.height, 1200);

  const pos = calculateWindowPosition(hidpiMonitor, 320, 480, 24);
  assert.equal(pos.x, 1576);
  assert.equal(pos.y, 640);
  assert.ok(pos.x + 320 <= 1920, "avatar x+width must stay inside 1920 logical width");
  assert.ok(pos.y + 480 <= 1200, "avatar y+height must stay inside 1200 logical height");

  const clamped = clampPositionToMonitor(hidpiMonitor, { x: 2112, y: 904 }, 320, 480);
  assert.equal(clamped.x, 1600);
  assert.equal(clamped.y, 664);
});

test("buildLuaCommands unmutes avatar trapped in special:desk-nudge-muted and clamps off-screen coords", () => {
  const commands = buildLuaCommands(
    {
      address: "0x56372f546a00",
      class: "Desk",
      title: "AitherOS",
      workspace: { id: -98, name: "special:desk-nudge-muted" },
      floating: true,
      pinned: false,
      size: [320, 480],
    },
    { x: 0, y: 0, width: 2560, height: 1600, scale: 1.33, reserved: [8, 32, 0, 56] },
    320,
    480,
    24,
    { position: { x: 2112, y: 904 }, reposition: true, activeWorkspace: "4" },
  ).join("\n");

  assert.match(commands, /move_to_workspace_silent\(\{ workspace = "4"/);
  assert.match(commands, /window\.move\(\{ x = 1600, y = 664/);
  assert.match(commands, /pin\(\{ action = "on"/);
});
