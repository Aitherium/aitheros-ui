"use strict";

/**
 * system-audio.cjs -- Windows speaker + microphone control for the Desk.
 *
 * Owner, 2026-11-02: "hot keys and better way to control audio / system speaker
 * and mic settings in awdesk". Windows has no supported command-line for "set the
 * default output device" or "read the current mute flag", so this module speaks
 * Core Audio directly:
 *
 *   IMMDeviceEnumerator  enumerate active render/capture endpoints, the default one
 *   IPropertyStore       PKEY_Device_FriendlyName -> the name Windows shows
 *   IAudioEndpointVolume master volume (scalar 0..1) + mute, read and written
 *   IPolicyConfig        SetDefaultEndpoint -- the only way to move the Windows default
 *
 * The COM declarations are one resident PowerShell: PowerShell compiles the C#
 * with Add-Type once (~1 s) and then answers a line protocol on stdin/stdout
 * (the warm-GDI-grabber pattern in snip-window.cjs). One warm helper serves every
 * press; a dead helper is restarted by the next request, never by a timer.
 *
 * Protocol -- one request per line, one JSON reply per line, replies in order:
 *   ping                    -> {"ok":true}
 *   state                   -> {"ok":true,"render":EP,"capture":EP}
 *   list                    -> {"ok":true,"render":[D...],"capture":[D...]}
 *   set-volume <f> <pct>    pct is "0".."100" or a signed delta "+5"/"-5"
 *   set-mute <f> <0|1>
 *   toggle-mute <f>
 *   set-default <f> <deviceId>
 *   EP = {"id","name","volume":0..100,"muted":bool}   D = {"id","name","default":bool}
 *   f  = "render" (speakers) | "capture" (microphone)
 *
 * Nothing here shows UI or knows about hotkeys; audio-control.cjs owns that.
 * The pure helpers below are exported for node --test without PowerShell.
 */

const os = require("node:os");
const fs = require("node:fs");
const path = require("node:path");
const { spawn, execFile } = require("node:child_process");

/** One request's ceiling. The FIRST request also pays Add-Type's compile. */
const REQUEST_TIMEOUT_MS = 9000;
/** Volume step for the hotkeys and the flyout's +/- buttons. */
const VOLUME_STEP = 5;

