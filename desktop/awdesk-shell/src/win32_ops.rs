/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native OS integration for AitherOS Encasing Shell (Win32 AppBar, Virtual Desktops,
//! CoreAudio Master Volume/Mute, GPU/RAM Telemetry, Window Enumeration, and OS Launchers).
//! Zero PowerShell Add-Type spawns on hot paths.

use serde_json::{json, Value};
use std::process::Command;

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn run_hidden(bin: &str, args: &[&str]) -> Option<String> {
    let mut cmd = Command::new(bin);
    cmd.args(args);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let out = cmd.output().ok()?;
    if !out.status.success() {
        return None;
    }
    Some(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

pub fn spawn_detached(bin: &str, args: &[&str]) {
    let mut cmd = Command::new(bin);
    cmd.args(args);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let _ = cmd.spawn();
}

pub fn open_url(url: &str) {
    let clean = url.trim();
    if clean.is_empty() {
        return;
    }
    #[cfg(windows)]
    {
        spawn_detached("cmd.exe", &["/C", "start", "", clean]);
    }
    #[cfg(not(windows))]
    {
        spawn_detached("xdg-open", &[clean]);
    }
}

pub fn open_files() {
    #[cfg(windows)]
    spawn_detached("explorer.exe", &[]);
    #[cfg(not(windows))]
    spawn_detached("xdg-open", &["."]);
}

pub fn open_terminal(pwsh_only: bool, title: Option<&str>) {
    #[cfg(windows)]
    {
        if pwsh_only {
            spawn_detached("wt.exe", &["new-tab", "powershell.exe", "-NoExit"]);
        } else if let Some(t) = title {
            if t.eq_ignore_ascii_case("awsh") {
                spawn_detached(
                    "wt.exe",
                    &["new-tab", "--title", "awsh", "powershell.exe", "-NoExit", "-Command", "awsh"],
                );
            } else {
                spawn_detached("wt.exe", &["new-tab", "--title", t]);
            }
        } else {
            spawn_detached("wt.exe", &[]);
        }
    }
    #[cfg(not(windows))]
    {
        let _ = (pwsh_only, title);
        spawn_detached("foot", &[]);
    }
}

pub fn open_snip() {
    #[cfg(windows)]
    open_url("ms-screenclip:");
    #[cfg(not(windows))]
    spawn_detached("grim", &[]);
}

pub fn lock_workstation() {
    #[cfg(windows)]
    spawn_detached("rundll32.exe", &["user32.dll,LockWorkStation"]);
    #[cfg(not(windows))]
    spawn_detached("loginctl", &["lock-session"]);
}

pub fn parse_nvidia_smi_csv(raw: &str) -> Option<(String, u64, u64, u64, u64)> {
    let line = raw.lines().next()?.trim();
    if line.is_empty() {
        return None;
    }
    let cols: Vec<&str> = line.split(',').map(|s| s.trim()).collect();
    if cols.len() < 5 {
        return None;
    }
    let name = cols[0]
        .trim_start_matches("NVIDIA GeForce ")
        .trim_start_matches("NVIDIA ")
        .to_string();
    let vram_used = cols[1].parse::<f64>().ok().unwrap_or(0.0).round() as u64;
    let vram_tot = cols[2].parse::<f64>().ok().unwrap_or(0.0).round() as u64;
    let gpu_util = cols[3].parse::<f64>().ok().unwrap_or(0.0).round() as u64;
    let gpu_temp = cols[4].parse::<f64>().ok().unwrap_or(0.0).round() as u64;
    Some((name, vram_used, vram_tot, gpu_util, gpu_temp))
}

pub fn read_system_memory() -> (u64, u64, u64) {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};
        let mut st: MEMORYSTATUSEX = std::mem::zeroed();
        st.dwLength = std::mem::size_of::<MEMORYSTATUSEX>() as u32;
        if GlobalMemoryStatusEx(&mut st) != 0 && st.ullTotalPhys > 0 {
            let tot = st.ullTotalPhys;
            let used = tot.saturating_sub(st.ullAvailPhys);
            let pct = st.dwMemoryLoad as u64;
            return (used, tot, pct);
        }
    }
    #[cfg(not(windows))]
    {
        if let Ok(raw) = std::fs::read_to_string("/proc/meminfo") {
            let mut tot_kb = 0u64;
            let mut avail_kb = 0u64;
            for line in raw.lines() {
                if let Some(rest) = line.strip_prefix("MemTotal:") {
                    tot_kb = rest.split_whitespace().next().and_then(|v| v.parse().ok()).unwrap_or(0);
                } else if let Some(rest) = line.strip_prefix("MemAvailable:") {
                    avail_kb = rest.split_whitespace().next().and_then(|v| v.parse().ok()).unwrap_or(0);
                }
            }
            if tot_kb > 0 {
                let tot = tot_kb * 1024;
                let used = tot_kb.saturating_sub(avail_kb) * 1024;
                let pct = ((used as f64 / tot as f64) * 100.0).round() as u64;
                return (used, tot, pct);
            }
        }
    }
    (0, 0, 0)
}

pub fn read_host_telemetry(awsh_ok: bool) -> Value {
    let (ram_used, ram_tot, ram_pct) = read_system_memory();
    let ram_tot_gb = format!("{:.1}", (ram_tot as f64) / 1_073_741_824.0);
    let ram_used_gb = format!("{:.1}", (ram_used as f64) / 1_073_741_824.0);

    let nv = run_hidden(
        "nvidia-smi",
        &[
            "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
    )
    .and_then(|s| parse_nvidia_smi_csv(&s));

    let (gpu_name, vram_used, vram_tot, gpu_util, gpu_temp) = nv.unwrap_or_default();
    let hostname = std::env::var("COMPUTERNAME")
        .or_else(|_| std::env::var("HOSTNAME"))
        .unwrap_or_else(|_| "localhost".to_string());
    let cpus = std::thread::available_parallelism()
        .map(|n| n.get())
        .unwrap_or(1);

    json!({
        "platform": if cfg!(windows) { "win32" } else { "linux" },
        "hostname": hostname,
        "cpus": cpus,
        "cpuPct": 0,
        "ramTotGb": ram_tot_gb,
        "ramUsedGb": ram_used_gb,
        "ramPct": ram_pct,
        "gpuName": gpu_name,
        "vramUsed": vram_used,
        "vramTot": vram_tot,
        "gpuUtil": gpu_util,
        "gpuTemp": gpu_temp,
        "awshOk": awsh_ok,
        "procs": []
    })
}

// ---------------------------------------------------------------------------
// Native Windows 11 Virtual Desktops (Registry GUIDs + Win+Ctrl+Arrow SendInput)
// ---------------------------------------------------------------------------

#[cfg(windows)]
fn format_guid_le(b: &[u8]) -> String {
    if b.len() < 16 {
        return String::new();
    }
    let d1 = u32::from_le_bytes([b[0], b[1], b[2], b[3]]);
    let d2 = u16::from_le_bytes([b[4], b[5]]);
    let d3 = u16::from_le_bytes([b[6], b[7]]);
    format!(
        "{{{:08X}-{:04X}-{:04X}-{:02X}{:02X}-{:02X}{:02X}{:02X}{:02X}{:02X}{:02X}}}",
        d1, d2, d3, b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]
    )
}

#[cfg(windows)]
fn reg_read_bytes(subkey: &str, value_name: &str) -> Option<Vec<u8>> {
    use windows_sys::Win32::System::Registry::{
        RegCloseKey, RegOpenKeyExW, RegQueryValueExW, HKEY, HKEY_CURRENT_USER, KEY_READ,
    };
    let mut sub_w: Vec<u16> = subkey.encode_utf16().collect();
    sub_w.push(0);
    let mut val_w: Vec<u16> = value_name.encode_utf16().collect();
    val_w.push(0);
    unsafe {
        let mut hkey: HKEY = std::ptr::null_mut();
        if RegOpenKeyExW(HKEY_CURRENT_USER, sub_w.as_ptr(), 0, KEY_READ, &mut hkey) != 0 {
            return None;
        }
        let mut ty: u32 = 0;
        let mut len: u32 = 0;
        let rc1 = RegQueryValueExW(
            hkey,
            val_w.as_ptr(),
            std::ptr::null_mut(),
            &mut ty,
            std::ptr::null_mut(),
            &mut len,
        );
        if rc1 != 0 || len == 0 {
            RegCloseKey(hkey);
            return None;
        }
        let mut buf = vec![0u8; len as usize];
        let rc2 = RegQueryValueExW(
            hkey,
            val_w.as_ptr(),
            std::ptr::null_mut(),
            &mut ty,
            buf.as_mut_ptr(),
            &mut len,
        );
        RegCloseKey(hkey);
        if rc2 != 0 {
            return None;
        }
        buf.truncate(len as usize);
        Some(buf)
    }
}

#[cfg(windows)]
fn reg_read_string(subkey: &str, value_name: &str) -> Option<String> {
    let bytes = reg_read_bytes(subkey, value_name)?;
    if bytes.len() < 2 {
        return None;
    }
    let u16s: Vec<u16> = bytes
        .chunks_exact(2)
        .map(|c| u16::from_le_bytes([c[0], c[1]]))
        .take_while(|&c| c != 0)
        .collect();
    let s = String::from_utf16_lossy(&u16s).trim().to_string();
    if s.is_empty() { None } else { Some(s) }
}

pub fn read_virtual_desktops() -> Value {
    #[cfg(windows)]
    {
        const BASE: &str = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops";
        if let Some(ids_raw) = reg_read_bytes(BASE, "VirtualDesktopIDs") {
            let cur_raw = reg_read_bytes(BASE, "CurrentVirtualDesktop").unwrap_or_default();
            let cur_guid = if cur_raw.len() >= 16 {
                format_guid_le(&cur_raw[..16])
            } else {
                String::new()
            };
            let mut desktops = Vec::new();
            let mut active_idx = 0usize;
            for (i, chunk) in ids_raw.chunks_exact(16).enumerate() {
                let guid = format_guid_le(chunk);
                if !cur_guid.is_empty() && guid.eq_ignore_ascii_case(&cur_guid) {
                    active_idx = i;
                }
                let name_key = format!(r"{BASE}\Desktops\{guid}");
                let name = reg_read_string(&name_key, "Name")
                    .unwrap_or_else(|| format!("Desktop {}", i + 1));
                desktops.push(json!({
                    "index": i + 1,
                    "guid": guid,
                    "name": name,
                }));
            }
            if !desktops.is_empty() {
                return json!({
                    "desktops": desktops,
                    "activeIndex": active_idx,
                    "count": desktops.len(),
                });
            }
        }
    }
    json!({
        "desktops": [{ "index": 1, "guid": "", "name": "Desktop 1" }],
        "activeIndex": 0,
        "count": 1
    })
}

#[cfg(windows)]
fn send_key_chord(vks: &[u16]) {
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP,
    };
    let mut inputs: Vec<INPUT> = Vec::with_capacity(vks.len() * 2);
    for &vk in vks {
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: 0,
                    dwFlags: 0,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        });
    }
    for &vk in vks.iter().rev() {
        inputs.push(INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: 0,
                    dwFlags: KEYEVENTF_KEYUP,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        });
    }
    unsafe {
        SendInput(
            inputs.len() as u32,
            inputs.as_ptr(),
            std::mem::size_of::<INPUT>() as i32,
        );
    }
}

