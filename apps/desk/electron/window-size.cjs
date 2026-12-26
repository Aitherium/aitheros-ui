"use strict";

/**
 * window-size.cjs -- how big the avatar window is when the owner has not chosen.
 *
 * Owner P0, 2026-11-16: Aither "standing huge on top of his YouTube window". The window was a fixed
 * 600x950 DIP (or a size saved long ago) whatever the screen: on a 1350-DIP-high work area that is
 * two thirds of the screen, over whatever he is watching. The DEFAULT is now a share of the work
 * area; a size the owner set himself (saveSize writes `chosen: true`) is never touched.
 *
 * Pure: the work area is passed in (electron-free; window-size.test.cjs).
 */

const MIN_W = 320;
const MIN_H = 480;
const ZOOM_MIN_W = 160;
const ZOOM_MIN_H = 240;
const DEFAULT_W = 600;
const DEFAULT_H = 950;
const AVATAR_ASPECT = DEFAULT_W / DEFAULT_H;
/** Share of the work-area height the default window takes. */
const DEFAULT_SHARE = 0.42;
/** Maximum share of work-area height two-finger / wheel zoom can grow the avatar window to. */
const ZOOM_MAX_SHARE = 0.80;
/** A size nobody marked as chosen (written by an old build) is capped at this share. */
const UNCHOSEN_CAP_SHARE = 0.5;

const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));

/** The window size for a desk with nothing saved. */
function defaultSize(area) {
  const h = area && Number.isFinite(area.height) && area.height > 0 ? area.height : 0;
  if (!h) return { width: DEFAULT_W, height: DEFAULT_H };
  const height = clamp(Math.round(h * DEFAULT_SHARE), MIN_H, DEFAULT_H);
  const width = clamp(Math.round(height * (DEFAULT_W / DEFAULT_H)), MIN_W, DEFAULT_W);
  return { width, height };
}

/**
 * The size to open with: the saved size when the owner chose it, else the saved size capped to
 * half the work area (an old default), else the default. Never below the window minimum.
 */
function effectiveSize(saved, area) {
  const ok = saved && Number.isFinite(saved.width) && Number.isFinite(saved.height);
  if (!ok) return defaultSize(area);
  if (saved.chosen === true) return { width: saved.width, height: saved.height };
  const h = area && Number.isFinite(area.height) && area.height > 0 ? area.height : 0;
  if (!h) return { width: saved.width, height: saved.height };
  const maxH = Math.max(MIN_H, Math.round(h * UNCHOSEN_CAP_SHARE));
  if (saved.height <= maxH) return { width: saved.width, height: saved.height };
  const scale = maxH / saved.height;
  return { width: Math.max(MIN_W, Math.round(saved.width * scale)), height: maxH };
}

/**
 * Compute the next window bounds for a middle-mouse drag (`move`) or
 * `Shift + middle-mouse` drag (`resize`) from the frozen drag start snapshot.
 *
 * Always returns full `{ x, y, width, height }` integers so the caller can pass
 * them to `win.setBounds(next, false)` instead of `win.setPosition()` (which on
 * Windows fractional DPI grows a frameless resizable BrowserWindow on every
 * move event). Computing from `origin.bounds` + total cursor delta prevents any
 * per-frame DPI rounding drift from compounding.
 */
