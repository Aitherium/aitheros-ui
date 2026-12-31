"use strict";

/**
 * avatar-dock.cjs -- the avatar window docked into the Aither Browser's rail.
 *
 * Owner, 2026-10-04: "the awdesk/avatar should be attached to the Aither Browser and
 * the browser just forms around it like a shell". The avatar stays ONE window (one
 * renderer, one stage, the same clicks and right-click menu); docking makes it an
 * OWNED window of the browser sitting on the rail's avatar slot:
 *
 *   docked    parent = the browser window, not always-on-top, not on every
 *             workspace, bounds = the slot, following every move/resize; it
 *             minimizes and restores with the browser because it is owned.
 *   floating  what it always was: no parent, always-on-top "floating", on every
 *             workspace, the bounds it had before it docked.
 *
 * Closing the browser floats the avatar back (never strands it hidden). The wish
 * ("docked") is remembered separately from the fact, so the next browser open docks
 * again without asking.
 *
 * Electron-free: windows are injected, so the state machine is asserted under
 * `node --test` with plain stubs.
 */

const FLOAT_MIN = Object.freeze({ width: 320, height: 480 });
/**
 * Docked, the rail already holds every door the bead column offers (Inbox, apps,
 * browser, chat, Online), and a 248 px slot cannot fit both a body and a column of
 * buttons -- owner screenshot 2026-10-04. The bubble stays, inside the slot.
 * Injected by main with webContents.insertCSS, so no renderer rebuild is needed.
 *
 * The bubble keeps CLEAR of the body here (--bubble-keep-clear, read by the renderer's
 * SpeechBubbleView): only the lines that fit above the head, the rest ellipsized. The
 * old cap (max-height 34vh + overflow hidden) let a long caption cover the whole body
 * and cut it mid-line, tail and all (owner screenshot 2026-11-16).
 */
const DOCKED_CSS = [
  ".beads { display: none !important; }",
  ".speech-bubble-nudge { max-width: calc(100vw - 12px) !important; left: 6px !important; right: 6px !important; }",
  ".speech-bubble { font-size: 11px !important; line-height: 1.38 !important; padding: 6px 10px !important; border-radius: var(--radius-md, 12px) !important; --bubble-keep-clear: 1 !important; transition: opacity var(--dur-pop, 180ms) var(--ease-fluid, cubic-bezier(0.22, 1, 0.36, 1)) !important; }",
  "@media (prefers-reduced-motion: reduce) { .speech-bubble { transition: none !important; } }",
].join("\n");
const DOCKED_MIN = Object.freeze({ width: 120, height: 160 });
const MIN_VIABLE_SLOT = 40;

/**
 * Validate and integer-round a candidate rail slot rectangle so fractional DPI
 * coordinates never cause redundant native setBounds reallocations and collapsed
 * 0x0 rail slots gracefully float the companion instead of squashing it.
 */
function validSlotRect(rect) {
  if (!rect || typeof rect !== "object") return null;
  const x = Math.round(Number(rect.x));
  const y = Math.round(Number(rect.y));
  const width = Math.round(Number(rect.width));
  const height = Math.round(Number(rect.height));
  if (![x, y, width, height].every(Number.isFinite)) return null;
  if (width < MIN_VIABLE_SLOT || height < MIN_VIABLE_SLOT) return null;
  return { x, y, width, height };
}

/**
 * Gentle critically-damped spring deceleration curve (approximates cubic-bezier(0.22, 1, 0.36, 1)):
 * fast initial responsiveness with an ultra-smooth, overshoot-free settle for dock expand/collapse.
 */
function springEase(t) {
  const u = Math.max(0, Math.min(1, Number(t) || 0));
  if (u === 0 || u === 1) return u;
  return 1 - Math.pow(1 - u, 3.2);
}

/** Interpolate two integer screen rectangles at eased progress `t` in [0, 1]. */
function interpolateBounds(from, to, t) {
  const e = springEase(t);
  return {
    x: Math.round(from.x + (to.x - from.x) * e),
    y: Math.round(from.y + (to.y - from.y) * e),
    width: Math.max(1, Math.round(from.width + (to.width - from.width) * e)),
    height: Math.max(1, Math.round(from.height + (to.height - from.height) * e)),
  };
}

/** Plan integer bounds keyframes for a dock expand/collapse transition. Pure & testable. */
function planDockTransition(from, to, { durationMs = 180, stepMs = 16, reducedMotion = false } = {}) {
  const target = validSlotRect(to);
  if (!target) return [];
  const start = validSlotRect(from);
  if (
    !start
    || reducedMotion
    || !(durationMs > 0)
    || (start.x === target.x && start.y === target.y && start.width === target.width && start.height === target.height)
  ) {
    if (start && start.x === target.x && start.y === target.y && start.width === target.width && start.height === target.height) {
      return [];
    }
    return [target];
  }
  const steps = Math.max(2, Math.min(20, Math.round(durationMs / Math.max(8, stepMs))));
  const frames = [];
  for (let i = 1; i <= steps; i += 1) {
    const b = i === steps ? target : interpolateBounds(start, target, i / steps);
    const prev = frames[frames.length - 1];
    if (!prev || prev.x !== b.x || prev.y !== b.y || prev.width !== b.width || prev.height !== b.height) {
      frames.push(b);
    }
  }
  return frames;
}

