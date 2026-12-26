"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const DESK_ROOT = path.resolve(__dirname, "..");

test("character-roster installCharacter skips read-only ASSET_DIRS inside app.asar", () => {
  const src = fs.readFileSync(path.join(DESK_ROOT, "electron", "character-roster.cjs"), "utf8");
  assert.match(src, /const model = resolveModelFile\(name\) \|\| path\.join\(source, "model\.vrm"\);/);
  assert.match(src, /if \(!IS_ASAR\)\s*\{\s*for \(const assetDir of ASSET_DIRS\)/);
  assert.match(src, /fs\.mkdirSync\(path\.dirname\(ACTIVE_FILE\), \{ recursive: true \}\);/);
});

test("main.cjs passes active roster VRM via avatarRendererUrl and resident-model event", () => {
  const src = fs.readFileSync(path.join(DESK_ROOT, "electron", "main.cjs"), "utf8");
  assert.match(src, /function residentAvatarModelUrl\(\)/);
  assert.match(src, /function avatarRendererUrl\(\)/);
  assert.match(src, /parsed\.searchParams\.set\("model", modelUrl\);/);
  assert.match(src, /void avatarWindow\.loadURL\(avatarRendererUrl\(\)\);/);
  assert.match(src, /type: "resident-model", modelUrl: liveModelUrl/);
});

test("App.tsx and Scene.tsx honor ?model=/resident-model and full head-to-toe framing", () => {
  const appSrc = fs.readFileSync(path.join(DESK_ROOT, "src", "App.tsx"), "utf8");
  assert.match(appSrc, /function getResidentModelUrl\(\)/);
  assert.match(appSrc, /event\.type === 'resident-model'/);
  assert.match(appSrc, /modelUrl=\{soloModelUrl \?\? residentModelUrl \?\? undefined\}/);

  const sceneSrc = fs.readFileSync(path.join(DESK_ROOT, "src", "components", "Scene.tsx"), "utf8");
  assert.match(sceneSrc, /\.\.\.\(avatarScene \? \[avatarScene\] : \[\]\),\s*\.\.\.Object\.values\(extraScenes\)/);
  assert.doesNotMatch(sceneSrc, /framed\.length > 1 \|\| mustFit \? 1 : 1\.5/);
});
