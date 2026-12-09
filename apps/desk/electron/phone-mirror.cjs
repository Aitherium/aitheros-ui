"use strict";

/**
 * phone-mirror.cjs -- Native-in-awdesk Virtual Phone over scrcpy-server (v5.0.1).
 *
 * Pure protocol encoder/decoder (ScrcpyVideoParser + control packet builders) plus
 * a zero-dependency Node TCP/ADB session manager that streams raw H.264 Annex-B
 * frames straight into the Phone panel's Chromium WebCodecs VideoDecoder canvas
 * over Electron IPC -- no external SDL window, no npm deps, no cloud middleman.
 *
 * Supports both Mirror mode (phone's live screen) and Virtual Display mode
 * (`new_display=1080x2340/420`, running Android apps virtually inside awdesk
 * without waking the physical screen).
 */

const { execFile, spawn } = require("node:child_process");
const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const https = require("node:https");
const net = require("node:net");
const path = require("node:path");

const SCRCPY_VERSION = "5.0.1";
const SCRCPY_ASSET = `scrcpy-server-v${SCRCPY_VERSION}`;
const SCRCPY_URL = `https://github.com/Genymobile/scrcpy/releases/download/v${SCRCPY_VERSION}/${SCRCPY_ASSET}`;
const SCRCPY_SHA256 = "764eb6f79811d5211fe9df341120882ba9994c7a61b897d7bf3fb662e53bc536";
const REMOTE_JAR = "/data/local/tmp/aither-scrcpy-server.jar";

const CODEC_H264 = 0x68323634; // "h264"
const DEVICE_NAME_LEN = 64;

const PACKET_FLAG_SESSION = 0x80000000;
const PACKET_FLAG_CONFIG = 0x40000000;
const PACKET_FLAG_KEY_FRAME = 0x20000000;

const CTRL = Object.freeze({
  INJECT_KEYCODE: 0,
  INJECT_TEXT: 1,
  INJECT_TOUCH_EVENT: 2,
  INJECT_SCROLL_EVENT: 3,
  BACK_OR_SCREEN_ON: 4,
  EXPAND_NOTIFICATION_PANEL: 5,
  EXPAND_SETTINGS_PANEL: 6,
  COLLAPSE_PANELS: 7,
  GET_CLIPBOARD: 8,
  SET_CLIPBOARD: 9,
  SET_DISPLAY_POWER: 10,
  ROTATE_DEVICE: 11,
  START_APP: 16,
  RESET_VIDEO: 17,
  RESIZE_DISPLAY: 21,
});

const SERIAL_RE = /^[A-Za-z0-9._:-]{1,96}$/;
const VIRTUAL_SIZE_RE = /^\d{3,4}x\d{3,4}(?:\/\d{2,3})?$/;
const PKG_RE = /^[A-Za-z][A-Za-z0-9_.]*$/;

const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));

/**
 * Incremental parser for scrcpy v5.0.1's video socket stream:
 *   1. 64-byte UTF-8 NUL-padded device name
 *   2. 4-byte codec ID (e.g. 0x68323634 = "h264")
 *   3. Stream of 12-byte headers:
 *        - top bit (0x80000000) set -> session meta (width, height), 0 payload bytes
 *        - otherwise -> frame meta (flags/pts u64, size u32) + `size` payload bytes
 */
class ScrcpyVideoParser {
  constructor(onMessage) {
    this.onMessage = onMessage;
    this.phase = "device";
    this.buf = Buffer.alloc(0);
    this.pendingMeta = null;
  }

