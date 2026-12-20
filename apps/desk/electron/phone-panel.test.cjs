"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {
  describePhone,
  capabilitiesFor,
  createPhoneBridgeHandler,
  listAdbApps,
  pinPhoneAppDesktop,
  VERBS,
} = require("./phone-panel.cjs");
const { createPhoneUsb } = require("./phone-usb.cjs");
const { createBridgeServer } = require("./bridge-server.cjs");
const { createPhoneLink } = require("./phone-link.cjs");
const { createPhoneStreamHub } = require("./phone-stream.cjs");
const { makeAitherPairQr } = require("./phone-qr.cjs");

const PHONE = { serial: "58281FDCG000BB", state: "device", model: "Pixel 10 Pro Fold" };

test("every state names the next step in words, and offers the right verbs", () => {
  const unplugged = describePhone({});
  assert.equal(unplugged.status, "unplugged");
  assert.deepEqual(unplugged.verbs, []);

  const unauth = describePhone({ phone: { ...PHONE, state: "unauthorized" } });
  assert.equal(unauth.status, "unauthorized");
  assert.match(unauth.next, /Allow on the USB debugging prompt/);

  const offline = describePhone({ phone: { ...PHONE, state: "offline" } });
  assert.equal(offline.status, "offline");

  const fresh = describePhone({ phone: PHONE });
  assert.equal(fresh.status, "not-linked");
  assert.deepEqual(fresh.verbs.map((v) => v.verb), ["mirror-start", "virtual-start", "link"]);
  assert.equal(fresh.verbs.find((v) => v.verb === "link").primary, true);
  assert.equal(fresh.model, "Pixel 10 Pro Fold");

  const waiting = describePhone({ phone: PHONE, link: { serial: PHONE.serial, deviceId: "" } });
  assert.equal(waiting.status, "waiting-app");
  assert.match(waiting.next, /Open Aither on the phone/);
  assert.deepEqual(waiting.verbs.map((v) => v.verb), ["mirror-start", "virtual-start", "open-app", "unlink"]);

  const linked = describePhone({ phone: PHONE, link: { serial: PHONE.serial, deviceId: "fdev_x" } });
  assert.equal(linked.status, "linked");
  assert.deepEqual(linked.verbs.map((v) => v.verb), ["mirror-start", "virtual-start", "open-app", "unlink", "forget"]);
  for (const s of [fresh, waiting, linked]) for (const v of s.verbs) assert.ok(VERBS.includes(v.verb), v.verb);
});

test("the panel lists virtual screen, notifications->fairies, control, voice and camera, honest about each one", () => {
  const linked = capabilitiesFor("linked", { mirrorState: "live", notificationsCount: 2 });
  assert.deepEqual(linked.map((c) => c.id), ["screen", "notifications", "control", "voice", "camera"]);
  const by = Object.fromEntries(linked.map((c) => [c.id, c]));
  assert.equal(by.screen.state, "ready");
  assert.equal(by.screen.action, "capture");
  assert.match(by.screen.detail, /Live 60fps interactive phone display/);
  assert.equal(by.notifications.state, "ready");
  assert.match(by.notifications.detail, /2 active phone notifications/);
  assert.equal(by.control.state, "ready");
  assert.equal(by.voice.state, "in-app");
  assert.equal(by.camera.state, "in-app");
  // before linking, driving the PC is not offered as working; with no phone, no screen
  assert.equal(capabilitiesFor("not-linked").find((c) => c.id === "control").state, "after-link");
  assert.equal(capabilitiesFor("unplugged").find((c) => c.id === "screen").state, "needs-cable");
});

test("an in-flight act and an error and the last capture reach the page state", () => {
  const s = describePhone({ phone: PHONE, busy: "link", error: "adb reverse failed", lastCapture: "C:\\x\\a.png" });
  assert.equal(s.busy, "link");
  assert.equal(s.error, "adb reverse failed");
  assert.equal(s.lastCapture, "C:\\x\\a.png");
});

test("screencap: PNG bytes are returned, anything else is a plain failure", async () => {
  const png = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.from("data"), Buffer.from("IEND"), Buffer.from([0xae, 0x42, 0x60, 0x82])]);
  const calls = [];
  const exec = (bin, argv, opts, cb) => { calls.push({ argv, opts }); cb(null, png, ""); };
  const usb = createPhoneUsb({ execFileImpl: exec, bin: "adb", env: {} });
  const r = await usb.screencap("58281FDCG000BB");
  assert.equal(r.ok, true);
  assert.deepEqual(calls[0].argv, ["-s", "58281FDCG000BB", "exec-out", "screencap", "-p"]);
  assert.equal(calls[0].opts.encoding, "buffer");
  assert.equal(calls[0].opts.windowsHide, true);

  const bad = createPhoneUsb({ execFileImpl: (b, a, o, cb) => cb(new Error("x"), Buffer.from("junk"), "device offline"), bin: "adb", env: {} });
  const f = await bad.screencap("58281FDCG000BB");
  assert.equal(f.ok, false);
  assert.match(f.error, /device offline/);
});

