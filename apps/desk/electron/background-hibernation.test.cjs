"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const bh = require("./background-hibernation.cjs");
const deskUpdate = require("./desk-update.cjs");

function fakeWindow({ visible = false, minimized = false } = {}) {
  const win = new EventEmitter();
  win._visible = visible;
  win._minimized = minimized;
  win._destroyed = false;
  win.throttlingCalls = [];
  win.sent = [];
  win.isDestroyed = () => win._destroyed;
  win.isVisible = () => win._visible;
  win.isMinimized = () => win._minimized;
  win.webContents = Object.assign(new EventEmitter(), {
    isDestroyed: () => win._destroyed,
    setBackgroundThrottling: (on) => win.throttlingCalls.push(Boolean(on)),
    send: (ch, payload) => win.sent.push([ch, payload]),
  });
  win.show = () => { win._visible = true; win.emit("show"); };
  win.hide = () => { win._visible = false; win.emit("hide"); };
  win.minimize = () => { win._minimized = true; win.emit("minimize"); };
  win.restore = () => { win._minimized = false; win.emit("restore"); };
  return win;
}

test("attachWindowHibernation enforces backgroundThrottling=true when hidden and wakes cleanly on show", () => {
  const win = fakeWindow({ visible: false });
  const detach = bh.attachWindowHibernation(win, { allowUnthrottledVisible: true });

  assert.deepEqual(win.throttlingCalls, [true]);
  assert.equal(win.sent.at(-1)[0], "desk:event");
  assert.equal(win.sent.at(-1)[1].type, "hibernation");
  assert.equal(win.sent.at(-1)[1].hidden, true);

  win.show();
  assert.equal(win.throttlingCalls.at(-1), false);
  assert.equal(win.sent.at(-1)[1].hidden, false);

  win.minimize();
  assert.equal(win.throttlingCalls.at(-1), true);
  assert.equal(win.sent.at(-1)[1].hidden, true);

  win.restore();
  assert.equal(win.throttlingCalls.at(-1), false);

  win.hide();
  assert.equal(win.throttlingCalls.at(-1), true);
  assert.equal(win.sent.at(-1)[1].hidden, true);

  // Regular window (allowUnthrottledVisible=false) keeps backgroundThrottling=true even when visible
  const regular = fakeWindow({ visible: true });
  bh.attachWindowHibernation(regular, { allowUnthrottledVisible: false });
  assert.deepEqual(regular.throttlingCalls, [true]);

  detach();
});

test("resolveLinuxOzonePolicy preserves XWayland click-through when DISPLAY is present and picks Wayland when pure Wayland", () => {
  // Hyprland / XWayland with both DISPLAY and WAYLAND_DISPLAY -> keeps x11 for click-through safety
  const xw = bh.resolveLinuxOzonePolicy({
    platform: "linux",
    argv: ["aitheros"],
    env: { DISPLAY: ":0", WAYLAND_DISPLAY: "wayland-1" },
    needsClickThrough: true,
  });
  assert.equal(xw.ozonePlatform, "x11");
  assert.deepEqual(xw.switches, [["ozone-platform", "x11"]]);

  // Pure Wayland (no DISPLAY) -> selects wayland + WaylandWindowDecorations
  const wl = bh.resolveLinuxOzonePolicy({
    platform: "linux",
    argv: ["aitheros"],
    env: { WAYLAND_DISPLAY: "wayland-1" },
    needsClickThrough: true,
  });
  assert.equal(wl.ozonePlatform, "wayland");
  assert.deepEqual(wl.switches, [["ozone-platform", "wayland"], ["enable-features", "WaylandWindowDecorations"]]);

  // Explicit argv flag wins and appends no duplicate switch
  const explicit = bh.resolveLinuxOzonePolicy({
    platform: "linux",
    argv: ["aitheros", "--ozone-platform=wayland"],
    env: { DISPLAY: ":0", WAYLAND_DISPLAY: "wayland-1" },
  });
  assert.equal(explicit.ozonePlatform, "wayland");
  assert.deepEqual(explicit.switches, []);

  // Headless (no display env) returns no switches cleanly
  const headless = bh.resolveLinuxOzonePolicy({ platform: "linux", argv: ["aitheros"], env: {} });
  assert.equal(headless.ozonePlatform, null);
  assert.deepEqual(headless.switches, []);

  // Non-Linux returns no switches
  assert.deepEqual(bh.resolveLinuxOzonePolicy({ platform: "win32", argv: [], env: {} }).switches, []);
});

