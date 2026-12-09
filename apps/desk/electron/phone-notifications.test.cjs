"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  buildDecisionPayload,
  createPhoneNotifications,
  dedupeKeyFor,
  normalizeNotification,
} = require("./phone-notifications.cjs");

test("normalizeNotification drops self-app and ongoing bars, keeps actionable messages", () => {
  assert.equal(normalizeNotification({ key: "k1", pkg: "com.aitherium.aither", title: "Aither", text: "loop" }), null);
  assert.equal(normalizeNotification({ key: "k2", pkg: "com.spotify.music", title: "Playing", ongoing: true }), null);
  const n = normalizeNotification({
    key: "0|com.google.android.apps.messaging|42|null|10200",
    pkg: "com.google.android.apps.messaging",
    app: "Messages",
    title: "Sarah",
    text: "Are we still on for 6?",
    category: "msg",
    actions: [
      { index: 0, title: "Reply", hasRemoteInput: true },
      { index: 1, title: "Mark as read", hasRemoteInput: false },
    ],
  });
  assert.equal(n.app, "Messages");
  assert.equal(n.canReply, true);
  assert.equal(n.actions.length, 2);

  const card = buildDecisionPayload(n, { model: "Pixel 10 Pro Fold", serial: "192.168.1.121:41234" });
  assert.equal(card.title, "Messages: Sarah");
  assert.equal(card.urgency, "high");
  assert.equal(card.agent, "phone");
  assert.equal(card.dedupe_key, dedupeKeyFor(n.key));
  assert.deepEqual(card.options.map((o) => o.key), ["reply", "action:1", "open_phone", "dismiss"]);
});

test("push raises a decision card, answering queues reply/action back to phone, open_phone launches Virtual Phone, removed cancels card", async () => {
  const calls = [];
  const opened = [];
  const fetchImpl = async (url, opts) => {
    calls.push({ url, method: opts.method, body: opts.body ? JSON.parse(opts.body) : null });
    return { ok: true, status: 200, text: async () => JSON.stringify({ id: "d-ph01" }) };
  };
  const mgr = createPhoneNotifications({
    daemonBase: () => "http://127.0.0.1:8362",
    tokenProvider: () => "tok",
    fetchImpl,
    onOpenPhone: (info) => opened.push(info),
  });

  const pushed = await mgr.push({
    key: "notif-1",
    pkg: "com.whatsapp",
    app: "WhatsApp",
    title: "Jeff",
    text: "Check the link",
    actions: [{ index: 0, title: "Reply", hasRemoteInput: true }],
  }, { deviceId: "kvh-fold", model: "Pixel 10 Pro Fold", serial: "192.168.1.121:41234" });

  assert.equal(pushed.ok, true);
  assert.equal(pushed.cardId, "d-ph01");
  assert.equal(mgr.listActive().length, 1);

  const ans = mgr.onCardAnswered("d-ph01", "reply", "On my way");
  assert.equal(ans.handled, true);
  const drained = mgr.pollCommands("kvh-fold");
  assert.equal(drained.commands.length, 1);
  assert.equal(drained.commands[0].kind, "reply");
  assert.equal(drained.commands[0].text, "On my way");
  assert.equal(mgr.pollCommands("kvh-fold").commands.length, 0);

  // Push second notification and test open_phone + removed
  await mgr.push({ key: "notif-2", pkg: "com.whatsapp", app: "WhatsApp", title: "Jeff", text: "Ping" }, { deviceId: "kvh-fold" });
  mgr.onCardAnswered("d-ph01", "open_phone", "");
  assert.equal(opened.length, 1);
  assert.equal(opened[0].pkg, "com.whatsapp");

  await mgr.push({ key: "notif-3", pkg: "com.slack", app: "Slack", title: "Ops", text: "Deploy done" }, { deviceId: "kvh-fold" });
  const rem = await mgr.removed("notif-3");
  assert.equal(rem.had, true);
  assert.ok(calls.some((c) => c.url.endsWith("/decisions/d-ph01/cancel")));
});
