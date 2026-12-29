/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Full-parity native Edge WebView2 Encasing Shell (`awdesk-shell` v0.7.0).
//!
//! Surfaces:
//! - Top Bar (30 DIPs, WS_POPUP, Win32 AppBar + RefitWindows)
//! - Left Rail (236 DIPs) + Right awcopilot Sidecar (416 DIPs) with Auto-Hide Edge Hover
//! - Bottom Hotbar (60 DIPs) + Window Strip (30 DIPs) with live `windows-changed` push
//! - Decision Card Bubble Toast (top-right transparent card, auto-pops on new decisions)
//! - OSD HUD Pill (bottom-center click-through pill on Volume / Mouse Mode / Stay Awake / Layout)
//! - Workspace Switcher Popover (`✦ Zen ▾`) + Clock Calendar Popover (`Sun 27 Dec`)
//! - Universal Alt+Space Command Center Search Palette (`/command-center`, 680x480)
//! - Transparent Click-Through Obsidian Radial Constellation (`Ctrl+Alt+R`, `Ctrl+Alt+Space`, Avatar Right-Click)
//! - Native WebView2 AitherBrowser Window (Human/Agent/InPrivate tabs, Split Pane, Popout, Adblock, Page Context)
//! - On-Demand Panels: Mission Control, App Launcher & Rolodex, AitherMesh, BeadSpace, Capture Markup Studio
//! - Native Win32 `WH_MOUSE_LL` M4+M5 Mouse Mode Chord + Companion Avatar / 3D Fairy Stage

use crate::bridge::build_awdesk_init_script;
use crate::browser_engines;
use crate::browser_extensions;
use crate::browser_parity;
use crate::daemon::{
    aither_home, fetch_host_telemetry_cached, fetch_waiting_inbox, load_theme, save_persisted_state,
    AwdeskDaemonHandle, BrowserApiState, BrowserTabMeta,
};
use crate::win32_ops;
use crate::workspace_tools;
use global_hotkey::{
    hotkey::{Code, HotKey, Modifiers},
    GlobalHotKeyEvent, GlobalHotKeyManager, HotKeyState,
};
use muda::{Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu};
use serde_json::{json, Value};
use std::collections::{HashMap, HashSet};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tao::{
    dpi::{PhysicalPosition, PhysicalSize},
    event::{Event, WindowEvent},
    event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy},
    window::{Window, WindowBuilder, WindowId},
};
use tray_icon::{Icon, TrayIconBuilder};
use wry::{Rect, WebContext, WebView, WebViewBuilder};

#[cfg(windows)]
use tao::platform::windows::{WindowBuilderExtWindows, WindowExtWindows};

const TOPBAR_HEIGHT_DIP: f64 = 30.0;
const WINSTRIP_HEIGHT_DIP: f64 = 30.0;
const LEFT_WIDTH_DIP: f64 = 236.0;
const RIGHT_WIDTH_DIP: f64 = 416.0;
const HOTBAR_HEIGHT_DIP: f64 = 60.0;
const BROWSER_CHROME_DIP: f64 = 92.0;
const BROWSER_SIDECAR_DIP: f64 = 360.0;

#[derive(Debug, Clone)]
enum UserEvent {
    TrayMenu(String),
    Hotkey(u32),
    IpcMessage(String),
    PulseTick,
    EdgeHoverTick,
    #[cfg_attr(not(windows), allow(dead_code))]
    MouseChordM4M5,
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

struct BrowserTab {
    id: u64,
    url: String,
    title: String,
    profile: String,
    webview: WebView,
}

struct PopoutBrowserWindow {
    window: Window,
    webview: WebView,
}

struct NativeBrowserWindow {
    window: Window,
    #[cfg(target_os = "linux")]
    gtk_fixed: gtk::Fixed,
    chrome: WebView,
    sidecar: WebView,
    sidecar_open: bool,
    split_open: bool,
    split_tab_id: Option<u64>,
    human_ctx: WebContext,
    agent_ctx: WebContext,
    private_ctx: WebContext,
    private_dir: PathBuf,
    tabs: Vec<BrowserTab>,
    popouts: Vec<PopoutBrowserWindow>,
    active_tab_id: u64,
    next_tab_id: u64,
    zoom_pct: i32,
    scale: f64,
    chrome_h_phys: u32,
    port: u16,
    proxy: EventLoopProxy<UserEvent>,
}

impl Drop for NativeBrowserWindow {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.private_dir);
    }
}

fn normalize_browser_profile(profile: &str) -> &'static str {
    if profile.eq_ignore_ascii_case("agent") {
        "agent"
    } else if profile.eq_ignore_ascii_case("private") || profile.eq_ignore_ascii_case("inprivate") {
        "private"
    } else {
        "human"
    }
}

fn resolve_aither_url(raw: &str, port: u16) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.chars().any(|c| c.is_control()) {
        return "https://app.aitherium.com/one".to_string();
    }
    let lower = trimmed.to_ascii_lowercase();
    if let Some(rest) = lower.strip_prefix("aither://") {
        let p = rest.trim_matches('/');
        if p.starts_with("bookmarks") {
            return format!("http://127.0.0.1:{port}/aither-page/bookmarks");
        } else if p.starts_with("history") {
            return format!("http://127.0.0.1:{port}/aither-page/history");
        } else if p.starts_with("downloads") {
            return format!("http://127.0.0.1:{port}/aither-page/downloads");
        } else if p.starts_with("extensions") {
            return format!("http://127.0.0.1:{port}/aither-page/extensions");
        } else if p.starts_with("passwords") {
            return format!("http://127.0.0.1:{port}/aither-page/passwords");
        } else if p.starts_with("oobe") {
            return format!("http://127.0.0.1:{port}/oobe");
        } else if p.starts_with("pins") || p.starts_with("boards") {
            return format!("http://127.0.0.1:{port}/pins-board");
        } else if p.starts_with("engines") || p.starts_with("settings") {
            return format!("http://127.0.0.1:{port}/aither-page/engines");
        } else if p.starts_with("one") {
            return "https://app.aitherium.com/one".to_string();
        } else if p.starts_with("mission") {
            return "http://127.0.0.1:9446".to_string();
        } else if p.starts_with("studio") {
            return "https://app.aitherium.com/studio?mode=media".to_string();
        } else {
            return "https://app.aitherium.com".to_string();
        }
    }
    if lower.starts_with("http://") || lower.starts_with("https://") {
        trimmed.to_string()
    } else {
        "https://app.aitherium.com/one".to_string()
    }
}

fn is_safe_launch_target(raw: &str) -> bool {
    let s = raw.trim();
    !s.is_empty()
        && s.len() <= 1024
        && !s.chars().any(|c| {
            c.is_control()
                || matches!(c, ';' | '|' | '&' | '^' | '>' | '<' | '`' | '$')
        })
}

fn build_tab_init_script(port: u16, profile: &str) -> String {
    let adblock_cfg = browser_parity::load_adblock();
    let adblock_js = browser_parity::build_adblock_init_script(&adblock_cfg, port);
    let page_ctx_js = browser_parity::build_this_page_extract_js(port);
    if profile == "human" {
        let ext_js = browser_extensions::build_extensions_init_script();
        if !ext_js.is_empty() {
            return format!("{adblock_js}\n{page_ctx_js}\n{ext_js}");
        }
    }
    format!("{adblock_js}\n{page_ctx_js}")
}

fn build_window_webview<'a>(builder: WebViewBuilder<'a>, window: &'a Window) -> wry::Result<WebView> {
    #[cfg(target_os = "linux")]
    {
        use tao::platform::unix::WindowExtUnix;
        use wry::WebViewBuilderExtUnix;
        let vbox = window
            .default_vbox()
            .ok_or(wry::Error::UnsupportedWindowHandle)?;
        builder.build_gtk(vbox)
    }
    #[cfg(not(target_os = "linux"))]
    {
        builder.build(window)
    }
}

#[cfg(target_os = "linux")]
fn build_browser_child<'a>(
    builder: WebViewBuilder<'a>,
    _window: &'a Window,
    fixed: &'a gtk::Fixed,
) -> wry::Result<WebView> {
    use wry::WebViewBuilderExtUnix;
    builder.build_gtk(fixed)
}

#[cfg(not(target_os = "linux"))]
fn build_browser_child<'a>(builder: WebViewBuilder<'a>, window: &'a Window) -> wry::Result<WebView> {
    builder.build_as_child(window)
}

fn tab_title_from_url(url: &str) -> String {
    let trimmed = url
        .trim_start_matches("https://")
        .trim_start_matches("http://");
    let host = trimmed.split('/').next().unwrap_or("Tab");
    if host.is_empty() {
        "New Tab".to_string()
    } else {
        host.to_string()
    }
}

impl NativeBrowserWindow {
    fn resolved_split_tab(&self) -> Option<u64> {
        if !self.split_open || self.tabs.len() < 2 {
            return None;
        }
        if let Some(sid) = self.split_tab_id {
            if sid != self.active_tab_id && self.tabs.iter().any(|t| t.id == sid) {
                return Some(sid);
            }
        }
        self.tabs
            .iter()
            .rev()
            .find(|t| t.id != self.active_tab_id)
            .map(|t| t.id)
    }

    fn layout(&self, w_in: u32, h_in: u32) {
        let live_scale = self.window.scale_factor().max(self.scale).max(1.0);
        let fallback_ch = (BROWSER_CHROME_DIP * live_scale).round().max(84.0) as u32;
        let ch = if self.chrome_h_phys >= 72 {
            self.chrome_h_phys
        } else {
            fallback_ch
        };
        let w = w_in.max(480);
        let h = h_in.max(ch + 160);
        let content_h = h.saturating_sub(ch);
        let sw = if self.sidecar_open {
            ((BROWSER_SIDECAR_DIP * live_scale).round() as u32).min(w / 2)
        } else {
            0
        };
        let content_w = w.saturating_sub(sw);

        let _ = self.chrome.set_bounds(Rect {
            position: PhysicalPosition::new(0, 0).into(),
            size: PhysicalSize::new(w, ch).into(),
        });
        let _ = self.sidecar.set_visible(self.sidecar_open);
        if self.sidecar_open {
            let _ = self.sidecar.set_bounds(Rect {
                position: PhysicalPosition::new(content_w as i32, ch as i32).into(),
                size: PhysicalSize::new(sw, content_h).into(),
            });
        }

        let split_id = self.resolved_split_tab();
        let left_w = if split_id.is_some() {
            content_w / 2
        } else {
            content_w
        };
        let right_w = content_w.saturating_sub(left_w);

        for t in &self.tabs {
            let is_active = t.id == self.active_tab_id;
            let is_split = split_id == Some(t.id);
            let _ = t.webview.set_visible(is_active || is_split);
            if is_active {
                let _ = t.webview.set_bounds(Rect {
                    position: PhysicalPosition::new(0, ch as i32).into(),
                    size: PhysicalSize::new(left_w, content_h).into(),
                });
            } else if is_split {
                let _ = t.webview.set_bounds(Rect {
                    position: PhysicalPosition::new(left_w as i32, ch as i32).into(),
                    size: PhysicalSize::new(right_w, content_h).into(),
                });
            }
        }
    }

