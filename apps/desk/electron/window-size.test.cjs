"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {
  defaultSize,
  effectiveSize,
  applyWindowDrag,
  zoomFactorFromWheel,
  applyAvatarZoom,
  isInLeftDrawerDropZone,
  isCursorOverAvatarWindow,
  ZOOM_MIN_W,
  ZOOM_MIN_H,
} = require("./window-size.cjs");

test("the default window is a share of the work area, never the old fixed 600x950 on a big screen", () => {
  const big = defaultSize({ height: 1350 }); // a 4K panel at 160 %
  assert.ok(big.height <= 1350 * 0.45, `${big.height} must not cover the screen`);
  assert.ok(big.height >= 480 && big.width >= 320);
  assert.deepEqual(defaultSize({ height: 4000 }), { width: 600, height: 950 }, "never above the old default");
  assert.deepEqual(defaultSize(null), { width: 600, height: 950 });
});

test("a size the owner chose is never touched", () => {
  assert.deepEqual(effectiveSize({ width: 900, height: 1200, chosen: true }, { height: 1350 }), { width: 900, height: 1200 });
});

test("a size an old build saved (not marked chosen) is capped at half the work area, keeping its shape", () => {
  const out = effectiveSize({ width: 681, height: 844 }, { height: 1350 });
  assert.equal(out.height, 675);
  assert.ok(out.width < 681 && out.width >= 320);
  assert.deepEqual(effectiveSize({ width: 400, height: 500 }, { height: 1350 }), { width: 400, height: 500 }, "already small");
});

test("main.cjs opens with effectiveSize and only marks a size chosen when the owner sets one", () => {
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /require\("\.\/window-size\.cjs"\)/);
  assert.match(main, /effectiveSize\(/);
  assert.match(main, /JSON\.stringify\(\{ width, height, chosen: true \}\)/);
});

test("T-pose floor: useVrmAnimation starts the procedural idle with the body, retries a failed clip, and reports an unposable body", () => {
  const hook = fs.readFileSync(path.join(__dirname, "..", "src", "hooks", "useVrmAnimation.ts"), "utf8");
  assert.match(hook, /buildProceduralIdle\(vrm\)/);
  assert.match(hook, /RETRY_DELAYS_MS/);
  assert.match(hook, /brokenRef\.current\?\.\(\)/);
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /"desk:body-broken"/);
});

test("middle-drag move keeps window dimensions strictly locked across repeated moves and clamps on-screen", () => {
  const area = { x: 0, y: 0, width: 2400, height: 1350 };
  const origin = {
    mode: "move",
    cursor: { x: 1000, y: 500 },
    bounds: { x: 1700, y: 400, width: 616, height: 761 },
  };
  for (let i = 1; i <= 50; i += 1) {
    const next = applyWindowDrag(origin, { x: 1000 - i * 4, y: 500 + i * 2 }, [area]);
    assert.equal(next.width, 616, "move must never alter width");
    assert.equal(next.height, 761, "move must never alter height");
    assert.equal(next.x, 1700 - i * 4);
    assert.equal(next.y, 400 + i * 2);
  }
  const clamped = applyWindowDrag(origin, { x: -5000, y: -5000 }, [area]);
  assert.equal(clamped.width, 616);
  assert.equal(clamped.height, 761);
  assert.ok(clamped.x >= area.x - 616 + 48 && clamped.y >= area.y);
});

test("Shift+middle-drag resize scales from frozen start bounds and clamps to [MIN, workArea]", () => {
  const area = { x: 0, y: 0, width: 2400, height: 1350 };
  const origin = {
    mode: "resize",
    cursor: { x: 1000, y: 500 },
    bounds: { x: 1200, y: 200, width: 500, height: 700 },
  };
  const grown = applyWindowDrag(origin, { x: 1120, y: 650 }, [area]);
  assert.deepEqual(grown, { x: 1200, y: 200, width: 620, height: 850 });
  const tiny = applyWindowDrag(origin, { x: 0, y: 0 }, [area]);
  assert.deepEqual(tiny, { x: 1200, y: 200, width: 320, height: 480 });
  const giant = applyWindowDrag(origin, { x: 9000, y: 9000 }, [area]);
  assert.deepEqual(giant, { x: 1200, y: 200, width: 2400, height: 1350 });
});