pub fn switch_virtual_desktop(target_one_based: usize) -> Value {
    let cur = read_virtual_desktops();
    let cur_one_based = cur
        .get("activeIndex")
        .and_then(|v| v.as_u64())
        .unwrap_or(0) as isize
        + 1;
    let delta = (target_one_based.max(1) as isize) - cur_one_based;
    #[cfg(windows)]
    if delta != 0 {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
            VK_CONTROL, VK_LEFT, VK_LWIN, VK_RIGHT,
        };
        let arrow = if delta > 0 { VK_RIGHT } else { VK_LEFT };
        let steps = delta.unsigned_abs().min(12);
        for _ in 0..steps {
            send_key_chord(&[VK_LWIN, VK_CONTROL, arrow]);
            std::thread::sleep(std::time::Duration::from_millis(90));
        }
        std::thread::sleep(std::time::Duration::from_millis(120));
    }
    read_virtual_desktops()
}

pub fn new_virtual_desktop() -> Value {
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{VK_CONTROL, VK_D, VK_LWIN};
        send_key_chord(&[VK_LWIN, VK_CONTROL, VK_D]);
        std::thread::sleep(std::time::Duration::from_millis(200));
    }
    read_virtual_desktops()
}

// ---------------------------------------------------------------------------
// Native Windows CoreAudio Master Volume & Mute (COM IAudioEndpointVolume)
// ---------------------------------------------------------------------------