const CSHARP = String.raw`
using System;
using System.Text;
using System.Runtime.InteropServices;

public static class AitherAudio
{
    const int CLSCTX_ALL = 23;
    const int STGM_READ = 0;
    const int DEVICE_STATE_ACTIVE = 1;

    enum EDataFlow { eRender = 0, eCapture = 1, eAll = 2 }
    enum ERole { eConsole = 0, eMultimedia = 1, eCommunications = 2 }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator
    {
        int EnumAudioEndpoints(EDataFlow dataFlow, int stateMask, out IMMDeviceCollection devices);
        int GetDefaultAudioEndpoint(EDataFlow dataFlow, ERole role, out IMMDevice device);
        int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string id, out IMMDevice device);
        int RegisterEndpointNotificationCallback(IntPtr client);
        int UnregisterEndpointNotificationCallback(IntPtr client);
    }

    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceCollection
    {
        int GetCount(out uint count);
        int Item(uint index, out IMMDevice device);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice
    {
        int Activate(ref Guid iid, int dwClsCtx, IntPtr pActivationParams,
                     [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
        int OpenPropertyStore(int stgmAccess, out IPropertyStore properties);
        int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
        int GetState(out int state);
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore
    {
        int GetCount(out uint count);
        int GetAt(uint index, out PROPERTYKEY key);
        int GetValue(ref PROPERTYKEY key, out PROPVARIANT value);
        int SetValue(ref PROPERTYKEY key, ref PROPVARIANT value);
        int Commit();
    }

    [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioEndpointVolume
    {
        int RegisterControlChangeNotify(IntPtr pNotify);
        int UnregisterControlChangeNotify(IntPtr pNotify);
        int GetChannelCount(out uint count);
        int SetMasterVolumeLevel(float level, ref Guid ctx);
        int SetMasterVolumeLevelScalar(float level, ref Guid ctx);
        int GetMasterVolumeLevel(out float level);
        int GetMasterVolumeLevelScalar(out float level);
        int SetChannelVolumeLevel(uint channel, float level, ref Guid ctx);
        int SetChannelVolumeLevelScalar(uint channel, float level, ref Guid ctx);
        int GetChannelVolumeLevel(uint channel, out float level);
        int GetChannelVolumeLevelScalar(uint channel, out float level);
        int SetMute(int mute, ref Guid ctx);
        int GetMute(out int mute);
        int GetVolumeStepInfo(out uint step, out uint stepCount);
        int VolumeStepUp(ref Guid ctx);
        int VolumeStepDown(ref Guid ctx);
        int QueryHardwareSupport(out uint mask);
        int GetVolumeRange(out float min, out float max, out float inc);
    }

    // The render endpoint's own peak meter: how loud the speakers are right NOW.
    // The voice gate reads it to tell "the owner spoke" from "the PC played this".
    [ComImport, Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioMeterInformation
    {
        int GetPeakValue(out float peak);
        int GetMeteringChannelCount(out uint count);
        int GetChannelsPeakValues(uint channelCount, [Out, MarshalAs(UnmanagedType.LPArray)] float[] peaks);
        int QueryHardwareSupport(out uint mask);
    }

    // Undocumented since Vista and still present on Windows 11: it is what the
    // Sound control panel itself calls when a device is set as default.
    [ComImport, Guid("F8679F50-850A-41CF-9C72-430F290290C8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPolicyConfig
    {
        int GetMixFormat([MarshalAs(UnmanagedType.LPWStr)] string name, out IntPtr ppFormat);
        int GetDeviceFormat([MarshalAs(UnmanagedType.LPWStr)] string name, int bDefault, out IntPtr ppFormat);
        int ResetDeviceFormat([MarshalAs(UnmanagedType.LPWStr)] string name);
        int SetDeviceFormat([MarshalAs(UnmanagedType.LPWStr)] string name, IntPtr endpointFormat, IntPtr mixFormat);
        int GetProcessingPeriod([MarshalAs(UnmanagedType.LPWStr)] string name, int bDefault, out long defPeriod, out long minPeriod);
        int SetProcessingPeriod([MarshalAs(UnmanagedType.LPWStr)] string name, ref long period);
        int GetShareMode([MarshalAs(UnmanagedType.LPWStr)] string name, out int mode);
        int SetShareMode([MarshalAs(UnmanagedType.LPWStr)] string name, ref int mode);
        int GetPropertyValue([MarshalAs(UnmanagedType.LPWStr)] string name, int bFxStore, ref PROPERTYKEY key, out PROPVARIANT pv);
        int SetPropertyValue([MarshalAs(UnmanagedType.LPWStr)] string name, int bFxStore, ref PROPERTYKEY key, ref PROPVARIANT pv);
        int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string name, ERole role);
        int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string name, int bVisible);
    }

    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    class MMDeviceEnumeratorComObject { }

    [ComImport, Guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")]
    class CPolicyConfigClient { }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PROPERTYKEY { public Guid fmtid; public int pid; }

    // 24 bytes on x64 (8-byte header + the 16-byte union); the size matters,
    // because PropVariantClear writes the whole thing.
    [StructLayout(LayoutKind.Sequential)]
    struct PROPVARIANT { public short vt; public short r1; public short r2; public short r3; public IntPtr p1; public IntPtr p2; }

    [DllImport("ole32.dll")]
    static extern int PropVariantClear(ref PROPVARIANT pvar);

    static readonly Guid PKEY_FRIENDLY_NAME_FMTID = new Guid("a45c254e-df1c-4efd-8020-67d146a850e0");
    const int PKEY_FRIENDLY_NAME_PID = 14;
    const short VT_LPWSTR = 31;

    static void Check(int hr, string what) { if (hr != 0) throw new COMException(what, hr); }

    static IMMDeviceEnumerator Enumerator() { return (IMMDeviceEnumerator)new MMDeviceEnumeratorComObject(); }

    static IMMDevice DefaultDevice(EDataFlow flow)
    {
        IMMDevice dev;
        int hr = Enumerator().GetDefaultAudioEndpoint(flow, ERole.eMultimedia, out dev);
        if (hr != 0) return null;
        return dev;
    }

    static string DeviceId(IMMDevice dev)
    {
        string id;
        Check(dev.GetId(out id), "GetId");
        return id;
    }

    static string DeviceName(IMMDevice dev)
    {
        try
        {
            IPropertyStore store;
            if (dev.OpenPropertyStore(STGM_READ, out store) != 0) return null;
            PROPERTYKEY key = new PROPERTYKEY();
            key.fmtid = PKEY_FRIENDLY_NAME_FMTID;
            key.pid = PKEY_FRIENDLY_NAME_PID;
            PROPVARIANT pv = new PROPVARIANT();
            if (store.GetValue(ref key, out pv) != 0) return null;
            try
            {
                if (pv.vt == VT_LPWSTR && pv.p1 != IntPtr.Zero) return Marshal.PtrToStringUni(pv.p1);
            }
            finally { PropVariantClear(ref pv); }
        }
        catch { }
        return null;
    }

    static IAudioEndpointVolume Volume(IMMDevice dev)
    {
        Guid iid = typeof(IAudioEndpointVolume).GUID;
        object o;
        Check(dev.Activate(ref iid, CLSCTX_ALL, IntPtr.Zero, out o), "Activate(IAudioEndpointVolume)");
        return (IAudioEndpointVolume)o;
    }

    // 0..1 peak on the default endpoint. A device that exposes no meter (some
    // virtual sinks) reports 0 rather than failing the voice path.
    static float Peak(EDataFlow flow)
    {
        try
        {
            IMMDevice dev = DefaultDevice(flow);
            if (dev == null) return 0f;
            Guid iid = typeof(IAudioMeterInformation).GUID;
            object o;
            if (dev.Activate(ref iid, CLSCTX_ALL, IntPtr.Zero, out o) != 0) return 0f;
            float peak;
            if (((IAudioMeterInformation)o).GetPeakValue(out peak) != 0) return 0f;
            if (peak < 0f) return 0f;
            return peak > 1f ? 1f : peak;
        }
        catch { return 0f; }
    }

    static EDataFlow Flow(string flow)
    {
        string f = (flow == null ? "" : flow.ToLowerInvariant());
        if (f == "capture" || f == "input" || f == "mic") return EDataFlow.eCapture;
        return EDataFlow.eRender;
    }

    static string EndpointJson(EDataFlow flow)
    {
        IMMDevice dev;
        try { dev = DefaultDevice(flow); } catch { dev = null; }
        if (dev == null) return "null";
        string id = DeviceId(dev);
        string name = DeviceName(dev);
        // One endpoint that does not expose IAudioEndpointVolume (some HDMI/DP
        // sinks and virtual capture devices) must not fail the whole state: fall
        // back to 0 % / unmuted for THIS endpoint, so the other flow, the device
        // list and the tray labels keep working.
        int volume = 0;
        int muted = 0;
        try
        {
            IAudioEndpointVolume vol = Volume(dev);
            try { float scalar; if (vol.GetMasterVolumeLevelScalar(out scalar) == 0) volume = Convert.ToInt32(Math.Round(scalar * 100.0)); } catch { }
            try { int m; if (vol.GetMute(out m) == 0) muted = m; } catch { }
        }
        catch { }
        StringBuilder sb = new StringBuilder();
        sb.Append("{\"id\":").Append(Q(id));
        sb.Append(",\"name\":").Append(Q(name == null ? "Unknown device" : name));
        sb.Append(",\"volume\":").Append(volume);
        sb.Append(",\"muted\":").Append(muted != 0 ? "true" : "false");
        sb.Append("}");
        return sb.ToString();
    }

    static string ListEndpointJson(EDataFlow flow)
    {
        IMMDeviceCollection coll;
        Check(Enumerator().EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE, out coll), "EnumAudioEndpoints");
        uint n;
        Check(coll.GetCount(out n), "GetCount");
        string defId = null;
        try { IMMDevice def = DefaultDevice(flow); if (def != null) defId = DeviceId(def); } catch { }
        StringBuilder sb = new StringBuilder("[");
        for (uint i = 0; i < n; i++)
        {
            IMMDevice d;
            Check(coll.Item(i, out d), "Item");
            string id = DeviceId(d);
            string name = DeviceName(d);
            if (i > 0) sb.Append(",");
            sb.Append("{\"id\":").Append(Q(id));
            sb.Append(",\"name\":").Append(Q(name == null ? "Unknown device" : name));
            sb.Append(",\"default\":").Append(id == defId ? "true" : "false");
            sb.Append("}");
        }
        sb.Append("]");
        return sb.ToString();
    }

    static void SetVolume(EDataFlow flow, string spec)
    {
        IMMDevice dev = DefaultDevice(flow);
        if (dev == null) throw new InvalidOperationException("no default " + (flow == EDataFlow.eCapture ? "microphone" : "speaker") + " is selected");
        IAudioEndpointVolume vol = Volume(dev);
        float current;
        Check(vol.GetMasterVolumeLevelScalar(out current), "read volume");
        double target;
        if (spec != null && (spec.StartsWith("+") || spec.StartsWith("-")))
        {
            double delta = double.Parse(spec, System.Globalization.CultureInfo.InvariantCulture);
            target = current * 100.0 + delta;
        }
        else
        {
            target = double.Parse(spec, System.Globalization.CultureInfo.InvariantCulture);
        }
        target = Math.Max(0.0, Math.Min(100.0, Math.Round(target)));
        Guid ctx = Guid.Empty;
        Check(vol.SetMasterVolumeLevelScalar((float)(target / 100.0), ref ctx), "SetMasterVolumeLevelScalar");
    }

    static void SetMuted(EDataFlow flow, bool muted)
    {
        IMMDevice dev = DefaultDevice(flow);
        if (dev == null) throw new InvalidOperationException("no default device is selected");
        Guid ctx = Guid.Empty;
        Check(Volume(dev).SetMute(muted ? 1 : 0, ref ctx), "SetMute");
    }

    static void ToggleMute(EDataFlow flow)
    {
        IMMDevice dev = DefaultDevice(flow);
        if (dev == null) throw new InvalidOperationException("no default device is selected");
        IAudioEndpointVolume vol = Volume(dev);
        int muted;
        Check(vol.GetMute(out muted), "GetMute");
        Guid ctx = Guid.Empty;
        Check(vol.SetMute(muted == 0 ? 1 : 0, ref ctx), "SetMute");
    }

    static void SetDefault(EDataFlow flow, string id)
    {
        if (String.IsNullOrEmpty(id)) throw new ArgumentException("no device id");
        IPolicyConfig policy = (IPolicyConfig)new CPolicyConfigClient();
        ERole[] roles = new ERole[] { ERole.eConsole, ERole.eMultimedia, ERole.eCommunications };
        foreach (ERole role in roles) Check(policy.SetDefaultEndpoint(id, role), "SetDefaultEndpoint");
    }

    static string StateJson()
    {
        return "{\"ok\":true,\"render\":" + EndpointJson(EDataFlow.eRender) + ",\"capture\":" + EndpointJson(EDataFlow.eCapture) + "}";
    }

    public static string Handle(string line)
    {
        string[] p = (line == null ? "" : line.Trim()).Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
        string cmd = p.Length > 0 ? p[0].ToLowerInvariant() : "";
        try
        {
            switch (cmd)
            {
                case "ping": return "{\"ok\":true}";
                case "state": return StateJson();
                case "list": return "{\"ok\":true,\"render\":" + ListEndpointJson(EDataFlow.eRender) + ",\"capture\":" + ListEndpointJson(EDataFlow.eCapture) + "}";
                case "peak": return "{\"ok\":true,\"peak\":" + Peak(Flow(p.Length > 1 ? p[1] : "render")).ToString("0.0000", System.Globalization.CultureInfo.InvariantCulture) + "}";
                case "set-volume": SetVolume(Flow(p.Length > 1 ? p[1] : "render"), p.Length > 2 ? p[2] : "0"); return StateJson();
                case "set-mute":
                {
                    string v = p.Length > 2 ? p[2].ToLowerInvariant() : "1";
                    SetMuted(Flow(p.Length > 1 ? p[1] : "render"), v == "1" || v == "true");
                    return StateJson();
                }
                case "toggle-mute": ToggleMute(Flow(p.Length > 1 ? p[1] : "render")); return StateJson();
                case "set-default": SetDefault(Flow(p.Length > 1 ? p[1] : "render"), p.Length > 2 ? p[2] : null); return StateJson();
                default: return "{\"ok\":false,\"error\":\"unknown command: " + Q(cmd).Trim('"') + "\"}";
            }
        }
        catch (Exception ex)
        {
            return "{\"ok\":false,\"error\":" + Q(ex.Message) + "}";
        }
    }

    static string Q(string s)
    {
        if (s == null) return "null";
        StringBuilder sb = new StringBuilder("\"");
        foreach (char c in s)
        {
            switch (c)
            {
                case '"': sb.Append("\\\""); break;
                case '\\': sb.Append("\\\\"); break;
                case '\n': sb.Append("\\n"); break;
                case '\r': sb.Append("\\r"); break;
                case '\t': sb.Append("\\t"); break;
                default:
                    if (c < 32) sb.Append("\\u").Append(((int)c).ToString("x4"));
                    else sb.Append(c);
                    break;
            }
        }
        sb.Append("\"");
        return sb.ToString();
    }
}
`;

