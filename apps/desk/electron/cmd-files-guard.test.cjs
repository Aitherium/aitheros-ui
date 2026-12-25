"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  DEFAULT_FILES_COOLDOWN_MS,
  sanitizeCallerMeta,
  sanitizeUrlOriginPath,
  resolveCooldownMs,
  createFilesCmdHandler,
} = require("./cmd-files-guard.cjs");

function mkTmpDir(context) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-cmd-files-test-"));
  context.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test("sanitizeUrlOriginPath and sanitizeCallerMeta strip secrets, query strings, hashes, and control chars", () => {
  assert.equal(
    sanitizeUrlOriginPath("https://user:pass@app.aitherium.com/os/taskbar?token=secret#frag"),
    "https://app.aitherium.com/os/taskbar",
  );
  assert.equal(sanitizeUrlOriginPath("javascript:alert(1)"), "");
  assert.equal(sanitizeUrlOriginPath("not a url"), "");

  const meta = sanitizeCallerMeta({
    origin: "https://app.aitherium.com\r\nX-Injected: 1",
    referer: "https://app.aitherium.com/solo?app=files&api_key=abc#top",
    userAgent: "Mozilla/5.0\nTestAgent",
    secFetchSite: "cross-site",
    secFetchMode: "cors",
    remoteAddress: "127.0.0.1",
    source: "taskbar-fallback",
  });
  assert.equal(meta.origin, "https://app.aitherium.comX-Injected: 1");
  assert.equal(meta.referer, "https://app.aitherium.com/solo");
  assert.equal(meta.userAgent, "Mozilla/5.0TestAgent");
  assert.equal(meta.secFetchSite, "cross-site");
  assert.equal(meta.secFetchMode, "cors");
  assert.equal(meta.remoteAddress, "127.0.0.1");
  assert.equal(meta.source, "taskbar-fallback");
});

test("resolveCooldownMs defaults to 15s and clamps valid overrides", () => {
  assert.equal(DEFAULT_FILES_COOLDOWN_MS, 15_000);
  assert.equal(resolveCooldownMs(undefined, {}), 15_000);
  assert.equal(resolveCooldownMs(undefined, { AITHER_FILES_CMD_COOLDOWN_MS: "0" }), 0);
  assert.equal(resolveCooldownMs(undefined, { AITHER_FILES_CMD_COOLDOWN_MS: "999999" }), 120_000);
  assert.equal(resolveCooldownMs(undefined, { AITHER_FILES_CMD_COOLDOWN_MS: "nope" }), 15_000);
  assert.equal(resolveCooldownMs(5000, { AITHER_FILES_CMD_COOLDOWN_MS: "0" }), 5000);
});

