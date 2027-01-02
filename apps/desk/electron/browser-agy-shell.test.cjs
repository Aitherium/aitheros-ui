"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const agy = require("./browser-agy-shell.cjs");
const rail = require("./browser-rail.cjs");
const fullscreen = require("./browser-fullscreen.cjs");
const everyday = require("./browser-everyday.cjs");
const { PANES } = require("./console-window.cjs");

const chromeHtml = fs.readFileSync(path.join(__dirname, "browser-chrome.html"), "utf8");
const panelHtml = fs.readFileSync(path.join(__dirname, "connect-panel.html"), "utf8");
const winSrc = fs.readFileSync(path.join(__dirname, "browser-window.cjs"), "utf8");

function assertNonNegativeRect(rect, name) {
  assert.ok(rect && typeof rect === "object", `${name} must exist`);
  assert.ok(Number.isFinite(rect.x) && rect.x >= 0, `${name}.x >= 0 (got ${rect.x})`);
  assert.ok(Number.isFinite(rect.y) && rect.y >= 0, `${name}.y >= 0 (got ${rect.y})`);
  assert.ok(Number.isFinite(rect.width) && rect.width >= 0, `${name}.width >= 0 (got ${rect.width})`);
  assert.ok(Number.isFinite(rect.height) && rect.height >= 0, `${name}.height >= 0 (got ${rect.height})`);
}

function rectsOverlap(a, b) {
  if (!a || !b || a.width <= 0 || a.height <= 0 || b.width <= 0 || b.height <= 0) return false;
  return a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y;
}