function applyWindowDrag(origin, cursor, areas, { minW = MIN_W, minH = MIN_H, keep = 48 } = {}) {
  const b = origin && origin.bounds ? origin.bounds : { x: 0, y: 0, width: DEFAULT_W, height: DEFAULT_H };
  const start = origin && origin.cursor ? origin.cursor : { x: 0, y: 0 };
  const cur = cursor || start;
  const dx = Math.round((Number(cur.x) || 0) - (Number(start.x) || 0));
  const dy = Math.round((Number(cur.y) || 0) - (Number(start.y) || 0));
  const width = Math.max(1, Math.round(Number(b.width) || DEFAULT_W));
  const height = Math.max(1, Math.round(Number(b.height) || DEFAULT_H));
  const list = Array.isArray(areas) ? areas.filter(Boolean) : areas ? [areas] : [];

  if (origin && origin.mode === "resize") {
    const area = list[0] || null;
    const maxW = area && Number.isFinite(area.width) && area.width > 0 ? Math.max(minW, Math.round(area.width)) : Infinity;
    const maxH = area && Number.isFinite(area.height) && area.height > 0 ? Math.max(minH, Math.round(area.height)) : Infinity;
    return {
      x: Math.round(Number(b.x) || 0),
      y: Math.round(Number(b.y) || 0),
      width: clamp(width + dx, minW, maxW),
      height: clamp(height + dy, minH, maxH),
    };
  }

  let x = Math.round((Number(b.x) || 0) + dx);
  let y = Math.round((Number(b.y) || 0) + dy);
  if (list.length) {
    const cx = x + width / 2;
    const cy = y + height / 2;
    const dist = (a) => {
      const ox = Math.max(a.x - cx, 0, cx - (a.x + a.width));
      const oy = Math.max(a.y - cy, 0, cy - (a.y + a.height));
      return ox * ox + oy * oy;
    };
    const area = [...list].sort((a, bArea) => dist(a) - dist(bArea))[0];
    const k = Math.min(keep, width, height);
    x = clamp(x, area.x - width + k, area.x + area.width - k);
    y = clamp(y, area.y, area.y + area.height - k);
  }
  return { x: Math.round(x), y: Math.round(y), width, height };
}

/**
 * Compute a smooth multiplicative zoom factor from a wheel or two-finger pinch deltaY.
 * Negative deltaY (scroll up / pinch out) grows the avatar (> 1); positive shrinks (< 1).
 */
function zoomFactorFromWheel(deltaY, { pinch = false } = {}) {
  const dy = Number(deltaY);
  if (!Number.isFinite(dy) || dy === 0) return 1;
  const sens = pinch ? 0.012 : 0.0024;
  return clamp(Math.exp(-dy * sens), 0.85, 1.18);
}

/**
 * Proportionally zoom an avatar window around its center, clamping size to
 * [ZOOM_MIN_W..maxW, ZOOM_MIN_H..maxH] and keeping the whole window inside `area`.
 */
function applyAvatarZoom(
  bounds,
  factor,
  area,
  { minW = ZOOM_MIN_W, minH = ZOOM_MIN_H, maxShare = ZOOM_MAX_SHARE, aspect = AVATAR_ASPECT } = {},
) {
  const b = bounds && typeof bounds === "object" ? bounds : { x: 0, y: 0, width: MIN_W, height: MIN_H };
  const bx = Number.isFinite(Number(b.x)) ? Number(b.x) : 0;
  const by = Number.isFinite(Number(b.y)) ? Number(b.y) : 0;
  const bw = Math.max(1, Number.isFinite(Number(b.width)) ? Number(b.width) : MIN_W);
  const bh = Math.max(1, Number.isFinite(Number(b.height)) ? Number(b.height) : MIN_H);
  const f = Number.isFinite(Number(factor)) && Number(factor) > 0 ? Number(factor) : 1;

  const hasArea = area && Number.isFinite(Number(area.width)) && Number(area.width) > 0 && Number.isFinite(Number(area.height)) && Number(area.height) > 0;
  const ax = hasArea && Number.isFinite(Number(area.x)) ? Number(area.x) : 0;
  const ay = hasArea && Number.isFinite(Number(area.y)) ? Number(area.y) : 0;
  const aw = hasArea ? Number(area.width) : DEFAULT_W * 2;
  const ah = hasArea ? Number(area.height) : DEFAULT_H * 1.5;

  const maxH = Math.max(minH, Math.min(DEFAULT_H, Math.round(ah * maxShare)));
  const maxW = Math.max(minW, Math.min(DEFAULT_W, Math.round(aw * 0.75)));
  const ratio = Number.isFinite(Number(aspect)) && Number(aspect) > 0 ? Number(aspect) : AVATAR_ASPECT;

  let nextH = clamp(Math.round(bh * f), minH, maxH);
  let nextW = Math.round(nextH * ratio);
  if (nextW > maxW) {
    nextW = maxW;
    nextH = clamp(Math.round(nextW / ratio), minH, maxH);
  } else if (nextW < minW) {
    nextW = minW;
    nextH = clamp(Math.round(nextW / ratio), minH, maxH);
  }

  const cx = bx + bw / 2;
  const cy = by + bh / 2;
  let nx = Math.round(cx - nextW / 2);
  let ny = Math.round(cy - nextH / 2);
  if (hasArea) {
    nx = clamp(nx, ax, Math.max(ax, ax + aw - nextW));
    ny = clamp(ny, ay, Math.max(ay, ay + ah - nextH));
  }
  return { x: Math.round(nx), y: Math.round(ny), width: Math.round(nextW), height: Math.round(nextH) };
}

