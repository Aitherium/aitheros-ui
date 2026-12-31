"use strict";

/**
 * background-hibernation.cjs — Electron memory, CPU, Ozone, shutdown & ASAR hygiene.
 *
 * Root-cause fixes from live Linux desktop telemetry (2026-12-31):
 *   1. Hidden/background BrowserWindows kept `backgroundThrottling: false` and ran
 *      continuous WebGL/Canvas frames + high-frequency main-process timers even under
 *      `--background`, burning 1.06-1.31 GiB RSS and ~6.7% continuous CPU.
 *   2. Missing SIGTERM/SIGINT/SIGHUP handlers let Chromium child zygotes/GPU die first
 *      on systemd scope stop or fleet-checkin restart, triggering GPU launch failure
 *      (error_code=1002) -> Chromium IMMEDIATE_CRASH() SIGTRAP coredump.
 *   3. Stale `app.asar.bak*` / `app.asar.pre-*` / `*.asar.tmp` copies accumulated beside
 *      `app.asar` in user-writable `~/.local/share/awdesk/{current,previous}/resources/`.
 *
 * Pure and dependency-injected so every policy decision is unit-tested without Electron.
 */

const fs = require("node:fs");
const path = require("node:path");

const DEFAULT_BG_MAX_HEAP_MB = 512;
const DEFAULT_SHUTDOWN_FORCE_EXIT_MS = 2500;
const STALE_ASAR_RE = /^(?:app\.asar\.(?:bak(?:[.-].*)?|pre-[A-Za-z0-9._-]+)|.+\.asar\.tmp(?:\.\d+)?)$/;
const READONLY_SYSTEM_PREFIXES = ["/opt/", "/usr/", "/Applications/", "/System/"];

/**
 * Pure: choose safe Linux Ozone platform flags while strictly preserving X11
 * transparent click-through (`setIgnoreMouseEvents(true, { forward: true })`)
 * and absolute window positioning when XWayland/DISPLAY is available.
 *
 * @param {{ platform?: string, argv?: string[], env?: Record<string, string|undefined>, needsClickThrough?: boolean }} opts
 * @returns {{ ozonePlatform: string|null, switches: Array<[string, string?]>, reason: string }}
 */
function resolveLinuxOzonePolicy({
  platform = process.platform,
  argv = process.argv,
  env = process.env,
  needsClickThrough = true,
} = {}) {
  if (platform !== "linux") {
    return { ozonePlatform: null, switches: [], reason: "non-linux" };
  }
  const args = Array.isArray(argv) ? argv.map(String) : [];
  const explicitArg = args.find((a) => a.startsWith("--ozone-platform="));
  if (explicitArg) {
    const val = explicitArg.slice("--ozone-platform=".length).trim().toLowerCase();
    return { ozonePlatform: val || null, switches: [], reason: "explicit-argv" };
  }
  const envChoice = String((env && env.AWDESK_OZONE_PLATFORM) || "").trim().toLowerCase();
  if (envChoice === "wayland" || envChoice === "x11" || envChoice === "auto") {
    const switches = [["ozone-platform", envChoice]];
    if (envChoice === "wayland") switches.push(["enable-features", "WaylandWindowDecorations"]);
    return { ozonePlatform: envChoice, switches, reason: "env-override" };
  }
  const hasDisplay = Boolean(env && String(env.DISPLAY || "").trim());
  const hasWayland = Boolean(env && String(env.WAYLAND_DISPLAY || "").trim());
  // Hyprland / WSLg: transparent always-on-top avatar click-through requires XWayland (x11)
  // because Wayland Ozone does not implement forwarded mouse click-through or setBounds(x, y).
  if (needsClickThrough && hasDisplay) {
    return { ozonePlatform: "x11", switches: [["ozone-platform", "x11"]], reason: "click-through-xwayland" };
  }
  if (hasWayland && !hasDisplay) {
    return {
      ozonePlatform: "wayland",
      switches: [["ozone-platform", "wayland"], ["enable-features", "WaylandWindowDecorations"]],
      reason: "pure-wayland",
    };
  }
  if (hasDisplay) {
    return { ozonePlatform: "x11", switches: [["ozone-platform", "x11"]], reason: "x11-display" };
  }
  return { ozonePlatform: null, switches: [], reason: "headless-no-display" };
}

/**
 * Pure: Chromium switches to keep background Electron memory lean without breaking WebGL/GPU.
 */
