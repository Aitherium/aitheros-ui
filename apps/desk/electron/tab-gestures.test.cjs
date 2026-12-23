"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

require("./tab-gestures.js");
const {
  DEFAULTS,
  cycleTabId,
  createTabGestureEngine,
  attachTabGestures,
  detectInnerTuiTabBar,
  createHorizontalPaneSwipe,
} = globalThis.AitherTabGestures;

test("cycleTabId supports both wrap (default) and clamp modes", () => {
  const ids = ["a", "b", "c"];
  assert.equal(cycleTabId(ids, "a", 1), "b");
  assert.equal(cycleTabId(ids, "c", 1), "a", "wraps forward from last to first");
  assert.equal(cycleTabId(ids, "a", -1), "c", "wraps backward from first to last");

  assert.equal(cycleTabId(ids, "c", 1, { wrap: false }), null, "clamps at end");
  assert.equal(cycleTabId(ids, "a", -1, { wrap: false }), null, "clamps at start");
  assert.equal(cycleTabId(ids, "b", -1, { wrap: false }), "a");
  assert.equal(cycleTabId(["only"], "only", 1), null, "single tab does not cycle");
  assert.equal(cycleTabId([], null, 1), null);
});

test("2-finger horizontal swipe accumulates deltaX across events, respects dominant axis & cooldown", () => {
  const cycled = [];
  const engine = createTabGestureEngine({
    horizontalThreshold: 48,
    stepCooldownMs: 80,
    onCycle: (res) => cycled.push(res),
  });
  const tabIds = [1, 2, 3, 4];

  // Sub-threshold increments accumulate cleanly
  assert.equal(engine.onWheel({ deltaX: 20, deltaY: 0, activeTabId: 1, tabIds, now: 100 }), null);
  assert.equal(engine.onWheel({ deltaX: 20, deltaY: 3, activeTabId: 1, tabIds, now: 116 }), null);
  const step1 = engine.onWheel({ deltaX: 15, deltaY: 2, activeTabId: 1, tabIds, now: 132 });
  assert.deepEqual(step1, { type: "cycle", dir: 1, targetId: 2, index: 1 });

  // Trailing inertia within stepCooldownMs is ignored (prevents uncontrollable fly-by)
  assert.equal(engine.onWheel({ deltaX: 90, deltaY: 0, activeTabId: 2, tabIds, now: 160 }), null);

  // After cooldown, leftward swipe cycles back to tab 1
  const step2 = engine.onWheel({ deltaX: -52, deltaY: 4, activeTabId: 2, tabIds, now: 240 });
  assert.deepEqual(step2, { type: "cycle", dir: -1, targetId: 1, index: 0 });

  // Another leftward swipe wraps to tab 4
  const step3 = engine.onWheel({ deltaX: -50, deltaY: 0, activeTabId: 1, tabIds, now: 350 });
  assert.deepEqual(step3, { type: "cycle", dir: -1, targetId: 4, index: 3 });

  assert.equal(cycled.length, 3);
});

test("dominant-axis filtering ignores ambiguous diagonal jitter and locks axis mid-gesture", () => {
  const engine = createTabGestureEngine({ horizontalThreshold: 48, verticalThreshold: 60 });
  const tabIds = ["t1", "t2", "t3"];

  // Equal X & Y (exact diagonal) does not fire either axis
  assert.equal(engine.onWheel({ deltaX: 70, deltaY: 70, activeTabId: "t1", hoveredTabId: "t2", tabIds, now: 100 }), null);

  // Start horizontal gesture (|dx| > |dy| * bias) -> locks axis to X
  assert.equal(engine.onWheel({ deltaX: 30, deltaY: 5, activeTabId: "t1", hoveredTabId: "t2", tabIds, now: 500 }), null);
  // Slight vertical wobble mid-horizontal swipe MUST NOT accidentally close the tab
  assert.equal(engine.onWheel({ deltaX: 10, deltaY: 65, activeTabId: "t1", hoveredTabId: "t2", tabIds, now: 516 }), null);
  // Continuing horizontal finishes the cycle cleanly
  const r = engine.onWheel({ deltaX: 24, deltaY: 2, activeTabId: "t1", hoveredTabId: "t2", tabIds, now: 532 });
  assert.equal(r.type, "cycle");
  assert.equal(r.targetId, "t2");
});

