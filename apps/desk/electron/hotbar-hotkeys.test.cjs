"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const registry = require("./command-registry.cjs");
const { createEncasingShell } = require("./encasing-shell.cjs");

function normalizeAccel(raw) {
  return String(raw || "")
    .trim()
    .replace(/CommandOrControl/gi, "Ctrl")
    .split("+")
    .map((p) => p.trim().toLowerCase())
    .sort()
    .join("+");
}

test("encasing-shell-hotbar.html advertised hotkeys have ZERO collisions with command-registry.cjs and are registered in main.cjs", () => {
  const html = fs.readFileSync(path.join(__dirname, "encasing-shell-hotbar.html"), "utf8");
  const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");

  const registryAccels = new Map();
  for (const cmd of registry.COMMANDS || []) {
    if (cmd.accel) registryAccels.set(normalizeAccel(cmd.accel), cmd.id);
    if (cmd.accelFallback) registryAccels.set(normalizeAccel(cmd.accelFallback), `${cmd.id}(fallback)`);
  }

  const hotbarMatches = [...html.matchAll(/Hotkey:\s*([A-Za-z0-9+]+)/g)].map((m) => m[1]);
  assert.ok(hotbarMatches.length >= 10, `expected >= 10 advertised hotbar hotkeys, got ${hotbarMatches.length}`);

  const seenHotbar = new Set();
  for (const hk of hotbarMatches) {
    const norm = normalizeAccel(hk);
    assert.equal(seenHotbar.has(norm), false, `duplicate hotbar hotkey advertised: ${hk}`);
    seenHotbar.add(norm);

    const collision = registryAccels.get(norm);
    assert.equal(collision, undefined, `hotbar hotkey ${hk} collides with command-registry.cjs (${collision})`);

    // Every Ctrl+Alt hotkey advertised on the hotbar must actually be registered in main.cjs
    if (/^Ctrl\+/i.test(hk)) {
      const electronChord = hk.replace(/^Ctrl\+/i, "CommandOrControl+");
      assert.ok(
        mainSrc.includes(`"${electronChord}"`),
        `hotbar hotkey ${hk} (${electronChord}) is not registered in main.cjs`,
      );
    }
  }
});

test("ink overlay supports floating selection pill, Delete/Backspace/Esc, left-click drag release, and ink:delete-selected IPC", () => {
  const inkHtml = fs.readFileSync(path.join(__dirname, "ink.html"), "utf8");
  const inkWin = fs.readFileSync(path.join(__dirname, "ink-window.cjs"), "utf8");
  const inkPreload = fs.readFileSync(path.join(__dirname, "ink-preload.cjs"), "utf8");

  assert.ok(inkHtml.includes('id="selpill"'), "ink.html must render floating #selpill toolbar");
  assert.ok(inkHtml.includes('data-sel="delete"') && inkHtml.includes('data-sel="clear"') && inkHtml.includes('data-sel="done"'));
  assert.ok(!inkHtml.includes("if (drag && e.button === 1)"), "onUp must release left-click drag too, not only middle-click");
  assert.ok(inkHtml.includes('e.key === "Delete" || e.key === "Backspace"'));
  assert.ok(inkWin.includes('"ink:delete-selected"'), "ink-window.cjs must expose ink:delete-selected IPC");
  assert.ok(inkPreload.includes("deleteSelected:"), "ink-preload.cjs must expose deleteSelected");
});

test("hotbar applyManifest merges without wiping hk badges, uses crisp Windows key notation (no Mac glyphs), and rails clamp above hotbar", () => {
  const html = fs.readFileSync(path.join(__dirname, "encasing-shell-hotbar.html"), "utf8");
  const shellSrc = fs.readFileSync(path.join(__dirname, "encasing-shell.cjs"), "utf8");
  const appbarSrc = fs.readFileSync(path.join(__dirname, "win-appbar.cjs"), "utf8");
  const preloadSrc = fs.readFileSync(path.join(__dirname, "awcopilot-preload.cjs"), "utf8");

  // No Mac option/shift/command symbols in Windows key badges
  assert.equal(/[⌥⇧⌘]/.test(html), false, "Windows hotbar must not render macOS glyphs (⌥⇧⌘) in key badges");
  // applyManifest must merge onto existing LEFT_WING_SLOTS rather than dropping hk
  assert.ok(html.includes("existingById = new Map(LEFT_WING_SLOTS"), "applyManifest must preserve LEFT_WING_SLOTS hk metadata");
  assert.ok(html.includes("hk: prev.hk || s.win_hk"), "applyManifest must preserve hk on merged left_wing slots");
  // Rails must clamp above workArea / hotbarWin so they never overlap wing badges
  assert.ok(shellSrc.includes("hotbarWin.getBounds()"), "railVerticalBand must clamp above hotbarWin");
  assert.ok(appbarSrc.includes("BottomBarTop > top + 200"), "win-appbar PinWindow must clamp side rails above shifted bottom hotbar");
  // awdesk embedded awcopilot must auto-seed scoped awc_harness_token
  assert.ok(shellSrc.includes("aither-shell:awcopilot-harness-token"), "encasing-shell must expose awcopilot-harness-token IPC");
  assert.ok(preloadSrc.includes('HARNESS_KEY = "awc_harness_token"'), "awcopilot-preload must seed awc_harness_token");
});

