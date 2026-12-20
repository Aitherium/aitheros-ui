"use strict";

/**
 * phone-panel -- Native-in-awdesk Virtual Phone + Notification Bridge panel.
 *
 * Replaces Microsoft Phone Link:
 *   - Left pane: live 60fps interactive Virtual Phone / Mirror canvas decoded
 *     directly in Chromium via WebCodecs (`scrcpy-server` over ADB reverse),
 *     supporting both Mirror mode and Android Virtual Display mode (`--new-display`).
 *   - Right pane: USB + Wireless ADB connect/pair, link controls, live phone
 *     notifications (mirrored as Fairy Decision Cards with Reply / Dismiss /
 *     Open in Virtual Phone), and honest capabilities list.
 */

const { execFile } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const PKG_RE = /^[A-Za-z][A-Za-z0-9_.]*$/;
const SERIAL_RE = /^[A-Za-z0-9._:-]{1,96}$/;
const B64_RE = /^[A-Za-z0-9+/=]+$/;

const VERBS = Object.freeze([
  "link", "unlink", "open-app", "capture", "forget",
  "mirror-start", "virtual-start", "mirror-stop",
  "wifi-connect", "wifi-pair", "qr-refresh", "adb-qr-start",
  "notif-dismiss", "notif-reply", "notif-open",
  "apps-refresh", "app-open", "app-pin", "clipboard-push",
]);

function humanLabelFromPkg(pkg) {
  const seg = String(pkg || "").split(".").filter(Boolean).pop() || "App";
  return seg
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/\b\w/g, (c) => c.toUpperCase())
    .slice(0, 80);
}

function appSlugFromPkg(pkg) {
  return String(pkg || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64) || "app";
}

/**
 * Write a native XDG `.desktop` launcher (`~/.local/share/applications/aither-phone-<slug>.desktop`)
 * that launches the phone app inside awdesk Virtual Phone Twin via `awdesk phone launch <pkg>`.
 */
function pinPhoneAppDesktop({
  pkg,
  label = "",
  iconB64 = "",
  applicationsDir = path.join(os.homedir(), ".local", "share", "applications"),
  iconsDir = path.join(os.homedir(), ".local", "share", "icons"),
  awdeskBin = path.join(os.homedir(), ".local", "bin", "awdesk"),
} = {}) {
  const cleanPkg = String(pkg || "").trim().slice(0, 160);
  if (!PKG_RE.test(cleanPkg)) {
    return { ok: false, error: "invalid Android package name" };
  }
  const slug = appSlugFromPkg(cleanPkg);
  // eslint-disable-next-line no-control-regex -- prevent desktop entry newline/control injection
  const cleanLabel = String(label || humanLabelFromPkg(cleanPkg)).replace(/[\r\n\x00-\x1f\x7f]/g, " ").replace(/\s+/g, " ").trim().slice(0, 80) || humanLabelFromPkg(cleanPkg);
  let iconField = "phone";
  if (typeof iconB64 === "string" && iconB64.trim()) {
    const cleaned = iconB64.replace(/^data:image\/[a-z0-9.+-]+;base64,/i, "").replace(/\s+/g, "");
    if (cleaned.length <= 128 * 1024 && B64_RE.test(cleaned)) {
      try {
        fs.mkdirSync(iconsDir, { recursive: true });
        const iconPath = path.join(iconsDir, `aither-phone-${slug}.png`);
        const tmpIcon = `${iconPath}.tmp`;
        fs.writeFileSync(tmpIcon, Buffer.from(cleaned, "base64"), { mode: 0o644 });
        fs.renameSync(tmpIcon, iconPath);
        iconField = iconPath;
      } catch { /* fallback to generic phone icon */ }
    }
  }
  const execLine = `${awdeskBin} phone launch ${cleanPkg}`;
  const content = [
    "[Desktop Entry]",
    "Version=1.0",
    "Type=Application",
    `Name=${cleanLabel} (Phone)`,
    `Comment=Launch ${cleanLabel} in Aither Virtual Phone Twin`,
    `Exec=${execLine}`,
    `Icon=${iconField}`,
    "Terminal=false",
    "Categories=Network;Utility;AitherPhone;",
    `Keywords=phone;android;aither;${cleanPkg};`,
    "StartupNotify=true",
    "",
  ].join("\n");
  fs.mkdirSync(applicationsDir, { recursive: true });
  const filePath = path.join(applicationsDir, `aither-phone-${slug}.desktop`);
  const tmpFile = `${filePath}.tmp`;
  fs.writeFileSync(tmpFile, content, { mode: 0o644 });
  fs.renameSync(tmpFile, filePath);
  return { ok: true, pkg: cleanPkg, label: cleanLabel, slug, path: filePath, exec: execLine, icon: iconField };
}

