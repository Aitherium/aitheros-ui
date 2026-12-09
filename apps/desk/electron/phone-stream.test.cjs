"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");

const {
  audienceOf,
  createPhoneLink,
  helloMessage,
  lanAddressesOf,
} = require("./phone-link.cjs");
const {
  createPhoneStreamHub,
  createWsParser,
  encodeClientWsFrame,
  encodeVideoPacket,
  parseVideoPacket,
} = require("./phone-stream.cjs");
const { describePhone } = require("./phone-panel.cjs");

const DESK = "desk-pc-zero-adb";

function phoneKey() {
  const { privateKey, publicKey } = nodeCrypto.generateKeyPairSync("ed25519");
  const der = publicKey.export({ type: "spki", format: "der" });
  return { privateKey, pub: der.subarray(der.length - 32).toString("hex") };
}

function makeHello(key, deviceId, relay = audienceOf(DESK)) {
  const ts = Math.floor(Date.now() / 1000);
  const nonce = nodeCrypto.randomBytes(12).toString("base64url");
  const sig = nodeCrypto.sign(null, helloMessage(relay, deviceId, ts, nonce), key.privateKey).toString("base64");
  return Buffer.from(JSON.stringify({ auth: "device", device_id: deviceId, relay, ts, nonce, sig })).toString("base64url");
}

function openRawWs(port, { path: route = "/link/screen", hello = "", origin = "" } = {}) {
  return new Promise((resolve, reject) => {
    const sock = net.createConnection({ host: "127.0.0.1", port }, () => {
      const wsKey = nodeCrypto.randomBytes(16).toString("base64");
      const lines = [
        `GET ${route} HTTP/1.1`,
        `Host: 127.0.0.1:${port}`,
        "Upgrade: websocket",
        "Connection: Upgrade",
        `Sec-WebSocket-Key: ${wsKey}`,
        "Sec-WebSocket-Version: 13",
      ];
      if (hello) lines.push(`X-Aither-Device-Hello: ${hello}`);
      if (origin) lines.push(`Origin: ${origin}`);
      sock.write(`${lines.join("\r\n")}\r\n\r\n`);
    });
    let headBuf = Buffer.alloc(0);
    const onData = (chunk) => {
      headBuf = Buffer.concat([headBuf, chunk]);
      const idx = headBuf.indexOf("\r\n\r\n");
      if (idx < 0) return;
      sock.off("data", onData);
      const headerText = headBuf.subarray(0, idx).toString("utf8");
      const rest = headBuf.subarray(idx + 4);
      const status = Number((headerText.match(/^HTTP\/1\.1\s+(\d{3})/) || [])[1] || 0);
      resolve({ sock, status, headerText, rest });
    };
    sock.on("data", onData);
    sock.once("error", reject);
  });
}

test("video packet encode/parse round-trips flags, pts, dimensions, and NAL payload", () => {
  const nal = Buffer.from([0x00, 0x00, 0x00, 0x01, 0x67, 0x42, 0xe0, 0x1f]);
  const pkt = encodeVideoPacket({ config: true, key: false, pts: 123456789, width: 1080, height: 2340, data: nal });
  const parsed = parseVideoPacket(pkt);
  assert.equal(parsed.config, true);
  assert.equal(parsed.key, false);
  assert.equal(parsed.pts, 123456789);
  assert.equal(parsed.width, 1080);
  assert.equal(parsed.height, 2340);
  assert.deepEqual(Buffer.from(parsed.data), nal);
  assert.equal(parseVideoPacket(Buffer.alloc(10)), null);
});

test("lanAddressesOf picks real private LAN IPs and ignores WSL/Hyper-V/Tailscale virtual adapters", () => {
  const addrs = lanAddressesOf({
    "vEthernet (WSL (Hyper-V firewall))": [{ family: "IPv4", address: "172.20.176.1", internal: false }],
    "Tailscale": [{ family: "IPv4", address: "100.64.0.31", internal: false }],
    "Ethernet": [{ family: "IPv4", address: "192.168.1.122", internal: false }],
    "Wi-Fi": [{ family: "IPv4", address: "192.168.1.232", internal: false }],
    "Loopback": [{ family: "IPv4", address: "127.0.0.1", internal: true }],
  });
  assert.deepEqual(addrs, ["192.168.1.122", "192.168.1.232"]);
});