/**
 * The resident PowerShell. `@' ... '@` is a literal here-string, so the C# is
 * handed over byte for byte -- no $ expansion. The terminator must start at
 * column 0; that is why this is assembled line by line.
 */
function buildHelperScript() {
  return [
    "$ErrorActionPreference = 'Stop'",
    "Add-Type -TypeDefinition @'",
    CSHARP.replace(/^\n/, "").replace(/\n$/, ""),
    "'@",
    "[Console]::Out.WriteLine('ready')",
    "[Console]::Out.Flush()",
    "while ($null -ne ($line = [Console]::In.ReadLine())) {",
    "  if ($line.Trim().Length -eq 0) { continue }",
    "  try { $out = [AitherAudio]::Handle($line) }",
    "  catch { $out = '{\"ok\":false,\"error\":\"helper failed\"}' }",
    "  [Console]::Out.WriteLine($out)",
    "  [Console]::Out.Flush()",
    "}",
    "",
  ].join("\n");
}

// ---------------------------------------------------------------- pure helpers

/** Clamp any number to an integer percent 0..100; NaN/undefined become 0. */
function clampPercent(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(100, Math.round(n)));
}

/** Every endpoint shape this module emits, normalized (never trusts the wire). */
function normalizeEndpoint(raw) {
  if (!raw || typeof raw !== "object") return null;
  return {
    id: String(raw.id || ""),
    name: String(raw.name || "Unknown device"),
    volume: clampPercent(raw.volume),
    muted: Boolean(raw.muted),
  };
}

