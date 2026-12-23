/* global window, module, requestAnimationFrame, setTimeout, clearTimeout */
/* tab-gestures.js -- shared 2-finger trackpad & mouse tab-bar gesture engine for
   AitherBrowser (browser-chrome.html) and AitherShell (terminal.html).

   Bindings (owner spec):
     - 2-finger horizontal swipe (|deltaX| > |deltaY|):
         Detent-accumulated cycle through tabs (activates prev/next tab + smooth
         scrollIntoView so the active tab never jumps off-screen).
     - 2-finger swipe DOWN (deltaY > threshold, |deltaY| > |deltaX|) on a tab:
         Two-step double-swipe close confirmation by default:
           1) 1st swipe DOWN arms that hovered tab (visual highlight + hint).
           2) 2nd deliberate swipe DOWN on the same tab after a finger-lift pause
              and within closeConfirmWindowMs confirms and closes it.
         Single-flick kinetic coasting never self-confirms, and pinned tabs are
         refused immediately on the first swipe.
     - 2-finger swipe UP (deltaY < -threshold, |deltaY| > |deltaX|) on tab bar:
         Opens a new tab (with cooldown so one flick opens ONE tab).
     - Middle-click on any tab: closes that tab immediately (respecting pinned tabs).
     - Double-click on empty tab bar space: opens a new tab.
     - e.preventDefault() on handled wheel events so the page below never scrolls.

   Plain UMD-style script (no bundler): pages read window.AitherTabGestures, and
   Node unit tests load it via require("./tab-gestures.js") -> globalThis.AitherTabGestures. */
