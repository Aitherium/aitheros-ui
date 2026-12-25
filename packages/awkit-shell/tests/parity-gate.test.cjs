"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const awkit = require("../index.cjs");
const syncTool = require("../sync-awkit-shell.cjs");

test("window-classifier separates Web·AGY Chrome tab from native standalone AGY app", () => {
  const webAgyWin = {
    hwnd: "101",
    className: "chrome",
    title: "Antigravity — Google Chrome",
    active: false,
    minimized: false,
    workspace: 1,
  };
  const webAgyLinux = {
    address: "0xaaa1",
    class: "google-chrome",
    title: "Antigravity Workspace - Google Chrome",
    active: false,
    workspace: 1,
  };
  const nativeAgyWin = {
    hwnd: "102",
    className: "Antigravity.exe",
    title: "Scenario — Antigravity",
    active: true,
    minimized: false,
    workspace: 1,
  };
  const nativeAgyLinux = {
    address: "0xbbb2",
    class: "antigravity",
    title: "Scenario - Google Antigravity",
    active: false,
    workspace: 2,
  };

  assert.equal(awkit.isRegularBrowser(webAgyWin), true);
  assert.equal(awkit.isNativeAntigravity(webAgyWin), false);
  assert.equal(awkit.isRegularBrowser(webAgyLinux), true);
  assert.equal(awkit.isNativeAntigravity(webAgyLinux), false);

  assert.equal(awkit.isRegularBrowser(nativeAgyWin), false);
  assert.equal(awkit.isNativeAntigravity(nativeAgyWin), true);
  assert.equal(awkit.isRegularBrowser(nativeAgyLinux), false);
  assert.equal(awkit.isNativeAntigravity(nativeAgyLinux), true);

  const webMeta = awkit.classifyWindow(webAgyWin);
  assert.equal(webMeta.kind, "browser");
  assert.equal(webMeta.label, "Web·AGY");
  assert.equal(webMeta.stripLabel, "Web · AGY");
  assert.equal(webMeta.icon, "globe");
  assert.equal(webMeta.color, "#60A5FA");

  const agyMeta = awkit.classifyWindow(nativeAgyWin);
  assert.equal(agyMeta.kind, "agy");
  assert.equal(agyMeta.label, "AGY");
  assert.equal(agyMeta.icon, "zap");
  assert.equal(agyMeta.color, "#FACC15");
  assert.match(agyMeta.stripLabel, /^AGY · Scenario/);
});

test("window-classifier gives local AitherOS apps distinct non-browser icons and colors", () => {
  const cases = [
    [{ className: "chrome-127.0.0.1__aitherone-Default", title: "AitherOne" }, "AitherOne", "layers", "#38BDF8"],
    [{ className: "chrome-127.0.0.1__fusion-Default", title: "AitherOS Fusion" }, "Fusion", "share", "#A78BFA"],
    [{ className: "chrome-127.0.0.1__-Default", title: "AitherOS Command Center" }, "CmdCtr", "compass", "#00E5FF"],
    [{ className: "chrome-127.0.0.1__brain-Default", title: "Six Pillars Cognitive Spine" }, "6-Pillars", "brain", "#34D399"],
    [{ className: "chrome-127.0.0.1__dreams-Default", title: "Aither Dreams" }, "Dreams", "brain", "#C084FC"],
    [{ className: "chrome-127.0.0.1__strata-Default", title: "Strata Files" }, "Strata", "folder", "#38BDF8"],
    [{ className: "chrome-127.0.0.1__iris-Default", title: "Iris MediaDirector" }, "Iris", "image", "#F472B6"],
    [{ className: "chrome-127.0.0.1__eusyra-Default", title: "Eusyra Studio" }, "Eusyra", "sparkles", "#A855F7"],
    [{ className: "chrome-127.0.0.1__artcraft-Default", title: "ArtCraft Studio" }, "ArtCraft", "sparkles", "#EC4899"],
  ];
  for (const [win, label, icon, color] of cases) {
    assert.equal(awkit.isRegularBrowser(win), false, `${label} must not be classified as generic browser`);
    const m = awkit.classifyWindow(win);
    assert.equal(m.label, label);
    assert.equal(m.icon, icon);
    assert.equal(m.color, color);
  }
});

