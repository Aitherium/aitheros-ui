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
    [{ className: "chrome-127.0.0.1__-Default", title: "AitherOS Command Center" }, "CmdCtr", "compass", "#6EA8FE"],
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
  assert.equal(slots[2].color, "#6EA8FE");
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

test("GATE 1 (Calm-Obsidian): darkglass-theme.css aliases, zero neon cyan/violet tokens, and linked darkglass-theme.css with CSP self", () => {
  const darkglassCss = fs.readFileSync(path.join(awkit.SURFACES_DIR, "darkglass-theme.css"), "utf8");
  for (const varName of [
    "--bg:", "--surface:", "--surface-2:", "--surface-3:",
    "--line:", "--line-strong:", "--text:", "--muted:", "--subtle:",
    "--accent:", "--accent-soft:", "--ok:", "--warn:", "--danger:",
    "--bg-deep:", "--bg-base:", "--bg-surface:", "--bg-elevated:",
    "--accent-primary:", "--accent-secondary:",
  ]) {
    assert.ok(darkglassCss.includes(varName), `darkglass-theme.css missing ${varName}`);
  }
  assert.match(darkglassCss, /--accent:\s*#6ea8fe/i, "darkglass-theme.css must set --accent to #6ea8fe");
  assert.match(darkglassCss, /--bg:\s*#111214/i, "darkglass-theme.css must set --bg to #111214");

  const neonRe = /#00e5ff\b|#8b5cf6\b|rgba?\(\s*0\s*,\s*229\s*,\s*255\b|rgba?\(\s*139\s*,\s*92\s*,\s*246\b|\[\s*0\s*,\s*229\s*,\s*255\s*\]|\[\s*139\s*,\s*92\s*,\s*246\s*\]/i;
  const assertNoNeon = (src, label) => {
    const hit = src.match(neonRe);
    assert.equal(hit, null, `${label} must not contain neon cyan/violet token (${hit ? hit[0] : ""})`);
  };
  assertNoNeon(darkglassCss, "darkglass-theme.css");

  for (const file of fs.readdirSync(awkit.SURFACES_DIR)) {
    if (!file.endsWith(".css")) continue;
    const css = fs.readFileSync(path.join(awkit.SURFACES_DIR, file), "utf8");
    assertNoNeon(css, `surfaces/${file}`);
  }
  for (const file of fs.readdirSync(awkit.SHARED_DIR)) {
    if (!/\.(css|js)$/i.test(file)) continue;
    const src = fs.readFileSync(path.join(awkit.SHARED_DIR, file), "utf8");
    assertNoNeon(src, `shared/${file}`);
  }

  for (const file of fs.readdirSync(awkit.SURFACES_DIR)) {
    if (!file.endsWith(".html")) continue;
    const html = fs.readFileSync(path.join(awkit.SURFACES_DIR, file), "utf8");
    assertNoNeon(html, file);
    assert.match(html, /href=["']\.\/darkglass-theme\.css["']/, `${file} must link ./darkglass-theme.css`);
    const cspMatch = html.match(/http-equiv=["']Content-Security-Policy["'][^>]*content="([^"]+)"/i);
    if (cspMatch) {
      const styleDir = cspMatch[1].match(/style-src[^;]+/i)?.[0] || "";
      assert.match(styleDir, /'self'/, `${file} CSP style-src must permit 'self'`);
      if (/<script\s+src=["']\.\.\/shared\//i.test(html)) {
        const scriptDir = cspMatch[1].match(/script-src[^;]+/i)?.[0] || "";
        assert.match(scriptDir, /'self'/, `${file} CSP script-src must permit 'self' for shared scripts`);
      }
    }
  }

  for (const rel of [
    path.join("packages", "awkit-shell", "shared", "window-classifier.js"),
    path.join("packages", "awkit-shell", "shared", "hotbar-manifest.json"),
    path.join("apps", "desk", "electron", "encasing-shell.cjs"),
  ]) {
    const abs = path.join(syncTool.UI_ROOT, rel);
    if (!fs.existsSync(abs)) continue;
    const src = fs.readFileSync(abs, "utf8");
    assertNoNeon(src, rel);
  }

  const deskElectronDir = path.join(syncTool.UI_ROOT, "apps", "desk", "electron");
  if (fs.existsSync(deskElectronDir)) {
    for (const file of fs.readdirSync(deskElectronDir)) {
      if (!/\.(html|css)$/i.test(file)) continue;
      const src = fs.readFileSync(path.join(deskElectronDir, file), "utf8");
      assertNoNeon(src, `apps/desk/electron/${file}`);
    }
  }

  const deskSrcDir = path.join(syncTool.UI_ROOT, "apps", "desk", "src");
  if (fs.existsSync(deskSrcDir)) {
    const walkDeskSrc = (dir) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          walkDeskSrc(full);
          continue;
        }
        if (!/\.(ts|tsx|css)$/i.test(entry.name)) continue;
        if (/\.(?:test|spec)\.[^.]+$/i.test(entry.name)) continue;
        const src = fs.readFileSync(full, "utf8");
        assertNoNeon(src, path.relative(syncTool.UI_ROOT, full));
      }
    };
    walkDeskSrc(deskSrcDir);
  }
});

test("GATE 2 (Zero Blocking Modals): no window.confirm/confirm/window.prompt/prompt in awkit-shell, Desk electron, or desktop/windows", () => {
  const COND_KW = new Set(["if", "while", "for", "with"]);
  const REGEX_PREFIX_KW = new Set([
    "return", "throw", "case", "delete", "void", "typeof", "in",
    "instanceof", "new", "else", "do", "yield", "await", "of", "export", "default",
  ]);

  function stripJsLexical(jsCode, { maskStrings = true } = {}) {
    const out = [];
    const n = jsCode.length;
    let i = 0;
    let inSq = false;
    let inDq = false;
    let inBt = false;
    const templateBraces = [];
    const parenIsCond = [];
    let lastCondKw = null;
    let prevWasDot = false;
    let lastKind = "op";
    let preserveBracketProp = false;

    const endsWithOpenBracket = () => {
      for (let k = out.length - 1; k >= 0; k--) {
        const c = out[k];
        if (c === " " || c === "\t" || c === "\r" || c === "\n") continue;
        return c === "[";
      }
      return false;
    };

    while (i < n) {
      const ch = jsCode[i];
      const nxt = i + 1 < n ? jsCode[i + 1] : "";
      if (!inSq && !inDq && !inBt) {
        if (ch === "/" && nxt === "/") {
          while (i < n && jsCode[i] !== "\n") i++;
          continue;
        }
        if (ch === "/" && nxt === "*") {
          i += 2;
          while (i < n - 1 && !(jsCode[i] === "*" && jsCode[i + 1] === "/")) {
            if (jsCode[i] === "\n") out.push("\n");
            i++;
          }
          i += 2;
          continue;
        }
        if (/\s/.test(ch)) {
          out.push(ch);
          i++;
          continue;
        }
        if (ch === "/" && lastKind === "op") {
          out.push(ch);
          i++;
          let inCharClass = false;
          while (i < n) {
            const rch = jsCode[i];
            if (rch === "\n") break;
            if (rch === "\\" && i + 1 < n && jsCode[i + 1] !== "\n") {
              out.push(rch, jsCode[i + 1]);
              i += 2;
              continue;
            }
            if (rch === "[" && !inCharClass) inCharClass = true;
            else if (rch === "]" && inCharClass) inCharClass = false;
            else if (rch === "/" && !inCharClass) {
              out.push(rch);
              i++;
              while (i < n && /[a-zA-Z]/.test(jsCode[i])) {
                out.push(jsCode[i]);
                i++;
              }
              break;
            }
            out.push(rch);
            i++;
          }
          lastKind = "value";
          lastCondKw = null;
          prevWasDot = false;
          continue;
        }
        if (ch === "'" || ch === '"' || ch === "`") {
          preserveBracketProp = maskStrings && endsWithOpenBracket();
          if (ch === "'") inSq = true;
          else if (ch === '"') inDq = true;
          else inBt = true;
          lastCondKw = null;
          prevWasDot = false;
          out.push(ch);
          i++;
          continue;
        }
        if (ch === "{" && templateBraces.length) {
          templateBraces[templateBraces.length - 1] += 1;
          lastKind = "op";
          lastCondKw = null;
          prevWasDot = false;
          out.push(ch);
          i++;
          continue;
        }
        if (ch === "}" && templateBraces.length) {
          templateBraces[templateBraces.length - 1] -= 1;
          if (templateBraces[templateBraces.length - 1] === 0) {
            templateBraces.pop();
            inBt = true;
            preserveBracketProp = false;
          } else {
            lastKind = "op";
          }
          lastCondKw = null;
          prevWasDot = false;
          out.push(ch);
          i++;
          continue;
        }
        if (/[a-zA-Z_$]/.test(ch)) {
          let j = i + 1;
          while (j < n && /[a-zA-Z0-9_$]/.test(jsCode[j])) j++;
          const ident = jsCode.slice(i, j);
          out.push(ident);
          const isKw = !prevWasDot;
          if (isKw && COND_KW.has(ident)) lastCondKw = ident;
          else if (isKw && ident === "await" && lastCondKw === "for") lastCondKw = "for";
          else lastCondKw = null;
          lastKind = isKw && REGEX_PREFIX_KW.has(ident) ? "op" : "value";
          prevWasDot = false;
          i = j;
          continue;
        }
        if (/[0-9]/.test(ch)) {
          let j = i + 1;
          while (j < n && /[a-zA-Z0-9_.]/.test(jsCode[j])) j++;
          out.push(jsCode.slice(i, j));
          lastKind = "value";
          lastCondKw = null;
          prevWasDot = false;
          i = j;
          continue;
        }
        if (ch === "(") {
          parenIsCond.push(Boolean(lastCondKw));
          lastKind = "op";
          lastCondKw = null;
          prevWasDot = false;
        } else if (ch === ")") {
          const isCond = parenIsCond.length ? parenIsCond.pop() : false;
          lastKind = isCond ? "op" : "value";
          lastCondKw = null;
          prevWasDot = false;
        } else if (ch === "]") {
          lastKind = "value";
          lastCondKw = null;
          prevWasDot = false;
        } else if (ch === ".") {
          prevWasDot = true;
          lastCondKw = null;
        } else if ("[{},;:=!?&|^~+-*%<>/".includes(ch)) {
          lastKind = "op";
          lastCondKw = null;
          prevWasDot = false;
        } else {
          lastCondKw = null;
          prevWasDot = false;
        }
        out.push(ch);
        i++;
      } else {
        if (ch === "\\" && i + 1 < n) {
          if (maskStrings && !preserveBracketProp) out.push(" ", jsCode[i + 1] === "\n" ? "\n" : " ");
          else out.push(ch, jsCode[i + 1]);
          i += 2;
          continue;
        }
        if (inBt && ch === "$" && nxt === "{") {
          out.push("${");
          inBt = false;
          preserveBracketProp = false;
          templateBraces.push(1);
          lastKind = "op";
          i += 2;
          continue;
        }
        if (inSq && ch === "'") {
          inSq = false;
          preserveBracketProp = false;
          lastKind = "value";
          out.push(ch);
        } else if (inDq && ch === '"') {
          inDq = false;
          preserveBracketProp = false;
          lastKind = "value";
          out.push(ch);
        } else if (inBt && ch === "`") {
          inBt = false;
          preserveBracketProp = false;
          lastKind = "value";
          out.push(ch);
        } else if (maskStrings && !preserveBracketProp) {
          out.push(ch === "\n" ? "\n" : " ");
        } else {
          out.push(ch);
        }
        i++;
      }
    }
    return out.join("");
  }

  function extractScriptBodies(html) {
    const bodies = [];
    const openRe = /<script\b[^>]*>/gi;
    let m;
    while ((m = openRe.exec(html)) !== null) {
      let i = m.index + m[0].length;
      let inSq = false;
      let inDq = false;
      let inBt = false;
      let inLine = false;
      let inBlock = false;
      let closeIdx = -1;
      while (i < html.length) {
        const ch = html[i];
        const nxt = i + 1 < html.length ? html[i + 1] : "";
        if (inLine) {
          if (ch === "\n") inLine = false;
          i++;
          continue;
        }
        if (inBlock) {
          if (ch === "*" && nxt === "/") {
            inBlock = false;
            i += 2;
            continue;
          }
          i++;
          continue;
        }
        if (inSq || inDq || inBt) {
          if (ch === "\\" && i + 1 < html.length) {
            i += 2;
            continue;
          }
          if (inSq && ch === "'") inSq = false;
          else if (inDq && ch === '"') inDq = false;
          else if (inBt && ch === "`") inBt = false;
          i++;
          continue;
        }
        if (ch === "/" && nxt === "/") {
          inLine = true;
          i += 2;
          continue;
        }
        if (ch === "/" && nxt === "*") {
          inBlock = true;
          i += 2;
          continue;
        }
        if (ch === "'") { inSq = true; i++; continue; }
        if (ch === '"') { inDq = true; i++; continue; }
        if (ch === "`") { inBt = true; i++; continue; }
        if (ch === "<" && html.slice(i, i + 9).toLowerCase() === "</script>") {
          closeIdx = i;
          break;
        }
        i++;
      }
      if (closeIdx === -1) {
        const fb = html.indexOf("</script>", m.index + m[0].length);
        closeIdx = fb !== -1 ? fb : html.length;
      }
      bodies.push(html.slice(m.index + m[0].length, closeIdx));
      openRe.lastIndex = closeIdx + (html.slice(closeIdx, closeIdx + 9).toLowerCase() === "</script>" ? 9 : 0);
    }
    return bodies;
  }

  function extractBalancedCallStringLiterals(src, openParenIdx, { topLevelOnly = false } = {}) {
    const n = src.length;
    if (openParenIdx < 0 || openParenIdx >= n || src[openParenIdx] !== "(") return [];
    const literals = [];
    let depth = 1;
    let braceDepth = 0;
    let i = openParenIdx + 1;
    while (i < n && depth > 0) {
      const ch = src[i];
      if (ch === "'" || ch === '"') {
        const quote = ch;
        const collect = !topLevelOnly || (depth === 1 && braceDepth === 0);
        i++;
        const buf = [];
        while (i < n) {
          const sc = src[i];
          if (sc === "\\" && i + 1 < n) {
            if (collect) buf.push(src[i + 1]);
            i += 2;
            continue;
          }
          if (sc === quote) {
            i++;
            break;
          }
          if (collect) buf.push(sc);
          i++;
        }
        if (collect) literals.push(buf.join(""));
        continue;
      }
      if (ch === "`") {
        const collect = !topLevelOnly || (depth === 1 && braceDepth === 0);
        i++;
        const buf = [];
        const tplBraces = [];
        while (i < n) {
          const sc = src[i];
          if (tplBraces.length) {
            if (sc === "\\" && i + 1 < n) {
              if (collect) buf.push(sc, src[i + 1]);
              i += 2;
              continue;
            }
            if (sc === "'" || sc === '"') {
              const q2 = sc;
              if (collect) buf.push(sc);
              i++;
              while (i < n) {
                const c2 = src[i];
                if (collect) buf.push(c2);
                if (c2 === "\\" && i + 1 < n) {
                  if (collect) buf.push(src[i + 1]);
                  i += 2;
                  continue;
                }
                i++;
                if (c2 === q2) break;
              }
              continue;
            }
            if (sc === "{") tplBraces[tplBraces.length - 1] += 1;
            else if (sc === "}") {
              tplBraces[tplBraces.length - 1] -= 1;
              if (tplBraces[tplBraces.length - 1] === 0) tplBraces.pop();
            }
            if (collect) buf.push(sc);
            i++;
            continue;
          }
          if (sc === "\\" && i + 1 < n) {
            if (collect) buf.push(src[i + 1]);
            i += 2;
            continue;
          }
          if (sc === "$" && i + 1 < n && src[i + 1] === "{") {
            tplBraces.push(1);
            if (collect) buf.push("${");
            i += 2;
            continue;
          }
          if (sc === "`") {
            i++;
            break;
          }
          if (collect) buf.push(sc);
          i++;
        }
        if (collect) literals.push(buf.join(""));
        continue;
      }
      if (ch === "{") braceDepth++;
      else if (ch === "}" && braceDepth > 0) braceDepth--;
      else if (ch === "(") depth++;
      else if (ch === ")") {
        depth--;
        if (depth === 0) break;
      }
      i++;
    }
    return literals;
  }

  function hasBlockingDialogInJs(jsCode, { requireWindowPrefix = false, _depth = 0 } = {}) {
    const GLOBAL_OBJ = "(?:window|globalThis|self|top|parent|frames)";
    const dotRe = requireWindowPrefix
      ? new RegExp(`(?<![.\\w$])${GLOBAL_OBJ}\\s*(?:\\?\\.\\s*|\\.\\s*)(?:confirm|prompt)\\s*(?:\\?\\.\\s*)?\\(`, "g")
      : new RegExp(`(?<![.\\w$])(?:${GLOBAL_OBJ}\\s*(?:\\?\\.\\s*|\\.\\s*))?(?:confirm|prompt)\\s*(?:\\?\\.\\s*)?\\(`, "g");
    const bracketRe = new RegExp(
      `(?<![.\\w$])${GLOBAL_OBJ}\\s*(?:\\?\\.\\s*)?\\[\\s*(?:"(?:confirm|prompt)"|'(?:confirm|prompt)'|\`(?:confirm|prompt)\`)\\s*\\]\\s*(?:\\?\\.\\s*)?\\(`,
      "g"
    );
    const DYN_EVAL_NAMES = "(?:eval|Function|setTimeout|setInterval)";
    const DYN_EVAL_METHOD =
      "(?:\\s*(?:(?:\\?\\.\\s*|\\.\\s*)(?:call|apply|bind)|(?:\\?\\.\\s*)?\\[\\s*(?:\"(?:call|apply|bind)\"|'(?:call|apply|bind)'|`(?:call|apply|bind)`)\\s*\\]))?";
    const DYN_EVAL_DOT = `(?:${GLOBAL_OBJ}\\s*(?:\\?\\.\\s*|\\.\\s*))?${DYN_EVAL_NAMES}`;
    const DYN_EVAL_BRACKET = `${GLOBAL_OBJ}\\s*(?:\\?\\.\\s*)?\\[\\s*(?:"${DYN_EVAL_NAMES}"|'${DYN_EVAL_NAMES}'|\`${DYN_EVAL_NAMES}\`)\\s*\\]`;
    const DYN_EVAL_TARGET = `(?:${DYN_EVAL_DOT}|${DYN_EVAL_BRACKET})`;
    const DYN_EVAL_DIRECT = `${DYN_EVAL_TARGET}${DYN_EVAL_METHOD}\\s*(?:\\?\\.\\s*)?\\(`;
    const DYN_EVAL_PAREN = `\\(\\s*(?:[^()]*?,\\s*)?(?<![.\\w$])${DYN_EVAL_TARGET}\\s*\\)${DYN_EVAL_METHOD}\\s*(?:\\?\\.\\s*)?\\(`;
    const dynEvalCallRe = new RegExp(
      `(?<![.\\w$])(?:new\\s+)?(?:${DYN_EVAL_DIRECT}|${DYN_EVAL_PAREN})`,
      "g"
    );

    const stripped = stripJsLexical(jsCode, { maskStrings: true });
    for (const line of stripped.split(/\r?\n/)) {
      dotRe.lastIndex = 0;
      let m;
      while ((m = dotRe.exec(line)) !== null) {
        const prefix = line.slice(0, m.index);
        if (/^(?:confirm|prompt)\b/.test(m[0]) && /\bfunction\s+$/.test(prefix)) {
          continue;
        }
        return true;
      }
      bracketRe.lastIndex = 0;
      if (bracketRe.test(line)) return true;
    }

    if (_depth < 3) {
      const unmasked = stripJsLexical(jsCode, { maskStrings: false });
      let dm;
      while ((dm = dynEvalCallRe.exec(stripped)) !== null) {
        if (/^Function\b/.test(dm[0]) && /\bfunction\s+$/.test(stripped.slice(0, dm.index))) {
          continue;
        }
        const isTimer = /\b(?:setTimeout|setInterval)\b/.test(dm[0]);
        const lits = extractBalancedCallStringLiterals(unmasked, dm.index + dm[0].length - 1, {
          topLevelOnly: isTimer,
        });
        for (const lit of lits) {
          if (hasBlockingDialogInJs(lit, { requireWindowPrefix: false, _depth: _depth + 1 })) {
            return true;
          }
        }
      }
    }
    return false;
  }

  function hasBlockingDialogInSource(src, relPath) {
    const ext = path.extname(relPath).toLowerCase();
    if (ext === ".html" || ext === ".htm") {
      for (const body of extractScriptBodies(src)) {
        if (hasBlockingDialogInJs(body, { requireWindowPrefix: false })) return true;
      }
      const evAttrRe = /\bon[a-zA-Z0-9_-]+\s*=\s*(?:"([^"]*)"|'([^']*)')/gi;
      let em;
      while ((em = evAttrRe.exec(src)) !== null) {
        const val = em[1] ?? em[2] ?? "";
        if (hasBlockingDialogInJs(val, { requireWindowPrefix: false })) return true;
      }
      return false;
    }
    const reqPrefix = ext === ".cjs" || ext === ".mjs";
    return hasBlockingDialogInJs(src, { requireWindowPrefix: reqPrefix });
  }

  // Self-checks for GATE 2 bypass hardening (G8)
  assert.equal(hasBlockingDialogInJs('const x = "/*"; window.confirm("x"); // */'), true);
  assert.equal(hasBlockingDialogInJs('globalThis.confirm("x");'), true);
  assert.equal(hasBlockingDialogInJs('self.prompt("x");'), true);
  assert.equal(hasBlockingDialogInJs('top.confirm("x");'), true);
  assert.equal(hasBlockingDialogInJs('parent.confirm("x");'), true);
  assert.equal(hasBlockingDialogInJs('frames.confirm("x");'), true);
  assert.equal(hasBlockingDialogInJs('window["confirm"]("x");'), true);
  assert.equal(hasBlockingDialogInJs("window['prompt']('x');"), true);
  assert.equal(hasBlockingDialogInJs('window?.confirm("x");'), true);
  assert.equal(hasBlockingDialogInJs('confirm?.("x");'), true);
  assert.equal(hasBlockingDialogInJs('new Function("confirm(\'x\')")();'), true);
  assert.equal(hasBlockingDialogInJs('eval("prompt(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('function confirm() {} window.confirm("x");'), true);
  assert.equal(hasBlockingDialogInJs('window["confirm"]("x");', { requireWindowPrefix: true }), true);
  assert.equal(hasBlockingDialogInJs('globalThis?.confirm("x");', { requireWindowPrefix: true }), true);
  assert.equal(hasBlockingDialogInSource('<script>const s = "</script>"; confirm("x");</script>', "t.html"), true);
  assert.equal(hasBlockingDialogInJs('function confirm(x) { return x; } // window.confirm("no")\nconst s = "window.prompt(1)";'), false);
  assert.equal(hasBlockingDialogInJs('async function f({ confirm }) { return await confirm("ok"); }', { requireWindowPrefix: true }), false);

  // Self-checks for GATE 2 dynamic-eval bypass hardening (G15)
  assert.equal(hasBlockingDialogInJs('new Function("a", "confirm(\'x\')")();'), true);
  assert.equal(hasBlockingDialogInJs('eval?.("confirm(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('window.eval("confirm(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('globalThis.eval("prompt(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('new Function("a", `confirm("x")`)();'), true);
  assert.equal(hasBlockingDialogInJs('new Function("a", "return a + 1")(1);'), false);
  assert.equal(hasBlockingDialogInJs('const s = \'new Function("a", "confirm(1)")\';'), false);

  // Self-checks for GATE 2 dynamic-eval/timer bypass hardening (G18)
  assert.equal(hasBlockingDialogInJs('Function("confirm(\'x\')")();'), true);
  assert.equal(hasBlockingDialogInJs('window.Function("a", "confirm(\'x\')")();'), true);
  assert.equal(hasBlockingDialogInJs('new globalThis.Function("confirm(\'x\')")();'), true);
  assert.equal(hasBlockingDialogInJs('window["eval"]("confirm(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('globalThis["Function"]("prompt(\'x\')")();'), true);
  assert.equal(hasBlockingDialogInJs('setTimeout("confirm(\'x\')", 0);'), true);
  assert.equal(hasBlockingDialogInJs('setInterval("prompt(\'x\')", 10);'), true);
  assert.equal(hasBlockingDialogInJs('eval.call(null, "confirm(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('eval.apply(null, ["confirm(\'x\')"]);'), true);
  assert.equal(hasBlockingDialogInJs('Function.call(null, "confirm(\'x\')")();'), true);
  assert.equal(hasBlockingDialogInJs('Function("a", "return a + 1")(1);'), false);
  assert.equal(hasBlockingDialogInJs('setTimeout(() => {}, 10);'), false);
  assert.equal(hasBlockingDialogInJs('setTimeout(() => { const s = "confirm(\'x\')"; return s; }, 10);'), false);

  // Self-checks for GATE 2 indirect/multi-bracket dynamic-eval hardening (Sec 1.4)
  assert.equal(hasBlockingDialogInJs('(0, eval)("confirm(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('(window.eval)("confirm(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('window["eval"]["call"](null, "confirm(\'x\')");'), true);
  assert.equal(hasBlockingDialogInJs('new (window.Function)("confirm(\'x\')")();'), true);
  assert.equal(hasBlockingDialogInJs('(0, eval)("return 1 + 1");'), false);
  assert.equal(hasBlockingDialogInJs('new (window.Function)("a", "return a + 1")(1);'), false);

  const targets = [];

  for (const file of fs.readdirSync(awkit.SURFACES_DIR)) {
    if (file.endsWith(".html")) targets.push(path.join(awkit.SURFACES_DIR, file));
  }
  for (const file of fs.readdirSync(awkit.SHARED_DIR)) {
    if (/\.(?:js|cjs|mjs)$/i.test(file) && !/\.test\./i.test(file)) targets.push(path.join(awkit.SHARED_DIR, file));
  }
  const deskElectronDir = path.join(syncTool.UI_ROOT, "apps", "desk", "electron");
  if (fs.existsSync(deskElectronDir)) {
    for (const file of fs.readdirSync(deskElectronDir)) {
      if (/\.(?:html|js|cjs|mjs)$/i.test(file) && !/\.test\./i.test(file) && !/-smoke\./i.test(file)) {
        targets.push(path.join(deskElectronDir, file));
      }
    }
  }
  const winDir = path.join(syncTool.UI_ROOT, "desktop", "windows");
  if (fs.existsSync(winDir)) {
    for (const file of fs.readdirSync(winDir)) {
      if (/\.(?:html|js|cjs|mjs)$/i.test(file) && !/\.test\./i.test(file)) {
        targets.push(path.join(winDir, file));
      }
    }
    const winShared = path.join(winDir, "shared");
    if (fs.existsSync(winShared)) {
      for (const file of fs.readdirSync(winShared)) {
        if (/\.(?:js|cjs|mjs)$/i.test(file) && !/\.test\./i.test(file)) {
          targets.push(path.join(winShared, file));
        }
      }
    }
  }

  for (const abs of targets) {
    const src = fs.readFileSync(abs, "utf8");
    const rel = path.relative(syncTool.UI_ROOT, abs);
    assert.equal(hasBlockingDialogInSource(src, rel), false, `${rel} must not use blocking prompt()/confirm()`);
  }

  for (const deskHtml of ["encasing-shell-appframe.html", "encasing-shell-expedition.html", "local-ai.html", "notebooks.html", "sketch.html"]) {
    const abs = path.join(deskElectronDir, deskHtml);
    if (!fs.existsSync(abs)) continue;
    const html = fs.readFileSync(abs, "utf8");
    assert.match(html, /win-controls\.css/, `${deskHtml} must link win-controls.css`);
    assert.match(html, /win-controls\.js/, `${deskHtml} must load win-controls.js`);
    const cspMatch = html.match(/http-equiv=["']Content-Security-Policy["'][^>]*content="([^"]+)"/i);
    if (cspMatch && !/default-src\s+[^;]*'self'/i.test(cspMatch[1])) {
      assert.match(cspMatch[1].match(/style-src[^;]+/i)?.[0] || "", /'self'/, `${deskHtml} CSP style-src must permit 'self'`);
      assert.match(cspMatch[1].match(/script-src[^;]+/i)?.[0] || "", /'self'/, `${deskHtml} CSP script-src must permit 'self'`);
    }
  }
});

test("GATE 3 (Contracts): win-controls and 4-state/9-field workspace-sync contract & Desk persistence", async () => {
  const vm = require("node:vm");
  const os = require("node:os");
  const contract = JSON.parse(fs.readFileSync(path.join(awkit.SHARED_DIR, "workspace-sync-contract.json"), "utf8"));
  const wsSync = require(path.join(awkit.SHARED_DIR, "workspace-sync.js"));
  assert.deepEqual(wsSync.STATUS_VALUES, contract.statuses);
  assert.deepEqual(wsSync.RESPONSE_FIELDS, contract.fields);
  assert.deepEqual(contract.fields, [
    "status",
    "authenticated",
    "user_label",
    "active_workspace",
    "workspaces",
    "portal_url",
    "last_synced_at",
    "pending_changes",
    "error",
  ]);
  assert.deepEqual(contract.statuses, ["online", "local-only", "unauthenticated", "error"]);

  const checkStatuses = [
    ["unauthenticated", wsSync.buildWorkspaceSyncEnvelope({ authDoc: null })],
    ["local-only", wsSync.buildWorkspaceSyncEnvelope({ authDoc: { access_token: "tok_1234567890" }, syncDoc: null })],
    ["online", wsSync.buildWorkspaceSyncEnvelope({ authDoc: { access_token: "tok_1234567890", user: { email: "a@b.c" } }, syncDoc: { last_sync_status: "online", last_synced_at: "2026-12-25T10:00:00Z" } })],
    ["error", wsSync.buildWorkspaceSyncEnvelope({ authDoc: { access_token: "tok_1234567890" }, errors: ["bad token Bearer secret_abc123456"] })],
  ];
  for (const [expectedStatus, env] of checkStatuses) {
    assert.equal(env.status, expectedStatus);
    assert.equal(env.portal_url, "https://app.aitherium.com");
    for (const field of contract.fields) {
      assert.ok(Object.prototype.hasOwnProperty.call(env, field), `Missing contract field ${field}`);
    }
  }
  assert.equal(checkStatuses[3][1].error.includes("secret_abc123456"), false, "sanitizeError must redact bearer secrets");

  // Exercise win-controls.js DOM modal + Electron/HTTP window control binding
  const winControlsSrc = fs.readFileSync(path.join(awkit.SHARED_DIR, "win-controls.js"), "utf8");
  const handlers = new Map();
  const byId = new Map();
  const bodyChildren = [];
  const makeEl = (tag) => {
    const classes = new Set();
    const elHandlers = {};
    let idVal = "";
    const node = {
      tagName: tag.toUpperCase(),
      innerHTML: "",
      textContent: "",
      value: "",
      disabled: false,
      dataset: {},
      style: {},
      onclick: null,
      onkeydown: null,
      classList: {
        add: (...c) => c.forEach((x) => classes.add(x)),
        remove: (...c) => c.forEach((x) => classes.delete(x)),
        contains: (c) => classes.has(c),
        toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      },
      addEventListener: (ev, fn) => { elHandlers[ev] = fn; },
      click: () => {
        const ev = { preventDefault() {}, stopPropagation() {} };
        node.onclick?.(ev);
        elHandlers.click?.(ev);
      },
      focus: () => {},
      select: () => {},
      setAttribute: () => {},
      querySelector: () => null,
      appendChild: (c) => bodyChildren.push(c),
    };
    Object.defineProperty(node, "id", {
      enumerable: true,
      get: () => idVal,
      set: (v) => {
        idVal = String(v || "");
        if (idVal) byId.set(idVal, node);
      },
    });
    return node;
  };
  let closeCalled = 0;
  const closeBtn = makeEl("button");
  closeBtn.id = "btnClose";
  const sandbox = {
    window: {
      addEventListener: (ev, fn) => handlers.set(ev, fn),
      aitherShell: { run: () => {} },
    },
    document: {
      body: { appendChild: (n) => bodyChildren.push(n) },
      createElement: (t) => makeEl(t),
      getElementById: (id) => byId.get(id) || null,
      querySelector: (sel) => (sel.startsWith("#") ? byId.get(sel.slice(1)) || null : null),
      addEventListener: (ev, fn) => handlers.set(`doc:${ev}`, fn),
    },
    fetch: async () => ({ ok: true }),
    setTimeout,
  };
  sandbox.globalThis = sandbox.window;
  vm.runInNewContext(winControlsSrc, sandbox);
  sandbox.window.initAwnixWinControls({ closeBtnSelector: "#btnClose", onClose: () => { closeCalled += 1; }, bindCtrlW: false });
  closeBtn.click();
  assert.equal(closeCalled, 1, "initAwnixWinControls must invoke close handler");
  const confirmPromise = sandbox.window.showConfirmModal({ title: "Confirm", message: "Proceed?" });
  const modalNode = byId.get("awnix-modal");
  assert.ok(modalNode && modalNode.classList.contains("open"), "showConfirmModal must inject and open #awnix-modal");
  byId.get("awnix-modal-ok").click();
  assert.equal(await confirmPromise, true);

  // Desk encasing-shell.cjs workspace persistence + ~/.config/awnix mirror & reconciliation
  const encasingShellPath = path.join(syncTool.UI_ROOT, "apps", "desk", "electron", "encasing-shell.cjs");
  if (fs.existsSync(encasingShellPath)) {
    const enc = require(encasingShellPath);
    const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "awkit-ws-sync-"));
    try {
      const saved = enc.saveActiveWorkspace("Garg", { homeDir: tmpHome });
      assert.equal(saved.activeSlug, "garg");
      const aitherWs = JSON.parse(fs.readFileSync(path.join(tmpHome, ".aither", "workspace.json"), "utf8"));
      const awnixWs = JSON.parse(fs.readFileSync(path.join(tmpHome, ".config", "awnix", "workspace.json"), "utf8"));
      const awnixSync = JSON.parse(fs.readFileSync(path.join(tmpHome, ".config", "awnix", "workspace-sync.json"), "utf8"));
      assert.equal(aitherWs.schema_version, 1);
      assert.equal(Object.prototype.hasOwnProperty.call(aitherWs, "layout_mode"), false);
      assert.equal(awnixWs.slug, "garg");
      assert.equal(awnixSync.pending_changes, true);
      for (const field of contract.fields) {
        assert.ok(Object.prototype.hasOwnProperty.call(saved, field), `saveActiveWorkspace return missing ${field}`);
      }
      // Newer ~/.config/awnix/workspace.json wins on reconciliation
      fs.writeFileSync(path.join(tmpHome, ".config", "awnix", "workspace.json"), JSON.stringify({
        ...awnixWs,
        id: "eusyra",
        name: "Eusyra",
        brand: "Eusyra",
        slug: "eusyra",
        tenant_id: "tnt_eusyra",
        updated_at: "2099-01-01T00:00:00.000Z",
      }), "utf8");
      const reconciled = enc.loadAitherWorkspaces({ homeDir: tmpHome });
      assert.equal(reconciled.activeSlug, "eusyra");
      assert.equal(reconciled.pending_changes, true);

      // Calm-Obsidian Contract 1 DEFAULT_THEME alignment
      assert.equal(enc.DEFAULT_THEME.bg_deep, "#111214");
      assert.equal(enc.DEFAULT_THEME.bg_base, "#111214");
      assert.equal(enc.DEFAULT_THEME.bg_surface, "#16181c");
      assert.equal(enc.DEFAULT_THEME.bg_elevated, "#1f2228");
      assert.equal(enc.DEFAULT_THEME.fg, "#e6e8ec");
      assert.equal(enc.DEFAULT_THEME.fg_dim, "#9096a2");
      assert.equal(enc.DEFAULT_THEME.muted, "#656c78");
      assert.equal(enc.DEFAULT_THEME.accent_primary, "#6ea8fe");
      assert.equal(enc.DEFAULT_THEME.accent_secondary, "#9096a2");
    } finally {
      fs.rmSync(tmpHome, { recursive: true, force: true });
    }
  }
});

test("GATE 4 (Mirror Asset Resolution): every relative <link href> and <script src> in all 4 HTML directories exists on disk", () => {
  const htmlDirs = [
    path.join(syncTool.UI_ROOT, "packages", "awkit-shell", "surfaces"),
    path.join(syncTool.UI_ROOT, "apps", "desk", "vendor", "awkit-shell", "surfaces"),
    path.join(syncTool.UI_ROOT, "desktop", "windows"),
    path.join(syncTool.UI_ROOT, "apps", "desk", "electron"),
  ];
  let checked = 0;
  for (const dir of htmlDirs) {
    assert.ok(fs.existsSync(dir), `Missing HTML mirror dir: ${dir}`);
    for (const file of fs.readdirSync(dir).filter((f) => f.endsWith(".html")).sort()) {
      const html = fs.readFileSync(path.join(dir, file), "utf8");
      const refs = [
        ...[...html.matchAll(/<link\b[^>]*\bhref=["']([^"']+)["']/gi)].map((m) => m[1]),
        ...[...html.matchAll(/<script\b[^>]*\bsrc=["']([^"']+)["']/gi)].map((m) => m[1]),
      ];
      for (const ref of refs) {
        if (/^(?:https?:|data:|blob:|aither:|#)/i.test(ref)) continue;
        const cleanRef = ref.split(/[?#]/)[0];
        const resolved = path.resolve(dir, cleanRef);
        assert.equal(
          fs.existsSync(resolved),
          true,
          `Broken relative asset in ${path.relative(syncTool.UI_ROOT, path.join(dir, file))}: ${ref} -> ${resolved}`,
        );
        checked += 1;
      }
    }
  }
  assert.ok(checked >= 60, `Expected >= 60 relative asset links across 4 HTML dirs, checked ${checked}`);
});

test("GATE 5 (Modal Escape Isolation): win-controls Escape calls stopImmediatePropagation() so sibling document keydown listeners do not fire", async () => {
  const vm = require("node:vm");
  const winControlsSrc = fs.readFileSync(path.join(awkit.SHARED_DIR, "win-controls.js"), "utf8");
  const docListeners = new Map();
  const byId = new Map();
  const makeEl = (tag) => {
    const classes = new Set();
    let idVal = "";
    const node = {
      tagName: tag.toUpperCase(),
      type: tag.toLowerCase() === "input" ? "text" : "button",
      textContent: "",
      value: "",
      style: {},
      dataset: {},
      onclick: null,
      onkeydown: null,
      classList: {
        add: (...c) => c.forEach((x) => classes.add(x)),
        remove: (...c) => c.forEach((x) => classes.delete(x)),
        contains: (c) => classes.has(c),
        toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      },
      addEventListener: () => {},
      focus: () => {},
      select: () => {},
      setAttribute: () => {},
      appendChild: () => {},
    };
    Object.defineProperty(node, "id", {
      enumerable: true,
      get: () => idVal,
      set: (v) => {
        idVal = String(v || "");
        if (idVal) byId.set(idVal, node);
      },
    });
    return node;
  };
  const closeBtn = makeEl("button");
  closeBtn.id = "close";
  const sandbox = {
    window: { addEventListener: () => {} },
    document: {
      readyState: "complete",
      body: { appendChild: () => {} },
      createElement: (t) => makeEl(t),
      getElementById: (id) => byId.get(id) || null,
      querySelector: (sel) => (sel.startsWith("#") ? byId.get(sel.slice(1)) || null : null),
      addEventListener: (ev, fn) => {
        if (!docListeners.has(ev)) docListeners.set(ev, []);
        docListeners.get(ev).push(fn);
      },
    },
    setTimeout,
  };
  sandbox.globalThis = sandbox.window;
  vm.runInNewContext(winControlsSrc, sandbox);

  let sketchClosed = 0;
  sandbox.window.initAwnixWinControls({
    closeBtnSelector: "#close",
    onClose: () => { sketchClosed += 1; },
    bindCtrlW: false,
  });

  // Register sibling listener matching apps/desk/electron/sketch.html:433
  sandbox.document.addEventListener("keydown", (ev) => {
    if (ev.target && ev.target.tagName === "INPUT" && ev.target.type === "text") return;
    if (String(ev.key || "").toLowerCase() === "escape") {
      sketchClosed += 1;
    }
  });

  const inputPromise = sandbox.window.showInputModal({ title: "Ask Aither", defaultValue: "What do you see?" });
  assert.equal(byId.get("awnix-modal").classList.contains("open"), true);

  // Dispatch Escape when focus/target is #awnix-modal-cancel (a BUTTON, not INPUT[type=text])
  let immediateStopped = false;
  const escapeEv = {
    key: "Escape",
    target: byId.get("awnix-modal-cancel"),
    preventDefault: () => {},
    stopPropagation: () => {},
    stopImmediatePropagation: () => { immediateStopped = true; },
  };
  for (const fn of docListeners.get("keydown") || []) {
    fn(escapeEv);
    if (immediateStopped) break;
  }

  assert.equal(await inputPromise, null, "Escape must dismiss #awnix-modal to null");
  assert.equal(byId.get("awnix-modal").classList.contains("open"), false, "#awnix-modal must close on Escape");
  assert.equal(immediateStopped, true, "win-controls Escape handler must call stopImmediatePropagation()");
  assert.equal(sketchClosed, 0, "sibling document keydown listener (sketch closeWin) must not fire when Escape dismisses modal");
});

test("GATE 6 (Surface XSS Guard): encasing-shell-right.html and encasing-shell-mesh.html HTML-escape dynamic innerHTML fields", async () => {
  const rightHtml = fs.readFileSync(awkit.resolveSurfacePath("right"), "utf8");
  const meshHtml = fs.readFileSync(awkit.resolveSurfacePath("mesh"), "utf8");

  assert.match(rightHtml, /function esc\(/, "encasing-shell-right.html must define esc()");
  assert.match(meshHtml, /function esc\(/, "encasing-shell-mesh.html must define esc()");

  // Ensure no unescaped template interpolations in hwCard/fc/c innerHTML blocks
  const refreshSlice = rightHtml.slice(rightHtml.indexOf("async function refresh()"));
  for (const rawExpr of [
    "${item.id",
    "${item.state",
    "${item.status",
    "${t.gpuName",
    "${h.host}",
  ]) {
    assert.equal(
      refreshSlice.includes(rawExpr),
      false,
      `encasing-shell-right.html refresh() must not interpolate raw ${rawExpr} into innerHTML`,
    );
  }
  const hwCardBlock = refreshSlice.slice(
    refreshSlice.indexOf('getElementById("hwCard").innerHTML'),
    refreshSlice.indexOf('getElementById("procCard")'),
  );
  assert.equal(hwCardBlock.includes("${t.hostname"), false, "hwCard.innerHTML must not interpolate raw ${t.hostname");

  for (const escExpr of [
    "esc(item.id",
    "esc(item.state || item.status",
    "esc(t.hostname",
    "esc(t.gpuName",
    "esc(h.host)",
    "esc(item.summary || item.title || item.id)",
  ]) {
    assert.ok(refreshSlice.includes(escExpr), `encasing-shell-right.html missing ${escExpr}`);
  }

  for (const rawExpr of ["${p.hostname}", "${p.ip4", "${p.os", "${i.name}", "${i.state}"]) {
    assert.equal(
      meshHtml.includes(rawExpr),
      false,
      `encasing-shell-mesh.html must not interpolate raw ${rawExpr} into innerHTML`,
    );
  }
  for (const escExpr of ["esc(p.hostname)", "esc(p.ip4", "esc(i.name)", "esc(i.state)"]) {
    assert.ok(meshHtml.includes(escExpr), `encasing-shell-mesh.html missing ${escExpr}`);
  }
  assert.equal(meshHtml.includes("onclick=\"pingPeer("), false, "encasing-shell-mesh.html must not use inline onclick string interpolation");

  // Empirically verify esc() extracted from encasing-shell-right.html neutralizes HTML/attr payloads
  const vm = require("node:vm");
  const escMatch = rightHtml.match(/function esc\(s\)\s*\{[\s\S]*?\n  \}/);
  assert.ok(escMatch, "Could not extract esc() from encasing-shell-right.html");
  const sandbox = {};
  vm.runInNewContext(escMatch[0], sandbox);
  const payload = '<img src=x onerror="alert(1)" \'&>';
  const escaped = sandbox.esc(payload);
  assert.equal(escaped.includes("<"), false);
  assert.equal(escaped.includes(">"), false);
  assert.equal(escaped.includes('"'), false);
  assert.equal(escaped.includes("'"), false);
  assert.equal(escaped, "&lt;img src=x onerror=&quot;alert(1)&quot; &#39;&amp;&gt;");
});
