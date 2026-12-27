"use strict";

/**
 * phone-link -- the phone on the USB cable drives this desk, through a short allowlist.
 *
 * phone-usb.cjs reverses the phone's 127.0.0.1:47937 onto ONE server per cable (port 0,
 * 127.0.0.1 only), so a request on that server came down that cable and no other. Pull the
 * cable and the server is closed: the link dies with it. There is no mesh path.
 *
 * Trust is the one the workspace already has, never a new token:
 *  - every request carries the phone's signed hello (`aither-kvholder-hello/1`, the same
 *    bytes adk.kvholder_workspace.hello_message signs) in X-Aither-Device-Hello, with
 *    relay = `desk-link:<this desk's device id>` so a hello for this desk is useless at
 *    any relay or any other desk; a fresh ts (120 s) and a nonce seen once stop replays;
 *  - the key is the phone's Identity seal key (`adk devices status <id> --json`, the
 *    owner's own device record). A device Identity does not know is refused;
 *  - the owner approves the phone ON THE PC once; its key is then pinned here, so the
 *    link works offline. A device removed in the owner's Devices view is unpinned at its
 *    next check (when Identity answers 404); "Forget this phone" on either side unpins it.
 *
 * What the phone may ask for is ACTIONS below: each maps to a handler main.cjs injects
 * (the same ones the loopback bridge runs). An action not in the list is a 403; nothing
 * here runs a command line.
 */

const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const HELLO_DOMAIN = "aither-kvholder-hello/1";
const CLOCK_SKEW_S = 120;
const DEVICE_ID = /^[A-Za-z0-9._:-]{1,96}$/;
const PUB_HEX = /^[0-9a-f]{64}$/;
const NONCE = /^[A-Za-z0-9_-]{8,64}$/;
const SPKI_ED25519 = Buffer.from("302a300506032b6570032100", "hex");
const MAX_BODY = 64 * 1024;
const MAX_FILE_BODY = 24 * 1024 * 1024;
const RECHECK_MS = 10 * 60_000;
const LOOKUP_TTL_MS = 60_000;
/** The desk link on the tailnet (the phone's cable port + 1). */
const MESH_PORT = 47938;
/** A mesh/remote session with no call for this long must say hello again. */
const IDLE_MS = 15 * 60_000;

/** Core 6 desktop suite actions bridged to awmobile over DeskLink. */
const SUITE_ACTIONS = Object.freeze([
  "suite.status",
  "aitherone.docs", "aitherone.create",
  "strata.list", "strata.upload",
  "nexus.search", "nexus.ingest",
  "lockbox.list",
  "relay.messages", "relay.send",
  "artcraft.status", "artcraft.generate",
]);

/** What a linked phone may do. The handler for each comes from main.cjs. */
const ACTIONS = Object.freeze(new Set([
  "state",
  "desktop.show", "desktop.hide",
  "console.open",
  "tab.list", "tab.show", "tab.open",
  "terminal.list", "terminal.read", "terminal.input", "terminal.show",
  "agent.send", "agent.history",
  "command.list", "command.run",
  "clipboard.get", "clipboard.set",
  "file.send", "file.list", "file.get",
  // Desktop pins + screen ink (2026-11-07): push a URL or a GIF to the desk, toggle ink.
  "pin.add", "pin.list", "pin.close", "gif.pin", "ink.toggle",
  // Phone notifications -> Fairies -> Decision Cards (2026-11-27): replaces Phone Link.
  "phone.notify.push", "phone.notify.removed", "phone.notify.sync", "phone.commands.poll",
  // Virtual Phone Twin app drawer sync (2026-12-20)
  "phone.apps.sync",
  // Core 6 desktop suite bridge (2026-12-26)
  ...SUITE_ACTIONS,
]));

function audienceOf(deskId) {
  return `desk-link:${deskId}`.toLowerCase();
}

