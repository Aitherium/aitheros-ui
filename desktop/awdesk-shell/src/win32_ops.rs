/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native OS integration for AitherOS Encasing Shell v0.4.0:
//! - Win32 AppBar (`SHAppBarMessage`) + `WS_POPUP` exact 30-DIP sizing + `RefitWindows`
//! - Win11 Virtual Desktops (Registry GUIDs + `SendInput` Win+Ctrl+Arrow/D)
//! - Win32 CoreAudio COM (`IAudioEndpointVolume` render volume/mute + capture mic mute)
//! - Win32 `WH_MOUSE_LL` low-level hook (M4+M5 Mouse Mode chord) + `GetCursorPos` edge hover
//! - Win32 `SetThreadExecutionState` Stay Awake + Pure Rust UDP Wake-on-LAN magic packets
//! - Native Start Menu Installed Apps scanner + Live Tailscale/AitherMesh status & ping
//! - Win32 `EnumWindows` + `DWMWA_CLOAKED` live window list & focus/min/max/close controls

use serde_json::{json, Value};
use std::collections::HashSet;
use std::fs;
use std::io::Read;
use std::net::UdpSocket;
use std::path::Path;
#[cfg(windows)]
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn run_hidden_timeout(bin: &str, args: &[&str], timeout: Duration) -> Option<String> {
    let mut cmd = Command::new(bin);
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let mut child = cmd.spawn().ok()?;
    let stdout = child.stdout.take();
    let reader = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut out) = stdout {
            let _ = out.read_to_end(&mut buf);
        }
        buf
    });
    let start = Instant::now();
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) => {
                if start.elapsed() >= timeout {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
                std::thread::sleep(Duration::from_millis(15));
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    };
    if !status.success() {
        return None;
    }
    let bytes = reader.join().ok()?;
    Some(String::from_utf8_lossy(&bytes).trim().to_string())
}

fn run_hidden(bin: &str, args: &[&str]) -> Option<String> {
    run_hidden_timeout(bin, args, Duration::from_millis(3500))
}

#[allow(dead_code)]
pub fn spawn_detached(bin: &str, args: &[&str]) {
    let mut cmd = Command::new(bin);
    cmd.args(args);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let _ = cmd.spawn();
}

#[allow(dead_code)]
pub fn is_safe_open_target(raw: &str) -> bool {
    let s = raw.trim();
    if s.is_empty() || s.len() > 1024 {
        return false;
    }
    if s.chars().any(|c| {
        c.is_control()
            || matches!(
                c,
                ';' | '|' | '&' | '^' | '>' | '<' | '`' | '$' | '"' | '%' | '\''
            )
    }) {
        return false;
    }
    let lower = s.to_ascii_lowercase();
    if lower.starts_with("http://")
        || lower.starts_with("https://")
        || lower.starts_with("ms-settings:")
        || lower.starts_with("ms-screenclip:")
    {
        if s.chars().any(|c| c.is_whitespace()) {
            return false;
        }
        if let Some(rest) = lower.strip_prefix("http://").or_else(|| lower.strip_prefix("https://")) {
            return !rest.is_empty() && !rest.starts_with('/');
        }
        return true;
    }
    // Preserve Start Menu .lnk shortcuts and local app targets for app.launch without cmd.exe
    if s.contains("..") {
        return false;
    }
    let p = Path::new(s);
    let is_shortcut = p
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case("lnk") || e.eq_ignore_ascii_case("exe"))
        .unwrap_or(false);
    let is_win_abs = s.len() >= 3
        && s.as_bytes()[0].is_ascii_alphabetic()
        && s.as_bytes()[1] == b':'
        && (s.as_bytes()[2] == b'\\' || s.as_bytes()[2] == b'/');
    is_shortcut && (p.is_absolute() || is_win_abs)
}

#[allow(dead_code)]
pub fn open_url(url: &str) {
    let clean = url.trim().to_string();
    if !is_safe_open_target(&clean) {
        return;
    }
    #[cfg(windows)]
    std::thread::spawn(move || unsafe {
        use windows_sys::Win32::System::Com::{
            CoInitializeEx, COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE,
        };
        use windows_sys::Win32::UI::Shell::ShellExecuteW;
        use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

        let _ = CoInitializeEx(
            std::ptr::null(),
            (COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE) as u32,
        );
        let op_w: Vec<u16> = "open\0".encode_utf16().collect();
        let mut target_w: Vec<u16> = clean.encode_utf16().collect();
        target_w.push(0);
        ShellExecuteW(
            std::ptr::null_mut(),
            op_w.as_ptr(),
            target_w.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            SW_SHOWNORMAL,
        );
    });
    #[cfg(not(windows))]
    spawn_detached("xdg-open", &[&clean]);
}

#[allow(dead_code)]
pub fn get_work_area(
    fallback_x: i32,
    fallback_y: i32,
    fallback_w: i32,
    fallback_h: i32,
) -> (i32, i32, i32, i32) {
    #[cfg(windows)]
    if let Some(wa) = appbar::get_effective_work_area(fallback_x, fallback_y, fallback_w, fallback_h) {
        return wa;
    }
    (fallback_x, fallback_y, fallback_w, fallback_h)
}

#[allow(dead_code)]
pub fn get_taskbar_top(mon_y: i32, mon_h: i32) -> i32 {
    #[cfg(windows)]
    {
        appbar::get_taskbar_top_phys(mon_y, mon_h)
    }
    #[cfg(not(windows))]
    {
        mon_y + mon_h
    }
}

#[allow(dead_code)]
pub fn open_files() {
    #[cfg(windows)]
    spawn_detached("explorer.exe", &[]);
    #[cfg(not(windows))]
    spawn_detached("xdg-open", &["."]);
}

#[allow(dead_code)]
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

#[allow(dead_code)]
pub fn open_osk() {
    #[cfg(windows)]
    std::thread::spawn(|| unsafe {
        use windows_sys::Win32::System::Com::{
            CoInitializeEx, COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE,
        };
        use windows_sys::Win32::UI::Shell::ShellExecuteW;
        use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

        let _ = CoInitializeEx(
            std::ptr::null(),
            (COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE) as u32,
        );
        let op_w: Vec<u16> = "open\0".encode_utf16().collect();
        let tgt_w: Vec<u16> = "osk.exe\0".encode_utf16().collect();
        ShellExecuteW(
            std::ptr::null_mut(),
            op_w.as_ptr(),
            tgt_w.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            SW_SHOWNORMAL,
        );
    });
}

#[allow(dead_code)]
pub fn open_magnify() {
    #[cfg(windows)]
    std::thread::spawn(|| unsafe {
        use windows_sys::Win32::System::Com::{
            CoInitializeEx, COINIT_APARTMENTTHREADED, COINIT_DISABLE_OLE1DDE,
        };
        use windows_sys::Win32::UI::Shell::ShellExecuteW;
        use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

        let _ = CoInitializeEx(
            std::ptr::null(),
            (COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE) as u32,
        );
        let op_w: Vec<u16> = "open\0".encode_utf16().collect();
        let tgt_w: Vec<u16> = "Magnify.exe\0".encode_utf16().collect();
        ShellExecuteW(
            std::ptr::null_mut(),
            op_w.as_ptr(),
            tgt_w.as_ptr(),
            std::ptr::null(),
            std::ptr::null(),
            SW_SHOWNORMAL,
        );
    });
    #[cfg(not(windows))]
    {
        spawn_detached("awnix-magnify", &["toggle"]);
    }
}

#[allow(dead_code)]
pub fn open_snip() {
    #[cfg(windows)]
    open_url("ms-screenclip:");
    #[cfg(not(windows))]
    spawn_detached("grim", &[]);
}

