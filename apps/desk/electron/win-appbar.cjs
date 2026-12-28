"use strict";

/**
 * win-appbar.cjs — Native Windows 11 AppBar work-area reservation (SHAppBarMessage).
 *
 * Registers borderless Electron BrowserWindows on the left (ABE_LEFT = 0) and/or
 * right (ABE_RIGHT = 2) monitor edges so Windows DWM / Explorer / Maximize / Snap
 * automatically frames every native Windows application (Chrome, VS Code, Antigravity,
 * Terminal, Games) inside the center viewport with ZERO overlap.
 *
 * Unregisters cleanly via ABM_REMOVE on toggle-off, window close, or process exit.
 * Safe no-op on non-win32 platforms; injectable spawnImpl for unit tests.
 */

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");

const ABE_LEFT = 0;
const ABE_TOP = 1;
const ABE_RIGHT = 2;
const ABE_BOTTOM = 3;

const PS_APPBAR_HELPER = `
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class AitherAppBar {
    public const uint ABM_NEW = 0x00000000;
    public const uint ABM_REMOVE = 0x00000001;
    public const uint ABM_QUERYPOS = 0x00000002;
    public const uint ABM_SETPOS = 0x00000003;
    public const uint ABM_WINDOWPOSCHANGED = 0x00000009;
    public const uint SPI_GETWORKAREA = 0x0030;
    public const uint SWP_NOZORDER = 0x0004;
    public const uint SWP_NOACTIVATE = 0x0010;
    public const uint SWP_NOMOVE = 0x0002;
    public const uint SWP_SHOWWINDOW = 0x0040;
    public const int SW_MINIMIZE = 6;
    public const int SW_RESTORE = 9;
    public const int SW_MAXIMIZE = 3;
    public const uint WM_CLOSE = 0x0010;
    public const int DWMWA_CLOAKED = 14;
    public static readonly IntPtr HWND_TOP = IntPtr.Zero;
    public static readonly IntPtr HWND_NOTOPMOST = new IntPtr(-2);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT {
        public int left;
        public int top;
        public int right;
        public int bottom;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct APPBARDATA {
        public int cbSize;
        public IntPtr hWnd;
        public uint uCallbackMessage;
        public uint uEdge;
        public RECT rc;
        public int lParam;
    }

    public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool SetProcessDpiAwarenessContext(IntPtr value);

    [DllImport("user32.dll")]
    public static extern bool SetProcessDPIAware();

    [DllImport("shell32.dll", CallingConvention = CallingConvention.StdCall)]
    public static extern uint SHAppBarMessage(uint dwMessage, ref APPBARDATA pData);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool MoveWindow(IntPtr hWnd, int X, int Y, int nWidth, int nHeight, bool bRepaint);

    [DllImport("user32.dll")]
    public static extern bool EnumWindows(EnumProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool IsZoomed(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll")]
    public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags);

    [DllImport("user32.dll")]
    public static extern bool SystemParametersInfo(uint uiAction, uint uiParam, out RECT pvParam, uint fWinIni);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetClassName(IntPtr hWnd, System.Text.StringBuilder sb, int max);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetWindowText(IntPtr hWnd, System.Text.StringBuilder sb, int max);

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool IsWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool BringWindowToTop(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern void SwitchToThisWindow(IntPtr hWnd, bool fAltTab);

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("user32.dll")]
    public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);

    [DllImport("user32.dll")]
    public static extern bool AllowSetForegroundWindow(int dwProcessId);

    [DllImport("user32.dll")]
    public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);

    [DllImport("kernel32.dll")]
    public static extern uint GetCurrentThreadId();

    [DllImport("dwmapi.dll")]
    public static extern int DwmGetWindowAttribute(IntPtr hwnd, int dwAttribute, out int pvAttribute, int cbAttribute);

    [DllImport("user32.dll")]
    public static extern bool IsIconic(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool PostMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern int GetWindowLong(IntPtr hWnd, int nIndex);

    [DllImport("user32.dll")]
    public static extern int SetWindowLong(IntPtr hWnd, int nIndex, int dwNewLong);

    public const int GWL_EXSTYLE = -20;
    public const int WS_EX_TOOLWINDOW = 0x00000080;
    public const int WS_EX_APPWINDOW = 0x00040000;
    public const uint SWP_FRAMECHANGED = 0x0020;

    // Ensure registered shell chrome AppBars carry WS_EX_TOOLWINDOW (and drop WS_EX_APPWINDOW)
    // so Windows 10/11 displays them across ALL Virtual Desktops and omits them from Alt+Tab.
    public static void EnsureShellChromeStyle(IntPtr h) {
        if (h == IntPtr.Zero || !IsWindow(h)) return;
        int ex = GetWindowLong(h, GWL_EXSTYLE);
        int want = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW;
        if (want != ex) {
            SetWindowLong(h, GWL_EXSTYLE, want);
            SetWindowPos(h, IntPtr.Zero, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);
        }
    }

    private static string EscJson(string s) {
        if (s == null) return "";
        string bs = ((char)92).ToString();
        string qt = ((char)34).ToString();
        return s.Replace(bs, bs + bs).Replace(qt, bs + qt).Replace(((char)13).ToString(), " ").Replace(((char)10).ToString(), " ");
    }

    public static string ListWindows(System.Collections.Generic.HashSet<long> skipHwnds) {
        IntPtr fg = GetForegroundWindow();
        string q = ((char)34).ToString();
        var items = new System.Collections.Generic.List<string>();
        EnumWindows((h, l) => {
            if (!IsWindowVisible(h)) return true;
            long hv = h.ToInt64();
            if (skipHwnds != null && skipHwnds.Contains(hv)) return true;
            int ex = GetWindowLong(h, GWL_EXSTYLE);
            if ((ex & WS_EX_TOOLWINDOW) != 0) return true;
            int cloaked = 0;
            try {
                // Skip ALL cloaked windows (1=APP, 2=SHELL/other virtual desktop, 4=INHERITED).
                // Minimized windows on the current desktop have cloaked == 0 with IsIconic == true.
                if (DwmGetWindowAttribute(h, DWMWA_CLOAKED, out cloaked, 4) == 0 && cloaked != 0) return true;
            } catch {}
            var tsb = new System.Text.StringBuilder(256);
            int len = GetWindowText(h, tsb, 256);
            if (len <= 0) return true;
            string title = tsb.ToString().Trim();
            if (title.Length == 0) return true;
            if (title == "Program Manager" || title == "Aither" || title == "Ask Aither" || title.StartsWith("AitherOS Shell") || title.StartsWith("AitherOS Top") || title.StartsWith("AitherOS Window") || title.StartsWith("AitherOS 2D MMO") || title.StartsWith("Aither spirit") || title.StartsWith("Aither swarm") || title.StartsWith("Aither nudge") || title.StartsWith("Aither quick") || title.StartsWith("Aither menu") || title.StartsWith("Aither tip") || title.StartsWith("Aither pinned") || title.StartsWith("Aither Speech")) return true;
            var csb = new System.Text.StringBuilder(128);
            GetClassName(h, csb, 128);
            string cls = csb.ToString();
            if (cls == "Progman" || cls == "WorkerW" || cls == "Shell_TrayWnd" || cls == "Windows.UI.Core.CoreWindow" || (cls == "ApplicationFrameWindow" && title == "Settings")) return true;
            RECT r;
            if (!GetWindowRect(h, out r)) return true;
            bool iconic = IsIconic(h);
            if (!iconic && ((r.right - r.left) < 140 || (r.bottom - r.top) < 80)) return true;
            bool act = (h == fg) && !iconic;
            string procName = "";
            try {
                uint pid = 0;
                GetWindowThreadProcessId(h, out pid);
                if (pid != 0) {
                    using (var pr = System.Diagnostics.Process.GetProcessById((int)pid)) {
                        procName = pr.ProcessName ?? "";
                    }
                }
            } catch {}
            items.Add("{" + q + "hwnd" + q + ":" + q + hv + q + "," + q + "title" + q + ":" + q + EscJson(title) + q + "," + q + "className" + q + ":" + q + EscJson(procName) + q + "," + q + "process" + q + ":" + q + EscJson(procName) + q + "," + q + "active" + q + ":" + (act ? "true" : "false") + "," + q + "minimized" + q + ":" + (iconic ? "true" : "false") + "}");
            return items.Count < 20;
        }, IntPtr.Zero);
        return "[" + string.Join(",", items.ToArray()) + "]";
    }

    public static bool FocusWindow(long hwndVal) {
        if (hwndVal == 0) return false;
        IntPtr h = new IntPtr(hwndVal);
        if (!IsWindow(h)) return false;
        if (IsIconic(h)) {
            ShowWindow(h, SW_RESTORE);
            ShowWindowAsync(h, SW_RESTORE);
        }
        try { AllowSetForegroundWindow(-1); } catch {}
        uint me = GetCurrentThreadId();
        uint dummyPid = 0;
        uint tgtTid = GetWindowThreadProcessId(h, out dummyPid);
        for (int attempt = 0; attempt < 3; attempt++) {
            IntPtr fg = GetForegroundWindow();
            if (fg == h) return true;
            uint fgTid = fg != IntPtr.Zero ? GetWindowThreadProcessId(fg, out dummyPid) : 0;
            bool attFg = false;
            bool attTgt = false;
            try {
                if (fgTid != 0 && fgTid != me) attFg = AttachThreadInput(me, fgTid, true);
                if (tgtTid != 0 && tgtTid != me && tgtTid != fgTid) attTgt = AttachThreadInput(me, tgtTid, true);
                BringWindowToTop(h);
                SetWindowPos(h, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
                SetForegroundWindow(h);
            } finally {
                if (attTgt) AttachThreadInput(me, tgtTid, false);
                if (attFg) AttachThreadInput(me, fgTid, false);
            }
            if (GetForegroundWindow() == h) return true;
            try { SwitchToThisWindow(h, true); } catch {}
            if (GetForegroundWindow() == h) return true;
            if (attempt >= 1) {
                // Topmost bounce breaks Windows foreground lock when WinStrip is focusable:false
                bool wasTopmost = ((GetWindowLong(h, GWL_EXSTYLE) & 0x00000008) != 0);
                if (!wasTopmost) {
                    SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
                    SetWindowPos(h, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
                }
                SetForegroundWindow(h);
                try { SwitchToThisWindow(h, true); } catch {}
            }
            if (GetForegroundWindow() == h) return true;
            System.Threading.Thread.Sleep(30);
        }
        return GetForegroundWindow() == h;
    }

    public static bool CloseWindow(long hwndVal) {
        if (hwndVal == 0) return false;
        IntPtr h = new IntPtr(hwndVal);
        return PostMessage(h, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
    }

    public static bool MinimizeWindow(long hwndVal) {
        if (hwndVal == 0) return false;
        IntPtr h = new IntPtr(hwndVal);
        if (!IsWindow(h)) return false;
        return ShowWindowAsync(h, SW_MINIMIZE) || ShowWindow(h, SW_MINIMIZE);
    }

    public static bool MaximizeWindow(long hwndVal) {
        if (hwndVal == 0) return false;
        IntPtr h = new IntPtr(hwndVal);
        if (!IsWindow(h)) return false;
        int cmd = IsZoomed(h) ? SW_RESTORE : SW_MAXIMIZE;
        return ShowWindowAsync(h, cmd) || ShowWindow(h, cmd);
    }

    public static bool ControlActiveWindow(string action, System.Collections.Generic.HashSet<long> skipHwnds) {
        IntPtr fg = GetForegroundWindow();
        if (fg == IntPtr.Zero || !IsWindow(fg)) return false;
        long hv = fg.ToInt64();
        if (skipHwnds != null && skipHwnds.Contains(hv)) return false;
        if (action == "minimize") return MinimizeWindow(hv);
        if (action == "maximize") return MaximizeWindow(hv);
        if (action == "close") return CloseWindow(hv);
        return false;
    }

    public static void InitDpi() {
        try {
            // DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
            if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) {
                SetProcessDPIAware();
            }
        } catch {
            try { SetProcessDPIAware(); } catch {}
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct POINT { public int x, y; }

    [DllImport("user32.dll")]
    public static extern bool GetCursorPos(out POINT lpPoint);

    public static System.Collections.Generic.Dictionary<long, RECT> Granted = new System.Collections.Generic.Dictionary<long, RECT>();
    public static System.Collections.Generic.Dictionary<long, uint> Edges = new System.Collections.Generic.Dictionary<long, uint>();
    public static System.Collections.Generic.Dictionary<long, string> LastPos = new System.Collections.Generic.Dictionary<long, string>();
    public static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
    public const uint SWP_NOSIZE = 0x0001;
    public const uint SWP_NOOWNERZORDER = 0x0200;
    public const uint SWP_ASYNCWINDOWPOS = 0x4000;
    public static bool TrayWakeArmed = true;
    public static volatile bool WatcherRunning = false;
    public static readonly object LockObj = new object();

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindow(string lpClassName, string lpWindowName);
    [DllImport("user32.dll")]
    public static extern int GetSystemMetrics(int nIndex);
    [DllImport("user32.dll")]
    public static extern short GetAsyncKeyState(int vKey);
    public const uint ABM_SETSTATE = 0x0000000A;
    public const int ABS_AUTOHIDE = 0x00000001;
    public static long TopBarHwnd = 0;
    public static int TopBarBottom = 0;
    public static bool TopBarYielded = false;
    public static long BottomBarHwnd = 0;
    public static int BottomBarTop = 0;

    public static void SetTaskbarAutoHide(bool autoHide) {
        IntPtr tray = FindWindow("Shell_TrayWnd", null);
        if (tray == IntPtr.Zero) return;
        APPBARDATA abd = new APPBARDATA();
        abd.cbSize = Marshal.SizeOf(typeof(APPBARDATA));
        abd.hWnd = tray;
        abd.lParam = autoHide ? ABS_AUTOHIDE : 0;
        SHAppBarMessage(ABM_SETSTATE, ref abd);
    }

    private static void EnforceTopBarClearance() {
        long th = TopBarHwnd;
        int tb = TopBarBottom;
        if (th == 0 || tb <= 0) return;
        IntPtr topH = new IntPtr(th);
        if (!IsWindow(topH)) return;
        int screenW = GetSystemMetrics(0);
        int screenH = GetSystemMetrics(1);
        if (screenW <= 0 || screenH <= 0) return;
        IntPtr fg = GetForegroundWindow();
        bool isFullscreen = false;
        if (fg != IntPtr.Zero && IsWindow(fg) && fg != topH) {
            long fgv = fg.ToInt64();
            bool isOurs = false;
            lock (LockObj) { isOurs = Granted.ContainsKey(fgv); }
            if (!isOurs) {
                int ex = GetWindowLong(fg, GWL_EXSTYLE);
                bool isTopmost = (ex & 0x00000008) != 0;
                bool isTool = (ex & WS_EX_TOOLWINDOW) != 0;
                var sb = new System.Text.StringBuilder(128);
                GetClassName(fg, sb, 128);
                string cls = sb.ToString();
                bool isShell = (cls == "Progman" || cls == "WorkerW" || cls == "Shell_TrayWnd" || cls == "Shell_SecondaryTrayWnd" || cls == "Windows.UI.Core.CoreWindow");
                RECT fr;
                if (!isShell && !isTool && GetWindowRect(fg, out fr)) {
                    int fw = fr.right - fr.left;
                    int fh = fr.bottom - fr.top;
                    // True borderless fullscreen app/video covering entire primary monitor
                    if (!IsZoomed(fg) && fr.left <= 0 && fr.top <= 0 && fr.right >= screenW && fr.bottom >= screenH) {
                        isFullscreen = true;
                    } else if (!isTopmost && !IsZoomed(fg) && fw >= 260 && fh >= 160) {
                        bool onPrimary = (fr.left < screenW - 60 && fr.right > 60 && fr.bottom > tb);
                        bool dragging = (GetAsyncKeyState(0x01) & 0x8000) != 0;
                        // Normal window stuck behind the Top Bar (e.g. Edge/Antigravity restored at y=0): clamp cleanly below TopBarBottom
                        if (onPrimary && !dragging && fr.top < tb - 1 && fr.top > -32) {
                            RECT wa;
                            int maxH = screenH - tb;
                            if (SystemParametersInfo(SPI_GETWORKAREA, 0, out wa, 0) && wa.bottom > tb) {
                                maxH = Math.Max(200, wa.bottom - tb);
                            }
                            int nh = Math.Min(fh, maxH);
                            SetWindowPos(fg, IntPtr.Zero, fr.left, tb, fw, nh, SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS);
                        }
                    }
                }
            }
        }
        // Yield z-order behind true fullscreen video/games; restore topmost otherwise
        if (isFullscreen && !TopBarYielded) {
            TopBarYielded = true;
            SetWindowPos(topH, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS);
        } else if (!isFullscreen && TopBarYielded) {
            TopBarYielded = false;
            SetWindowPos(topH, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS);
        }
    }

    public static void StartBottomWatcher() {
        if (WatcherRunning) return;
        WatcherRunning = true;
        var th = new System.Threading.Thread(() => {
            IntPtr cachedTray = IntPtr.Zero;
            int activeUntilTick = 0;
            while (WatcherRunning) {
                int sleepMs = 200;
                try {
                    EnforceTopBarClearance();
                    long bh = BottomBarHwnd;
                    if (bh != 0) {
                        RECT rc;
                        bool has = false;
                        lock (LockObj) { has = Granted.TryGetValue(bh, out rc); }
                        if (has) {
                            IntPtr h = new IntPtr(bh);
                            if (cachedTray == IntPtr.Zero || !IsWindow(cachedTray)) {
                                cachedTray = FindWindow("Shell_TrayWnd", null);
                            }
                            IntPtr tray = cachedTray;
                            int screenH = GetSystemMetrics(1);
                            if (tray != IntPtr.Zero && screenH > 0) {
                                RECT tr;
                                if (GetWindowRect(tray, out tr)) {
                                    int trayTop = tr.top;
                                    bool trayShown = (trayTop > 0 && trayTop < screenH - 6);
                                    bool nearBottom = false;
                                    POINT pt;
                                    if (GetCursorPos(out pt)) {
                                        nearBottom = (pt.y >= screenH - 80);
                                        if (!trayShown && pt.y >= screenH - 4 && TrayWakeArmed) {
                                            TrayWakeArmed = false;
                                            SetForegroundWindow(tray);
                                            if (GetWindowRect(tray, out tr)) {
                                                trayTop = tr.top;
                                                trayShown = (trayTop > 0 && trayTop < screenH - 6);
                                            }
                                            activeUntilTick = unchecked(Environment.TickCount + 450);
                                        } else if (!nearBottom) {
                                            TrayWakeArmed = true;
                                        }
                                    }
                                    int ht = rc.bottom - rc.top;
                                    int w = rc.right - rc.left;
                                    int wantTop = trayShown
                                        ? Math.Max(0, trayTop - ht)
                                        : Math.Max(0, screenH - ht - 4);
                                    bool topChanged = (BottomBarTop != wantTop);
                                    BottomBarTop = wantTop;
                                    RECT cur;
                                    if (GetWindowRect(h, out cur) && (cur.top != wantTop || cur.left != rc.left || (cur.right - cur.left) != w || (cur.bottom - cur.top) != ht)) {
                                        IntPtr zAfter = ((GetWindowLong(tray, GWL_EXSTYLE) & 0x00000008) != 0) ? tray : HWND_TOPMOST;
                                        SetWindowPos(h, zAfter, rc.left, wantTop, w, ht, SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_ASYNCWINDOWPOS);
                                        activeUntilTick = unchecked(Environment.TickCount + 450);
                                    }
                                    if (topChanged) {
                                        activeUntilTick = unchecked(Environment.TickCount + 450);
                                        long[] sideKeys;
                                        lock (LockObj) { sideKeys = new System.Collections.Generic.List<long>(Granted.Keys).ToArray(); }
                                        foreach (var sk in sideKeys) {
                                            if (sk != bh) PinWindow(sk, false);
                                        }
                                    }
                                    int nowTick = Environment.TickCount;
                                    if (nearBottom || trayShown || topChanged || unchecked(activeUntilTick - nowTick) > 0) {
                                        sleepMs = 33;
                                    }
                                }
                            }
                        }
                    }
                } catch {}
                System.Threading.Thread.Sleep(sleepMs);
            }
        });
        th.IsBackground = true;
        th.Start();
    }

    public static void PinWindow(long hwndVal, bool forceMove) {
        RECT rc;
        uint edge = 99;
        lock (LockObj) {
            if (!Granted.TryGetValue(hwndVal, out rc)) return;
            Edges.TryGetValue(hwndVal, out edge);
        }
        IntPtr h = new IntPtr(hwndVal);
        EnsureShellChromeStyle(h);
        int w = rc.right - rc.left;
        int ht = rc.bottom - rc.top;
        int top = rc.top;
        IntPtr zAfter = HWND_TOPMOST;
        if (hwndVal == BottomBarHwnd) {
            IntPtr tray = FindWindow("Shell_TrayWnd", null);
            int screenH = GetSystemMetrics(1);
            if (tray != IntPtr.Zero && screenH > 0) {
                if ((GetWindowLong(tray, GWL_EXSTYLE) & 0x00000008) != 0) zAfter = tray;
                RECT tr;
                if (GetWindowRect(tray, out tr)) {
                    int trayTop = tr.top;
                    bool trayShown = (trayTop > 0 && trayTop < screenH - 6);
                    top = trayShown ? Math.Max(0, trayTop - ht) : Math.Max(0, screenH - ht - 4);
                    BottomBarTop = top;
                }
            }
        } else if ((edge == 0 || edge == 2) && BottomBarHwnd != 0 && BottomBarTop > top + 200) {
            // Never allow Left Rail (0) or Right Panel (2) to overlap the MMO Hotbar when Windows Taskbar shifts it upward
            int maxHt = Math.Max(200, BottomBarTop - top - 2);
            if (ht > maxHt) ht = maxHt;
        }
        RECT cur;
        if (!forceMove && GetWindowRect(h, out cur) &&
            cur.left == rc.left && cur.top == top &&
            (cur.right - cur.left) == w && (cur.bottom - cur.top) == ht) {
            return;
        }
        SetWindowPos(h, zAfter, rc.left, top, w, ht, SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_ASYNCWINDOWPOS);
    }

    public static void PinAll() {
        long[] keys;
        lock (LockObj) { keys = new System.Collections.Generic.List<long>(Granted.Keys).ToArray(); }
        foreach (var k in keys) {
            PinWindow(k, false);
        }
    }

    public static void PinAllForce() {
        long[] keys;
        lock (LockObj) { keys = new System.Collections.Generic.List<long>(Granted.Keys).ToArray(); }
        foreach (var k in keys) {
            PinWindow(k, true);
        }
    }

    public static string Register(long hwndVal, uint edge, int left, int top, int right, int bottom) {
        APPBARDATA abd = new APPBARDATA();
        abd.cbSize = Marshal.SizeOf(typeof(APPBARDATA));
        abd.hWnd = new IntPtr(hwndVal);
        EnsureShellChromeStyle(abd.hWnd);
        abd.uCallbackMessage = 0x0400 + 88;
        abd.uEdge = edge;
        RECT exact = new RECT { left = left, top = top, right = right, bottom = bottom };
        abd.rc = exact;
        SHAppBarMessage(ABM_NEW, ref abd);
        SHAppBarMessage(ABM_QUERYPOS, ref abd);
        // Never allow stale/orphaned AppBars to shove our own shell bars off the physical monitor edge
        abd.rc = exact;
        SHAppBarMessage(ABM_SETPOS, ref abd);
        lock (LockObj) {
            Granted[hwndVal] = exact;
            Edges[hwndVal] = edge;
            LastPos.Remove(hwndVal);
        }
        if (edge == 1) {
            TopBarHwnd = hwndVal;
            TopBarBottom = exact.bottom;
            TopBarYielded = false;
            StartBottomWatcher();
        }
        if (edge == 3) {
            BottomBarHwnd = hwndVal;
            BottomBarTop = exact.top;
            StartBottomWatcher();
        }
        PinWindow(hwndVal, true);
        if (edge == 3) PinAll();
        return exact.left + "," + exact.top + "," + exact.right + "," + exact.bottom;
    }

    public static void Unregister(long hwndVal) {
        lock (LockObj) {
            Granted.Remove(hwndVal);
            Edges.Remove(hwndVal);
            LastPos.Remove(hwndVal);
        }
        if (TopBarHwnd == hwndVal) {
            TopBarHwnd = 0;
            TopBarBottom = 0;
            TopBarYielded = false;
        }
        if (BottomBarHwnd == hwndVal) {
            BottomBarHwnd = 0;
            BottomBarTop = 0;
        }
        APPBARDATA abd = new APPBARDATA();
        abd.cbSize = Marshal.SizeOf(typeof(APPBARDATA));
        abd.hWnd = new IntPtr(hwndVal);
        SHAppBarMessage(ABM_REMOVE, ref abd);
    }

    public static int RefitWindows(System.Collections.Generic.HashSet<long> skipHwnds) {
        RECT wa;
        if (!SystemParametersInfo(SPI_GETWORKAREA, 0, out wa, 0)) return 0;
        int waW = wa.right - wa.left;
        int waH = wa.bottom - wa.top;
        if (waW < 400 || waH < 300) return 0;
        int moved = 0;
        EnumWindows((h, l) => {
            if (!IsWindowVisible(h)) return true;
            long hv = h.ToInt64();
            if (skipHwnds != null && skipHwnds.Contains(hv)) return true;
            int ex = GetWindowLong(h, GWL_EXSTYLE);
            if ((ex & 0x00000008) != 0 || (ex & WS_EX_TOOLWINDOW) != 0) return true; // never refit topmost overlays/cards/toolwindows
            int cloaked = 0;
            try {
                if (DwmGetWindowAttribute(h, DWMWA_CLOAKED, out cloaked, 4) == 0 && cloaked != 0) return true;
            } catch {}
            var sb = new System.Text.StringBuilder(128);
            GetClassName(h, sb, 128);
            string cls = sb.ToString();
            if (cls == "Progman" || cls == "WorkerW" || cls == "Shell_TrayWnd" || cls == "Shell_SecondaryTrayWnd" || cls == "Windows.UI.Core.CoreWindow") return true;
            RECT r;
            if (!GetWindowRect(h, out r)) return true;
            int rw = r.right - r.left;
            int rh = r.bottom - r.top;
            if (rw < 300 || rh < 200) return true;
            // Only adjust windows currently overlapping the newly reserved edges (or maximized on primary monitor)
            bool onPrimary = (r.left < wa.right && r.right > wa.left - 500 && r.top < wa.bottom + 200 && r.bottom > wa.top);
            if (!onPrimary) return true;
            if (IsZoomed(h)) {
                SetWindowPos(h, IntPtr.Zero, wa.left, wa.top, waW, waH, SWP_NOZORDER | SWP_NOACTIVATE);
                moved++;
            } else if (r.left < wa.left || r.top < wa.top || r.bottom > wa.bottom || r.right > wa.right) {
                int nx = Math.Max(wa.left, r.left);
                int ny = Math.Max(wa.top, r.top);
                int nw = Math.Min(rw, waW);
                int nh = Math.Min(rh, waH);
                if (nx + nw > wa.right) nx = Math.Max(wa.left, wa.right - nw);
                if (ny + nh > wa.bottom) ny = Math.Max(wa.top, wa.bottom - nh);
                SetWindowPos(h, IntPtr.Zero, nx, ny, nw, nh, SWP_NOZORDER | SWP_NOACTIVATE);
                moved++;
            }
            return true;
        }, IntPtr.Zero);
        return moved;
    }
}
"@

[AitherAppBar]::InitDpi()
$registered = New-Object 'System.Collections.Generic.HashSet[long]'
[Console]::Out.WriteLine("READY")
[Console]::Out.Flush()

try {
    while ($true) {
        $line = [Console]::In.ReadLine()
        if ($null -eq $line) { break }
        $parts = $line.Trim().Split(' ')
        if ($parts.Length -eq 0 -or [string]::IsNullOrWhiteSpace($parts[0])) { continue }
        $cmd = $parts[0]
        try {
            if ($cmd -eq "REG" -and $parts.Length -ge 7) {
                $h = [long]$parts[1]
                $e = [uint32]$parts[2]
                $l = [int]$parts[3]; $t = [int]$parts[4]; $r = [int]$parts[5]; $b = [int]$parts[6]
                $rect = [AitherAppBar]::Register($h, $e, $l, $t, $r, $b)
                [void]$registered.Add($h)
                [Console]::Out.WriteLine("OK $rect")
            } elseif ($cmd -eq "UNREG" -and $parts.Length -ge 2) {
                $h = [long]$parts[1]
                [AitherAppBar]::Unregister($h)
                [void]$registered.Remove($h)
                [Console]::Out.WriteLine("OK")
            } elseif ($cmd -eq "LISTWIN") {
                $js = [AitherAppBar]::ListWindows($registered)
                [Console]::Out.WriteLine("OK $js")
            } elseif ($cmd -eq "FOCUS" -and $parts.Length -ge 2) {
                $ok = [AitherAppBar]::FocusWindow([long]$parts[1])
                [Console]::Out.WriteLine("OK " + ($ok.ToString().ToLower()))
            } elseif ($cmd -eq "CLOSE" -and $parts.Length -ge 2) {
                [void][AitherAppBar]::CloseWindow([long]$parts[1])
                [Console]::Out.WriteLine("OK")
            } elseif ($cmd -eq "MINIMIZE" -and $parts.Length -ge 2) {
                $ok = [AitherAppBar]::MinimizeWindow([long]$parts[1])
                [Console]::Out.WriteLine("OK " + ($ok.ToString().ToLower()))
            } elseif ($cmd -eq "MAXIMIZE" -and $parts.Length -ge 2) {
                $ok = [AitherAppBar]::MaximizeWindow([long]$parts[1])
                [Console]::Out.WriteLine("OK " + ($ok.ToString().ToLower()))
            } elseif ($cmd -eq "MINIMIZE_ACTIVE") {
                $ok = [AitherAppBar]::ControlActiveWindow("minimize", $registered)
                [Console]::Out.WriteLine("OK " + ($ok.ToString().ToLower()))
            } elseif ($cmd -eq "MAXIMIZE_ACTIVE") {
                $ok = [AitherAppBar]::ControlActiveWindow("maximize", $registered)
                [Console]::Out.WriteLine("OK " + ($ok.ToString().ToLower()))
            } elseif ($cmd -eq "CLOSE_ACTIVE") {
                $ok = [AitherAppBar]::ControlActiveWindow("close", $registered)
                [Console]::Out.WriteLine("OK " + ($ok.ToString().ToLower()))
            } elseif ($cmd -eq "PIN") {
                [AitherAppBar]::PinAll()
                [Console]::Out.WriteLine("OK")
            } elseif ($cmd -eq "REFIT") {
                [AitherAppBar]::PinAll()
                $n = [AitherAppBar]::RefitWindows($registered)
                [AitherAppBar]::PinAll()
                [Console]::Out.WriteLine("OK $n")
            } elseif ($cmd -eq "TASKBAR_AUTOHIDE_ON") {
                [AitherAppBar]::SetTaskbarAutoHide($true)
                [Console]::Out.WriteLine("OK")
            } elseif ($cmd -eq "TASKBAR_AUTOHIDE_OFF") {
                [AitherAppBar]::SetTaskbarAutoHide($false)
                [Console]::Out.WriteLine("OK")
            } elseif ($cmd -eq "QUIT") {
                break
            } else {
                [Console]::Out.WriteLine("ERR bad_cmd")
            }
        } catch {
            [Console]::Out.WriteLine("ERR " + ($_.Exception.Message -replace "[\\r\\n]+", " "))
        }
        [Console]::Out.Flush()
    }
} finally {
    foreach ($h in $registered) {
        try { [AitherAppBar]::Unregister($h) } catch {}
    }
}
`;