  push(chunk) {
    if (!chunk || !chunk.length) return;
    this.buf = this.buf.length ? Buffer.concat([this.buf, chunk]) : Buffer.from(chunk);
    for (;;) {
      if (this.phase === "device") {
        if (this.buf.length < DEVICE_NAME_LEN) return;
        const raw = this.buf.subarray(0, DEVICE_NAME_LEN);
        const nul = raw.indexOf(0);
        const deviceName = raw.subarray(0, nul >= 0 ? nul : DEVICE_NAME_LEN).toString("utf8");
        this.buf = this.buf.subarray(DEVICE_NAME_LEN);
        this.phase = "codec";
        this.onMessage({ type: "device", deviceName });
        continue;
      }
      if (this.phase === "codec") {
        if (this.buf.length < 4) return;
        const codecId = this.buf.readUInt32BE(0);
        this.buf = this.buf.subarray(4);
        this.phase = "header";
        this.onMessage({ type: "codec", codecId });
        continue;
      }
      if (this.phase === "header") {
        if (this.buf.length < 12) return;
        const hi = this.buf.readUInt32BE(0);
        if ((hi & PACKET_FLAG_SESSION) !== 0) {
          const width = this.buf.readUInt32BE(4);
          const height = this.buf.readUInt32BE(8);
          const clientResize = (hi & 1) !== 0;
          this.buf = this.buf.subarray(12);
          this.onMessage({ type: "session", width, height, clientResize });
          continue;
        }
        const ptsAndFlags = this.buf.readBigUInt64BE(0);
        const size = this.buf.readUInt32BE(8);
        const config = (hi & PACKET_FLAG_CONFIG) !== 0;
        const key = (hi & PACKET_FLAG_KEY_FRAME) !== 0;
        const pts = Number(ptsAndFlags & 0x1fffffffffffffffn);
        this.buf = this.buf.subarray(12);
        this.pendingMeta = { pts, config, key, size };
        this.phase = "payload";
        continue;
      }
      if (this.phase === "payload") {
        const meta = this.pendingMeta;
        if (this.buf.length < meta.size) return;
        const data = Buffer.from(this.buf.subarray(0, meta.size));
        this.buf = this.buf.subarray(meta.size);
        this.pendingMeta = null;
        this.phase = "header";
        this.onMessage({ type: "frame", pts: meta.pts, config: meta.config, key: meta.key, data });
      }
    }
  }
}

// ── Control message encoders (scrcpy v5.0.1 ControlMessageReader.java) ──────────

function encodeKeycode(action, keycode, repeat = 0, metaState = 0) {
  const b = Buffer.alloc(14);
  b.writeUInt8(CTRL.INJECT_KEYCODE, 0);
  b.writeUInt8(action & 0xff, 1);
  b.writeInt32BE(keycode | 0, 2);
  b.writeInt32BE(repeat | 0, 6);
  b.writeInt32BE(metaState | 0, 10);
  return b;
}

function encodeText(text) {
  const utf8 = Buffer.from(String(text || "").slice(0, 300), "utf8");
  const b = Buffer.alloc(5 + utf8.length);
  b.writeUInt8(CTRL.INJECT_TEXT, 0);
  b.writeUInt32BE(utf8.length, 1);
  utf8.copy(b, 5);
  return b;
}

function encodeTouch({ action = 0, pointerId = -1n, x = 0, y = 0, width = 1080, height = 2340,
  pressure = 1, actionButton = 1, buttons = 1 } = {}) {
  const b = Buffer.alloc(32);
  b.writeUInt8(CTRL.INJECT_TOUCH_EVENT, 0);
  b.writeUInt8(action & 0xff, 1);
  b.writeBigInt64BE(BigInt(pointerId), 2);
  b.writeInt32BE(Math.round(x), 10);
  b.writeInt32BE(Math.round(y), 14);
  b.writeUInt16BE(clamp(Math.round(width), 1, 65535), 18);
  b.writeUInt16BE(clamp(Math.round(height), 1, 65535), 20);
  const p = Math.round(clamp(Number(pressure) || 0, 0, 1) * 0xffff);
  b.writeUInt16BE(p, 22);
  b.writeInt32BE(actionButton | 0, 24);
  b.writeInt32BE(buttons | 0, 28);
  return b;
}