#[cfg(windows)]
mod coreaudio {
    use std::ffi::c_void;
    use windows_sys::core::GUID;
    use windows_sys::Win32::System::Com::{
        CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED,
    };

    const CLSID_MM_DEVICE_ENUMERATOR: GUID = GUID {
        data1: 0xBCDE0395,
        data2: 0xE52F,
        data3: 0x467C,
        data4: [0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E],
    };
    const IID_IMM_DEVICE_ENUMERATOR: GUID = GUID {
        data1: 0xA95664D2,
        data2: 0x9614,
        data3: 0x4F35,
        data4: [0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6],
    };
    const IID_IAUDIO_ENDPOINT_VOLUME: GUID = GUID {
        data1: 0x5CDF2C82,
        data2: 0x841E,
        data3: 0x4546,
        data4: [0x97, 0x22, 0x0C, 0xF7, 0x40, 0x78, 0x22, 0x9A],
    };

    unsafe fn release(ptr: *mut c_void) {
        if ptr.is_null() {
            return;
        }
        let vtbl = *(ptr as *const *const usize);
        let rel: extern "system" fn(*mut c_void) -> u32 = std::mem::transmute(*vtbl.add(2));
        rel(ptr);
    }

    unsafe fn with_endpoint_volume<F, R>(data_flow: u32, role: u32, f: F) -> Option<R>
    where
        F: FnOnce(*mut c_void) -> Option<R>,
    {
        let _ = CoInitializeEx(std::ptr::null(), COINIT_MULTITHREADED as u32);
        let mut enumerator: *mut c_void = std::ptr::null_mut();
        let hr = CoCreateInstance(
            &CLSID_MM_DEVICE_ENUMERATOR,
            std::ptr::null_mut(),
            CLSCTX_ALL,
            &IID_IMM_DEVICE_ENUMERATOR,
            &mut enumerator,
        );
        if hr < 0 || enumerator.is_null() {
            return None;
        }
        let enum_vtbl = *(enumerator as *const *const usize);
        let get_default: extern "system" fn(*mut c_void, u32, u32, *mut *mut c_void) -> i32 =
            std::mem::transmute(*enum_vtbl.add(4));
        let mut device: *mut c_void = std::ptr::null_mut();
        let hr2 = get_default(enumerator, data_flow, role, &mut device);
        release(enumerator);
        if hr2 < 0 || device.is_null() {
            return None;
        }
        let dev_vtbl = *(device as *const *const usize);
        let activate: extern "system" fn(
            *mut c_void,
            *const GUID,
            u32,
            *mut c_void,
            *mut *mut c_void,
        ) -> i32 = std::mem::transmute(*dev_vtbl.add(3));
        let mut ep_vol: *mut c_void = std::ptr::null_mut();
        let hr3 = activate(
            device,
            &IID_IAUDIO_ENDPOINT_VOLUME,
            CLSCTX_ALL,
            std::ptr::null_mut(),
            &mut ep_vol,
        );
        release(device);
        if hr3 < 0 || ep_vol.is_null() {
            return None;
        }
        let res = f(ep_vol);
        release(ep_vol);
        res
    }

