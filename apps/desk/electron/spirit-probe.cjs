"use strict";

/**
 * spirit-probe — the resident Windows window oracle behind attach.
 *
 * The spirit can be dropped on ANY window (Chrome, Notepad, a game), not only
 * the desk's own BrowserWindows, so "what is under this point" and "where is
 * that window now" have to come from the OS. A one-shot `Add-Type` per call
 * costs ~1 s, and attach follows a moving window at ~4 Hz, so this is ONE hidden
 * PowerShell that stays resident: a JSON request per line in, a JSON answer per
 * line out. `windowsHide: true` — a helper console never flashes on the owner's
 * desktop.
 *
 * The script is a constant and the coordinates cross no shell parser (they are
 * JSON on stdin). Fail-soft: a probe that cannot start, wedges or dies resolves
 * every call with {ok:false}, so the spirit still attaches to the desk's own
 * windows and simply cannot follow an external one.
 *
 * Everything is injectable (spawn, fs, the clock), so the framing is asserted
 * under `node --test` without Windows.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const PROBE_TIMEOUT_MS = 2500;
// The FIRST request pays PowerShell's Add-Type compile (~4 s measured on the
// owner's machine). A 2.5 s deadline killed the child before it could answer, so
// the first attach on a fresh desk always failed. Later requests are ~1 ms.
const PROBE_STARTUP_MS = 12000;
const PROBE_SCRIPT = [
  "$ErrorActionPreference = 'Stop'",
  // Node reads this child's stdout as UTF-8 (setEncoding below) and PowerShell writes
  // a pipe in the OEM code page unless told otherwise -- so a window title holding
  // an emoji or an accented name arrived as "?" (owner 2026-11-06: the spirit read
  // "attached to ? 0.tar.gz" for a Windows Terminal tab titled "◐ ..."). Set
  // BEFORE the first byte is written.
  "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
  "$OutputEncoding = [System.Text.Encoding]::UTF8",
  "Add-Type -TypeDefinition @'",
  "using System;",
  "using System.Runtime.InteropServices;",
  "using System.Text;",
  "public static class AitherWin {",
  "  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }",
  "  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X; public int Y; }",
  "  [DllImport(\"user32.dll\")] public static extern IntPtr WindowFromPoint(POINT p);",
  "  [DllImport(\"user32.dll\")] public static extern IntPtr GetAncestor(IntPtr hWnd, uint gaFlags);",
  "  [DllImport(\"user32.dll\")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);",
  "  [DllImport(\"user32.dll\")] public static extern bool IsWindowVisible(IntPtr hWnd);",
  "  [DllImport(\"user32.dll\")] public static extern bool IsIconic(IntPtr hWnd);",
  // Alt+Space hold vs tap (owner 2026-11-23: the ring lagged the whole PC). A global
  // shortcut reports key-DOWN only, so the launcher used to show a window to catch the
  // keyup -- stealing focus and sampling the host on EVERY press. Reading the physical
  // key state here lets a hold open the ring without touching the foreground app.
  "  [DllImport(\"user32.dll\")] public static extern short GetAsyncKeyState(int vKey);",
  // Desktop right-click (owner 2026-11-23): the cursor, the class under it, and one
  // Escape that dismisses Windows' own desktop menu before our ring takes over.
  "  [DllImport(\"user32.dll\")] public static extern bool GetCursorPos(out POINT p);",
  "  [DllImport(\"user32.dll\")] public static extern void keybd_event(byte bVk, byte bScan, uint dwFlags, UIntPtr dwExtraInfo);",
  "  [DllImport(\"user32.dll\")] public static extern int GetWindowTextLength(IntPtr hWnd);",
  "  [DllImport(\"user32.dll\", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);",
  "  [DllImport(\"user32.dll\", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder text, int count);",
  "  [DllImport(\"user32.dll\")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);",
  // The taskbar, by class (plan A4): dock mode sits ON it instead of inside the work
  // area. FindWindow takes the class name; Shell_TrayWnd is the primary taskbar and
  // Shell_SecondaryTrayWnd each additional monitor's.
  "  [DllImport(\"user32.dll\", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindow(string lpClassName, string lpWindowName);",
  // The fairy's quiet check (fairy-attention): Windows' own "do not interrupt" answer
  // plus the foreground window's monitor, so a full-screen app or game holds a nudge.
  "  [StructLayout(LayoutKind.Sequential)] public struct MONITORINFO { public int cbSize; public RECT rcMonitor; public RECT rcWork; public uint dwFlags; }",
  "  [DllImport(\"shell32.dll\")] public static extern int SHQueryUserNotificationState(out int state);",
  "  [DllImport(\"user32.dll\")] public static extern IntPtr GetForegroundWindow();",
  "  [DllImport(\"user32.dll\")] public static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint flags);",
  "  [DllImport(\"user32.dll\")] public static extern bool GetMonitorInfo(IntPtr hMonitor, ref MONITORINFO lpmi);",
  "  public static string Title(IntPtr h) { int n = GetWindowTextLength(h); var sb = new StringBuilder(n + 2); GetWindowText(h, sb, sb.Capacity); return sb.ToString(); }",
  "  public static string Class(IntPtr h) { var sb = new StringBuilder(256); GetClassName(h, sb, sb.Capacity); return sb.ToString(); }",
  "}",
  "'@",
  "function Emit($obj) { $obj | ConvertTo-Json -Compress -Depth 5 }",
  "function Describe([IntPtr]$h) {",
  "  if ($h -eq [IntPtr]::Zero) { return @{ ok = $false; error = 'no window' } }",
  "  $root = [AitherWin]::GetAncestor($h, 2)",
  "  if ($root -ne [IntPtr]::Zero) { $h = $root }",
  "  $r = New-Object AitherWin+RECT",
  "  if (-not [AitherWin]::GetWindowRect($h, [ref]$r)) { return @{ ok = $false; error = 'no rect' } }",
  "  $procId = 0",
  "  [void][AitherWin]::GetWindowThreadProcessId($h, [ref]$procId)",
  "  $proc = ''",
  "  try { $proc = [System.Diagnostics.Process]::GetProcessById([int]$procId).ProcessName } catch { }",
  "  return @{ ok = $true; hwnd = $h.ToInt64(); title = [AitherWin]::Title($h); className = [AitherWin]::Class($h); process = $proc; pid = $procId; visible = [AitherWin]::IsWindowVisible($h); minimised = [AitherWin]::IsIconic($h); rect = @{ x = $r.Left; y = $r.Top; width = ($r.Right - $r.Left); height = ($r.Bottom - $r.Top) } }",
  "}",
  "while ($true) {",
  "  $line = [Console]::In.ReadLine()",
  "  if ($null -eq $line) { break }",
  "  $line = $line.Trim()",
  "  if (-not $line) { continue }",
  // Ultra-fast path for Alt+Space hold/release polling: skip PowerShell's slow
  // ConvertFrom-Json / ConvertTo-Json cmdlet pipelines completely (~0.2 ms vs ~40 ms).
  "  if ($line.Contains('\"op\":\"keys\"') -and $line -match '\"id\":\"([^\"]+)\"') {",
  "    $kid = $Matches[1]",
  "    $sp = (([int][AitherWin]::GetAsyncKeyState(32) -band 0x8000) -ne 0)",
  "    $al = (([int][AitherWin]::GetAsyncKeyState(18) -band 0x8000) -ne 0) -or (([int][AitherWin]::GetAsyncKeyState(164) -band 0x8000) -ne 0) -or (([int][AitherWin]::GetAsyncKeyState(165) -band 0x8000) -ne 0)",
  "    $spS = if ($sp) { 'true' } else { 'false' }",
  "    $alS = if ($al) { 'true' } else { 'false' }",
  "    [Console]::Out.WriteLine('{\"id\":\"' + $kid + '\",\"ok\":true,\"space\":' + $spS + ',\"alt\":' + $alS + '}')",
  "    continue",
  "  }",
  "  $req = $null",
  "  try {",
  "    $req = $line | ConvertFrom-Json",
  "    if ($req.op -eq 'point') {",
  "      $pt = New-Object AitherWin+POINT",
  "      $pt.X = [int]$req.x; $pt.Y = [int]$req.y",
  "      $res = Describe ([AitherWin]::WindowFromPoint($pt))",
  "    } elseif ($req.op -eq 'rect') {",
  "      $res = Describe ([IntPtr][long]$req.hwnd)",
  "    } elseif ($req.op -eq 'quiet') {",
  "      $q = 0",
  "      [void][AitherWin]::SHQueryUserNotificationState([ref]$q)",
  "      $fg = [AitherWin]::GetForegroundWindow()",
  "      $res = Describe $fg",
  "      $res.quns = $q",
  "      $mi = New-Object AitherWin+MONITORINFO",
  "      $mi.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($mi)",
  "      $mon = [AitherWin]::MonitorFromWindow($fg, 2)",
  "      if ($mon -ne [IntPtr]::Zero -and [AitherWin]::GetMonitorInfo($mon, [ref]$mi)) {",
  "        $res.monitor = @{ x = $mi.rcMonitor.Left; y = $mi.rcMonitor.Top; width = ($mi.rcMonitor.Right - $mi.rcMonitor.Left); height = ($mi.rcMonitor.Bottom - $mi.rcMonitor.Top) }",
  "      }",
  "    } elseif ($req.op -eq 'tray') {",
  // Every taskbar on the machine: the primary (Shell_TrayWnd) and each other monitor's.
  // Physical pixels, like every rect this probe returns.
  "      $bars = @()",
  "      foreach ($cls in @('Shell_TrayWnd','Shell_SecondaryTrayWnd')) {",
  "        $h = [AitherWin]::FindWindow($cls, $null)",
  "        if ($h -eq [IntPtr]::Zero) { continue }",
  "        $r = New-Object AitherWin+RECT",
  "        if (-not [AitherWin]::GetWindowRect($h, [ref]$r)) { continue }",
  "        $bars += @{ className = $cls; hwnd = $h.ToInt64(); visible = [AitherWin]::IsWindowVisible($h); rect = @{ x = $r.Left; y = $r.Top; width = ($r.Right - $r.Left); height = ($r.Bottom - $r.Top) } }",
  "      }",
  "      $res = @{ ok = $true; taskbars = $bars }",
  "    } elseif ($req.op -eq 'keys') {",
  // VK_SPACE 0x20, VK_MENU 0x12, VK_LMENU 0xA4, VK_RMENU 0xA5. The high bit is set
  // while the key is physically down.
  "      $sp = (([int][AitherWin]::GetAsyncKeyState(32) -band 0x8000) -ne 0)",
  "      $al = (([int][AitherWin]::GetAsyncKeyState(18) -band 0x8000) -ne 0) -or (([int][AitherWin]::GetAsyncKeyState(164) -band 0x8000) -ne 0) -or (([int][AitherWin]::GetAsyncKeyState(165) -band 0x8000) -ne 0)",
  "      $res = @{ ok = $true; space = $sp; alt = $al }",
  "    } elseif ($req.op -eq 'right') {",
  // VK_RBUTTON 0x02, VK_SHIFT 0x10. `down` is the button's state NOW; the parent
  // only acts on the false->true transition, so a held button never reopens the ring.
  "      $pt = New-Object AitherWin+POINT",
  "      [void][AitherWin]::GetCursorPos([ref]$pt)",
  "      $h = [AitherWin]::WindowFromPoint($pt)",
  "      $root = [AitherWin]::GetAncestor($h, 2)",
  "      if ($root -ne [IntPtr]::Zero) { $h = $root }",
  "      $down = (([int][AitherWin]::GetAsyncKeyState(2) -band 0x8000) -ne 0)",
  "      $shift = (([int][AitherWin]::GetAsyncKeyState(16) -band 0x8000) -ne 0)",
  "      $res = @{ ok = $true; down = $down; shift = $shift; x = $pt.X; y = $pt.Y; className = [AitherWin]::Class($h) }",
  "    } elseif ($req.op -eq 'escape') {",
  // Dismiss the native desktop menu a moment after it opened (VK_ESCAPE 0x1B).
  "      [AitherWin]::keybd_event(0x1B, 0, 0, [UIntPtr]::Zero)",
  "      [AitherWin]::keybd_event(0x1B, 0, 2, [UIntPtr]::Zero)",
  "      $res = @{ ok = $true }",
  "    } elseif ($req.op -eq 'menu') {",
  // The ring's "Windows" item: open the native desktop menu at the pointer
  // (Shift+F10). VK_SHIFT 0x10, VK_F10 0x79.
  "      [AitherWin]::keybd_event(0x10, 0, 0, [UIntPtr]::Zero)",
  "      [AitherWin]::keybd_event(0x79, 0, 0, [UIntPtr]::Zero)",
  "      [AitherWin]::keybd_event(0x79, 0, 2, [UIntPtr]::Zero)",
  "      [AitherWin]::keybd_event(0x10, 0, 2, [UIntPtr]::Zero)",
  "      $res = @{ ok = $true }",
  "    } elseif ($req.op -eq 'ping') {",
  "      $res = @{ ok = $true; pong = $true }",
  "    } else { $res = @{ ok = $false; error = \"unknown op $($req.op)\" } }",
  "    $res.id = $req.id",
  "    Emit $res",
  "  } catch {",
  "    $rid = if ($req) { $req.id } else { $null }",
  "    Emit @{ id = $rid; ok = $false; error = \"$($_.Exception.Message)\" }",
  "  }",
  "}",
].join("\r\n");

/** QUNS states that mean "do not interrupt" -- the same table as adk.decisions.quiet. */
const QUNS_QUIET = Object.freeze({ 2: "a full-screen app", 3: "a full-screen game", 4: "presentation mode", 6: "Focus Assist" });
const SHELL_CLASSES = new Set(["WorkerW", "Progman", "Shell_TrayWnd"]);
/** The desk's own windows cover a monitor by design (the overlay); never "full-screen". */
const DESK_PROCESSES = new Set(["electron", "desk", "awdesk"]);

