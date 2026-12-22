"use strict";

/**
 * tab-discard -- which hidden Aither Browser tabs give their renderer back.
 *
 * Every tab used to keep a live renderer for as long as it existed, on screen or not, so
 * the browser's weight grew with every tab ever opened. A DISCARDED tab keeps its place,
 * label and address on the strip; its renderer is closed and the page reloads when the
 * tab is shown again (browser-window.cjs restoreDiscarded).
 *
 * Never discarded: the tab on screen, a pinned tab (Inbox, AitherOS Online, Workspace),
 * a popped-out tab, a tab playing sound, an agent's tab (it may be mid-task) and an
 * Aither page (aither://, its pane state lives in the renderer).
 *
 * Since 2026-11-13 (the first limits -- 10 minutes hidden, 3 kept live, the rest after a
 * minute -- reloaded pages the owner had only just left, and lost what they were doing):
 *   - a hidden tab is kept for about two hours, and twelve hidden tabs stay live;
 *   - three more kinds of tab are never discarded, also under memory pressure:
 *       notifies   the owner allowed this site to show notifications (mail, chat, a
 *                  calendar): a discarded page can no longer tell them anything;
 *       capturing  the page was given the camera or the microphone (a call in progress);
 *       unsaved    the page holds something the owner typed and has not sent. That one
 *                  cannot be known from main, so it is asked of the page itself, once,
 *                  right before the discard (UNSAVED_SCRIPT, in the isolated world).
 *
 * Pure: tab facts in, ids out.
 */

const IDLE_MS = 2 * 60 * 60 * 1000; // hidden this long: discarded
const KEEP_LIVE = 12; // at most this many hidden tabs keep a renderer
const MIN_HIDDEN_MS = 10 * 60 * 1000; // over the limit: still never one seen in the last ten minutes
const PRESSURE_MIN_HIDDEN_MS = 30 * 1000;
const DISCARDABLE_KINDS = new Set(["web", "hosted", "extension"]);

/**
 * Run in the page's isolated world right before a discard: true when the page holds
 * text the owner typed and has not sent. A text field or a text area whose value differs
 * from the one the page loaded with, or an editor (contenteditable) that has the focus
 * and has text in it. Passwords and hidden fields do not count.
 */
const UNSAVED_SCRIPT = `(() => {
  try {
    const typed = new Set(["text", "email", "url", "tel", "number", ""]);
    for (const el of document.querySelectorAll("textarea, input")) {
      if (el.disabled || el.readOnly) continue;
      if (el.tagName === "INPUT" && !typed.has(String(el.getAttribute("type") || "").toLowerCase())) continue;
      const value = String(el.value || "");
      if (value.trim() && value !== String(el.defaultValue || "")) return true;
    }
    const at = document.activeElement;
    if (at && at.isContentEditable && String(at.textContent || "").trim()) return true;
    return false;
  } catch {
    return false;
  }
})()`;

/** Why this tab is exempt beyond the classic rules, or null. */
function keepReason(t) {
  if (!t) return null;
  if (t.capturing) return "capturing";
  if (t.notifies) return "notifies";
  if (t.unsaved) return "unsaved";
  return null;
}

/**
 * @param {Array<{id, by, kind, pinned, active, popped, audible, discarded, shownAt,
 *   notifies?: boolean, capturing?: boolean, unsaved?: boolean}>} tabs
 * @param {{now: number, idleMs?: number, keepLive?: number, pressure?: boolean}} opts
 * @returns {number[]} ids to discard, oldest first
 */
function pickDiscards(tabs, { now, idleMs = IDLE_MS, keepLive = KEEP_LIVE, pressure = false } = {}) {
  if (!Array.isArray(tabs)) return [];
  const live = tabs
    .filter((t) => t && !t.active && !t.popped && !t.pinned && !t.audible && !t.discarded
      && t.by === "you" && DISCARDABLE_KINDS.has(t.kind || "web") && !keepReason(t))
    .map((t) => ({ id: t.id, hiddenFor: now - (Number(t.shownAt) || 0) }))
    .sort((a, b) => b.hiddenFor - a.hiddenFor); // oldest first
  const out = [];
  if (pressure) {
    for (const t of live) if (t.hiddenFor >= PRESSURE_MIN_HIDDEN_MS) out.push(t.id);
    return out;
  }
  let remaining = live.length;
  for (const t of live) {
    const idle = t.hiddenFor >= idleMs;
    const over = remaining > keepLive && t.hiddenFor >= MIN_HIDDEN_MS;
    if (idle || over) {
      out.push(t.id);
      remaining -= 1;
    }
  }
  return out;
}

/**
 * The last check before each discard: ask every picked tab's page whether it holds
 * unsaved input, and discard only the ones that do not. A page that cannot answer (it
 * crashed, it is gone) counts as having nothing to lose.
 *
 * @param {number[]} ids pickDiscards' answer
 * @param {(id: number) => Promise<unknown>} hasUnsaved resolves true when the page holds unsaved input
 * @param {(id: number) => void} discard
 * @returns {Promise<{discarded: number[], kept: number[]}>}
 */
async function discardUnlessUnsaved(ids, hasUnsaved, discard) {
  const discarded = [];
  const kept = [];
  for (const id of Array.isArray(ids) ? ids : []) {
    let unsaved;
    try { unsaved = (await hasUnsaved(id)) === true; } catch { unsaved = false; }
    if (unsaved) { kept.push(id); continue; }
    discard(id);
    discarded.push(id);
  }
  return { discarded, kept };
}

