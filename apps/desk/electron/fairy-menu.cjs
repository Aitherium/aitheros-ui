"use strict";

/**
 * fairy-menu.cjs -- what a RIGHT-click on a fairy or on the orb offers, and the
 * one-line tooltip a hover may show.
 *
 * Owner, 2026-11-12: "hovering over fairies causes cards to keep popping and they
 * change so fast -- don't engage on hover, require a click/right click. Make the
 * left-click and right-click interactions and menus better; the fairies in
 * AitherOS Online are actually nice."
 *
 * So the desk follows Online's fairy (Veil os-fairy.tsx):
 *   hover        a one-line tooltip after a dwell, never a card, never focus.
 *   left click   a companion fairy -> its card, pinned until closed or another click;
 *                the orb -> the waiting queue (no cards: the ask bubble).
 *   right click  a pill menu (Online's .osf-pill look) built here, drawn by orb.html
 *                view=menu, picked by id in orb-window.cjs.
 *
 * PURE: no electron, no fs. The caller owns the clock and the windows.
 */

const companionMenu = require("./companion-menu.cjs");

const MIN = 60_000;
const HOUR = 60 * MIN;

/** The hover dwell before a tooltip shows. A sweep across the swarm shows nothing. */
const TIP_DWELL_MS = 400;
/** A tooltip is one line. */
const TIP_MAX = 72;
/** An explicitly opened card stays this long unless closed or replaced by a click. */
const PINNED_MS = 30 * MIN;

/** Menu geometry: the page (orb.html view=menu) draws exactly these sizes. */
const MENU = Object.freeze({ width: 268, row: 34, sep: 9, head: 30, pad: 12 });

const SNOOZES = Object.freeze([
  Object.freeze({ id: "snooze:1h", label: "Snooze 1 hour" }),
  Object.freeze({ id: "snooze:4h", label: "Snooze 4 hours" }),
  Object.freeze({ id: "snooze:tomorrow", label: "Snooze until tomorrow 9:00" }),
]);