test("main.cjs: the Phone connected toast goes through the holder and opens the panel", () => {
  const src = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const at = src.indexOf("Phone connected: ${p.model}");
  assert.ok(at > 0, "toast not found");
  const near = src.slice(at - 400, at + 500);
  assert.match(near, /toaster\.show\(/, "the toast must be raised through the held toaster");
  assert.match(near, /openThisPhone\(/, "its click must open the This phone panel");
  assert.doesNotMatch(near, /new Notification\(/);
});

test("screencap: a PNG cut off before IEND is a failure, not an image", async () => {
  const cut = Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.from("x".repeat(40))]);
  const usb = createPhoneUsb({ execFileImpl: (b, a, o, cb) => cb(null, cut, ""), bin: "adb", env: {} });
  const r = await usb.screencap("58281FDCG000BB");
  assert.equal(r.ok, false);
});

test("pinPhoneAppDesktop writes sanitized .desktop launcher + optional PNG icon and rejects bad packages", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "phone-pin-"));
  const appsDir = path.join(tmp, "applications");
  const iconsDir = path.join(tmp, "icons");
  const pngB64 = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]).toString("base64");

  const bad = pinPhoneAppDesktop({ pkg: "com.bad;rm -rf /", applicationsDir: appsDir, iconsDir });
  assert.equal(bad.ok, false);

  const ok = pinPhoneAppDesktop({
    pkg: "com.whatsapp",
    label: "WhatsApp\nExec=evil",
    iconB64: pngB64,
    applicationsDir: appsDir,
    iconsDir,
    awdeskBin: "/home/wzns/.local/bin/awdesk",
  });
  assert.equal(ok.ok, true);
  assert.equal(path.basename(ok.path), "aither-phone-com-whatsapp.desktop");
  const content = fs.readFileSync(ok.path, "utf8");
  assert.match(content, /^Name=WhatsApp Exec=evil \(Phone\)$/m);
  assert.match(content, /^Exec=\/home\/wzns\/\.local\/bin\/awdesk phone launch com\.whatsapp$/m);
  assert.ok(fs.existsSync(path.join(iconsDir, "aither-phone-com-whatsapp.png")));
});

test("listAdbApps parses pm list packages -3 into sorted normalized app entries", async () => {
  const stdout = "package:com.whatsapp\npackage:com.spotify.music\npackage:bad;pkg\npackage:com.whatsapp\n";
  const r = await listAdbApps("adb", "R5CT123", {
    execFileImpl: (_bin, argv, _opts, cb) => {
      assert.deepEqual(argv, ["-s", "R5CT123", "shell", "pm", "list", "packages", "-3"]);
      cb(null, stdout, "");
    },
  });
  assert.equal(r.ok, true);
  assert.deepEqual(r.apps.map((a) => ({ pkg: a.pkg, label: a.label, category: a.category })), [
    { pkg: "com.spotify.music", label: "Music", category: "adb" },
    { pkg: "com.whatsapp", label: "Whatsapp", category: "adb" },
  ]);
});