#[allow(dead_code)]
pub fn lock_workstation() {
    #[cfg(windows)]
    spawn_detached("rundll32.exe", &["user32.dll,LockWorkStation"]);
    #[cfg(not(windows))]
    spawn_detached("loginctl", &["lock-session"]);
}

#[allow(dead_code)]
pub fn sleep_workstation() {
    #[cfg(windows)]
    spawn_detached("rundll32.exe", &["powrprof.dll,SetSuspendState", "0,1,0"]);
    #[cfg(not(windows))]
    spawn_detached("systemctl", &["suspend"]);
}

#[allow(dead_code)]
pub fn hibernate_workstation() {
    #[cfg(windows)]
    spawn_detached("shutdown.exe", &["/h"]);
    #[cfg(not(windows))]
    spawn_detached("systemctl", &["hibernate"]);
}

#[allow(dead_code)]
pub fn open_power_settings() {
    #[cfg(windows)]
    open_url("ms-settings:powersleep");
}

#[allow(dead_code)]
pub fn set_stay_awake(enabled: bool) -> bool {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::System::Power::{
            SetThreadExecutionState, ES_CONTINUOUS, ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED,
        };
        let flags = if enabled {
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
        } else {
            ES_CONTINUOUS
        };
        SetThreadExecutionState(flags) != 0
    }
    #[cfg(not(windows))]
    {
        enabled
    }
}

#[allow(dead_code)]
pub fn toggle_fairies_companion() -> bool {
    #[cfg(windows)]
    {
        // If FAIRIES.exe is already running, close it; otherwise launch our zero-Electron Rust FAIRIES.exe
        if let Some(list) = run_hidden("tasklist.exe", &["/FI", "IMAGENAME eq FAIRIES.exe", "/NH"]) {
            if list.to_ascii_lowercase().contains("fairies.exe") {
                let _ = run_hidden("taskkill.exe", &["/IM", "FAIRIES.exe", "/F"]);
                return false;
            }
        }
        let candidates = [
            r"C:\AitherOS-Data\Steamworks\builds\fairies-5986450-rust\windows\FAIRIES.exe",
            r"C:\AitherOS-Data\awdesk-rust\FAIRIES.exe",
            r"C:\AitherOS-Data\Steamworks\builds\fairies-5986450-rust\win64\FAIRIES.exe",
        ];
        for c in candidates {
            if Path::new(c).is_file() {
                spawn_detached(c, &[]);
                return true;
            }
        }
        open_url("https://aitherium.com/?app=fairies");
        return true;
    }
    #[cfg(not(windows))]
    false
}

// ---------------------------------------------------------------------------
// Fleet Wake-on-LAN (Pure Rust UDP port 9 Magic Packet, ~/.aither/wol-hosts.json)
// ---------------------------------------------------------------------------

pub fn load_wol_hosts(aither_home: &Path) -> Vec<Value> {
    let p = aither_home.join("wol-hosts.json");
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            if let Some(arr) = v.as_array() {
                if !arr.is_empty() {
                    return arr.clone();
                }
            } else if let Some(arr) = v.get("hosts").and_then(|x| x.as_array()) {
                if !arr.is_empty() {
                    return arr.clone();
                }
            }
        }
    }
    vec![
        json!({ "name": "awnix0", "mac": "9C:BF:0D:02:47:DD", "broadcast": "255.255.255.255" }),
        json!({ "name": "garg-jason", "mac": "9C:BF:0D:02:47:DE", "broadcast": "255.255.255.255" }),
        json!({ "name": "DESKTOP-EG38V5F", "mac": "A0:AD:9F:87:32:E9", "broadcast": "255.255.255.255" }),
    ]
}

fn parse_mac(raw: &str) -> Option<[u8; 6]> {
    let hex: String = raw
        .chars()
        .filter(|c| c.is_ascii_hexdigit())
        .collect();
    if hex.len() != 12 {
        return None;
    }
    let mut out = [0u8; 6];
    for i in 0..6 {
        out[i] = u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16).ok()?;
    }
    Some(out)
}

pub fn send_wol_magic_packet(aither_home: &Path, target: &str) -> Value {
    let hosts = load_wol_hosts(aither_home);
    let needle = target.trim().to_lowercase();
    let (name, mac_str, bcast) = hosts
        .iter()
        .find_map(|h| {
            let n = h.get("name").and_then(|x| x.as_str()).unwrap_or("");
            let m = h.get("mac").and_then(|x| x.as_str()).unwrap_or("");
            if n.to_lowercase() == needle || m.to_lowercase() == needle {
                let b = h
                    .get("broadcast")
                    .and_then(|x| x.as_str())
                    .unwrap_or("255.255.255.255");
                Some((n.to_string(), m.to_string(), b.to_string()))
            } else {
                None
            }
        })
        .unwrap_or_else(|| (target.to_string(), target.to_string(), "255.255.255.255".to_string()));

    let Some(mac_bytes) = parse_mac(&mac_str) else {
        return json!({ "ok": false, "error": format!("Unknown or invalid WoL target: {target}") });
    };

    let mut packet = [0xFFu8; 102];
    for i in 0..16 {
        packet[6 + i * 6..12 + i * 6].copy_from_slice(&mac_bytes);
    }

    match UdpSocket::bind("0.0.0.0:0") {
        Ok(sock) => {
            let _ = sock.set_broadcast(true);
            match sock.send_to(&packet, format!("{bcast}:9")) {
                Ok(_) => json!({ "ok": true, "target": name, "mac": mac_str, "broadcast": bcast }),
                Err(e) => json!({ "ok": false, "error": format!("UDP send failed: {e}") }),
            }
        }
        Err(e) => json!({ "ok": false, "error": format!("UDP bind failed: {e}") }),
    }
}

// ---------------------------------------------------------------------------
// Installed Windows Apps Scanner (Start Menu .lnk walk, <5ms)
// ---------------------------------------------------------------------------

#[cfg(windows)]
fn walk_lnk_dir(dir: &Path, depth: usize, out: &mut Vec<Value>, seen: &mut HashSet<String>) {
    if depth > 3 || out.len() >= 180 {
        return;
    }
    let Ok(rd) = fs::read_dir(dir) else { return };
    for entry in rd.flatten() {
        let path = entry.path();
        if path.is_dir() {
            walk_lnk_dir(&path, depth + 1, out, seen);
        } else if path
            .extension()
            .and_then(|e| e.to_str())
            .map(|e| e.eq_ignore_ascii_case("lnk"))
            .unwrap_or(false)
        {
            let name = path
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or("")
                .trim()
                .to_string();
            let low = name.to_lowercase();
            if name.is_empty()
                || low.contains("uninstall")
                || low.contains("readme")
                || low.contains("help")
                || !seen.insert(low)
            {
                continue;
            }
            out.push(json!({
                "name": name,
                "label": name,
                "kind": "lnk",
                "target": path.to_string_lossy(),
                "category": "Installed App"
            }));
        }
    }
}

pub fn scan_installed_apps() -> Value {
    let mut apps: Vec<Value> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    #[cfg(windows)]
    {
        if let Ok(pd) = std::env::var("PROGRAMDATA") {
            let d = PathBuf::from(pd).join(r"Microsoft\Windows\Start Menu\Programs");
            walk_lnk_dir(&d, 0, &mut apps, &mut seen);
        }
        if let Ok(ad) = std::env::var("APPDATA") {
            let d = PathBuf::from(ad).join(r"Microsoft\Windows\Start Menu\Programs");
            walk_lnk_dir(&d, 0, &mut apps, &mut seen);
        }
    }
    #[cfg(not(windows))]
    {
        let _ = (&mut apps, &mut seen);
    }
    apps.sort_by(|a, b| {
        let an = a.get("name").and_then(|x| x.as_str()).unwrap_or("");
        let bn = b.get("name").and_then(|x| x.as_str()).unwrap_or("");
        an.to_lowercase().cmp(&bn.to_lowercase())
    });
    Value::Array(apps)
}

