"use strict";

/**
 * browser-tabs.cjs -- the Aither Browser's tab model, electron-free.
 *
 * Every tab belongs to whoever opened it: "you" (the owner: the + button, a link
 * they followed into a new tab) or "agent" (browser_open). The rule that matters:
 *
 *   An agent drives ONLY agent tabs. The owner's tabs -- their mail, their bank,
 *   whatever they were reading -- are never read, clicked or typed into by an agent
 *   tool, and an agent cannot switch to or close one.
 *
 * The agent works in its TARGET tab: the agent tab it last opened or switched to.
 * The owner can click any tab to watch it; that changes what is SHOWN (active),
 * never what the agent drives (target). A popup inherits its opener's owner, so a
 * link an agent page spawns is still the agent's.
 *
 * Since the browser became the console (plan slice 9) a tab also has a KIND --
 * "web", "internal" (an aither:// page) or "hosted" (AitherOS Online, signed in) --
 * and may be PINNED. Pinned tabs (Inbox, AitherOS Online, Workspace) sit at the
 * front of the strip and cannot be closed from it; only an owner tab may be pinned
 * or non-web, so an agent can never hold a console page.
 *
 * What an agent may SEE (BROWSER-5, 2026-10-29): its own tabs in full; the owner's
 * tabs as an id and a count, never a URL or a title -- unless the owner SHARES one
 * ("Share with agent" on the tab). A share is bound to the origin it was given on:
 * the tab navigating to another site withdraws it, so a tab shared on a docs page
 * does not leak the bank the owner follows a link to. Sharing shows a tab; it never
 * lets an agent drive it (agentSwitch/close still refuse an owner tab).
 */

const OWNERS = Object.freeze(["you", "agent"]);
const KINDS = Object.freeze(["web", "internal", "hosted", "extension"]);
const MAX_TABS = 30;

class TabSet {
  constructor() {
    this.tabs = []; // [{id, by}], in strip order
    this.active = null; // the tab on screen
    this.agentTarget = null; // the agent tab the agent drives
    this.nextId = 1;
  }

  /** @returns {{ok: true, id: number} | {ok: false, error: string}} */
  add(by, { activate = true, after = null, kind = "web", pinned = false, key = null } = {}) {
    if (!OWNERS.includes(by)) return { ok: false, error: `unknown tab owner ${by}` };
    if (!KINDS.includes(kind)) return { ok: false, error: `unknown tab kind ${kind}` };
    if (by === "agent" && (kind !== "web" || pinned)) {
      return { ok: false, error: "an agent may only open web tabs; Aither pages belong to the owner" };
    }
    if (this.tabs.length >= MAX_TABS) return { ok: false, error: `the Aither Browser is at its ${MAX_TABS}-tab limit; close one first` };
    const tab = { id: this.nextId++, by, kind, pinned: Boolean(pinned), key: key == null ? null : String(key), sharedOrigin: null };
    const lastPinned = this.tabs.reduce((last, t, i) => (t.pinned ? i : last), -1);
    let at = after == null ? -1 : this.tabs.findIndex((t) => t.id === after);
    // Pinned tabs stay at the front, in the order they were pinned; nothing lands among them.
    if (tab.pinned) at = lastPinned;
    else if (at >= 0 && at < lastPinned) at = lastPinned;
    if (at >= 0 || tab.pinned) this.tabs.splice(at + 1, 0, tab);
    else this.tabs.push(tab);
    if (activate || this.active == null) this.active = tab.id;
    if (by === "agent") this.agentTarget = tab.id;
    return { ok: true, id: tab.id };
  }

  get(id) {
    return this.tabs.find((t) => t.id === id) || null;
  }

  /** The pinned tab with this key ("inbox", "online", "workspace"), or null. */
  byKey(key) {
    return this.tabs.find((t) => t.key != null && t.key === String(key)) || null;
  }

  /** The owner shows a tab (any tab). */
  activate(id) {
    if (!this.get(id)) return { ok: false, error: `no tab ${id}` };
    this.active = id;
    return { ok: true, id };
  }

  /** The AGENT moves to one of its own tabs (and shows it, so the owner sees where it went). */
  agentSwitch(id) {
    const tab = this.get(id);
    if (!tab) return { ok: false, error: `no tab ${id}` };
    if (tab.by !== "agent") return { ok: false, error: `tab ${id} is the owner's; an agent may only use tabs it opened` };
    this.agentTarget = id;
    this.active = id;
    return { ok: true, id };
  }

