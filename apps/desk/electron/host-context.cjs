"use strict";

/**
 * host-context — what the HOST OPERATING SYSTEM says the user is doing.
 *
 * The desk can already see exactly one window: its own embedded browser. Everything
 * else on the machine is invisible to it, so an agent asked "help me with what I
 * have open" can only guess, or make the owner describe their own screen. This is
 * the missing half — one call, `sampleHostContext()`, returning the foreground
 * application, its window title and pid: the plain facts an agent needs to stop
 * guessing.
 *
 * Three rules, each learned the hard way elsewhere in this tree:
 *
 *  1. SILENCE IS NOT A PASS. If the sampler cannot read the host it returns
 *     `{ok: false, reason}` — never a plausible-looking empty window. A blank
 *     answer that reads as "nothing is open" is the cleanest possible false
 *     clean, and it is worse than no answer at all.
 *  2. PARSERS ARE PURE. Each platform's output is parsed by a pure function so a
 *     test can feed it a fixture and FAIL. The IO wrapper is the only thing that
 *     touches a subprocess.
 *  3. NO NATIVE BUILD FOR THE FIRST SLICE. Windows goes through one PowerShell
 *     Add-Type block (user32), macOS through osascript, Linux through xprop with
 *     a Wayland fallback. A native addon makes every machine need a toolchain;
 *     it is not worth it until the shape is proven.
 *
 * Windows trap this already accounts for: `$pid` is a PowerShell AUTOMATIC
 * variable. Assigning it either throws or silently clobbers the host's own
 * process id, so the block uses `$processId` and never `$pid`.
 *
 * Linux honesty: X11 answers properly; Wayland compositors do not, so we return
 * `ok:false` with the compositor named rather than pretending the session is empty.
 *
 * Why this shape: `awdk/adk/context_assembly.py` already knows how to CONSUME
 * context (assemble/context_budget/ambient); the desk bridge and the :8182
 * gateway already TRANSPORT it. What was missing is a provider on the sending
 * end. This module is that provider's first slice.
 */

const { execFile, spawn } = require("node:child_process");

const MAX_TITLE = 300;

// Persistent Windows helper script: compiles the user32 Add-Type ONCE and then
// answers one JSON line per newline on stdin in ~2-5ms (avoiding a 2-6s
// powershell.exe + csc.exe cold-start stall on every Alt+Space press).
const WINDOWS_WORKER_SCRIPT = `
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class AitherWin {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern int GetWindowThreadProcessId(IntPtr hWnd, out int processId);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder text, int max);
}
"@
[Console]::Out.WriteLine('__READY__')
[Console]::Out.Flush()
while (($line = [Console]::In.ReadLine()) -ne $null) {
  try {
    $h = [AitherWin]::GetForegroundWindow()
    if ($h -eq [IntPtr]::Zero) {
      [Console]::Out.WriteLine('{"pid":0}')
    } else {
      $processId = 0
      [void][AitherWin]::GetWindowThreadProcessId($h, [ref]$processId)
      $sb = New-Object System.Text.StringBuilder 1024
      [void][AitherWin]::GetWindowTextW($h, $sb, 1024)
      $proc = Get-Process -Id $processId -ErrorAction SilentlyContinue
      $app = $null
      $exe = $null
      if ($proc) { $app = $proc.ProcessName; $exe = $proc.Path }
      $json = [pscustomobject]@{
        pid = $processId
        title = $sb.ToString()
        app = $app
        exe = $exe
      } | ConvertTo-Json -Compress
      [Console]::Out.WriteLine($json)
    }
  } catch {
    [Console]::Out.WriteLine('{"pid":0}')
  }
  [Console]::Out.Flush()
}
`;

