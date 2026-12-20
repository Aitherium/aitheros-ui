"use strict";

/**
 * phone-stream.cjs -- Zero-ADB, zero-USB, zero-mDNS live Virtual Phone transport.
 *
 * Pure-Node RFC 6455 WebSocket upgrade + binary H.264 / JSON control hub mounted
 * directly on phone-link.cjs's HTTP server (`GET /link/screen`).
 *
 * Security:
 *   - Rejects browser `Origin` headers (403).
 *   - Reuses phone-link.cjs's exact Ed25519 `X-Aither-Device-Hello` verification;
 *     only a pinned, enrolled phone may upgrade to `/link/screen`.
 *
 * Wire format:
 *   - Phone -> PC binary frames (H.264 Annex-B from Android MediaProjection + MediaCodec):
 *       [0]     uint8   flags (bit 0 = codec config SPS/PPS, bit 1 = keyframe IDR)
 *       [1..8]  uint64  pts in microseconds (big-endian)
 *       [9..10] uint16  width  (big-endian)
 *       [11..12] uint16 height (big-endian)
 *       [13..]  bytes   raw H.264 Annex-B NAL payload
 *   - Phone -> PC text JSON frames:
 *       hello | screen-state | notify.push | notify.removed | notify.sync | clipboard | apps.sync | screen.snapshot
 *   - PC -> Phone text JSON frames:
 *       screen.start | screen.stop | touch | scroll | key | text | clipboard |
 *       back | home | recents | notifications | rotate | power | open-app | notify.cmd | apps.list
 */

const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
const MAX_FRAME_BYTES = 4 * 1024 * 1024;
const VIDEO_HEADER_BYTES = 13;
const PKG_RE = /^[A-Za-z][A-Za-z0-9_.]*$/;
const B64_RE = /^[A-Za-z0-9+/=]+$/;
const MAX_APPS = 300;
const MAX_ICON_B64 = 96 * 1024;
const MAX_VIEWER_BACKPRESSURE = 512 * 1024;

function normalizeAppEntry(raw) {
  if (!raw || typeof raw !== "object") return null;
  const pkg = String(raw.pkg || raw.packageName || "").trim().slice(0, 160);
  if (!PKG_RE.test(pkg)) return null;
  const fallbackLabel = pkg.split(".").pop() || pkg;
  // eslint-disable-next-line no-control-regex -- strip control chars from display label
  const rawLabel = String(raw.label || raw.name || fallbackLabel).replace(/[\x00-\x1f\x7f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 80);
  const label = rawLabel || fallbackLabel;
  const category = String(raw.category || "other").toLowerCase().replace(/[^a-z0-9_-]/g, "").slice(0, 32) || "other";
  let iconB64 = "";
  if (typeof raw.iconB64 === "string" && raw.iconB64) {
    const stripped = raw.iconB64.replace(/^data:image\/[a-z0-9.+-]+;base64,/i, "").replace(/\s+/g, "");
    if (stripped.length <= MAX_ICON_B64 && B64_RE.test(stripped)) iconB64 = stripped;
  }
  return { pkg, label, category, iconB64 };
}

function normalizeAppsList(list) {
  if (!Array.isArray(list)) return [];
  const byPkg = new Map();
  for (const item of list) {
    const norm = normalizeAppEntry(item);
    if (!norm) continue;
    byPkg.set(norm.pkg, norm);
    if (byPkg.size >= MAX_APPS) break;
  }
  return [...byPkg.values()].sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: "base" }));
}

/** Persistent mode-600 phone app drawer cache (`<dataDir>/phone-link/apps-cache.json`). */
class AppsCacheStore {
  constructor(file) {
    this.file = file || "";
    this.data = this._load();
  }

  _load() {
    if (!this.file) return { lastDeviceId: "", byDevice: {} };
    try {
      const parsed = JSON.parse(fs.readFileSync(this.file, "utf8"));
      if (parsed && typeof parsed === "object" && parsed.byDevice && typeof parsed.byDevice === "object") {
        const byDevice = {};
        for (const [id, entry] of Object.entries(parsed.byDevice)) {
          if (!entry || typeof entry !== "object") continue;
          byDevice[id] = {
            deviceId: String(entry.deviceId || id),
            model: String(entry.model || "Phone").slice(0, 60),
            source: String(entry.source || "cache"),
            updatedAt: Number(entry.updatedAt) || 0,
            apps: normalizeAppsList(entry.apps),
          };
        }
        return { lastDeviceId: String(parsed.lastDeviceId || ""), byDevice };
      }
    } catch { /* no cache yet */ }
    return { lastDeviceId: "", byDevice: {} };
  }