    fn sync_state(&self, api: &Arc<Mutex<BrowserApiState>>) {
        let metas: Vec<BrowserTabMeta> = self
            .tabs
            .iter()
            .map(|t| BrowserTabMeta {
                id: t.id,
                url: t.url.clone(),
                title: t.title.clone(),
                profile: t.profile.clone(),
            })
            .collect();
        if let Ok(mut b) = api.lock() {
            b.tabs = metas.clone();
            b.active_tab_id = self.active_tab_id;
            b.sidecar_open = self.sidecar_open;
        }
        let adblock_cfg = browser_parity::load_adblock();
        let payload = json!({
            "tabs": metas,
            "activeTabId": self.active_tab_id,
            "sidecarOpen": self.sidecar_open,
            "splitOpen": self.split_open && self.resolved_split_tab().is_some(),
            "adblock": browser_parity::adblock_status_json(&adblock_cfg),
        });
        let js = format!(
            "window.__setBrowserState && window.__setBrowserState({});",
            serde_json::to_string(&payload).unwrap_or_else(|_| "{}".to_string())
        );
        let _ = self.chrome.evaluate_script(&js);
    }

    fn open_tab(&mut self, profile: &str, url: &str, api: &Arc<Mutex<BrowserApiState>>) {
        let clean_profile = normalize_browser_profile(profile);
        let target = if url.trim().is_empty() {
            if clean_profile == "private" {
                "https://duckduckgo.com".to_string()
            } else {
                "https://app.aitherium.com/one".to_string()
            }
        } else {
            resolve_aither_url(url, self.port)
        };
        let target = target.as_str();
        let id = self.next_tab_id;
        self.next_tab_id += 1;

        let sz = self.window.inner_size();
        let live_scale = self.window.scale_factor().max(self.scale).max(1.0);
        let ch = if self.chrome_h_phys >= 72 {
            self.chrome_h_phys
        } else {
            (BROWSER_CHROME_DIP * live_scale).round().max(84.0) as u32
        };
        let sw = if self.sidecar_open {
            ((BROWSER_SIDECAR_DIP * live_scale).round() as u32).min(sz.width.max(480) / 2)
        } else {
            0
        };
        let cw = sz.width.max(480).saturating_sub(sw);
        let ch_body = sz.height.max(ch + 160).saturating_sub(ch);

        let init_js = build_tab_init_script(self.port, clean_profile);
        let proxy_tab = self.proxy.clone();
        let ctx = match clean_profile {
            "agent" => &mut self.agent_ctx,
            "private" => &mut self.private_ctx,
            _ => &mut self.human_ctx,
        };
        let wv_builder = WebViewBuilder::with_web_context(ctx)
            .with_url(target)
            .with_initialization_script(&init_js)
            .with_ipc_handler(move |req| {
                let _ = proxy_tab.send_event(UserEvent::IpcMessage(req.body().to_string()));
            })
            .with_bounds(Rect {
                position: PhysicalPosition::new(0, ch as i32).into(),
                size: PhysicalSize::new(cw, ch_body).into(),
            });
        #[cfg(target_os = "linux")]
        let wv_res = build_browser_child(wv_builder, &self.window, &self.gtk_fixed);
        #[cfg(not(target_os = "linux"))]
        let wv_res = build_browser_child(wv_builder, &self.window);
        if let Ok(wv) = wv_res {
            let title = tab_title_from_url(target);
            if clean_profile != "private" {
                browser_engines::record_history(target, &title, clean_profile);
            }
            let prev_active = self.active_tab_id;
            self.tabs.push(BrowserTab {
                id,
                url: target.to_string(),
                title,
                profile: clean_profile.to_string(),
                webview: wv,
            });
            self.active_tab_id = id;
            if self.split_open && self.split_tab_id.is_none() && prev_active != id {
                self.split_tab_id = Some(prev_active);
            }
            self.layout(sz.width, sz.height);
            self.sync_state(api);
        }
    }

    fn switch_tab(&mut self, id: u64, api: &Arc<Mutex<BrowserApiState>>) {
        if self.tabs.iter().any(|t| t.id == id) {
            if self.split_open && self.active_tab_id != id {
                self.split_tab_id = Some(self.active_tab_id);
            }
            self.active_tab_id = id;
            let sz = self.window.inner_size();
            self.layout(sz.width, sz.height);
            self.sync_state(api);
        }
    }

    fn close_tab(&mut self, id: u64, api: &Arc<Mutex<BrowserApiState>>) {
        if self.tabs.len() <= 1 {
            self.window.set_visible(false);
            return;
        }
        if let Some(pos) = self.tabs.iter().position(|t| t.id == id) {
            let removed = self.tabs.remove(pos);
            let _ = removed.webview.set_visible(false);
            if self.split_tab_id == Some(id) {
                self.split_tab_id = None;
            }
            if self.active_tab_id == id {
                let next_idx = pos.min(self.tabs.len().saturating_sub(1));
                self.active_tab_id = self.tabs[next_idx].id;
            }
            if self.tabs.len() < 2 {
                self.split_open = false;
                self.split_tab_id = None;
            }
            let sz = self.window.inner_size();
            self.layout(sz.width, sz.height);
            self.sync_state(api);
        }
    }

    fn navigate_active(&mut self, url: &str, api: &Arc<Mutex<BrowserApiState>>) {
        let resolved = resolve_aither_url(url, self.port);
        if let Some(t) = self.tabs.iter_mut().find(|t| t.id == self.active_tab_id) {
            t.url = resolved.clone();
            t.title = tab_title_from_url(&resolved);
            if t.profile != "private" {
                browser_engines::record_history(&t.url, &t.title, &t.profile);
            }
            let _ = t.webview.load_url(&resolved);
        }
        self.sync_state(api);
    }

    fn adjust_zoom(&mut self, delta: i32) {
        self.zoom_pct = (self.zoom_pct + delta).clamp(50, 225);
        let z = (self.zoom_pct as f64) / 100.0;
        self.eval_active(&format!("document.documentElement.style.zoom = '{z:.2}';"));
    }

    fn find_in_active(&self, query: &str, backward: bool) {
        if query.trim().is_empty() {
            return;
        }
        let q = serde_json::to_string(query).unwrap_or_else(|_| "\"\"".to_string());
        let back = if backward { "true" } else { "false" };
        self.eval_active(&format!("window.find({q}, false, {back}, true, false, true, false);"));
    }

    fn eval_active(&self, js: &str) {
        if let Some(t) = self.tabs.iter().find(|t| t.id == self.active_tab_id) {
            let _ = t.webview.evaluate_script(js);
        }
    }

    fn toggle_sidecar(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        self.sidecar_open = !self.sidecar_open;
        let sz = self.window.inner_size();
        self.layout(sz.width, sz.height);
        self.sync_state(api);
    }

    fn toggle_split(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        if self.split_open {
            self.split_open = false;
            self.split_tab_id = None;
            let sz = self.window.inner_size();
            self.layout(sz.width, sz.height);
            self.sync_state(api);
            return;
        }
        if self.tabs.len() < 2 {
            let prev = self.active_tab_id;
            self.split_open = true;
            self.split_tab_id = Some(prev);
            self.open_tab("human", "https://app.aitherium.com/one", api);
            return;
        }
        self.split_open = true;
        self.split_tab_id = self
            .tabs
            .iter()
            .rev()
            .find(|t| t.id != self.active_tab_id)
            .map(|t| t.id);
        let sz = self.window.inner_size();
        self.layout(sz.width, sz.height);
        self.sync_state(api);
    }

    fn popout_tab(
        &mut self,
        elwt: &tao::event_loop::EventLoopWindowTarget<UserEvent>,
        tab_id: u64,
        api: &Arc<Mutex<BrowserApiState>>,
    ) {
        let target_id = if tab_id > 0 { tab_id } else { self.active_tab_id };
        let Some((url, title, profile)) = self
            .tabs
            .iter()
            .find(|t| t.id == target_id)
            .map(|t| (t.url.clone(), t.title.clone(), t.profile.clone()))
        else {
            return;
        };

        let w = (1040.0 * self.scale).round() as u32;
        let h = (740.0 * self.scale).round() as u32;
        let pop_title = format!("AitherBrowser — {title}");
        let Ok(win) = WindowBuilder::new()
            .with_title(&pop_title)
            .with_decorations(true)
            .with_resizable(true)
            .with_inner_size(PhysicalSize::new(w.max(640), h.max(480)))
            .build(elwt)
        else {
            return;
        };

        let init_js = build_tab_init_script(self.port, &profile);
        let proxy_pop = self.proxy.clone();
        let ctx = match profile.as_str() {
            "agent" => &mut self.agent_ctx,
            "private" => &mut self.private_ctx,
            _ => &mut self.human_ctx,
        };
        let pop_builder = WebViewBuilder::with_web_context(ctx)
            .with_url(&url)
            .with_initialization_script(&init_js)
            .with_ipc_handler(move |req| {
                let _ = proxy_pop.send_event(UserEvent::IpcMessage(req.body().to_string()));
            });
        if let Ok(wv) = build_window_webview(pop_builder, &win) {
            self.popouts.push(PopoutBrowserWindow {
                window: win,
                webview: wv,
            });
            if self.tabs.len() > 1 {
                self.close_tab(target_id, api);
            }
        }
    }

    fn sync_adblock(&self, api: &Arc<Mutex<BrowserApiState>>) {
        let cfg = browser_parity::load_adblock();
        let payload = json!({
            "enabled": cfg.enabled,
            "allowlist": cfg.allowlist,
            "customBlocklist": cfg.custom_blocklist,
        });
        let js = format!(
            "window.__aitherSetAdblock && window.__aitherSetAdblock({});",
            serde_json::to_string(&payload).unwrap_or_else(|_| "{}".to_string())
        );
        for t in &self.tabs {
            let _ = t.webview.evaluate_script(&js);
        }
        for p in &self.popouts {
            let _ = p.webview.evaluate_script(&js);
        }
        self.sync_state(api);
    }
}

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
                    rgba[idx] = 0x00;
                    rgba[idx + 1] = 0xE5;
                    rgba[idx + 2] = 0xFF;
                    rgba[idx + 3] = 0xFF;
                } else if manhattan <= 6.2 {
                    rgba[idx] = 0x00;
                    rgba[idx + 1] = 0xE5;
                    rgba[idx + 2] = 0xFF;
                    rgba[idx + 3] = 0xFF;
                } else if manhattan <= 8.2 {
                    rgba[idx] = 0x8B;
                    rgba[idx + 1] = 0x5C;
                    rgba[idx + 2] = 0xF6;
                    rgba[idx + 3] = 0xE6;
                } else {
                    rgba[idx] = 0x09;
                    rgba[idx + 1] = 0x0B;
                    rgba[idx + 2] = 0x10;
                    rgba[idx + 3] = 0xFF;
                }
            }
        }
    }

    if waiting > 0 {
        let bx = 23.0f32;
        let by = 23.0f32;
        for y in 0..h {
            for x in 0..w {
                let d = ((x as f32 - bx).powi(2) + (y as f32 - by).powi(2)).sqrt();
                let idx = (y * w + x) * 4;
                if d <= 8.2 {
                    if d >= 7.0 {
                        rgba[idx] = 0x09;
                        rgba[idx + 1] = 0x0B;
                        rgba[idx + 2] = 0x10;
                        rgba[idx + 3] = 0xFF;
                    } else {
                        rgba[idx] = 0xEF;
                        rgba[idx + 1] = 0x44;
                        rgba[idx + 2] = 0x44;
                        rgba[idx + 3] = 0xFF;
                    }
                }
            }
        }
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
    let mut wb = WindowBuilder::new()
        .with_title(title)
        .with_decorations(false)
        .with_transparent(transparent)
        .with_always_on_top(always_on_top)
        .with_resizable(resizable)
        .with_visible(visible)
        .with_inner_size(PhysicalSize::new(w_phys.max(1) as u32, h_phys.max(1) as u32))
        .with_position(PhysicalPosition::new(x_phys, y_phys));
    #[cfg(windows)]
    {
        wb = wb
            .with_skip_taskbar(true)
            .with_undecorated_shadow(false);
    }
    let window = wb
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

    let webview = build_window_webview(builder, &window)
        .map_err(|e| format!("Failed to build webview {role}: {e}"))?;

    Ok(ManagedSurface { window, webview })
}