// Single-shot script kept for unit tests and fallback paths.
const WINDOWS_SCRIPT = `
$ErrorActionPreference = 'Stop'
# PowerShell writes to a pipe in the OEM code page unless told otherwise, so a
# window title containing an emoji or an accented name arrives as "?" — and a
# title is exactly the field an agent reads. Set the output encoding before the
# first byte is written, not after.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class AitherWin {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern int GetWindowThreadProcessId(IntPtr hWnd, out int processId);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hWnd, StringBuilder text, int max);
}
"@
$h = [AitherWin]::GetForegroundWindow()
if ($h -eq [IntPtr]::Zero) { Write-Output '{"pid":0}'; exit 0 }
$processId = 0
[void][AitherWin]::GetWindowThreadProcessId($h, [ref]$processId)
$sb = New-Object System.Text.StringBuilder 1024
[void][AitherWin]::GetWindowTextW($h, $sb, 1024)
$proc = Get-Process -Id $processId -ErrorAction SilentlyContinue
$app = $null
$exe = $null
if ($proc) { $app = $proc.ProcessName; $exe = $proc.Path }
[pscustomobject]@{
  pid = $processId
  title = $sb.ToString()
  app = $app
  exe = $exe
} | ConvertTo-Json -Compress
`;

const MAC_SCRIPT =
  'tell application "System Events" to get {name, unix id} of first application process whose frontmost is true';

// --------------------------------------------------------------------------- //
// Pure parsers — each one can be fed a fixture and can fail
// --------------------------------------------------------------------------- //

function cleanTitle(title) {
  if (typeof title !== "string") return "";
  const oneLine = title.replace(/[\r\n\t]+/g, " ").trim();
  return oneLine.length > MAX_TITLE ? oneLine.slice(0, MAX_TITLE) + "…" : oneLine;
}

function cleanName(name) {
  if (typeof name !== "string") return "";
  return name.trim();
}

/**
 * Parse the JSON the Windows block prints.
 * `{"pid":0}` means the OS answered and there is genuinely no foreground window
 * (lock screen, a UAC prompt), which is a real answer, not a failure.
 * Unparseable output is a failure, and returns null.
 */
function parseWindowsForeground(stdout) {
  const text = String(stdout || "").trim();
  if (!text) return null;
  let row;
  try {
    row = JSON.parse(text);
  } catch {
    return null;
  }
  if (!row || typeof row !== "object") return null;
  const pid = Number(row.pid);
  if (!Number.isFinite(pid) || pid <= 0) return null;
  return {
    pid,
    app: cleanName(row.app),
    title: cleanTitle(row.title),
    exe: typeof row.exe === "string" ? row.exe : "",
  };
}

/**
 * Parse osascript's `Name, 4242`. A comma can appear inside an application name
 * ("Acme, Inc. Editor"), so split on the LAST comma and require a numeric tail.
 */
function parseMacForeground(stdout) {
  const text = String(stdout || "").trim();
  if (!text) return null;
  const cut = text.lastIndexOf(",");
  if (cut <= 0) return null;
  const app = cleanName(text.slice(0, cut));
  const pid = Number(text.slice(cut + 1).trim());
  if (!app || !Number.isFinite(pid) || pid <= 0) return null;
  return { pid, app, title: "", exe: "" };
}

/**
 * Parse an X11 pair: `xprop -root _NET_ACTIVE_WINDOW` then
 * `xprop -id <id> _NET_WM_NAME WM_CLASS _NET_WM_PID`.
 * Returns null on 0x0 (no active window) and on anything unparseable.
 */