(function (root) {
  "use strict";

  var DEFAULTS = Object.freeze({
    horizontalThreshold: 48,
    verticalThreshold: 60,
    axisBias: 1.15,
    idleResetMs: 220,
    stepCooldownMs: 85,
    verticalCooldownMs: 450,
    axisSwitchGuardMs: 180,
    requireDoubleSwipeClose: true,
    closeConfirmWindowMs: 2000,
    closeConfirmMinGapMs: 260,
    closeConfirmPauseMs: 110,
    wrap: true,
  });

  /**
   * Pick the next/previous tab id in `tabIds` relative to `currentId`.
   * @param {Array<string|number>} tabIds
   * @param {string|number|null|undefined} currentId
   * @param {number} dir +1 for next, -1 for previous
   * @param {{wrap?: boolean}} [opts]
   * @returns {string|number|null}
   */
  function cycleTabId(tabIds, currentId, dir, opts) {
    var list = Array.isArray(tabIds) ? tabIds : [];
    if (list.length < 2) return null;
    var step = dir >= 0 ? 1 : -1;
    var wrap = !(opts && opts.wrap === false);
    var idx = list.indexOf(currentId);
    if (idx < 0) {
      return step > 0 ? list[0] : list[list.length - 1];
    }
    var nextIdx = idx + step;
    if (wrap) {
      nextIdx = (nextIdx + list.length) % list.length;
    } else {
      if (nextIdx < 0) nextIdx = 0;
      if (nextIdx >= list.length) nextIdx = list.length - 1;
      if (nextIdx === idx) return null;
    }
    return list[nextIdx];
  }

  /**
   * Pure, deterministic gesture state machine for wheel events over a tab bar.
   * Accepts injectable timestamps (`event.now` or `event.timeStamp`) for unit tests.
   */
  function createTabGestureEngine(options) {
    var cfg = Object.assign({}, DEFAULTS, options || {});
    var accX = 0;
    var accY = 0;
    var lastEventAt = -1;
    var lockedAxis = null; // "x" | "y" | null
    var lastStepAt = -1;
    var lastVerticalAt = -1;
    var armedCloseTabId = null;
    var armedCloseAt = -1;
    var armedCloseGestureEnded = false;

    function disarmClose(reason) {
      if (armedCloseTabId === null) return null;
      var prevId = armedCloseTabId;
      armedCloseTabId = null;
      armedCloseAt = -1;
      armedCloseGestureEnded = false;
      var res = {
        type: "close-disarmed",
        targetId: prevId,
        reason: reason || "manual",
      };
      if (typeof cfg.onCloseDisarmed === "function") cfg.onCloseDisarmed(res);
      return res;
    }

    function reset() {
      accX = 0;
      accY = 0;
      lastEventAt = -1;
      lockedAxis = null;
      lastStepAt = -1;
      lastVerticalAt = -1;
      armedCloseTabId = null;
      armedCloseAt = -1;
      armedCloseGestureEnded = false;
    }

    function state() {
      return {
        accX: accX,
        accY: accY,
        lockedAxis: lockedAxis,
        lastEventAt: lastEventAt,
        lastStepAt: lastStepAt,
        lastVerticalAt: lastVerticalAt,
        armedCloseTabId: armedCloseTabId,
        armedCloseAt: armedCloseAt,
        armedCloseGestureEnded: armedCloseGestureEnded,
      };
    }

    /**
     * Process one wheel sample.
     * @param {{
     *   deltaX?: number,
     *   deltaY?: number,
     *   ctrlKey?: boolean,
     *   metaKey?: boolean,
     *   hoveredTabId?: string|number|null,
     *   hoveredPinned?: boolean,
     *   activeTabId?: string|number|null,
     *   tabIds?: Array<string|number>,
     *   now?: number,
     *   timeStamp?: number
     * }} ev
     */
    function onWheel(ev) {
      if (!ev || ev.ctrlKey || ev.metaKey) return null;
      var dx = Number(ev.deltaX) || 0;
      var dy = Number(ev.deltaY) || 0;
      if (dx === 0 && dy === 0) return null;

      var now = Number.isFinite(ev.now)
        ? ev.now
        : (Number.isFinite(ev.timeStamp) && ev.timeStamp > 0 ? ev.timeStamp : Date.now());

      var gapMs = lastEventAt >= 0 ? (now - lastEventAt) : Infinity;

      if (armedCloseTabId !== null) {
        if ((now - armedCloseAt) > cfg.closeConfirmWindowMs) {
          disarmClose("expired");
        } else if (!armedCloseGestureEnded && gapMs >= cfg.closeConfirmPauseMs) {
          armedCloseGestureEnded = true;
          accY = 0;
        }
      }

      if (lastEventAt >= 0 && gapMs > cfg.idleResetMs) {
        accX = 0;
        accY = 0;
        lockedAxis = null;
      }
      lastEventAt = now;

      var absX = Math.abs(dx);
      var absY = Math.abs(dy);
      var isHoriz = absX > 0 && (absY === 0 || absX >= absY * cfg.axisBias);
      var isVert = absY > 0 && (absX === 0 || absY >= absX * cfg.axisBias);
      if (!isHoriz && !isVert) return null;

      if (lockedAxis === null) {
        lockedAxis = isHoriz ? "x" : "y";
      } else if (lockedAxis === "x" && isVert) {
        // Only unlock from horizontal to vertical when unmistakably vertical and little X accrued.
        if (absY >= absX * 2 && Math.abs(accX) < cfg.horizontalThreshold * 0.5) {
          lockedAxis = "y";
          accX = 0;
        } else {
          return null;
        }
      } else if (lockedAxis === "y" && isHoriz) {
        // Guard against flick-tail drift immediately after a vertical action.
        var pastGuard = lastVerticalAt < 0 || (now - lastVerticalAt) >= cfg.axisSwitchGuardMs;
        if (pastGuard && absX >= absY * 2 && Math.abs(accY) < cfg.verticalThreshold * 0.5) {
          lockedAxis = "x";
          accY = 0;
        } else {
          return null;
        }
      }

      if (lockedAxis === "x") {
        if (!isHoriz) return null;
        if (lastStepAt >= 0 && (now - lastStepAt) < cfg.stepCooldownMs) return null;
        if ((dx > 0 && accX < 0) || (dx < 0 && accX > 0)) accX = 0;
        accX += dx;
        if (Math.abs(accX) < cfg.horizontalThreshold) return null;

        var dir = accX > 0 ? 1 : -1;
        accX = 0;
        accY = 0;
        lastStepAt = now;

        var list = Array.isArray(ev.tabIds) ? ev.tabIds : [];
        var targetId = cycleTabId(list, ev.activeTabId, dir, { wrap: cfg.wrap });
        if (targetId == null) {
          if (typeof cfg.onCycleFallback === "function") {
            if (armedCloseTabId !== null) disarmClose("other-gesture");
            var fbResult = { type: "cycle-fallback", dir: dir };
            cfg.onCycleFallback(fbResult);
            return fbResult;
          }
          return null;
        }

        if (armedCloseTabId !== null) disarmClose("other-gesture");

        var cycleResult = {
          type: "cycle",
          dir: dir,
          targetId: targetId,
          index: list.indexOf(targetId),
        };
        if (typeof cfg.onCycle === "function") cfg.onCycle(cycleResult);
        return cycleResult;
      }

      // Vertical axis
      if (!isVert) return null;
      if (armedCloseTabId !== null) {
        // Ignore continuous kinetic inertia from swipe 1 until the user lifts/pauses fingers.
        if (!armedCloseGestureEnded) return null;
        if (dy > 0) {
          if ((now - armedCloseAt) < cfg.closeConfirmMinGapMs) return null;
        } else if (lastVerticalAt >= 0 && (now - lastVerticalAt) < cfg.verticalCooldownMs) {
          return null;
        }
      } else if (lastVerticalAt >= 0 && (now - lastVerticalAt) < cfg.verticalCooldownMs) {
        return null;
      }
      if ((dy > 0 && accY < 0) || (dy < 0 && accY > 0)) accY = 0;
      accY += dy;

      if (accY >= cfg.verticalThreshold) {
        accY = 0;
        accX = 0;
        lastVerticalAt = now;
        var closeTarget = ev.hoveredTabId != null ? ev.hoveredTabId : null;
        if (closeTarget == null) {
          if (armedCloseTabId !== null) disarmClose("no-target");
          return { type: "noop", reason: "no-target" };
        }
        if (ev.hoveredPinned) {
          if (armedCloseTabId !== null) disarmClose("switched");
          var blocked = { type: "close-blocked", reason: "pinned", targetId: closeTarget };
          if (typeof cfg.onCloseBlocked === "function") cfg.onCloseBlocked(blocked);
          return blocked;
        }
        if (!cfg.requireDoubleSwipeClose) {
          var singleCloseRes = { type: "close", targetId: closeTarget, confirmed: false };
          if (typeof cfg.onClose === "function") cfg.onClose(singleCloseRes);
          return singleCloseRes;
        }
        if (
          armedCloseTabId !== null &&
          String(armedCloseTabId) === String(closeTarget) &&
          (now - armedCloseAt) <= cfg.closeConfirmWindowMs
        ) {
          armedCloseTabId = null;
          armedCloseAt = -1;
          armedCloseGestureEnded = false;
          var closeRes = { type: "close", targetId: closeTarget, confirmed: true };
          if (typeof cfg.onClose === "function") cfg.onClose(closeRes);
          return closeRes;
        }
        if (armedCloseTabId !== null) disarmClose("switched");
        armedCloseTabId = closeTarget;
        armedCloseAt = now;
        armedCloseGestureEnded = false;
        var armRes = {
          type: "close-arm",
          targetId: closeTarget,
          confirmWindowMs: cfg.closeConfirmWindowMs,
        };
        if (typeof cfg.onCloseArm === "function") cfg.onCloseArm(armRes);
        return armRes;
      }

      if (accY <= -cfg.verticalThreshold) {
        accY = 0;
        accX = 0;
        lastVerticalAt = now;
        if (armedCloseTabId !== null) disarmClose("other-gesture");
        var newRes = { type: "new-tab" };
        if (typeof cfg.onNewTab === "function") cfg.onNewTab(newRes);
        return newRes;
      }

      return null;
    }

    return {
      onWheel: onWheel,
      disarmClose: disarmClose,
      reset: reset,
      state: state,
      config: cfg,
    };
  }

  /**
   * Smoothly scroll a tab element into view inside its scrollable strip.
   */
  function scrollTabIntoView(tabEl) {
    if (!tabEl || typeof tabEl.scrollIntoView !== "function") return;
    try {
      tabEl.scrollIntoView({ inline: "nearest", block: "nearest", behavior: "smooth" });
    } catch {
      try { tabEl.scrollIntoView(); } catch { /* detached */ }
    }
  }

  /**
   * Briefly flash a CSS class on an element for gesture feedback.
   */
  function flashClass(el, cls, ms) {
    if (!el || !el.classList) return;
    el.classList.remove(cls);
    el.classList.add(cls);
    if (el.__gestureFlashTimer) clearTimeout(el.__gestureFlashTimer);
    el.__gestureFlashTimer = setTimeout(function () {
      if (el && el.classList) el.classList.remove(cls);
      el.__gestureFlashTimer = null;
    }, ms || 260);
  }

  /**
   * Wire 2-finger trackpad gestures + middle-click close + double-click new tab
   * onto a tab strip element.
   */
  function attachTabGestures(stripEl, options) {
    if (!stripEl) return { engine: createTabGestureEngine(), detach: function () {} };
    var opts = options || {};
    var tabSelector = opts.tabSelector || ".tab";
    var getTabId = opts.getTabId || function (el) { return el && el.dataset ? el.dataset.id : null; };
    var isPinned = opts.isPinned || function (el) { return Boolean(el && el.classList && el.classList.contains("pinned")); };
    var getTabIds = opts.getTabIds || function () {
      return Array.from(stripEl.querySelectorAll(tabSelector)).map(getTabId).filter(function (v) { return v != null; });
    };
    var getActiveTabId = opts.getActiveTabId || function () {
      var activeEl = stripEl.querySelector(tabSelector + ".active");
      return activeEl ? getTabId(activeEl) : null;
    };
    var findTabEl = opts.findTabEl || function (id) {
      var all = stripEl.querySelectorAll(tabSelector);
      for (var i = 0; i < all.length; i += 1) {
        if (String(getTabId(all[i])) === String(id)) return all[i];
      }
      return null;
    };

    var armedTimer = null;
    var armedEl = null;

    function clearArmedClasses() {
      if (armedEl && armedEl.classList) {
        armedEl.classList.remove("gesture-close-armed");
        if (armedEl.dataset) delete armedEl.dataset.closeArmed;
      }
      armedEl = null;
      if (typeof stripEl.querySelectorAll === "function") {
        var leftovers = stripEl.querySelectorAll(tabSelector + ".gesture-close-armed");
        for (var i = 0; i < leftovers.length; i += 1) {
          if (leftovers[i] && leftovers[i].classList) leftovers[i].classList.remove("gesture-close-armed");
          if (leftovers[i] && leftovers[i].dataset) delete leftovers[i].dataset.closeArmed;
        }
      }
    }

    function clearArmedDom() {
      if (armedTimer) {
        clearTimeout(armedTimer);
        armedTimer = null;
      }
      clearArmedClasses();
    }

    function syncArmedDom() {
      var st = engine.state();
      if (st.armedCloseTabId === null) {
        clearArmedClasses();
        return false;
      }
      var el = findTabEl(st.armedCloseTabId);
      if (!el) {
        engine.disarmClose("gone");
        return false;
      }
      clearArmedClasses();
      if (el.classList) el.classList.add("gesture-close-armed");
      if (el.dataset) el.dataset.closeArmed = "1";
      armedEl = el;
      return true;
    }

    var engine = createTabGestureEngine(Object.assign({}, opts.engineOptions || {}, {
      onCycle: function (res) {
        if (typeof opts.onCycle === "function") opts.onCycle(res.targetId, res.dir, res);
        var focusTarget = function () {
          var el = findTabEl(res.targetId);
          if (el) {
            scrollTabIntoView(el);
            flashClass(el, "gesture-flash", 280);
          }
        };
        if (typeof requestAnimationFrame === "function") requestAnimationFrame(focusTarget);
        else focusTarget();
      },
      onCycleFallback: function (res) {
        if (typeof opts.onCycleFallback === "function") opts.onCycleFallback(res.dir, res);
      },
      onCloseArm: function (res) {
        clearArmedDom();
        var el = findTabEl(res.targetId);
        if (el && el.classList) {
          el.classList.add("gesture-close-armed");
          if (el.dataset) el.dataset.closeArmed = "1";
          armedEl = el;
        }
        var windowMs = res.confirmWindowMs || engine.config.closeConfirmWindowMs;
        armedTimer = setTimeout(function () {
          armedTimer = null;
          engine.disarmClose("expired");
        }, windowMs);
        if (typeof opts.onCloseArm === "function") opts.onCloseArm(res.targetId, windowMs, res);
      },
      onCloseDisarmed: function (res) {
        clearArmedDom();
        if (typeof opts.onCloseDisarmed === "function") opts.onCloseDisarmed(res.targetId, res.reason, res);
      },
      onClose: function (res) {
        clearArmedDom();
        if (typeof opts.onClose === "function") opts.onClose(res.targetId, res);
      },
      onCloseBlocked: function (res) {
        var el = findTabEl(res.targetId);
        if (el) flashClass(el, "gesture-blocked", 360);
        if (typeof opts.onCloseBlocked === "function") opts.onCloseBlocked(res.targetId, res.reason, res);
      },
      onNewTab: function (res) {
        if (typeof opts.onNewTab === "function") opts.onNewTab(res);
      },
    }));

    function onWheelDom(e) {
      if (e.ctrlKey || e.metaKey) return;
      if (!e.deltaX && !e.deltaY) return;
      e.preventDefault();
      var tabEl = e.target && typeof e.target.closest === "function" ? e.target.closest(tabSelector) : null;
      var hoveredTabId = tabEl ? getTabId(tabEl) : null;
      var hoveredPinned = tabEl ? Boolean(isPinned(tabEl, hoveredTabId)) : false;
      engine.onWheel({
        deltaX: e.deltaX,
        deltaY: e.deltaY,
        ctrlKey: e.ctrlKey,
        metaKey: e.metaKey,
        hoveredTabId: hoveredTabId,
        hoveredPinned: hoveredPinned,
        activeTabId: getActiveTabId(),
        tabIds: getTabIds(),
        now: Number.isFinite(e.now) ? e.now : Date.now(),
      });
    }

    function onClick() {
      engine.disarmClose("click");
    }

    function onMouseDown(e) {
      if (e.button !== 1) return;
      var tabEl = e.target && typeof e.target.closest === "function" ? e.target.closest(tabSelector) : null;
      if (tabEl) e.preventDefault(); // suppress middle-click autoscroll
    }

    function onAuxClick(e) {
      if (e.button !== 1) return;
      var tabEl = e.target && typeof e.target.closest === "function" ? e.target.closest(tabSelector) : null;
      if (!tabEl) return;
      e.preventDefault();
      engine.disarmClose("middle-click");
      var id = getTabId(tabEl);
      if (id == null) return;
      if (isPinned(tabEl, id)) {
        flashClass(tabEl, "gesture-blocked", 360);
        if (typeof opts.onCloseBlocked === "function") opts.onCloseBlocked(id, "pinned", { type: "close-blocked", reason: "pinned", targetId: id });
        return;
      }
      if (typeof opts.onClose === "function") opts.onClose(id, { type: "close", targetId: id, via: "middle-click" });
    }

    function onDblClick(e) {
      if (opts.enableDblClickNewTab === false) return;
      var onTab = e.target && typeof e.target.closest === "function" && e.target.closest(tabSelector);
      var onButton = e.target && typeof e.target.closest === "function" && e.target.closest("button, input, select, textarea");
      if (onTab || onButton) return;
      if (typeof opts.isEmptyTarget === "function" && !opts.isEmptyTarget(e.target)) return;
      engine.disarmClose("other-gesture");
      if (typeof opts.onNewTab === "function") opts.onNewTab({ type: "new-tab", via: "dblclick" });
    }

    stripEl.addEventListener("wheel", onWheelDom, { passive: false });
    stripEl.addEventListener("click", onClick, true);
    stripEl.addEventListener("mousedown", onMouseDown);
    stripEl.addEventListener("auxclick", onAuxClick);
    if (opts.enableDblClickNewTab !== false) {
      stripEl.addEventListener("dblclick", onDblClick);
    }

    var dblTarget = opts.dblClickContainer && opts.dblClickContainer !== stripEl ? opts.dblClickContainer : null;
    if (dblTarget && opts.enableDblClickNewTab !== false) {
      dblTarget.addEventListener("dblclick", onDblClick);
    }

    function detach() {
      clearArmedDom();
      stripEl.removeEventListener("wheel", onWheelDom);
      stripEl.removeEventListener("click", onClick, true);
      stripEl.removeEventListener("mousedown", onMouseDown);
      stripEl.removeEventListener("auxclick", onAuxClick);
      stripEl.removeEventListener("dblclick", onDblClick);
      if (dblTarget) dblTarget.removeEventListener("dblclick", onDblClick);
    }

    return { engine: engine, syncArmedDom: syncArmedDom, detach: detach };
  }

  /**
   * Detect whether visible terminal viewport lines contain an active inner TUI tab bar
   * (e.g. awsh / aither-tui's `◈ 1:Tab 1 ○  2:... [+]  ⚡ ... │ Ctrl+O cockpit` strip).
   * Pure function for deterministic unit tests and zero false positives on normal shell output.
   * @param {Array<string>} lines
   * @returns {boolean}
   */
  function detectInnerTuiTabBar(lines) {
    if (!Array.isArray(lines)) return false;
    for (var i = 0; i < lines.length; i += 1) {
      var line = String(lines[i] || "");
      if (!line) continue;
      if (line.indexOf("[+]") >= 0 && (/[◈⚡]/.test(line) || /\b\d+:/.test(line) || /cockpit/i.test(line))) {
        return true;
      }
      if (/\b1:[^\r\n]{1,40}\b2:/.test(line) && (/[◈●○⚡]/.test(line) || line.indexOf("[+]") >= 0)) {
        return true;
      }
    }
    return false;
  }

  /**
   * Horizontal-only 2-finger touchpad swipe detector for terminal viewports (`#panes`).
   * Never intercepts vertical wheel events so xterm.js vertical scrollback stays 100% native.
   */
  function createHorizontalPaneSwipe(options) {
    var opts = options || {};
    var threshold = Number.isFinite(opts.horizontalThreshold) ? opts.horizontalThreshold : 52;
    var axisBias = Number.isFinite(opts.axisBias) ? opts.axisBias : 1.45;
    var stepCooldownMs = Number.isFinite(opts.stepCooldownMs) ? opts.stepCooldownMs : 140;
    var idleResetMs = Number.isFinite(opts.idleResetMs) ? opts.idleResetMs : 220;
    var accX = 0;
    var lastEventAt = -1;
    var lastStepAt = -1;
    var locked = null; // "x" | "y" | null

    function reset() {
      accX = 0;
      lastEventAt = -1;
      lastStepAt = -1;
      locked = null;
    }

    function onWheel(ev) {
      if (!ev || ev.ctrlKey || ev.metaKey) return { consumed: false, swipe: null };
      var dx = Number(ev.deltaX) || 0;
      var dy = Number(ev.deltaY) || 0;
      if (dx === 0 && dy === 0) return { consumed: false, swipe: null };

      var now = Number.isFinite(ev.now)
        ? ev.now
        : (Number.isFinite(ev.timeStamp) && ev.timeStamp > 0 ? ev.timeStamp : Date.now());
      if (lastEventAt >= 0 && (now - lastEventAt) > idleResetMs) {
        accX = 0;
        locked = null;
      }
      lastEventAt = now;

      var absX = Math.abs(dx);
      var absY = Math.abs(dy);
      var isHoriz = absX > 0 && (absY === 0 || absX >= absY * axisBias);
      var isVert = absY > 0 && (absX === 0 || absY >= absX * 1.1);

      if (locked === null) {
        if (isHoriz) locked = "x";
        else if (isVert) locked = "y";
        else return { consumed: false, swipe: null };
      }
      if (locked === "y") {
        accX = 0;
        return { consumed: false, swipe: null };
      }
      if (!isHoriz) {
        return { consumed: false, swipe: null };
      }

      if (lastStepAt >= 0 && (now - lastStepAt) < stepCooldownMs) {
        return { consumed: true, swipe: null };
      }
      if ((dx > 0 && accX < 0) || (dx < 0 && accX > 0)) accX = 0;
      accX += dx;
      if (Math.abs(accX) < threshold) {
        return { consumed: true, swipe: null };
      }

      var dir = accX > 0 ? 1 : -1;
      accX = 0;
      lastStepAt = now;
      var swipe = { type: "swipe", dir: dir };
      if (typeof opts.onSwipe === "function") opts.onSwipe(swipe);
      return { consumed: true, swipe: swipe };
    }

    return { onWheel: onWheel, reset: reset };
  }

  var api = Object.freeze({
    DEFAULTS: DEFAULTS,
    cycleTabId: cycleTabId,
    createTabGestureEngine: createTabGestureEngine,
    attachTabGestures: attachTabGestures,
    scrollTabIntoView: scrollTabIntoView,
    detectInnerTuiTabBar: detectInnerTuiTabBar,
    createHorizontalPaneSwipe: createHorizontalPaneSwipe,
  });

  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.AitherTabGestures = api;
}(typeof window !== "undefined" ? window : globalThis));
