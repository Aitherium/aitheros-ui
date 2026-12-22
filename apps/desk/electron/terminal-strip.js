/* global window, module */
/* aither://terminal — how the tab strip folds the daemon's sessions.

   The owner's screen had twelve chips reading "resumed: credential stored": one
   session per row, none of them saying which task was continuing, so the strip
   could not be used to pick one. Grouping identical labels turns that wall into
   ONE chip with a "+11" — the same information in one slot.

   Presentation only: every session id stays in `ids`, so folding never drops a
   tab, and the strip caps at `cap` groups rather than growing without limit.

   Plain script (no DOM, no bundler): the page reads window.TerminalStrip, and
   the node test requires the module.exports tail. */
(function (root) {
  "use strict";

  var DEFAULT_CAP = 5;

  /**
   * @param {Array<{info?: {id?: string, label?: string}}>} tabs
   * @param {(tab: any) => string} [key] label to group by (default: tab.info.label)
   * @param {number} [cap] most groups the strip shows at once
   * @returns {Array<{label: string, ids: string[], count: number, hidden: number, overflow: boolean}>}
   *   `count` is the real number of sessions in the group; `hidden` is how many
   *   of them the single chip stands in for; `ids` is every one of them, in order;
   *   `overflow` marks the synthetic "+N" chip, which the page turns into a
   *   "show the rest" action rather than a session.
   */
  function groupTabs(tabs, key, cap) {
    var list = Array.isArray(tabs) ? tabs : [];
    var keyOf = typeof key === "function" ? key : function (tab) { return tab && tab.info ? tab.info.label : ""; };
    var limit = Number.isFinite(cap) && cap > 0 ? Math.floor(cap) : DEFAULT_CAP;

    var groups = [];
    var byLabel = new Map();
    for (var i = 0; i < list.length; i += 1) {
      var tab = list[i];
      var label = String(keyOf(tab) || "").trim() || "untitled";
      var group = byLabel.get(label);
      if (!group) {
        group = { label: label, ids: [], count: 0, hidden: 0, overflow: false };
        byLabel.set(label, group);
        groups.push(group);
      }
      var id = String((tab && tab.info && tab.info.id) || (tab && tab.id) || "");
      if (id && group.ids.indexOf(id) < 0) {
        group.ids.push(id);
        group.count += 1;
      }
    }

    // One chip stands for the whole group: everything past the first is folded.
    for (var g = 0; g < groups.length; g += 1) {
      groups[g].hidden = groups[g].count > 1 ? groups[g].count - 1 : 0;
    }

    if (groups.length <= limit) return groups;

    // Keep the strip at `cap` slots: the first slots are real groups, the last
    // is the "+N more groups" affordance, and its ids stay reachable.
    var head = groups.slice(0, limit - 1);
    var rest = groups.slice(limit - 1);
    var ids = [];
    for (var r = 0; r < rest.length; r += 1) ids = ids.concat(rest[r].ids);
    head.push({ label: "+" + rest.length, ids: ids, count: ids.length, hidden: 0, overflow: true });
    return head;
  }

  function toSet(pinnedSet) {
    if (pinnedSet instanceof Set) return new Set(pinnedSet);
    if (Array.isArray(pinnedSet)) return new Set(pinnedSet.map(String));
    return new Set();
  }

  /**
   * Partition ids into pinned-first, preserving relative order within each partition.
   */
  function normalizePinnedOrder(ids, pinnedSet) {
    var list = Array.isArray(ids) ? ids.slice() : [];
    var pins = toSet(pinnedSet);
    var head = [];
    var tail = [];
    for (var i = 0; i < list.length; i += 1) {
      if (pins.has(list[i])) head.push(list[i]);
      else tail.push(list[i]);
    }
    return head.concat(tail);
  }

  /**
   * Reorder `draggedId` before or after `targetId`, keeping pinned tabs in the
   * pinned prefix and unpinned tabs after the pinned prefix.
   */
  function reorderIds(ids, draggedId, targetId, position, pinnedSet) {
    var list = normalizePinnedOrder(ids, pinnedSet);
    var pins = toSet(pinnedSet);
    var from = list.indexOf(draggedId);
    var target = list.indexOf(targetId);
    if (from < 0 || target < 0 || draggedId === targetId) return list;

    var isPinned = pins.has(draggedId);
    var pinnedCount = 0;
    for (var i = 0; i < list.length; i += 1) if (pins.has(list[i])) pinnedCount += 1;
    var min = isPinned ? 0 : pinnedCount;
    var max = isPinned ? Math.max(0, pinnedCount - 1) : Math.max(min, list.length - 1);

    var desired = position === "after" ? target + 1 : target;
    if (from < desired) desired -= 1;
    var clamped = Math.max(min, Math.min(max, desired));
    if (clamped === from) return list;

    list.splice(from, 1);
    list.splice(clamped, 0, draggedId);
    return list;
  }

  /**
   * Pin or unpin `id` and reposition it cleanly at the pinned/unpinned boundary.
   * Returns `{ ids: string[], pinned: string[], isPinned: boolean }`.
   */
  function togglePinOrder(ids, id, pinnedSet, forcePinned) {
    var list = normalizePinnedOrder(ids, pinnedSet);
    var pins = toSet(pinnedSet);
    var idx = list.indexOf(id);
    if (idx < 0) return { ids: list, pinned: Array.from(pins), isPinned: pins.has(id) };
    var want = typeof forcePinned === "boolean" ? forcePinned : !pins.has(id);
    if (want) pins.add(id);
    else pins.delete(id);

    list.splice(idx, 1);
    var pinnedCount = 0;
    for (var i = 0; i < list.length; i += 1) if (pins.has(list[i])) pinnedCount += 1;
    list.splice(pinnedCount, 0, id);
    return { ids: list, pinned: Array.from(pins), isPinned: want };
  }

  /**
   * Compute closable (unpinned) tab IDs for bulk-close actions:
   * "single" | "left" | "right" | "others" | "all".
   */
  function closeIdsFor(ids, kind, anchorId, pinnedSet) {
    var list = Array.isArray(ids) ? ids.slice() : [];
    var pins = toSet(pinnedSet);
    var unpinned = function (id) { return !pins.has(id); };
    if (kind === "all") return list.filter(unpinned);
    var idx = list.indexOf(anchorId);
    if (idx < 0) return [];
    if (kind === "single") return unpinned(anchorId) ? [anchorId] : [];
    if (kind === "left") return list.slice(0, idx).filter(unpinned);
    if (kind === "right") return list.slice(idx + 1).filter(unpinned);
    if (kind === "others") return list.filter(function (id) { return id !== anchorId && unpinned(id); });
    return [];
  }

  /**
   * Recently closed terminal tabs stack (newest first), for Ctrl+Shift+T & Tab Manager.
   */
  function createClosedHistory(max) {
    var cap = Number.isFinite(max) && max > 0 ? Math.floor(max) : 25;
    var items = [];
    return {
      push: function (entry) {
        if (!entry || typeof entry !== "object") return false;
        items.unshift({
          harness: String(entry.harness || "terminal"),
          cwd: String(entry.cwd || ""),
          label: String(entry.label || entry.harness || "Shell"),
          target: String(entry.target || ""),
          closedAt: Number(entry.closedAt) || Date.now(),
        });
        if (items.length > cap) items.length = cap;
        return true;
      },
      pop: function () { return items.shift() || null; },
      popAt: function (index) {
        var i = Math.floor(Number(index));
        if (!Number.isFinite(i) || i < 0 || i >= items.length) return null;
        return items.splice(i, 1)[0] || null;
      },
      list: function () { return items.slice(); },
    };
  }

  /**
   * Filter terminal tabs by query matching custom label, session label, harness, or cwd.
   */
  function filterTabs(rows, query) {
    var list = Array.isArray(rows) ? rows : [];
    var q = String(query || "").trim().toLowerCase();
    if (!q) return list.slice();
    return list.filter(function (row) {
      if (!row) return false;
      var hay = [row.customLabel, row.label, row.harness, row.cwd, row.id]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return hay.indexOf(q) >= 0;
    });
  }

  var api = {
    groupTabs: groupTabs,
    DEFAULT_CAP: DEFAULT_CAP,
    normalizePinnedOrder: normalizePinnedOrder,
    reorderIds: reorderIds,
    togglePinOrder: togglePinOrder,
    closeIdsFor: closeIdsFor,
    createClosedHistory: createClosedHistory,
    filterTabs: filterTabs,
  };
  // The page's real interface is the global (a classic <script> cannot export).
  // `module.exports` is offered too, for a CommonJS loader; the package is
  // "type": "module", so Node classifies this file as ESM and hands it a
  // DETACHED `module` — which is exactly why the global is set unconditionally
  // rather than in an else-branch the test would then never see.
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.TerminalStrip = api;
}(typeof window !== "undefined" ? window : globalThis));
