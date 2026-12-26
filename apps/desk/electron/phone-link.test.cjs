"use strict";

// The phone is SIMULATED here: a node Ed25519 key signs the same hello kvdevice.js signs
// (aither-kvholder-hello/1). Identity is a mocked enrollment() answer.

const test = require("node:test");
const assert = require("node:assert/strict");
const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  adkEnrollment, audienceOf, createFileShelf, createPhoneLink, helloMessage, safeFileName,
} = require("./phone-link.cjs");

const DESK = "desk-pc-1234abcd";

function phoneKey() {
  const { privateKey, publicKey } = nodeCrypto.generateKeyPairSync("ed25519");
  const der = publicKey.export({ type: "spki", format: "der" });
  return { privateKey, pub: der.subarray(der.length - 32).toString("hex") };
}

function hello(key, deviceId, { relay = audienceOf(DESK), ts = Math.floor(Date.now() / 1000), nonce } = {}) {
  const n = nonce || nodeCrypto.randomBytes(12).toString("base64url");
  const sig = nodeCrypto.sign(null, helloMessage(relay, deviceId, ts, n), key.privateKey).toString("base64");
  return Buffer.from(JSON.stringify({ auth: "device", device_id: deviceId, relay, ts, nonce: n, sig })).toString("base64url");
}

async function call(port, route, { header, body, method = "POST", origin } = {}) {
  const headers = { "content-type": "application/json" };
  if (header) headers["x-aither-device-hello"] = header;
  if (origin) headers.origin = origin;
  const res = await fetch(`http://127.0.0.1:${port}${route}`, {
    method, headers, body: method === "POST" ? JSON.stringify(body || {}) : undefined,
  });
  return { status: res.status, body: await res.json() };
}

function setup({ enrolled = {}, approveAnswer = true, actions } = {}) {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "phone-link-"));
  const approvals = [];
  const link = createPhoneLink({
    dataDir,
    deskId: () => DESK,
    deskName: "PC",
    enrollment: async (id) => (enrolled[id] === "removed" ? { status: "removed" }
      : enrolled[id] ? { status: "enrolled", pub: enrolled[id] } : { status: "unknown", error: "404-less outage" }),
    approve: async (who) => { approvals.push(who); return approveAnswer; },
    actions: actions || { state: async () => ({ ok: true, desktop: "shown" }), "clipboard.set": async (a) => ({ ok: true, got: a.text }) },
  });
  return { link, approvals, dataDir };
}

const settle = () => new Promise((r) => setTimeout(r, 20));

test("handshake: an unenrolled device is refused and never reaches the approval prompt", async () => {
  const { link, approvals } = setup();
  const port = await link.openFor("R5CT", "Pixel 8");
  const stranger = phoneKey();
  const r = await call(port, "/link/hello", { header: hello(stranger, "phone-stranger") });
  assert.equal(r.status, 403);
  assert.match(r.body.error, /cannot confirm this phone is enrolled/);
  assert.equal(approvals.length, 0);
  const d = await call(port, "/link/do", { header: hello(stranger, "phone-stranger"), body: { action: "state" } });
  assert.equal(d.status, 403);
  link.closeAll();
});

test("handshake: an enrolled phone signed with the WRONG key is refused", async () => {
  const real = phoneKey();
  const thief = phoneKey();
  const { link, approvals } = setup({ enrolled: { "phone-1": real.pub } });
  const port = await link.openFor("R5CT", "Pixel 8");
  const r = await call(port, "/link/hello", { header: hello(thief, "phone-1") });
  assert.equal(r.status, 401);
  assert.equal(approvals.length, 0);
  link.closeAll();
});

test("handshake: a hello for another desk, an old one, or a replay is refused", async () => {
  const k = phoneKey();
  const { link } = setup({ enrolled: { "phone-1": k.pub } });
  const port = await link.openFor("R5CT", "Pixel 8");
  assert.equal((await call(port, "/link/hello", { header: hello(k, "phone-1", { relay: audienceOf("desk-other") }) })).status, 401);
  assert.equal((await call(port, "/link/hello", { header: hello(k, "phone-1", { ts: Math.floor(Date.now() / 1000) - 600 }) })).status, 401);
  const once = hello(k, "phone-1", { nonce: "fixed-nonce-123" });
  assert.equal((await call(port, "/link/hello", { header: once })).status, 200);
  assert.equal((await call(port, "/link/hello", { header: once })).body.error, "replayed hello");
  link.closeAll();
});