    pub fn read_render_and_capture() -> Option<(i32, bool, bool)> {
        unsafe {
            let (vol, muted) = with_endpoint_volume(0, 1, |ep| {
                let vtbl = *(ep as *const *const usize);
                let get_scalar: extern "system" fn(*mut c_void, *mut f32) -> i32 =
                    std::mem::transmute(*vtbl.add(9));
                let get_mute: extern "system" fn(*mut c_void, *mut i32) -> i32 =
                    std::mem::transmute(*vtbl.add(15));
                let mut level: f32 = 0.0;
                let mut m: i32 = 0;
                if get_scalar(ep, &mut level) < 0 {
                    return None;
                }
                let _ = get_mute(ep, &mut m);
                Some(((level * 100.0).round().clamp(0.0, 100.0) as i32, m != 0))
            })?;
            let mic_muted = with_endpoint_volume(1, 2, |ep| {
                let vtbl = *(ep as *const *const usize);
                let get_mute: extern "system" fn(*mut c_void, *mut i32) -> i32 =
                    std::mem::transmute(*vtbl.add(15));
                let mut m: i32 = 0;
                let _ = get_mute(ep, &mut m);
                Some(m != 0)
            })
            .unwrap_or(false);
            Some((vol, muted, mic_muted))
        }
    }

