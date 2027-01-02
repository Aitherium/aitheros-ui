"use strict";

/**
 * overlay-guardian.cjs — Live Self-Awareness & Auto-Heal over Desk Overlays.
 *
 * Enumerates every BrowserWindow owned by AitherOS Desk, detects invisible or
 * untitled ("Desk") always-on-top click-blockers (visible && alwaysOnTop &&
 * !ignoringMouse with opacity 0 / empty DOM / about:blank / title === "Desk"),
 * and hides them cleanly on demand (POST /shell/overlays/clear-stuck) or on a
 * lightweight 10-second self-healing watchdog.
 */

const PERSISTENT_CHROME_TITLES = new Set([
  "AitherOS Top Bar",
  "AitherOS Window Strip",
  "AitherOS 2D MMO Hotbar",
  "AitherOS Shell Rail",
  "AitherOS awcopilot",
]);

const DOM_PROBE_SCRIPT = `(() => {
  try {
    const body = document.body;
    if (!body) return { textLen: 0, visibleElements: 0, rootOpacity: 0, emptyOrFaded: true };
    const rootStyle = window.getComputedStyle(body);
    const htmlStyle = window.getComputedStyle(document.documentElement);
    const rootOpacity = Math.min(parseFloat(rootStyle.opacity || "1"), parseFloat(htmlStyle.opacity || "1"));
    if (rootStyle.display === "none" || rootStyle.visibility === "hidden" || rootOpacity <= 0.02) {
      return { textLen: 0, visibleElements: 0, rootOpacity, emptyOrFaded: true };
    }
    const textLen = String(body.innerText || "").trim().length;
    let visibleElements = 0;
    const nodes = body.querySelectorAll("*");
    const limit = Math.min(nodes.length, 160);
    for (let i = 0; i < limit; i += 1) {
      const el = nodes[i];
      const st = window.getComputedStyle(el);
      if (st.display === "none" || st.visibility === "hidden") continue;
      if (parseFloat(st.opacity || "1") <= 0.02) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      const tag = el.tagName;
      const hasBg = st.backgroundColor && st.backgroundColor !== "rgba(0, 0, 0, 0)" && st.backgroundColor !== "transparent";
      const hasImg = st.backgroundImage && st.backgroundImage !== "none";
      const hasBorder = parseFloat(st.borderTopWidth || "0") > 0 || parseFloat(st.borderLeftWidth || "0") > 0;
      if (hasBg || hasImg || hasBorder || tag === "CANVAS" || tag === "SVG" || tag === "IMG" || tag === "VIDEO" || tag === "WEBVIEW" || tag === "IFRAME") {
        visibleElements += 1;
        if (visibleElements >= 3) break;
      }
    }
    return { textLen, visibleElements, rootOpacity, emptyOrFaded: textLen === 0 && visibleElements === 0 };
  } catch {
    return { textLen: 0, visibleElements: 0, rootOpacity: 1, emptyOrFaded: false };
  }
})()`;

function installMouseIgnoreTracker(BrowserWindow) {
  if (!BrowserWindow || !BrowserWindow.prototype) return false;
  const proto = BrowserWindow.prototype;
  if (proto._aitherMouseIgnoreTracked) return true;
  const orig = proto.setIgnoreMouseEvents;
  if (typeof orig !== "function") return false;
  proto.setIgnoreMouseEvents = function trackedSetIgnoreMouseEvents(ignore, options) {
    try {
      this._aitherIgnoringMouse = Boolean(ignore);
    } catch { /* ignore */ }
    return orig.call(this, ignore, options);
  };
  proto._aitherMouseIgnoreTracked = true;
  return true;
}