const INPUT_KINDS = Object.freeze(new Set([
  "touch", "scroll", "key", "text", "clipboard",
  "back", "home", "recents", "notifications", "rotate", "power", "open-app", "start-app",
]));

/**
 * Pure loopback HTTP router for `/phone/*` on `awdesk` (`127.0.0.1:47931`).
 * Wired in `main.cjs` and directly unit-testable with `createBridgeServer()`.
 */
function createPhoneBridgeHandler({
  snapshot = () => describePhone(),
  ensureMesh = async () => ({ listening: false, port: 47938, lanAddrs: [], meshAddr: "" }),
  openPanel = async () => ({ ok: true }),
  buildQr = () => null,
  getApps = async () => ({ apps: [], deviceId: "", model: "", source: "none", updatedAt: 0 }),
  openApp = async () => ({ ok: false, error: "openApp unavailable" }),
  getNotifications = () => [],
  act = async () => ({ ok: false, error: "action unavailable" }),
  sendInput = () => false,
  pinDesktop = (opts) => pinPhoneAppDesktop(opts),
  getSnapshot = () => ({ ok: true, available: false }),
  getSnapshotBuffer = () => null,
  getDeskId = () => "",
  getDeskName = () => os.hostname(),
  getStreamStatus = () => null,
} = {}) {
  async function statusPayload() {
    const snap = await Promise.resolve(snapshot());
    const net = (snap && snap.network) || {};
    const notifs = Array.isArray(snap && snap.notifications) ? snap.notifications : [];
    const apps = Array.isArray(snap && snap.apps) ? snap.apps : [];
    return {
      ok: true,
      ...snap,
      lanAddrs: Array.isArray(net.lanAddrs) ? net.lanAddrs : [],
      meshAddr: String(net.meshAddr || ""),
      port: Number(net.port) || 47938,
      meshListening: Boolean(net.listening),
      mirrorState: String((snap && snap.mirror && snap.mirror.state) || "stopped"),
      notificationsCount: notifs.length,
      appsCount: apps.length,
      deskId: String(getDeskId() || ""),
      deskName: String(getDeskName() || ""),
      stream: getStreamStatus ? getStreamStatus() : null,
    };
  }

  return async function handlePhoneRoute({ route, method, query = {}, body = {} } = {}) {
    const q = query && typeof query === "object" ? query : {};
    const b = body && typeof body === "object" ? body : {};

    if (route === "status") {
      return statusPayload();
    }

    if (route === "open") {
      await Promise.resolve(ensureMesh()).catch(() => null);
      await Promise.resolve(openPanel(String(b.serial || "")));
      if (b.pkg && PKG_RE.test(String(b.pkg).trim())) {
        await Promise.resolve(openApp({ pkg: String(b.pkg).trim(), serial: String(b.serial || ""), openPanel: true }));
      }
      return { ...(await statusPayload()), opened: true };
    }

    if (route === "qr") {
      const refresh = q.refresh === "1" || q.refresh === "true" || Boolean(b.refresh);
      const meshInfo = await Promise.resolve(ensureMesh()).catch(() => null);
      const qr = await Promise.resolve(buildQr({ refresh }));
      if (!qr) return { _status: 503, ok: false, error: "phone link not ready" };
      const lanAddrs = Array.isArray(qr.lanAddrs) ? qr.lanAddrs
        : (Array.isArray(qr.addrs) ? qr.addrs : ((meshInfo && meshInfo.lanAddrs) || []));
      return {
        ok: true,
        code: qr.code,
        expiresAt: qr.expiresAt || 0,
        uri: qr.uri || qr.text || "",
        text: qr.text || qr.uri || "",
        qrDataUrl: qr.qrDataUrl || "",
        lanAddrs,
        meshAddr: qr.meshAddr || (meshInfo && meshInfo.meshAddr) || "",
        port: Number(qr.port) || (meshInfo && meshInfo.port) || 47938,
        meshListening: Boolean(meshInfo && meshInfo.listening),
        deskId: qr.deskId || String(getDeskId() || ""),
        deskName: qr.deskName || String(getDeskName() || ""),
        message: qr.message || "",
      };
    }

    if (route === "apps") {
      const refresh = q.refresh === "1" || q.refresh === "true";
      const res = await Promise.resolve(getApps({ refresh }));
      const apps = Array.isArray(res && res.apps) ? res.apps : [];
      return {
        ok: true,
        apps,
        count: apps.length,
        deviceId: (res && res.deviceId) || "",
        model: (res && res.model) || "",
        source: (res && res.source) || "cache",
        updatedAt: Number(res && res.updatedAt) || 0,
        ...(res && res.requested ? { requested: true } : {}),
      };
    }

    if (route === "app/open") {
      const pkg = String(b.pkg || "").trim();
      if (!PKG_RE.test(pkg)) {
        return { _status: 400, ok: false, error: "valid Android package name required" };
      }
      await Promise.resolve(ensureMesh()).catch(() => null);
      const openPanelFlag = b.openPanel !== false;
      const r = await Promise.resolve(openApp({ pkg, serial: String(b.serial || ""), openPanel: openPanelFlag }));
      return {
        ok: Boolean(r && r.ok !== false),
        pkg,
        openPanel: openPanelFlag,
        ...(r && typeof r === "object" ? r : {}),
      };
    }

    if (route === "notifications") {
      const list = await Promise.resolve(getNotifications());
      const notifications = Array.isArray(list) ? list : [];
      return { ok: true, notifications, count: notifications.length };
    }

    if (route === "pin-desktop") {
      const pkg = String(b.pkg || "").trim();
      if (!PKG_RE.test(pkg)) {
        return { _status: 400, ok: false, error: "valid Android package name required" };
      }
      let label = String(b.label || "").trim();
      let iconB64 = typeof b.iconB64 === "string" ? b.iconB64 : "";
      if (!label || !iconB64) {
        const res = await Promise.resolve(getApps({ refresh: false })).catch(() => null);
        const match = res && Array.isArray(res.apps) ? res.apps.find((a) => a.pkg === pkg) : null;
        if (match) {
          if (!label) label = match.label || "";
          if (!iconB64) iconB64 = match.iconB64 || "";
        }
      }
      const r = await Promise.resolve(pinDesktop({ pkg, label, iconB64 }));
      if (!r || r.ok === false) return { _status: 400, ok: false, error: (r && r.error) || "could not pin app" };
      return r;
    }

    if (route === "snapshot") {
      if (q.raw === "1" || q.raw === "true") {
        const raw = getSnapshotBuffer();
        if (!raw || !Buffer.isBuffer(raw.buffer)) {
          return { _status: 404, ok: false, error: "no raster snapshot available yet" };
        }
        return { _raw: true, status: 200, contentType: raw.mime || "image/jpeg", buffer: raw.buffer };
      }
      const snap = getSnapshot();
      return { ...(snap && typeof snap === "object" ? snap : { ok: true, available: false }), streamPath: "/phone/stream" };
    }

    if (route === "action") {
      const action = String(b.action || b.verb || "").trim();
      if (!action) return { _status: 400, ok: false, error: "missing phone action" };

      if (action === "input") {
        const src = b.event && typeof b.event === "object" ? b.event : b;
        const kind = String(src.kind || "").trim();
        if (!INPUT_KINDS.has(kind)) {
          return { _status: 400, ok: false, error: `unsupported input kind "${kind}"` };
        }
        const ev = { ...src, kind };
        if (src === b) {
          delete ev.action;
          if (b.touchAction !== undefined) ev.action = Number(b.touchAction);
          else if (b.keyAction !== undefined) ev.action = Number(b.keyAction);
        }
        const sent = Boolean(sendInput(ev));
        return { ok: sent, action: "input", kind, ...(sent ? {} : { error: "no active phone connected" }) };
      }

      if (action === "clipboard-push") {
        const text = String(b.text ?? "").slice(0, 65536);
        if (!text) return { _status: 400, ok: false, error: "empty clipboard text" };
        const r = await Promise.resolve(act("clipboard-push", { text, paste: b.paste !== false }));
        return { ok: Boolean(r && r.ok !== false), action, ...(r && typeof r === "object" ? r : {}) };
      }

      const passthrough = new Set([
        "mirror-start", "virtual-start", "mirror-stop", "forget",
        "notif-dismiss", "notif-reply", "notif-open",
        "qr-refresh", "apps-refresh", "app-open", "open-app",
      ]);
      if (!passthrough.has(action)) {
        return { _status: 400, ok: false, error: `unknown phone action "${action}"` };
      }
      const mapped = action === "open-app" && b.pkg ? "app-open" : action;
      const r = await Promise.resolve(act(mapped, b));
      return { ok: Boolean(r && r.ok !== false), action, ...(r && typeof r === "object" ? r : {}) };
    }

    return { _status: 404, ok: false, error: `unknown phone route "${method} /phone/${route}"` };
  };
}

