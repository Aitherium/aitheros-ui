/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod avatar_stage;
mod bridge;
mod browser_engines;
mod browser_extensions;
mod browser_parity;
mod command_center;
mod control_plane;
mod daemon;
mod ui_host;
mod win32_ops;
mod workspace_tools;
#[cfg(any(windows, feature = "linux-webview"))]
mod ui_avatar_fairy;
#[cfg(any(windows, feature = "linux-webview"))]
mod ui_browser;
#[cfg(any(windows, feature = "linux-webview"))]
mod ui_gui;

use std::fs::OpenOptions;
use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::time::Duration;

pub(crate) fn log_startup(msg: &str) {
    eprintln!("[awdesk-shell] {msg}");
    let log_path = daemon::aither_home().join("awdesk-shell-startup.log");
    if let Some(parent) = log_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(&log_path) {
        let ts = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let _ = writeln!(f, "[{ts}] {msg}");
    }
}

#[cfg(windows)]
struct SingleInstanceGuard {
    handle: *mut core::ffi::c_void,
}

#[cfg(windows)]
impl SingleInstanceGuard {
    fn acquire(browser_only: bool) -> Option<Self> {
        #[link(name = "kernel32")]
        extern "system" {
            fn CreateMutexW(
                lp_mutex_attributes: *mut core::ffi::c_void,
                b_initial_owner: i32,
                lp_name: *const u16,
            ) -> *mut core::ffi::c_void;
            fn GetLastError() -> u32;
            fn CloseHandle(h_object: *mut core::ffi::c_void) -> i32;
        }
        const ERROR_ALREADY_EXISTS: u32 = 183;
        let mutex_name = if browser_only {
            "Local\\AitherOS_AwdeskShell_BrowserOnly_v1\0"
        } else {
            "Local\\AitherOS_AwdeskShell_SingleInstance_v1\0"
        };
        let name: Vec<u16> = mutex_name.encode_utf16().collect();
        unsafe {
            let h = CreateMutexW(core::ptr::null_mut(), 0, name.as_ptr());
            if h.is_null() {
                // Fail-open if CreateMutexW somehow returned null
                return Some(Self {
                    handle: core::ptr::null_mut(),
                });
            }
            if GetLastError() == ERROR_ALREADY_EXISTS {
                let _ = CloseHandle(h);
                return None;
            }
            Some(Self { handle: h })
        }
    }
}

#[cfg(windows)]
impl Drop for SingleInstanceGuard {
    fn drop(&mut self) {
        if !self.handle.is_null() {
            #[link(name = "kernel32")]
            extern "system" {
                fn CloseHandle(h_object: *mut core::ffi::c_void) -> i32;
            }
            unsafe {
                let _ = CloseHandle(self.handle);
            }
        }
    }
}

#[cfg(not(windows))]
struct SingleInstanceGuard {
    _lock: std::net::TcpListener,
}

#[cfg(not(windows))]
impl SingleInstanceGuard {
    fn acquire(browser_only: bool) -> Option<Self> {
        let addr = if browser_only {
            // Avoid :47942 (reserved by awnix-hearth-desktop) and :47939 (full shell daemon)
            "127.0.0.1:47949"
        } else {
            "127.0.0.1:47939"
        };
        std::net::TcpListener::bind(addr)
            .ok()
            .map(|l| Self { _lock: l })
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct CliArgs {
    ui_dir: Option<PathBuf>,
    port: Option<u16>,
    zen_override: Option<bool>,
    smoke_server: bool,
    browser_only: bool,
    background: bool,
    initial_url: Option<String>,
    show_version: bool,
}

fn parse_args_from<I, S>(iter: I) -> CliArgs
where
    I: IntoIterator<Item = S>,
    S: Into<String>,
{
    let args: Vec<String> = iter.into_iter().map(Into::into).collect();
    let mut ui_dir = None;
    let mut port = None;
    let mut zen_override = None;
    let mut smoke_server = false;
    let mut browser_only = false;
    let mut background = false;
    let mut initial_url = None;
    let mut show_version = false;

    let mut i = 1;
    while i < args.len() {
        let arg = args[i].as_str();
        match arg {
            "--ui-dir" if i + 1 < args.len() => {
                ui_dir = Some(PathBuf::from(&args[i + 1]));
                i += 2;
            }
            "--port" if i + 1 < args.len() => {
                port = args[i + 1].parse::<u16>().ok();
                i += 2;
            }
            "--zen" => {
                zen_override = Some(true);
                i += 1;
            }
            "--command" => {
                zen_override = Some(false);
                i += 1;
            }
            "--smoke-server" => {
                smoke_server = true;
                i += 1;
            }
            "--browser-only" | "--browser" => {
                browser_only = true;
                i += 1;
            }
            "--background" => {
                background = true;
                i += 1;
            }
            "--url" if i + 1 < args.len() => {
                let trimmed = args[i + 1].trim();
                if !trimmed.is_empty() {
                    initial_url = Some(trimmed.to_string());
                }
                i += 2;
            }
            "--version" | "-V" => {
                show_version = true;
                i += 1;
            }
            _ => {
                if let Some(val) = arg.strip_prefix("--url=") {
                    let trimmed = val.trim();
                    if !trimmed.is_empty() {
                        initial_url = Some(trimmed.to_string());
                    }
                } else if let Some(val) = arg.strip_prefix("--port=") {
                    port = val.trim().parse::<u16>().ok();
                }
                i += 1;
            }
        }
    }
    if browser_only && initial_url.is_none() {
        initial_url = Some(daemon::DEFAULT_OPENAW_BROWSER_URL.to_string());
    }
    CliArgs {
        ui_dir,
        port,
        zen_override,
        smoke_server,
        browser_only,
        background,
        initial_url,
        show_version,
    }
}

fn parse_args() -> CliArgs {
    parse_args_from(std::env::args())
}

fn main() {
    let cli = parse_args();
    if cli.show_version {
        println!("awdesk-shell {}", env!("CARGO_PKG_VERSION"));
        return;
    }

    #[cfg(windows)]
    {
        let existing = std::env::var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS").unwrap_or_default();
        if !existing.contains("--autoplay-policy=no-user-gesture-required") {
            let merged = if existing.trim().is_empty() {
                "--autoplay-policy=no-user-gesture-required".to_string()
            } else {
                format!("{existing} --autoplay-policy=no-user-gesture-required")
            };
            std::env::set_var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", merged);
        }
    }

    std::panic::set_hook(Box::new(|info| {
        let loc = info
            .location()
            .map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column()))
            .unwrap_or_else(|| "<unknown>".to_string());
        let msg = info
            .payload()
            .downcast_ref::<&str>()
            .copied()
            .or_else(|| info.payload().downcast_ref::<String>().map(|s| s.as_str()))
            .unwrap_or("<non-string panic>");
        log_startup(&format!("PANIC at {loc}: {msg}"));
    }));

    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
        .unwrap_or_else(|| PathBuf::from("."));

