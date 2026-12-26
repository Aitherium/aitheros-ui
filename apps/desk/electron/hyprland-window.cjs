"use strict";

const { execFile } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");
const { promisify } = require("node:util");

const execFileAsync = promisify(execFile);
const WINDOW_CLASS = "desk";
const WINDOW_CLASSES = new Set(["desk", "aitheros"]);
const AVATAR_WINDOW_TITLES = new Set(["aither", "aitheros"]);
const MUTED_WORKSPACE = "special:desk-nudge-muted";
const RATIONAL_SCALES = [
  [4, 3],
  [5, 3],
  [5, 4],
  [3, 2],
  [7, 4],
];

function snapScale(scale) {
  const sc = Number(scale);
  if (!Number.isFinite(sc) || sc <= 0) return 1;
  for (const [num, den] of RATIONAL_SCALES) {
    if (Math.abs(sc - num / den) < 0.006) return num / den;
  }
  return sc;
}

function logicalMonitorRect(monitor) {
  const scale = snapScale(monitor?.scale ?? 1);
  const transform = Number(monitor?.transform ?? 0);
  const rotated = Number.isFinite(transform) && Math.abs(transform) % 2 === 1;
  const rawW = rotated ? Number(monitor?.height) : Number(monitor?.width);
  const rawH = rotated ? Number(monitor?.width) : Number(monitor?.height);
  const width = Math.max(320, Math.round((Number.isFinite(rawW) && rawW > 0 ? rawW : 1920) / scale));
  const height = Math.max(240, Math.round((Number.isFinite(rawH) && rawH > 0 ? rawH : 1080) / scale));
  const [reservedLeft = 0, reservedTop = 0, reservedRight = 0, reservedBottom = 0] =
    Array.isArray(monitor?.reserved) ? monitor.reserved : [];
  const x = Number.isFinite(Number(monitor?.x)) ? Number(monitor.x) : 0;
  const y = Number.isFinite(Number(monitor?.y)) ? Number(monitor.y) : 0;
  const workLeft = x + Number(reservedLeft || 0);
  const workTop = y + Number(reservedTop || 0);
  const workWidth = Math.max(1, width - Number(reservedLeft || 0) - Number(reservedRight || 0));
  const workHeight = Math.max(1, height - Number(reservedTop || 0) - Number(reservedBottom || 0));
  return { x, y, width, height, scale, workLeft, workTop, workWidth, workHeight };
}

function isDeskClient(client) {
  const cls = String(client?.class || "").trim().toLowerCase();
  const initCls = String(client?.initialClass || "").trim().toLowerCase();
  return WINDOW_CLASSES.has(cls) || WINDOW_CLASSES.has(initCls);
}

function isAvatarTitle(client) {
  const title = String(client?.title || "").trim().toLowerCase();
  const initTitle = String(client?.initialTitle || "").trim().toLowerCase();
  return AVATAR_WINDOW_TITLES.has(title) || AVATAR_WINDOW_TITLES.has(initTitle);
}

function findHyprlandClient(clients, pid) {
  const matches = (Array.isArray(clients) ? clients : []).filter(
    (client) => Number(client?.pid) === Number(pid) && isDeskClient(client),
  );
  if (matches.length <= 1) return matches[0];
  return (
    matches.find((client) => isAvatarTitle(client)) ||
    matches.find((client) => Boolean(client?.floating)) ||
    matches[0]
  );
}

function clampPositionToMonitor(monitor, position, width, height) {
  const rect = logicalMonitorRect(monitor);
  const maxX = Math.max(rect.workLeft, rect.workLeft + rect.workWidth - width);
  const maxY = Math.max(rect.workTop, rect.workTop + rect.workHeight - height);
  const rawX = Number(position?.x);
  const rawY = Number(position?.y);
  const clampedX = Number.isFinite(rawX)
    ? Math.max(rect.workLeft, Math.min(maxX, rawX))
    : maxX;
  const clampedY = Number.isFinite(rawY)
    ? Math.max(rect.workTop, Math.min(maxY, rawY))
    : maxY;
  return {
    x: Math.round(clampedX),
    y: Math.round(clampedY),
  };
}

function calculateWindowPosition(monitor, width, height, margin = 24) {
  const rect = logicalMonitorRect(monitor);
  return clampPositionToMonitor(
    monitor,
    {
      x: rect.workLeft + rect.workWidth - width - margin,
      y: rect.workTop + rect.workHeight - height - margin,
    },
    width,
    height,
  );
}