/** Fallback app listing over ADB (`pm list packages -3`) when connected via USB/Wireless ADB. */
function listAdbApps(adbBin, serial, { execFileImpl = execFile } = {}) {
  const s = String(serial || "").trim();
  if (!SERIAL_RE.test(s)) return Promise.resolve({ ok: false, apps: [], error: "bad phone serial" });
  return new Promise((resolve) => {
    execFileImpl(
      adbBin || "adb",
      ["-s", s, "shell", "pm", "list", "packages", "-3"],
      { timeout: 8000, windowsHide: true, maxBuffer: 512 * 1024 },
      (err, stdout, stderr) => {
        if (err) {
          return resolve({ ok: false, apps: [], error: String(stderr || err.message || err).trim().slice(0, 200) });
        }
        const seen = new Set();
        const apps = [];
        for (const line of String(stdout || "").split(/\r?\n/)) {
          const m = /^package:([A-Za-z][A-Za-z0-9_.]*)$/.exec(line.trim());
          if (!m) continue;
          const pkg = m[1];
          if (seen.has(pkg)) continue;
          seen.add(pkg);
          apps.push({ pkg, label: humanLabelFromPkg(pkg), category: "adb", iconB64: "" });
          if (apps.length >= 300) break;
        }
        apps.sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: "base" }));
        return resolve({ ok: true, apps });
      },
    );
  });
}