  /**
   * Close a tab. `by` is who is closing: the owner may close any tab, the agent
   * only its own. Returns the tab that is now active (or null if none are left).
   */
  close(id, by = "you") {
    const index = this.tabs.findIndex((t) => t.id === id);
    if (index < 0) return { ok: false, error: `no tab ${id}` };
    if (by === "agent" && this.tabs[index].by !== "agent") {
      return { ok: false, error: `tab ${id} is the owner's; an agent may only close tabs it opened` };
    }
    if (this.tabs[index].pinned) return { ok: false, error: `tab ${id} is pinned` };
    this.tabs.splice(index, 1);
    if (this.agentTarget === id) {
      const agentTabs = this.tabs.filter((t) => t.by === "agent");
      this.agentTarget = agentTabs.length ? agentTabs[agentTabs.length - 1].id : null;
    }
    if (this.active === id) {
      const next = this.tabs[Math.min(index, this.tabs.length - 1)];
      this.active = next ? next.id : null;
    }
    return { ok: true, closed: id, active: this.active };
  }

  /**
   * Reorder a tab to `toIndex`, preserving the pinned-at-front invariant:
   * pinned tabs only reorder among pinned tabs, unpinned tabs only among unpinned.
   */
  move(id, toIndex) {
    const from = this.tabs.findIndex((t) => t.id === id);
    if (from < 0) return { ok: false, error: `no tab ${id}` };
    const tab = this.tabs[from];
    const pinnedCount = this.tabs.filter((t) => t.pinned).length;
    const min = tab.pinned ? 0 : pinnedCount;
    const max = tab.pinned ? Math.max(0, pinnedCount - 1) : Math.max(min, this.tabs.length - 1);
    const clamped = Math.max(min, Math.min(max, Math.floor(Number(toIndex) || 0)));
    if (clamped === from) return { ok: true, id, index: from };
    this.tabs.splice(from, 1);
    this.tabs.splice(clamped, 0, tab);
    return { ok: true, id, index: clamped };
  }

  /**
   * Reorder tab `id` before or after `targetId` (respecting the pinned/unpinned boundary).
   */
  moveRelative(id, targetId, position = "before") {
    if (id === targetId) {
      const at = this.tabs.findIndex((t) => t.id === id);
      return at < 0 ? { ok: false, error: `no tab ${id}` } : { ok: true, id, index: at };
    }
    const from = this.tabs.findIndex((t) => t.id === id);
    const target = this.tabs.findIndex((t) => t.id === targetId);
    if (from < 0) return { ok: false, error: `no tab ${id}` };
    if (target < 0) return { ok: false, error: `no tab ${targetId}` };
    let desired = position === "after" ? target + 1 : target;
    if (from < desired) desired -= 1;
    return this.move(id, desired);
  }

  /**
   * Pin or unpin an owner tab, keeping pinned tabs contiguous at the front of the strip.
   */
  pin(id, pinned = true) {
    const from = this.tabs.findIndex((t) => t.id === id);
    if (from < 0) return { ok: false, error: `no tab ${id}` };
    const tab = this.tabs[from];
    const want = Boolean(pinned);
    if (want && tab.by !== "you") {
      return { ok: false, error: "only owner tabs can be pinned" };
    }
    if (tab.pinned === want) return { ok: true, id, pinned: tab.pinned, index: from };
    this.tabs.splice(from, 1);
    tab.pinned = want;
    const pinnedCount = this.tabs.filter((t) => t.pinned).length;
    // Pinning lands at the end of the pinned prefix; unpinning lands first among unpinned.
    this.tabs.splice(pinnedCount, 0, tab);
    return { ok: true, id, pinned: tab.pinned, index: pinnedCount };
  }

  /**
   * Compute closable (unpinned, permitted for `by`) tab IDs for a bulk-close verb:
   * "left" | "right" | "others" | "all", optionally scoped to a subset (e.g. active stage).
   */
  closeIdsFor(kind, anchorId = null, { filter = null, by = "you" } = {}) {
    const visible = typeof filter === "function" ? this.tabs.filter(filter) : this.tabs.slice();
    const canClose = (t) => !t.pinned && (by !== "agent" || t.by === "agent");
    if (kind === "all") return visible.filter(canClose).map((t) => t.id);
    const idx = visible.findIndex((t) => t.id === anchorId);
    if (idx < 0) return [];
    if (kind === "left") return visible.slice(0, idx).filter(canClose).map((t) => t.id);
    if (kind === "right") return visible.slice(idx + 1).filter(canClose).map((t) => t.id);
    if (kind === "others") return visible.filter((t) => t.id !== anchorId && canClose(t)).map((t) => t.id);
    return [];
  }

  closeBulk(kind, anchorId = null, { filter = null, by = "you" } = {}) {
    const ids = this.closeIdsFor(kind, anchorId, { filter, by });
    const closed = [];
    for (const id of ids) {
      const r = this.close(id, by);
      if (r.ok) closed.push(id);
    }
    return { ok: true, closed, active: this.active };
  }

