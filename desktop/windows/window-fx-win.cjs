"use strict";

/**
 * Windows 11 click-through Window Materialization / Dematerialization FX overlay.
 * Parity counterpart to Linux `awnix-window-fx`: watches Win32 EVENT_OBJECT_SHOW
 * and EVENT_OBJECT_DESTROY on top-level visible app windows via SetWinEventHook
 * and streams bounding rectangles into a transparent click-through Canvas overlay.
 */

const path = require("path");
const { spawn } = require("child_process");
let BrowserWindow = null;
let screen = null;
try {
  ({ BrowserWindow, screen } = require("electron"));
} catch {
  // Pure-Node unit tests load encasing-shell without an Electron runtime.
}

let fxWin = null;
let hookProc = null;

function buildPsHookScript(deskPid) {
  return `
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;
public class AitherWinFxHook {
    public delegate void WinEventDelegate(IntPtr hWinEventHook, uint eventType, IntPtr hwnd, int idObject, int idChild, uint dwEventThread, uint dwmsEventTime);
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] public static extern IntPtr SetWinEventHook(uint eventMin, uint eventMax, IntPtr hmodWinEventProc, WinEventDelegate lpfnWinEventProc, uint idProcess, uint idThread, uint dwFlags);
    [DllImport("user32.dll")] public static extern bool UnhookWinEvent(IntPtr hWinEventHook);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr hWnd, int nIndex);
    [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr hwnd, uint gaFlags);
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hWnd, uint uCmd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextLength(IntPtr hWnd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out int pvAttribute, int cbAttribute);
    private static WinEventDelegate _proc;
    private static uint _deskPid;
    private static readonly HashSet<IntPtr> _tracked = new HashSet<IntPtr>();
    private static readonly Dictionary<IntPtr, RECT> _rects = new Dictionary<IntPtr, RECT>();
    private static readonly HashSet<string> _skipClasses = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "ConsoleWindowClass", "PseudoConsoleWindow", "IME", "MSCTFIME UI",
        "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
        "Windows.UI.Core.CoreWindow", "ForegroundStaging",
        "ApplicationManager_DesktopShellWindow", "Tooltips_class32",
        "Auto-Suggest Dropdown", "NotifyIconOverflowWindow"
    };
    private static bool IsRealVisibleAppWindow(IntPtr hwnd, out RECT r) {
        r = new RECT();
        if (!IsWindowVisible(hwnd)) return false;
        if (GetAncestor(hwnd, 2) != hwnd) return false;
        if (GetWindow(hwnd, 4) != IntPtr.Zero) return false; // skip owned popups
        uint pid;
        GetWindowThreadProcessId(hwnd, out pid);
        if (pid == 0 || pid == _deskPid) return false;
        int style = GetWindowLong(hwnd, -16);
        if ((style & 0x40000000) != 0) return false; // WS_CHILD
        if ((style & 0x00C00000) != 0x00C00000) return false; // require WS_CAPTION
        int ex = GetWindowLong(hwnd, -20);
        if ((ex & 0x00000080) != 0) return false; // WS_EX_TOOLWINDOW
        if ((ex & 0x08000000) != 0) return false; // WS_EX_NOACTIVATE
        if (GetWindowTextLength(hwnd) <= 0) return false;
        int cloaked = 0;
        if (DwmGetWindowAttribute(hwnd, 14, out cloaked, 4) == 0 && cloaked != 0) return false;
        StringBuilder cls = new StringBuilder(128);
        if (GetClassName(hwnd, cls, cls.Capacity) > 0 && _skipClasses.Contains(cls.ToString())) return false;
        if (!GetWindowRect(hwnd, out r)) return false;
        int w = r.Right - r.Left;
        int hgt = r.Bottom - r.Top;
        if (w < 220 || hgt < 140) return false;
        if (r.Left <= -10000 || r.Top <= -10000) return false; // off-screen cloaked/minimized
        return true;
    }
    private static void Emit(string kind, RECT r) {
        int w = r.Right - r.Left;
        int hgt = r.Bottom - r.Top;
        if (w < 220 || hgt < 140) return;
        Console.WriteLine("{\\"kind\\":\\"" + kind + "\\",\\"x\\":" + r.Left + ",\\"y\\":" + r.Top + ",\\"w\\":" + w + ",\\"h\\":" + hgt + "}");
        Console.Out.Flush();
    }
    private static void Callback(IntPtr h, uint ev, IntPtr hwnd, int idObj, int idChild, uint thr, uint tm) {
        if (idObj != 0 || idChild != 0 || hwnd == IntPtr.Zero) return;
        if (ev == 0x8002) {
            if (_tracked.Contains(hwnd)) return;
            RECT r;
            if (!IsRealVisibleAppWindow(hwnd, out r)) return;
            if (_tracked.Count > 512) { _tracked.Clear(); _rects.Clear(); }
            _tracked.Add(hwnd);
            _rects[hwnd] = r;
            Emit("open", r);
            return;
        }
        if (ev == 0x8001 || ev == 0x8003) {
            if (!_tracked.Remove(hwnd)) return;
            RECT saved;
            bool hasSaved = _rects.TryGetValue(hwnd, out saved);
            _rects.Remove(hwnd);
            RECT cur;
            if (GetWindowRect(hwnd, out cur) && (cur.Right - cur.Left) >= 220 && (cur.Bottom - cur.Top) >= 140 && cur.Left > -10000 && cur.Top > -10000) {
                Emit("close", cur);
            } else if (hasSaved) {
                Emit("close", saved);
            }
        }
    }
    public static void Run(uint deskPid) {
        _deskPid = deskPid;
        _proc = new WinEventDelegate(Callback);
        IntPtr h1 = SetWinEventHook(0x8002, 0x8002, IntPtr.Zero, _proc, 0, 0, 0);
        IntPtr h2 = SetWinEventHook(0x8001, 0x8001, IntPtr.Zero, _proc, 0, 0, 0);
        IntPtr h3 = SetWinEventHook(0x8003, 0x8003, IntPtr.Zero, _proc, 0, 0, 0);
        Application.Run();
        if (h1 != IntPtr.Zero) UnhookWinEvent(h1);
        if (h2 != IntPtr.Zero) UnhookWinEvent(h2);
        if (h3 != IntPtr.Zero) UnhookWinEvent(h3);
    }
}
"@ -ReferencedAssemblies System.Windows.Forms
[AitherWinFxHook]::Run(${Number(deskPid) || 0})
`;
}