function helloMessage(relay, deviceId, ts, nonce) {
  return Buffer.from([HELLO_DOMAIN, String(relay).toLowerCase(), deviceId, String(ts), nonce].join("\n"));
}

function verifySig(pubHex, msg, sigB64) {
  if (!PUB_HEX.test(pubHex)) return false;
  try {
    const key = nodeCrypto.createPublicKey({
      key: Buffer.concat([SPKI_ED25519, Buffer.from(pubHex, "hex")]), format: "der", type: "spki",
    });
    return nodeCrypto.verify(null, msg, key, Buffer.from(String(sigB64), "base64"));
  } catch {
    return false;
  }
}

/** The X-Aither-Device-Hello header -> the hello object, or null. */
function parseHelloHeader(value) {
  if (typeof value !== "string" || !value || value.length > 2048) return null;
  try {
    const h = JSON.parse(Buffer.from(value, "base64url").toString("utf8"));
    if (!h || typeof h !== "object" || h.auth !== "device") return null;
    if (!DEVICE_ID.test(String(h.device_id || "")) || !NONCE.test(String(h.nonce || ""))) return null;
    if (!Number.isInteger(h.ts) || typeof h.sig !== "string" || typeof h.relay !== "string") return null;
    return h;
  } catch {
    return null;
  }
}