function backgroundCommandLineSwitches({
  startInBackground = false,
  argv = process.argv,
  env = process.env,
} = {}) {
  const args = Array.isArray(argv) ? argv.map(String) : [];
  const switches = [];
  const hasJsFlags = args.some((a) => a.startsWith("--js-flags="));
  const rawCap = Number(env && env.AWDESK_JS_MAX_HEAP_MB);
  const heapMb = Number.isFinite(rawCap) && rawCap >= 128 && rawCap <= 4096
    ? Math.round(rawCap)
    : (startInBackground ? DEFAULT_BG_MAX_HEAP_MB : 0);
  if (heapMb > 0 && !hasJsFlags) {
    switches.push(["js-flags", `--max-old-space-size=${heapMb}`]);
  }
  return switches;
}

/**
 * Apply dynamic background throttling + renderer hibernation events to a BrowserWindow.
 * Hidden or minimized windows ALWAYS have `backgroundThrottling = true` and receive
 * `desk:hibernation { hidden: true }` so WebGL/RAF loops pause immediately even under
 * XWayland where `document.hidden` can remain false for hidden transparent windows.
 */
function attachWindowHibernation(win, {
  allowUnthrottledVisible = false,
  channel = "desk:event",
  onVisibilityChange = null,
} = {}) {
  if (!win || typeof win.isDestroyed !== "function" || win.isDestroyed()) return () => {};
  let lastHidden = null;

  const isHiddenNow = () => {
    try {
      if (win.isDestroyed()) return true;
      const visible = typeof win.isVisible === "function" ? Boolean(win.isVisible()) : false;
      const minimized = typeof win.isMinimized === "function" ? Boolean(win.isMinimized()) : false;
      return !visible || minimized;
    } catch {
      return true;
    }
  };

  const sync = () => {
    if (win.isDestroyed()) return;
    const hidden = isHiddenNow();
    if (hidden === lastHidden) return;
    lastHidden = hidden;
    const wc = win.webContents;
    if (wc && !(typeof wc.isDestroyed === "function" && wc.isDestroyed())) {
      const shouldThrottle = hidden || !allowUnthrottledVisible;
      try {
        if (typeof wc.setBackgroundThrottling === "function") {
          wc.setBackgroundThrottling(shouldThrottle);
        }
      } catch { /* ignore */ }
      try {
        if (typeof wc.send === "function") {
          wc.send(channel, { type: "hibernation", hidden, throttled: shouldThrottle, at: Date.now() });
        }
      } catch { /* page mid-load */ }
    }
    if (typeof onVisibilityChange === "function") {
      try { onVisibilityChange(!hidden); } catch { /* ignore */ }
    }
  };

  const onDidFinishLoad = () => {
    lastHidden = null;
    sync();
  };

  sync();
  if (typeof win.on === "function") {
    win.on("show", sync);
    win.on("hide", sync);
    win.on("minimize", sync);
    win.on("restore", sync);
  }
  if (win.webContents && typeof win.webContents.on === "function") {
    win.webContents.on("did-finish-load", onDidFinishLoad);
  }

  return () => {
    try {
      if (typeof win.removeListener === "function") {
        win.removeListener("show", sync);
        win.removeListener("hide", sync);
        win.removeListener("minimize", sync);
        win.removeListener("restore", sync);
      }
      if (win.webContents && typeof win.webContents.removeListener === "function") {
        win.webContents.removeListener("did-finish-load", onDidFinishLoad);
      }
    } catch { /* already destroyed */ }
  };
}

/** True iff at least one BrowserWindow is live, visible, and not minimized. */
function hasVisibleWindow(BrowserWindow) {
  if (!BrowserWindow || typeof BrowserWindow.getAllWindows !== "function") return false;
  try {
    return BrowserWindow.getAllWindows().some((w) => {
      if (!w || (typeof w.isDestroyed === "function" && w.isDestroyed())) return false;
      const visible = typeof w.isVisible === "function" && w.isVisible();
      const minimized = typeof w.isMinimized === "function" && w.isMinimized();
      return visible && !minimized;
    });
  } catch {
    return false;
  }
}

/**
 * Pure: should a child/render-process-gone event trigger a respawn/recovery?
 * Never respawn during shutdown or when the OS/systemd killed the process group.
 */
function shouldRecoverGoneProcess({ isQuitting = false, details = null } = {}) {
  if (isQuitting) return false;
  const reason = String((details && details.reason) || "").toLowerCase();
  if (reason === "clean-exit" || reason === "killed" || reason === "integrity-failure") return false;
  return true;
}

/**
 * Install idempotent SIGTERM / SIGINT / SIGHUP handlers so systemd scope stops or
 * fleet-checkin updates shut down Electron cleanly without Chromium attempting GPU
 * respawns (error_code=1002) and hitting SIGTRAP coredumps.
 */