/**
 * The quiet op's answer -> {quiet, reason}. Quiet when Windows says so (a full-screen
 * app, a game, presentation mode, Focus Assist), or when the foreground window covers
 * its whole monitor and is not the shell or the desk. Anything unreadable = not quiet.
 */
function quietFromAnswer(answer, { excludePid = null } = {}) {
  if (!answer || typeof answer !== "object") return { quiet: false, reason: "" };
  const label = QUNS_QUIET[Number(answer.quns)];
  if (label) return { quiet: true, reason: `Windows reports ${label}` };
  const r = answer.rect;
  const m = answer.monitor;
  if (answer.ok !== true || !r || !m) return { quiet: false, reason: "" };
  if (SHELL_CLASSES.has(String(answer.className || ""))) return { quiet: false, reason: "" };
  if (excludePid != null && Number(answer.pid) === Number(excludePid)) return { quiet: false, reason: "" };
  if (DESK_PROCESSES.has(String(answer.process || "").toLowerCase())) return { quiet: false, reason: "" };
  const covers = r.x <= m.x && r.y <= m.y && r.x + r.width >= m.x + m.width && r.y + r.height >= m.y + m.height;
  return covers
    ? { quiet: true, reason: `${answer.process || "an app"} is full-screen` }
    : { quiet: false, reason: "" };
}