test("formatDockSlots puts minimized windows first with ↓, active cyan, other-workspace 2·, and #1/#2 duplicates", () => {
  const wins = [
    { hwnd: "1", className: "antigravity", title: "Repo A — Antigravity", active: true, minimized: false, workspace: 1 },
    { hwnd: "2", className: "chrome", title: "Antigravity — Google Chrome", active: false, minimized: true, workspace: 1 },
    { hwnd: "3", className: "antigravity", title: "Repo B — Antigravity", active: false, minimized: false, workspace: 2 },
    { hwnd: "4", address: "0x4", class: "foot", title: "Terminal", active: false, workspace: -98 },
  ];

  const slots = awkit.formatDockSlots(wins, { activeWorkspace: 1 });
  assert.equal(slots.length, 4);

  // Minimized windows ALWAYS first (Win32 IsIconic + Hyprland ws < 0)
  assert.equal(slots[0].hwnd, "2");
  assert.equal(slots[0].docked, true);
  assert.equal(slots[0].stateClass, "docked");
  assert.equal(slots[0].lb, "↓Web·AGY");

  assert.equal(slots[1].hwnd, "4");
  assert.equal(slots[1].docked, true);
  assert.equal(slots[1].lb, "↓Terminal");

  // Active focused window next (cyan click-to-minimize) with duplicate #1
  assert.equal(slots[2].hwnd, "1");
  assert.equal(slots[2].focused, true);
  assert.equal(slots[2].stateClass, "focused-win");
  assert.equal(slots[2].color, "#00E5FF");
  assert.equal(slots[2].lb, "AGY#1");

  // Other-workspace window carries 2· prefix + duplicate #2
  assert.equal(slots[3].hwnd, "3");
  assert.equal(slots[3].lb, "2·AGY#2");
});

test("hotbar-manifest.json v2 puts DOCK 1/2 & DOCK 2/2 first and matches tokens/ and desk/vendor/", () => {
  const manifest = awkit.readHotbarManifest();
  assert.ok(manifest, "hotbar-manifest.json must parse");
  assert.equal(manifest.default_layer, "dock1");
  assert.equal(manifest.bank_order[0], "dock1");
  assert.equal(manifest.bank_order[1], "dock2");

  const canonical = fs.readFileSync(awkit.MANIFEST_PATH);
  const tokensPath = path.join(syncTool.UI_ROOT, "tokens", "hotbar-manifest.json");
  assert.equal(Buffer.compare(canonical, fs.readFileSync(tokensPath)), 0, "tokens/hotbar-manifest.json drifted");
});