test("backgroundCommandLineSwitches caps background V8 heap and respects explicit overrides", () => {
  assert.deepEqual(
    bh.backgroundCommandLineSwitches({ startInBackground: true, argv: ["aitheros", "--background"], env: {} }),
    [["js-flags", "--max-old-space-size=512"]],
  );
  assert.deepEqual(
    bh.backgroundCommandLineSwitches({ startInBackground: false, argv: ["aitheros"], env: {} }),
    [],
  );
  assert.deepEqual(
    bh.backgroundCommandLineSwitches({ startInBackground: true, argv: ["aitheros", "--js-flags=--max-old-space-size=1024"], env: {} }),
    [],
  );
  assert.deepEqual(
    bh.backgroundCommandLineSwitches({ startInBackground: false, argv: ["aitheros"], env: { AWDESK_JS_MAX_HEAP_MB: "384" } }),
    [["js-flags", "--max-old-space-size=384"]],
  );
});

test("shouldRecoverGoneProcess blocks GPU/renderer recovery during shutdown or OS kill (prevents SIGTRAP coredump)", () => {
  assert.equal(bh.shouldRecoverGoneProcess({ isQuitting: true, details: { reason: "crashed" } }), false);
  assert.equal(bh.shouldRecoverGoneProcess({ isQuitting: false, details: { reason: "killed" } }), false);
  assert.equal(bh.shouldRecoverGoneProcess({ isQuitting: false, details: { reason: "clean-exit" } }), false);
  assert.equal(bh.shouldRecoverGoneProcess({ isQuitting: false, details: { reason: "crashed" } }), true);
  assert.equal(bh.shouldRecoverGoneProcess({ isQuitting: false, details: { reason: "oom" } }), true);
});

test("installGracefulSignalShutdown is idempotent on SIGTERM/SIGINT/SIGHUP and arms hard exit fallback", () => {
  const proc = new EventEmitter();
  const events = [];
  let timerCb = null;
  const appStub = {
    quit: () => events.push("quit"),
    exit: (code) => events.push(`exit:${code}`),
  };
  const handle = bh.installGracefulSignalShutdown({
    processObj: proc,
    app: appStub,
    onBeforeShutdown: (sig) => events.push(`before:${sig}`),
    forceExitMs: 2500,
    setTimeoutImpl: (cb) => { timerCb = cb; return { unref() {} }; },
    clearTimeoutImpl: () => { timerCb = null; },
  });

  proc.emit("SIGTERM");
  proc.emit("SIGTERM"); // idempotent: ignored
  proc.emit("SIGINT");  // idempotent: ignored
  assert.deepEqual(events, ["before:SIGTERM", "quit"]);
  assert.equal(handle.isTriggered(), true);
  assert.equal(typeof timerCb, "function");

  timerCb();
  assert.deepEqual(events, ["before:SIGTERM", "quit", "exit:0"]);
  handle.dispose();
});

test("pruneStaleAsarBackups removes stale .bak / .pre-* / .tmp ASAR backups while preserving app.asar and system dirs", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-asar-hygiene-"));
  try {
    const resDir = path.join(tmp, "current", "resources");
    fs.mkdirSync(resDir, { recursive: true });
    fs.writeFileSync(path.join(resDir, "app.asar"), "live-asar");
    fs.writeFileSync(path.join(resDir, "app.asar.bak"), "stale-bak-12345");
    fs.writeFileSync(path.join(resDir, "app.asar.pre-actiondesk-fix"), "stale-pre-67890");
    fs.writeFileSync(path.join(resDir, "app.asar.tmp.123"), "stale-tmp");
    fs.writeFileSync(path.join(resDir, "app-update.yml"), "provider: generic\n");

    const out = deskUpdate.pruneStaleAsarBackups([resDir, "/opt/awdesk/resources"]);
    assert.equal(out.removed.length, 3);
    assert.ok(out.bytesFreed > 0);
    assert.equal(fs.existsSync(path.join(resDir, "app.asar")), true, "live app.asar must never be deleted");
    assert.equal(fs.existsSync(path.join(resDir, "app-update.yml")), true);
    assert.equal(fs.existsSync(path.join(resDir, "app.asar.bak")), false);
    assert.equal(fs.existsSync(path.join(resDir, "app.asar.pre-actiondesk-fix")), false);
    assert.equal(fs.existsSync(path.join(resDir, "app.asar.tmp.123")), false);
    assert.ok(out.skipped.some((s) => s.reason === "system-path"), "/opt system paths must be skipped");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("hasVisibleWindow distinguishes live visible windows from hidden/minimized ones", () => {
  const hidden = fakeWindow({ visible: false });
  const minimized = fakeWindow({ visible: true, minimized: true });
  const visible = fakeWindow({ visible: true, minimized: false });

  assert.equal(bh.hasVisibleWindow({ getAllWindows: () => [hidden, minimized] }), false);
  assert.equal(bh.hasVisibleWindow({ getAllWindows: () => [hidden, visible] }), true);
  assert.equal(bh.hasVisibleWindow({ getAllWindows: () => [] }), false);
});