  _save() {
    if (!this.file) return;
    try {
      fs.mkdirSync(path.dirname(this.file), { recursive: true, mode: 0o700 });
      const tmp = `${this.file}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify(this.data, null, 1), { mode: 0o600 });
      fs.renameSync(tmp, this.file);
    } catch { /* best-effort persistence */ }
  }

  set(deviceId, rawApps, { model = "Phone", source = "phone", updatedAt = Date.now() } = {}) {
    const id = String(deviceId || "_default").slice(0, 96);
    const apps = normalizeAppsList(rawApps);
    this.data.byDevice[id] = {
      deviceId: id,
      model: String(model || "Phone").slice(0, 60),
      source: String(source || "phone"),
      updatedAt: Number(updatedAt) || Date.now(),
      apps,
    };
    this.data.lastDeviceId = id;
    this._save();
    return this.data.byDevice[id];
  }

  get(deviceId = "") {
    const id = String(deviceId || "").trim();
    if (id && this.data.byDevice[id]) return this.data.byDevice[id];
    if (this.data.lastDeviceId && this.data.byDevice[this.data.lastDeviceId]) {
      return this.data.byDevice[this.data.lastDeviceId];
    }
    const first = Object.values(this.data.byDevice)[0];
    return first || { deviceId: "", model: "", source: "none", updatedAt: 0, apps: [] };
  }

  clear(deviceId) {
    const id = String(deviceId || "").trim();
    if (!id || !this.data.byDevice[id]) return false;
    delete this.data.byDevice[id];
    if (this.data.lastDeviceId === id) {
      this.data.lastDeviceId = Object.keys(this.data.byDevice)[0] || "";
    }
    this._save();
    return true;
  }
}

function wsAcceptKey(clientKey) {
  return nodeCrypto.createHash("sha1").update(String(clientKey || "").trim() + WS_GUID).digest("base64");
}

/** Encode one unmasked RFC 6455 server->client frame. */
function encodeWsFrame(opcode, payload = Buffer.alloc(0)) {
  const data = Buffer.isBuffer(payload) ? payload : Buffer.from(String(payload), "utf8");
  const len = data.length;
  let header;
  if (len < 126) {
    header = Buffer.alloc(2);
    header[0] = 0x80 | (opcode & 0x0f);
    header[1] = len;
  } else if (len < 65536) {
    header = Buffer.alloc(4);
    header[0] = 0x80 | (opcode & 0x0f);
    header[1] = 126;
    header.writeUInt16BE(len, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = 0x80 | (opcode & 0x0f);
    header[1] = 127;
    header.writeBigUInt64BE(BigInt(len), 2);
  }
  return Buffer.concat([header, data]);
}

/** Encode one masked RFC 6455 client->server frame (used in tests and tooling). */
function encodeClientWsFrame(opcode, payload = Buffer.alloc(0), maskKey = nodeCrypto.randomBytes(4)) {
  const data = Buffer.isBuffer(payload) ? payload : Buffer.from(String(payload), "utf8");
  const len = data.length;
  let header;
  if (len < 126) {
    header = Buffer.alloc(2);
    header[0] = 0x80 | (opcode & 0x0f);
    header[1] = 0x80 | len;
  } else if (len < 65536) {
    header = Buffer.alloc(4);
    header[0] = 0x80 | (opcode & 0x0f);
    header[1] = 0x80 | 126;
    header.writeUInt16BE(len, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = 0x80 | (opcode & 0x0f);
    header[1] = 0x80 | 127;
    header.writeBigUInt64BE(BigInt(len), 2);
  }
  const masked = Buffer.allocUnsafe(len);
  for (let i = 0; i < len; i += 1) masked[i] = data[i] ^ maskKey[i & 3];
  return Buffer.concat([header, maskKey, masked]);
}

/** Incremental RFC 6455 frame parser (handles fragmented TCP reads and multi-frame chunks). */
function createWsParser(onFrame, onError = () => {}) {
  let buf = Buffer.alloc(0);
  let fragOpcode = 0;
  let fragChunks = [];

  return function push(chunk) {
    if (!chunk || !chunk.length) return;
    buf = buf.length ? Buffer.concat([buf, chunk]) : Buffer.from(chunk);

    while (buf.length >= 2) {
      const b0 = buf[0];
      const b1 = buf[1];
      const fin = Boolean(b0 & 0x80);
      const opcode = b0 & 0x0f;
      const masked = Boolean(b1 & 0x80);
      let len = b1 & 0x7f;
      let offset = 2;

      if (len === 126) {
        if (buf.length < 4) return;
        len = buf.readUInt16BE(2);
        offset = 4;
      } else if (len === 127) {
        if (buf.length < 10) return;
        const big = buf.readBigUInt64BE(2);
        if (big > BigInt(MAX_FRAME_BYTES)) {
          onError(new Error("WebSocket frame too large"));
          buf = Buffer.alloc(0);
          return;
        }
        len = Number(big);
        offset = 10;
      }
      if (len > MAX_FRAME_BYTES) {
        onError(new Error("WebSocket frame too large"));
        buf = Buffer.alloc(0);
        return;
      }

      const maskLen = masked ? 4 : 0;
      if (buf.length < offset + maskLen + len) return;

      let payload;
      if (masked) {
        const mask = buf.subarray(offset, offset + 4);
        const raw = buf.subarray(offset + 4, offset + 4 + len);
        payload = Buffer.allocUnsafe(len);
        for (let i = 0; i < len; i += 1) payload[i] = raw[i] ^ mask[i & 3];
      } else {
        payload = Buffer.from(buf.subarray(offset, offset + len));
      }
      buf = buf.subarray(offset + maskLen + len);

      // Control frames (0x8..0xF) are never fragmented
      if (opcode >= 0x8) {
        onFrame({ opcode, payload });
        continue;
      }
      if (opcode !== 0x0) {
        if (fin) {
          onFrame({ opcode, payload });
        } else {
          fragOpcode = opcode;
          fragChunks = [payload];
        }
      } else if (fragOpcode) {
        fragChunks.push(payload);
        if (fin) {
          const full = Buffer.concat(fragChunks);
          const op = fragOpcode;
          fragOpcode = 0;
          fragChunks = [];
          onFrame({ opcode: op, payload: full });
        }
      }
    }
  };
}

/** Encode one 13-byte header + H.264 Annex-B NAL payload. */
function encodeVideoPacket({ config = false, key = false, pts = 0, width = 0, height = 0, data }) {
  const nal = Buffer.isBuffer(data) ? data : Buffer.from(data || []);
  const hdr = Buffer.alloc(VIDEO_HEADER_BYTES);
  hdr[0] = (config ? 1 : 0) | (key ? 2 : 0);
  hdr.writeBigUInt64BE(BigInt(Math.max(0, Math.trunc(Number(pts) || 0))), 1);
  hdr.writeUInt16BE(Math.max(0, Math.min(65535, Number(width) || 0)), 9);
  hdr.writeUInt16BE(Math.max(0, Math.min(65535, Number(height) || 0)), 11);
  return Buffer.concat([hdr, nal]);
}

/** Parse one 13-byte header + H.264 Annex-B NAL payload. Returns null if invalid. */
function parseVideoPacket(buf) {
  if (!Buffer.isBuffer(buf) || buf.length <= VIDEO_HEADER_BYTES) return null;
  const flags = buf[0];
  const pts = Number(buf.readBigUInt64BE(1));
  const width = buf.readUInt16BE(9);
  const height = buf.readUInt16BE(11);
  const data = new Uint8Array(buf.subarray(VIDEO_HEADER_BYTES));
  return {
    config: Boolean(flags & 1),
    key: Boolean(flags & 2),
    pts,
    width,
    height,
    data,
  };
}

function rejectUpgrade(socket, status, reason) {
  try {
    socket.write(`HTTP/1.1 ${status} ${reason}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n`);
    socket.destroy();
  } catch { /* socket already closed */ }
}

/**
 * Live zero-ADB phone stream & control hub.
 */
function createPhoneStreamHub({
  dataDir = "",
  onEvent = () => {},
  onNotifyPush = () => {},
  onNotifyRemoved = () => {},
  onNotifySync = () => {},
  onAppsSync = () => {},
  onChange = () => {},
  now = () => Date.now(),
} = {}) {
  /** deviceId -> { deviceId, model, transport, socket, connectedAt, lastSeenAt, live, width, height, capabilities } */
  const peers = new Map();
  /** Desktop Anywhere browser viewer WebSocket sockets */
  const viewers = new Set();
  const appsStore = new AppsCacheStore(dataDir ? path.join(dataDir, "phone-link", "apps-cache.json") : "");
  let activeDeviceId = "";
  let frameSeq = 0;
  let lastConfig = null; // { data: Buffer, width, height, pts, deviceId, at }
  let lastKeyframe = null; // { data: Buffer, width, height, pts, deviceId, at }
  let lastJpeg = null; // { data: Buffer, mime, width, height, deviceId, at }
  let externalMeta = { deviceId: "", model: "", state: "stopped", width: 0, height: 0 };

  function activePeer(deviceId = "") {
    if (deviceId && peers.has(deviceId)) return peers.get(deviceId);
    if (activeDeviceId && peers.has(activeDeviceId)) return peers.get(activeDeviceId);
    const first = peers.values().next().value;
    return first || null;
  }

  function broadcastViewerText(obj) {
    if (!viewers.size) return;
    const frame = encodeWsFrame(0x1, JSON.stringify(obj));
    for (const sock of [...viewers]) {
      if (sock.destroyed) { viewers.delete(sock); continue; }
      if (sock.writableLength > MAX_VIEWER_BACKPRESSURE) continue;
      try { sock.write(frame); } catch { viewers.delete(sock); }
    }
  }

  function broadcastViewerBinary(packetBuf, { critical = false } = {}) {
    if (!viewers.size) return;
    const frame = encodeWsFrame(0x2, packetBuf);
    for (const sock of [...viewers]) {
      if (sock.destroyed) { viewers.delete(sock); continue; }
      if (!critical && sock.writableLength > MAX_VIEWER_BACKPRESSURE) continue;
      try { sock.write(frame); } catch { viewers.delete(sock); }
    }
  }

  function recordVideoPacket(pkt, deviceId = "") {
    frameSeq += 1;
    const at = now();
    const rawBuf = Buffer.isBuffer(pkt.data) ? pkt.data : Buffer.from(pkt.data || []);
    const wireBuf = encodeVideoPacket({
      config: Boolean(pkt.config),
      key: Boolean(pkt.key),
      pts: pkt.pts,
      width: pkt.width,
      height: pkt.height,
      data: rawBuf,
    });
    if (pkt.config) {
      lastConfig = { data: rawBuf, wire: wireBuf, width: pkt.width || 0, height: pkt.height || 0, pts: pkt.pts || 0, deviceId, at };
    }
    if (pkt.key) {
      lastKeyframe = { data: rawBuf, wire: wireBuf, width: pkt.width || 0, height: pkt.height || 0, pts: pkt.pts || 0, deviceId, at };
    }
    broadcastViewerBinary(wireBuf, { critical: Boolean(pkt.config || pkt.key) });
  }

  function status() {
    const p = activePeer();
    const cachedApps = appsStore.get(p ? p.deviceId : "");
    if (!p) {
      return {
        connected: false,
        state: "stopped",
        mode: "native",
        deviceId: "",
        model: "",
        transport: "",
        width: 0,
        height: 0,
        appsCount: cachedApps.apps.length,
        frameSeq,
        viewers: viewers.size,
        capabilities: { screen: false, control: false, notifications: false, apps: false },
      };
    }
    return {
      connected: true,
      state: p.live ? "live" : "ready",
      mode: "native",
      deviceId: p.deviceId,
      model: p.model,
      transport: p.transport,
      width: p.width,
      height: p.height,
      appsCount: cachedApps.apps.length,
      frameSeq,
      viewers: viewers.size,
      capabilities: { ...p.capabilities },
    };
  }

  function connectedPhones() {
    return [...peers.values()].map((p) => ({
      deviceId: p.deviceId,
      model: p.model,
      transport: p.transport,
      connectedAt: p.connectedAt,
      live: p.live,
      width: p.width,
      height: p.height,
      capabilities: { ...p.capabilities },
    }));
  }

  function sendControl(msg, deviceId = "") {
    const p = activePeer(deviceId);
    if (!p || !p.socket || p.socket.destroyed) return false;
    try {
      p.socket.write(encodeWsFrame(0x1, JSON.stringify(msg)));
      return true;
    } catch {
      return false;
    }
  }

  function requestApps(deviceId = "") {
    return sendControl({ kind: "apps.list" }, deviceId);
  }

  function syncApps(deviceId, rawApps, { model = "", source = "phone" } = {}) {
    const p = activePeer(deviceId);
    const id = String(deviceId || (p && p.deviceId) || "_default");
    const entry = appsStore.set(id, rawApps, {
      model: model || (p && p.model) || "Phone",
      source,
      updatedAt: now(),
    });
    broadcastViewerText({ kind: "apps.sync", deviceId: entry.deviceId, apps: entry.apps, updatedAt: entry.updatedAt });
    onChange();
    return entry;
  }

  function listApps(deviceId = "") {
    const p = activePeer(deviceId);
    const entry = appsStore.get(deviceId || (p && p.deviceId) || "");
    return {
      deviceId: entry.deviceId,
      model: entry.model,
      source: entry.source,
      updatedAt: entry.updatedAt,
      apps: entry.apps.map((a) => ({ ...a })),
    };
  }

  function setSnapshotImage({ data, mime = "image/jpeg", width = 0, height = 0, deviceId = "" } = {}) {
    let buf = null;
    if (Buffer.isBuffer(data)) buf = data;
    else if (typeof data === "string" && data) {
      const cleaned = data.replace(/^data:image\/[a-z0-9.+-]+;base64,/i, "").replace(/\s+/g, "");
      if (cleaned && cleaned.length <= MAX_FRAME_BYTES && B64_RE.test(cleaned)) {
        buf = Buffer.from(cleaned, "base64");
      }
    }
    if (!buf || !buf.length || buf.length > MAX_FRAME_BYTES) return false;
    const cleanMime = mime === "image/png" ? "image/png" : "image/jpeg";
    const p = activePeer(deviceId);
    lastJpeg = {
      data: buf,
      mime: cleanMime,
      width: Number(width) || (p && p.width) || externalMeta.width || 0,
      height: Number(height) || (p && p.height) || externalMeta.height || 0,
      deviceId: String(deviceId || (p && p.deviceId) || externalMeta.deviceId || ""),
      at: now(),
    };
    broadcastViewerText({
      kind: "screen.snapshot",
      mime: lastJpeg.mime,
      width: lastJpeg.width,
      height: lastJpeg.height,
      imageB64: lastJpeg.data.toString("base64"),
      updatedAt: lastJpeg.at,
    });
    return true;
  }

  function latestSnapshot() {
    const p = activePeer();
    const width = (p && p.width) || (lastKeyframe && lastKeyframe.width) || (lastJpeg && lastJpeg.width) || externalMeta.width || 0;
    const height = (p && p.height) || (lastKeyframe && lastKeyframe.height) || (lastJpeg && lastJpeg.height) || externalMeta.height || 0;
    const state = p ? (p.live ? "live" : "ready") : externalMeta.state;
    const updatedAt = Math.max(
      (lastKeyframe && lastKeyframe.at) || 0,
      (lastJpeg && lastJpeg.at) || 0,
      (lastConfig && lastConfig.at) || 0,
    );
    return {
      ok: true,
      available: Boolean(lastKeyframe || lastJpeg),
      deviceId: (p && p.deviceId) || externalMeta.deviceId || (lastKeyframe && lastKeyframe.deviceId) || "",
      model: (p && p.model) || externalMeta.model || "",
      state,
      live: state === "live",
      width,
      height,
      frameSeq,
      viewers: viewers.size,
      hasConfig: Boolean(lastConfig),
      hasKeyframe: Boolean(lastKeyframe),
      hasImage: Boolean(lastJpeg),
      mime: lastJpeg ? lastJpeg.mime : "",
      updatedAt,
      h264ConfigB64: lastConfig ? lastConfig.data.toString("base64") : "",
      keyframeB64: lastKeyframe ? lastKeyframe.data.toString("base64") : "",
      imageB64: lastJpeg ? lastJpeg.data.toString("base64") : "",
    };
  }

  function latestSnapshotBuffer() {
    if (!lastJpeg || !lastJpeg.data) return null;
    return { buffer: lastJpeg.data, mime: lastJpeg.mime, width: lastJpeg.width, height: lastJpeg.height, updatedAt: lastJpeg.at };
  }

  /** Forward external (e.g. ADB scrcpy) video session/frames into the Desktop Anywhere relay & snapshot cache. */
  function ingestExternalEvent(ev) {
    if (!ev || typeof ev !== "object") return;
    if (ev.type === "session") {
      externalMeta = {
        ...externalMeta,
        model: String(ev.deviceName || externalMeta.model || "Phone"),
        width: Number(ev.width) || externalMeta.width || 1080,
        height: Number(ev.height) || externalMeta.height || 2340,
        state: "live",
      };
      broadcastViewerText({
        kind: "session",
        deviceId: externalMeta.deviceId,
        model: externalMeta.model,
        state: "live",
        width: externalMeta.width,
        height: externalMeta.height,
        frameSeq,
      });
    } else if (ev.type === "status") {
      externalMeta = {
        ...externalMeta,
        deviceId: String(ev.serial || ev.deviceId || externalMeta.deviceId || ""),
        state: String(ev.state || "stopped"),
      };
      broadcastViewerText({ kind: "screen-state", live: externalMeta.state === "live", state: externalMeta.state, width: externalMeta.width, height: externalMeta.height });
    } else if (ev.type === "frame" && ev.data) {
      recordVideoPacket({
        config: Boolean(ev.config),
        key: Boolean(ev.key),
        pts: Number(ev.pts) || 0,
        width: externalMeta.width || 1080,
        height: externalMeta.height || 2340,
        data: ev.data,
      }, externalMeta.deviceId);
    }
  }

  function startScreen(opts = {}, deviceId = "") {
    return sendControl({
      kind: "screen.start",
      maxSize: Number(opts.maxSize) || 1280,
      fps: Number(opts.fps) || 60,
      bitrate: Number(opts.bitrate) || 6_000_000,
    }, deviceId);
  }

  function stopScreen(deviceId = "") {
    const p = activePeer(deviceId);
    if (p) {
      p.live = false;
      onEvent({ type: "status", state: "stopped", mode: "native", deviceId: p.deviceId });
      broadcastViewerText({ kind: "screen-state", live: false, state: "stopped", deviceId: p.deviceId });
      onChange();
    }
    return sendControl({ kind: "screen.stop" }, deviceId);
  }

  function sendInput(ev, deviceId = "") {
    if (!ev || typeof ev !== "object") return false;
    const p = activePeer(deviceId);
    if (!p) return false;
    const allowed = new Set([
      "touch", "scroll", "key", "text", "clipboard",
      "back", "home", "recents", "notifications", "rotate", "power", "open-app", "start-app",
    ]);
    if (!allowed.has(ev.kind)) return false;
    return sendControl({
      ...ev,
      kind: ev.kind === "start-app" ? "open-app" : ev.kind,
      screenW: p.width || undefined,
      screenH: p.height || undefined,
    }, p.deviceId);
  }

  function pushNotifyCommand(deviceId, cmd) {
    const p = activePeer(deviceId);
    if (!p || !cmd || typeof cmd !== "object") return false;
    return sendControl({ ...cmd, cmd: cmd.cmd || cmd.kind || "dismiss", kind: "notify.cmd" }, p.deviceId);
  }

  /**
   * Desktop Anywhere browser viewer WebSocket relay (mounted on loopback `:47931/phone/stream`).
   * Immediately replays the latest H.264 config + keyframe (or snapshot) and forwards viewer
   * touch/scroll/nav/open-app JSON events back to the active phone.
   */
  function handleViewerUpgrade(req, socket, head, { onInput = null, onControl = null } = {}) {
    const wsKey = req && req.headers && req.headers["sec-websocket-key"];
    if (typeof wsKey !== "string" || !wsKey.trim()) return rejectUpgrade(socket, 400, "Bad Request");
    const accept = wsAcceptKey(wsKey);
    socket.write(
      "HTTP/1.1 101 Switching Protocols\r\n"
      + "Upgrade: websocket\r\n"
      + "Connection: Upgrade\r\n"
      + `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
    );
    if (typeof socket.setNoDelay === "function") socket.setNoDelay(true);
    viewers.add(socket);

    try {
      const st = status();
      socket.write(encodeWsFrame(0x1, JSON.stringify({
        kind: "session",
        ...st,
        appsCount: listApps().apps.length,
        hasConfig: Boolean(lastConfig),
        hasKeyframe: Boolean(lastKeyframe),
        hasImage: Boolean(lastJpeg),
      })));
      if (lastConfig && lastConfig.wire) socket.write(encodeWsFrame(0x2, lastConfig.wire));
      if (lastKeyframe && lastKeyframe.wire) socket.write(encodeWsFrame(0x2, lastKeyframe.wire));
      if (lastJpeg && lastJpeg.data && !st.live) {
        socket.write(encodeWsFrame(0x1, JSON.stringify({
          kind: "screen.snapshot",
          mime: lastJpeg.mime,
          width: lastJpeg.width,
          height: lastJpeg.height,
          imageB64: lastJpeg.data.toString("base64"),
          updatedAt: lastJpeg.at,
        })));
      }
    } catch { /* socket closed immediately */ }

    const parser = createWsParser(({ opcode, payload }) => {
      if (opcode === 0x8) {
        try { socket.write(encodeWsFrame(0x8, Buffer.alloc(0))); } catch { /* ignore */ }
        socket.end();
        return;
      }
      if (opcode === 0x9) {
        try { socket.write(encodeWsFrame(0xa, payload)); } catch { /* ignore */ }
        return;
      }
      if (opcode !== 0x1) return;
      let msg;
      try { msg = JSON.parse(payload.toString("utf8")); } catch { return; }
      if (!msg || typeof msg !== "object") return;
      if (msg.kind === "screen.start") {
        if (typeof onControl === "function") onControl(msg);
        else startScreen(msg);
      } else if (msg.kind === "screen.stop") {
        if (typeof onControl === "function") onControl(msg);
        else stopScreen();
      } else if (msg.kind === "apps.list") {
        requestApps();
      } else if (typeof onInput === "function") {
        onInput(msg);
      } else {
        sendInput(msg);
      }
    }, () => {
      try { socket.destroy(); } catch { /* ignore */ }
    });

    const cleanup = () => { viewers.delete(socket); };
    socket.on("data", parser);
    socket.on("close", cleanup);
    socket.on("error", cleanup);
    if (head && head.length) parser(head);
    return true;
  }

