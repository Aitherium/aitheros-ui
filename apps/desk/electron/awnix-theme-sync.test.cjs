"use strict";

const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");

const {
  DEFAULT_THEME,
  normalizeThemePayload,
  toAwnixLiveTheme,
  isLinuxZenLayout,
  findLinuxBinary,
  createEncasingShell,
} = require("./encasing-shell.cjs");

function createFakeElectronHarness() {
  const handles = new Map();
  const windows = [];

  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.destroyed = false;
      this.visible = opts.show !== false;
      this.sent = [];
      this.webContents = {
        isLoading: () => false,
        once: (ev, cb) => { if (ev === "did-finish-load") cb(); },
        send: (ch, payload) => this.sent.push([ch, payload]),
      };
      windows.push(this);
    }
    setAlwaysOnTop() {}
    loadFile() {}
    setBounds() {}
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible; }
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    focus() {}
    close() { this.destroyed = true; this.emit("closed"); }
  }

  const electron = {
    BrowserWindow: FakeBrowserWindow,
    ipcMain: {
      on() {},
      handle(channel, fn) { handles.set(channel, fn); },
    },
    screen: {
      getCursorScreenPoint: () => ({ x: 960, y: 540 }),
      getPrimaryDisplay: () => ({
        bounds: { x: 0, y: 0, width: 1920, height: 1080 },
        workArea: { x: 0, y: 0, width: 1920, height: 1040 },
      }),
      getDisplayNearestPoint: () => ({
        bounds: { x: 0, y: 0, width: 1920, height: 1080 },
        workArea: { x: 0, y: 0, width: 1920, height: 1040 },
      }),
    },
    shell: { openExternal() {} },
  };

  return { electron, handles, windows };
}

test("normalizeThemePayload and toAwnixLiveTheme map all bidirectional DarkGlass keys cleanly", () => {
  const fromAwnix = normalizeThemePayload({
    source: "awnix-theme-studio",
    preset: "tokyo-night",
    bg_deep: "#16161e",
    bg_base: "#1a1b26",
    bg_surface: "#24283b",
    bg_elevated: "#2f3549",
    fg: "#c0caf5",
    fg_dim: "#a9b1d6",
    muted: "#565f89",
    border: "#3b4261",
    accent: "#7aa2f7",
    accent_alt: "#bb9af7",
  });

  assert.equal(fromAwnix.accent_primary, "#7aa2f7");
  assert.equal(fromAwnix.accent_secondary, "#bb9af7");
  assert.equal(fromAwnix.accent, "#7aa2f7");
  assert.equal(fromAwnix.accent_alt, "#bb9af7");
  assert.equal(fromAwnix.bg_deep, "#16161e");
  assert.equal(fromAwnix.bg_base, "#1a1b26");
  assert.equal(fromAwnix.bg_surface, "#24283b");
  assert.equal(fromAwnix.bg_elevated, "#2f3549");
  assert.equal(fromAwnix.fg, "#c0caf5");
  assert.equal(fromAwnix.fg_dim, "#a9b1d6");
  assert.equal(fromAwnix.muted, "#565f89");
  assert.equal(fromAwnix.border, "#3b4261");

  // Partial desk update with only accent_primary overrides prior accent too
  const patched = normalizeThemePayload({ accent_primary: "#F472B6", accent_secondary: "#C084FC" }, fromAwnix);
  assert.equal(patched.accent_primary, "#F472B6");
  assert.equal(patched.accent, "#F472B6");
  assert.equal(patched.accent_secondary, "#C084FC");
  assert.equal(patched.accent_alt, "#C084FC");

  const live = toAwnixLiveTheme(patched, { source: "desk", updatedAt: 1796650000 });
  assert.equal(live.source, "desk");
  assert.equal(live.accent, "#F472B6");
  assert.equal(live.accent_alt, "#C084FC");
  assert.equal(live.accent_primary, "#F472B6");
  assert.equal(live.accent_secondary, "#C084FC");
  assert.equal(live.bg_deep, "#16161e");
  assert.equal(live.border, "#3b4261");
});

