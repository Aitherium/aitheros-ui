"use strict";

/**
 * chuzz-bridge.cjs -- native bridge from awdesk to the local Rust/Blitz Chuzz browser.
 *
 * Unifies Chuzz (`chuzz-gui`, `chuzz-headless`, `chuzz-agent`, and `chuzz-control`
 * instance descriptors) into awdesk's loopback control plane (:47931) alongside
 * AitherBrowser and Obscura. Pure Node (zero Electron dependencies).
 */

const childProcess = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

function isWebUrl(url) {
  try {
    const u = new URL(String(url || "").trim());
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}

function findExecutable(names, extraPaths = [], { env = process.env, fsImpl = fs, platform = process.platform } = {}) {
  const isWin = platform === "win32";
  const accessMode = isWin ? fs.constants.F_OK : fs.constants.X_OK;
  const withExt = (n) => (isWin && n && !/\.(exe|cmd|bat)$/i.test(n) ? [n, `${n}.exe`] : [n]);
  const candidates = [];
  for (const ep of extraPaths) {
    if (ep) candidates.push(...withExt(ep));
  }
  const pathDirs = String(env.PATH || "").split(path.delimiter).filter(Boolean);
  for (const name of names) {
    for (const candidateName of withExt(name)) {
      for (const dir of pathDirs) candidates.push(path.join(dir, candidateName));
    }
  }
  for (const p of candidates) {
    if (!p) continue;
    try {
      fsImpl.accessSync(p, accessMode);
      return p;
    } catch { /* try next */ }
  }
  return "";
}

function controlDirs({ env = process.env, tmpDir = os.tmpdir() } = {}) {
  const out = [];
  if (env.CHUZZ_CONTROL_DIR) out.push(env.CHUZZ_CONTROL_DIR);
  if (env.XDG_RUNTIME_DIR) out.push(path.join(env.XDG_RUNTIME_DIR, "chuzz-control"));
  out.push(path.join(tmpDir, "chuzz-control"));
  return [...new Set(out)];
}

function pidAlive(pid) {
  const n = Number(pid);
  if (!Number.isInteger(n) || n <= 1) return false;
  try {
    process.kill(n, 0);
    return true;
  } catch {
    return false;
  }
}

function discoverInstances({ env = process.env, fsImpl = fs, tmpDir = os.tmpdir(), checkPid = pidAlive } = {}) {
  const out = [];
  for (const dir of controlDirs({ env, tmpDir })) {
    let entries;
    try {
      entries = fsImpl.readdirSync(dir);
    } catch {
      continue;
    }
    for (const name of entries) {
      if (!/^chuzz-.*\.json$/i.test(name)) continue;
      const full = path.join(dir, name);
      try {
        const raw = JSON.parse(fsImpl.readFileSync(full, "utf8"));
        if (!raw || typeof raw !== "object") continue;
        const pid = Number(raw.pid || 0);
        if (pid && !checkPid(pid)) continue;
        out.push({
          file: full,
          pid: pid || null,
          socket: String(raw.socket || raw.socket_path || ""),
          addr: String(raw.addr || raw.tcp || ""),
          version: String(raw.version || ""),
        });
      } catch { /* ignore stale/malformed descriptor */ }
    }
  }
  return out;
}

function createChuzzBridge({
  env = process.env,
  home = os.homedir(),
  fsImpl = fs,
  spawnImpl = childProcess.spawn,
  execFileImpl = childProcess.execFile,
  checkPid = pidAlive,
} = {}) {
  const resolveBins = () => ({
    gui: findExecutable(
      ["chuzz-gui", "chuzz"],
      [
        env.CHUZZ_GUI_BIN || "",
        path.join(home, ".local", "bin", "chuzz-gui"),
        path.join(home, "dev", "chuzz", "target-gui", "release", "chuzz-gui"),
        path.join(home, "dev", "chuzz", "target", "release", "chuzz-gui"),
      ],
      { env, fsImpl },
    ),
    headless: findExecutable(
      ["chuzz-headless"],
      [
        env.CHUZZ_HEADLESS_BIN || "",
        path.join(home, ".local", "bin", "chuzz-headless"),
        path.join(home, "dev", "chuzz", "target", "release", "chuzz-headless"),
      ],
      { env, fsImpl },
    ),
    agent: findExecutable(
      ["chuzz-agent"],
      [
        env.CHUZZ_AGENT_BIN || "",
        path.join(home, ".local", "bin", "chuzz-agent"),
        path.join(home, "dev", "chuzz", "target", "release", "chuzz-agent"),
      ],
      { env, fsImpl },
    ),
  });

  function status() {
    const binaries = resolveBins();
    const instances = discoverInstances({ env, fsImpl, checkPid });
    const installed = Boolean(binaries.gui || binaries.headless || binaries.agent);
    return {
      ok: true,
      engine: "chuzz",
      installed,
      binaries,
      running: instances.length > 0,
      instances,
    };
  }

  function openUrl(url = "", { compareEngines = false } = {}) {
    const bins = resolveBins();
    if (!bins.gui) {
      return { ok: false, error: "chuzz-gui binary not found (install ~/.local/bin/chuzz-gui)" };
    }
    const raw = String(url || "").trim();
    if (raw && !isWebUrl(raw)) {
      return { ok: false, error: "chuzz only opens http(s) URLs" };
    }
    const args = [];
    if (compareEngines) args.push("--compare-engines");
    if (raw) args.push(raw);
    try {
      const child = spawnImpl(bins.gui, args, {
        detached: true,
        stdio: "ignore",
        env: { ...env, AWNIX_BROWSER_REENTRY: "1" },
      });
      if (child && typeof child.unref === "function") child.unref();
      return { ok: true, launched: true, binary: bins.gui, url: raw || null, pid: child && child.pid ? child.pid : null };
    } catch (err) {
      return { ok: false, error: `chuzz-gui launch failed: ${err && err.message ? err.message : String(err)}` };
    }
  }

  function renderUrl(url, { mode = "text", timeoutMs = 20000 } = {}) {
    const raw = String(url || "").trim();
    if (!isWebUrl(raw)) return Promise.resolve({ ok: false, error: "chuzz render requires an http(s) URL" });
    const bins = resolveBins();
    const bin = bins.headless || bins.agent;
    if (!bin) return Promise.resolve({ ok: false, error: "chuzz-headless binary not found" });
    const safeMode = ["text", "html", "dom", "markdown"].includes(String(mode || "").toLowerCase())
      ? String(mode).toLowerCase()
      : "text";
    const args = safeMode === "html" ? ["--dump-dom", raw] : [raw];
    return new Promise((resolve) => {
      try {
        execFileImpl(bin, args, { timeout: Math.max(1000, Math.min(60000, Number(timeoutMs) || 20000)), maxBuffer: 4 * 1024 * 1024, env }, (err, stdout, stderr) => {
          if (err) {
            return resolve({
              ok: false,
              engine: "chuzz",
              url: raw,
              error: (stderr && String(stderr).trim()) || err.message || "chuzz render failed",
            });
          }
          resolve({
            ok: true,
            engine: "chuzz",
            mode: safeMode,
            url: raw,
            content: String(stdout || "").slice(0, 120000),
          });
        });
      } catch (err) {
        resolve({ ok: false, engine: "chuzz", url: raw, error: err && err.message ? err.message : String(err) });
      }
    });
  }

  return { status, openUrl, renderUrl, resolveBins };
}

module.exports = {
  createChuzzBridge,
  discoverInstances,
  findExecutable,
  isWebUrl,
};