fn spawn_native_browser(
    event_loop: &tao::event_loop::EventLoopWindowTarget<UserEvent>,
    proxy: EventLoopProxy<UserEvent>,
    port: u16,
    initial_url: &str,
    initial_profile: &str,
    mon_x_phys: i32,
    mon_y_phys: i32,
    mon_w_phys: i32,
    mon_h_phys: i32,
    scale: f64,
    api: &Arc<Mutex<BrowserApiState>>,
) -> Result<NativeBrowserWindow, String> {
    let w = ((mon_w_phys as f64) * 0.80).round() as i32;
    let h = ((mon_h_phys as f64) * 0.82).round() as i32;
    let x = mon_x_phys + (mon_w_phys - w) / 2;
    let y = mon_y_phys + (mon_h_phys - h) / 2;

    let window = WindowBuilder::new()
        .with_title("AitherBrowser")
        .with_decorations(true)
        .with_resizable(true)
        .with_inner_size(PhysicalSize::new(w.max(640) as u32, h.max(480) as u32))
        .with_position(PhysicalPosition::new(x, y))
        .build(event_loop)
        .map_err(|e| format!("Failed to build AitherBrowser window: {e}"))?;

    let live_scale = window.scale_factor().max(scale).max(1.0);
    let inner = window.inner_size();
    let w = (inner.width as i32).max(640);
    let h = (inner.height as i32).max(480);
    let chrome_h = (BROWSER_CHROME_DIP * live_scale).round().max(84.0) as i32;
    crate::log_startup(&format!(
        "AitherBrowser spawn: inner={w}x{h} scale={live_scale:.2} initial_chrome_h={chrome_h}"
    ));

    let profiles_root = aither_home().join("browser-profiles");
    let human_dir = profiles_root.join("human");
    let agent_dir = profiles_root.join("agent");
    let private_dir = std::env::temp_dir().join(format!(
        "aither-browser-private-{}-{}",
        std::process::id(),
        crate::daemon::now_unix()
    ));
    let _ = std::fs::create_dir_all(&human_dir);
    let _ = std::fs::create_dir_all(&agent_dir);
    let _ = std::fs::create_dir_all(&private_dir);
    let mut human_ctx = WebContext::new(Some(human_dir));
    let mut agent_ctx = WebContext::new(Some(agent_dir));
    let mut private_ctx = WebContext::new(Some(private_dir.clone()));

    #[cfg(target_os = "linux")]
    let gtk_fixed = {
        use gtk::prelude::*;
        use tao::platform::unix::WindowExtUnix;
        let fixed = gtk::Fixed::new();
        if let Some(vbox) = window.default_vbox() {
            vbox.pack_start(&fixed, true, true, 0);
            fixed.show_all();
        }
        fixed
    };

    let chrome_url = format!("http://127.0.0.1:{port}/browser-chrome");
    let proxy_chrome = proxy.clone();
    let chrome_builder = WebViewBuilder::new()
        .with_url(&chrome_url)
        .with_bounds(Rect {
            position: PhysicalPosition::new(0, 0).into(),
            size: PhysicalSize::new(w.max(640) as u32, chrome_h as u32).into(),
        })
        .with_ipc_handler(move |req| {
            let _ = proxy_chrome.send_event(UserEvent::IpcMessage(req.body().to_string()));
        });
    #[cfg(target_os = "linux")]
    let chrome = build_browser_child(chrome_builder, &window, &gtk_fixed)
        .map_err(|e| format!("Failed to build AitherBrowser chrome: {e}"))?;
    #[cfg(not(target_os = "linux"))]
    let chrome = build_browser_child(chrome_builder, &window)
        .map_err(|e| format!("Failed to build AitherBrowser chrome: {e}"))?;
    let _ = chrome.zoom(1.0);

    let sidecar_url = format!("http://127.0.0.1:{port}/right");
    let sidecar_init = build_awdesk_init_script("right", port);
    let proxy_sc = proxy.clone();
    let sidecar_builder = WebViewBuilder::new()
        .with_url(&sidecar_url)
        .with_initialization_script(&sidecar_init)
        .with_bounds(Rect {
            position: PhysicalPosition::new(w.max(640), chrome_h).into(),
            size: PhysicalSize::new(1, (h - chrome_h).max(200) as u32).into(),
        })
        .with_ipc_handler(move |req| {
            let _ = proxy_sc.send_event(UserEvent::IpcMessage(req.body().to_string()));
        });
    #[cfg(target_os = "linux")]
    let sidecar = build_browser_child(sidecar_builder, &window, &gtk_fixed)
        .map_err(|e| format!("Failed to build AitherBrowser awconnect sidecar: {e}"))?;
    #[cfg(not(target_os = "linux"))]
    let sidecar = build_browser_child(sidecar_builder, &window)
        .map_err(|e| format!("Failed to build AitherBrowser awconnect sidecar: {e}"))?;
    let _ = sidecar.set_visible(false);

    let clean_profile = normalize_browser_profile(initial_profile);
    let resolved_initial = resolve_aither_url(initial_url, port);
    let init_js = build_tab_init_script(port, clean_profile);
    let proxy_tab = proxy.clone();
    let first_ctx = match clean_profile {
        "agent" => &mut agent_ctx,
        "private" => &mut private_ctx,
        _ => &mut human_ctx,
    };
    let content_builder = WebViewBuilder::with_web_context(first_ctx)
        .with_url(&resolved_initial)
        .with_initialization_script(&init_js)
        .with_ipc_handler(move |req| {
            let _ = proxy_tab.send_event(UserEvent::IpcMessage(req.body().to_string()));
        })
        .with_bounds(Rect {
            position: PhysicalPosition::new(0, chrome_h).into(),
            size: PhysicalSize::new(w.max(640) as u32, (h - chrome_h).max(200) as u32).into(),
        });
    #[cfg(target_os = "linux")]
    let content = build_browser_child(content_builder, &window, &gtk_fixed)
        .map_err(|e| format!("Failed to build AitherBrowser initial tab: {e}"))?;
    #[cfg(not(target_os = "linux"))]
    let content = build_browser_child(content_builder, &window)
        .map_err(|e| format!("Failed to build AitherBrowser initial tab: {e}"))?;

    let nb = NativeBrowserWindow {
        window,
        #[cfg(target_os = "linux")]
        gtk_fixed,
        chrome,
        sidecar,
        sidecar_open: false,
        split_open: false,
        split_tab_id: None,
        human_ctx,
        agent_ctx,
        private_ctx,
        private_dir,
        tabs: vec![BrowserTab {
            id: 1,
            url: resolved_initial.clone(),
            title: tab_title_from_url(&resolved_initial),
            profile: clean_profile.to_string(),
            webview: content,
        }],
        popouts: Vec::new(),
        active_tab_id: 1,
        next_tab_id: 2,
        zoom_pct: 100,
        scale: live_scale,
        chrome_h_phys: chrome_h as u32,
        port,
        proxy,
    };
    nb.layout(w as u32, h as u32);
    nb.sync_state(api);
    Ok(nb)
}