test("default shellMode is agy with openAW startup home shell & optional classic fallback", () => {
  assert.equal(agy.DEFAULT_SHELL_MODE, "agy");
  assert.equal(agy.OPENAW_HOME_URL, "https://www.openaw.org/");
  assert.deepEqual([...agy.SHELL_MODES], ["agy", "classic"]);
  assert.equal(agy.normalizeShellMode(undefined), "agy");
  assert.equal(agy.normalizeShellMode("bogus"), "agy");
  assert.equal(agy.normalizeShellMode("AGY"), "agy");
  assert.equal(agy.normalizeShellMode("classic"), "classic");
  assert.equal(agy.normalizeShellMode(" CLASSIC "), "classic");

  // Startup home shell defaults to openAW in AGY mode, respects DESK_BROWSER_HOME override, falls back in Classic
  assert.equal(agy.startupHomeUrl({ shellMode: "agy", env: {}, fallbackHomeUrl: "aither://search/" }), "https://www.openaw.org/");
  assert.equal(
    agy.startupHomeUrl({ shellMode: "agy", env: { DESK_BROWSER_HOME: "https://example.test/" }, fallbackHomeUrl: "https://example.test/" }),
    "https://example.test/",
  );
  assert.equal(agy.startupHomeUrl({ shellMode: "classic", env: {}, fallbackHomeUrl: "aither://search/" }), "aither://search/");
  // Keep browser-window homeUrl() contract intact for search-client.test.cjs & desk-tenant.test.cjs
  assert.match(winSrc, /function homeUrl\(\) \{\s*return internal\.homeUrlFor\(/);
  assert.match(winSrc, /agyShell\.startupHomeUrl\(/);

  const def = rail.normalizeLayout({});
  assert.equal(def.shellMode, "agy");
  assert.equal(def.railCollapsed, true, "left rail defaults collapsed to eliminate legacy 5-pane chrome (#513)");
  assert.equal(rail.normalizeLayout({ railCollapsed: false }).railCollapsed, false);
  assert.equal(def.agySurface, "obsidian");
  assert.equal(def.agyActiveAgent, "aither");
  assert.equal(def.agyLeftWidth, 220);
  assert.deepEqual(def.agyCollapsedDepts, []);

  const classic = rail.normalizeLayout({
    shellMode: "classic",
    agySurface: "papyrus",
    agyActiveAgent: "iris",
    agyLeftWidth: 260,
    agyCollapsedDepts: ["growth", "invalid", "growth", "security"],
  });
  assert.equal(classic.shellMode, "classic");
  assert.equal(classic.agySurface, "papyrus");
  assert.equal(classic.agyActiveAgent, "iris");
  assert.equal(classic.agyLeftWidth, 260);
  assert.deepEqual(classic.agyCollapsedDepts, ["growth", "security"]);
});

test("isOpenAwUrl() and isSelfChromeAppUrl() classify openAW, Eusyra, all 17 AGY routes, and external web sites accurately (#509)", () => {
  // openAW matches
  for (const url of [
    "https://www.openaw.org/",
    "https://openaw.org/workforce",
    "https://app.openaw.org/chat",
    "http://openaw.org/",
  ]) {
    assert.equal(agy.isOpenAwUrl(url), true, `isOpenAwUrl(${url})`);
    assert.equal(agy.isSelfChromeAppUrl(url), true, `isSelfChromeAppUrl(${url})`);
  }

  // Eusyra (Iris) matches self-chrome app but NOT openAW
  for (const url of ["https://eusyra.com", "https://www.eusyra.com/studio", "https://app.eusyra.com/"]) {
    assert.equal(agy.isOpenAwUrl(url), false, `not openAW: ${url}`);
    assert.equal(agy.isSelfChromeAppUrl(url), true, `self-chrome: ${url}`);
  }

  // All 17 canonical aitherium.com AGY routes match self-chrome app (including subpaths & trailing slashes)
  assert.equal(agy.AGY_SELF_CHROME_PATHS.length, 17);
  for (const route of agy.AGY_SELF_CHROME_PATHS) {
    assert.equal(agy.isSelfChromeAppUrl(`https://aitherium.com${route}`), true, `matches ${route}`);
    assert.equal(agy.isSelfChromeAppUrl(`https://www.aitherium.com${route}/`), true, `matches www ${route}/`);
    assert.equal(agy.isSelfChromeAppUrl(`https://aitherium.com${route}/runs/42`), true, `matches subpath ${route}/runs/42`);
    assert.equal(agy.isOpenAwUrl(`https://aitherium.com${route}`), false, `not openAW: ${route}`);
  }

  // Negative cases: external sites, fake prefix lookalikes, aither:// internal pages, non-http schemes
  for (const url of [
    "https://github.com/Aitherium/aitheros-ui",
    "https://mail.google.com/mail/u/0/#inbox",
    "https://dashboard.stripe.com/payments",
    "http://localhost:3000/",
    "https://aitherium.com/",
    "https://aitherium.com/atlas-fake",
    "https://evil-openaw.org/",
    "https://openaw.org.evil.test/",
    "https://evil-eusyra.com/",
    "aither://search/",
    "javascript:alert(1)",
    "",
    null,
  ]) {
    assert.equal(agy.isOpenAwUrl(url), false, `not openAW: ${url}`);
    assert.equal(agy.isSelfChromeAppUrl(url), false, `not self-chrome: ${url}`);
  }
});

test("resolveSmartPanePosture() enforces MAX 3 PANES EVER: Rule A auto-collapse & Rule B contextual awcopilot (#509)", () => {
  // 1. openaw.org default: BOTH far-left rail AND right awcopilot auto-collapse (0px + 0px -> clean 3-pane openAW!)
  const oaw = agy.resolveSmartPanePosture({
    url: "https://www.openaw.org/",
    prefs: { railCollapsed: false, panelCollapsed: false },
    sessionOverrides: { rail: null, panel: null },
    shellMode: "agy",
  });
  assert.equal(oaw.isOpenAw, true);
  assert.equal(oaw.selfChromeApp, true);
  assert.equal(oaw.leftCollapsed, true, "Rule A: far-left rail auto-collapses on openaw.org");
  assert.equal(oaw.leftAutoCollapsed, true);
  assert.equal(oaw.rightCollapsed, true, "Rule B: right awcopilot auto-hides on openaw.org (0 duplicate chat boxes)");
  assert.equal(oaw.rightAutoHidden, true);

  // 2. Explicit session toggle on openaw.org lets user force-open rail or awcopilot (C2 Ops / Phone Twin / Crystallize)
  const oawForcePanel = agy.resolveSmartPanePosture({
    url: "https://www.openaw.org/",
    prefs: { railCollapsed: false, panelCollapsed: false },
    sessionOverrides: { rail: null, panel: "open" },
    shellMode: "agy",
  });
  assert.equal(oawForcePanel.leftCollapsed, true);
  assert.equal(oawForcePanel.rightCollapsed, false, "user clicking awcopilot toggle overrides auto-hide for session");
  assert.equal(oawForcePanel.rightAutoHidden, false);

  const oawForceRail = agy.resolveSmartPanePosture({
    url: "https://www.openaw.org/",
    prefs: { railCollapsed: false, panelCollapsed: false },
    sessionOverrides: { rail: "open", panel: null },
    shellMode: "agy",
  });
  assert.equal(oawForceRail.leftCollapsed, false, "user clicking rail toggle overrides Rule A auto-collapse for session");
  assert.equal(oawForceRail.rightCollapsed, true);

  // 3. Any of the 14 AGY workbenches (e.g. aitherium.com/atlas, eusyra.com): BOTH left rail AND right awcopilot auto-collapse (0 double sidebars & 0 duplicate chat!)
  const atlas = agy.resolveSmartPanePosture({
    url: "https://aitherium.com/atlas",
    prefs: { railCollapsed: false, panelCollapsed: false },
    sessionOverrides: { rail: null, panel: null },
    shellMode: "agy",
  });
  assert.equal(atlas.selfChromeApp, true);
  assert.equal(atlas.isOpenAw, false);
  assert.equal(atlas.leftCollapsed, true, "Rule A: left rail auto-collapses on AGY workbench (0 double sidebars)");
  assert.equal(atlas.leftAutoCollapsed, true);
  assert.equal(atlas.rightCollapsed, true, "Rule B: right awcopilot auto-hides on AGY workbench (0 duplicate chat boxes)");
  assert.equal(atlas.rightAutoHidden, true);

  const eusyra = agy.resolveSmartPanePosture({
    url: "https://eusyra.com/",
    prefs: { railCollapsed: false, panelCollapsed: false },
    sessionOverrides: { rail: null, panel: null },
    shellMode: "agy",
  });
  assert.equal(eusyra.leftCollapsed, true);
  assert.equal(eusyra.leftAutoCollapsed, true);
  assert.equal(eusyra.rightCollapsed, true);
  assert.equal(eusyra.rightAutoHidden, true);

  // 4. External web tab (GitHub, Gmail, Stripe, localhost): auto-docks right awcopilot!
  const gh = agy.resolveSmartPanePosture({
    url: "https://github.com/Aitherium/aitheros-ui",
    prefs: { railCollapsed: false, panelCollapsed: false },
    sessionOverrides: { rail: null, panel: null },
    shellMode: "agy",
  });
  assert.equal(gh.isExternalWeb, true);
  assert.equal(gh.leftCollapsed, false);
  assert.equal(gh.rightCollapsed, false, "Rule B: auto-docks awcopilot on external web tabs");
  assert.equal(gh.rightAutoDocked, true);

  // External web tab respects explicit user close or detached panel
  const ghClosed = agy.resolveSmartPanePosture({
    url: "https://github.com/Aitherium/aitheros-ui",
    prefs: { railCollapsed: false, panelCollapsed: false },
    sessionOverrides: { rail: null, panel: "closed" },
    shellMode: "agy",
  });
  assert.equal(ghClosed.rightCollapsed, true);

  const ghDetached = agy.resolveSmartPanePosture({
    url: "https://github.com/Aitherium/aitheros-ui",
    prefs: { railCollapsed: false, panelCollapsed: false },
    sessionOverrides: { rail: null, panel: "open" },
    panelDetached: true,
    shellMode: "agy",
  });
  assert.equal(ghDetached.rightCollapsed, true, "detached panel takes 0px inside main window");
});

test("4 authentic @aither/agy-shell neutral surfaces (obsidian default, grey, papyrus, white)", () => {
  assert.deepEqual([...agy.AGY_SURFACES], ["obsidian", "grey", "papyrus", "white"]);
  assert.equal(agy.DEFAULT_SURFACE, "obsidian");
  assert.equal(agy.normalizeSurface("bogus"), "obsidian");
  assert.equal(agy.normalizeSurface("WHITE"), "white");

  const obs = agy.surfaceTokens("obsidian");
  assert.equal(obs.chrome, "#09090B");
  assert.equal(obs.canvas, "#0D0D10");
  assert.equal(obs.accent, "#38BDF8");
  assert.equal(obs.scheme, "dark");

  assert.equal(agy.surfaceTokens("grey").scheme, "dark");
  assert.equal(agy.surfaceTokens("papyrus").scheme, "light");
  assert.equal(agy.surfaceTokens("white").scheme, "light");

  // Both browser-chrome.html and connect-panel.html define all 4 surface token blocks.
  for (const s of agy.AGY_SURFACES) {
    assert.ok(chromeHtml.includes(`html[data-surface="${s}"]`), `browser-chrome.html defines surface ${s}`);
    assert.ok(panelHtml.includes(`html[data-surface="${s}"]`), `connect-panel.html defines surface ${s}`);
  }
  // Obsidian DarkGlass & non-Apple hygiene on newly added AGY chrome & panel surfaces.
  assert.ok(!panelHtml.includes("-apple-system"));
  assert.ok(!panelHtml.includes("SF Pro"));
  assert.ok(!/\bAether\b/i.test(panelHtml));
  assert.ok(!chromeHtml.includes("-apple-system"));
  assert.ok(!chromeHtml.includes("SF Pro"));
  assert.ok(!/\bAether\b/i.test(chromeHtml));
});

test("all 14 canonical AGY agent entries + AGY Hub & openAW in agyShell AND browser-rail Agents section", () => {
  assert.equal(agy.AGY_AGENTS.length, 14, "must carry all 14 canonical AGY agent workbenches");
  assert.equal(agy.AGY_DEPARTMENTS.length, 6, "must carry all 6 canonical departments");

  const ids = agy.AGY_AGENTS.map((a) => a.id);
  assert.equal(new Set(ids).size, 14, "every agent id must be unique");
  assert.deepEqual(
    ids.slice().sort(),
    ["aither", "athena", "atlas", "demiurge", "hera", "hydra", "iris", "lyra", "plutus", "prometheus", "prospero", "saga", "themis", "vera"],
  );

  // 12 core openAW AgentPacks + aither + themis
  const core12 = agy.AGY_AGENTS.filter((a) => a.isCorePack);
  assert.equal(core12.length, 12);

  // Iris is folded cleanly into Eusyra (Iris) -> https://eusyra.com
  const iris = agy.findAgyAgent("iris");
  assert.ok(iris);
  assert.equal(iris.name, "Eusyra (Iris)");
  assert.equal(iris.url, "https://eusyra.com");
  assert.equal(agy.findAgyAgent("eusyra").id, "iris");
  assert.equal(agy.findAgyAgent("Iris Media Studio").id, "iris");
  assert.equal(agy.findAgyAgent("umbra").id, "iris");

  // Athena -> /microsec, Aither -> /agy, Demiurge alias /code
  assert.equal(agy.findAgyAgent("athena").url, "https://aitherium.com/microsec");
  assert.equal(agy.findAgyAgent("microsec").id, "athena");
  assert.equal(agy.findAgyAgent("aither").url, "https://aitherium.com/agy");
  assert.equal(agy.findAgyAgent("homeos").id, "aither");
  assert.equal(agy.findAgyAgent("code").id, "demiurge");

  // Primary Hubs: AGY Hub & openAW
  const hub = agy.resolveAgyTarget("agy-hub");
  const oaw = agy.resolveAgyTarget("openaw");
  assert.equal(hub.url, "https://aitherium.com/agents");
  assert.equal(oaw.url, "https://www.openaw.org/");
  assert.equal(agy.resolveAgyTarget("not-a-real-agent"), null);

  // browser-rail.cjs Agents section carries openAW + AGY Hub + all 14 canonical workbenches with zero duplicate standalone Iris
  const agentsSec = rail.railSections(PANES).find((s) => s.name === "Agents");
  assert.ok(agentsSec, "browser-rail has Agents section");
  const agyRows = agentsSec.rows.filter((r) => r.kind === "agy");
  assert.equal(agyRows.length, 16, "openAW + AGY Hub + 14 canonical AGY workbenches");
  assert.ok(agyRows.some((r) => r.id === "openaw" && r.label === "openAW" && r.url === "https://www.openaw.org/"));
  assert.ok(agyRows.some((r) => r.id === "agy-hub" && r.label === "AGY Hub" && r.url === "https://aitherium.com/agents"));
  assert.ok(agyRows.some((r) => r.id === "iris" && r.label === "Eusyra (Iris)" && r.url === "https://eusyra.com"));
  assert.equal(agentsSec.rows.some((r) => r.label === "Iris"), false, "duplicate standalone Iris retired in favor of Eusyra (Iris)");

  // Tab reuse matcher focuses existing agent tab (handles trailing slashes & www.)
  const hit = agy.findTabForAgyTarget(
    [{ id: 7, url: "https://www.eusyra.com/" }, { id: 8, url: "https://aitherium.com/lyra/", private: true }],
    "https://eusyra.com",
  );
  assert.equal(hit.id, 7);
  assert.equal(
    agy.findTabForAgyTarget([{ id: 8, url: "https://aitherium.com/lyra/", private: true }], "https://aitherium.com/lyra"),
    null,
    "InPrivate tabs are never hijacked for agent workbench clicks",
  );

  // Every agent, hub & power-dock icon exists in browser-chrome.html ICON_SVG
  const start = chromeHtml.indexOf("const ICON_SVG = {");
  const body = chromeHtml.slice(start, chromeHtml.indexOf("};", start));
  const iconKeys = new Set([...body.matchAll(/^\s*([a-z][a-z0-9]*):\s*ico\(/gm)].map((m) => m[1]));
  for (const entry of [...agy.AGY_AGENTS, ...agy.AGY_HUB_LINKS, ...agy.AGY_POWER_DOCK]) {
    assert.ok(iconKeys.has(entry.icon), `missing ICON_SVG entry for ${entry.id}: ${entry.icon}`);
  }
});

test("agyLayout() MAX-3-PANES geometry: openaw.org 0px/0px full-canvas + external docked awcopilot have ZERO overlap", () => {
  const W = 1440;
  const H = 900;

  // Case A: openaw.org 3-pane mode -> both host side rails collapsed to 0px, topbar spans 100%, full-width stage!
  const oawPosture = agy.resolveSmartPanePosture({ url: "https://www.openaw.org/", prefs: { railCollapsed: false, panelCollapsed: false } });
  const oawRects = agy.agyLayout({ width: W, height: H }, {
    leftCollapsed: oawPosture.leftCollapsed,
    rightCollapsed: oawPosture.rightCollapsed,
    bookmarksBar: false,
  });
  assert.equal(oawRects.left.width, 0, "openaw.org: 0px host left rail (zero double sidebar)");
  assert.equal(oawRects.leftResizer.width, 0);
  assert.equal(oawRects.panel.width, 0, "openaw.org: 0px host right awcopilot (zero duplicate chat)");
  assert.equal(oawRects.companionHeader.width, 0);
  assert.equal(oawRects.resizer.width, 0);
  assert.deepEqual(oawRects.topbar, { x: 0, y: 0, width: W, height: agy.AGY_CHROME_HEIGHT });
  assert.ok(oawRects.page.width >= W - 20, `openaw.org owns full canvas width (got ${oawRects.page.width})`);

  // Case B: External site with left rail + docked right awcopilot (3 panes total: Rail | Page | awcopilot)
  const r = agy.agyLayout({ width: W, height: H }, {
    leftSidebarWidth: 220,
    leftCollapsed: false,
    rightPaneWidth: 340,
    rightCollapsed: false,
    bookmarksBar: false,
  });

  for (const key of ["left", "leftResizer", "topbar", "stageFrame", "page", "resizer", "companionHeader", "panel", "dock", "taskbar"]) {
    assertNonNegativeRect(r[key], key);
  }

  // Left rail reserves exact 220px; topbar spans cleanly from innerX to right edge
  assert.deepEqual(r.left, { x: 0, y: 0, width: 220, height: H });
  assert.equal(r.leftResizer.x, 220);
  assert.equal(r.leftResizer.width, agy.AGY_RESIZER_WIDTH);
  assert.equal(r.topbar.x, 220 + agy.AGY_RESIZER_WIDTH);
  assert.equal(r.topbar.x + r.topbar.width, W, "minimalist topbar spans full inner width");
  assert.equal(r.topbar.height, agy.AGY_CHROME_HEIGHT);
  assert.ok(r.page.x > r.left.x + r.left.width, "WebContentsView never overlaps left rail");
  assert.ok(r.page.y > r.topbar.y + r.topbar.height, "WebContentsView sits cleanly below topbar");

  // Page strictly inside stageFrame
  assert.ok(r.page.x >= r.stageFrame.x && r.page.y >= r.stageFrame.y);
  assert.ok(r.page.x + r.page.width <= r.stageFrame.x + r.stageFrame.width);
  assert.ok(r.page.y + r.page.height <= r.stageFrame.y + r.stageFrame.height);

  // Right .agy-resizer + companion header + panel sit cleanly below topbar beside center stage
  assert.equal(r.resizer.y, r.topbar.height);
  assert.equal(r.resizer.width, agy.AGY_RESIZER_WIDTH);
  assert.equal(r.companionHeader.x, r.resizer.x + r.resizer.width);
  assert.equal(r.companionHeader.y, r.topbar.height);
  assert.equal(r.companionHeader.width, 340);
  assert.equal(r.companionHeader.height, agy.AGY_COMPANION_HEADER_HEIGHT);
  assert.equal(r.panel.x, r.companionHeader.x);
  assert.equal(r.panel.y, r.companionHeader.y + r.companionHeader.height);
  assert.equal(r.panel.width, 340);
  assert.equal(r.panel.x + r.panel.width, W);
  assert.equal(r.panel.y + r.panel.height, H);

  // Pairwise zero-overlap verification across all rendered panes
  const disjoint = [r.left, r.leftResizer, r.topbar, r.page, r.resizer, r.companionHeader, r.panel];
  for (let i = 0; i < disjoint.length; i += 1) {
    for (let j = i + 1; j < disjoint.length; j += 1) {
      assert.equal(rectsOverlap(disjoint[i], disjoint[j]), false, `pane ${i} overlaps pane ${j}`);
    }
  }
});

test("agyLayout() handles bookmarks bar, dock, taskbar, narrow viewports, and fullscreen cleanly", () => {
  // 1. Bookmarks bar adds exact 30px to topbar and shifts page & panel down cleanly
  const noBm = agy.agyLayout({ width: 1440, height: 900 }, { bookmarksBar: false });
  const withBm = agy.agyLayout({ width: 1440, height: 900 }, { bookmarksBar: true });
  assert.equal(withBm.topbar.height - noBm.topbar.height, agy.AGY_BOOKMARKS_BAR_HEIGHT);
  assert.equal(withBm.page.y - noBm.page.y, agy.AGY_BOOKMARKS_BAR_HEIGHT);
  assert.equal(withBm.companionHeader.y - noBm.companionHeader.y, agy.AGY_BOOKMARKS_BAR_HEIGHT);
  assert.equal(rectsOverlap(withBm.topbar, withBm.page), false);
  assert.equal(rectsOverlap(withBm.topbar, withBm.companionHeader), false);

  // 2. Taskbar + bottom dock never overlap page, panel, companion header, or left rail
  const full = agy.agyLayout({ width: 1440, height: 900 }, {
    leftSidebarWidth: 240,
    rightPaneWidth: 360,
    bookmarksBar: true,
    taskbarHeight: rail.TASKBAR_HEIGHT,
    dockHeight: 240,
    dockSide: "bottom",
  });
  for (const key of ["left", "topbar", "page", "resizer", "companionHeader", "panel", "dock", "taskbar"]) {
    assertNonNegativeRect(full[key], key);
  }
  assert.equal(full.dock.y + full.dock.height, full.taskbar.y);
  assert.equal(rectsOverlap(full.page, full.dock), false);
  assert.equal(rectsOverlap(full.panel, full.dock), false);
  assert.equal(rectsOverlap(full.left, full.taskbar), false);

  // 3. Fullscreen via browser-fullscreen.cjs takes the whole window and hides panels/dock/taskbar
  const fs = fullscreen.createFullscreen();
  fs.enter(42);
  const fsRects = fs.rects(full, { width: 1440, height: 900 }, 42);
  assert.deepEqual(fsRects.page, { x: 0, y: 0, width: 1440, height: 900 });
  assert.equal(fsRects.panel.width, 0);
  assert.equal(fsRects.dock.height, 0);
  assert.equal(fsRects.taskbar.height, 0);

  // 4. Degenerate & narrow viewports never produce negative bounds or overflow
  for (const size of [{ width: 0, height: 0 }, { width: 320, height: 200 }, { width: 720, height: 480 }, { width: 850, height: 600 }]) {
    const tight = agy.agyLayout(size, { leftSidebarWidth: 99999, rightPaneWidth: 99999, bookmarksBar: true, dockHeight: 500, taskbarHeight: 56 });
    for (const key of ["left", "leftResizer", "topbar", "stageFrame", "page", "resizer", "companionHeader", "panel", "dock", "taskbar"]) {
      assertNonNegativeRect(tight[key], `${size.width}x${size.height}.${key}`);
      assert.ok(tight[key].x + tight[key].width <= size.width, `${key} stays inside width ${size.width}`);
      assert.ok(tight[key].y + tight[key].height <= size.height, `${key} stays inside height ${size.height}`);
    }
  }
});

test("minimalist topbar, compact Library/Power Dock popover, zero duplicate #agy-left sidebar, a30.sh omnibox, and Ctrl+B IPC wiring (#509)", () => {
  assert.deepEqual(
    agy.AGY_POWER_DOCK.map((d) => d.id),
    ["bookmarks", "history", "downloads", "adblock", "extensions", "edge-import", "canvas", "audit"],
  );
  assert.deepEqual(
    agy.AGY_COMPANION_CHIPS.map((c) => c.id),
    ["snapshot", "ask", "search-a30", "eusyra", "mcp"],
  );

  // a30.sh search URL builder & omnibox shortcut parser
  assert.equal(agy.buildA30SearchUrl("local llm"), "https://a30.sh/?q=local%20llm");
  assert.equal(agy.buildA30SearchUrl(""), "https://a30.sh/");
  assert.equal(agy.parseA30OmniboxQuery("a30 rust webgpu"), "rust webgpu");
  assert.equal(agy.parseA30OmniboxQuery("? aitherium agents"), "aitherium agents");
  assert.equal(agy.parseA30OmniboxQuery("https://eusyra.com"), null);

  // Ctrl+B maps to toggle-sidebar in browser-everyday.cjs and uses smart posture override in browser-window.cjs
  assert.deepEqual(everyday.keyAction({ type: "keyDown", key: "b", control: true }), { action: "toggle-sidebar" });
  assert.deepEqual(everyday.keyAction({ type: "keyDown", key: "B", control: true, shift: true }), { action: "bookmarks-bar" });
  assert.match(winSrc, /case "toggle-sidebar":/);
  assert.match(winSrc, /sessionPaneOverrides\.rail = /);
  assert.match(winSrc, /sessionPaneOverrides\.panel = /);
  assert.match(winSrc, /agyShell\.resolveSmartPanePosture\(/);

  // Every AGY rail IPC action is handled by browser-window.cjs
  for (const act of [
    "shell-mode", "agy-surface", "agy-agent", "agy-active-agent",
    "agy-dept", "agy-left-width", "agy-dock", "agy-companion", "agy-context-toggle", "agy-popover", "agy-obscura",
  ]) {
    assert.ok(winSrc.includes(`action === "${act}"`), `browser-window.cjs handles rail action "${act}"`);
  }

  // Library / Power Dock wires real browser-edge-import, browser-audit, browser-adblock, browser-canvas & library pages
  assert.match(winSrc, /case "edge-import":/);
  assert.match(winSrc, /case "audit":/);
  assert.match(winSrc, /case "canvas":/);
  assert.match(winSrc, /case "adblock":/);
  assert.match(winSrc, /case "extensions":/);
  assert.match(winSrc, /case "search-a30":/);
  assert.match(winSrc, /case "snapshot":/);
  assert.match(winSrc, /case "eusyra":/);
  assert.match(winSrc, /case "mcp":/);

  // ZERO competing second left sidebar (#agy-left is gone); minimalist topbar keeps horizontal #tabbar + unified #rail!
  assert.equal(chromeHtml.includes('id="agy-left"'), false, "zero duplicate competing #agy-left sidebar");
  assert.equal(chromeHtml.includes("body[data-shell=\"agy\"] #tabbar { display: none"), false, "horizontal #tabbar stays visible in AGY mode");
  for (const id of [
    "rail", "tabbar", "stagebtn", "tabs", "url", "shield",
    "agy-sidebar-toggle", "agy-profile-badge", "agy-tools-btn", "agy-surfaces",
    "agy-split-toggle", "agy-popout-btn", "paneltoggle", "agy-popover",
    "agy-stage-frame", "agy-companion-head", "agy-agent-select", "agy-ctx-pill",
    "agy-handoff-pill", "agy-pane-src", "agy-companion-chips",
    "banner", "takeover", "handback",
  ]) {
    assert.ok(chromeHtml.includes(`id="${id}"`), `browser-chrome.html renders #${id}`);
  }
  assert.ok(chromeHtml.includes("agy-resizer"), "browser-chrome.html carries draggable .agy-resizer");
});

test("native built-in awcopilot MV3 right-pane docking in AGY mode with classic tab fallback (#504 + #509)", () => {
  const preloadSrc = fs.readFileSync(path.join(__dirname, "connect-panel-preload.cjs"), "utf8");
  const extSrc = fs.readFileSync(path.join(__dirname, "browser-extensions.cjs"), "utf8");

  // browser-extensions.cjs auto-loads unpacked awcopilot/awconnect in canonical precedence order
  assert.ok(extSrc.includes('path.join(home, ".aither", "awcopilot", "current")'));
  assert.ok(extSrc.includes('path.join(home, ".aither", "awconnect", "current")'));
  assert.ok(extSrc.includes('path.join(home, ".local", "share", "awconnect-awnix")'));

  // createAssistantPanel rides PARTITION so panelView can directly load chrome-extension://<id>/sidepanel.html
  const bw = require("./browser-window.cjs");
  let capturedOpts = null;
  class FakeView {
    constructor(opts) {
      capturedOpts = opts;
      this.webContents = { setWindowOpenHandler() {}, on() {}, loadFile: async () => {} };
    }
  }
  bw.createAssistantPanel(FakeView);
  assert.equal(capturedOpts.webPreferences.partition, bw.PARTITION);
  assert.equal(capturedOpts.webPreferences.contextIsolation, true);
  assert.equal(capturedOpts.webPreferences.sandbox, true);

  // openAwconnect docks MV3 sidepanel.html inside panelView in AGY mode while preserving openExtensionUi classic fallback
  assert.match(winSrc, /async function dockAwcopilotInRightPane\(/);
  assert.match(winSrc, /if \(getPrefs\(\)\.shellMode === "agy" && !asTab/);
  assert.match(winSrc, /return openExtensionUi\(loaded\.id\);/);

  // connect-panel-preload.cjs bridges active-tab sync & surface theme into both /copilot/ AND chrome-extension://<id>/
  assert.match(preloadSrc, /const isExtensionPanel = \/\^chrome-extension:\\\/\\\/\[a-p\]\{32\}\\\//);
  assert.match(preloadSrc, /aither:active-tab/);
  assert.match(preloadSrc, /document\.documentElement\.dataset\.surface = st\.agy\.surface/);

  // Page Context toggle pref persists in normalizeLayout (defaults true)
  assert.equal(rail.normalizeLayout({}).agyContextPushEnabled, true);
  assert.equal(rail.normalizeLayout({ agyContextPushEnabled: false }).agyContextPushEnabled, false);
});

test("detached Assistant panel hardening: hard-destroy on attach, zombie sweep, never pin on Linux, visible Dock+Close bar (#511)", async () => {
  const bw = require("./browser-window.cjs");
  const guardian = require("./overlay-guardian.cjs");

  // 1. Never allow all-workspace pinning on Linux (Hyprland pin=True zombie wall)
  assert.equal(bw.mayPinDetachedPanelOnAllWorkspaces("linux"), false);
  assert.equal(bw.mayPinDetachedPanelOnAllWorkspaces("win32"), true);
  assert.equal(bw.mayPinDetachedPanelOnAllWorkspaces("darwin"), true);

  // 2. destroyDetachedPaneWindow unpins, clears alwaysOnTop, hides, and calls destroy()
  const calls = [];
  const fakeDetached = {
    isDestroyed: () => false,
    setVisibleOnAllWorkspaces: (v) => calls.push(["allWs", v]),
    setAlwaysOnTop: (v) => calls.push(["aot", v]),
    hide: () => calls.push(["hide"]),
    destroy: () => calls.push(["destroy"]),
    close: () => calls.push(["close"]),
  };
  assert.equal(bw.destroyDetachedPaneWindow(fakeDetached), true);
  assert.deepEqual(calls, [["allWs", false], ["aot", false], ["hide"], ["destroy"]]);

  // 3. sweepZombieAssistantPanels destroys stray "Assistant panel — Aither" windows while preserving active & non-matching windows
  const makeCand = (id, title) => {
    const log = [];
    return {
      id,
      log,
      isDestroyed: () => log.includes("destroy"),
      getTitle: () => title,
      setVisibleOnAllWorkspaces: (v) => log.push(`allWs:${v}`),
      setAlwaysOnTop: (v) => log.push(`aot:${v}`),
      hide: () => log.push("hide"),
      destroy: () => log.push("destroy"),
    };
  };
  const zombie1 = makeCand(1, "Assistant panel — Aither");
  const zombie2 = makeCand(2, "Assistant panel — Aither");
  const keepWin = makeCand(3, "Assistant panel — Aither");
  const otherWin = makeCand(4, "Aither Browser");
  const swept = bw.sweepZombieAssistantPanels({
    BrowserWindow: { getAllWindows: () => [zombie1, zombie2, keepWin, otherWin] },
    keepWindow: keepWin,
  });
  assert.equal(swept, 2);
  assert.ok(zombie1.log.includes("destroy") && zombie1.log.includes("allWs:false") && zombie1.log.includes("aot:false"));
  assert.ok(zombie2.log.includes("destroy"));
  assert.deepEqual(keepWin.log, [], "tracked active panel window is untouched");
  assert.deepEqual(otherWin.log, [], "unrelated windows are untouched");

  // 4. browser-window.cjs guards startup auto-detach, attaches visible Dock/Close bar, and uses destroyDetachedPaneWindow in attachPane
  assert.match(winSrc, /if \(pane === "panel"\) continue;/, "never auto-re-detach panel on startup");
  assert.match(winSrc, /if \(mayPinDetachedPanelOnAllWorkspaces\(\)\)/, "all-workspace pinning gated away from Linux");
  assert.match(winSrc, /w\.loadFile\(path\.join\(__dirname, "browser-popout-bar\.html"\)\)/, "detached panel renders visible Dock + Close bar");
  assert.match(winSrc, /if \(w && !w\.isDestroyed\(\)\) destroyDetachedPaneWindow\(w\);/, "attachPane hard-destroys detached window");
  assert.match(winSrc, /const pane = detachedPaneForSender\(event\.sender\);/, "popout Dock/Close IPC handles detached panel bar");

  // 5. overlay-guardian flags & destroys empty about:blank "Assistant panel — Aither" with 0 child views, ignores live panel with child view
  const emptyZombie = {
    id: 90,
    destroyed: false,
    hidden: false,
    allWs: true,
    aot: true,
    isDestroyed() { return this.destroyed; },
    getTitle: () => "Assistant panel — Aither",
    isVisible() { return !this.hidden && !this.destroyed; },
    getBounds: () => ({ x: 1480, y: 0, width: 440, height: 1159 }),
    isAlwaysOnTop() { return this.aot; },
    getOpacity: () => 1,
    setVisibleOnAllWorkspaces(v) { this.allWs = v; },
    setAlwaysOnTop(v) { this.aot = v; },
    hide() { this.hidden = true; },
    destroy() { this.destroyed = true; },
    contentView: { children: [] },
    webContents: { isDestroyed: () => false, getURL: () => "about:blank" },
  };
  const healthyDetached = {
    id: 91,
    destroyed: false,
    hidden: false,
    isDestroyed() { return this.destroyed; },
    getTitle: () => "Assistant panel — Aither",
    isVisible() { return !this.hidden; },
    getBounds: () => ({ x: 1480, y: 0, width: 440, height: 900 }),
    isAlwaysOnTop: () => false,
    getOpacity: () => 1,
    hide() { this.hidden = true; },
    destroy() { this.destroyed = true; },
    contentView: { children: [{ id: "panelView" }] },
    webContents: { isDestroyed: () => false, getURL: () => "file:///app/browser-popout-bar.html" },
  };
  const cleared = await guardian.clearStuckOverlays({
    BrowserWindow: { getAllWindows: () => [emptyZombie, healthyDetached] },
    probeDom: false,
  });
  assert.equal(cleared.clearedCount, 1);
  assert.equal(cleared.cleared[0].id, 90);
  assert.equal(cleared.cleared[0].reason, "zombie-assistant-panel");
  assert.equal(cleared.cleared[0].destroyed, true);
  assert.equal(emptyZombie.destroyed, true);
  assert.equal(emptyZombie.allWs, false);
  assert.equal(emptyZombie.aot, false);
  assert.equal(healthyDetached.destroyed, false, "live detached panel with child view stays alive");
  assert.equal(healthyDetached.hidden, false);
});
