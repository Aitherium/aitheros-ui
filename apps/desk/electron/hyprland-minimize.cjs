"use strict";

/**
 * hyprland-minimize.cjs -- Hyprland/XWayland minimize & restore bridge for awdesk windows.
 *
 * Under `--ozone-platform=x11` on Hyprland, calling native Electron `win.minimize()`
 * (or clicking a window's titlebar minimize button) sends X11 `XIconifyWindow`, which
 * unmaps the XWayland surface (`mapped: false`) and makes the window disappear from
 * Hyprland, Waybar's top window strip, `custom/minimized`, and Stage Manager completely.
 *
 * This bridge intercepts `minimize` on Hyprland Linux hosts, prevents X11 iconic limbo,
 * and routes minimize/restore through `~/.local/bin/awnix-window-strip` (`minimize-match`
 * / `restore-match`) so the window parks cleanly in `special:minimized` with its home
 * desktop pinned and visible immediately in Waybar + Stage Manager.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

function defaultStripBin(home = os.homedir()) {
  return path.posix.join(home, ".local", "bin", "awnix-window-strip");
}

function isHyprlandHost({
  platform = process.platform,
  env = process.env,
  existsSync = fs.existsSync,
  readdirSync = fs.readdirSync,
  homedir = os.homedir,
  getuid = typeof process.getuid === "function" ? process.getuid : null,
} = {}) {
  if (platform !== "linux") return false;
  const stripBin = defaultStripBin(homedir());
  if (!existsSync(stripBin)) return false;
  if (env && env.HYPRLAND_INSTANCE_SIGNATURE) return true;
  const rtDir = (env && env.XDG_RUNTIME_DIR) || (getuid ? `/run/user/${getuid()}` : "");
  if (!rtDir) return false;
  const hyprDir = path.posix.join(rtDir, "hypr");
  try {
    if (!existsSync(hyprDir)) return false;
    const entries = readdirSync(hyprDir);
    return Array.isArray(entries) && entries.length > 0;
  } catch {
    return false;
  }
}

function runStripVerb(args, {
  spawnFn = spawn,
  homedir = os.homedir,
  stripBin = null,
} = {}) {
  const bin = stripBin || defaultStripBin(homedir());
  try {
    const child = spawnFn(bin, args, {
      detached: true,
      stdio: "ignore",
      windowsHide: true,
    });
    if (child && typeof child.unref === "function") child.unref();
    return true;
  } catch {
    return false;
  }
}

function minimizeHyprlandWindow({
  matchTitle = "",
  matchClass = "Desk",
  isHyprland = null,
  spawnFn = spawn,
  stripBin = null,
} = {}) {
  const active = typeof isHyprland === "boolean" ? isHyprland : isHyprlandHost();
  if (!active) return false;
  const args = matchTitle
    ? ["minimize-match", String(matchTitle), String(matchClass || "Desk")]
    : ["minimize-active"];
  return runStripVerb(args, { spawnFn, stripBin });
}

function restoreHyprlandWindow({
  matchTitle = "",
  matchClass = "Desk",
  isHyprland = null,
  spawnFn = spawn,
  stripBin = null,
} = {}) {
  const active = typeof isHyprland === "boolean" ? isHyprland : isHyprlandHost();
  if (!active || !matchTitle) return false;
  return runStripVerb(["restore-match", String(matchTitle), String(matchClass || "Desk")], {
    spawnFn,
    stripBin,
  });
}

function installHyprlandMinimizeBridge(win, {
  matchTitle = "",
  matchClass = "Desk",
  isHyprland = null,
  spawnFn = spawn,
  stripBin = null,
  nowFn = Date.now,
  scheduleFn = (fn) => setImmediate(fn),
} = {}) {
  if (!win || typeof win.on !== "function") return false;
  const active = typeof isHyprland === "boolean" ? isHyprland : isHyprlandHost();
  if (!active) return false;

  let lastMinimizeAt = 0;
  win.on("minimize", (event) => {
    if (event && typeof event.preventDefault === "function") {
      try { event.preventDefault(); } catch { /* ignore */ }
    }
    const now = nowFn();
    if (now - lastMinimizeAt < 400) return;
    lastMinimizeAt = now;

    // Immediately unwind X11 iconic state so Hyprland never drops the surface as `mapped: false`.
    scheduleFn(() => {
      try {
        if (!win.isDestroyed() && typeof win.isMinimized === "function" && win.isMinimized()) {
          win.restore();
        }
      } catch { /* ignore */ }
    });

    const title = matchTitle || (typeof win.getTitle === "function" ? String(win.getTitle() || "") : "");
    minimizeHyprlandWindow({
      matchTitle: title,
      matchClass,
      isHyprland: true,
      spawnFn,
      stripBin,
    });
  });
  return true;
}

module.exports = {
  defaultStripBin,
  isHyprlandHost,
  installHyprlandMinimizeBridge,
  minimizeHyprlandWindow,
  restoreHyprlandWindow,
};
