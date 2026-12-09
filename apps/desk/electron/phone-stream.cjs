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
 *       hello | screen-state | notify.push | notify.removed | notify.sync | clipboard
 *   - PC -> Phone text JSON frames:
 *       screen.start | screen.stop | touch | scroll | key | text | clipboard |
 *       back | home | recents | notifications | rotate | power | open-app | notify.cmd
 */

const nodeCrypto = require("node:crypto");

const WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
const MAX_FRAME_BYTES = 4 * 1024 * 1024;
const VIDEO_HEADER_BYTES = 13;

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
  onEvent = () => {},
  onNotifyPush = () => {},
  onNotifyRemoved = () => {},
  onNotifySync = () => {},
  onChange = () => {},
  now = () => Date.now(),
} = {}) {
  /** deviceId -> { deviceId, model, transport, socket, connectedAt, lastSeenAt, live, width, height, capabilities, send } */
  const peers = new Map();
  let activeDeviceId = "";

  function activePeer(deviceId = "") {
    if (deviceId && peers.has(deviceId)) return peers.get(deviceId);
    if (activeDeviceId && peers.has(activeDeviceId)) return peers.get(activeDeviceId);
    const first = peers.values().next().value;
    return first || null;
  }

  function status() {
    const p = activePeer();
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
        capabilities: { screen: false, control: false, notifications: false },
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
      capabilities: { screen: true, control: false, notifications: false },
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
          onEvent({
            type: "session",
            deviceName: peer.model,
            width: peer.width || 1080,
            height: peer.height || 2340,
            mode: "native",
          });
          onEvent({ type: "status", state: "live", mode: "native", deviceId: peer.deviceId });
          onChange();
        }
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
            };
          }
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
          onChange();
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
    activeDeviceId = "";
  }

  return {
    handleUpgrade,
    status,
    connectedPhones,
    sendControl,
    startScreen,
    stopScreen,
    sendInput,
    pushNotifyCommand,
    closeAll,
  };
}

module.exports = {
  VIDEO_HEADER_BYTES,
  createPhoneStreamHub,
  createWsParser,
  encodeClientWsFrame,
  encodeVideoPacket,
  encodeWsFrame,
  parseVideoPacket,
  wsAcceptKey,
};