test("2-finger swipe DOWN requires deliberate double-swipe confirmation within window (blocks single-flick inertia)", () => {
  const armed = [];
  const disarmed = [];
  const closed = [];
  const blocked = [];
  const engine = createTabGestureEngine({
    verticalThreshold: 60,
    verticalCooldownMs: 450,
    closeConfirmWindowMs: 2000,
    closeConfirmMinGapMs: 260,
    closeConfirmPauseMs: 110,
    onCloseArm: (r) => armed.push(r),
    onCloseDisarmed: (r) => disarmed.push(r),
    onClose: (r) => closed.push(r),
    onCloseBlocked: (r) => blocked.push(r),
  });
  const tabIds = [10, 20, 30];

  // Small vertical jitter under threshold does not arm or close
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: 30, hoveredTabId: 20, activeTabId: 10, tabIds, now: 1000 }), null);

  // 1st swipe DOWN arms the HOVERED tab (20), does NOT close it yet
  const rArm = engine.onWheel({ deltaX: 2, deltaY: 35, hoveredTabId: 20, activeTabId: 10, tabIds, now: 1016 });
  assert.deepEqual(rArm, { type: "close-arm", targetId: 20, confirmWindowMs: 2000 });
  assert.equal(closed.length, 0);
  assert.equal(armed.length, 1);
  assert.equal(engine.state().armedCloseTabId, 20);

  // Continuous kinetic inertia tail (every 16ms for 600ms+) NEVER self-confirms close
  for (let t = 1032; t <= 1640; t += 16) {
    assert.equal(engine.onWheel({ deltaX: 0, deltaY: 35, hoveredTabId: 20, activeTabId: 10, tabIds, now: t }), null);
  }
  assert.equal(closed.length, 0, "continuous single-flick momentum must never confirm close");

  // Finger-lift pause (>= 110ms) + 2nd deliberate swipe DOWN on SAME tab within window confirms close
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: 35, hoveredTabId: 20, activeTabId: 10, tabIds, now: 1850 }), null);
  const rConfirm = engine.onWheel({ deltaX: 0, deltaY: 35, hoveredTabId: 20, activeTabId: 10, tabIds, now: 1866 });
  assert.deepEqual(rConfirm, { type: "close", targetId: 20, confirmed: true });
  assert.deepEqual(closed.map((c) => c.targetId), [20]);
  assert.equal(engine.state().armedCloseTabId, null);

  // Momentum tail after confirmed close does NOT arm or close the next tab
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: 80, hoveredTabId: 30, activeTabId: 10, tabIds: [10, 30], now: 1950 }), null);
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: 80, hoveredTabId: 30, activeTabId: 10, tabIds: [10, 30], now: 2200 }), null);
  assert.equal(engine.state().armedCloseTabId, null);
  assert.deepEqual(closed.map((c) => c.targetId), [20]);

  // Swiping down on a PINNED tab is refused immediately on 1st swipe (never arms)
  const rPin = engine.onWheel({ deltaX: 0, deltaY: 75, hoveredTabId: 10, hoveredPinned: true, activeTabId: 10, tabIds: [10, 30], now: 2500 });
  assert.deepEqual(rPin, { type: "close-blocked", reason: "pinned", targetId: 10 });
  assert.equal(blocked.length, 1);

  // Swiping down over empty tab bar space (hoveredTabId: null) is a safe noop
  const rEmpty = engine.onWheel({ deltaX: 0, deltaY: 80, hoveredTabId: null, activeTabId: 10, tabIds: [10, 30], now: 3100 });
  assert.deepEqual(rEmpty, { type: "noop", reason: "no-target" });
  assert.deepEqual(closed.map((c) => c.targetId), [20]);
  assert.equal(disarmed.length, 0);
});