test("Linux loadSavedTheme prefers newest darkglass-live.json and theme-set mirrors atomically with source='desk'", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-theme-load-"));
  const statePath = path.join(tmpDir, "shell-state.json");
  const themePath = path.join(tmpDir, ".aither", "darkglass-theme.json");
  const liveThemePath = path.join(tmpDir, ".config", "awnix", "theme", "darkglass-live.json");

  let sh;
  try {
    fs.mkdirSync(path.dirname(themePath), { recursive: true });
    fs.mkdirSync(path.dirname(liveThemePath), { recursive: true });

    fs.writeFileSync(themePath, JSON.stringify({
      updated_at: 1000,
      bg_base: "#090b10",
      accent_primary: "#00E5FF",
      accent_secondary: "#8B5CF6",
    }), "utf8");

    // Newer live theme written in Python seconds timestamp (2000s > 1000s)
    fs.writeFileSync(liveThemePath, JSON.stringify({
      updated_at: 2000,
      source: "awnix-theme-studio",
      preset: "emerald-noir",
      bg_deep: "#040d0a",
      bg_base: "#081713",
      bg_surface: "#122b24",
      bg_elevated: "#1c4036",
      fg: "#e8fff7",
      fg_dim: "#bce6d7",
      muted: "#78a698",
      border: "#1e4d3f",
      accent: "#10b981",
      accent_alt: "#06b6d4",
    }), "utf8");

    const { electron, handles } = createFakeElectronHarness();
    sh = createEncasingShell({
      electron,
      platform: "linux",
      statePath,
      themePath,
      liveThemePath,
      watchDebounceMs: 30,
    });
    sh.openTenantShell();

    const loaded = await handles.get("aither-shell:theme-get")();
    assert.equal(loaded.accent_primary, "#10b981");
    assert.equal(loaded.accent_secondary, "#06b6d4");
    assert.equal(loaded.bg_base, "#081713");
    assert.equal(loaded.fg, "#e8fff7");

    // theme-set from Desk writes both files with source: "desk"
    const updated = await handles.get("aither-shell:theme-set")(null, {
      accent_primary: "#FACC15",
      accent_secondary: "#F59E0B",
      bg_base: "#0c0a07",
    });
    assert.equal(updated.accent, "#FACC15");
    assert.equal(updated.accent_alt, "#F59E0B");

    const diskDesk = JSON.parse(fs.readFileSync(themePath, "utf8"));
    const diskLive = JSON.parse(fs.readFileSync(liveThemePath, "utf8"));
    assert.equal(diskDesk.accent_primary, "#FACC15");
    assert.equal(diskLive.source, "desk");
    assert.equal(diskLive.accent, "#FACC15");
    assert.equal(diskLive.accent_alt, "#F59E0B");
    assert.equal(diskLive.bg_base, "#0c0a07");
  } finally {
    if (sh) await sh.shutdown();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("Linux fs.watch handles missing parent dir, suppresses source='desk' loops, and broadcasts external atomic updates", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-theme-watch-"));
  const statePath = path.join(tmpDir, "shell-state.json");
  const themePath = path.join(tmpDir, ".aither", "darkglass-theme.json");
  const liveThemePath = path.join(tmpDir, ".config", "awnix", "theme", "darkglass-live.json");

  let sh;
  try {
    const broadcasts = [];
    const { electron, windows } = createFakeElectronHarness();
    sh = createEncasingShell({
      electron,
      platform: "linux",
      statePath,
      themePath,
      liveThemePath,
      watchDebounceMs: 35,
      onThemeChange: (palette) => broadcasts.push(palette),
    });

    // Parent dir ~/.config/awnix/theme does not exist yet — must not throw
    assert.equal(fs.existsSync(path.dirname(liveThemePath)), false);
    sh.openTenantShell(); // wires IPC & watcher + opens a Desk surface window
    const win = windows[0];
    assert.ok(win);

    // 1. Write a source === "desk" update into liveThemePath -> must be ignored (no loop!)
    fs.mkdirSync(path.dirname(liveThemePath), { recursive: true });
    const tmpSelf = `${liveThemePath}.tmp-self`;
    fs.writeFileSync(tmpSelf, JSON.stringify({
      updated_at: Date.now() / 1000,
      source: "desk",
      accent: "#112233",
      accent_alt: "#445566",
    }), "utf8");
    fs.renameSync(tmpSelf, liveThemePath);

    await new Promise((r) => setTimeout(r, 150));
    assert.equal(broadcasts.length, 0, "source === 'desk' must be suppressed to avoid watch loops");
    assert.equal(sh.getTheme().accent_primary, DEFAULT_THEME.accent_primary);

    // 2. Atomic rename write from awnix-theme-studio -> must update themePath, currentTheme, and broadcast
    const tmpStudio = `${liveThemePath}.tmp-studio`;
    fs.writeFileSync(tmpStudio, JSON.stringify({
      updated_at: Date.now() / 1000,
      source: "awnix-theme-studio",
      preset: "midnight-violet",
      bg_deep: "#090612",
      bg_base: "#110b21",
      bg_surface: "#22183d",
      bg_elevated: "#322456",
      fg: "#f3eeff",
      fg_dim: "#d5c8f0",
      muted: "#9384b8",
      border: "#3f2e6b",
      accent: "#a855f7",
      accent_alt: "#ec4899",
    }), "utf8");
    fs.renameSync(tmpStudio, liveThemePath);

    // Wait for 35ms debounce + filesystem event delivery (macOS FSEvents can lag under CI load)
    for (let i = 0; i < 80 && broadcasts.length === 0; i += 1) {
      await new Promise((r) => setTimeout(r, 30));
    }
    assert.equal(broadcasts.length >= 1, true, "external darkglass-live.json update must broadcast live");
    const latest = broadcasts[broadcasts.length - 1];
    assert.equal(latest.accent_primary, "#a855f7");
    assert.equal(latest.accent_secondary, "#ec4899");
    assert.equal(latest.bg_base, "#110b21");
    assert.equal(sh.getTheme().accent_primary, "#a855f7");

    const persistedDesk = JSON.parse(fs.readFileSync(themePath, "utf8"));
    assert.equal(persistedDesk.accent_primary, "#a855f7");
    assert.equal(persistedDesk.accent_secondary, "#ec4899");

    const themeMsgs = win.sent.filter(([ch]) => ch === "aither-shell:theme");
    assert.ok(themeMsgs.length >= 1, "running Desk BrowserWindow received aither-shell:theme");
    assert.equal(themeMsgs[themeMsgs.length - 1][1].accent_primary, "#a855f7");
  } finally {
    if (sh) await sh.shutdown();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("zen/minimal layout detection, binary lookup, and main.cjs Linux tray actions", () => {
  assert.equal(isLinuxZenLayout({ layout_mode: "zen", modules: { left_rail: true } }), true);
  assert.equal(isLinuxZenLayout({ layout_mode: "minimal", modules: { left_rail: true } }), true);
  assert.equal(isLinuxZenLayout({ layout_mode: "command", modules: { left_rail: false } }), false);
  assert.equal(isLinuxZenLayout({ layout_mode: "desktop", modules: { left_rail: false } }), false);
  assert.equal(isLinuxZenLayout({ modules: { left_rail: false, bottom_dock: false, mmo_hotbar: false } }), true);
  assert.equal(isLinuxZenLayout({ modules: { left_rail: true, bottom_dock: true, mmo_hotbar: true } }), false);

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-bin-"));
  try {
    const localBinDir = path.join(tmpDir, ".local", "bin");
    const pathBinDir = path.join(tmpDir, "opt", "bin");
    fs.mkdirSync(localBinDir, { recursive: true });
    fs.mkdirSync(pathBinDir, { recursive: true });
    const ccPath = path.join(localBinDir, "awnix-control-center");
    const tsPath = path.join(pathBinDir, "awnix-theme-studio");
    fs.writeFileSync(ccPath, "#!/bin/sh\n", "utf8");
    fs.writeFileSync(tsPath, "#!/bin/sh\n", "utf8");

    assert.equal(findLinuxBinary("awnix-control-center", { homeDir: tmpDir, pathEnv: pathBinDir }), ccPath);
    assert.equal(findLinuxBinary("awnix-theme-studio", { homeDir: tmpDir, pathEnv: pathBinDir }), tsPath);
    assert.equal(findLinuxBinary("missing-bin", { homeDir: tmpDir, pathEnv: pathBinDir }), "");
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }

  const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(mainSrc, /cfg\.layout_mode === "minimal" \|\| cfg\.layout_mode === "zen"/);
  assert.match(mainSrc, /Zen Mode.*Super\+Shift\+A/);
  assert.match(mainSrc, /awnix-control-center/);
  assert.match(mainSrc, /awnix-theme-studio/);
});