/** What the phone can do for Aither. `state` is per-link; see describePhone. */
function capabilitiesFor(status, { mirrorState = "stopped", notificationsCount = 0 } = {}) {
  const linked = status === "linked";
  const noPhone = status === "unplugged" || status === "unauthorized" || status === "offline";
  return [
    {
      id: "screen", label: "Virtual Phone & live screen",
      detail: mirrorState === "live"
        ? "Live 60fps interactive phone display inside awdesk — click, swipe, type, or run apps on a virtual screen."
        : "Interactive 60fps Virtual Phone inside awdesk over Wi-Fi, Mesh, or Tunnel (no USB or Developer Options needed).",
      state: noPhone ? "needs-cable" : "ready",
      action: "capture",
    },
    {
      id: "notifications", label: "Phone notifications → Fairies",
      detail: notificationsCount > 0
        ? `${notificationsCount} active phone notification${notificationsCount === 1 ? "" : "s"} mirrored into Fairy Decision Cards — reply, act, or dismiss from your desk.`
        : "Phone notifications mirror into Fairy Decision Cards so you can reply, act, open in Virtual Phone, or dismiss right from your desk.",
      state: linked ? "ready" : "in-app",
    },
    {
      id: "control", label: "Drive this PC from the phone",
      detail: "Show or hide the desktop, open tabs and terminals, start agent tasks, swap files and the clipboard.",
      state: linked ? "ready" : "after-link",
    },
    {
      id: "voice", label: "Voice",
      detail: "Talk to Aither from the phone: the app's assistant and microphone. Wake-word listening is not on by default.",
      state: "in-app",
    },
    {
      id: "camera", label: "Camera as eyes",
      detail: "Point the camera and ask Aither what it sees (Describe, and pages that ask for the camera). It asks before every use.",
      state: "in-app",
    },
  ];
}