test("encasingShell shutdown() preserves active=true in encasing-shell-state.json across restart", async () => {
  const tmpState = path.join(os.tmpdir(), `encasing-shutdown-test-${process.pid}-${Date.now()}.json`);
  try {
    fs.writeFileSync(tmpState, JSON.stringify({ active: true, hotbarOpen: true, autoHideLeft: false, leftOverlay: false }), "utf8");
    const sh = createEncasingShell({ statePath: tmpState });
    await sh.shutdown();
    const after = JSON.parse(fs.readFileSync(tmpState, "utf8"));
    assert.equal(after.active, true, "shutdown() must NOT overwrite active:true to false");
  } finally {
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

function extractInlineScript(htmlPath) {
  const html = fs.readFileSync(htmlPath, "utf8");
  const m = html.match(/<script>([\s\S]*?)<\/script>/);
  assert.ok(m, `expected inline <script> in ${path.basename(htmlPath)}`);
  return { html, script: m[1] };
}

function runHotbarScript(manifestPayload = null) {
  const { script } = extractInlineScript(path.join(__dirname, "encasing-shell-hotbar.html"));
  const elements = new Map();
  const elProto = {
    get innerHTML() { return this._innerHTML; },
    set innerHTML(v) {
      this._innerHTML = String(v);
      if (!this._innerHTML) this.children.length = 0;
    },
  };
  const makeEl = (id = "") => {
    const el = Object.assign(Object.create(elProto), {
      id,
      className: "",
      dataset: {},
      _innerHTML: "",
      textContent: "",
      title: "",
      children: [],
      listeners: {},
      classList: {
        add() {},
        remove() {},
        toggle() {},
      },
      appendChild(c) { this.children.push(c); return c; },
      addEventListener(ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); },
      getAttribute() { return ""; },
    });
    if (id) elements.set(id, el);
    return el;
  };
  for (const id of ["bar", "leftWing", "rightWing", "prev", "next", "rowLbl", "adaptBtn", "stratagemBtn", "axisTag", "dots", "slots", "barClock"]) {
    makeEl(id);
  }
  const runs = [];
  let layerCb = null;
  const store = new Map();
  const ctx = {
    window: {
      aitherShell: {
        run: (cmd, arg) => runs.push({ cmd, arg }),
        onHotbarLayer: (cb) => { layerCb = cb; },
        getHotbarManifest: () => Promise.resolve(manifestPayload),
        listWindows: () => Promise.resolve([]),
      },
      addEventListener() {},
    },
    document: {
      getElementById: (id) => elements.get(id) || makeEl(id),
      createElement: () => makeEl(),
      querySelectorAll: () => [],
    },
    localStorage: {
      getItem: (k) => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)),
    },
    setInterval: () => ({ unref() {} }),
    setTimeout: () => ({ unref() {} }),
    Date,
    Math,
    Number,
    String,
    Array,
    Map,
    Set,
    JSON,
    Promise,
    console,
  };
  ctx.window.window = ctx.window;
  vm.runInNewContext(script, ctx);
  return { elements, runs, triggerLayer: (name) => layerCb && layerCb(name) };
}

test("vendor/hotbar-manifest.json keeps F4 AitherOne and F10 Dreams parity, and applyManifest syncs by slot id", async () => {
  const manifestPath = path.join(__dirname, "..", "vendor", "hotbar-manifest.json");
  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  const apps2 = manifest.layers?.apps_2 || [];
  assert.equal(apps2.length, 10, "apps_2 must define 10 slots");
  assert.equal(apps2[3].id, "slot_aitherone", "apps_2[3] (F4) must be slot_aitherone");
  assert.equal(apps2[3].label, "AitherOne", "apps_2[3] (F4) label must be AitherOne");
  assert.equal(apps2[9].id, "slot_dreams", "apps_2[9] (F10) must be slot_dreams");
  assert.equal(apps2[9].label, "Dreams", "apps_2[9] (F10) label must be Dreams");

  const { html } = extractInlineScript(path.join(__dirname, "encasing-shell-hotbar.html"));
  assert.ok(!html.includes("targetArr[i]"), "syncLayer must match by slot id, not positional targetArr[i]");

  // Even if manifest apps_2 items arrive in reversed order, syncLayer must match by id without swapping F4/F10
  const reversedManifest = {
    ...manifest,
    layers: {
      ...manifest.layers,
      apps_2: [...apps2].reverse(),
    },
  };
  const harness = runHotbarScript(reversedManifest);
  await new Promise((r) => setImmediate(r));
  harness.triggerLayer("apps2");
  const labels = harness.elements.get("slots").children.map((c) => {
    const m = c.innerHTML.match(/<span class="lb">([^<]+)<\/span>/);
    return m ? m[1] : "";
  });
  assert.equal(labels[3], "AitherOne", "F4 on SMART 2/2 must remain AitherOne after id-based manifest sync");
  assert.equal(labels[9], "Dreams", "F10 on SMART 2/2 must remain Dreams after id-based manifest sync");
});