  async function handleUpgrade(req, socket, head, { transport = "mesh", authenticate, modelFor = () => "Phone" } = {}) {
    const route = String(req.url || "").split("?")[0];
    if (route !== "/link/screen") return rejectUpgrade(socket, 404, "Not Found");
    if (req.headers.origin) return rejectUpgrade(socket, 403, "Forbidden");
    const wsKey = req.headers["sec-websocket-key"];
    if (typeof wsKey !== "string" || !wsKey.trim()) return rejectUpgrade(socket, 400, "Bad Request");
    if (typeof authenticate !== "function") return rejectUpgrade(socket, 500, "Internal Server Error");

    let who;
    try {
      who = await authenticate(req.headers["x-aither-device-hello"]);
    } catch {
      return rejectUpgrade(socket, 401, "Unauthorized");
    }
    if (!who || who.error) return rejectUpgrade(socket, (who && who.status) || 401, "Unauthorized");
    if (!who.pinned) return rejectUpgrade(socket, 403, "Forbidden");

    const accept = wsAcceptKey(wsKey);
    socket.write(
      "HTTP/1.1 101 Switching Protocols\r\n"
      + "Upgrade: websocket\r\n"
      + "Connection: Upgrade\r\n"
      + `Sec-WebSocket-Accept: ${accept}\r\n`
      + `X-Aither-Transport: ${transport}\r\n\r\n`,
    );
    if (typeof socket.setNoDelay === "function") socket.setNoDelay(true);

    // Replace any stale connection from the same phone
    const old = peers.get(who.deviceId);
    if (old && old.socket && !old.socket.destroyed) {
      try { old.socket.destroy(); } catch { /* ignore */ }
    }

    const peer = {
      deviceId: who.deviceId,
      model: String(modelFor(who.deviceId) || "Phone").slice(0, 60),
      transport,
      socket,
      connectedAt: now(),
      lastSeenAt: now(),
      live: false,
      width: 0,
      height: 0,
      capabilities: { screen: true, control: false, notifications: false, apps: true },
    };
    peers.set(who.deviceId, peer);
    activeDeviceId = who.deviceId;
    onChange();

    const meta = () => ({
      deviceId: peer.deviceId,
      serial: "",
      model: peer.model,
      transport: peer.transport,
    });

    const parser = createWsParser(({ opcode, payload }) => {
      peer.lastSeenAt = now();
      if (opcode === 0x8) {
        try { socket.write(encodeWsFrame(0x8, Buffer.alloc(0))); } catch { /* ignore */ }
        socket.end();
        return;
      }
      if (opcode === 0x9) {
        try { socket.write(encodeWsFrame(0xa, payload)); } catch { /* ignore */ }
        return;
      }
      if (opcode === 0xa) return; // pong
      if (opcode === 0x2) {
        const pkt = parseVideoPacket(payload);
        if (!pkt) return;
        const dimsChanged = (pkt.width && pkt.width !== peer.width) || (pkt.height && pkt.height !== peer.height);
        if (pkt.width) peer.width = pkt.width;
        if (pkt.height) peer.height = pkt.height;
        if (!peer.live || dimsChanged) {
          peer.live = true;
          const sessionEv = {
            type: "session",
            deviceName: peer.model,
            width: peer.width || 1080,
            height: peer.height || 2340,
            mode: "native",
          };
          onEvent(sessionEv);
          onEvent({ type: "status", state: "live", mode: "native", deviceId: peer.deviceId });
          broadcastViewerText({
            kind: "session",
            deviceId: peer.deviceId,
            model: peer.model,
            state: "live",
            width: peer.width || 1080,
            height: peer.height || 2340,
            frameSeq,
          });
          onChange();
        }
        recordVideoPacket({
          config: pkt.config,
          key: pkt.key,
          pts: pkt.pts,
          width: peer.width || pkt.width || 1080,
          height: peer.height || pkt.height || 2340,
          data: pkt.data,
        }, peer.deviceId);
        onEvent({
          type: "frame",
          config: pkt.config,
          key: pkt.key,
          pts: pkt.pts,
          data: pkt.data,
        });
        return;
      }
      if (opcode === 0x1) {
        let msg;
        try { msg = JSON.parse(payload.toString("utf8")); } catch { return; }
        if (!msg || typeof msg !== "object") return;
        if (msg.kind === "hello") {
          if (msg.model) peer.model = String(msg.model).slice(0, 60);
          if (Number(msg.width) > 0) peer.width = Number(msg.width);
          if (Number(msg.height) > 0) peer.height = Number(msg.height);
          if (msg.capabilities && typeof msg.capabilities === "object") {
            peer.capabilities = {
              screen: msg.capabilities.screen !== false,
              control: Boolean(msg.capabilities.control),
              notifications: Boolean(msg.capabilities.notifications),
              apps: msg.capabilities.apps !== false,
            };
          }
          if (Array.isArray(msg.apps)) {
            const synced = syncApps(peer.deviceId, msg.apps, { model: peer.model, source: "wireless" });
            void Promise.resolve(onAppsSync(synced.apps, meta())).catch(() => {});
          } else {
            requestApps(peer.deviceId);
          }
          broadcastViewerText({ kind: "session", ...status() });
          onChange();
        } else if (msg.kind === "screen-state") {
          const wasLive = peer.live;
          peer.live = Boolean(msg.live);
          if (Number(msg.width) > 0) peer.width = Number(msg.width);
          if (Number(msg.height) > 0) peer.height = Number(msg.height);
          if (peer.live) {
            onEvent({ type: "session", deviceName: peer.model, width: peer.width || 1080, height: peer.height || 2340, mode: "native" });
          }
          if (wasLive !== peer.live) {
            onEvent({ type: "status", state: peer.live ? "live" : "stopped", mode: "native", deviceId: peer.deviceId });
          }
          broadcastViewerText({ kind: "screen-state", live: peer.live, state: peer.live ? "live" : "stopped", width: peer.width, height: peer.height, deviceId: peer.deviceId });
          onChange();
        } else if (msg.kind === "apps.sync" && Array.isArray(msg.apps)) {
          const synced = syncApps(peer.deviceId, msg.apps, { model: peer.model, source: "wireless" });
          void Promise.resolve(onAppsSync(synced.apps, meta())).catch(() => {});
        } else if (msg.kind === "screen.snapshot") {
          const b64 = msg.jpegB64 || msg.pngB64 || msg.imageB64 || msg.data || "";
          const mime = msg.mime || (msg.pngB64 ? "image/png" : "image/jpeg");
          setSnapshotImage({ data: b64, mime, width: msg.width || peer.width, height: msg.height || peer.height, deviceId: peer.deviceId });
        } else if (msg.kind === "notify.push" && msg.notification) {
          void Promise.resolve(onNotifyPush(msg.notification, meta())).catch(() => {});
        } else if (msg.kind === "notify.removed" && msg.key) {
          void Promise.resolve(onNotifyRemoved(String(msg.key))).catch(() => {});
        } else if (msg.kind === "notify.sync" && Array.isArray(msg.notifications)) {
          void Promise.resolve(onNotifySync(msg.notifications, meta())).catch(() => {});
        } else if (msg.kind === "clipboard" && typeof msg.text === "string") {
          onEvent({ type: "clipboard", text: msg.text });
        }
      }
    }, () => {
      try { socket.destroy(); } catch { /* ignore */ }
    });

    const cleanup = () => {
      if (peers.get(who.deviceId) === peer) {
        const wasLive = peer.live;
        peers.delete(who.deviceId);
        if (activeDeviceId === who.deviceId) {
          const next = peers.keys().next().value;
          activeDeviceId = next || "";
        }
        if (wasLive) onEvent({ type: "status", state: "stopped", mode: "native", deviceId: who.deviceId });
        broadcastViewerText({ kind: "screen-state", live: false, state: "stopped", deviceId: who.deviceId });
        onChange();
      }
    };
    socket.on("data", parser);
    socket.on("close", cleanup);
    socket.on("error", cleanup);
    if (head && head.length) parser(head);
    return true;
  }

  function closeAll() {
    for (const p of peers.values()) {
      try { p.socket.destroy(); } catch { /* ignore */ }
    }
    peers.clear();
    for (const v of viewers) {
      try { v.destroy(); } catch { /* ignore */ }
    }
    viewers.clear();
    activeDeviceId = "";
  }

  return {
    handleUpgrade,
    handleViewerUpgrade,
    status,
    connectedPhones,
    sendControl,
    startScreen,
    stopScreen,
    sendInput,
    requestApps,
    syncApps,
    listApps,
    latestSnapshot,
    latestSnapshotBuffer,
    setSnapshotImage,
    ingestExternalEvent,
    viewerCount: () => viewers.size,
    pushNotifyCommand,
    closeAll,
  };
}

module.exports = {
  AppsCacheStore,
  VIDEO_HEADER_BYTES,
  createPhoneStreamHub,
  createWsParser,
  encodeClientWsFrame,
  encodeVideoPacket,
  encodeWsFrame,
  normalizeAppEntry,
  normalizeAppsList,
  parseVideoPacket,
  wsAcceptKey,
};
