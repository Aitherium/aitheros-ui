"use strict";

/**
 * fleet-power.cjs — Windows Power & Fleet Wake-on-LAN (WoL) parity with Linux awnix-power.
 *
 * - Pure Node UDP port 9 Magic Packet sender (102 bytes: 0xFF * 6 + MAC * 16).
 * - Persistent fleet WoL list in ~/.aither/wol-hosts.json (pre-seeded with awnix0, garg-jason, DESKTOP-EG38V5F).
 * - Local Windows power actions: lock, sleep, hibernate, power settings, and powercfg /a status + local MACs.
 */

const { execFile, spawn } = require("node:child_process");
const dgram = require("node:dgram");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const DEFAULT_BROADCAST = "255.255.255.255";
const DEFAULT_WOL_PORT = 9;

const DEFAULT_WOL_HOSTS = Object.freeze([
  Object.freeze({ name: "awnix0", mac: "9C:BF:0D:02:47:DD", broadcast: DEFAULT_BROADCAST }),
  Object.freeze({ name: "garg-jason", mac: "9C:BF:0D:02:47:DE", broadcast: DEFAULT_BROADCAST }),
  Object.freeze({ name: "DESKTOP-EG38V5F", mac: "A0:AD:9F:87:32:E9", broadcast: DEFAULT_BROADCAST }),
]);

function normalizeMac(raw) {
  const cleaned = String(raw || "").trim().replace(/[:-]/g, "").toUpperCase();
  if (!/^[0-9A-F]{12}$/.test(cleaned)) return null;
  return cleaned.match(/.{2}/g).join(":");
}

function buildMagicPacket(mac) {
  const normalized = normalizeMac(mac);
  if (!normalized) {
    throw new Error(`Invalid MAC address: ${String(mac || "")}`);
  }
  const macBytes = Buffer.from(normalized.replace(/:/g, ""), "hex");
  const packet = Buffer.alloc(102);
  packet.fill(0xff, 0, 6);
  for (let i = 0; i < 16; i += 1) {
    macBytes.copy(packet, 6 + i * 6);
  }
  return packet;
}

function sendMagicPacket(mac, {
  broadcast = DEFAULT_BROADCAST,
  port = DEFAULT_WOL_PORT,
  dgramImpl = dgram,
} = {}) {
  const normalized = normalizeMac(mac);
  if (!normalized) {
    return Promise.reject(new Error(`Invalid MAC address: ${String(mac || "")}`));
  }
  const packet = buildMagicPacket(normalized);
  const targetBroadcast = String(broadcast || DEFAULT_BROADCAST).trim() || DEFAULT_BROADCAST;
  const targetPort = Number(port) > 0 ? Number(port) : DEFAULT_WOL_PORT;

  return new Promise((resolve, reject) => {
    const socket = dgramImpl.createSocket("udp4");
    let settled = false;
    const finish = (err) => {
      if (settled) return;
      settled = true;
      try { socket.close(); } catch { /* ignore */ }
      if (err) reject(err);
      else resolve({
        ok: true,
        mac: normalized,
        broadcast: targetBroadcast,
        port: targetPort,
        bytes: packet.length,
      });
    };

    socket.once("error", finish);
    socket.bind(0, () => {
      try {
        socket.setBroadcast(true);
      } catch (err) {
        finish(err);
        return;
      }
      socket.send(packet, 0, packet.length, targetPort, targetBroadcast, (err) => {
        finish(err || null);
      });
    });
  });
}

function wolHostsPath(homeDir = os.homedir()) {
  return path.join(homeDir, ".aither", "wol-hosts.json");
}

function normalizeHostEntry(entry, fallbackName = "") {
  if (!entry) return null;
  if (typeof entry === "string") {
    const mac = normalizeMac(entry);
    if (!mac || !fallbackName) return null;
    return { name: String(fallbackName).trim(), mac, broadcast: DEFAULT_BROADCAST };
  }
  if (typeof entry === "object") {
    const name = String(entry.name || fallbackName || "").trim();
    const mac = normalizeMac(entry.mac);
    if (!name || !mac) return null;
    const broadcast = String(entry.broadcast || DEFAULT_BROADCAST).trim() || DEFAULT_BROADCAST;
    return { name, mac, broadcast };
  }
  return null;
}

