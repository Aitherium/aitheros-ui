"use strict";

/**
 * Windows 11 click-through Window Materialization / Dematerialization FX overlay.
 * Parity counterpart to Linux `awnix-window-fx`: watches Win32 EVENT_OBJECT_SHOW
 * and EVENT_OBJECT_DESTROY on top-level visible app windows via SetWinEventHook
 * and streams bounding rectangles into a transparent click-through Canvas overlay.
 */

const path = require("path");
const { spawn } = require("child_process");
const { BrowserWindow, screen } = require("electron");

let fxWin = null;
let hookProc = null;

const PS_HOOK_SCRIPT = `
Add-Type @"
using System;
using System.Runtime.InteropServices;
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
    private static WinEventDelegate _proc;
    private static void Callback(IntPtr h, uint ev, IntPtr hwnd, int idObj, int idChild, uint thr, uint tm) {
        if (idObj != 0 || idChild != 0 || hwnd == IntPtr.Zero) return;
        if (GetAncestor(hwnd, 2) != hwnd) return;
        int ex = GetWindowLong(hwnd, -20);
        if ((ex & 0x00000080) != 0) return; // skip WS_EX_TOOLWINDOW
        if (ev == 0x8002 && !IsWindowVisible(hwnd)) return;
        RECT r;
        if (!GetWindowRect(hwnd, out r)) return;
        int w = r.Right - r.Left;
        int hgt = r.Bottom - r.Top;
        if (w < 180 || hgt < 120) return;
        string kind = (ev == 0x8002) ? "open" : "close";
        Console.WriteLine("{\\"kind\\":\\"" + kind + "\\",\\"x\\":" + r.Left + ",\\"y\\":" + r.Top + ",\\"w\\":" + w + ",\\"h\\":" + hgt + "}");
        Console.Out.Flush();
    }
    public static void Run() {
        _proc = new WinEventDelegate(Callback);
        IntPtr h1 = SetWinEventHook(0x8002, 0x8002, IntPtr.Zero, _proc, 0, 0, 0);
        IntPtr h2 = SetWinEventHook(0x8001, 0x8001, IntPtr.Zero, _proc, 0, 0, 0);
        Application.Run();
        if (h1 != IntPtr.Zero) UnhookWinEvent(h1);
        if (h2 != IntPtr.Zero) UnhookWinEvent(h2);
    }
}
"@ -ReferencedAssemblies System.Windows.Forms
[AitherWinFxHook]::Run()
`;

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
    fxWin.on("closed", () => { fxWin = null; });

    const b64 = Buffer.from(PS_HOOK_SCRIPT, "utf16le").toString("base64");
    hookProc = spawn("powershell.exe", ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", b64], {
      windowsHide: true,
      stdio: ["ignore", "pipe", "ignore"],
    });
    let buf = "";
    hookProc.stdout.on("data", (chunk) => {
      buf += chunk.toString("utf8");
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line || !fxWin || fxWin.isDestroyed()) continue;
        try {
          const ev = JSON.parse(line);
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