function transportLabel(t) {
  if (t === "remote") return "Tunnel";
  if (t === "mesh") return "Wi-Fi / Mesh";
  if (t === "cable") return "USB";
  return "Wi-Fi";
}

/**
 * The panel's whole state from what the desk knows.
 */
function describePhone({
  phone = null,
  link,
  wireless = null,
  pinnedPhones = [],
  network = null,
  busy = "",
  error = "",
  lastCapture = "",
  lastPinned = "",
  mirror = null,
  notifications = [],
  apps = [],
  phones = [],
  qr = null,
  adbQr = null,
} = {}) {
  const wirelessLive = Boolean(wireless && wireless.connected);
  const pinnedList = Array.isArray(pinnedPhones) ? pinnedPhones : [];
  const firstPinned = pinnedList[0] || null;
  const model = (wirelessLive && wireless.model)
    || (phone && phone.model)
    || (link && link.model)
    || (firstPinned && firstPinned.model)
    || "your phone";
  const adbMirrorState = (mirror && mirror.state) || "stopped";
  const nativeMirrorState = wirelessLive ? (wireless.state === "live" ? "live" : "stopped") : "stopped";
  const mirrorState = nativeMirrorState === "live" ? "live" : adbMirrorState;
  const mirrorMode = nativeMirrorState === "live" ? "native" : ((mirror && mirror.mode) || "mirror");
  let status;
  let headline;
  let next;
  if (wirelessLive && !phone) {
    status = "linked";
    headline = `${model} is linked (${transportLabel(wireless.transport)})`;
    next = mirrorState === "live"
      ? "Virtual Phone is live over Aither Link — zero USB, zero Developer Options. Click, swipe, or type directly."
      : "Click Start Virtual Phone to mirror your screen live — phone notifications arrive as Fairy Decision Cards.";
  } else if (!phone) {
    status = "unplugged";
    headline = firstPinned
      ? `${firstPinned.model} is paired — waiting to connect`
      : "Scan QR with the Aither app";
    next = firstPinned
      ? `Open the Aither app on ${firstPinned.model} to connect over Wi-Fi, Mesh, or Tunnel — or scan this QR to pair a phone (no USB, no Developer Options).`
      : "Open the Aither app on your phone → Scan QR. Works over Wi-Fi, Tailscale Mesh, or Tunnel — no USB cable and no Developer Options.";
  } else if (phone.state === "unauthorized") {
    status = "unauthorized";
    headline = `${model} is waiting for you`;
    next = "On the phone, tap Allow on the USB debugging prompt, then come back here.";
  } else if (phone.state !== "device") {
    status = "offline";
    headline = `${model} is ${phone.state}`;
    next = "Unplug and re-plug the cable (or use Aither app Wi-Fi/Mesh pairing instead).";
  } else if (link && link.deviceId) {
    status = "linked";
    headline = `${model} is linked to Aither`;
    next = mirrorState === "live"
      ? `Virtual Phone is live (${mirrorMode === "virtual" ? "Virtual Display" : "Mirror"}). Click, swipe, or type directly.`
      : "Start Virtual Phone or Mirror below — phone notifications arrive as Fairy Decision Cards.";
  } else if (link) {
    status = "waiting-app";
    headline = `${model} is connected`;
    next = "Open Aither on the phone and tap Use this PC, or launch Virtual Phone right now.";
  } else {
    status = "not-linked";
    headline = `${model} is connected`;
    next = "Start Virtual Phone immediately, or link Aither for notifications, clipboard, and files.";
  }
  const verbs = [];
  if (wirelessLive && !phone) {
    if (mirrorState === "live") {
      verbs.push({ verb: "mirror-stop", label: "Stop screen" });
    } else {
      verbs.push({ verb: "mirror-start", label: "Start Virtual Phone", primary: true });
    }
    verbs.push({ verb: "forget", label: "Forget phone" });
  } else if (phone && phone.state === "device") {
    if (mirrorState === "live" || mirrorState === "starting") {
      verbs.push({ verb: "mirror-stop", label: "Stop screen" });
    } else {
      verbs.push({ verb: "mirror-start", label: "Mirror screen", primary: Boolean(link && link.deviceId) });
      verbs.push({ verb: "virtual-start", label: "Virtual display" });
    }
    if (!link) verbs.push({ verb: "link", label: "Link Aither", primary: true });
    else {
      verbs.push({ verb: "open-app", label: "Open Aither on phone", primary: !link.deviceId });
      verbs.push({ verb: "unlink", label: "Unlink" });
      if (link.deviceId) verbs.push({ verb: "forget", label: "Forget" });
    }
  }
  const notifs = Array.isArray(notifications) ? notifications : [];
  const appList = Array.isArray(apps) ? apps : [];
  return {
    serial: (phone && phone.serial) || (link && link.serial) || "",
    deviceId: (wirelessLive && wireless.deviceId) || (link && link.deviceId) || (firstPinned && firstPinned.deviceId) || "",
    transport: (wirelessLive && wireless.transport) || (phone && phone.transport) || "",
    model, status, headline, next,
    busy: String(busy || ""), error: String(error || ""), lastCapture: String(lastCapture || ""),
    lastPinned: String(lastPinned || ""),
    mirror: {
      state: mirrorState,
      mode: mirrorMode,
      width: (wirelessLive && wireless.width) || (mirror && mirror.width) || 0,
      height: (wirelessLive && wireless.height) || (mirror && mirror.height) || 0,
      deviceName: (wirelessLive && wireless.model) || (mirror && mirror.deviceName) || "",
    },
    wireless: wireless || null,
    pinnedPhones: pinnedList,
    network: network || null,
    notifications: notifs,
    apps: appList,
    appsCount: appList.length,
    phones: Array.isArray(phones) ? phones : [],
    qr: qr || null,
    adbQr: adbQr || null,
    verbs,
    capabilities: capabilitiesFor(status, { mirrorState, notificationsCount: notifs.length }),
  };
}