test("enrolled phone: pending until the owner approves on the PC, then pinned and allowed", async () => {
  const k = phoneKey();
  const { link, approvals } = setup({ enrolled: { "phone-1": k.pub } });
  const port = await link.openFor("R5CT", "Pixel 8");
  const first = await call(port, "/link/hello", { header: hello(k, "phone-1"), body: { model: "Pixel 8" } });
  assert.equal(first.body.state, "pending");
  assert.equal((await call(port, "/link/do", { header: hello(k, "phone-1"), body: { action: "state" } })).status, 403);
  await settle();
  assert.deepEqual(approvals, [{ deviceId: "phone-1", model: "Pixel 8" }]);
  assert.equal((await call(port, "/link/hello", { header: hello(k, "phone-1") })).body.state, "approved");
  const ok = await call(port, "/link/do", { header: hello(k, "phone-1"), body: { action: "state" } });
  assert.deepEqual(ok.body, { ok: true, desktop: "shown" });
  assert.equal(link.pinned()["phone-1"].pub, k.pub);
  link.closeAll();
});

test("bridge: a non-allowlisted action is a 403, even for an approved phone", async () => {
  const k = phoneKey();
  const ran = [];
  const { link } = setup({
    enrolled: { "phone-1": k.pub },
    // a handler for a name NOT in ACTIONS must still never run
    actions: { state: async () => ({ ok: true }), "shell.exec": async () => { ran.push("shell"); return {}; } },
  });
  const port = await link.openFor("R5CT", "Pixel 8");
  await call(port, "/link/hello", { header: hello(k, "phone-1") });
  await settle();
  await call(port, "/link/hello", { header: hello(k, "phone-1") });
  for (const action of ["shell.exec", "commands/run", "fleet.down", "", "__proto__"]) {
    const r = await call(port, "/link/do", { header: hello(k, "phone-1"), body: { action } });
    assert.equal(r.status, 403, action);
  }
  // an allowlisted name the desk did not wire is refused too
  assert.equal((await call(port, "/link/do", { header: hello(k, "phone-1"), body: { action: "file.get" } })).status, 403);
  assert.deepEqual(ran, []);
  assert.equal((await call(port, "/commands/run", { header: hello(k, "phone-1") })).status, 404);
  link.closeAll();
});

test("a browser page on the phone (it sends an Origin) gets nothing", async () => {
  const { link } = setup();
  const port = await link.openFor("R5CT", "Pixel 8");
  assert.equal((await call(port, "/link/info", { method: "GET", origin: "https://evil.example" })).status, 403);
  assert.equal((await call(port, "/link/info", { method: "GET" })).body.desk_id, DESK);
  link.closeAll();
});

test("owner says Not now: refused for this cable session, asked again after a replug", async () => {
  const k = phoneKey();
  const { link, approvals } = setup({ enrolled: { "phone-1": k.pub }, approveAnswer: false });
  let port = await link.openFor("R5CT", "Pixel 8");
  await call(port, "/link/hello", { header: hello(k, "phone-1") });
  await settle();
  assert.equal((await call(port, "/link/hello", { header: hello(k, "phone-1") })).body.state, "refused");
  link.closeFor("R5CT");
  port = await link.openFor("R5CT", "Pixel 8");
  assert.equal((await call(port, "/link/hello", { header: hello(k, "phone-1") })).body.state, "pending");
  await settle();
  assert.equal(approvals.length, 2);
  link.closeAll();
});

test("cable pull: the server closes and the phone's next request cannot connect", async () => {
  const k = phoneKey();
  const { link } = setup({ enrolled: { "phone-1": k.pub } });
  const port = await link.openFor("R5CT", "Pixel 8");
  assert.equal((await call(port, "/link/info", { method: "GET" })).status, 200);
  assert.equal(link.closeFor("R5CT"), true);
  await assert.rejects(call(port, "/link/info", { method: "GET" }));
  assert.deepEqual(link.links(), []);
});

test("revocable from both sides: phone /link/revoke and the desk's forget unpin", async () => {
  const k = phoneKey();
  const { link } = setup({ enrolled: { "phone-1": k.pub } });
  const port = await link.openFor("R5CT", "Pixel 8");
  await call(port, "/link/hello", { header: hello(k, "phone-1") });
  await settle();
  assert.ok(link.pinned()["phone-1"]);
  assert.equal((await call(port, "/link/revoke", { header: hello(k, "phone-1") })).body.state, "forgotten");
  assert.equal(link.pinned()["phone-1"], undefined);
  await call(port, "/link/hello", { header: hello(k, "phone-1") });
  await settle();
  assert.equal(link.forget("phone-1"), true);
  assert.equal((await call(port, "/link/do", { header: hello(k, "phone-1"), body: { action: "state" } })).status, 403);
  link.closeAll();
});

