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
  // The dock and the full page are one origin: each remembers its own open tabs.
  const OPEN_KEY = DOCK ? "aither.terminal.dock.open" : "aither.terminal.open";
  /** id -> { term, fit, pane, info, seq, respawning, userClosed } -- the sessions this page has attached. */
  const tabs = new Map();
  let active = null;
  let lastAutoRespawnAt = 0;
  const INTERACTIVE_HARNESSES = new Set(["terminal", "awsh", "aither-tui"]);
  /** Dock: the daemon's whole list, as last read, and whether it answered. */
  let known = [];
  let daemonUp = true;
  let dockOpen = false;
  /** Slots the strip shows before it folds the rest into one "+N" chip. */
  const DEFAULT_STRIP_CAP = 5;
  /** The owner opened the "+N" chip: show every session, not just five slots. */
  let stripExpanded = false;
  /** label -> next index, so a chip standing for several sessions cycles them. */
  const groupCursor = new Map();

  if (DOCK) document.body.classList.add("dock");

  function status(text) {
    $("status").textContent = text || "";
  }
  function remember() {
    try { localStorage.setItem(OPEN_KEY, JSON.stringify([...tabs.keys()])); } catch { /* private storage */ }
  }
  function remembered() {
    try { return JSON.parse(localStorage.getItem(OPEN_KEY) || "[]").filter((x) => typeof x === "string"); } catch { return []; }
  }

  function theme() {
    const css = getComputedStyle(document.documentElement);
    const v = (name, fallback) => (css.getPropertyValue(name) || "").trim() || fallback;
    return { background: "#0b0d12", foreground: v("--fg", "#e6e6e6"), cursor: v("--primary", "#7cd"),
      selectionBackground: "rgba(120,200,220,.3)" };
  }

  /** The strip's rows: the attached tabs, plus (docked) every session the daemon runs. */
  function stripRows() {
    if (!DOCK) return [...tabs.values()].map((t) => t.info);
    const byId = new Map(known.map((s) => [s.id, s]));
    for (const [id, t] of tabs) byId.set(id, t.info);
    return model.stripOrder([...byId.values()], tabs.keys());
  }

  function renderStrip() {
    const strip = $("strip");
    for (const el of Array.from(strip.querySelectorAll(".tab"))) el.remove();
    const rows = stripRows();
    const byId = new Map(rows.map((info) => [info.id, info]));
    // Twelve identical "resumed: credential stored" tabs are ONE chip with a
    // +11, and the strip never grows past five slots. Presentation only:
    // groupTabs keeps every id, so a folded tab is still one click away -- the
    // "+N" chip expands the strip, and a chip standing for several sessions
    // cycles through them, so no session is unreachable from here.
    const groups = window.TerminalStrip
      ? window.TerminalStrip.groupTabs(rows.map((info) => ({ info })), undefined,
          stripExpanded ? Math.max(DEFAULT_STRIP_CAP, rows.length) : DEFAULT_STRIP_CAP)
      : rows.map((info) => ({ label: info.label, ids: [info.id], count: 1, hidden: 0, overflow: false }));
    for (const group of groups) {
      // The chip stands for the active session when it holds it, else the first
      // one this page has attached, else the first folded one.
      const id = (active && group.ids.includes(active))
        ? active
        : (group.ids.find((x) => tabs.has(x)) || group.ids[0]);
      const info = byId.get(id);
      if (!info) continue;
      const attached = tabs.has(id);
      const el = document.createElement("div");
      el.className = "tab" + (id === active && (dockOpen || !DOCK) ? " active" : "")
        + (info.state === "exited" ? " exited" : "") + (attached ? "" : " mirror")
        + (group.overflow ? " overflow" : "");
      el.setAttribute("role", "tab");
      el.title = group.overflow
        ? `Show the ${group.ids.length} folded session${group.ids.length === 1 ? "" : "s"}`
        : (group.count > 1 ? `${group.label} (${group.count} sessions -- click to cycle)` : `${info.label} (${info.harness})`)
          + (info.cwd ? " in " + info.cwd : "")
          + (attached ? "" : " -- click to attach");
      const dot = document.createElement("span");
      dot.className = "dot";
      const label = document.createElement("span");
      label.className = "t";
      // never innerHTML; the count is the GROUP's, so it is never wrong
      label.textContent = group.overflow
        ? group.label
        : (group.hidden > 0 ? `${group.label} +${group.hidden}` : info.label);
      const x = document.createElement("button");
      x.className = "x";
      x.textContent = "×";
      x.title = info.state === "exited" ? "Close the tab" : "End the session and close the tab";
      x.onclick = (e) => { e.stopPropagation(); void closeTab(id); };
      // The "+N" chip is an action, not a session: no dot, no close button.
      if (group.overflow) el.append(label);
      else el.append(dot, label, x);
      el.onclick = () => {
        if (group.overflow) { stripExpanded = true; renderStrip(); return; }
        // A chip standing for N sessions walks them: every id is reachable.
        let pick = id;
        if (group.ids.length > 1) {
          const at = (groupCursor.get(group.label) || 0) % group.ids.length;
          pick = group.ids[at];
          groupCursor.set(group.label, at + 1);
        }
        const target = byId.get(pick) || info;
        return DOCK ? openInDock(target) : show(pick);
      };
      el.onauxclick = (e) => { if (e.button === 1) void closeTab(id); };
      strip.insertBefore(el, $("add"));
    }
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

  function addTab(info) {
    if (tabs.has(info.id)) return show(info.id);
    const pane = document.createElement("div");
    pane.className = "pane";
    pane.hidden = true;
    $("panes").appendChild(pane);
    const term = new window.Terminal({ fontFamily: "JetBrains Mono, Cascadia Mono, Fira Code, Consolas, monospace", fontSize: 15,
      cursorBlink: true, scrollback: 10000, allowProposedApi: false, theme: theme() });
    const fit = new window.FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open(pane);
    const t = { term, fit, pane, info: { ...info }, seq: 0, respawning: false, userClosed: false };
    tabs.set(info.id, t);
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
      }
      if (e.ctrlKey && e.shiftKey && (k === "t" || k === "a" || k === "w")) return false;
      if (e.ctrlKey && e.key === "Tab") return false;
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
    await api.detach(id);
    t.term.dispose();
    t.pane.remove();
    tabs.delete(id);
    remember();
    if (active === id) {
      const next = [...tabs.keys()].pop();
      if (next) show(next); else { active = null; renderStrip(); updateReconnectBar(); }
    } else renderStrip();
  }

  async function closeTab(id) {
    const t = tabs.get(id);
    const info = t ? t.info : known.find((s) => s.id === id);
    if (!info) return;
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
    if (ev.kind === "text.delta" && ev.text) t.term.write(ev.text);
    else if (ev.kind === "session.exited") {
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
        .filter((s) => s.state !== "exited" && !tabs.has(s.id));
      if (!running.length) return status("Nothing to resume — Open a shell starts one.");
      if (typeof api.resume === "function") {
        const r = await api.resume(running[0].id, running[0].cwd || "");
        if (r && r.ok) { addTab(r.session); if (DOCK) void refresh(); return; }
      }
      addTab(running[0]);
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

  $("add").onclick = () => void openMenu();
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") $("menu").hidden = true;
    if (DOCK) return;
    if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "t") {
      e.preventDefault();
      const cur = tabs.get(active);
      void startDirect("terminal", (cur && cur.info && cur.info.cwd) || "");
    } else if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "a") {
      e.preventDefault();
      const cur = tabs.get(active);
      void startDirect("awsh", (cur && cur.info && cur.info.cwd) || "");
    } else if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "w" && active) {
      e.preventDefault();
      void closeTab(active);
    } else if (e.ctrlKey && e.key === "Tab" && tabs.size > 1) {
      e.preventDefault();
      const ids = [...tabs.keys()];
      const idx = ids.indexOf(active);
      const next = ids[(idx + (e.shiftKey ? -1 : 1) + ids.length) % ids.length];
      show(next);
    }
  });
  document.addEventListener("mousedown", (e) => {
    if (!$("menu").hidden && !$("menu").contains(e.target) && e.target !== $("add")) $("menu").hidden = true;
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
    $("strip").addEventListener("dblclick", (e) => { if (e.target === $("strip")) void api.dock("toggle"); });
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
    for (const id of want) if (byId.has(id) && !tabs.has(id)) addTab(byId.get(id));
    // If launched via `awdesk terminal` with zero restored tabs, drop directly into a live shell.
    if (!DOCK && tabs.size === 0 && autostart) {
      const running = [...byId.values()].filter((s) => s.state !== "exited");
      if (running.length) addTab(running[0]);
      else await startDirect(autostart, query.get("cwd") || "");
    }
    renderStrip();
  })();
})();