    pub fn adjust_render_delta(delta_pct: i32) -> bool {
        unsafe {
            with_endpoint_volume(0, 1, |ep| {
                let vtbl = *(ep as *const *const usize);
                let get_scalar: extern "system" fn(*mut c_void, *mut f32) -> i32 =
                    std::mem::transmute(*vtbl.add(9));
                let set_scalar: extern "system" fn(*mut c_void, f32, *const GUID) -> i32 =
                    std::mem::transmute(*vtbl.add(7));
                let mut level: f32 = 0.0;
                if get_scalar(ep, &mut level) < 0 {
                    return None;
                }
                let next = (level + (delta_pct as f32) / 100.0).clamp(0.0, 1.0);
                Some(set_scalar(ep, next, std::ptr::null()) >= 0)
            })
            .unwrap_or(false)
        }
    }

    pub fn toggle_mute(data_flow: u32, role: u32) -> bool {
        unsafe {
            with_endpoint_volume(data_flow, role, |ep| {
                let vtbl = *(ep as *const *const usize);
                let get_mute: extern "system" fn(*mut c_void, *mut i32) -> i32 =
                    std::mem::transmute(*vtbl.add(15));
                let set_mute: extern "system" fn(*mut c_void, i32, *const GUID) -> i32 =
                    std::mem::transmute(*vtbl.add(14));
                let mut cur: i32 = 0;
                if get_mute(ep, &mut cur) < 0 {
                    return None;
                }
                let next = if cur != 0 { 0 } else { 1 };
                Some(set_mute(ep, next, std::ptr::null()) >= 0)
            })
            .unwrap_or(false)
        }
    }
}

pub fn read_master_volume() -> Value {
    #[cfg(windows)]
    {
        if let Some((vol, muted, mic_muted)) = coreaudio::read_render_and_capture() {
            return json!({
                "ok": true,
                "volume": vol,
                "muted": muted,
                "micMuted": mic_muted
            });
        }
    }
    json!({ "ok": false, "volume": null, "muted": false, "micMuted": false })
}

pub fn adjust_volume(delta_pct: i32) -> Value {
    #[cfg(windows)]
    {
        let _ = coreaudio::adjust_render_delta(delta_pct);
    }
    #[cfg(not(windows))]
    let _ = delta_pct;
    read_master_volume()
}

pub fn toggle_volume_mute() -> Value {
    #[cfg(windows)]
    {
        let _ = coreaudio::toggle_mute(0, 1);
    }
    read_master_volume()
}

pub fn toggle_mic_mute() -> Value {
    #[cfg(windows)]
    {
        let _ = coreaudio::toggle_mute(1, 2);
    }
    read_master_volume()
}

// ---------------------------------------------------------------------------
// Native Win32 AppBar Work-Area Reservation (SHAppBarMessage)
// ---------------------------------------------------------------------------

#[cfg(windows)]
pub mod appbar {
    use std::collections::HashSet;
    use std::ffi::c_void;
    use std::sync::{Mutex, OnceLock};
    use windows_sys::Win32::Foundation::{BOOL, HWND, LPARAM, RECT};
    use windows_sys::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
    use windows_sys::Win32::UI::Shell::{
        SHAppBarMessage, ABE_BOTTOM, ABE_LEFT, ABE_RIGHT, ABE_TOP, ABM_NEW, ABM_QUERYPOS,
        ABM_REMOVE, ABM_SETPOS, APPBARDATA,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetClassNameW, GetWindowLongPtrW, GetWindowRect, IsWindowVisible, IsZoomed,
        SetWindowLongPtrW, SetWindowPos, SystemParametersInfoW, GWL_EXSTYLE, GWL_STYLE,
        HWND_TOPMOST, SPI_GETWORKAREA, SWP_FRAMECHANGED, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
        SWP_NOZORDER, WS_CLIPCHILDREN, WS_CLIPSIBLINGS, WS_EX_LAYERED, WS_EX_NOACTIVATE,
        WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_POPUP, WS_VISIBLE,
    };