/**
 * @param {{
 *   avatar: () => object|null,          the avatar BrowserWindow (or null)
 *   browser: () => object|null,         the Aither Browser BrowserWindow (or null)
 *   slotRect: () => object|null,        the rail slot in screen DIP (browser-rail avatarSlotRect)
 *   load?: () => boolean,               the remembered wish
 *   save?: (docked: boolean) => void,
 *   onChange?: (state: object) => void,
 *   animateMs?: number,                 optional gentle spring easing duration for dock expand/collapse (0 = instant)
 *   reducedMotion?: () => boolean,
 *   scheduleFrame?: (cb: () => void, ms: number) => any,
 *   cancelFrame?: (id: any) => void,
 * }} deps
 */
function createAvatarDock({
  avatar,
  browser,
  slotRect,
  load = () => true,
  save = () => {},
  onChange = () => {},
  animateMs = 0,
  reducedMotion = () => false,
  scheduleFrame = (cb, ms) => setTimeout(cb, ms),
  cancelFrame = (id) => clearTimeout(id),
}) {
  let wish = Boolean(load());
  let docked = false;
  let floatBounds = null;
  let animTimer = null;

  const live = (w) => Boolean(w && !(typeof w.isDestroyed === "function" && w.isDestroyed()));
  const snapshot = () => ({ wish, docked });
  const stopAnim = () => {
    if (animTimer != null) {
      try { cancelFrame(animTimer); } catch { /* ignore */ }
      animTimer = null;
    }
  };
  const applyBounds = (a, target, { allowAnimate = false } = {}) => {
    stopAnim();
    const now = typeof a.getBounds === "function" ? a.getBounds() : null;
    if (now && now.x === target.x && now.y === target.y && now.width === target.width && now.height === target.height) {
      return;
    }
    const ms = allowAnimate ? Number(animateMs) || 0 : 0;
    if (!(ms > 0) || !now || reducedMotion()) {
      a.setBounds(target);
      return;
    }
    const frames = planDockTransition(now, target, { durationMs: ms, reducedMotion: false });
    if (frames.length <= 1) {
      a.setBounds(target);
      return;
    }
    let idx = 0;
    const stepMs = Math.max(8, Math.round(ms / frames.length));
    const step = () => {
      animTimer = null;
      if (!live(a)) return;
      a.setBounds(frames[idx]);
      idx += 1;
      if (idx < frames.length) {
        animTimer = scheduleFrame(step, stepMs);
      }
    };
    step();
  };

  function float({ restore = true } = {}) {
    stopAnim();
    const a = avatar();
    const was = docked;
    docked = false;
    if (!live(a)) return was;
    if (typeof a.setParentWindow === "function") a.setParentWindow(null);
    a.setMinimumSize(FLOAT_MIN.width, FLOAT_MIN.height);
    a.setAlwaysOnTop(true, "floating");
    if (typeof a.setVisibleOnAllWorkspaces === "function") a.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
    if (restore && floatBounds) applyBounds(a, floatBounds, { allowAnimate: was });
    return was;
  }

  /** Put the avatar on the slot if the wish, the browser and the slot all allow it. */
  function sync() {
    const a = avatar();
    const b = browser();
    const rect = wish && live(b) ? validSlotRect(slotRect()) : null;
    if (!rect || !live(a)) {
      const changed = float();
      if (changed) onChange(snapshot());
      return snapshot();
    }
    const justDocked = !docked;
    if (justDocked) {
      floatBounds = a.getBounds();
      a.setAlwaysOnTop(false);
      if (typeof a.setVisibleOnAllWorkspaces === "function") a.setVisibleOnAllWorkspaces(false);
      a.setMinimumSize(DOCKED_MIN.width, DOCKED_MIN.height);
      if (typeof a.setParentWindow === "function") a.setParentWindow(b);
      docked = true;
      onChange(snapshot());
    }
    // Only when the slot really moved: an identical setBounds still reallocates the
    // window's native surfaces (Garg 2026-10-16: 64 % of the main process under it).
    applyBounds(a, rect, { allowAnimate: justDocked });
    return snapshot();
  }

  function setWish(next) {
    wish = Boolean(next);
    save(wish);
    const state = sync();
    // Docking is a request to SEE it there. A geometry sync never shows a hidden
    // avatar ("Hide avatar" stays hidden); only this explicit click does.
    const a = avatar();
    if (docked && live(a) && typeof a.isVisible === "function" && !a.isVisible()) a.showInactive();
    onChange(state);
    return state;
  }

  return {
    sync,
    dock: () => setWish(true),
    undock: () => setWish(false),
    toggle: () => setWish(!wish),
    /** The browser is going away: float now, keep the wish for the next open. */
    browserClosed() {
      if (float()) onChange(snapshot());
    },
    isDocked: () => docked,
    wantsDock: () => wish,
    state: snapshot,
    dispose: stopAnim,
  };
}

module.exports = {
  DOCKED_CSS,
  DOCKED_MIN,
  FLOAT_MIN,
  MIN_VIABLE_SLOT,
  validSlotRect,
  springEase,
  interpolateBounds,
  planDockTransition,
  createAvatarDock,
};