/** `state` / any mutation reply -> {ok, render, capture, error?}. */
function normalizeState(raw) {
  if (!raw || typeof raw !== "object" || raw.ok === false) {
    return { ok: false, render: null, capture: null, error: String((raw && raw.error) || "the Windows audio helper did not answer") };
  }
  return { ok: true, render: normalizeEndpoint(raw.render), capture: normalizeEndpoint(raw.capture) };
}

/** `list` reply -> {ok, render:[{id,name,default}], capture:[...]}. */
function normalizeList(raw) {
  const devices = (rows) => (Array.isArray(rows) ? rows : [])
    .filter((row) => row && typeof row === "object")
    .map((row) => ({ id: String(row.id || ""), name: String(row.name || "Unknown device"), default: Boolean(row.default) }));
  if (!raw || typeof raw !== "object" || raw.ok === false) {
    return { ok: false, render: [], capture: [], error: String((raw && raw.error) || "the Windows audio helper did not answer") };
  }
  return { ok: true, render: devices(raw.render), capture: devices(raw.capture) };
}

/** One reply line -> the parsed object; a malformed line is a visible failure. */
function parseReply(line) {
  const text = String(line == null ? "" : line).trim();
  if (!text) return { ok: false, error: "the Windows audio helper sent an empty reply" };
  try {
    const value = JSON.parse(text);
    if (!value || typeof value !== "object" || Array.isArray(value)) {
      return { ok: false, error: "the Windows audio helper sent a non-object reply" };
    }
    return value;
  } catch {
    return { ok: false, error: `unreadable reply from the Windows audio helper: ${text.slice(0, 120)}` };
  }
}

/** "render" | "capture" for anything a caller might pass; speakers by default. */
function flowFor(kind) {
  const value = String(kind || "").toLowerCase();
  return value === "capture" || value === "input" || value === "mic" ? "capture" : "render";
}

/**
 * The on-screen display's model (audio-osd.html renders it). Kept pure so the
 * wording -- which is the only thing a 1.2 s toast has room for -- is testable.
 */
function osdModel({ flow = "render", endpoint = null, error = "" } = {}) {
  const render = flowFor(flow) === "render";
  const subject = render ? "Speakers" : "Microphone";
  if (error || !endpoint) {
    return {
      kind: render ? "speaker" : "mic", icon: render ? "volume-off" : "mic-off",
      title: subject, value: "Unavailable", percent: 0, muted: false,
      note: String(error || "No default device"),
    };
  }
  return {
    kind: render ? "speaker" : "mic",
    icon: endpoint.muted ? (render ? "volume-off" : "mic-off") : (render ? "volume" : "mic"),
    title: subject,
    value: endpoint.muted ? "Muted" : `${endpoint.volume}%`,
    percent: endpoint.volume,
    muted: Boolean(endpoint.muted),
    note: endpoint.name,
  };
}

// --------------------------------------------------------------- the resident helper

let helper = null; // { child, ready:Promise<boolean>, waiters:[], chain:Promise }
let scriptSerial = 0;

/**
 * A NEW file per helper spawn. The old shared per-pid name let a dead helper's
 * exit handler delete the script the replacement was launched with; a unique
 * name means each dead() only ever unlinks its own file.
 */
function scriptFile() {
  scriptSerial += 1;
  return path.join(os.tmpdir(), `aither-system-audio-${process.pid}-${scriptSerial}.ps1`);
}

/** Spawn the warm helper (idempotent). Returns null when Windows is not available. */
function startHelper() {
  if (process.platform !== "win32") return null;
  if (helper) return helper;
  const file = scriptFile();
  try { fs.writeFileSync(file, buildHelperScript(), "utf8"); } catch { return null; }
  const child = spawn("powershell.exe",
    ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", file],
    { windowsHide: true, stdio: ["pipe", "pipe", "ignore"] });
  const g = { child, waiters: [], chain: Promise.resolve(), ready: null };
  let buf = "";
  let onReady;
  g.ready = new Promise((resolve) => { onReady = resolve; });
  child.stdout.setEncoding("utf8");
  child.stdout.on("data", (chunk) => {
    buf += chunk;
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i).trim();
      buf = buf.slice(i + 1);
      if (line === "ready") onReady(true);
      else if (g.waiters.length) g.waiters.shift()(line);
    }
  });
  const dead = (reason) => {
    onReady(false);
    for (const w of g.waiters.splice(0)) w(`__dead__ ${reason}`);
    if (helper === g) helper = null;
    try { fs.unlinkSync(file); } catch { /* temp file already gone */ }
  };
  for (const stream of [child.stdin, child.stdout]) {
    if (stream && typeof stream.on === "function") {
      stream.on("error", (error) => dead(String((error && error.message) || error || "pipe error")));
    }
  }
  child.on("error", (error) => dead(String((error && error.message) || error)));
  child.on("exit", (code) => dead(`helper exited (${code})`));
  helper = g;
  return g;
}

/** Stop the helper; the next request starts a fresh one. */
function stopHelper() {
  const g = helper;
  helper = null;
  if (g) {
    try { g.child.kill(); } catch { /* already gone */ }
  }
}

/** Never let a stale request's timer kill the replacement helper. */
function stopHelperIfCurrent(g) {
  if (helper === g) stopHelper();
}

/**
 * `g.ready` bounded. Add-Type can hang (antivirus scan, a wedged powershell.exe,
 * an ExecutionPolicy prompt); without this the first hotkey hung forever and
 * every later request queued behind it.
 */