test("canonical surfaces include DOCK 1/2 default hotbar, classifier winstrip, and 3D+Fairy toggle", () => {
  for (const [key, filename] of Object.entries(awkit.SURFACE_MAP)) {
    const p = awkit.resolveSurfacePath(key);
    assert.ok(p && fs.existsSync(p), `Missing canonical surface for ${key} (${filename})`);
  }

  const hotbar = fs.readFileSync(awkit.resolveSurfacePath("hotbar"), "utf8");
  assert.match(hotbar, /src="\.\.\/shared\/window-classifier\.js"/);
  assert.match(hotbar, /DOCK 1\/2/);
  assert.match(hotbar, /DOCK 2\/2/);
  assert.match(hotbar, /aitheros-hotbar-row-v4/);

  const winstrip = fs.readFileSync(awkit.resolveSurfacePath("winstrip"), "utf8");
  assert.match(winstrip, /src="\.\.\/shared\/window-classifier\.js"/);
  assert.match(winstrip, /sortDockWindows/);

  const left = fs.readFileSync(awkit.resolveSurfacePath("left"), "utf8");
  assert.match(left, /id="avatarModeBtn"/);
  assert.match(left, /display\.mode\.both/);
  assert.match(left, /3D\+Fairy/);

  assert.ok(fs.existsSync(awkit.HYPR_RULES_PATH), "Missing canonical Linux Hyprland rules conf");
  const hyprRules = fs.readFileSync(awkit.HYPR_RULES_PATH, "utf8");
  for (const line of hyprRules.split(/\r?\n/)) {
    if (line.trim().startsWith("windowrulev2")) {
      assert.match(line, /(?:initialTitle|title):\^\(/, `Unscoped Desk windowrulev2: ${line}`);
    }
  }
});

test("zero-drift gate: sync-awkit-shell --check passes with 0 drifted files", () => {
  const deskRoot = syncTool.resolveDeskRoot();
  if (!fs.existsSync(path.join(deskRoot, "package.json"))) {
    return; // skip cross-repo check only if D:\desk isn't checked out beside aitheros-ui
  }
  const res = syncTool.runSync({ check: true, deskRoot });
  assert.equal(
    res.ok,
    true,
    `Drift detected between aitheros-ui and desk:\n${res.drifted.map((d) => `${d.group}: ${d.dst}`).join("\n")}`,
  );
  assert.equal(res.drifted.length, 0);
  assert.ok(res.total >= 40);
});

test("cross-OS parity gate: Linux Waybar Omni pills, wake-word manifest, and Fairy Card match Windows awkit-shell", () => {
  // 1. Canonical voice-wake-manifest.json exists and is loaded by BOTH Linux & Windows
  const wakeManifestPath = path.join(syncTool.UI_ROOT, "packages", "awkit-shell", "shared", "voice-wake-manifest.json");
  assert.ok(fs.existsSync(wakeManifestPath), "Missing canonical voice-wake-manifest.json in packages/awkit-shell/shared/");
  const wakeManifest = JSON.parse(fs.readFileSync(wakeManifestPath, "utf8"));
  for (const required of ["aither", "aether", "ether", "ayther", "eather"]) {
    assert.ok(wakeManifest.aliases.includes(required), `voice-wake-manifest.json missing alias: ${required}`);
  }

  const linuxVoice = fs.readFileSync(path.join(syncTool.UI_ROOT, "desktop", "linux", "awnix-fairy-voice"), "utf8");
  assert.match(linuxVoice, /voice-wake-manifest\.json/, "Linux awnix-fairy-voice must load canonical voice-wake-manifest.json");

  const deskRoot = syncTool.resolveDeskRoot();
  if (fs.existsSync(path.join(deskRoot, "electron", "voice-gate.cjs"))) {
    for (const f of ["voice-gate.cjs", "toolkit-core.cjs", "win-input-bridge.cjs"]) {
      const src = fs.readFileSync(path.join(deskRoot, "electron", f), "utf8");
      assert.match(src, /awkit-shell\/shared\/voice-wake\.cjs/, `Windows ${f} must load canonical awkit-shell voice-wake.cjs`);
    }
    const mainSrc = fs.readFileSync(path.join(deskRoot, "electron", "main.cjs"), "utf8");
    assert.match(mainSrc, /function sendBubble[\s\S]{0,900}encasingShell\.showBubble\(/, "Windows sendBubble must use unified awnix0 Fairy Card");
  }

  // 2. Linux Waybar consolidated top-left workspace+mode pill & right-side Omni pills match Windows encasing-shell-topbar.html
  const waybarJsonc = fs.readFileSync(path.join(syncTool.UI_ROOT, "desktop", "linux", "waybar.jsonc"), "utf8");
  const topbarHtml = fs.readFileSync(awkit.resolveSurfacePath("topbar"), "utf8");
  const wsMenuHtml = fs.readFileSync(awkit.resolveSurfacePath("workspaceMenu"), "utf8");
  const omniPairs = [
    ["custom/workspace", 'id="workspacePill"'],
    ["custom/recording", 'id="recBtn"'],
    ["custom/trio", 'id="trioPill"'],
    ["custom/sysops", 'id="sysopsPill"'],
    ["custom/device", 'id="devicePill"'],
    ["custom/inbox", 'id="inboxBtn"'],
    ["custom/mode", 'id="modePill"'],
  ];
  for (const [linuxMod, winId] of omniPairs) {
    assert.ok(waybarJsonc.includes(`"${linuxMod}"`), `Linux waybar.jsonc missing ${linuxMod}`);
    assert.ok(topbarHtml.includes(winId), `Windows encasing-shell-topbar.html drifted from Linux ${linuxMod} (missing ${winId})`);
  }
  assert.ok(!topbarHtml.includes('id="brandBtn"'), "Consolidated Windows topbar must not duplicate legacy #brandBtn beside #workspacePill");
  assert.ok(!topbarHtml.includes('id="layoutBtn"'), "Consolidated Windows topbar must fold mode switching into slot-0 #workspacePill (matching awnix0)");
  assert.match(wsMenuHtml, /HomeOS[\s\S]*AitherOS[\s\S]*UprizeOS[\s\S]*Zen Mode/, "Windows Dark Glass workspace-menu popover must expose 2x2 awnix0 Desktop Modes");

  // 3. Canonical aw* Bot Stack Contract (vertical + horizontal) wired into GargBot & Desk
  const botStackPath = path.join(syncTool.UI_ROOT, "packages", "awkit-shell", "shared", "aw-bot-stack-manifest.json");
  assert.ok(fs.existsSync(botStackPath), "Missing canonical aw-bot-stack-manifest.json");
  const botStack = JSON.parse(fs.readFileSync(botStackPath, "utf8"));
  for (const cap of ["awsettings", "awshare", "awrecover", "awm", "awkit-shell", "awtunnel", "awnode", "awdk", "awsh", "awrepl", "awpredict", "awrelay"]) {
    assert.ok(botStack.capabilities && botStack.capabilities[cap], `aw-bot-stack-manifest.json missing capability: ${cap}`);
  }
  const tenantHtml = fs.readFileSync(awkit.resolveSurfacePath("tenant"), "utf8");
  assert.match(tenantHtml, /data-cmd="aw\.settings\.sync"/, "tenant-shell.html must expose awsettings sync");
  assert.match(tenantHtml, /data-cmd="aw\.recover\.list"/, "tenant-shell.html must expose awrecover snapshots");
  assert.match(tenantHtml, /data-cmd="aw\.share\.status"/, "tenant-shell.html must expose awshare bundles");

  const rightHtml = fs.readFileSync(awkit.resolveSurfacePath("right"), "utf8");
  assert.match(rightHtml, /data-tab="harness"/, 'encasing-shell-right.html must expose data-tab="harness"');
  assert.match(rightHtml, /id="awStackGrid"/, "encasing-shell-right.html must expose #awStackGrid");
  assert.match(rightHtml, /data-cmd="aw\.quiet\.status"/, "encasing-shell-right.html must expose Quiet Mode status");
  assert.match(rightHtml, /data-cmd="aw\.quiet\.scream"/, "encasing-shell-right.html must expose Scream Check");

  const leftHtml = fs.readFileSync(awkit.resolveSurfacePath("left"), "utf8");
  assert.match(leftHtml, /shell\.harness/, "encasing-shell-left.html must wire shell.harness");

  assert.match(topbarHtml, /id="harnessPill"/, 'encasing-shell-topbar.html must expose id="harnessPill"');
  assert.match(topbarHtml, /data-cmd="shell\.harness"/, 'encasing-shell-topbar.html must wire data-cmd="shell.harness"');

  for (const [label, html] of [["right", rightHtml], ["left", leftHtml], ["topbar", topbarHtml]]) {
    const scripts = [...html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/gi)];
    assert.ok(scripts.length > 0, `encasing-shell-${label}.html must contain a <script> block`);
    for (const [, code] of scripts) {
      assert.doesNotThrow(() => new Function(code), `encasing-shell-${label}.html inline script has syntax error`);
    }
  }

  const harnessBridgePath = path.join(syncTool.UI_ROOT, "apps", "desk", "electron", "harness-bridge.cjs");
  assert.ok(fs.existsSync(harnessBridgePath), "Missing apps/desk/electron/harness-bridge.cjs");
  const harnessBridge = require(harnessBridgePath);
  assert.equal(typeof harnessBridge.pollSessionEvents, "function", "harness-bridge.cjs must export pollSessionEvents");
  const harnessBridgeSrc = fs.readFileSync(harnessBridgePath, "utf8");
  assert.match(harnessBridgeSrc, /8362/, "harness-bridge.cjs must support primary :8362 daemon");
  assert.match(harnessBridgeSrc, /8363/, "harness-bridge.cjs must support fallback :8363 daemon");
  assert.ok(
    Array.isArray(harnessBridge.FALLBACK_DAEMONS) && harnessBridge.FALLBACK_DAEMONS.some((u) => String(u).includes(":8363")),
    "harness-bridge.cjs FALLBACK_DAEMONS must include :8363",
  );

  const linuxShellMode = fs.readFileSync(path.join(syncTool.UI_ROOT, "desktop", "linux", "awnix-shell-mode"), "utf8");
  assert.match(linuxShellMode, /cmd in \([^)]*"harness"/, "desktop/linux/awnix-shell-mode must handle harness mode");
  assert.match(linuxShellMode, /8362/, "desktop/linux/awnix-shell-mode must probe local harness :8362");
  assert.match(linuxShellMode, /10002/, "desktop/linux/awnix-shell-mode must probe local harness :10002");

  if (fs.existsSync(path.join(deskRoot, "electron", "aw-cli.cjs"))) {
    const awCliSrc = fs.readFileSync(path.join(deskRoot, "electron", "aw-cli.cjs"), "utf8");
    for (const verb of ['"aw-settings"', '"aw-recover"', '"aw-share"', '"aw-recall"', '"aw-doctor"', '"aw-tunnel"', '"aw-node"']) {
      assert.ok(awCliSrc.includes(verb), `aw-cli.cjs missing ${verb}`);
    }
  }
});
