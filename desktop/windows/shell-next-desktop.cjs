"use strict";

/**
 * shell-next-desktop.cjs — Opt-in Windows/cross-OS launcher hook for AitherOS Shell Next
 * (`aitheros-shell.exe` / `aitheros-shell`, SolidJS + PathScale Blitz / Tauri 2 dual-runtime).
 *
 * Lives alongside `apps/desk` without replacing or modifying AitherOS Desk defaults.
 * Discovery uses portable user/repo paths and skips gracefully when the native binary
 * has not been downloaded or built yet.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const SHELL_NEXT_BINARY_WIN = "aitheros-shell.exe";
const SHELL_NEXT_BINARY_UNIX = "aitheros-shell";
const SHELL_NEXT_RUNTIMES = Object.freeze(["auto", "blitz", "webview"]);
const SHELL_NEXT_DEFAULT_RUNTIME = "auto";
const DEFAULT_UI_ROOT = path.resolve(__dirname, "..", "..");

function normalizeRuntime(runtime, env = process.env) {
  const raw = String(
    (runtime !== undefined && runtime !== null && runtime !== "")
      ? runtime
      : (env && env.AITHEROS_SHELL_RUNTIME) || SHELL_NEXT_DEFAULT_RUNTIME,
  ).trim().toLowerCase();
  if (SHELL_NEXT_RUNTIMES.includes(raw)) return raw;
  return SHELL_NEXT_DEFAULT_RUNTIME;
}

function readJsonSafe(filePath) {
  try {
    if (!fs.existsSync(filePath)) return null;
    const parsed = JSON.parse(fs.readFileSync(filePath, "utf8"));
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch (_) {
    return null;
  }
}

function isTruthyFlag(val) {
  if (typeof val === "boolean") return val;
  const s = String(val || "").trim().toLowerCase();
  return s === "1" || s === "true" || s === "yes" || s === "on";
}

function isFalsyFlag(val) {
  if (val === false) return true;
  const s = String(val || "").trim().toLowerCase();
  return s === "0" || s === "false" || s === "no" || s === "off";
}

/**
 * Returns true only when the user explicitly opted into AitherOS Shell Next via env
 * (`AITHEROS_SHELL_NEXT=1` or `AITHER_COMPANION_SHELL=shell-next`) or `~/.aither/settings.json`.
 * Defaults to false so `apps/desk` remains the default companion shell.
 */
function isShellNextOptIn({ env = process.env, homeDir = os.homedir() } = {}) {
  const e = env || {};
  if (e.AITHEROS_SHELL_NEXT !== undefined && e.AITHEROS_SHELL_NEXT !== "") {
    if (isFalsyFlag(e.AITHEROS_SHELL_NEXT)) return false;
    if (isTruthyFlag(e.AITHEROS_SHELL_NEXT)) return true;
  }
  const companionEnv = String(e.AITHER_COMPANION_SHELL || "").trim().toLowerCase();
  if (companionEnv) {
    return companionEnv === "shell-next" || companionEnv === "aitheros-shell";
  }

  const settings = readJsonSafe(path.join(homeDir, ".aither", "settings.json"));
  if (settings) {
    if (settings.shell_next && typeof settings.shell_next === "object" && settings.shell_next.enabled !== undefined) {
      return isTruthyFlag(settings.shell_next.enabled);
    }
    if (settings.desktop && typeof settings.desktop === "object" && settings.desktop.companion_shell) {
      const choice = String(settings.desktop.companion_shell).trim().toLowerCase();
      return choice === "shell-next" || choice === "aitheros-shell";
    }
  }
  return false;
}

function candidateBinaryNames(runtime, platform = process.platform) {
  const isWin = platform === "win32";
  const ext = isWin ? ".exe" : "";
  if (runtime === "blitz") {
    return [`aitheros-shell-blitz${ext}`, `aitheros-shell${ext}`];
  }
  if (runtime === "webview") {
    return [`aitheros-shell-webview${ext}`, `aitheros-shell${ext}`];
  }
  return [`aitheros-shell${ext}`, `aitheros-shell-blitz${ext}`, `aitheros-shell-webview${ext}`];
}