function encodeScroll({ x = 0, y = 0, width = 1080, height = 2340, hScroll = 0, vScroll = 0, buttons = 0 } = {}) {
  const b = Buffer.alloc(21);
  b.writeUInt8(CTRL.INJECT_SCROLL_EVENT, 0);
  b.writeInt32BE(Math.round(x), 1);
  b.writeInt32BE(Math.round(y), 5);
  b.writeUInt16BE(clamp(Math.round(width), 1, 65535), 9);
  b.writeUInt16BE(clamp(Math.round(height), 1, 65535), 11);
  // v5.0.1 ControlMessageReader multiplies i16FixedPointToFloat by 16 -> [-16, 16]
  const hs = Math.round(clamp((Number(hScroll) || 0) / 16, -1, 1) * 32767);
  const vs = Math.round(clamp((Number(vScroll) || 0) / 16, -1, 1) * 32767);
  b.writeInt16BE(hs, 13);
  b.writeInt16BE(vs, 15);
  b.writeInt32BE(buttons | 0, 17);
  return b;
}

function encodeBackOrScreenOn(action = 0) {
  return Buffer.from([CTRL.BACK_OR_SCREEN_ON, action & 0xff]);
}

function encodeSetClipboard(text, paste = false, sequence = 0n) {
  const utf8 = Buffer.from(String(text || "").slice(0, 65536), "utf8");
  const b = Buffer.alloc(14 + utf8.length);
  b.writeUInt8(CTRL.SET_CLIPBOARD, 0);
  b.writeBigUInt64BE(BigInt(sequence), 1);
  b.writeUInt8(paste ? 1 : 0, 9);
  b.writeUInt32BE(utf8.length, 10);
  utf8.copy(b, 14);
  return b;
}

function encodeStartApp(name) {
  const utf8 = Buffer.from(String(name || "").trim().slice(0, 200), "utf8");
  if (!utf8.length || utf8.length > 255) throw new Error("invalid app name");
  const b = Buffer.alloc(2 + utf8.length);
  b.writeUInt8(CTRL.START_APP, 0);
  b.writeUInt8(utf8.length, 1);
  utf8.copy(b, 2);
  return b;
}

function encodeResizeDisplay(width, height) {
  const b = Buffer.alloc(5);
  b.writeUInt8(CTRL.RESIZE_DISPLAY, 0);
  b.writeUInt16BE(clamp(Math.round(width), 320, 4096), 1);
  b.writeUInt16BE(clamp(Math.round(height), 480, 4096), 3);
  return b;
}

function encodeSimple(type) {
  return Buffer.from([type & 0xff]);
}

function serverArgs({ scid, mode = "mirror", maxSize = 1280, maxFps = 60, virtualSize = "1080x2340/420" } = {}) {
  const args = [
    `CLASSPATH=${REMOTE_JAR}`,
    "app_process", "/", "com.genymobile.scrcpy.Server", SCRCPY_VERSION,
    `scid=${scid}`,
    "log_level=info",
    "audio=false",
    "video_codec=h264",
    `max_size=${clamp(Number(maxSize) || 1280, 480, 2560)}`,
    `max_fps=${clamp(Number(maxFps) || 60, 10, 120)}`,
    "video_bit_rate=6000000",
    "control=true",
    "clipboard_autosync=true",
    "power_on=true",
    "cleanup=true",
  ];
  if (mode === "virtual") {
    const spec = VIRTUAL_SIZE_RE.test(String(virtualSize || "")) ? String(virtualSize) : "1080x2340/420";
    args.push(`new_display=${spec}`);
    args.push("vd_system_decorations=true");
  }
  return args;
}

