"use strict";

const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const businessFlavor = require("./business-flavor.cjs");
const relayMessenger = require("./relay-messenger.cjs");

// 47931, not 47831 (2026-09-06). 47831 sits inside a Windows reserved TCP exclusion
// range (47736-47835, one of 107 on the owner's host; Hyper-V/WSL claims them and they
// MOVE across reboots), so the bind failed EACCES while the window drew fine and awsh's
// bridge latched its 30s dead-endpoint cooldown forever. DESK_BRIDGE_PORT still
// overrides; the aitheros launcher passes what pickPort() actually found free.
const DEFAULT_PORT = 47931;
const MAX_BODY_BYTES = 64 * 1024;
const MAX_SESSION_BODY_BYTES = 1024 * 1024;
const TRUSTED_ORIGIN =
  /^(?:https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\])(?::(\d+))?|codex-app:\/\/[A-Za-z0-9._~-]*)$/i;
const COPILOT_SESSION_ALLOWED_PORTS = new Set([9446, DEFAULT_PORT]);
const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);
const ANIMATIONS = new Set([
  "IDLE",
  "GREETING",
  "TALK",
  "HAPPY",
  "FINGER_GUN",
  "DANCE",
]);

const FILE_ANIMATION_PATTERN = /^FILE:[\w.-]+\.vrma$/;

// The awconnect browser extension. An unpacked install carries the manifest's
// public key, so it has PINNED_EXTENSION_ID; the Chrome Web Store refuses a key
// and assigns its own id, STORE_EXTENSION_ID (item created 2026-10-03). Only these EXACT origins get the desk
// surfaces (health, decisions read, desktop, speak, events, console open) and the
// desk's own command palette (GET /commands, POST /commands/run -- the context menu's
// Desk section); fleet verbs, /command, /roster and /mcp stay local-only.
// AWDESK_TRUSTED_EXTENSION_IDS (comma-separated ids) replaces the default;
// anything that is not a 32-char a-p id is dropped, so "*" cannot widen it.
const PINNED_EXTENSION_ID = "hlmfknhcfhjjngckfpacgleffckpmphe";
const STORE_EXTENSION_ID = "peeojgjhjficedkncdejbfnacooodbak";
const EXTENSION_ID_PATTERN = /^[a-p]{32}$/;

function trustedExtensionOrigins(env = process.env) {
  const raw = env.AWDESK_TRUSTED_EXTENSION_IDS;
  const ids = raw == null ? [PINNED_EXTENSION_ID, STORE_EXTENSION_ID] : String(raw).split(",");
  return new Set(
    ids.map((id) => id.trim()).filter((id) => EXTENSION_ID_PATTERN.test(id))
      .map((id) => `chrome-extension://${id}`),
  );
}

function extensionOriginAllowed(origin, env = process.env) {
  return typeof origin === "string" && trustedExtensionOrigins(env).has(origin);
}

// Emotions a caller may name instead of a clip; each maps to a built-in clip.
const EMOTION_ANIMATIONS = {
  neutral: "IDLE",
  idle: "IDLE",
  hello: "GREETING",
  greet: "GREETING",
  talk: "TALK",
  happy: "HAPPY",
  joy: "HAPPY",
  playful: "FINGER_GUN",
  excited: "DANCE",
  celebrate: "DANCE",
};
const PAGE_SELECTION_MAX = 4000;
const PAGE_TITLE_MAX = 300;
const PAGE_URL_MAX = 2048;

function normalizePage(value) {
  let url;
  try {
    url = new URL(String(value?.url || ""));
  } catch {
    return null;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return null;
  const href = url.href;
  if (href.length > PAGE_URL_MAX) return null;
  const title = typeof value?.title === "string" ? value.title.trim().slice(0, PAGE_TITLE_MAX) : "";
  const selection = typeof value?.selection === "string"
    ? value.selection.trim().slice(0, PAGE_SELECTION_MAX)
    : "";
  return { type: "awconnect.page", url: href, title, ...(selection ? { selection } : {}) };
}

function isVoiceState(value) {
  return (
    value != null &&
    typeof value === "object" &&
    ["inactive", "starting", "active", "stopping"].includes(value.phase) &&
    ["idle", "listening", "speaking"].includes(value.activity) &&
    typeof value.microphoneMuted === "boolean" &&
    typeof value.outputMuted === "boolean"
  );
}

function normalizeEvent(value) {
  if (value?.type === "state" && isVoiceState(value.state)) {
    return { type: "state", state: value.state };
  }
  if (value?.type === "audio-level" && Number.isFinite(value.level)) {
    const level = Math.max(0, Math.min(1, Number(value.level)));
    const bands =
      value.bands != null && typeof value.bands === "object" ? value.bands : undefined;
    return { type: "audio-level", level, ...(bands ? { bands } : {}) };
  }
  if (value?.type === "page") {
    return normalizePage(value);
  }
  // The reverse channel: a caller asks the avatar to react. Only built-in clips
  // or a named emotion; never a file path from a browser.
  if (value?.type === "react") {
    if (ANIMATIONS.has(value.animation)) {
      return { type: "animation", animation: value.animation, source: "react" };
    }
    const emotion = typeof value.emotion === "string" ? value.emotion.trim().toLowerCase() : "";
    if (Object.prototype.hasOwnProperty.call(EMOTION_ANIMATIONS, emotion)) {
      return { type: "animation", animation: EMOTION_ANIMATIONS[emotion], source: "react", emotion };
    }
    return null;
  }
  if (value?.type === "animation") {
    if (ANIMATIONS.has(value.animation)) {
      return { type: "animation", animation: value.animation };
    }
    if (typeof value.animation === "string" && FILE_ANIMATION_PATTERN.test(value.animation)) {
      return { type: "animation", animation: value.animation };
    }
  }
  return null;
}

function originAllowed(origin) {
  if (origin == null) return true;
  if (typeof origin !== "string" || origin.length === 0) return false;
  const match = TRUSTED_ORIGIN.exec(origin);
  if (!match) return false;
  if (/^codex-app:\/\//i.test(origin)) return true;
  const portStr = match[1];
  if (portStr !== undefined) {
    if (/^0/.test(portStr)) return false;
    const portNum = Number(portStr);
    if (!Number.isInteger(portNum) || portNum < 1 || portNum > 65535) return false;
  }
  try {
    const parsed = new URL(origin);
    return parsed.origin === origin;
  } catch {
    return false;
  }
}

// The desk surfaces the pinned awconnect extension may also use.
const FIRST_PARTY_SHELL_ORIGIN = /^https:\/\/(?:(?:[a-z0-9-]+\.)?aitherium\.com|(?:www\.)?openaw\.org)$/i;

function deskOriginAllowed(origin, env = process.env) {
  return originAllowed(origin) || extensionOriginAllowed(origin, env);
}

function copilotSessionOriginAllowed(origin, { env = process.env, boundPort = null } = {}) {
  if (typeof origin !== "string" || origin.length === 0) return false;
  if (extensionOriginAllowed(origin, env)) return true;
  if (!originAllowed(origin)) return false;
  try {
    const parsed = new URL(origin);
    if (parsed.protocol !== "http:") return false;
    if (parsed.origin !== origin) return false;
    if (parsed.hostname !== "127.0.0.1" && parsed.hostname !== "localhost") return false;
    if (!parsed.port || /^0/.test(parsed.port)) return false;
    const portNum = Number(parsed.port);
    if (!Number.isInteger(portNum) || portNum < 1 || portNum > 65535) return false;
    if (COPILOT_SESSION_ALLOWED_PORTS.has(portNum)) return true;
    if (Number.isInteger(boundPort) && boundPort >= 1 && boundPort <= 65535 && portNum === boundPort) {
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

function shellOriginAllowed(origin, env = process.env) {
  return deskOriginAllowed(origin, env) || (typeof origin === "string" && FIRST_PARTY_SHELL_ORIGIN.test(origin));
}

// Mutating routes (POST /fleet/<verb> except open, POST /command) need a bearer.
// Host+Origin alone let ANY local process stop ~200 containers or run `claude -p`
// as the owner (2026-09-08, integration-map gap 5). The credential is the awdk
// daemon's own: AITHER_HARNESS_TOKEN, else ~/.aither/harness_token -- the same
// order awsh's daemonToken() and adk use, so every existing client already has it.
function readBridgeToken({ env = process.env, home = os.homedir() } = {}) {
  const fromEnv = String(env.AITHER_HARNESS_TOKEN || "").trim();
  if (fromEnv) return fromEnv;
  try {
    const value = fs.readFileSync(path.join(home, ".aither", "harness_token"), "utf8").trim();
    return value || null;
  } catch {
    return null;
  }
}

function bearerOk(request, token) {
  if (typeof token !== "string" || !token.trim()) return false;
  const header = typeof request?.headers?.authorization === "string" ? request.headers.authorization : "";
  const match = /^Bearer (\S+)$/i.exec(header);
  if (!match) return false;
  const given = Buffer.from(match[1], "utf8");
  const want = Buffer.from(token, "utf8");
  // Length leaks nothing useful here (the token is not secret-length), but a
  // compare that stops at the first differing byte would leak the prefix.
  return given.length === want.length && nodeCrypto.timingSafeEqual(given, want);
}

function defaultDeskGatePolicy() {
  return {
    enabled: false,
    require_decision_card: true,
    allowed_peers: [],
    allowed_commands: [],
  };
}

function resolveDeskGatePath({ deskGatePath = undefined, env = process.env, home = os.homedir() } = {}) {
  if (deskGatePath !== undefined && deskGatePath !== null) {
    return String(deskGatePath);
  }
  const fromEnv = env && env.AWDESK_GATE_PATH != null ? String(env.AWDESK_GATE_PATH).trim() : "";
  if (fromEnv) return fromEnv;
  return path.join(home, ".aither", "desk_gate.yaml");
}

function stripYamlComment(line) {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (inSingle) {
      if (ch === "'") {
        if (line[i + 1] === "'") {
          i += 1;
        } else {
          inSingle = false;
        }
      }
      continue;
    }
    if (inDouble) {
      if (ch === "\\") {
        i += 1;
        continue;
      }
      if (ch === '"') {
        inDouble = false;
      }
      continue;
    }
    if (ch === "'") {
      inSingle = true;
    } else if (ch === '"') {
      inDouble = true;
    } else if (ch === "#" && (i === 0 || /\s/.test(line[i - 1]))) {
      return { text: line.slice(0, i), ok: true };
    }
  }
  if (inSingle || inDouble) return { text: "", ok: false };
  return { text: line, ok: true };
}

function unquoteYamlScalar(raw) {
  const s = raw.trim();
  if (s === "") return { ok: true, value: "", quoted: false };
  if (s.startsWith("'")) {
    if (s.length < 2 || !s.endsWith("'")) return { ok: false };
    let out = "";
    for (let i = 1; i < s.length - 1; i += 1) {
      if (s[i] === "'") {
        if (s[i + 1] === "'") {
          out += "'";
          i += 1;
        } else {
          return { ok: false };
        }
      } else {
        out += s[i];
      }
    }
    return { ok: true, value: out, quoted: true };
  }
  if (s.startsWith('"')) {
    if (s.length < 2 || !s.endsWith('"')) return { ok: false };
    try {
      const parsed = JSON.parse(s);
      if (typeof parsed !== "string") return { ok: false };
      return { ok: true, value: parsed, quoted: true };
    } catch {
      return { ok: false };
    }
  }
  return { ok: true, value: s, quoted: false };
}

function parseYamlScalarValue(raw) {
  const uq = unquoteYamlScalar(raw);
  if (!uq.ok) return { ok: false };
  if (uq.quoted) return { ok: true, value: uq.value };
  const s = uq.value;
  if (s === "" || s === "null" || s === "Null" || s === "NULL" || s === "~") {
    return { ok: true, value: null };
  }
  if (/^(?:true|True|TRUE)$/.test(s)) return { ok: true, value: true };
  if (/^(?:false|False|FALSE)$/.test(s)) return { ok: true, value: false };
  return { ok: true, value: s };
}

function parseYamlFlowList(raw) {
  const s = raw.trim();
  if (!s.startsWith("[") || !s.endsWith("]")) return { ok: false };
  const inner = s.slice(1, -1).trim();
  if (inner === "") return { ok: true, value: [] };
  const items = [];
  let current = "";
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < inner.length; i += 1) {
    const ch = inner[i];
    if (inSingle) {
      current += ch;
      if (ch === "'") {
        if (inner[i + 1] === "'") {
          current += inner[i + 1];
          i += 1;
        } else {
          inSingle = false;
        }
      }
      continue;
    }
    if (inDouble) {
      current += ch;
      if (ch === "\\") {
        if (i + 1 < inner.length) {
          current += inner[i + 1];
          i += 1;
        }
        continue;
      }
      if (ch === '"') {
        inDouble = false;
      }
      continue;
    }
    if (ch === "'") {
      inSingle = true;
      current += ch;
    } else if (ch === '"') {
      inDouble = true;
      current += ch;
    } else if (ch === "[" || ch === "]") {
      return { ok: false };
    } else if (ch === ",") {
      const uq = unquoteYamlScalar(current);
      if (!uq.ok || (!uq.quoted && uq.value === "")) return { ok: false };
      if (uq.value.trim()) items.push(uq.value.trim());
      current = "";
    } else {
      current += ch;
    }
  }
  if (inSingle || inDouble) return { ok: false };
  const uq = unquoteYamlScalar(current);
  if (!uq.ok || (!uq.quoted && uq.value === "")) return { ok: false };
  if (uq.value.trim()) items.push(uq.value.trim());
  return { ok: true, value: items };
}

function parseDeskGateYaml(raw) {
  const lines = raw.split(/\r?\n/);
  const result = {};
  let currentListKey = null;
  let seenMapping = false;

  for (let idx = 0; idx < lines.length; idx += 1) {
    const stripped = stripYamlComment(lines[idx]);
    if (!stripped.ok) return null;
    const rawLine = stripped.text;
    if (!rawLine.trim()) continue;
    const trimmed = rawLine.trim();
    if (trimmed === "---" || trimmed === "...") {
      currentListKey = null;
      continue;
    }

    const indent = rawLine.length - rawLine.trimStart().length;
    if (trimmed === "-" || trimmed.startsWith("- ")) {
      if (!currentListKey) return null;
      const itemRaw = trimmed === "-" ? "" : trimmed.slice(2).trim();
      if (!itemRaw) return null;
      if (itemRaw.startsWith("[") || itemRaw.startsWith("{")) return null;
      const uq = unquoteYamlScalar(itemRaw);
      if (!uq.ok) return null;
      const val = uq.value.trim();
      if (val) result[currentListKey].push(val);
      continue;
    }

    if (indent > 0) return null;

    const match = /^([A-Za-z0-9_.-]+)\s*:(?:\s+(.*)|\s*)$/.exec(trimmed);
    if (!match) return null;

    seenMapping = true;
    const key = match[1];
    const rest = (match[2] ?? "").trim();

    if (rest === "") {
      result[key] = [];
      currentListKey = key;
      continue;
    }

    currentListKey = null;
    if (rest.startsWith("[")) {
      const flow = parseYamlFlowList(rest);
      if (!flow.ok) return null;
      result[key] = flow.value;
    } else if (rest.startsWith("{")) {
      return null;
    } else {
      const scalar = parseYamlScalarValue(rest);
      if (!scalar.ok) return null;
      result[key] = scalar.value;
    }
  }

  return seenMapping ? result : null;
}

function normalizeDeskGatePolicy(obj) {
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
    return defaultDeskGatePolicy();
  }
  if (obj.allowed_peers !== undefined && obj.allowed_peers !== null && !Array.isArray(obj.allowed_peers)) {
    return defaultDeskGatePolicy();
  }
  if (obj.allowed_commands !== undefined && obj.allowed_commands !== null && !Array.isArray(obj.allowed_commands)) {
    return defaultDeskGatePolicy();
  }
  return {
    enabled: obj.enabled === true,
    require_decision_card: obj.require_decision_card !== false,
    allowed_peers: Array.isArray(obj.allowed_peers)
      ? obj.allowed_peers.map((p) => String(p).trim()).filter(Boolean)
      : [],
    allowed_commands: Array.isArray(obj.allowed_commands)
      ? obj.allowed_commands.map((c) => String(c).trim()).filter(Boolean)
      : [],
  };
}

function readDeskGatePolicy(gatePath = undefined, { env = process.env, home = os.homedir() } = {}) {
  const resolved = gatePath === undefined
    ? resolveDeskGatePath({ env, home })
    : (gatePath == null ? "" : String(gatePath));
  if (!resolved.trim()) return defaultDeskGatePolicy();
  let raw;
  try {
    raw = fs.readFileSync(resolved, "utf8");
  } catch {
    return defaultDeskGatePolicy();
  }
  const trimmed = raw.trim();
  if (!trimmed) return defaultDeskGatePolicy();
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      return normalizeDeskGatePolicy(JSON.parse(trimmed));
    } catch {
      return defaultDeskGatePolicy();
    }
  }
  const parsed = parseDeskGateYaml(raw);
  if (!parsed) return defaultDeskGatePolicy();
  return normalizeDeskGatePolicy(parsed);
}