/**
 * The tray answer -> {primary, secondaries}, each {className, hwnd, x, y, width, height}
 * (physical pixels), or {primary: null, secondaries: []} when the probe could not answer.
 */
function taskbarFromAnswer(answer) {
  const empty = { primary: null, secondaries: [] };
  if (!answer || answer.ok !== true) return empty;
  // PowerShell's ConvertTo-Json collapses a ONE-element array to the object itself.
  const list = Array.isArray(answer.taskbars) ? answer.taskbars
    : (answer.taskbars && typeof answer.taskbars === "object" ? [answer.taskbars] : []);
  if (!list.length) return empty;
  const rows = list.map((bar) => {
    const r = bar && bar.rect;
    if (!r) return null;
    const x = Number(r.x);
    const y = Number(r.y);
    const width = Number(r.width);
    const height = Number(r.height);
    if (![x, y, width, height].every(Number.isFinite) || width <= 0 || height <= 0) return null;
    return {
      className: String(bar.className || ""), hwnd: Number(bar.hwnd) || null,
      x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height),
    };
  }).filter(Boolean);
  return {
    primary: rows.find((b) => b.className === "Shell_TrayWnd") || null,
    secondaries: rows.filter((b) => b.className === "Shell_SecondaryTrayWnd"),
  };
}