test("double-swipe close disarms cleanly on expiry, tab switch, horizontal cycle, and swipe UP", () => {
  const disarmed = [];
  const closed = [];
  const engine = createTabGestureEngine({
    verticalThreshold: 60,
    horizontalThreshold: 48,
    closeConfirmWindowMs: 1500,
    closeConfirmMinGapMs: 260,
    closeConfirmPauseMs: 110,
    onCloseDisarmed: (r) => disarmed.push(r),
    onClose: (r) => closed.push(r.targetId),
  });
  const tabIds = ["a", "b", "c"];

  // 1) Expiry: arm "a" at t=1000, wait past 1500ms -> t=2700 disarms expired & re-arms (does NOT close!)
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: 70, hoveredTabId: "a", activeTabId: "a", tabIds, now: 1000 }).type, "close-arm");
  const rExpired = engine.onWheel({ deltaX: 0, deltaY: 70, hoveredTabId: "a", activeTabId: "a", tabIds, now: 2700 });
  assert.equal(rExpired.type, "close-arm");
  assert.deepEqual(disarmed[0], { type: "close-disarmed", targetId: "a", reason: "expired" });
  assert.equal(closed.length, 0);

  // 2) Different tab: armed on "a" at t=2700, pause + swipe down on "b" at t=3100 -> disarms "a", arms "b"
  const rSwitch = engine.onWheel({ deltaX: 0, deltaY: 70, hoveredTabId: "b", activeTabId: "a", tabIds, now: 3100 });
  assert.deepEqual(rSwitch, { type: "close-arm", targetId: "b", confirmWindowMs: 1500 });
  assert.deepEqual(disarmed[1], { type: "close-disarmed", targetId: "a", reason: "switched" });
  assert.equal(closed.length, 0);

  // 3) Horizontal cycle disarms "b"
  const rCycle = engine.onWheel({ deltaX: 60, deltaY: 0, hoveredTabId: "b", activeTabId: "a", tabIds, now: 3500 });
  assert.equal(rCycle.type, "cycle");
  assert.deepEqual(disarmed[2], { type: "close-disarmed", targetId: "b", reason: "other-gesture" });

  // 4) Swipe UP new-tab disarms an armed tab
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: 70, hoveredTabId: "c", activeTabId: "b", tabIds, now: 4100 }).type, "close-arm");
  const rUp = engine.onWheel({ deltaX: 0, deltaY: -70, hoveredTabId: "c", activeTabId: "b", tabIds, now: 4700 });
  assert.equal(rUp.type, "new-tab");
  assert.deepEqual(disarmed[3], { type: "close-disarmed", targetId: "c", reason: "other-gesture" });
  assert.equal(closed.length, 0);

  // 5) Opt-out requireDoubleSwipeClose: false preserves immediate single-swipe close
  const immediateClosed = [];
  const fastEngine = createTabGestureEngine({
    requireDoubleSwipeClose: false,
    onClose: (r) => immediateClosed.push(r),
  });
  const rFast = fastEngine.onWheel({ deltaX: 0, deltaY: 70, hoveredTabId: "a", activeTabId: "a", tabIds, now: 100 });
  assert.deepEqual(rFast, { type: "close", targetId: "a", confirmed: false });
  assert.equal(immediateClosed.length, 1);
});