function downloadFile(url, dest, redirects = 5) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: { "User-Agent": "awdesk-phone-mirror" } }, (res) => {
      if ([301, 302, 303, 307, 308].includes(res.statusCode) && res.headers.location && redirects > 0) {
        res.resume();
        return downloadFile(res.headers.location, dest, redirects - 1).then(resolve, reject);
      }
      if (res.statusCode !== 200) {
        res.resume();
        return reject(new Error(`scrcpy-server download HTTP ${res.statusCode}`));
      }
      fs.mkdirSync(path.dirname(dest), { recursive: true });
      const tmp = `${dest}.tmp`;
      const out = fs.createWriteStream(tmp);
      res.pipe(out);
      out.on("finish", () => {
        out.close(() => {
          try {
            const hash = nodeCrypto.createHash("sha256").update(fs.readFileSync(tmp)).digest("hex");
            if (hash !== SCRCPY_SHA256) {
              fs.rmSync(tmp, { force: true });
              return reject(new Error(`scrcpy-server sha256 mismatch: ${hash}`));
            }
            fs.renameSync(tmp, dest);
            resolve(dest);
          } catch (e) { reject(e); }
        });
      });
      out.on("error", (e) => { fs.rmSync(tmp, { force: true }); reject(e); });
    });
    req.setTimeout(30_000, () => req.destroy(new Error("scrcpy-server download timed out")));
    req.on("error", reject);
  });
}

async function ensureServerJar(dataDir) {
  const dest = path.join(dataDir, "phone-mirror", SCRCPY_ASSET);
  if (fs.existsSync(dest)) {
    const hash = nodeCrypto.createHash("sha256").update(fs.readFileSync(dest)).digest("hex");
    if (hash === SCRCPY_SHA256) return dest;
  }
  return downloadFile(SCRCPY_URL, dest);
}

function runAdb(adbBin, argv, timeoutMs = 15_000) {
  return new Promise((resolve) => {
    execFile(adbBin, argv, { timeout: timeoutMs, windowsHide: true, maxBuffer: 512 * 1024 }, (err, stdout, stderr) => {
      resolve({ ok: !err, error: err, stdout: String(stdout || ""), stderr: String(stderr || "") });
    });
  });
}

/**
 * Manage one live virtual-phone / mirror session at a time.
 * Emits events via `onEvent({ type, ... })`:
 *   - status: { state: "starting"|"live"|"stopped"|"error", serial, mode, deviceName?, width?, height?, error? }
 *   - session: { width, height }
 *   - frame: { pts, config, key, data: Uint8Array }
 *   - clipboard: { text }
 */