function globToRegExp(pattern) {
  const escaped = String(pattern).replace(/[.+^${}()|[\]\\]/g, "\\$&");
  const regexBody = escaped.replace(/\*/g, ".*").replace(/\?/g, ".");
  return new RegExp(`^${regexBody}$`);
}

function matchesAnyGlob(value, patterns) {
  for (const pat of patterns) {
    if (globToRegExp(pat).test(value)) return true;
  }
  return false;
}

// Fails CLOSED: no configured token means no mutation, not open mutation.
function denyUnlessBearer(request, response, token) {
  if (bearerOk(request, token)) return false;
  const hasToken = typeof token === "string" && token.trim().length > 0;
  const status = hasToken ? 401 : 503;
  response.writeHead(status, {
    "content-type": "application/json",
    "cache-control": "no-store",
    ...(status === 401 ? { "www-authenticate": 'Bearer realm="awdesk"' } : {}),
  });
  response.end(
    JSON.stringify({
      ok: false,
      error: hasToken
        ? "bearer required: Authorization: Bearer <AITHER_HARNESS_TOKEN or ~/.aither/harness_token>"
        : "no bridge token configured (start the adk daemon once, or set AITHER_HARNESS_TOKEN)",
    }),
  );
  return true;
}

//: Web surfaces allowed to READ the decision queue over this loopback bridge.
//: The Aitheros Online surface that Desk hosts is the STATIC aitherium.com export,
//: whose /api/decisions is a build-time stub — so without this route the
//: notification bell can never see a card on exactly the surface the owner watches
//: (measured 2026-08-25: "No notifications" over a 673-card queue). Read-only,
//: loopback interface only (hostAllowed), and the response is CORS-readable
//: ONLY by these origins — any other site's fetch gets no ACAO header and the
//: browser withholds the body.
const DECISIONS_READ_ORIGINS = new Set([
  "https://aitherium.com",
  "https://www.aitherium.com",
  "https://openaw.org",
  "https://www.openaw.org",
]);

function decisionsReadOriginAllowed(origin) {
  // Local surfaces (the overlay's own file:// -> null origin, dev servers)
  // keep the same trust the rest of the bridge gives them.
  return deskOriginAllowed(origin) || DECISIONS_READ_ORIGINS.has(origin);
}

function hostAllowed(hostHeader, extraHosts = null) {
  if (typeof hostHeader !== "string" || hostHeader.length === 0) return false;
  try {
    const url = new URL(`http://${hostHeader}`);
    const hostname = url.hostname.toLowerCase();
    return (
      url.username === "" &&
      url.password === "" &&
      url.pathname === "/" &&
      (LOOPBACK_HOSTS.has(hostname) || (extraHosts instanceof Set && extraHosts.has(hostname)))
    );
  } catch {
    return false;
  }
}

function normalizeIp(raw) {
  const s = String(raw || "").trim();
  if (s.startsWith("::ffff:")) return s.slice(7);
  return s;
}

function parseIpv4(raw) {
  const s = normalizeIp(raw);
  const parts = s.split(".");
  if (parts.length !== 4) return null;
  let num = 0;
  for (const part of parts) {
    if (!/^\d{1,3}$/.test(part)) return null;
    const n = Number(part);
    if (!Number.isInteger(n) || n < 0 || n > 255) return null;
    num = ((num << 8) | n) >>> 0;
  }
  return num;
}

function isPrivateIpv4(raw) {
  const n = parseIpv4(raw);
  if (n == null) return false;
  const a = (n >>> 24) & 0xff;
  const b = (n >>> 16) & 0xff;
  if (a === 10) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  if (a === 192 && b === 168) return true;
  return false;
}

function ipInSubnet(remoteIp, ifaceIp, netmask) {
  const r = parseIpv4(remoteIp);
  const a = parseIpv4(ifaceIp);
  const m = parseIpv4(netmask);
  if (r == null || a == null || m == null) return false;
  return ((r & m) >>> 0) === ((a & m) >>> 0);
}

function remoteAllowedForInterface(remoteAddress, wslIface) {
  const norm = normalizeIp(remoteAddress);
  if (norm === "127.0.0.1" || norm === "::1") return true;
  if (!wslIface || !wslIface.address || !wslIface.netmask) return false;
  return ipInSubnet(norm, wslIface.address, wslIface.netmask);
}

// Detect Windows Hyper-V WSL virtual switch IPv4 adapter(s) (e.g. `vEthernet (WSL (Hyper-V firewall))`)
// so WSL2 NAT guests can reach the local Desk bridge over the host-only WSL virtual switch
// without EVER binding 0.0.0.0 or exposing LAN/Wi-Fi interfaces.
function detectWslHostInterfaces({
  platform = process.platform,
  networkInterfaces = () => os.networkInterfaces(),
  env = process.env,
} = {}) {
  const rawOverride = env && env.DESK_BRIDGE_WSL_HOST != null
    ? String(env.DESK_BRIDGE_WSL_HOST).trim()
    : "";
  if (rawOverride) {
    if (/^(0|false|off|none|no)$/i.test(rawOverride)) return [];
    if (!isPrivateIpv4(rawOverride)) return [];
    let matchedMask = null;
    try {
      const all = networkInterfaces() || {};
      for (const addrs of Object.values(all)) {
        for (const item of Array.isArray(addrs) ? addrs : []) {
          if (item && (item.family === "IPv4" || item.family === 4) && item.address === rawOverride && item.netmask) {
            matchedMask = item.netmask;
            break;
          }
        }
        if (matchedMask) break;
      }
    } catch { /* fallback netmask below */ }
    const firstOctet = (parseIpv4(rawOverride) >>> 24) & 0xff;
    return [{
      name: "env",
      address: rawOverride,
      netmask: matchedMask || (firstOctet === 172 ? "255.255.240.0" : "255.255.255.0"),
    }];
  }
  if (platform !== "win32") return [];
  let ifaces;
  try {
    ifaces = networkInterfaces() || {};
  } catch {
    return [];
  }
  const seen = new Set();
  const out = [];
  for (const [name, addrs] of Object.entries(ifaces)) {
    if (!/^vEthernet\s*\(WSL\b/i.test(String(name || ""))) continue;
    for (const item of Array.isArray(addrs) ? addrs : []) {
      if (!item || item.internal) continue;
      if (item.family !== "IPv4" && item.family !== 4) continue;
      const address = String(item.address || "").trim();
      const netmask = String(item.netmask || "").trim();
      if (!isPrivateIpv4(address) || parseIpv4(netmask) == null || seen.has(address)) continue;
      seen.add(address);
      out.push({ name, address, netmask });
    }
  }
  return out;
}

function jsonRpcError(response, status, code, message) {
  response.writeHead(status, { "content-type": "application/json" });
  response.end(
    JSON.stringify({
      jsonrpc: "2.0",
      error: { code, message },
      id: null,
    }),
  );
}

function readJsonBody(request, maxBytes = MAX_BODY_BYTES) {
  return new Promise((resolve, reject) => {
    let bytes = 0;
    const chunks = [];

    request.on("data", (chunk) => {
      bytes += chunk.length;
      if (bytes > maxBytes) {
        const error = new Error("Request body is too large");
        error.code = "BODY_TOO_LARGE";
        reject(error);
        request.resume();
        return;
      }
      chunks.push(chunk);
    });
    request.on("end", () => {
      if (bytes > maxBytes) return;
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf8")));
      } catch {
        const error = new Error("Request body is not valid JSON");
        error.code = "INVALID_JSON";
        reject(error);
      }
    });
    request.on("error", reject);
  });
}