/** The answer as the spirit's attach target, or null when it is not usable. */
function targetFromAnswer(answer, { excludePid = null } = {}) {
  if (!answer || answer.ok !== true) return null;
  if (!answer.rect) return null;
  const width = Number(answer.rect.width);
  const height = Number(answer.rect.height);
  // A MINIMISED window is still attached to (so the fairy can wait for it to come
  // back): Windows parks its rect far off-screen, so its size is not a reason to
  // drop it. A normal window needs a rect big enough to stand on.
  const minimised = answer.minimised === true;
  if (!Number.isFinite(width) || !Number.isFinite(height)) return null;
  if (!minimised && (width < 40 || height < 40)) return null;
  if (excludePid != null && Number(answer.pid) === Number(excludePid)) return null;
  return {
    kind: "window",
    hwnd: Number(answer.hwnd) || null,
    title: String(answer.title || answer.process || answer.className || "a window").slice(0, 200),
    process: String(answer.process || ""),
    pid: Number(answer.pid) || null,
    className: String(answer.className || ""),
    visible: answer.visible !== false,
    minimised,
    bounds: {
      x: Math.round(Number(answer.rect.x) || 0),
      y: Math.round(Number(answer.rect.y) || 0),
      width: Math.round(width),
      height: Math.round(height),
    },
  };
}