function candidateSearchDirs({
  platform = process.platform,
  env = process.env,
  homeDir = os.homedir(),
  repoRoot = DEFAULT_UI_ROOT,
} = {}) {
  const e = env || {};
  const isWin = platform === "win32";
  const dirs = [];
  const pushUnique = (d) => {
    if (!d || typeof d !== "string") return;
    if (!dirs.includes(d)) dirs.push(d);
  };

  if (isWin) {
    const localAppData = (e.LOCALAPPDATA && String(e.LOCALAPPDATA).trim())
      || path.join(homeDir, "AppData", "Local");
    pushUnique(path.join(localAppData, "AitherOS", "shell-next"));
    pushUnique(path.join(localAppData, "AitherOS", "bin"));
    pushUnique(path.join(homeDir, ".aither", "bin"));
    pushUnique(path.join(homeDir, ".local", "bin"));
    if (repoRoot) {
      pushUnique(path.join(repoRoot, "apps", "shell-next", "target", "x86_64-pc-windows-msvc", "release"));
      pushUnique(path.join(repoRoot, "apps", "shell-next", "target", "release"));
      pushUnique(path.join(repoRoot, "apps", "shell-next", "target", "debug"));
    }
  } else {
    const dataHome = (e.XDG_DATA_HOME && String(e.XDG_DATA_HOME).trim())
      || path.join(homeDir, ".local", "share");
    pushUnique(path.join(homeDir, ".local", "lib", "aitheros-shell"));
    pushUnique(path.join(dataHome, "aitheros-shell"));
    pushUnique(path.join(dataHome, "aitheros-shell", "bin"));
    pushUnique(path.join(homeDir, ".local", "bin"));
    if (repoRoot) {
      pushUnique(path.join(repoRoot, "apps", "shell-next", "target", "release"));
      pushUnique(path.join(repoRoot, "apps", "shell-next", "target", "debug"));
    }
  }

  const pathDelim = isWin ? ";" : ":";
  const rawPath = String(e.PATH || e.Path || "");
  if (rawPath) {
    for (const seg of rawPath.split(pathDelim)) {
      const clean = seg.trim();
      if (clean) pushUnique(clean);
    }
  }
  return dirs;
}

function isRegularFile(p) {
  try {
    return fs.statSync(p).isFile();
  } catch (_) {
    return false;
  }
}

function resolveShellNextBinary({
  runtime,
  platform = process.platform,
  env = process.env,
  homeDir = os.homedir(),
  repoRoot = DEFAULT_UI_ROOT,
} = {}) {
  const e = env || {};
  const rt = normalizeRuntime(runtime, e);
  const searched = [];

  const envBin = String(e.AITHEROS_SHELL_BIN || "").trim();
  if (envBin) {
    searched.push(envBin);
    if (isRegularFile(envBin)) {
      return {
        found: true,
        binPath: envBin,
        binaryName: path.basename(envBin),
        runtime: rt,
        source: "env",
        searched,
      };
    }
  }

  const names = candidateBinaryNames(rt, platform);
  const dirs = candidateSearchDirs({ platform, env: e, homeDir, repoRoot });
  for (const name of names) {
    for (const dir of dirs) {
      const cand = path.join(dir, name);
      searched.push(cand);
      if (isRegularFile(cand)) {
        return {
          found: true,
          binPath: cand,
          binaryName: name,
          runtime: rt,
          source: "discovered",
          searched,
        };
      }
    }
  }

  return {
    found: false,
    binPath: null,
    binaryName: platform === "win32" ? SHELL_NEXT_BINARY_WIN : SHELL_NEXT_BINARY_UNIX,
    runtime: rt,
    source: "missing",
    searched,
  };
}

function buildShellNextLaunchSpec({
  runtime,
  blitzControl = false,
  extraArgs = [],
  platform = process.platform,
  env = process.env,
  homeDir = os.homedir(),
  repoRoot = DEFAULT_UI_ROOT,
} = {}) {
  const rt = normalizeRuntime(runtime, env);
  const resolved = resolveShellNextBinary({ runtime: rt, platform, env, homeDir, repoRoot });
  const args = [];
  if (blitzControl) {
    args.push("--blitz-control");
  }
  for (const a of Array.isArray(extraArgs) ? extraArgs : []) {
    const s = String(a);
    if (s === "--blitz-control" && args.includes("--blitz-control")) continue;
    args.push(s);
  }
  const childEnv = {
    ...(env || {}),
    AITHEROS_SHELL_RUNTIME: rt,
  };

  if (!resolved.found) {
    return {
      ok: false,
      binPath: null,
      binaryName: resolved.binaryName,
      args,
      env: childEnv,
      runtime: rt,
      reason: "binary_not_found",
      fallback: "apps/desk",
      searched: resolved.searched,
    };
  }

  return {
    ok: true,
    binPath: resolved.binPath,
    binaryName: resolved.binaryName,
    args,
    env: childEnv,
    runtime: rt,
    reason: "ready",
    fallback: "apps/desk",
    searched: resolved.searched,
  };
}