function installGracefulSignalShutdown({
  processObj = process,
  app,
  onBeforeShutdown = () => {},
  forceExitMs = DEFAULT_SHUTDOWN_FORCE_EXIT_MS,
  signals = ["SIGTERM", "SIGINT", "SIGHUP"],
  setTimeoutImpl = setTimeout,
  clearTimeoutImpl = clearTimeout,
  log = () => {},
} = {}) {
  let triggered = false;
  let forceTimer = null;
  const handlers = new Map();

  const trigger = (signal) => {
    if (triggered) return;
    triggered = true;
    log(`graceful shutdown on ${signal}`);
    try { onBeforeShutdown(signal); } catch (err) { log(`shutdown hook error: ${err && err.message || err}`); }
    try {
      if (app && typeof app.quit === "function") app.quit();
    } catch {
      try { if (app && typeof app.exit === "function") app.exit(0); } catch { /* ignore */ }
    }
    if (forceExitMs > 0) {
      forceTimer = setTimeoutImpl(() => {
        forceTimer = null;
        try {
          if (app && typeof app.exit === "function") app.exit(0);
          else if (processObj && typeof processObj.exit === "function") processObj.exit(0);
        } catch { /* ignore */ }
      }, forceExitMs);
      if (forceTimer && typeof forceTimer.unref === "function") forceTimer.unref();
    }
  };

  for (const sig of signals) {
    const fn = () => trigger(sig);
    handlers.set(sig, fn);
    try { processObj.on(sig, fn); } catch { /* unsupported signal on platform */ }
  }

  return {
    trigger,
    isTriggered: () => triggered,
    dispose: () => {
      if (forceTimer) {
        clearTimeoutImpl(forceTimer);
        forceTimer = null;
      }
      for (const [sig, fn] of handlers.entries()) {
        try { processObj.removeListener(sig, fn); } catch { /* ignore */ }
      }
      handlers.clear();
    },
  };
}

/**
 * Pure predicate: true when a filename is a stale ASAR backup artifact (never `app.asar`
 * or `app.asar.unpacked`).
 */
function isStaleAsarBackupName(filename) {
  const base = path.basename(String(filename || ""));
  if (!base || base === "app.asar" || base === "app.asar.unpacked" || base === "default_app.asar") return false;
  return STALE_ASAR_RE.test(base);
}

/**
 * Safely prune stale `app.asar.bak*`, `app.asar.pre-*`, and `*.asar.tmp` artifacts from
 * user-writable resource directories (never touches read-only system installs or `app.asar`).
 */
function pruneStaleAsarBackups(dirs, { fsImpl = fs, log = () => {} } = {}) {
  const list = Array.isArray(dirs) ? dirs : [dirs];
  const seen = new Set();
  const removed = [];
  const skipped = [];
  let bytesFreed = 0;

  for (const rawDir of list) {
    if (!rawDir || typeof rawDir !== "string") continue;
    const dir = path.resolve(rawDir);
    if (seen.has(dir)) continue;
    seen.add(dir);
    const rawNorm = rawDir.replace(/\\/g, "/");
    const normalized = dir.replace(/\\/g, "/");
    const normNoDrive = normalized.replace(/^[A-Za-z]:/, "");
    if (
      READONLY_SYSTEM_PREFIXES.some(
        (p) => rawNorm.startsWith(p) || normalized.startsWith(p) || normNoDrive.startsWith(p)
      )
    ) {
      skipped.push({ dir, reason: "system-path" });
      continue;
    }
    let entries;
    try {
      entries = fsImpl.readdirSync(dir);
    } catch {
      continue;
    }
    for (const name of entries) {
      if (!isStaleAsarBackupName(name)) continue;
      const full = path.join(dir, name);
      try {
        const st = fsImpl.lstatSync(full);
        if (!st.isFile() && !st.isSymbolicLink()) continue;
        fsImpl.unlinkSync(full);
        removed.push(full);
        bytesFreed += Number(st.size) || 0;
      } catch (err) {
        skipped.push({ file: full, reason: (err && err.code) || "unlink-failed" });
      }
    }
  }
  if (removed.length > 0) {
    log(`pruned ${removed.length} stale ASAR backup(s), freed ${(bytesFreed / (1024 * 1024)).toFixed(1)} MiB`);
  }
  return { removed, bytesFreed, skipped };
}

module.exports = {
  DEFAULT_BG_MAX_HEAP_MB,
  DEFAULT_SHUTDOWN_FORCE_EXIT_MS,
  STALE_ASAR_RE,
  resolveLinuxOzonePolicy,
  backgroundCommandLineSwitches,
  attachWindowHibernation,
  hasVisibleWindow,
  shouldRecoverGoneProcess,
  installGracefulSignalShutdown,
  isStaleAsarBackupName,
  pruneStaleAsarBackups,
};
