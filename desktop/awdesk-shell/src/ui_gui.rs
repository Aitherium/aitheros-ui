/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Multi-window Native Windows Edge WebView2 Encasing Shell (`tao` + `wry` + `muda` + `tray-icon` + `global-hotkey`).
//!
//! Runs the entire AitherOS desktop overlay — Top Bar, Left Rail, Right `awcopilot` Sidecar,
//! Transparent `Ctrl+Alt+R` Radial Constellation, On-Demand Mission Control / Launcher / Mesh /
//! BeadSpace windows, and live System Tray — inside ONE tiny (~1.3 MB) Rust process!

#![cfg(any(windows, feature = "linux-webview"))]

use crate::bridge::build_awdesk_init_script;
use crate::daemon::{
    answer_decision_card, ask_aither_agent, fetch_decisions, load_notes, load_rolodex, load_theme,
    probe_live_telemetry, save_notes, save_persisted_state, save_rolodex, save_theme,
    AwdeskDaemonHandle,
};
use global_hotkey::hotkey::{Code, HotKey, Modifiers};
use global_hotkey::{GlobalHotKeyEvent, GlobalHotKeyManager};
use muda::{Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;
use tao::dpi::{LogicalPosition, LogicalSize};
use tao::event::{Event, WindowEvent};
use tao::event_loop::{ControlFlow, EventLoopBuilder, EventLoopWindowTarget};
use tao::window::{Window, WindowBuilder, WindowId};
use tray_icon::TrayIconBuilder;
use wry::{WebView, WebViewBuilder};

#[derive(Debug, Clone)]
enum UserEvent {
    Ipc { role: String, raw: String },
    Menu(String),
    HotKey(u32),
    PulseTick { decisions: usize, telemetry: Value },
}

struct ManagedSurface {
    role: String,
    window: Window,
    webview: WebView,
}

fn apply_click_through(window: &Window, ignore: bool) {
    let _ = window.set_ignore_cursor_events(ignore);
    #[cfg(windows)]
    {
        use tao::platform::windows::WindowExtWindows;
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            GetWindowLongPtrW, SetWindowLongPtrW, GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT,
        };
        let hwnd = window.hwnd() as *mut core::ffi::c_void;
        unsafe {
            let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
            let next = if ignore {
                ex | (WS_EX_LAYERED as isize) | (WS_EX_TRANSPARENT as isize)
            } else {
                (ex | (WS_EX_LAYERED as isize)) & !(WS_EX_TRANSPARENT as isize)
            };
            SetWindowLongPtrW(hwnd, GWL_EXSTYLE, next);
        }
    }
}

fn build_aither_tray_icon() -> Option<tray_icon::Icon> {
    const W: u32 = 32;
    const H: u32 = 32;
    let mut rgba = vec![0u8; (W * H * 4) as usize];
    for y in 0..H {
        for x in 0..W {
            let dx = x as f32 - 15.5;
            let dy = y as f32 - 15.5;
            let r = (dx * dx + dy * dy).sqrt();
            let manhattan = dx.abs() + dy.abs();
            let idx = ((y * W + x) * 4) as usize;
            if r <= 14.8 {
                // Aitherium Obsidian disc (#0C0E13) with Cyan ring (#38BDF8) & Gold core (#E3B56A)
                let (cr, cg, cb, ca) = if manhattan < 5.0 {
                    (227, 181, 106, 255)
                } else if manhattan < 9.5 || (r >= 12.2 && r <= 14.5) {
                    (56, 189, 248, 255)
                } else {
                    (12, 14, 19, 255)
                };
                rgba[idx] = cr;
                rgba[idx + 1] = cg;
                rgba[idx + 2] = cb;
                rgba[idx + 3] = ca;
            }
        }
    }
    tray_icon::Icon::from_rgba(rgba, W, H).ok()
}