test("POST /link/pair-qr pairs an enrolled phone over Wi-Fi/LAN with a single-use code, then /link/screen WS streams H.264 + control + notifications", async () => {
  const k = phoneKey();
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "phone-stream-"));
  const events = [];
  const pushedNotifs = [];

  const hub = createPhoneStreamHub({
    onEvent: (ev) => events.push(ev),
    onNotifyPush: (n, meta) => pushedNotifs.push({ n, meta }),
  });

  const link = createPhoneLink({
    dataDir,
    deskId: () => DESK,
    deskName: "DESKTOP-TEST",
    enrollment: async (id) => (id === "kvh-fold" ? { status: "enrolled", pub: k.pub } : { status: "unknown" }),
    approve: async () => false, // QR pairing never needs the USB dialog
    actions: { state: async () => ({ ok: true }) },
    onUpgrade: (req, socket, head, ctx) => hub.handleUpgrade(req, socket, head, ctx),
  });

  const port = await link.openMesh("127.0.0.1", 0, { advertiseHost: "100.64.0.31" });
  const sockets = [];
  try {
    // 1. Unpaired phone cannot upgrade to /link/screen
    const denied = await openRawWs(port, { hello: makeHello(k, "kvh-fold") });
    sockets.push(denied.sock);
    assert.equal(denied.status, 403);
    denied.sock.destroy();

    // 2. Wrong QR code is refused
    const issued = link.issuePairCode({ ttlMs: 60_000 });
    const badPair = await fetch(`http://127.0.0.1:${port}/link/pair-qr`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-aither-device-hello": makeHello(k, "kvh-fold") },
      body: JSON.stringify({ code: "deadbeef0000000000000000", model: "Pixel 10 Pro Fold" }),
    });
    assert.equal(badPair.status, 403);

    // 3. Valid one-time QR code pins the phone immediately
    const okPair = await fetch(`http://127.0.0.1:${port}/link/pair-qr`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-aither-device-hello": makeHello(k, "kvh-fold") },
      body: JSON.stringify({ code: issued.code, model: "Pixel 10 Pro Fold" }),
    });
    assert.equal(okPair.status, 200);
    const okBody = await okPair.json();
    assert.equal(okBody.state, "approved");
    assert.equal(okBody.screen_path, "/link/screen");
    assert.equal(link.pinned()["kvh-fold"].model, "Pixel 10 Pro Fold");

    // 4. Single-use: replaying the same QR code fails
    const replay = await fetch(`http://127.0.0.1:${port}/link/pair-qr`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-aither-device-hello": makeHello(k, "kvh-fold") },
      body: JSON.stringify({ code: issued.code, model: "Pixel 10 Pro Fold" }),
    });
    assert.equal(replay.status, 403);

    // 5. Browser Origin on WS upgrade is rejected
    const badOrigin = await openRawWs(port, { hello: makeHello(k, "kvh-fold"), origin: "https://evil.example" });
    sockets.push(badOrigin.sock);
    assert.equal(badOrigin.status, 403);
    badOrigin.sock.destroy();

    // 6. Pinned phone upgrades to /link/screen with Ed25519 hello
    const ws = await openRawWs(port, { hello: makeHello(k, "kvh-fold") });
    sockets.push(ws.sock);
    assert.equal(ws.status, 101);

    const serverMessages = [];
    const clientParser = createWsParser(({ opcode, payload }) => {
      if (opcode === 0x1) serverMessages.push(JSON.parse(payload.toString("utf8")));
    });
    ws.sock.on("data", clientParser);
    if (ws.rest.length) clientParser(ws.rest);

    // Phone sends hello + notification + H.264 config & keyframe
    ws.sock.write(encodeClientWsFrame(0x1, JSON.stringify({
      kind: "hello",
      model: "Pixel 10 Pro Fold",
      width: 1080,
      height: 2340,
      capabilities: { screen: true, control: true, notifications: true },
    })));
    ws.sock.write(encodeClientWsFrame(0x1, JSON.stringify({
      kind: "notify.push",
      notification: { key: "0|com.whatsapp|1", pkg: "com.whatsapp", app: "WhatsApp", title: "Alex", text: "Yo!", canReply: true },
    })));
    const sps = Buffer.from([0, 0, 0, 1, 0x67, 0x42, 0xe0, 0x1f]);
    ws.sock.write(encodeClientWsFrame(0x2, encodeVideoPacket({ config: true, key: false, pts: 0, width: 1080, height: 2340, data: sps })));

    const waitFor = async (pred, timeoutMs = 2000) => {
      const deadline = Date.now() + timeoutMs;
      while (!pred() && Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 10));
      }
    };

    await waitFor(() => hub.status().state === "live" && pushedNotifs.length >= 1 && events.some((e) => e.type === "frame" && e.config === true));

    assert.equal(hub.status().connected, true);
    assert.equal(hub.status().state, "live");
    assert.equal(hub.status().model, "Pixel 10 Pro Fold");
    assert.equal(pushedNotifs.length, 1);
    assert.equal(pushedNotifs[0].n.title, "Alex");
    assert.ok(events.some((e) => e.type === "session" && e.width === 1080 && e.height === 2340));
    assert.ok(events.some((e) => e.type === "frame" && e.config === true));

    // PC sends touch input + fairy reply command back over WS
    assert.equal(hub.sendInput({ kind: "touch", action: 0, x: 540, y: 1200 }), true);
    assert.equal(hub.pushNotifyCommand("kvh-fold", { id: "pcmd_1", key: "0|com.whatsapp|1", kind: "reply", text: "On my way" }), true);

    await waitFor(() => serverMessages.some((m) => m.kind === "touch") && serverMessages.some((m) => m.kind === "notify.cmd"));
    assert.ok(serverMessages.some((m) => m.kind === "touch" && m.x === 540 && m.y === 1200));
    assert.ok(serverMessages.some((m) => m.kind === "notify.cmd" && m.text === "On my way"));

    // Panel state reflects wireless linked Virtual Phone with zero USB/ADB
    const panel = describePhone({ wireless: hub.status() });
    assert.equal(panel.status, "linked");
    assert.equal(panel.mirror.state, "live");
    assert.equal(panel.mirror.mode, "native");
    assert.deepEqual(panel.verbs.map((v) => v.verb), ["mirror-stop", "forget"]);
  } finally {
    for (const s of sockets) try { s.destroy(); } catch { /* ignore */ }
    hub.closeAll();
    link.closeAll();
  }
});