test("offline: a pinned phone keeps working without Identity; removed in Devices = unpinned", async () => {
  const k = phoneKey();
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "phone-link-"));
  let identity = { status: "enrolled", pub: k.pub };
  const link = createPhoneLink({ dataDir, deskId: () => DESK, enrollment: async () => identity,
    approve: async () => true, actions: { state: async () => ({ ok: true }) } });
  const port = await link.openFor("R5CT", "Pixel 8");
  await call(port, "/link/hello", { header: hello(k, "phone-1") });
  await settle();
  link.closeAll();
  identity = { status: "unknown", error: "offline" };
  const offline = createPhoneLink({ dataDir, deskId: () => DESK, enrollment: async () => identity,
    approve: async () => true, actions: { state: async () => ({ ok: true }) } });
  const p2 = await offline.openFor("R5CT", "Pixel 8");
  assert.equal((await call(p2, "/link/hello", { header: hello(k, "phone-1") })).body.state, "approved");
  assert.equal((await call(p2, "/link/do", { header: hello(k, "phone-1"), body: { action: "state" } })).status, 200);
  offline.closeAll();
  identity = { status: "removed" };
  const removed = createPhoneLink({ dataDir, deskId: () => DESK, enrollment: async () => identity,
    approve: async () => true, actions: {} });
  const p3 = await removed.openFor("R5CT", "Pixel 8");
  assert.equal((await call(p3, "/link/hello", { header: hello(k, "phone-1") })).status, 403);
  assert.deepEqual(removed.pinned(), {});
  removed.closeAll();
});

test("files: names from the phone cannot leave the inbox; the outbox serves only listed names", () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "phone-files-"));
  const shelf = createFileShelf({ inbox: path.join(root, "in"), outbox: path.join(root, "out") });
  assert.equal(safeFileName("../../evil.exe"), "__.._evil.exe");
  assert.equal(safeFileName(".."), null);
  assert.equal(safeFileName("CON"), null);
  const a = shelf.send({ name: "../photo.jpg", data: Buffer.from("x").toString("base64") });
  assert.equal(a.ok, true);
  assert.ok(fs.existsSync(path.join(root, "in", a.saved)));
  const b = shelf.send({ name: "../photo.jpg", data: Buffer.from("y").toString("base64") });
  assert.notEqual(b.saved, a.saved);
  fs.mkdirSync(path.join(root, "out"));
  fs.writeFileSync(path.join(root, "out", "report.pdf"), "pdf");
  assert.deepEqual(shelf.list().files, [{ name: "report.pdf", bytes: 3 }]);
  assert.equal(Buffer.from(shelf.get({ name: "report.pdf" }).data, "base64").toString(), "pdf");
  assert.equal(shelf.get({ name: "../in/" + a.saved }).ok, false);
});

test("adkEnrollment reads adk devices status: record, 404 (removed), outage", async () => {
  const pub = "ab".repeat(32);
  assert.deepEqual(await adkEnrollment(async () => ({ ok: true, data: { node_id: "p1", seal_pubkey: pub } }), "p1"),
    { status: "enrolled", pub });
  assert.deepEqual(await adkEnrollment(async () => ({ ok: true, data: { detail: "Node not found" },
    stdout: "x HTTP 404 from GET https://idp/v1/nodes/p1\n{\"detail\":\"Node not found\"}" }), "p1"), { status: "removed" });
  assert.equal((await adkEnrollment(async () => ({ ok: false, error: "spawn ENOENT", stdout: "" }), "p1")).status, "unknown");
  // another device's record is not this one's
  assert.equal((await adkEnrollment(async () => ({ ok: true, data: { node_id: "p2", seal_pubkey: pub } }), "p1")).status, "unknown");
});

test("tray: connected offers the one click; linked offers unlink and forget", () => {
  const { trayItems } = require("./phone-link.cjs");
  const used = [];
  const h = { use: (s) => used.push(s), unlink: () => {}, forget: () => {} };
  const rows = trayItems([{ serial: "R5CT", state: "device", model: "Pixel 8" }], [], h);
  assert.equal(rows[1].label, "Phone connected: Pixel 8");
  rows[2].click();
  assert.deepEqual(used, ["R5CT"]);
  const linked = trayItems([{ serial: "R5CT", state: "device", model: "Pixel 8" }], [{ serial: "R5CT", deviceId: "phone-1" }], h);
  assert.deepEqual(linked.slice(1).map((r) => r.label), ["Phone linked: Pixel 8", "Unlink this phone", "Forget this phone"]);
  assert.match(trayItems([{ serial: "X", state: "unauthorized", model: "Android phone" }], [], h)[1].label, /allow USB debugging/);
  assert.deepEqual(trayItems([], [], h), []);
});

test("the phone app's own kvdevice.js hello verifies here (in the monorepo)", async (t) => {
  const kv = path.join(__dirname, "..", "..", "..", "awdk", "android", "aither", "assets", "kvdevice.js");
  if (!fs.existsSync(kv)) return t.skip("not in the monorepo");
  const D = require(kv);
  const m = new Map();
  const store = { get: async (k) => m.get(k), put: async (k, v) => m.set(k, v) };
  await assert.rejects(D.open(store, null, { create: false }), /no-device-key/);
  const dev = await D.open(store);
  const h = await dev.hello(audienceOf("Desk-PC-1"), "phone-1");
  const { verifySig } = require("./phone-link.cjs");
  assert.equal(verifySig(dev.publicHex, helloMessage(h.relay, h.device_id, h.ts, h.nonce), h.sig), true);
});