function mergeWithDefaultHosts(entries) {
  const byLowerName = new Map();
  const order = [];
  const add = (item) => {
    if (!item) return;
    const key = item.name.toLowerCase();
    if (!byLowerName.has(key)) order.push(key);
    byLowerName.set(key, item);
  };
  for (const def of DEFAULT_WOL_HOSTS) add({ ...def });
  for (const item of entries) add(item);
  return order.map((key) => byLowerName.get(key));
}

function saveWolHosts(hosts, { homeDir = os.homedir(), fsImpl = fs } = {}) {
  const filePath = wolHostsPath(homeDir);
  const normalized = [];
  for (const item of Array.isArray(hosts) ? hosts : []) {
    const entry = normalizeHostEntry(item);
    if (entry) normalized.push(entry);
  }
  fsImpl.mkdirSync(path.dirname(filePath), { recursive: true });
  fsImpl.writeFileSync(filePath, JSON.stringify(normalized, null, 2) + "\n", "utf8");
  return normalized;
}

function loadWolHosts({ homeDir = os.homedir(), fsImpl = fs } = {}) {
  const filePath = wolHostsPath(homeDir);
  let parsed = null;
  let existed = false;
  try {
    if (fsImpl.existsSync(filePath)) {
      existed = true;
      parsed = JSON.parse(fsImpl.readFileSync(filePath, "utf8"));
    }
  } catch {
    parsed = null;
  }

  const loaded = [];
  if (Array.isArray(parsed)) {
    for (const item of parsed) {
      const entry = normalizeHostEntry(item);
      if (entry) loaded.push(entry);
    }
  } else if (parsed && typeof parsed === "object") {
    const list = Array.isArray(parsed.hosts) ? parsed.hosts : null;
    if (list) {
      for (const item of list) {
        const entry = normalizeHostEntry(item);
        if (entry) loaded.push(entry);
      }
    } else {
      for (const [k, v] of Object.entries(parsed)) {
        const entry = normalizeHostEntry(v, k);
        if (entry) loaded.push(entry);
      }
    }
  }

  const merged = mergeWithDefaultHosts(loaded);
  if (!existed) {
    try {
      saveWolHosts(merged, { homeDir, fsImpl });
    } catch { /* non-fatal on read-only fs */ }
  }
  return merged;
}

function resolveWolTarget(nameOrMac, { homeDir = os.homedir(), fsImpl = fs } = {}) {
  const raw = String(nameOrMac || "").trim();
  if (!raw) return null;
  const hosts = loadWolHosts({ homeDir, fsImpl });
  const byName = hosts.find((h) => h.name.toLowerCase() === raw.toLowerCase());
  if (byName) return byName;
  const mac = normalizeMac(raw);
  if (mac) {
    const byMac = hosts.find((h) => h.mac === mac);
    return byMac || { name: mac, mac, broadcast: DEFAULT_BROADCAST };
  }
  return null;
}

async function wakeHost(nameOrMac, {
  broadcast,
  port = DEFAULT_WOL_PORT,
  homeDir = os.homedir(),
  fsImpl = fs,
  dgramImpl = dgram,
} = {}) {
  const target = resolveWolTarget(nameOrMac, { homeDir, fsImpl });
  if (!target) {
    return { ok: false, error: `Unknown WoL host or invalid MAC: "${String(nameOrMac || "")}"` };
  }
  const res = await sendMagicPacket(target.mac, {
    broadcast: broadcast || target.broadcast || DEFAULT_BROADCAST,
    port,
    dgramImpl,
  });
  return {
    ...res,
    target: target.name,
  };
}

function spawnDetached(spawnImpl, cmd, args) {
  const child = spawnImpl(cmd, args, {
    detached: true,
    stdio: "ignore",
    windowsHide: true,
  });
  if (child && typeof child.unref === "function") child.unref();
  return child;
}

function lock({ spawnImpl = spawn, platform = process.platform } = {}) {
  if (platform !== "win32") return { ok: false, error: `Unsupported platform: ${platform}` };
  spawnDetached(spawnImpl, "rundll32.exe", ["user32.dll,LockWorkStation"]);
  return { ok: true, action: "lock" };
}

function sleep({ spawnImpl = spawn, platform = process.platform } = {}) {
  if (platform !== "win32") return { ok: false, error: `Unsupported platform: ${platform}` };
  spawnDetached(spawnImpl, "rundll32.exe", ["powrprof.dll,SetSuspendState", "0,1,0"]);
  return { ok: true, action: "sleep" };
}