fn build_tray_menu(zen: bool, left_pinned: bool, right_pinned: bool, mouse_mode: bool) -> Menu {
    let menu = Menu::new();
    let tools_sub = Submenu::new("All Tools & Settings", true);
    let _ = tools_sub.append_items(&[
        &MenuItem::with_id("open:mission-control", "Mission Control", true, None),
        &MenuItem::with_id("open:launcher", "Universal Launcher & Search", true, None),
        &MenuItem::with_id("open:mesh", "AitherMesh & Fleet", true, None),
        &MenuItem::with_id("open:beadspace", "Aither BeadSpace", true, None),
        &PredefinedMenuItem::separator(),
        &MenuItem::with_id("open:aitherium", "Open Aitherium Living OS (Browser)", true, None),
        &MenuItem::with_id("open:darkmatter", "Open DarkMatter 3D World", true, None),
        &MenuItem::with_id("copy:status-url", "Copy Local awdesk URL", true, None),
    ]);

    let _ = menu.append_items(&[
        &MenuItem::with_id("act:radial", "✦ Radial Constellation (Ctrl+Alt+R)", true, None),
        &MenuItem::with_id(
            "act:zen",
            if zen {
                "⇄ Exit Zen Mode → Command Cockpit (Ctrl+Alt+Shift+Z)"
            } else {
                "⇄ Enter Zen Mode (Ctrl+Alt+Shift+Z)"
            },
            true,
            None,
        ),
        &MenuItem::with_id("act:standard", "▣ Switch to Standard Desktop (Ctrl+Alt+Shift+A)", true, None),
        &MenuItem::with_id("act:sidecar", "◫ Toggle awcopilot Sidecar (Ctrl+Alt+Shift+C)", true, None),
        &MenuItem::with_id(
            "act:left-pin",
            if left_pinned {
                "📌 Left Rail: Pinned (click for Auto-Hide)"
            } else {
                "📌 Left Rail: Auto-Hide ON (click to Pin)"
            },
            true,
            None,
        ),
        &MenuItem::with_id(
            "act:right-pin",
            if right_pinned {
                "📌 awcopilot Sidecar: Pinned (click for Auto-Hide)"
            } else {
                "📌 awcopilot Sidecar: Auto-Hide ON (click to Pin)"
            },
            true,
            None,
        ),
        &MenuItem::with_id(
            "act:mouse-mode",
            if mouse_mode {
                "✋ Mouse Mode: ON (Click-Through)"
            } else {
                "✋ Mouse Mode: OFF (Interactive)"
            },
            true,
            None,
        ),
        &PredefinedMenuItem::separator(),
        &MenuItem::with_id("act:snip", "✂ Freeze-Frame Snip", true, None),
        &MenuItem::with_id("act:voice", "◉ Talk to Aither (Voice / Ask)", true, None),
        &MenuItem::with_id("act:inbox", "📥 Inbox & Decisions", true, None),
        &PredefinedMenuItem::separator(),
        &tools_sub,
        &MenuItem::with_id("act:quit", "Quit AitherOS", true, None),
    ]);
    menu
}

fn spawn_surface(
    target: &EventLoopWindowTarget<UserEvent>,
    proxy: tao::event_loop::EventLoopProxy<UserEvent>,
    role: &str,
    title: &str,
    url: &str,
    port: u16,
    pos: (f64, f64),
    size: (f64, f64),
    transparent: bool,
    decorations: bool,
    always_on_top: bool,
    visible: bool,
) -> Result<ManagedSurface, String> {
    let mut wb = WindowBuilder::new()
        .with_title(title)
        .with_position(LogicalPosition::new(pos.0, pos.1))
        .with_inner_size(LogicalSize::new(size.0, size.1))
        .with_decorations(decorations)
        .with_always_on_top(always_on_top)
        .with_visible(visible);

    if transparent {
        wb = wb.with_transparent(true).with_resizable(false);
    }

    let window = wb
        .build(target)
        .map_err(|e| format!("build window {role}: {e}"))?;

    let role_owned = role.to_string();
    let init_js = build_awdesk_init_script(role, port);
    let mut wvb = WebViewBuilder::new()
        .with_url(url)
        .with_initialization_script(&init_js)
        .with_ipc_handler(move |msg| {
            let _ = proxy.send_event(UserEvent::Ipc {
                role: role_owned.clone(),
                raw: msg.body().to_string(),
            });
        });

    if transparent {
        wvb = wvb
            .with_transparent(true)
            .with_background_color((0, 0, 0, 0));
    } else {
        wvb = wvb.with_background_color((7, 8, 11, 255));
    }

    let webview = wvb
        .build(&window)
        .map_err(|e| format!("build webview {role}: {e}"))?;

    Ok(ManagedSurface {
        role: role.to_string(),
        window,
        webview,
    })
}