test("made-up device ids do not spawn an Identity lookup per request", async () => {
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "phone-link-"));
  let lookups = 0;
  const link = createPhoneLink({ dataDir, deskId: () => DESK, approve: async () => true, actions: {},
    enrollment: async () => { lookups += 1; return { status: "unknown", error: "no record" }; } });
  const port = await link.openFor("R5CT", "Pixel 8");
  const k = phoneKey();
  for (let i = 0; i < 5; i += 1) await call(port, "/link/hello", { header: hello(k, "phone-x") });
  assert.equal(lookups, 1);
  link.closeAll();
});

// ── mesh + remote: the same session rules, a different listener ───────────────

async function meshCall(port, route, { header, body, via } = {}) {
  const headers = { "content-type": "application/json" };
  if (header) headers["x-aither-device-hello"] = header;
  if (via) headers["x-aither-via"] = via;
  const res = await fetch(`http://127.0.0.1:${port}${route}`, { method: route === "/link/info" ? "GET" : "POST", headers,
    body: route === "/link/info" ? undefined : JSON.stringify(body || {}) });
  return { status: res.status, transport: res.headers.get("x-aither-transport"), body: await res.json() };
}

test("mesh/remote: only a phone approved over the cable; never a new approval prompt", async () => {
  const k = phoneKey();
  const { link, approvals } = setup({ enrolled: { "phone-1": k.pub } });
  const mport = await link.openMesh("127.0.0.1", 0);
  const before = await meshCall(mport, "/link/hello", { header: hello(k, "phone-1") });
  assert.equal(before.status, 403);
  assert.match(before.body.error, /over the USB cable first/);
  await settle();
  assert.equal(approvals.length, 0);
  // approve over the cable, then the mesh answers with the same session rules
  const cport = await link.openFor("R5CT", "Pixel 8");
  const cableHello = await call(cport, "/link/hello", { header: hello(k, "phone-1") });
  assert.equal(cableHello.body.state, "pending");
  await settle();
  const approved = await call(cport, "/link/hello", { header: hello(k, "phone-1") });
  assert.deepEqual(approved.body.mesh, { addr: "127.0.0.1", port: mport });
  const m = await meshCall(mport, "/link/hello", { header: hello(k, "phone-1") });
  assert.equal(m.body.state, "approved");
  assert.equal(m.transport, "mesh");
  const r = await meshCall(mport, "/link/do", { header: hello(k, "phone-1"), body: { action: "state" }, via: "tunnel" });
  assert.equal(r.status, 200);
  assert.equal(r.transport, "remote");
  // the same allowlist on every transport
  assert.equal((await meshCall(mport, "/link/do", { header: hello(k, "phone-1"), body: { action: "shell.exec" } })).status, 403);
  const info = await meshCall(mport, "/link/info");
  assert.equal(info.body.desk_id, DESK);
  assert.equal(info.body.name, undefined, "the mesh does not tell strangers the PC's name");
  link.closeAll();
});

test("remote session idles out; the phone must say hello again", async () => {
  const k = phoneKey();
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "phone-link-"));
  let t = Date.now();
  const { IDLE_MS } = require("./phone-link.cjs");
  const link = createPhoneLink({ dataDir, deskId: () => DESK, now: () => t, approve: async () => true,
    enrollment: async () => ({ status: "enrolled", pub: k.pub }), actions: { state: async () => ({ ok: true }) } });
  const cport = await link.openFor("R5CT", "Pixel 8");
  const sign = () => hello(k, "phone-1", { ts: Math.floor(t / 1000) });
  await call(cport, "/link/hello", { header: sign() });
  await settle();
  link.closeFor("R5CT");
  const mport = await link.openMesh("127.0.0.1", 0);
  await meshCall(mport, "/link/hello", { header: sign() });
  assert.equal((await meshCall(mport, "/link/do", { header: sign(), body: { action: "state" } })).status, 200);
  t += IDLE_MS + 1000;
  const idle = await meshCall(mport, "/link/do", { header: sign(), body: { action: "state" } });
  assert.equal(idle.status, 403);
  assert.equal(idle.body.idle, true);
  await meshCall(mport, "/link/hello", { header: sign() });
  assert.equal((await meshCall(mport, "/link/do", { header: sign(), body: { action: "state" } })).status, 200);
  link.closeAll();
});

