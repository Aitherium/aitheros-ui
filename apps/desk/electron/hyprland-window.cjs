"use strict";

const { execFile } = require("node:child_process");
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

async function runHyprctlJson(command) {
  const { stdout } = await execFileAsync("hyprctl", ["-j", command], {
    timeout: 2000,
    maxBuffer: 2 * 1024 * 1024,
  });
  return JSON.parse(stdout);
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
  getHyprlandWindowPlacement,
  logicalMonitorRect,
  snapScale,
};