/**
 * @param {object} opts
 * @param {Function} [opts.spawn]        child_process.spawn seam
 * @param {string}   [opts.powershell]   the executable
 * @param {Function} [opts.fsImpl]
 * @param {number}   [opts.timeoutMs]    per request
 * @param {number}   [opts.now]
 */
function createWindowProbe({
  spawn = require("node:child_process").spawn,
  powershell = process.platform === "win32" ? "powershell.exe" : "powershell",
  fsImpl = fs,
  timeoutMs = PROBE_TIMEOUT_MS,
  startupMs = PROBE_STARTUP_MS,
  now = () => Date.now(),
} = {}) {
  let child = null;
  let scriptFile = null;
  let buffer = "";
  let seq = 0;
  let brokenUntil = 0;
  const pending = new Map();

  function writeScript() {
    if (scriptFile) return scriptFile;
    scriptFile = path.join(os.tmpdir(), `aither-spirit-winprobe-${process.pid}.ps1`);
    fsImpl.writeFileSync(scriptFile, PROBE_SCRIPT, "utf8");
    return scriptFile;
  }

  function settle(why) {
    for (const [, p] of pending) p.resolve({ ok: false, error: why });
    pending.clear();
  }

  function drop(why) {
    const c = child;
    child = null;
    buffer = "";
    settle(why);
    if (c) { try { c.kill(); } catch { /* already gone */ } }
  }

  function start() {
    if (child) return true;
    if (now() < brokenUntil) return false;
    let c;
    try {
      writeScript();
      c = spawn(powershell, [
        "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", scriptFile,
      ], { windowsHide: true, stdio: ["pipe", "pipe", "pipe"] });
    } catch {
      brokenUntil = now() + 60_000;
      return false;
    }
    child = c;
    if (c.stdout) {
      c.stdout.setEncoding("utf8");
      c.stdout.on("data", (chunk) => {
        buffer += chunk;
        let nl;
        while ((nl = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, nl).trim();
          buffer = buffer.slice(nl + 1);
          if (!line) continue;
          let msg;
          try { msg = JSON.parse(line); } catch { continue; }
          const p = msg && pending.get(String(msg.id));
          if (!p) continue;
          pending.delete(String(msg.id));
          p.resolve(msg);
        }
      });
    }
    if (c.stderr) c.stderr.on("data", () => { /* warnings; answers come on stdout */ });
    const gone = (why) => {
      if (child !== c) return;
      brokenUntil = now() + 60_000;
      drop(why);
    };
    c.on("exit", (code) => gone(`the window probe exited (code ${code})`));
    c.on("error", (error) => gone(`the window probe failed to start: ${error && error.message ? error.message : error}`));
    if (c.stdin && typeof c.stdin.on === "function") c.stdin.on("error", () => gone("the window probe closed its input"));
    return true;
  }

  function request(payload) {
    return new Promise((resolve) => {
      const starting = !child; // this request pays the one-time Add-Type compile
      if (!start()) {
        resolve({ ok: false, error: "the window probe is not available" });
        return;
      }
      const id = `w${++seq}`;
      let timer = null;
      const done = (value) => {
        if (timer) clearTimeout(timer);
        pending.delete(id);
        resolve(value);
      };
      pending.set(id, { resolve: done });
      timer = setTimeout(() => {
        if (!pending.has(id)) return;
        brokenUntil = now() + 60_000;
        drop("the window probe missed its deadline");
        resolve({ ok: false, error: "the window probe did not answer" });
      }, Math.max(500, Number(starting ? startupMs : timeoutMs) || PROBE_TIMEOUT_MS));
      if (timer.unref) timer.unref();
      try {
        child.stdin.write(`${JSON.stringify({ id, ...payload })}\n`);
      } catch {
        done({ ok: false, error: "the window probe closed its input" });
      }
    });
  }

  /** The window under a screen point, or null. */
  async function pointAt(x, y, opts = {}) {
    const answer = await request({ op: "point", x: Math.round(Number(x) || 0), y: Math.round(Number(y) || 0) });
    return targetFromAnswer(answer, opts);
  }

  /** A known window's CURRENT rect (attach follows a moving window with this). */
  async function rectOf(hwnd, opts = {}) {
    const answer = await request({ op: "rect", hwnd: Number(hwnd) || 0 });
    return targetFromAnswer(answer, opts);
  }

  /** Is the owner in something that must not be interrupted? {quiet, reason}. */
  async function quietState(opts = {}) {
    const answer = await request({ op: "quiet" });
    return quietFromAnswer(answer, opts);
  }

  /**
   * The taskbar rects (plan A4): {primary, secondaries} in PHYSICAL pixels, each
   * {x,y,width,height} plus className/hwnd, or nulls when the probe cannot answer.
   */
  async function taskbars() {
    const answer = await request({ op: "tray" });
    return taskbarFromAnswer(answer);
  }

  async function ping() {
    const answer = await request({ op: "ping" });
    return answer && answer.ok === true;
  }

  /**
   * Is Alt and/or Space physically DOWN right now? {space, alt} or null when the
   * probe cannot answer (so the caller can fall back to its old path). One cheap
   * request; the launcher polls it while a press is pending instead of stealing the
   * foreground to catch a keyup.
   */
  async function keyDown() {
    const answer = await request({ op: "keys" });
    if (!answer || answer.ok !== true) return null;
    return { space: answer.space === true, alt: answer.alt === true };
  }

  /** The desktop right-click sample: {down, shift, x, y, className} or null. */
  async function desktopRight() {
    const answer = await request({ op: "right" });
    if (!answer || answer.ok !== true) return null;
    return {
      down: answer.down === true,
      shift: answer.shift === true,
      x: Math.round(Number(answer.x) || 0),
      y: Math.round(Number(answer.y) || 0),
      className: String(answer.className || ""),
    };
  }

  /** Dismiss Windows' own desktop menu (one Escape), so the ring can take its place. */
  async function escape() {
    const answer = await request({ op: "escape" });
    return Boolean(answer && answer.ok === true);
  }

  /** Open Windows' own desktop menu at the pointer (Shift+F10), the ring's "Windows" row. */
  async function nativeMenu() {
    const answer = await request({ op: "menu" });
    return Boolean(answer && answer.ok === true);
  }

  return {
    pointAt,
    rectOf,
    quietState,
    taskbars,
    ping,
    keyDown,
    desktopRight,
    escape,
    nativeMenu,
    start,
    stop: () => drop("stopped"),
    get running() { return Boolean(child); },
    get scriptFile() { return scriptFile; },
  };
}

module.exports = {
  PROBE_TIMEOUT_MS, PROBE_STARTUP_MS, PROBE_SCRIPT, createWindowProbe, targetFromAnswer, quietFromAnswer, QUNS_QUIET,
  taskbarFromAnswer,
};
