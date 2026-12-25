/* global window, document, fetch, setTimeout, performance, module */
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
    root.initAwnixWinControls = api.initAwnixWinControls;
    root.awkitWinControls = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : this), function (root) {
  "use strict";

  let activeModalClose = null;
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
        setTimeout(() => { inpEl.focus(); inpEl.select(); }, 0);
      } else {
        setTimeout(() => { okBtn.focus(); }, 0);
      }
    });
  }

  function showInputModal(opts) {
    return openAwnixModal(Object.assign({ input: true, confirmLabel: "Save" }, opts || {}));
  }

  function showConfirmModal(opts) {
    return openAwnixModal(Object.assign({ input: false, confirmLabel: "Confirm" }, opts || {})).then((v) => v === true);
  }

  async function postLinuxWin(action) {
    if (!isHttpOrigin() || typeof fetch !== "function") return false;
    try {
      const resp = await fetch(`/api/win/${action}`, { method: "POST", body: "{}" });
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

  function closeAppWindow(opts) {
    return dispatchWinAction("close", opts);
  }

  function minimizeAppWindow(opts) {
    return dispatchWinAction("minimize", opts);
  }

  function maximizeAppWindow(opts) {
    return dispatchWinAction("maximize", opts);
  }

  function bindGlobalKeys() {
    if (globalKeyBound || !hasDocument()) return;
    globalKeyBound = true;
    document.addEventListener("keydown", (e) => {
      const key = String(e.key || "").toLowerCase();
      if (e.key === "Escape" && activeModalClose) {
        e.preventDefault();
        e.stopImmediatePropagation();
        activeModalClose(null);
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
    if (!hasDocument() || !selector) return;
    const el = document.querySelector(selector);
    if (!el || el.dataset.awnixBound) return;
    el.dataset.awnixBound = "1";
    el.addEventListener("click", (ev) => {
      if (opts && opts.stopPropagation) ev.stopPropagation();
      void dispatchWinAction(action);
    });
  }

  function initAwnixWinControls(opts) {
    if (opts && typeof opts === "object") {
      activeOpts = Object.assign({}, activeOpts, opts);
    }
    if (!hasDocument()) return;
    bindGlobalKeys();

    bindButton(activeOpts.minBtnSelector || "#btn-win-min", "minimize", activeOpts);
    bindButton(activeOpts.maxBtnSelector || "#btn-win-max", "maximize", activeOpts);
    bindButton(activeOpts.closeBtnSelector || "#btn-win-close", "close", activeOpts);

    if (isHttpOrigin() || activeOpts.enableDrag === true) {
      const dragSel = activeOpts.dragSelector || (root && root.AWNIX_DRAG_SELECTOR) || "[data-awnix-drag], .topbar, header";
      const bar = document.querySelector(dragSel);
      if (bar && !bar.dataset.awnixDragBound) {
        bar.dataset.awnixDragBound = "1";
        bar.style.cursor = "grab";
        bar.style.userSelect = "none";
        const interactiveSel = activeOpts.interactiveSelector
          || "button,input,select,textarea,a,.win-controls,.crumb,.crumbs,.path-bar,.path-bar-wrap,[data-no-drag]";
        let pointerDown = false;
        let dragStarted = false;
        let lastSend = 0;
        let pid = null;
        let startX = 0;
        let startY = 0;

        bar.addEventListener("pointerdown", (e) => {
          if (e.button !== 0 || (e.target && e.target.closest && e.target.closest(interactiveSel))) return;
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
            bar.style.cursor = "grabbing";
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
          bar.style.cursor = "grab";
          if (pid !== null) {
            try { bar.releasePointerCapture(pid); } catch { /* ignore */ }
            pid = null;
          }
        };
        bar.addEventListener("pointerup", endDrag);
        bar.addEventListener("pointercancel", endDrag);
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
    ensureModalDom,
    showInputModal,
    showConfirmModal,
    closeAppWindow,
    minimizeAppWindow,
    maximizeAppWindow,
    initAwnixWinControls,
    init: initAwnixWinControls,
  };
});