fn eval_emit(wv: &WebView, channel: &str, payload: &Value) {
    let ch = serde_json::to_string(channel).unwrap_or_else(|_| "\"\"".to_string());
    let data = serde_json::to_string(payload).unwrap_or_else(|_| "{}".to_string());
    let _ = wv.evaluate_script(&format!(
        "window.__awdeskEmit && window.__awdeskEmit({ch}, {data});"
    ));
}

pub fn run_awdesk_gui(daemon: &AwdeskDaemonHandle, start_zen: bool) -> Result<(), String> {
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy_ipc = event_loop.create_proxy();
    let proxy_menu = event_loop.create_proxy();
    let proxy_hk = event_loop.create_proxy();
    let proxy_pulse = event_loop.create_proxy();

    let (mon_x, mon_y, mon_w, mon_h) = event_loop
        .primary_monitor()
        .map(|m| {
            let p = m.position();
            let s = m.size();
            let sc = m.scale_factor();
            (
                p.x as f64 / sc,
                p.y as f64 / sc,
                s.width as f64 / sc,
                s.height as f64 / sc,
            )
        })
        .unwrap_or((0.0, 0.0, 1920.0, 1080.0));

    let port = daemon.port;
    let owns_47931 = daemon.owns_47931;
    let state_arc = Arc::clone(&daemon.state);
    let answered = Arc::new(Mutex::new(HashSet::<String>::new()));

    if start_zen {
        if let Ok(mut st) = state_arc.lock() {
            st.zen_mode = true;
            save_persisted_state(&st);
        }
    }

    let init_st = state_arc.lock().map(|s| s.clone()).unwrap_or_default();
    let topbar_h = 36.0;
    let left_w = 64.0;
    let right_w = 400.0;
    let work_h = (mon_h - topbar_h - 48.0).max(480.0);

    let mut surfaces: HashMap<String, ManagedSurface> = HashMap::new();
    let mut win_to_role: HashMap<WindowId, String> = HashMap::new();

    // 1. Topbar (always-on-top sleek AitherOS bar)
    if let Ok(s) = spawn_surface(
        &event_loop,
        proxy_ipc.clone(),
        "topbar",
        "AitherOS Top Bar",
        &format!("http://127.0.0.1:{port}/"),
        port,
        (mon_x, mon_y),
        (mon_w, topbar_h),
        true,
        false,
        true,
        !init_st.zen_mode,
    ) {
        win_to_role.insert(s.window.id(), "topbar".to_string());
        surfaces.insert("topbar".to_string(), s);
    }

    // 2. Left Rail (docked left)
    if let Ok(s) = spawn_surface(
        &event_loop,
        proxy_ipc.clone(),
        "left",
        "AitherOS Left Rail",
        &format!("http://127.0.0.1:{port}/left"),
        port,
        (mon_x, mon_y + topbar_h),
        (left_w, work_h),
        true,
        false,
        true,
        !init_st.zen_mode && init_st.left_pinned,
    ) {
        win_to_role.insert(s.window.id(), "left".to_string());
        surfaces.insert("left".to_string(), s);
    }

    // 3. Right Sidecar (`awcopilot`)
    if let Ok(s) = spawn_surface(
        &event_loop,
        proxy_ipc.clone(),
        "right",
        "AitherOS awcopilot Sidecar",
        &format!("http://127.0.0.1:{port}/right"),
        port,
        (mon_x + mon_w - right_w, mon_y + topbar_h),
        (right_w, work_h),
        true,
        false,
        true,
        init_st.right_visible,
    ) {
        win_to_role.insert(s.window.id(), "right".to_string());
        surfaces.insert("right".to_string(), s);
    }

    // 4. Radial Constellation Overlay (hidden + click-through until Ctrl+Alt+R!)
    let mut radial_visible = false;
    if let Ok(s) = spawn_surface(
        &event_loop,
        proxy_ipc.clone(),
        "radial",
        "Aither Radial Constellation",
        &format!("http://127.0.0.1:{port}/radial"),
        port,
        (mon_x, mon_y),
        (mon_w, mon_h),
        true,
        false,
        true,
        false,
    ) {
        apply_click_through(&s.window, true);
        win_to_role.insert(s.window.id(), "radial".to_string());
        surfaces.insert("radial".to_string(), s);
    }

    // 5. On-demand tool window (Mission Control / Launcher / Mesh / BeadSpace / Inbox)
    if let Ok(s) = spawn_surface(
        &event_loop,
        proxy_ipc.clone(),
        "panel",
        "AitherOS Command Center",
        &format!("http://127.0.0.1:{port}/mission-control"),
        port,
        (mon_x + (mon_w - 1160.0).max(40.0) * 0.5, mon_y + 72.0),
        (1160.0, 740.0),
        false,
        true,
        false,
        false,
    ) {
        win_to_role.insert(s.window.id(), "panel".to_string());
        surfaces.insert("panel".to_string(), s);
    }

    // Native System Tray
    let tray_menu = build_tray_menu(
        init_st.zen_mode,
        init_st.left_pinned,
        init_st.right_pinned,
        init_st.mouse_mode,
    );
    let mut tray_builder = TrayIconBuilder::new()
        .with_tooltip(format!("AitherOS — 0 decisions waiting · House: {}", init_st.house))
        .with_menu(Box::new(tray_menu));
    if let Some(icon) = build_aither_tray_icon() {
        tray_builder = tray_builder.with_icon(icon);
    }
    let tray_icon = tray_builder.build().ok();

    // Global Hotkeys
    let mut hk_radial_id = 0u32;
    let mut hk_sidecar_id = 0u32;
    let mut hk_zen_id = 0u32;
    let mut hk_std_id = 0u32;
    let _hk_mgr = if let Ok(mgr) = GlobalHotKeyManager::new() {
        let h_rad = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyR);
        let h_side = HotKey::new(
            Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT),
            Code::KeyC,
        );
        let h_zen = HotKey::new(
            Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT),
            Code::KeyZ,
        );
        let h_std = HotKey::new(
            Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT),
            Code::KeyA,
        );
        if mgr.register(h_rad).is_ok() {
            hk_radial_id = h_rad.id();
        }
        if mgr.register(h_side).is_ok() {
            hk_sidecar_id = h_side.id();
        }
        if mgr.register(h_zen).is_ok() {
            hk_zen_id = h_zen.id();
        }
        if mgr.register(h_std).is_ok() {
            hk_std_id = h_std.id();
        }
        Some(mgr)
    } else {
        None
    };

    MenuEvent::set_event_handler(Some(move |ev: MenuEvent| {
        let _ = proxy_menu.send_event(UserEvent::Menu(ev.id.0));
    }));
    GlobalHotKeyEvent::set_event_handler(Some(move |ev: GlobalHotKeyEvent| {
        let _ = proxy_hk.send_event(UserEvent::HotKey(ev.id));
    }));

    // Live 5s background pulse thread (decisions + telemetry)
    {
        let st_bg = Arc::clone(&state_arc);
        let ans_bg = Arc::clone(&answered);
        thread::spawn(move || loop {
            let house = st_bg
                .lock()
                .map(|s| s.house.clone())
                .unwrap_or_else(|_| "Aitherium".to_string());
            let decs = {
                let guard = ans_bg.lock().unwrap_or_else(|e| e.into_inner());
                fetch_decisions(owns_47931, &guard).len()
            };
            let tel = probe_live_telemetry(owns_47931, decs, &house);
            let _ = proxy_pulse.send_event(UserEvent::PulseTick {
                decisions: decs,
                telemetry: tel,
            });
            thread::sleep(Duration::from_secs(5));
        });
    }

    let open_panel = move |surfaces: &HashMap<String, ManagedSurface>, route: &str, title: &str| {
        if let Some(p) = surfaces.get("panel") {
            p.window.set_title(title);
            let _ = p.webview.load_url(&format!("http://127.0.0.1:{port}{route}"));
            p.window.set_visible(true);
            let _ = p.window.set_focus();
        }
    };

    let sync_shell_visibility = |surfaces: &HashMap<String, ManagedSurface>, st: &crate::daemon::ShellState| {
        if let Some(top) = surfaces.get("topbar") {
            top.window.set_visible(!st.zen_mode);
        }
        if let Some(left) = surfaces.get("left") {
            left.window.set_visible(!st.zen_mode && st.left_pinned);
        }
        if let Some(right) = surfaces.get("right") {
            right.window.set_visible(st.right_visible);
        }
        let st_json = serde_json::to_value(st).unwrap_or_else(|_| json!({}));
        for surf in surfaces.values() {
            eval_emit(&surf.webview, "aither-shell:shell-state", &st_json);
        }
    };

    let refresh_tray = |tray: &Option<tray_icon::TrayIcon>, st: &crate::daemon::ShellState, decs: usize| {
        if let Some(ref t) = tray {
            let _ = t.set_tooltip(Some(format!(
                "AitherOS — {decs} decisions waiting · House: {}",
                st.house
            )));
            t.set_menu(Some(Box::new(build_tray_menu(
                st.zen_mode,
                st.left_pinned,
                st.right_pinned,
                st.mouse_mode,
            ))));
        }
    };

    let mut last_decisions_count = 0usize;

    event_loop.run(move |event, _, control_flow| {
        *control_flow = ControlFlow::Wait;

        let dispatch_command = |cmd: &str,
                                surfaces: &HashMap<String, ManagedSurface>,
                                radial_vis: &mut bool,
                                control_flow: &mut ControlFlow| {
            match cmd {
                "app:quit" | "act:quit" => *control_flow = ControlFlow::Exit,
                "radial.toggle" | "act:radial" => {
                    *radial_vis = !*radial_vis;
                    if let Some(r) = surfaces.get("radial") {
                        apply_click_through(&r.window, !*radial_vis);
                        r.window.set_visible(*radial_vis);
                        if *radial_vis {
                            let _ = r.window.set_focus();
                            eval_emit(&r.webview, "radial:state", &json!({ "open": true }));
                        }
                    }
                }
                "chat.open" | "act:sidecar" | "act:voice" | "voice.talk" => {
                    if let Ok(mut st) = state_arc.lock() {
                        st.right_visible = !st.right_visible || cmd == "chat.open" || cmd == "act:voice";
                        save_persisted_state(&st);
                        sync_shell_visibility(surfaces, &st);
                        refresh_tray(&tray_icon, &st, last_decisions_count);
                    }
                    if let Some(r) = surfaces.get("right") {
                        let _ = r.window.set_focus();
                    }
                }
                "act:zen" | "zen.toggle" | "shell.toggle" => {
                    if let Ok(mut st) = state_arc.lock() {
                        st.zen_mode = !st.zen_mode;
                        save_persisted_state(&st);
                        sync_shell_visibility(surfaces, &st);
                        refresh_tray(&tray_icon, &st, last_decisions_count);
                    }
                }
                "act:standard" => {
                    if let Ok(mut st) = state_arc.lock() {
                        st.zen_mode = true;
                        st.right_visible = false;
                        save_persisted_state(&st);
                        sync_shell_visibility(surfaces, &st);
                        refresh_tray(&tray_icon, &st, last_decisions_count);
                    }
                }
                "act:left-pin" => {
                    if let Ok(mut st) = state_arc.lock() {
                        st.left_pinned = !st.left_pinned;
                        save_persisted_state(&st);
                        sync_shell_visibility(surfaces, &st);
                        refresh_tray(&tray_icon, &st, last_decisions_count);
                    }
                }
                "act:right-pin" => {
                    if let Ok(mut st) = state_arc.lock() {
                        st.right_pinned = !st.right_pinned;
                        save_persisted_state(&st);
                        refresh_tray(&tray_icon, &st, last_decisions_count);
                    }
                }
                "act:mouse-mode" => {
                    if let Ok(mut st) = state_arc.lock() {
                        st.mouse_mode = !st.mouse_mode;
                        if let Some(top) = surfaces.get("topbar") {
                            apply_click_through(&top.window, st.mouse_mode);
                        }
                        if let Some(left) = surfaces.get("left") {
                            apply_click_through(&left.window, st.mouse_mode);
                        }
                        save_persisted_state(&st);
                        refresh_tray(&tray_icon, &st, last_decisions_count);
                    }
                }
                "open:mission-control" | "app.cmdctr" | "inbox.open" | "act:inbox" => {
                    open_panel(surfaces, "/mission-control", "AitherOS Mission Control & Inbox");
                }
                "open:launcher" | "launcher.open" | "rolodex.open" => {
                    open_panel(surfaces, "/launcher", "AitherOS Universal Launcher");
                }
                "open:mesh" => open_panel(surfaces, "/mesh", "AitherMesh & Fleet"),
                "open:beadspace" => open_panel(surfaces, "/beadspace", "Aither BeadSpace"),
                "open:aitherium" | "desktop.overlay.toggle" => {
                    let _ = open::that("https://aitherium.com");
                }
                "open:darkmatter" | "app.darkmatters" => {
                    let _ = open::that("https://darkmatter-core.agentvs.ai");
                }
                "app.mediaforge" | "app.eusyra" | "spirit.iris" => {
                    let _ = open::that("https://app.aitherium.com/studio?mode=media");
                }
                "app.aitherone" => {
                    let _ = open::that("https://aitherium.com/?app=aitherone");
                }
                "copy:status-url" => {
                    if let Ok(mut cb) = arboard::Clipboard::new() {
                        let _ = cb.set_text(format!("http://127.0.0.1:{port}/health"));
                    }
                }
                other if other.starts_with("launcher.open:") => {
                    open_panel(surfaces, "/launcher", "AitherOS Universal Launcher");
                }
                _ => {}
            }
        };

        match event {
            Event::WindowEvent {
                window_id,
                event: WindowEvent::CloseRequested,
                ..
            } => {
                // Closing an on-demand panel hides it instead of killing the tray daemon
                if let Some(role) = win_to_role.get(&window_id) {
                    if let Some(surf) = surfaces.get(role) {
                        surf.window.set_visible(false);
                        if role == "radial" {
                            radial_visible = false;
                            apply_click_through(&surf.window, true);
                        }
                    }
                }
            }
            Event::UserEvent(UserEvent::PulseTick { decisions, telemetry }) => {
                last_decisions_count = decisions;
                if let Ok(st) = state_arc.lock() {
                    if let Some(ref t) = tray_icon {
                        let _ = t.set_tooltip(Some(format!(
                            "AitherOS — {decisions} decisions waiting · House: {}",
                            st.house
                        )));
                    }
                }
                for surf in surfaces.values() {
                    eval_emit(&surf.webview, "aither-shell:telemetry-update", &telemetry);
                }
            }
            Event::UserEvent(UserEvent::HotKey(id)) => {
                if id == hk_radial_id && id != 0 {
                    dispatch_command("act:radial", &surfaces, &mut radial_visible, control_flow);
                } else if id == hk_sidecar_id && id != 0 {
                    dispatch_command("act:sidecar", &surfaces, &mut radial_visible, control_flow);
                } else if id == hk_zen_id && id != 0 {
                    dispatch_command("act:zen", &surfaces, &mut radial_visible, control_flow);
                } else if id == hk_std_id && id != 0 {
                    dispatch_command("act:standard", &surfaces, &mut radial_visible, control_flow);
                }
            }
            Event::UserEvent(UserEvent::Menu(id)) => {
                dispatch_command(&id, &surfaces, &mut radial_visible, control_flow);
            }
            Event::UserEvent(UserEvent::Ipc { role, raw }) => {
                if let Ok(msg) = serde_json::from_str::<Value>(&raw) {
                    let id = msg.get("id").and_then(|v| v.as_u64()).unwrap_or(0);
                    let cmd = msg.get("cmd").and_then(|v| v.as_str()).unwrap_or("");
                    let payload = msg.get("payload").cloned().unwrap_or_else(|| json!({}));

                    let result: Value = match cmd {
                        "radial:close" => {
                            radial_visible = false;
                            if let Some(r) = surfaces.get("radial") {
                                apply_click_through(&r.window, true);
                                r.window.set_visible(false);
                            }
                            json!({ "ok": true })
                        }
                        "aither-shell:run" => {
                            let c = payload.get("cmd").and_then(|v| v.as_str()).unwrap_or("");
                            if role == "radial" {
                                radial_visible = false;
                                if let Some(r) = surfaces.get("radial") {
                                    apply_click_through(&r.window, true);
                                    r.window.set_visible(false);
                                }
                            }
                            dispatch_command(c, &surfaces, &mut radial_visible, control_flow);
                            json!({ "ok": true, "cmd": c })
                        }
                        "aither-shell:ask" => {
                            let p = payload.get("prompt").and_then(|v| v.as_str()).unwrap_or("");
                            ask_aither_agent(p, "Aither")
                        }
                        "aither-shell:telemetry" | "aither-shell:pulse" => {
                            let house = state_arc
                                .lock()
                                .map(|s| s.house.clone())
                                .unwrap_or_else(|_| "Aitherium".to_string());
                            probe_live_telemetry(owns_47931, last_decisions_count, &house)
                        }
                        "aither-shell:get-state" => state_arc
                            .lock()
                            .map(|s| serde_json::to_value(&*s).unwrap_or_else(|_| json!({})))
                            .unwrap_or_else(|_| json!({})),
                        "aither-shell:toggle-zen" => {
                            dispatch_command("act:zen", &surfaces, &mut radial_visible, control_flow);
                            state_arc
                                .lock()
                                .map(|s| serde_json::to_value(&*s).unwrap_or_else(|_| json!({})))
                                .unwrap_or_else(|_| json!({}))
                        }
                        "aither-shell:toggle-left-overlay" => {
                            dispatch_command("act:left-pin", &surfaces, &mut radial_visible, control_flow);
                            json!({ "ok": true })
                        }
                        "aither-shell:inbox" => {
                            let ans = answered.lock().unwrap_or_else(|e| e.into_inner());
                            let decs = fetch_decisions(owns_47931, &ans);
                            json!({ "ok": true, "decisions": decs, "cards": decs, "count": decs.len() })
                        }
                        "aither-shell:answer-card" => {
                            let cid = payload.get("id").and_then(|v| v.as_str()).unwrap_or("");
                            let key = payload.get("key").and_then(|v| v.as_str()).unwrap_or("");
                            answer_decision_card(owns_47931, &answered, cid, key)
                        }
                        "aither-shell:notes-load" => json!({ "ok": true, "text": load_notes() }),
                        "aither-shell:notes-save" => {
                            let txt = payload.get("text").and_then(|v| v.as_str()).unwrap_or("");
                            json!({ "ok": save_notes(txt) })
                        }
                        "aither-shell:rolodex-get" => load_rolodex(),
                        "aither-shell:rolodex-save" => {
                            let items = payload.get("items").cloned().unwrap_or_else(|| json!([]));
                            json!({ "ok": save_rolodex(&items) })
                        }
                        "aither-shell:theme-get" => load_theme(),
                        "aither-shell:theme-set" => {
                            let ok = save_theme(&payload);
                            for surf in surfaces.values() {
                                eval_emit(&surf.webview, "aither-shell:theme", &payload);
                            }
                            json!({ "ok": ok })
                        }
                        "aither-shell:workspaces" => json!({
                            "ok": true,
                            "active": state_arc.lock().map(|s| s.workspace.clone()).unwrap_or_else(|_| "Aitherium".to_string()),
                            "workspaces": ["Aitherium", "Personal", "Engineering", "Studio"]
                        }),
                        "aither-shell:set-workspace" => {
                            let name = payload.get("nameOrId").and_then(|v| v.as_str()).unwrap_or("Aitherium");
                            if let Ok(mut st) = state_arc.lock() {
                                st.workspace = name.to_string();
                                save_persisted_state(&st);
                            }
                            json!({ "ok": true, "workspace": name })
                        }
                        "aither-shell:workspace-open-portal" => {
                            if let Some(u) = payload.get("url").and_then(|v| v.as_str()) {
                                if u.starts_with("https://") || u.starts_with("http://127.0.0.1:") {
                                    let _ = open::that(u);
                                }
                            }
                            json!({ "ok": true })
                        }
                        _ => json!({ "ok": true, "runtime": "rust-wry" }),
                    };

                    if id > 0 {
                        if let Some(surf) = surfaces.get(&role) {
                            let js = format!(
                                "window.__awdeskResolve && window.__awdeskResolve({id}, {});",
                                serde_json::to_string(&result).unwrap_or_else(|_| "{}".to_string())
                            );
                            let _ = surf.webview.evaluate_script(&js);
                        }
                    }
                }
            }
            _ => {}
        }
    });
}
