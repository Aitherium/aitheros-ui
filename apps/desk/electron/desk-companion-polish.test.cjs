"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const DESK = path.resolve(__dirname, "..");
const REPO = path.resolve(DESK, "..", "..");
const read = (abs) => fs.readFileSync(abs, "utf8");

test("Obsidian DarkGlass tokens, reduced-motion, and accessible focus rings are present across desk styles", () => {
  const tokens = read(path.join(DESK, "electron", "aither-tokens.css"));
  const styles = read(path.join(DESK, "src", "styles.css"));
  const gallery = read(path.join(DESK, "src", "gallery", "gallery.css"));
  const space = read(path.join(DESK, "src", "space", "space.css"));

  for (const tok of ["--dg-canvas: #07080b", "--dg-base: #090b10", "--dg-surface: #0c0e13", "--dg-elevated: #141824", "--ease-fluid:", "--radius-md: 12px"]) {
    assert.ok(tokens.includes(tok), `missing canonical token ${tok}`);
  }
  assert.match(tokens, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
  assert.match(tokens, /\[data-reduce-motion="true"\]/);
  assert.match(styles, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
  assert.match(styles, /\[data-reduce-motion="true"\]/);
  assert.match(styles, /:focus-visible/);
  assert.match(styles, /\.fairy-mark-waiting/);
  assert.match(styles, /\.fairy-mark-working/);
  assert.match(styles, /\.fairy-mark-speaking/);
  assert.match(styles, /\.fairy-mark-idle/);
  assert.match(styles, /\.speech-bubble--dismissing/);

  // Zero Apple-copy font clichés across desk CSS
  for (const [name, css] of [["aither-tokens.css", tokens], ["styles.css", styles], ["gallery.css", gallery], ["space.css", space]]) {
    assert.doesNotMatch(css, /-apple-system|BlinkMacSystemFont|SF Pro/i, `${name} must not reference Apple system fonts`);
  }
});

test("strict Aither spelling (never Aether) across user-facing desk companion surfaces", () => {
  const files = [
    path.join(DESK, "electron", "aither-tokens.css"),
    path.join(DESK, "electron", "aither-themes.json"),
    path.join(DESK, "electron", "aither-beadspace.html"),
    path.join(DESK, "electron", "agent-fairy.cjs"),
    path.join(DESK, "electron", "avatar-dock.cjs"),
    path.join(DESK, "electron", "agents-panel.cjs"),
    path.join(DESK, "src", "styles.css"),
    path.join(DESK, "src", "App.tsx"),
    path.join(DESK, "src", "components", "ChatView.tsx"),
    path.join(DESK, "src", "components", "Deck.tsx"),
    path.join(DESK, "src", "components", "SpeechBubbleView.tsx"),
    path.join(DESK, "src", "space", "SpaceView.tsx"),
  ];
  for (const file of files) {
    assert.doesNotMatch(read(file), /\bAether/i, `forbidden "Aether" spelling in ${path.relative(REPO, file)}`);
  }
});

test("aither-beadspace.html is byte-identical across all 4 parity copies, accessible, overlap-free, and free of raw port spam", () => {
  const copies = [
    path.join(REPO, "packages", "awkit-shell", "surfaces", "aither-beadspace.html"),
    path.join(DESK, "electron", "aither-beadspace.html"),
    path.join(DESK, "vendor", "awkit-shell", "surfaces", "aither-beadspace.html"),
    path.join(REPO, "desktop", "windows", "aither-beadspace.html"),
  ];
  const canonical = fs.readFileSync(copies[0]);
  for (const copy of copies.slice(1)) {
    assert.ok(canonical.equals(fs.readFileSync(copy)), `parity drift in ${path.relative(REPO, copy)}`);
  }
  const html = canonical.toString("utf8");
  assert.doesNotMatch(html, /-apple-system|BlinkMacSystemFont|SF Pro/i);
  assert.match(html, /@media\s*\(prefers-reduced-motion:\s*reduce\)/);
  assert.match(html, /\[data-reduce-motion="true"\]/);
  assert.match(html, /:focus-visible/);
  assert.match(html, /function resolveLabelOverlaps\(/);
  assert.match(html, /function prefersReducedMotion\(/);
  assert.match(html, /if \(document\.hidden\)/);
  assert.match(html, /el\.setAttribute\("role",\s*"button"\)/);
  assert.match(html, /el\.setAttribute\("tabindex",\s*"0"\)/);
  assert.match(html, /<details class="inspector-details"/);

  // Extract BEADS array and verify no raw :port spam in visible node labels
  const beadsMatch = html.match(/const BEADS = \[([\s\S]*?)\];/);
  assert.ok(beadsMatch, "BEADS array missing");
  for (const m of beadsMatch[1].matchAll(/label:\s*"([^"]+)"/g)) {
    assert.doesNotMatch(m[1], /:\d{4}/, `raw port in visible BeadSpace node label: ${m[1]}`);
  }
});

test("encasing-shell.cjs and aither-beadspace.html contain zero hardcoded owner tailnet IPs or hostnames", () => {
  const forbidden = [
    /\b100\.64\.0\.[1-9]\b/,
    /\b192\.168\.1\.\d+\b/,
    /\bdgx-spark\b/i,
    /\bawnix0\b/i,
    /\bdesktop-wsl\b/i,
    /DGX Spark GB10/i,
  ];
  for (const rel of ["apps/desk/electron/encasing-shell.cjs", "packages/awkit-shell/surfaces/aither-beadspace.html"]) {
    const text = read(path.join(REPO, rel));
    for (const re of forbidden) {
      assert.doesNotMatch(text, re, `owner leak pattern ${re} matched in ${rel}`);
    }
  }
});

test("Electron Desk enforces background hibernation, graceful signal shutdown, Ozone policy, and ASAR hygiene", () => {
  const mainSrc = read(path.join(DESK, "electron", "main.cjs"));
  const orbSrc = read(path.join(DESK, "electron", "orb-window.cjs"));
  const shellSrc = read(path.join(DESK, "electron", "encasing-shell.cjs"));
  const sceneSrc = read(path.join(DESK, "src", "components", "Scene.tsx"));

  assert.match(mainSrc, /require\("\.\/background-hibernation\.cjs"\)/);
  assert.match(mainSrc, /resolveLinuxOzonePolicy\(/);
  assert.match(mainSrc, /backgroundCommandLineSwitches\(/);
  assert.match(mainSrc, /installGracefulSignalShutdown\(/);
  assert.match(mainSrc, /shouldRecoverGoneProcess\(/);
  assert.match(mainSrc, /pruneStaleAsarBackups\(/);
  assert.match(mainSrc, /attachWindowHibernation\(avatarWindow/);
  assert.match(mainSrc, /deferWindow:\s*startInBackground/);
  assert.match(orbSrc, /attachWindowHibernation\(orbWindow/);
  assert.match(orbSrc, /attachWindowHibernation\(swarmWindow/);
  assert.match(orbSrc, /attachWindowHibernation\(nudgeWindow/);
  assert.match(orbSrc, /ensureOrb\(\)[\s\S]{0,1200}backgroundThrottling:\s*true/);
  assert.match(orbSrc, /ensureSwarm\(\)[\s\S]{0,1200}backgroundThrottling:\s*true/);
  assert.match(shellSrc, /attachWindowHibernation\(dictateWin/);
  assert.doesNotMatch(shellSrc, /backgroundThrottling:\s*false/);
  assert.match(sceneSrc, /ev\.type === 'hibernation'/);
});