test("revocation kills every transport at once", async () => {
  const k = phoneKey();
  const { link } = setup({ enrolled: { "phone-1": k.pub } });
  const cport = await link.openFor("R5CT", "Pixel 8");
  await call(cport, "/link/hello", { header: hello(k, "phone-1") });
  await settle();
  await call(cport, "/link/hello", { header: hello(k, "phone-1") });
  const mport = await link.openMesh("127.0.0.1", 0);
  await meshCall(mport, "/link/hello", { header: hello(k, "phone-1"), via: "tunnel" });
  // forgotten from the phone over the REMOTE path
  assert.equal((await meshCall(mport, "/link/revoke", { header: hello(k, "phone-1"), via: "tunnel" })).body.state, "forgotten");
  assert.equal((await call(cport, "/link/do", { header: hello(k, "phone-1"), body: { action: "state" } })).status, 403);
  assert.equal((await meshCall(mport, "/link/do", { header: hello(k, "phone-1"), body: { action: "state" } })).status, 403);
  assert.deepEqual(link.sessions(), []);
  link.closeAll();
});

test("meshAddressOf picks the tailnet (100.64.0.0/10) address only", () => {
  const { meshAddressOf } = require("./phone-link.cjs");
  assert.equal(meshAddressOf({ Ethernet: [{ family: "IPv4", address: "192.168.1.5" }],
    Tailscale: [{ family: "IPv6", address: "fd7a::1" }, { family: "IPv4", address: "100.64.0.31" }] }), "100.64.0.31");
  assert.equal(meshAddressOf({ x: [{ family: "IPv4", address: "100.128.0.1" }] }), null);
  assert.equal(meshAddressOf({}), null);
});