pub fn run_awdesk_gui(handle: &AwdeskDaemonHandle) -> Result<(), String> {
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();

    let (mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys, scale) = event_loop
        .primary_monitor()
        .map(|m| {
            let p = m.position();
            let s = m.size();
            (p.x, p.y, s.width as i32, s.height as i32, m.scale_factor().max(1.0))
        })
        .unwrap_or((0, 0, 1920, 1080, 1.0));
    crate::log_startup(&format!(
        "Monitor geometry: origin=({mon_x_phys},{mon_y_phys}) size={mon_w_phys}x{mon_h_phys} scale={scale:.2}"
    ));

    let dip = move |v: f64| -> i32 { (v * scale).round() as i32 };
    let top_h_phys = dip(TOPBAR_HEIGHT_DIP);
    let winstrip_h_phys = dip(WINSTRIP_HEIGHT_DIP);
    let left_w_phys = dip(LEFT_WIDTH_DIP);
    let right_w_phys = dip(RIGHT_WIDTH_DIP);
    let hotbar_h_phys = dip(HOTBAR_HEIGHT_DIP);
    let taskbar_pad_phys = dip(48.0);
    let rail_y_phys = mon_y_phys + top_h_phys;
    let rail_h_phys = (mon_h_phys - top_h_phys - taskbar_pad_phys).max(dip(420.0));

    let initial_state = handle.state.lock().map(|s| s.clone()).unwrap_or_default();
    let is_zen_initial = initial_state.layout_mode.eq_ignore_ascii_case("zen");
    let show_left_initial = !is_zen_initial && !initial_state.auto_hide_left;
    let show_right_initial = !is_zen_initial && initial_state.right_open;
    let show_hotbar_initial = !is_zen_initial && initial_state.hotbar_open;
    let show_winstrip_initial = !is_zen_initial && initial_state.win_strip_open;

    // 1. Top Bar (30 DIPs, WS_POPUP exact height, AppBar when owning :47931)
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

    // 2. Left Rail (236 DIPs)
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

    // 3. Right awcopilot Sidecar (416 DIPs, flush right edge)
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

    // 4. Unified Alt+Space / Fairy Radial HUD (fullscreen transparent, click-through when closed)
    let radial = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "radial",
        "Aither Quick Radial",
        "/quick-radial",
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

    // 4b. Native WebView2 Real 3D VRM Avatar Host (bottom-right, frameless transparent, right-click -> Alt+Space Radial)
    let has_desk_vrm = crate::daemon::resolve_desk_dist_dir().is_some();
    let (av_w_phys, av_h_phys, av_path) = if has_desk_vrm {
        (
            dip(340.0),
            dip(540.0),
            format!(
                "/desk-vrm/index.html?model=http://127.0.0.1:{}/desk-vrm/assets/model-avreg-aither-v2.vrm",
                handle.port
            ),
        )
    } else {
        (dip(110.0), dip(110.0), "/avatar".to_string())
    };
    let av_x_phys = mon_x_phys + mon_w_phys - av_w_phys - dip(18.0);
    let av_y_phys = mon_y_phys + mon_h_phys - taskbar_pad_phys - av_h_phys - dip(10.0);
    let avatar_host = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "avatar",
        "Aither Companion",
        &av_path,
        av_x_phys,
        av_y_phys,
        av_w_phys,
        av_h_phys,
        true,
        true,
        true,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = avatar_host.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, av_x_phys, av_y_phys, av_w_phys, av_h_phys);
    }

    // 4c. Floating White-Gold Winged Fairy Orb (beside Aither, always interactive, draggable, right-click -> Alt+Space Radial)
    let fairy_size_phys = dip(92.0);
    let fairy_x_phys = (av_x_phys - dip(74.0)).max(mon_x_phys + dip(16.0));
    let fairy_y_phys = (av_y_phys + dip(36.0)).max(mon_y_phys + top_h_phys + dip(12.0));
    let fairy_orb = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "fairy",
        "Aither Fairy",
        "/fairy",
        fairy_x_phys,
        fairy_y_phys,
        fairy_size_phys,
        fairy_size_phys,
        true,
        true,
        true,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = fairy_orb.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, fairy_x_phys, fairy_y_phys, fairy_size_phys, fairy_size_phys);
    }

    // 5. Workspace Switcher Popover (under `✦ Zen ▾`)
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

    // 6. Clock Calendar Popover (centered under TopBar clock)
    let cal_w_phys = dip(316.0);
    let cal_h_phys = dip(346.0);
    let cal_x_phys = mon_x_phys + (mon_w_phys - cal_w_phys) / 2;
    let cal_y_phys = mon_y_phys + top_h_phys + dip(6.0);
    let calendar = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "calendar",
        "AitherOS Calendar",
        "/calendar",
        cal_x_phys,
        cal_y_phys,
        cal_w_phys,
        cal_h_phys,
        true,
        true,
        false,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = calendar.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, cal_x_phys, cal_y_phys, cal_w_phys, cal_h_phys);
    }

    // 7. Decision Card Bubble Toast (top-right transparent toast)
    let bub_w_phys = dip(440.0);
    let bub_h_phys = dip(320.0);
    let bub_x_phys = mon_x_phys + mon_w_phys - bub_w_phys - dip(18.0);
    let bub_y_phys = mon_y_phys + top_h_phys + dip(14.0);
    let bubble = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "bubble",
        "AitherOS Decision Bubble",
        "/bubble",
        bub_x_phys,
        bub_y_phys,
        bub_w_phys,
        bub_h_phys,
        true,
        true,
        false,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = bubble.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, true);
        win32_ops::appbar::set_exact_bounds(h, bub_x_phys, bub_y_phys, bub_w_phys, bub_h_phys);
    }

    // 8. OSD HUD Pill (bottom-center transparent, always click-through)
    let osd_w_phys = dip(360.0);
    let osd_h_phys = dip(76.0);
    let osd_x_phys = mon_x_phys + (mon_w_phys - osd_w_phys) / 2;
    let osd_y_phys = mon_y_phys + mon_h_phys - taskbar_pad_phys - osd_h_phys - dip(26.0);
    let osd = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "osd",
        "AitherOS OSD",
        "/osd",
        osd_x_phys,
        osd_y_phys,
        osd_w_phys,
        osd_h_phys,
        true,
        true,
        false,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = osd.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, true);
        win32_ops::appbar::set_exact_bounds(h, osd_x_phys, osd_y_phys, osd_w_phys, osd_h_phys);
        win32_ops::appbar::set_click_through(h, true);
    }

    // 9. Bottom Action Hotbar (60 DIPs tall)
    let hb_w_phys = ((mon_w_phys as f64) * 0.56).round() as i32;
    let hb_x_phys = mon_x_phys + (mon_w_phys - hb_w_phys) / 2;
    let hb_y_phys = mon_y_phys + mon_h_phys - taskbar_pad_phys - hotbar_h_phys - dip(8.0);
    let hotbar = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "hotbar",
        "AitherOS Hotbar",
        "/hotbar",
        hb_x_phys,
        hb_y_phys,
        hb_w_phys,
        hotbar_h_phys,
        true,
        true,
        show_hotbar_initial,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = hotbar.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, true);
        win32_ops::appbar::set_exact_bounds(h, hb_x_phys, hb_y_phys, hb_w_phys, hotbar_h_phys);
    }

    // 10. Window Strip (30 DIPs directly below Top Bar)
    let winstrip = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "winstrip",
        "AitherOS Window Strip",
        "/winstrip",
        mon_x_phys,
        mon_y_phys + top_h_phys,
        mon_w_phys,
        winstrip_h_phys,
        false,
        true,
        show_winstrip_initial,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = winstrip.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, true);
        win32_ops::appbar::set_exact_bounds(h, mon_x_phys, mon_y_phys + top_h_phys, mon_w_phys, winstrip_h_phys);
    }

    // 11. Universal Alt+Space Command Center Search Palette (680x480 transparent frameless centered)
    let cc_w_phys = dip(680.0);
    let cc_h_phys = dip(480.0);
    let cc_x_phys = mon_x_phys + (mon_w_phys - cc_w_phys) / 2;
    let cc_y_phys = mon_y_phys + ((mon_h_phys - cc_h_phys) / 2).max(top_h_phys + dip(24.0));
    let command_center = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "command-center",
        "Aither Command Center",
        "/command-center",
        cc_x_phys,
        cc_y_phys,
        cc_w_phys,
        cc_h_phys,
        true,
        true,
        false,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = command_center.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, cc_x_phys, cc_y_phys, cc_w_phys, cc_h_phys);
    }

    let mut surfaces: HashMap<String, ManagedSurface> = HashMap::new();
    let mut win_to_role: HashMap<WindowId, String> = HashMap::new();
    for (role, surf) in [
        ("topbar", topbar),
        ("left", left_rail),
        ("right", right_rail),
        ("radial", radial),
        ("command-center", command_center),
        ("avatar", avatar_host),
        ("fairy", fairy_orb),
        ("workspace-menu", workspace_menu),
        ("calendar", calendar),
        ("bubble", bubble),
        ("osd", osd),
        ("hotbar", hotbar),
        ("winstrip", winstrip),
    ] {
        win_to_role.insert(surf.window.id(), role.to_string());
        surfaces.insert(role.to_string(), surf);
    }

    // Calm Zero-Clutter Doorbell Tray Menu (plain text only, zero emojis):
    let menu = Menu::new();
    let m_command_center = MenuItem::new("Command Center (Alt+Space)", true, None);
    let m_radial = MenuItem::new("Quick Radial (Ctrl+Alt+R)", true, None);

    let sub_tier = Submenu::new("OS Shell Tier", true);
    let m_tier_hearth = MenuItem::new("HomeOS (Hearth)", true, None);
    let m_tier_aither = MenuItem::new("AitherOS (Workstation)", true, None);
    let m_tier_uprize = MenuItem::new("UprizeOS (Enterprise)", true, None);
    let m_tier_fairies = MenuItem::new("FAIRIES (HPC)", true, None);
    for it in [&m_tier_hearth, &m_tier_aither, &m_tier_uprize, &m_tier_fairies] {
        let _ = sub_tier.append(it);
    }

    let sub_layout = Submenu::new("Shell & Layout", true);
    let m_zen_toggle = MenuItem::new("Toggle Zen / Command Cockpit (Ctrl+Alt+Shift+Z)", true, None);
    let m_standard = MenuItem::new("Switch to Standard Desktop (Ctrl+Alt+Shift+A)", true, None);
    let m_sidecar = MenuItem::new("Toggle awconnect Sidecar (Ctrl+Alt+Shift+C)", true, None);
    let m_left_autohide = MenuItem::new("Left Rail: Auto-Hide / Pin", true, None);
    let m_right_autohide = MenuItem::new("awconnect Sidecar: Auto-Hide / Pin", true, None);
    let m_hotbar = MenuItem::new("Toggle Bottom Hotbar", true, None);
    let m_winstrip = MenuItem::new("Toggle Window Strip", true, None);
    let m_mouse = MenuItem::new("Cycle Mouse Mode (M4+M5)", true, None);
    let m_stay_awake = MenuItem::new("Toggle Stay Awake", true, None);
    for it in [
        &m_zen_toggle,
        &m_standard,
        &m_sidecar,
        &m_left_autohide,
        &m_right_autohide,
        &m_hotbar,
        &m_winstrip,
        &m_mouse,
        &m_stay_awake,
    ] {
        let _ = sub_layout.append(it);
    }

    let m_voice = MenuItem::new("Talk to Aither", true, None);
    let m_snip = MenuItem::new("Freeze-Frame Snip", true, None);
    let m_capture = MenuItem::new("Capture Markup Studio", true, None);
    let m_browser = MenuItem::new("Open AitherBrowser", true, None);
    let m_fairy = MenuItem::new("Toggle Avatar / Fairy", true, None);
    let m_inbox = MenuItem::new("Inbox & Decisions", true, None);
    let m_mission = MenuItem::new("Mission Control & Settings", true, None);
    let m_quit = MenuItem::new("Quit AitherOS", true, None);

    let id_command_center = m_command_center.id().0.clone();
    let id_radial = m_radial.id().0.clone();
    let id_tier_hearth = m_tier_hearth.id().0.clone();
    let id_tier_aither = m_tier_aither.id().0.clone();
    let id_tier_uprize = m_tier_uprize.id().0.clone();
    let id_tier_fairies = m_tier_fairies.id().0.clone();
    let id_zen = m_zen_toggle.id().0.clone();
    let id_standard = m_standard.id().0.clone();
    let id_sidecar = m_sidecar.id().0.clone();
    let id_left_ah = m_left_autohide.id().0.clone();
    let id_right_ah = m_right_autohide.id().0.clone();
    let id_mouse = m_mouse.id().0.clone();
    let id_hotbar = m_hotbar.id().0.clone();
    let id_winstrip = m_winstrip.id().0.clone();
    let id_browser = m_browser.id().0.clone();
    let id_fairy = m_fairy.id().0.clone();
    let id_stay_awake = m_stay_awake.id().0.clone();
    let id_snip = m_snip.id().0.clone();
    let id_capture = m_capture.id().0.clone();
    let id_voice = m_voice.id().0.clone();
    let id_inbox = m_inbox.id().0.clone();
    let id_mission = m_mission.id().0.clone();
    let id_quit = m_quit.id().0.clone();

    let _ = menu.append(&m_command_center);
    let _ = menu.append(&m_radial);
    let _ = menu.append(&sub_tier);
    let _ = menu.append(&sub_layout);
    let _ = menu.append(&PredefinedMenuItem::separator());
    for item in [&m_voice, &m_snip, &m_capture, &m_browser, &m_fairy, &m_inbox] {
        let _ = menu.append(item);
    }
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&m_mission);
    let _ = menu.append(&m_quit);

    let initial_inbox = fetch_waiting_inbox(handle.owns_47931, &handle.decisions);
    let initial_waiting = initial_inbox.len();
    let mut seen_decision_ids: HashSet<String> = initial_inbox
        .iter()
        .filter_map(|c| c.get("id").and_then(|x| x.as_str()).map(|s| s.to_string()))
        .collect();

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

    // Global Hotkeys (Unified Alt+Space Radial + Ctrl+Alt+Space fallback + Ctrl+Alt+R alias)
    let hk_manager = GlobalHotKeyManager::new().ok();
    let hk_alt_space = HotKey::new(Some(Modifiers::ALT), Code::Space);
    let hk_alt_space_fb = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::Space);
    let hk_radial = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyR);
    let hk_sidecar = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyC);
    let hk_zen = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyZ);
    let hk_std = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyA);
    if let Some(ref mgr) = hk_manager {
        let _ = mgr.register(hk_alt_space);
        let _ = mgr.register(hk_alt_space_fb);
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

    // Win32 WH_MOUSE_LL M4+M5 Mouse Mode Chord Hook
    #[cfg(windows)]
    {
        let proxy_m = proxy.clone();
        win32_ops::appbar::start_m4_m5_mouse_hook(move || {
            let _ = proxy_m.send_event(UserEvent::MouseChordM4M5);
        });
    }

    // Background 4-second telemetry + decisions + windows pulse
    let proxy_tick = proxy.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_secs(4));
        if proxy_tick.send_event(UserEvent::PulseTick).is_err() {
            break;
        }
    });

    // Background 60ms lightweight edge-hover, avatar hit-test & OSD auto-hide ticker
    let proxy_edge = proxy.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_millis(60));
        if proxy_edge.send_event(UserEvent::EdgeHoverTick).is_err() {
            break;
        }
    });

    let port = handle.port;
    let owns_47931 = handle.owns_47931;
    let state_arc = handle.state.clone();
    let decisions_arc = handle.decisions.clone();
    let cache_arc = handle.cache.clone();
    let browser_arc = handle.browser_state.clone();
    let cp_bus = handle.control_plane.clone();
    let page_ctx_arc = handle.page_context.clone();
    let recorder_arc = handle.recorder.clone();

    let mut radial_open = false;
    let mut command_center_open = false;
    let mut avatar_visible = true;
    let mut fairy_visible = true;
    #[cfg(windows)]
    let mut avatar_click_through = false;
    let mut avatar_boxes: Vec<(f64, f64, f64, f64)> = Vec::new();
    let mut workspace_menu_open = false;
    let mut calendar_open = false;
    let mut left_visible = show_left_initial;
    #[cfg(windows)]
    let mut left_hover_revealed = false;
    let mut right_visible = show_right_initial;
    #[cfg(windows)]
    let mut right_hover_revealed = false;
    let mut hotbar_visible = show_hotbar_initial;
    let mut winstrip_visible = show_winstrip_initial;
    let mut last_badge_count = initial_waiting;
    let mut osd_hide_at: Option<Instant> = None;
    let mut native_browser: Option<NativeBrowserWindow> = None;

    event_loop.run(move |event, elwt, control_flow| {
        *control_flow = ControlFlow::Wait;

        let broadcast_state = |surfs: &HashMap<String, ManagedSurface>, st_val: &Value| {
            for s in surfs.values() {
                s.dispatch_js("shell-state", st_val);
            }
        };

        let show_osd = |surfs: &HashMap<String, ManagedSurface>,
                        hide_slot: &mut Option<Instant>,
                        text: &str,
                        sub: &str| {
            if let Some(o) = surfs.get("osd") {
                o.window.set_visible(true);
                o.dispatch_js(
                    "osd",
                    &json!({ "text": text, "sub": sub, "durationMs": 1600 }),
                );
                *hide_slot = Some(Instant::now() + Duration::from_millis(1700));
            }
        };

        let show_bubble = |surfs: &HashMap<String, ManagedSurface>, payload: Value| {
            if let Some(b) = surfs.get("bubble") {
                b.window.set_visible(true);
                b.dispatch_js("bubble", &payload);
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
            let max_w = ((mon_w_phys as f64) * 0.92).round() as i32;
            let max_h = (((mon_h_phys - top_h_phys - taskbar_pad_phys) as f64) * 0.92).round() as i32;
            let pw = ((w_dip * scale).round() as i32).min(max_w).max(480);
            let ph = ((h_dip * scale).round() as i32).min(max_h).max(360);
            let x = mon_x_phys + ((mon_w_phys - pw) / 2).max(16);
            let y = mon_y_phys + top_h_phys + (((mon_h_phys - top_h_phys - taskbar_pad_phys) - ph) / 2).max(12);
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

        let open_browser = |browser_slot: &mut Option<NativeBrowserWindow>, url: &str, profile: &str| {
            let target = resolve_aither_url(url, port);
            if let Some(ref mut b) = browser_slot {
                b.window.set_visible(true);
                b.window.set_focus();
                b.open_tab(profile, &target, &browser_arc);
                return;
            }
            if let Ok(nb) = spawn_native_browser(
                elwt,
                proxy.clone(),
                port,
                &target,
                profile,
                mon_x_phys,
                mon_y_phys,
                mon_w_phys,
                mon_h_phys,
                scale,
                &browser_arc,
            ) {
                *browser_slot = Some(nb);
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

        let cycle_mouse_mode = |surfs: &HashMap<String, ManagedSurface>,
                                hide_slot: &mut Option<Instant>| {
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
            if let Some(top) = surfs.get("topbar") {
                let js = format!(
                    "var mp=document.getElementById('modePill');if(mp)mp.textContent={:?};",
                    next_mode
                );
                let _ = top.webview.evaluate_script(&js);
            }
            show_osd(surfs, hide_slot, &format!("Mouse Mode: {next_mode}"), "M4+M5 cycles");
        };

        let apply_layout_mode = |surfs: &HashMap<String, ManagedSurface>,
                                 hide_slot: &mut Option<Instant>,
                                 mode: &str,
                                 left_vis: &mut bool,
                                 right_vis: &mut bool| {
            let m = mode.to_lowercase();
            let top_on = m != "standard";
            let is_zen = m == "zen";
            let auto_hide_l = state_arc.lock().map(|s| s.auto_hide_left).unwrap_or(true);
            *left_vis = m == "command" && !auto_hide_l;
            if is_zen || !top_on {
                *right_vis = false;
            }
            if let Some(top) = surfs.get("topbar") {
                top.window.set_visible(top_on);
                #[cfg(windows)]
                {
                    let hwnd = top.window.hwnd();
                    if top_on {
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
                st.layout_mode = m.clone();
                st.left_open = *left_vis;
                st.right_open = *right_vis;
                save_persisted_state(&st);
                let v = st.to_electron_json();
                broadcast_state(surfs, &v);
            }
            let label = match m.as_str() {
                "zen" => "Zen Mode",
                "standard" => "Standard Desktop",
                _ => "Command Cockpit",
            };
            show_osd(surfs, hide_slot, label, "AitherOS Layout");
        };

        let set_radial_open = |surfs: &HashMap<String, ManagedSurface>, open: bool, page: usize, flag: &mut bool| {
            *flag = open;
            if let Some(r) = surfs.get("radial") {
                #[cfg(windows)]
                win32_ops::appbar::set_click_through(r.window.hwnd(), !open);
                r.window.set_visible(open);
                if open {
                    r.window.set_focus();
                }
                r.dispatch_js("radial:state", &json!({ "open": open, "visible": open, "page": page }));
            }
        };

        let set_ui_tier = |surfs: &HashMap<String, ManagedSurface>,
                           hide_slot: &mut Option<Instant>,
                           tier: &str| {
            let clean = match tier.to_ascii_lowercase().as_str() {
                "hearth" | "homeos" => "hearth",
                "uprizeos" | "enterprise" => "uprizeos",
                "fairies" | "hpc" => "fairies",
                _ => "aitheros",
            };
            if let Ok(mut st) = state_arc.lock() {
                st.ui_shell = clean.to_string();
                save_persisted_state(&st);
                let v = st.to_electron_json();
                broadcast_state(surfs, &v);
            }
            let title = match clean {
                "hearth" => "HomeOS (Hearth)",
                "uprizeos" => "UprizeOS (Enterprise)",
                "fairies" => "FAIRIES (HPC)",
                _ => "AitherOS (Workstation)",
            };
            show_osd(surfs, hide_slot, title, "OS Shell Tier");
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

        let set_calendar_open = |surfs: &HashMap<String, ManagedSurface>, open: bool, flag: &mut bool| {
            *flag = open;
            if let Some(cal) = surfs.get("calendar") {
                cal.window.set_visible(open);
                if open {
                    cal.window.set_focus();
                    cal.dispatch_js("theme", &load_theme());
                }
            }
        };

        let set_command_center_open =
            |surfs: &HashMap<String, ManagedSurface>, open: bool, flag: &mut bool| {
                *flag = open;
                if let Some(cc) = surfs.get("command-center") {
                    cc.window.set_visible(open);
                    if open {
                        cc.window.set_focus();
                        cc.dispatch_js("command-center:open", &json!({ "open": true }));
                    }
                }
            };

        macro_rules! dispatch_shell_cmd {
            ($cmd_str:expr, $arg_opt:expr) => {{
                let cmd: &str = $cmd_str;
                let arg: Option<&Value> = $arg_opt;
                match cmd {
                    "radial.open" => {
                        let page = arg
                            .and_then(|a| a.get("page").and_then(|x| x.as_u64()))
                            .unwrap_or(0) as usize;
                        set_command_center_open(&surfaces, false, &mut command_center_open);
                        set_radial_open(&surfaces, !radial_open, page, &mut radial_open);
                    }
                    "command-center.open" | "search.universal" => {
                        set_radial_open(&surfaces, false, 0, &mut radial_open);
                        set_command_center_open(&surfaces, !command_center_open, &mut command_center_open);
                    }
                    "browser.open" | "browser.agent-open" => {
                        let default_prof = if cmd == "browser.agent-open" { "agent" } else { "human" };
                        let u = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("url").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("https://app.aitherium.com/one");
                        let prof = arg
                            .and_then(|a| a.get("profile").and_then(|x| x.as_str()))
                            .unwrap_or(default_prof);
                        open_browser(&mut native_browser, u, prof);
                    }
                    "browser.switch" => {
                        let tid = arg
                            .and_then(|a| {
                                a.as_u64()
                                    .or_else(|| a.get("id").and_then(|x| x.as_u64()))
                                    .or_else(|| a.get("tabId").and_then(|x| x.as_u64()))
                            })
                            .unwrap_or(0);
                        if let Some(ref mut nb) = native_browser {
                            nb.window.set_visible(true);
                            nb.window.set_focus();
                            nb.switch_tab(tid, &browser_arc);
                        }
                    }
                    "chuzz.open" => {
                        let u = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("url").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("");
                        let res = browser_engines::chuzz_open(u, false);
                        let ok = res.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if ok { "Chuzz Launched" } else { "Chuzz Not Installed" },
                            "Rust / Blitz Engine",
                        );
                    }
                    "obscura.start" => {
                        let res = browser_engines::obscura_start();
                        let ok = res.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if ok { "Obscura Stealth MCP: LIVE" } else { "Obscura Offline" },
                            "Loopback :3000",
                        );
                    }
                    "obscura.navigate" => {
                        let u = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("url").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("");
                        if !u.is_empty() {
                            let res = browser_engines::obscura_call("browser_navigate", json!({ "url": u }));
                            let ok = res.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                            show_osd(
                                &surfaces,
                                &mut osd_hide_at,
                                if ok { "Obscura Navigated" } else { "Obscura Unavailable" },
                                u,
                            );
                        }
                    }
                    "display.mode.avatar" | "display.mode.fairy" | "display.mode.both" | "display.mode.swarm" => {
                        let mode = cmd.trim_start_matches("display.mode.");
                        if let Ok(mut st) = state_arc.lock() {
                            st.avatar_mode = mode.to_string();
                            save_persisted_state(&st);
                            let v = st.to_electron_json();
                            broadcast_state(&surfaces, &v);
                        }
                        avatar_visible = mode == "avatar" || mode == "both" || mode == "swarm";
                        fairy_visible = mode == "fairy" || mode == "both" || mode == "swarm";
                        if let Some(av) = surfaces.get("avatar") {
                            av.window.set_visible(avatar_visible);
                            av.dispatch_js("avatar:badge", &json!({ "waiting": last_badge_count, "mode": mode }));
                        }
                        if let Some(fy) = surfaces.get("fairy") {
                            fy.window.set_visible(fairy_visible);
                            fy.dispatch_js("avatar:badge", &json!({ "waiting": last_badge_count, "mode": mode }));
                        }
                        show_osd(&surfaces, &mut osd_hide_at, &format!("Companion Mode: {}", mode.to_uppercase()), "Zero-Electron Stage");
                    }
                    "fairy.toggle" | "avatar.toggle" => {
                        let next = !(avatar_visible || fairy_visible);
                        avatar_visible = next;
                        fairy_visible = next;
                        if let Some(av) = surfaces.get("avatar") {
                            av.window.set_visible(avatar_visible);
                        }
                        if let Some(fy) = surfaces.get("fairy") {
                            fy.window.set_visible(fairy_visible);
                        }
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if next { "Aither & Fairy: ON" } else { "Aither & Fairy: Hidden" },
                            "Right-click for Alt+Space Radial",
                        );
                    }
                    "files.open" => win32_ops::open_files(),
                    "app.strata" => open_browser(&mut native_browser, "https://app.aitherium.com/solo?app=strata", "human"),
                    "terminal.open" => {
                        let title = arg.and_then(|a| a.get("title")).and_then(|x| x.as_str());
                        win32_ops::open_terminal(false, title);
                    }
                    "terminal.pwsh" => win32_ops::open_terminal(true, None),
                    "snip.region" => win32_ops::open_snip(),
                    "capture.studio" | "capture.markup" | "shell.capture-markup" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "capture-studio",
                            "AitherOS Capture Markup Studio",
                            "/capture-studio",
                            1040.0,
                            720.0,
                        );
                    }
                    "pins.open" | "board.new" | "boards.open" | "clipboard.open" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "pins-board",
                            "AitherOS Pins, Boards & Clipboard",
                            "/pins-board",
                            980.0,
                            680.0,
                        );
                    }
                    "oobe.open" | "setup.open" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "oobe",
                            "AitherOS First-Boot Setup",
                            "/oobe",
                            760.0,
                            640.0,
                        );
                    }
                    "record.region" | "record.start" => {
                        let mode = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("mode").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("screen");
                        let res = workspace_tools::start_recording(&recorder_arc, mode);
                        cp_bus.push_event("recording", res.clone());
                        for s in surfaces.values() {
                            s.dispatch_js("recording-state", &res);
                        }
                        let ok = res.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                        let sub = res
                            .get("error")
                            .or_else(|| res.get("file"))
                            .and_then(|x| x.as_str())
                            .unwrap_or("Screen Recorder");
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if ok { "Recording Started" } else { "Recorder Unavailable" },
                            sub,
                        );
                    }
                    "record.stop" => {
                        let res = workspace_tools::stop_recording(&recorder_arc);
                        cp_bus.push_event("recording", res.clone());
                        for s in surfaces.values() {
                            s.dispatch_js("recording-state", &res);
                        }
                        let ok = res.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                        let sub = res
                            .get("file")
                            .or_else(|| res.get("error"))
                            .and_then(|x| x.as_str())
                            .unwrap_or("Screen Recorder");
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if ok { "Recording Saved" } else { "Not Recording" },
                            sub,
                        );
                    }
                    "input.key.volume_up" => {
                        let res = win32_ops::adjust_volume(5);
                        if let Some(vol) = res.get("volume").and_then(|x| x.as_i64()) {
                            show_osd(&surfaces, &mut osd_hide_at, &format!("Volume {vol}%"), "Speaker");
                        }
                    }
                    "input.key.volume_down" => {
                        let res = win32_ops::adjust_volume(-5);
                        if let Some(vol) = res.get("volume").and_then(|x| x.as_i64()) {
                            show_osd(&surfaces, &mut osd_hide_at, &format!("Volume {vol}%"), "Speaker");
                        }
                    }
                    "input.key.volume_mute" => {
                        let res = win32_ops::toggle_volume_mute();
                        let muted = res.get("muted").and_then(|x| x.as_bool()).unwrap_or(false);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if muted { "Speaker Muted" } else { "Speaker Live" },
                            "CoreAudio",
                        );
                    }
                    "audio.mic.mute" => {
                        let res = win32_ops::toggle_mic_mute();
                        let muted = res.get("micMuted").and_then(|x| x.as_bool()).unwrap_or(false);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if muted { "Mic Muted" } else { "Mic Live" },
                            "CoreAudio",
                        );
                    }
                    "voice.talk" | "input.dictate" | "shell.voice-route" | "voice.route" => {
                        open_right_tab(&surfaces, &mut right_visible, Some("connect"));
                    }
                    "shell.xr" => open_browser(&mut native_browser, "https://app.aitherium.com/solo?app=xr", "human"),
                    "shell.handcam" => open_browser(&mut native_browser, "https://app.aitherium.com/solo?app=xr&mode=handcam", "human"),
                    "shell.system" | "shell.model-posture" => {
                        open_right_tab(&surfaces, &mut right_visible, Some("system"));
                    }
                    "shell.harness" | "shell.ops" | "shell.c2" => {
                        open_right_tab(&surfaces, &mut right_visible, Some("harness"));
                    }
                    "inbox.open" => open_right_tab(&surfaces, &mut right_visible, Some("inbox")),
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
                    "shell.hotbar" => {
                        hotbar_visible = !hotbar_visible;
                        if let Some(hb) = surfaces.get("hotbar") {
                            hb.window.set_visible(hotbar_visible);
                            if hotbar_visible {
                                hb.dispatch_js("windows-changed", &win32_ops::list_open_windows());
                            }
                        }
                    }
                    "shell.zen" => apply_layout_mode(&surfaces, &mut osd_hide_at, "zen", &mut left_visible, &mut right_visible),
                    "shell.command" => apply_layout_mode(&surfaces, &mut osd_hide_at, "command", &mut left_visible, &mut right_visible),
                    "shell.standard" | "shell.off" => apply_layout_mode(&surfaces, &mut osd_hide_at, "standard", &mut left_visible, &mut right_visible),
                    "shell.set-ui-shell" => {
                        let tier = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("shellId").and_then(|x| x.as_str()))
                                    .or_else(|| a.get("uiShell").and_then(|x| x.as_str()))
                                    .or_else(|| a.get("tier").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("aitheros");
                        set_ui_tier(&surfaces, &mut osd_hide_at, tier);
                    }
                    "shell.tier.hearth" | "shell.tier.aitheros" | "shell.tier.uprizeos" | "shell.tier.fairies" => {
                        let tier = cmd.trim_start_matches("shell.tier.");
                        set_ui_tier(&surfaces, &mut osd_hide_at, tier);
                    }
                    "shell.layout-toggle" => {
                        let cur_zen = state_arc
                            .lock()
                            .map(|s| s.layout_mode.eq_ignore_ascii_case("zen"))
                            .unwrap_or(true);
                        apply_layout_mode(
                            &surfaces,
                            &mut osd_hide_at,
                            if cur_zen { "command" } else { "zen" },
                            &mut left_visible,
                            &mut right_visible,
                        );
                    }
                    "shell.mouse-cycle" => cycle_mouse_mode(&surfaces, &mut osd_hide_at),
                    "app.calendar" => set_calendar_open(&surfaces, !calendar_open, &mut calendar_open),
                    "calendar.close" => set_calendar_open(&surfaces, false, &mut calendar_open),
                    "app.calendar.web" => open_browser(&mut native_browser, "https://app.aitherium.com/solo?app=calendar", "human"),
                    "bubble.close" | "bubble.dismiss" => {
                        if let Some(b) = surfaces.get("bubble") {
                            b.window.set_visible(false);
                        }
                    }
                    "app.launch" => {
                        if let Some(tgt) = arg.and_then(|a| a.get("target")).and_then(|x| x.as_str()) {
                            if is_safe_launch_target(tgt) {
                                win32_ops::open_url(tgt);
                            }
                        }
                    }
                    "shell.user-hub" | "app.profile" | "app.aitherone" | "console.open" => {
                        open_browser(&mut native_browser, "https://app.aitherium.com/one", "human");
                    }
                    "settings.open" | "app.cmdctr" | "mission-control" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "mission-control",
                            "AitherOS Mission Control",
                            "/mission-control",
                            1540.0,
                            960.0,
                        );
                    }
                    "launcher.open" | "rolodex.open" | "app.rolodex" => {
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
                    "launcher.close" => {
                        if let Some(s) = surfaces.get("launcher") {
                            s.window.set_visible(false);
                        }
                    }
                    "app.cmdctr.close" | "mission-control.close" | "settings.close" => {
                        if let Some(s) = surfaces.get("mission-control") {
                            s.window.set_visible(false);
                        }
                    }
                    "mesh.close" => {
                        if let Some(s) = surfaces.get("mesh") {
                            s.window.set_visible(false);
                        }
                    }
                    "beadspace.close" => {
                        if let Some(s) = surfaces.get("beadspace") {
                            s.window.set_visible(false);
                        }
                    }
                    "bubble.close" => {
                        if let Some(s) = surfaces.get("bubble") {
                            s.window.set_visible(false);
                        }
                    }
                    "calendar.close" => {
                        set_calendar_open(&surfaces, false, &mut calendar_open);
                    }
                    "capture.close" | "capture-studio.close" => {
                        if let Some(s) = surfaces.get("capture-studio") {
                            s.window.set_visible(false);
                        }
                    }
                    "pins.close" | "boards.close" => {
                        if let Some(s) = surfaces.get("pins-board") {
                            s.window.set_visible(false);
                        }
                    }
                    "oobe.close" => {
                        if let Some(s) = surfaces.get("oobe") {
                            s.window.set_visible(false);
                        }
                    }
                    "expedition.close" | "stratagem.close" => {
                        for k in ["expedition", "stratagem", "mission-control"] {
                            if let Some(s) = surfaces.get(k) {
                                s.window.set_visible(false);
                            }
                        }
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
                    "power.sleep" => win32_ops::sleep_workstation(),
                    "power.hibernate" => win32_ops::hibernate_workstation(),
                    "power.settings" => win32_ops::open_power_settings(),
                    "power.stay-awake" => {
                        let explicit = arg.and_then(|a| a.get("enabled").and_then(|x| x.as_bool()));
                        let on = if let Ok(mut st) = state_arc.lock() {
                            st.stay_awake = explicit.unwrap_or(!st.stay_awake);
                            win32_ops::set_stay_awake(st.stay_awake);
                            st.stay_awake
                        } else {
                            explicit.unwrap_or(false)
                        };
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if on { "Stay Awake: ON" } else { "Stay Awake: OFF" },
                            "Display & Sleep Lock",
                        );
                    }
                    c if c.starts_with("wol.wake:") => {
                        let target = c.trim_start_matches("wol.wake:").trim();
                        let res = win32_ops::send_wol_magic_packet(&aither_home(), target);
                        let ok = res.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
                        let msg = if ok {
                            format!("WoL Magic Packet → {target}")
                        } else {
                            format!("WoL failed: {target}")
                        };
                        show_osd(&surfaces, &mut osd_hide_at, &msg, "Fleet Power");
                    }
                    "quit" => {
                        #[cfg(windows)]
                        win32_ops::appbar::unregister_all();
                        *control_flow = ControlFlow::Exit;
                    }
                    other => {
                        if other.starts_with("http://") || other.starts_with("https://") {
                            open_browser(&mut native_browser, other, "human");
                        } else if let Some(u) = arg.and_then(|a| a.as_str()) {
                            if u.starts_with("http://") || u.starts_with("https://") {
                                open_browser(&mut native_browser, u, "human");
                            }
                        }
                    }
                }
            }};
        }

        match event {
            Event::WindowEvent {
                window_id,
                event: WindowEvent::CloseRequested,
                ..
            } => {
                if let Some(ref mut nb) = native_browser {
                    if nb.window.id() == window_id {
                        nb.window.set_visible(false);
                        return;
                    }
                    let before = nb.popouts.len();
                    nb.popouts.retain(|p| p.window.id() != window_id);
                    if nb.popouts.len() != before {
                        return;
                    }
                }
                if let Some(role) = win_to_role.get(&window_id).cloned() {
                    if let Some(s) = surfaces.get(&role) {
                        s.window.set_visible(false);
                    }
                    match role.as_str() {
                        "right" => right_visible = false,
                        "left" => left_visible = false,
                        "workspace-menu" => workspace_menu_open = false,
                        "calendar" => calendar_open = false,
                        "command-center" => command_center_open = false,
                        _ => {}
                    }
                }
            }
            Event::WindowEvent {
                window_id,
                event: WindowEvent::Resized(new_size),
                ..
            } => {
                if let Some(ref nb) = native_browser {
                    if nb.window.id() == window_id {
                        nb.layout(new_size.width, new_size.height);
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
                    } else if role == "calendar" && calendar_open {
                        set_calendar_open(&surfaces, false, &mut calendar_open);
                    } else if role == "command-center" && command_center_open {
                        set_command_center_open(&surfaces, false, &mut command_center_open);
                    }
                }
            }
            Event::UserEvent(UserEvent::MouseChordM4M5) => {
                cycle_mouse_mode(&surfaces, &mut osd_hide_at);
            }
            Event::UserEvent(UserEvent::EdgeHoverTick) => {
                // Drain HTTP /api/browser/* commands queued from :47931
                let pending_browser_cmds: Vec<Value> = browser_arc
                    .lock()
                    .map(|mut b| std::mem::take(&mut b.pending_cmds))
                    .unwrap_or_default();
                for cmd in pending_browser_cmds {
                    let act = cmd.get("action").and_then(|x| x.as_str()).unwrap_or("");
                    match act {
                        "new-tab" => {
                            let prof = cmd.get("profile").and_then(|x| x.as_str()).unwrap_or("human");
                            let u = cmd.get("url").and_then(|x| x.as_str()).unwrap_or("https://app.aitherium.com/one");
                            open_browser(&mut native_browser, u, prof);
                        }
                        "switch-tab" => {
                            let tid = cmd.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
                            if let Some(ref mut nb) = native_browser {
                                nb.switch_tab(tid, &browser_arc);
                            }
                        }
                        "close-tab" => {
                            let tid = cmd.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
                            if let Some(ref mut nb) = native_browser {
                                nb.close_tab(tid, &browser_arc);
                            }
                        }
                        "toggle-sidecar" => {
                            if let Some(ref mut nb) = native_browser {
                                nb.toggle_sidecar(&browser_arc);
                            }
                        }
                        "toggle-split" => {
                            if let Some(ref mut nb) = native_browser {
                                nb.toggle_split(&browser_arc);
                            }
                        }
                        _ => {}
                    }
                }
                // Drain v0.7.0 control_plane UI commands (/commands/run, /cmd, /mcp, /os/control)
                for item in cp_bus.drain_cmds() {
                    let cmd = item.get("cmd").and_then(|x| x.as_str()).unwrap_or("");
                    let arg = item.get("arg");
                    if !cmd.is_empty() {
                        dispatch_shell_cmd!(cmd, arg);
                    }
                }
                if let Some(deadline) = osd_hide_at {
                    if Instant::now() >= deadline {
                        osd_hide_at = None;
                        if let Some(o) = surfaces.get("osd") {
                            o.window.set_visible(false);
                        }
                    }
                }
                #[cfg(windows)]
                if let Some((cx, cy)) = win32_ops::appbar::get_cursor_pos() {
                    // Dynamic Win32 { forward: true } hit-test for the 3D VRM avatar window:
                    // interactive whenever cursor is over the 3D body silhouette, click-through on empty alpha.
                    if avatar_visible {
                        if let Some(av) = surfaces.get("avatar") {
                            if let Ok(pos) = av.window.outer_position() {
                                let sz = av.window.outer_size();
                                let sf = av.window.scale_factor().max(1.0);
                                let lx = (cx - pos.x) as f64 / sf;
                                let ly = (cy - pos.y) as f64 / sf;
                                let lw = (sz.width as f64) / sf;
                                let lh = (sz.height as f64) / sf;
                                let in_win = lx >= 0.0 && ly >= 0.0 && lx <= lw && ly <= lh;
                                let over_body = if !in_win {
                                    false
                                } else if !avatar_boxes.is_empty() {
                                    avatar_boxes.iter().any(|(bx, by, bw, bh)| {
                                        lx >= bx - 22.0
                                            && lx <= bx + bw + 22.0
                                            && ly >= by - 22.0
                                            && ly <= by + bh + 22.0
                                    })
                                } else {
                                    lx >= lw * 0.16
                                        && lx <= lw * 0.84
                                        && ly >= lh * 0.06
                                        && ly <= lh * 0.96
                                };
                                let want_ct = !over_body;
                                if want_ct != avatar_click_through {
                                    avatar_click_through = want_ct;
                                    win32_ops::appbar::set_click_through(av.window.hwnd(), want_ct);
                                }
                            }
                        }
                    }
                    let (auto_l, auto_r, is_std) = state_arc
                        .lock()
                        .map(|s| {
                            (
                                s.auto_hide_left,
                                s.auto_hide_right,
                                s.layout_mode.eq_ignore_ascii_case("standard"),
                            )
                        })
                        .unwrap_or((true, false, false));
                    if !is_std && cy > mon_y_phys + top_h_phys {
                        // Left edge hover reveal/hide
                        if auto_l {
                            if cx <= mon_x_phys + 3 && !left_visible {
                                left_visible = true;
                                left_hover_revealed = true;
                                if let Some(l) = surfaces.get("left") {
                                    l.window.set_visible(true);
                                }
                            } else if left_hover_revealed && cx > mon_x_phys + left_w_phys + 48 {
                                left_visible = false;
                                left_hover_revealed = false;
                                if let Some(l) = surfaces.get("left") {
                                    l.window.set_visible(false);
                                }
                            }
                        }
                        // Right edge hover reveal/hide
                        if auto_r {
                            if cx >= mon_x_phys + mon_w_phys - 4 && !right_visible {
                                right_visible = true;
                                right_hover_revealed = true;
                                if let Some(r) = surfaces.get("right") {
                                    r.window.set_visible(true);
                                }
                            } else if right_hover_revealed
                                && cx < mon_x_phys + mon_w_phys - right_w_phys - 48
                            {
                                right_visible = false;
                                right_hover_revealed = false;
                                if let Some(r) = surfaces.get("right") {
                                    r.window.set_visible(false);
                                }
                            }
                        }
                    }
                }
            }
            Event::UserEvent(UserEvent::PulseTick) => {
                let inbox = fetch_waiting_inbox(owns_47931, &decisions_arc);
                let waiting = inbox.len();
                // Auto-pop Decision Card Bubble when a brand-new decision arrives
                for card in &inbox {
                    if let Some(cid) = card.get("id").and_then(|x| x.as_str()) {
                        if !cid.is_empty() && seen_decision_ids.insert(cid.to_string()) {
                            show_bubble(
                                &surfaces,
                                json!({
                                    "cardId": cid,
                                    "title": card.get("title").and_then(|x| x.as_str()).unwrap_or("Decision Waiting"),
                                    "text": card.get("summary").and_then(|x| x.as_str()).unwrap_or(""),
                                    "spirit": card.get("agent").and_then(|x| x.as_str()).unwrap_or("aither"),
                                    "facts": card.get("facts").cloned().unwrap_or_else(|| json!([])),
                                    "options": card.get("options").cloned().unwrap_or_else(|| json!([])),
                                    "persistent": true
                                }),
                            );
                            break;
                        }
                    }
                }

                let telem = fetch_host_telemetry_cached(&cache_arc, false);
                for s in surfaces.values() {
                    s.dispatch_js("telemetry-update", &telem);
                }
                if hotbar_visible || winstrip_visible {
                    let wins = win32_ops::list_open_windows();
                    if let Some(hb) = surfaces.get("hotbar") {
                        hb.dispatch_js("windows-changed", &wins);
                    }
                    if let Some(ws) = surfaces.get("winstrip") {
                        ws.dispatch_js("windows-changed", &wins);
                    }
                }
                let (house, av_mode) = state_arc
                    .lock()
                    .map(|s| (s.house.clone(), s.avatar_mode.clone()))
                    .unwrap_or_else(|_| ("Aitherium".to_string(), "both".to_string()));
                if let Some(av) = surfaces.get("avatar") {
                    av.dispatch_js("avatar:badge", &json!({ "waiting": waiting, "mode": av_mode }));
                }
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
                if id == hk_alt_space.id() {
                    set_radial_open(&surfaces, false, 0, &mut radial_open);
                    set_command_center_open(&surfaces, !command_center_open, &mut command_center_open);
                } else if id == hk_radial.id() || id == hk_alt_space_fb.id() {
                    set_command_center_open(&surfaces, false, &mut command_center_open);
                    set_radial_open(&surfaces, !radial_open, 0, &mut radial_open);
                } else if id == hk_sidecar.id() {
                    right_visible = !right_visible;
                    #[cfg(windows)]
                    {
                        right_hover_revealed = false;
                    }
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
                        &mut osd_hide_at,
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
                        &mut osd_hide_at,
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
                } else if id == id_command_center {
                    set_radial_open(&surfaces, false, 0, &mut radial_open);
                    set_command_center_open(&surfaces, !command_center_open, &mut command_center_open);
                } else if id == id_radial {
                    set_command_center_open(&surfaces, false, &mut command_center_open);
                    set_radial_open(&surfaces, !radial_open, 0, &mut radial_open);
                } else if id == id_tier_hearth {
                    set_ui_tier(&surfaces, &mut osd_hide_at, "hearth");
                } else if id == id_tier_aither {
                    set_ui_tier(&surfaces, &mut osd_hide_at, "aitheros");
                } else if id == id_tier_uprize {
                    set_ui_tier(&surfaces, &mut osd_hide_at, "uprizeos");
                } else if id == id_tier_fairies {
                    set_ui_tier(&surfaces, &mut osd_hide_at, "fairies");
                } else if id == id_zen {
                    let cur_zen = state_arc
                        .lock()
                        .map(|s| s.layout_mode.eq_ignore_ascii_case("zen"))
                        .unwrap_or(true);
                    apply_layout_mode(
                        &surfaces,
                        &mut osd_hide_at,
                        if cur_zen { "command" } else { "zen" },
                        &mut left_visible,
                        &mut right_visible,
                    );
                } else if id == id_standard {
                    apply_layout_mode(
                        &surfaces,
                        &mut osd_hide_at,
                        "standard",
                        &mut left_visible,
                        &mut right_visible,
                    );
                } else if id == id_sidecar {
                    right_visible = !right_visible;
                    #[cfg(windows)]
                    {
                        right_hover_revealed = false;
                    }
                    if let Some(s) = surfaces.get("right") {
                        s.window.set_visible(right_visible);
                        if right_visible {
                            s.window.set_focus();
                        }
                    }
                } else if id == id_left_ah {
                    let next = if let Ok(mut st) = state_arc.lock() {
                        st.auto_hide_left = !st.auto_hide_left;
                        save_persisted_state(&st);
                        st.auto_hide_left
                    } else {
                        true
                    };
                    left_visible = !next;
                    if let Some(l) = surfaces.get("left") {
                        l.window.set_visible(left_visible);
                    }
                    show_osd(
                        &surfaces,
                        &mut osd_hide_at,
                        if next { "Left Rail: Auto-Hide" } else { "Left Rail: Pinned" },
                        "Hover left screen edge",
                    );
                } else if id == id_right_ah {
                    let next = if let Ok(mut st) = state_arc.lock() {
                        st.auto_hide_right = !st.auto_hide_right;
                        save_persisted_state(&st);
                        st.auto_hide_right
                    } else {
                        false
                    };
                    show_osd(
                        &surfaces,
                        &mut osd_hide_at,
                        if next { "Sidecar: Auto-Hide" } else { "Sidecar: Pinned" },
                        "Hover right screen edge",
                    );
                } else if id == id_mouse {
                    cycle_mouse_mode(&surfaces, &mut osd_hide_at);
                } else if id == id_hotbar {
                    hotbar_visible = !hotbar_visible;
                    if let Some(hb) = surfaces.get("hotbar") {
                        hb.window.set_visible(hotbar_visible);
                        if hotbar_visible {
                            hb.dispatch_js("windows-changed", &win32_ops::list_open_windows());
                        }
                    }
                    if let Ok(mut st) = state_arc.lock() {
                        st.hotbar_open = hotbar_visible;
                        save_persisted_state(&st);
                        let v = st.to_electron_json();
                        broadcast_state(&surfaces, &v);
                    }
                } else if id == id_winstrip {
                    winstrip_visible = !winstrip_visible;
                    if let Some(ws) = surfaces.get("winstrip") {
                        ws.window.set_visible(winstrip_visible);
                        if winstrip_visible {
                            ws.dispatch_js("windows-changed", &win32_ops::list_open_windows());
                        }
                    }
                    if let Ok(mut st) = state_arc.lock() {
                        st.win_strip_open = winstrip_visible;
                        save_persisted_state(&st);
                        let v = st.to_electron_json();
                        broadcast_state(&surfaces, &v);
                    }
                } else if id == id_browser {
                    open_browser(&mut native_browser, "https://app.aitherium.com/one", "human");
                } else if id == id_fairy {
                    let next = !(avatar_visible || fairy_visible);
                    avatar_visible = next;
                    fairy_visible = next;
                    if let Some(av) = surfaces.get("avatar") {
                        av.window.set_visible(avatar_visible);
                    }
                    if let Some(fy) = surfaces.get("fairy") {
                        fy.window.set_visible(fairy_visible);
                    }
                    show_osd(
                        &surfaces,
                        &mut osd_hide_at,
                        if next { "Aither & Fairy: ON" } else { "Aither & Fairy: Hidden" },
                        "Right-click for Alt+Space Radial",
                    );
                } else if id == id_stay_awake {
                    let on = if let Ok(mut st) = state_arc.lock() {
                        st.stay_awake = !st.stay_awake;
                        win32_ops::set_stay_awake(st.stay_awake);
                        st.stay_awake
                    } else {
                        false
                    };
                    show_osd(
                        &surfaces,
                        &mut osd_hide_at,
                        if on { "Stay Awake: ON" } else { "Stay Awake: OFF" },
                        "Display & Sleep Lock",
                    );
                } else if id == id_snip {
                    win32_ops::open_snip();
                } else if id == id_capture {
                    open_panel(
                        &mut surfaces,
                        &mut win_to_role,
                        "capture-studio",
                        "AitherOS Capture Markup Studio",
                        "/capture-studio",
                        1040.0,
                        720.0,
                    );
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
                        1540.0,
                        960.0,
                    );
                }
            }
            Event::UserEvent(UserEvent::IpcMessage(raw)) => {
                if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                    let typ = v.get("type").and_then(|x| x.as_str()).unwrap_or("");
                    match typ {
                        "browser:ctl" => {
                            let act = v.get("action").and_then(|x| x.as_str()).unwrap_or("");
                            let url = v.get("url").and_then(|x| x.as_str()).unwrap_or("");
                            let prof = v.get("profile").and_then(|x| x.as_str()).unwrap_or("human");
                            let tid = v.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
                            if let Some(ref mut nb) = native_browser {
                                match act {
                                    "navigate" if !url.is_empty() => nb.navigate_active(url, &browser_arc),
                                    "new-tab" => nb.open_tab(prof, url, &browser_arc),
                                    "switch-tab" => nb.switch_tab(tid, &browser_arc),
                                    "close-tab" => nb.close_tab(tid, &browser_arc),
                                    "toggle-sidecar" => nb.toggle_sidecar(&browser_arc),
                                    "toggle-split" => nb.toggle_split(&browser_arc),
                                    "popout-tab" => nb.popout_tab(elwt, tid, &browser_arc),
                                    "adblock-sync" => nb.sync_adblock(&browser_arc),
                                    "zoom-in" => nb.adjust_zoom(10),
                                    "zoom-out" => nb.adjust_zoom(-10),
                                    "zoom-reset" => {
                                        nb.zoom_pct = 100;
                                        nb.adjust_zoom(0);
                                    }
                                    "chrome-height" => {
                                        let needed_css = v.get("neededCss").and_then(|x| x.as_f64()).unwrap_or(0.0);
                                        let inner_h = v.get("innerHeight").and_then(|x| x.as_f64()).unwrap_or(0.0);
                                        let dpr = v.get("dpr").and_then(|x| x.as_f64()).unwrap_or(nb.scale).clamp(1.0, 4.0);
                                        if needed_css >= 40.0 {
                                            let eff_scale = if inner_h > 20.0 && nb.chrome_h_phys > 20 {
                                                ((nb.chrome_h_phys as f64) / inner_h).max(dpr)
                                            } else {
                                                dpr
                                            };
                                            let target = ((needed_css * eff_scale).ceil() as u32 + 4).clamp(76, 360);
                                            if target != nb.chrome_h_phys {
                                                crate::log_startup(&format!(
                                                    "AitherBrowser chrome-height self-heal: neededCss={needed_css:.0} innerH={inner_h:.0} dpr={dpr:.2} eff={eff_scale:.2} -> {target}px (was {}px)",
                                                    nb.chrome_h_phys
                                                ));
                                                nb.chrome_h_phys = target;
                                                let sz = nb.window.inner_size();
                                                nb.layout(sz.width, sz.height);
                                            }
                                        }
                                    }
                                    "find" => {
                                        let q = v.get("query").and_then(|x| x.as_str()).unwrap_or("");
                                        let back = v.get("backward").and_then(|x| x.as_bool()).unwrap_or(false);
                                        nb.find_in_active(q, back);
                                    }
                                    "back" => nb.eval_active("history.back();"),
                                    "forward" => nb.eval_active("history.forward();"),
                                    "reload" => nb.eval_active("location.reload();"),
                                    _ => {}
                                }
                            }
                        }
                        "browser:page-context" => {
                            let _ = browser_parity::update_page_context_from_value(&page_ctx_arc, &v);
                        }
                        "browser:adblock-hit" => {
                            let dom = v
                                .get("domain")
                                .or_else(|| v.get("host"))
                                .or_else(|| v.get("url"))
                                .and_then(|x| x.as_str())
                                .unwrap_or("tracker");
                            let _ = browser_parity::record_block(dom);
                            if let Some(ref nb) = native_browser {
                                nb.sync_state(&browser_arc);
                            }
                        }
                        "panel:close" => {
                            let r = v.get("role").and_then(|x| x.as_str()).unwrap_or("");
                            if !r.is_empty() {
                                if let Some(s) = surfaces.get(r) {
                                    s.window.set_visible(false);
                                }
                                if r == "workspace-menu" {
                                    workspace_menu_open = false;
                                } else if r == "calendar" {
                                    calendar_open = false;
                                } else if r == "command-center" {
                                    command_center_open = false;
                                }
                            }
                        }
                        "command-center:close" => {
                            set_command_center_open(&surfaces, false, &mut command_center_open);
                        }
                        "command-center:radial" => {
                            set_command_center_open(&surfaces, false, &mut command_center_open);
                            set_radial_open(&surfaces, true, 0, &mut radial_open);
                        }
                        "avatar:dock" => {
                            let docked = v.get("docked").and_then(|x| x.as_bool()).unwrap_or(false);
                            if let Ok(mut st) = state_arc.lock() {
                                st.avatar_docked = docked;
                                save_persisted_state(&st);
                            }
                            if let Some(av) = surfaces.get("avatar") {
                                let target_x = if docked {
                                    mon_x_phys + dip(14.0)
                                } else {
                                    av_x_phys
                                };
                                av.window.set_outer_position(PhysicalPosition::new(target_x, av_y_phys));
                            }
                        }
                        "avatar:drag-start" => {
                            if let Some(av) = surfaces.get("avatar") {
                                let _ = av.window.drag_window();
                            }
                        }
                        "fairy:drag-start" => {
                            if let Some(fy) = surfaces.get("fairy") {
                                let _ = fy.window.drag_window();
                            }
                        }
                        "avatar:boxes" => {
                            if let Some(arr) = v.get("boxes").and_then(|x| x.as_array()) {
                                avatar_boxes = arr
                                    .iter()
                                    .filter_map(|b| {
                                        let x = b.get("x")?.as_f64()?;
                                        let y = b.get("y")?.as_f64()?;
                                        let w = b.get("w")?.as_f64()?;
                                        let h = b.get("h")?.as_f64()?;
                                        if w > 2.0 && h > 2.0 {
                                            Some((x, y, w, h))
                                        } else {
                                            None
                                        }
                                    })
                                    .collect();
                            }
                        }
                        "avatar:zoom" => {
                            if let Some(av) = surfaces.get("avatar") {
                                let delta = v.get("delta").and_then(|x| x.as_f64()).unwrap_or(0.0);
                                let step = if delta > 0.0 { 1.08 } else if delta < 0.0 { 0.92 } else { 1.0 };
                                let cur = av.window.outer_size();
                                let sf = av.window.scale_factor().max(1.0);
                                let cur_w_dip = (cur.width as f64) / sf;
                                let next_w_dip = (cur_w_dip * step).clamp(220.0, 560.0);
                                let next_h_dip = next_w_dip * (540.0 / 340.0);
                                av.window.set_inner_size(PhysicalSize::new(
                                    (next_w_dip * sf).round() as u32,
                                    (next_h_dip * sf).round() as u32,
                                ));
                            }
                        }
                        "avatar:interactive" => {}
                        "radial:open" => {
                            let page = v.get("page").and_then(|x| x.as_u64()).unwrap_or(0) as usize;
                            set_command_center_open(&surfaces, false, &mut command_center_open);
                            set_radial_open(&surfaces, true, page, &mut radial_open);
                        }
                        "radial:close" => set_radial_open(&surfaces, false, 0, &mut radial_open),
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
                            apply_layout_mode(
                                &surfaces,
                                &mut osd_hide_at,
                                mode,
                                &mut left_visible,
                                &mut right_visible,
                            );
                            set_workspace_menu_open(&surfaces, false, &mut workspace_menu_open);
                        }
                        "shell:set-ui-shell" => {
                            let tier = v
                                .get("shellId")
                                .or_else(|| v.get("uiShell"))
                                .or_else(|| v.get("tier"))
                                .or_else(|| v.get("shell"))
                                .and_then(|x| x.as_str())
                                .unwrap_or("aitheros");
                            set_ui_tier(&surfaces, &mut osd_hide_at, tier);
                            apply_layout_mode(
                                &surfaces,
                                &mut osd_hide_at,
                                "command",
                                &mut left_visible,
                                &mut right_visible,
                            );
                            set_workspace_menu_open(&surfaces, false, &mut workspace_menu_open);
                        }
                        "shell:toggle-left-overlay" => {
                            left_visible = !left_visible;
                            if let Some(s) = surfaces.get("left") {
                                s.window.set_visible(left_visible);
                            }
                        }
                        "shell:inbox-refresh" => {
                            if let Some(b) = surfaces.get("bubble") {
                                b.dispatch_js("bubble-resolved", &v);
                                b.window.set_visible(false);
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
                                let low = u.trim().to_ascii_lowercase();
                                if is_safe_launch_target(u)
                                    && (low.starts_with("http://") || low.starts_with("https://"))
                                {
                                    win32_ops::open_url(u.trim());
                                }
                            }
                        }
                        "command-center:run" | "radial:run" | "shell:run" => {
                            if typ == "radial:run" {
                                set_radial_open(&surfaces, false, 0, &mut radial_open);
                            } else if typ == "command-center:run" {
                                set_command_center_open(&surfaces, false, &mut command_center_open);
                            }
                            let cmd = v.get("cmd").and_then(|x| x.as_str()).unwrap_or("");
                            let arg = v.get("arg");
                            dispatch_shell_cmd!(cmd, arg);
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