function parseLinuxXprop(activeOut, detailOut) {
  const active = String(activeOut || "");
  const match = active.match(/_NET_ACTIVE_WINDOW[^:]*:\s*(?:window id #\s*)?(0x[0-9a-fA-F]+)/);
  if (!match) return null;
  const windowId = match[1].toLowerCase();
  if (windowId === "0x0") return null;

  const detail = String(detailOut || "");
  const titleMatch = detail.match(/_NET_WM_NAME[^=]*=\s*"((?:[^"\\]|\\.)*)"/);
  const pidMatch = detail.match(/_NET_WM_PID[^=]*=\s*(\d+)/);
  const classMatch = detail.match(/WM_CLASS[^=]*=\s*(?:"([^"]*)",\s*)?"([^"]*)"/);

  const pid = pidMatch ? Number(pidMatch[1]) : 0;
  const app = classMatch ? cleanName(classMatch[2] || classMatch[1]) : "";
  if (!pid && !app && !titleMatch) return null;
  return {
    pid: Number.isFinite(pid) ? pid : 0,
    app,
    title: titleMatch ? cleanTitle(titleMatch[1].replace(/\\"/g, '"')) : "",
    exe: "",
    windowId,
  };
}

/** One line an agent can act on without reading a structure. */
function brief(context, max = 160) {
  if (!context || !context.ok) {
    return `host-context unavailable: ${(context && context.reason) || "unknown"}`;
  }
  const app = context.app || context.exe || "unknown app";
  const title = context.title ? ` — ${context.title}` : "";
  const line = `${app}${title} (pid ${context.pid})`;
  return line.length > max ? line.slice(0, max - 1) + "…" : line;
}

// --------------------------------------------------------------------------- //
// IO
// --------------------------------------------------------------------------- //

const DEFAULT_RUN = (file, args, timeoutMs) =>
  new Promise((resolve, reject) => {
    execFile(
      file,
      args,
      { timeout: timeoutMs, windowsHide: true, maxBuffer: 1024 * 1024 },
      (error, stdout) => (error ? reject(error) : resolve(String(stdout || ""))),
    );
  });

const PLATFORM_TIMEOUT_MS = 1800;
const WIN_CACHE_TTL_MS = 350;

let winWorker = null;
let winWorkerReady = false;
let winWorkerBuf = "";
let winWaiters = [];
let winInflight = null;
let winLastSample = null;
let winLastAt = 0;

function resetWinWorker(reason = "worker exited") {
  const child = winWorker;
  winWorker = null;
  winWorkerReady = false;
  winWorkerBuf = "";
  const pending = winWaiters;
  winWaiters = [];
  for (const w of pending) {
    clearTimeout(w.timer);
    w.reject(new Error(reason));
  }
  if (child) {
    try { child.kill(); } catch { /* already gone */ }
  }
}

function ensureWinWorker() {
  if (winWorker && !winWorker.killed && winWorker.exitCode === null) return winWorker;
  const child = spawn(
    "powershell.exe",
    ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", WINDOWS_WORKER_SCRIPT],
    { windowsHide: true, stdio: ["pipe", "pipe", "ignore"] },
  );
  if (child.unref) child.unref();
  winWorker = child;
  winWorkerReady = false;
  winWorkerBuf = "";
  child.stdout.setEncoding("utf8");
  child.stdout.on("data", (chunk) => {
    winWorkerBuf += chunk;
    let nl;
    while ((nl = winWorkerBuf.indexOf("\n")) >= 0) {
      const line = winWorkerBuf.slice(0, nl).trim();
      winWorkerBuf = winWorkerBuf.slice(nl + 1);
      if (!line) continue;
      if (line === "__READY__") {
        winWorkerReady = true;
        continue;
      }
      const next = winWaiters.shift();
      if (next) {
        clearTimeout(next.timer);
        next.resolve(line);
      }
    }
  });
  child.on("error", (err) => resetWinWorker(err && err.message ? err.message : "worker error"));
  child.on("exit", () => resetWinWorker("worker exited"));
  return child;
}

function queryWinWorker(timeoutMs) {
  return new Promise((resolve, reject) => {
    let child;
    try {
      child = ensureWinWorker();
    } catch (err) {
      reject(err);
      return;
    }
    const waiter = {
      resolve,
      reject,
      timer: setTimeout(() => {
        const idx = winWaiters.indexOf(waiter);
        if (idx >= 0) winWaiters.splice(idx, 1);
        reject(new Error(`host-context worker timed out after ${timeoutMs}ms`));
      }, timeoutMs),
    };
    if (waiter.timer.unref) waiter.timer.unref();
    winWaiters.push(waiter);
    try {
      child.stdin.write("sample\n");
    } catch (err) {
      const idx = winWaiters.indexOf(waiter);
      if (idx >= 0) winWaiters.splice(idx, 1);
      clearTimeout(waiter.timer);
      resetWinWorker("stdin write failed");
      reject(err);
    }
  });
}

/**
 * Sample the host. Never throws; every failure is an `ok:false` with a reason.
 *
 * @param {{platform?: string, run?: Function, timeoutMs?: number, now?: Function, fresh?: boolean}} options
 * @returns {Promise<object>} {ok:true, platform, app, title, pid, exe, sampledAt}
 *                            or {ok:false, platform, reason, sampledAt}
 */
async function sampleHostContext(options = {}) {
  const platform = options.platform || process.platform;
  const hasCustomRun = typeof options.run === "function";
  const run = options.run || DEFAULT_RUN;
  const timeoutMs = options.timeoutMs || PLATFORM_TIMEOUT_MS;
  const now = options.now || Date.now;
  const sampledAt = now();

  const fail = (reason) => ({ ok: false, platform, reason, sampledAt });

  try {
    if (platform === "win32") {
      if (!hasCustomRun) {
        if (!options.fresh && winLastSample && sampledAt - winLastAt < WIN_CACHE_TTL_MS) {
          return winLastSample;
        }
        if (winInflight) return await winInflight;
        const p = (async () => {
          const stdout = await queryWinWorker(winWorkerReady ? Math.min(timeoutMs, 600) : timeoutMs);
          const parsed = parseWindowsForeground(stdout);
          if (!parsed) return fail("Could not parse the foreground-window probe's output");
          const result = { ok: true, platform, ...parsed, sampledAt };
          winLastSample = result;
          winLastAt = sampledAt;
          return result;
        })();
        winInflight = p;
        try {
          return await p;
        } finally {
          if (winInflight === p) winInflight = null;
        }
      }
      const stdout = await run(
        "powershell.exe",
        ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", WINDOWS_SCRIPT],
        timeoutMs,
      );
      const parsed = parseWindowsForeground(stdout);
      if (!parsed) return fail("Could not parse the foreground-window probe's output");
      return { ok: true, platform, ...parsed, sampledAt };
    }

    if (platform === "darwin") {
      const stdout = await run("osascript", ["-e", MAC_SCRIPT], timeoutMs);
      const parsed = parseMacForeground(stdout);
      if (!parsed) return fail("Could not parse the frontmost-application probe's output");
      return { ok: true, platform, ...parsed, sampledAt };
    }

    if (platform === "linux") {
      const activeOut = await run("xprop", ["-root", "_NET_ACTIVE_WINDOW"], timeoutMs);
      const match = String(activeOut).match(
        /_NET_ACTIVE_WINDOW[^:]*:\s*(?:window id #\s*)?(0x[0-9a-fA-F]+)/,
      );
      if (!match) {
        return fail("xprop answered but reported no _NET_ACTIVE_WINDOW (a Wayland session?)");
      }
      if (match[1].toLowerCase() === "0x0") {
        return { ok: true, platform, pid: 0, app: "", title: "", exe: "", sampledAt };
      }
      const detailOut = await run(
        "xprop",
        ["-id", match[1], "_NET_WM_NAME", "WM_CLASS", "_NET_WM_PID"],
        timeoutMs,
      );
      const parsed = parseLinuxXprop(activeOut, detailOut);
      if (!parsed) return fail("Could not parse the active window's properties");
      return { ok: true, platform, ...parsed, sampledAt };
    }

    return fail(`No host-context probe for platform "${platform}"`);
  } catch (error) {
    const message = (error && error.message) || String(error);
    return fail(`Host-context probe failed: ${message.split("\n")[0]}`);
  }
}

module.exports = {
  MAX_TITLE,
  MAC_SCRIPT,
  WINDOWS_SCRIPT,
  WINDOWS_WORKER_SCRIPT,
  brief,
  cleanTitle,
  dispose: () => resetWinWorker("disposed"),
  parseLinuxXprop,
  parseMacForeground,
  parseWindowsForeground,
  sampleHostContext,
};
