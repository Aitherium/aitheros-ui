"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");

const {
  isHyprlandHost,
  installHyprlandMinimizeBridge,
  minimizeHyprlandWindow,
  restoreHyprlandWindow,
} = require("./hyprland-minimize.cjs");

test("isHyprlandHost detects Linux Hyprland via env or runtime hypr socket dir", () => {
  assert.equal(isHyprlandHost({ platform: "win32" }), false);
  assert.equal(
    isHyprlandHost({
      platform: "linux",
      env: { HYPRLAND_INSTANCE_SIGNATURE: "abc123" },
      existsSync: () => true,
      homedir: () => "/home/test",
    }),
    true,
  );
  assert.equal(
    isHyprlandHost({
      platform: "linux",
      env: { XDG_RUNTIME_DIR: "/run/user/1000" },
      existsSync: (p) => p.endsWith("awnix-window-strip") || p === "/run/user/1000/hypr",
      readdirSync: () => ["sig_123"],
      homedir: () => "/home/test",
    }),
    true,
  );
  assert.equal(
    isHyprlandHost({
      platform: "linux",
      env: {},
      existsSync: () => false,
      homedir: () => "/home/test",
    }),
    false,
  );
});

test("installHyprlandMinimizeBridge intercepts X11 minimize, restores iconic state, and routes to awnix-window-strip", () => {
  const win = new EventEmitter();
  let restored = 0;
  let minimized = true;
  win.isDestroyed = () => false;
  win.isMinimized = () => minimized;
  win.restore = () => {
    restored += 1;
    minimized = false;
  };
  win.getTitle = () => "AitherShell — awsh";

  const spawns = [];
  let now = 1000;
  const installed = installHyprlandMinimizeBridge(win, {
    matchTitle: "AitherShell",
    matchClass: "Desk",
    isHyprland: true,
    stripBin: "/home/test/.local/bin/awnix-window-strip",
    nowFn: () => now,
    scheduleFn: (fn) => fn(),
    spawnFn: (bin, args) => {
      spawns.push([bin, args]);
      return { unref() {} };
    },
  });
  assert.equal(installed, true);

  let prevented = false;
  win.emit("minimize", { preventDefault: () => { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(restored, 1);
  assert.deepEqual(spawns, [
    ["/home/test/.local/bin/awnix-window-strip", ["minimize-match", "AitherShell", "Desk"]],
  ]);

  // Re-entrant minimize within 400ms debounce window does not double-fire
  now = 1100;
  win.emit("minimize", { preventDefault: () => {} });
  assert.equal(spawns.length, 1);

  // Restore helper invokes restore-match cleanly
  const ok = restoreHyprlandWindow({
    matchTitle: "AitherShell",
    matchClass: "Desk",
    isHyprland: true,
    stripBin: "/home/test/.local/bin/awnix-window-strip",
    spawnFn: (bin, args) => {
      spawns.push([bin, args]);
      return { unref() {} };
    },
  });
  assert.equal(ok, true);
  assert.deepEqual(spawns[1], [
    ["/home/test/.local/bin/awnix-window-strip", ["restore-match", "AitherShell", "Desk"]][0],
    ["restore-match", "AitherShell", "Desk"],
  ]);

  // Non-Hyprland hosts stay completely untouched
  assert.equal(minimizeHyprlandWindow({ matchTitle: "AitherShell", isHyprland: false }), false);
  assert.equal(restoreHyprlandWindow({ matchTitle: "AitherShell", isHyprland: false }), false);
});