test("2-finger swipe UP on the tab bar opens ONE new tab with cooldown, and ctrl/meta wheel is ignored", () => {
  let opened = 0;
  const engine = createTabGestureEngine({
    verticalThreshold: 60,
    verticalCooldownMs: 450,
    onNewTab: () => { opened += 1; },
  });

  // Ctrl+wheel (pinch zoom) must be ignored
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: -120, ctrlKey: true, now: 100 }), null);
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: -120, metaKey: true, now: 120 }), null);
  assert.equal(opened, 0);

  // Deliberate 2-finger swipe UP opens ONE new tab
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: -32, now: 500 }), null);
  const r1 = engine.onWheel({ deltaX: 0, deltaY: -34, now: 516 });
  assert.deepEqual(r1, { type: "new-tab" });
  assert.equal(opened, 1);

  // Momentum tail within cooldown does NOT open a second tab
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: -90, now: 600 }), null);
  assert.equal(engine.onWheel({ deltaX: 0, deltaY: -90, now: 900 }), null);
  assert.equal(opened, 1);

  // After cooldown, another deliberate swipe UP opens another tab
  const r2 = engine.onWheel({ deltaX: 0, deltaY: -70, now: 1050 });
  assert.deepEqual(r2, { type: "new-tab" });
  assert.equal(opened, 2);
});

test("attachTabGestures wires preventDefault, middle-click close, dblclick new-tab, and smooth scroll", () => {
  const listeners = new Map();
  const makeClassList = (initial = []) => {
    const set = new Set(initial);
    return {
      add: (c) => set.add(c),
      remove: (c) => set.delete(c),
      contains: (c) => set.has(c),
    };
  };
  const scrolled = [];
  const mkTab = (id, { active = false, pinned = false } = {}) => ({
    dataset: { id: String(id) },
    classList: makeClassList(["tab"].concat(active ? ["active"] : [], pinned ? ["pinned"] : [])),
    scrollIntoView: (arg) => scrolled.push({ id, arg }),
    closest(sel) { return sel === ".tab" ? this : null; },
  });
  const tab1 = mkTab(1, { active: true, pinned: true });
  const tab2 = mkTab(2, {});
  const stripEl = {
    addEventListener(type, fn) { listeners.set(type, fn); },
    removeEventListener(type) { listeners.delete(type); },
    querySelectorAll() { return [tab1, tab2]; },
    querySelector() { return tab1; },
  };

  const events = [];
  const binding = attachTabGestures(stripEl, {
    getTabId: (el) => Number(el.dataset.id),
    getTabIds: () => [1, 2],
    getActiveTabId: () => 1,
    onCycle: (id, dir) => events.push(["cycle", id, dir]),
    onCloseArm: (id) => events.push(["arm", id]),
    onCloseDisarmed: (id, reason) => events.push(["disarm", id, reason]),
    onClose: (id) => events.push(["close", id]),
    onCloseBlocked: (id, reason) => events.push(["blocked", id, reason]),
    onNewTab: () => events.push(["new-tab"]),
    engineOptions: { horizontalThreshold: 40, verticalThreshold: 50, closeConfirmWindowMs: 2000 },
  });

  // Wheel horizontal calls preventDefault() and cycles + scrolls smoothly into view
  let prevented = false;
  listeners.get("wheel")({
    deltaX: 55,
    deltaY: 0,
    target: tab1,
    now: 1000,
    preventDefault: () => { prevented = true; },
  });
  assert.equal(prevented, true, "wheel over tab strip prevents page scroll underneath");
  assert.deepEqual(events[0], ["cycle", 2, 1]);
  assert.equal(scrolled.length, 1);
  assert.equal(scrolled[0].id, 2);
  assert.equal(scrolled[0].arg.inline, "nearest");
  assert.equal(scrolled[0].arg.behavior, "smooth");

  // 1st 2-finger swipe DOWN arms tab2 with .gesture-close-armed (does NOT close)
  listeners.get("wheel")({ deltaX: 0, deltaY: 60, target: tab2, now: 1500, preventDefault: () => {} });
  assert.deepEqual(events[1], ["arm", 2]);
  assert.equal(tab2.classList.contains("gesture-close-armed"), true);
  assert.equal(tab2.dataset.closeArmed, "1");

  // 2nd 2-finger swipe DOWN on tab2 within window confirms close & clears armed class
  listeners.get("wheel")({ deltaX: 0, deltaY: 60, target: tab2, now: 1900, preventDefault: () => {} });
  assert.deepEqual(events[2], ["close", 2]);
  assert.equal(tab2.classList.contains("gesture-close-armed"), false);
  assert.equal(tab2.dataset.closeArmed, undefined);

  // Clicking on the strip disarms an armed tab
  listeners.get("wheel")({ deltaX: 0, deltaY: 60, target: tab2, now: 2600, preventDefault: () => {} });
  assert.equal(tab2.classList.contains("gesture-close-armed"), true);
  // Simulating a tab-strip DOM rebuild (e.g. title/badge update) -> syncArmedDom() restores highlight
  tab2.classList.remove("gesture-close-armed");
  delete tab2.dataset.closeArmed;
  assert.equal(binding.syncArmedDom(), true);
  assert.equal(tab2.classList.contains("gesture-close-armed"), true);
  assert.equal(tab2.dataset.closeArmed, "1");
  listeners.get("click")({});
  assert.equal(tab2.classList.contains("gesture-close-armed"), false);
  assert.deepEqual(events[4], ["disarm", 2, "click"]);

  // If the armed tab disappears on re-render, syncArmedDom() disarms cleanly ("gone")
  listeners.get("wheel")({ deltaX: 0, deltaY: 60, target: tab2, now: 3200, preventDefault: () => {} });
  const origQueryAll = stripEl.querySelectorAll;
  stripEl.querySelectorAll = () => [tab1];
  assert.equal(binding.syncArmedDom(), false);
  assert.deepEqual(events[6], ["disarm", 2, "gone"]);
  stripEl.querySelectorAll = origQueryAll;

  // Middle-click on unpinned tab2 closes it immediately; middle-click on pinned tab1 is blocked
  listeners.get("auxclick")({ button: 1, target: tab2, preventDefault: () => {} });
  listeners.get("auxclick")({ button: 1, target: tab1, preventDefault: () => {} });
  assert.deepEqual(events[7], ["close", 2]);
  assert.deepEqual(events[8], ["blocked", 1, "pinned"]);

  // Double-click on empty strip opens a new tab; double-click on a tab does NOT
  listeners.get("dblclick")({ target: { closest: () => null } });
  listeners.get("dblclick")({ target: tab2 });
  assert.deepEqual(events[9], ["new-tab"]);
  assert.equal(events.length, 10);

  binding.detach();
  assert.equal(listeners.size, 0);
  assert.equal(DEFAULTS.horizontalThreshold, 48);
  assert.equal(DEFAULTS.verticalThreshold, 60);
  assert.equal(DEFAULTS.requireDoubleSwipeClose, true);
  assert.equal(DEFAULTS.closeConfirmWindowMs, 2000);
});