  closeToLeft(id, by = "you", opts = {}) { return this.closeBulk("left", id, { ...opts, by }); }
  closeToRight(id, by = "you", opts = {}) { return this.closeBulk("right", id, { ...opts, by }); }
  closeOthers(id, by = "you", opts = {}) { return this.closeBulk("others", id, { ...opts, by }); }
  closeAll(by = "you", opts = {}) { return this.closeBulk("all", null, { ...opts, by }); }

  /**
   * The owner shares (url = the page it shows now) or withdraws (url = null) one of
   * THEIR web tabs with the agent. Agent tabs are already visible; console pages
   * (internal/hosted/extension) are the desk itself and are never shared.
   */
  share(id, url) {
    const tab = this.get(id);
    if (!tab) return { ok: false, error: `no tab ${id}` };
    if (tab.by !== "you") return { ok: false, error: `tab ${id} is the agent's; it is already visible to it` };
    if (url == null) {
      tab.sharedOrigin = null;
      return { ok: true, id, shared: false };
    }
    if (tab.kind !== "web") return { ok: false, error: `tab ${id} is an Aither page; only web tabs can be shared` };
    const origin = originOf(url);
    if (!origin) return { ok: false, error: `tab ${id} has no web page to share` };
    tab.sharedOrigin = origin;
    return { ok: true, id, shared: true };
  }

  /** Is owner tab `id` shared for the page it shows now (`url`)? A navigation off-origin withdraws it. */
  isShared(id, url) {
    const tab = this.get(id);
    if (!tab || tab.by !== "you" || !tab.sharedOrigin) return false;
    if (originOf(url) === tab.sharedOrigin) return true;
    tab.sharedOrigin = null;
    return false;
  }

  /** The tab an agent tool acts on, or a refusal that says what to do. */
  target() {
    const tab = this.agentTarget == null ? null : this.get(this.agentTarget);
    if (!tab) return { ok: false, error: "the agent has no tab open; call browser_open first" };
    return { ok: true, id: tab.id };
  }

  snapshot() {
    return {
      active: this.active,
      agentTarget: this.agentTarget,
      tabs: this.tabs.map((t) => ({ id: t.id, by: t.by, kind: t.kind, pinned: t.pinned, shared: Boolean(t.sharedOrigin) })),
    };
  }
}

/** The http(s) origin of a URL, or "" (an aither:// page, about:blank, garbage). */
function originOf(url) {
  try {
    const parsed = new URL(String(url || ""));
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.origin : "";
  } catch {
    return "";
  }
}

/**
 * The tab list as an AGENT may see it (browser_tabs). Agent tabs and shared owner
 * tabs pass through whole; every other owner tab becomes {id, by, withheld} -- no
 * url, title, label, badge or kind. `rows` is the strip's list (each row carries
 * `shared`, already resolved against its current URL).
 * @returns {{tabs: object[], owner: {count: number, shared: number, withheld: number}}}
 */
function agentTabView(rows) {
  const tabs = [];
  let count = 0;
  let shared = 0;
  for (const row of rows || []) {
    if (row.by === "agent") {
      tabs.push(row);
      continue;
    }
    count += 1;
    if (row.shared) {
      shared += 1;
      tabs.push({ id: row.id, by: row.by, shared: true, active: Boolean(row.active),
        url: row.url || "", title: row.title || "", loading: Boolean(row.loading) });
    } else {
      tabs.push({ id: row.id, by: row.by, withheld: true });
    }
  }
  return { tabs, owner: { count, shared, withheld: count - shared } };
}

const MENU_LABEL_MAX = 64;

/**
 * The all-tabs menu (the button beside +), from the strip's list -- the OWNER's view,
 * the same rows the strip draws. Once tabs reach their minimum width the strip scrolls
 * (owner screenshots 2026-11-16: 9+ tabs left most of them a dot and an x); this is the
 * one place every tab is reachable by name. Each row: the name the strip shows (a pinned
 * tab's own name), an agent tab marked as such, `&` doubled so Windows does not eat it
 * as a mnemonic, cut to one readable line; the active tab checked.
 * @returns {{id: number, label: string, checked: boolean}[]}
 */
function allTabsMenuRows(rows) {
  return (rows || []).map((t) => {
    const name = (t.pinned && t.label ? t.label : t.title || t.url || "New tab").replace(/\s+/g, " ").trim() || "New tab";
    const marked = (t.by === "agent" ? "Agent: " : "") + (t.popped ? "(popped out) " : "") + name;
    const cut = marked.length > MENU_LABEL_MAX ? `${marked.slice(0, MENU_LABEL_MAX - 1).trimEnd()}…` : marked;
    return { id: t.id, label: cut.replace(/&/g, "&&"), checked: Boolean(t.active) };
  });
}

module.exports = { KINDS, MAX_TABS, OWNERS, TabSet, agentTabView, allTabsMenuRows, originOf };