/**
 * CPU runaway (2026-12-22, awnix0): one hidden tab's renderer burned ~140 % CPU for 40
 * minutes (38 CPU-minutes, load 6-9, RTX idle) while the memory watchdog kept logging
 * "soft: reclaiming" and changed nothing -- reclaim only ever looked at MEMORY and the
 * tab was neither two hours old nor over the twelve-live limit. Hidden pages still run
 * their timers, sockets and animation work, and under XWayland (--ozone-platform=x11)
 * Chromium cannot always tell a parked window is covered.
 *
 * So a renderer that stays hot while NONE of its tabs is on screen is acted on:
 *   discardable tab (the classic rules above)  -> discarded (renderer closed, address kept)
 *   protected tab (pinned, notifies, unsaved, agent, aither://) -> FROZEN (Page lifecycle
 *       "frozen": timers, rAF and tasks stop) and thawed the moment it is shown again.
 * Never touched: a renderer shared with a tab on screen (it may be the visible one that
 * is busy), a tab playing sound, a tab with the camera or microphone.
 */
const CPU_BUSY_PCT = 25; // a renderer above this ...
const CPU_BUSY_SAMPLES = 4; // ... for this many samples in a row (15 s each: one minute)
const CPU_MIN_HIDDEN_MS = 60 * 1000; // and the tab has been off screen at least this long

/**
 * @param {Array<{id, pid?: number, by, kind, pinned, active, popped, audible, discarded, shownAt,
 *   notifies?: boolean, capturing?: boolean, unsaved?: boolean, frozen?: boolean}>} tabs
 * @param {{now: number, busyPids: Iterable<number>, minHiddenMs?: number}} opts
 * @returns {{discard: number[], freeze: number[]}}
 */
function pickCpuActions(tabs, { now, busyPids, minHiddenMs = CPU_MIN_HIDDEN_MS } = {}) {
  const out = { discard: [], freeze: [] };
  if (!Array.isArray(tabs)) return out;
  const busy = new Set(Array.from(busyPids || [], Number).filter((p) => p > 0));
  if (!busy.size) return out;
  // A renderer that also paints a tab on screen is left alone: the visible one may be the busy one.
  const onScreen = new Set(tabs.filter((t) => t && (t.active || t.popped) && Number(t.pid) > 0).map((t) => Number(t.pid)));
  for (const t of tabs) {
    if (!t || t.active || t.popped || t.discarded || t.frozen) continue;
    const pid = Number(t.pid) || 0;
    if (!pid || !busy.has(pid) || onScreen.has(pid)) continue;
    if (t.audible || t.capturing) continue; // music, a call: the CPU is the point
    if (now - (Number(t.shownAt) || 0) < minHiddenMs) continue;
    const discardable = !t.pinned && t.by === "you" && DISCARDABLE_KINDS.has(t.kind || "web") && !keepReason(t);
    (discardable ? out.discard : out.freeze).push(t.id);
  }
  return out;
}

/** Electron CPU metric -> cumulative CPU seconds when the build has it, else null. */
function cumulativeCpuSeconds(m) {
  const c = m && m.cpu;
  const v = c && Number(c.cumulativeCPUUsage);
  return Number.isFinite(v) && v >= 0 ? v : null;
}

/**
 * Per-renderer CPU tracker over app.getAppMetrics()-shaped samples. It computes its OWN
 * deltas from cumulativeCPUUsage (percentCPUUsage is "since the last call by anyone", and
 * the memory and GPU guards sample too). Returns the pids hot for `samples` in a row.
 */
function createCpuTracker({ busyPct = CPU_BUSY_PCT, samples = CPU_BUSY_SAMPLES, now = Date.now } = {}) {
  const last = new Map(); // pid -> { at, cpuS }
  const streak = new Map(); // pid -> consecutive hot samples
  return {
    tick(metrics) {
      const t = now();
      const seen = new Set();
      const hot = [];
      for (const m of Array.isArray(metrics) ? metrics : []) {
        if (!m || m.type !== "Tab") continue;
        const pid = Number(m.pid) || 0;
        if (!pid) continue;
        seen.add(pid);
        const cpuS = cumulativeCpuSeconds(m);
        let pct = null;
        if (cpuS !== null) {
          const prev = last.get(pid);
          last.set(pid, { at: t, cpuS });
          if (prev && t > prev.at) pct = (100 * (cpuS - prev.cpuS) * 1000) / (t - prev.at);
        } else if (m.cpu && Number.isFinite(Number(m.cpu.percentCPUUsage))) {
          pct = Number(m.cpu.percentCPUUsage);
        }
        if (pct === null) continue;
        const n = pct >= busyPct ? (streak.get(pid) || 0) + 1 : 0;
        streak.set(pid, n);
        if (n >= samples) hot.push({ pid, pct: Math.round(pct) });
      }
      for (const pid of Array.from(last.keys())) if (!seen.has(pid)) { last.delete(pid); streak.delete(pid); }
      return hot;
    },
    /** Acted on: start counting again so one hot renderer is not hit every 15 s. */
    reset(pid) { streak.delete(Number(pid)); },
  };
}

module.exports = {
  CPU_BUSY_PCT, CPU_BUSY_SAMPLES, CPU_MIN_HIDDEN_MS,
  DISCARDABLE_KINDS, IDLE_MS, KEEP_LIVE, MIN_HIDDEN_MS, PRESSURE_MIN_HIDDEN_MS, UNSAVED_SCRIPT,
  createCpuTracker, cumulativeCpuSeconds, discardUnlessUnsaved, keepReason, pickCpuActions, pickDiscards,
};
