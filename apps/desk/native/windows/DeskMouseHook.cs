// DeskMouseHook.cs -- AitherOS native Windows Thumb-Chord Mouse Hand + Super/Alt+Space Parity Hook.
//
// Ergonomic zero-leak design (never delays or leaks plain Left/Right clicks):
//   1. Plain LMB / RMB pass through natively with 0ms latency (empty-desktop RMB -> Fairy Ring).
//   2. Middle button (2F): Hold+Drag = smooth 2D pan; quick tap = native Middle Click (or axis toggle in Touchpad).
//      Right+Wheel = horizontal scroll (only suppresses RMB context menu when wheel actually moved).
//   3. M4 (XBUTTON1, thumb back = 3F): swallowed cleanly on DOWN; quick tap replays native Browser Back.
//      - M4 + Swipe L/R  -> Virtual Desktop Prev/Next (Super+M4: Snap Left/Right)
//      - M4 + Swipe U/D  -> Maximize / Restore (Super+M4+Up: Vision Snip)
//      - M4 + Wheel      -> Switch Open Apps (Alt+Tab / Alt+Shift+Tab)
//      - M4 Hold >=420ms -> Voice Talk / Dictate (3f_hold)
//   4. M5 (XBUTTON2, thumb forward = 4F): swallowed cleanly on DOWN; quick tap replays native Browser Forward.
//      - M5 + Swipe Up   -> Radial Constellation (4f_up)
//      - M5 + Swipe Down -> Toggle 2D MMO Hotbar (Super+M5+Down: Toggle Encasing Shell <-> Clean Desktop)
//      - M5 + Swipe L/R  -> Toggle Left Rail Auto-Hide / Right awcopilot Sidecar
//      - M5 + Wheel      -> In-app Zoom (Ctrl+Wheel) (Super+M5+Wheel: System Volume)
//   5. M4 + M5 (either order, ALWAYS active even in OFF): cycles BROWSE -> TOUCHPAD -> OFF -> BROWSE.
//   6. Super + Mouse (Hyprland parity, Per-Monitor V2 DPI-exact, coalesced 120Hz):
//      - Super + LMB Drag -> Move window under cursor (auto-restores maximized window cleanly)
//      - Super + RMB Drag -> Resize window under cursor
//      - Super + Wheel    -> Switch Virtual Desktop Prev/Next
//   7. Keyboard parity: bare Super tap (0xE8 mask), Super+Space, Alt+Space (Shift+Win / Ctrl+Esc = Start).

using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32;

internal static class DeskMouseHook
{
    private const int WH_KEYBOARD_LL = 13;
    private const int WH_MOUSE_LL = 14;

    private const int WM_KEYDOWN = 0x0100;
    private const int WM_KEYUP = 0x0101;
    private const int WM_SYSKEYDOWN = 0x0104;
    private const int WM_SYSKEYUP = 0x0105;

    private const int WM_MOUSEMOVE = 0x0200;
    private const int WM_LBUTTONDOWN = 0x0201;
    private const int WM_LBUTTONUP = 0x0202;
    private const int WM_RBUTTONDOWN = 0x0204;
    private const int WM_RBUTTONUP = 0x0205;
    private const int WM_MBUTTONDOWN = 0x0207;
    private const int WM_MBUTTONUP = 0x0208;
    private const int WM_MOUSEWHEEL = 0x020A;
    private const int WM_XBUTTONDOWN = 0x020B;
    private const int WM_XBUTTONUP = 0x020C;

    private const int VK_SHIFT = 0x10;
    private const int VK_CTRL_I = 0x11;
    private const int VK_ALT_I = 0x12;
    private const uint VK_SPACE = 0x20;
    private const uint VK_Q_U = 0x51;
    private const uint VK_S_U = 0x53;
    private const ushort VK_F4 = 0x73;
    private const uint VK_LWIN_U = 0x5B;
    private const uint VK_RWIN_U = 0x5C;
    private const ushort VK_MASK_NONE = 0xE8;
    private const ushort VK_TAB = 0x09;
    private const ushort VK_SHIFT_U = 0x10;
    private const ushort VK_CONTROL = 0x11;
    private const ushort VK_LCONTROL = 0xA2;
    private const ushort VK_MENU = 0x12;
    private const ushort VK_LWIN = 0x5B;
    private const ushort VK_LEFT = 0x25;
    private const ushort VK_UP = 0x26;
    private const ushort VK_RIGHT = 0x27;
    private const ushort VK_DOWN = 0x28;
    private const ushort VK_VOLUME_DOWN = 0xAE;
    private const ushort VK_VOLUME_UP = 0xAF;

    private const uint GA_ROOT = 2;
    private const uint LVM_HITTEST = 0x1000 + 18;
    private const uint SWP_NOSIZE = 0x0001;
    private const uint SWP_NOMOVE = 0x0002;
    private const uint SWP_NOZORDER = 0x0004;
    private const uint SWP_NOACTIVATE = 0x0010;
    private const int GWL_EXSTYLE = -20;
    private const int WS_EX_TOPMOST = 0x00000008;

    private const uint INPUT_MOUSE = 0;
    private const uint INPUT_KEYBOARD = 1;
    private const uint KEYEVENTF_EXTENDEDKEY = 0x0001;
    private const uint KEYEVENTF_KEYUP = 0x0002;
    private const uint MOUSEEVENTF_MIDDLEDOWN = 0x0020;
    private const uint MOUSEEVENTF_MIDDLEUP = 0x0040;
    private const uint MOUSEEVENTF_XDOWN = 0x0080;
    private const uint MOUSEEVENTF_XUP = 0x0100;
    private const uint MOUSEEVENTF_WHEEL = 0x0800;
    private const uint MOUSEEVENTF_HWHEEL = 0x1000;
    private const uint XBUTTON1 = 0x0001;
    private const uint XBUTTON2 = 0x0002;

    private static readonly IntPtr AITHER_EXTRA = new IntPtr(0x41495448);

    private const int SWIPE_THRESHOLD = 72;
    private const int DESKTOP_STEP_PX = 120;
    private const int DESKTOP_STEP_COOLDOWN_MS = 180;
    private const int HOLD_MS = 420;
    private const int HOLD_MAX_MOVE = 26;
    private const int PAN_DEADZONE = 14;
    private const int PAN_STEP_PX = 16;

    // 0 = off, 1 = browse, 2 = touchpad
    private static volatile int _mode = 1;
    private static volatile bool _horizScrollLock = false;

