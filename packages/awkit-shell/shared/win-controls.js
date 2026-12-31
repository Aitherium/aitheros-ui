/* global window, document, fetch, setTimeout, clearTimeout, performance, module */
(function (root, factory) {
  "use strict";
  const api = factory(root);
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
  if (root && typeof root === "object") {
    root.showInputModal = api.showInputModal;
    root.showConfirmModal = api.showConfirmModal;
    root.closeAppWindow = api.closeAppWindow;
    root.minimizeAppWindow = api.minimizeAppWindow;
    root.maximizeAppWindow = api.maximizeAppWindow;
    root.snapAppWindow = api.snapAppWindow;
    root.initAwnixWinControls = api.initAwnixWinControls;
    root.awkitWinControls = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this), function (root) {
  "use strict";

  const SNAP_LAYOUT_OPTIONS = [
    { id: "left", label: "Left", zone: "z-left", hint: "Snap to left half" },
    { id: "right", label: "Right", zone: "z-right", hint: "Snap to right half" },
    { id: "center", label: "Center", zone: "z-center", hint: "Center focus stage" },
    { id: "max", label: "Full", zone: "z-max", hint: "Fill work area" },
    { id: "left-wide", label: "2/3 Left", zone: "z-left-wide", hint: "Primary two-thirds" },
    { id: "right-narrow", label: "1/3 Right", zone: "z-right-narrow", hint: "Side companion third" },
  ];

  let activeModalClose = null;
  let activeSnapClose = null;
  let activeOpts = {};
  let globalKeyBound = false;

  function hasDocument() {
    return typeof document !== "undefined" && document && typeof document.getElementById === "function";
  }

  function isHttpOrigin() {
    try {
      return Boolean(root && root.location && /^https?:$/i.test(String(root.location.protocol || "")));
    } catch {
      return false;
    }
  }

  function safeTimer(fn, ms) {
    return typeof setTimeout === "function" ? setTimeout(fn, ms) : null;
  }

  function safeClearTimer(id) {
    if (id != null && typeof clearTimeout === "function") {
      clearTimeout(id);
    }
  }

  function ensureModalDom() {
    if (!hasDocument()) return null;
    let backdrop = document.getElementById("awnix-modal");
    if (backdrop) return backdrop;
    if (!document.body) return null;

    backdrop = document.createElement("div");
    backdrop.className = "awnix-modal-backdrop";
    backdrop.id = "awnix-modal";
    backdrop.setAttribute("role", "dialog");
    backdrop.setAttribute("aria-modal", "true");
    backdrop.setAttribute("aria-labelledby", "awnix-modal-title");

    const card = document.createElement("div");
    card.className = "awnix-modal-card";

    const titleEl = document.createElement("div");
    titleEl.className = "awnix-modal-title";
    titleEl.id = "awnix-modal-title";

    const msgEl = document.createElement("div");
    msgEl.className = "awnix-modal-msg";
    msgEl.id = "awnix-modal-msg";
    msgEl.style.display = "none";

    const inpEl = document.createElement("input");
    inpEl.className = "awnix-modal-input";
    inpEl.id = "awnix-modal-input";
    inpEl.type = "text";
    inpEl.spellcheck = false;
    inpEl.autocomplete = "off";
    inpEl.style.display = "none";

    const actions = document.createElement("div");
    actions.className = "awnix-modal-actions";

    const cancelBtn = document.createElement("button");
    cancelBtn.className = "awnix-modal-btn";
    cancelBtn.id = "awnix-modal-cancel";
    cancelBtn.type = "button";
    cancelBtn.textContent = "Cancel";

    const okBtn = document.createElement("button");
    okBtn.className = "awnix-modal-btn primary";
    okBtn.id = "awnix-modal-ok";
    okBtn.type = "button";
    okBtn.textContent = "Confirm";

    actions.appendChild(cancelBtn);
    actions.appendChild(okBtn);
    card.appendChild(titleEl);
    card.appendChild(msgEl);
    card.appendChild(inpEl);
    card.appendChild(actions);
    backdrop.appendChild(card);
    document.body.appendChild(backdrop);
    return backdrop;
  }

  function openAwnixModal(opts) {
    const o = opts || {};
    if (activeSnapClose) activeSnapClose();
    if (activeModalClose) activeModalClose(null);
    const backdrop = ensureModalDom();
    if (!backdrop) return Promise.resolve(null);

    const titleEl = document.getElementById("awnix-modal-title");
    const msgEl = document.getElementById("awnix-modal-msg");
    const inpEl = document.getElementById("awnix-modal-input");
    const okBtn = document.getElementById("awnix-modal-ok");
    const cancelBtn = document.getElementById("awnix-modal-cancel");
    if (!titleEl || !okBtn || !cancelBtn) return Promise.resolve(null);

    const useInput = Boolean(o.input);
    const danger = Boolean(o.danger);
    const prevFocused = document.activeElement && typeof document.activeElement.focus === "function"
      ? document.activeElement
      : null;

    return new Promise((resolve) => {
      let settled = false;
      const finish = (val) => {
        if (settled) return;
        settled = true;
        backdrop.classList.remove("open");
        backdrop.onclick = null;
        okBtn.onclick = null;
        cancelBtn.onclick = null;
        if (inpEl) inpEl.onkeydown = null;
        activeModalClose = null;
        if (prevFocused && typeof prevFocused.focus === "function") {
          try { prevFocused.focus(); } catch { /* ignore */ }
        }
        resolve(val);
      };
      activeModalClose = finish;

      titleEl.textContent = String(o.title || "");
      if (msgEl) {
        msgEl.textContent = String(o.message || "");
        msgEl.style.display = o.message ? "block" : "none";
      }
      if (inpEl) {
        inpEl.style.display = useInput ? "block" : "none";
        inpEl.placeholder = String(o.placeholder || "");
        inpEl.value = o.defaultValue != null ? String(o.defaultValue) : "";
      }
      okBtn.textContent = String(o.confirmLabel || "Confirm");
      cancelBtn.textContent = String(o.cancelLabel || "Cancel");
      okBtn.classList.toggle("danger", danger);
      okBtn.classList.toggle("primary", !danger);

      okBtn.onclick = () => finish(useInput ? (inpEl ? inpEl.value.trim() : "") : true);
      cancelBtn.onclick = () => finish(null);
      backdrop.onclick = (ev) => {
        if (ev.target === backdrop) finish(null);
      };
      if (inpEl) {
        inpEl.onkeydown = (ev) => {
          if (ev.key === "Enter") {
            ev.preventDefault();
            ev.stopPropagation();
            finish(inpEl.value.trim());
          } else if (ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            finish(null);
          }
        };
      }

      backdrop.classList.add("open");
      if (useInput && inpEl) {
        safeTimer(() => { inpEl.focus(); inpEl.select(); }, 0);
      } else {
        safeTimer(() => { okBtn.focus(); }, 0);
      }
    });
  }

  function showInputModal(opts) {
    return openAwnixModal(Object.assign({ input: true, confirmLabel: "Save" }, opts || {}));
  }

  function showConfirmModal(opts) {
    return openAwnixModal(Object.assign({ input: false, confirmLabel: "Confirm" }, opts || {})).then((v) => v === true);
  }

  async function postLinuxWin(action, payload, query) {
    if (!isHttpOrigin() || typeof fetch !== "function") return false;
    const qs = query ? `?${query}` : "";
    try {
      const resp = await fetch(`/api/win/${action}${qs}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: payload ? JSON.stringify(payload) : "{}",
      });
      if (resp && resp.ok) {
        const data = await resp.json().catch(() => ({}));
        return Boolean(!data || data.ok !== false);
      }
    } catch { /* ignore */ }
    return false;
  }

  async function dispatchWinAction(action, opts) {
    const o = Object.assign({}, activeOpts, opts || {});
    const shell = root && root.aitherShell ? root.aitherShell : null;
    const tk = root && root.toolkit ? root.toolkit : null;

    if (action === "minimize" && typeof o.onMinimize === "function") {
      await o.onMinimize();
      return true;
    }
    if ((action === "maximize" || action === "fullscreen") && typeof o.onMaximize === "function") {
      await o.onMaximize();
      return true;
    }
    if (action === "close" && typeof o.onClose === "function") {
      await o.onClose();
      return true;
    }

    const bodyCloseCmd = hasDocument() && document.body && document.body.dataset ? document.body.dataset.awkitCloseCmd : "";
    const closeCmd = o.closeCmd || bodyCloseCmd;
    if (action === "close" && closeCmd && shell && typeof shell.run === "function") {
      shell.run(closeCmd);
      return true;
    }

    if (o.appWindowKey && shell && typeof shell.appWindowControl === "function") {
      await shell.appWindowControl(o.appWindowKey, action);
      return true;
    }

    if ((o.activeWindowControls || o.targetHwnd) && shell) {
      const hwnd = o.targetHwnd || "";
      if (action === "minimize") {
        if (hwnd && typeof shell.minimizeWindow === "function") return Boolean(await shell.minimizeWindow(hwnd));
        if (typeof shell.controlActiveWindow === "function") return Boolean(await shell.controlActiveWindow("minimize", hwnd));
      } else if (action === "maximize" || action === "fullscreen") {
        if (hwnd && typeof shell.maximizeWindow === "function") return Boolean(await shell.maximizeWindow(hwnd));
        if (typeof shell.controlActiveWindow === "function") return Boolean(await shell.controlActiveWindow("maximize", hwnd));
      } else if (action === "close") {
        if (hwnd && typeof shell.closeWindow === "function") return Boolean(await shell.closeWindow(hwnd));
        if (typeof shell.controlActiveWindow === "function") return Boolean(await shell.controlActiveWindow("close", hwnd));
      }
    }

    if (action === "close" && tk && typeof tk.close === "function") {
      tk.close();
      return true;
    }

    if (await postLinuxWin(action === "maximize" ? "fullscreen" : action)) {
      return true;
    }

    if (action === "close" && root && typeof root.close === "function") {
      try { root.close(); } catch { /* ignore */ }
    }
    return false;
  }

  async function snapAppWindow(layout, opts) {
    const clean = String(layout || "center").trim().toLowerCase();
    const o = Object.assign({}, activeOpts, opts || {});
    const shell = root && root.aitherShell ? root.aitherShell : null;

    if (typeof o.onSnap === "function") {
      await o.onSnap(clean);
      return true;
    }
    if (shell) {
      const hwnd = o.targetHwnd || "";
      if (typeof shell.snapWindow === "function") {
        return Boolean(await shell.snapWindow(clean, hwnd));
      }
      if (o.appWindowKey && typeof shell.appWindowControl === "function") {
        await shell.appWindowControl(o.appWindowKey, `snap:${clean}`);
        return true;
      }
      if ((o.activeWindowControls || hwnd) && typeof shell.controlActiveWindow === "function") {
        return Boolean(await shell.controlActiveWindow(`snap:${clean}`, hwnd));
      }
      if (typeof shell.run === "function") {
        shell.run(`window.snap.${clean}`);
        return true;
      }
    }
    const q = `layout=${encodeURIComponent(clean)}`;
    if (await postLinuxWin("snap", { layout: clean }, q)) {
      return true;
    }
    // Compatibility fallback through WIN_CONTROLS_PATHS (/api/win/fullscreen?layout=...)
    if (await postLinuxWin("fullscreen", { layout: clean }, q)) {
      return true;
    }
    if (clean === "max") {
      return dispatchWinAction("maximize", o);
    }
    return false;
  }

  function closeAppWindow(opts) {
    return dispatchWinAction("close", opts);
  }

  function minimizeAppWindow(opts) {
    return dispatchWinAction("minimize", opts);
  }

  function maximizeAppWindow(opts) {
    return dispatchWinAction("maximize", opts);
  }

  function ensureSnapPopoverDom() {
    if (!hasDocument() || !document.body || typeof document.createElement !== "function") return null;
    let pop = document.getElementById("awnix-snap-popover");
    if (pop) return pop;

    pop = document.createElement("div");
    pop.className = "awnix-snap-popover";
    pop.id = "awnix-snap-popover";
    pop.setAttribute("role", "menu");
    pop.setAttribute("aria-label", "Window layout presets");

    const hdr = document.createElement("div");
    hdr.className = "awnix-snap-hdr";
    hdr.textContent = "Layout";

    const grid = document.createElement("div");
    grid.className = "awnix-snap-grid";

    for (const opt of SNAP_LAYOUT_OPTIONS) {
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = "awnix-snap-tile";
      tile.setAttribute("role", "menuitem");
      tile.setAttribute("data-snap-layout", opt.id);
      tile.setAttribute("title", opt.hint);
      if (tile.dataset) tile.dataset.snapLayout = opt.id;

      const wire = document.createElement("span");
      wire.className = "awnix-snap-wire";
      wire.setAttribute("aria-hidden", "true");
      const zone = document.createElement("span");
      zone.className = `awnix-snap-zone ${opt.zone}`;
      wire.appendChild(zone);

      const lbl = document.createElement("span");
      lbl.textContent = opt.label;

      tile.appendChild(wire);
      tile.appendChild(lbl);
      tile.addEventListener("click", (ev) => {
        if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
        if (activeSnapClose) activeSnapClose();
        void snapAppWindow(opt.id);
      });
      grid.appendChild(tile);
    }

    pop.appendChild(hdr);
    pop.appendChild(grid);
    document.body.appendChild(pop);
    return pop;
  }

  function attachSnapPopover(maxBtn) {
    if (!maxBtn || !hasDocument() || !maxBtn.dataset || maxBtn.dataset.awnixSnapBound) return;
    if (activeOpts.enableSnapPopover === false) return;
    maxBtn.dataset.awnixSnapBound = "1";
    maxBtn.setAttribute("aria-haspopup", "menu");
    maxBtn.setAttribute("aria-expanded", "false");

    let hoverOpenTimer = null;
    let hoverCloseTimer = null;

    const getTiles = (pop) => (pop && typeof pop.querySelectorAll === "function"
      ? Array.from(pop.querySelectorAll(".awnix-snap-tile"))
      : []);

    const closePopover = (restoreFocus) => {
      safeClearTimer(hoverOpenTimer);
      safeClearTimer(hoverCloseTimer);
      hoverOpenTimer = null;
      hoverCloseTimer = null;
      const pop = document.getElementById("awnix-snap-popover");
      if (pop) pop.classList.remove("open");
      maxBtn.setAttribute("aria-expanded", "false");
      if (activeSnapClose === closeRef) activeSnapClose = null;
      if (restoreFocus && typeof maxBtn.focus === "function") {
        try { maxBtn.focus(); } catch { /* ignore */ }
      }
    };
    const closeRef = () => closePopover(false);

    const positionPopover = (pop) => {
      if (!pop || !pop.style) return;
      const rect = typeof maxBtn.getBoundingClientRect === "function"
        ? maxBtn.getBoundingClientRect()
        : { right: 240, bottom: 36, left: 208, top: 8 };
      const popW = 224;
      const vw = Number(root && root.innerWidth) || 1280;
      const vh = Number(root && root.innerHeight) || 800;
      const left = Math.max(8, Math.min(vw - popW - 8, Math.round(rect.right - popW)));
      const top = Math.max(8, Math.min(vh - 180, Math.round(rect.bottom + 6)));
      pop.style.left = `${left}px`;
      pop.style.top = `${top}px`;
    };

    const openPopover = (focusFirst) => {
      safeClearTimer(hoverOpenTimer);
      safeClearTimer(hoverCloseTimer);
      const pop = ensureSnapPopoverDom();
      if (!pop) return;
      positionPopover(pop);
      pop.classList.add("open");
      maxBtn.setAttribute("aria-expanded", "true");
      activeSnapClose = closeRef;
      if (!pop.dataset || !pop.dataset.awnixEventsBound) {
        if (pop.dataset) pop.dataset.awnixEventsBound = "1";
        pop.addEventListener("pointerenter", () => {
          safeClearTimer(hoverCloseTimer);
          hoverCloseTimer = null;
        });
        pop.addEventListener("pointerleave", () => {
          safeClearTimer(hoverCloseTimer);
          hoverCloseTimer = safeTimer(() => closePopover(false), 180);
        });
        pop.addEventListener("keydown", (ev) => {
          const tiles = getTiles(pop);
          if (!tiles.length) return;
          const idx = tiles.indexOf(document.activeElement);
          let nextIdx = -1;
          if (ev.key === "ArrowRight") nextIdx = (idx + 1) % tiles.length;
          else if (ev.key === "ArrowLeft") nextIdx = (idx <= 0 ? tiles.length - 1 : idx - 1);
          else if (ev.key === "ArrowDown") nextIdx = (idx < 0 ? 0 : (idx + 3) % tiles.length);
          else if (ev.key === "ArrowUp") nextIdx = (idx < 0 ? tiles.length - 1 : (idx - 3 + tiles.length) % tiles.length);
          else if (ev.key === "Home") nextIdx = 0;
          else if (ev.key === "End") nextIdx = tiles.length - 1;
          if (nextIdx >= 0) {
            ev.preventDefault();
            ev.stopPropagation();
            if (typeof tiles[nextIdx].focus === "function") tiles[nextIdx].focus();
          }
        });
      }
      if (focusFirst) {
        const tiles = getTiles(pop);
        if (tiles[0] && typeof tiles[0].focus === "function") {
          safeTimer(() => tiles[0].focus(), 0);
        }
      }
    };

    maxBtn.addEventListener("pointerenter", () => {
      safeClearTimer(hoverCloseTimer);
      hoverCloseTimer = null;
      if (activeModalClose) return;
      hoverOpenTimer = safeTimer(() => openPopover(false), 320);
    });
    maxBtn.addEventListener("pointerleave", () => {
      safeClearTimer(hoverOpenTimer);
      hoverOpenTimer = null;
      hoverCloseTimer = safeTimer(() => closePopover(false), 200);
    });
    maxBtn.addEventListener("contextmenu", (ev) => {
      if (ev && typeof ev.preventDefault === "function") ev.preventDefault();
      if (ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
      openPopover(true);
    });
    maxBtn.addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        ev.stopPropagation();
        openPopover(true);
      }
    });
    if (typeof document.addEventListener === "function") {
      document.addEventListener("pointerdown", (ev) => {
        if (activeSnapClose !== closeRef) return;
        const pop = document.getElementById("awnix-snap-popover");
        const t = ev && ev.target;
        const insidePop = Boolean(pop && typeof pop.contains === "function" && pop.contains(t));
        const insideBtn = Boolean(typeof maxBtn.contains === "function" && maxBtn.contains(t));
        if (!insidePop && !insideBtn) closePopover(false);
      });
    }
    if (root && typeof root.addEventListener === "function") {
      root.addEventListener("blur", () => {
        if (activeSnapClose === closeRef) closePopover(false);
      });
    }
  }

  function bindGlobalKeys() {
    if (globalKeyBound || !hasDocument()) return;
    globalKeyBound = true;
    document.addEventListener("keydown", (e) => {
      const key = String(e.key || "").toLowerCase();
      if (e.key === "Escape" && activeModalClose) {
        e.preventDefault();
        if (typeof e.stopImmediatePropagation === "function") e.stopImmediatePropagation();
        else if (typeof e.stopPropagation === "function") e.stopPropagation();
        activeModalClose(null);
        return;
      }
      if (e.key === "Escape" && activeSnapClose) {
        e.preventDefault();
        if (typeof e.stopImmediatePropagation === "function") e.stopImmediatePropagation();
        else if (typeof e.stopPropagation === "function") e.stopPropagation();
        activeSnapClose();
        return;
      }
      if (e.key === "Tab" && activeModalClose) {
        const inpEl = document.getElementById("awnix-modal-input");
        const cancelBtn = document.getElementById("awnix-modal-cancel");
        const okBtn = document.getElementById("awnix-modal-ok");
        const focusables = [inpEl, cancelBtn, okBtn].filter((el) => el && el.style && el.style.display !== "none");
        if (focusables.length >= 2) {
          const curIdx = focusables.indexOf(document.activeElement);
          if (e.shiftKey && curIdx <= 0) {
            e.preventDefault();
            focusables[focusables.length - 1].focus();
          } else if (!e.shiftKey && curIdx === focusables.length - 1) {
            e.preventDefault();
            focusables[0].focus();
          }
        }
        return;
      }
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && key === "w") {
        if (activeModalClose) return;
        const shouldClose = activeOpts.bindCtrlW === true
          || (activeOpts.bindCtrlW !== false && isHttpOrigin() && Boolean(document.getElementById("btn-win-close")));
        if (!shouldClose) return;
        e.preventDefault();
        void closeAppWindow();
      }
    });
  }

  function bindButton(selector, action, opts) {
    if (!hasDocument() || !selector) return null;
    const el = document.querySelector(selector);
    if (!el || (el.dataset && el.dataset.awnixBound)) return el || null;
    if (el.dataset) el.dataset.awnixBound = "1";
    el.addEventListener("click", (ev) => {
      if (opts && opts.stopPropagation && ev && typeof ev.stopPropagation === "function") ev.stopPropagation();
      if (action === "maximize" && ev && ev.shiftKey && activeOpts.enableSnapPopover !== false) {
        const pop = document.getElementById("awnix-snap-popover");
        if (pop && pop.classList.contains("open") && activeSnapClose) {
          activeSnapClose();
        } else {
          const evt = { preventDefault() {}, stopPropagation() {} };
          if (typeof el.dispatchEvent === "function" && typeof root.Event === "function") {
            el.dispatchEvent(new root.Event("contextmenu"));
          } else if (typeof el.oncontextmenu === "function") {
            el.oncontextmenu(evt);
          }
        }
        return;
      }
      if (activeSnapClose) activeSnapClose();
      void dispatchWinAction(action);
    });
    return el;
  }

  function initAwnixWinControls(opts) {
    if (opts && typeof opts === "object") {
      activeOpts = Object.assign({}, activeOpts, opts);
    }
    if (!hasDocument()) return;
    bindGlobalKeys();

    bindButton(activeOpts.minBtnSelector || "#btn-win-min", "minimize", activeOpts);
    const maxBtn = bindButton(activeOpts.maxBtnSelector || "#btn-win-max", "maximize", activeOpts);
    if (maxBtn) attachSnapPopover(maxBtn);
    bindButton(activeOpts.closeBtnSelector || "#btn-win-close", "close", activeOpts);

    if (isHttpOrigin() || activeOpts.enableDrag === true) {
      const dragSel = activeOpts.dragSelector || (root && root.AWNIX_DRAG_SELECTOR) || "[data-awnix-drag], .topbar, header";
      const bar = document.querySelector(dragSel);
      if (bar && (!bar.dataset || !bar.dataset.awnixDragBound)) {
        if (bar.dataset) bar.dataset.awnixDragBound = "1";
        if (bar.style) {
          bar.style.cursor = "grab";
          bar.style.userSelect = "none";
        }
        const interactiveSel = activeOpts.interactiveSelector
          || "button,input,select,textarea,a,.win-controls,.awnix-snap-popover,.crumb,.crumbs,.path-bar,.path-bar-wrap,[data-no-drag]";
        let pointerDown = false;
        let dragStarted = false;
        let lastSend = 0;
        let pid = null;
        let startX = 0;
        let startY = 0;

        bar.addEventListener("pointerdown", (e) => {
          if (e.button !== 0 || (e.target && e.target.closest && e.target.closest(interactiveSel))) return;
          if (activeSnapClose) activeSnapClose();
          pointerDown = true;
          dragStarted = false;
          pid = e.pointerId;
          startX = e.clientX;
          startY = e.clientY;
          try { bar.setPointerCapture(pid); } catch { /* ignore */ }
        });
        bar.addEventListener("pointermove", (e) => {
          if (!pointerDown) return;
          if (!dragStarted) {
            if (Math.hypot(e.clientX - startX, e.clientY - startY) < 5) return;
            dragStarted = true;
            if (bar.style) bar.style.cursor = "grabbing";
            void postLinuxWin("drag_start");
            return;
          }
          const now = (typeof performance !== "undefined" && performance.now) ? performance.now() : Date.now();
          if (now - lastSend < 16) return;
          lastSend = now;
          void postLinuxWin("drag_move");
        });
        const endDrag = () => {
          if (!pointerDown) return;
          pointerDown = false;
          dragStarted = false;
          if (bar.style) bar.style.cursor = "grab";
          if (pid !== null) {
            try { bar.releasePointerCapture(pid); } catch { /* ignore */ }
            pid = null;
          }
        };
        bar.addEventListener("pointerup", endDrag);
        bar.addEventListener("pointercancel", endDrag);
        bar.addEventListener("lostpointercapture", endDrag);
        if (root && typeof root.addEventListener === "function") {
          root.addEventListener("blur", endDrag);
        }
        bar.addEventListener("dblclick", (e) => {
          if (e.target && e.target.closest && e.target.closest(interactiveSel)) return;
          void maximizeAppWindow();
        });
      }
    }
  }

  if (hasDocument()) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", () => initAwnixWinControls(), { once: true });
    } else {
      initAwnixWinControls();
    }
  }

  return {
    SNAP_LAYOUT_OPTIONS,
    ensureModalDom,
    ensureSnapPopoverDom,
    showInputModal,
    showConfirmModal,
    closeAppWindow,
    minimizeAppWindow,
    maximizeAppWindow,
    snapAppWindow,
    initAwnixWinControls,
    init: initAwnixWinControls,
  };
});
