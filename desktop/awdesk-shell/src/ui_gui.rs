/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Full-parity native Edge WebView2 Encasing Shell (`awdesk-shell` v0.3.0).
//!
//! Pixel-exact Electron geometry (`TOPBAR_HEIGHT=30`, `LEFT_WIDTH=236`, `RIGHT_WIDTH=416` DIPs)
//! with native Win32 `SHAppBarMessage` work-area reservation, Workspace Menu popover,
//! Right `awcopilot` Sidecar, Left Rail, transparent Radial Constellation (`Ctrl+Alt+R`),
//! on-demand Mission Control / Launcher / Mesh / BeadSpace panels, dynamic red-badge System Tray,
//! and real live event push across every WebView2 surface.

use crate::bridge::build_awdesk_init_script;
use crate::daemon::{
    fetch_host_telemetry_cached, fetch_waiting_count, load_theme, save_persisted_state,
    AwdeskDaemonHandle,
};
use crate::win32_ops;
use global_hotkey::{
    hotkey::{Code, HotKey, Modifiers},
    GlobalHotKeyEvent, GlobalHotKeyManager, HotKeyState,
};
use muda::{Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::time::Duration;
use tao::{
    dpi::{PhysicalPosition, PhysicalSize},
    event::{Event, WindowEvent},
    event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy},
    window::{Window, WindowBuilder, WindowId},
};
use tray_icon::{Icon, TrayIconBuilder};
use wry::{WebView, WebViewBuilder};

#[cfg(windows)]
use tao::platform::windows::WindowExtWindows;

const TOPBAR_HEIGHT_DIP: f64 = 30.0;
const LEFT_WIDTH_DIP: f64 = 236.0;
const RIGHT_WIDTH_DIP: f64 = 416.0;

#[derive(Debug, Clone)]
enum UserEvent {
    TrayMenu(String),
    Hotkey(u32),
    IpcMessage(String),
    PulseTick,
}

struct ManagedSurface {
    window: Window,
    webview: WebView,
}

impl ManagedSurface {
    fn dispatch_js(&self, channel: &str, payload: &Value) {
        let ch_json = serde_json::to_string(channel).unwrap_or_else(|_| "\"\"".to_string());
        let p_json = serde_json::to_string(payload).unwrap_or_else(|_| "null".to_string());
        let js = format!("window.__aitherDispatch && window.__aitherDispatch({ch_json}, {p_json});");
        let _ = self.webview.evaluate_script(&js);
    }
}

/// Crisp 32×32 Aitherium Obsidian/Cyan diamond tray icon with live red decision count badge.
fn build_aither_tray_icon(waiting: usize) -> Option<Icon> {
    let w = 32usize;
    let h = 32usize;
    let mut rgba = vec![0u8; w * h * 4];
    let cx = 15.5f32;
    let cy = 15.5f32;

    for y in 0..h {
        for x in 0..w {
            let dx = x as f32 - cx;
            let dy = y as f32 - cy;
            let dist = (dx * dx + dy * dy).sqrt();
            let manhattan = dx.abs() + dy.abs();
            let idx = (y * w + x) * 4;

            if dist <= 14.5 {
                if dist >= 12.2 {
                    // Electric cyan ring (#00E5FF)
                    rgba[idx] = 0x00;
                    rgba[idx + 1] = 0xE5;
                    rgba[idx + 2] = 0xFF;
                    rgba[idx + 3] = 0xFF;
                } else if manhattan <= 6.2 {
                    // Center Aitherium glyph diamond (#00E5FF -> #6EA8FE gradient)
                    rgba[idx] = 0x00;
                    rgba[idx + 1] = 0xE5;
                    rgba[idx + 2] = 0xFF;
                    rgba[idx + 3] = 0xFF;
                } else if manhattan <= 8.2 {
                    // Violet aura (#8B5CF6)
                    rgba[idx] = 0x8B;
                    rgba[idx + 1] = 0x5C;
                    rgba[idx + 2] = 0xF6;
                    rgba[idx + 3] = 0xE6;
                } else {
                    // Obsidian disc (#090B10)
                    rgba[idx] = 0x09;
                    rgba[idx + 1] = 0x0B;
                    rgba[idx + 2] = 0x10;
                    rgba[idx + 3] = 0xFF;
                }
            }
        }
    }

    // Draw crisp red notification badge in bottom-right corner when decisions are waiting
    if waiting > 0 {
        let bx = 23.0f32;
        let by = 23.0f32;
        for y in 0..h {
            for x in 0..w {
                let d = ((x as f32 - bx).powi(2) + (y as f32 - by).powi(2)).sqrt();
                let idx = (y * w + x) * 4;
                if d <= 8.2 {
                    if d >= 7.0 {
                        // Subtle dark outline so badge pops on Windows taskbar
                        rgba[idx] = 0x09;
                        rgba[idx + 1] = 0x0B;
                        rgba[idx + 2] = 0x10;
                        rgba[idx + 3] = 0xFF;
                    } else {
                        // Signal red (#EF4444)
                        rgba[idx] = 0xEF;
                        rgba[idx + 1] = 0x44;
                        rgba[idx + 2] = 0x44;
                        rgba[idx + 3] = 0xFF;
                    }
                }
            }
        }
        // Minimal 3x5 white pixel digit (1..9 or '+' for >9) centered at (23, 23)
        let glyph: [&str; 5] = match waiting {
            1 => [".#.", "##.", ".#.", ".#.", "###"],
            2 => ["###", "..#", "###", "#..", "###"],
            3 => ["###", "..#", "###", "..#", "###"],
            4 => ["#.#", "#.#", "###", "..#", "..#"],
            5 => ["###", "#..", "###", "..#", "###"],
            6 => ["###", "#..", "###", "#.#", "###"],
            7 => ["###", "..#", "..#", ".#.", ".#."],
            8 => ["###", "#.#", "###", "#.#", "###"],
            9 => ["###", "#.#", "###", "..#", "###"],
            _ => ["...", ".#.", "###", ".#.", "..."],
        };
        for (ry, row) in glyph.iter().enumerate() {
            for (rx, ch) in row.chars().enumerate() {
                if ch == '#' {
                    let px = 22 + rx;
                    let py = 21 + ry;
                    if px < w && py < h {
                        let idx = (py * w + px) * 4;
                        rgba[idx] = 0xFF;
                        rgba[idx + 1] = 0xFF;
                        rgba[idx + 2] = 0xFF;
                        rgba[idx + 3] = 0xFF;
                    }
                }
            }
        }
    }

    Icon::from_rgba(rgba, w as u32, h as u32).ok()
}