function startWinFxOverlay() {
  if (process.platform !== "win32") return;
  if (fxWin && !fxWin.isDestroyed()) return;
  try {
    const disp = screen.getPrimaryDisplay();
    const { x, y, width, height } = disp.bounds;
    const scale = disp.scaleFactor || 1;
    fxWin = new BrowserWindow({
      x, y, width, height,
      frame: false, transparent: true, resizable: false, movable: false,
      focusable: false, skipTaskbar: true, hasShadow: false, alwaysOnTop: true,
      enableLargerThanScreen: true,
      title: "AitherOS Window FX",
      backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true, nodeIntegration: false,
      },
    });
    fxWin.setIgnoreMouseEvents(true, { forward: true });
    fxWin.setAlwaysOnTop(true, "screen-saver");
    const fs = require("fs");
    const awkitWinFx = path.join(__dirname, "..", "vendor", "awkit-shell", "surfaces", "encasing-shell-winfx.html");
    fxWin.loadFile(fs.existsSync(awkitWinFx) ? awkitWinFx : path.join(__dirname, "encasing-shell-winfx.html"));
    fxWin.webContents.on("render-process-gone", () => {
      try { if (fxWin && !fxWin.isDestroyed()) fxWin.hide(); } catch { /* ignore */ }
    });
    fxWin.on("closed", () => { fxWin = null; });

    const b64 = Buffer.from(buildPsHookScript(process.pid), "utf16le").toString("base64");
    hookProc = spawn("powershell.exe", ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", b64], {
      windowsHide: true,
      stdio: ["ignore", "pipe", "ignore"],
    });
    hookProc.on("error", () => { hookProc = null; });
    let buf = "";
    const recentKeys = new Map();
    let burstTimestamps = [];
    hookProc.stdout.on("data", (chunk) => {
      buf += chunk.toString("utf8");
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line || !fxWin || fxWin.isDestroyed()) continue;
        try {
          const ev = JSON.parse(line);
          const now = Date.now();
          const key = `${ev.kind}:${ev.x}:${ev.y}:${ev.w}:${ev.h}`;
          const prev = recentKeys.get(key) || 0;
          if (now - prev < 350) continue;
          recentKeys.set(key, now);
          if (recentKeys.size > 64) {
            for (const [k, ts] of recentKeys) {
              if (now - ts > 1000) recentKeys.delete(k);
            }
          }
          burstTimestamps = burstTimestamps.filter((ts) => now - ts < 300);
          if (burstTimestamps.length >= 2) continue;
          burstTimestamps.push(now);
          fxWin.webContents.send("aither-shell:winfx-event", {
            kind: ev.kind,
            x: Math.round((ev.x - x * scale) / scale),
            y: Math.round((ev.y - y * scale) / scale),
            w: Math.round(ev.w / scale),
            h: Math.round(ev.h / scale),
          });
        } catch { /* ignore malformed lines */ }
      }
    });
    hookProc.on("exit", () => { hookProc = null; });
  } catch { /* non-fatal */ }
}

function stopWinFxOverlay() {
  try { if (hookProc) { hookProc.kill(); hookProc = null; } } catch { /* ignore */ }
  try { if (fxWin && !fxWin.isDestroyed()) { fxWin.close(); fxWin = null; } } catch { /* ignore */ }
}

module.exports = { startWinFxOverlay, stopWinFxOverlay };