test("loopback /phone/* HTTP contract on bridge-server exposes status, open, qr, apps, app/open, notifications, action, pin-desktop, snapshot and rejects foreign Origin", async () => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "phone-bridge-"));
  const appsDir = path.join(dataDir, "applications");
  const iconsDir = path.join(dataDir, "icons");
  const openedPanels = [];
  const openedApps = [];
  const actionsSeen = [];
  const inputsSeen = [];

  const hub = createPhoneStreamHub({ dataDir });
  hub.syncApps("phone-1", [
    { pkg: "com.whatsapp", label: "WhatsApp", category: "messaging", iconB64: "" },
    { pkg: "com.spotify.music", label: "Spotify", category: "media", iconB64: "" },
  ], { model: "Pixel 10 Pro", source: "wireless" });
  hub.setSnapshotImage({ data: Buffer.from([0xff, 0xd8, 0xff, 0xd9]), mime: "image/jpeg", width: 1080, height: 2340 });

  const link = createPhoneLink({
    dataDir,
    deskId: () => "desk-awnix0-test",
    deskName: "awnix0",
    enrollment: async () => ({ status: "unknown" }),
    approve: async () => false,
  });

  let cachedQr = null;
  const ensureMesh = () => link.ensureMesh({
    host: "127.0.0.1",
    port: 0,
    ifaces: { wlp192s0: [{ family: "IPv4", address: "192.168.1.241", internal: false }] },
  });
  const buildQr = ({ refresh = false } = {}) => {
    const active = !refresh && link.pairCodeStatus();
    const issued = active || link.issuePairCode({ ttlMs: 300_000 });
    const meshAddr = link.meshAddress();
    const qr = makeAitherPairQr({
      deskId: "desk-awnix0-test",
      deskName: "awnix0",
      addrs: ["192.168.1.241"],
      meshAddr: "",
      port: (meshAddr && meshAddr.port) || 47938,
      code: issued.code,
    });
    cachedQr = { ...qr, expiresAt: issued.expiresAt };
    return cachedQr;
  };

  const phoneHandler = createPhoneBridgeHandler({
    snapshot: () => describePhone({
      network: {
        listening: Boolean(link.meshAddress()),
        port: (link.meshAddress() && link.meshAddress().port) || 47938,
        lanAddrs: ["192.168.1.241"],
        meshAddr: "",
      },
      notifications: [{ key: "n1", pkg: "com.whatsapp", app: "WhatsApp", title: "Sam", text: "Hi", canReply: true }],
      apps: hub.listApps().apps,
      qr: cachedQr,
    }),
    ensureMesh,
    openPanel: async (s) => { openedPanels.push(s); return { ok: true }; },
    buildQr,
    getApps: async ({ refresh }) => ({ ...hub.listApps(), requested: Boolean(refresh) }),
    openApp: async (opts) => { openedApps.push(opts); return { ok: true, launched: opts.pkg }; },
    getNotifications: () => [{ key: "n1", pkg: "com.whatsapp", app: "WhatsApp", title: "Sam", text: "Hi", canReply: true }],
    act: async (verb, arg) => { actionsSeen.push({ verb, arg }); return { ok: true, verb }; },
    sendInput: (ev) => { inputsSeen.push(ev); return true; },
    pinDesktop: (opts) => pinPhoneAppDesktop({ ...opts, applicationsDir: appsDir, iconsDir, awdeskBin: "/home/wzns/.local/bin/awdesk" }),
    getSnapshot: () => hub.latestSnapshot(),
    getSnapshotBuffer: () => hub.latestSnapshotBuffer(),
    getDeskId: () => "desk-awnix0-test",
    getDeskName: () => "awnix0",
    getStreamStatus: () => hub.status(),
  });

  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    phoneHandler,
    phoneStreamUpgrade: (req, sock, head) => hub.handleViewerUpgrade(req, sock, head),
    wslHost: false,
  });
  const addr = await bridge.listen();
  const base = `http://127.0.0.1:${addr.port}`;

  try {
    // 1. Foreign browser Origin is strictly rejected with 403
    const evil = await fetch(`${base}/phone/status`, { headers: { origin: "https://evil.example" } });
    assert.equal(evil.status, 403);

    // 2. GET /phone/status
    const stRes = await fetch(`${base}/phone/status`);
    assert.equal(stRes.status, 200);
    const st = await stRes.json();
    assert.equal(st.ok, true);
    assert.equal(st.status, "unplugged");
    assert.deepEqual(st.lanAddrs, ["192.168.1.241"]);
    assert.equal(st.notificationsCount, 1);
    assert.equal(st.appsCount, 2);
    assert.equal(st.deskId, "desk-awnix0-test");

    // 3. POST /phone/qr (empty POST body works!) -> opens mesh + returns QR SVG & URI
    const qr1Res = await fetch(`${base}/phone/qr`, { method: "POST" });
    assert.equal(qr1Res.status, 200);
    const qr1 = await qr1Res.json();
    assert.equal(qr1.ok, true);
    assert.equal(qr1.meshListening, true);
    assert.ok(qr1.uri.startsWith("aither://pair?"));
    assert.ok(qr1.qrDataUrl.startsWith("data:image/svg+xml;base64,"));
    assert.deepEqual(qr1.lanAddrs, ["192.168.1.241"]);

    // Verify mesh /link/info actually answers on the bound port!
    const infoRes = await fetch(`http://127.0.0.1:${qr1.port}/link/info`);
    assert.equal(infoRes.status, 200);
    assert.equal((await infoRes.json()).desk_id, "desk-awnix0-test");

    // GET /phone/qr?refresh=1 rotates code
    const qr2Res = await fetch(`${base}/phone/qr?refresh=1`);
    assert.equal(qr2Res.status, 200);
    const qr2 = await qr2Res.json();
    assert.notEqual(qr2.code, qr1.code);

    // 4. POST /phone/open
    const openRes = await fetch(`${base}/phone/open`, { method: "POST" });
    assert.equal(openRes.status, 200);
    assert.equal((await openRes.json()).opened, true);
    assert.equal(openedPanels.length, 1);

    // 5. GET /phone/apps
    const appsRes = await fetch(`${base}/phone/apps?refresh=1`);
    assert.equal(appsRes.status, 200);
    const appsBody = await appsRes.json();
    assert.equal(appsBody.ok, true);
    assert.equal(appsBody.apps.length, 2);
    assert.equal(appsBody.requested, true);

    // 6. POST /phone/app/open
    const appOpenRes = await fetch(`${base}/phone/app/open`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ pkg: "com.whatsapp", openPanel: true }),
    });
    assert.equal(appOpenRes.status, 200);
    assert.equal(openedApps[0].pkg, "com.whatsapp");
    assert.equal((await fetch(`${base}/phone/app/open`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ pkg: "bad pkg!" }),
    })).status, 400);

    // 7. GET /phone/notifications
    const notifRes = await fetch(`${base}/phone/notifications`);
    assert.equal(notifRes.status, 200);
    assert.equal((await notifRes.json()).notifications.length, 1);

    // 8. POST /phone/action (mirror-start, clipboard-push, input, unknown->400)
    assert.equal((await fetch(`${base}/phone/action`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ action: "mirror-start" }),
    })).status, 200);
    assert.equal((await fetch(`${base}/phone/action`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ action: "clipboard-push", text: "hello phone" }),
    })).status, 200);
    const inpRes = await fetch(`${base}/phone/action`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ action: "input", event: { kind: "touch", action: 0, x: 100, y: 200 } }),
    });
    assert.equal(inpRes.status, 200);
    assert.equal(inputsSeen[0].kind, "touch");
    assert.equal(inputsSeen[0].x, 100);
    assert.equal((await fetch(`${base}/phone/action`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ action: "shell-exec" }),
    })).status, 400);

    // 9. POST /phone/pin-desktop
    const pinRes = await fetch(`${base}/phone/pin-desktop`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ pkg: "com.whatsapp" }),
    });
    assert.equal(pinRes.status, 200);
    const pinBody = await pinRes.json();
    assert.equal(pinBody.ok, true);
    assert.equal(pinBody.label, "WhatsApp");
    assert.ok(fs.existsSync(pinBody.path));

    // 10. GET /phone/snapshot + ?raw=1
    const snapJson = await (await fetch(`${base}/phone/snapshot`)).json();
    assert.equal(snapJson.available, true);
    assert.equal(snapJson.streamPath, "/phone/stream");
    const snapRaw = await fetch(`${base}/phone/snapshot?raw=1`);
    assert.equal(snapRaw.status, 200);
    assert.equal(snapRaw.headers.get("content-type"), "image/jpeg");
    assert.deepEqual(Buffer.from(await snapRaw.arrayBuffer()), Buffer.from([0xff, 0xd8, 0xff, 0xd9]));

    // 11. WS /phone/stream upgrades on loopback (101) and rejects foreign Origin (403)
    const net = require("node:net");
    const nodeCrypto = require("node:crypto");
    const wsProbe = (originHeader = "") => new Promise((resolve, reject) => {
      const sock = net.createConnection({ host: "127.0.0.1", port: addr.port }, () => {
        const lines = [
          "GET /phone/stream HTTP/1.1",
          `Host: 127.0.0.1:${addr.port}`,
          "Upgrade: websocket",
          "Connection: Upgrade",
          `Sec-WebSocket-Key: ${nodeCrypto.randomBytes(16).toString("base64")}`,
          "Sec-WebSocket-Version: 13",
        ];
        if (originHeader) lines.push(`Origin: ${originHeader}`);
        sock.write(`${lines.join("\r\n")}\r\n\r\n`);
      });
      let buf = "";
      sock.on("data", (c) => {
        buf += c.toString("utf8");
        if (buf.includes("\r\n\r\n")) {
          const code = Number((buf.match(/^HTTP\/1\.1\s+(\d{3})/) || [])[1] || 0);
          sock.destroy();
          resolve(code);
        }
      });
      sock.once("error", reject);
    });
    assert.equal(await wsProbe("https://evil.example"), 403);
    assert.equal(await wsProbe("http://127.0.0.1:9449"), 101);
  } finally {
    hub.closeAll();
    link.closeAll();
    await bridge.close();
  }
});
