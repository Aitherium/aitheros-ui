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
const DEFAULT_W = 600;
const DEFAULT_H = 950;
/** Share of the work-area height the default window takes. */
const DEFAULT_SHARE = 0.42;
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

module.exports = { defaultSize, effectiveSize, applyWindowDrag, MIN_W, MIN_H, DEFAULT_W, DEFAULT_H };