function buildLuaCommands(
  client,
  monitor,
  width,
  height,
  margin = 24,
  { position = null, reposition = true, activeWorkspace = null } = {},
) {
  const window = `address:${client.address}`;
  const targetPosition = position
    ? clampPositionToMonitor(monitor, position, width, height)
    : calculateWindowPosition(monitor, width, height, margin);
  const commands = [];

  if (String(client?.workspace?.name || "") === MUTED_WORKSPACE && activeWorkspace) {
    commands.push(
      `hl.dsp.window.move_to_workspace_silent({ workspace = "${activeWorkspace}", window = "${window}" })`,
    );
  }
  if (!client.floating) {
    commands.push(`hl.dsp.window.float({ action = "on", window = "${window}" })`);
  }
  if (client.size?.[0] !== width || client.size?.[1] !== height) {
    commands.push(
      `hl.dsp.window.resize({ x = ${width}, y = ${height}, relative = false, window = "${window}" })`,
    );
  }
  if (reposition) {
    commands.push(
      `hl.dsp.window.move({ x = ${targetPosition.x}, y = ${targetPosition.y}, relative = false, window = "${window}" })`,
    );
  }
  if (!client.pinned) {
    commands.push(`hl.dsp.window.pin({ action = "on", window = "${window}" })`);
  }
  commands.push(
    `hl.dsp.window.alter_zorder({ mode = "top", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "no_blur", value = "1", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "no_shadow", value = "1", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "no_dim", value = "1", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "decorate", value = "0", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "border_size", value = "0", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "rounding", value = "0", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "opacity", value = "1", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "opacity_inactive", value = "1", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "opacity_fullscreen", value = "1", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "opacity_override", value = "1", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "opacity_inactive_override", value = "1", window = "${window}" })`,
    `hl.dsp.window.set_prop({ prop = "opacity_fullscreen_override", value = "1", window = "${window}" })`,
  );

  return commands;
}

function resolveHyprlandSocketPath() {
  if (process.platform !== "linux") return null;
  const rtDir = process.env.XDG_RUNTIME_DIR || (typeof process.getuid === "function" ? `/run/user/${process.getuid()}` : "");
  if (!rtDir) return null;
  const sig = process.env.HYPRLAND_INSTANCE_SIGNATURE || "";
  if (sig) {
    const direct = path.join(rtDir, "hypr", sig, ".socket.sock");
    if (fs.existsSync(direct)) return direct;
  }
  try {
    const hyprDir = path.join(rtDir, "hypr");
    const entries = fs.readdirSync(hyprDir);
    for (const entry of entries) {
      const cand = path.join(hyprDir, entry, ".socket.sock");
      if (fs.existsSync(cand)) return cand;
    }
  } catch { /* no hyprland socket */ }
  return null;
}

function isHyprlandSession() {
  return Boolean(resolveHyprlandSocketPath());
}

function hyprSocketRequest(payload, timeoutMs = 450) {
  const sockPath = resolveHyprlandSocketPath();
  if (!sockPath) return Promise.resolve(null);
  return new Promise((resolve) => {
    let settled = false;
    let buf = "";
    const done = (val) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(val);
    };
    const sock = net.createConnection(sockPath, () => {
      try { sock.write(String(payload || "")); } catch { done(null); }
    });
    const timer = setTimeout(() => {
      try { sock.destroy(); } catch { /* ignore */ }
      done(null);
    }, timeoutMs);
    if (timer.unref) timer.unref();
    sock.setEncoding("utf8");
    sock.on("data", (chunk) => { buf += chunk; });
    sock.on("end", () => done(buf));
    sock.on("error", () => done(null));
  });
}

async function runHyprctlJson(command) {
  const sockOut = await hyprSocketRequest(`j/${command}`, 600);
  if (sockOut) {
    try { return JSON.parse(sockOut); } catch { /* fall back to hyprctl */ }
  }
  const { stdout } = await execFileAsync("hyprctl", ["-j", command], {
    timeout: 2000,
    maxBuffer: 2 * 1024 * 1024,
  });
  return JSON.parse(stdout);
}