test("both browser-chrome.html and terminal.html wire tab-gestures.js, double-swipe close UI, and Tab Manager UI", () => {
  const browserHtml = fs.readFileSync(path.join(__dirname, "browser-chrome.html"), "utf8");
  const termHtml = fs.readFileSync(path.join(__dirname, "terminal.html"), "utf8");
  const termPage = fs.readFileSync(path.join(__dirname, "terminal-page.js"), "utf8");

  assert.match(browserHtml, /<script src="tab-gestures\.js"><\/script>/);
  assert.match(browserHtml, /attachTabGestures/);
  assert.match(browserHtml, /gesture-close-armed/);
  assert.match(browserHtml, /onCloseArm/);
  assert.match(browserHtml, /id="tabmanager"/);
  assert.match(browserHtml, /id="tabs-scroll-left"/);
  assert.match(browserHtml, /id="tabs-scroll-right"/);
  assert.match(browserHtml, /id="tabsall-count"/);

  assert.match(termHtml, /<script src="tab-gestures\.js"><\/script>/);
  assert.match(termHtml, /gesture-close-armed/);
  assert.match(termHtml, /id="tabmanager"/);
  assert.match(termHtml, /id="tab-ctx-menu"/);
  assert.match(termHtml, /id="strip-scroll-left"/);
  assert.match(termHtml, /id="strip-scroll-right"/);
  assert.match(termPage, /attachTabGestures\(\$\("strip"\)/);
  assert.match(termPage, /createHorizontalPaneSwipe/);
  assert.match(termPage, /detectInnerTuiTabBar/);
  assert.match(termPage, /onCloseArm/);
});

test("detectInnerTuiTabBar recognizes awsh TUI tab strips and ignores plain shell output", () => {
  assert.equal(
    detectInnerTuiTabBar([
      "some output",
      " ◈ 1:Tab 1 ○  2:Continue previo... ○  3:Move work to DG... ●  [+]  ⚡ hybrid-deepseek │ Ctrl+O cockpit",
    ]),
    true,
  );
  assert.equal(
    detectInnerTuiTabBar(["1:Tab 1 ○  2:Build fix ●  [+]"]),
    true,
  );
  assert.equal(
    detectInnerTuiTabBar([
      "wzns@awnix0:~$ git status",
      "On branch main",
      "nothing to commit, working tree clean",
    ]),
    false,
  );
});

test("createHorizontalPaneSwipe & onCycleFallback handle touchpad horizontal tab scrolling without blocking vertical scrollback", () => {
  // 1) Engine onCycleFallback triggers when < 2 outer tabs exist (e.g. 1 AitherShell tab running multi-tab awsh)
  const fallbackDirs = [];
  const engine = createTabGestureEngine({
    horizontalThreshold: 48,
    onCycleFallback: (r) => fallbackDirs.push(r.dir),
  });
  const fb1 = engine.onWheel({ deltaX: 60, deltaY: 0, activeTabId: "only", tabIds: ["only"], now: 100 });
  assert.deepEqual(fb1, { type: "cycle-fallback", dir: 1 });
  const fb2 = engine.onWheel({ deltaX: -60, deltaY: 0, activeTabId: "only", tabIds: ["only"], now: 300 });
  assert.deepEqual(fb2, { type: "cycle-fallback", dir: -1 });
  assert.deepEqual(fallbackDirs, [1, -1]);

  // 2) Horizontal pane swipe leaves vertical scrollback untouched (consumed: false)
  const swipes = [];
  const paneSwipe = createHorizontalPaneSwipe({
    horizontalThreshold: 50,
    axisBias: 1.45,
    stepCooldownMs: 140,
    onSwipe: (s) => swipes.push(s.dir),
  });
  const v1 = paneSwipe.onWheel({ deltaX: 4, deltaY: 45, now: 1000 });
  assert.equal(v1.consumed, false);
  assert.equal(v1.swipe, null);
  // Locked vertical stays non-consuming even with slight horizontal jitter
  const v2 = paneSwipe.onWheel({ deltaX: 25, deltaY: 12, now: 1020 });
  assert.equal(v2.consumed, false);

  // After idle reset, deliberate horizontal swipe right fires dir=+1 and consumes event
  const h1 = paneSwipe.onWheel({ deltaX: 30, deltaY: 2, now: 1400 });
  assert.equal(h1.consumed, true);
  assert.equal(h1.swipe, null);
  const h2 = paneSwipe.onWheel({ deltaX: 28, deltaY: 3, now: 1416 });
  assert.equal(h2.consumed, true);
  assert.deepEqual(h2.swipe, { type: "swipe", dir: 1 });

  // Cooldown suppresses inertia tail
  const hTail = paneSwipe.onWheel({ deltaX: 80, deltaY: 0, now: 1450 });
  assert.equal(hTail.consumed, true);
  assert.equal(hTail.swipe, null);

  // After cooldown, swipe left fires dir=-1
  const hLeft = paneSwipe.onWheel({ deltaX: -60, deltaY: 2, now: 1620 });
  assert.deepEqual(hLeft.swipe, { type: "swipe", dir: -1 });
  assert.deepEqual(swipes, [1, -1]);

  // Ctrl+wheel (pinch zoom) is never consumed
  const pinch = paneSwipe.onWheel({ deltaX: 90, deltaY: 0, ctrlKey: true, now: 1900 });
  assert.equal(pinch.consumed, false);
});