test("zero dead talk.toggle remains across hotbar, left rail, right drawer, and radial constellation", () => {
  for (const file of [
    "encasing-shell-hotbar.html",
    "encasing-shell-left.html",
    "encasing-shell-right.html",
    "radial-constellation.html",
  ]) {
    const src = fs.readFileSync(path.join(__dirname, file), "utf8");
    assert.equal(src.includes("talk.toggle"), false, `${file} must not emit dead talk.toggle`);
  }
});

test("hotbar command contracts, 6-PILLARS + CREW 2/2 banks, and dynamic ROWS.findIndex layer navigation work", () => {
  const { html } = extractInlineScript(path.join(__dirname, "encasing-shell-hotbar.html"));

  // Required command contracts across wings & banks
  assert.ok(html.includes('lb: "FlameGraph", cmd: "app.flamegraph"'), "SKL·CODE FlameGraph must emit app.flamegraph");
  assert.ok(html.includes('lb: "WarmKV", cmd: "brain.warm_kv"'), "WarmKV must emit brain.warm_kv");
  assert.ok(html.includes('lb: "Compact", cmd: "brain.compact"'), "Compact must emit brain.compact");
  assert.ok(html.includes('lb: "ReadCard", cmd: "read.aloud"'), "SKL·WEB ReadCard must emit read.aloud");
  assert.ok(html.includes('lb: "Talk", cmd: "voice.talk"'), "SKL·MEDIA Talk must emit voice.talk");
  assert.ok(html.includes('lb: "Council",   cmd: "app.cmdctr"') && html.includes('lb: "Council", cmd: "app.cmdctr"'), "Council slots must emit app.cmdctr");
  assert.ok(html.includes('lb: "AitherChat", cmd: "chat.open"'), "SMART 2/2 AitherChat must emit chat.open");
  assert.ok(html.includes('lb: "ScreenAI", cmd: "orb.ask-screen"'), "SKL·WEB ScreenAI must emit orb.ask-screen");
  assert.ok(html.includes('lb: "SkillHub", cmd: "app.skills"'), "SKL·WEB SkillHub must emit app.skills");
  assert.ok(html.includes('lb: "Strata",     cmd: "app.strata"') && html.includes('lb: "Strata",    cmd: "app.strata"'), "Strata slots must emit app.strata");
  assert.ok(html.includes('lb: "Aither", cmd: "app.cmdctr"'), "SPIRIT 1/2 Aither must emit app.cmdctr");

  // Dynamic category/layer resolution (no hardcoded setIdx(0/2/5/6/7))
  assert.equal(/setIdx\([02567]\s*,\s*true\)/.test(html), false, "onHotbarLayer must not hardcode row indices");
  assert.ok(html.includes("ROWS.findIndex"), "onHotbarLayer must resolve banks dynamically via ROWS.findIndex");

  // Runtime layer switching for all banks including 6-PILLARS and CREW 2/2
  const h = runHotbarScript();
  const expectLayer = (layer, expectedLabel) => {
    h.triggerLayer(layer);
    assert.equal(h.elements.get("rowLbl").textContent, expectedLabel, `layer '${layer}' should select '${expectedLabel}'`);
  };
  expectLayer("apps", "SMART 1/2");
  expectLayer("apps2", "SMART 2/2");
  expectLayer("skills", "SKL·WEB 1/3");
  expectLayer("input", "INPUT 1/2");
  expectLayer("nav", "NAV 2/2");
  expectLayer("brain", "6-PILLARS");
  expectLayer("spirits", "SPIRIT 1/2");
  expectLayer("crew", "CREW 2/2");

  // Verify CREW 2/2 slots include Athena, Apollo, Chaos, Prometheus, Genesis, Scribe
  const crewLabels = h.elements.get("slots").children.map((c) => {
    const m = c.innerHTML.match(/<span class="lb">([^<]+)<\/span>/);
    return m ? m[1] : "";
  });
  for (const name of ["Athena", "Apollo", "Chaos", "Prometheus", "Genesis", "Scribe"]) {
    assert.ok(crewLabels.includes(name), `CREW 2/2 must include ${name}`);
  }
});