async function getHyprlandCursorPos() {
  if (process.platform !== "linux") return null;
  let raw = await hyprSocketRequest("cursorpos", 250);
  if (!raw) {
    try {
      const res = await execFileAsync("hyprctl", ["cursorpos"], { timeout: 600 });
      raw = res.stdout;
    } catch {
      return null;
    }
  }
  const parts = String(raw || "").trim().split(",");
  if (parts.length < 2) return null;
  const x = Number(parts[0].trim());
  const y = Number(parts[1].trim());
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  return { x: Math.round(x), y: Math.round(y) };
}

async function getHyprlandMonitors() {
  if (process.platform !== "linux") return [];
  try {
    const mons = await runHyprctlJson("monitors");
    return Array.isArray(mons) ? mons : [];
  } catch {
    return [];
  }
}

async function getHyprlandAvatarClient(pid) {
  if (process.platform !== "linux") return null;
  try {
    const client = findHyprlandClient(await runHyprctlJson("clients"), pid);
    if (!client?.address || !client?.at || !client?.size) return null;
    return {
      address: String(client.address),
      x: Math.round(Number(client.at[0])),
      y: Math.round(Number(client.at[1])),
      width: Math.round(Number(client.size[0])),
      height: Math.round(Number(client.size[1])),
      monitor: Number(client.monitor ?? 0),
      floating: Boolean(client.floating),
      pinned: Boolean(client.pinned),
    };
  } catch {
    return null;
  }
}

async function getHyprlandLeftRailRect() {
  if (process.platform !== "linux") return null;
  try {
    const layers = await runHyprctlJson("layers");
    if (!layers || typeof layers !== "object") return null;
    for (const monObj of Object.values(layers)) {
      const levels = monObj && monObj.levels;
      if (!levels || typeof levels !== "object") continue;
      for (const arr of Object.values(levels)) {
        if (!Array.isArray(arr)) continue;
        for (const layer of arr) {
          if (layer && String(layer.namespace || "") === "awnix-shell-left") {
            const x = Math.round(Number(layer.x) || 0);
            const y = Math.round(Number(layer.y) || 0);
            const width = Math.round(Number(layer.w) || 0);
            const height = Math.round(Number(layer.h) || 0);
            return { x, y, width, height, expanded: width >= 120 };
          }
        }
      }
    }
    return null;
  } catch {
    return null;
  }
}

async function moveHyprlandWindow(address, x, y) {
  if (process.platform !== "linux" || !address) return false;
  const rx = Math.round(Number(x));
  const ry = Math.round(Number(y));
  if (!Number.isFinite(rx) || !Number.isFinite(ry)) return false;
  const cmd = `dispatch movewindowpixel exact ${rx} ${ry},address:${address}`;
  const out = await hyprSocketRequest(cmd, 300);
  if (out !== null) return true;
  try {
    await execFileAsync("hyprctl", ["dispatch", "movewindowpixel", `exact ${rx} ${ry},address:${address}`], { timeout: 1000 });
    return true;
  } catch {
    return false;
  }
}

async function setHyprlandWindowBounds(address, x, y, width, height) {
  if (process.platform !== "linux" || !address) return false;
  const rx = Math.round(Number(x));
  const ry = Math.round(Number(y));
  const rw = Math.max(80, Math.round(Number(width)));
  const rh = Math.max(80, Math.round(Number(height)));
  if (![rx, ry, rw, rh].every(Number.isFinite)) return false;
  const batch = `[[BATCH]]dispatch resizewindowpixel exact ${rw} ${rh},address:${address};dispatch movewindowpixel exact ${rx} ${ry},address:${address}`;
  const out = await hyprSocketRequest(batch, 350);
  if (out !== null) return true;
  try {
    await execFileAsync("hyprctl", ["--batch", `dispatch resizewindowpixel exact ${rw} ${rh},address:${address} ; dispatch movewindowpixel exact ${rx} ${ry},address:${address}`], { timeout: 1200 });
    return true;
  } catch {
    return false;
  }
}