function readyWithin(g, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    let timer = null;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      resolve(value);
    };
    timer = setTimeout(() => finish("timeout"), timeoutMs);
    if (timer && typeof timer.unref === "function") timer.unref();
    Promise.resolve(g.ready).then(
      (ready) => finish(ready === true),
      () => finish(false),
    );
  });
}

// ------------------------------------------------- cross-OS Linux / macOS backends

function execCmd(bin, args, { timeoutMs = 2500, execFileImpl = execFile } = {}) {
  return new Promise((resolve) => {
    try {
      execFileImpl(bin, args, { timeout: timeoutMs, windowsHide: true, maxBuffer: 4 * 1024 * 1024 }, (error, stdout, stderr) => {
        if (error) {
          const msg = String(stderr || error.message || error).trim().split(/\r?\n/)[0].slice(0, 180);
          return resolve({ ok: false, stdout: String(stdout || ""), error: msg || `${bin} failed` });
        }
        resolve({ ok: true, stdout: String(stdout || ""), error: "" });
      });
    } catch (error) {
      resolve({ ok: false, stdout: "", error: String((error && error.message) || error).slice(0, 180) });
    }
  });
}

/** Parse `wpctl get-volume @DEFAULT_AUDIO_...` output into { volume: 0..100, muted }. */
function parseWpctlVolume(raw) {
  const txt = String(raw || "");
  const m = txt.match(/Volume:\s*([0-9]+(?:\.[0-9]+)?)/i);
  if (!m) return null;
  return {
    volume: clampPercent(Number(m[1]) * 100),
    muted: /\[MUTED\]/i.test(txt),
  };
}

/** Parse `pw-dump` JSON into { render:[{id,name,default}], capture:[{id,name,default}] }. */
function parsePwDumpDevices(raw) {
  let items;
  try {
    items = JSON.parse(String(raw || "[]"));
  } catch {
    return { render: [], capture: [] };
  }
  if (!Array.isArray(items)) return { render: [], capture: [] };
  let defSink = "";
  let defSource = "";
  let cfgSink = "";
  let cfgSource = "";
  for (const obj of items) {
    if (!obj || typeof obj !== "object" || obj.type !== "PipeWire:Interface:Metadata") continue;
    const props = obj.props || {};
    if (props["metadata.name"] && String(props["metadata.name"]) !== "default") continue;
    for (const entry of (Array.isArray(obj.metadata) ? obj.metadata : [])) {
      if (!entry || typeof entry !== "object") continue;
      let val = entry.value;
      if (typeof val === "string") {
        try { val = JSON.parse(val); } catch { val = { name: val }; }
      }
      const name = val && typeof val === "object" ? String(val.name || "") : "";
      if (!name) continue;
      if (entry.key === "default.audio.sink") defSink = name;
      else if (entry.key === "default.audio.source") defSource = name;
      else if (entry.key === "default.configured.audio.sink") cfgSink = name;
      else if (entry.key === "default.configured.audio.source") cfgSource = name;
    }
  }
  const targetSink = defSink || cfgSink;
  const targetSource = defSource || cfgSource;
  const render = [];
  const capture = [];
  for (const obj of items) {
    if (!obj || typeof obj !== "object" || obj.type !== "PipeWire:Interface:Node") continue;
    const props = (obj.info && obj.info.props) || {};
    const mc = String(props["media.class"] || "");
    const id = String(obj.id || "");
    const nodeName = String(props["node.name"] || "");
    const name = String(props["node.description"] || props["node.nick"] || nodeName || `Node ${id}`);
    if (mc === "Audio/Sink") {
      render.push({ id, name, default: Boolean(targetSink && nodeName === targetSink) });
    } else if (mc === "Audio/Source") {
      capture.push({ id, name, default: Boolean(targetSource && nodeName === targetSource) });
    }
  }
  return { render, capture };
}

/** Parse macOS `osascript -e "get volume settings"` into { render, capture }. */
function parseMacVolumeSettings(raw) {
  const txt = String(raw || "");
  const outM = txt.match(/output volume:(\d+)/i);
  const inM = txt.match(/input volume:(\d+)/i);
  const mutM = txt.match(/output muted:(true|false)/i);
  if (!outM && !inM) return null;
  const inVol = inM ? clampPercent(Number(inM[1])) : 0;
  return {
    render: outM ? { id: "default-output", name: "System Output", volume: clampPercent(Number(outM[1])), muted: Boolean(mutM && mutM[1].toLowerCase() === "true") } : null,
    capture: inM ? { id: "default-input", name: "System Input", volume: inVol, muted: inVol === 0 } : null,
  };
}

async function linuxListDevices({ execFileImpl = execFile } = {}) {
  const r = await execCmd("pw-dump", [], { timeoutMs: 2500, execFileImpl });
  if (!r.ok) return { ok: false, render: [], capture: [], error: r.error || "pw-dump unavailable" };
  const parsed = parsePwDumpDevices(r.stdout);
  return normalizeList({ ok: true, render: parsed.render, capture: parsed.capture });
}

async function linuxGetState({ execFileImpl = execFile } = {}) {
  const [sinkR, srcR, listR] = await Promise.all([
    execCmd("wpctl", ["get-volume", "@DEFAULT_AUDIO_SINK@"], { timeoutMs: 1800, execFileImpl }),
    execCmd("wpctl", ["get-volume", "@DEFAULT_AUDIO_SOURCE@"], { timeoutMs: 1800, execFileImpl }),
    linuxListDevices({ execFileImpl }).catch(() => ({ ok: false, render: [], capture: [] })),
  ]);
  if (!sinkR.ok && !srcR.ok) {
    return { ok: false, render: null, capture: null, error: sinkR.error || srcR.error || "wpctl unavailable" };
  }
  const defRender = (listR.render || []).find((d) => d.default) || (listR.render || [])[0] || null;
  const defCapture = (listR.capture || []).find((d) => d.default) || (listR.capture || [])[0] || null;
  const sv = sinkR.ok ? parseWpctlVolume(sinkR.stdout) : null;
  const mv = srcR.ok ? parseWpctlVolume(srcR.stdout) : null;
  return normalizeState({
    ok: true,
    render: sv ? { id: (defRender && defRender.id) || "@DEFAULT_AUDIO_SINK@", name: (defRender && defRender.name) || "Speakers", volume: sv.volume, muted: sv.muted } : null,
    capture: mv ? { id: (defCapture && defCapture.id) || "@DEFAULT_AUDIO_SOURCE@", name: (defCapture && defCapture.name) || "Microphone", volume: mv.volume, muted: mv.muted } : null,
  });
}