function clip(text, max) {
  const s = String(text == null ? "" : text).replace(/\s+/g, " ").trim();
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

function isCredential(card) {
  return String((card && card.kind) || "").toLowerCase() === "credential";
}

/**
 * The option the card recommends, or null. Same rule as Online's whisper: an
 * option marked `recommended`, else the card's `default_key` / `recommend`.
 * A credential card is never answered from a menu.
 */
function recommendedOption(card) {
  if (!card || isCredential(card)) return null;
  const options = (Array.isArray(card.options) ? card.options : []).filter((o) => o && typeof o.key === "string");
  if (!options.length) return null;
  const marked = options.find((o) => o.recommended === true);
  if (marked) return marked;
  const key = String(card.default_key || card.recommend || card.default || "");
  return key ? options.find((o) => o.key === key) || null : null;
}

/** 09:00 local on the day after `nowMs`. */
function tomorrowMorning(nowMs, hour = 9) {
  const d = new Date(Number(nowMs) || Date.now());
  d.setDate(d.getDate() + 1);
  d.setHours(hour, 0, 0, 0);
  return d.getTime();
}

/** When a snooze id runs out, or null for an id that is not a snooze. */
function snoozeUntil(id, nowMs) {
  const now = Number(nowMs) || Date.now();
  if (id === "snooze:1h") return now + HOUR;
  if (id === "snooze:4h") return now + 4 * HOUR;
  if (id === "snooze:tomorrow") return tomorrowMorning(now);
  return null;
}

/** A card's per-card memory after a snooze (fairy-attention reads snoozeUntil). */
function recordSnooze(mem = {}, untilMs) {
  return { ...mem, snoozeUntil: Number(untilMs) || 0 };
}

/**
 * The right-click menu on a companion fairy.
 *
 * Args:
 *   card: the companion's card, or null for a presence-only fairy (no card).
 *   opts.label: the agent's plain name ("Lyra").
 *   opts.agent: the agent key, for a fairy with no card.
 *
 * Returns {header, items}: items are {id, label, hint?, disabled?} or {sep:true}.
 */
function fairyItems(card, { label = "", agent = "" } = {}) {
  const who = clip(label || agent || "This agent", 28);
  if (!card) {
    return {
      header: `${who} · nothing waiting`,
      items: [{ id: "talk", label: `Talk to ${who}`, hint: "Open a chat with this agent" }],
    };
  }
  const rec = recommendedOption(card);
  const credential = isCredential(card);
  const items = [
    { id: "open", label: "Open", hint: "Show this card beside the fairy until you close it" },
    rec
      ? { id: `answer:${rec.key}`, label: `Answer: ${clip(rec.label || rec.key, 30)}`, hint: "The recommended option" }
      : {
        id: "answer", label: "Answer with recommended", disabled: true,
        hint: credential ? "A secret is entered in the secure prompt, never from a menu" : "This card recommends no option",
      },
    { sep: true },
    ...SNOOZES.map((s) => ({ ...s })),
    { id: "mute", label: "Stop nudging this", hint: "It stays on the badge and in the list" },
    { id: "dismiss", label: "Dismiss", hint: "Cancel the card and tell the agent it is not needed" },
    { sep: true },
    card.sessionId
      ? { id: "session", label: "Go to session", hint: "Bring its terminal tab to the front" }
      : { id: "session", label: "Go to session", disabled: true, hint: "No session raised this card" },
    // "no option for aitherbrowser?" (owner 2026-11-16): the card's page opens in
    // AitherBrowser by default (link-opener.cjs), the other browser is one row down.
    { id: "link:open-aither", label: "Open in AitherBrowser", hint: "The card's page on aitherium.com, in the desk's own browser" },
    { id: "link:open-system", label: "Open in your other browser", hint: "The card's page in the system default browser" },
    { id: "copy", label: "Copy link", hint: "The card's page on aitherium.com" },
  ];
  return { header: `${who} · ${clip(card.title || "a card", 40)}`, items };
}

/**
 * The right-click menu on the orb: the queue's doors, then the companion rows every
 * companion and the tray share (companion-menu.cjs, owner 2026-11-13: hide this /
 * hide all / show all, the desktop, Spaces, chat, settings, quiet, quit).
 *
 * Args:
 *   opts.waiting: how many cards wait.
 *   opts.quietUntil: ms epoch quiet mode ends (0 = not quiet). `mutedUntil` is the
 *     older name, still read.
 *   opts.tenantVisible: the workspace's own companion shows.
 *   opts.nowMs: the clock.
 *   opts.avatar: null (no avatar to expand into) | "fairy" | "expanded".
 *   opts.swarm: how many agent fairies exist (a "Swarm layout…" row, only with some).
 *   opts.bodies: aither-body.cjs rows [{id, label, checked}] -- Aither (female) /
 *     Aither (male). Empty when this desk has fewer than two (no choice, no row).
 *   opts.display: display-mode.cjs modeItems rows (avatar / fairy / both / swarm),
 *     the four-way switch the owner asked for on 2026-11-20. Empty = no row.
 */
function orbItems({
  waiting = 0, mutedUntil = 0, quietUntil = 0, tenantVisible = false, fairyVisible = true, nowMs = Date.now(),
  avatar = null, bodies = [], swarm = 0, display = [], drawerDocked = null,
} = {}) {
  const n = Math.max(0, Number(waiting) || 0);
  const items = [];
  // Owner 2026-12-07: collapse the avatar's side bead rail cleanly into the Orb Radial Menu
  // so Chat, Open Aither, Mission Control, Dreams & Sense, Decisions, and Talk all live in
  // one radial wheel while the 3D avatar stays completely free to grab and drag anywhere.
  items.push({ id: "chat", label: "Chat with Aither", hint: "Open awcopilot straight onto Chat" });
  items.push({ id: "console", label: "Open Aither", hint: "Launch AitherOne unified workspace" });
  items.push({ id: "cmdctr", label: "Mission Control", hint: "Visual Fleet Pulse & attached awsh" });
  items.push({ id: "dreams", label: "Dreams & Sense", hint: "Live Dream, Daydream, Slumber & AitherSense viewer" });
  items.push({ id: "talk", label: "Talk (Open Mic)", hint: "Toggle voice listening (Ctrl+Shift+Space)" });
  items.push({ id: "inbox", label: n ? `Decisions (${n})` : "Decisions", hint: "The Inbox, where every card is answered" });
  if (n) items.push({ id: "queue", label: "Answer window", hint: "Every waiting card in one list" });
  items.push({ sep: true });
  // Owner 2026-11-15: "when I click the fairy or right-click and select an option I want
  // it to expand into that avatar". `avatar` is null when this build has no body to
  // expand into (no row: never a dead item), else "fairy" | "expanded".
  if (avatar === "fairy") items.push({ id: "expand", label: "Show Aither", hint: "The fairy grows into Aither's full avatar" });
  if (avatar === "expanded") items.push({ id: "collapse", label: "Back to the fairy", hint: "Aither shrinks back into the fairy" });
  if (typeof drawerDocked === "boolean") {
    items.push({
      id: "drawer.toggle",
      label: drawerDocked ? "Detach from Left Drawer" : "Attach to Left Drawer",
      hint: drawerDocked ? "Float Aither back onto the desktop" : "Dock Aither cleanly inside the left-hand side drawer",
    });
  }
  // Owner 2026-11-16: "can select male or female Aither and have it transform from fairy
  // to full avatar". Only with a body to grow into; the one in force carries the mark.
  if (avatar) {
    for (const b of Array.isArray(bodies) ? bodies : []) {
      if (!b || !b.id || !b.label) continue;
      items.push({
        id: `body:${b.id}`, label: b.checked ? `${b.label} \u2713` : String(b.label), checked: Boolean(b.checked),
        hint: b.checked ? "The body Aither wears now" : "The fairy grows into this body, and it stays your choice",
      });
    }
  }
  items.push({ sep: true });
  items.push(...companionMenu.items({
    target: "fairy", fairyVisible, tenantVisible,
    quietUntil: Math.max(Number(quietUntil) || 0, Number(mutedUntil) || 0), nowMs,
  }));
  // Fine control of the agent fairies (fairy-control.cjs): only with agents to arrange.
  if (Number(swarm) > 0) items.push({ id: "sv:menu", label: "Swarm layout…", hint: "Gather, scatter, one orb, dock to the edge, filter by kind" });
  // Display mode (display-mode.cjs, owner 2026-11-20): avatar alone, fairy alone, or
  // BOTH -- the docked body with the cluster parked beside it / a swarm around it.
  if (Array.isArray(display) && display.length) items.push({ sep: true }, ...display);
  items.push({ sep: true }, { id: "more", label: "More…", hint: "Search, ask, attach, sounds and the desk's doors" });
  return { header: n ? `Aither · ${n} waiting on you` : "Aither", items };
}

/**
 * The companion rows under a companion fairy's own card rows, or the whole menu of
 * the workspace's own companion (target "tenant").
 */
function withCompanionRows(built, opts = {}) {
  const base = built && Array.isArray(built.items) ? built.items : [];
  return { ...built, items: [...base, ...(base.length ? [{ sep: true }] : []), ...companionMenu.items(opts)] };
}

/** The pixel height the menu window needs for `items` (plus its header). */
function menuHeight(items) {
  const list = Array.isArray(items) ? items : [];
  const rows = list.filter((i) => i && !i.sep).length;
  const seps = list.filter((i) => i && i.sep).length;
  return MENU.pad * 2 + MENU.head + rows * MENU.row + seps * MENU.sep;
}

/**
 * Where the menu goes: beside the pointer, flipped left/up when it would leave
 * the work area, never off it.
 */
function menuPlacement(cursor, area, size) {
  const c = cursor && Number.isFinite(Number(cursor.x)) ? cursor : { x: 0, y: 0 };
  const a = area || { x: 0, y: 0, width: 1920, height: 1080 };
  const w = Number(size && size.width) || MENU.width;
  const h = Math.min(Number(size && size.height) || 200, menuMaxHeight(a));
  let x = c.x + 8;
  let y = c.y + 4;
  if (x + w > a.x + a.width) x = c.x - w - 8;
  if (y + h > a.y + a.height) y = c.y - h - 4;
  x = Math.min(Math.max(a.x, x), a.x + a.width - w);
  y = Math.min(Math.max(a.y, y), a.y + a.height - h);
  return { x: Math.round(x), y: Math.round(y) };
}

/** The tallest a menu window may be on `area`: a longer menu scrolls inside it. */
function menuMaxHeight(area) {
  const a = area || { height: 1080 };
  return Math.max(MENU.head + MENU.pad * 2 + MENU.row * 3, Math.floor(Number(a.height) || 1080) - 16);
}

/** The menu window's size on `area`: its rows, never taller than the area. */
function menuSize(items, area) {
  return { width: MENU.width, height: Math.min(menuHeight(items), menuMaxHeight(area)) };
}

/** The one-line hover tooltip for a companion: who, and what it waits on. */
function tipText({ label = "", agent = "", title = "", state = "", count = 0 } = {}) {
  const who = String(label || agent || "Agent");
  const more = Number(count) > 1 ? ` (+${Number(count) - 1})` : "";
  const what = title ? String(title) : (state && state !== "waiting" ? state : "");
  return clip(what ? `${who}: ${what}${more}` : `${who}${more}`, TIP_MAX);
}

/** A card's link on Online (Veil /decide), for "Copy link". */
function cardLink(id, origin = "https://aitherium.com") {
  const u = new URL("/decide", origin);
  u.searchParams.set("id", String(id || ""));
  return u.toString();
}

module.exports = {
  TIP_DWELL_MS,
  TIP_MAX,
  PINNED_MS,
  MENU,
  SNOOZES,
  recommendedOption,
  tomorrowMorning,
  snoozeUntil,
  recordSnooze,
  fairyItems,
  orbItems,
  withCompanionRows,
  menuHeight,
  menuPlacement,
  menuMaxHeight,
  menuSize,
  tipText,
  cardLink,
};