function createBridgeServer({
  host = "127.0.0.1",
  port = DEFAULT_PORT,
  onEvent,
  mcpHandler = null,
  decisionsProvider = null,
  // GET /needs-you: the open cards only the owner can unblock (credential /
  // blocked / blocking), in rank order. Same read-only trust class as /decisions.
  needsYouProvider = null,
  // () => the awrise wake snapshot main holds (jobs, clock liveness, staleness).
  // READ ONLY on this bridge: mutations go to the harness daemon's /wakes
  // window, which owns the bearer check and the argv control. A second
  // mutating door here would be a rival window with its own credential story.
  wakesProvider = null,
  fleetHandler = null,
  commandHandler = null,
  // POST /space/verb {nodeId, verbId, confirmed}: the space pane's desk:space-verb, for
  // Genesis POST /beadspace/verbs (aitherium.com). Bearer required; main re-derives the
  // node from ITS snapshot, so the body names a node and a verb and nothing else.
  spaceVerbHandler = null,
  // The two desktop surfaces: POST /desktop/overlay | /desktop/app raise a
  // window (no bearer — same class as /fleet/open); GET /desktop/status reads.
  desktopHandler = null,
  // Switchable Encasing OS Shell (Win32 SHAppBarMessage / Wayland layer-shell):
  // GET /shell/status, POST /shell/on | /shell/off | /shell/toggle.
  shellHandler = null,
  // Phone Link / Virtual Phone Twin loopback sync API (`/phone/*` + WS `/phone/stream`).
  phoneHandler = null,
  phoneStreamUpgrade = null,
  // Fairy Fly-Over Active-Context Reading:
  // GET /orb/context (cached active context), POST /orb/read-context (fly + UIA snapshot).
  orbContextHandler = null,
  // POST /speak {text, voice?}: the avatar says it through AitherVoice.
  speakHandler = null,
  // The agent swarm (agent-swarm-host.cjs). GET /swarm = the live roster + forms;
  // POST /swarm {action, ...} = form | forms | mode | show | talk | speak | visemes | goblin;
  // POST /swarm/speak?agent=<id> with an audio/* body = that audio, streamed, in the agent's
  // own body. Same trust class as /speak: a desk origin, loopback only.
  swarmHandler = null,
  // Aither Business Desk flavor bridge (business-flavor.cjs + relay-messenger.cjs):
  // GET /business/status, POST /business/{configure,twins/plan,migrate-claude},
  // GET|POST /business/relay/{buddies,presence,messages,dms,forums,aitherchat}.
  businessAitherHome = null,
  businessRelayOpts = null,
  // POST /console/open {pane?, card?}: raise the Aither Console on a pane (default inbox);
  // card focuses that decision card in the Inbox (a remote "Open secure prompt" tap).
  consoleHandler = null,
  // POST /browser/open {url}: open an http(s) page in a NEW OWNER tab of the Aither
  // Browser (awconnect's "Open in Aither Browser"). Same class as /console/open: it
  // raises a window, it does not let anything drive one.
  browserHandler = null,
  // POST /terminal/open {harness?, cwd?, attach?, new_tab?}: raise or focus the native
  // Electron AitherShell window (`aither://terminal/`). Allowed from loopback, pinned awconnect, & *.aitherium.com.
  terminalHandler = null,
  // POST /cmd {action?, cmd?, url?}: canonical Shell Contract v1 command bridge across Win/Mac/Linux.
  cmdHandler = null,
  // POST /chrome/next + POST /chrome/result: awconnect's half of chrome-bridge.cjs
  // (agents driving an owner-APPROVED Chrome tab). The pinned extension ONLY: a
  // local page or process answering here could feed an agent forged page content.
  chromeBridge = null,
  // Native loopback bridge to local Obscura MCP (:3000) (obscura-bridge.cjs).
  obscuraBridge = null,
  // Native loopback bridge to local Rust/Blitz Chuzz (chuzz-bridge.cjs).
  chuzzBridge = null,
  // Native loopback bridge to sovereign Proton (AitherMail :8205, Proton Bridge, pass-cli).
  protonBridge = null,
  // Unified AitherBrowser + Obscura + Chuzz + Proton + awfind + awdecide + awavatar stack.
  browserStack = null,
  // Optional callback returning { authenticated, token, adk_token, harness_token, user } for embedded awcopilot.
  copilotSessionProvider = null,
  // Local X feed engagement, posting, and GrokBot automation bridge (social-automation.cjs).
  socialAutomation = null,
  commandsHandler = null,
  deskGatePath = undefined,
  grantVerifier = null,
  forceDeskGate = false,
  assistHandler = null,
  assistAuth = null,
  // The voice gate (voice-gate.cjs). POST /voice/heard {text, mode?} runs the
  // SAME decision every microphone path runs -- it is how a captured fragment is
  // replayed against the live desk, and a rejected line never dispatches. GET
  // /voice/rejections?limit=N reads the reviewable rejection log. Both need the
  // bearer: the first can reach a command, the second holds owner speech.
  voiceHandler = null,
  voiceRejectionsProvider = null,
  // () => {x, y, width, height} of the visible avatar window, or null.
  avatarBoundsProvider = null,
  // () => the room stage's status (who is on stage, queue, spoken), or null.
  stageStatusProvider = null,
  // () => {mainMb, totalMb, processes} from app.getAppMetrics (the resource watch
  // numbers). Reported on GET /health so a soak/perf script measures the desk's OWN
  // accounting instead of guessing from Task Manager. Null = field absent.
  memoryProvider = null,
  // () => "desk" | "edge" | "float" for AitherBrowser's assistant panel posture.
  panelModeProvider = null,
  // POST /roster/capture {names?, force?} (bearer: it writes into characters/)
  // renders a full-body frame per character for the content rater;
  // GET /roster/capture reports progress. Null = route absent (404).
  rosterCaptureHandler = null,
  // D2 Showcase & Steering routes (null = 404 for test isolation):
  // GET|POST /models/route, GET /os/state, POST /os/control, GET /quota,
  // GET /edge/status, POST /edge/triage, GET /swarms/telemetry, POST /swarms/dispatch.
  modelRouteHandler = null,
  osControlHandler = null,
  quotaHandler = null,
  edgeHandler = null,
  microSwarmHandler = null,
  // Local Sovereign SRE observability & self-maintenance bridge (fairy-sre.cjs):
  // GET /sre/status (read-only deskOrigin), POST /sre/self-heal (bearer + prod guard).
  sreHandler = null,
  // undefined = resolve from env/file at start; null = none configured (mutators 503).
  bridgeToken = undefined,
  // "auto" binds Windows vEthernet (WSL) adapter(s) alongside 127.0.0.1 (never 0.0.0.0/LAN);
  // false disables WSL binding; an explicit array of {name, address, netmask} overrides for tests.
  wslHost = "auto",
  platform = process.platform,
  networkInterfaces = () => os.networkInterfaces(),
  env = process.env,
}) {
  const token = bridgeToken === undefined ? readBridgeToken() : bridgeToken;
  const resolvedGatePath = resolveDeskGatePath({ deskGatePath, env });
  let lastStateEvent = null;

  const wslInterfaces = (() => {
    if (host !== "127.0.0.1" || wslHost === false) return [];
    if (Array.isArray(wslHost)) {
      return wslHost.filter((i) => i && typeof i.address === "string" && parseIpv4(i.address) != null && parseIpv4(i.netmask) != null);
    }
    if (typeof wslHost === "string" && wslHost !== "auto") {
      return detectWslHostInterfaces({
        platform,
        networkInterfaces,
        env: { ...env, DESK_BRIDGE_WSL_HOST: wslHost },
      });
    }
    // Avoid spawning extra host-interface listeners during ephemeral-port unit tests unless explicitly requested.
    if (port === 0 && !(env && env.DESK_BRIDGE_WSL_HOST)) return [];
    return detectWslHostInterfaces({ platform, networkInterfaces, env });
  })();

  const allowedExtraHosts = new Set(wslInterfaces.map((i) => i.address.toLowerCase()));
  const activeWslServers = [];

  function handleRequest(request, response, wslIface = null) {
    const origin = request.headers.origin;
    if (wslIface && !remoteAllowedForInterface(request.socket?.remoteAddress, wslIface)) {
      response.writeHead(403);
      response.end();
      return;
    }
    if (!hostAllowed(request.headers.host, wslIface ? allowedExtraHosts : null)) {
      response.writeHead(403);
      response.end();
      return;
    }
    // Fail-closed auth on the WSL vEthernet socket: GET/HEAD/OPTIONS read probes stay reachable
    // from the local WSL subnet, while EVERY non-read mutation/command/speak/MCP call requires
    // the shared harness bearer token (never unauthenticated cross-VM mutations).
    if (
      wslIface
      && request.method !== "GET"
      && request.method !== "HEAD"
      && request.method !== "OPTIONS"
      && denyUnlessBearer(request, response, token)
    ) {
      return;
    }

    if (request.url === "/health") {
      const cors = origin && shellOriginAllowed(origin, env)
        ? { "access-control-allow-origin": origin, "access-control-allow-private-network": "true", vary: "Origin" }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization",
        });
        response.end();
        return;
      }
      if (request.method === "GET") {
        response.writeHead(200, { ...cors, "content-type": "application/json" });
        // `avatar` = where the avatar window IS on screen (null when hidden), so a
        // sibling surface can keep off it. The awask card window anchors bottom-
        // right, exactly where the avatar lives, and covered it (owner, 2026-09-18:
        // "the avatar is gone?? -- nvm it was hidden behind the awask decision card").
        let avatar;
        try {
          avatar = avatarBoundsProvider ? avatarBoundsProvider() : null;
        } catch {
          avatar = null;
        }
        let stage;
        try {
          stage = stageStatusProvider ? stageStatusProvider() : null;
        } catch {
          stage = null;
        }
        let memory;
        try {
          memory = memoryProvider ? memoryProvider() : null;
        } catch {
          memory = null;
        }
        let panelMode = null;
        try {
          const pm = panelModeProvider ? panelModeProvider() : null;
          if (pm === "desk" || pm === "edge" || pm === "float") panelMode = pm;
        } catch {
          panelMode = null;
        }
        const wslHosts = activeWslServers.map((s) => s.address);
        response.end(JSON.stringify({
          ok: true,
          lastState: lastStateEvent?.state ?? null,
          avatar,
          stage,
          memory,
          ...(panelMode ? { panelMode } : {}),
          ...(wslHosts.length ? { wslHosts } : {}),
        }));
        return;
      }
    }

    // Read-only decision queue for the web surfaces Desk hosts. Answering
    // stays with the shared queue window / daemon — this bridge never mutates
    // the store, so a compromised page could at worst READ titles, not answer
    // an ask on the owner's behalf.
    if (request.url === "/decisions" || request.url === "/needs-you") {
      if (!decisionsReadOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin
        ? { "access-control-allow-origin": origin, vary: "Origin" }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, OPTIONS",
          "access-control-allow-headers": "content-type",
        });
        response.end();
        return;
      }
      if (request.method !== "GET") {
        response.writeHead(405, { allow: "GET, OPTIONS" });
        response.end();
        return;
      }
      const needsYouRoute = request.url === "/needs-you";
      const provider = needsYouRoute ? needsYouProvider : decisionsProvider;
      if (provider == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      // A provider answers an ARRAY (the plain local read) or a promise/object
      // `{decisions, source, stale, ...}` (main proxies the harness daemon, so
      // the bridge and the daemon cannot disagree on the count). A throw or a
      // rejection is an empty queue, never a 500 -- with `stale` saying so.
      const send = (value) => {
        let body;
        if (Array.isArray(value)) body = { decisions: value, count: value.length };
        else if (value && typeof value === "object" && Array.isArray(value.decisions)) {
          body = { ...value, count: value.decisions.length };
        } else body = { decisions: [], count: 0 };
        if (needsYouRoute) body = { needs_you: body.decisions, ...body };
        response.writeHead(200, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify(body));
      };
      let value;
      try {
        value = provider();
      } catch {
        value = [];
      }
      if (value && typeof value.then === "function") {
        value.then(send, () => send({ decisions: [], stale: true, error: "provider failed" }));
      } else {
        send(value);
      }
      return;
    }

    // The awrise wake list, read-only, for the surfaces Desk hosts (the same
    // trust class as /decisions: loopback host, and CORS-readable only by the
    // owner's own origins). `clock_stale`/`last_tick_at` ride along because a
    // job list WITHOUT them reads as healthy while the scheduler is dead, and
    // `source`/`stale_since` say whether this is live or a cached snapshot.
    if (request.url === "/wakes") {
      if (!decisionsReadOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin
        ? { "access-control-allow-origin": origin, vary: "Origin" }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, OPTIONS",
          "access-control-allow-headers": "content-type",
        });
        response.end();
        return;
      }
      if (request.method !== "GET") {
        response.writeHead(405, { allow: "GET, OPTIONS" });
        response.end();
        return;
      }
      if (wakesProvider == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      let feed;
      try {
        feed = wakesProvider();
      } catch {
        feed = null;
      }
      const wakes = Array.isArray(feed?.wakes) ? feed.wakes : [];
      response.writeHead(200, { ...cors, "content-type": "application/json" });
      response.end(
        JSON.stringify({
          source: feed?.source ?? "none",
          stale_since: feed?.stale_since ?? null,
          installed: feed?.installed ?? null,
          schema: feed?.schema ?? null,
          migration: feed?.migration ?? null,
          wakes,
          count: wakes.length,
          failing: Number(feed?.failing) || 0,
          disabled: Number(feed?.disabled) || 0,
          running: Number(feed?.running) || 0,
          last_tick_at: feed?.last_tick_at ?? null,
          clock_stale: feed?.clock_stale === true,
          error: feed?.error ?? (feed ? null : "unavailable"),
        }),
      );
      return;
    }

    // Fleet control over loopback (2026-09-07): GET /fleet/status, POST
    // /fleet/<down|up|gaming|resume|adopt|open>. Same trust as /mcp — loopback
    // host, no foreign Origin — and every verb lands on main's ONE FleetControl,
    // so `game`, the window, MCP and this route cannot disagree. POST only for
    // anything that changes the fleet: a GET that stops 200 containers is a
    // The desktop surfaces (owner, 2026-09-08): overlay = the aitherium.com
    // Living Desktop over the Windows desktop, app = the full AitherDesktop
    // window. Raising a window on the owner's own screen needs no bearer.
    if (request.url === "/desktop/status" || request.url.startsWith("/desktop/")) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin
        ? { "access-control-allow-origin": origin, vary: "Origin" }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization",
        });
        response.end();
        return;
      }
      if (desktopHandler == null) {
        response.writeHead(404, cors);
        response.end();
        return;
      }
      const mode = request.url.slice("/desktop/".length).split("?")[0];
      const isStatus = mode === "status";
      if ((isStatus && request.method !== "GET") || (!isStatus && request.method !== "POST")) {
        response.writeHead(405, { ...cors, allow: isStatus ? "GET" : "POST" });
        response.end();
        return;
      }
      if (!isStatus && mode !== "overlay" && mode !== "app") {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: `unknown desktop surface "${mode}" (overlay | app)` }));
        return;
      }
      Promise.resolve()
        .then(() => desktopHandler(mode))
        .then((result) => {
          response.writeHead(200, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: true }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          response.writeHead(500, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    if (request.url === "/orb/context" || request.url === "/orb/read-context") {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (orbContextHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      const isGet = request.url === "/orb/context";
      if ((isGet && request.method !== "GET") || (!isGet && request.method !== "POST")) {
        response.writeHead(405, { allow: isGet ? "GET" : "POST" });
        response.end();
        return;
      }
      const run = isGet
        ? Promise.resolve().then(() => orbContextHandler("get"))
        : readJsonBody(request).catch(() => ({})).then((body) => orbContextHandler("read", body || {}));
      run
        .then((result) => {
          response.writeHead(200, { "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: false, reason: "empty" }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          response.writeHead(500, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    if (request.url === "/shell/status" || request.url.startsWith("/shell/")) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (shellHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      const action = request.url.slice("/shell/".length).split("?")[0];
      const isStatus = action === "status";
      const isPower = action === "power";
      const isWol = action === "wol";
      const isOverlays = action === "overlays";
      const isOverlaysClear = action === "overlays/clear-stuck";
      const isInput = action === "input";
      const isGetOnly = isStatus || isPower || isOverlays;
      if ((isGetOnly && request.method !== "GET") || (!isGetOnly && !isInput && request.method !== "POST")
        || (isInput && request.method !== "GET" && request.method !== "POST")) {
        response.writeHead(405, { allow: isInput ? "GET, POST" : (isGetOnly ? "GET" : "POST") });
        response.end();
        return;
      }
      if (!isStatus && !isPower && !isWol && !isOverlays && !isOverlaysClear && !isInput && action !== "on" && action !== "off" && action !== "toggle") {
        response.writeHead(404, { "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: `unknown shell action "${action}" (on | off | toggle | input | power | wol | overlays | overlays/clear-stuck)` }));
        return;
      }
      let run;
      if (isInput && request.method === "POST") {
        run = readJsonBody(request).then((body) => shellHandler("input-set", body));
      } else if (isWol) {
        run = readJsonBody(request).then((body) => shellHandler("wol-wake", body));
      } else if (isPower) {
        run = Promise.resolve().then(() => shellHandler("power-status"));
      } else if (isOverlays) {
        run = Promise.resolve().then(() => shellHandler("overlays-list"));
      } else if (isOverlaysClear) {
        run = Promise.resolve().then(() => shellHandler("overlays-clear-stuck"));
      } else {
        run = Promise.resolve().then(() => shellHandler(isInput ? "input-get" : action));
      }
      run
        .then((result) => {
          response.writeHead(200, { "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: true }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    if (request.url === "/terminal/open" || request.url.startsWith("/terminal/open?")) {
      if (!shellOriginAllowed(origin, env)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin
        ? {
            "access-control-allow-origin": origin,
            "access-control-allow-private-network": "true",
            vary: "Origin",
          }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "POST, OPTIONS",
          "access-control-allow-headers": "content-type",
        });
        response.end();
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { ...cors, allow: "POST, OPTIONS" });
        response.end();
        return;
      }
      if (terminalHandler == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "terminal handler unavailable" }));
        return;
      }
      readJsonBody(request)
        .then((body) => terminalHandler({
          harness: typeof body?.harness === "string" ? body.harness.trim().slice(0, 48) : "",
          cwd: typeof body?.cwd === "string" ? body.cwd.trim().slice(0, 1024) : "",
          attach: typeof body?.attach === "string" ? body.attach.trim().slice(0, 80) : "",
          newTab: Boolean(body?.new_tab || body?.newTab),
        }))
        .then((result) => {
          response.writeHead(200, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: true }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    if (request.url === "/cmd" || request.url.startsWith("/cmd?")) {
      if (!shellOriginAllowed(origin, env)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin
        ? {
            "access-control-allow-origin": origin,
            "access-control-allow-private-network": "true",
            vary: "Origin",
          }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "POST, OPTIONS",
          "access-control-allow-headers": "content-type",
        });
        response.end();
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { ...cors, allow: "POST, OPTIONS" });
        response.end();
        return;
      }
      if (cmdHandler == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "cmd handler unavailable" }));
        return;
      }
      readJsonBody(request)
        .then((body) => {
          const { sanitizeCallerMeta } = require("./cmd-files-guard.cjs");
          const meta = sanitizeCallerMeta({
            origin,
            referer: request.headers.referer,
            userAgent: request.headers["user-agent"],
            secFetchSite: request.headers["sec-fetch-site"],
            secFetchMode: request.headers["sec-fetch-mode"],
            remoteAddress: request.socket?.remoteAddress,
            source: body?.source,
          });
          return cmdHandler({
            action: typeof body?.action === "string" ? body.action.trim().slice(0, 48) : "",
            cmd: typeof body?.cmd === "string" ? body.cmd.trim().slice(0, 48) : "",
            url: typeof body?.url === "string" ? body.url.trim().slice(0, 2048) : "",
            cwd: typeof body?.cwd === "string" ? body.cwd.trim().slice(0, 1024) : "",
          }, meta);
        })
        .then((result) => {
          const ok = !result || result.ok !== false;
          response.writeHead(ok ? 200 : 400, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: true }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    if (request.url === "/phone" || request.url.startsWith("/phone/") || request.url.startsWith("/phone?")) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin
        ? { "access-control-allow-origin": origin, vary: "Origin" }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type",
        });
        response.end();
        return;
      }
      if (phoneHandler == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "phone link unavailable" }));
        return;
      }
      const parsedUrl = new URL(request.url, "http://127.0.0.1");
      const sub = parsedUrl.pathname.slice("/phone".length).replace(/^\/+/, "");
      const allowedMethods = {
        status: ["GET"],
        open: ["POST"],
        qr: ["GET", "POST"],
        apps: ["GET"],
        "app/open": ["POST"],
        notifications: ["GET"],
        action: ["POST"],
        "pin-desktop": ["POST"],
        snapshot: ["GET"],
      }[sub];
      if (!allowedMethods) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: `unknown phone route "/phone/${sub}"` }));
        return;
      }
      if (!allowedMethods.includes(request.method)) {
        response.writeHead(405, { ...cors, allow: allowedMethods.join(", ") });
        response.end();
        return;
      }
      const maxBytes = sub === "pin-desktop" ? 256 * 1024 : MAX_BODY_BYTES;
      const readOptionalJson = () => new Promise((resolve, reject) => {
        if (request.method !== "POST") return resolve({});
        let bytes = 0;
        const chunks = [];
        request.on("data", (chunk) => {
          bytes += chunk.length;
          if (bytes > maxBytes) {
            const err = new Error("Request body is too large");
            err.code = "BODY_TOO_LARGE";
            reject(err);
            request.resume();
            return;
          }
          chunks.push(chunk);
        });
        request.on("end", () => {
          if (bytes > maxBytes) return;
          const text = Buffer.concat(chunks).toString("utf8").trim();
          if (!text) return resolve({});
          try {
            const parsed = JSON.parse(text);
            resolve(parsed && typeof parsed === "object" ? parsed : {});
          } catch {
            const err = new Error("Request body is not valid JSON");
            err.code = "INVALID_JSON";
            reject(err);
          }
        });
        request.on("error", reject);
      });
      readOptionalJson()
        .then((body) => phoneHandler({
          route: sub,
          method: request.method,
          query: Object.fromEntries(parsedUrl.searchParams.entries()),
          body,
        }))
        .then((result) => {
          if (result && result._raw && Buffer.isBuffer(result.buffer)) {
            response.writeHead(result.status || 200, {
              ...cors,
              "content-type": result.contentType || "application/octet-stream",
              "cache-control": "no-store",
            });
            response.end(result.buffer);
            return;
          }
          const statusCode = (result && Number.isInteger(result._status) && result._status) || 200;
          let out = result ?? { ok: true };
          if (out && typeof out === "object" && Object.prototype.hasOwnProperty.call(out, "_status")) {
            out = { ...out };
            delete out._status;
          }
          response.writeHead(statusCode, { ...cors, "content-type": "application/json", "cache-control": "no-store" });
          response.end(JSON.stringify(out));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    // The Aither Console is where cards live (owner, 2026-09-18: "I want the
    // cards by default to launch in the aither console and become detachable
    // like the other components"). POST /console/open {pane?: "inbox"|...}
    // raises it on that pane -- the escalation ladder's desk rung uses this
    // instead of a separate Tk popup that covered the avatar. Same trust
    // class as /desktop: a window on the owner's own screen, no bearer.
    // THE COMMAND LIST, for everything that is not a menu (owner, 2026-09-20: the desk
    // must melt into "awsh + awdk + awnode + aitherconnect"). GET /commands is the
    // same rows the Ctrl+K palette shows -- ids and resolved labels from
    // command-registry.cjs -- and POST /commands/run {id, arg?} runs one through
    // main's ONE runCommand switch. So `awsh /desk`, `adk desk`, an agent and a tray
    // click offer the same verbs under the same names, instead of each client
    // keeping a hand-written list that drifts from the menus.
    //
    // Trust: the same class as /fleet and /desktop -- loopback, no foreign Origin --
    // plus the pinned awconnect extension, whose right-click Desk section runs these
    // same rows (owner, 2026-11-02: "right click anywhere and start capturing /
    // recording / drawing / writing"). It adds no power: every id here is already a
    // palette row, and the destructive ones still stop at main's on-screen confirm
    // dialog. An id that is not a palette row (quit, a body-scoped verb) is refused.
    if (request.url === "/commands" || request.url === "/commands/run") {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin
        ? { "access-control-allow-origin": origin, vary: "Origin" }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization, x-a2a-peer, x-a2a-grant",
        });
        response.end();
        return;
      }
      if (commandsHandler == null) {
        response.writeHead(404, cors);
        response.end();
        return;
      }
      const isRun = request.url === "/commands/run";
      if (request.method !== (isRun ? "POST" : "GET")) {
        response.writeHead(405, { ...cors, allow: isRun ? "POST" : "GET" });
        response.end();
        return;
      }
      if (!isRun) {
        Promise.resolve()
          .then(() => ({ ok: true, commands: commandsHandler.list() }))
          .then((result) => {
            if (response.headersSent) return;
            response.writeHead(200, { ...cors, "content-type": "application/json" });
            response.end(JSON.stringify(result ?? { ok: true }));
          })
          .catch((error) => {
            if (response.headersSent) return;
            response.writeHead(500, { ...cors, "content-type": "application/json" });
            response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
          });
        return;
      }

      const hasPeerHeader = Object.prototype.hasOwnProperty.call(request.headers, "x-a2a-peer");
      const hasGrantHeader = Object.prototype.hasOwnProperty.call(request.headers, "x-a2a-grant");
      const isRemoteGated = forceDeskGate === true || hasPeerHeader || hasGrantHeader;

      void (async () => {
        let body;
        try {
          body = await readJsonBody(request);
        } catch (error) {
          if (response.headersSent) return;
          if (error?.code === "BODY_TOO_LARGE") {
            response.writeHead(413, { ...cors, "content-type": "application/json" });
            response.end(JSON.stringify({ ok: false, error: "Request body too large" }));
          } else if (error?.code === "INVALID_JSON") {
            response.writeHead(400, { ...cors, "content-type": "application/json" });
            response.end(JSON.stringify({ ok: false, error: "Invalid JSON" }));
          } else {
            response.writeHead(500, { ...cors, "content-type": "application/json" });
            response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
          }
          return;
        }

        const commandId = String(body?.id || "").trim();

        if (isRemoteGated) {
          const rawPeer = Array.isArray(request.headers["x-a2a-peer"])
            ? request.headers["x-a2a-peer"][0]
            : request.headers["x-a2a-peer"];
          const rawGrant = Array.isArray(request.headers["x-a2a-grant"])
            ? request.headers["x-a2a-grant"][0]
            : request.headers["x-a2a-grant"];
          const peer = String(rawPeer || "").trim();
          const grant = String(rawGrant || "").trim();

          const denied = (requiresCard, error) => {
            if (response.headersSent) return;
            response.writeHead(403, { ...cors, "content-type": "application/json" });
            response.end(JSON.stringify({
              ok: false,
              allowed: false,
              requires_card: Boolean(requiresCard),
              peer_id: peer,
              command_id: commandId,
              error,
            }));
          };

          const policy = readDeskGatePolicy(resolvedGatePath);
          if (policy.enabled !== true) {
            denied(false, "remote desktop gate is off (run `adk desk gate on` to allow)");
            return;
          }
          if (peer === "") {
            denied(false, "missing X-A2A-Peer on remote desktop request");
            return;
          }
          if (policy.allowed_peers.length > 0 && !policy.allowed_peers.includes(peer)) {
            denied(false, `peer '${peer}' is not in allowed_peers`);
            return;
          }
          if (policy.allowed_commands.length > 0 && !matchesAnyGlob(commandId, policy.allowed_commands)) {
            denied(false, `command '${commandId}' is not permitted by allowed_commands`);
            return;
          }
          if (policy.require_decision_card !== false) {
            if (grant === "") {
              denied(true, "Decision Card approval required (missing X-A2A-Grant)");
              return;
            }
            if (typeof grantVerifier === "function") {
              let ok;
              try {
                ok = (await grantVerifier(grant, { peer, commandId, request })) === true;
              } catch {
                ok = false;
              }
              if (!ok) {
                denied(true, "Decision Card approval rejected (invalid or expired X-A2A-Grant)");
                return;
              }
            }
          }
        }

        try {
          const rawArg = body?.arg !== undefined ? body.arg : body?.args;
          const cmdArg = rawArg == null
            ? undefined
            : (typeof rawArg === "object" ? rawArg : String(rawArg));
          const result = await commandsHandler.run(
            String(body?.id || ""),
            cmdArg,
          );
          if (response.headersSent) return;
          const refused = result && result.ok === false;
          response.writeHead(refused ? 404 : 200, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: true }));
        } catch (error) {
          if (response.headersSent) return;
          response.writeHead(500, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        }
      })();
      return;
    }

    // AITHER AT THE CARET, from the browser (assist-main.cjs bridge): the AitherConnect
    // overlay sends the context it captured in the page on the user's own gesture, and the
    // desk's engine runs the verb through MicroScheduler with the owner's models/keys. The
    // ONLY accepted origin is a pinned AitherConnect extension: unlike /commands this route
    // carries page text and spends the owner's model budget, so a loopback no-Origin
    // caller (curl, a local script) is refused, not trusted.
    //
    // The Origin header is NOT a credential (any local process can write one), so every
    // route except the two pairing steps and `hello` (the desk proving its identity) ALSO needs the per-install bearer
    // (assist-pairing.cjs): without it, or with a wrong one, 401 -- fail closed, including
    // when the desk has no verifier at all. The pairing steps need only the pinned origin:
    // they hand the bearer out, once, after the owner clicks Allow in a native dialog.
    if (/^\/assist\/(suggest|refine|run|route|note|hello|pair\/start|pair\/finish)$/.test(String(request.url || ""))) {
      if (!extensionOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (assistHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "POST" });
        response.end();
        return;
      }
      const assistRoute = String(request.url).slice("/assist/".length);
      if (!assistRoute.startsWith("pair/") && assistRoute !== "hello") {
        let authorised;
        try { authorised = typeof assistAuth === "function" && assistAuth(request.headers.authorization) === true; } catch { authorised = false; }
        if (!authorised) {
          response.writeHead(401, { "content-type": "application/json", "www-authenticate": "Bearer" });
          response.end(JSON.stringify({ ok: false, pair: true, error: "pairing required: pair AitherConnect with this desk first" }));
          return;
        }
      }
      readJsonBody(request)
        .then((body) => assistHandler({ route: assistRoute, body, origin }))
        .then((result) => {
          if (response.headersSent) return;
          response.writeHead(result && result.ok === false && result.status ? result.status : 200, { "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: false, error: "no answer" }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    // THE VOICE GATE over loopback (voice-gate.cjs, 2026-11-23). A captured
    // fragment is replayed through the SAME decision every microphone path runs,
    // so "would this become a command?" is answerable on the live desk without
    // starting a session. A rejected line goes to the reviewable log and is
    // never dispatched. Bearer required: an accepted line can reach a command.
    if (request.url === "/voice/heard" || request.url.startsWith("/voice/rejections")) {
      const isHeard = request.url === "/voice/heard";
      if (denyUnlessBearer(request, response, token)) return;
      if (isHeard) {
        if (request.method !== "POST") {
          response.writeHead(405, { allow: "POST" });
          response.end();
          return;
        }
        if (voiceHandler == null) {
          response.writeHead(404);
          response.end();
          return;
        }
        void readJsonBody(request)
          .then((body) => voiceHandler({
            text: String(body?.text ?? ""),
            mode: body?.mode == null ? null : String(body.mode),
          }))
          .then((result) => {
            if (response.headersSent) return;
            response.writeHead(200, { "content-type": "application/json" });
            response.end(JSON.stringify(result ?? { ok: true }));
          })
          .catch((error) => {
            if (response.headersSent) return;
            const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
            response.writeHead(status, { "content-type": "application/json" });
            response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
          });
        return;
      }
      if (request.method !== "GET") {
        response.writeHead(405, { allow: "GET" });
        response.end();
        return;
      }
      if (voiceRejectionsProvider == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      try {
        const url = new URL(`http://127.0.0.1${request.url}`);
        const limit = Number(url.searchParams.get("limit")) || 50;
        response.writeHead(200, { "content-type": "application/json" });
        response.end(JSON.stringify({ items: voiceRejectionsProvider(limit) }));
      } catch (error) {
        response.writeHead(500, { "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
      }
      return;
    }

    if (request.url === "/chrome/next" || request.url === "/chrome/result") {
      if (!extensionOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (chromeBridge == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      if (request.url === "/chrome/next") {
        // POST, not GET: Chrome sends no Origin on an extension's GET, and this route
        // is decided BY the Origin (measured 2026-10-03: a GET long-poll was 403 forever).
        if (request.method !== "POST") {
          response.writeHead(405, { allow: "POST" });
          response.end();
          return;
        }
        Promise.resolve()
          .then(() => chromeBridge.next())
          .then((next) => {
            if (response.headersSent) return;
            if (!next) {
              response.writeHead(204);
              response.end();
              return;
            }
            response.writeHead(200, { "content-type": "application/json" });
            response.end(JSON.stringify(next));
          })
          .catch((error) => {
            if (response.headersSent) return;
            response.writeHead(500, { "content-type": "application/json" });
            response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
          });
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "POST" });
        response.end();
        return;
      }
      readJsonBody(request)
        .then((body) => {
          const accepted = chromeBridge.result(body?.id, body?.result);
          response.writeHead(accepted ? 200 : 404, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: accepted }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    if (request.url === "/chrome/status") {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin ? { "access-control-allow-origin": origin, vary: "Origin" } : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, OPTIONS",
          "access-control-allow-headers": "content-type, authorization",
        });
        response.end();
        return;
      }
      if (chromeBridge == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "chrome bridge unavailable" }));
        return;
      }
      if (request.method !== "GET") {
        response.writeHead(405, { ...cors, allow: "GET" });
        response.end();
        return;
      }
      response.writeHead(200, { ...cors, "content-type": "application/json" });
      const chromeSt = typeof chromeBridge.status === "function"
        ? chromeBridge.status()
        : { connected: Boolean(typeof chromeBridge.connected === "function" && chromeBridge.connected()) };
      response.end(JSON.stringify({ ok: true, ...chromeSt }));
      return;
    }

    if (
      request.url === "/obscura/status"
      || request.url === "/obscura/call"
      || request.url === "/obscura/sync-session"
      || request.url === "/obscura/sync-from-chrome"
    ) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin ? { "access-control-allow-origin": origin, vary: "Origin" } : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization",
        });
        response.end();
        return;
      }
      if (obscuraBridge == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "obscura bridge unavailable" }));
        return;
      }
      const replyJson = (resObj) => {
        if (response.headersSent) return;
        const ok = !resObj || resObj.ok !== false;
        response.writeHead(ok ? 200 : 400, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify(resObj ?? { ok: true }));
      };
      const replyErr = (error) => {
        if (response.headersSent) return;
        const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
        response.writeHead(status, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
      };
      if (request.url === "/obscura/status") {
        if (request.method !== "GET") {
          response.writeHead(405, { ...cors, allow: "GET" });
          response.end();
          return;
        }
        Promise.resolve().then(() => obscuraBridge.status()).then(replyJson, replyErr);
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { ...cors, allow: "POST" });
        response.end();
        return;
      }
      if (request.url === "/obscura/call") {
        readJsonBody(request)
          .then((body) => obscuraBridge.call(String(body?.tool || ""), body?.args && typeof body.args === "object" ? body.args : {}))
          .then(replyJson, replyErr);
        return;
      }
      if (request.url === "/obscura/sync-session") {
        readJsonBody(request, MAX_SESSION_BODY_BYTES)
          .then((body) => {
            const rawState = body?.state ?? body;
            return obscuraBridge.syncSession(rawState, {
              domainFilter: typeof body?.domainFilter === "string" ? body.domainFilter : "",
              verifyUrl: typeof body?.verifyUrl === "string" ? body.verifyUrl : "",
              persistLocal: body?.persistLocal !== false,
            });
          })
          .then(replyJson, replyErr);
        return;
      }
      if (request.url === "/obscura/sync-from-chrome") {
        if (chromeBridge == null) {
          response.writeHead(404, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: "chrome bridge unavailable" }));
          return;
        }
        readJsonBody(request)
          .then(async (body) => {
            const domain = typeof body?.domain === "string" ? body.domain.trim() : "x.com";
            const reason = typeof body?.reason === "string" && body.reason.trim()
              ? body.reason.trim().slice(0, 160)
              : `Sync ${domain || "browser"} session into local Obscura`;
            const exported = await chromeBridge.call("export_session", { domain, reason });
            if (!exported || exported.ok === false) return exported || { ok: false, error: "chrome export failed" };
            const state = exported.state || { cookies: exported.cookies || [], origins: exported.origins || [] };
            return obscuraBridge.syncSession(state, {
              domainFilter: domain,
              verifyUrl: typeof body?.verifyUrl === "string" ? body.verifyUrl : "",
              persistLocal: body?.persistLocal !== false,
            });
          })
          .then(replyJson, replyErr);
        return;
      }
    }

    if (
      request.url === "/chuzz/status"
      || request.url === "/chuzz/open"
      || request.url === "/chuzz/render"
    ) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin ? { "access-control-allow-origin": origin, vary: "Origin" } : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization",
        });
        response.end();
        return;
      }
      if (chuzzBridge == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "chuzz bridge unavailable" }));
        return;
      }
      const replyJson = (resObj) => {
        if (response.headersSent) return;
        const ok = !resObj || resObj.ok !== false;
        response.writeHead(ok ? 200 : 400, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify(resObj ?? { ok: true }));
      };
      const replyErr = (error) => {
        if (response.headersSent) return;
        const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
        response.writeHead(status, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
      };
      if (request.url === "/chuzz/status") {
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        Promise.resolve().then(() => chuzzBridge.status()).then(replyJson, replyErr);
        return;
      }
      if (request.method !== "POST") { response.writeHead(405, { ...cors, allow: "POST" }); response.end(); return; }
      if (request.url === "/chuzz/open") {
        readJsonBody(request)
          .then((body) => chuzzBridge.openUrl(String(body?.url || ""), { compareEngines: Boolean(body?.compareEngines) }))
          .then(replyJson, replyErr);
        return;
      }
      if (request.url === "/chuzz/render") {
        readJsonBody(request)
          .then((body) => chuzzBridge.renderUrl(String(body?.url || ""), { mode: String(body?.mode || "text"), timeoutMs: Number(body?.timeoutMs) || 20000 }))
          .then(replyJson, replyErr);
        return;
      }
    }

    if (
      request.url === "/proton/status"
      || request.url === "/proton/open"
      || request.url === "/proton/pass/sync"
    ) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin ? { "access-control-allow-origin": origin, vary: "Origin" } : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization",
        });
        response.end();
        return;
      }
      if (protonBridge == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "proton bridge unavailable" }));
        return;
      }
      const replyJson = (resObj) => {
        if (response.headersSent) return;
        const ok = !resObj || resObj.ok !== false;
        response.writeHead(ok ? 200 : 400, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify(resObj ?? { ok: true }));
      };
      const replyErr = (error) => {
        if (response.headersSent) return;
        const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
        response.writeHead(status, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
      };
      if (request.url === "/proton/status") {
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        Promise.resolve().then(() => protonBridge.status()).then(replyJson, replyErr);
        return;
      }
      if (request.method !== "POST") { response.writeHead(405, { ...cors, allow: "POST" }); response.end(); return; }
      if (request.url === "/proton/open") {
        readJsonBody(request)
          .then((body) => {
            const url = protonBridge.serviceUrl(String(body?.service || "mail"));
            if (browserHandler) return browserHandler(url);
            return { ok: true, url };
          })
          .then(replyJson, replyErr);
        return;
      }
      if (request.url === "/proton/pass/sync") {
        readJsonBody(request)
          .then(() => (browserStack && typeof browserStack.syncProtonPass === "function"
            ? browserStack.syncProtonPass()
            : { ok: false, error: "vault sync unavailable" }))
          .then(replyJson, replyErr);
        return;
      }
    }

    const copilotPath = String(request.url || "").split("?")[0];
    if (copilotPath && (copilotPath.startsWith("/copilot/") || copilotPath === "/api/copilot-session")) {
      const hasOrigin = Object.prototype.hasOwnProperty.call(request.headers, "origin");
      if (copilotPath === "/api/copilot-session") {
        if (hasOrigin) {
          const primaryAddr = server.address();
          const boundPort = primaryAddr && typeof primaryAddr === "object" ? primaryAddr.port : null;
          if (!copilotSessionOriginAllowed(origin, { env, boundPort })) {
            response.writeHead(403);
            response.end();
            return;
          }
        }
        if (request.method !== "GET") { response.writeHead(405, { allow: "GET" }); response.end(); return; }
        if (denyUnlessBearer(request, response, token)) return;
        Promise.resolve()
          .then(() => (typeof copilotSessionProvider === "function" ? copilotSessionProvider() : { authenticated: false, token: "" }))
          .then((sess) => {
            response.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
            response.end(JSON.stringify(sess || { authenticated: false, token: "" }));
          })
          .catch(() => {
            response.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
            response.end(JSON.stringify({ authenticated: false, token: "" }));
          });
        return;
      }
      if (hasOrigin && !deskOriginAllowed(origin, env)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (request.method !== "GET" && request.method !== "HEAD") {
        response.writeHead(405, { allow: "GET, HEAD" });
        response.end();
        return;
      }
      const asset = require("./copilot-panel-host.cjs").resolveCopilotAsset(request.url);
      if (!asset) {
        response.writeHead(404, { "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "awcopilot bundle not found on disk" }));
        return;
      }
      response.writeHead(200, {
        "content-type": asset.contentType,
        "content-length": String(asset.body.length),
        "cache-control": "no-store",
      });
      response.end(request.method === "HEAD" ? undefined : asset.body);
      return;
    }

    if (
      request.url === "/browser/engines"
      || request.url === "/browser/tabs"
      || request.url === "/browser/browse"
      || request.url === "/browser/find"
      || request.url === "/browser/decide"
      || request.url === "/browser/rails"
      || request.url === "/browser/import-chromium"
    ) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin ? { "access-control-allow-origin": origin, vary: "Origin" } : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization",
        });
        response.end();
        return;
      }
      if (browserStack == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "browser stack unavailable" }));
        return;
      }
      const replyJson = (resObj) => {
        if (response.headersSent) return;
        const ok = !resObj || resObj.ok !== false;
        response.writeHead(ok ? 200 : 400, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify(resObj ?? { ok: true }));
      };
      const replyErr = (error) => {
        if (response.headersSent) return;
        const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
        response.writeHead(status, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
      };
      if (request.url === "/browser/engines") {
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        Promise.resolve().then(() => browserStack.engines()).then(replyJson, replyErr);
        return;
      }
      if (request.url === "/browser/tabs") {
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        if (typeof browserStack.tabs !== "function") {
          response.writeHead(404, { ...cors, "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: "browser tabs unavailable" }));
          return;
        }
        Promise.resolve().then(() => browserStack.tabs()).then(replyJson, replyErr);
        return;
      }
      if (request.method !== "POST") { response.writeHead(405, { ...cors, allow: "POST" }); response.end(); return; }
      if (request.url === "/browser/browse") {
        readJsonBody(request).then((body) => browserStack.browse(body || {})).then(replyJson, replyErr);
        return;
      }
      if (request.url === "/browser/find") {
        readJsonBody(request).then((body) => browserStack.find(body || {})).then(replyJson, replyErr);
        return;
      }
      if (request.url === "/browser/decide") {
        readJsonBody(request).then((body) => browserStack.decide(body || {})).then(replyJson, replyErr);
        return;
      }
      if (request.url === "/browser/rails") {
        readJsonBody(request).then((body) => browserStack.rails(body || {})).then(replyJson, replyErr);
        return;
      }
      if (request.url === "/browser/import-chromium") {
        readJsonBody(request).then((body) => browserStack.importChromium(body || {})).then(replyJson, replyErr);
        return;
      }
    }

    if (request.url && request.url.startsWith("/social/")) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const cors = origin ? { "access-control-allow-origin": origin, vary: "Origin" } : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization, x-grokbot-signature",
        });
        response.end();
        return;
      }
      if (socialAutomation == null) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: "social automation bridge unavailable" }));
        return;
      }
      const replyJson = (resObj) => {
        if (response.headersSent) return;
        const statusCode = resObj && typeof resObj.status === "number"
          ? resObj.status
          : (!resObj || resObj.ok !== false ? 200 : 400);
        response.writeHead(statusCode, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify(resObj ?? { ok: true }));
      };
      const replyErr = (error) => {
        if (response.headersSent) return;
        const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
        response.writeHead(status, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
      };
      if (request.url === "/social/status") {
        if (request.method !== "GET") {
          response.writeHead(405, { ...cors, allow: "GET" });
          response.end();
          return;
        }
        Promise.resolve().then(() => socialAutomation.status()).then(replyJson, replyErr);
        return;
      }
      if (request.url === "/social/grok/status") {
        if (request.method !== "GET") {
          response.writeHead(405, { ...cors, allow: "GET" });
          response.end();
          return;
        }
        Promise.resolve().then(() => socialAutomation.grokStatus()).then(replyJson, replyErr);
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { ...cors, allow: "POST" });
        response.end();
        return;
      }
      const socialRoutes = {
        "/social/engage": (b) => socialAutomation.engage(b),
        "/social/compose": (b) => socialAutomation.compose(b),
        "/social/post": (b) => socialAutomation.post(b),
        "/social/grok/research": (b) => socialAutomation.grokResearch(b),
        "/social/grok/ask": (b) => socialAutomation.grokAsk(b),
        "/social/grok/webhook": (b) => socialAutomation.grokWebhook(b),
        "/social/grok/inbound": (b) => socialAutomation.grokInbound(b, String(request.headers["x-grokbot-signature"] || "")),
        "/social/grok/config": (b) => socialAutomation.grokConfig(b),
      };
      const handler = socialRoutes[request.url];
      if (!handler) {
        response.writeHead(404, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify({ ok: false, error: `unknown social route: ${request.url}` }));
        return;
      }
      readJsonBody(request).then(handler).then(replyJson, replyErr);
      return;
    }

    if (request.url === "/browser/open") {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (browserHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "POST" });
        response.end();
        return;
      }
      readJsonBody(request)
        .then((body) => browserHandler(typeof body?.url === "string" ? body.url.slice(0, 4096) : ""))
        .then((result) => {
          if (response.headersSent) return;
          const ok = !result || result.ok !== false;
          response.writeHead(ok ? 200 : 400, { "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: true }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    if (request.url === "/console/open") {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (consoleHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "POST" });
        response.end();
        return;
      }
      readJsonBody(request)
        .then((body) => consoleHandler(typeof body?.pane === "string" ? body.pane : "inbox",
          typeof body?.card === "string" ? body.card : null))
        .then((result) => {
          if (response.headersSent) return;
          response.writeHead(200, { "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: true }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    // The avatar SPEAKS (owner, 2026-09-18: "we have AitherVoice + awvoice +
    // aither-orchestrator -- integrate this"). POST /speak {text, voice?}:
    // main synthesises through AitherVoice and the renderer plays it with
    // lip-sync -- the same path the drop lane already used, opened to every
    // agent: the orchestrator's replies, a routine, awvoice, a Claude Code
    // session. Same trust class as /desktop: loopback, no foreign Origin,
    // no bearer -- speaking on the owner's own desk mutates nothing.
    if (request.url === "/roster/capture") {
      if (!originAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (rosterCaptureHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      if (request.method === "GET") {
        let status;
        try {
          status = rosterCaptureHandler({ method: "GET" });
        } catch (error) {
          status = { ok: false, error: String((error && error.message) || error) };
        }
        response.writeHead(200, { "content-type": "application/json" });
        response.end(JSON.stringify(status));
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "GET, POST" });
        response.end();
        return;
      }
      if (denyUnlessBearer(request, response, token)) return;
      readJsonBody(request)
        .then((body) => {
          const names = Array.isArray(body?.names)
            ? body.names.filter((n) => typeof n === "string" && n.length <= 200)
            : null;
          return rosterCaptureHandler({
            method: "POST",
            names,
            force: body?.force === true,
            // >1 renders a turntable per character (the LoRA dataset).
            angles: Number(body?.angles) || 1,
          });
        })
        .then((result) => {
          if (response.headersSent) return;
          response.writeHead(result && result.ok === false ? 409 : 200, { "content-type": "application/json" });
          response.end(JSON.stringify(result));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : 400;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: String((error && error.message) || error) }));
        });
      return;
    }

    if (request.url === "/business/status" || request.url.startsWith("/business/")) {
      if (!shellOriginAllowed(origin, env)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const bizCors = origin && shellOriginAllowed(origin, env)
        ? {
            "access-control-allow-origin": origin,
            "access-control-allow-private-network": "true",
            "access-control-allow-methods": "GET, POST, OPTIONS",
            "access-control-allow-headers": "content-type, authorization",
            vary: "Origin",
          }
        : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, bizCors);
        response.end();
        return;
      }
      const url = new URL(request.url, "http://127.0.0.1");
      const replyBiz = (status, body) => {
        if (response.headersSent) return;
        response.writeHead(status, { ...bizCors, "content-type": "application/json" });
        response.end(JSON.stringify(body));
      };
      if (request.method === "GET" && url.pathname === "/business/status") {
        const ramGb = url.searchParams.has("ram_gb") ? Number(url.searchParams.get("ram_gb")) : null;
        const vramGb = url.searchParams.has("vram_gb") ? Number(url.searchParams.get("vram_gb")) : null;
        replyBiz(200, businessFlavor.getBusinessStatus({ aitherHome: businessAitherHome, ramGb, vramGb }));
        return;
      }
      if (url.pathname.startsWith("/business/relay/")) {
        if (denyUnlessBearer(request, response, token)) return;
        const rOpts = { aitherHome: businessAitherHome, ...(businessRelayOpts || {}) };
        if (request.method === "GET") {
          Promise.resolve()
            .then(async () => {
              if (url.pathname === "/business/relay/buddies") {
                return replyBiz(200, await relayMessenger.fetchBuddyList(rOpts));
              }
              if (url.pathname === "/business/relay/messages") {
                const ch = url.searchParams.get("channel") || "#general";
                const limit = url.searchParams.has("limit") ? Number(url.searchParams.get("limit")) : 40;
                return replyBiz(200, await relayMessenger.fetchChannelMessages(ch, { ...rOpts, limit }));
              }
              if (url.pathname === "/business/relay/dms") {
                return replyBiz(200, await relayMessenger.listDmPartners(rOpts));
              }
              const dmMatch = /^\/business\/relay\/dms\/([^/]+)$/.exec(url.pathname);
              if (dmMatch) {
                const partner = decodeURIComponent(dmMatch[1]);
                const limit = url.searchParams.has("limit") ? Number(url.searchParams.get("limit")) : 50;
                return replyBiz(200, await relayMessenger.fetchDmMessages(partner, { ...rOpts, limit }));
              }
              if (url.pathname === "/business/relay/forums/categories") {
                return replyBiz(200, await relayMessenger.listForumCategories(rOpts));
              }
              const catMatch = /^\/business\/relay\/forums\/categories\/([^/]+)\/threads$/.exec(url.pathname);
              if (catMatch) {
                return replyBiz(200, await relayMessenger.listForumThreads(decodeURIComponent(catMatch[1]), rOpts));
              }
              const thMatch = /^\/business\/relay\/forums\/threads\/([^/]+)$/.exec(url.pathname);
              if (thMatch) {
                return replyBiz(200, await relayMessenger.readForumThread(decodeURIComponent(thMatch[1]), rOpts));
              }
              return replyBiz(404, { ok: false, error: `unknown business relay route: ${url.pathname}` });
            })
            .catch((error) => {
              replyBiz(400, { ok: false, error: error?.message || String(error) });
            });
          return;
        }
        if (request.method !== "POST") {
          response.writeHead(405, { allow: "GET, POST" });
          response.end();
          return;
        }
        readJsonBody(request)
          .then(async (body) => {
            const b = body && typeof body === "object" ? body : {};
            if (url.pathname === "/business/relay/presence") {
              return replyBiz(200, await relayMessenger.setAimPresence(b, rOpts));
            }
            if (url.pathname === "/business/relay/messages") {
              return replyBiz(200, await relayMessenger.sendChannelMessage(b.channel || "#general", b.content || b.text || "", rOpts));
            }
            if (url.pathname === "/business/relay/dms") {
              return replyBiz(200, await relayMessenger.sendDm(b.partner || b.to_nick || "", b.content || b.text || "", rOpts));
            }
            if (url.pathname === "/business/relay/forums/threads") {
              return replyBiz(200, await relayMessenger.createForumThread(b, rOpts));
            }
            const replyMatch = /^\/business\/relay\/forums\/threads\/([^/]+)\/posts$/.exec(url.pathname);
            if (replyMatch) {
              return replyBiz(
                200,
                await relayMessenger.replyForumThread(decodeURIComponent(replyMatch[1]), b.content || b.text || "", rOpts),
              );
            }
            if (url.pathname === "/business/relay/aitherchat") {
              return replyBiz(200, await relayMessenger.sendAitherChat(b, rOpts));
            }
            return replyBiz(404, { ok: false, error: `unknown business relay route: ${url.pathname}` });
          })
          .catch((error) => {
            const status = error?.code === "BODY_TOO_LARGE" ? 413 : 400;
            replyBiz(status, { ok: false, error: error?.message || String(error) });
          });
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "GET, POST" });
        response.end();
        return;
      }
      if (denyUnlessBearer(request, response, token)) return;
      readJsonBody(request)
        .then((body) => {
          const b = body && typeof body === "object" ? body : {};
          if (url.pathname === "/business/configure") {
            return replyBiz(200, businessFlavor.configureBusiness(b, { aitherHome: businessAitherHome }));
          }
          if (url.pathname === "/business/twins/plan") {
            return replyBiz(
              200,
              businessFlavor.buildTwinDeploymentPlan({
                platformId: b.platform_id || b.platformId || "desktop_self_hosted",
                businessName: b.business_name || b.businessName || "My Business",
                workspaceSlug: b.workspace_slug || b.workspaceSlug || "",
                departments: b.departments || null,
                privacyMode: b.privacy_mode || b.privacyMode || "sovereign",
                cloudProvider: b.cloud_provider || b.cloudProvider || "hetzner",
              }),
            );
          }
          if (url.pathname === "/business/migrate-claude") {
            return replyBiz(200, businessFlavor.migrateClaudeInline(b, { aitherHome: businessAitherHome }));
          }
          return replyBiz(404, { ok: false, error: `unknown business route: ${url.pathname}` });
        })
        .catch((error) => {
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : 400;
          replyBiz(status, { ok: false, error: error?.message || String(error) });
        });
      return;
    }

    if (request.url === "/swarm" || request.url.startsWith("/swarm/") || request.url.startsWith("/swarm?")) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (swarmHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      const reply = (status, body) => {
        if (response.headersSent) return;
        response.writeHead(status, { "content-type": "application/json" });
        response.end(JSON.stringify(body));
      };
      const url = new URL(request.url, "http://127.0.0.1");
      // Review of #96: POST /swarm drives bodies, voices and a test probe. Host + Origin alone let ANY
      // local process do that (a null Origin is allowed), so every POST needs the same bearer the fleet
      // routes do. GET /swarm stays a read of the roster.
      if (request.method === "POST" && denyUnlessBearer(request, response, token)) return;
      if (request.method === "GET" && url.pathname === "/swarm") {
        Promise.resolve(swarmHandler({ action: "state", refresh: url.searchParams.get("refresh") === "1" }))
          .then((result) => reply(200, result))
          .catch((error) => reply(500, { ok: false, error: error?.message || String(error) }));
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "GET, POST" });
        response.end();
        return;
      }
      const done = (result) => reply(result && result.ok === false ? (result.refused ? 409 : 400) : 200, result);
      const fail = (error) => {
        const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
        reply(status, { ok: false, error: error?.message || String(error) });
      };
      const contentType = String(request.headers["content-type"] || "");
      if (url.pathname === "/swarm/speak" && /^audio\//i.test(contentType)) {
        // The audio itself, streamed in the body: handed to the host as a Readable.
        const agent = String(url.searchParams.get("agent") || "");
        Promise.resolve(swarmHandler({ action: "speak", agent, audioStream: request, mime: contentType }))
          .then(done, fail);
        return;
      }
      readJsonBody(request)
        .then((body) => swarmHandler({ ...(body && typeof body === "object" ? body : {}), action: String((body && body.action) || url.pathname.split("/")[2] || "") }))
        .then(done, fail);
      return;
    }

    if (
      request.url === "/models/route" || request.url.startsWith("/models/route?")
      || request.url === "/os/state" || request.url.startsWith("/os/state?")
      || request.url === "/os/control" || request.url.startsWith("/os/control?")
      || request.url === "/quota" || request.url.startsWith("/quota?")
      || request.url === "/edge/status" || request.url.startsWith("/edge/status?")
      || request.url === "/edge/triage" || request.url.startsWith("/edge/triage?")
      || request.url === "/swarms/telemetry" || request.url.startsWith("/swarms/telemetry?")
      || request.url === "/swarms/dispatch" || request.url.startsWith("/swarms/dispatch?")
      || request.url === "/sre/status" || request.url.startsWith("/sre/status?")
      || request.url === "/sre/self-heal" || request.url.startsWith("/sre/self-heal?")
    ) {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const url = new URL(request.url, "http://127.0.0.1");
      const cors = origin ? { "access-control-allow-origin": origin, vary: "Origin" } : {};
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          ...cors,
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "content-type, authorization",
        });
        response.end();
        return;
      }
      const replyJson = (status, body) => {
        if (response.headersSent) return;
        response.writeHead(status, { ...cors, "content-type": "application/json" });
        response.end(JSON.stringify(body ?? { ok: true }));
      };
      const replyErr = (error) => {
        const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
        replyJson(status, { ok: false, error: error?.message || String(error) });
      };

      if (url.pathname === "/models/route") {
        if (modelRouteHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method === "GET") {
          Promise.resolve(modelRouteHandler("get", {
            taskClass: url.searchParams.get("task_class") || undefined,
            osTier: url.searchParams.get("os_tier") || undefined,
          })).then((r) => replyJson(200, r), replyErr);
          return;
        }
        if (request.method !== "POST") { response.writeHead(405, { ...cors, allow: "GET, POST" }); response.end(); return; }
        if (denyUnlessBearer(request, response, token)) return;
        readJsonBody(request)
          .then((body) => modelRouteHandler("set", body && typeof body === "object" ? body : {}))
          .then((r) => replyJson(r && r.ok === false ? 400 : 200, r), replyErr);
        return;
      }

      if (url.pathname === "/os/state") {
        if (osControlHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        Promise.resolve(osControlHandler("state", {
          domain: url.searchParams.get("domain") || undefined,
        })).then((r) => replyJson(200, r), replyErr);
        return;
      }

      if (url.pathname === "/os/control") {
        if (osControlHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "POST") { response.writeHead(405, { ...cors, allow: "POST" }); response.end(); return; }
        if (denyUnlessBearer(request, response, token)) return;
        readJsonBody(request)
          .then((body) => osControlHandler("control", body && typeof body === "object" ? body : {}))
          .then((r) => replyJson(r && r.ok === false ? 400 : 200, r), replyErr);
        return;
      }

      if (url.pathname === "/quota") {
        if (quotaHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        const hours = Number(url.searchParams.get("hours") || 24) || 24;
        const fresh = url.searchParams.get("fresh") === "1";
        Promise.resolve(quotaHandler({ hours, fresh })).then((r) => replyJson(200, r), replyErr);
        return;
      }

      if (url.pathname === "/edge/status") {
        if (edgeHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        Promise.resolve(edgeHandler("status", {})).then((r) => replyJson(200, r), replyErr);
        return;
      }

      if (url.pathname === "/edge/triage") {
        if (edgeHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "POST") { response.writeHead(405, { ...cors, allow: "POST" }); response.end(); return; }
        if (denyUnlessBearer(request, response, token)) return;
        readJsonBody(request)
          .then((body) => edgeHandler("triage", body && typeof body === "object" ? body : {}))
          .then((r) => replyJson(200, r), replyErr);
        return;
      }

      if (url.pathname === "/swarms/telemetry") {
        if (microSwarmHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        Promise.resolve(microSwarmHandler("telemetry", {})).then((r) => replyJson(200, r), replyErr);
        return;
      }

      if (url.pathname === "/swarms/dispatch") {
        if (microSwarmHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "POST") { response.writeHead(405, { ...cors, allow: "POST" }); response.end(); return; }
        if (denyUnlessBearer(request, response, token)) return;
        readJsonBody(request)
          .then((body) => microSwarmHandler("dispatch", body && typeof body === "object" ? body : {}))
          .then((r) => replyJson(r && r.ok === false && r.status === "invalid_request" ? 400 : 200, r), replyErr);
        return;
      }

      if (url.pathname === "/sre/status") {
        if (sreHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "GET") { response.writeHead(405, { ...cors, allow: "GET" }); response.end(); return; }
        const fresh = url.searchParams.get("fresh") === "1";
        Promise.resolve(sreHandler("status", { fresh })).then((r) => replyJson(200, r), replyErr);
        return;
      }

      if (url.pathname === "/sre/self-heal") {
        if (sreHandler == null) { response.writeHead(404, cors); response.end(); return; }
        if (request.method !== "POST") { response.writeHead(405, { ...cors, allow: "POST" }); response.end(); return; }
        if (denyUnlessBearer(request, response, token)) return;
        readJsonBody(request)
          .then((body) => sreHandler("self-heal", body && typeof body === "object" ? body : {}))
          .then((r) => {
            const st = r && r.ok === false
              ? (r.status === "awaiting_prod_approval" ? 403 : r.status === "invalid_request" ? 400 : r.status === "offline" ? 503 : 200)
              : 200;
            replyJson(st, r);
          }, replyErr);
        return;
      }
    }

    if (request.url === "/speak") {
      if (!deskOriginAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (speakHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "POST" });
        response.end();
        return;
      }
      readJsonBody(request)
        .then((body) => {
          const text = typeof body?.text === "string" ? body.text.trim() : "";
          if (!text) {
            response.writeHead(400, { "content-type": "application/json" });
            response.end(JSON.stringify({ ok: false, error: "text required" }));
            return null;
          }
          const voice = typeof body?.voice === "string" && body.voice ? body.voice : undefined;
          const speed = Number.isFinite(Number(body?.speed)) && body?.speed != null
            ? Number(body.speed)
            : undefined;
          const slot = typeof body?.slot === "string" && /^[a-z0-9_-]{1,32}$/.test(body.slot) ? body.slot : undefined;
          return speakHandler({ text: text.slice(0, 2000), voice, speed, slot });
        })
        .then((result) => {
          if (result == null || response.headersSent) return;
          // A POLICY refusal (the owner muted the voice in the Cast pane) is a
          // decision, not an outage: 409 with the reason. 502 stays for a voice
          // service that failed. Measured 2026-10-14: awask-fanout.log's "desk did not
          // speak (HTTP 502)" lines traced to cast.json voice.muted, not to TTS.
          const status = result.ok === false ? (result.refused === "policy" ? 409 : 502) : 200;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify(result));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    if (request.url === "/space/verb") {
      if (!originAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      const handler = typeof spaceVerbHandler === "function" ? spaceVerbHandler() : null;
      if (handler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "POST" });
        response.end();
        return;
      }
      if (denyUnlessBearer(request, response, token)) return;
      void readJsonBody(request)
        .then((body) => handler({}, {
          nodeId: typeof body?.nodeId === "string" ? body.nodeId : "",
          verbId: typeof body?.verbId === "string" ? body.verbId : "",
          confirmed: body?.confirmed === true,
        }))
        .then((result) => {
          response.writeHead(200, { "content-type": "application/json" });
          response.end(JSON.stringify(result ?? { ok: false, error: "no verdict" }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          const status = error?.code === "BODY_TOO_LARGE" ? 413 : error?.code === "INVALID_JSON" ? 400 : 500;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    // prefetch away from an outage.
    if (request.url === "/fleet/status" || request.url.startsWith("/fleet/")) {
      if (!originAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (fleetHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      const [verb, query = ""] = request.url.slice("/fleet/".length).split("?");
      const isStatus = verb === "status";
      // GET /fleet/status?maxAgeMs=0 (or ?fresh=1) forces a live probe; without
      // it the 15 s cache answers. Measured 2026-09-18: the query was stripped
      // here and every caller got the cache while believing it had forced one.
      const params = new URLSearchParams(query);
      const fresh = isStatus && (params.get("maxAgeMs") === "0" || params.get("fresh") === "1");
      if ((isStatus && request.method !== "GET") || (!isStatus && request.method !== "POST")) {
        response.writeHead(405, { allow: isStatus ? "GET" : "POST" });
        response.end();
        return;
      }
      // status is a read; open only raises the owner's own window. Everything
      // else stops or starts containers and needs the bearer.
      if (!isStatus && verb !== "open" && denyUnlessBearer(request, response, token)) {
        return;
      }
      Promise.resolve()
        .then(() => fleetHandler(verb, { fresh }))
        .then((verdict) => {
          const status = verdict?.unknown ? 404 : verdict?.busy ? 409 : verdict?.cannotJudge ? 503 : 200;
          response.writeHead(status, { "content-type": "application/json" });
          response.end(JSON.stringify(verdict ?? { ok: false, error: "no verdict" }));
        })
        .catch((error) => {
          if (response.headersSent) return;
          response.writeHead(500, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        });
      return;
    }

    // Command chat over loopback: GET /command/history?limit=N, POST /command with
    // JSON body {text}. Same trust as /fleet — loopback, no foreign Origin. Every
    // request lands on main's ONE CommandAgent so windows, bridge, and MCP share
    // the same queue and history.
    if (request.url.startsWith("/command")) {
      if (!originAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (commandHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      if (request.url.startsWith("/command/history")) {
        if (request.method !== "GET") {
          response.writeHead(405, { allow: "GET" });
          response.end();
          return;
        }
        const url = new URL(`http://127.0.0.1${request.url}`);
        const limit = Number(url.searchParams.get("limit")) || 50;
        try {
          const history = commandHandler({ action: "history", limit });
          response.writeHead(200, { "content-type": "application/json" });
          // `items` is the contract awsh /command, adk desk history and the
          // window poll on ({id, at, source, text, reply, kind}); `history` stays
          // as an alias for the first build's callers.
          response.end(JSON.stringify({ items: history, history }));
        } catch (error) {
          response.writeHead(500, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        }
        return;
      }
      if (request.url === "/command/open") {
        // Raise the Command window for the owner (`game command`, `adk desk command --open`).
        if (request.method !== "POST") {
          response.writeHead(405, { allow: "POST" });
          response.end();
          return;
        }
        try {
          const opened = commandHandler({ action: "open" });
          response.writeHead(200, { "content-type": "application/json" });
          response.end(JSON.stringify(opened ?? { ok: true }));
        } catch (error) {
          response.writeHead(500, { "content-type": "application/json" });
          response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
        }
        return;
      }
      if (request.url === "/command") {
        if (request.method !== "POST") {
          response.writeHead(405, { allow: "POST" });
          response.end();
          return;
        }
        // A command runs `claude -p` as the owner from the repo root: bearer required.
        if (denyUnlessBearer(request, response, token)) {
          return;
        }
        void readJsonBody(request)
          .then((body) => {
            const text = String(body?.text ?? "");
            if (!text) {
              response.writeHead(400, { "content-type": "application/json" });
              response.end(JSON.stringify({ ok: false, error: "missing text field" }));
              return;
            }
            return commandHandler({ action: "send", text });
          })
          .then((result) => {
            // If result is a promise, wait for it (async run).
            // If it finishes within 25s, return 200. Otherwise 202 with id.
            if (result && typeof result.then === "function") {
              const timer = setTimeout(() => {
                if (!response.headersSent) {
                  response.writeHead(202, { "content-type": "application/json" });
                  response.end(JSON.stringify({ id: result.id ?? null }));
                }
              }, 25_000);
              result.then((res) => {
                if (!response.headersSent) {
                  clearTimeout(timer);
                  response.writeHead(200, { "content-type": "application/json" });
                  response.end(JSON.stringify({ ok: res.ok, id: res.id, reply: res.reply }));
                }
              }).catch((error) => {
                if (!response.headersSent) {
                  clearTimeout(timer);
                  response.writeHead(500, { "content-type": "application/json" });
                  response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
                }
              });
            } else {
              response.writeHead(200, { "content-type": "application/json" });
              response.end(JSON.stringify({ ok: result?.ok, id: result?.id, reply: result?.reply }));
            }
          })
          .catch((error) => {
            if (response.headersSent) return;
            if (error?.code === "BODY_TOO_LARGE") {
              response.writeHead(413, { "content-type": "application/json" });
              response.end(JSON.stringify({ ok: false, error: "Request body too large" }));
            } else if (error?.code === "INVALID_JSON") {
              response.writeHead(400, { "content-type": "application/json" });
              response.end(JSON.stringify({ ok: false, error: "Invalid JSON" }));
            } else {
              response.writeHead(500, { "content-type": "application/json" });
              response.end(JSON.stringify({ ok: false, error: error?.message || String(error) }));
            }
          });
        return;
      }
      response.writeHead(404);
      response.end();
      return;
    }

    if (request.url === "/mcp") {
      if (!originAllowed(origin)) {
        response.writeHead(403);
        response.end();
        return;
      }
      if (request.method !== "POST") {
        response.writeHead(405, { allow: "POST" });
        response.end();
        return;
      }
      if (mcpHandler == null) {
        response.writeHead(404);
        response.end();
        return;
      }
      void readJsonBody(request)
        .then((body) => mcpHandler(request, response, body))
        .catch((error) => {
          if (response.headersSent) return;
          if (error?.code === "BODY_TOO_LARGE") {
            jsonRpcError(response, 413, -32000, "Request body is too large");
          } else if (error?.code === "INVALID_JSON") {
            jsonRpcError(response, 400, -32700, "Parse error");
          } else {
            jsonRpcError(response, 500, -32603, "Internal server error");
          }
        });
      return;
    }

    if (request.method === "OPTIONS" && request.url === "/events" && deskOriginAllowed(origin)) {
      response.writeHead(204, {
        "access-control-allow-origin": origin,
        "access-control-allow-methods": "POST, OPTIONS",
        "access-control-allow-headers": "content-type",
        vary: "Origin",
      });
      response.end();
      return;
    }

    if (request.method !== "POST" || request.url !== "/events" || !deskOriginAllowed(origin)) {
      response.writeHead(404);
      response.end();
      return;
    }

    void readJsonBody(request)
      .then((body) => {
        const event = normalizeEvent(body);
        if (event == null) {
          response.writeHead(422);
          response.end();
          return;
        }
        if (event.type === "state") lastStateEvent = event;
        onEvent(event);
        response.writeHead(202, {
          ...(origin ? { "access-control-allow-origin": origin, vary: "Origin" } : {}),
          "content-type": "application/json",
        });
        response.end('{"accepted":true}');
      })
      .catch((error) => {
        if (response.headersSent) return;
        response.writeHead(error?.code === "BODY_TOO_LARGE" ? 413 : 400);
        response.end();
      });
  }

  const server = http.createServer((request, response) => handleRequest(request, response, null));
  server.on("upgrade", (req, socket, head) => {
    const pathname = String(req.url || "").split("?")[0];
    if (
      pathname === "/phone/stream"
      && typeof phoneStreamUpgrade === "function"
      && hostAllowed(req.headers.host, null)
      && deskOriginAllowed(req.headers.origin)
    ) {
      Promise.resolve(phoneStreamUpgrade(req, socket, head)).catch(() => {
        try { socket.destroy(); } catch { /* gone */ }
      });
      return;
    }
    try {
      const code = pathname === "/phone/stream" ? "403 Forbidden" : "404 Not Found";
      socket.write(`HTTP/1.1 ${code}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`);
      socket.destroy();
    } catch { /* gone */ }
  });

  return {
    getLastStateEvent: () => lastStateEvent,
    getWslListeners: () => activeWslServers.map((s) => ({ address: s.address, port: s.port, name: s.name })),
    listen: () =>
      new Promise((resolve, reject) => {
        server.once("error", reject);
        server.listen(port, host, () => {
          server.off("error", reject);
          const primaryAddr = server.address();
          const boundPort = primaryAddr && typeof primaryAddr === "object" ? primaryAddr.port : port;
          if (wslInterfaces.length === 0) {
            resolve(primaryAddr);
            return;
          }
          // Fail-soft secondary bind on Windows vEthernet (WSL) interface(s) so WSL2 NAT guests
          // can reach the bridge on the same port without ever risking primary 127.0.0.1 startup.
          Promise.all(wslInterfaces.map((iface) => new Promise((done) => {
            const extra = http.createServer((req, res) => handleRequest(req, res, iface));
            const onErr = () => {
              try { extra.close(); } catch { /* ignore */ }
              done();
            };
            extra.once("error", onErr);
            extra.listen(boundPort, iface.address, () => {
              extra.off("error", onErr);
              const addr = extra.address();
              activeWslServers.push({
                server: extra,
                name: iface.name,
                address: iface.address,
                port: addr && typeof addr === "object" ? addr.port : boundPort,
              });
              done();
            });
          }))).then(() => resolve(primaryAddr));
        });
      }),
    close: () =>
      Promise.all([
        new Promise((resolve, reject) => {
          server.close((error) => (error ? reject(error) : resolve()));
        }),
        ...activeWslServers.splice(0).map((entry) => new Promise((resolve) => {
          entry.server.close(() => resolve());
        })),
      ]).then(() => undefined),
  };
}

module.exports = {
  ANIMATIONS,
  DEFAULT_PORT,
  bearerOk,
  createBridgeServer,
  detectWslHostInterfaces,
  ipInSubnet,
  isPrivateIpv4,
  parseIpv4,
  readBridgeToken,
  readDeskGatePolicy,
  resolveDeskGatePath,
  matchesAnyGlob,
  remoteAllowedForInterface,
  copilotSessionOriginAllowed,
  decisionsReadOriginAllowed,
  deskOriginAllowed,
  extensionOriginAllowed,
  hostAllowed,
  isVoiceState,
  normalizeEvent,
  originAllowed,
  PINNED_EXTENSION_ID,
  STORE_EXTENSION_ID,
  trustedExtensionOrigins,
};