async function linuxAudioAction(op, flow, value, { execFileImpl = execFile } = {}) {
  const f = flowFor(flow);
  const target = f === "capture" ? "@DEFAULT_AUDIO_SOURCE@" : "@DEFAULT_AUDIO_SINK@";
  let args;
  if (op === "set-volume") {
    args = ["set-volume", target, `${clampPercent(value)}%`];
  } else if (op === "adjust-volume") {
    const delta = Math.round(Number(value) || 0);
    const mag = Math.max(1, Math.min(100, Math.abs(delta) || VOLUME_STEP));
    args = ["set-volume", "-l", "1.0", target, `${mag}%${delta >= 0 ? "+" : "-"}`];
  } else if (op === "set-mute") {
    args = ["set-mute", target, value ? "1" : "0"];
  } else if (op === "toggle-mute") {
    args = ["set-mute", target, "toggle"];
  } else if (op === "set-default") {
    const cleanId = String(value || "").trim();
    if (!/^\d+$/.test(cleanId)) {
      return { ok: false, render: null, capture: null, error: "invalid PipeWire node id" };
    }
    args = ["set-default", cleanId];
  } else {
    return { ok: false, render: null, capture: null, error: `unsupported audio action: ${op}` };
  }
  const res = await execCmd("wpctl", args, { timeoutMs: 2500, execFileImpl });
  if (!res.ok) return { ok: false, render: null, capture: null, error: res.error || "wpctl failed" };
  return linuxGetState({ execFileImpl });
}

async function macGetState({ execFileImpl = execFile } = {}) {
  const r = await execCmd("osascript", ["-e", "get volume settings"], { timeoutMs: 2500, execFileImpl });
  if (!r.ok) return { ok: false, render: null, capture: null, error: r.error || "osascript unavailable" };
  const parsed = parseMacVolumeSettings(r.stdout);
  if (!parsed) return { ok: false, render: null, capture: null, error: "could not parse macOS volume settings" };
  return normalizeState({ ok: true, render: parsed.render, capture: parsed.capture });
}

async function macAudioAction(op, flow, value, { execFileImpl = execFile } = {}) {
  const f = flowFor(flow);
  const cur = await macGetState({ execFileImpl });
  if (!cur.ok) return cur;
  let script = "";
  if (f === "render") {
    if (op === "set-volume") script = `set volume output volume ${clampPercent(value)}`;
    else if (op === "adjust-volume") {
      const base = (cur.render && cur.render.volume) || 0;
      script = `set volume output volume ${clampPercent(base + (Number(value) || 0))}`;
    } else if (op === "set-mute") script = `set volume output muted ${value ? "true" : "false"}`;
    else if (op === "toggle-mute") script = `set volume output muted ${cur.render && cur.render.muted ? "false" : "true"}`;
  } else {
    if (op === "set-volume") script = `set volume input volume ${clampPercent(value)}`;
    else if (op === "adjust-volume") {
      const base = (cur.capture && cur.capture.volume) || 0;
      script = `set volume input volume ${clampPercent(base + (Number(value) || 0))}`;
    } else if (op === "set-mute") script = `set volume input volume ${value ? 0 : 75}`;
    else if (op === "toggle-mute") script = `set volume input volume ${cur.capture && cur.capture.muted ? 75 : 0}`;
  }
  if (!script) {
    return { ok: false, render: cur.render, capture: cur.capture, error: "switching default macOS audio device requires SwitchAudioSource or System Settings" };
  }
  const r = await execCmd("osascript", ["-e", script], { timeoutMs: 2500, execFileImpl });
  if (!r.ok) return { ok: false, render: null, capture: null, error: r.error || "osascript audio change failed" };
  return macGetState({ execFileImpl });
}

function runAudioExec(execFn, bin, args, timeoutMs = 2000) {
  return new Promise((resolve) => {
    try {
      execFn(bin, args, { timeout: timeoutMs, windowsHide: true }, (err, stdout) => {
        resolve(err ? "" : String(stdout || "").trim());
      });
    } catch {
      resolve("");
    }
  });
}

function parseWpctlNodeVolume(raw, fallbackName = "Default") {
  const s = String(raw || "").trim();
  const m = s.match(/Volume:\s*([0-9.]+)/i);
  if (!m) return null;
  const vol = clampPercent(Math.round(parseFloat(m[1]) * 100));
  const muted = /\[MUTED\]/i.test(s);
  return { id: fallbackName, name: fallbackName, volume: vol, muted };
}

