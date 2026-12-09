"use strict";

/**
 * phone-notifications.cjs -- Phone notifications -> Fairies -> Decision Cards.
 *
 * Replaces Microsoft Phone Link's Notifications & Messages plane:
 *   1. Android's PhoneNoticeBridgeService (NotificationListenerService) pushes
 *      incoming phone notifications over our existing Ed25519 DeskLink
 *      (`phone.notify.push` / `phone.notify.removed`).
 *   2. Each actionable notification becomes a live `awsh` Decision Card
 *      (`agent: "phone"`), so awdesk's fairies fly out with the message, its
 *      real Android action buttons, Reply (text/voice), "Open in Virtual Phone",
 *      and Dismiss.
 *   3. Answering/dismissing on PC queues a signed-session command (`phone.commands.poll`)
 *      back to the phone so Android executes the real RemoteInput reply / PendingIntent
 *      or cancels the notification. Clearing it on the phone auto-cancels the fairy card.
 */

const nodeCrypto = require("node:crypto");

const SELF_PACKAGES = Object.freeze(new Set([
  "com.aitherium.aither",
  "com.aitherium.aither.debug",
  "android",
  "com.android.systemui",
]));

const HIGH_URGENCY_CATEGORIES = Object.freeze(new Set(["call", "msg", "alarm", "err", "reminder"]));
const PKG_RE = /^[A-Za-z][A-Za-z0-9_.]*$/;
const MAX_QUEUE = 100;
const MAX_RECENT = 60;

function clip(s, n) {
  const t = String(s || "").replace(/\s+/g, " ").trim();
  return t.length > n ? `${t.slice(0, n - 1)}…` : t;
}

function dedupeKeyFor(notifKey) {
  const digest = nodeCrypto.createHash("sha256").update(String(notifKey || "")).digest("hex").slice(0, 16);
  return `phone-notif:${digest}`;
}

/**
 * Sanitize one raw notification from Android. Returns null if it should NOT
 * become a fairy card (own Aither notifications, ongoing system bars, empty).
 */
function normalizeNotification(raw) {
  if (!raw || typeof raw !== "object") return null;
  const key = String(raw.key || "").trim().slice(0, 240);
  const pkg = String(raw.pkg || raw.packageName || "").trim().slice(0, 120);
  if (!key || !PKG_RE.test(pkg)) return null;
  if (SELF_PACKAGES.has(pkg)) return null;
  if (raw.ongoing === true) return null;

  const app = clip(raw.app || raw.appLabel || pkg.split(".").pop() || "Phone", 48);
  const title = clip(raw.title || "", 120);
  const text = clip(raw.text || raw.bigText || "", 420);
  const subText = clip(raw.subText || "", 120);
  if (!title && !text) return null;

  const category = String(raw.category || "").toLowerCase().trim().slice(0, 32);
  const actions = (Array.isArray(raw.actions) ? raw.actions : [])
    .filter((a) => a && typeof a === "object" && typeof a.title === "string" && a.title.trim())
    .slice(0, 4)
    .map((a, i) => ({
      index: Number.isInteger(a.index) ? a.index : i,
      title: clip(a.title, 48),
      hasRemoteInput: Boolean(a.hasRemoteInput),
    }));

  const replyAction = actions.find((a) => a.hasRemoteInput) || null;
  const canReply = Boolean(raw.canReply || replyAction);
  const replyLabel = clip(raw.replyLabel || (replyAction && replyAction.title) || "Reply", 40);
  const ts = Number(raw.timestamp) || Date.now();

  return { key, pkg, app, title, text, subText, category, canReply, replyLabel, actions, timestamp: ts };
}