/** The phones the owner approved: {deviceId: {pub, model, approvedAt}}, mode 600. */
class PinStore {
  constructor(file) { this.file = file; }
  all() {
    try {
      const d = JSON.parse(fs.readFileSync(this.file, "utf8"));
      return d && typeof d === "object" && !Array.isArray(d) ? d : {};
    } catch {
      return {};
    }
  }
  get(id) { return this.all()[id] || null; }
  _save(d) {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    const tmp = `${this.file}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(d, null, 1), { mode: 0o600 });
    fs.renameSync(tmp, this.file);
  }
  pin(id, row) { const d = this.all(); d[id] = row; this._save(d); }
  unpin(id) { const d = this.all(); const had = Boolean(d[id]); delete d[id]; if (had) this._save(d); return had; }
}

/** A file name from a phone: one plain segment, no path, no device names. */
function safeFileName(name) {
  // eslint-disable-next-line no-control-regex -- control characters (\x00-\x1f) must not survive in a file name
  const base = String(name || "").replace(/[\\/]/g, "_").replace(/[<>:"|?*\x00-\x1f]/g, "_").trim().slice(0, 120);
  if (!base || base === "." || base === ".." || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(base)) return null;
  return base.replace(/^\.+/, "_");
}

/** Phone -> PC and PC -> phone files: an inbox the phone writes and an outbox it reads. */
function createFileShelf({ inbox, outbox }) {
  return {
    send({ name, data } = {}) {
      const n = safeFileName(name);
      if (!n) return { ok: false, error: "bad file name" };
      if (typeof data !== "string" || !data) return { ok: false, error: "empty file" };
      const bytes = Buffer.from(data, "base64");
      fs.mkdirSync(inbox, { recursive: true });
      const ext = path.extname(n);
      const stem = n.slice(0, n.length - ext.length);
      let target = path.join(inbox, n);
      for (let i = 1; fs.existsSync(target) && i < 1000; i += 1) target = path.join(inbox, `${stem} (${i})${ext}`);
      fs.writeFileSync(target, bytes, { flag: "wx" });
      return { ok: true, saved: path.basename(target), bytes: bytes.length, folder: inbox };
    },
    list() {
      let names = [];
      try { names = fs.readdirSync(outbox, { withFileTypes: true }).filter((e) => e.isFile()).map((e) => e.name); } catch { /* none yet */ }
      return { ok: true, folder: outbox, files: names.slice(0, 200).map((n) => ({ name: n, bytes: fs.statSync(path.join(outbox, n)).size })) };
    },
    get({ name } = {}) {
      // only a name the outbox lists: never a path the phone composed
      const listed = this.list().files.find((f) => f.name === name);
      if (!listed) return { ok: false, error: "no such file in the outbox" };
      if (listed.bytes > MAX_FILE_BODY * 0.7) return { ok: false, error: "file too large for the cable link (16 MB)" };
      return { ok: true, name: listed.name, data: fs.readFileSync(path.join(outbox, listed.name)).toString("base64") };
    },
  };
}

/**
 * The link. enrollment(deviceId) -> {status: "enrolled", pub} | {status: "removed"} |
 * {status: "unknown", error}; approve({deviceId, model}) -> Promise<boolean> (the PC
 * dialog); actions: {name: async (args) => result}.
 */
function createPhoneLink({ dataDir, deskId, deskName = "", enrollment, approve, actions = {},
  onChange = () => {}, onUpgrade = null, now = () => Date.now(), listenHost = "127.0.0.1" }) {
  const pins = new PinStore(path.join(dataDir, "phone-link", "phones.json"));
  const nonces = new Map();
  const servers = new Map(); // serial -> {server, port, model, deviceId}
  const pending = new Map(); // deviceId -> Promise
  const refused = new Set(); // `${serial}|${deviceId}`: "Not now" holds for this cable session
  const checkedAt = new Map();
  const lookups = new Map(); // unpinned deviceId -> {e, at}
  const sessions = new Map(); // mesh/remote: deviceId -> {at, transport}
  let mesh = null; // {server, host, advertiseHost, port}
  let pairCode = null; // {code, expiresAt}

  function issuePairCode({ ttlMs = 5 * 60_000 } = {}) {
    const code = nodeCrypto.randomBytes(12).toString("hex");
    const expiresAt = now() + Math.max(30_000, Number(ttlMs) || 5 * 60_000);
    pairCode = { code, expiresAt };
    onChange();
    return { code, expiresAt };
  }

  function clearPairCode() {
    if (!pairCode) return;
    pairCode = null;
    onChange();
  }

  function pairCodeStatus() {
    if (!pairCode) return null;
    if (now() > pairCode.expiresAt) {
      pairCode = null;
      return null;
    }
    return { code: pairCode.code, expiresAt: pairCode.expiresAt };
  }

  function verifyPairCode(candidate) {
    const active = pairCodeStatus();
    if (!active) return false;
    const a = Buffer.from(active.code, "utf8");
    const b = Buffer.from(String(candidate || "").trim(), "utf8");
    if (a.length !== b.length) return false;
    return nodeCrypto.timingSafeEqual(a, b);
  }

  function consumePairCode(candidate) {
    if (!verifyPairCode(candidate)) return false;
    pairCode = null;
    return true;
  }

  function rememberNonce(n) {
    const t = now();
    for (const [k, exp] of nonces) if (exp < t) nonces.delete(k);
    if (nonces.has(n)) return false;
    nonces.set(n, t + 2 * CLOCK_SKEW_S * 1000);
    return true;
  }

  function validateHelloBasics(header) {
    const h = parseHelloHeader(header);
    if (!h) return { status: 401, error: "a signed device hello is required" };
    if (String(h.relay).toLowerCase() !== audienceOf(deskId())) return { status: 401, error: "hello is for another desk" };
    if (Math.abs(now() / 1000 - h.ts) > CLOCK_SKEW_S) return { status: 401, error: "phone clock is off (or the hello is old)" };
    return { h };
  }

  /**
   * Zero-account / offline LAN QR authentication for POST /link/pair-qr:
   * the phone supplies its 64-hex Ed25519 `pub` key in the JSON body, signs
   * X-Aither-Device-Hello with that exact key, and presents the active single-use
   * timing-safe QR `code`. Never burns the QR code on a bad signature or replay.
   */
  function authenticateLocalQr(header, body) {
    const rawPub = body && (body.pub !== undefined ? body.pub : body.seal_pubkey);
    const pub = String(rawPub || "").trim().toLowerCase();
    if (!PUB_HEX.test(pub)) {
      return { status: 400, error: "bad device public key (expected 64-hex Ed25519 key)" };
    }
    const base = validateHelloBasics(header);
    if (base.error) return base;
    const { h } = base;
    if (!verifyPairCode(body && body.code)) {
      return { status: 403, error: "QR pairing code expired or invalid — click New QR code on the PC" };
    }
    if (!verifySig(pub, helloMessage(h.relay, h.device_id, h.ts, h.nonce), h.sig)) {
      return { status: 401, error: "bad device signature" };
    }
    if (!rememberNonce(h.nonce)) {
      return { status: 401, error: "replayed hello" };
    }
    return { deviceId: h.device_id, pub, pinned: false, trustMode: "local-qr" };
  }

  /** Who signed this request: {deviceId, pub, pinned, trustMode} or {error, status}. */
  async function authenticate(header) {
    const base = validateHelloBasics(header);
    if (base.error) return base;
    const { h } = base;
    const id = h.device_id;
    const pinned = pins.get(id);
    let pub = pinned ? pinned.pub : "";
    const due = !pinned || now() - (checkedAt.get(id) || 0) > RECHECK_MS;
    if (due) {
      // the unsigned header names the device, so an unpinned id's Identity answer is cached
      // (60 s, 32 ids): a phone app spraying made-up ids cannot spawn adk per request
      const hit = !pinned && lookups.get(id);
      let e;
      if (hit && now() - hit.at < LOOKUP_TTL_MS) {
        e = hit.e;
      } else {
        try {
          e = (await enrollment(id)) || { status: "unknown", error: "identity unreachable" };
        } catch (err) {
          e = { status: "unknown", error: String((err && err.message) || err || "identity unreachable").slice(0, 120) };
        }
      }
      if (!pinned && !(hit && hit.e === e)) {
        if (lookups.size >= 32) lookups.delete(lookups.keys().next().value);
        lookups.set(id, { e, at: now() });
      }
      checkedAt.set(id, now());
      if (e.status === "removed") {
        if (pins.unpin(id)) onChange();
        return { status: 403, error: "this phone was removed from the workspace" };
      }
      if (e.status === "enrolled") {
        if (pinned && pinned.pub !== e.pub) {
          // re-enrolled with a new key: the owner approves the new key again
          pins.unpin(id);
          onChange();
        }
        pub = e.pub;
      } else if (!pinned) {
        return { status: 403, error: `cannot confirm this phone is enrolled (${e.error || "identity unreachable"}); link it once while online` };
      }
      // Note: already-pinned phones (including zero-account `trustMode: "local-qr"` phones)
      // stay fail-open whenever cloud Identity is unreachable or has no record for them.
    }
    if (!verifySig(pub, helloMessage(h.relay, id, h.ts, h.nonce), h.sig)) return { status: 401, error: "bad device signature" };
    if (!rememberNonce(h.nonce)) return { status: 401, error: "replayed hello" };
    const still = pins.get(id);
    return {
      deviceId: id,
      pub,
      pinned: Boolean(still && still.pub === pub),
      trustMode: (still && still.trustMode) || "enrolled",
    };
  }

  function ask(serial, deviceId, pub, model) {
    if (pending.has(deviceId)) return;
    const p = Promise.resolve()
      .then(() => approve({ deviceId, model }))
      .then((yes) => {
        if (yes) pins.pin(deviceId, { pub, model, approvedAt: new Date(now()).toISOString() });
        else refused.add(`${serial}|${deviceId}`);
      })
      .catch(() => refused.add(`${serial}|${deviceId}`))
      .finally(() => { pending.delete(deviceId); onChange(); });
    pending.set(deviceId, p);
  }

  /**
   * One request on any transport. ctx.kind "cable" (ctx.serial: this USB phone's server)
   * or "mesh" (the desk's tailnet listener; the Aither tunnel proxies onto it and says
   * so with x-aither-via: tunnel, which only changes the label). The rules differ in two
   * places: only the cable may ASK the owner for a new phone, and a mesh/remote session
   * idles out after IDLE_MS without a call.
   */
  async function handle(ctx, req, res) {
    const transport = ctx.kind === "cable" ? "cable" : req.headers["x-aither-via"] === "tunnel" ? "remote" : "mesh";
    const send = (status, body) => {
      res.writeHead(status, { "content-type": "application/json", "cache-control": "no-store", "x-aither-transport": transport });
      res.end(JSON.stringify(body));
    };
    // The app's native bridge sends no Origin. A web page on the phone that found this
    // port does: it gets nothing, not even /link/info.
    if (req.headers.origin) return send(403, { error: "browser pages cannot use the desk link" });
    const route = String(req.url || "").split("?")[0];
    const entry = ctx.kind === "cable" ? servers.get(ctx.serial) : null;
    if (req.method === "GET" && route === "/link/info") {
      // `desk_id` is the contract: DeskLinkBridge.remember reads exactly this field
      return send(200, { v: 1, desk_id: deskId(), transport,
        ...(ctx.kind === "cable" ? { name: deskName, linked: Boolean(entry && entry.deviceId) } : {}) });
    }
    if (req.method !== "POST" || !["/link/hello", "/link/pair-qr", "/link/do", "/link/revoke"].includes(route)) {
      return send(404, { error: "not a desk link route" });
    }
    const limit = route === "/link/do" ? MAX_FILE_BODY : MAX_BODY;
    let body;
    try {
      body = await readJson(req, limit);
    } catch (e) {
      return send(e.status || 400, { error: e.message });
    }
    const hasBodyPub = Boolean(
      route === "/link/pair-qr"
      && body
      && typeof body === "object"
      && ((body.pub !== undefined && body.pub !== null && body.pub !== "")
        || (body.seal_pubkey !== undefined && body.seal_pubkey !== null && body.seal_pubkey !== "")),
    );
    const who = hasBodyPub
      ? authenticateLocalQr(req.headers["x-aither-device-hello"], body)
      : await authenticate(req.headers["x-aither-device-hello"]);
    if (who.error) return send(who.status, { error: who.error });
    if (entry && entry.deviceId && entry.deviceId !== who.deviceId) {
      return send(409, { error: "another phone is linked on this cable" });
    }
    if (route === "/link/revoke") {
      forget(who.deviceId);
      return send(200, { ok: true, state: "forgotten" });
    }
    if (route === "/link/pair-qr") {
      const code = body && body.code;
      if (!consumePairCode(code)) {
        return send(403, { error: "QR pairing code expired or invalid — click New QR code on the PC" });
      }
      const trustMode = who.trustMode === "local-qr" ? "local-qr" : "enrolled";
      const model = String((body && body.model) || (entry && entry.model) || (pins.get(who.deviceId) && pins.get(who.deviceId).model) || "Phone").slice(0, 60);
      pins.pin(who.deviceId, { pub: who.pub, model, approvedAt: new Date(now()).toISOString(), trustMode });
      checkedAt.set(who.deviceId, now());
      if (entry) entry.deviceId = who.deviceId;
      else sessions.set(who.deviceId, { at: now(), transport });
      onChange();
      const where = meshAddress();
      return send(200, {
        state: "approved",
        desk_id: deskId(),
        name: deskName,
        transport,
        trust_mode: trustMode,
        screen_path: "/link/screen",
        ...(where ? { mesh: where } : {}),
      });
    }
    if (route === "/link/hello") {
      if (who.pinned) {
        if (entry) entry.deviceId = who.deviceId;
        else sessions.set(who.deviceId, { at: now(), transport });
        onChange();
        const where = meshAddress();
        return send(200, { state: "approved", desk_id: deskId(), name: deskName, transport, ...(where ? { mesh: where } : {}) });
      }
      if (ctx.kind !== "cable") {
        return send(403, { error: "approve this phone on the PC over the USB cable first" });
      }
      if (refused.has(`${ctx.serial}|${who.deviceId}`)) return send(200, { state: "refused" });
      const model = String((body && body.model) || (entry && entry.model) || "phone").slice(0, 40);
      ask(ctx.serial, who.deviceId, who.pub, model);
      return send(200, { state: "pending", message: "Approve this phone on the PC" });
    }
    // /link/do
    if (!who.pinned) return send(403, { error: "this phone is not linked: POST /link/hello and approve it on the PC" });
    if (entry) {
      if (entry.deviceId !== who.deviceId) return send(403, { error: "this phone is not linked: POST /link/hello first" });
    } else {
      const sess = sessions.get(who.deviceId);
      if (!sess || now() - sess.at > IDLE_MS) {
        sessions.delete(who.deviceId);
        return send(403, { error: "idle: the remote session timed out, say hello again", idle: true });
      }
      sess.at = now();
    }
    const action = String((body && body.action) || "");
    if (!ACTIONS.has(action) || typeof actions[action] !== "function") {
      return send(403, { error: `action not allowed: ${action.slice(0, 40)}` });
    }
    try {
      // Accept both `{ action, args: { ... } }` and flat `{ action, ...payload }` bodies.
      const args = (body && typeof body.args === "object" && body.args && !Array.isArray(body.args))
        ? body.args
        : (body && typeof body === "object" && !Array.isArray(body)
          ? Object.fromEntries(Object.entries(body).filter(([k]) => k !== "action" && k !== "args"))
          : {});
      const meta = {
        deviceId: who.deviceId,
        serial: ctx.kind === "cable" ? ctx.serial : "",
        model: (entry && entry.model) || (pins.get(who.deviceId) && pins.get(who.deviceId).model) || "Phone",
        transport,
      };
      const out = await actions[action](args, meta);
      return send(200, out === undefined ? { ok: true } : out);
    } catch (e) {
      return send(500, { ok: false, error: String((e && e.message) || e).slice(0, 300) });
    }
  }

  /** Revocation from any side: the pin goes, and so does every transport's session. */
  function forget(deviceId) {
    const had = pins.unpin(deviceId);
    for (const s of servers.values()) if (s.deviceId === deviceId) s.deviceId = "";
    sessions.delete(deviceId);
    onChange();
    return had;
  }

  function meshAddress() {
    if (!mesh) return null;
    return { addr: mesh.advertiseHost || mesh.host, port: mesh.port };
  }

  function attachUpgrade(server, kind) {
    if (typeof onUpgrade !== "function") return;
    server.on("upgrade", (req, socket, head) => {
      const transport = kind === "cable" ? "cable" : req.headers["x-aither-via"] === "tunnel" ? "remote" : "mesh";
      const modelFor = (deviceId) => {
        const p = pins.get(deviceId);
        return (p && p.model) || "Phone";
      };
      Promise.resolve(onUpgrade(req, socket, head, { transport, authenticate, modelFor })).catch(() => {
        try { socket.destroy(); } catch { /* gone */ }
      });
    });
  }

  /**
   * The desk on LAN + mesh (0.0.0.0 or tailnet address, MESH_PORT): reachable from a phone on
   * Wi-Fi/LAN, Tailscale, and the Aither tunnel's proxy. Approved phones + one-time QR pair only.
   */
  let meshOpening = null;
  function openMesh(host, port = MESH_PORT, { advertiseHost = "" } = {}) {
    if (mesh) {
      if (advertiseHost && advertiseHost !== mesh.advertiseHost) mesh.advertiseHost = advertiseHost;
      return Promise.resolve(mesh.port);
    }
    if (meshOpening) return meshOpening;
    const server = http.createServer((req, res) => {
      handle({ kind: "mesh" }, req, res).catch(() => { try { res.writeHead(500); res.end(); } catch { /* gone */ } });
    });
    attachUpgrade(server, "mesh");
    meshOpening = new Promise((resolve, reject) => {
      server.once("error", (err) => {
        meshOpening = null;
        reject(err);
      });
      server.listen(port, host, () => {
        mesh = { server, host, advertiseHost: advertiseHost || host, port: server.address().port };
        meshOpening = null;
        onChange();
        resolve(mesh.port);
      });
    });
    return meshOpening;
  }

  /**
   * Ensure the LAN/Tailscale Phone Link server (:47938) is listening immediately and
   * advertising the live LAN IPv4 (e.g. 192.168.1.241) + Tailscale IP if present.
   */
  async function ensureMesh({ host = "0.0.0.0", port = MESH_PORT, ifaces = null } = {}) {
    const netIfaces = ifaces || os.networkInterfaces();
    const lanAddrs = lanAddressesOf(netIfaces);
    const meshAddr = meshAddressOf(netIfaces) || "";
    const advertiseHost = meshAddr || lanAddrs[0] || "127.0.0.1";
    const boundPort = await openMesh(host, port, { advertiseHost });
    return {
      listening: Boolean(mesh),
      port: boundPort,
      host: (mesh && mesh.host) || host,
      advertiseHost: (mesh && mesh.advertiseHost) || advertiseHost,
      lanAddrs,
      meshAddr,
    };
  }

  function closeMesh() {
    if (!mesh) return false;
    mesh.server.close();
    if (typeof mesh.server.closeAllConnections === "function") mesh.server.closeAllConnections();
    mesh = null;
    sessions.clear();
    onChange();
    return true;
  }

  /** One server for one cable. Resolves the PC port to reverse the phone's 47937 onto. */
  function openFor(serial, model) {
    const have = servers.get(serial);
    if (have) return Promise.resolve(have.port);
    const server = http.createServer((req, res) => {
      handle({ kind: "cable", serial }, req, res).catch(() => { try { res.writeHead(500); res.end(); } catch { /* gone */ } });
    });
    attachUpgrade(server, "cable");
    return new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, listenHost, () => {
        const port = server.address().port;
        servers.set(serial, { server, port, model, deviceId: "" });
        onChange();
        resolve(port);
      });
    });
  }

  /** The cable is gone (or the owner unlinked): close that server. */
  function closeFor(serial) {
    const s = servers.get(serial);
    if (!s) return false;
    servers.delete(serial);
    for (const k of refused) if (k.startsWith(`${serial}|`)) refused.delete(k);
    s.server.close();
    if (typeof s.server.closeAllConnections === "function") s.server.closeAllConnections();
    onChange();
    return true;
  }

  return {
    openFor,
    closeFor,
    forget,
    openMesh,
    ensureMesh,
    closeMesh,
    meshAddress,
    issuePairCode,
    clearPairCode,
    pairCodeStatus,
    sessions: () => [...sessions.entries()].map(([deviceId, x]) => ({ deviceId, transport: x.transport, at: x.at })),
    links: () => [...servers.entries()].map(([serial, s]) => ({ serial, port: s.port, model: s.model, deviceId: s.deviceId })),
    pinned: () => pins.all(),
    closeAll: () => { for (const serial of [...servers.keys()]) closeFor(serial); closeMesh(); },
  };
}

function readJson(req, limit) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on("data", (c) => {
      size += c.length;
      if (size > limit) {
        const e = new Error("body too large");
        e.status = 413;
        reject(e);
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => {
      const text = Buffer.concat(chunks).toString("utf8");
      if (!text) return resolve({});
      try { resolve(JSON.parse(text)); } catch { const e = new Error("body is not JSON"); e.status = 400; reject(e); }
    });
    req.on("error", reject);
  });
}

/**
 * Identity's word on a device, through `adk devices status <id> --json` (the owner's
 * signed-in adk; GET /v1/nodes/{id}). runAdk(argv) -> {ok, data, error} (link-client.cjs).
 */
async function adkEnrollment(runAdk, deviceId) {
  if (!DEVICE_ID.test(deviceId)) return { status: "unknown", error: "bad device id" };
  const r = await runAdk(["devices", "status", deviceId, "--json"]);
  const n = r && r.data;
  if (r && r.ok && n && n.node_id === deviceId) {
    const pub = String(n.seal_pubkey || "");
    return PUB_HEX.test(pub) ? { status: "enrolled", pub } : { status: "unknown", error: "no device key on record" };
  }
  // adk prints a refusal as "x HTTP <status> from GET <url>" (adk/devices.py _print_refusal)
  if (r && /^x HTTP 404 /m.test(String(r.stdout || ""))) return { status: "removed" };
  return { status: "unknown", error: String((r && r.error) || "identity did not answer").slice(0, 120) };
}

/** This PC's tailnet (CGNAT 100.64.0.0/10) IPv4 from os.networkInterfaces(), or null. */
function meshAddressOf(ifaces) {
  for (const list of Object.values(ifaces || {})) {
    for (const a of list || []) {
      if (a.family !== "IPv4" && a.family !== 4) continue;
      const [x, y] = String(a.address).split(".").map(Number);
      if (x === 100 && y >= 64 && y <= 127) return a.address;
    }
  }
  return null;
}

/** Non-virtual private LAN IPv4 addresses (Wi-Fi / Ethernet) reachable by a phone on the same router. */
function lanAddressesOf(ifaces) {
  const out = [];
  const skipName = /vethernet|wsl|docker|podman|cni-|virbr|br-|hyper-v|loopback|tailscale|wireguard|zerotier|vbox|vmware/i;
  for (const [name, list] of Object.entries(ifaces || {})) {
    if (skipName.test(name)) continue;
    for (const a of list || []) {
      if (a.internal || (a.family !== "IPv4" && a.family !== 4)) continue;
      const ip = String(a.address || "");
      const [x, y] = ip.split(".").map(Number);
      const isPrivate = x === 10 || (x === 172 && y >= 16 && y <= 31) || (x === 192 && y === 168);
      if (isPrivate && !out.includes(ip)) out.push(ip);
    }
  }
  return out;
}

/**
 * The tray rows for the phones on the cable: "Phone connected: <model>" and the one
 * click, "Use this phone with Aither"; once linked, "Unlink" and "Forget this phone".
 */
function trayItems(phones, links, { use, unlink, forget }) {
  const rows = [];
  for (const p of phones) {
    const link = links.find((l) => l.serial === p.serial);
    if (p.state === "unauthorized") {
      rows.push({ label: `Phone connected: ${p.model} (allow USB debugging on the phone)`, enabled: false });
    } else if (p.state !== "device") {
      rows.push({ label: `Phone connected: ${p.model} (${p.state})`, enabled: false });
    } else if (link && link.deviceId) {
      rows.push({ label: `Phone linked: ${p.model}`, enabled: false },
        { label: "Unlink this phone", click: () => unlink(p.serial) },
        { label: "Forget this phone", click: () => forget(link.deviceId, p.serial) });
    } else if (link) {
      rows.push({ label: `Phone connected: ${p.model} (open Aither on the phone)`, enabled: false },
        { label: "Stop offering this phone", click: () => unlink(p.serial) });
    } else {
      rows.push({ label: `Phone connected: ${p.model}`, enabled: false },
        { label: "Use this phone with Aither", click: () => use(p.serial) });
    }
  }
  return rows.length ? [{ type: "separator" }, ...rows] : [];
}

module.exports = {
  ACTIONS, SUITE_ACTIONS, MAX_FILE_BODY, IDLE_MS, MESH_PORT, lanAddressesOf, meshAddressOf, trayItems, CLOCK_SKEW_S, HELLO_DOMAIN, PinStore, adkEnrollment, audienceOf, createFileShelf,
  createPhoneLink, helloMessage, parseHelloHeader, safeFileName, verifySig,
};
