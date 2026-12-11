/* global window, document, VideoDecoder, EncodedVideoChunk */
"use strict";

/* phone-panel-page.js: Virtual Phone WebCodecs canvas + touch/keyboard input + Notifications + Wireless ADB. */
const BADGE = {
  ready: "works now", "in-app": "in the Aither app", "after-link": "after linking", "needs-cable": "pair in Aither app",
};

const KEY_MAP = {
  Enter: 66,
  Backspace: 67,
  Delete: 112,
  Tab: 61,
  Escape: 111,
  ArrowUp: 19,
  ArrowDown: 20,
  ArrowLeft: 21,
  ArrowRight: 22,
  Home: 122,
  End: 123,
  PageUp: 92,
  PageDown: 93,
};

const canvas = document.getElementById("screen");
const ctx = canvas.getContext("2d");
const placeholder = document.getElementById("placeholder");
const placeholderTitle = document.getElementById("placeholder-title");
const placeholderMsg = document.getElementById("placeholder-msg");
const qrBox = document.getElementById("qr-box");
const qrImg = document.getElementById("qr-img");
const qrRefreshBtn = document.getElementById("qr-refresh-btn");
const root = document.getElementById("root");
const side = document.getElementById("side");
const navButtons = [...document.querySelectorAll("#nav-bar button")];
qrRefreshBtn.addEventListener("click", () => window.aitherPhone.act("qr-refresh"));

let decoder = null;
let codecConfigBytes = null;
let configured = false;
let waitingForKey = true;
let screenW = 1080;
let screenH = 2340;
let pointerDown = false;

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

/** Extract avc1.PPCCLL codec string from an H.264 Annex-B SPS NAL unit. */
function detectAvcCodec(bytes) {
  for (let i = 0; i < bytes.length - 6; i += 1) {
    const start4 = bytes[i] === 0 && bytes[i + 1] === 0 && bytes[i + 2] === 0 && bytes[i + 3] === 1;
    const start3 = !start4 && bytes[i] === 0 && bytes[i + 1] === 0 && bytes[i + 2] === 1;
    if (!start4 && !start3) continue;
    const nalStart = i + (start4 ? 4 : 3);
    if ((bytes[nalStart] & 0x1f) === 7 && nalStart + 3 < bytes.length) {
      const hex = (v) => v.toString(16).padStart(2, "0").toUpperCase();
      return `avc1.${hex(bytes[nalStart + 1])}${hex(bytes[nalStart + 2])}${hex(bytes[nalStart + 3])}`;
    }
  }
  return "avc1.42E01F";
}

function resetDecoder() {
  if (decoder) {
    try { decoder.close(); } catch { /* ignore */ }
    decoder = null;
  }
  configured = false;
  waitingForKey = true;
  codecConfigBytes = null;
}

function ensureDecoder(configBytes) {
  if (typeof VideoDecoder === "undefined") return false;
  if (!decoder || decoder.state === "closed") {
    decoder = new VideoDecoder({
      output: (frame) => {
        if (canvas.width !== frame.displayWidth || canvas.height !== frame.displayHeight) {
          canvas.width = frame.displayWidth;
          canvas.height = frame.displayHeight;
        }
        ctx.drawImage(frame, 0, 0);
        frame.close();
      },
      error: () => {
        resetDecoder();
      },
    });
  }
  const codec = detectAvcCodec(configBytes);
  decoder.configure({
    codec,
    optimizeForLatency: true,
    hardwareAcceleration: "prefer-hardware",
  });
  configured = true;
  waitingForKey = true;
  return true;
}