function hwndFromBuffer(buf) {
  if (!Buffer.isBuffer(buf) || buf.length < 4) return null;
  if (buf.length >= 8) {
    return buf.readBigUInt64LE(0).toString(10);
  }
  return String(buf.readUInt32LE(0));
}

function createWinAppBar({ platform = process.platform, spawnImpl = spawn } = {}) {
  let child = null;
  let readyPromise = null;
  let waiters = [];
  const registered = new Set();

  function ensureStarted() {
    if (platform !== "win32") return Promise.resolve(false);
    if (readyPromise) return readyPromise;
    readyPromise = new Promise((resolve) => {
      try {
        const scriptPath = path.join(os.tmpdir(), "aither-win-appbar.ps1");
        fs.writeFileSync(scriptPath, PS_APPBAR_HELPER, "utf8");
        child = spawnImpl(
          "powershell.exe",
          ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", scriptPath],
          { stdio: ["pipe", "pipe", "pipe"], windowsHide: true },
        );
        const rl = readline.createInterface({ input: child.stdout });
        let settled = false;
        rl.on("line", (line) => {
          const s = String(line || "").trim();
          if (!settled && s === "READY") {
            settled = true;
            resolve(true);
            return;
          }
          const next = waiters.shift();
          if (next) next(s);
        });
        child.on("exit", () => {
          child = null;
          readyPromise = null;
          registered.clear();
          while (waiters.length) {
            const w = waiters.shift();
            if (w) w("ERR exited");
          }
          if (!settled) {
            settled = true;
            resolve(false);
          }
        });
        child.on("error", () => {
          child = null;
          readyPromise = null;
          if (!settled) {
            settled = true;
            resolve(false);
          }
        });
      } catch {
        resolve(false);
      }
    });
    return readyPromise;
  }

  async function send(cmdLine) {
    const ok = await ensureStarted();
    if (!ok || !child || !child.stdin) return { ok: false, raw: "unavailable" };
    return new Promise((resolve) => {
      const timer = setTimeout(() => resolve({ ok: false, raw: "timeout" }), 3000);
      waiters.push((line) => {
        clearTimeout(timer);
        resolve({ ok: line.startsWith("OK"), raw: line });
      });
      try {
        child.stdin.write(cmdLine + "\n");
      } catch {
        clearTimeout(timer);
        resolve({ ok: false, raw: "write_failed" });
      }
    });
  }

  async function registerWindow(win, { edge, left, top, right, bottom }) {
    if (platform !== "win32" || !win || win.isDestroyed?.()) return { ok: false, reason: "unsupported" };
    const hwnd = hwndFromBuffer(win.getNativeWindowHandle());
    if (!hwnd) return { ok: false, reason: "no_hwnd" };
    const res = await send(
      `REG ${hwnd} ${edge} ${Math.round(left)} ${Math.round(top)} ${Math.round(right)} ${Math.round(bottom)}`,
    );
    if (res.ok) registered.add(hwnd);
    return { ...res, hwnd };
  }

  async function unregisterWindow(win) {
    if (platform !== "win32" || !win || win.isDestroyed?.()) return { ok: true };
    const hwnd = hwndFromBuffer(win.getNativeWindowHandle());
    if (!hwnd || !registered.has(hwnd)) return { ok: true };
    registered.delete(hwnd);
    return send(`UNREG ${hwnd}`);
  }

  async function unregisterAll() {
    if (!child) return;
    for (const hwnd of Array.from(registered)) {
      await send(`UNREG ${hwnd}`);
      registered.delete(hwnd);
    }
    try {
      child.stdin?.write("QUIT\n");
    } catch { /* ignore */ }
  }

  async function listWindows() {
    if (platform !== "win32") return [];
    const res = await send("LISTWIN");
    if (!res.ok) return [];
    try { return JSON.parse(res.raw.slice(3)); } catch { return []; }
  }

  async function focusWindow(hwnd) {
    if (platform !== "win32" || !hwnd) return { ok: false };
    return send(`FOCUS ${String(hwnd).replace(/[^0-9]/g, "")}`);
  }

  let lastPinAt = 0;
  let pinInFlight = null;

  async function closeWindow(hwnd) {
    if (platform !== "win32" || !hwnd) return { ok: false };
    const clean = String(hwnd).replace(/[^0-9]/g, "");
    if (!clean) return { ok: false };
    return send(`CLOSE ${clean}`);
  }

  async function minimizeWindow(hwnd) {
    if (platform !== "win32" || !hwnd) return { ok: false };
    const clean = String(hwnd).replace(/[^0-9]/g, "");
    if (!clean) return { ok: false };
    return send(`MINIMIZE ${clean}`);
  }

  async function maximizeWindow(hwnd) {
    if (platform !== "win32" || !hwnd) return { ok: false };
    const clean = String(hwnd).replace(/[^0-9]/g, "");
    if (!clean) return { ok: false };
    return send(`MAXIMIZE ${clean}`);
  }

  async function controlActiveWindow(action) {
    if (platform !== "win32") return { ok: false };
    const act = String(action || "").trim().toLowerCase();
    if (act === "minimize") return send("MINIMIZE_ACTIVE");
    if (act === "maximize") return send("MAXIMIZE_ACTIVE");
    if (act === "close") return send("CLOSE_ACTIVE");
    return { ok: false };
  }

  async function pinAll({ minIntervalMs = 0 } = {}) {
    if (platform !== "win32") return { ok: false, reason: "unsupported" };
    const now = Date.now();
    if (minIntervalMs > 0 && (now - lastPinAt) < minIntervalMs) {
      return { ok: true, throttled: true };
    }
    if (pinInFlight) return pinInFlight;
    lastPinAt = now;
    pinInFlight = send("PIN").finally(() => { pinInFlight = null; });
    return pinInFlight;
  }

  function pinAllThrottled(minIntervalMs = 250) {
    return pinAll({ minIntervalMs: Math.max(50, Number(minIntervalMs) || 250) });
  }

  async function refitWindows() {
    if (platform !== "win32") return { ok: false, reason: "unsupported" };
    return send("REFIT");
  }

  async function setTaskbarAutoHide(on) {
    if (platform !== "win32") return { ok: false };
    return send(on ? "TASKBAR_AUTOHIDE_ON" : "TASKBAR_AUTOHIDE_OFF");
  }

  return {
    ABE_LEFT,
    ABE_TOP,
    ABE_RIGHT,
    ABE_BOTTOM,
    hwndFromBuffer,
    registerWindow,
    unregisterWindow,
    unregisterAll,
    listWindows,
    focusWindow,
    closeWindow,
    minimizeWindow,
    maximizeWindow,
    controlActiveWindow,
    pinAll,
    pinAllThrottled,
    refitWindows,
    setTaskbarAutoHide,
    isSupported: () => platform === "win32",
  };
}

module.exports = {
  ABE_LEFT,
  ABE_TOP,
  ABE_RIGHT,
  ABE_BOTTOM,
  hwndFromBuffer,
  createWinAppBar,
};