/**
 * True when a dragged cursor is over the left-hand side drawer drop zone (either inside
 * an expanded left rail + magnet margin, or against the left screen edge when a collapsed
 * left rail is running).
 */
function isInLeftDrawerDropZone(cursor, railRect, monitorArea, { margin = 28, edgeZone = 36 } = {}) {
  if (!cursor || !Number.isFinite(Number(cursor.x)) || !Number.isFinite(Number(cursor.y))) return false;
  const cx = Number(cursor.x);
  const cy = Number(cursor.y);
  if (railRect && Number(railRect.width) > 0 && Number(railRect.height) > 0) {
    const rx = Number(railRect.x) || 0;
    const ry = Number(railRect.y) || 0;
    const rw = Number(railRect.width) || 0;
    const rh = Number(railRect.height) || 0;
    const hitW = rw >= 120 ? rw + margin : Math.max(rw, edgeZone);
    return cx >= rx - 8 && cx <= rx + hitW && cy >= ry - 12 && cy <= ry + rh + 12;
  }
  if (monitorArea && Number(monitorArea.width) > 0 && Number(monitorArea.height) > 0) {
    const mx = Number(monitorArea.x) || 0;
    const my = Number(monitorArea.y) || 0;
    const mh = Number(monitorArea.height) || 0;
    return cx >= mx && cx <= mx + edgeZone && cy >= my && cy <= my + mh;
  }
  return false;
}

/**
 * Decide whether the compositor cursor is over an interactive portion of the floating
 * avatar window (used on Linux X11 where Electron's `setIgnoreMouseEvents(..., {forward:true})`
 * does not forward mousemove events once click-through is enabled).
 */
function isCursorOverAvatarWindow(cursor, winBounds, bodyBoxes = null, { pad = 28 } = {}) {
  if (!cursor || !winBounds) return false;
  const cx = Number(cursor.x);
  const cy = Number(cursor.y);
  const wx = Number(winBounds.x);
  const wy = Number(winBounds.y);
  const ww = Number(winBounds.width);
  const wh = Number(winBounds.height);
  if (![cx, cy, wx, wy, ww, wh].every(Number.isFinite) || ww <= 0 || wh <= 0) return false;
  if (cx < wx || cx > wx + ww || cy < wy || cy > wy + wh) return false;
  const lx = cx - wx;
  const ly = cy - wy;
  const list = Array.isArray(bodyBoxes) ? bodyBoxes.filter((b) => b && Number(b.w) > 0 && Number(b.h) > 0) : [];
  if (list.length > 0) {
    for (const box of list) {
      if (
        lx >= Number(box.x) - pad &&
        lx <= Number(box.x) + Number(box.w) + pad &&
        ly >= Number(box.y) - pad &&
        ly <= Number(box.y) + Number(box.h) + pad
      ) {
        return true;
      }
    }
    return false;
  }
  // Safe fallback before renderer reports boxes: generous center column (keeps outer corners click-through).
  return lx >= ww * 0.1 && lx <= ww * 0.9 && ly >= wh * 0.02 && ly <= wh * 0.98;
}

module.exports = {
  defaultSize,
  effectiveSize,
  applyWindowDrag,
  zoomFactorFromWheel,
  applyAvatarZoom,
  isInLeftDrawerDropZone,
  isCursorOverAvatarWindow,
  MIN_W,
  MIN_H,
  ZOOM_MIN_W,
  ZOOM_MIN_H,
  DEFAULT_W,
  DEFAULT_H,
  AVATAR_ASPECT,
};