async function runLegacyCommands(
  client,
  monitor,
  width,
  height,
  margin,
  reposition,
  position,
  activeWorkspace = null,
) {
  const window = `address:${client.address}`;
  const targetPosition = position
    ? clampPositionToMonitor(monitor, position, width, height)
    : calculateWindowPosition(monitor, width, height, margin);
  const commands = [];
  if (String(client?.workspace?.name || "") === MUTED_WORKSPACE && activeWorkspace) {
    commands.push(["dispatch", "movetoworkspacesilent", `${activeWorkspace},${window}`]);
  }
  commands.push(
    ["dispatch", "setfloating", window],
    ["dispatch", "resizewindowpixel", `exact ${width} ${height},${window}`],
  );
  if (reposition) {
    commands.push([
      "dispatch",
      "movewindowpixel",
      `exact ${targetPosition.x} ${targetPosition.y},${window}`,
    ]);
  }
  if (!client.pinned) commands.push(["dispatch", "pin", window]);
  commands.push(
    ["dispatch", "alterzorder", `top,${window}`],
    ["setprop", window, "no_blur", "1", "lock"],
    ["setprop", window, "no_shadow", "1", "lock"],
    ["setprop", window, "no_dim", "1", "lock"],
    ["setprop", window, "decorate", "0", "lock"],
    ["setprop", window, "border_size", "0", "lock"],
    ["setprop", window, "rounding", "0", "lock"],
    ["setprop", window, "opacity", "1", "lock"],
    ["setprop", window, "opacity_inactive", "1", "lock"],
    ["setprop", window, "opacity_fullscreen", "1", "lock"],
    ["setprop", window, "opacity_override", "1", "lock"],
    ["setprop", window, "opacity_inactive_override", "1", "lock"],
    ["setprop", window, "opacity_fullscreen_override", "1", "lock"],
  );
  for (const args of commands) {
    await execFileAsync("hyprctl", args, { timeout: 2000 });
  }
}

async function configureHyprlandWindow({
  pid,
  width = 430,
  height = 680,
  margin = 24,
  onDebug = null,
  position = null,
  reposition = true,
} = {}) {
  if (process.platform !== "linux") return false;

  try {
    const [clients, monitors] = await Promise.all([
      runHyprctlJson("clients"),
      runHyprctlJson("monitors"),
    ]);
    const client = findHyprlandClient(clients, pid);
    if (!client) return false;
    const monitor =
      monitors.find((candidate) => Number(candidate.id) === Number(client.monitor)) || monitors[0];
    if (!monitor) return false;

    let activeWorkspace = null;
    if (String(client?.workspace?.name || "") === MUTED_WORKSPACE) {
      try {
        const aw = await runHyprctlJson("activeworkspace");
        activeWorkspace = String(aw?.id || "1");
      } catch {
        activeWorkspace = "1";
      }
    }

    const luaCommands = buildLuaCommands(client, monitor, width, height, margin, {
      position,
      reposition,
      activeWorkspace,
    });
    try {
      for (const command of luaCommands) {
        await execFileAsync("hyprctl", ["dispatch", command], { timeout: 2000 });
      }
    } catch (error) {
      onDebug?.("Lua dispatcher unavailable; trying legacy Hyprland commands", error.message);
      await runLegacyCommands(
        client,
        monitor,
        width,
        height,
        margin,
        reposition,
        position,
        activeWorkspace,
      );
    }

    onDebug?.("Hyprland window configured", {
      address: client.address,
      pinned: true,
      floating: true,
      size: [width, height],
    });
    return true;
  } catch (error) {
    onDebug?.("Hyprland window configuration deferred", error.message);
    return false;
  }
}

async function getHyprlandWindowPlacement(pid) {
  if (process.platform !== "linux") return null;
  try {
    const client = findHyprlandClient(await runHyprctlJson("clients"), pid);
    if (!client?.at || !client?.size) return null;
    return {
      x: Number(client.at[0]),
      y: Number(client.at[1]),
      width: Number(client.size[0]),
      height: Number(client.size[1]),
    };
  } catch {
    return null;
  }
}

module.exports = {
  WINDOW_CLASS,
  buildLuaCommands,
  calculateWindowPosition,
  clampPositionToMonitor,
  configureHyprlandWindow,
  findHyprlandClient,
  getHyprlandAvatarClient,
  getHyprlandCursorPos,
  getHyprlandLeftRailRect,
  getHyprlandMonitors,
  getHyprlandWindowPlacement,
  hyprSocketRequest,
  isHyprlandSession,
  logicalMonitorRect,
  moveHyprlandWindow,
  resolveHyprlandSocketPath,
  setHyprlandWindowBounds,
  snapScale,
};