function handleVideo(packet) {
  if (!packet) return;
  if (packet.type === "status") {
    const live = packet.state === "live";
    root.dataset.mirror = packet.state || "stopped";
    canvas.classList.toggle("live", live);
    placeholder.style.display = live ? "none" : "";
    for (const b of navButtons) b.disabled = !live;
    if (packet.state === "starting") {
      placeholderMsg.textContent = "Starting Virtual Phone stream…";
    } else if (packet.state === "stopped") {
      resetDecoder();
      placeholderMsg.textContent = "Stream stopped. Click Mirror screen or Virtual display to reconnect.";
    } else if (packet.state === "error" && packet.error) {
      resetDecoder();
      placeholderMsg.textContent = packet.error;
    }
    return;
  }
  if (packet.type === "session") {
    screenW = packet.width || 1080;
    screenH = packet.height || 2340;
    canvas.width = screenW;
    canvas.height = screenH;
    canvas.classList.add("live");
    placeholder.style.display = "none";
    root.dataset.mirror = "live";
    for (const b of navButtons) b.disabled = false;
    return;
  }
  if (packet.type === "frame" && packet.data) {
    const raw = packet.data instanceof Uint8Array ? packet.data : new Uint8Array(packet.data);
    if (packet.config) {
      codecConfigBytes = raw;
      ensureDecoder(raw);
      return;
    }
    if (!configured) {
      if (codecConfigBytes) ensureDecoder(codecConfigBytes);
      else ensureDecoder(raw);
    }
    if (!decoder || decoder.state !== "configured") return;
    if (waitingForKey && !packet.key) return;
    let payload = raw;
    if (packet.key && codecConfigBytes) {
      payload = new Uint8Array(codecConfigBytes.length + raw.length);
      payload.set(codecConfigBytes, 0);
      payload.set(raw, codecConfigBytes.length);
      waitingForKey = false;
    }
    try {
      decoder.decode(new EncodedVideoChunk({
        type: packet.key ? "key" : "delta",
        timestamp: Number(packet.pts) || 0,
        data: payload,
      }));
    } catch {
      waitingForKey = true;
    }
  }
}

function canvasToPhone(ev) {
  const r = canvas.getBoundingClientRect();
  if (!r.width || !r.height) return { x: 0, y: 0 };
  const x = Math.max(0, Math.min(screenW - 1, Math.round(((ev.clientX - r.left) / r.width) * screenW)));
  const y = Math.max(0, Math.min(screenH - 1, Math.round(((ev.clientY - r.top) / r.height) * screenH)));
  return { x, y };
}

canvas.addEventListener("pointerdown", (ev) => {
  if (ev.button !== 0) return;
  canvas.focus();
  canvas.setPointerCapture(ev.pointerId);
  pointerDown = true;
  const p = canvasToPhone(ev);
  window.aitherPhone.input({ kind: "touch", action: 0, x: p.x, y: p.y });
});
canvas.addEventListener("pointermove", (ev) => {
  if (!pointerDown) return;
  const p = canvasToPhone(ev);
  window.aitherPhone.input({ kind: "touch", action: 2, x: p.x, y: p.y });
});
for (const upEvt of ["pointerup", "pointercancel"]) {
  canvas.addEventListener(upEvt, (ev) => {
    if (!pointerDown) return;
    pointerDown = false;
    const p = canvasToPhone(ev);
    window.aitherPhone.input({ kind: "touch", action: 1, x: p.x, y: p.y });
  });
}
canvas.addEventListener("wheel", (ev) => {
  ev.preventDefault();
  const p = canvasToPhone(ev);
  const vScroll = ev.deltaY < 0 ? 1.5 : -1.5;
  const hScroll = Math.abs(ev.deltaX) > 4 ? (ev.deltaX < 0 ? 1.5 : -1.5) : 0;
  window.aitherPhone.input({ kind: "scroll", x: p.x, y: p.y, hScroll, vScroll });
}, { passive: false });

canvas.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    ev.preventDefault();
    window.aitherPhone.input({ kind: "back" });
    return;
  }
  if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "v") {
    return; // let paste event send clipboard text
  }
  if (KEY_MAP[ev.key] !== undefined) {
    ev.preventDefault();
    window.aitherPhone.input({ kind: "key", action: 0, keycode: KEY_MAP[ev.key] });
    window.aitherPhone.input({ kind: "key", action: 1, keycode: KEY_MAP[ev.key] });
    return;
  }
  if (ev.key.length === 1 && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
    ev.preventDefault();
    window.aitherPhone.input({ kind: "text", text: ev.key });
  }
});