/** Build the exact POST /decisions body for awsh from one normalized phone notification. */
function buildDecisionPayload(notif, { model = "Phone", serial = "" } = {}) {
  const headline = notif.title ? `${notif.app}: ${notif.title}` : notif.app;
  const summaryParts = [notif.text, notif.subText].filter(Boolean);
  const summary = summaryParts.join("\n") || `Notification from ${notif.app}`;
  const high = notif.canReply || HIGH_URGENCY_CATEGORIES.has(notif.category);

  const options = [];
  if (notif.canReply) {
    options.push({
      key: "reply",
      label: `${notif.replyLabel} (type or speak)`,
      consequence: `Sends your reply to ${notif.title || notif.app} through ${model}`,
    });
  }
  const nonReply = notif.actions.filter((a) => !a.hasRemoteInput).slice(0, 2);
  for (const act of nonReply) {
    options.push({
      key: `action:${act.index}`,
      label: act.title,
      consequence: `Triggers "${act.title}" on ${model}`,
    });
  }
  options.push({
    key: "open_phone",
    label: "Open in Virtual Phone",
    consequence: `Opens ${notif.app} inside awdesk's Virtual Phone`,
  });
  options.push({
    key: "dismiss",
    label: "Dismiss",
    consequence: `Clears this notification on ${model}`,
  });

  const facts = [
    `app: ${notif.app} (${notif.pkg})`,
    `phone: ${model}${serial ? ` [${serial}]` : ""}`,
  ];
  if (notif.category) facts.push(`category: ${notif.category}`);

  return {
    title: clip(headline, 140),
    kind: "decision",
    urgency: high ? "high" : "normal",
    summary: clip(summary, 500),
    facts,
    options,
    default: "dismiss",
    dedupe_key: dedupeKeyFor(notif.key),
    agent: "phone",
    via: "phone-link",
  };
}

/**
 * Live phone notification <-> awsh Decision Card + PC->phone command queue manager.
 */