fn spawn_surface(
    event_loop: &tao::event_loop::EventLoopWindowTarget<UserEvent>,
    proxy: EventLoopProxy<UserEvent>,
    port: u16,
    role: &str,
    title: &str,
    path: &str,
    x_phys: i32,
    y_phys: i32,
    w_phys: i32,
    h_phys: i32,
    transparent: bool,
    always_on_top: bool,
    visible: bool,
    resizable: bool,
) -> Result<ManagedSurface, String> {
    let window = WindowBuilder::new()
        .with_title(title)
        .with_decorations(false)
        .with_transparent(transparent)
        .with_always_on_top(always_on_top)
        .with_resizable(resizable)
        .with_visible(visible)
        .with_inner_size(PhysicalSize::new(w_phys.max(1) as u32, h_phys.max(1) as u32))
        .with_position(PhysicalPosition::new(x_phys, y_phys))
        .build(event_loop)
        .map_err(|e| format!("Failed to build window {role}: {e}"))?;

    let url = format!("http://127.0.0.1:{port}{path}");
    let init_js = build_awdesk_init_script(role, port);

    let mut builder = WebViewBuilder::new()
        .with_url(&url)
        .with_transparent(transparent)
        .with_initialization_script(&init_js)
        .with_ipc_handler(move |req| {
            let _ = proxy.send_event(UserEvent::IpcMessage(req.body().to_string()));
        });

    if !transparent {
        builder = builder.with_background_color((9, 11, 16, 255));
    }

    let webview = builder
        .build(&window)
        .map_err(|e| format!("Failed to build webview {role}: {e}"))?;

    Ok(ManagedSurface { window, webview })
}