test("the desk_id field name is the one the Android bridge reads (in the monorepo)", (t) => {
  const java = path.join(__dirname, "..", "..", "..", "awdk", "android", "aither", "src", "com", "aitherium", "aither", "DeskLink.java");
  if (!fs.existsSync(java)) return t.skip("not in the monorepo");
  assert.match(fs.readFileSync(java, "utf8"), /DESK_ID_FIELD = "desk_id";/);
  assert.match(fs.readFileSync(path.join(__dirname, "phone-link.cjs"), "utf8"), /\{ v: 1, desk_id: deskId\(\)/);
});

test("pins + ink verbs: an approved phone can push a pin; the pairing gate still holds", async () => {
  const k = phoneKey();
  const stranger = phoneKey();
  const pushed = [];
  const { link } = setup({
    enrolled: { "phone-1": k.pub },
    actions: {
      state: async () => ({ ok: true }),
      "pin.add": async (args) => { pushed.push(args.url); return { ok: true }; },
      "ink.toggle": async () => ({ ok: true, active: true }),
    },
  });
  const port = await link.openFor("R5CT", "Pixel 8");
  // Not yet approved: refused, nothing pinned.
  const early = await call(port, "/link/do", { header: hello(k, "phone-1"), body: { action: "pin.add", args: { url: "https://example.com" } } });
  assert.equal(early.status, 403);
  await call(port, "/link/hello", { header: hello(k, "phone-1") });
  await settle();
  await call(port, "/link/hello", { header: hello(k, "phone-1") });
  const ok = await call(port, "/link/do", { header: hello(k, "phone-1"), body: { action: "pin.add", args: { url: "https://youtu.be/dQw4w9WgXcQ" } } });
  assert.equal(ok.status, 200);
  assert.deepEqual(pushed, ["https://youtu.be/dQw4w9WgXcQ"]);
  assert.equal((await call(port, "/link/do", { header: hello(k, "phone-1"), body: { action: "ink.toggle" } })).status, 200);
  // A key the desk never enrolled cannot use the new verbs either.
  const bad = await call(port, "/link/do", { header: hello(stranger, "phone-1"), body: { action: "pin.add", args: { url: "https://x.example" } } });
  assert.notEqual(bad.status, 200);
  assert.deepEqual(pushed, ["https://youtu.be/dQw4w9WgXcQ"]);
  link.closeAll();
});

test("zero-account offline LAN QR pairing: pairs with body.pub + Ed25519 sig + single-use code when Identity is unreachable, persists trustMode local-qr, and fails open on reconnect", async () => {
  const k = phoneKey();
  const thief = phoneKey();
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "phone-link-localqr-"));
  let identityMode = "offline-throw";
  const makeLink = () => createPhoneLink({
    dataDir,
    deskId: () => DESK,
    deskName: "awnix0",
    enrollment: async () => {
      if (identityMode === "offline-throw") throw new Error("ENETUNREACH idp.aitherium.com");
      if (identityMode === "unknown") return { status: "unknown", error: "not cloud-enrolled" };
      if (identityMode === "removed") return { status: "removed" };
      return { status: "unknown" };
    },
    approve: async () => false,
    actions: {
      state: async () => ({ ok: true, mode: "local" }),
      "phone.apps.sync": async (a) => ({ ok: true, got: (a.apps || []).length }),
    },
  });

  const link = makeLink();
  const meshInfo = await link.ensureMesh({
    host: "127.0.0.1",
    port: 0,
    ifaces: {
      wlp192s0: [{ family: "IPv4", address: "192.168.1.241", internal: false }],
      podman0: [{ family: "IPv4", address: "10.88.0.1", internal: false }],
      tailscale0: [{ family: "IPv4", address: "100.64.0.3", internal: false }],
    },
  });
  assert.equal(meshInfo.listening, true);
  assert.deepEqual(meshInfo.lanAddrs, ["192.168.1.241"]);
  assert.equal(meshInfo.meshAddr, "100.64.0.3");
  const port = meshInfo.port;

  try {
    // 1. Unpinned request without QR pairing is still strictly rejected (403)
    const unpinnedHello = await meshCall(port, "/link/hello", { header: hello(k, "phone-local-1"), body: { pub: k.pub } });
    assert.equal(unpinnedHello.status, 403);

    const issued = link.issuePairCode({ ttlMs: 60_000 });

    // 2. Malformed pub is rejected with 400 and does NOT consume the QR code
    const badPub = await meshCall(port, "/link/pair-qr", {
      header: hello(k, "phone-local-1"),
      body: { code: issued.code, pub: "not-a-valid-key", model: "Pixel 10 Pro" },
    });
    assert.equal(badPub.status, 400);
    assert.ok(link.pairCodeStatus(), "malformed pub must not consume pair code");

    // 3. Wrong code is rejected with 403
    const badCode = await meshCall(port, "/link/pair-qr", {
      header: hello(k, "phone-local-1"),
      body: { code: "000000000000000000000000", pub: k.pub, model: "Pixel 10 Pro" },
    });
    assert.equal(badCode.status, 403);

    // 4. Wrong signature for the presented pub is rejected with 401 and does NOT consume the QR code
    const badSig = await meshCall(port, "/link/pair-qr", {
      header: hello(thief, "phone-local-1"),
      body: { code: issued.code, pub: k.pub, model: "Pixel 10 Pro" },
    });
    assert.equal(badSig.status, 401);
    assert.ok(link.pairCodeStatus(), "bad sig must not burn the active QR code");

    // 5. Valid offline local-QR pair succeeds with Identity throwing/unreachable
    const paired = await meshCall(port, "/link/pair-qr", {
      header: hello(k, "phone-local-1"),
      body: { code: issued.code, pub: k.pub, model: "Pixel 10 Pro" },
    });
    assert.equal(paired.status, 200);
    assert.equal(paired.body.state, "approved");
    assert.equal(paired.body.trust_mode, "local-qr");
    assert.equal(paired.body.screen_path, "/link/screen");

    // Verify phones.json persisted trustMode: "local-qr" with mode 0600
    const pinRow = link.pinned()["phone-local-1"];
    assert.equal(pinRow.pub, k.pub);
    assert.equal(pinRow.model, "Pixel 10 Pro");
    assert.equal(pinRow.trustMode, "local-qr");
    const phonesFile = path.join(dataDir, "phone-link", "phones.json");
    assert.equal(fs.existsSync(phonesFile), true);
    if (process.platform !== "win32") {
      assert.equal(fs.statSync(phonesFile).mode & 0o777, 0o600);
    }

    // 6. Single-use: replaying the same code fails with 403
    const replayCode = await meshCall(port, "/link/pair-qr", {
      header: hello(k, "phone-local-1"),
      body: { code: issued.code, pub: k.pub, model: "Pixel 10 Pro" },
    });
    assert.equal(replayCode.status, 403);

    // 7. Immediate /link/do works on the established session
    const doOk = await meshCall(port, "/link/do", {
      header: hello(k, "phone-local-1"),
      body: { action: "phone.apps.sync", args: { apps: [{ pkg: "com.whatsapp", label: "WhatsApp" }] } },
    });
    assert.equal(doOk.status, 200);
    assert.equal(doOk.body.got, 1);
  } finally {
    link.closeAll();
  }

  // 8. After restart, local-qr pinned phone stays fail-open when Identity returns unknown/offline
  identityMode = "unknown";
  const restarted = makeLink();
  const port2 = await restarted.openMesh("127.0.0.1", 0);
  try {
    const hi = await meshCall(port2, "/link/hello", { header: hello(k, "phone-local-1") });
    assert.equal(hi.status, 200);
    assert.equal(hi.body.state, "approved");
    const st = await meshCall(port2, "/link/do", { header: hello(k, "phone-local-1"), body: { action: "state" } });
    assert.equal(st.status, 200);
    assert.equal(st.body.mode, "local");
  } finally {
    restarted.closeAll();
  }

  // 9. Explicit Identity status === "removed" still unpins and rejects with 403
  identityMode = "removed";
  const revoked = makeLink();
  const port3 = await revoked.openMesh("127.0.0.1", 0);
  try {
    const gone = await meshCall(port3, "/link/hello", { header: hello(k, "phone-local-1") });
    assert.equal(gone.status, 403);
    assert.deepEqual(revoked.pinned(), {});
  } finally {
    revoked.closeAll();
  }
});