test("encasing-shell-left, encasing-shell-right, and radial-constellation route commands and chat/messenger tabs cleanly", () => {
  const leftSrc = fs.readFileSync(path.join(__dirname, "encasing-shell-left.html"), "utf8");
  assert.ok(leftSrc.includes('data-cmd="read.aloud"'), "encasing-shell-left Read button must emit read.aloud");
  assert.ok(leftSrc.includes("av-portrait") && !leftSrc.includes("<iframe"), "encasing-shell-left must render portrait img without file:// iframe");

  const { html: rightSrc, script: rightScript } = extractInlineScript(path.join(__dirname, "encasing-shell-right.html"));
  assert.ok(rightSrc.includes('["Aither", "Prime Orchestrator", "#6EA8FE", "app.cmdctr"]'));
  assert.ok(rightSrc.includes('["Demiurge", "Code Forge & Builds", "#9096A2", "spirit.demiurge"]'));
  assert.ok(rightSrc.includes('["Lyra", "Deep Research", "#38BDF8", "spirit.lyra"]'));
  assert.ok(rightSrc.includes('["Saga", "Worlds & Story", "#FACC15", "spirit.saga"]'));

  // Behavioral check for chat -> connect tab (#chatInput) and messenger -> relay tab (#relayInput)
  let tabCb = null;
  let focused;
  let relayFocused;
  const connectTab = { dataset: { tab: "connect" }, classList: { _on: false, toggle(_c, v) { this._on = v; } }, addEventListener() {} };
  const spiritsTab = { dataset: { tab: "spirits" }, classList: { _on: false, toggle(_c, v) { this._on = v; } }, addEventListener() {} };
  const relayTab = { dataset: { tab: "relay" }, classList: { _on: false, toggle(_c, v) { this._on = v; } }, addEventListener() {} };
  const connectPane = { id: "pane-connect", classList: { _on: false, toggle(_c, v) { this._on = v; } }, appendChild() {} };
  const spiritsPane = { id: "pane-spirits", classList: { _on: false, toggle(_c, v) { this._on = v; } }, appendChild() {} };
  const relayPane = { id: "pane-relay", classList: { _on: false, toggle(_c, v) { this._on = v; } }, appendChild() {} };
  const chatInput = { value: "", focus() { focused = true; }, addEventListener() {} };
  const relayInput = { value: "", focus() { relayFocused = true; }, addEventListener() {} };
  const dummy = { value: "", textContent: "", innerHTML: "", checked: false, classList: { toggle() {}, add() {}, remove() {} }, appendChild() {}, addEventListener() {} };
  const byId = {
    "pane-connect": connectPane,
    "pane-spirits": spiritsPane,
    "pane-relay": relayPane,
    chatInput,
    relayInput,
    thread: dummy,
    speakChk: dummy,
    notesBox: dummy,
  };
  vm.runInNewContext(rightScript, {
    window: {
      aitherShell: {
        onTab: (cb) => { tabCb = cb; },
        relayRequest: async () => ({ ok: true, buddies: [], messages: [] }),
      },
      addEventListener() {},
    },
    document: {
      querySelectorAll: (sel) => (sel === ".tab" ? [connectTab, spiritsTab, relayTab] : sel === ".pane" ? [connectPane, spiritsPane, relayPane] : []),
      getElementById: (id) => byId[id] || dummy,
      createElement: () => ({ ...dummy }),
    },
    setTimeout: (fn) => { fn(); return 0; },
    clearTimeout: () => {},
    setInterval: () => ({ unref() {} }),
  });
  tabCb("spirits");
  assert.equal(spiritsTab.classList._on, true);
  assert.equal(connectTab.classList._on, false);
  focused = false;
  tabCb("chat");
  assert.equal(connectTab.classList._on, true);
  assert.equal(connectPane.classList._on, true);
  assert.equal(focused, true, "chat tab alias must focus #chatInput");
  relayFocused = false;
  tabCb("messenger");
  assert.equal(relayTab.classList._on, true);
  assert.equal(relayPane.classList._on, true);
  assert.equal(relayFocused, true, "messenger tab alias must route to relay tab and focus #relayInput");

  const radialSrc = fs.readFileSync(path.join(__dirname, "radial-constellation.html"), "utf8");
  assert.ok(radialSrc.includes('id: "aither", name: "Aither", role: "Prime Orchestrator", color: [110, 168, 254], cmd: "app.cmdctr"'));
  assert.ok(radialSrc.includes('label: "Talk Now", hint: "Mic Toggle", icon: "◉", cmd: "voice.talk"'));
});
