"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.join(__dirname, "..");

test("main.cjs destroys and recreates crashed avatarWindow instead of leaving a white brick", () => {
  const src = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(src, /function recoverAvatarWindow\(/, "recoverAvatarWindow helper must exist");
  assert.match(src, /avatarRendererReady/, "show paths must gate on avatarRendererReady");
  assert.match(src, /existing\.destroy\(\)/, "crashed avatarWindow HWND must be destroyed so it cannot be re-shown white");
  assert.match(src, /app\.on\("child-process-gone"/, "GPU process crashes must be monitored and recovered");
  assert.match(src, /desk:webgl-context-lost/, "WebGL context loss IPC must trigger avatar recovery");
  assert.match(src, /overlay render-process-gone/, "global browser-window-created guard must hide crashed transparent overlays");
});

test("detached-avatar-window.cjs destroys window on render-process-gone", () => {
  const src = fs.readFileSync(path.join(__dirname, "detached-avatar-window.cjs"), "utf8");
  assert.match(src, /render-process-gone/, "detached avatar window must guard against render-process-gone");
  assert.match(src, /win\.destroy\(\)/, "crashed detached avatar must destroy its white HWND");
});

test("Scene.tsx guards WebGL context loss and avoids forcing saturated dGPU", () => {
  const src = fs.readFileSync(path.join(ROOT, "src", "components", "Scene.tsx"), "utf8");
  assert.match(src, /WebGLContextGuard/, "Scene must mount WebGLContextGuard");
  assert.match(src, /webglcontextlost/, "Scene must listen for webglcontextlost");
  assert.match(src, /webglcontextrestored/, "Scene must listen for webglcontextrestored");
  assert.match(src, /powerPreference:\s*['"]default['"]/, "Scene must not force high-performance dGPU under CUDA load");
});

test("agent-voices.generated.json never maps aither edge_fallback to male British en-GB-RyanNeural", () => {
  const voices = JSON.parse(fs.readFileSync(path.join(__dirname, "agent-voices.generated.json"), "utf8"));
  assert.equal(voices.agents.aither.voice, "chatterbox:aither");
  assert.notEqual(voices.agents.aither.edge_fallback, "en-GB-RyanNeural");
  assert.notEqual(voices.agents.aither.edge_fallback, "en-GB-SoniaNeural");
});