test("createFilesCmdHandler throttles rapid repeat spawns and logs sanitized caller metadata", (context) => {
  const dir = mkTmpDir(context);
  const logPath = path.join(dir, "desk-cmd-files.log");
  const spawns = [];
  const logged = [];
  let clock = Date.parse("2026-12-25T18:25:16.146Z");
  const strataBin = path.join(dir, ".local", "bin", "awnix-strata-files");

  const handler = createFilesCmdHandler({
    platform: "linux",
    homedir: dir,
    existsSync: (p) => p === strataBin,
    spawnFn: (cmd, args, opts) => {
      spawns.push({ cmd, args, opts });
      return { unref() {} };
    },
    now: () => clock,
    logPath,
    logger: (msg, rec) => logged.push([msg, rec]),
  });

  // First call spawns awnix-strata-files with zero args.
  const r1 = handler({ action: "files", cwd: "/home/secret/path" }, {
    origin: "https://app.aitherium.com",
    referer: "https://app.aitherium.com/os?token=supersecret#h",
    userAgent: "AitherBrowser/1.0",
    secFetchSite: "cross-site",
    secFetchMode: "cors",
    remoteAddress: "127.0.0.1",
    source: "web-taskbar",
  });
  assert.deepEqual(r1, { ok: true, action: "files", via: "strata" });
  assert.equal(spawns.length, 1);
  assert.equal(spawns[0].cmd, strataBin);
  assert.deepEqual(spawns[0].args, []);

  // Live regression: repeat call 10.15s later (like 18:25:16 -> 18:25:26) must be throttled.
  clock += 10_150;
  const r2 = handler({ action: "files" }, { remoteAddress: "127.0.0.1", userAgent: "python-urllib/3.13" });
  assert.equal(r2.ok, true);
  assert.equal(r2.action, "files");
  assert.equal(r2.throttled, true);
  assert.equal(r2.retryAfterMs, 4850);
  assert.equal(spawns.length, 1);

  // After cooldown expires, spawning resumes.
  clock += 5_000;
  const r3 = handler({ action: "files" }, { remoteAddress: "127.0.0.1" });
  assert.deepEqual(r3, { ok: true, action: "files", via: "strata" });
  assert.equal(spawns.length, 2);

  // Check JSONL attribution log contains no secrets or raw cwd paths.
  const raw = fs.readFileSync(logPath, "utf8");
  assert.equal(raw.includes("supersecret"), false);
  assert.equal(raw.includes("/home/secret/path"), false);
  const rows = raw.trim().split("\n").map((line) => JSON.parse(line));
  assert.equal(rows.length, 3);
  assert.equal(rows[0].outcome, "spawn");
  assert.equal(rows[0].hasCwd, true);
  assert.equal(rows[0].referer, "https://app.aitherium.com/os");
  assert.equal(rows[0].source, "web-taskbar");
  assert.equal(rows[1].outcome, "throttled");
  assert.equal(rows[1].retryAfterMs, 4850);
  assert.equal(rows[1].userAgent, "python-urllib/3.13");
  assert.equal(rows[2].outcome, "spawn");
  assert.equal(logged.length, 3);
});

test("createFilesCmdHandler falls back to xdg-open, does not latch cooldown on spawn error, bounds logs, and supports non-linux", (context) => {
  const dir = mkTmpDir(context);
  const logPath = path.join(dir, "bounded.log");
  let clock = 1_000_000;
  let shouldThrow = true;
  const spawns = [];

  const linuxHandler = createFilesCmdHandler({
    platform: "linux",
    homedir: dir,
    existsSync: () => false,
    spawnFn: (cmd, args) => {
      if (shouldThrow) throw new Error("ENOENT missing xdg-open");
      spawns.push({ cmd, args });
      return { unref() {} };
    },
    now: () => clock,
    cooldownMs: 10_000,
    logPath,
    maxLogEntries: 2,
  });

  const failRes = linuxHandler({ action: "files" }, {});
  assert.equal(failRes.ok, false);
  assert.match(failRes.error, /ENOENT/);

  // Immediate retry after error must NOT be blocked by cooldown.
  shouldThrow = false;
  const okRes = linuxHandler({ action: "files", cwd: "/tmp/example" }, {});
  assert.deepEqual(okRes, { ok: true, action: "files", via: "xdg-open" });
  assert.deepEqual(spawns, [{ cmd: "xdg-open", args: ["/tmp/example"] }]);

  // Third event pushes log past maxLogEntries=2; only the latest 2 remain.
  clock += 1000;
  const throttled = linuxHandler({ action: "files" }, {});
  assert.equal(throttled.throttled, true);
  const rows = fs.readFileSync(logPath, "utf8").trim().split("\n").map((l) => JSON.parse(l));
  assert.equal(rows.length, 2);
  assert.deepEqual(rows.map((r) => r.outcome), ["xdg-open", "throttled"]);

  // Non-Linux uses openPathFn.
  const opened = [];
  const winHandler = createFilesCmdHandler({
    platform: "win32",
    homedir: "C:\\Users\\test",
    openPathFn: (target) => opened.push(target),
    now: () => 5_000,
    cooldownMs: 0,
    logPath: path.join(dir, "win.log"),
  });
  assert.deepEqual(winHandler({ action: "files" }, {}), { ok: true, action: "files", via: "shell.openPath" });
  assert.deepEqual(opened, ["C:\\Users\\test"]);
});
