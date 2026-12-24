/* global window, document, navigator, localStorage, getComputedStyle, requestAnimationFrame, ResizeObserver, setTimeout, clearTimeout, setInterval, URLSearchParams, location, history */
/* aither://terminal -- the awsh layer's page (terminal.html). Talks only to
   window.aitherTerminal (terminal-preload.cjs); renders with the vendored xterm.js.

   ?dock=1 is the browser's bottom dock (browser-window.cjs ensureDock): the strip lists
   EVERY session the awsh daemon runs, wherever it was started, re-read every few seconds
   (terminal-dock-model.js); a click attaches and replays its stream from the start. */
(function () {
  "use strict";
  const api = window.aitherTerminal;
  const model = window.TerminalDockModel;
  const $ = (id) => document.getElementById(id);
  const query = new URLSearchParams(location.search);
  const DOCK = query.get("dock") === "1";
  // The dock and the full page are one origin: each remembers its own open tabs, pins, and names.
  const OPEN_KEY = DOCK ? "aither.terminal.dock.open" : "aither.terminal.open";
  const PIN_KEY = DOCK ? "aither.terminal.dock.pinned" : "aither.terminal.pinned";
  const NAME_KEY = DOCK ? "aither.terminal.dock.names" : "aither.terminal.names";
  const stripApi = window.TerminalStrip;
  /** id -> { term, fit, pane, info, seq, respawning, userClosed } -- the sessions this page has attached. */
  const tabs = new Map();
  /** Ordered tab ids (pinned first, drag-reorderable). */
  let tabOrder = [];
  /** Pinned tab ids (cannot be closed by swipe/middle-click or bulk close until unpinned). */
  let pinnedIds = new Set();
  /** id -> custom tab title (inline rename). */
  const customNames = new Map();
  /** Recently closed tabs stack for Ctrl+Shift+T & Tab Manager. */
  const closedHistory = stripApi && typeof stripApi.createClosedHistory === "function"
    ? stripApi.createClosedHistory(25)
    : { push: () => false, pop: () => null, popAt: () => null, list: () => [] };
  let active = null;
  let lastAutoRespawnAt = 0;
  const INTERACTIVE_HARNESSES = new Set(["terminal", "awsh", "aither-tui"]);
  /** Dock: the daemon's whole list, as last read, and whether it answered. */
  let known = [];
  let daemonUp = true;
  let dockOpen = false;
  let draggedTabId = null;
  let renamingTabId = null;
  let tabManagerVisible = false;
  let tmSelectedIdx = 0;
  let shownActiveTab = null;
  let tabGestures = null;

  if (DOCK) document.body.classList.add("dock");

  try {
    const savedPins = JSON.parse(localStorage.getItem(PIN_KEY) || "[]");
    if (Array.isArray(savedPins)) pinnedIds = new Set(savedPins.filter((x) => typeof x === "string"));
  } catch { /* private storage */ }
  try {
    const savedNames = JSON.parse(localStorage.getItem(NAME_KEY) || "{}");
    if (savedNames && typeof savedNames === "object") {
      for (const [k, v] of Object.entries(savedNames)) {
        if (typeof v === "string" && v.trim()) customNames.set(k, v.trim());
      }
    }
  } catch { /* private storage */ }

  function status(text) {
    $("status").textContent = text || "";
  }
  function syncOrder() {
    const liveIds = [...tabs.keys()];
    const kept = tabOrder.filter((id) => tabs.has(id));
    for (const id of liveIds) if (!kept.includes(id)) kept.push(id);
    tabOrder = stripApi && typeof stripApi.normalizePinnedOrder === "function"
      ? stripApi.normalizePinnedOrder(kept, pinnedIds)
      : kept;
  }
  function saveMeta() {
    try { localStorage.setItem(PIN_KEY, JSON.stringify([...pinnedIds])); } catch { /* private storage */ }
    try {
      const obj = {};
      for (const [k, v] of customNames) obj[k] = v;
      localStorage.setItem(NAME_KEY, JSON.stringify(obj));
    } catch { /* private storage */ }
  }
  function remember() {
    syncOrder();
    try { localStorage.setItem(OPEN_KEY, JSON.stringify(tabOrder)); } catch { /* private storage */ }
    saveMeta();
  }
  function remembered() {
    try { return JSON.parse(localStorage.getItem(OPEN_KEY) || "[]").filter((x) => typeof x === "string"); } catch { return []; }
  }
  function displayLabel(id, info) {
    return customNames.get(id) || (info && info.label) || (info && info.harness) || "Shell";
  }
  function activeCwd() {
    const cur = tabs.get(active);
    return (cur && cur.info && cur.info.cwd) || "";
  }

  function theme() {
    const css = getComputedStyle(document.documentElement);
    const v = (name, fallback) => (css.getPropertyValue(name) || "").trim() || fallback;
    return { background: "#0b0d12", foreground: v("--fg", "#e6e6e6"), cursor: v("--primary", "#7cd"),
      selectionBackground: "rgba(120,200,220,.3)" };
  }

  /** The strip's rows in visual order: attached tabs (in user/pinned order), plus mirrored daemon sessions in dock mode. */
  function stripRows() {
    syncOrder();
    if (!DOCK) {
      return tabOrder.map((id) => tabs.get(id) && tabs.get(id).info).filter(Boolean);
    }
    const byId = new Map(known.map((s) => [s.id, s]));
    for (const [id, t] of tabs) byId.set(id, t.info);
    const ordered = model.stripOrder([...byId.values()], tabs.keys());
    const ids = ordered.map((s) => s.id);
    const orderedIds = stripApi && typeof stripApi.normalizePinnedOrder === "function"
      ? stripApi.normalizePinnedOrder(
        tabOrder.filter((id) => byId.has(id)).concat(ids.filter((id) => !tabOrder.includes(id))),
        pinnedIds,
      )
      : ids;
    return orderedIds.map((id) => byId.get(id)).filter(Boolean);
  }

  function orderedVisibleIds() {
    return stripRows().map((r) => r.id);
  }

  function updateStripOverflow() {
    const strip = $("tabs");
    if (!strip) return;
    const over = strip.scrollWidth > strip.clientWidth + 1;
    const moreLeft = over && strip.scrollLeft > 1;
    const moreRight = over && strip.scrollLeft + strip.clientWidth < strip.scrollWidth - 1;
    strip.classList.toggle("more-left", moreLeft);
    strip.classList.toggle("more-right", moreRight);
    const leftBtn = $("strip-scroll-left");
    const rightBtn = $("strip-scroll-right");
    if (leftBtn) leftBtn.hidden = !moreLeft;
    if (rightBtn) rightBtn.hidden = !moreRight;
  }

  function keepTabInView(el) {
    if (!el) return;
    if (window.AitherTabGestures && typeof window.AitherTabGestures.scrollTabIntoView === "function") {
      window.AitherTabGestures.scrollTabIntoView(el);
      return;
    }
    try { el.scrollIntoView({ inline: "nearest", block: "nearest", behavior: "smooth" }); } catch { /* ignore */ }
  }

  function activateById(id) {
    const rows = stripRows();
    const info = rows.find((r) => r.id === id);
    if (!info) return;
    if (DOCK) void openInDock(info);
    else show(id);
  }

  function closeTabContextMenu() {
    const m = $("tab-ctx-menu");
    if (m) m.hidden = true;
  }

  function startRenameTab(id) {
    closeTabContextMenu();
    const rows = stripRows();
    const info = rows.find((r) => r.id === id);
    if (!info) return;
    renamingTabId = id;
    renderStrip();
  }

  function togglePinTab(id, forcePinned) {
    const ids = orderedVisibleIds();
    if (!stripApi || typeof stripApi.togglePinOrder !== "function") return;
    const next = stripApi.togglePinOrder(ids, id, pinnedIds, forcePinned);
    pinnedIds = new Set(next.pinned);
    tabOrder = next.ids.filter((tid) => tabs.has(tid));
    remember();
    renderStrip();
  }

  async function duplicateTab(id) {
    const rows = stripRows();
    const info = rows.find((r) => r.id === id);
    if (!info) return;
    const harness = info.harness || "terminal";
    const cwd = info.cwd || "";
    const target = info.target || "";
    const curName = customNames.get(id) || "";
    status("Duplicating " + displayLabel(id, info) + "\u2026");
    const r = await api.create({
      harness,
      cwd,
      target,
      title: curName ? `${curName} (copy)` : "",
      rows: 30,
      cols: 100,
    });
    if (!r || !r.ok || !r.session) return status((r && r.error) || "could not duplicate tab");
    status("");
    addTab(r.session, { afterId: id, customName: curName ? `${curName} (copy)` : "" });
    if (DOCK) void refresh();
  }

  async function reopenClosedTab(index = 0) {
    const entry = index > 0 ? closedHistory.popAt(index) : closedHistory.pop();
    if (!entry) {
      if (index === 0) await startDirect("terminal", activeCwd());
      return;
    }
    status("Reopening " + (entry.label || entry.harness) + "\u2026");
    const r = await api.create({
      harness: entry.harness || "terminal",
      cwd: entry.cwd || "",
      target: entry.target || "",
      title: entry.label || "",
      rows: 30,
      cols: 100,
    });
    if (!r || !r.ok || !r.session) return status((r && r.error) || "could not reopen tab");
    status("");
    addTab(r.session, { customName: entry.label || "" });
    if (DOCK) void refresh();
  }

  async function closeTabsBulk(kind, anchorId) {
    closeTabContextMenu();
    const ids = orderedVisibleIds();
    const toClose = stripApi && typeof stripApi.closeIdsFor === "function"
      ? stripApi.closeIdsFor(ids, kind, anchorId, pinnedIds)
      : [];
    const fallbackCwd = activeCwd();
    for (const tid of toClose) {
      await closeTab(tid);
    }
    if (kind === "all" && !DOCK && tabs.size === 0) {
      await startDirect("terminal", fallbackCwd);
    }
    if (tabManagerVisible) renderTabManager();
  }

  function openTabContextMenu(id, x, y) {
    const menu = $("tab-ctx-menu");
    if (!menu) return;
    $("menu").hidden = true;
    closeTabManager();
    const rows = stripRows();
    const info = rows.find((r) => r.id === id);
    if (!info) return;
    const ids = rows.map((r) => r.id);
    const isPinned = pinnedIds.has(id);
    const leftCount = stripApi ? stripApi.closeIdsFor(ids, "left", id, pinnedIds).length : 0;
    const rightCount = stripApi ? stripApi.closeIdsFor(ids, "right", id, pinnedIds).length : 0;
    const otherCount = stripApi ? stripApi.closeIdsFor(ids, "others", id, pinnedIds).length : 0;
    const allCount = stripApi ? stripApi.closeIdsFor(ids, "all", id, pinnedIds).length : 0;
    const closedCount = closedHistory.list().length;

    menu.textContent = "";
    const addBtn = (label, { enabled = true, kbd = "", onclick }) => {
      const b = document.createElement("button");
      b.type = "button";
      b.disabled = !enabled;
      const span = document.createElement("span");
      span.textContent = label;
      b.append(span);
      if (kbd) {
        const k = document.createElement("span");
        k.className = "kbd";
        k.textContent = kbd;
        b.append(k);
      }
      b.onclick = () => {
        closeTabContextMenu();
        if (enabled && typeof onclick === "function") void onclick();
      };
      menu.append(b);
    };
    const addSep = () => {
      const s = document.createElement("div");
      s.className = "sep";
      menu.append(s);
    };

    if (id !== active) addBtn("Activate tab", { onclick: () => activateById(id) });
    addBtn("Rename tab…", { onclick: () => startRenameTab(id) });
    addBtn("Duplicate tab", { onclick: () => duplicateTab(id) });
    addBtn(isPinned ? "Unpin tab" : "Pin tab", { onclick: () => togglePinTab(id) });
    addSep();
    addBtn("Close tab", { enabled: !isPinned, kbd: "Ctrl+W", onclick: () => closeTab(id) });
    addBtn("Close tabs to the left", { enabled: leftCount > 0, onclick: () => closeTabsBulk("left", id) });
    addBtn("Close tabs to the right", { enabled: rightCount > 0, onclick: () => closeTabsBulk("right", id) });
    addBtn("Close other tabs", { enabled: otherCount > 0, onclick: () => closeTabsBulk("others", id) });
    addBtn("Close all tabs", { enabled: allCount > 0, onclick: () => closeTabsBulk("all", id) });
    addSep();
    addBtn("Reopen last closed tab", { enabled: closedCount > 0, kbd: "Ctrl+Shift+T", onclick: () => reopenClosedTab(0) });

    menu.hidden = false;
    const mw = menu.offsetWidth || 220;
    const mh = menu.offsetHeight || 290;
    const left = Math.max(6, Math.min(x, window.innerWidth - mw - 6));
    const top = Math.max(6, Math.min(y, window.innerHeight - mh - 6));
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
  }

  function setTabManager(open) {
    const want = Boolean(open);
    if (want) {
      $("menu").hidden = true;
      closeTabContextMenu();
    }
    tabManagerVisible = want;
    const panel = $("tabmanager");
    if (panel) panel.hidden = !want;
    const btn = $("tabsall");
    if (btn) btn.setAttribute("aria-expanded", String(want));
    if (want) {
      const search = $("tm-search");
      if (search) search.value = "";
      tmSelectedIdx = 0;
      renderTabManager();
      requestAnimationFrame(() => { if (search) search.focus(); });
    }
  }

  function closeTabManager() {
    if (tabManagerVisible) setTabManager(false);
  }

  function updateTmSelection(rows) {
    rows.forEach((r, i) => r.classList.toggle("sel", i === tmSelectedIdx));
    if (rows[tmSelectedIdx] && typeof rows[tmSelectedIdx].scrollIntoView === "function") {
      rows[tmSelectedIdx].scrollIntoView({ block: "nearest" });
    }
  }

  function renderTabManager() {
    if (!tabManagerVisible) return;
    const list = $("tm-list");
    if (!list) return;
    list.textContent = "";
    const q = (($("tm-search") && $("tm-search").value) || "").trim();
    const rawRows = stripRows().map((info) => ({
      ...info,
      customLabel: customNames.get(info.id) || "",
      pinned: pinnedIds.has(info.id),
      active: info.id === active,
    }));
    const openRows = stripApi && typeof stripApi.filterTabs === "function"
      ? stripApi.filterTabs(rawRows, q)
      : rawRows;
    const closedAll = closedHistory.list();
    const closedRows = closedAll
      .map((item, idx) => ({ ...item, idx }))
      .filter((item) => !q || `${item.label} ${item.harness} ${item.cwd}`.toLowerCase().includes(q.toLowerCase()));

    const allIds = rawRows.map((r) => r.id);
    const othersCount = stripApi ? stripApi.closeIdsFor(allIds, "others", active, pinnedIds).length : 0;
    const allClosable = stripApi ? stripApi.closeIdsFor(allIds, "all", active, pinnedIds).length : 0;
    if ($("tm-reopen")) $("tm-reopen").disabled = closedAll.length === 0;
    if ($("tm-close-others")) $("tm-close-others").disabled = othersCount === 0;
    if ($("tm-close-all")) $("tm-close-all").disabled = allClosable === 0;

    const addSec = (text) => {
      const h = document.createElement("div");
      h.className = "tm-sec";
      h.textContent = text;
      list.append(h);
    };

    addSec(`Open tabs (${openRows.length})`);
    if (!openRows.length) {
      const empty = document.createElement("div");
      empty.className = "tm-empty";
      empty.textContent = q ? "No matching terminal tabs." : "No open terminal tabs.";
      list.append(empty);
    }
    for (const rowInfo of openRows) {
      const row = document.createElement("div");
      row.className = "tm-row" + (rowInfo.active ? " active" : "") + (rowInfo.state === "exited" ? " exited" : "");
      row.setAttribute("role", "button");
      row.tabIndex = 0;
      const dot = document.createElement("span");
      dot.className = "tm-dot";
      const main = document.createElement("div");
      main.className = "tm-main";
      const title = document.createElement("div");
      title.className = "tm-title";
      title.textContent = (rowInfo.pinned ? "📌 " : "") + (rowInfo.customLabel || rowInfo.label || rowInfo.harness || "Shell");
      const sub = document.createElement("div");
      sub.className = "tm-sub";
      sub.textContent = [rowInfo.harness, rowInfo.cwd].filter(Boolean).join(" · ") || rowInfo.id;
      main.append(title, sub);
      row.append(dot, main);

      const pinBtn = document.createElement("button");
      pinBtn.className = "tm-btn";
      pinBtn.type = "button";
      pinBtn.textContent = rowInfo.pinned ? "✕📌" : "📌";
      pinBtn.title = rowInfo.pinned ? "Unpin tab" : "Pin tab";
      pinBtn.onclick = (ev) => { ev.stopPropagation(); togglePinTab(rowInfo.id); renderTabManager(); };
      row.append(pinBtn);

      if (!rowInfo.pinned) {
        const closeBtn = document.createElement("button");
        closeBtn.className = "tm-btn";
        closeBtn.type = "button";
        closeBtn.textContent = "×";
        closeBtn.title = "Close tab";
        closeBtn.onclick = (ev) => { ev.stopPropagation(); void closeTab(rowInfo.id).then(() => renderTabManager()); };
        row.append(closeBtn);
      }
      row.onclick = () => { activateById(rowInfo.id); closeTabManager(); };
      list.append(row);
    }

    if (closedRows.length) {
      addSec(`Recently closed (${closedRows.length})`);
      for (const item of closedRows) {
        const row = document.createElement("div");
        row.className = "tm-row closed";
        row.setAttribute("role", "button");
        row.tabIndex = 0;
        const dot = document.createElement("span");
        dot.className = "tm-dot";
        const main = document.createElement("div");
        main.className = "tm-main";
        const title = document.createElement("div");
        title.className = "tm-title";
        title.textContent = item.label || item.harness || "Shell";
        const sub = document.createElement("div");
        sub.className = "tm-sub";
        sub.textContent = [item.harness, item.cwd].filter(Boolean).join(" · ");
        main.append(title, sub);
        const icon = document.createElement("span");
        icon.className = "tm-btn";
        icon.textContent = "↻";
        row.append(dot, main, icon);
        row.onclick = () => { closeTabManager(); void reopenClosedTab(item.idx); };
        list.append(row);
      }
    }

    const rendered = Array.from(list.querySelectorAll(".tm-row"));
    if (tmSelectedIdx >= rendered.length) tmSelectedIdx = Math.max(0, rendered.length - 1);
    updateTmSelection(rendered);
  }

  function renderStrip() {
    const strip = $("tabs");
    if (!strip) return;
    for (const el of Array.from(strip.querySelectorAll(".tab"))) el.remove();
    const rows = stripRows();
    const countEl = $("tabsall-count");
    if (countEl) countEl.textContent = String(rows.length);

    for (const info of rows) {
      const id = info.id;
      const attached = tabs.has(id);
      const isPinned = pinnedIds.has(id);
      const shownTitle = displayLabel(id, info);
      const el = document.createElement("div");
      el.className = "tab" + (id === active && (dockOpen || !DOCK) ? " active" : "")
        + (info.state === "exited" ? " exited" : "") + (attached ? "" : " mirror")
        + (isPinned ? " pinned" : "");
      el.dataset.id = id;
      el.setAttribute("role", "tab");
      el.setAttribute("aria-selected", String(id === active && (dockOpen || !DOCK)));
      el.title = `${shownTitle} (${info.harness || "terminal"})`
        + (info.cwd ? " in " + info.cwd : "")
        + (attached ? "" : " -- click to attach");

      const dot = document.createElement("span");
      dot.className = "dot";
      el.append(dot);

      if (isPinned) {
        const pinIc = document.createElement("span");
        pinIc.className = "pin-ic";
        pinIc.textContent = "📌";
        pinIc.setAttribute("aria-hidden", "true");
        el.append(pinIc);
      }

      if (renamingTabId === id) {
        const inp = document.createElement("input");
        inp.className = "rename-input";
        inp.type = "text";
        inp.value = shownTitle;
        inp.maxLength = 60;
        let finished = false;
        const commit = (save) => {
          if (finished) return;
          finished = true;
          renamingTabId = null;
          if (save) {
            const val = inp.value.trim();
            if (val && val !== info.label) customNames.set(id, val);
            else customNames.delete(id);
            saveMeta();
          }
          renderStrip();
          const cur = tabs.get(active);
          if (cur) requestAnimationFrame(() => cur.term.focus());
        };
        inp.onclick = (e) => e.stopPropagation();
        inp.onkeydown = (e) => {
          e.stopPropagation();
          if (e.key === "Enter") { e.preventDefault(); commit(true); }
          else if (e.key === "Escape") { e.preventDefault(); commit(false); }
        };
        inp.onblur = () => commit(true);
        el.append(inp);
        requestAnimationFrame(() => { inp.focus(); inp.select(); });
      } else {
        const label = document.createElement("span");
        label.className = "t";
        label.textContent = shownTitle;
        el.append(label);
      }

      if (!isPinned) {
        const x = document.createElement("button");
        x.className = "x";
        x.textContent = "×";
        x.title = info.state === "exited" ? "Close the tab" : "End the session and close the tab";
        x.onclick = (e) => { e.stopPropagation(); void closeTab(id); };
        el.append(x);
      }

      el.onclick = () => {
        if (renamingTabId === id) return;
        return DOCK ? openInDock(info) : show(id);
      };
      el.oncontextmenu = (e) => {
        e.preventDefault();
        e.stopPropagation();
        openTabContextMenu(id, e.clientX, e.clientY);
      };

      // Drag-and-drop tab reordering directly on the strip.
      el.draggable = renamingTabId !== id;
      el.addEventListener("dragstart", (ev) => {
        draggedTabId = id;
        if (ev.dataTransfer) {
          ev.dataTransfer.setData("text/plain", id);
          ev.dataTransfer.effectAllowed = "move";
        }
      });
      el.addEventListener("dragover", (ev) => {
        if (!draggedTabId || draggedTabId === id) return;
        ev.preventDefault();
        if (ev.dataTransfer) ev.dataTransfer.dropEffect = "move";
        const rect = el.getBoundingClientRect();
        const after = ev.clientX >= rect.left + rect.width / 2;
        el.classList.toggle("drop-before", !after);
        el.classList.toggle("drop-after", after);
      });
      el.addEventListener("dragleave", () => {
        el.classList.remove("drop-before", "drop-after");
      });
      el.addEventListener("drop", (ev) => {
        if (!draggedTabId || draggedTabId === id) return;
        ev.preventDefault();
        const dragged = draggedTabId;
        const rect = el.getBoundingClientRect();
        const pos = ev.clientX >= rect.left + rect.width / 2 ? "after" : "before";
        el.classList.remove("drop-before", "drop-after");
        draggedTabId = null;
        if (stripApi && typeof stripApi.reorderIds === "function") {
          const nextIds = stripApi.reorderIds(orderedVisibleIds(), dragged, id, pos, pinnedIds);
          tabOrder = nextIds.filter((tid) => tabs.has(tid));
          remember();
          renderStrip();
        }
      });
      el.addEventListener("dragend", () => {
        draggedTabId = null;
        for (const n of Array.from(strip.querySelectorAll(".tab.drop-before, .tab.drop-after"))) {
          n.classList.remove("drop-before", "drop-after");
        }
      });

      strip.append(el);
    }

    const activeEl = strip.querySelector(".tab.active");
    const activeId = activeEl ? activeEl.dataset.id : null;
    if (activeEl && activeId !== shownActiveTab) keepTabInView(activeEl);
    shownActiveTab = activeId;
    updateStripOverflow();
    if (tabGestures) tabGestures.syncArmedDom();
    if (tabManagerVisible) renderTabManager();

    $("empty").hidden = tabs.size > 0;
    if (DOCK) {
      $("summary").textContent = model.summary(known, { daemonUp });
      $("dock-pop").disabled = !active;
      $("dock-detach").disabled = !active;
    }
  }

  function fitTab(t) {
    try {
      t.fit.fit();
      void api.resize(t.info.id, t.term.rows, t.term.cols);
    } catch { /* a hidden pane has no size yet */ }
  }

  function updateReconnectBar() {
    const bar = $("reconnect-bar");
    if (!bar) return;
    const t = tabs.get(active);
    const showBar = Boolean(!DOCK && t && t.info && t.info.state === "exited");
    bar.hidden = !showBar;
    if (showBar) {
      const msg = $("reconnect-msg");
      if (msg) {
        msg.textContent = `${t.info.label || "Shell"} disconnected — press Enter or click Reconnect for a fresh live shell.`;
      }
    }
  }

  function show(id) {
    active = id;
    for (const [tid, t] of tabs) t.pane.hidden = tid !== id;
    renderStrip();
    updateReconnectBar();
    const t = tabs.get(id);
    if (t) {
      if (!DOCK) {
        const lbl = (t.info && t.info.label) ? String(t.info.label).trim() : "";
        document.title = lbl && !/^aithershell/i.test(lbl) ? `AitherShell — ${lbl}` : "AitherShell";
      }
      requestAnimationFrame(() => { fitTab(t); t.term.focus(); });
    }
  }

  async function respawnTab(oldId, { reason = "reconnecting fresh shell" } = {}) {
    const t = tabs.get(oldId);
    if (!t || t.respawning) return false;
    t.respawning = true;
    const harness = (t.info && t.info.harness && INTERACTIVE_HARNESSES.has(t.info.harness))
      ? t.info.harness
      : "terminal";
    const cwd = (t.info && t.info.cwd) || "";
    const why = reason ? ` (${reason})` : "";
    status(`Reconnecting ${harness}${why}\u2026`);
    const r = await api.create({ harness, cwd, rows: (t.term && t.term.rows) || 30, cols: (t.term && t.term.cols) || 100 });
    t.respawning = false;
    if (!r || !r.ok || !r.session) {
      status((r && r.error) || "could not reconnect shell");
      updateReconnectBar();
      return false;
    }
    status("");
    const wasActive = active === oldId;
    await detachTab(oldId);
    addTab(r.session);
    if (wasActive) show(r.session.id);
    if (DOCK) void refresh();
    return true;
  }

  function markTabDead(id, { reason = "", autoRespawn = false } = {}) {
    const t = tabs.get(id);
    if (!t) return;
    const alreadyExited = t.info.state === "exited";
    t.info.state = "exited";
    renderStrip();
    updateReconnectBar();
    if (!alreadyExited) {
      const note = reason ? ` (${reason})` : "";
      t.term.write(`\r\n\x1b[33m[AitherShell] Session disconnected${note}.\x1b[0m\r\n`);
    }
    const now = Date.now();
    const canAuto = autoRespawn && !DOCK && !t.userClosed && INTERACTIVE_HARNESSES.has(t.info.harness || "terminal")
      && (now - lastAutoRespawnAt) >= 4000;
    if (canAuto) {
      lastAutoRespawnAt = now;
      t.term.write("\x1b[2m[AitherShell] Starting a fresh live shell…\x1b[0m\r\n");
      void respawnTab(id, { reason });
    }
  }

  function isNonPtySession(info) {
    if (model && typeof model.isNonPtySession === "function") return model.isNonPtySession(info);
    if (!info) return false;
    const tr = String(info.transport || "").toLowerCase();
    if (tr === "http-stream") return true;
    const h = String(info.harness || "").toLowerCase();
    return h === "awdk" || h === "aither" || h === "group";
  }

  function isBackgroundSession(info) {
    if (model && typeof model.isBackgroundSession === "function") return model.isBackgroundSession(info);
    if (!info) return false;
    if (String(info.owner || "").toLowerCase() === "awrise") return true;
    return /^(?:\[awrise:|fix wake:|triage wake:)/i.test(String(info.label || info.title || "").trim());
  }

  function addTab(info, { afterId = null, customName = "" } = {}) {
    if (tabs.has(info.id)) return show(info.id);
    const pane = document.createElement("div");
    pane.className = "pane";
    pane.hidden = true;
    $("panes").appendChild(pane);
    const nonPty = isNonPtySession(info);
    const term = new window.Terminal({ fontFamily: "JetBrains Mono, Cascadia Mono, Fira Code, Consolas, monospace", fontSize: 15,
      cursorBlink: true, scrollback: 10000, allowProposedApi: false, convertEol: nonPty, theme: theme() });
    const fit = new window.FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open(pane);
    const t = { term, fit, pane, info: { ...info }, seq: 0, respawning: false, userClosed: false,
      nonPty, lineBuf: "", wroteDelta: false };
    tabs.set(info.id, t);
    if (customName && String(customName).trim()) customNames.set(info.id, String(customName).trim());
    syncOrder();
    if (afterId && tabOrder.includes(afterId)) {
      const idx = tabOrder.indexOf(info.id);
      if (idx >= 0) tabOrder.splice(idx, 1);
      const afterIdx = tabOrder.indexOf(afterId);
      tabOrder.splice(afterIdx + 1, 0, info.id);
      syncOrder();
    }
    // Ensure clicking anywhere inside the terminal pane immediately grabs keyboard focus (XWayland + Wayland).
    pane.addEventListener("mousedown", () => {
      if (active === info.id) term.focus();
    });
    // Let tab-management & zoom shortcuts bubble cleanly and support standard Linux Ctrl+Shift+C / Ctrl+Shift+V.
    term.attachCustomKeyEventHandler((e) => {
      if (e.type !== "keydown") return true;
      const k = (e.key || "").toLowerCase();
      const c = e.code || "";
      if ((e.ctrlKey || e.metaKey) && !e.altKey) {
        if (k === "=" || k === "+" || k === "-" || k === "_" || k === "0"
          || c === "Equal" || c === "Minus" || c === "Digit0" || c === "NumpadAdd" || c === "NumpadSubtract" || c === "Numpad0") {
          return false;
        }
        if (e.key === "Tab") return false;
        if (!e.shiftKey && (k === "t" || k === "w" || /^[1-9]$/.test(e.key || ""))) return false;
        if (e.shiftKey && (k === "t" || k === "a" || k === "w")) return false;
      }
      if (e.ctrlKey && e.shiftKey && k === "c") {
        const sel = term.getSelection();
        if (sel && navigator.clipboard && navigator.clipboard.writeText) {
          void navigator.clipboard.writeText(sel).catch(() => {});
          return false;
        }
      }
      if (e.ctrlKey && e.shiftKey && k === "v") {
        if (navigator.clipboard && navigator.clipboard.readText) {
          void navigator.clipboard.readText().then((txt) => {
            if (txt && t.info.state !== "exited") void api.input(info.id, txt);
          }).catch(() => {});
          return false;
        }
      }
      return true;
    });
    term.onData((data) => {
      if (t.info.state === "exited") {
        if (data === "\r" || data === "\n") void respawnTab(info.id, { reason: "user requested reconnect" });
        return;
      }
      if (t.nonPty) {
        if (data === "\u0003") {
          t.lineBuf = "";
          t.term.write("^C\r\n");
          void api.interrupt(info.id).then((r) => {
            if (r && !r.ok && r.error) status(String(r.error));
          });
          return;
        }
        // Non-PTY agent relay sessions expect complete turns, not raw keystrokes or ANSI escapes.
        if (data.startsWith("\u001b")) return;
        for (const ch of data) {
          const code = ch.charCodeAt(0);
          if (ch === "\r" || ch === "\n") {
            const line = t.lineBuf.trim();
            t.lineBuf = "";
            t.term.write("\r\n");
            if (line) {
              void api.input(info.id, line).then((r) => {
                if (!r || r.ok) return;
                const err = String(r.error || "");
                status(err);
                if (r.status === 404 || /not found|no such session|exited|closed|gone/i.test(err)) {
                  markTabDead(info.id, { reason: "awsh daemon restarted", autoRespawn: false });
                }
              });
            }
          } else if (code === 127 || code === 8) {
            if (t.lineBuf.length > 0) {
              t.lineBuf = t.lineBuf.slice(0, -1);
              t.term.write("\b \b");
            }
          } else if (code >= 32) {
            t.lineBuf += ch;
            t.term.write(ch);
          }
        }
        return;
      }
      void api.input(info.id, data).then((r) => {
        if (!r || r.ok) return;
        const err = String(r.error || "");
        status(err);
        if (r.status === 404 || /not found|no such session|exited|closed|gone/i.test(err)) {
          markTabDead(info.id, { reason: "awsh daemon restarted", autoRespawn: true });
        }
      });
    });
    // since=0: the daemon replays the session's stream, so an attach shows its scrollback.
    void api.attach(info.id, 0);
    remember();
    show(info.id);
  }

  /** Stop showing a session here; it keeps running (and stays in the dock's strip). */
  async function detachTab(id) {
    const t = tabs.get(id);
    if (!t) return;
    const prevIdx = tabOrder.indexOf(id);
    await api.detach(id);
    t.term.dispose();
    t.pane.remove();
    tabs.delete(id);
    pinnedIds.delete(id);
    customNames.delete(id);
    tabOrder = tabOrder.filter((x) => x !== id);
    remember();
    if (active === id) {
      const next = tabOrder[Math.min(Math.max(0, prevIdx), tabOrder.length - 1)] || [...tabs.keys()].pop();
      if (next) show(next); else { active = null; renderStrip(); updateReconnectBar(); }
    } else renderStrip();
  }

  async function closeTab(id) {
    if (pinnedIds.has(id)) {
      status("Pinned tab — right-click to unpin before closing");
      return;
    }
    const t = tabs.get(id);
    const info = t ? t.info : known.find((s) => s.id === id);
    if (!info) return;
    closedHistory.push({
      harness: info.harness || "terminal",
      cwd: info.cwd || "",
      label: displayLabel(id, info),
      target: info.target || "",
    });
    if (t) t.userClosed = true;
    if (info.state !== "exited") await api.close(id);
    if (t) await detachTab(id);
    if (DOCK) { known = known.filter((s) => s.id !== id); renderStrip(); void refresh(); }
  }

  async function reconcileLiveSessions({ ensureLive = false } = {}) {
    if (DOCK) return;
    const l = await api.list();
    if (!l || !l.ok) return;
    const byId = new Map((l.sessions || []).map((s) => [s.id, s]));
    for (const [id, t] of [...tabs.entries()]) {
      const live = byId.get(id);
      if (!live) {
        markTabDead(id, { reason: "awsh daemon restarted", autoRespawn: id === active });
      } else if (live.state === "exited" && t.info.state !== "exited") {
        markTabDead(id, { reason: "session exited", autoRespawn: false });
      }
    }
    if (ensureLive) {
      const cur = tabs.get(active);
      if (!cur) {
        await startDirect("terminal", "");
      } else if (cur.info.state === "exited") {
        await respawnTab(active, { reason: "reopened dead window" });
      } else {
        requestAnimationFrame(() => { fitTab(cur); cur.term.focus(); });
      }
    }
  }

  api.onEvent((id, payload) => {
    const t = tabs.get(id);
    if (!t || !payload) return;
    if (payload.type === "end") {
      if (t.info.state !== "exited") {
        if (payload.error) status(`${t.info.label}: ${payload.error}`);
        // Confirm with :8362 whether the session disappeared (e.g. daemon restart) and recover automatically.
        void api.list().then((l) => {
          if (!l || !l.ok) {
            markTabDead(id, { reason: "awsh daemon unreachable", autoRespawn: false });
            return;
          }
          const found = (l.sessions || []).find((s) => s.id === id);
          if (!found) {
            markTabDead(id, { reason: "awsh daemon restarted", autoRespawn: id === active });
          } else if (found.state === "exited") {
            markTabDead(id, { reason: "session exited", autoRespawn: false });
          }
        });
      }
      return;
    }
    const ev = payload.event || {};
    if (Number(ev.seq) <= t.seq) return; // a re-attach replays; write each event once
    t.seq = Number(ev.seq) || t.seq;
    if (ev.kind === "text.delta" && ev.text) {
      t.wroteDelta = true;
      t.term.write(ev.text);
    } else if (ev.kind === "turn.started" && t.nonPty && t.wroteDelta) {
      t.term.write("\r\n");
      t.wroteDelta = false;
    } else if (ev.kind === "turn.completed" && t.nonPty && t.wroteDelta) {
      t.term.write("\r\n");
      t.wroteDelta = false;
    } else if (ev.kind === "session.exited") {
      t.info.state = "exited";
      const code = ev.data && ev.data.exit_code != null ? ev.data.exit_code : "";
      t.term.write(`\r\n\x1b[2m[session ended${code !== "" ? `, exit ${code}` : ""}]\x1b[0m\r\n`);
      renderStrip();
      updateReconnectBar();
    } else if (ev.kind === "session.error" && ev.text) {
      t.term.write(`\r\n\x1b[31m${ev.text}\x1b[0m\r\n`);
    }
  });

  // ── The dock: open on demand, mirror the daemon's list ─────────────────────────────
  function setDockOpen(open) {
    dockOpen = Boolean(open);
    document.body.classList.toggle("open", dockOpen);
    $("dock-toggle").textContent = dockOpen ? "\u25BE" : "\u25B4";
    $("dock-toggle").title = dockOpen ? "Close the terminal dock (Ctrl+`)" : "Open the terminal dock (Ctrl+`)";
    renderStrip();
    const t = tabs.get(active);
    if (dockOpen && t) requestAnimationFrame(() => { fitTab(t); t.term.focus(); });
  }

  async function openInDock(info) {
    if (!dockOpen) await api.dock("open");
    addTab(info);
  }

  async function refresh() {
    const l = await api.list();
    daemonUp = Boolean(l && l.ok);
    if (!daemonUp) return renderStrip();
    const next = l.sessions || [];
    const diff = model.diffSessions(known, next);
    known = next;
    // A session that ended elsewhere (the CLI, another window) ends here too.
    for (const s of next) {
      const t = tabs.get(s.id);
      if (t && s.state === "exited") t.info.state = "exited";
    }
    if (!diff.same) renderStrip();
    else $("summary").textContent = model.summary(known, { daemonUp });
  }

  // The "+ New" menu: start a harness (optionally in a folder), attach a running session,
  // or resume a Claude Code tab the daemon discovered elsewhere.
  async function openMenu() {
    const menu = $("menu");
    if (!menu.hidden) { menu.hidden = true; return; }
    if (DOCK && !dockOpen) await api.dock("open");
    menu.textContent = "";
    const head = (text) => { const h = document.createElement("div"); h.className = "h"; h.textContent = text; menu.append(h); };
    const item = (text, sub, onclick) => {
      const b = document.createElement("button");
      b.textContent = text;
      if (sub) {
        const s = document.createElement("span");
        s.className = "sub";
        s.textContent = sub;
        b.append(s);
      }
      b.onclick = () => { menu.hidden = true; void onclick(); };
      menu.append(b);
    };
    const cwd = document.createElement("input");
    const isWin = /Win/i.test(navigator.platform || navigator.userAgent || "");
    cwd.placeholder = isWin ? "Folder (optional), e.g. C:\\Projects\\my-app" : "Folder (optional), e.g. ~/dev/my-app";
    cwd.spellcheck = false;
    head("Start");
    menu.append(cwd);
    const [h, l, x, n] = await Promise.all([api.harnesses(), api.list(), api.external(),
      api.nodes ? api.nodes() : null]);
    if (!h || !h.ok) {
      head(h && h.error ? h.error : "The awsh daemon did not answer.");
    } else {
      // Collapse redundant Aither shell aliases (aither-tui, aither, awdk) behind the
      // single canonical Aither Shell (awsh) entry so the Start menu stays crisp.
      const hasAwsh = h.harnesses.some((x) => x.id === "awsh");
      const redundantAitherIds = new Set(["aither-tui", "aither", "awdk"]);
      const primary = [];
      const extraAither = [];
      for (const harness of h.harnesses) {
        if (hasAwsh && redundantAitherIds.has(harness.id)) extraAither.push(harness);
        else primary.push(harness);
      }
      const addHarnessItem = (harness) => {
        item(harness.label, "", async () => {
          status("Starting " + harness.label + "…");
          const r = await api.create({ harness: harness.id, cwd: cwd.value.trim(), rows: 30, cols: 100 });
          if (!r || !r.ok) return status((r && r.error) || "could not start");
          status("");
          addTab(r.session);
          if (DOCK) void refresh();
        });
      };
      for (const harness of primary) addHarnessItem(harness);
      if (extraAither.length) {
        const moreBtn = document.createElement("button");
        moreBtn.textContent = `More Aither modes (${extraAither.length})…`;
        moreBtn.style.color = "var(--muted)";
        moreBtn.style.fontSize = "11px";
        moreBtn.onclick = () => {
          moreBtn.remove();
          for (const harness of extraAither) addHarnessItem(harness);
        };
        menu.append(moreBtn);
      }
    }
    // A shell on another machine: the daemon lists your ssh_config aliases and the
    // tailnet peers online now; ssh does the rest inside the tab (keys, host-key prompts).
    const nodes = n && n.ok ? n.nodes : [];
    if (nodes.length) {
      head("Nodes");
      for (const node of nodes.slice(0, 16)) {
        const where = (node.user ? node.user + "@" : "") + (node.host || node.target)
          + (node.port ? ":" + node.port : "");
        const state = node.online === true ? "online" : node.online === false ? "offline" : "";
        item(node.name, [state, node.os, where].filter(Boolean).join(" · "), async () => {
          status("Connecting to " + node.name + "…");
          const r = await api.create({ harness: "node", target: node.target, title: node.name, rows: 30, cols: 100 });
          if (!r || !r.ok) return status((r && r.error) || "could not connect");
          status("");
          addTab(r.session);
          if (DOCK) void refresh();
        });
      }
    }
    const sessions = l && l.ok ? l.sessions : [];
    const running = sessions.filter((s) => s.state !== "exited" && !tabs.has(s.id));
    if (running.length) {
      head("Running sessions");
      for (const s of running.slice(0, 12)) item(s.label, s.harness + (s.cwd ? " · " + s.cwd : ""), () => addTab(s));
    }
    // A Claude Code tab running in Windows Terminal or an IDE: its pty is not the
    // daemon's, so it cannot be mirrored -- only resumed as a new daemon session.
    const resumable = x && x.ok ? model.resumeChoices(x.sessions, sessions) : [];
    if (resumable.length) {
      head("Claude Code tabs elsewhere");
      for (const s of resumable) {
        item("Resume " + s.label, (s.status ? s.status + " · " : "") + s.cwd, async () => {
          status("Resuming " + s.label + "…");
          const r = await api.resume(s.id, s.cwd);
          if (!r || !r.ok) return status((r && r.error) || "could not resume");
          status("");
          addTab(r.session);
          if (DOCK) void refresh();
        });
      }
    }
    menu.hidden = false;
    cwd.focus();
  }
  /** The empty pane is a START screen, not prose: one next action, three doors.
   *  Each door starts a real session through the same api.create the + New menu
   *  uses — nothing here is a placeholder. */
  function doorHarness(pattern) {
    const h = api.harnesses();
    return h.then((r) => {
      const list = (r && r.ok && r.harnesses) || [];
      return list.find((x) => pattern.test(`${x.id} ${x.label}`)) || list[0] || null;
    });
  }

  async function openDoor(kind) {
    if (kind === "resume") {
      const l = await api.list();
      const running = ((l && l.ok && l.sessions) || [])
        .filter((s) => s.state !== "exited" && !tabs.has(s.id) && !isBackgroundSession(s));
      if (!running.length) return status("Nothing to resume — Open a shell starts one.");
      const pick = (model && typeof model.pickAutostartSession === "function" && model.pickAutostartSession(running))
        || running[0];
      if (typeof api.resume === "function" && pick.harness === "claude") {
        const r = await api.resume(pick.id, pick.cwd || "");
        if (r && r.ok) { addTab(r.session); if (DOCK) void refresh(); return; }
      }
      addTab(pick);
      return;
    }
    const pattern = kind === "routine" ? /routine|awrise|agent|awsh/i : /shell|bash|pwsh|powershell|sh\b/i;
    const harness = await doorHarness(pattern);
    if (!harness) return status("The awsh daemon did not answer — + New has the full list.");
    status(`Starting ${harness.label}…`);
    const r = await api.create({
      harness: harness.id,
      cwd: "",
      title: kind === "routine" ? "Run a routine" : "Shell",
      rows: 30,
      cols: 100,
    });
    if (!r || !r.ok) return status((r && r.error) || "could not start");
    status("");
    addTab(r.session);
    if (DOCK) void refresh();
  }

  $("empty").addEventListener("click", (event) => {
    const target = event.target;
    const button = target && target.closest ? target.closest("[data-home]") : null;
    if (!button) return;
    void openDoor(button.getAttribute("data-home"));
  });

  function runTabShortcut(action, arg) {
    const ids = orderedVisibleIds();
    if (action === "tab-search") {
      setTabManager(!tabManagerVisible);
      return true;
    }
    if (action === "new-tab") {
      void startDirect("terminal", activeCwd());
      return true;
    }
    if (action === "close-tab") {
      if (active) void closeTab(active);
      return true;
    }
    if (action === "reopen-closed") {
      void reopenClosedTab(0);
      return true;
    }
    if (action === "next-tab" || action === "prev-tab") {
      if (ids.length > 1) {
        const idx = ids.indexOf(active);
        const step = action === "next-tab" ? 1 : -1;
        const next = idx < 0 ? ids[0] : ids[(idx + step + ids.length) % ids.length];
        activateById(next);
      }
      return true;
    }
    if (action === "tab-index") {
      const n = Number(arg);
      if (ids.length && Number.isFinite(n) && n >= 1) {
        const pick = n === 9 ? ids[ids.length - 1] : ids[n - 1];
        if (pick) activateById(pick);
      }
      return true;
    }
    return false;
  }

  function visibleTerminalLines(term) {
    if (!term || !term.buffer || !term.buffer.active) return [];
    const buf = term.buffer.active;
    const base = Number(buf.viewportY != null ? buf.viewportY : buf.baseY) || 0;
    const rows = Number(term.rows) || 30;
    const lines = [];
    for (let y = base; y < base + rows; y += 1) {
      const line = typeof buf.getLine === "function" ? buf.getLine(y) : null;
      if (line && typeof line.translateToString === "function") {
        lines.push(line.translateToString(true));
      }
    }
    return lines;
  }

  function hasActiveInnerTabBar() {
    const cur = active ? tabs.get(active) : null;
    if (!cur || !cur.term || !window.AitherTabGestures) return false;
    if (typeof window.AitherTabGestures.detectInnerTuiTabBar !== "function") return false;
    return window.AitherTabGestures.detectInnerTuiTabBar(visibleTerminalLines(cur.term));
  }

  function cycleInnerTuiTab(dir) {
    if (!active || typeof api.write !== "function") return false;
    // Standard VT100 Ctrl+PageDown (\x1b[6;5~) / Ctrl+PageUp (\x1b[5;5~) -> awsh cycle_tab(±1)
    api.write(active, dir > 0 ? "\x1b[6;5~" : "\x1b[5;5~");
    return true;
  }

  // Wire shared 2-finger trackpad gestures + middle-click close + double-click new tab across the full strip.
  if (window.AitherTabGestures && typeof window.AitherTabGestures.attachTabGestures === "function") {
    const closeArmHint = "Swipe ↓ again to close tab";
    tabGestures = window.AitherTabGestures.attachTabGestures($("strip") || $("tabs"), {
      tabSelector: ".tab",
      enableDblClickNewTab: !DOCK,
      getTabId: (el) => (el && el.dataset ? el.dataset.id : null),
      isPinned: (el) => Boolean(el && el.classList && el.classList.contains("pinned")),
      getTabIds: () => orderedVisibleIds(),
      getActiveTabId: () => active,
      onCycle: (targetId) => { if (targetId) activateById(targetId); },
      onCycleFallback: (dir) => {
        if (hasActiveInnerTabBar()) cycleInnerTuiTab(dir);
      },
      onCloseArm: () => status(closeArmHint),
      onCloseDisarmed: () => { if ($("status").textContent === closeArmHint) status(""); },
      onClose: (targetId) => {
        if ($("status").textContent === closeArmHint) status("");
        if (targetId) void closeTab(targetId);
      },
      onCloseBlocked: () => status("Pinned tab — right-click to unpin before closing"),
      onNewTab: () => { void startDirect("terminal", activeCwd()); },
    });
  }

  // Horizontal 2-finger touchpad swipe inside the terminal viewport (#panes):
  // - Vertical scroll stays 100% untouched (native xterm.js scrollback).
  // - Horizontal swipe cycles inner awsh TUI tabs when visible, else outer AitherShell tabs
  //   (or forwards SGR horizontal wheel 66/67 when a mouse-tracking TUI is active).
  if (
    $("panes") &&
    window.AitherTabGestures &&
    typeof window.AitherTabGestures.createHorizontalPaneSwipe === "function"
  ) {
    const paneSwipe = window.AitherTabGestures.createHorizontalPaneSwipe({
      horizontalThreshold: 52,
      axisBias: 1.45,
      stepCooldownMs: 140,
    });
    $("panes").addEventListener("wheel", (e) => {
      if (e.ctrlKey || e.metaKey) return;
      const cur = active ? tabs.get(active) : null;
      const ids = orderedVisibleIds();
      const innerTabs = hasActiveInnerTabBar();
      const mouseMode = (cur && cur.term && cur.term.modes && cur.term.modes.mouseTrackingMode) || "none";
      const canHandleHoriz = innerTabs || (ids.length >= 2 && mouseMode === "none") || mouseMode !== "none";
      if (!canHandleHoriz) return;
      const res = paneSwipe.onWheel({
        deltaX: e.deltaX,
        deltaY: e.deltaY,
        ctrlKey: e.ctrlKey,
        metaKey: e.metaKey,
        now: Date.now(),
      });
      if (!res.consumed) return;
      e.preventDefault();
      if (!res.swipe) return;
      const dir = res.swipe.dir;
      if (innerTabs) {
        cycleInnerTuiTab(dir);
      } else if (ids.length >= 2 && mouseMode === "none") {
        const nextId = window.AitherTabGestures.cycleTabId(ids, active, dir, { wrap: true });
        if (nextId) {
          activateById(nextId);
          requestAnimationFrame(() => {
            const tabEl = $("tabs") && Array.from($("tabs").querySelectorAll(".tab"))
              .find((el) => el && el.dataset && el.dataset.id === String(nextId));
            if (tabEl) window.AitherTabGestures.scrollTabIntoView(tabEl);
          });
        }
      } else if (cur && cur.term && mouseMode !== "none" && typeof api.write === "function") {
        // SGR horizontal wheel: button 66 = scroll left, button 67 = scroll right
        const btn = dir > 0 ? 67 : 66;
        const rect = cur.pane.getBoundingClientRect();
        const cols = Math.max(1, Number(cur.term.cols) || 80);
        const rows = Math.max(1, Number(cur.term.rows) || 24);
        const col = Math.max(1, Math.min(cols, Math.floor(((e.clientX - rect.left) / Math.max(1, rect.width)) * cols) + 1));
        const row = Math.max(1, Math.min(rows, Math.floor(((e.clientY - rect.top) / Math.max(1, rect.height)) * rows) + 1));
        api.write(active, `\x1b[<${btn};${col};${row}M`);
      }
    }, { passive: false });
  }

  if ($("strip-scroll-left")) $("strip-scroll-left").onclick = () => $("tabs").scrollBy({ left: -240, behavior: "smooth" });
  if ($("strip-scroll-right")) $("strip-scroll-right").onclick = () => $("tabs").scrollBy({ left: 240, behavior: "smooth" });
  if ($("tabs")) $("tabs").addEventListener("scroll", updateStripOverflow, { passive: true });
  window.addEventListener("resize", updateStripOverflow);

  if ($("tabsall")) $("tabsall").onclick = (e) => { e.stopPropagation(); setTabManager(!tabManagerVisible); };
  if ($("tabmanager")) $("tabmanager").onclick = (e) => e.stopPropagation();
  if ($("tm-new")) $("tm-new").onclick = () => { closeTabManager(); void startDirect("terminal", activeCwd()); };
  if ($("tm-reopen")) $("tm-reopen").onclick = () => { closeTabManager(); void reopenClosedTab(0); };
  if ($("tm-close-others")) $("tm-close-others").onclick = () => { if (active) void closeTabsBulk("others", active); };
  if ($("tm-close-all")) $("tm-close-all").onclick = () => { closeTabManager(); void closeTabsBulk("all", active); };
  if ($("tm-search")) {
    $("tm-search").addEventListener("input", () => { tmSelectedIdx = 0; renderTabManager(); });
    $("tm-search").addEventListener("keydown", (e) => {
      const rows = Array.from($("tm-list").querySelectorAll(".tm-row"));
      if (e.key === "ArrowDown") {
        e.preventDefault();
        if (rows.length) { tmSelectedIdx = (tmSelectedIdx + 1) % rows.length; updateTmSelection(rows); }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        if (rows.length) { tmSelectedIdx = (tmSelectedIdx - 1 + rows.length) % rows.length; updateTmSelection(rows); }
      } else if (e.key === "Enter") {
        e.preventDefault();
        const pick = rows[tmSelectedIdx] || rows[0];
        if (pick) pick.click();
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeTabManager();
      }
    });
  }

  $("add").onclick = () => void openMenu();
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (tabGestures && tabGestures.engine) tabGestures.engine.disarmClose("escape");
      $("menu").hidden = true;
      closeTabManager();
      closeTabContextMenu();
      return;
    }
    if (DOCK) return;
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const lower = String(e.key || "").toLowerCase();
    if (e.key === "Tab") {
      e.preventDefault();
      runTabShortcut(e.shiftKey ? "prev-tab" : "next-tab");
    } else if (e.shiftKey && lower === "t") {
      e.preventDefault();
      runTabShortcut("reopen-closed");
    } else if (e.shiftKey && lower === "a") {
      e.preventDefault();
      runTabShortcut("tab-search");
    } else if (e.shiftKey && lower === "w") {
      e.preventDefault();
      runTabShortcut("close-tab");
    } else if (!e.shiftKey && lower === "t") {
      e.preventDefault();
      runTabShortcut("new-tab");
    } else if (!e.shiftKey && lower === "w") {
      e.preventDefault();
      runTabShortcut("close-tab");
    } else if (!e.shiftKey && /^[1-9]$/.test(e.key || "")) {
      e.preventDefault();
      runTabShortcut("tab-index", Number(e.key));
    }
  });
  document.addEventListener("mousedown", (e) => {
    if (!$("menu").hidden && !$("menu").contains(e.target) && e.target !== $("add")) $("menu").hidden = true;
    const tm = $("tabmanager");
    if (tm && !tm.hidden && !tm.contains(e.target) && e.target !== $("tabsall") && !$("tabsall").contains(e.target)) {
      closeTabManager();
    }
    const ctx = $("tab-ctx-menu");
    if (ctx && !ctx.hidden && !ctx.contains(e.target)) closeTabContextMenu();
  });

  async function startDirect(harness, cwd = "") {
    status("Starting " + harness + "\u2026");
    const r = await api.create({ harness: harness || "terminal", cwd: cwd || "", rows: 30, cols: 100 });
    if (!r || !r.ok) return status((r && r.error) || "could not start");
    status("");
    addTab(r.session);
    if (DOCK) void refresh();
  }

  // ── Live Browser + Desktop Context Bar ─────────────────────────────────────────────
  let captureMode = { browser_full_dom: false, computer_screen_enabled: false };
  async function pollContext() {
    if (DOCK || typeof api.contextLive !== "function") return;
    const r = await api.contextLive();
    if (!r || !r.ok) return;
    if (r.capture_mode) {
      captureMode = r.capture_mode;
      const domBtn = $("ctx-toggle-dom");
      const scrBtn = $("ctx-toggle-screen");
      if (domBtn) {
        domBtn.textContent = "Full DOM: " + (captureMode.browser_full_dom ? "ON" : "OFF");
        domBtn.classList.toggle("on", Boolean(captureMode.browser_full_dom));
      }
      if (scrBtn) {
        scrBtn.textContent = "Screen: " + (captureMode.computer_screen_enabled ? "ON" : "OFF");
        scrBtn.classList.toggle("on", Boolean(captureMode.computer_screen_enabled));
      }
    }
    const bPill = $("ctx-browser");
    const bText = $("ctx-browser-text");
    if (bPill && bText) {
      if (r.browser && (r.browser.title || r.browser.url)) {
        bPill.classList.add("live");
        bText.textContent = "Browser: " + (r.browser.title || r.browser.origin || r.browser.url);
        bPill.title = r.browser.url || r.browser.title || "";
      } else {
        bPill.classList.remove("live");
        bText.textContent = "Browser: idle";
        bPill.title = "Open a tab in Chromium/awcopilot to stream live browser context";
      }
    }
    const dPill = $("ctx-desktop");
    const dText = $("ctx-desktop-text");
    if (dPill && dText) {
      if (r.desktop && (r.desktop.active_app || r.desktop.active_title)) {
        dPill.classList.add("live");
        const ws = r.desktop.workspace != null && r.desktop.workspace !== "" ? " · WS " + r.desktop.workspace : "";
        dText.textContent = "Desktop: " + (r.desktop.active_app || r.desktop.active_title) + ws;
        dPill.title = (r.desktop.active_app || "") + " — " + (r.desktop.active_title || "");
      } else {
        dPill.classList.remove("live");
        dText.textContent = "Desktop: offline";
      }
    }
  }

  if (!DOCK) {
    const domBtn = $("ctx-toggle-dom");
    const scrBtn = $("ctx-toggle-screen");
    const broBtn = $("ctx-open-browser");
    if (domBtn && typeof api.setCaptureMode === "function") {
      domBtn.onclick = async () => {
        await api.setCaptureMode({ browser_full_dom: !captureMode.browser_full_dom });
        void pollContext();
      };
    }
    if (scrBtn && typeof api.setCaptureMode === "function") {
      scrBtn.onclick = async () => {
        await api.setCaptureMode({ computer_screen_enabled: !captureMode.computer_screen_enabled });
        void pollContext();
      };
    }
    if (broBtn && typeof api.openInBrowser === "function") {
      broBtn.onclick = async () => {
        const r = await api.openInBrowser(active || "");
        if (r && !r.ok) status(r.error || "could not open browser shell");
      };
    }
    const ZOOM_KEY = "aither.terminal.zoomFactor";
    const applyZoomState = (st) => {
      if (!st || !st.ok && st.factor == null) return;
      const zReset = $("ctx-zoom-reset");
      if (zReset && st.pct) zReset.textContent = `${st.pct}%`;
      if (st.factor) {
        try { localStorage.setItem(ZOOM_KEY, String(st.factor)); } catch { /* ignore */ }
      }
      const cur = tabs.get(active);
      if (cur) requestAnimationFrame(() => fitTab(cur));
    };
    if (typeof api.zoom === "function") {
      const zOut = $("ctx-zoom-out");
      const zReset = $("ctx-zoom-reset");
      const zIn = $("ctx-zoom-in");
      if (zOut) zOut.onclick = () => void api.zoom("out").then(applyZoomState);
      if (zReset) zReset.onclick = () => void api.zoom("reset").then(applyZoomState);
      if (zIn) zIn.onclick = () => void api.zoom("in").then(applyZoomState);
      if (typeof api.onZoom === "function") api.onZoom(applyZoomState);
      $("panes").addEventListener("wheel", (e) => {
        if (!e.ctrlKey && !e.metaKey) return;
        e.preventDefault();
        void api.zoom(e.deltaY < 0 ? "in" : "out").then(applyZoomState);
      }, { passive: false });
      try {
        const savedZoom = Number(localStorage.getItem(ZOOM_KEY) || "0");
        if (Number.isFinite(savedZoom) && savedZoom >= 0.7 && savedZoom <= 2.5) {
          void api.zoom(String(savedZoom)).then(applyZoomState);
        } else {
          void api.zoom("get").then(applyZoomState);
        }
      } catch {
        void api.zoom("get").then(applyZoomState);
      }
    }
    if (typeof api.onCommand === "function") {
      api.onCommand(async (cmd) => {
        if (!cmd || typeof cmd !== "object") return;
        if (cmd.tabAction) {
          runTabShortcut(cmd.tabAction, cmd.arg);
          return;
        }
        if (cmd.attach) {
          if (tabs.has(cmd.attach)) return show(cmd.attach);
          const l = await api.list();
          const s = ((l && l.ok && l.sessions) || []).find((row) => row.id === cmd.attach);
          if (s) return addTab(s);
        }
        if (cmd.harness || cmd.newTab) {
          await startDirect(cmd.harness || "terminal", cmd.cwd || "");
        } else if (cmd.ensureLive) {
          await reconcileLiveSessions({ ensureLive: true });
        }
      });
    }
    const reconnectBtn = $("reconnect-btn");
    if (reconnectBtn) {
      reconnectBtn.onclick = () => {
        if (active) void respawnTab(active, { reason: "reconnect button" });
        else void startDirect("terminal", "");
      };
    }
    window.addEventListener("focus", () => {
      const t = tabs.get(active);
      if (t) requestAnimationFrame(() => { fitTab(t); t.term.focus(); });
      void reconcileLiveSessions({ ensureLive: false });
    });
    void pollContext();
    setInterval(() => void pollContext(), 3000);
    setInterval(() => void reconcileLiveSessions({ ensureLive: false }), 8000);
  }

  let resizeTimer = null;
  new ResizeObserver(() => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { const t = tabs.get(active); if (t) fitTab(t); }, 80);
  }).observe($("panes"));

  // aither://terminal/?harness=claude&cwd=C:\\repo (Projects' "here" links) starts that
  // session once; ?attach=<id> (the dock's "pop out") shows a running one. Either way
  // the query is dropped so a reload does not start or attach a second time.
  async function startFromQuery() {
    const harness = query.get("harness");
    const attach = query.get("attach");
    if (!harness && !attach) return;
    try { history.replaceState(null, "", location.pathname); } catch { /* fine */ }
    if (attach) {
      const l = await api.list();
      const s = ((l && l.ok && l.sessions) || []).find((row) => row.id === attach);
      if (s) addTab(s); else status("That session is no longer running.");
      return;
    }
    status("Starting " + harness + "\u2026");
    const r = await api.create({ harness, cwd: query.get("cwd") || "", rows: 30, cols: 100 });
    if (!r || !r.ok) return status((r && r.error) || "could not start");
    status("");
    addTab(r.session);
  }

  if (DOCK) {
    $("dock-toggle").onclick = () => void api.dock("toggle");
    $("dock-pop").onclick = () => {
      const id = active;
      if (!id) return;
      // Move to split: the session opens BESIDE the page in the same window (its own
      // pane attaches and replays the stream); the dock lets go of it.
      void api.dock("split", id).then((r) => {
        if (r && r.ok) void detachTab(id); else status((r && r.error) || "could not move it to a split pane");
      });
    };
    $("dock-detach").onclick = () => { if (active) void detachTab(active); };
    // A double click on the empty strip opens or closes the dock, like a title bar.
    $("strip").addEventListener("dblclick", (e) => {
      if (e.target === $("strip") || e.target === $("tabs")) void api.dock("toggle");
    });
    api.onDockState((s) => setDockOpen(s.open));
    void api.dock("state").then((s) => setDockOpen(Boolean(s && s.open)));
    setInterval(() => void refresh(), model.POLL_MS);
  }

  // Reopen the tabs this page had, if their sessions are still known to the daemon.
  (async () => {
    const autostart = query.get("autostart");
    await startFromQuery();
    const want = remembered();
    const l = await api.list();
    if (DOCK) { daemonUp = Boolean(l && l.ok); known = (l && l.ok && l.sessions) || []; }
    const byId = new Map(((l && l.ok && l.sessions) || []).map((s) => [s.id, s]));
    for (const id of want) {
      const s = byId.get(id);
      if (s && !tabs.has(id) && (!autostart || !isBackgroundSession(s))) addTab(s);
    }
    // If launched via `awdesk terminal` with zero restored tabs, drop directly into a live
    // interactive PTY shell — never hijack a headless background awrise wake-fix session.
    if (!DOCK && tabs.size === 0 && autostart) {
      const pick = model && typeof model.pickAutostartSession === "function"
        ? model.pickAutostartSession([...byId.values()])
        : [...byId.values()].find((s) => s.state !== "exited" && !isBackgroundSession(s) && !isNonPtySession(s));
      if (pick) addTab(pick);
      else await startDirect(autostart, query.get("cwd") || "");
    }
    renderStrip();
  })();
})();