function createPhoneMirror({ dataDir, adbBin = "adb", onEvent = () => {} } = {}) {
  let active = null;

  function emit(ev) {
    try { onEvent(ev); } catch { /* listener error isolated */ }
  }

  function status() {
    if (!active) return { state: "stopped", serial: "", mode: "mirror", width: 0, height: 0, deviceName: "" };
    return {
      state: active.state,
      serial: active.serial,
      mode: active.mode,
      width: active.width,
      height: active.height,
      deviceName: active.deviceName,
    };
  }

  async function stop() {
    const cur = active;
    active = null;
    if (!cur) return { ok: true };
    cur.stopped = true;
    try { cur.videoSocket?.destroy(); } catch { /* ignore */ }
    try { cur.controlSocket?.destroy(); } catch { /* ignore */ }
    try { cur.server?.close(); } catch { /* ignore */ }
    try { cur.proc?.kill(); } catch { /* ignore */ }
    if (cur.serial && cur.socketName) {
      await runAdb(adbBin, ["-s", cur.serial, "reverse", "--remove", `localabstract:${cur.socketName}`], 5000).catch(() => {});
    }
    emit({ type: "status", state: "stopped", serial: cur.serial, mode: cur.mode });
    return { ok: true };
  }

  async function start(serial, { mode = "mirror", maxSize = 1280, maxFps = 60, virtualSize = "1080x2340/420", startApp = "" } = {}) {
    if (!SERIAL_RE.test(String(serial || ""))) return { ok: false, error: "bad phone serial" };
    await stop();
    const scid = nodeCrypto.randomBytes(4).toString("hex").replace(/^./, (c) => (parseInt(c, 16) & 0x7).toString(16));
    const socketName = `scrcpy_${scid}`;
    const sess = {
      serial, mode: mode === "virtual" ? "virtual" : "mirror", scid, socketName,
      state: "starting", width: 0, height: 0, deviceName: "", stopped: false,
      server: null, videoSocket: null, controlSocket: null, proc: null,
      pendingApp: PKG_RE.test(String(startApp || "")) ? String(startApp) : "",
    };
    active = sess;
    emit({ type: "status", state: "starting", serial, mode: sess.mode });

    let jarPath;
    try {
      jarPath = await ensureServerJar(dataDir);
    } catch (e) {
      if (active === sess) active = null;
      const err = `Could not prepare virtual phone engine: ${e?.message || e}`;
      emit({ type: "status", state: "error", serial, mode: sess.mode, error: err });
      return { ok: false, error: err };
    }
    if (sess.stopped) return { ok: false, error: "cancelled" };

    const push = await runAdb(adbBin, ["-s", serial, "push", jarPath, REMOTE_JAR], 20_000);
    if (!push.ok) {
      if (active === sess) active = null;
      const err = `adb push failed: ${(push.stderr || push.error?.message || "").slice(0, 200)}`;
      emit({ type: "status", state: "error", serial, mode: sess.mode, error: err });
      return { ok: false, error: err };
    }

    const server = net.createServer();
    sess.server = server;
    await new Promise((resolve, reject) => {
      server.once("error", reject);
      server.listen(0, "127.0.0.1", resolve);
    });
    const localPort = server.address().port;

    const rev = await runAdb(adbBin, ["-s", serial, "reverse", `localabstract:${socketName}`, `tcp:${localPort}`], 10_000);
    if (!rev.ok) {
      await stop();
      const err = `adb reverse failed: ${(rev.stderr || rev.error?.message || "").slice(0, 200)}`;
      emit({ type: "status", state: "error", serial, mode: sess.mode, error: err });
      return { ok: false, error: err };
    }

    let sockCount = 0;
    let deviceCtrlBuf = Buffer.alloc(0);
    const parser = new ScrcpyVideoParser((msg) => {
      if (sess.stopped || active !== sess) return;
      if (msg.type === "device") {
        sess.deviceName = msg.deviceName;
      } else if (msg.type === "codec") {
        if (msg.codecId !== CODEC_H264) {
          emit({ type: "status", state: "error", serial, mode: sess.mode, error: `unexpected codec 0x${msg.codecId.toString(16)}` });
        }
      } else if (msg.type === "session") {
        sess.width = msg.width;
        sess.height = msg.height;
        sess.state = "live";
        emit({ type: "session", width: msg.width, height: msg.height, deviceName: sess.deviceName });
        emit({ type: "status", ...status() });
      } else if (msg.type === "frame") {
        emit({ type: "frame", pts: msg.pts, config: msg.config, key: msg.key, data: msg.data });
      }
    });

    server.on("connection", (sock) => {
      if (sess.stopped || active !== sess) { sock.destroy(); return; }
      sock.setNoDelay(true);
      sockCount += 1;
      if (sockCount === 1) {
        sess.videoSocket = sock;
        sock.on("data", (chunk) => parser.push(chunk));
        sock.on("close", () => { if (!sess.stopped && active === sess) void stop(); });
        sock.on("error", () => {});
      } else if (sockCount === 2) {
        sess.controlSocket = sock;
        if (sess.pendingApp) {
          try { sock.write(encodeStartApp(sess.pendingApp)); } catch { /* ignore */ }
          sess.pendingApp = "";
        }
        // Device -> client messages on control socket: type 0 = clipboard [0, len:u32, utf8]
        sock.on("data", (chunk) => {
          deviceCtrlBuf = deviceCtrlBuf.length ? Buffer.concat([deviceCtrlBuf, chunk]) : Buffer.from(chunk);
          while (deviceCtrlBuf.length >= 5) {
            const t = deviceCtrlBuf.readUInt8(0);
            if (t === 0) {
              const len = deviceCtrlBuf.readUInt32BE(1);
              if (deviceCtrlBuf.length < 5 + len) break;
              const text = deviceCtrlBuf.subarray(5, 5 + len).toString("utf8");
              deviceCtrlBuf = deviceCtrlBuf.subarray(5 + len);
              emit({ type: "clipboard", text });
            } else if (t === 1) {
              if (deviceCtrlBuf.length < 9) break;
              deviceCtrlBuf = deviceCtrlBuf.subarray(9);
            } else {
              deviceCtrlBuf = Buffer.alloc(0);
              break;
            }
          }
        });
        sock.on("error", () => {});
      } else {
        sock.destroy();
      }
    });

    const args = ["-s", serial, "shell", ...serverArgs({ scid, mode: sess.mode, maxSize, maxFps, virtualSize })];
    const proc = spawn(adbBin, args, { windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
    sess.proc = proc;
    let stderrTail = "";
    proc.stderr?.on("data", (d) => { stderrTail = (stderrTail + String(d)).slice(-400); });
    proc.stdout?.on("data", (d) => { stderrTail = (stderrTail + String(d)).slice(-400); });
    proc.on("exit", (code) => {
      if (!sess.stopped && active === sess) {
        const err = code ? `Virtual phone ended (exit ${code}): ${stderrTail.trim().slice(0, 180)}` : "";
        active = null;
        emit({ type: "status", state: err ? "error" : "stopped", serial, mode: sess.mode, error: err });
      }
    });
    return { ok: true, serial, mode: sess.mode };
  }

  function sendControl(buf) {
    if (!active || !active.controlSocket || active.controlSocket.destroyed) return false;
    try { active.controlSocket.write(buf); return true; } catch { return false; }
  }

  function input(ev) {
    if (!ev || typeof ev !== "object" || !active) return false;
    const width = active.width || 1080;
    const height = active.height || 2340;
    switch (ev.kind) {
      case "touch":
        return sendControl(encodeTouch({
          action: ev.action, pointerId: -1n,
          x: ev.x, y: ev.y, width, height,
          pressure: ev.action === 1 ? 0 : 1,
          actionButton: ev.action === 1 ? 0 : 1,
          buttons: ev.action === 1 ? 0 : 1,
        }));
      case "scroll":
        return sendControl(encodeScroll({ x: ev.x, y: ev.y, width, height, hScroll: ev.hScroll, vScroll: ev.vScroll }));
      case "key":
        return sendControl(encodeKeycode(ev.action, ev.keycode, ev.repeat || 0, ev.metaState || 0));
      case "text":
        return sendControl(encodeText(ev.text));
      case "back":
        sendControl(encodeBackOrScreenOn(0));
        return sendControl(encodeBackOrScreenOn(1));
      case "home":
        sendControl(encodeKeycode(0, 3));
        return sendControl(encodeKeycode(1, 3));
      case "recents":
        sendControl(encodeKeycode(0, 187));
        return sendControl(encodeKeycode(1, 187));
      case "power":
        sendControl(encodeKeycode(0, 26));
        return sendControl(encodeKeycode(1, 26));
      case "notifications":
        return sendControl(encodeSimple(CTRL.EXPAND_NOTIFICATION_PANEL));
      case "rotate":
        return sendControl(encodeSimple(CTRL.ROTATE_DEVICE));
      case "clipboard":
        return sendControl(encodeSetClipboard(ev.text, Boolean(ev.paste)));
      case "start-app":
        return PKG_RE.test(String(ev.pkg || "")) ? sendControl(encodeStartApp(ev.pkg)) : false;
      case "resize":
        return sendControl(encodeResizeDisplay(ev.width, ev.height));
      default:
        return false;
    }
  }

  return { start, stop, status, input };
}

module.exports = {
  CODEC_H264,
  CTRL,
  SCRCPY_SHA256,
  SCRCPY_URL,
  SCRCPY_VERSION,
  ScrcpyVideoParser,
  createPhoneMirror,
  encodeBackOrScreenOn,
  encodeKeycode,
  encodeResizeDisplay,
  encodeScroll,
  encodeSetClipboard,
  encodeSimple,
  encodeStartApp,
  encodeText,
  encodeTouch,
  ensureServerJar,
  serverArgs,
};