function launchShellNext(opts = {}) {
  const spec = buildShellNextLaunchSpec(opts);
  if (!spec.ok || !spec.binPath) {
    return {
      launched: false,
      skipped: true,
      reason: spec.reason || "binary_not_found",
      fallback: "apps/desk",
      runtime: spec.runtime,
      binPath: null,
      args: spec.args,
    };
  }

  const spawnImpl = typeof opts.spawnFn === "function" ? opts.spawnFn : spawn;
  try {
    const child = spawnImpl(spec.binPath, spec.args, {
      detached: true,
      stdio: "ignore",
      windowsHide: false,
      env: spec.env,
    });
    if (child && typeof child.on === "function") {
      child.on("error", () => {});
    }
    if (child && typeof child.unref === "function") {
      child.unref();
    }
    return {
      launched: true,
      skipped: false,
      pid: child && typeof child.pid === "number" ? child.pid : null,
      binPath: spec.binPath,
      args: spec.args,
      runtime: spec.runtime,
    };
  } catch (err) {
    return {
      launched: false,
      skipped: false,
      reason: `spawn_failed: ${err && err.message ? err.message : String(err)}`,
      fallback: "apps/desk",
      runtime: spec.runtime,
      binPath: spec.binPath,
      args: spec.args,
    };
  }
}

function launchShellNextIfOptIn(opts = {}) {
  if (!opts.force && !isShellNextOptIn({ env: opts.env, homeDir: opts.homeDir })) {
    return {
      launched: false,
      skipped: true,
      reason: "opt_in_disabled",
      fallback: "apps/desk",
      runtime: normalizeRuntime(opts.runtime, opts.env),
      binPath: null,
      args: [],
    };
  }
  return launchShellNext(opts);
}

function runCli(argv = process.argv.slice(2)) {
  let runtime = "";
  let blitzControl = false;
  let resolveOnly = false;
  let dryRun = false;
  let optInOnly = false;
  const extraArgs = [];

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--help" || arg === "-h") {
      console.log(
        "Usage: node shell-next-desktop.cjs [--runtime auto|blitz|webview] [--blitz|--webview] [--blitz-control] [--resolve|--dry-run] [--opt-in-only] [-- EXTRA_ARGS...]",
      );
      return 0;
    }
    if (arg === "--runtime" && i + 1 < argv.length) {
      runtime = argv[++i];
    } else if (arg.startsWith("--runtime=")) {
      runtime = arg.slice("--runtime=".length);
    } else if (arg === "--blitz") {
      runtime = "blitz";
    } else if (arg === "--webview") {
      runtime = "webview";
    } else if (arg === "--blitz-control") {
      blitzControl = true;
    } else if (arg === "--resolve" || arg === "--which") {
      resolveOnly = true;
    } else if (arg === "--dry-run") {
      dryRun = true;
    } else if (arg === "--opt-in-only") {
      optInOnly = true;
    } else if (arg === "--") {
      extraArgs.push(...argv.slice(i + 1));
      break;
    } else {
      extraArgs.push(arg);
    }
  }

  if (resolveOnly) {
    const res = resolveShellNextBinary({ runtime });
    console.log(JSON.stringify({
      found: res.found,
      binPath: res.binPath,
      binaryName: res.binaryName,
      runtime: res.runtime,
      optIn: isShellNextOptIn(),
    }));
    return res.found ? 0 : 1;
  }

  if (dryRun) {
    const spec = buildShellNextLaunchSpec({ runtime, blitzControl, extraArgs });
    console.log(JSON.stringify({
      ok: spec.ok,
      binPath: spec.binPath,
      args: spec.args,
      runtime: spec.runtime,
      reason: spec.reason,
      fallback: spec.fallback,
      optIn: isShellNextOptIn(),
    }));
    return spec.ok ? 0 : 1;
  }

  const res = optInOnly
    ? launchShellNextIfOptIn({ runtime, blitzControl, extraArgs })
    : launchShellNext({ runtime, blitzControl, extraArgs });
  console.log(JSON.stringify(res));
  return res.launched || res.skipped ? 0 : 1;
}

if (require.main === module) {
  process.exit(runCli());
}

module.exports = {
  SHELL_NEXT_BINARY_WIN,
  SHELL_NEXT_BINARY_UNIX,
  SHELL_NEXT_RUNTIMES,
  SHELL_NEXT_DEFAULT_RUNTIME,
  normalizeRuntime,
  isShellNextOptIn,
  candidateBinaryNames,
  candidateSearchDirs,
  resolveShellNextBinary,
  buildShellNextLaunchSpec,
  launchShellNext,
  launchShellNextIfOptIn,
  runCli,
};