pub fn run_awdesk_gui(handle: &AwdeskDaemonHandle) -> Result<(), String> {
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();

    // Primary monitor exact physical pixels & DPI scale (zero LogicalPosition mismatch on 4K 150%!)
    let (mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys, scale) = event_loop
        .primary_monitor()
        .map(|m| {
            let p = m.position();
            let s = m.size();
            (p.x, p.y, s.width as i32, s.height as i32, m.scale_factor().max(1.0))
        })
        .unwrap_or((0, 0, 1920, 1080, 1.0));

    let dip = |v: f64| -> i32 { (v * scale).round() as i32 };
    let top_h_phys = dip(TOPBAR_HEIGHT_DIP);
    let left_w_phys = dip(LEFT_WIDTH_DIP);
    let right_w_phys = dip(RIGHT_WIDTH_DIP);
    let taskbar_pad_phys = dip(48.0);
    let rail_y_phys = mon_y_phys + top_h_phys;
    let rail_h_phys = (mon_h_phys - top_h_phys - taskbar_pad_phys).max(dip(420.0));

    let initial_state = handle.state.lock().map(|s| s.clone()).unwrap_or_default();
    let is_zen_initial = initial_state.layout_mode.eq_ignore_ascii_case("zen");
    let show_left_initial = !is_zen_initial && !initial_state.auto_hide_left;
    let show_right_initial = !is_zen_initial && initial_state.right_open;

    // 1. Top Bar (30 DIPs tall, WS_POPUP exact height, AppBar-reserved when owning :47931)
    let top_visible = !initial_state.layout_mode.eq_ignore_ascii_case("standard");
    let topbar = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "topbar",
        "AitherOS Top Bar",
        "/",
        mon_x_phys,
        mon_y_phys,
        mon_w_phys,
        top_h_phys,
        false,
        true,
        top_visible,
        false,
    )?;

    #[cfg(windows)]
    {
        let top_hwnd = topbar.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(top_hwnd, true);
        topbar.window.set_inner_size(PhysicalSize::new(
            mon_w_phys.max(1) as u32,
            top_h_phys.max(1) as u32,
        ));
        if top_visible {
            if handle.owns_47931 {
                win32_ops::appbar::reserve_edge(
                    top_hwnd,
                    "top",
                    mon_x_phys,
                    mon_y_phys,
                    mon_x_phys + mon_w_phys,
                    mon_y_phys + top_h_phys,
                );
                win32_ops::appbar::refit_overlapping_windows(&[top_hwnd]);
            } else {
                win32_ops::appbar::set_exact_bounds(
                    top_hwnd,
                    mon_x_phys,
                    mon_y_phys,
                    mon_w_phys,
                    top_h_phys,
                );
            }
        }
    }

    // 2. Left Rail (236 DIPs wide — hidden in Zen / Auto-Hide mode)
    let left_rail = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "left",
        "AitherOS Left Rail",
        "/left",
        mon_x_phys,
        rail_y_phys,
        left_w_phys,
        rail_h_phys,
        false,
        true,
        show_left_initial,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = left_rail.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, mon_x_phys, rail_y_phys, left_w_phys, rail_h_phys);
    }

    // 3. Right awcopilot Sidecar (416 DIPs wide — flush right edge)
    let right_x_phys = mon_x_phys + mon_w_phys - right_w_phys;
    let right_rail = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "right",
        "AitherOS awcopilot",
        "/right",
        right_x_phys,
        rail_y_phys,
        right_w_phys,
        rail_h_phys,
        false,
        true,
        show_right_initial,
        true,
    )?;
    #[cfg(windows)]
    {
        let h = right_rail.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, right_x_phys, rail_y_phys, right_w_phys, rail_h_phys);
    }

    // 4. Radial Constellation (fullscreen transparent overlay, click-through when closed)
    let radial = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "radial",
        "Aither Radial Constellation",
        "/radial",
        mon_x_phys,
        mon_y_phys,
        mon_w_phys,
        mon_h_phys,
        true,
        true,
        false,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = radial.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys);
        win32_ops::appbar::set_click_through(h, true);
    }

    // 5. Workspace Switcher Popover (encasing-shell-workspace-menu.html, opens cleanly under `✦ Zen ▾`)
    let wm_x_phys = mon_x_phys + dip(6.0);
    let wm_y_phys = mon_y_phys + top_h_phys + dip(4.0);
    let wm_w_phys = dip(320.0);
    let wm_h_phys = dip(500.0);
    let workspace_menu = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "workspace-menu",
        "AitherOS Workspace Switcher",
        "/workspace-menu",
        wm_x_phys,
        wm_y_phys,
        wm_w_phys,
        wm_h_phys,
        true,
        true,
        false,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = workspace_menu.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, wm_x_phys, wm_y_phys, wm_w_phys, wm_h_phys);
    }

    let mut surfaces: HashMap<String, ManagedSurface> = HashMap::new();
    let mut win_to_role: HashMap<WindowId, String> = HashMap::new();
    for (role, surf) in [
        ("topbar", topbar),
        ("left", left_rail),
        ("right", right_rail),
        ("radial", radial),
        ("workspace-menu", workspace_menu),
    ] {
        win_to_role.insert(surf.window.id(), role.to_string());
        surfaces.insert(role.to_string(), surf);
    }

    // System Tray Menu matching Electron awdesk parity
    let menu = Menu::new();
    let m_radial = MenuItem::new("✦ Radial Constellation (Ctrl+Alt+R)", true, None);
    let m_zen_toggle = MenuItem::new("⇄ Toggle Zen / Command Cockpit (Ctrl+Alt+Shift+Z)", true, None);
    let m_standard = MenuItem::new("◫ Switch to Standard Desktop (Ctrl+Alt+Shift+A)", true, None);
    let m_sidecar = MenuItem::new("◧ Toggle awcopilot Sidecar (Ctrl+Alt+Shift+C)", true, None);
    let m_left_pin = MenuItem::new("📌 Toggle Left Rail", true, None);
    let m_mouse = MenuItem::new("✋ Cycle Mouse Mode (OFF / BROWSE / NAV)", true, None);
    let m_snip = MenuItem::new("✂ Freeze-Frame Snip", true, None);
    let m_voice = MenuItem::new("◉ Talk to Aither", true, None);
    let m_inbox = MenuItem::new("Inbox & Decisions", true, None);
    let m_mission = MenuItem::new("Mission Control", true, None);
    let m_launcher = MenuItem::new("App Launcher & Rolodex", true, None);
    let m_mesh = MenuItem::new("AitherMesh Status", true, None);
    let m_quit = MenuItem::new("Quit AitherOS", true, None);

    let id_radial = m_radial.id().0.clone();
    let id_zen = m_zen_toggle.id().0.clone();
    let id_standard = m_standard.id().0.clone();
    let id_sidecar = m_sidecar.id().0.clone();
    let id_left_pin = m_left_pin.id().0.clone();
    let id_mouse = m_mouse.id().0.clone();
    let id_snip = m_snip.id().0.clone();
    let id_voice = m_voice.id().0.clone();
    let id_inbox = m_inbox.id().0.clone();
    let id_mission = m_mission.id().0.clone();
    let id_launcher = m_launcher.id().0.clone();
    let id_mesh = m_mesh.id().0.clone();
    let id_quit = m_quit.id().0.clone();

    let _ = menu.append(&m_radial);
    let _ = menu.append(&m_zen_toggle);
    let _ = menu.append(&m_standard);
    let _ = menu.append(&m_sidecar);
    let _ = menu.append(&m_left_pin);
    let _ = menu.append(&m_mouse);
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&m_snip);
    let _ = menu.append(&m_voice);
    let _ = menu.append(&m_inbox);
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&m_mission);
    let _ = menu.append(&m_launcher);
    let _ = menu.append(&m_mesh);
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&m_quit);

    let initial_waiting = fetch_waiting_count(handle.owns_47931, &handle.decisions);
    let tooltip = format!(
        "AitherOS — {} decisions waiting · House: {}",
        initial_waiting, initial_state.house
    );
    let mut tray_builder = TrayIconBuilder::new()
        .with_menu(Box::new(menu))
        .with_tooltip(&tooltip);
    if let Some(icon) = build_aither_tray_icon(initial_waiting) {
        tray_builder = tray_builder.with_icon(icon);
    }
    let tray = tray_builder.build().ok();

    let proxy_menu = proxy.clone();
    MenuEvent::set_event_handler(Some(move |ev: MenuEvent| {
        let _ = proxy_menu.send_event(UserEvent::TrayMenu(ev.id.0));
    }));

    // Global Hotkeys
    let hk_manager = GlobalHotKeyManager::new().ok();
    let hk_radial = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyR);
    let hk_sidecar = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyC);
    let hk_zen = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyZ);
    let hk_std = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyA);
    if let Some(ref mgr) = hk_manager {
        let _ = mgr.register(hk_radial);
        let _ = mgr.register(hk_sidecar);
        let _ = mgr.register(hk_zen);
        let _ = mgr.register(hk_std);
    }
    let proxy_hk = proxy.clone();
    GlobalHotKeyEvent::set_event_handler(Some(move |ev: GlobalHotKeyEvent| {
        if ev.state == HotKeyState::Pressed {
            let _ = proxy_hk.send_event(UserEvent::Hotkey(ev.id));
        }
    }));

    // Background 5-second pulse for live telemetry + tray badge updates
    let proxy_tick = proxy.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_secs(5));
        if proxy_tick.send_event(UserEvent::PulseTick).is_err() {
            break;
        }
    });

    let port = handle.port;
    let owns_47931 = handle.owns_47931;
    let state_arc = handle.state.clone();
    let decisions_arc = handle.decisions.clone();
    let cache_arc = handle.cache.clone();

    let mut radial_open = false;
    let mut workspace_menu_open = false;
    let mut left_visible = show_left_initial;
    let mut right_visible = show_right_initial;
    let mut last_badge_count = initial_waiting;

    event_loop.run(move |event, elwt, control_flow| {
        *control_flow = ControlFlow::Wait;

        let broadcast_state = |surfs: &HashMap<String, ManagedSurface>, st_val: &Value| {
            for s in surfs.values() {
                s.dispatch_js("shell-state", st_val);
            }
        };

        let open_panel = |surfs: &mut HashMap<String, ManagedSurface>,
                          wmap: &mut HashMap<WindowId, String>,
                          role: &str,
                          title: &str,
                          path: &str,
                          w_dip: f64,
                          h_dip: f64| {
            if let Some(existing) = surfs.get(role) {
                existing.window.set_visible(true);
                existing.window.set_focus();
                return;
            }
            let pw = (w_dip * scale).round() as i32;
            let ph = (h_dip * scale).round() as i32;
            let x = mon_x_phys + ((mon_w_phys - pw) / 2).max(20);
            let y = mon_y_phys + ((mon_h_phys - ph) / 2).max(top_h_phys + 20);
            if let Ok(surf) = spawn_surface(
                elwt,
                proxy.clone(),
                port,
                role,
                title,
                path,
                x,
                y,
                pw,
                ph,
                false,
                false,
                true,
                true,
            ) {
                wmap.insert(surf.window.id(), role.to_string());
                surfs.insert(role.to_string(), surf);
            }
        };

        let open_right_tab = |surfs: &HashMap<String, ManagedSurface>,
                              right_vis: &mut bool,
                              tab: Option<&str>| {
            *right_vis = true;
            if let Some(s) = surfs.get("right") {
                s.window.set_visible(true);
                s.window.set_focus();
                if let Some(t) = tab {
                    s.dispatch_js("tab", &json!(t));
                }
            }
            if let Ok(mut st) = state_arc.lock() {
                st.right_open = true;
                save_persisted_state(&st);
                let v = st.to_electron_json();
                broadcast_state(surfs, &v);
            }
        };

        let apply_layout_mode = |surfs: &HashMap<String, ManagedSurface>,
                                 mode: &str,
                                 left_vis: &mut bool,
                                 right_vis: &mut bool| {
            let m = mode.to_lowercase();
            let top_on = m != "standard";
            let is_zen = m == "zen";
            *left_vis = m == "command";
            if is_zen || !top_on {
                *right_vis = false;
            }
            if let Some(top) = surfs.get("topbar") {
                top.window.set_visible(top_on);
                #[cfg(windows)]
                {
                    let hwnd = top.window.hwnd();
                    if top_on {
                        let top_h_phys = (TOPBAR_HEIGHT_DIP * scale).round() as i32;
                        if owns_47931 {
                            win32_ops::appbar::reserve_edge(
                                hwnd,
                                "top",
                                mon_x_phys,
                                mon_y_phys,
                                mon_x_phys + mon_w_phys,
                                mon_y_phys + top_h_phys,
                            );
                            win32_ops::appbar::refit_overlapping_windows(&[hwnd]);
                        } else {
                            win32_ops::appbar::set_exact_bounds(
                                hwnd,
                                mon_x_phys,
                                mon_y_phys,
                                mon_w_phys,
                                top_h_phys,
                            );
                        }
                    } else {
                        win32_ops::appbar::unregister_edge(hwnd);
                    }
                }
            }
            if let Some(l) = surfs.get("left") {
                l.window.set_visible(*left_vis);
            }
            if let Some(r) = surfs.get("right") {
                r.window.set_visible(*right_vis);
            }
            if let Ok(mut st) = state_arc.lock() {
                st.layout_mode = m;
                st.left_open = *left_vis;
                st.right_open = *right_vis;
                save_persisted_state(&st);
                let v = st.to_electron_json();
                broadcast_state(surfs, &v);
            }
        };

        let set_radial_open = |surfs: &HashMap<String, ManagedSurface>, open: bool, flag: &mut bool| {
            *flag = open;
            if let Some(r) = surfs.get("radial") {
                #[cfg(windows)]
                win32_ops::appbar::set_click_through(r.window.hwnd(), !open);
                r.window.set_visible(open);
                if open {
                    r.window.set_focus();
                }
                r.dispatch_js("radial:state", &json!({ "open": open, "visible": open }));
            }
        };

        let set_workspace_menu_open =
            |surfs: &HashMap<String, ManagedSurface>, open: bool, flag: &mut bool| {
                *flag = open;
                if let Some(wm) = surfs.get("workspace-menu") {
                    wm.window.set_visible(open);
                    if open {
                        wm.window.set_focus();
                        if let Ok(st) = state_arc.lock() {
                            wm.dispatch_js("shell-state", &st.to_electron_json());
                        }
                        wm.dispatch_js("theme", &load_theme());
                    }
                }
            };

        match event {
            Event::WindowEvent {
                window_id,
                event: WindowEvent::CloseRequested,
                ..
            } => {
                if let Some(role) = win_to_role.get(&window_id).cloned() {
                    if let Some(s) = surfaces.get(&role) {
                        s.window.set_visible(false);
                    }
                    if role == "right" {
                        right_visible = false;
                    } else if role == "left" {
                        left_visible = false;
                    } else if role == "workspace-menu" {
                        workspace_menu_open = false;
                    }
                }
            }
            Event::WindowEvent {
                window_id,
                event: WindowEvent::Focused(false),
                ..
            } => {
                if let Some(role) = win_to_role.get(&window_id) {
                    if role == "workspace-menu" && workspace_menu_open {
                        set_workspace_menu_open(&surfaces, false, &mut workspace_menu_open);
                    }
                }
            }
            Event::UserEvent(UserEvent::PulseTick) => {
                let waiting = fetch_waiting_count(owns_47931, &decisions_arc);
                let telem = fetch_host_telemetry_cached(&cache_arc, false);
                for s in surfaces.values() {
                    s.dispatch_js("telemetry-update", &telem);
                }
                let house = state_arc
                    .lock()
                    .map(|s| s.house.clone())
                    .unwrap_or_else(|_| "Aitherium".to_string());
                if let Some(ref t) = tray {
                    let _ = t.set_tooltip(Some(format!(
                        "AitherOS — {waiting} decisions waiting · House: {house}"
                    )));
                    if waiting != last_badge_count {
                        last_badge_count = waiting;
                        if let Some(icon) = build_aither_tray_icon(waiting) {
                            let _ = t.set_icon(Some(icon));
                        }
                    }
                }
            }
            Event::UserEvent(UserEvent::Hotkey(id)) => {
                if id == hk_radial.id() {
                    set_radial_open(&surfaces, !radial_open, &mut radial_open);
                } else if id == hk_sidecar.id() {
                    right_visible = !right_visible;
                    if let Some(s) = surfaces.get("right") {
                        s.window.set_visible(right_visible);
                        if right_visible {
                            s.window.set_focus();
                        }
                    }
                    if let Ok(mut st) = state_arc.lock() {
                        st.right_open = right_visible;
                        save_persisted_state(&st);
                        let v = st.to_electron_json();
                        broadcast_state(&surfaces, &v);
                    }
                } else if id == hk_zen.id() {
                    let cur_zen = state_arc
                        .lock()
                        .map(|s| s.layout_mode.eq_ignore_ascii_case("zen"))
                        .unwrap_or(true);
                    apply_layout_mode(
                        &surfaces,
                        if cur_zen { "command" } else { "zen" },
                        &mut left_visible,
                        &mut right_visible,
                    );
                } else if id == hk_std.id() {
                    let cur_std = state_arc
                        .lock()
                        .map(|s| s.layout_mode.eq_ignore_ascii_case("standard"))
                        .unwrap_or(false);
                    apply_layout_mode(
                        &surfaces,
                        if cur_std { "zen" } else { "standard" },
                        &mut left_visible,
                        &mut right_visible,
                    );
                }
            }
            Event::UserEvent(UserEvent::TrayMenu(id)) => {
                if id == id_quit {
                    #[cfg(windows)]
                    win32_ops::appbar::unregister_all();
                    *control_flow = ControlFlow::Exit;
                } else if id == id_radial {
                    set_radial_open(&surfaces, !radial_open, &mut radial_open);
                } else if id == id_zen {
                    let cur_zen = state_arc
                        .lock()
                        .map(|s| s.layout_mode.eq_ignore_ascii_case("zen"))
                        .unwrap_or(true);
                    apply_layout_mode(
                        &surfaces,
                        if cur_zen { "command" } else { "zen" },
                        &mut left_visible,
                        &mut right_visible,
                    );
                } else if id == id_standard {
                    apply_layout_mode(&surfaces, "standard", &mut left_visible, &mut right_visible);
                } else if id == id_sidecar {
                    right_visible = !right_visible;
                    if let Some(s) = surfaces.get("right") {
                        s.window.set_visible(right_visible);
                        if right_visible {
                            s.window.set_focus();
                        }
                    }
                } else if id == id_left_pin {
                    left_visible = !left_visible;
                    if let Some(s) = surfaces.get("left") {
                        s.window.set_visible(left_visible);
                    }
                } else if id == id_mouse {
                    if let Ok(mut st) = state_arc.lock() {
                        st.mouse_mode = match st.mouse_mode.as_str() {
                            "off" => "browse",
                            "browse" => "nav",
                            _ => "off",
                        }
                        .to_string();
                    }
                } else if id == id_snip {
                    win32_ops::open_snip();
                } else if id == id_voice {
                    open_right_tab(&surfaces, &mut right_visible, Some("connect"));
                } else if id == id_inbox {
                    open_right_tab(&surfaces, &mut right_visible, Some("inbox"));
                } else if id == id_mission {
                    open_panel(
                        &mut surfaces,
                        &mut win_to_role,
                        "mission-control",
                        "AitherOS Mission Control",
                        "/mission-control",
                        1160.0,
                        780.0,
                    );
                } else if id == id_launcher {
                    open_panel(
                        &mut surfaces,
                        &mut win_to_role,
                        "launcher",
                        "AitherOS App Launcher",
                        "/launcher",
                        760.0,
                        600.0,
                    );
                } else if id == id_mesh {
                    open_panel(
                        &mut surfaces,
                        &mut win_to_role,
                        "mesh",
                        "AitherMesh Status",
                        "/mesh",
                        960.0,
                        680.0,
                    );
                }
            }
            Event::UserEvent(UserEvent::IpcMessage(raw)) => {
                if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                    let typ = v.get("type").and_then(|x| x.as_str()).unwrap_or("");
                    match typ {
                        "radial:close" => set_radial_open(&surfaces, false, &mut radial_open),
                        "shell:workspace-menu" => {
                            set_workspace_menu_open(
                                &surfaces,
                                !workspace_menu_open,
                                &mut workspace_menu_open,
                            );
                        }
                        "shell:workspace-menu-close" => {
                            set_workspace_menu_open(&surfaces, false, &mut workspace_menu_open);
                        }
                        "shell:set-layout" => {
                            let mode = v.get("mode").and_then(|x| x.as_str()).unwrap_or("zen");
                            apply_layout_mode(&surfaces, mode, &mut left_visible, &mut right_visible);
                            set_workspace_menu_open(&surfaces, false, &mut workspace_menu_open);
                        }
                        "shell:set-ui-shell" => {
                            apply_layout_mode(&surfaces, "command", &mut left_visible, &mut right_visible);
                            set_workspace_menu_open(&surfaces, false, &mut workspace_menu_open);
                        }
                        "shell:toggle-left-overlay" => {
                            left_visible = !left_visible;
                            if let Some(s) = surfaces.get("left") {
                                s.window.set_visible(left_visible);
                            }
                        }
                        "shell:theme-changed" => {
                            let pal = v.get("palette").cloned().unwrap_or_else(load_theme);
                            for s in surfaces.values() {
                                s.dispatch_js("theme", &pal);
                            }
                        }
                        "shell:workspace-changed" => {
                            if let Some(ws) = v.get("workspace") {
                                for s in surfaces.values() {
                                    s.dispatch_js("workspace-changed", ws);
                                }
                            }
                        }
                        "shell:open-url" => {
                            if let Some(u) = v.get("url").and_then(|x| x.as_str()) {
                                win32_ops::open_url(u);
                            }
                        }
                        "radial:run" | "shell:run" => {
                            if typ == "radial:run" {
                                set_radial_open(&surfaces, false, &mut radial_open);
                            }
                            let cmd = v.get("cmd").and_then(|x| x.as_str()).unwrap_or("");
                            let arg = v.get("arg");
                            match cmd {
                                "radial.open" => set_radial_open(&surfaces, !radial_open, &mut radial_open),
                                "files.open" => win32_ops::open_files(),
                                "app.strata" => win32_ops::open_url("https://app.aitherium.com/solo?app=strata"),
                                "terminal.open" => {
                                    let title = arg.and_then(|a| a.get("title")).and_then(|x| x.as_str());
                                    win32_ops::open_terminal(false, title);
                                }
                                "terminal.pwsh" => win32_ops::open_terminal(true, None),
                                "snip.region" | "capture.markup" | "shell.capture-markup" => win32_ops::open_snip(),
                                "input.key.volume_up" => { let _ = win32_ops::adjust_volume(5); }
                                "input.key.volume_down" => { let _ = win32_ops::adjust_volume(-5); }
                                "input.key.volume_mute" => { let _ = win32_ops::toggle_volume_mute(); }
                                "audio.mic.mute" => { let _ = win32_ops::toggle_mic_mute(); }
                                "input.dictate" | "shell.voice-route" | "voice.route" => {
                                    open_right_tab(&surfaces, &mut right_visible, Some("connect"));
                                }
                                "shell.xr" => win32_ops::open_url("https://app.aitherium.com/solo?app=xr"),
                                "shell.handcam" => win32_ops::open_url("https://app.aitherium.com/solo?app=xr&mode=handcam"),
                                "shell.system" | "shell.model-posture" => {
                                    open_right_tab(&surfaces, &mut right_visible, Some("system"));
                                }
                                "shell.harness" | "shell.ops" | "shell.c2" => {
                                    open_right_tab(&surfaces, &mut right_visible, Some("harness"));
                                }
                                "inbox.open" => {
                                    open_right_tab(&surfaces, &mut right_visible, Some("inbox"));
                                }
                                "shell.relay" | "app.relay" => {
                                    open_right_tab(&surfaces, &mut right_visible, Some("relay"));
                                }
                                "shell.sidecar" => {
                                    right_visible = !right_visible;
                                    if let Some(s) = surfaces.get("right") {
                                        s.window.set_visible(right_visible);
                                        if right_visible {
                                            s.window.set_focus();
                                        }
                                    }
                                }
                                "shell.sidecar-close" => {
                                    right_visible = false;
                                    if let Some(s) = surfaces.get("right") {
                                        s.window.set_visible(false);
                                    }
                                }
                                "shell.zen" => apply_layout_mode(&surfaces, "zen", &mut left_visible, &mut right_visible),
                                "shell.off" => apply_layout_mode(&surfaces, "standard", &mut left_visible, &mut right_visible),
                                "shell.layout-toggle" => {
                                    let cur_zen = state_arc
                                        .lock()
                                        .map(|s| s.layout_mode.eq_ignore_ascii_case("zen"))
                                        .unwrap_or(true);
                                    apply_layout_mode(
                                        &surfaces,
                                        if cur_zen { "command" } else { "zen" },
                                        &mut left_visible,
                                        &mut right_visible,
                                    );
                                }
                                "shell.mouse-cycle" => {
                                    let next_mode = if let Ok(mut st) = state_arc.lock() {
                                        st.mouse_mode = match st.mouse_mode.as_str() {
                                            "off" => "browse",
                                            "browse" => "nav",
                                            _ => "off",
                                        }
                                        .to_string();
                                        st.mouse_mode.to_uppercase()
                                    } else {
                                        "OFF".to_string()
                                    };
                                    if let Some(top) = surfaces.get("topbar") {
                                        let js = format!(
                                            "var mp=document.getElementById('modePill');if(mp)mp.textContent={:?};",
                                            next_mode
                                        );
                                        let _ = top.webview.evaluate_script(&js);
                                    }
                                }
                                "app.calendar" | "app.calendar.web" => {
                                    win32_ops::open_url("https://app.aitherium.com/solo?app=calendar");
                                }
                                "shell.user-hub" | "app.profile" | "app.aitherone" | "console.open" => {
                                    win32_ops::open_url("https://app.aitherium.com/one");
                                }
                                "settings.open" | "app.cmdctr" | "mission-control" => {
                                    open_panel(
                                        &mut surfaces,
                                        &mut win_to_role,
                                        "mission-control",
                                        "AitherOS Mission Control",
                                        "/mission-control",
                                        1160.0,
                                        780.0,
                                    );
                                }
                                "launcher.open" | "rolodex.open" | "app.rolodex" | "search.universal" => {
                                    open_panel(
                                        &mut surfaces,
                                        &mut win_to_role,
                                        "launcher",
                                        "AitherOS App Launcher",
                                        "/launcher",
                                        760.0,
                                        600.0,
                                    );
                                }
                                "mesh.open" | "mesh" => {
                                    open_panel(
                                        &mut surfaces,
                                        &mut win_to_role,
                                        "mesh",
                                        "AitherMesh Status",
                                        "/mesh",
                                        960.0,
                                        680.0,
                                    );
                                }
                                "beadspace" | "app.beadspace" => {
                                    open_panel(
                                        &mut surfaces,
                                        &mut win_to_role,
                                        "beadspace",
                                        "Aither BeadSpace",
                                        "/beadspace",
                                        1240.0,
                                        820.0,
                                    );
                                }
                                "power.lock" | "app.lock" => win32_ops::lock_workstation(),
                                "quit" => {
                                    #[cfg(windows)]
                                    win32_ops::appbar::unregister_all();
                                    *control_flow = ControlFlow::Exit;
                                }
                                other => {
                                    if other.starts_with("http://") || other.starts_with("https://") {
                                        win32_ops::open_url(other);
                                    } else if let Some(u) = arg.and_then(|a| a.as_str()) {
                                        if u.starts_with("http://") || u.starts_with("https://") {
                                            win32_ops::open_url(u);
                                        }
                                    }
                                }
                            }
                        }
                        _ => {}
                    }
                }
            }
            Event::LoopDestroyed => {
                #[cfg(windows)]
                win32_ops::appbar::unregister_all();
            }
            _ => {}
        }
    });
}