// ---------------------------------------------------------------------------
// Live Tailscale / AitherMesh Status, Ping, and Actions
// ---------------------------------------------------------------------------

pub fn read_mesh_status() -> Value {
    let raw = run_hidden("tailscale", &["status", "--json"]).or_else(|| {
        #[cfg(windows)]
        {
            run_hidden(
                "wsl.exe",
                &[
                    "-d",
                    "awnix",
                    "-u",
                    "root",
                    "--",
                    "podman",
                    "exec",
                    "aitheros-mesh-subnet-router",
                    "tailscale",
                    "status",
                    "--json",
                ],
            )
        }
        #[cfg(not(windows))]
        {
            run_hidden(
                "podman",
                &["exec", "aitheros-mesh-subnet-router", "tailscale", "status", "--json"],
            )
        }
    });

    let Some(txt) = raw else {
        return json!({
            "installed": false,
            "backend_state": "Offline",
            "self": null,
            "peers": [],
            "health": ["tailscale CLI / mesh router unavailable"]
        });
    };

    let Ok(ts) = serde_json::from_str::<Value>(&txt) else {
        return json!({
            "installed": true,
            "backend_state": "ParseError",
            "self": null,
            "peers": [],
            "health": []
        });
    };

    let backend_state = ts
        .get("BackendState")
        .and_then(|x| x.as_str())
        .unwrap_or("Running");
    let health = ts.get("Health").cloned().unwrap_or_else(|| json!([]));
    let s = ts.get("Self").cloned().unwrap_or_else(|| json!({}));
    let self_ip4 = s
        .get("TailscaleIPs")
        .and_then(|x| x.as_array())
        .and_then(|a| a.iter().filter_map(|v| v.as_str()).find(|ip| ip.contains('.')))
        .unwrap_or("");
    let self_obj = json!({
        "hostname": s.get("HostName").and_then(|x| x.as_str()).unwrap_or("localhost"),
        "ip4": self_ip4,
        "os": s.get("OS").and_then(|x| x.as_str()).unwrap_or("windows"),
        "online": s.get("Online").and_then(|x| x.as_bool()).unwrap_or(true),
        "tags": s.get("Tags").cloned().unwrap_or_else(|| json!([]))
    });

    let mut peers = Vec::new();
    if let Some(map) = ts.get("Peer").and_then(|x| x.as_object()) {
        for (_k, p) in map {
            let ip4 = p
                .get("TailscaleIPs")
                .and_then(|x| x.as_array())
                .and_then(|a| a.iter().filter_map(|v| v.as_str()).find(|ip| ip.contains('.')))
                .unwrap_or("");
            let online = p.get("Online").and_then(|x| x.as_bool()).unwrap_or(false);
            let cur = p.get("CurAddr").and_then(|x| x.as_str()).unwrap_or("");
            let rel = p.get("Relay").and_then(|x| x.as_str()).unwrap_or("");
            let link_mode = if !online {
                "offline"
            } else if !cur.is_empty() {
                "direct"
            } else if !rel.is_empty() {
                "relay"
            } else {
                "idle"
            };
            peers.push(json!({
                "hostname": p.get("HostName").and_then(|x| x.as_str()).unwrap_or("peer"),
                "ip4": ip4,
                "os": p.get("OS").and_then(|x| x.as_str()).unwrap_or(""),
                "online": online,
                "relay": rel,
                "link_mode": link_mode,
                "rx_bytes": p.get("RxBytes").and_then(|x| x.as_u64()).unwrap_or(0),
                "tx_bytes": p.get("TxBytes").and_then(|x| x.as_u64()).unwrap_or(0),
                "tags": p.get("Tags").cloned().unwrap_or_else(|| json!([]))
            }));
        }
    }
    peers.sort_by(|a, b| {
        let ao = a.get("online").and_then(|x| x.as_bool()).unwrap_or(false);
        let bo = b.get("online").and_then(|x| x.as_bool()).unwrap_or(false);
        bo.cmp(&ao)
    });

    json!({
        "installed": true,
        "backend_state": backend_state,
        "self": self_obj,
        "peers": peers,
        "health": health
    })
}

pub fn ping_mesh_peer(target: &str) -> Value {
    let clean = target.trim();
    if clean.is_empty() {
        return json!({ "ok": false, "error": "empty target" });
    }
    let out = run_hidden("tailscale", &["ping", "-c", "1", clean]).or_else(|| {
        #[cfg(windows)]
        {
            run_hidden(
                "wsl.exe",
                &[
                    "-d",
                    "awnix",
                    "-u",
                    "root",
                    "--",
                    "podman",
                    "exec",
                    "aitheros-mesh-subnet-router",
                    "tailscale",
                    "ping",
                    "-c",
                    "1",
                    clean,
                ],
            )
        }
        #[cfg(not(windows))]
        {
            run_hidden(
                "podman",
                &["exec", "aitheros-mesh-subnet-router", "tailscale", "ping", "-c", "1", clean],
            )
        }
    });
    if let Some(raw) = out {
        let via = if raw.contains("via DERP") { "relay" } else { "direct" };
        let rtt_ms = raw.split(" in ").nth(1).and_then(|s| {
            let num: String = s.chars().take_while(|c| c.is_ascii_digit() || *c == '.').collect();
            num.parse::<f64>().ok()
        });
        return json!({ "ok": true, "rtt_ms": rtt_ms, "via": via, "raw": raw });
    }
    json!({ "ok": false, "error": "timeout" })
}

pub fn run_mesh_action(action: &str) -> Value {
    let out = match action {
        "up" | "reconnect" => run_hidden("tailscale", &["up"]),
        "down" => run_hidden("tailscale", &["down"]),
        "netcheck" => run_hidden("tailscale", &["netcheck"]),
        _ => None,
    };
    json!({ "ok": out.is_some(), "output": out.unwrap_or_default() })
}