    static REGISTERED: OnceLock<Mutex<HashSet<isize>>> = OnceLock::new();

    fn reg_set() -> &'static Mutex<HashSet<isize>> {
        REGISTERED.get_or_init(|| Mutex::new(HashSet::new()))
    }

    /// Strips Win32 caption/thickframe styles to pure `WS_POPUP` so Windows NEVER enforces
    /// `SM_CYMINTRACK` (~60px) minimum height on our 30-DIP top bar, and applies `WS_EX_TOOLWINDOW`.
    pub fn make_dock_toolwindow(hwnd: isize, no_activate: bool) {
        unsafe {
            let h = hwnd as HWND;
            let cur_style = GetWindowLongPtrW(h, GWL_STYLE);
            let mut style = (WS_POPUP | WS_CLIPCHILDREN | WS_CLIPSIBLINGS) as isize;
            if (cur_style & (WS_VISIBLE as isize)) != 0 {
                style |= WS_VISIBLE as isize;
            }
            SetWindowLongPtrW(h, GWL_STYLE, style);

            let ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
            let mut next = ex | (WS_EX_TOOLWINDOW as isize);
            if no_activate {
                next |= WS_EX_NOACTIVATE as isize;
            }
            SetWindowLongPtrW(h, GWL_EXSTYLE, next);
            SetWindowPos(
                h,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
            );
        }
    }

    /// Sets exact physical pixel position & size on a `WS_POPUP` dock window (zero min-height clamp).
    pub fn set_exact_bounds(hwnd: isize, x: i32, y: i32, w: i32, h: i32) {
        unsafe {
            SetWindowPos(
                hwnd as HWND,
                HWND_TOPMOST,
                x,
                y,
                w.max(1),
                h.max(1),
                SWP_NOACTIVATE | SWP_FRAMECHANGED,
            );
        }
    }

    pub fn set_click_through(hwnd: isize, enabled: bool) {
        unsafe {
            let h = hwnd as HWND;
            let ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
            let next = if enabled {
                ex | (WS_EX_LAYERED as isize) | (WS_EX_TRANSPARENT as isize)
            } else {
                ex & !(WS_EX_TRANSPARENT as isize)
            };
            SetWindowLongPtrW(h, GWL_EXSTYLE, next);
        }
    }

    /// Reserves an edge of the primary monitor work area via SHAppBarMessage and positions the HWND.
    /// `edge`: "top" | "left" | "right" | "bottom". Coordinates are in physical screen pixels.
    pub fn reserve_edge(hwnd: isize, edge: &str, left: i32, top: i32, right: i32, bottom: i32) {
        let u_edge = match edge {
            "left" => ABE_LEFT,
            "right" => ABE_RIGHT,
            "bottom" => ABE_BOTTOM,
            _ => ABE_TOP,
        };
        unsafe {
            let h = hwnd as HWND;
            let mut abd: APPBARDATA = std::mem::zeroed();
            abd.cbSize = std::mem::size_of::<APPBARDATA>() as u32;
            abd.hWnd = h;
            abd.uCallbackMessage = 0x0400 + 42; // WM_USER + 42
            abd.uEdge = u_edge;
            abd.rc = RECT {
                left,
                top,
                right,
                bottom,
            };

            let is_new = if let Ok(mut set) = reg_set().lock() {
                set.insert(hwnd)
            } else {
                true
            };
            if is_new {
                SHAppBarMessage(ABM_NEW, &mut abd);
            }
            SHAppBarMessage(ABM_QUERYPOS, &mut abd);
            match u_edge {
                ABE_TOP => abd.rc.bottom = abd.rc.top + (bottom - top),
                ABE_BOTTOM => abd.rc.top = abd.rc.bottom - (bottom - top),
                ABE_LEFT => abd.rc.right = abd.rc.left + (right - left),
                ABE_RIGHT => abd.rc.left = abd.rc.right - (right - left),
                _ => {}
            }
            SHAppBarMessage(ABM_SETPOS, &mut abd);
            SetWindowPos(
                h,
                HWND_TOPMOST,
                abd.rc.left,
                abd.rc.top,
                (abd.rc.right - abd.rc.left).max(1),
                (abd.rc.bottom - abd.rc.top).max(1),
                SWP_NOACTIVATE | SWP_FRAMECHANGED,
            );
        }
    }

    /// Clamps existing maximized and overlapping normal windows cleanly into `SPI_GETWORKAREA`
    /// right after reserving an AppBar edge (matches `win-appbar.cjs` `RefitWindows`).
    pub fn refit_overlapping_windows(skip_hwnds: &[isize]) {
        struct Ctx<'a> {
            wa: RECT,
            skip: &'a [isize],
        }
        unsafe extern "system" fn enum_proc(h: HWND, lparam: LPARAM) -> BOOL {
            let ctx = &*(lparam as *const Ctx<'_>);
            if IsWindowVisible(h) == 0 {
                return 1;
            }
            let hv = h as isize;
            if ctx.skip.contains(&hv) {
                return 1;
            }
            let ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
            if (ex & (WS_EX_TOPMOST as isize)) != 0 || (ex & (WS_EX_TOOLWINDOW as isize)) != 0 {
                return 1;
            }
            let mut cloaked: u32 = 0;
            if DwmGetWindowAttribute(
                h,
                DWMWA_CLOAKED as u32,
                &mut cloaked as *mut u32 as *mut c_void,
                std::mem::size_of::<u32>() as u32,
            ) == 0
                && cloaked != 0
            {
                return 1;
            }
            let mut cls_buf = [0u16; 128];
            let cls_len = GetClassNameW(h, cls_buf.as_mut_ptr(), cls_buf.len() as i32);
            if cls_len > 0 {
                let cls = String::from_utf16_lossy(&cls_buf[..cls_len as usize]);
                if matches!(
                    cls.as_str(),
                    "Progman"
                        | "WorkerW"
                        | "Shell_TrayWnd"
                        | "Shell_SecondaryTrayWnd"
                        | "Windows.UI.Core.CoreWindow"
                ) {
                    return 1;
                }
            }
            let mut r: RECT = std::mem::zeroed();
            if GetWindowRect(h, &mut r) == 0 {
                return 1;
            }
            let rw = r.right - r.left;
            let rh = r.bottom - r.top;
            if rw < 300 || rh < 200 {
                return 1;
            }
            let wa = ctx.wa;
            let wa_w = wa.right - wa.left;
            let wa_h = wa.bottom - wa.top;
            let on_primary =
                r.left < wa.right && r.right > wa.left - 500 && r.top < wa.bottom + 200 && r.bottom > wa.top;
            if !on_primary {
                return 1;
            }
            if IsZoomed(h) != 0 {
                SetWindowPos(
                    h,
                    std::ptr::null_mut(),
                    wa.left,
                    wa.top,
                    wa_w,
                    wa_h,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
            } else if r.top < wa.top || r.left < wa.left || r.right > wa.right || r.bottom > wa.bottom {
                let mut nx = r.left.max(wa.left);
                let mut ny = r.top.max(wa.top);
                let nw = rw.min(wa_w);
                let nh = rh.min(wa_h);
                if nx + nw > wa.right {
                    nx = wa.left.max(wa.right - nw);
                }
                if ny + nh > wa.bottom {
                    ny = wa.top.max(wa.bottom - nh);
                }
                SetWindowPos(
                    h,
                    std::ptr::null_mut(),
                    nx,
                    ny,
                    nw,
                    nh,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
            }
            1
        }

        unsafe {
            let mut wa: RECT = std::mem::zeroed();
            if SystemParametersInfoW(SPI_GETWORKAREA, 0, &mut wa as *mut RECT as *mut c_void, 0) == 0 {
                return;
            }
            if (wa.right - wa.left) < 400 || (wa.bottom - wa.top) < 300 {
                return;
            }
            let ctx = Ctx {
                wa,
                skip: skip_hwnds,
            };
            EnumWindows(Some(enum_proc), &ctx as *const Ctx<'_> as LPARAM);
        }
    }

    pub fn unregister_edge(hwnd: isize) {
        let removed = if let Ok(mut set) = reg_set().lock() {
            set.remove(&hwnd)
        } else {
            false
        };
        if !removed {
            return;
        }
        unsafe {
            let mut abd: APPBARDATA = std::mem::zeroed();
            abd.cbSize = std::mem::size_of::<APPBARDATA>() as u32;
            abd.hWnd = hwnd as HWND;
            SHAppBarMessage(ABM_REMOVE, &mut abd);
        }
    }

    pub fn unregister_all() {
        let hwnds: Vec<isize> = if let Ok(mut set) = reg_set().lock() {
            set.drain().collect()
        } else {
            Vec::new()
        };
        for hwnd in hwnds {
            unsafe {
                let mut abd: APPBARDATA = std::mem::zeroed();
                abd.cbSize = std::mem::size_of::<APPBARDATA>() as u32;
                abd.hWnd = hwnd as HWND;
                SHAppBarMessage(ABM_REMOVE, &mut abd);
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Native Win32 Window List & Control (EnumWindows + DwmGetWindowAttribute)
// ---------------------------------------------------------------------------

pub fn list_open_windows() -> Value {
    #[cfg(windows)]
    {
        use std::ffi::c_void;
        use windows_sys::Win32::Foundation::{BOOL, HWND, LPARAM};
        use windows_sys::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            EnumWindows, GetForegroundWindow, GetWindowLongPtrW, GetWindowTextLengthW,
            GetWindowTextW, IsIconic, IsWindowVisible, GWL_EXSTYLE, WS_EX_TOOLWINDOW,
        };

        struct Ctx {
            fg: HWND,
            rows: Vec<Value>,
        }

        unsafe extern "system" fn enum_proc(hwnd: HWND, lparam: LPARAM) -> BOOL {
            let ctx = &mut *(lparam as *mut Ctx);
            if IsWindowVisible(hwnd) == 0 {
                return 1;
            }
            let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
            if (ex & (WS_EX_TOOLWINDOW as isize)) != 0 {
                return 1;
            }
            let mut cloaked: u32 = 0;
            let _ = DwmGetWindowAttribute(
                hwnd,
                DWMWA_CLOAKED as u32,
                &mut cloaked as *mut u32 as *mut c_void,
                std::mem::size_of::<u32>() as u32,
            );
            if cloaked != 0 {
                return 1;
            }
            let len = GetWindowTextLengthW(hwnd);
            if len <= 0 {
                return 1;
            }
            let mut buf = vec![0u16; (len + 1) as usize];
            let got = GetWindowTextW(hwnd, buf.as_mut_ptr(), buf.len() as i32);
            if got <= 0 {
                return 1;
            }
            let title = String::from_utf16_lossy(&buf[..got as usize]).trim().to_string();
            if title.is_empty() || title == "Program Manager" {
                return 1;
            }
            ctx.rows.push(json!({
                "hwnd": (hwnd as isize).to_string(),
                "title": title,
                "active": hwnd == ctx.fg,
                "minimized": IsIconic(hwnd) != 0,
            }));
            1
        }

        unsafe {
            let mut ctx = Ctx {
                fg: GetForegroundWindow(),
                rows: Vec::new(),
            };
            EnumWindows(Some(enum_proc), &mut ctx as *mut Ctx as LPARAM);
            return Value::Array(ctx.rows);
        }
    }
    Value::Array(Vec::new())
}

pub fn control_window(hwnd_str: &str, action: &str) -> bool {
    #[cfg(windows)]
    {
        use windows_sys::Win32::Foundation::HWND;
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            IsIconic, PostMessageW, SetForegroundWindow, ShowWindow, SW_MAXIMIZE, SW_MINIMIZE,
            SW_RESTORE, WM_CLOSE,
        };
        let Ok(raw) = hwnd_str.trim().parse::<isize>() else {
            return false;
        };
        let h = raw as HWND;
        unsafe {
            match action {
                "focus" => {
                    if IsIconic(h) != 0 {
                        ShowWindow(h, SW_RESTORE);
                    }
                    SetForegroundWindow(h) != 0
                }
                "minimize" => ShowWindow(h, SW_MINIMIZE) != 0,
                "maximize" => ShowWindow(h, SW_MAXIMIZE) != 0,
                "close" => PostMessageW(h, WM_CLOSE, 0, 0) != 0,
                _ => false,
            }
        }
    }
    #[cfg(not(windows))]
    {
        let _ = (hwnd_str, action);
        false
    }
}
