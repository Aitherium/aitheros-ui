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

const path = require("node:path");

const VERBS = Object.freeze([
  "link", "unlink", "open-app", "capture", "forget",
  "mirror-start", "virtual-start", "mirror-stop",
  "wifi-connect", "wifi-pair", "qr-refresh", "adb-qr-start",
  "notif-dismiss", "notif-reply", "notif-open",
]);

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
  mirror = null,
  notifications = [],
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
  return {
    serial: (phone && phone.serial) || (link && link.serial) || "",
    deviceId: (wirelessLive && wireless.deviceId) || (link && link.deviceId) || (firstPinned && firstPinned.deviceId) || "",
    transport: (wirelessLive && wireless.transport) || (phone && phone.transport) || "",
    model, status, headline, next,
    busy: String(busy || ""), error: String(error || ""), lastCapture: String(lastCapture || ""),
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
  onClosed: () => {},
};
let current = { serial: "", busy: "", error: "", lastCapture: "" };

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
    };
    await refresh();
    return { ok: !(r && r.ok === false), error: current.error };
  });
  ipcMain.on("phone-panel:input", (event, ev) => {
    if (!fromPanel(event)) return;
    try { deps.input(ev); } catch { /* ignore */ }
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
  capabilitiesFor,
  configurePhonePanel,
  describePhone,
  fromPanel,
  openPhonePanel,
  refreshPhonePanel: refresh,
  sendPhoneVideo: sendVideo,
};