function hibernate({ spawnImpl = spawn, platform = process.platform } = {}) {
  if (platform !== "win32") return { ok: false, error: `Unsupported platform: ${platform}` };
  spawnDetached(spawnImpl, "shutdown.exe", ["/h"]);
  return { ok: true, action: "hibernate" };
}

function powerSettings({ openExternal, spawnImpl = spawn, platform = process.platform } = {}) {
  if (typeof openExternal === "function") {
    void openExternal("ms-settings:powersleep");
    return { ok: true, action: "powerSettings", uri: "ms-settings:powersleep" };
  }
  if (platform !== "win32") return { ok: false, error: `Unsupported platform: ${platform}` };
  spawnDetached(spawnImpl, "cmd.exe", ["/c", "start", "", "ms-settings:powersleep"]);
  return { ok: true, action: "powerSettings", uri: "ms-settings:powersleep" };
}

function listLocalMacs(osImpl = os) {
  const ifaces = typeof osImpl.networkInterfaces === "function" ? osImpl.networkInterfaces() : {};
  const seen = new Set();
  const result = [];
  for (const [iface, addrs] of Object.entries(ifaces || {})) {
    for (const addr of Array.isArray(addrs) ? addrs : []) {
      if (!addr || addr.internal) continue;
      const mac = normalizeMac(addr.mac);
      if (!mac || mac === "00:00:00:00:00:00") continue;
      if (seen.has(mac)) continue;
      seen.add(mac);
      result.push({ iface, mac, address: addr.address || "" });
    }
  }
  return result;
}

function parsePowerCfgStates(stdout) {
  const text = String(stdout || "");
  const lines = text.split(/\r?\n/);
  let section = "none";
  const available = [];
  const unavailable = [];
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    if (/sleep states are available/i.test(line)) {
      section = "available";
      continue;
    }
    if (/sleep states are not available/i.test(line)) {
      section = "unavailable";
      continue;
    }
    if (section === "available" && /^(Standby|Hibernate|Hybrid Sleep|Fast Startup)/i.test(line)) {
      available.push(line);
    } else if (section === "unavailable" && /^(Standby|Hibernate|Hybrid Sleep|Fast Startup)/i.test(line)) {
      unavailable.push(line);
    }
  }
  const sleepReady = available.some((s) => /^Standby/i.test(s));
  const hibernateReady = available.some((s) => /^Hibernate/i.test(s));
  return {
    sleepReady,
    hibernateReady,
    availableStates: available,
    unavailableStates: unavailable,
  };
}

function runPowerCfgA(execFileImpl = execFile) {
  return new Promise((resolve) => {
    try {
      execFileImpl("powercfg.exe", ["/a"], { timeout: 2500, windowsHide: true }, (err, stdout) => {
        if (err && !stdout) resolve("");
        else resolve(String(stdout || ""));
      });
    } catch {
      resolve("");
    }
  });
}

async function getPowerStatus({
  execFileImpl = execFile,
  osImpl = os,
  homeDir = os.homedir(),
  fsImpl = fs,
  platform = process.platform,
} = {}) {
  const localMacs = listLocalMacs(osImpl);
  const wolHosts = loadWolHosts({ homeDir, fsImpl });
  let sleepReady = false;
  let hibernateReady = false;
  let availableStates = [];
  if (platform === "win32") {
    const raw = await runPowerCfgA(execFileImpl);
    const parsed = parsePowerCfgStates(raw);
    sleepReady = parsed.sleepReady;
    hibernateReady = parsed.hibernateReady;
    availableStates = parsed.availableStates;
  }
  return {
    ok: true,
    platform,
    hostname: typeof osImpl.hostname === "function" ? osImpl.hostname() : os.hostname(),
    localMacs,
    sleepReady,
    hibernateReady,
    availableStates,
    wolHosts,
  };
}

module.exports = {
  DEFAULT_BROADCAST,
  DEFAULT_WOL_PORT,
  DEFAULT_WOL_HOSTS,
  normalizeMac,
  buildMagicPacket,
  sendMagicPacket,
  wolHostsPath,
  loadWolHosts,
  saveWolHosts,
  resolveWolTarget,
  wakeHost,
  lock,
  sleep,
  hibernate,
  powerSettings,
  listLocalMacs,
  parsePowerCfgStates,
  getPowerStatus,
};