canvas.addEventListener("paste", (ev) => {
  const text = ev.clipboardData && ev.clipboardData.getData("text/plain");
  if (text) {
    ev.preventDefault();
    window.aitherPhone.input({ kind: "clipboard", text, paste: true });
  }
});

for (const b of navButtons) {
  b.disabled = true;
  b.addEventListener("click", () => {
    window.aitherPhone.input({ kind: b.dataset.nav });
    canvas.focus();
  });
}

function render(s) {
  root.dataset.status = s.status;
  const mirrorState = (s.mirror && s.mirror.state) || "stopped";
  root.dataset.mirror = mirrorState;
  const live = mirrorState === "live";
  canvas.classList.toggle("live", live);
  placeholder.style.display = live ? "none" : "";
  for (const b of navButtons) b.disabled = !live;

  // Show zero-ADB Aither Link QR code right in the phone bezel whenever not streaming live
  if (!live) {
    if (s.status === "unplugged" && s.qr && s.qr.qrDataUrl) {
      placeholderTitle.textContent = "Scan with the Aither app";
      qrImg.src = s.qr.qrDataUrl;
      qrBox.classList.add("on");
      placeholderMsg.textContent = s.qr.message || "Open Aither on your phone → Scan QR. Works over Wi-Fi, Mesh, or Tunnel — no USB, no Developer Options.";
      qrRefreshBtn.style.display = "";
    } else {
      qrBox.classList.remove("on");
      qrRefreshBtn.style.display = "none";
      placeholderTitle.textContent = s.model || "Virtual Phone";
      placeholderMsg.textContent = mirrorState === "starting"
        ? "Starting Virtual Phone stream…"
        : (s.next || "Click Start Virtual Phone to mirror your screen.");
    }
  }

  // Preserve Advanced ADB inputs + open state across refreshes
  const oldHost = document.getElementById("wifi-host")?.value || "";
  const oldCode = document.getElementById("wifi-code")?.value || "";
  const advWasOpen = Boolean(document.getElementById("adv-adb")?.open);

  side.replaceChildren();
  const h = el("h1");
  h.append(el("span", "dot"), document.createTextNode(s.headline));
  side.append(h, el("p", "next", s.next));
  if (s.error) side.append(el("p", "err", s.error));

  const acts = el("div", "acts");
  for (const v of s.verbs) {
    const b = el("button", v.primary ? "primary" : "", s.busy === v.verb ? "Working..." : v.label);
    b.disabled = Boolean(s.busy);
    b.dataset.verb = v.verb;
    b.addEventListener("click", () => window.aitherPhone.act(v.verb));
    acts.append(b);
  }
  side.append(acts);

  // Reachable direct-link transports (LAN + Tailscale + Cloudflare Tunnel — zero mDNS!)
  if (s.network) {
    const netCard = el("div", "card");
    const pills = el("div", "net-pills");
    for (const ip of (s.network.lanAddrs || [])) {
      pills.append(el("span", "net-pill", `LAN ${ip}:${s.network.port}`));
    }
    if (s.network.meshAddr) {
      pills.append(el("span", "net-pill", `Mesh ${s.network.meshAddr}:${s.network.port}`));
      pills.append(el("span", "net-pill", "Tunnel ready"));
    }
    netCard.append(
      el("div", "empty", s.network.listening
        ? "Listening for your phone directly across firewalls (zero mDNS, zero Developer Options):"
        : "Starting direct Aither Link listener…"),
      pills,
    );
    side.append(netCard);
  }

  // Live Phone Notifications (also mirrored as Fairy Decision Cards)
  side.append(el("h2", "", `Phone notifications (${(s.notifications || []).length}) — mirrored to Fairies`));
  const notifCard = el("div", "card");
  if (!s.notifications || !s.notifications.length) {
    notifCard.append(el("div", "empty", "No active phone notifications right now. Incoming alerts appear here and fly out as Fairy Decision Cards."));
  } else {
    for (const n of s.notifications) {
      const row = el("div", "notif");
      const head = el("div", "notif-head");
      head.append(el("span", "", n.title || n.app), el("span", "notif-app", n.app));
      row.append(head);
      if (n.text) row.append(el("div", "notif-text", n.text));
      const na = el("div", "notif-acts");
      if (n.canReply) {
        const inp = document.createElement("input");
        inp.type = "text";
        inp.placeholder = `Reply to ${n.title || n.app}…`;
        const sendBtn = el("button", "primary", "Reply");
        const send = () => {
          const text = inp.value.trim();
          if (!text) return;
          window.aitherPhone.act("notif-reply", { key: n.key, cardId: n.cardId, text });
        };
        sendBtn.addEventListener("click", send);
        inp.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
        na.append(inp, sendBtn);
      }
      const openBtn = el("button", "", "Open app");
      openBtn.addEventListener("click", () => window.aitherPhone.act("notif-open", { pkg: n.pkg, key: n.key }));
      const dimBtn = el("button", "", "Dismiss");
      dimBtn.addEventListener("click", () => window.aitherPhone.act("notif-dismiss", { key: n.key, cardId: n.cardId }));
      na.append(openBtn, dimBtn);
      row.append(na);
      notifCard.append(row);
    }
  }
  side.append(notifCard);

  // Capabilities
  side.append(el("h2", "", "Capabilities"));
  const list = el("ul");
  for (const c of s.capabilities) {
    const li = el("li");
    li.dataset.cap = c.id;
    const t = el("div", "t");
    t.append(el("div", "n", c.label), el("div", "d", c.detail));
    if (c.action === "capture" && c.state === "ready" && s.serial) {
      const b = el("button", "", s.busy === "capture" ? "Capturing..." : "Screenshot");
      b.disabled = Boolean(s.busy);
      b.dataset.verb = "capture";
      b.addEventListener("click", () => window.aitherPhone.act("capture"));
      t.append(b);
    }
    li.append(t, el("span", `badge ${c.state}`, BADGE[c.state] || c.state));
    list.append(li);
  }
  side.append(list);
  if (s.lastCapture) side.append(el("p", "file", `Saved: ${s.lastCapture}`));

  // Optional collapsed Advanced drawer for USB / Wireless ADB (Virtual Display power users)
  const adv = document.createElement("details");
  adv.id = "adv-adb";
  adv.className = "adv";
  if (advWasOpen) adv.open = true;
  adv.append(el("summary", "", "Advanced: USB / Wireless ADB (Virtual Display)"));
  adv.append(el("div", "empty", "Optional power-user path for Android virtual displays. Enter IP:port (plus 6-digit code to pair once), or plug in a USB cable."));
  const wrow = el("div", "wifi-row");
  const hostInp = document.createElement("input");
  hostInp.id = "wifi-host";
  hostInp.placeholder = "192.168.1.121:41234";
  hostInp.value = oldHost;
  const codeInp = document.createElement("input");
  codeInp.id = "wifi-code";
  codeInp.placeholder = "6-digit code (pair only)";
  codeInp.style.maxWidth = "155px";
  codeInp.value = oldCode;
  const connBtn = el("button", "", "Connect ADB");
  connBtn.disabled = Boolean(s.busy);
  connBtn.addEventListener("click", () => {
    const hostPort = hostInp.value.trim();
    const code = codeInp.value.trim();
    if (!hostPort) return;
    if (code) window.aitherPhone.act("wifi-pair", { hostPort, code });
    else window.aitherPhone.act("wifi-connect", { hostPort });
  });
  wrow.append(hostInp, codeInp, connBtn);
  adv.append(wrow);
  side.append(adv);
}

window.aitherPhone.state().then(render);
window.aitherPhone.onChange(render);
window.aitherPhone.onVideo(handleVideo);