    // Single-instance guard for GUI mode (Win32 Named Mutex on Windows; distinct port for --browser-only on Linux)
    let _single_instance_lock = if !cli.smoke_server {
        match SingleInstanceGuard::acquire(cli.browser_only) {
            Some(g) => Some(g),
            None => {
                log_startup("Already running (single-instance guard held); exiting.");
                return;
            }
        }
    } else {
        None
    };

    let ui_dir = daemon::resolve_ui_dir(&exe_dir, cli.ui_dir.as_deref());

    let handle = match daemon::start_awdesk_daemon(ui_dir.clone(), cli.port) {
        Ok(h) => {
            h.browser_only.store(cli.browser_only, Ordering::Relaxed);
            log_startup(&format!(
                "Started awdesk-shell v{} on 127.0.0.1:{} (owns_47931={}, browser_only={}, background={}, ui_dir={})",
                env!("CARGO_PKG_VERSION"),
                h.port,
                h.owns_47931,
                cli.browser_only,
                cli.background,
                h.ui_dir.display()
            ));
            h
        }
        Err(e) => {
            log_startup(&format!("Daemon start failed: {e}"));
            std::process::exit(1);
        }
    };

    if let Some(z) = cli.zen_override {
        if let Ok(mut st) = handle.state.lock() {
            st.layout_mode = if z { "zen" } else { "command" }.to_string();
        }
    }

    if cli.smoke_server {
        let house = handle
            .state
            .lock()
            .map(|s| s.house.clone())
            .unwrap_or_else(|_| "Aitherium".to_string());
        println!(
            "{}",
            serde_json::json!({
                "ok": true,
                "service": "awdesk-shell",
                "runtime": "rust-wry",
                "version": env!("CARGO_PKG_VERSION"),
                "port": handle.port,
                "owns47931": handle.owns_47931,
                "browserOnly": cli.browser_only,
                "house": house,
                "user": daemon::resolve_user_label(),
                "uiDir": handle.ui_dir.to_string_lossy(),
            })
        );
        loop {
            std::thread::sleep(Duration::from_secs(60));
        }
    }

    #[cfg(any(windows, feature = "linux-webview"))]
    {
        if let Err(e) = ui_gui::run_awdesk_gui_with_options(
            &handle,
            cli.browser_only,
            cli.initial_url.as_deref(),
        ) {
            log_startup(&format!("GUI error: {e}"));
            std::process::exit(1);
        }
    }

    #[cfg(not(any(windows, feature = "linux-webview")))]
    {
        eprintln!(
            "[awdesk-shell] Headless Linux daemon listening on http://127.0.0.1:{} (owns_47931={}, browser_only={})",
            handle.port, handle.owns_47931, cli.browser_only
        );
        loop {
            std::thread::sleep(Duration::from_secs(60));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_args_supports_browser_only_url_port_and_version() {
        let c1 = parse_args_from(["awdesk-shell", "--port", "47941", "--browser-only"]);
        assert_eq!(c1.port, Some(47941));
        assert!(c1.browser_only);
        assert_eq!(
            c1.initial_url.as_deref(),
            Some(daemon::DEFAULT_OPENAW_BROWSER_URL)
        );
        assert!(!c1.show_version);

        let c2 = parse_args_from([
            "awdesk-shell",
            "--port=47941",
            "--browser-only",
            "--url",
            "https://aitherium.com/",
        ]);
        assert_eq!(c2.port, Some(47941));
        assert!(c2.browser_only);
        assert_eq!(c2.initial_url.as_deref(), Some("https://aitherium.com/"));

        let c3 = parse_args_from([
            "awdesk-shell",
            "--browser",
            "--url=https://www.openaw.org/feed",
        ]);
        assert!(c3.browser_only);
        assert_eq!(
            c3.initial_url.as_deref(),
            Some("https://www.openaw.org/feed")
        );

        let c4 = parse_args_from(["awdesk-shell", "--version", "--smoke-server", "--port", "0"]);
        assert!(c4.show_version);
        assert!(c4.smoke_server);
        assert_eq!(c4.port, Some(0));

        let c5 = parse_args_from(["awdesk-shell", "--background"]);
        assert!(c5.background);
        assert!(!c5.browser_only);
    }
}