function createCrossOsAudioAdapter({ platform = process.platform, execFn = execFile } = {}) {
  async function linuxState() {
    const [sinkRaw, srcRaw] = await Promise.all([
      runAudioExec(execFn, "wpctl", ["get-volume", "@DEFAULT_AUDIO_SINK@"]),
      runAudioExec(execFn, "wpctl", ["get-volume", "@DEFAULT_AUDIO_SOURCE@"]),
    ]);
    const render = parseWpctlNodeVolume(sinkRaw, "Speakers (PipeWire)");
    const capture = parseWpctlNodeVolume(srcRaw, "Microphone (PipeWire)");
    if (!render && !capture) {
      return { ok: false, error: "PipeWire wpctl audio endpoint unavailable" };
    }
    return { ok: true, render, capture };
  }

  async function linuxList() {
    const raw = await runAudioExec(execFn, "pactl", ["-f", "json", "list", "sinks"]);
    const srcRaw = await runAudioExec(execFn, "pactl", ["-f", "json", "list", "sources"]);
    const defSink = await runAudioExec(execFn, "pactl", ["get-default-sink"]);
    const defSrc = await runAudioExec(execFn, "pactl", ["get-default-source"]);
    const parseList = (txt, defName) => {
      try {
        const arr = JSON.parse(txt || "[]");
        if (!Array.isArray(arr)) return [];
        return arr.map((row) => ({
          id: String(row.name || row.index || ""),
          name: String(row.description || row.name || "Audio Device"),
          default: Boolean(defName && row.name === defName),
        })).filter((r) => r.id);
      } catch {
        return [];
      }
    };
    const render = parseList(raw, defSink);
    const capture = parseList(srcRaw, defSrc);
    if (!render.length && !capture.length) {
      const st = await linuxState();
      if (!st.ok) return { ok: false, render: [], capture: [], error: st.error };
      return {
        ok: true,
        render: st.render ? [{ id: "@DEFAULT_AUDIO_SINK@", name: st.render.name, default: true }] : [],
        capture: st.capture ? [{ id: "@DEFAULT_AUDIO_SOURCE@", name: st.capture.name, default: true }] : [],
      };
    }
    return { ok: true, render, capture };
  }

  async function darwinState() {
    const out = await runAudioExec(execFn, "osascript", ["-e", "get volume settings"]);
    if (!out) return { ok: false, error: "macOS CoreAudio osascript unavailable" };
    const outVol = out.match(/output volume:(\d+)/i);
    const inVol = out.match(/input volume:(\d+)/i);
    const muted = /output muted:true/i.test(out);
    return {
      ok: true,
      render: { id: "default-output", name: "Speakers (CoreAudio)", volume: clampPercent(outVol ? outVol[1] : 50), muted },
      capture: inVol ? { id: "default-input", name: "Microphone (CoreAudio)", volume: clampPercent(inVol[1]), muted: false } : null,
    };
  }

  async function handle(line) {
    const parts = String(line || "").trim().split(/\s+/);
    const cmd = parts[0] || "";
    const flow = flowFor(parts[1]);
    if (platform === "linux") {
      const target = flow === "capture" ? "@DEFAULT_AUDIO_SOURCE@" : "@DEFAULT_AUDIO_SINK@";
      if (cmd === "ping") return { ok: true };
      if (cmd === "state") return linuxState();
      if (cmd === "list") return linuxList();
      if (cmd === "peak") return { ok: true, peak: 0 };
      if (cmd === "set-volume") {
        const arg = String(parts[2] || "50");
        const wpArg = /^[+-]\d+$/.test(arg)
          ? (arg.startsWith("+") ? `${arg.slice(1)}%+` : `${arg.slice(1)}%-`)
          : `${clampPercent(arg)}%`;
        await runAudioExec(execFn, "wpctl", ["set-volume", target, wpArg, "-l", "1.0"]);
        return linuxState();
      }
      if (cmd === "set-mute") {
        await runAudioExec(execFn, "wpctl", ["set-mute", target, parts[2] === "1" ? "1" : "0"]);
        return linuxState();
      }
      if (cmd === "toggle-mute") {
        await runAudioExec(execFn, "wpctl", ["set-mute", target, "toggle"]);
        return linuxState();
      }
      if (cmd === "set-default") {
        const devId = parts.slice(2).join(" ");
        if (devId) await runAudioExec(execFn, "pactl", [flow === "capture" ? "set-default-source" : "set-default-sink", devId]);
        return linuxState();
      }
      return { ok: false, error: `unsupported audio command: ${cmd}` };
    }
    if (platform === "darwin") {
      if (cmd === "ping") return { ok: true };
      if (cmd === "state") return darwinState();
      if (cmd === "list") {
        return {
          ok: true,
          render: [{ id: "default-output", name: "System Output (CoreAudio)", default: true }],
          capture: [{ id: "default-input", name: "System Input (CoreAudio)", default: true }],
        };
      }
      if (cmd === "peak") return { ok: true, peak: 0 };
      if (cmd === "set-volume") {
        const arg = String(parts[2] || "50");
        const cur = await darwinState();
        const curVol = flow === "capture" ? (cur.capture?.volume ?? 50) : (cur.render?.volume ?? 50);
        const nextVol = /^[+-]\d+$/.test(arg) ? clampPercent(curVol + Number(arg)) : clampPercent(arg);
        const prop = flow === "capture" ? "input volume" : "output volume";
        await runAudioExec(execFn, "osascript", ["-e", `set volume ${prop} ${nextVol}`]);
        return darwinState();
      }
      if (cmd === "set-mute" && flow === "render") {
        await runAudioExec(execFn, "osascript", ["-e", `set volume output muted ${parts[2] === "1" ? "true" : "false"}`]);
        return darwinState();
      }
      if (cmd === "toggle-mute" && flow === "render") {
        await runAudioExec(execFn, "osascript", ["-e", "set volume output muted (not (output muted of (get volume settings)))"]);
        return darwinState();
      }
      return darwinState();
    }
    return { ok: false, error: `system audio unavailable on ${platform}` };
  }

  return { handle };
}

/** Warm the helper ahead of the first hotkey press (main calls this after boot). */
function warm({ timeoutMs = REQUEST_TIMEOUT_MS } = {}) {
  if (process.platform === "linux") {
    return execCmd("wpctl", ["--version"], { timeoutMs: Math.min(timeoutMs, 2000) })
      .then((r) => ({ ok: r.ok, error: r.ok ? "" : (r.error || "wpctl unavailable") }));
  }
  if (process.platform === "darwin") {
    return Promise.resolve({ ok: true, error: "" });
  }
  if (process.platform !== "win32") return Promise.resolve({ ok: false, error: `system audio control is unsupported on ${process.platform}` });
  const g = startHelper();
  if (!g) return Promise.resolve({ ok: false, error: "the Windows audio helper could not be written to temp" });
  return readyWithin(g, timeoutMs).then((ready) => {
    if (ready === "timeout") {
      stopHelperIfCurrent(g);
      return { ok: false, error: "the Windows audio helper did not start in time" };
    }
    return { ok: ready, error: ready ? "" : "the Windows audio helper could not start" };
  });
}

/**
 * One request. Requests are serialized (the protocol is positional) and a
 * timeout tears the helper down rather than leaving a reply to land on the
 * wrong caller.
 */