function isWindowTransparent(win) {
  try {
    if (typeof win._aitherTransparent === "boolean") return win._aitherTransparent;
    if (typeof win.getBackgroundColor === "function") {
      const bg = String(win.getBackgroundColor() || "").trim().toLowerCase();
      if (bg === "#00000000" || bg === "rgba(0, 0, 0, 0)" || bg === "transparent") return true;
      if (/^#00[0-9a-f]{6}$/.test(bg) || /^#[0-9a-f]{6}00$/.test(bg)) return true;
    }
  } catch { /* ignore */ }
  return false;
}

async function probeWindowDom(win, timeoutMs = 450) {
  const wc = win && win.webContents;
  if (!wc || (typeof wc.isDestroyed === "function" && wc.isDestroyed()) || typeof wc.executeJavaScript !== "function") {
    return { probed: false, emptyOrFaded: false };
  }
  try {
    const res = await Promise.race([
      wc.executeJavaScript(DOM_PROBE_SCRIPT, true),
      new Promise((resolve) => setTimeout(() => resolve({ timedOut: true }), timeoutMs)),
    ]);
    if (!res || res.timedOut) return { probed: false, emptyOrFaded: false };
    return {
      probed: true,
      textLen: Number(res.textLen) || 0,
      visibleElements: Number(res.visibleElements) || 0,
      rootOpacity: Number(res.rootOpacity ?? 1),
      emptyOrFaded: Boolean(res.emptyOrFaded),
    };
  } catch {
    return { probed: false, emptyOrFaded: false };
  }
}

async function inspectSingleWindow(win, { probeDom = true, probeTimeoutMs = 450 } = {}) {
  const id = Number(win.id) || 0;
  let title = "";
  let url = "";
  let visible = false;
  let bounds = { x: 0, y: 0, width: 0, height: 0 };
  let alwaysOnTop = false;
  let focusable = true;
  let skipTaskbar = false;
  let opacity = 1;

  try { title = String(win.getTitle?.() || ""); } catch { /* ignore */ }
  try { url = String(win.webContents?.getURL?.() || ""); } catch { /* ignore */ }
  try { visible = Boolean(win.isVisible?.()); } catch { /* ignore */ }
  try { bounds = win.getBounds?.() || bounds; } catch { /* ignore */ }
  try { alwaysOnTop = Boolean(win.isAlwaysOnTop?.()); } catch { /* ignore */ }
  try { focusable = typeof win.isFocusable === "function" ? Boolean(win.isFocusable()) : true; } catch { /* ignore */ }
  try { skipTaskbar = typeof win.isSkipTaskbar === "function" ? Boolean(win.isSkipTaskbar()) : Boolean(win._aitherSkipTaskbar); } catch { /* ignore */ }
  try { opacity = typeof win.getOpacity === "function" ? Number(win.getOpacity()) : 1; } catch { /* ignore */ }

  const transparent = isWindowTransparent(win);
  const ignoringMouse = Boolean(win._aitherIgnoringMouse);
  const isPersistentChrome = PERSISTENT_CHROME_TITLES.has(title) && Boolean(url && url !== "about:blank");

  let childViewCount = null;
  try {
    if (win.contentView && Array.isArray(win.contentView.children)) {
      childViewCount = win.contentView.children.length;
    }
  } catch { /* ignore */ }

  let isEmptyOrFaded = opacity <= 0.02 || !url || url === "about:blank";
  // An orphaned detached Assistant panel window with 0 child views (e.g. after re-attaching
  // panelView back into AitherBrowser) is a solid-black zombie click-blocker (#511).
  const isZombieAssistantPanel = visible
    && title === "Assistant panel — Aither"
    && childViewCount === 0
    && (!url || url === "about:blank" || /browser-popout-bar\.html/i.test(url));

  if (probeDom && visible && alwaysOnTop && !ignoringMouse && !isPersistentChrome && !isEmptyOrFaded && !isZombieAssistantPanel) {
    const domProbe = await probeWindowDom(win, probeTimeoutMs);
    if (domProbe.probed && domProbe.emptyOrFaded) {
      isEmptyOrFaded = true;
    }
  }

  let stuckReason = "";
  let destroyOnClear = false;
  if (isZombieAssistantPanel) {
    stuckReason = "zombie-assistant-panel";
    destroyOnClear = true;
  } else if (visible && alwaysOnTop && !ignoringMouse && !isPersistentChrome) {
    if (title === "Desk") stuckReason = "untitled-desk-overlay";
    else if (opacity <= 0.02) stuckReason = "zero-opacity";
    else if (!url || url === "about:blank") stuckReason = "blank-url";
    else if (isEmptyOrFaded) stuckReason = "empty-or-faded-dom";
  }

  return {
    id,
    title,
    url,
    visible,
    bounds,
    alwaysOnTop,
    transparent,
    focusable,
    skipTaskbar,
    opacity,
    ignoringMouse,
    childViewCount,
    isEmptyOrFaded,
    stuckClickBlocker: Boolean(stuckReason),
    stuckReason: stuckReason || null,
    destroyOnClear,
  };
}

async function inspectOverlays({ BrowserWindow, probeDom = true, probeTimeoutMs = 450 } = {}) {
  const wins = BrowserWindow && typeof BrowserWindow.getAllWindows === "function"
    ? BrowserWindow.getAllWindows().filter((w) => w && !(typeof w.isDestroyed === "function" && w.isDestroyed()))
    : [];
  const overlays = [];
  for (const win of wins) {
    overlays.push(await inspectSingleWindow(win, { probeDom, probeTimeoutMs }));
  }
  const stuckCount = overlays.filter((o) => o.stuckClickBlocker).length;
  return {
    ok: true,
    count: overlays.length,
    stuckCount,
    overlays,
  };
}

async function clearStuckOverlays({ BrowserWindow, probeDom = true, probeTimeoutMs = 450 } = {}) {
  const wins = BrowserWindow && typeof BrowserWindow.getAllWindows === "function"
    ? BrowserWindow.getAllWindows().filter((w) => w && !(typeof w.isDestroyed === "function" && w.isDestroyed()))
    : [];
  const cleared = [];
  const overlays = [];
  for (const win of wins) {
    const info = await inspectSingleWindow(win, { probeDom, probeTimeoutMs });
    overlays.push(info);
    if (info.stuckClickBlocker) {
      try {
        if (info.destroyOnClear) {
          if (typeof win.setVisibleOnAllWorkspaces === "function") win.setVisibleOnAllWorkspaces(false);
          if (typeof win.setAlwaysOnTop === "function") win.setAlwaysOnTop(false);
          if (typeof win.hide === "function") win.hide();
          if (typeof win.destroy === "function") win.destroy();
        } else {
          if (info.transparent && typeof win.setIgnoreMouseEvents === "function") {
            win.setIgnoreMouseEvents(true);
          }
          if (typeof win.hide === "function") win.hide();
        }
        info.visible = false;
        info.stuckClickBlocker = false;
        cleared.push({
          id: info.id,
          title: info.title,
          url: info.url,
          bounds: info.bounds,
          reason: info.stuckReason,
          destroyed: Boolean(info.destroyOnClear),
        });
      } catch { /* ignore */ }
    }
  }
  return {
    ok: true,
    checked: overlays.length,
    clearedCount: cleared.length,
    cleared,
    overlays,
  };
}

function startOverlayWatchdog({
  BrowserWindow,
  intervalMs = 10000,
  log = () => {},
} = {}) {
  let busy = false;
  const tick = async () => {
    if (busy) return;
    busy = true;
    try {
      const res = await clearStuckOverlays({ BrowserWindow, probeDom: true });
      if (res.clearedCount > 0) {
        log(`[overlay-guardian] auto-healed ${res.clearedCount} stuck overlay(s): ${res.cleared.map((c) => `${c.title || "(untitled)"}#${c.id}(${c.reason})`).join(", ")}`);
      }
    } catch { /* ignore */ } finally {
      busy = false;
    }
  };
  const timer = setInterval(() => { void tick(); }, Math.max(2000, Number(intervalMs) || 10000));
  if (typeof timer.unref === "function") timer.unref();
  return {
    stop() { clearInterval(timer); },
    tick,
  };
}

module.exports = {
  PERSISTENT_CHROME_TITLES,
  installMouseIgnoreTracker,
  inspectOverlays,
  clearStuckOverlays,
  startOverlayWatchdog,
};