function createPhoneNotifications({
  daemonBase = () => "http://127.0.0.1:8362",
  tokenProvider = () => "",
  fetchImpl = globalThis.fetch,
  onOpenPhone = () => {},
  onChanged = () => {},
  pushCommand = null,
  now = () => Date.now(),
} = {}) {
  /** notifKey -> { notif, cardId, deviceId, model, serial, pushedAt } */
  const byKey = new Map();
  /** cardId -> notifKey */
  const byCard = new Map();
  /** deviceId -> Array<{ id, key, kind, actionIndex?, text?, at }> */
  const queues = new Map();
  let seq = 0;

  async function daemonJson(method, route, body) {
    const token = String(tokenProvider() || "").trim();
    const headers = { "content-type": "application/json" };
    if (token) headers.authorization = `Bearer ${token}`;
    const res = await fetchImpl(`${daemonBase()}${route}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: typeof AbortSignal !== "undefined" && AbortSignal.timeout ? AbortSignal.timeout(5000) : undefined,
    });
    const text = await res.text();
    let json = null;
    try { json = text ? JSON.parse(text) : null; } catch { /* non-json */ }
    return { ok: res.ok, status: res.status, json };
  }

  function enqueue(deviceId, cmd) {
    const id = String(deviceId || "_default");
    seq += 1;
    const item = { id: `pcmd_${seq}`, ...cmd, at: now() };
    if (typeof pushCommand === "function") {
      try {
        if (pushCommand(id, item) === true) return;
      } catch { /* fallback to poll queue */ }
    }
    const q = queues.get(id) || [];
    q.push(item);
    if (q.length > MAX_QUEUE) q.splice(0, q.length - MAX_QUEUE);
    queues.set(id, q);
  }

  async function push(raw, { deviceId = "", model = "Phone", serial = "" } = {}) {
    const notif = normalizeNotification(raw);
    if (!notif) return { ok: true, skipped: true };
    const payload = buildDecisionPayload(notif, { model, serial });
    let cardId = (byKey.get(notif.key) && byKey.get(notif.key).cardId) || "";
    try {
      const r = await daemonJson("POST", "/decisions", payload);
      if (r.ok && r.json) {
        cardId = String(r.json.id || (r.json.decision && r.json.decision.id) || cardId);
      }
    } catch { /* daemon offline: still record locally for the Phone panel */ }

    const rec = { notif, cardId, deviceId: String(deviceId || ""), model, serial, pushedAt: now() };
    byKey.set(notif.key, rec);
    if (cardId) byCard.set(cardId, notif.key);
    while (byKey.size > MAX_RECENT) {
      const oldest = byKey.keys().next().value;
      const old = byKey.get(oldest);
      byKey.delete(oldest);
      if (old && old.cardId) byCard.delete(old.cardId);
    }
    onChanged();
    return { ok: true, cardId, key: notif.key };
  }

  async function removed(notifKey) {
    const key = String(notifKey || "").trim();
    const rec = byKey.get(key);
    if (!rec) return { ok: true, had: false };
    byKey.delete(key);
    if (rec.cardId) {
      byCard.delete(rec.cardId);
      try {
        await daemonJson("POST", `/decisions/${encodeURIComponent(rec.cardId)}/cancel`, {
          note: "Cleared on phone",
        });
      } catch { /* best-effort */ }
    }
    onChanged();
    return { ok: true, had: true, cardId: rec.cardId };
  }

  async function syncSnapshot(list, meta = {}) {
    const incoming = Array.isArray(list) ? list : [];
    const seen = new Set();
    let pushed = 0;
    for (const raw of incoming.slice(0, 25)) {
      const n = normalizeNotification(raw);
      if (!n) continue;
      seen.add(n.key);
      if (!byKey.has(n.key)) {
        await push(raw, meta);
        pushed += 1;
      }
    }
    let cleared = 0;
    for (const key of [...byKey.keys()]) {
      if (!seen.has(key)) {
        await removed(key);
        cleared += 1;
      }
    }
    return { ok: true, pushed, cleared, active: byKey.size };
  }

  /**
   * Called by main.cjs whenever a Decision Card is answered (via fairy, voice,
   * Inbox, or Android). If the card belongs to a phone notification, translates
   * the owner's answer into a phone command or opens the Virtual Phone directly.
   */
  function onCardAnswered(cardId, choice, note = "") {
    const key = byCard.get(String(cardId || ""));
    if (!key) return { handled: false };
    const rec = byKey.get(key);
    if (!rec) return { handled: false };

    const c = String(choice || "").trim();
    const text = String(note || "").trim().slice(0, 1000);
    if (c === "open_phone") {
      try { onOpenPhone({ serial: rec.serial, pkg: rec.notif.pkg, app: rec.notif.app, key }); } catch { /* ignore */ }
      byCard.delete(String(cardId));
      byKey.delete(key);
      onChanged();
      return { handled: true, kind: "open_phone", pkg: rec.notif.pkg };
    }
    if (c === "reply") {
      const replyAction = rec.notif.actions.find((a) => a.hasRemoteInput);
      enqueue(rec.deviceId, {
        key,
        kind: "reply",
        actionIndex: replyAction ? replyAction.index : 0,
        text: text || "Got it",
      });
    } else if (c.startsWith("action:")) {
      const idx = Number.parseInt(c.slice(7), 10);
      if (Number.isInteger(idx) && idx >= 0) {
        enqueue(rec.deviceId, { key, kind: "action", actionIndex: idx });
      }
    } else {
      enqueue(rec.deviceId, { key, kind: "dismiss" });
    }
    byCard.delete(String(cardId));
    byKey.delete(key);
    onChanged();
    return { handled: true, kind: c, key };
  }

  function pollCommands(deviceId = "") {
    const id = String(deviceId || "_default");
    const out = queues.get(id) || [];
    if (out.length) queues.set(id, []);
    // Also drain _default queue if a specific deviceId polls
    if (id !== "_default") {
      const def = queues.get("_default") || [];
      if (def.length) {
        queues.set("_default", []);
        return { ok: true, commands: [...def, ...out] };
      }
    }
    return { ok: true, commands: out };
  }

  function listActive() {
    return [...byKey.values()]
      .sort((a, b) => b.pushedAt - a.pushedAt)
      .map((r) => ({
        key: r.notif.key,
        cardId: r.cardId,
        pkg: r.notif.pkg,
        app: r.notif.app,
        title: r.notif.title,
        text: r.notif.text,
        canReply: r.notif.canReply,
        timestamp: r.notif.timestamp,
      }));
  }

  function ownsCard(cardId) {
    return byCard.has(String(cardId || ""));
  }

  return {
    push,
    removed,
    syncSnapshot,
    onCardAnswered,
    pollCommands,
    listActive,
    ownsCard,
  };
}

module.exports = {
  SELF_PACKAGES,
  buildDecisionPayload,
  createPhoneNotifications,
  dedupeKeyFor,
  normalizeNotification,
};