// ---------------------------------------------------------------------------
// GPU + System Memory Telemetry
// ---------------------------------------------------------------------------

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
        if let Ok(raw) = fs::read_to_string("/proc/meminfo") {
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

#[cfg(windows)]
mod nvml_gpu {
    use std::ffi::c_void;
    use std::sync::{Mutex, OnceLock};

    #[repr(C)]
    struct NvmlMemory {
        total: u64,
        free: u64,
        used: u64,
    }

    #[repr(C)]
    struct NvmlUtilization {
        gpu: u32,
        memory: u32,
    }

    type FnInit = unsafe extern "C" fn() -> i32;
    type FnGetHandle = unsafe extern "C" fn(u32, *mut *mut c_void) -> i32;
    type FnGetName = unsafe extern "C" fn(*mut c_void, *mut u8, u32) -> i32;
    type FnGetMem = unsafe extern "C" fn(*mut c_void, *mut NvmlMemory) -> i32;
    type FnGetUtil = unsafe extern "C" fn(*mut c_void, *mut NvmlUtilization) -> i32;
    type FnGetTemp = unsafe extern "C" fn(*mut c_void, u32, *mut u32) -> i32;

    #[link(name = "kernel32")]
    extern "system" {
        fn LoadLibraryW(lp_lib_file_name: *const u16) -> *mut c_void;
        fn GetProcAddress(h_module: *mut c_void, lp_proc_name: *const u8) -> *mut c_void;
    }

    struct NvmlSession {
        device: *mut c_void,
        name: String,
        get_mem: FnGetMem,
        get_util: FnGetUtil,
        get_temp: FnGetTemp,
    }

    unsafe impl Send for NvmlSession {}

    static NVML: OnceLock<Mutex<Option<NvmlSession>>> = OnceLock::new();

    unsafe fn init_once() -> Option<NvmlSession> {
        let dll_w: Vec<u16> = "nvml.dll\0".encode_utf16().collect();
        let lib = LoadLibraryW(dll_w.as_ptr());
        if lib.is_null() {
            return None;
        }
        let p_init = GetProcAddress(lib, b"nvmlInit_v2\0".as_ptr());
        let p_handle = GetProcAddress(lib, b"nvmlDeviceGetHandleByIndex_v2\0".as_ptr());
        let p_name = GetProcAddress(lib, b"nvmlDeviceGetName\0".as_ptr());
        let p_mem = GetProcAddress(lib, b"nvmlDeviceGetMemoryInfo\0".as_ptr());
        let p_util = GetProcAddress(lib, b"nvmlDeviceGetUtilizationRates\0".as_ptr());
        let p_temp = GetProcAddress(lib, b"nvmlDeviceGetTemperature\0".as_ptr());
        if p_init.is_null()
            || p_handle.is_null()
            || p_name.is_null()
            || p_mem.is_null()
            || p_util.is_null()
            || p_temp.is_null()
        {
            return None;
        }
        let init_fn: FnInit = std::mem::transmute(p_init);
        if init_fn() != 0 {
            return None;
        }
        let get_handle: FnGetHandle = std::mem::transmute(p_handle);
        let mut device: *mut c_void = std::ptr::null_mut();
        if get_handle(0, &mut device) != 0 || device.is_null() {
            return None;
        }
        let get_name: FnGetName = std::mem::transmute(p_name);
        let mut name_buf = [0u8; 96];
        let name = if get_name(device, name_buf.as_mut_ptr(), name_buf.len() as u32) == 0 {
            let end = name_buf.iter().position(|&b| b == 0).unwrap_or(name_buf.len());
            String::from_utf8_lossy(&name_buf[..end])
                .trim()
                .trim_start_matches("NVIDIA GeForce ")
                .trim_start_matches("NVIDIA ")
                .to_string()
        } else {
            String::new()
        };
        Some(NvmlSession {
            device,
            name,
            get_mem: std::mem::transmute(p_mem),
            get_util: std::mem::transmute(p_util),
            get_temp: std::mem::transmute(p_temp),
        })
    }

    pub fn query() -> Option<(String, u64, u64, u64, u64)> {
        let lock = NVML.get_or_init(|| Mutex::new(unsafe { init_once() }));
        let guard = lock.lock().ok()?;
        let sess = guard.as_ref()?;
        let mut mem = NvmlMemory {
            total: 0,
            free: 0,
            used: 0,
        };
        let mut util = NvmlUtilization { gpu: 0, memory: 0 };
        let mut temp: u32 = 0;
        unsafe {
            let _ = (sess.get_mem)(sess.device, &mut mem);
            let _ = (sess.get_util)(sess.device, &mut util);
            let _ = (sess.get_temp)(sess.device, 0, &mut temp);
        }
        let vram_used = mem.used / (1024 * 1024);
        let vram_tot = mem.total / (1024 * 1024);
        Some((
            sess.name.clone(),
            vram_used,
            vram_tot,
            util.gpu as u64,
            temp as u64,
        ))
    }
}

/// Fast, zero-subprocess host memory/CPU telemetry snapshot (<0.1ms) used as an immediate
/// non-blocking placeholder while persistent NVML/GPU polling completes off the UI thread.
pub fn read_host_telemetry_fast(awsh_ok: bool) -> Value {
    let (ram_used, ram_tot, ram_pct) = read_system_memory();
    let ram_tot_gb = format!("{:.1}", (ram_tot as f64) / 1_073_741_824.0);
    let ram_used_gb = format!("{:.1}", (ram_used as f64) / 1_073_741_824.0);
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
        "gpuName": "",
        "vramUsed": 0,
        "vramTot": 0,
        "gpuUtil": 0,
        "gpuTemp": 0,
        "awshOk": awsh_ok,
        "procs": []
    })
}