test("middle-drag regression guard: OrbitControls disables MIDDLE dolly, preload stops pointerdown + wheel, main uses setBounds + getCursorScreenPoint", () => {
  const scene = fs.readFileSync(path.join(__dirname, "..", "src", "components", "Scene.tsx"), "utf8");
  assert.match(scene, /MIDDLE:\s*undefined/);
  assert.match(scene, /mouseButtons=\{ORBIT_MOUSE_BUTTONS\}/);
  const preload = fs.readFileSync(path.join(__dirname, "preload.cjs"), "utf8");
  assert.match(preload, /"pointerdown"/);
  assert.match(preload, /stopImmediatePropagation/);
  assert.match(preload, /mode:\s*event\.shiftKey \? "resize" : "move"/);
  assert.match(preload, /MIDDLE_WHEEL_COOLDOWN_MS/);
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /ipcMain\.on\("desk:drag-move"[\s\S]*?screen\.getCursorScreenPoint\(\)[\s\S]*?applyWindowDrag[\s\S]*?setBounds\(next,\s*false\)/);
});

test("2-finger scroll & pinch zoom scales Aither proportionally, centered, within [ZOOM_MIN, 80% workArea]", () => {
  assert.ok(zoomFactorFromWheel(-120) > 1, "scroll/pinch out grows avatar");
  assert.ok(zoomFactorFromWheel(120) < 1, "scroll/pinch in shrinks avatar");
  assert.ok(zoomFactorFromWheel(-40, { pinch: true }) > zoomFactorFromWheel(-40, { pinch: false }), "pinch is responsive");

  const area = { x: 0, y: 32, width: 1920, height: 1112 };
  const start = { x: 1300, y: 400, width: 320, height: 506 };
  const grown = applyAvatarZoom(start, 1.25, area);
  assert.ok(grown.width > start.width && grown.height > start.height);
  const startCx = start.x + start.width / 2;
  const grownCx = grown.x + grown.width / 2;
  assert.ok(Math.abs(startCx - grownCx) <= 2, "horizontal center stays anchored");

  const shrunk = applyAvatarZoom(start, 0.1, area);
  assert.equal(shrunk.width, ZOOM_MIN_W);
  assert.ok(shrunk.height >= ZOOM_MIN_H && shrunk.height <= 260, "keeps portrait aspect at min floor");

  const maxed = applyAvatarZoom(start, 10, area);
  assert.ok(maxed.height <= Math.round(area.height * 0.80) + 1);
  assert.ok(maxed.x >= area.x && maxed.y >= area.y);
});

test("left-drawer drop zone triggers when cursor enters expanded left rail or left screen edge", () => {
  const area = { x: 0, y: 32, width: 1920, height: 1112 };
  const rail = { x: 0, y: 32, width: 236, height: 1112, expanded: true };
  assert.equal(isInLeftDrawerDropZone({ x: 120, y: 300 }, rail, area), true);
  assert.equal(isInLeftDrawerDropZone({ x: 250, y: 300 }, rail, area), true, "within pad of expanded rail");
  assert.equal(isInLeftDrawerDropZone({ x: 600, y: 300 }, rail, area), false);
  assert.equal(isInLeftDrawerDropZone({ x: 20, y: 300 }, null, area), true, "left screen edge fallback");
  assert.equal(isInLeftDrawerDropZone({ x: 400, y: 300 }, null, area), false);
});

test("cursor-over-avatar hit-testing uses body boxes when reported and falls back cleanly to center column", () => {
  const win = { x: 1000, y: 400, width: 320, height: 506 };
  const boxes = [{ x: 80, y: 40, w: 160, h: 420 }];
  assert.equal(isCursorOverAvatarWindow({ x: 1160, y: 600 }, win, boxes), true);
  assert.equal(isCursorOverAvatarWindow({ x: 1005, y: 405 }, win, boxes), false, "transparent corner passes through");
  assert.equal(isCursorOverAvatarWindow({ x: 500, y: 500 }, win, boxes), false, "outside window");
  assert.equal(isCursorOverAvatarWindow({ x: 1160, y: 600 }, win, []), true, "center column interactive before first frame");
  assert.equal(isCursorOverAvatarWindow({ x: 1005, y: 405 }, win, []), false, "outer corner passes through before first frame");
});