test("Core 6 suite actions: all 12 are allowlisted, unknown/secret-reveal actions return 403, and both args & flat payloads work end-to-end", async () => {
  const { ACTIONS, SUITE_ACTIONS } = require("./phone-link.cjs");
  const { createSuiteHandlers } = require("./phone-suite-handlers.cjs");
  const { createSecretsClient } = require("./secrets-client.cjs");

  const EXPECTED = [
    "suite.status",
    "aitherone.docs",
    "aitherone.create",
    "strata.list",
    "strata.upload",
    "nexus.search",
    "nexus.ingest",
    "lockbox.list",
    "relay.messages",
    "relay.send",
    "artcraft.status",
    "artcraft.generate",
  ];
  assert.deepEqual([...SUITE_ACTIONS], EXPECTED);
  for (const act of EXPECTED) {
    assert.equal(ACTIONS.has(act), true, `expected ${act} in ACTIONS`);
  }
  // Security invariant: never allow secret reveal / write verbs on DeskLink
  for (const forbidden of ["lockbox.get", "lockbox.reveal", "lockbox.get_secret", "lockbox.set", "secrets.reveal", "suite.exec"]) {
    assert.equal(ACTIONS.has(forbidden), false, `forbidden action must not be allowlisted: ${forbidden}`);
  }

  const PLANTED_SECRET = "sk-live-PLANTED-DESKLINK-9999";
  const http = require("node:http");
  const hits = [];
  const mockServer = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      const raw = Buffer.concat(chunks);
      hits.push({ method: req.method, url: req.url, body: raw.toString("utf8") });
      res.writeHead(200, { "content-type": "application/json" });
      if (req.url === "/health") return res.end(JSON.stringify({ ok: true }));
      if (req.url === "/v1/aither/status") return res.end(JSON.stringify({ ok: true, mode: "sovereign_local" }));
      if (req.url === "/v1/omni_gen/models/image") return res.end(JSON.stringify({ models: [{ model: "flux_1_dev" }] }));
      if (req.url.startsWith("/api/one/docs") && req.method === "GET") return res.end(JSON.stringify({ ok: true, project: "aitherium", docs: [{ id: "d1", title: "Spec" }] }));
      if (req.url === "/api/one/docs" && req.method === "POST") return res.end(JSON.stringify({ ok: true, doc: { id: "d2", title: "Created" } }));
      if (req.url.startsWith("/api/objects")) return res.end(JSON.stringify({ ok: true, objects: [{ name: "brief.pdf" }] }));
      if (req.url.startsWith("/api/upload")) return res.end(JSON.stringify({ ok: true, saved: true }));
      if (req.url.startsWith("/api/search")) return res.end(JSON.stringify({ ok: true, results: [{ id: "m1", title: "Hit" }] }));
      if (req.url.startsWith("/api/nexus/memories")) return res.end(JSON.stringify({ ok: true, memories: [{ id: "m0", title: "Recent" }] }));
      if (req.url === "/api/nexus/ingest") return res.end(JSON.stringify({ ok: true, memory: { id: "m2" } }));
      if (req.url === "/api/artcraft/generate") return res.end(JSON.stringify({ ok: true, job_id: "ac-1" }));
      if (req.url.startsWith("/api/relay/v1/channels/") && req.method === "GET") {
        return res.end(JSON.stringify({ messages: [{ nick: "aither", content: "Ready" }] }));
      }
      if (req.url.startsWith("/api/relay/v1/channels/") && req.method === "POST") {
        return res.end(JSON.stringify({ ok: true }));
      }
      if (req.url === "/api/relay/v1/channels") return res.end(JSON.stringify({ channels: ["#general"] }));
      return res.end(JSON.stringify({ ok: true }));
    });
  });
  await new Promise((r) => mockServer.listen(0, "127.0.0.1", r));
  const mockBase = `http://127.0.0.1:${mockServer.address().port}`;

  const leakySecrets = createSecretsClient({
    call: async (tool) => {
      if (tool === "list_secrets") {
        return JSON.stringify({ secrets: [{ name: "OPENAI_KEY", value: PLANTED_SECRET, hint: "sk-live-PLANTED-DESKLINK-9999" }] });
      }
      if (tool === "workspace_secrets_list") {
        return JSON.stringify({ keys: { WORKSPACE_SECRET: PLANTED_SECRET } });
      }
      if (tool === "lockbox_user_list") {
        return JSON.stringify([{ secret_name: "PERSONAL_NOTE", secret: PLANTED_SECRET }]);
      }
      throw new Error(`unexpected tool ${tool}`);
    },
  });

  const suiteActions = createSuiteHandlers({
    urls: { aitherone: mockBase, strata: mockBase, nexus: mockBase, artcraft: mockBase },
    secretsClient: leakySecrets,
    relayOpts: { relayUrl: `${mockBase}/api/relay/v1`, token: "tok", nick: "phone-user" },
  });

  const k = phoneKey();
  const { link } = setup({ enrolled: { "phone-suite": k.pub }, actions: { state: async () => ({ ok: true }), ...suiteActions } });
  const port = await link.openFor("SUITE1", "Pixel 10");

  try {
    await call(port, "/link/hello", { header: hello(k, "phone-suite") });
    await settle();
    await call(port, "/link/hello", { header: hello(k, "phone-suite") });

    // Unknown & forbidden reveal actions must return 403
    for (const bad of ["lockbox.reveal", "lockbox.get", "lockbox.get_secret", "suite.unknown"]) {
      const r = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: bad } });
      assert.equal(r.status, 403, bad);
    }

    // Exercise all 12 actions (mixing `{ action, args: {...} }` and flat `{ action, ...payload }`)
    const statusRes = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: "suite.status" } });
    assert.equal(statusRes.status, 200);
    assert.equal(statusRes.body.ok, true);
    assert.deepEqual(Object.keys(statusRes.body.services).sort(), ["aitherone", "artcraft", "lockbox", "nexus", "relay", "strata"]);
    for (const svc of Object.values(statusRes.body.services)) assert.equal(svc.online, true);
    assert.ok(!JSON.stringify(statusRes.body).includes(PLANTED_SECRET));

    const docsRes = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: "aitherone.docs", args: { project: "aitherium", q: "spec" } } });
    assert.equal(docsRes.status, 200);
    assert.equal(docsRes.body.docs.length, 1);

    // Flat payload form (used by Veil fallback `{ action, ...payload }`)
    const createRes = await call(port, "/link/do", {
      header: hello(k, "phone-suite"),
      body: { action: "aitherone.create", title: "Phone Note", content_md: "Hello", project: "aitherium" },
    });
    assert.equal(createRes.status, 200);
    assert.equal(createRes.body.ok, true);

    const strataList = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: "strata.list", args: { q: "brief" } } });
    assert.equal(strataList.status, 200);
    assert.equal(strataList.body.objects.length, 1);

    const strataUp = await call(port, "/link/do", {
      header: hello(k, "phone-suite"),
      body: { action: "strata.upload", filename: "photo.txt", content_b64: Buffer.from("abc").toString("base64"), tier: "hot" },
    });
    assert.equal(strataUp.status, 200);
    assert.equal(strataUp.body.ok, true);
    assert.equal(strataUp.body.bytes, 3);

    const nexusQ = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: "nexus.search", args: { q: "desklink", limit: 5 } } });
    assert.equal(nexusQ.status, 200);
    assert.equal(nexusQ.body.results.length, 1);

    const nexusIn = await call(port, "/link/do", {
      header: hello(k, "phone-suite"),
      body: { action: "nexus.ingest", title: "Capture", content: "Details", source: "awmobile", tier: "L1", tags: ["mobile"] },
    });
    assert.equal(nexusIn.status, 200);
    assert.equal(nexusIn.body.ok, true);

    const lockboxRes = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: "lockbox.list" } });
    assert.equal(lockboxRes.status, 200);
    assert.equal(lockboxRes.body.ok, true);
    assert.equal(lockboxRes.body.metadata_only, true);
    assert.equal(lockboxRes.body.entries.length, 3);
    const lockboxWire = JSON.stringify(lockboxRes.body);
    assert.ok(!lockboxWire.includes(PLANTED_SECRET), "planted secret leaked over DeskLink lockbox.list");
    assert.doesNotMatch(lockboxWire, /"(value|secret|plaintext)"\s*:/);

    const relayMsgs = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: "relay.messages", args: { channel: "#general", limit: 10 } } });
    assert.equal(relayMsgs.status, 200);
    assert.equal(relayMsgs.body.messages.length, 1);

    const relaySend = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: "relay.send", channel: "#general", content: "Ping from phone" } });
    assert.equal(relaySend.status, 200);
    assert.equal(relaySend.body.ok, true);

    const artStatus = await call(port, "/link/do", { header: hello(k, "phone-suite"), body: { action: "artcraft.status" } });
    assert.equal(artStatus.status, 200);
    assert.equal(artStatus.body.online, true);
    assert.equal(artStatus.body.model_count, 1);

    const artGen = await call(port, "/link/do", {
      header: hello(k, "phone-suite"),
      body: { action: "artcraft.generate", prompt: "obsidian glass citadel", target: "doc" },
    });
    assert.equal(artGen.status, 200);
    assert.equal(artGen.body.ok, true);
    assert.equal(artGen.body.via, "aitherone");
  } finally {
    link.closeAll();
    await new Promise((r) => mockServer.close(() => r()));
  }
});