pub fn read_host_telemetry(awsh_ok: bool) -> Value {
    let (ram_used, ram_tot, ram_pct) = read_system_memory();
    let ram_tot_gb = format!("{:.1}", (ram_tot as f64) / 1_073_741_824.0);
    let ram_used_gb = format!("{:.1}", (ram_used as f64) / 1_073_741_824.0);

    #[cfg(windows)]
    let nv = nvml_gpu::query().or_else(|| {
        run_hidden_timeout(
            "nvidia-smi",
            &[
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            Duration::from_millis(2500),
        )
        .and_then(|s| parse_nvidia_smi_csv(&s))
    });
    #[cfg(not(windows))]
    let nv = run_hidden_timeout(
        "nvidia-smi",
        &[
            "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        Duration::from_millis(2500),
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

/// Read Windows Accessibility `TextScaleFactor` (`HKCU\Software\Microsoft\Accessibility\TextScaleFactor`),
/// returned as a multiplier in `[1.0, 2.5]` (e.g., `160` -> `1.60`, default `1.0`).
/// WebView2 multiplies display scale by `TextScaleFactor`, so awdesk-shell compensates via
/// `webview.zoom(1.0 / read_windows_text_scale_factor())`.
pub fn read_windows_text_scale_factor() -> f64 {
    #[cfg(windows)]
    {
        if let Some(bytes) = reg_read_bytes(r"Software\Microsoft\Accessibility", "TextScaleFactor") {
            if bytes.len() >= 4 {
                let raw = u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]);
                if raw >= 100 {
                    return (raw as f64 / 100.0).clamp(1.0, 2.5);
                }
            }
        }
        1.0
    }
    #[cfg(not(windows))]
    {
        1.0
    }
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
    let _delta = (target_one_based.max(1) as isize) - cur_one_based;
    #[cfg(windows)]
    if _delta != 0 {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
            VK_CONTROL, VK_LEFT, VK_LWIN, VK_RIGHT,
        };
        let arrow = if _delta > 0 { VK_RIGHT } else { VK_LEFT };
        let steps = _delta.unsigned_abs().min(12);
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

pub fn send_input_key(name: &str) -> bool {
    let clean = name.trim().to_ascii_lowercase();
    #[cfg(windows)]
    {
        use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
            VK_BACK, VK_CONTROL, VK_DOWN, VK_END, VK_ESCAPE, VK_F11, VK_HOME, VK_LEFT,
            VK_MEDIA_PLAY_PAUSE, VK_RETURN, VK_RIGHT, VK_SPACE, VK_TAB, VK_UP,
        };
        match clean.as_str() {
            "backspace" => send_key_chord(&[VK_BACK]),
            "copy" => send_key_chord(&[VK_CONTROL, b'C' as u16]),
            "cut" => send_key_chord(&[VK_CONTROL, b'X' as u16]),
            "paste" => send_key_chord(&[VK_CONTROL, b'V' as u16]),
            "select_all" => send_key_chord(&[VK_CONTROL, b'A' as u16]),
            "undo" => send_key_chord(&[VK_CONTROL, b'Z' as u16]),
            "down" => send_key_chord(&[VK_DOWN]),
            "up" => send_key_chord(&[VK_UP]),
            "left" => send_key_chord(&[VK_LEFT]),
            "right" => send_key_chord(&[VK_RIGHT]),
            "home" => send_key_chord(&[VK_HOME]),
            "end" => send_key_chord(&[VK_END]),
            "enter" => send_key_chord(&[VK_RETURN]),
            "escape" => send_key_chord(&[VK_ESCAPE]),
            "space" => send_key_chord(&[VK_SPACE]),
            "tab" => send_key_chord(&[VK_TAB]),
            "f11" => send_key_chord(&[VK_F11]),
            "media.playpause" | "playpause" => send_key_chord(&[VK_MEDIA_PLAY_PAUSE]),
            _ => return false,
        }
        true
    }
    #[cfg(not(windows))]
    {
        matches!(
            clean.as_str(),
            "backspace"
                | "copy"
                | "cut"
                | "paste"
                | "select_all"
                | "undo"
                | "down"
                | "up"
                | "left"
                | "right"
                | "home"
                | "end"
                | "enter"
                | "escape"
                | "space"
                | "tab"
                | "f11"
                | "media.playpause"
                | "playpause"
        )
    }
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
// Native Win32 AppBar Work-Area Reservation, Cursor Pos, & WH_MOUSE_LL Hook
// ---------------------------------------------------------------------------

#[cfg(windows)]
pub mod appbar {
    use std::collections::HashMap;
    use std::ffi::c_void;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::{Mutex, OnceLock};
    use windows_sys::Win32::Foundation::{BOOL, HWND, LPARAM, LRESULT, POINT, RECT, WPARAM};
    use windows_sys::Win32::Graphics::Dwm::{
        DwmGetWindowAttribute, DwmSetWindowAttribute, DWMWA_BORDER_COLOR, DWMWA_CLOAKED,
        DWMWA_COLOR_NONE,
    };
    use windows_sys::Win32::UI::Shell::{
        SHAppBarMessage, ABE_BOTTOM, ABE_LEFT, ABE_RIGHT, ABE_TOP, ABM_GETSTATE, ABM_NEW,
        ABM_QUERYPOS, ABM_REMOVE, ABM_SETPOS, ABS_AUTOHIDE, APPBARDATA,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        CallNextHookEx, CallWindowProcW, EnumWindows, FindWindowW, GetClassNameW, GetClientRect,
        GetCursorPos, GetMessageW, GetWindowLongPtrW, GetWindowRect, GetWindowTextLengthW,
        GetWindowThreadProcessId, IsIconic, IsWindowVisible, IsZoomed, SetLayeredWindowAttributes,
        SetWindowLongPtrW, SetWindowPos, SetWindowsHookExW, SystemParametersInfoW, GWLP_WNDPROC,
        GWL_EXSTYLE, HWND_TOPMOST, LWA_ALPHA, MSG, MSLLHOOKSTRUCT, SPI_GETWORKAREA,
        SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, WH_MOUSE_LL, WM_ERASEBKGND,
        WM_NCDESTROY, WM_XBUTTONDOWN, WM_XBUTTONUP, WNDPROC, WS_EX_LAYERED, WS_EX_NOACTIVATE,
        WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT,
    };

    const SWP_ASYNCWINDOWPOS: u32 = 0x4000;
    const GW_OWNER: u32 = 4;

    #[link(name = "gdi32")]
    extern "system" {
        fn CreateSolidBrush(color: u32) -> isize;
    }
    #[link(name = "user32")]
    extern "system" {
        fn FillRect(hdc: isize, lprc: *const RECT, hbr: isize) -> i32;
        fn IsHungAppWindow(hwnd: HWND) -> BOOL;
        fn GetWindow(hwnd: HWND, u_cmd: u32) -> HWND;
    }

    static DARK_ORIG_WNDPROC: OnceLock<Mutex<HashMap<isize, isize>>> = OnceLock::new();
    static DARK_OBSIDIAN_BRUSH: OnceLock<isize> = OnceLock::new();

    unsafe extern "system" fn dark_erase_wndproc(
        hwnd: HWND,
        msg: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        let key = hwnd as isize;
        if msg == WM_ERASEBKGND {
            let mut rc: RECT = std::mem::zeroed();
            if GetClientRect(hwnd, &mut rc) != 0 {
                let brush = *DARK_OBSIDIAN_BRUSH.get_or_init(|| CreateSolidBrush(0x000B_0807));
                if brush != 0 {
                    FillRect(wparam as isize, &rc, brush);
                    return 1;
                }
            }
        }
        let orig = DARK_ORIG_WNDPROC
            .get()
            .and_then(|m| m.lock().ok())
            .and_then(|mut g| {
                if msg == WM_NCDESTROY {
                    g.remove(&key)
                } else {
                    g.get(&key).copied()
                }
            })
            .unwrap_or(0);
        if orig != 0 {
            let proc: WNDPROC = std::mem::transmute(orig);
            CallWindowProcW(proc, hwnd, msg, wparam, lparam)
        } else {
            0
        }
    }

    static REGISTERED: OnceLock<Mutex<HashMap<isize, (u32, i32, i32, i32, i32)>>> = OnceLock::new();
    static M4_DOWN: AtomicBool = AtomicBool::new(false);
    static M5_DOWN: AtomicBool = AtomicBool::new(false);
    static CHORD_FIRED: AtomicBool = AtomicBool::new(false);
    static CHORD_CALLBACK: OnceLock<Mutex<Option<Box<dyn Fn() + Send + 'static>>>> = OnceLock::new();

    fn reg_map() -> &'static Mutex<HashMap<isize, (u32, i32, i32, i32, i32)>> {
        REGISTERED.get_or_init(|| Mutex::new(HashMap::new()))
    }

    pub fn get_work_area() -> Option<(i32, i32, i32, i32)> {
        unsafe {
            let mut wa: RECT = std::mem::zeroed();
            if SystemParametersInfoW(SPI_GETWORKAREA, 0, &mut wa as *mut RECT as *mut c_void, 0) != 0
            {
                let w = wa.right - wa.left;
                let h = wa.bottom - wa.top;
                if w >= 320 && h >= 240 {
                    return Some((wa.left, wa.top, w, h));
                }
            }
            None
        }
    }

    /// Returns the monitor's usable bottom Y right above the Windows Taskbar (never
    /// affected by our own `ABE_BOTTOM` AppBar reservation, preventing recursive shrink).
    pub fn get_taskbar_top_phys(mon_y: i32, mon_h: i32) -> i32 {
        let mon_bottom = mon_y + mon_h;
        unsafe {
            let mut abd: APPBARDATA = std::mem::zeroed();
            abd.cbSize = std::mem::size_of::<APPBARDATA>() as u32;
            let state = SHAppBarMessage(ABM_GETSTATE, &mut abd);
            let tb_autohide = (state & (ABS_AUTOHIDE as usize)) != 0;
            if tb_autohide {
                return (mon_bottom - 4).max(mon_y + 240);
            }
            let cls: Vec<u16> = "Shell_TrayWnd\0".encode_utf16().collect();
            let tray = FindWindowW(cls.as_ptr(), std::ptr::null());
            if !tray.is_null() && IsWindowVisible(tray) != 0 {
                let mut tr: RECT = std::mem::zeroed();
                if GetWindowRect(tray, &mut tr) != 0
                    && tr.top > mon_y + 300
                    && tr.top < mon_bottom
                    && tr.bottom >= mon_bottom - 8
                {
                    return tr.top;
                }
            }
        }
        get_work_area()
            .map(|(_x, y, _w, h)| (y + h).min(mon_bottom))
            .unwrap_or(mon_bottom)
    }

    /// Returns the usable desktop work area clamped cleanly above a visible non-autohide
    /// Windows taskbar, or leaving a crisp 4px hover margin at the bottom edge when the
    /// taskbar is set to auto-hide so panels never trap taskbar reveal or clip underneath.
    pub fn get_effective_work_area(
        mon_x: i32,
        mon_y: i32,
        mon_w: i32,
        mon_h: i32,
    ) -> Option<(i32, i32, i32, i32)> {
        let (x, y, w, mut h) = get_work_area()?;
        let mon_bottom = mon_y + mon_h;
        unsafe {
            let mut abd: APPBARDATA = std::mem::zeroed();
            abd.cbSize = std::mem::size_of::<APPBARDATA>() as u32;
            let state = SHAppBarMessage(ABM_GETSTATE, &mut abd);
            let tb_autohide = (state & (ABS_AUTOHIDE as usize)) != 0;
            if tb_autohide {
                if y + h >= mon_bottom {
                    h = (mon_bottom - 4 - y).max(240);
                }
            } else {
                let cls: Vec<u16> = "Shell_TrayWnd\0".encode_utf16().collect();
                let tray = FindWindowW(cls.as_ptr(), std::ptr::null());
                if !tray.is_null() && IsWindowVisible(tray) != 0 {
                    let mut tr: RECT = std::mem::zeroed();
                    if GetWindowRect(tray, &mut tr) != 0
                        && tr.top > mon_y + 300
                        && tr.top < y + h
                        && tr.bottom >= mon_bottom - 4
                    {
                        h = (tr.top - y).max(240);
                    }
                }
            }
        }
        let _ = (mon_x, mon_w);
        Some((x, y, w, h))
    }

    /// Applies Windows 11 dark immersive chrome + Obsidian border color + dark WM_ERASEBKGND
    /// subclass so resize, sidecar open, and menu open NEVER flash a white Win32 backdrop.
    pub fn set_dark_window_backdrop(hwnd: isize) {
        unsafe {
            let h = hwnd as HWND;
            let dark: u32 = 1;
            let _ = DwmSetWindowAttribute(
                h,
                20, // DWMWA_USE_IMMERSIVE_DARK_MODE
                &dark as *const u32 as *const c_void,
                std::mem::size_of::<u32>() as u32,
            );
            let border_bgr: u32 = 0x004A_3226; // #26324A in 0x00BBGGRR
            let _ = DwmSetWindowAttribute(
                h,
                34, // DWMWA_BORDER_COLOR
                &border_bgr as *const u32 as *const c_void,
                std::mem::size_of::<u32>() as u32,
            );
            let caption_bgr: u32 = 0x000B_0807; // #07080B in 0x00BBGGRR
            let _ = DwmSetWindowAttribute(
                h,
                35, // DWMWA_CAPTION_COLOR
                &caption_bgr as *const u32 as *const c_void,
                std::mem::size_of::<u32>() as u32,
            );
            let round: u32 = 2; // DWMWCP_ROUND
            let _ = DwmSetWindowAttribute(
                h,
                33, // DWMWA_WINDOW_CORNER_PREFERENCE
                &round as *const u32 as *const c_void,
                std::mem::size_of::<u32>() as u32,
            );
            // Install per-HWND dark WM_ERASEBKGND subclass (leaves shared tao WNDCLASS untouched for transparent windows)
            let map = DARK_ORIG_WNDPROC.get_or_init(|| Mutex::new(HashMap::new()));
            if let Ok(mut g) = map.lock() {
                if !g.contains_key(&hwnd) {
                    let prev = SetWindowLongPtrW(h, GWLP_WNDPROC, dark_erase_wndproc as *const () as isize);
                    if prev != 0 {
                        g.insert(hwnd, prev);
                    }
                }
            }
        }
    }

    pub fn get_cursor_pos() -> Option<(i32, i32)> {
        unsafe {
            let mut pt: POINT = std::mem::zeroed();
            if GetCursorPos(&mut pt) != 0 {
                Some((pt.x, pt.y))
            } else {
                None
            }
        }
    }

    /// True while the primary (left) mouse button is physically held down — used so
    /// auto-hide never collapses a rail while the user is drag-resizing its border or
    /// selecting text inside it.
    pub fn is_left_mouse_down() -> bool {
        unsafe {
            use windows_sys::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, VK_LBUTTON};
            (GetAsyncKeyState(VK_LBUTTON as i32) as u16 & 0x8000) != 0
        }
    }

    unsafe extern "system" fn mouse_ll_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
        if code >= 0 && lparam != 0 {
            let info = &*(lparam as *const MSLLHOOKSTRUCT);
            let xbtn = ((info.mouseData >> 16) & 0xFFFF) as u16;
            match wparam as u32 {
                WM_XBUTTONDOWN => {
                    if xbtn == 1 {
                        M4_DOWN.store(true, Ordering::Relaxed);
                    } else if xbtn == 2 {
                        M5_DOWN.store(true, Ordering::Relaxed);
                    }
                    if M4_DOWN.load(Ordering::Relaxed)
                        && M5_DOWN.load(Ordering::Relaxed)
                        && !CHORD_FIRED.swap(true, Ordering::SeqCst)
                    {
                        if let Some(lock) = CHORD_CALLBACK.get() {
                            if let Ok(guard) = lock.lock() {
                                if let Some(ref cb) = *guard {
                                    cb();
                                }
                            }
                        }
                    }
                }
                WM_XBUTTONUP => {
                    if xbtn == 1 {
                        M4_DOWN.store(false, Ordering::Relaxed);
                    } else if xbtn == 2 {
                        M5_DOWN.store(false, Ordering::Relaxed);
                    }
                    if !M4_DOWN.load(Ordering::Relaxed) || !M5_DOWN.load(Ordering::Relaxed) {
                        CHORD_FIRED.store(false, Ordering::SeqCst);
                    }
                }
                _ => {}
            }
        }
        CallNextHookEx(std::ptr::null_mut(), code, wparam, lparam)
    }

    /// Spawns a dedicated Win32 `WH_MOUSE_LL` message-pump thread that detects M4+M5 chord presses.
    pub fn start_m4_m5_mouse_hook<F: Fn() + Send + 'static>(on_chord: F) {
        let lock = CHORD_CALLBACK.get_or_init(|| Mutex::new(None));
        if let Ok(mut g) = lock.lock() {
            *g = Some(Box::new(on_chord));
        }
        std::thread::spawn(|| unsafe {
            let hook = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_ll_proc), std::ptr::null_mut(), 0);
            if hook.is_null() {
                return;
            }
            let mut msg: MSG = std::mem::zeroed();
            while GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {}
        });
    }

    pub fn make_dock_toolwindow(hwnd: isize, no_activate: bool) {
        unsafe {
            let h = hwnd as HWND;
            // Preserve tao's frameless undecorated + DWM per-pixel alpha style;
            // never overwrite GWL_STYLE or fire SWP_FRAMECHANGED (which forces Windows
            // to paint a classic non-client title bar over transparent WebView2 surfaces).
            if no_activate {
                let ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
                let next = ex | (WS_EX_NOACTIVATE as isize);
                SetWindowLongPtrW(h, GWL_EXSTYLE, next);
            }
            SetWindowPos(
                h,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }

    pub fn set_exact_bounds(hwnd: isize, x: i32, y: i32, w: i32, h: i32) {
        unsafe {
            SetWindowPos(
                hwnd as HWND,
                HWND_TOPMOST,
                x,
                y,
                w.max(1),
                h.max(1),
                SWP_NOACTIVATE,
            );
        }
    }

    /// Disables Windows 11 DWM border and corner rounding on frameless transparent WebView2
    /// surfaces while preserving tao's `WM_NCCALCSIZE = 0` frameless style (never overwriting
    /// `GWL_STYLE` or firing `SWP_FRAMECHANGED`, which causes Windows to paint a classic titlebar).
    pub fn set_transparent_frameless_chrome(hwnd: isize) {
        unsafe {
            let h = hwnd as HWND;
            let none_color: u32 = DWMWA_COLOR_NONE;
            let _ = DwmSetWindowAttribute(
                h,
                DWMWA_BORDER_COLOR as u32,
                &none_color as *const u32 as *const c_void,
                std::mem::size_of::<u32>() as u32,
            );
            let no_round: u32 = 1; // DWMWCP_DONOTROUND
            let _ = DwmSetWindowAttribute(
                h,
                33, // DWMWA_WINDOW_CORNER_PREFERENCE
                &no_round as *const u32 as *const c_void,
                std::mem::size_of::<u32>() as u32,
            );
        }
    }

    pub fn set_click_through(hwnd: isize, enabled: bool) {
        unsafe {
            let h = hwnd as HWND;
            set_transparent_frameless_chrome(hwnd);
            let ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
            if enabled {
                let next = ex | (WS_EX_LAYERED as isize) | (WS_EX_TRANSPARENT as isize);
                SetWindowLongPtrW(h, GWL_EXSTYLE, next);
                let _ = SetLayeredWindowAttributes(h, 0, 255, LWA_ALPHA);
            } else {
                let next = ex & !((WS_EX_TRANSPARENT | WS_EX_LAYERED) as isize);
                SetWindowLongPtrW(h, GWL_EXSTYLE, next);
            }
        }
    }

    pub fn reserve_edge(hwnd: isize, edge: &str, left: i32, top: i32, right: i32, bottom: i32) {
        reserve_edge_with_bounds(
            hwnd, edge, left, top, right, bottom, left, top, right, bottom,
        );
    }

    /// Reserves a screen edge via Win32 `SHAppBarMessage(ABM_SETPOS)` using `(r_left..r_bottom)`
    /// while positioning the actual shell window at `(w_left..w_bottom)`.
    /// This lets a centered floating Hotbar reserve the full bottom monitor strip so maximized
    /// apps stop cleanly above it without overlapping Left/Right rails.
    #[allow(clippy::too_many_arguments)]
    pub fn reserve_edge_with_bounds(
        hwnd: isize,
        edge: &str,
        r_left: i32,
        r_top: i32,
        r_right: i32,
        r_bottom: i32,
        w_left: i32,
        w_top: i32,
        w_right: i32,
        w_bottom: i32,
    ) {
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
            abd.uCallbackMessage = 0x0400 + 42;
            abd.uEdge = u_edge;
            abd.rc = RECT {
                left: r_left,
                top: r_top,
                right: r_right,
                bottom: r_bottom,
            };

            let spec = (u_edge, r_left, r_top, r_right, r_bottom);
            let (is_new, needs_update) = if let Ok(mut map) = reg_map().lock() {
                match map.get(&hwnd).copied() {
                    Some(prev) if prev == spec => (false, false),
                    Some(_) => {
                        map.insert(hwnd, spec);
                        (false, true)
                    }
                    None => {
                        map.insert(hwnd, spec);
                        (true, true)
                    }
                }
            } else {
                (true, true)
            };
            if needs_update {
                if is_new {
                    SHAppBarMessage(ABM_NEW, &mut abd);
                }
                SHAppBarMessage(ABM_QUERYPOS, &mut abd);
                match u_edge {
                    ABE_TOP => {
                        abd.rc.top = r_top;
                        abd.rc.bottom = r_top + (r_bottom - r_top);
                    }
                    ABE_BOTTOM => {
                        abd.rc.bottom = r_bottom;
                        abd.rc.top = r_bottom - (r_bottom - r_top);
                    }
                    ABE_LEFT => {
                        abd.rc.top = r_top;
                        abd.rc.bottom = r_bottom;
                        abd.rc.right = abd.rc.left + (r_right - r_left);
                    }
                    ABE_RIGHT => {
                        abd.rc.top = r_top;
                        abd.rc.bottom = r_bottom;
                        abd.rc.left = abd.rc.right - (r_right - r_left);
                    }
                    _ => {}
                }
                SHAppBarMessage(ABM_SETPOS, &mut abd);
            }
            SetWindowPos(
                h,
                HWND_TOPMOST,
                w_left,
                w_top,
                (w_right - w_left).max(1),
                (w_bottom - w_top).max(1),
                SWP_NOACTIVATE,
            );
        }
    }

    pub fn refit_overlapping_windows(skip_hwnds: &[isize]) {
        // Never yank windows while the user is actively dragging/resizing with the mouse.
        if is_left_mouse_down() {
            return;
        }
        struct Ctx<'a> {
            wa: RECT,
            skip: &'a [isize],
            self_pid: u32,
        }
        unsafe extern "system" fn enum_proc(h: HWND, lparam: LPARAM) -> BOOL {
            let ctx = &*(lparam as *const Ctx<'_>);
            if IsWindowVisible(h) == 0 || IsIconic(h) != 0 || IsHungAppWindow(h) != 0 {
                return 1;
            }
            if !GetWindow(h, GW_OWNER).is_null() {
                return 1;
            }
            let mut win_pid: u32 = 0;
            GetWindowThreadProcessId(h, &mut win_pid);
            if win_pid == ctx.self_pid {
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
                // Skip untitled Chromium/WebView2 helper/dropdown/popup windows so we never
                // cross-process deadlock against msedgewebview2.exe surfaces.
                if cls.starts_with("Chrome_WidgetWin_") && GetWindowTextLengthW(h) <= 0 {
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
                // Only touch maximized windows when their frame actually overflows the
                // reserved WorkArea box (tolerating the standard 8px Windows DWM frame).
                let overflows = r.left < wa.left - 12
                    || r.top < wa.top - 12
                    || r.right > wa.right + 12
                    || r.bottom > wa.bottom + 12
                    || (wa.right - r.right) > 24
                    || (wa.bottom - r.bottom) > 24;
                if overflows {
                    SetWindowPos(
                        h,
                        std::ptr::null_mut(),
                        wa.left,
                        wa.top,
                        wa_w,
                        wa_h,
                        SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS,
                    );
                }
            } else if r.top < wa.top - 10
                || r.left < wa.left - 10
                || r.right > wa.right + 10
                || r.bottom > wa.bottom + 10
            {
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
                    SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS,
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
                self_pid: std::process::id(),
            };
            EnumWindows(Some(enum_proc), &ctx as *const Ctx<'_> as LPARAM);
        }
    }

    pub fn unregister_edge(hwnd: isize) -> bool {
        let removed = if let Ok(mut map) = reg_map().lock() {
            map.remove(&hwnd).is_some()
        } else {
            false
        };
        if !removed {
            return false;
        }
        unsafe {
            let mut abd: APPBARDATA = std::mem::zeroed();
            abd.cbSize = std::mem::size_of::<APPBARDATA>() as u32;
            abd.hWnd = hwnd as HWND;
            SHAppBarMessage(ABM_REMOVE, &mut abd);
        }
        true
    }

    pub fn unregister_all() {
        let hwnds: Vec<isize> = if let Ok(mut map) = reg_map().lock() {
            map.drain().map(|(h, _)| h).collect()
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

#[allow(dead_code)]
pub fn is_window_or_child_focused(hwnd: isize) -> bool {
    #[cfg(windows)]
    unsafe {
        use windows_sys::Win32::Foundation::HWND;
        use windows_sys::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, IsChild};
        let h = hwnd as HWND;
        if h.is_null() {
            return false;
        }
        let fg = GetForegroundWindow();
        if fg.is_null() {
            return false;
        }
        fg == h || IsChild(h, fg) != 0
    }
    #[cfg(not(windows))]
    {
        let _ = hwnd;
        false
    }
}

pub fn list_open_windows() -> Value {
    #[cfg(windows)]
    {
        use std::ffi::c_void;
        use windows_sys::Win32::Foundation::{BOOL, HWND, LPARAM};
        use windows_sys::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            EnumWindows, GetForegroundWindow, GetWindowLongPtrW, GetWindowTextLengthW,
            GetWindowTextW, GetWindowThreadProcessId, IsIconic, IsWindowVisible, GWL_EXSTYLE,
            WS_EX_TOOLWINDOW,
        };

        #[link(name = "user32")]
        extern "system" {
            fn IsHungAppWindow(hwnd: HWND) -> BOOL;
        }

        struct Ctx {
            fg: HWND,
            self_pid: u32,
            rows: Vec<Value>,
        }

        unsafe extern "system" fn enum_proc(hwnd: HWND, lparam: LPARAM) -> BOOL {
            let ctx = &mut *(lparam as *mut Ctx);
            if IsWindowVisible(hwnd) == 0 || IsHungAppWindow(hwnd) != 0 {
                return 1;
            }
            let mut win_pid: u32 = 0;
            GetWindowThreadProcessId(hwnd, &mut win_pid);
            if win_pid == ctx.self_pid {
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
            if title.is_empty()
                || title == "Program Manager"
                || title.starts_with("AitherOS ")
                || matches!(
                    title.as_str(),
                    "Aither Companion"
                        | "Aither Fairy"
                        | "Aither Quick Radial"
                        | "Aither Command Center"
                        | "AitherBrowser Menu"
                )
            {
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
                self_pid: std::process::id(),
                rows: Vec::new(),
            };
            EnumWindows(Some(enum_proc), &mut ctx as *mut Ctx as LPARAM);
            Value::Array(ctx.rows)
        }
    }
    #[cfg(not(windows))]
    {
        Value::Array(Vec::new())
    }
}

pub fn control_window(hwnd_str: &str, action: &str) -> bool {
    #[cfg(windows)]
    {
        use windows_sys::Win32::Foundation::HWND;
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            BringWindowToTop, GetForegroundWindow, GetWindowThreadProcessId, IsIconic,
            PostMessageW, SetForegroundWindow, ShowWindow, SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE,
            SW_SHOW, WM_CLOSE,
        };
        #[link(name = "kernel32")]
        extern "system" {
            fn GetCurrentThreadId() -> u32;
        }
        #[link(name = "user32")]
        extern "system" {
            fn AttachThreadInput(id_attach: u32, id_attach_to: u32, f_attach: i32) -> i32;
            fn AllowSetForegroundWindow(dw_process_id: u32) -> i32;
            fn IsHungAppWindow(hwnd: HWND) -> i32;
            fn ShowWindowAsync(hwnd: HWND, n_cmd_show: i32) -> i32;
        }
        let trimmed = hwnd_str.trim();
        let parsed = if let Some(hex) = trimmed
            .strip_prefix("0x")
            .or_else(|| trimmed.strip_prefix("0X"))
        {
            isize::from_str_radix(hex, 16)
        } else {
            trimmed.parse::<isize>()
        };
        let Ok(raw) = parsed else {
            return false;
        };
        let h = raw as HWND;
        unsafe {
            if IsHungAppWindow(h) != 0 {
                return false;
            }
            let mut tgt_pid: u32 = 0;
            let tgt_tid = GetWindowThreadProcessId(h, &mut tgt_pid);
            let is_foreign = tgt_pid != 0 && tgt_pid != std::process::id();
            match action {
                "focus" => {
                    let _ = AllowSetForegroundWindow(u32::MAX);
                    let fg = GetForegroundWindow();
                    let cur_tid = GetCurrentThreadId();
                    let fg_ok = !fg.is_null() && IsHungAppWindow(fg) == 0;
                    let fg_tid = if fg_ok {
                        GetWindowThreadProcessId(fg, std::ptr::null_mut())
                    } else {
                        0
                    };
                    let attached_fg =
                        fg_tid != 0 && fg_tid != cur_tid && AttachThreadInput(cur_tid, fg_tid, 1) != 0;
                    let attached_tgt = !is_foreign
                        && tgt_tid != 0
                        && tgt_tid != cur_tid
                        && tgt_tid != fg_tid
                        && AttachThreadInput(cur_tid, tgt_tid, 1) != 0;
                    if IsIconic(h) != 0 {
                        if is_foreign {
                            ShowWindowAsync(h, SW_RESTORE);
                        } else {
                            ShowWindow(h, SW_RESTORE);
                        }
                    } else if is_foreign {
                        ShowWindowAsync(h, SW_SHOW);
                    } else {
                        ShowWindow(h, SW_SHOW);
                    }
                    let _ = BringWindowToTop(h);
                    let ok = SetForegroundWindow(h) != 0;
                    if attached_tgt {
                        let _ = AttachThreadInput(cur_tid, tgt_tid, 0);
                    }
                    if attached_fg {
                        let _ = AttachThreadInput(cur_tid, fg_tid, 0);
                    }
                    ok
                }
                "minimize" => {
                    if is_foreign {
                        ShowWindowAsync(h, SW_MINIMIZE) != 0
                    } else {
                        ShowWindow(h, SW_MINIMIZE) != 0
                    }
                }
                "maximize" => {
                    if is_foreign {
                        ShowWindowAsync(h, SW_MAXIMIZE) != 0
                    } else {
                        ShowWindow(h, SW_MAXIMIZE) != 0
                    }
                }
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn open_target_validation_rejects_injection_and_preserves_lnk() {
        assert!(is_safe_open_target("https://app.aitherium.com/one"));
        assert!(is_safe_open_target("http://127.0.0.1:9446/status"));
        assert!(is_safe_open_target("ms-settings:network"));
        assert!(is_safe_open_target("ms-screenclip:"));
        assert!(is_safe_open_target(
            r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\Git Bash.lnk"
        ));
        assert!(is_safe_open_target("/usr/share/applications/aither.lnk"));

        assert!(!is_safe_open_target(""));
        assert!(!is_safe_open_target("https://example.com/a\"b"));
        assert!(!is_safe_open_target("https://example.com/%COMSPEC%"));
        assert!(!is_safe_open_target("https://example.com/foo bar"));
        assert!(!is_safe_open_target("https://example.com/\nfoo"));
        assert!(!is_safe_open_target("https://example.com/&calc"));
        assert!(!is_safe_open_target(r"C:\Users\wzns\..\..\Windows\System32\cmd.exe"));
        assert!(!is_safe_open_target("javascript:alert(1)"));
    }

    #[cfg(not(windows))]
    #[test]
    fn send_input_key_covers_hotbar_keys_and_rejects_unknown() {
        for k in [
            "backspace",
            "copy",
            "cut",
            "down",
            "end",
            "enter",
            "escape",
            "home",
            "left",
            "paste",
            "right",
            "select_all",
            "space",
            "tab",
            "undo",
            "up",
            "f11",
            "media.playpause",
        ] {
            assert!(send_input_key(k), "expected {k} to be supported");
        }
        assert!(!send_input_key("invalid_key_name"));
    }

    #[test]
    fn text_scale_factor_is_within_safe_bounds() {
        let f = read_windows_text_scale_factor();
        assert!((1.0..=2.5).contains(&f), "unexpected text scale factor: {f}");
    }

    #[test]
    fn host_telemetry_fast_returns_immediately_without_subprocess() {
        let t0 = Instant::now();
        let v = read_host_telemetry_fast(true);
        assert!(t0.elapsed() < Duration::from_millis(250));
        assert_eq!(v.get("awshOk").and_then(|x| x.as_bool()), Some(true));
        assert!(v.get("ramTotGb").and_then(|x| x.as_str()).is_some());
    }

    #[cfg(not(windows))]
    #[test]
    fn run_hidden_timeout_kills_hung_subprocess() {
        let t0 = Instant::now();
        let res = run_hidden_timeout("sleep", &["5"], Duration::from_millis(120));
        assert!(res.is_none());
        assert!(
            t0.elapsed() < Duration::from_millis(1500),
            "timeout helper blocked too long: {:?}",
            t0.elapsed()
        );
    }
}