// ── window + IPC ────────────────────────────────────────────────────────────────

let wired = false;
let win = null;
let deps = {
  snapshot: async () => describePhone(),
  act: async () => ({ ok: false, error: "phone panel not configured" }),
  input: () => false,
  onSnapshotFrame: () => {},
  onClosed: () => {},
};
let current = { serial: "", busy: "", error: "", lastCapture: "", lastPinned: "" };

function electron() {
  return require("electron");
}

function configurePhonePanel(next = {}) {
  deps = { ...deps, ...next };
}

async function state() {
  return deps.snapshot(current.serial, current);
}

async function refresh() {
  if (!win || win.isDestroyed()) return;
  try { win.webContents.send("phone-panel:changed", await state()); } catch { /* window closing */ }
}

function sendVideo(packet) {
  if (!win || win.isDestroyed()) return;
  try { win.webContents.send("phone-panel:video", packet); } catch { /* window closing */ }
}

function fromPanel(event) {
  const sender = event && event.sender;
  try { return Boolean(win && !win.isDestroyed() && sender && win.webContents === sender); } catch { return false; }
}

function ensureWired() {
  if (wired) return;
  wired = true;
  const { ipcMain } = electron();
  ipcMain.handle("phone-panel:state", async (event) => (fromPanel(event) ? state() : { ok: false, error: "not the phone panel" }));
  ipcMain.handle("phone-panel:act", async (event, verb, arg) => {
    if (!fromPanel(event)) return { ok: false, error: "not the phone panel" };
    if (!VERBS.includes(verb)) return { ok: false, error: "unknown action" };
    if (arg && typeof arg === "object" && typeof arg.serial === "string" && arg.serial) {
      current = { ...current, serial: arg.serial };
    }
    current = { ...current, busy: verb, error: "" };
    void refresh();
    let r;
    try {
      r = await deps.act(current.serial, verb, arg || {});
    } catch (e) {
      r = { ok: false, error: String((e && e.message) || e) };
    }
    current = {
      ...current, busy: "",
      serial: (r && r.serial) ? String(r.serial) : current.serial,
      error: r && r.ok === false ? String(r.error || "failed").slice(0, 300) : "",
      lastCapture: r && r.file ? String(r.file) : current.lastCapture,
      lastPinned: r && r.path && verb === "app-pin" ? String(r.path) : current.lastPinned,
    };
    await refresh();
    return { ok: !(r && r.ok === false), error: current.error, path: (r && r.path) || "" };
  });
  ipcMain.on("phone-panel:input", (event, ev) => {
    if (!fromPanel(event)) return;
    try { deps.input(ev); } catch { /* ignore */ }
  });
  ipcMain.on("phone-panel:snapshot", (event, frame) => {
    if (!fromPanel(event)) return;
    try { deps.onSnapshotFrame(frame); } catch { /* ignore */ }
  });
  ipcMain.handle("phone-panel:close", (event) => { if (fromPanel(event)) win.close(); return true; });
}