function request(line, { timeoutMs = REQUEST_TIMEOUT_MS } = {}) {
  if (process.platform !== "win32") return Promise.resolve({ ok: false, error: "system audio control is Windows-only" });
  const g = startHelper();
  if (!g) return Promise.resolve({ ok: false, error: "the Windows audio helper could not be written to temp" });
  const run = async () => {
    const ready = await readyWithin(g, timeoutMs);
    if (ready === "timeout") {
      stopHelperIfCurrent(g);
      return { ok: false, error: "the Windows audio helper did not start in time" };
    }
    if (!ready) return { ok: false, error: "the Windows audio helper could not start (PowerShell or Add-Type was refused)" };
    return new Promise((resolve) => {
      let settled = false;
      let timer = null;
      let waiter = null;
      const finish = (value) => { if (!settled) { settled = true; resolve(value); } };
      const detach = () => {
        const index = g.waiters.indexOf(waiter);
        if (index >= 0) g.waiters.splice(index, 1);
      };
      waiter = (answer) => {
        clearTimeout(timer);
        if (String(answer).startsWith("__dead__")) {
          finish({ ok: false, error: String(answer).replace("__dead__ ", "") });
          return;
        }
        finish(parseReply(answer));
      };
      timer = setTimeout(() => {
        detach();
        finish({ ok: false, error: `the Windows audio helper did not answer within ${Math.round(timeoutMs / 1000)} s` });
        stopHelperIfCurrent(g);
      }, timeoutMs);
      g.waiters.push(waiter);
      const failWrite = () => {
        clearTimeout(timer);
        detach();
        finish({ ok: false, error: "the Windows audio helper is gone" });
        stopHelperIfCurrent(g);
      };
      if (!g.child || !g.child.stdin || g.child.stdin.destroyed || g.child.exitCode != null) {
        failWrite();
        return;
      }
      try {
        g.child.stdin.write(`${line}\n`, (err) => { if (err) failWrite(); });
      } catch {
        failWrite();
      }
    });
  };
  const result = g.chain.then(run, run);
  g.chain = result.then(() => null, () => null);
  return result;
}

// ------------------------------------------------------------------ public API

async function getState() {
  if (process.platform === "linux") return linuxGetState();
  if (process.platform === "darwin") return macGetState();
  return normalizeState(await request("state"));
}

async function listDevices() {
  if (process.platform === "linux") return linuxListDevices();
  if (process.platform === "darwin") {
    const st = await macGetState();
    if (!st.ok) return { ok: false, render: [], capture: [], error: st.error };
    return normalizeList({
      ok: true,
      render: st.render ? [{ id: st.render.id, name: st.render.name, default: true }] : [],
      capture: st.capture ? [{ id: st.capture.id, name: st.capture.name, default: true }] : [],
    });
  }
  return normalizeList(await request("list"));
}

/**
 * How loud the default endpoint is RIGHT NOW, 0..1. A short timeout on purpose:
 * the voice gate calls this per transcript and a slow probe must never hold a
 * captured sentence. Any failure is `{ok:false}` and the gate treats playback
 * as unknown, never as a reason to drop the owner's words.
 */
async function getPeak(kind = "render", { timeoutMs = 1500 } = {}) {
  const reply = await request(`peak ${flowFor(kind)}`, { timeoutMs });
  if (!reply || reply.ok === false) {
    return { ok: false, peak: 0, error: String((reply && reply.error) || "the Windows audio helper did not answer") };
  }
  const peak = Number(reply.peak);
  return { ok: true, peak: Number.isFinite(peak) ? Math.max(0, Math.min(1, peak)) : 0 };
}

/** Set the master volume for `flow`; `percent` is absolute 0..100. */
async function setVolume(flow, percent) {
  if (process.platform === "linux") return linuxAudioAction("set-volume", flow, percent);
  if (process.platform === "darwin") return macAudioAction("set-volume", flow, percent);
  return normalizeState(await request(`set-volume ${flowFor(flow)} ${clampPercent(percent)}`));
}

/** Step the master volume by `delta` percent (negative = quieter). */
async function adjustVolume(flow, delta, step = VOLUME_STEP) {
  if (process.platform === "linux") return linuxAudioAction("adjust-volume", flow, Number(delta) || step);
  if (process.platform === "darwin") return macAudioAction("adjust-volume", flow, Number(delta) || step);
  const signed = Number(delta) >= 0 ? `+${Math.abs(Number(delta) || step)}` : `-${Math.abs(Number(delta) || step)}`;
  return normalizeState(await request(`set-volume ${flowFor(flow)} ${signed}`));
}

async function setMuted(flow, muted) {
  if (process.platform === "linux") return linuxAudioAction("set-mute", flow, Boolean(muted));
  if (process.platform === "darwin") return macAudioAction("set-mute", flow, Boolean(muted));
  return normalizeState(await request(`set-mute ${flowFor(flow)} ${muted ? 1 : 0}`));
}

/** Flip mute in Windows/Linux/macOS (read + write in one round trip, so two presses cannot race). */
async function toggleMute(flow) {
  if (process.platform === "linux") return linuxAudioAction("toggle-mute", flow, null);
  if (process.platform === "darwin") return macAudioAction("toggle-mute", flow, null);
  return normalizeState(await request(`toggle-mute ${flowFor(flow)}`));
}

async function setDefaultDevice(flow, deviceId) {
  if (process.platform === "linux") return linuxAudioAction("set-default", flow, deviceId);
  if (process.platform === "darwin") return macAudioAction("set-default", flow, deviceId);
  return normalizeState(await request(`set-default ${flowFor(flow)} ${String(deviceId || "")}`));
}

module.exports = {
  VOLUME_STEP, REQUEST_TIMEOUT_MS,
  // pure
  clampPercent, normalizeEndpoint, normalizeState, normalizeList, parseReply, flowFor, osdModel,
  parseWpctlVolume, parsePwDumpDevices, parseMacVolumeSettings,
  buildHelperScript, scriptFile, createCrossOsAudioAdapter,
  // cross-OS test seams
  linuxGetState, linuxListDevices, linuxAudioAction, macGetState, macAudioAction,
  // helper lifecycle + commands
  warm, stopHelper, getState, listDevices, getPeak, setVolume, adjustVolume, setMuted, toggleMute, setDefaultDevice,
  // test seam
  __setHelperForTest(next) { helper = next; },
  __requestForTest(line, options) { return request(line, options); },
};