    private static volatile string _superAction = "palette";
    private static volatile string _superSpaceAction = "palette";
    private static volatile string _altSpaceAction = "radial";
    private static volatile string _m4WheelMode = "hotbar";

    [StructLayout(LayoutKind.Sequential)]
    private struct POINT { public int X; public int Y; }

    [StructLayout(LayoutKind.Sequential)]
    private struct RECT { public int L; public int T; public int R; public int B; }

    [StructLayout(LayoutKind.Sequential)]
    private struct MSLLHOOKSTRUCT { public POINT pt; public uint mouseData; public uint flags; public uint time; public IntPtr dwExtraInfo; }

    [StructLayout(LayoutKind.Sequential)]
    private struct KBDLLHOOKSTRUCT { public uint vkCode; public uint scanCode; public uint flags; public uint time; public IntPtr dwExtraInfo; }

    [StructLayout(LayoutKind.Sequential)]
    private struct LVHITTESTINFO { public POINT pt; public uint flags; public int iItem; public int iSubItem; public int iGroup; }

    [StructLayout(LayoutKind.Sequential)]
    private struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public POINT pt; }

    [StructLayout(LayoutKind.Sequential)]
    private struct MOUSEINPUT
    {
        public int dx; public int dy; public uint mouseData; public uint dwFlags; public uint time; public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct KEYBDINPUT
    {
        public ushort wVk; public ushort wScan; public uint dwFlags; public uint time; public IntPtr dwExtraInfo;
    }

    [StructLayout(LayoutKind.Explicit)]
    private struct INPUTUNION
    {
        [FieldOffset(0)] public MOUSEINPUT mi;
        [FieldOffset(0)] public KEYBDINPUT ki;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct INPUT
    {
        public uint type;
        public INPUTUNION u;
    }

    private delegate IntPtr LowLevelHookProc(int nCode, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern IntPtr SetWindowsHookEx(int idHook, LowLevelHookProc lpfn, IntPtr hMod, uint dwThreadId);
    [DllImport("user32.dll")]
    private static extern bool UnhookWindowsHookEx(IntPtr hhk);
    [DllImport("user32.dll")]
    private static extern IntPtr CallNextHookEx(IntPtr hhk, int nCode, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")]
    private static extern IntPtr WindowFromPoint(POINT p);
    [DllImport("user32.dll")]
    private static extern IntPtr GetAncestor(IntPtr hWnd, uint gaFlags);
    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr hWnd, out RECT r);
    [DllImport("user32.dll")]
    private static extern bool SetWindowPos(IntPtr hWnd, IntPtr hAfter, int X, int Y, int cx, int cy, uint uFlags);
    [DllImport("user32.dll")]
    private static extern int GetWindowLong(IntPtr hWnd, int nIndex);
    [DllImport("user32.dll")]
    private static extern bool IsZoomed(IntPtr hWnd);
    [DllImport("user32.dll")]
    private static extern bool ShowWindow(IntPtr hWnd, int cmd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetClassName(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int count);
    [DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int vKey);
    [DllImport("user32.dll")]
    private static extern bool ScreenToClient(IntPtr hWnd, ref POINT p);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string cls, string title);
    [DllImport("user32.dll")]
    private static extern IntPtr SendMessage(IntPtr hWnd, uint msg, IntPtr wParam, ref LVHITTESTINFO lParam);
    [DllImport("user32.dll")]
    private static extern int GetMessage(out MSG msg, IntPtr hWnd, uint min, uint max);
    [DllImport("user32.dll")]
    private static extern bool TranslateMessage(ref MSG msg);
    [DllImport("user32.dll")]
    private static extern IntPtr DispatchMessage(ref MSG msg);
    [DllImport("user32.dll", SetLastError = true)]
    private static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);
    [DllImport("user32.dll")]
    private static extern uint MapVirtualKey(uint uCode, uint uMapType);
    [DllImport("user32.dll")]
    private static extern bool PostThreadMessage(uint idThread, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")]
    private static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")]
    private static extern bool SetProcessDPIAware();
    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentThreadId();

    private static readonly ConcurrentQueue<string> OutQueue = new ConcurrentQueue<string>();
    private static readonly ConcurrentQueue<Action> InputQueue = new ConcurrentQueue<Action>();
    private static readonly AutoResetEvent InputSignal = new AutoResetEvent(false);
    private static readonly object StatsLock = new object();
    private static readonly object DragPosLock = new object();
    private static long _rights, _qualifying, _calls;
    private static double _totalMs, _maxMs;

    // Coalesced Super+Mouse move/resize target (avoids flooding worker queue)
    private static IntPtr _pendingDragHwnd = IntPtr.Zero;
    private static int _pendingDragKind, _pendingX, _pendingY, _pendingW, _pendingH;

    // Button state
    private static bool _rDown, _rWheelUsed, _swallowLUp, _swallowRUp, _swallowMUp;
    private static bool _x1Down, _x2Down, _x1Swallowed, _x2Swallowed;
    private static bool _x1Fired, _x2Fired, _x1Super, _x2Super, _m4m5Chorded;
    private static POINT _x1Start, _x2Start;
    private static int _x1StartTick, _x2StartTick, _x1LastStepTick;

    // Middle-button 2D pan
    private static bool _midPanMode, _midPanUsed;
    private static POINT _midStart, _midLast;
    private static int _midAccX, _midAccY;

    // Super + LMB/RMB drag
    private static int _superDragKind; // 0=none, 1=move, 2=resize
    private static IntPtr _superDragHwnd;
    private static POINT _superDragStartPt;
    private static RECT _superDragStartRect;

    // Keyboard hook state
    private static bool _lwinDown, _rwinDown, _winChorded, _winShiftAtDown, _swallowSpaceUp, _swallowSUp, _swallowQUp;

    private static LowLevelHookProc _mouseProc;
    private static LowLevelHookProc _kbdProc;

    private static string ModeName(int m) { return m == 2 ? "touchpad" : (m == 1 ? "browse" : "off"); }
    private static void Emit(string line) { OutQueue.Enqueue(line); }
    private static void EnqueueInput(Action act) { InputQueue.Enqueue(act); InputSignal.Set(); }

    private static void InputWorkerLoop()
    {
        while (true)
        {
            Action act;
            while (InputQueue.TryDequeue(out act)) { try { act(); } catch { } }
            IntPtr hw = IntPtr.Zero; int kind = 0, x = 0, y = 0, w = 0, h = 0;
            lock (DragPosLock)
            {
                if (_pendingDragHwnd != IntPtr.Zero)
                {
                    hw = _pendingDragHwnd; kind = _pendingDragKind;
                    x = _pendingX; y = _pendingY; w = _pendingW; h = _pendingH;
                    _pendingDragHwnd = IntPtr.Zero;
                }
            }
            if (hw != IntPtr.Zero)
            {
                try
                {
                    if (kind == 1)
                        SetWindowPos(hw, IntPtr.Zero, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
                    else if (kind == 2)
                        SetWindowPos(hw, IntPtr.Zero, 0, 0, w, h, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE);
                }
                catch { }
            }
            InputSignal.WaitOne(12);
        }
    }

    private static void SendMaskKeySync()
    {
        var inp = new INPUT[2];
        inp[0].type = INPUT_KEYBOARD; inp[0].u.ki.wVk = VK_MASK_NONE; inp[0].u.ki.dwExtraInfo = AITHER_EXTRA;
        inp[1].type = INPUT_KEYBOARD; inp[1].u.ki.wVk = VK_MASK_NONE; inp[1].u.ki.dwFlags = KEYEVENTF_KEYUP; inp[1].u.ki.dwExtraInfo = AITHER_EXTRA;
        SendInput(2, inp, Marshal.SizeOf(typeof(INPUT)));
    }

    private static void SendMouseWheel(bool horizontal, int delta)
    {
        var inp = new INPUT[1];
        inp[0].type = INPUT_MOUSE;
        inp[0].u.mi.dwFlags = horizontal ? MOUSEEVENTF_HWHEEL : MOUSEEVENTF_WHEEL;
        inp[0].u.mi.mouseData = unchecked((uint)delta);
        inp[0].u.mi.dwExtraInfo = AITHER_EXTRA;
        SendInput(1, inp, Marshal.SizeOf(typeof(INPUT)));
    }

    private static void SendMouseClick(uint downFlag, uint upFlag, uint mouseData)
    {
        var inp = new INPUT[2];
        inp[0].type = INPUT_MOUSE; inp[0].u.mi.dwFlags = downFlag; inp[0].u.mi.mouseData = mouseData; inp[0].u.mi.dwExtraInfo = AITHER_EXTRA;
        inp[1].type = INPUT_MOUSE; inp[1].u.mi.dwFlags = upFlag; inp[1].u.mi.mouseData = mouseData; inp[1].u.mi.dwExtraInfo = AITHER_EXTRA;
        SendInput(2, inp, Marshal.SizeOf(typeof(INPUT)));
    }

    private static void SendCtrlWheel(int delta)
    {
        var inp = new INPUT[3];
        inp[0].type = INPUT_KEYBOARD; inp[0].u.ki.wVk = VK_CONTROL; inp[0].u.ki.dwExtraInfo = AITHER_EXTRA;
        inp[1].type = INPUT_MOUSE; inp[1].u.mi.dwFlags = MOUSEEVENTF_WHEEL; inp[1].u.mi.mouseData = unchecked((uint)delta); inp[1].u.mi.dwExtraInfo = AITHER_EXTRA;
        inp[2].type = INPUT_KEYBOARD; inp[2].u.ki.wVk = VK_CONTROL; inp[2].u.ki.dwFlags = KEYEVENTF_KEYUP; inp[2].u.ki.dwExtraInfo = AITHER_EXTRA;
        SendInput(3, inp, Marshal.SizeOf(typeof(INPUT)));
    }

    private static bool IsExtendedKey(ushort vk)
    {
        return vk == VK_LEFT || vk == VK_UP || vk == VK_RIGHT || vk == VK_DOWN || vk == VK_LWIN || vk == 0x5C;
    }

    private static void SendKeyCombo(params ushort[] vks)
    {
        if (vks == null || vks.Length == 0) return;
        int n = vks.Length;
        if (n == 1)
        {
            var single = new INPUT[2];
            uint ext = IsExtendedKey(vks[0]) ? KEYEVENTF_EXTENDEDKEY : 0u;
            ushort scan = (ushort)MapVirtualKey(vks[0], 0);
            single[0].type = INPUT_KEYBOARD; single[0].u.ki.wVk = vks[0]; single[0].u.ki.wScan = scan; single[0].u.ki.dwFlags = ext; single[0].u.ki.dwExtraInfo = AITHER_EXTRA;
            single[1].type = INPUT_KEYBOARD; single[1].u.ki.wVk = vks[0]; single[1].u.ki.wScan = scan; single[1].u.ki.dwFlags = ext | KEYEVENTF_KEYUP; single[1].u.ki.dwExtraInfo = AITHER_EXTRA;
            SendInput(2, single, Marshal.SizeOf(typeof(INPUT)));
            return;
        }
        // Windows 11 reliable chord sequencing: press modifiers first -> pause -> tap final key -> pause -> release modifiers.
        int modCount = n - 1;
        var modDown = new INPUT[modCount];
        var modUp = new INPUT[modCount];
        for (int i = 0; i < modCount; i++)
        {
            ushort vk = vks[i];
            uint ext = IsExtendedKey(vk) ? KEYEVENTF_EXTENDEDKEY : 0u;
            ushort scan = (ushort)MapVirtualKey(vk, 0);
            modDown[i].type = INPUT_KEYBOARD; modDown[i].u.ki.wVk = vk; modDown[i].u.ki.wScan = scan; modDown[i].u.ki.dwFlags = ext; modDown[i].u.ki.dwExtraInfo = AITHER_EXTRA;
        }
        for (int i = 0; i < modCount; i++)
        {
            ushort vk = vks[modCount - 1 - i];
            uint ext = IsExtendedKey(vk) ? KEYEVENTF_EXTENDEDKEY : 0u;
            ushort scan = (ushort)MapVirtualKey(vk, 0);
            modUp[i].type = INPUT_KEYBOARD; modUp[i].u.ki.wVk = vk; modUp[i].u.ki.wScan = scan; modUp[i].u.ki.dwFlags = ext | KEYEVENTF_KEYUP; modUp[i].u.ki.dwExtraInfo = AITHER_EXTRA;
        }
        ushort actVk = vks[n - 1];
        uint actExt = IsExtendedKey(actVk) ? KEYEVENTF_EXTENDEDKEY : 0u;
        ushort actScan = (ushort)MapVirtualKey(actVk, 0);
        var actDown = new INPUT[1];
        actDown[0].type = INPUT_KEYBOARD; actDown[0].u.ki.wVk = actVk; actDown[0].u.ki.wScan = actScan; actDown[0].u.ki.dwFlags = actExt; actDown[0].u.ki.dwExtraInfo = AITHER_EXTRA;
        var actUp = new INPUT[1];
        actUp[0].type = INPUT_KEYBOARD; actUp[0].u.ki.wVk = actVk; actUp[0].u.ki.wScan = actScan; actUp[0].u.ki.dwFlags = actExt | KEYEVENTF_KEYUP; actUp[0].u.ki.dwExtraInfo = AITHER_EXTRA;

        int cb = Marshal.SizeOf(typeof(INPUT));
        SendInput((uint)modDown.Length, modDown, cb);
        Thread.Sleep(16);
        SendInput(1, actDown, cb);
        Thread.Sleep(24);
        SendInput(1, actUp, cb);
        Thread.Sleep(16);
        SendInput((uint)modUp.Length, modUp, cb);
    }

    private static void FlushQueue()
    {
        string line;
        var stdout = Console.Out;
        while (OutQueue.TryDequeue(out line)) stdout.WriteLine(line);
        stdout.Flush();
    }

    private static void WriterLoop()
    {
        var stdout = Console.Out;
        while (true)
        {
            string line;
            if (OutQueue.TryDequeue(out line)) { stdout.WriteLine(line); stdout.Flush(); }
            else Thread.Sleep(5);
        }
    }

    private static string ClassOf(IntPtr h)
    {
        if (h == IntPtr.Zero) return "";
        var sb = new StringBuilder(256);
        GetClassName(h, sb, sb.Capacity);
        return sb.ToString();
    }

    private static string TitleOf(IntPtr h)
    {
        if (h == IntPtr.Zero) return "";
        var sb = new StringBuilder(128);
        GetWindowText(h, sb, sb.Capacity);
        return sb.ToString();
    }

    private static bool ListViewHasIconAt(IntPtr listView, POINT screenPoint)
    {
        if (listView == IntPtr.Zero) return false;
        var client = screenPoint;
        if (!ScreenToClient(listView, ref client)) return false;
        var hit = new LVHITTESTINFO(); hit.pt = client;
        SendMessage(listView, LVM_HITTEST, IntPtr.Zero, ref hit);
        return hit.iItem >= 0;
    }

    private static bool IsEmptyDesktop(POINT p)
    {
        IntPtr h = WindowFromPoint(p);
        if (h == IntPtr.Zero) return false;
        string cls = ClassOf(h);
        IntPtr root = GetAncestor(h, GA_ROOT);
        string rootCls = ClassOf(root);
        if (cls == "Progman" || cls == "WorkerW" || rootCls == "Progman" || rootCls == "WorkerW") return true;
        if (cls == "SysListView32") return !ListViewHasIconAt(h, p);
        if (cls == "SHELLDLL_DefView")
        {
            IntPtr listView = FindWindowEx(h, IntPtr.Zero, "SysListView32", null);
            return !ListViewHasIconAt(listView, p);
        }
        return false;
    }

    private static IntPtr DraggableWindowAt(POINT p)
    {
        IntPtr h = WindowFromPoint(p);
        if (h == IntPtr.Zero) return IntPtr.Zero;
        IntPtr root = GetAncestor(h, GA_ROOT);
        if (root == IntPtr.Zero) return IntPtr.Zero;
        string cls = ClassOf(root);
        if (cls == "Progman" || cls == "WorkerW" || cls == "Shell_TrayWnd" || cls == "Shell_SecondaryTrayWnd") return IntPtr.Zero;
        string title = TitleOf(root);
        if (title.StartsWith("AitherOS ") || title.StartsWith("Aither ")) return IntPtr.Zero;
        if ((GetWindowLong(root, GWL_EXSTYLE) & WS_EX_TOPMOST) != 0 && title.Length == 0) return IntPtr.Zero;
        return root;
    }

    private static void SetMode(int nextMode)
    {
        _mode = nextMode;
        if (_mode != 2) _horizScrollLock = false;
        Emit("{\"type\":\"hand\",\"gesture\":\"mode\",\"mode\":\"" + ModeName(_mode) + "\",\"enabled\":" + (_mode > 0 ? "true" : "false") + "}");
    }

    private static void CycleMode()
    {
        int next = (_mode == 1) ? 2 : (_mode == 2 ? 0 : 1);
        SetMode(next);
    }

    private static void ToggleHorizAxis()
    {
        _horizScrollLock = !_horizScrollLock;
        Emit("{\"type\":\"hand\",\"gesture\":\"scroll_axis\",\"axis\":\"" + (_horizScrollLock ? "horizontal" : "vertical") + "\"}");
    }

    private const ushort VK_D = 0x44;

    private static bool IsOnLastVirtualDesktop()
    {
        try
        {
            using (var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"))
            {
                if (key == null) return false;
                var ids = key.GetValue("VirtualDesktopIDs") as byte[];
                if (ids == null || ids.Length < 32) return true; // Only 1 virtual desktop exists
                var cur = key.GetValue("CurrentVirtualDesktop") as byte[];
                if (cur == null || cur.Length != 16) return false;
                int lastOff = ids.Length - 16;
                for (int i = 0; i < 16; i++)
                {
                    if (ids[lastOff + i] != cur[i]) return false;
                }
                return true;
            }
        }
        catch { return false; }
    }

    private static string Classify8WayDir(int dx, int dy)
    {
        double ang = Math.Atan2(dy, dx) * (180.0 / Math.PI); // -180..180; 0=right, 90=down, -90=up
        if (ang >= -22.5 && ang <= 22.5) return "right";
        if (ang > 22.5 && ang < 67.5) return "dr";
        if (ang >= 67.5 && ang <= 112.5) return "down";
        if (ang > 112.5 && ang < 157.5) return "dl";
        if (ang >= 157.5 || ang <= -157.5) return "left";
        if (ang > -157.5 && ang < -112.5) return "ul";
        if (ang >= -112.5 && ang <= -67.5) return "up";
        return "ur";
    }

    private static void FireThumbGesture(int fingers, bool sup, string dir)
    {
        string prefix = sup ? "super_" : "";
        string gest = prefix + fingers + "f_" + dir;
        bool handled = false;
        if (!sup && fingers == 3)
        {
            // Never auto-spawn new virtual desktops on swipe right (owner 2026-12-07: caused 8 stray desktops).
            if (dir == "right") { handled = true; EnqueueInput(() => { SendKeyCombo(VK_LWIN, VK_LCONTROL, VK_RIGHT); Emit("{\"type\":\"hand\",\"gesture\":\"desktop_switched\"}"); }); }
            else if (dir == "left") { handled = true; EnqueueInput(() => { SendKeyCombo(VK_LWIN, VK_LCONTROL, VK_LEFT); Emit("{\"type\":\"hand\",\"gesture\":\"desktop_switched\"}"); }); }
            else if (dir == "up") { handled = true; EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_UP)); }
            else if (dir == "down") { handled = true; EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_DOWN)); }
        }
        else if (sup && fingers == 3)
        {
            if (dir == "left") { handled = true; EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_LEFT)); }
            else if (dir == "right") { handled = true; EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_RIGHT)); }
            else if (dir == "down") { handled = true; EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_DOWN)); }
        }
        else if (!sup && fingers == 4)
        {
            // Win11 Build 26300 has no Win+Ctrl+Alt+Left/Right; snap 4f_ul/4f_ur natively and emit 4f_* cleanly for main.cjs.
            if (dir == "ul") { handled = true; EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_LEFT)); }
            else if (dir == "ur") { handled = true; EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_RIGHT)); }
        }
        Emit("{\"type\":\"hand\",\"gesture\":\"" + gest + "\"" + (handled ? ",\"handled\":true" : "") + "}");
    }

    // ------------------------------------------------------------------------
    // WH_KEYBOARD_LL: Super tap suppression/rebind + Super+Space + Alt+Space
    // ------------------------------------------------------------------------
    private static IntPtr KeyboardHookProc(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0)
        {
            var kb = (KBDLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(KBDLLHOOKSTRUCT));
            if (kb.dwExtraInfo == AITHER_EXTRA) return CallNextHookEx(IntPtr.Zero, nCode, wParam, lParam);

            int msg = wParam.ToInt32();
            bool isDown = (msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN);
            bool isUp = (msg == WM_KEYUP || msg == WM_SYSKEYUP);
            uint vk = kb.vkCode;
            bool shift = (GetAsyncKeyState(VK_SHIFT) & 0x8000) != 0;
            bool ctrl = (GetAsyncKeyState(VK_CTRL_I) & 0x8000) != 0;
            bool alt = (GetAsyncKeyState(VK_ALT_I) & 0x8000) != 0 || ((kb.flags & 0x20) != 0);

            if (vk == VK_LWIN_U || vk == VK_RWIN_U)
            {
                if (isDown)
                {
                    if (vk == VK_LWIN_U) { if (!_lwinDown) { _lwinDown = true; _winChorded = false; _winShiftAtDown = shift; } }
                    else { if (!_rwinDown) { _rwinDown = true; _winChorded = false; _winShiftAtDown = shift; } }
                }
                else if (isUp)
                {
                    bool wasDown = (vk == VK_LWIN_U) ? _lwinDown : _rwinDown;
                    if (vk == VK_LWIN_U) _lwinDown = false; else _rwinDown = false;
                    bool anyWin = _lwinDown || _rwinDown;
                    string sa = _superAction;
                    if (wasDown && !anyWin && !_winChorded && !_winShiftAtDown && !shift && !ctrl && !alt && sa != "windows")
                    {
                        SendMaskKeySync();
                        Emit("{\"type\":\"key\",\"combo\":\"super_tap\",\"action\":\"" + sa + "\"}");
                    }
                }
                return CallNextHookEx(IntPtr.Zero, nCode, wParam, lParam);
            }

            bool winHeld = _lwinDown || _rwinDown;
            if (vk == VK_SPACE)
            {
                if (isUp && _swallowSpaceUp) { _swallowSpaceUp = false; return (IntPtr)1; }
                if (isDown)
                {
                    if (winHeld && _superSpaceAction != "off")
                    {
                        _winChorded = true; _swallowSpaceUp = true; SendMaskKeySync();
                        Emit("{\"type\":\"key\",\"combo\":\"super_space\",\"action\":\"" + _superSpaceAction + "\"}");
                        return (IntPtr)1;
                    }
                    if (alt && !ctrl && !winHeld && _altSpaceAction != "off")
                    {
                        _swallowSpaceUp = true; SendMaskKeySync();
                        Emit("{\"type\":\"key\",\"combo\":\"alt_space\",\"action\":\"" + _altSpaceAction + "\"}");
                        return (IntPtr)1;
                    }
                }
            }
            if (vk == VK_Q_U)
            {
                if (isUp && _swallowQUp) { _swallowQUp = false; return (IntPtr)1; }
                if (isDown && winHeld && !shift && !ctrl && !alt)
                {
                    _winChorded = true; _swallowQUp = true; SendMaskKeySync();
                    EnqueueInput(() => SendKeyCombo(VK_MENU, VK_F4));
                    Emit("{\"type\":\"key\",\"combo\":\"super_q\",\"action\":\"close_window\"}");
                    return (IntPtr)1;
                }
            }
            if (vk == VK_S_U)
            {
                if (isUp && _swallowSUp) { _swallowSUp = false; return (IntPtr)1; }
                if (isDown && winHeld && !shift && !ctrl && !alt && _superSpaceAction != "off")
                {
                    _winChorded = true; _swallowSUp = true; SendMaskKeySync();
                    Emit("{\"type\":\"key\",\"combo\":\"super_s\",\"action\":\"" + _superSpaceAction + "\"}");
                    return (IntPtr)1;
                }
            }
            if (isDown && winHeld && vk != VK_MASK_NONE) _winChorded = true;
        }
        return CallNextHookEx(IntPtr.Zero, nCode, wParam, lParam);
    }

    // ------------------------------------------------------------------------
    // WH_MOUSE_LL: Thumb-anchored M4(3F) / M5(4F) + Middle(2F) + Super+Mouse
    // ------------------------------------------------------------------------
    private static IntPtr MouseHookProc(int nCode, IntPtr wParam, IntPtr lParam)
    {
        if (nCode >= 0)
        {
            var info = (MSLLHOOKSTRUCT)Marshal.PtrToStructure(lParam, typeof(MSLLHOOKSTRUCT));
            if (info.dwExtraInfo == AITHER_EXTRA) return CallNextHookEx(IntPtr.Zero, nCode, wParam, lParam);

            int msg = wParam.ToInt32();
            bool shift = (GetAsyncKeyState(VK_SHIFT) & 0x8000) != 0;
            bool winHeld = _lwinDown || _rwinDown;
            int mode = _mode;

            // --- M4 / M5: Always swallow DOWN to prevent leaked Back/Forward, replay cleanly on quick tap ---
            if (msg == WM_XBUTTONDOWN && !shift)
            {
                int btn = (int)((info.mouseData >> 16) & 0xFFFF);
                if (btn == 1)
                {
                    _x1Down = true;
                    _x1Swallowed = true;
                    _x1Fired = false;
                    _x1Start = info.pt;
                    _x1StartTick = Environment.TickCount;
                    _x1Super = winHeld;
                    if (_x2Down)
                    {
                        _m4m5Chorded = true;
                        _x1Fired = true;
                        _x2Fired = true;
                        CycleMode();
                        return (IntPtr)1;
                    }
                    if (_x1Super && mode > 0) { _winChorded = true; SendMaskKeySync(); }
                    return (IntPtr)1;
                }
                if (btn == 2)
                {
                    _x2Down = true;
                    _x2Swallowed = true;
                    _x2Fired = false;
                    _x2Start = info.pt;
                    _x2StartTick = Environment.TickCount;
                    _x2Super = winHeld;
                    if (_x1Down)
                    {
                        _m4m5Chorded = true;
                        _x1Fired = true;
                        _x2Fired = true;
                        CycleMode();
                        return (IntPtr)1;
                    }
                    if (_x2Super && mode > 0) { _winChorded = true; SendMaskKeySync(); }
                    return (IntPtr)1;
                }
            }
            if (msg == WM_XBUTTONUP)
            {
                int btn = (int)((info.mouseData >> 16) & 0xFFFF);
                if (btn == 1)
                {
                    _x1Down = false;
                    bool sw = _x1Swallowed; _x1Swallowed = false;
                    bool fired = _x1Fired || _m4m5Chorded;
                    if (!_x2Down) _m4m5Chorded = false;
                    if (sw)
                    {
                        if (!fired)
                        {
                            int dur = unchecked(Environment.TickCount - _x1StartTick);
                            int dist = Math.Abs(info.pt.X - _x1Start.X) + Math.Abs(info.pt.Y - _x1Start.Y);
                            if (mode > 0 && dur >= HOLD_MS && dist <= HOLD_MAX_MOVE)
                            {
                                FireThumbGesture(3, _x1Super, "hold");
                            }
                            else
                            {
                                // Clean quick tap -> replay native Browser Back
                                EnqueueInput(() => SendMouseClick(MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON1));
                            }
                        }
                        return (IntPtr)1;
                    }
                }
                if (btn == 2)
                {
                    _x2Down = false;
                    bool sw = _x2Swallowed; _x2Swallowed = false;
                    bool fired = _x2Fired || _m4m5Chorded;
                    if (!_x1Down) _m4m5Chorded = false;
                    if (sw)
                    {
                        if (!fired)
                        {
                            // Clean quick tap -> replay native Browser Forward
                            EnqueueInput(() => SendMouseClick(MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP, XBUTTON2));
                        }
                        return (IntPtr)1;
                    }
                }
            }

            // --- Left button: untouched except Super+LMB Move Window ---
            if (msg == WM_LBUTTONDOWN && mode > 0 && !shift && winHeld)
            {
                IntPtr hw = DraggableWindowAt(info.pt);
                if (hw != IntPtr.Zero)
                {
                    _winChorded = true; SendMaskKeySync();
                    bool wasZoomed = IsZoomed(hw);
                    if (wasZoomed) ShowWindow(hw, 9 /* SW_RESTORE */);
                    RECT wr;
                    if (GetWindowRect(hw, out wr))
                    {
                        if (wasZoomed)
                        {
                            int w = wr.R - wr.L;
                            int nx = info.pt.X - (w / 2);
                            int ny = Math.Max(0, info.pt.Y - 24);
                            wr.L = nx; wr.T = ny; wr.R = nx + w;
                        }
                        _superDragKind = 1; _superDragHwnd = hw; _superDragStartPt = info.pt; _superDragStartRect = wr;
                        _swallowLUp = true;
                        return (IntPtr)1;
                    }
                }
            }
            if (msg == WM_LBUTTONUP)
            {
                if (_superDragKind == 1) _superDragKind = 0;
                if (_swallowLUp) { _swallowLUp = false; return (IntPtr)1; }
            }

            // --- Right button: native everywhere (only Alt+Space opens Radial); Super+RMB Resize, Right+Wheel ---
            if (msg == WM_RBUTTONDOWN)
            {
                _rDown = true;
                _rWheelUsed = false;
                if (mode > 0 && !shift && winHeld)
                {
                    IntPtr hw = DraggableWindowAt(info.pt);
                    if (hw != IntPtr.Zero)
                    {
                        _winChorded = true; SendMaskKeySync();
                        if (IsZoomed(hw)) ShowWindow(hw, 9);
                        RECT wr;
                        if (GetWindowRect(hw, out wr))
                        {
                            _superDragKind = 2; _superDragHwnd = hw; _superDragStartPt = info.pt; _superDragStartRect = wr;
                            _swallowRUp = true;
                            return (IntPtr)1;
                        }
                    }
                }
            }
            if (msg == WM_RBUTTONUP)
            {
                _rDown = false;
                if (_superDragKind == 2) _superDragKind = 0;
                if (_swallowRUp || _rWheelUsed)
                {
                    _swallowRUp = false;
                    _rWheelUsed = false;
                    return (IntPtr)1;
                }
            }

            // --- Middle button: smooth 2D pan; quick tap = native Middle Click (or axis toggle in Touchpad) ---
            if (msg == WM_MBUTTONDOWN && mode > 0 && !shift)
            {
                _midPanMode = true; _midPanUsed = false;
                _midStart = info.pt; _midLast = info.pt; _midAccX = 0; _midAccY = 0;
                _swallowMUp = true;
                return (IntPtr)1;
            }
            if (msg == WM_MBUTTONUP)
            {
                if (_midPanMode)
                {
                    _midPanMode = false;
                    if (!_midPanUsed)
                    {
                        if (mode == 2) ToggleHorizAxis();
                        else EnqueueInput(() => SendMouseClick(MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP, 0));
                    }
                }
                if (_swallowMUp) { _swallowMUp = false; return (IntPtr)1; }
            }

            // --- Mouse Move: instant M4/M5 swipe fire, coalesced Super+Drag, Middle 2D pan ---
            if (msg == WM_MOUSEMOVE)
            {
                if (mode > 0 && _x1Down && !_m4m5Chorded)
                {
                    int dx = info.pt.X - _x1Start.X;
                    int dy = info.pt.Y - _x1Start.Y;
                    int adx = Math.Abs(dx);
                    int ady = Math.Abs(dy);
                    int nowTick = Environment.TickCount;
                    if (!_x1Fired)
                    {
                        // Require crisp 1.4x axis dominance so slight diagonal hand drift never misfires U/D vs L/R.
                        if (adx >= SWIPE_THRESHOLD && adx * 10 >= ady * 14)
                        {
                            _x1Fired = true;
                            _x1Start = info.pt;
                            _x1LastStepTick = nowTick;
                            FireThumbGesture(3, _x1Super, dx > 0 ? "right" : "left");
                        }
                        else if (ady >= SWIPE_THRESHOLD && ady * 10 >= adx * 14)
                        {
                            _x1Fired = true;
                            _x1Start = info.pt;
                            _x1LastStepTick = nowTick;
                            FireThumbGesture(3, _x1Super, dy < 0 ? "up" : "down");
                        }
                    }
                    else if (!_x1Super && adx >= DESKTOP_STEP_PX && adx * 10 >= ady * 16 && unchecked(nowTick - _x1LastStepTick) >= DESKTOP_STEP_COOLDOWN_MS)
                    {
                        // Allow smooth multi-desktop scrubbing while holding M4 without releasing between desktops.
                        _x1Start = info.pt;
                        _x1LastStepTick = nowTick;
                        FireThumbGesture(3, false, dx > 0 ? "right" : "left");
                    }
                }
                else if (mode > 0 && _x2Down && !_x2Fired && !_m4m5Chorded)
                {
                    int dx = info.pt.X - _x2Start.X;
                    int dy = info.pt.Y - _x2Start.Y;
                    long distSq = (long)dx * dx + (long)dy * dy;
                    if (distSq >= (long)SWIPE_THRESHOLD * SWIPE_THRESHOLD)
                    {
                        _x2Fired = true;
                        string dir = _x2Super
                            ? (Math.Abs(dx) >= Math.Abs(dy) ? (dx > 0 ? "right" : "left") : (dy < 0 ? "up" : "down"))
                            : Classify8WayDir(dx, dy);
                        FireThumbGesture(4, _x2Super, dir);
                    }
                }
                else if (_superDragKind > 0 && _superDragHwnd != IntPtr.Zero)
                {
                    int dx = info.pt.X - _superDragStartPt.X;
                    int dy = info.pt.Y - _superDragStartPt.Y;
                    lock (DragPosLock)
                    {
                        _pendingDragHwnd = _superDragHwnd;
                        _pendingDragKind = _superDragKind;
                        _pendingX = _superDragStartRect.L + dx;
                        _pendingY = _superDragStartRect.T + dy;
                        _pendingW = Math.Max(320, (_superDragStartRect.R - _superDragStartRect.L) + dx);
                        _pendingH = Math.Max(220, (_superDragStartRect.B - _superDragStartRect.T) + dy);
                    }
                    InputSignal.Set();
                }
                else if (_midPanMode && mode > 0)
                {
                    int dx = info.pt.X - _midLast.X;
                    int dy = info.pt.Y - _midLast.Y;
                    _midLast = info.pt;
                    _midAccX += dx; _midAccY += dy;
                    if (!_midPanUsed && (Math.Abs(info.pt.X - _midStart.X) >= PAN_DEADZONE || Math.Abs(info.pt.Y - _midStart.Y) >= PAN_DEADZONE))
                        _midPanUsed = true;
                    if (_midPanUsed)
                    {
                        if (Math.Abs(_midAccX) >= PAN_STEP_PX)
                        {
                            int ticks = _midAccX / PAN_STEP_PX; _midAccX -= ticks * PAN_STEP_PX;
                            int hd = ticks * 120; EnqueueInput(() => SendMouseWheel(true, hd));
                        }
                        if (Math.Abs(_midAccY) >= PAN_STEP_PX)
                        {
                            int ticks = _midAccY / PAN_STEP_PX; _midAccY -= ticks * PAN_STEP_PX;
                            int vd = -ticks * 120; EnqueueInput(() => SendMouseWheel(false, vd));
                        }
                    }
                }
            }

            // --- Wheel: M4+Wheel (Alt+Tab apps), M5+Wheel (Zoom / Volume), Super+Wheel (Desktops), Right+Wheel (Horiz) ---
            if (msg == WM_MOUSEWHEEL && mode > 0 && !shift)
            {
                int delta = (short)((info.mouseData >> 16) & 0xFFFF);
                if (delta != 0)
                {
                    if (_x1Down && !_m4m5Chorded)
                    {
                        _x1Fired = true;
                        if (_m4WheelMode == "hotbar")
                        {
                            int dir = delta > 0 ? 1 : -1;
                            Emit("{\"type\":\"gesture\",\"gesture\":\"3f_wheel\",\"delta\":" + dir + "}");
                        }
                        else
                        {
                            if (delta < 0) EnqueueInput(() => SendKeyCombo(VK_MENU, VK_TAB));
                            else EnqueueInput(() => SendKeyCombo(VK_MENU, VK_SHIFT_U, VK_TAB));
                        }
                        return (IntPtr)1;
                    }
                    if (_x2Down && !_m4m5Chorded)
                    {
                        _x2Fired = true;
                        if (_x2Super || winHeld)
                        {
                            ushort vk = delta > 0 ? VK_VOLUME_UP : VK_VOLUME_DOWN;
                            EnqueueInput(() => SendKeyCombo(vk));
                        }
                        else
                        {
                            int zd = delta; EnqueueInput(() => SendCtrlWheel(zd));
                        }
                        return (IntPtr)1;
                    }
                    if (winHeld)
                    {
                        _winChorded = true; SendMaskKeySync();
                        if (delta > 0) EnqueueInput(() => { SendKeyCombo(VK_LWIN, VK_LCONTROL, VK_LEFT); Emit("{\"type\":\"hand\",\"gesture\":\"desktop_switched\"}"); });
                        else EnqueueInput(() => { SendKeyCombo(VK_LWIN, VK_LCONTROL, VK_RIGHT); Emit("{\"type\":\"hand\",\"gesture\":\"desktop_switched\"}"); });
                        return (IntPtr)1;
                    }
                    if (_rDown)
                    {
                        _rWheelUsed = true;
                        int hd = -delta; EnqueueInput(() => SendMouseWheel(true, hd));
                        return (IntPtr)1;
                    }
                    if (_midPanMode)
                    {
                        _midPanUsed = true;
                        int hd = -delta; EnqueueInput(() => SendMouseWheel(true, hd));
                        return (IntPtr)1;
                    }
                    if (mode == 2 && _horizScrollLock)
                    {
                        int hd = -delta; EnqueueInput(() => SendMouseWheel(true, hd));
                        return (IntPtr)1;
                    }
                }
            }
        }
        return CallNextHookEx(IntPtr.Zero, nCode, wParam, lParam);
    }

    private static string StatsJson()
    {
        double avg, max; long rights, qualifying, calls;
        lock (StatsLock) { avg = _calls > 0 ? _totalMs / _calls : 0; max = _maxMs; rights = _rights; qualifying = _qualifying; calls = _calls; }
        double cpuMs = Process.GetCurrentProcess().TotalProcessorTime.TotalMilliseconds;
        return "{\"type\":\"stats\",\"rights\":" + rights + ",\"qualifying\":" + qualifying
            + ",\"calls\":" + calls + ",\"mode\":\"" + ModeName(_mode) + "\""
            + ",\"axis\":\"" + (_horizScrollLock ? "horizontal" : "vertical") + "\""
            + ",\"super\":\"" + _superAction + "\",\"super_space\":\"" + _superSpaceAction
            + "\",\"alt_space\":\"" + _altSpaceAction + "\",\"m4_wheel\":\"" + _m4WheelMode + "\""
            + ",\"avgMs\":" + avg.ToString("0.###", System.Globalization.CultureInfo.InvariantCulture)
            + ",\"maxMs\":" + max.ToString("0.###", System.Globalization.CultureInfo.InvariantCulture)
            + ",\"cpuMs\":" + cpuMs.ToString("0", System.Globalization.CultureInfo.InvariantCulture) + "}";
    }

    private static void StdinLoop(uint threadId)
    {
        try
        {
            string line;
            while ((line = Console.In.ReadLine()) != null)
            {
                string what = line.Trim().ToLowerInvariant();
                if (what == "stats") Emit(StatsJson());
                else if (what == "mode browse" || what == "hand on") SetMode(1);
                else if (what == "mode touchpad") SetMode(2);
                else if (what == "mode off" || what == "hand off") SetMode(0);
                else if (what == "mode cycle") CycleMode();
                else if (what == "axis toggle") ToggleHorizAxis();
                else if (what.StartsWith("super ")) { string v = what.Substring(6).Trim(); if (v == "palette" || v == "radial" || v == "disabled" || v == "windows") _superAction = v; }
                else if (what.StartsWith("super_space ")) { string v = what.Substring(12).Trim(); if (v == "palette" || v == "radial" || v == "off") _superSpaceAction = v; }
                else if (what.StartsWith("alt_space ")) { string v = what.Substring(10).Trim(); if (v == "radial" || v == "palette" || v == "off") _altSpaceAction = v; }
                else if (what.StartsWith("m4_wheel ")) { string v = what.Substring(9).Trim(); if (v == "hotbar" || v == "alt_tab") _m4WheelMode = v; }
                else if (what.StartsWith("snap_window "))
                {
                    string v = what.Substring(12).Trim();
                    if (v == "left") EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_LEFT));
                    else if (v == "right") EnqueueInput(() => SendKeyCombo(VK_LWIN, VK_RIGHT));
                }
                else if (what.StartsWith("probe "))
                {
                    string[] parts = what.Split(' '); int px, py;
                    if (parts.Length >= 3 && int.TryParse(parts[1], out px) && int.TryParse(parts[2], out py))
                    {
                        var pt = new POINT(); pt.X = px; pt.Y = py;
                        IntPtr h = WindowFromPoint(pt); string cls = ClassOf(h);
                        Emit("{\"type\":\"probe\",\"x\":" + px + ",\"y\":" + py + ",\"class\":\"" + cls.Replace("\"", "'") + "\",\"empty\":" + (IsEmptyDesktop(pt) ? "true" : "false") + "}");
                    }
                    else Emit("{\"type\":\"error\",\"error\":\"probe needs x y\"}");
                }
                else if (what.StartsWith("switch_desktop "))
                {
                    int delta;
                    if (int.TryParse(what.Substring(15).Trim(), out delta) && delta != 0)
                    {
                        int steps = Math.Min(12, Math.Abs(delta));
                        ushort arrow = delta > 0 ? VK_RIGHT : VK_LEFT;
                        EnqueueInput(() =>
                        {
                            for (int i = 0; i < steps; i++)
                            {
                                SendKeyCombo(VK_LWIN, VK_LCONTROL, arrow);
                                if (i + 1 < steps) Thread.Sleep(135);
                            }
                            Emit("{\"type\":\"hand\",\"gesture\":\"desktop_switched\"}");
                        });
                    }
                }
                else if (what == "new_desktop")
                {
                    EnqueueInput(() =>
                    {
                        SendKeyCombo(VK_LWIN, VK_LCONTROL, VK_D);
                        Emit("{\"type\":\"hand\",\"gesture\":\"desktop_switched\"}");
                    });
                }
                else if (what == "quit") { PostThreadMessage(threadId, 0x0012, IntPtr.Zero, IntPtr.Zero); return; }
            }
        }
        catch { }
    }

    private static int Main()
    {
        try
        {
            try { if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetProcessDPIAware(); } catch { try { SetProcessDPIAware(); } catch { } }
            var writer = new Thread(WriterLoop); writer.IsBackground = true; writer.Start();
            var inputWorker = new Thread(InputWorkerLoop); inputWorker.IsBackground = true; inputWorker.Start();
            _mouseProc = MouseHookProc;
            _kbdProc = KeyboardHookProc;
            IntPtr mHook = SetWindowsHookEx(WH_MOUSE_LL, _mouseProc, IntPtr.Zero, 0);
            if (mHook == IntPtr.Zero) { Emit("{\"type\":\"error\",\"error\":\"the mouse hook was refused\"}"); FlushQueue(); return 2; }
            IntPtr kHook = SetWindowsHookEx(WH_KEYBOARD_LL, _kbdProc, IntPtr.Zero, 0);
            uint mainThread = GetCurrentThreadId();
            var reader = new Thread(delegate() { StdinLoop(mainThread); }); reader.IsBackground = true; reader.Start();
            Emit("{\"type\":\"ready\",\"mode\":\"browse\",\"keyboard\":" + (kHook != IntPtr.Zero ? "true" : "false") + "}");
            MSG msg;
            while (GetMessage(out msg, IntPtr.Zero, 0, 0) > 0) { TranslateMessage(ref msg); DispatchMessage(ref msg); }
            if (kHook != IntPtr.Zero) UnhookWindowsHookEx(kHook);
            UnhookWindowsHookEx(mHook);
            FlushQueue();
            return 0;
        }
        catch (Exception error)
        {
            Emit("{\"type\":\"error\",\"error\":\"" + error.Message.Replace("\\", "/").Replace("\"", "'") + "\"}");
            FlushQueue();
            return 1;
        }
    }
}