/** Open (or raise) the Virtual Phone panel. `show:false` builds it hidden (tests). */
function openPhonePanel(serial, { show = true } = {}) {
  let BrowserWindow;
  try {
    ({ BrowserWindow } = electron());
  } catch { return null; }
  if (serial) current = { ...current, serial: String(serial), error: "" };
  else current = { ...current, error: "" };
  ensureWired();
  if (win && !win.isDestroyed()) {
    if (show) { win.show(); win.focus(); }
    void refresh();
    return win;
  }
  win = new BrowserWindow({
    width: 880, height: 780, minWidth: 680, minHeight: 560,
    show: false, backgroundColor: "#050507", title: "Aither Virtual Phone", autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "phone-panel-preload.cjs"),
      contextIsolation: true, nodeIntegration: false, sandbox: true,
    },
  });
  win.setMenuBarVisibility(false);
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (event) => event.preventDefault());
  win.once("ready-to-show", () => { if (show && win && !win.isDestroyed()) { win.show(); win.focus(); } });
  win.on("closed", () => {
    win = null;
    try { deps.onClosed(); } catch { /* ignore */ }
  });
  void win.loadFile(path.join(__dirname, "phone-panel.html"));
  return win;
}

module.exports = {
  VERBS,
  appSlugFromPkg,
  capabilitiesFor,
  configurePhonePanel,
  createPhoneBridgeHandler,
  describePhone,
  fromPanel,
  humanLabelFromPkg,
  listAdbApps,
  openPhonePanel,
  pinPhoneAppDesktop,
  refreshPhonePanel: refresh,
  sendPhoneVideo: sendVideo,
};
