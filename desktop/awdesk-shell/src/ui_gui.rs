/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Full-parity native Edge WebView2 Encasing Shell (`awdesk-shell` v0.8.0).
//!
//! Surfaces:
//! - Top Bar (32 DIPs, WS_POPUP, Win32 AppBar + RefitWindows)
//! - Left Rail (288 DIPs) + Right awconnect Sidecar (432 DIPs) with Drawable Edge Tabs (click or pull — zero hover auto-open)
//! - Bottom Hotbar (60 DIPs) + Window Strip (30 DIPs) with live `windows-changed` push
//! - Decision Card Bubble Toast (top-right transparent card, auto-pops on new decisions)
//! - OSD HUD Pill (bottom-center click-through pill on Volume / Mouse Mode / Stay Awake / Layout)
//! - Workspace Switcher Popover (`Zen` switcher) + Clock Calendar Popover
//! - Universal Alt+Space Command Center Search Palette (`/command-center`, 680x480)
//! - Transparent Click-Through Obsidian Radial Constellation (`Ctrl+Alt+R`, `Ctrl+Alt+Space`, Avatar Right-Click)
//! - Native WebView2 AitherBrowser Window (Human/Agent/InPrivate tabs, Split Pane, Popout, Adblock, Page Context)
//! - On-Demand Panels: Mission Control, App Launcher & Rolodex, AitherMesh, BeadSpace, Capture Markup Studio, Dictate, Expedition, Stratagem
//! - Native Win32 `WH_MOUSE_LL` M4+M5 Mouse Mode Chord + Companion Avatar / 3D Fairy Stage

use crate::avatar_stage;
use crate::bridge::build_awdesk_init_script_with_cap;
use crate::browser_engines;
use crate::daemon::{
    aither_home, fetch_host_telemetry_cached, fetch_waiting_inbox, load_theme, save_persisted_state,
    AwdeskDaemonHandle,
};
use crate::ui_avatar_fairy::{
    self, handle_avatar_fairy_ipc, set_display_mode, set_radial_open, spawn_avatar_and_fairy,
    toggle_avatar_fairy,
};
use crate::ui_browser::{
    handle_browser_http_cmds, handle_browser_ipc, open_browser as browser_open, NativeBrowserWindow,
};
use crate::win32_ops;
use crate::workspace_tools;
use global_hotkey::{
    hotkey::{Code, HotKey, Modifiers},
    GlobalHotKeyEvent, GlobalHotKeyManager, HotKeyState,
};
use muda::{Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu};
use serde_json::{json, Value};
use std::cell::Cell;
use std::collections::{HashMap, HashSet};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use std::time::{Duration, Instant};
use tao::{
    dpi::{PhysicalPosition, PhysicalSize},
    event::{ElementState, Event, StartCause, WindowEvent},
    event_loop::{ControlFlow, EventLoopBuilder, EventLoopProxy, EventLoopWindowTarget},
    keyboard::KeyCode,
    window::{Window, WindowBuilder, WindowId},
};
use tray_icon::{Icon, TrayIconBuilder};
use wry::{WebContext, WebView, WebViewBuilder};

#[cfg(windows)]
use tao::platform::windows::{WindowBuilderExtWindows, WindowExtWindows};

const TOPBAR_HEIGHT_DIP: f64 = 32.0;
const WINSTRIP_HEIGHT_DIP: f64 = 30.0;
const LEFT_WIDTH_DIP: f64 = 288.0;
const RIGHT_WIDTH_DIP: f64 = 432.0;
const DRAWER_TAB_WIDTH_DIP: f64 = 26.0;
const DRAWER_TAB_LEFT_HEIGHT_DIP: f64 = 128.0;
const DRAWER_TAB_RIGHT_HEIGHT_DIP: f64 = 160.0;
const HOTBAR_HEIGHT_DIP: f64 = 70.0;

#[derive(Debug, Clone, Copy)]
struct ActiveDrawerDrag {
    side: &'static str,
    start_cx: i32,
    last_cx: i32,
    was_open: bool,
    moved: bool,
    panel_shown: bool,
    last_progress: f64,
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn compute_drawer_drag_frame(
    side: &str,
    start_cx: i32,
    cur_cx: i32,
    was_open: bool,
    mon_x: i32,
    mon_w: i32,
    panel_w: i32,
    tab_w: i32,
) -> (i32, i32, f64, bool) {
    let pw = panel_w.max(1);
    let dx = cur_cx - start_cx;
    let moved = dx.abs() >= 8;
    let base = if was_open { pw } else { 0 };
    if side == "right" {
        let exposed = (base - dx).clamp(0, pw);
        let panel_x = mon_x + mon_w - exposed;
        let tab_x = panel_x - tab_w;
        let progress = (exposed as f64) / (pw as f64);
        (panel_x, tab_x, progress, moved)
    } else {
        let exposed = (base + dx).clamp(0, pw);
        let panel_x = mon_x - pw + exposed;
        let tab_x = mon_x + exposed;
        let progress = (exposed as f64) / (pw as f64);
        (panel_x, tab_x, progress, moved)
    }
}

pub(crate) fn resolve_drawer_drag_release(was_open: bool, moved: bool, progress: f64) -> bool {
    if !moved {
        !was_open
    } else if !was_open {
        progress >= 0.16
    } else {
        progress >= 0.72
    }
}

#[derive(Debug, Clone)]
pub(crate) struct PulseSnapshot {
    pub(crate) inbox: Vec<Value>,
    pub(crate) telemetry: Value,
    pub(crate) windows: Option<Value>,
}

#[derive(Debug, Clone)]
pub(crate) enum UserEvent {
    TrayMenu(String),
    Hotkey(u32),
    IpcMessage(String),
    WindowIpc(WindowId, String),
    PulseReady(Box<PulseSnapshot>),
    EdgeHoverTick,
    #[cfg_attr(not(target_os = "linux"), allow(dead_code))]
    BrowserRelayout(u32, u32),
    #[cfg_attr(not(windows), allow(dead_code))]
    MouseChordM4M5,
}

pub(crate) struct ManagedSurface {
    pub(crate) window: Window,
    pub(crate) webview: WebView,
    pub(crate) transparent: bool,
}

impl ManagedSurface {
    pub(crate) fn dispatch_js(&self, channel: &str, payload: &Value) {
        let ch_json = serde_json::to_string(channel).unwrap_or_else(|_| "\"\"".to_string());
        let p_json = serde_json::to_string(payload).unwrap_or_else(|_| "null".to_string());
        let js = format!("window.__aitherDispatch && window.__aitherDispatch({ch_json}, {p_json});");
        let _ = self.webview.evaluate_script(&js);
    }

    pub(crate) fn set_visible(&self, visible: bool) {
        self.window.set_visible(visible);
        let _ = self.webview.set_visible(visible);
        #[cfg(windows)]
        if self.transparent {
            win32_ops::appbar::set_transparent_frameless_chrome(self.window.hwnd());
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn reposition_hotbar_surface(
    surfs: &HashMap<String, ManagedSurface>,
    l_vis: bool,
    r_vis: bool,
    left_dragged: bool,
    right_dragged: bool,
    mon_x_phys: i32,
    mon_w_phys: i32,
    work_bottom: i32,
    scale: f64,
    cur_left_w: i32,
    cur_right_w: i32,
) {
    if let Some(hb) = surfs.get("hotbar") {
        let dip = |v: f64| -> i32 { (v * scale).round() as i32 };
        let vis_left = if l_vis && !left_dragged {
            mon_x_phys + cur_left_w
        } else {
            mon_x_phys
        };
        let vis_right = if r_vis && !right_dragged {
            mon_x_phys + mon_w_phys - cur_right_w
        } else {
            mon_x_phys + mon_w_phys
        };
        let hb_avail_w = (vis_right - vis_left - dip(12.0)).max(dip(560.0));
        let hb_w = hb_avail_w.min(dip(1940.0));
        let hb_x = vis_left + ((vis_right - vis_left) - hb_w) / 2;
        let hb_h = dip(HOTBAR_HEIGHT_DIP);
        let hb_y = work_bottom - hb_h - dip(4.0);
        hb.window
            .set_outer_position(PhysicalPosition::new(hb_x, hb_y));
        hb.window
            .set_inner_size(PhysicalSize::new(hb_w.max(1) as u32, hb_h.max(1) as u32));
        #[cfg(windows)]
        win32_ops::appbar::set_exact_bounds(hb.window.hwnd(), hb_x, hb_y, hb_w, hb_h);
    }
}

fn is_safe_launch_target(raw: &str) -> bool {
    win32_ops::is_safe_open_target(raw)
}

pub(crate) fn build_window_webview<'a>(
    builder: WebViewBuilder<'a>,
    window: &'a Window,
) -> wry::Result<WebView> {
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

/// Base WebView2 zoom compensating Windows Accessibility `TextScaleFactor`
/// (`1.0 / TextScaleFactor`, e.g. `0.625` when `TextScaleFactor = 160`, `1.0` at `100`).
pub(crate) fn base_webview_zoom() -> f64 {
    1.0 / win32_ops::read_windows_text_scale_factor()
}

fn build_aither_icon_rgba(waiting: usize) -> Vec<u8> {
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
                    rgba[idx] = 0x38;
                    rgba[idx + 1] = 0xBD;
                    rgba[idx + 2] = 0xF8;
                    rgba[idx + 3] = 0xFF;
                } else if manhattan <= 6.2 {
                    rgba[idx] = 0x38;
                    rgba[idx + 1] = 0xBD;
                    rgba[idx + 2] = 0xF8;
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

    rgba
}

fn build_aither_tray_icon(waiting: usize) -> Option<Icon> {
    Icon::from_rgba(build_aither_icon_rgba(waiting), 32, 32).ok()
}

pub(crate) fn build_aither_window_icon() -> Option<tao::window::Icon> {
    tao::window::Icon::from_rgba(build_aither_icon_rgba(0), 32, 32).ok()
}

pub(crate) fn spawn_surface(
    event_loop: &EventLoopWindowTarget<UserEvent>,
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
    spawn_surface_with_options(
        event_loop,
        proxy,
        port,
        role,
        title,
        path,
        x_phys,
        y_phys,
        w_phys,
        h_phys,
        transparent,
        always_on_top,
        visible,
        resizable,
        None,
        None,
    )
}

pub(crate) const OBSIDIAN_CANVAS_BG_RGBA: (u8, u8, u8, u8) = (7, 8, 11, 255);
pub(crate) const OBSIDIAN_SURFACE_BG_RGBA: (u8, u8, u8, u8) = (9, 11, 16, 255);
pub(crate) const NATIVE_NAV_BAR_CSS: &str = concat!(
    "#__aither_native_nav{position:sticky;top:0;left:0;right:0;height:30px;z-index:2147483647;display:flex;align-items:center;gap:6px;padding:0 10px;background:#090b10;border-bottom:1px solid rgba(255,255,255,0.09);box-shadow:inset 0 1px 0 rgba(255,255,255,0.06);font:600 11.5px/1 'Inter','Segoe UI',system-ui,sans-serif;color:#f1f5f9;user-select:none;}",
    "#__aither_native_nav button{all:unset;cursor:pointer;padding:3px 7px;border-radius:6px;border:1px solid rgba(255,255,255,0.09);background:#141824;color:#f1f5f9;font:700 12px/1 'JetBrains Mono',monospace;transition:border-color 140ms cubic-bezier(0.22,1,0.36,1),background 140ms cubic-bezier(0.22,1,0.36,1),color 140ms cubic-bezier(0.22,1,0.36,1);}",
    "#__aither_native_nav button:hover{border-color:#38bdf8;color:#ffffff;background:rgba(56,189,248,0.16);}",
    "#__aither_native_nav button:focus-visible{outline:2px solid #38bdf8;outline-offset:2px;}",
    "#__aither_native_nav .nav-loc{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font:500 11px/1.2 'JetBrains Mono',monospace;color:#94a3b8;padding:0 6px;}",
    ".win-controls, #btn-win-min, #btn-win-max, #btn-win-close{display:none !important;}",
    ".topbar{top:30px !important;}",
    ".__aither_nav_fit{height:calc(100vh - 30px) !important;max-height:calc(100vh - 30px) !important;min-height:0 !important;}",
    "@media (prefers-reduced-motion:reduce){#__aither_native_nav button{transition:none !important;}}",
    "[data-reduce-motion=\"true\"] #__aither_native_nav button{transition:none !important;}"
);

pub(crate) fn spawn_surface_with_options(
    event_loop: &EventLoopWindowTarget<UserEvent>,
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
    sidecar_cap: Option<&str>,
    web_ctx: Option<&mut WebContext>,
) -> Result<ManagedSurface, String> {
    let mut wb = WindowBuilder::new()
        .with_title(title)
        .with_decorations(false)
        .with_transparent(transparent)
        .with_always_on_top(always_on_top)
        .with_resizable(resizable)
        .with_visible(visible)
        .with_window_icon(build_aither_window_icon())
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
    let mut init_js = build_awdesk_init_script_with_cap(role, port, sidecar_cap);
    if transparent {
        init_js.push_str(
            "\n(function(){try{var s=document.createElement('style');s.textContent='html,body{background:transparent!important;border:none!important;outline:none!important;box-shadow:none!important;}';(document.head||document.documentElement).appendChild(s);}catch(_){}})();",
        );
    }
    let sender_wid = window.id();

    let mut builder = match web_ctx {
        Some(ctx) => WebViewBuilder::with_web_context(ctx),
        None => WebViewBuilder::new(),
    }
    .with_url(&url)
    .with_transparent(transparent)
    .with_initialization_script(&init_js)
    .with_ipc_handler(move |req| {
        let _ = proxy.send_event(UserEvent::WindowIpc(sender_wid, req.body().to_string()));
    });

    if !transparent {
        builder = builder.with_background_color(OBSIDIAN_SURFACE_BG_RGBA);
    }

    let webview = build_window_webview(builder, &window)
        .map_err(|e| format!("Failed to build webview {role}: {e}"))?;
    #[cfg(windows)]
    if transparent {
        win32_ops::appbar::set_transparent_frameless_chrome(window.hwnd());
    }
    window.set_outer_position(PhysicalPosition::new(x_phys, y_phys));
    window.set_inner_size(PhysicalSize::new(
        w_phys.max(1) as u32,
        h_phys.max(1) as u32,
    ));
    let _ = webview.zoom(base_webview_zoom());

    Ok(ManagedSurface {
        window,
        webview,
        transparent,
    })
}

/// Spawn a clean, standalone native desktop application window (decorated dark titlebar,
/// taskbar/Alt+Tab visible, slim Back/Forward/Reload/Home nav bar, zero browser tab clutter)
/// hosting a real local or dedicated AitherOS app URL directly inside WebView2.
pub(crate) fn spawn_native_app_window(
    event_loop: &EventLoopWindowTarget<UserEvent>,
    proxy: EventLoopProxy<UserEvent>,
    port: u16,
    role: &str,
    title: &str,
    url: &str,
    x_phys: i32,
    y_phys: i32,
    w_phys: i32,
    h_phys: i32,
) -> Result<ManagedSurface, String> {
    let wb = WindowBuilder::new()
        .with_title(title)
        .with_decorations(true)
        .with_transparent(false)
        .with_always_on_top(false)
        .with_resizable(true)
        .with_visible(true)
        .with_window_icon(build_aither_window_icon())
        .with_inner_size(PhysicalSize::new(w_phys.max(360) as u32, h_phys.max(240) as u32))
        .with_position(PhysicalPosition::new(x_phys, y_phys));
    let window = wb
        .build(event_loop)
        .map_err(|e| format!("Failed to build native app window {role}: {e}"))?;

    #[cfg(windows)]
    {
        use tao::platform::windows::WindowExtWindows;
        win32_ops::appbar::set_dark_window_backdrop(window.hwnd());
    }

    let mut init_js = build_awdesk_init_script_with_cap(role, port, None);
    let home_url_json = serde_json::to_string(url).unwrap_or_else(|_| "\"http://127.0.0.1:9446/\"".to_string());
    let nav_css_json = serde_json::to_string(NATIVE_NAV_BAR_CSS).unwrap_or_else(|_| "\"\"".to_string());
    init_js.push_str(&format!(
        r##"
(function() {{
  if (window !== window.top || window.__aitherNativeNavInstalled) return;
  window.__aitherNativeNavInstalled = true;
  const HOME_URL = {home_url_json};
  const NAV_CSS = {nav_css_json};
  function sendIpc(obj) {{
    try {{ window.ipc && window.ipc.postMessage(JSON.stringify(obj)); }} catch {{}}
  }}
  function injectNav() {{
    if (!document.body || document.getElementById("__aither_native_nav")) return;
    const style = document.createElement("style");
    style.textContent = NAV_CSS;
    (document.head || document.documentElement).appendChild(style);
    const bar = document.createElement("div");
    bar.id = "__aither_native_nav";
    function mkBtn(txt, title, fn) {{
      const b = document.createElement("button");
      b.type = "button"; b.textContent = txt; b.title = title;
      b.addEventListener("click", fn);
      return b;
    }}
    bar.appendChild(mkBtn("←", "Back (Alt+Left)", () => history.back()));
    bar.appendChild(mkBtn("→", "Forward (Alt+Right)", () => history.forward()));
    bar.appendChild(mkBtn("↻", "Reload (F5)", () => location.reload()));
    bar.appendChild(mkBtn("⌂", "App Home", () => {{ location.href = HOME_URL; }}));
    const loc = document.createElement("div");
    loc.className = "nav-loc";
    bar.appendChild(loc);
    bar.appendChild(mkBtn("↗", "Open in AitherBrowser", () => sendIpc({{ type: "app:open-in-browser", url: location.href }})));
    document.body.insertBefore(bar, document.body.firstChild);
    function fitViewportContainers() {{
      const vh = window.innerHeight || 0;
      if (vh < 200) return;
      for (const el of Array.from(document.body.children)) {{
        if (!el || el.id === "__aither_native_nav" || el.tagName === "SCRIPT" || el.tagName === "STYLE") continue;
        const cs = window.getComputedStyle(el);
        const h = parseFloat(cs.height || "0");
        if (Math.abs(h - vh) <= 4 && (cs.display === "grid" || cs.display === "flex" || cs.overflow === "hidden" || cs.overflowY === "hidden")) {{
          el.classList.add("__aither_nav_fit");
        }}
      }}
    }}
    fitViewportContainers();
    setTimeout(fitViewportContainers, 250);
    window.addEventListener("resize", fitViewportContainers);
    function syncMeta() {{
      const t = (document.title || "").trim();
      loc.textContent = (t ? t + "  ·  " : "") + location.host + location.pathname + location.search;
      if (t) sendIpc({{ type: "app:title", title: t }});
    }}
    syncMeta();
    const mo = new MutationObserver(syncMeta);
    const tEl = document.querySelector("title");
    if (tEl) mo.observe(tEl, {{ childList: true, subtree: true, characterData: true }});
    window.addEventListener("popstate", syncMeta);
    window.addEventListener("hashchange", syncMeta);
  }}
  window.addEventListener("keydown", (e) => {{
    if (e.altKey && e.key === "ArrowLeft") {{ e.preventDefault(); history.back(); }}
    else if (e.altKey && e.key === "ArrowRight") {{ e.preventDefault(); history.forward(); }}
    else if (e.key === "F5") {{ e.preventDefault(); location.reload(); }}
  }}, true);
  if (document.readyState === "loading") {{
    document.addEventListener("DOMContentLoaded", injectNav, {{ once: true }});
  }} else {{
    injectNav();
  }}
}})();
"##
    ));
    let sender_wid = window.id();
    let proxy_ipc = proxy.clone();
    let proxy_popup = proxy.clone();
    let webview = build_window_webview(
        WebViewBuilder::new()
            .with_url(url)
            .with_transparent(false)
            .with_background_color(OBSIDIAN_CANVAS_BG_RGBA)
            .with_initialization_script(&init_js)
            .with_ipc_handler(move |req| {
                let _ = proxy_ipc.send_event(UserEvent::WindowIpc(sender_wid, req.body().to_string()));
            })
            .with_new_window_req_handler(move |target_url| {
                let low = target_url.trim().to_ascii_lowercase();
                if low.starts_with("http://127.0.0.1:") || low.starts_with("http://localhost:") {
                    let _ = proxy_popup.send_event(UserEvent::WindowIpc(
                        sender_wid,
                        json!({ "type": "app:navigate-local", "url": target_url }).to_string(),
                    ));
                } else if low.starts_with("http://") || low.starts_with("https://") {
                    let _ = proxy_popup.send_event(UserEvent::WindowIpc(
                        sender_wid,
                        json!({ "type": "app:open-in-browser", "url": target_url }).to_string(),
                    ));
                }
                false
            }),
        &window,
    )
    .map_err(|e| format!("Failed to build native app webview {role}: {e}"))?;

    window.set_outer_position(PhysicalPosition::new(x_phys, y_phys));
    window.set_inner_size(PhysicalSize::new(
        w_phys.max(360) as u32,
        h_phys.max(240) as u32,
    ));
    let _ = webview.zoom(base_webview_zoom());

    Ok(ManagedSurface {
        window,
        webview,
        transparent: false,
    })
}

fn resolve_surface_role(
    v: &Value,
    sender_wid: Option<WindowId>,
    surfaces: &HashMap<String, ManagedSurface>,
    win_to_role: &HashMap<WindowId, String>,
) -> Option<String> {
    if let Some(r) = v
        .get("role")
        .and_then(|x| x.as_str())
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
    {
        if surfaces.contains_key(r) {
            return Some(r.to_string());
        }
    }
    if let Some(wid_str) = v
        .get("window_id")
        .or_else(|| v.get("windowId"))
        .and_then(|x| x.as_str())
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
    {
        if surfaces.contains_key(wid_str) {
            return Some(wid_str.to_string());
        }
        for (role, s) in surfaces {
            if format!("{:?}", s.window.id()) == wid_str {
                return Some(role.clone());
            }
            #[cfg(windows)]
            {
                if s.window.hwnd().to_string() == wid_str {
                    return Some(role.clone());
                }
            }
        }
    }
    sender_wid.and_then(|id| win_to_role.get(&id).cloned())
}

fn run_browser_host_gui(
    handle: &AwdeskDaemonHandle,
    open_on_start: bool,
    exit_on_browser_close: bool,
    initial_url: Option<&str>,
) -> Result<(), String> {
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();

    let (mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys, mut scale) = event_loop
        .primary_monitor()
        .map(|m| {
            let p = m.position();
            let s = m.size();
            (p.x, p.y, s.width as i32, s.height as i32, m.scale_factor().max(1.0))
        })
        .unwrap_or((0, 0, 1920, 1080, 1.0));
    let (wa_x_phys, wa_y_phys, wa_w_phys, wa_h_phys) =
        win32_ops::get_work_area(mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys);

    let start_url = initial_url
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(crate::daemon::DEFAULT_OPENAW_BROWSER_URL)
        .to_string();
    crate::log_startup(&format!(
        "Browser host mode: port={} open_on_start={} exit_on_close={} url={} work_area=({wa_x_phys},{wa_y_phys},{wa_w_phys}x{wa_h_phys}) scale={scale:.2}",
        handle.port, open_on_start, exit_on_browser_close, start_url
    ));

    // Coalesced 60ms ticker to drain HTTP /browser/* and /commands/run browser.* requests.
    let edge_tick_pending = Arc::new(AtomicBool::new(false));
    let edge_tick_pending_bg = edge_tick_pending.clone();
    let proxy_edge = proxy.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_millis(60));
        if edge_tick_pending_bg
            .compare_exchange(false, true, Ordering::AcqRel, Ordering::Relaxed)
            .is_ok()
            && proxy_edge.send_event(UserEvent::EdgeHoverTick).is_err()
        {
            break;
        }
    });

    let port = handle.port;
    let browser_arc = handle.browser_state.clone();
    let cp_bus = handle.control_plane.clone();
    let page_ctx_arc = handle.page_context.clone();
    let mut native_browser: Option<NativeBrowserWindow> = None;

    event_loop.run(move |event, elwt, control_flow| {
        *control_flow = ControlFlow::Wait;

        match event {
            Event::NewEvents(StartCause::Init) => {
                if open_on_start && native_browser.is_none() {
                    browser_open(
                        &mut native_browser,
                        elwt,
                        &proxy,
                        port,
                        &start_url,
                        "human",
                        wa_x_phys,
                        wa_y_phys,
                        wa_w_phys.max(760),
                        wa_h_phys.max(480),
                        scale,
                        &browser_arc,
                    );
                    if native_browser.is_none() {
                        crate::log_startup(
                            "Browser-only mode: failed to initialize AitherBrowser window; exiting.",
                        );
                        *control_flow = ControlFlow::Exit;
                    }
                }
            }
            Event::WindowEvent {
                window_id,
                event: WindowEvent::CloseRequested,
                ..
            } => {
                if let Some(ref mut nb) = native_browser {
                    if nb.window.id() == window_id {
                        nb.close_menu();
                        if exit_on_browser_close {
                            *control_flow = ControlFlow::Exit;
                        } else {
                            nb.window.set_visible(false);
                        }
                        return;
                    }
                    let before = nb.popouts.len();
                    nb.popouts.retain(|p| p.window.id() != window_id);
                    if nb.popouts.len() != before {
                        return;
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
                event: WindowEvent::ScaleFactorChanged { scale_factor, .. },
                ..
            } => {
                if let Some(ref mut nb) = native_browser {
                    if nb.window.id() == window_id {
                        nb.handle_scale_factor_changed(scale_factor);
                        scale = scale_factor.max(1.0);
                    }
                }
            }
            Event::UserEvent(UserEvent::BrowserRelayout(w_dip, h_dip)) => {
                #[cfg(target_os = "linux")]
                if let Some(ref nb) = native_browser {
                    nb.layout_logical(w_dip, h_dip);
                }
                #[cfg(not(target_os = "linux"))]
                let _ = (w_dip, h_dip);
            }
            Event::UserEvent(UserEvent::EdgeHoverTick) => {
                edge_tick_pending.store(false, Ordering::Release);
                handle_browser_http_cmds(
                    &mut native_browser,
                    elwt,
                    &proxy,
                    port,
                    wa_x_phys,
                    wa_y_phys,
                    wa_w_phys.max(760),
                    wa_h_phys.max(480),
                    scale,
                    &browser_arc,
                );
                for item in cp_bus.drain_cmds() {
                    let cmd = item.get("cmd").and_then(|x| x.as_str()).unwrap_or("");
                    let arg = item.get("arg");
                    match cmd {
                        "browser.open"
                        | "browser.agent-open"
                        | "browser.private-open"
                        | "browser.tab.private"
                        | "browser.tab.new" => {
                            let default_prof = match cmd {
                                "browser.agent-open" => "agent",
                                "browser.private-open" | "browser.tab.private" => "private",
                                _ => "human",
                            };
                            let u = arg
                                .and_then(|a| {
                                    a.as_str()
                                        .or_else(|| a.get("url").and_then(|x| x.as_str()))
                                })
                                .unwrap_or(crate::daemon::DEFAULT_OPENAW_BROWSER_URL);
                            let prof = arg
                                .and_then(|a| a.get("profile").and_then(|x| x.as_str()))
                                .unwrap_or(default_prof);
                            browser_open(
                                &mut native_browser,
                                elwt,
                                &proxy,
                                port,
                                u,
                                prof,
                                wa_x_phys,
                                wa_y_phys,
                                wa_w_phys.max(760),
                                wa_h_phys.max(480),
                                scale,
                                &browser_arc,
                            );
                        }
                        "browser.open_ui_app" => {
                            let u_owned = arg
                                .and_then(|a| a.get("url").and_then(|x| x.as_str()))
                                .map(|s| s.to_string())
                                .unwrap_or_else(|| {
                                    let raw_id = arg
                                        .and_then(|a| {
                                            a.as_str()
                                                .or_else(|| a.get("id").and_then(|x| x.as_str()))
                                                .or_else(|| a.get("surfaceId").and_then(|x| x.as_str()))
                                                .or_else(|| a.get("surface_id").and_then(|x| x.as_str()))
                                        })
                                        .unwrap_or("");
                                    if let Some(clean_id) = crate::ui_host::sanitize_surface_id(raw_id) {
                                        format!("aither://ui-host?id={clean_id}")
                                    } else {
                                        "aither://ui-host".to_string()
                                    }
                                });
                            let prof = arg
                                .and_then(|a| a.get("profile").and_then(|x| x.as_str()))
                                .unwrap_or("human");
                            browser_open(
                                &mut native_browser,
                                elwt,
                                &proxy,
                                port,
                                &u_owned,
                                prof,
                                wa_x_phys,
                                wa_y_phys,
                                wa_w_phys.max(760),
                                wa_h_phys.max(480),
                                scale,
                                &browser_arc,
                            );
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
                        "browser.rail" => {
                            if let Some(ref mut nb) = native_browser {
                                nb.toggle_rail(&browser_arc);
                            }
                        }
                        "browser.bookmarks-bar" => {
                            if let Some(ref mut nb) = native_browser {
                                nb.toggle_bookmarks_bar(&browser_arc);
                            }
                        }
                        "browser.terminal" => {
                            if let Some(ref mut nb) = native_browser {
                                nb.toggle_terminal(&browser_arc);
                            }
                        }
                        "browser.reopen-tab" => {
                            if let Some(ref mut nb) = native_browser {
                                nb.reopen_closed_tab(&browser_arc);
                            }
                        }
                        "browser.close" => {
                            if let Some(ref mut nb) = native_browser {
                                nb.close_menu();
                                if !exit_on_browser_close {
                                    nb.window.set_visible(false);
                                }
                            }
                            if exit_on_browser_close {
                                *control_flow = ControlFlow::Exit;
                                return;
                            }
                        }
                        _ => {}
                    }
                }
            }
            Event::UserEvent(UserEvent::IpcMessage(raw))
            | Event::UserEvent(UserEvent::WindowIpc(_, raw)) => {
                if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                    let typ = v.get("type").and_then(|x| x.as_str()).unwrap_or("");
                    if typ == "browser:ctl"
                        && v.get("action").and_then(|x| x.as_str()) == Some("win-close")
                    {
                        if let Some(ref mut nb) = native_browser {
                            nb.close_menu();
                            if !exit_on_browser_close {
                                nb.window.set_visible(false);
                            }
                        }
                        if exit_on_browser_close {
                            *control_flow = ControlFlow::Exit;
                        }
                        return;
                    }
                    let _ = handle_browser_ipc(
                        typ,
                        &v,
                        &mut native_browser,
                        elwt,
                        &browser_arc,
                        &page_ctx_arc,
                    );
                }
            }
            _ => {}
        }
    });
}

fn run_browser_only_gui(
    handle: &AwdeskDaemonHandle,
    initial_url: Option<&str>,
) -> Result<(), String> {
    run_browser_host_gui(handle, true, true, initial_url)
}

#[allow(dead_code)]
pub fn run_awdesk_gui(handle: &AwdeskDaemonHandle) -> Result<(), String> {
    run_awdesk_gui_with_options(handle, handle.browser_only.load(Ordering::Relaxed), None)
}

pub fn run_awdesk_gui_with_options(
    handle: &AwdeskDaemonHandle,
    browser_only: bool,
    initial_url: Option<&str>,
) -> Result<(), String> {
    if browser_only {
        return run_browser_only_gui(handle, initial_url);
    }
    #[cfg(target_os = "linux")]
    if !crate::daemon::should_spawn_encasing_shell_surfaces() {
        crate::log_startup(
            "Linux encasing-shell surfaces disabled by default (native GTK4 LayerShell active; set AWDESK_LINUX_ENCASING_SHELL=1 to opt in); starting clean daemon + AitherBrowser host",
        );
        return run_browser_host_gui(handle, false, false, None);
    }
    let event_loop = EventLoopBuilder::<UserEvent>::with_user_event().build();
    let proxy = event_loop.create_proxy();

    let (mut mon_x_phys, mut mon_y_phys, mut mon_w_phys, mut mon_h_phys, mut scale) = event_loop
        .primary_monitor()
        .map(|m| {
            let p = m.position();
            let s = m.size();
            (p.x, p.y, s.width as i32, s.height as i32, m.scale_factor().max(1.0))
        })
        .unwrap_or((0, 0, 1920, 1080, 1.0));
    let (wa_x_phys_init, wa_y_phys_init, wa_w_phys_init, wa_h_phys_init) =
        win32_ops::get_work_area(mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys);
    let mut wa_x_phys = wa_x_phys_init;
    let mut wa_w_phys = wa_w_phys_init;
    let work_bottom_phys = Cell::new(win32_ops::get_taskbar_top(mon_y_phys, mon_h_phys));
    crate::log_startup(&format!(
        "Monitor geometry: origin=({mon_x_phys},{mon_y_phys}) size={mon_w_phys}x{mon_h_phys} work_area=({wa_x_phys_init},{wa_y_phys_init},{wa_w_phys_init}x{wa_h_phys_init}) scale={scale:.2}"
    ));
    let text_scale = win32_ops::read_windows_text_scale_factor();
    let zoom_comp = base_webview_zoom();
    crate::log_startup(&format!(
        "TextScaleFactor compensation: text_scale={text_scale:.2} base_webview_zoom={zoom_comp:.4}"
    ));

    let dip_init = |v: f64| -> i32 { (v * scale).round() as i32 };
    let mut top_h_phys = dip_init(TOPBAR_HEIGHT_DIP);
    let mut winstrip_h_phys = dip_init(WINSTRIP_HEIGHT_DIP);
    let mut left_w_phys = dip_init(LEFT_WIDTH_DIP);
    let mut right_w_phys = dip_init(RIGHT_WIDTH_DIP);
    let hotbar_h_phys_init = dip_init(HOTBAR_HEIGHT_DIP);

    let initial_state = handle.state.lock().map(|s| s.clone()).unwrap_or_default();
    let is_zen_initial = initial_state.layout_mode.eq_ignore_ascii_case("zen");
    let is_std_initial = initial_state.layout_mode.eq_ignore_ascii_case("standard");
    let show_left_initial = !is_zen_initial && !is_std_initial && !initial_state.auto_hide_left;
    let show_right_initial = initial_state.right_open && !initial_state.auto_hide_right;
    let show_hotbar_initial = !is_zen_initial && !is_std_initial && initial_state.hotbar_open;
    let show_winstrip_initial = !is_zen_initial && !is_std_initial && initial_state.win_strip_open;

    // 1. Top Bar (32 DIPs, WS_POPUP exact height, AppBar when owning :47931)
    let top_visible = !is_std_initial;
    let rail_y_init = if top_visible {
        mon_y_phys + top_h_phys
    } else {
        wa_y_phys_init
    };
    let rail_y_phys = Cell::new(rail_y_init);
    let rail_h_phys = (work_bottom_phys.get() - rail_y_init).max(dip_init(420.0));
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
        // Interactive bar: must NOT set WS_EX_NOACTIVATE or WebView2 drops clicks on [Aitherium ▾] & pills.
        win32_ops::appbar::make_dock_toolwindow(top_hwnd, false);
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
            }
            win32_ops::appbar::set_exact_bounds(
                top_hwnd,
                mon_x_phys,
                mon_y_phys,
                mon_w_phys,
                top_h_phys,
            );
        }
    }

    // 2. Left Rail (300 DIPs)
    let left_rail = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "left",
        "AitherOS Left Rail",
        "/left",
        mon_x_phys,
        rail_y_init,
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
        if show_left_initial && !initial_state.left_overlay && handle.owns_47931 {
            win32_ops::appbar::reserve_edge(
                h,
                "left",
                mon_x_phys,
                rail_y_init,
                mon_x_phys + left_w_phys,
                rail_y_init + rail_h_phys,
            );
            win32_ops::appbar::refit_overlapping_windows(&[h]);
        }
        win32_ops::appbar::set_exact_bounds(h, mon_x_phys, rail_y_init, left_w_phys, rail_h_phys);
    }

    // 3. Right awconnect Sidecar (416 DIPs, flush right edge)
    let right_x_phys = mon_x_phys + mon_w_phys - right_w_phys;
    let right_path = if aither_home().join("awconnect/current/sidepanel.html").is_file() {
        "/awconnect-ext/sidepanel.html"
    } else {
        "/right"
    };
    let right_ctx_dir = aither_home()
        .join("browser-profiles")
        .join("awconnect-sidecar-rail");
    let _ = std::fs::create_dir_all(&right_ctx_dir);
    let mut right_rail_ctx = WebContext::new(Some(right_ctx_dir));
    let right_rail = spawn_surface_with_options(
        &event_loop,
        proxy.clone(),
        handle.port,
        "right",
        "AitherOS awconnect",
        right_path,
        right_x_phys,
        rail_y_init,
        right_w_phys,
        rail_h_phys,
        false,
        true,
        show_right_initial,
        true,
        Some(handle.sidecar_cap.as_str()),
        Some(&mut right_rail_ctx),
    )?;
    #[cfg(windows)]
    {
        let h = right_rail.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        if show_right_initial && handle.owns_47931 {
            win32_ops::appbar::reserve_edge(
                h,
                "right",
                right_x_phys,
                rail_y_init,
                right_x_phys + right_w_phys,
                rail_y_init + rail_h_phys,
            );
            win32_ops::appbar::refit_overlapping_windows(&[h]);
        }
        win32_ops::appbar::set_exact_bounds(h, right_x_phys, rail_y_init, right_w_phys, rail_h_phys);
    }

    // 3b. Drawable Edge Handle Tabs (click or drag to pull/push Left Rail & Right awcopilot — zero hover auto-open)
    let tab_w_phys = dip_init(DRAWER_TAB_WIDTH_DIP);
    let left_tab_h_phys = dip_init(DRAWER_TAB_LEFT_HEIGHT_DIP);
    let right_tab_h_phys = dip_init(DRAWER_TAB_RIGHT_HEIGHT_DIP);
    let left_tab_y_init = rail_y_init + (((rail_h_phys - left_tab_h_phys) as f64) * 0.44).round() as i32;
    let right_tab_y_init = rail_y_init + (((rail_h_phys - right_tab_h_phys) as f64) * 0.44).round() as i32;
    let show_left_tab_init = !is_std_initial && initial_state.auto_hide_left;
    let show_right_tab_init = initial_state.auto_hide_right;
    let left_tab_x_init = if show_left_initial {
        mon_x_phys + left_w_phys
    } else {
        mon_x_phys
    };
    let right_tab_x_init = if show_right_initial {
        mon_x_phys + mon_w_phys - right_w_phys - tab_w_phys
    } else {
        mon_x_phys + mon_w_phys - tab_w_phys
    };
    let left_tab = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "left-tab",
        "Aither Left Drawer Tab",
        "/drawer-tab?side=left",
        left_tab_x_init,
        left_tab_y_init,
        tab_w_phys,
        left_tab_h_phys,
        true,
        true,
        show_left_tab_init,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = left_tab.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_transparent_frameless_chrome(h);
        win32_ops::appbar::set_exact_bounds(
            h,
            left_tab_x_init,
            left_tab_y_init,
            tab_w_phys,
            left_tab_h_phys,
        );
    }

    let right_tab = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "right-tab",
        "awcopilot Drawer Tab",
        "/drawer-tab?side=right",
        right_tab_x_init,
        right_tab_y_init,
        tab_w_phys,
        right_tab_h_phys,
        true,
        true,
        show_right_tab_init,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = right_tab.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_transparent_frameless_chrome(h);
        win32_ops::appbar::set_exact_bounds(
            h,
            right_tab_x_init,
            right_tab_y_init,
            tab_w_phys,
            right_tab_h_phys,
        );
    }

    // 4, 4b, 4c. Unified Radial + Real 3D VRM Avatar Host + Winged Fairy Orb
    let (radial, avatar_host, fairy_orb, mut avatar_fairy) = spawn_avatar_and_fairy(
        &event_loop,
        proxy.clone(),
        handle.port,
        mon_x_phys,
        mon_y_phys,
        mon_w_phys,
        mon_h_phys,
        work_bottom_phys.get(),
        top_h_phys,
        scale,
    )?;

    // 5. Workspace Switcher Popover (under `✦ Zen ▾`)
    let wm_x_phys = mon_x_phys + dip_init(6.0);
    let wm_y_phys = mon_y_phys + top_h_phys + dip_init(4.0);
    let wm_w_phys = dip_init(320.0);
    let wm_h_phys = dip_init(500.0);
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
    let cal_w_phys = dip_init(316.0);
    let cal_h_phys = dip_init(346.0);
    let cal_x_phys = mon_x_phys + (mon_w_phys - cal_w_phys) / 2;
    let cal_y_phys = mon_y_phys + top_h_phys + dip_init(6.0);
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
    let bub_w_phys = dip_init(440.0);
    let bub_h_phys = dip_init(320.0);
    let bub_x_phys = mon_x_phys + mon_w_phys - bub_w_phys - dip_init(18.0);
    let bub_y_phys = mon_y_phys + top_h_phys + dip_init(14.0);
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
        win32_ops::appbar::make_dock_toolwindow(h, false);
        win32_ops::appbar::set_exact_bounds(h, bub_x_phys, bub_y_phys, bub_w_phys, bub_h_phys);
    }

    // 8. OSD HUD Pill (bottom-center transparent, always click-through)
    let osd_w_phys = dip_init(360.0);
    let osd_h_phys = dip_init(76.0);
    let osd_x_phys = mon_x_phys + (mon_w_phys - osd_w_phys) / 2;
    let osd_y_phys = work_bottom_phys.get() - osd_h_phys - dip_init(26.0);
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

    // 9. Bottom Action Hotbar (70 DIPs tall, centered strictly inside [inner_left..inner_right] and
    // reserving ABE_BOTTOM so maximized/normal apps fit cleanly above it with zero overlap)
    let hb_strip_h_init = hotbar_h_phys_init + dip_init(8.0);
    let vis_left_init = if show_left_initial {
        mon_x_phys + left_w_phys
    } else {
        mon_x_phys
    };
    let vis_right_init = if show_right_initial {
        mon_x_phys + mon_w_phys - right_w_phys
    } else {
        mon_x_phys + mon_w_phys
    };
    let hb_avail_w_init = (vis_right_init - vis_left_init - dip_init(12.0)).max(dip_init(560.0));
    let hb_w_phys = hb_avail_w_init.min(dip_init(1940.0));
    let hb_x_phys = vis_left_init + ((vis_right_init - vis_left_init) - hb_w_phys) / 2;
    let hb_y_phys = work_bottom_phys.get() - hotbar_h_phys_init - dip_init(4.0);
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
        hotbar_h_phys_init,
        false,
        true,
        show_hotbar_initial,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = hotbar.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        if show_hotbar_initial && handle.owns_47931 {
            let tb_top = work_bottom_phys.get();
            win32_ops::appbar::reserve_edge_with_bounds(
                h,
                "bottom",
                mon_x_phys,
                tb_top - hb_strip_h_init,
                mon_x_phys + mon_w_phys,
                tb_top,
                hb_x_phys,
                hb_y_phys,
                hb_x_phys + hb_w_phys,
                hb_y_phys + hotbar_h_phys_init,
            );
            win32_ops::appbar::refit_overlapping_windows(&[h]);
        } else {
            win32_ops::appbar::set_exact_bounds(h, hb_x_phys, hb_y_phys, hb_w_phys, hotbar_h_phys_init);
        }
    }

    // 10. Window Strip (30 DIPs directly below Top Bar, strictly inside [vis_left..vis_right])
    let ws_x_init = vis_left_init;
    let ws_w_init = (vis_right_init - vis_left_init).max(dip_init(480.0));
    let winstrip = spawn_surface(
        &event_loop,
        proxy.clone(),
        handle.port,
        "winstrip",
        "AitherOS Window Strip",
        "/winstrip",
        ws_x_init,
        mon_y_phys + top_h_phys,
        ws_w_init,
        winstrip_h_phys,
        false,
        true,
        show_winstrip_initial,
        false,
    )?;
    #[cfg(windows)]
    {
        let h = winstrip.window.hwnd();
        win32_ops::appbar::make_dock_toolwindow(h, false);
        if show_winstrip_initial && handle.owns_47931 {
            win32_ops::appbar::reserve_edge_with_bounds(
                h,
                "top",
                mon_x_phys,
                mon_y_phys + top_h_phys,
                mon_x_phys + mon_w_phys,
                mon_y_phys + top_h_phys + winstrip_h_phys,
                ws_x_init,
                mon_y_phys + top_h_phys,
                ws_x_init + ws_w_init,
                mon_y_phys + top_h_phys + winstrip_h_phys,
            );
            win32_ops::appbar::refit_overlapping_windows(&[h]);
        } else {
            win32_ops::appbar::set_exact_bounds(h, ws_x_init, mon_y_phys + top_h_phys, ws_w_init, winstrip_h_phys);
        }
    }

    // 11. Universal Alt+Space Command Center Search Palette (680x480 transparent frameless centered)
    let cc_w_phys = dip_init(680.0);
    let cc_h_phys = dip_init(480.0);
    let cc_x_phys = mon_x_phys + (mon_w_phys - cc_w_phys) / 2;
    let cc_y_phys = mon_y_phys + ((mon_h_phys - cc_h_phys) / 2).max(top_h_phys + dip_init(24.0));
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
        ("left-tab", left_tab),
        ("right-tab", right_tab),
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

    // Align 3D Avatar & Fairy cleanly inside the initial inner workspace box (above Hotbar, clear of rails)
    // and honor persisted `avatar_docked` so docked mode hides both floating overlays cleanly.
    avatar_fairy.avatar_docked = initial_state.avatar_docked;
    {
        let inner_top_init = rail_y_init + if show_winstrip_initial { winstrip_h_phys } else { 0 };
        let inner_bottom_init = work_bottom_phys.get()
            - if show_hotbar_initial {
                hb_strip_h_init
            } else {
                0
            };
        ui_avatar_fairy::align_avatar_to_box(
            &surfaces,
            &mut avatar_fairy,
            vis_left_init,
            inner_top_init,
            vis_right_init,
            inner_bottom_init,
            scale,
        );
    }
    #[cfg(windows)]
    if handle.owns_47931 {
        let mut init_skip = Vec::new();
        for role in ["topbar", "left", "right", "hotbar", "winstrip"] {
            if let Some(s) = surfaces.get(role) {
                init_skip.push(s.window.hwnd());
            }
        }
        win32_ops::appbar::refit_overlapping_windows(&init_skip);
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

    let sub_layout = Submenu::new("Shell && Layout", true);
    let m_zen_toggle = MenuItem::new("Toggle Zen / Command Cockpit (Ctrl+Alt+Shift+Z)", true, None);
    let m_standard = MenuItem::new("Switch to Standard Desktop (Ctrl+Alt+Shift+A)", true, None);
    let m_sidecar = MenuItem::new("Toggle awcopilot Sidecar (Ctrl+Alt+Shift+C)", true, None);
    let m_left_autohide = MenuItem::new("Left Rail: Drawable Tab / Pin", true, None);
    let m_right_autohide = MenuItem::new("awcopilot Sidecar: Drawable Tab / Pin", true, None);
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
    let m_inbox = MenuItem::new("Inbox && Decisions", true, None);
    let m_mission = MenuItem::new("Mission Control && Settings", true, None);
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

    let initial_inbox = fetch_waiting_inbox(true, &handle.decisions);
    let initial_waiting = initial_inbox.len();
    let mut latest_inbox: Vec<Value> = initial_inbox.clone();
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

    // Global Hotkeys (Unified Alt+Space + Alt+Shift+Space / Ctrl+Alt+Space fallbacks + Ctrl+Alt+R alias)
    // Skip on Linux Wayland, headless/no-DISPLAY, or secondary (!owns_47931) instances to avoid
    // global-hotkey's unguarded X11 XGrabKey BadAccess / XOpenDisplay(NULL) SIGSEGV.
    let enable_global_hotkeys = crate::daemon::should_enable_global_hotkeys(
        cfg!(target_os = "linux"),
        std::env::var("WAYLAND_DISPLAY").ok().as_deref(),
        std::env::var("DISPLAY").ok().as_deref(),
        false,
        handle.owns_47931,
    );
    let hk_manager = if enable_global_hotkeys {
        GlobalHotKeyManager::new().ok()
    } else {
        crate::log_startup(
            "GlobalHotKeyManager skipped (Linux Wayland/no-DISPLAY/secondary mode)",
        );
        None
    };
    let hk_alt_space = HotKey::new(Some(Modifiers::ALT), Code::Space);
    let hk_alt_shift_space = HotKey::new(Some(Modifiers::ALT | Modifiers::SHIFT), Code::Space);
    let hk_alt_space_fb = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::Space);
    let hk_radial = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::KeyR);
    let hk_sidecar = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyC);
    let hk_zen = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyZ);
    let hk_std = HotKey::new(Some(Modifiers::CONTROL | Modifiers::ALT | Modifiers::SHIFT), Code::KeyA);
    if let Some(ref mgr) = hk_manager {
        if let Err(e) = mgr.register(hk_alt_space) {
            crate::log_startup(&format!(
                "RegisterHotKey Alt+Space failed ({e}); registering Alt+Shift+Space fallback"
            ));
            if let Err(e2) = mgr.register(hk_alt_shift_space) {
                crate::log_startup(&format!("RegisterHotKey Alt+Shift+Space failed: {e2}"));
            }
        }
        if let Err(e) = mgr.register(hk_alt_space_fb) {
            crate::log_startup(&format!("RegisterHotKey Ctrl+Alt+Space failed: {e}"));
        }
        if let Err(e) = mgr.register(hk_radial) {
            crate::log_startup(&format!("RegisterHotKey Ctrl+Alt+R failed: {e}"));
        }
        if let Err(e) = mgr.register(hk_sidecar) {
            crate::log_startup(&format!("RegisterHotKey Ctrl+Alt+Shift+C failed: {e}"));
        }
        if let Err(e) = mgr.register(hk_zen) {
            crate::log_startup(&format!("RegisterHotKey Ctrl+Alt+Shift+Z failed: {e}"));
        }
        if let Err(e) = mgr.register(hk_std) {
            crate::log_startup(&format!("RegisterHotKey Ctrl+Alt+Shift+A failed: {e}"));
        }
        let proxy_hk = proxy.clone();
        GlobalHotKeyEvent::set_event_handler(Some(move |ev: GlobalHotKeyEvent| {
            if ev.state == HotKeyState::Pressed {
                let _ = proxy_hk.send_event(UserEvent::Hotkey(ev.id));
            }
        }));
    } else if enable_global_hotkeys {
        crate::log_startup("GlobalHotKeyManager::new() failed; global hotkeys disabled");
    }

    // Win32 WH_MOUSE_LL M4+M5 Mouse Mode Chord Hook
    #[cfg(windows)]
    {
        let proxy_m = proxy.clone();
        win32_ops::appbar::start_m4_m5_mouse_hook(move || {
            let _ = proxy_m.send_event(UserEvent::MouseChordM4M5);
        });
    }

    // Background 4-second telemetry + decisions + windows poller.
    // All NVML/GPU queries, TCP probes, disk decision scans, and EnumWindows calls execute
    // strictly on this background thread — NEVER blocking the Win32 GUI message loop.
    let pulse_pending = Arc::new(AtomicBool::new(false));
    let pulse_pending_bg = pulse_pending.clone();
    let want_windows_poll = Arc::new(AtomicBool::new(show_hotbar_initial || show_winstrip_initial));
    let want_windows_bg = want_windows_poll.clone();
    let proxy_tick = proxy.clone();
    let owns_47931_bg = handle.owns_47931;
    let decisions_bg = handle.decisions.clone();
    let cache_bg = handle.cache.clone();
    std::thread::spawn(move || {
        // Brief settle so initial surfaces paint immediately before first telemetry push.
        std::thread::sleep(Duration::from_millis(800));
        loop {
            let inbox = fetch_waiting_inbox(owns_47931_bg, &decisions_bg);
            let telemetry = fetch_host_telemetry_cached(&cache_bg, false);
            let windows = if want_windows_bg.load(Ordering::Relaxed) {
                Some(win32_ops::list_open_windows())
            } else {
                None
            };
            if pulse_pending_bg
                .compare_exchange(false, true, Ordering::AcqRel, Ordering::Relaxed)
                .is_ok()
            {
                if proxy_tick
                    .send_event(UserEvent::PulseReady(Box::new(PulseSnapshot {
                        inbox,
                        telemetry,
                        windows,
                    })))
                    .is_err()
                {
                    break;
                }
            }
            std::thread::sleep(Duration::from_secs(4));
        }
    });

    // Background ticker: 60ms idle (avatar hit-test, OSD hide, HTTP cmd drain), 16ms during active drawer tab drag.
    // Coalesced via AtomicBool so the Win32 message queue can never flood if a drag/resize pauses the loop.
    let drawer_drag_active = Arc::new(AtomicBool::new(false));
    let drawer_drag_flag = drawer_drag_active.clone();
    let edge_tick_pending = Arc::new(AtomicBool::new(false));
    let edge_tick_pending_bg = edge_tick_pending.clone();
    let proxy_edge = proxy.clone();
    std::thread::spawn(move || loop {
        let step_ms = if drawer_drag_flag.load(Ordering::Relaxed) {
            16
        } else {
            60
        };
        std::thread::sleep(Duration::from_millis(step_ms));
        if edge_tick_pending_bg
            .compare_exchange(false, true, Ordering::AcqRel, Ordering::Relaxed)
            .is_ok()
            && proxy_edge.send_event(UserEvent::EdgeHoverTick).is_err()
        {
            break;
        }
    });

    let port = handle.port;
    let owns_47931 = handle.owns_47931;
    let state_arc = handle.state.clone();
    let decisions_ui = handle.decisions.clone();
    let browser_arc = handle.browser_state.clone();
    let cp_bus = handle.control_plane.clone();
    let page_ctx_arc = handle.page_context.clone();
    let recorder_arc = handle.recorder.clone();
    let latest_voice_audio_arc = handle.latest_voice_audio.clone();

    let mut command_center_open = false;
    let mut command_center_opened_at: Option<Instant> = None;
    let mut workspace_menu_open = false;
    let mut workspace_menu_opened_at: Option<Instant> = None;
    let mut calendar_open = false;
    let mut calendar_opened_at: Option<Instant> = None;
    let mut left_visible = show_left_initial;
    let left_dragged = Cell::new(false);
    let mut right_visible = show_right_initial;
    let right_dragged = Cell::new(false);
    let mut active_drawer_drag: Option<ActiveDrawerDrag> = None;
    let waiting_count_cell = Cell::new(initial_waiting);
    let mut hotbar_visible = show_hotbar_initial;
    let mut winstrip_visible = show_winstrip_initial;
    let mut last_badge_count = initial_waiting;
    let mut last_right_tab_state: Option<(bool, usize, bool)> = None;

    if let Some(lt) = surfaces.get("left-tab") {
        lt.dispatch_js(
            "drawer-tab-state",
            &json!({ "open": left_visible, "waiting": 0, "dragging": false }),
        );
    }
    if let Some(rt) = surfaces.get("right-tab") {
        rt.dispatch_js(
            "drawer-tab-state",
            &json!({ "open": right_visible, "waiting": initial_waiting, "dragging": false }),
        );
    }
    let mut osd_hide_at: Option<Instant> = None;
    let mut bubble_snoozed_until: Option<Instant> = None;
    let mut last_bubble_payload: Option<Value> = None;
    let mut native_browser: Option<NativeBrowserWindow> = None;
    let mut native_app_urls: HashMap<String, String> = HashMap::new();
    let mut last_avatar_alive = Instant::now();
    let mut last_avatar_reload = Instant::now();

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
                o.set_visible(true);
                o.dispatch_js(
                    "osd",
                    &json!({ "text": text, "sub": sub, "durationMs": 1600 }),
                );
                *hide_slot = Some(Instant::now() + Duration::from_millis(1700));
            }
        };

        let resize_bubble = |surfs: &HashMap<String, ManagedSurface>,
                             r_vis: bool,
                             ws_vis: bool,
                             req_w_dip: f64,
                             req_h_dip: f64| {
            if let Some(b) = surfs.get("bubble") {
                let mon_w_dip = (mon_w_phys as f64) / scale.max(0.5);
                let mon_h_dip = (mon_h_phys as f64) / scale.max(0.5);
                let top_y_phys = rail_y_phys.get()
                    + if ws_vis { winstrip_h_phys } else { 0 }
                    + (12.0 * scale).round() as i32;
                let avail_h_dip = ((work_bottom_phys.get() - top_y_phys).max(320) as f64 / scale.max(0.5)) - 16.0;
                let max_w_dip = (mon_w_dip * 0.46).clamp(440.0, 600.0);
                let max_h_dip = avail_h_dip.min(mon_h_dip * 0.80).max(360.0);
                let w_dip = req_w_dip.clamp(420.0, max_w_dip);
                let h_dip = req_h_dip.clamp(270.0, max_h_dip);
                let bub_w = (w_dip * scale).round() as i32;
                let bub_h = (h_dip * scale).round() as i32;
                let vis_right = if r_vis && !right_dragged.get() {
                    mon_x_phys + mon_w_phys - right_w_phys
                } else {
                    mon_x_phys + mon_w_phys
                };
                let bx = (vis_right - bub_w - (14.0 * scale).round() as i32).max(mon_x_phys + 8);
                let max_y_phys = (work_bottom_phys.get() - bub_h - (12.0 * scale).round() as i32).max(mon_y_phys + top_h_phys + 8);
                let by = top_y_phys.min(max_y_phys);
                b.window.set_outer_position(PhysicalPosition::new(bx, by));
                b.window.set_inner_size(PhysicalSize::new(bub_w.max(1) as u32, bub_h.max(1) as u32));
                #[cfg(windows)]
                win32_ops::appbar::set_exact_bounds(b.window.hwnd(), bx, by, bub_w, bub_h);
            }
        };

        let show_bubble = |surfs: &HashMap<String, ManagedSurface>,
                           last_slot: &mut Option<Value>,
                           r_vis: bool,
                           ws_vis: bool,
                           payload: Value| {
            let title_s = payload.get("title").and_then(|x| x.as_str()).unwrap_or("").trim();
            let text_s = payload.get("text").and_then(|x| x.as_str()).unwrap_or("").trim();
            let sum_s = payload.get("summary").and_then(|x| x.as_str()).unwrap_or("").trim();
            if title_s.is_empty() && text_s.is_empty() {
                return;
            }
            *last_slot = Some(payload.clone());
            if let Some(b) = surfs.get("bubble") {
                let facts_len = payload
                    .get("facts")
                    .and_then(|x| x.as_array())
                    .map(|arr| arr.iter().map(|v| v.as_str().unwrap_or("").len() + 18).sum::<usize>())
                    .unwrap_or(0);
                let facts_cnt = payload
                    .get("facts")
                    .and_then(|x| x.as_array())
                    .map(|a| a.len())
                    .unwrap_or(0);
                let opts_cnt = payload
                    .get("options")
                    .and_then(|x| x.as_array())
                    .map(|a| a.len())
                    .unwrap_or(0);
                let sum_extra = if !sum_s.is_empty() && sum_s != text_s { sum_s.len() } else { 0 };
                let total_chars = title_s.len() + text_s.len() + sum_extra + facts_len;
                let want_w: f64 = if total_chars > 420 {
                    540.0
                } else if total_chars > 220 {
                    500.0
                } else if total_chars > 120 {
                    460.0
                } else {
                    440.0
                };
                let chars_per_line = ((want_w - 68.0) / 7.2).max(44.0);
                let body_lines = ((text_s.len() as f64) / chars_per_line).ceil().max(1.0)
                    + (text_s.matches('\n').count() as f64);
                let sum_lines = if sum_extra > 0 { ((sum_extra as f64) / chars_per_line).ceil() } else { 0.0 };
                let opt_rows = if opts_cnt > 0 { ((opts_cnt + 1) / 2) as f64 } else { 0.0 };
                let want_h = 225.0
                    + if !title_s.is_empty() { 28.0 } else { 0.0 }
                    + body_lines * 20.0
                    + (sum_lines + facts_cnt as f64) * 18.0
                    + if opt_rows > 0.0 { opt_rows * 36.0 + 10.0 } else { 0.0 };
                resize_bubble(surfs, r_vis, ws_vis, want_w, want_h);
                b.set_visible(true);
                b.dispatch_js("bubble", &payload);
            }
        };

        let open_panel = |surfs: &mut HashMap<String, ManagedSurface>,
                          wmap: &mut HashMap<WindowId, String>,
                          role: &str,
                          title: &str,
                          path: &str,
                          w_dip: f64,
                          h_dip: f64,
                          transparent: bool| {
            if let Some(existing) = surfs.get(role) {
                existing.set_visible(true);
                existing.window.set_focus();
                return;
            }
            let cur_rail_y = rail_y_phys.get();
            let max_w = ((wa_w_phys as f64) * 0.92).round() as i32;
            let max_h = (((work_bottom_phys.get() - cur_rail_y) as f64) * 0.92).round() as i32;
            let pw = ((w_dip * scale).round() as i32).min(max_w).max(360);
            let ph = ((h_dip * scale).round() as i32).min(max_h).max(240);
            let x = wa_x_phys + ((wa_w_phys - pw) / 2).max(16);
            let y = cur_rail_y + (((work_bottom_phys.get() - cur_rail_y) - ph) / 2).max(12);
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
                transparent,
                transparent,
                true,
                !transparent,
            ) {
                wmap.insert(surf.window.id(), role.to_string());
                surfs.insert(role.to_string(), surf);
            }
        };

        let open_native_app = |surfs: &mut HashMap<String, ManagedSurface>,
                               wmap: &mut HashMap<WindowId, String>,
                               urls: &mut HashMap<String, String>,
                               role: &str,
                               title: &str,
                               url: &str,
                               w_dip: f64,
                               h_dip: f64| {
            if let Some(existing) = surfs.get(role) {
                existing.window.set_minimized(false);
                existing.set_visible(true);
                existing.window.set_title(title);
                if urls.get(role).map(|u| u.as_str()) != Some(url) {
                    let _ = existing.webview.load_url(url);
                    urls.insert(role.to_string(), url.to_string());
                }
                existing.window.set_focus();
                #[cfg(windows)]
                {
                    use tao::platform::windows::WindowExtWindows;
                    let _ = win32_ops::control_window(&existing.window.hwnd().to_string(), "focus");
                }
                return;
            }
            let cur_rail_y = rail_y_phys.get();
            let max_w = ((wa_w_phys as f64) * 0.92).round() as i32;
            let max_h = (((work_bottom_phys.get() - cur_rail_y) as f64) * 0.92).round() as i32;
            let pw = ((w_dip * scale).round() as i32).min(max_w).max(560);
            let ph = ((h_dip * scale).round() as i32).min(max_h).max(400);
            let x = wa_x_phys + ((wa_w_phys - pw) / 2).max(16);
            let y = cur_rail_y + (((work_bottom_phys.get() - cur_rail_y) - ph) / 2).max(12);
            match spawn_native_app_window(
                elwt,
                proxy.clone(),
                port,
                role,
                title,
                url,
                x,
                y,
                pw,
                ph,
            ) {
                Ok(surf) => {
                    #[cfg(windows)]
                    {
                        use tao::platform::windows::WindowExtWindows;
                        let _ = win32_ops::control_window(&surf.window.hwnd().to_string(), "focus");
                    }
                    wmap.insert(surf.window.id(), role.to_string());
                    urls.insert(role.to_string(), url.to_string());
                    surfs.insert(role.to_string(), surf);
                }
                Err(e) => {
                    crate::log_startup(&format!("open_native_app({role}) failed: {e}"));
                }
            }
        };

        let open_browser =
            |browser_slot: &mut Option<NativeBrowserWindow>, url: &str, profile: &str, left_vis: bool| {
                let gap = (8.0 * scale).round() as i32;
                let right_pinned = state_arc
                    .lock()
                    .map(|s| !s.auto_hide_right && s.right_open)
                    .unwrap_or(false);
                let bx = if left_vis {
                    mon_x_phys + left_w_phys + gap
                } else {
                    mon_x_phys
                };
                let right_reserve = if right_pinned { right_w_phys + gap } else { 0 };
                let avail_w = (mon_x_phys + mon_w_phys - right_reserve - bx).max(760);
                let bw = avail_w;
                let cur_rail_y = rail_y_phys.get();
                let bh = (work_bottom_phys.get() - cur_rail_y).max(480);
                browser_open(
                    browser_slot,
                    elwt,
                    &proxy,
                    port,
                    url,
                    profile,
                    bx,
                    cur_rail_y,
                    bw,
                    bh,
                    scale,
                    &browser_arc,
                );
            };

        let sync_shell_box = |surfs: &HashMap<String, ManagedSurface>,
                              av_state: &mut ui_avatar_fairy::AvatarFairyState,
                              l_vis: bool,
                              r_vis: bool,
                              hb_vis: bool,
                              ws_vis: bool,
                              cur_rail_y: i32,
                              cur_rail_h: i32,
                              cur_left_w: i32,
                              cur_right_w: i32,
                              force_refit: bool| {
            let dip = |v: f64| -> i32 { (v * scale).round() as i32 };
            let tb_top = work_bottom_phys.get();
            let hotbar_h = dip(HOTBAR_HEIGHT_DIP);
            let hotbar_strip_h = hotbar_h + dip(8.0);
            let vis_left = if l_vis && !left_dragged.get() {
                mon_x_phys + cur_left_w
            } else {
                mon_x_phys
            };
            let vis_right = if r_vis && !right_dragged.get() {
                mon_x_phys + mon_w_phys - cur_right_w
            } else {
                mon_x_phys + mon_w_phys
            };
            let hb_avail_w = (vis_right - vis_left - dip(12.0)).max(dip(560.0));
            let hb_w = hb_avail_w.min(dip(1940.0));
            let hb_x = vis_left + ((vis_right - vis_left) - hb_w) / 2;
            let hb_y = tb_top - hotbar_h - dip(4.0);
            let ws_x = vis_left;
            let ws_w = (vis_right - vis_left).max(dip(480.0));
            let inner_top = cur_rail_y + if ws_vis { winstrip_h_phys } else { 0 };
            let inner_bottom = tb_top - if hb_vis { hotbar_strip_h } else { 0 };

            // Reposition visual Hotbar & Window Strip strictly inside [vis_left..vis_right]
            if let Some(hb) = surfs.get("hotbar") {
                hb.window.set_outer_position(PhysicalPosition::new(hb_x, hb_y));
                hb.window.set_inner_size(PhysicalSize::new(
                    hb_w.max(1) as u32,
                    hotbar_h.max(1) as u32,
                ));
            }
            if let Some(ws) = surfs.get("winstrip") {
                ws.window.set_outer_position(PhysicalPosition::new(ws_x, cur_rail_y));
                ws.window.set_inner_size(PhysicalSize::new(
                    ws_w.max(1) as u32,
                    winstrip_h_phys.max(1) as u32,
                ));
            }
            ui_avatar_fairy::align_avatar_to_box(
                surfs,
                av_state,
                vis_left,
                inner_top,
                vis_right,
                inner_bottom,
                scale,
            );
            if let Some(lt) = surfs.get("left-tab") {
                let (auto_l, is_std) = state_arc
                    .lock()
                    .map(|s| (s.auto_hide_left, s.layout_mode.eq_ignore_ascii_case("standard")))
                    .unwrap_or((true, false));
                let show_lt = auto_l && !is_std && !left_dragged.get();
                let tab_w = dip(DRAWER_TAB_WIDTH_DIP);
                let tab_h = dip(DRAWER_TAB_LEFT_HEIGHT_DIP);
                let tx = if l_vis { mon_x_phys + cur_left_w } else { mon_x_phys };
                let ty = cur_rail_y + (((cur_rail_h - tab_h) as f64) * 0.44).round() as i32;
                lt.window.set_outer_position(PhysicalPosition::new(tx, ty));
                lt.window.set_inner_size(PhysicalSize::new(tab_w.max(1) as u32, tab_h.max(1) as u32));
                #[cfg(windows)]
                win32_ops::appbar::set_exact_bounds(lt.window.hwnd(), tx, ty, tab_w, tab_h);
                lt.set_visible(show_lt);
                lt.dispatch_js(
                    "drawer-tab-state",
                    &json!({ "open": l_vis, "waiting": 0, "dragging": false }),
                );
            }
            if let Some(rt) = surfs.get("right-tab") {
                let auto_r = state_arc
                    .lock()
                    .map(|s| s.auto_hide_right)
                    .unwrap_or(true);
                let show_rt = auto_r && !right_dragged.get();
                let tab_w = dip(DRAWER_TAB_WIDTH_DIP);
                let tab_h = dip(DRAWER_TAB_RIGHT_HEIGHT_DIP);
                let tx = if r_vis {
                    mon_x_phys + mon_w_phys - cur_right_w - tab_w
                } else {
                    mon_x_phys + mon_w_phys - tab_w
                };
                let ty = cur_rail_y + (((cur_rail_h - tab_h) as f64) * 0.44).round() as i32;
                rt.window.set_outer_position(PhysicalPosition::new(tx, ty));
                rt.window.set_inner_size(PhysicalSize::new(tab_w.max(1) as u32, tab_h.max(1) as u32));
                #[cfg(windows)]
                win32_ops::appbar::set_exact_bounds(rt.window.hwnd(), tx, ty, tab_w, tab_h);
                rt.set_visible(show_rt);
                rt.dispatch_js(
                    "drawer-tab-state",
                    &json!({ "open": r_vis, "waiting": waiting_count_cell.get(), "dragging": false }),
                );
            }
            #[cfg(windows)]
            {
                let (auto_l, overlay_l, auto_r, mode) = state_arc
                    .lock()
                    .map(|s| {
                        (
                            s.auto_hide_left,
                            s.left_overlay,
                            s.auto_hide_right,
                            s.layout_mode.to_ascii_lowercase(),
                        )
                    })
                    .unwrap_or((true, false, false, "zen".to_string()));
                let mut changed = force_refit;
                let mut skip = Vec::new();
                if let Some(t) = surfs.get("topbar") {
                    skip.push(t.window.hwnd());
                }
                if let Some(lt) = surfs.get("left-tab") {
                    skip.push(lt.window.hwnd());
                }
                if let Some(rt) = surfs.get("right-tab") {
                    skip.push(rt.window.hwnd());
                }
                if let Some(l) = surfs.get("left") {
                    let h = l.window.hwnd();
                    skip.push(h);
                    let want_left_bar =
                        owns_47931 && l_vis && !auto_l && !overlay_l && !left_dragged.get() && mode == "command";
                    if want_left_bar {
                        win32_ops::appbar::reserve_edge(
                            h,
                            "left",
                            mon_x_phys,
                            cur_rail_y,
                            mon_x_phys + cur_left_w,
                            cur_rail_y + cur_rail_h,
                        );
                        changed = true;
                    } else if win32_ops::appbar::unregister_edge(h) {
                        changed = true;
                    }
                }
                if let Some(r) = surfs.get("right") {
                    let h = r.window.hwnd();
                    skip.push(h);
                    let want_right_bar =
                        owns_47931 && r_vis && !auto_r && !right_dragged.get();
                    if want_right_bar {
                        let rx = mon_x_phys + mon_w_phys - cur_right_w;
                        win32_ops::appbar::reserve_edge(
                            h,
                            "right",
                            rx,
                            cur_rail_y,
                            rx + cur_right_w,
                            cur_rail_y + cur_rail_h,
                        );
                        changed = true;
                    } else if win32_ops::appbar::unregister_edge(h) {
                        changed = true;
                    }
                }
                if let Some(hb) = surfs.get("hotbar") {
                    let h = hb.window.hwnd();
                    skip.push(h);
                    let want_bottom_bar = owns_47931 && hb_vis && mode != "standard";
                    if want_bottom_bar {
                        win32_ops::appbar::reserve_edge_with_bounds(
                            h,
                            "bottom",
                            mon_x_phys,
                            tb_top - hotbar_strip_h,
                            mon_x_phys + mon_w_phys,
                            tb_top,
                            hb_x,
                            hb_y,
                            hb_x + hb_w,
                            hb_y + hotbar_h,
                        );
                        changed = true;
                    } else {
                        if win32_ops::appbar::unregister_edge(h) {
                            changed = true;
                        }
                        if hb_vis {
                            win32_ops::appbar::set_exact_bounds(h, hb_x, hb_y, hb_w, hotbar_h);
                        }
                    }
                }
                if let Some(ws) = surfs.get("winstrip") {
                    let h = ws.window.hwnd();
                    skip.push(h);
                    let want_ws_bar = owns_47931 && ws_vis && mode != "standard";
                    if want_ws_bar {
                        win32_ops::appbar::reserve_edge_with_bounds(
                            h,
                            "top",
                            mon_x_phys,
                            cur_rail_y,
                            mon_x_phys + mon_w_phys,
                            cur_rail_y + winstrip_h_phys,
                            ws_x,
                            cur_rail_y,
                            ws_x + ws_w,
                            cur_rail_y + winstrip_h_phys,
                        );
                        changed = true;
                    } else {
                        if win32_ops::appbar::unregister_edge(h) {
                            changed = true;
                        }
                        if ws_vis {
                            win32_ops::appbar::set_exact_bounds(
                                h,
                                ws_x,
                                cur_rail_y,
                                ws_w,
                                winstrip_h_phys,
                            );
                        }
                    }
                }
                if changed {
                    win32_ops::appbar::refit_overlapping_windows(&skip);
                }
            }
            #[cfg(not(windows))]
            let _ = (cur_rail_h, force_refit);
        };

        let open_right_tab = |surfs: &HashMap<String, ManagedSurface>,
                              av_state: &mut ui_avatar_fairy::AvatarFairyState,
                              left_vis: bool,
                              right_vis: &mut bool,
                              hb_vis: bool,
                              ws_vis: bool,
                              tab: Option<&str>| {
            *right_vis = true;
            if let Some(s) = surfs.get("right") {
                if !right_dragged.get() {
                    let cur_ry = rail_y_phys.get();
                    let cur_rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                    let rx = mon_x_phys + mon_w_phys - right_w_phys;
                    s.window.set_outer_position(PhysicalPosition::new(rx, cur_ry));
                    s.window.set_inner_size(PhysicalSize::new(
                        right_w_phys.max(1) as u32,
                        cur_rh.max(1) as u32,
                    ));
                    #[cfg(windows)]
                    win32_ops::appbar::set_exact_bounds(s.window.hwnd(), rx, cur_ry, right_w_phys, cur_rh);
                }
                s.set_visible(true);
                s.window.set_focus();
                #[cfg(windows)]
                {
                    let _ = win32_ops::control_window(&s.window.hwnd().to_string(), "focus");
                }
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
            let cur_ry = rail_y_phys.get();
            let cur_rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
            sync_shell_box(
                surfs,
                av_state,
                left_vis,
                *right_vis,
                hb_vis,
                ws_vis,
                cur_ry,
                cur_rh,
                left_w_phys,
                right_w_phys,
                true,
            );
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
                                 av_state: &mut ui_avatar_fairy::AvatarFairyState,
                                 hide_slot: &mut Option<Instant>,
                                 mode: &str,
                                 left_vis: &mut bool,
                                 right_vis: &mut bool,
                                 hb_vis: &mut bool,
                                 ws_vis: &mut bool,
                                 rail_y: &Cell<i32>| {
            let m = mode.to_lowercase();
            let top_on = m != "standard";
            let is_zen = m == "zen";
            left_dragged.set(false);
            right_dragged.set(false);
            let (auto_hide_l, auto_hide_r, want_hb, want_ws) = state_arc
                .lock()
                .map(|s| (s.auto_hide_left, s.auto_hide_right, s.hotbar_open, s.win_strip_open))
                .unwrap_or((true, false, false, false));
            *left_vis = m == "command" && !auto_hide_l;
            if is_zen || !top_on || auto_hide_r {
                *right_vis = false;
            }
            *hb_vis = m == "command" && want_hb;
            *ws_vis = m == "command" && want_ws;
            #[cfg(windows)]
            let mut top_removed = false;
            if let Some(top) = surfs.get("topbar") {
                top.set_visible(top_on);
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
                        }
                        win32_ops::appbar::set_exact_bounds(
                            hwnd,
                            mon_x_phys,
                            mon_y_phys,
                            mon_w_phys,
                            top_h_phys,
                        );
                    } else if win32_ops::appbar::unregister_edge(hwnd) {
                        top_removed = true;
                    }
                }
            }
            let (_wax, way, _waw, _wah) =
                win32_ops::get_work_area(mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys);
            work_bottom_phys.set(win32_ops::get_taskbar_top(mon_y_phys, mon_h_phys));
            let new_rail_y = if top_on {
                mon_y_phys + top_h_phys
            } else {
                way
            };
            rail_y.set(new_rail_y);
            let rail_h = (work_bottom_phys.get() - new_rail_y).max((420.0 * scale).round() as i32);
            if let Some(l) = surfs.get("left") {
                l.window.set_outer_position(PhysicalPosition::new(mon_x_phys, new_rail_y));
                l.window.set_inner_size(PhysicalSize::new(
                    left_w_phys.max(1) as u32,
                    rail_h.max(1) as u32,
                ));
                #[cfg(windows)]
                win32_ops::appbar::set_exact_bounds(
                    l.window.hwnd(),
                    mon_x_phys,
                    new_rail_y,
                    left_w_phys,
                    rail_h,
                );
                l.set_visible(*left_vis);
            }
            if let Some(r) = surfs.get("right") {
                let rx = mon_x_phys + mon_w_phys - right_w_phys;
                r.window.set_outer_position(PhysicalPosition::new(rx, new_rail_y));
                r.window.set_inner_size(PhysicalSize::new(
                    right_w_phys.max(1) as u32,
                    rail_h.max(1) as u32,
                ));
                #[cfg(windows)]
                win32_ops::appbar::set_exact_bounds(r.window.hwnd(), rx, new_rail_y, right_w_phys, rail_h);
                r.set_visible(*right_vis);
            }
            if let Some(hb) = surfs.get("hotbar") {
                hb.set_visible(*hb_vis);
            }
            if let Some(ws) = surfs.get("winstrip") {
                ws.set_visible(*ws_vis);
            }
            if let Ok(mut st) = state_arc.lock() {
                st.layout_mode = m.clone();
                st.left_open = *left_vis;
                st.right_open = *right_vis;
                save_persisted_state(&st);
                let v = st.to_electron_json();
                broadcast_state(surfs, &v);
            }
            sync_shell_box(
                surfs,
                av_state,
                *left_vis,
                *right_vis,
                *hb_vis,
                *ws_vis,
                new_rail_y,
                rail_h,
                left_w_phys,
                right_w_phys,
                true,
            );
            #[cfg(windows)]
            if top_removed {
                win32_ops::appbar::refit_overlapping_windows(&[]);
            }
            let label = match m.as_str() {
                "zen" => "Zen Mode",
                "standard" => "Standard Desktop",
                _ => "Command Cockpit",
            };
            show_osd(surfs, hide_slot, label, "AitherOS Layout");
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
            |surfs: &HashMap<String, ManagedSurface>,
             open: bool,
             flag: &mut bool,
             opened_at: &mut Option<Instant>| {
                *flag = open;
                *opened_at = if open { Some(Instant::now()) } else { None };
                if let Some(wm) = surfs.get("workspace-menu") {
                    if open {
                        let wx = mon_x_phys + (6.0 * scale).round() as i32;
                        let wy = mon_y_phys + top_h_phys + (4.0 * scale).round() as i32;
                        let ww = (320.0 * scale).round() as i32;
                        let wh = (500.0 * scale).round() as i32;
                        wm.window.set_outer_position(PhysicalPosition::new(wx, wy));
                        wm.window.set_inner_size(PhysicalSize::new(ww as u32, wh as u32));
                        #[cfg(windows)]
                        win32_ops::appbar::set_exact_bounds(wm.window.hwnd(), wx, wy, ww, wh);
                    }
                    wm.set_visible(open);
                    if open {
                        wm.window.set_focus();
                        if let Ok(st) = state_arc.lock() {
                            wm.dispatch_js("shell-state", &st.to_electron_json());
                        }
                        wm.dispatch_js("theme", &load_theme());
                    }
                }
            };

        let set_calendar_open = |surfs: &HashMap<String, ManagedSurface>,
                                 open: bool,
                                 flag: &mut bool,
                                 opened_at: &mut Option<Instant>| {
            *flag = open;
            *opened_at = if open { Some(Instant::now()) } else { None };
            if let Some(cal) = surfs.get("calendar") {
                cal.set_visible(open);
                if open {
                    cal.window.set_focus();
                    cal.dispatch_js("theme", &load_theme());
                }
            }
        };

        let set_command_center_open = |surfs: &HashMap<String, ManagedSurface>,
                                       open: bool,
                                       flag: &mut bool,
                                       opened_at: &mut Option<Instant>| {
            *flag = open;
            *opened_at = if open { Some(Instant::now()) } else { None };
            if let Some(cc) = surfs.get("command-center") {
                cc.set_visible(open);
                if open {
                    cc.window.set_focus();
                    cc.dispatch_js("command-center:open", &json!({ "open": true }));
                }
            }
        };

        macro_rules! dispatch_shell_cmd {
            ($cmd_str:expr, $arg_opt:expr) => {{
                let mut dispatch_queue: Vec<(String, Option<Value>)> =
                    vec![($cmd_str.to_string(), $arg_opt.cloned())];
                let mut dispatch_idx = 0usize;
                while dispatch_idx < dispatch_queue.len() && dispatch_idx < 4 {
                    let (cmd_owned, arg_owned) = dispatch_queue[dispatch_idx].clone();
                    dispatch_idx += 1;
                    let cmd: &str = cmd_owned.as_str();
                    let arg: Option<&Value> = arg_owned.as_ref();
                    match cmd {
                    "radial.open" => {
                        let explicit_page = arg
                            .and_then(|a| a.get("page").and_then(|x| x.as_u64()))
                            .map(|p| p as usize);
                        set_command_center_open(
                            &surfaces,
                            false,
                            &mut command_center_open,
                            &mut command_center_opened_at,
                        );
                        match explicit_page {
                            Some(page) => {
                                set_radial_open(&surfaces, &mut avatar_fairy, true, page);
                            }
                            None => {
                                let next = !avatar_fairy.radial_open;
                                set_radial_open(&surfaces, &mut avatar_fairy, next, 0);
                            }
                        }
                    }
                    "command-center.open" | "search.universal" => {
                        set_radial_open(&surfaces, &mut avatar_fairy, false, 0);
                        set_command_center_open(
                            &surfaces,
                            !command_center_open,
                            &mut command_center_open,
                            &mut command_center_opened_at,
                        );
                    }
                    "browser.open" | "browser.agent-open" => {
                        let default_prof = if cmd == "browser.agent-open" { "agent" } else { "human" };
                        let u = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("url").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("aither://start");
                        let prof = arg
                            .and_then(|a| a.get("profile").and_then(|x| x.as_str()))
                            .unwrap_or(default_prof);
                        open_browser(&mut native_browser, u, prof, left_visible);
                    }
                    "browser.open_ui_app" => {
                        let u_owned = arg
                            .and_then(|a| a.get("url").and_then(|x| x.as_str()))
                            .map(|s| s.to_string())
                            .unwrap_or_else(|| {
                                let raw_id = arg
                                    .and_then(|a| {
                                        a.as_str()
                                            .or_else(|| a.get("id").and_then(|x| x.as_str()))
                                            .or_else(|| a.get("surfaceId").and_then(|x| x.as_str()))
                                            .or_else(|| a.get("surface_id").and_then(|x| x.as_str()))
                                    })
                                    .unwrap_or("");
                                if let Some(clean_id) = crate::ui_host::sanitize_surface_id(raw_id) {
                                    format!("aither://ui-host?id={clean_id}")
                                } else {
                                    "aither://ui-host".to_string()
                                }
                            });
                        let prof = arg
                            .and_then(|a| a.get("profile").and_then(|x| x.as_str()))
                            .unwrap_or("human");
                        open_browser(&mut native_browser, &u_owned, prof, left_visible);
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
                    "browser.rail" => {
                        if let Some(ref mut nb) = native_browser {
                            nb.toggle_rail(&browser_arc);
                        }
                    }
                    "browser.bookmarks-bar" => {
                        if let Some(ref mut nb) = native_browser {
                            nb.toggle_bookmarks_bar(&browser_arc);
                        }
                    }
                    "browser.terminal" => {
                        if let Some(ref mut nb) = native_browser {
                            nb.toggle_terminal(&browser_arc);
                        }
                    }
                    "browser.reopen-tab" => {
                        if let Some(ref mut nb) = native_browser {
                            nb.reopen_closed_tab(&browser_arc);
                        }
                    }
                    "browser.close" => {
                        if let Some(ref mut nb) = native_browser {
                            nb.close_menu();
                            nb.window.set_visible(false);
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
                        if let Some(v) = set_display_mode(
                            &surfaces,
                            &state_arc,
                            &mut avatar_fairy,
                            mode,
                            last_badge_count,
                        ) {
                            broadcast_state(&surfaces, &v);
                        }
                        show_osd(&surfaces, &mut osd_hide_at, &format!("Companion Mode: {}", mode.to_uppercase()), "Zero-Electron Stage");
                    }
                    "fairy.toggle" | "avatar.toggle" => {
                        let next = toggle_avatar_fairy(&surfaces, &mut avatar_fairy);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if next { "Aither & Fairy: ON" } else { "Aither & Fairy: Hidden" },
                            "Right-click for Alt+Space Radial",
                        );
                    }
                    "files.open" => win32_ops::open_files(),
                    "app.network-settings" => win32_ops::open_url("ms-settings:network"),
                    "open.url" => {
                        if let Some(u) = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("url").and_then(|x| x.as_str()))
                            })
                        {
                            let trimmed = u.trim();
                            let low = trimmed.to_ascii_lowercase();
                            if is_safe_launch_target(trimmed)
                                && (low.starts_with("http://") || low.starts_with("https://"))
                            {
                                open_browser(&mut native_browser, trimmed, "human", left_visible);
                            }
                        }
                    }
                    "app.awgit" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:demi",
                        "Demi · Code Architect & Forge Studio",
                        "http://127.0.0.1:9446/apps/demi/",
                        1380.0,
                        880.0,
                    ),
                    "app.strata" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:strata",
                        "AitherStrata Files",
                        "http://127.0.0.1:9445/",
                        1360.0,
                        880.0,
                    ),
                    "app.nexus" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:nexus",
                        "AitherNexus",
                        "http://127.0.0.1:8225/",
                        1380.0,
                        880.0,
                    ),
                    "app.lockbox" | "app.secrets" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:security",
                        "MicroSec Shield & Patches",
                        "http://127.0.0.1:9446/security",
                        1320.0,
                        860.0,
                    ),
                    "app.artcraft" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:artcraft",
                        "ArtCraft · Image Studio",
                        "http://127.0.0.1:9446/studio?tab=craft",
                        1380.0,
                        880.0,
                    ),
                    "app.business" | "app.cmdctr.web" | "app.ops" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:ops",
                        "Mission Control · Ops",
                        "http://127.0.0.1:9446/ops",
                        1360.0,
                        880.0,
                    ),
                    "app.pulse" | "app.pulse.web" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "mission-control",
                            "AitherOS Mission Control",
                            "/mission-control",
                            1540.0,
                            960.0,
                            false,
                        );
                    }
                    "app.expeditions" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "expedition",
                            "AitherOS Expeditions",
                            "/expedition",
                            760.0,
                            580.0,
                            false,
                        );
                    }
                    "expedition.open" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "expedition",
                            "AitherOS Expeditions",
                            "/expedition",
                            760.0,
                            580.0,
                            false,
                        );
                        if let Some(eid) = arg.and_then(|a| a.as_str()) {
                            if let Some(s) = surfaces.get("expedition") {
                                s.dispatch_js("expedition-select", &json!({ "id": eid }));
                            }
                        }
                    }
                    "stratagem.toggle" | "stratagem.open" => {
                        let currently_visible = surfaces
                            .get("stratagem")
                            .map(|s| s.window.is_visible())
                            .unwrap_or(false);
                        if currently_visible {
                            if let Some(s) = surfaces.get("stratagem") {
                                s.window.set_visible(false);
                            }
                        } else {
                            open_panel(
                                &mut surfaces,
                                &mut win_to_role,
                                "stratagem",
                                "AitherOS Stratagem Caller",
                                "/stratagem",
                                560.0,
                                420.0,
                                true,
                            );
                        }
                    }
                    "app.mail" => {
                        let wins = win32_ops::list_open_windows();
                        let mail_hwnd = wins
                            .as_array()
                            .and_then(|arr| {
                                arr.iter().find(|w| {
                                    let t = w.get("title").and_then(|x| x.as_str()).unwrap_or("").to_ascii_lowercase();
                                    let p = w.get("proc").and_then(|x| x.as_str()).unwrap_or("").to_ascii_lowercase();
                                    (t.contains("proton mail") && !t.contains("bridge"))
                                        || p.contains("proton mail")
                                        || p.contains("protonmail")
                                })
                            })
                            .and_then(|w| w.get("hwnd").and_then(|x| x.as_str()))
                            .unwrap_or("")
                            .to_string();
                        if !mail_hwnd.is_empty() {
                            let _ = win32_ops::control_window(&mail_hwnd, "focus");
                        } else {
                            open_native_app(
                                &mut surfaces,
                                &mut win_to_role,
                                &mut native_app_urls,
                                "app:mail",
                                "Proton Mail",
                                "https://mail.proton.me/",
                                1280.0,
                                840.0,
                            );
                        }
                    }
                    "app.dreams" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:dreams",
                        "Aither Dreams",
                        "http://127.0.0.1:9446/dreams",
                        1320.0,
                        860.0,
                    ),
                    "app.fusion" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:fusion",
                        "Aither Fusion Center",
                        "http://127.0.0.1:9446/fusion",
                        1320.0,
                        860.0,
                    ),
                    "app.iris" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:iris",
                        "Iris · Visual Artisan & Media Director",
                        "http://127.0.0.1:9446/apps/iris/",
                        1380.0,
                        880.0,
                    ),
                    "app.mediaforge" | "app.studio" | "app.aither-studio" | "app.eusyra" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:eusyra-studio",
                        "Eusyra Studio · Film, Sound DAW & Cast Stage",
                        "http://127.0.0.1:9446/apps/eusyra-studio/",
                        1380.0,
                        880.0,
                    ),
                    "app.darkmatters" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:dark-matters",
                        "Dark Matters · The Lattice Realm",
                        "http://127.0.0.1:9446/apps/dark-matters/",
                        1400.0,
                        900.0,
                    ),
                    "app.openaw" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:openaw",
                        "openAW",
                        "https://www.openaw.org/",
                        1280.0,
                        840.0,
                    ),
                    "app.tenant" | "app.gargbot" => {
                        dispatch_queue.push(("tenant.show".to_string(), None));
                    }
                    "app.gargtracker" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:gargtracker",
                        "GargTracker & Resume Forge",
                        "http://127.0.0.1:8792/",
                        1320.0,
                        860.0,
                    ),
                    "app.obsidian" => {
                        win32_ops::open_url("obsidian://open");
                    }
                    "app.rolodex.web" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "launcher",
                            "AitherOS App Launcher",
                            "/launcher",
                            760.0,
                            600.0,
                            false,
                        );
                    }
                    "app.ctrlctr" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:settings",
                        "AitherOS Settings",
                        "http://127.0.0.1:9446/settings",
                        1200.0,
                        820.0,
                    ),
                    "app.notes" => open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("notes")),
                    "app.audio" => open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("connect")),
                    "app.draw" | "app.clip" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "capture-studio",
                            "AitherOS Capture Markup Studio",
                            "/capture-studio",
                            1040.0,
                            720.0,
                            false,
                        );
                    }
                    "app.tasks" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:tasks",
                        "AitherOS Tasks",
                        "http://127.0.0.1:9446/tasks",
                        1320.0,
                        860.0,
                    ),
                    "app.pillars" | "app.brain" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:pillars",
                        "Six Pillars Cognitive Spine",
                        "http://127.0.0.1:9446/brain",
                        1380.0,
                        880.0,
                    ),
                    "app.flamegraph" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:pillars",
                        "Six Pillars · FlameGraph",
                        "http://127.0.0.1:9446/brain#flame",
                        1380.0,
                        880.0,
                    ),
                    "app.neurons" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:pillars",
                        "Six Pillars · Neurons",
                        "http://127.0.0.1:9446/brain#neurons",
                        1380.0,
                        880.0,
                    ),
                    "app.skills" | "app.shop" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:skills",
                        "Aither SkillHub",
                        "http://127.0.0.1:9446/skills",
                        1320.0,
                        860.0,
                    ),
                    "app.magnify" => {
                        win32_ops::open_magnify();
                    }
                    "app.agy" => {
                        let wins = win32_ops::list_open_windows();
                        let agy_hwnd = wins
                            .as_array()
                            .and_then(|arr| {
                                arr.iter().find(|w| {
                                    let t = w.get("title").and_then(|x| x.as_str()).unwrap_or("").to_ascii_lowercase();
                                    let p = w.get("proc").and_then(|x| x.as_str()).unwrap_or("").to_ascii_lowercase();
                                    t.contains("antigravity") || p.contains("antigravity")
                                })
                            })
                            .and_then(|w| w.get("hwnd").and_then(|x| x.as_str()))
                            .unwrap_or("")
                            .to_string();
                        if !agy_hwnd.is_empty() {
                            let _ = win32_ops::control_window(&agy_hwnd, "focus");
                        } else {
                            open_panel(
                                &mut surfaces,
                                &mut win_to_role,
                                "launcher",
                                "AitherOS App Launcher",
                                "/launcher",
                                760.0,
                                600.0,
                                false,
                            );
                        }
                    }
                    "app.music" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:music",
                        "Aither Music",
                        "https://music.youtube.com/",
                        1180.0,
                        800.0,
                    ),
                    "app.saga" | "spirit.saga" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:saga",
                        "Saga · World Builder & Story Studio",
                        "http://127.0.0.1:9446/apps/saga/",
                        1360.0,
                        880.0,
                    ),
                    "app.awxr-studio" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:xr",
                        "AWXR Spatial Studio",
                        "http://127.0.0.1:9446/studio?tab=xr",
                        1360.0,
                        860.0,
                    ),
                    "app.wallets" | "app.aither-aac" | "a2ui.salescompel" | "a2ui.zeroauthy" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:ops",
                        "AitherOS Local Suite",
                        "http://127.0.0.1:9446/ops",
                        1360.0,
                        880.0,
                    ),
                    "spirit.aither" => open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("connect")),
                    "spirit.atlas" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:atlas",
                        "Atlas · Fleet & Project Orchestrator",
                        "http://127.0.0.1:9446/apps/atlas/",
                        1380.0,
                        880.0,
                    ),
                    "spirit.demiurge" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:demi",
                        "Demi · Code Architect & Forge Studio",
                        "http://127.0.0.1:9446/apps/demi/",
                        1380.0,
                        880.0,
                    ),
                    "spirit.iris" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:iris",
                        "Iris · Visual Artisan & Media Director",
                        "http://127.0.0.1:9446/apps/iris/",
                        1380.0,
                        880.0,
                    ),
                    "spirit.vera" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:vera",
                        "Vera · The Herald (Editorial & Spec Studio)",
                        "http://127.0.0.1:9446/apps/vera/",
                        1360.0,
                        880.0,
                    ),
                    "spirit.hera" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:hera",
                        "Hera · The Wire (Newsroom & Growth Ops)",
                        "http://127.0.0.1:9446/apps/hera/",
                        1360.0,
                        880.0,
                    ),
                    c if c.starts_with("spirit.") => {
                        let sp = c.trim_start_matches("spirit.").trim().to_ascii_lowercase();
                        if !sp.is_empty() && sp.chars().all(|ch| ch.is_ascii_alphanumeric() || ch == '-' || ch == '_') {
                            open_native_app(
                                &mut surfaces,
                                &mut win_to_role,
                                &mut native_app_urls,
                                "app:command-center",
                                "Aither Command Center",
                                &format!("http://127.0.0.1:9446/?spirit={sp}"),
                                1380.0,
                                880.0,
                            );
                            if let Some(s) = surfaces.get("right") {
                                s.dispatch_js("spirit-focus", &json!({ "spirit": sp }));
                            }
                        }
                    }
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
                            false,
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
                            false,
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
                            false,
                        );
                    }
                    "record.region" | "record.start" | "record.screen" | "record.region.audio" => {
                        let default_mode = if cmd == "record.screen" { "screen" } else { "region" };
                        let mode = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("mode").and_then(|x| x.as_str()))
                            })
                            .unwrap_or(default_mode);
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
                    "record.pause" => {
                        let st = workspace_tools::recording_status(&recorder_arc);
                        let rec = st.get("recording").and_then(|x| x.as_bool()).unwrap_or(false);
                        cp_bus.push_event("recording", st.clone());
                        for s in surfaces.values() {
                            s.dispatch_js("recording-state", &st);
                        }
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if rec { "Recording Active" } else { "Not Recording" },
                            "Screen Recorder",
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
                    "input.key.volume_up" | "audio.volume.up" => {
                        let res = win32_ops::adjust_volume(5);
                        if let Some(vol) = res.get("volume").and_then(|x| x.as_i64()) {
                            show_osd(&surfaces, &mut osd_hide_at, &format!("Volume {vol}%"), "Speaker");
                        }
                    }
                    "input.key.volume_down" | "audio.volume.down" => {
                        let res = win32_ops::adjust_volume(-5);
                        if let Some(vol) = res.get("volume").and_then(|x| x.as_i64()) {
                            show_osd(&surfaces, &mut osd_hide_at, &format!("Volume {vol}%"), "Speaker");
                        }
                    }
                    "input.key.volume_mute" | "audio.mute" => {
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
                    "media.playpause" => {
                        let _ = win32_ops::send_input_key("media.playpause");
                        show_osd(&surfaces, &mut osd_hide_at, "Media Play / Pause", "Media Control");
                    }
                    "input.qwerty" => {
                        win32_ops::open_osk();
                        show_osd(&surfaces, &mut osd_hide_at, "On-Screen Keyboard", "Input");
                    }
                    c if c.starts_with("input.key.") => {
                        let key_name = c.trim_start_matches("input.key.");
                        let _ = win32_ops::send_input_key(key_name);
                    }
                    "input.dictate" | "input.dictate-loop" => {
                        let is_loop = cmd == "input.dictate-loop";
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "dictate",
                            "AitherOS Dictate",
                            "/dictate",
                            420.0,
                            260.0,
                            true,
                        );
                        if let Some(s) = surfaces.get("dictate") {
                            s.dispatch_js("dictate-mode", &json!({ "loop": is_loop }));
                        }
                    }
                    "input.dictate-close" => {
                        if let Some(s) = surfaces.get("dictate") {
                            s.window.set_visible(false);
                        }
                    }
                    "voice.talk" | "talk.toggle" | "shell.voice-route" | "voice.route" => {
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("connect"));
                        if let Some(s) = surfaces.get("right") {
                            s.dispatch_js("voice-toggle", &json!({ "cmd": cmd }));
                        }
                    }
                    "chat.open" => {
                        if !right_visible {
                            right_dragged.set(false);
                            let cur_rail_y = rail_y_phys.get();
                            let rail_h_now =
                                (work_bottom_phys.get() - cur_rail_y).max((420.0 * scale).round() as i32);
                            let rx = mon_x_phys + mon_w_phys - right_w_phys;
                            if let Some(r) = surfaces.get("right") {
                                r.window
                                    .set_outer_position(PhysicalPosition::new(rx, cur_rail_y));
                                r.window.set_inner_size(PhysicalSize::new(
                                    right_w_phys.max(1) as u32,
                                    rail_h_now.max(1) as u32,
                                ));
                                #[cfg(windows)]
                                win32_ops::appbar::set_exact_bounds(
                                    r.window.hwnd(),
                                    rx,
                                    cur_rail_y,
                                    right_w_phys,
                                    rail_h_now,
                                );
                            }
                        }
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("connect"));
                        if let Some(a) = arg {
                            if let Some(s) = surfaces.get("right") {
                                s.dispatch_js("chat-context", a);
                            }
                        }
                    }
                    "voice.speak" => {
                        let text = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("text").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("")
                            .trim()
                            .to_string();
                        let voice = arg
                            .and_then(|a| a.get("voice").and_then(|x| x.as_str()))
                            .map(|s| s.to_string());
                        if !text.is_empty() {
                            let bus = cp_bus.clone();
                            let audio_store = latest_voice_audio_arc.clone();
                            let speak_ev = json!({ "speaking": true, "text": &text });
                            if let Some(av) = surfaces.get("avatar") {
                                av.dispatch_js("voice", &speak_ev);
                            }
                            if let Some(fy) = surfaces.get("fairy") {
                                fy.dispatch_js("voice", &speak_ev);
                            }
                            std::thread::spawn(move || {
                                let _ = avatar_stage::synthesize_and_emit_voice(
                                    &text,
                                    voice.as_deref(),
                                    &bus,
                                    &audio_store,
                                );
                            });
                        }
                    }
                    "fairy.announce" => {
                        if let Some(a) = arg {
                            let title = a.get("title").and_then(|x| x.as_str()).unwrap_or("Aither Update").trim();
                            let body_text = a
                                .get("text")
                                .or_else(|| a.get("summary"))
                                .and_then(|x| x.as_str())
                                .unwrap_or(title)
                                .trim();
                            let spirit = a
                                .get("spirit")
                                .or_else(|| a.get("agent"))
                                .and_then(|x| x.as_str())
                                .unwrap_or("aither");
                            let cid = a.get("cardId").or_else(|| a.get("card_id")).and_then(|x| x.as_str()).unwrap_or("");
                            let should_speak = a.get("speak").and_then(|x| x.as_bool()).unwrap_or(true);
                            let voice = a.get("voice").and_then(|x| x.as_str()).map(|s| s.to_string());
                            if !cid.is_empty() {
                                seen_decision_ids.insert(cid.to_string());
                            }
                            show_bubble(
                                &surfaces,
                                &mut last_bubble_payload,
                                right_visible,
                                winstrip_visible,
                                json!({
                                    "cardId": cid,
                                    "title": title,
                                    "text": body_text,
                                    "summary": body_text,
                                    "spirit": spirit,
                                    "agent": spirit,
                                    "facts": a.get("facts").cloned().unwrap_or_else(|| json!([])),
                                    "options": a.get("options").cloned().unwrap_or_else(|| json!([])),
                                    "priority": a.get("priority").or_else(|| a.get("urgency")).cloned().unwrap_or_else(|| json!("high")),
                                    "persistent": true
                                }),
                            );
                            if should_speak {
                                let spoken = a
                                    .get("spokenText")
                                    .and_then(|x| x.as_str())
                                    .map(|s| s.trim().to_string())
                                    .filter(|s| !s.is_empty())
                                    .unwrap_or_else(|| {
                                        let combined = if body_text.is_empty() || body_text.eq_ignore_ascii_case(title) {
                                            format!("David, {title}")
                                        } else {
                                            format!("David, {title}. {body_text}")
                                        };
                                        combined.chars().take(240).collect()
                                    });
                                let bus = cp_bus.clone();
                                let audio_store = latest_voice_audio_arc.clone();
                                std::thread::spawn(move || {
                                    let _ = avatar_stage::synthesize_and_emit_voice(
                                        &spoken,
                                        voice.as_deref(),
                                        &bus,
                                        &audio_store,
                                    );
                                });
                            }
                        }
                    }
                    "read.aloud" => {
                        let explicit = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("text").and_then(|x| x.as_str()))
                            })
                            .map(|s| s.trim().to_string())
                            .filter(|s| !s.is_empty());
                        let text = explicit.unwrap_or_else(|| {
                            if let Some(top) = latest_inbox.first() {
                                let t = top.get("title").and_then(|x| x.as_str()).unwrap_or("Decision Waiting");
                                let s = top.get("summary").and_then(|x| x.as_str()).unwrap_or("");
                                if s.is_empty() { t.to_string() } else { format!("{t}. {s}") }
                            } else {
                                "All clear. Zero decisions waiting.".to_string()
                            }
                        });
                        let bus = cp_bus.clone();
                        let audio_store = latest_voice_audio_arc.clone();
                        std::thread::spawn(move || {
                            let _ = avatar_stage::synthesize_and_emit_voice(
                                &text,
                                None,
                                &bus,
                                &audio_store,
                            );
                        });
                        show_osd(&surfaces, &mut osd_hide_at, "Reading Aloud", "AitherVoice");
                    }
                    "a2ui.prompt" => {
                        let prompt = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("prompt").and_then(|x| x.as_str()))
                                    .or_else(|| a.get("text").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("")
                            .trim()
                            .to_string();
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("connect"));
                        if !prompt.is_empty() {
                            if let Some(s) = surfaces.get("right") {
                                s.dispatch_js("a2ui-prompt", &json!({ "prompt": prompt }));
                            }
                            let p_clone = prompt.clone();
                            std::thread::spawn(move || {
                                let _ = ureq::post(&format!("http://127.0.0.1:{port}/api/ask"))
                                    .timeout(Duration::from_secs(15))
                                    .send_json(json!({ "prompt": p_clone }));
                            });
                            show_osd(&surfaces, &mut osd_hide_at, "A2UI Prompt Sent", "awconnect Sidecar");
                        }
                    }
                    "note.new" => {
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("notes"));
                    }
                    "shell.xr" | "shell.handcam" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:xr",
                        "AWXR Spatial Studio",
                        "http://127.0.0.1:9446/studio?tab=xr",
                        1360.0,
                        860.0,
                    ),
                    "shell.system" | "shell.model-posture" => {
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("system"));
                    }
                    "shell.harness" | "shell.ops" | "shell.c2" | "shell.awsh-sessions" | "shell.awsh-rc" | "shell.swarm" | "shell.fleet-checkin" => {
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("harness"));
                        if let Some(s) = surfaces.get("right") {
                            s.dispatch_js("harness-action", &json!({ "cmd": cmd }));
                        }
                        if cmd == "shell.fleet-checkin" {
                            show_osd(&surfaces, &mut osd_hide_at, "Fleet Sync Triggered", "AitherOS Fleet");
                        }
                    }
                    "inbox.open" => open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("inbox")),
                    "shell.relay" | "app.relay" => {
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("relay"));
                    }
                    "shell.sidecar" => {
                        right_visible = !right_visible;
                        let cur_ry = rail_y_phys.get();
                        work_bottom_phys.set(win32_ops::get_taskbar_top(mon_y_phys, mon_h_phys));
                        let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                        if let Some(s) = surfaces.get("right") {
                            if right_visible && !right_dragged.get() {
                                let rx = mon_x_phys + mon_w_phys - right_w_phys;
                                s.window.set_outer_position(PhysicalPosition::new(rx, cur_ry));
                                s.window.set_inner_size(PhysicalSize::new(
                                    right_w_phys.max(1) as u32,
                                    rail_h_now.max(1) as u32,
                                ));
                                #[cfg(windows)]
                                win32_ops::appbar::set_exact_bounds(
                                    s.window.hwnd(),
                                    rx,
                                    cur_ry,
                                    right_w_phys,
                                    rail_h_now,
                                );
                            }
                            s.set_visible(right_visible);
                            if right_visible {
                                s.window.set_focus();
                                #[cfg(windows)]
                                {
                                    let _ = win32_ops::control_window(&s.window.hwnd().to_string(), "focus");
                                }
                            }
                        }
                        if let Ok(mut st) = state_arc.lock() {
                            st.right_open = right_visible;
                            save_persisted_state(&st);
                            let v = st.to_electron_json();
                            broadcast_state(&surfaces, &v);
                        }
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                    }
                    "shell.sidecar-close" => {
                        right_visible = false;
                        if let Some(s) = surfaces.get("right") {
                            s.set_visible(false);
                        }
                        if let Ok(mut st) = state_arc.lock() {
                            st.right_open = false;
                            save_persisted_state(&st);
                            let v = st.to_electron_json();
                            broadcast_state(&surfaces, &v);
                        }
                        let cur_ry = rail_y_phys.get();
                        let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                    }
                    "shell.autohide-left" => {
                        left_dragged.set(false);
                        let explicit_bool = arg.and_then(|a| a.as_bool());
                        let next = if let Ok(mut st) = state_arc.lock() {
                            st.auto_hide_left = explicit_bool.unwrap_or(!st.auto_hide_left);
                            if st.auto_hide_left {
                                st.left_open = false;
                            } else {
                                st.left_open = true;
                            }
                            save_persisted_state(&st);
                            let v = st.to_electron_json();
                            broadcast_state(&surfaces, &v);
                            st.auto_hide_left
                        } else {
                            true
                        };
                        let cur_ry = rail_y_phys.get();
                        work_bottom_phys.set(win32_ops::get_taskbar_top(mon_y_phys, mon_h_phys));
                        let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                        if next {
                            left_visible = false;
                            if let Some(l) = surfaces.get("left") {
                                l.set_visible(false);
                            }
                        } else {
                            left_visible = true;
                            if let Some(l) = surfaces.get("left") {
                                l.window.set_outer_position(PhysicalPosition::new(mon_x_phys, cur_ry));
                                l.window.set_inner_size(PhysicalSize::new(
                                    left_w_phys.max(1) as u32,
                                    rail_h_now.max(1) as u32,
                                ));
                                #[cfg(windows)]
                                win32_ops::appbar::set_exact_bounds(
                                    l.window.hwnd(),
                                    mon_x_phys,
                                    cur_ry,
                                    left_w_phys,
                                    rail_h_now,
                                );
                                l.set_visible(true);
                            }
                        }
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if next { "Left Rail: Drawable Tab" } else { "Left Rail: Pinned" },
                            if next { "Click or pull left edge tab" } else { "Docked on left edge" },
                        );
                    }
                    "shell.autohide-right" => {
                        right_dragged.set(false);
                        let explicit_bool = arg.and_then(|a| a.as_bool());
                        let next = if let Ok(mut st) = state_arc.lock() {
                            st.auto_hide_right = explicit_bool.unwrap_or(!st.auto_hide_right);
                            if st.auto_hide_right {
                                st.right_open = false;
                            } else {
                                st.right_open = true;
                            }
                            save_persisted_state(&st);
                            let v = st.to_electron_json();
                            broadcast_state(&surfaces, &v);
                            st.auto_hide_right
                        } else {
                            false
                        };
                        let cur_ry = rail_y_phys.get();
                        work_bottom_phys.set(win32_ops::get_taskbar_top(mon_y_phys, mon_h_phys));
                        let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                        let rx = mon_x_phys + mon_w_phys - right_w_phys;
                        if next {
                            right_visible = false;
                            if let Some(r) = surfaces.get("right") {
                                r.window.set_outer_position(PhysicalPosition::new(rx, cur_ry));
                                r.window.set_inner_size(PhysicalSize::new(
                                    right_w_phys.max(1) as u32,
                                    rail_h_now.max(1) as u32,
                                ));
                                #[cfg(windows)]
                                win32_ops::appbar::set_exact_bounds(
                                    r.window.hwnd(),
                                    rx,
                                    cur_ry,
                                    right_w_phys,
                                    rail_h_now,
                                );
                                r.set_visible(false);
                            }
                        } else {
                            right_visible = true;
                            if let Some(r) = surfaces.get("right") {
                                r.window.set_outer_position(PhysicalPosition::new(rx, cur_ry));
                                r.window.set_inner_size(PhysicalSize::new(
                                    right_w_phys.max(1) as u32,
                                    rail_h_now.max(1) as u32,
                                ));
                                #[cfg(windows)]
                                win32_ops::appbar::set_exact_bounds(
                                    r.window.hwnd(),
                                    rx,
                                    cur_ry,
                                    right_w_phys,
                                    rail_h_now,
                                );
                                r.set_visible(true);
                            }
                        }
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if next { "awcopilot: Drawable Tab" } else { "awcopilot: Pinned" },
                            if next { "Click or pull right edge tab" } else { "Docked on right edge" },
                        );
                    }
                    "shell.minimize-left" => {
                        left_visible = false;
                        if let Some(l) = surfaces.get("left") {
                            l.set_visible(false);
                        }
                        if let Ok(mut st) = state_arc.lock() {
                            st.left_open = false;
                            save_persisted_state(&st);
                            let v = st.to_electron_json();
                            broadcast_state(&surfaces, &v);
                        }
                        let cur_ry = rail_y_phys.get();
                        let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                    }
                    "shell.left-overlay" => {
                        left_dragged.set(false);
                        let cur_rail_y = rail_y_phys.get();
                        work_bottom_phys.set(win32_ops::get_taskbar_top(mon_y_phys, mon_h_phys));
                        let rail_h_now =
                            (work_bottom_phys.get() - cur_rail_y).max((420.0 * scale).round() as i32);
                        if let Some(l) = surfaces.get("left") {
                            l.window
                                .set_outer_position(PhysicalPosition::new(mon_x_phys, cur_rail_y));
                            l.window.set_inner_size(PhysicalSize::new(
                                left_w_phys.max(1) as u32,
                                rail_h_now.max(1) as u32,
                            ));
                            #[cfg(windows)]
                            win32_ops::appbar::set_exact_bounds(
                                l.window.hwnd(),
                                mon_x_phys,
                                cur_rail_y,
                                left_w_phys,
                                rail_h_now,
                            );
                        }
                        let next = if let Ok(mut st) = state_arc.lock() {
                            st.left_overlay = !st.left_overlay;
                            save_persisted_state(&st);
                            let v = st.to_electron_json();
                            broadcast_state(&surfaces, &v);
                            st.left_overlay
                        } else {
                            false
                        };
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_rail_y, rail_h_now, left_w_phys, right_w_phys, true);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if next { "Left Rail: Overlay" } else { "Left Rail: Push" },
                            "AitherOS Layout",
                        );
                    }
                    "avatar.drawer.toggle" | "avatar.drawer.detach" | "avatar.drawer.attach" => {
                        let docked = match cmd {
                            "avatar.drawer.detach" => false,
                            "avatar.drawer.attach" => true,
                            _ => !avatar_fairy.avatar_docked,
                        };
                        ui_avatar_fairy::apply_avatar_dock_state(
                            &surfaces,
                            &state_arc,
                            &mut avatar_fairy,
                            docked,
                            scale,
                            mon_x_phys,
                        );
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if docked { "Aither & Fairy Docked" } else { "Aither & Fairy Detached" },
                            if docked { "Inside Left Rail" } else { "Floating on Desktop" },
                        );
                    }
                    "shell.hotbar" => {
                        hotbar_visible = !hotbar_visible;
                        reposition_hotbar_surface(
                            &surfaces,
                            left_visible,
                            right_visible,
                            left_dragged.get(),
                            right_dragged.get(),
                            mon_x_phys,
                            mon_w_phys,
                            work_bottom_phys.get(),
                            scale,
                            left_w_phys,
                            right_w_phys,
                        );
                        if let Some(hb) = surfaces.get("hotbar") {
                            hb.set_visible(hotbar_visible);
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
                        let cur_ry = rail_y_phys.get();
                        let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                    }
                    "winstrip.compact" => {
                        let compact = arg.and_then(|a| a.as_bool()).unwrap_or(false);
                        if let Some(ws) = surfaces.get("winstrip") {
                            let target_h = if compact {
                                (24.0 * scale).round() as i32
                            } else {
                                winstrip_h_phys
                            };
                            ws.window.set_inner_size(PhysicalSize::new(
                                mon_w_phys.max(1) as u32,
                                target_h.max(1) as u32,
                            ));
                            ws.dispatch_js("winstrip-compact", &json!({ "compact": compact }));
                        }
                    }
                    "window.active.minimize" | "window.active.maximize" | "window.active.close" => {
                        let act = cmd.trim_start_matches("window.active.");
                        let explicit_hwnd = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("hwnd").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("")
                            .trim()
                            .to_string();
                        let hwnd = if !explicit_hwnd.is_empty() {
                            explicit_hwnd
                        } else {
                            let wins = win32_ops::list_open_windows();
                            wins.as_array()
                                .and_then(|arr| {
                                    arr.iter()
                                        .find(|w| w.get("active").and_then(|x| x.as_bool()).unwrap_or(false))
                                        .or_else(|| arr.first())
                                })
                                .and_then(|w| w.get("hwnd").and_then(|x| x.as_str()))
                                .unwrap_or("")
                                .to_string()
                        };
                        if !hwnd.is_empty() {
                            let _ = win32_ops::control_window(&hwnd, act);
                        }
                    }
                    "shell.zen" => apply_layout_mode(&surfaces, &mut avatar_fairy, &mut osd_hide_at, "zen", &mut left_visible, &mut right_visible, &mut hotbar_visible, &mut winstrip_visible, &rail_y_phys),
                    "shell.command" => apply_layout_mode(&surfaces, &mut avatar_fairy, &mut osd_hide_at, "command", &mut left_visible, &mut right_visible, &mut hotbar_visible, &mut winstrip_visible, &rail_y_phys),
                    "shell.standard" | "shell.off" => apply_layout_mode(&surfaces, &mut avatar_fairy, &mut osd_hide_at, "standard", &mut left_visible, &mut right_visible, &mut hotbar_visible, &mut winstrip_visible, &rail_y_phys),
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
                    "shell.layout-toggle" | "shell.toggle" => {
                        let cur_zen = state_arc
                            .lock()
                            .map(|s| s.layout_mode.eq_ignore_ascii_case("zen"))
                            .unwrap_or(true);
                        apply_layout_mode(
                            &surfaces,
                            &mut avatar_fairy,
                            &mut osd_hide_at,
                            if cur_zen { "command" } else { "zen" },
                            &mut left_visible,
                            &mut right_visible,
                            &mut hotbar_visible,
                            &mut winstrip_visible,
                            &rail_y_phys,
                        );
                    }
                    "shell.mouse-cycle" => cycle_mouse_mode(&surfaces, &mut osd_hide_at),
                    "app.calendar" => set_calendar_open(&surfaces, !calendar_open, &mut calendar_open, &mut calendar_opened_at),
                    "calendar.close" => set_calendar_open(&surfaces, false, &mut calendar_open, &mut calendar_opened_at),
                    "app.calendar.web" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:calendar",
                        "AitherOS Calendar",
                        "http://127.0.0.1:9446/calendar",
                        1280.0,
                        840.0,
                    ),
                    "bubble.open" | "bubble.toggle" => {
                        let req_card = arg
                            .and_then(|a| {
                                a.get("card")
                                    .or_else(|| a.get("cardId"))
                                    .or_else(|| a.get("card_id"))
                                    .or_else(|| a.get("id"))
                                    .and_then(|x| x.as_str())
                                    .or_else(|| a.as_str())
                            })
                            .map(str::trim)
                            .unwrap_or("");
                        let force_open = arg
                            .and_then(|a| a.get("force").and_then(|x| x.as_bool()))
                            .unwrap_or(false)
                            || !req_card.is_empty();
                        let currently_vis = surfaces
                            .get("bubble")
                            .map(|b| b.window.is_visible())
                            .unwrap_or(false);
                        if cmd == "bubble.toggle" && currently_vis && !force_open {
                            if let Some(b) = surfaces.get("bubble") {
                                b.set_visible(false);
                            }
                        } else {
                            if force_open {
                                bubble_snoozed_until = None;
                            }
                            if !req_card.is_empty()
                                && !latest_inbox
                                    .iter()
                                    .any(|c| c.get("id").and_then(|x| x.as_str()) == Some(req_card))
                            {
                                latest_inbox = fetch_waiting_inbox(owns_47931, &decisions_ui);
                            } else if latest_inbox.is_empty() {
                                latest_inbox = fetch_waiting_inbox(owns_47931, &decisions_ui);
                            }
                            let selected_card = if !req_card.is_empty() {
                                latest_inbox
                                    .iter()
                                    .find(|c| c.get("id").and_then(|x| x.as_str()) == Some(req_card))
                                    .or_else(|| latest_inbox.first())
                            } else {
                                latest_inbox.first()
                            };
                            let payload = if let Some(card) = selected_card {
                                let cid = card.get("id").and_then(|x| x.as_str()).unwrap_or("");
                                if !cid.is_empty() {
                                    seen_decision_ids.insert(cid.to_string());
                                }
                                let title = card.get("title").and_then(|x| x.as_str()).unwrap_or("Decision Waiting");
                                let summary = card.get("summary").and_then(|x| x.as_str()).unwrap_or(title);
                                json!({
                                    "cardId": cid,
                                    "title": title,
                                    "text": if summary.trim().is_empty() { title } else { summary },
                                    "summary": summary,
                                    "agent": card.get("agent").and_then(|x| x.as_str()).unwrap_or("aither"),
                                    "source": card.get("source").and_then(|x| x.as_str()).unwrap_or("awdesk"),
                                    "priority": if card.get("urgent").and_then(|x| x.as_bool()).unwrap_or(false) { "high" } else { "normal" },
                                    "facts": card.get("facts").cloned().unwrap_or_else(|| json!([])),
                                    "options": card.get("options").cloned().unwrap_or_else(|| json!([])),
                                    "persistent": true
                                })
                            } else if let Some(prev) = last_bubble_payload.clone() {
                                prev
                            } else {
                                json!({
                                    "title": "Aither Action Desk",
                                    "text": "All clear — zero decisions waiting. Type below to ask Aither, steer an active run, or run Fix with Aither.",
                                    "agent": "aither",
                                    "source": "awdesk",
                                    "persistent": true
                                })
                            };
                            show_bubble(
                                &surfaces,
                                &mut last_bubble_payload,
                                right_visible,
                                winstrip_visible,
                                payload,
                            );
                            if let Some(b) = surfaces.get("bubble") {
                                b.window.set_focus();
                            }
                        }
                    }
                    "bubble.close" | "bubble.dismiss" => {
                        if let Some(b) = surfaces.get("bubble") {
                            b.set_visible(false);
                        }
                    }
                    "bubble.resize" => {
                        let req_w = arg
                            .and_then(|a| a.get("width").and_then(|x| x.as_f64()))
                            .unwrap_or(460.0);
                        let req_h = arg
                            .and_then(|a| a.get("height").and_then(|x| x.as_f64()))
                            .unwrap_or(360.0);
                        resize_bubble(&surfaces, right_visible, winstrip_visible, req_w, req_h);
                    }
                    "bubble.snooze" => {
                        let mins = arg
                            .and_then(|a| a.get("minutes").and_then(|x| x.as_u64()))
                            .unwrap_or(15)
                            .clamp(1, 120);
                        bubble_snoozed_until = Some(Instant::now() + Duration::from_secs(mins * 60));
                        if let Some(b) = surfaces.get("bubble") {
                            b.window.set_visible(false);
                        }
                        show_osd(&surfaces, &mut osd_hide_at, &format!("Bubble Snoozed {mins}m"), "Decision Queue");
                    }
                    "gargbot.hide" | "homeos.hide" | "tenant.hide" | "uprizeos.hide" => {
                        if let Some(t) = surfaces.get("tenant") {
                            t.window.set_visible(false);
                        }
                        set_ui_tier(&surfaces, &mut osd_hide_at, "aitheros");
                    }
                    "tenant.show" => {
                        let (house, ui_shell) = state_arc
                            .lock()
                            .map(|s| (s.house.clone(), s.ui_shell.clone()))
                            .unwrap_or_else(|_| ("Aitherium".to_string(), "aitheros".to_string()));
                        let path = if house.eq_ignore_ascii_case("garg") || house.eq_ignore_ascii_case("gargbot") {
                            "/gargbot-shell.html"
                        } else if ui_shell.eq_ignore_ascii_case("hearth") {
                            "/homeos-shell.html"
                        } else if ui_shell.eq_ignore_ascii_case("uprizeos") {
                            "/uprizeos-shell.html"
                        } else {
                            "/tenant-shell.html"
                        };
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "tenant",
                            "AitherOS Tenant Shell",
                            path,
                            1120.0,
                            760.0,
                            false,
                        );
                    }
                    "app.launch" => {
                        if let Some(tgt) = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("target").and_then(|x| x.as_str()))
                            })
                        {
                            if is_safe_launch_target(tgt) {
                                win32_ops::open_url(tgt);
                            }
                        }
                    }
                    "shell.user-hub" | "app.profile" | "app.aitherone" | "console.open" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:aitherone",
                        "AitherOne",
                        "http://127.0.0.1:8224/",
                        1440.0,
                        920.0,
                    ),
                    "settings.open" | "app.cmdctr" | "mission-control" | "app.awsettings" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "mission-control",
                            "AitherOS Mission Control",
                            "/mission-control",
                            1540.0,
                            960.0,
                            false,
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
                            false,
                        );
                    }
                    c if c.starts_with("launcher.open:") => {
                        let key = c.trim_start_matches("launcher.open:").trim();
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "launcher",
                            "AitherOS App Launcher",
                            "/launcher",
                            760.0,
                            600.0,
                            false,
                        );
                        if let Some(s) = surfaces.get("launcher") {
                            s.dispatch_js("launcher:filter", &json!({ "query": key }));
                            let k_json = serde_json::to_string(key).unwrap_or_else(|_| "\"\"".to_string());
                            let _ = s.webview.evaluate_script(&format!(
                                "var inp=document.querySelector('input');if(inp){{inp.value={k_json};inp.dispatchEvent(new Event('input',{{bubbles:true}}));}}"
                            ));
                        }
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
                    "expedition.close" => {
                        if let Some(s) = surfaces.get("expedition") {
                            s.window.set_visible(false);
                        }
                    }
                    "stratagem.close" => {
                        if let Some(s) = surfaces.get("stratagem") {
                            s.window.set_visible(false);
                        }
                    }
                    "mesh.open" | "mesh" | "app.mesh" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "mesh",
                            "AitherMesh Status",
                            "/mesh",
                            960.0,
                            680.0,
                            false,
                        );
                    }
                    "beadspace" | "app.beadspace" | "app.aither-beadspace" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "beadspace",
                            "Aither BeadSpace",
                            "/beadspace",
                            1240.0,
                            820.0,
                            false,
                        );
                    }
                    c if c.starts_with("fusion.preset:") => {
                        let preset = c.trim_start_matches("fusion.preset:").trim().to_string();
                        if let Some(s) = surfaces.get("right") {
                            s.dispatch_js("fusion-preset", &json!({ "preset": &preset }));
                        }
                        let p_clone = preset.clone();
                        std::thread::spawn(move || {
                            let _ = ureq::post("http://127.0.0.1:8150/policy")
                                .timeout(Duration::from_secs(3))
                                .send_json(json!({ "preset": p_clone }));
                        });
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            &format!("Fusion Preset: {}", preset.to_uppercase()),
                            "AitherRouter",
                        );
                    }
                    "aw.quiet.status"
                    | "aw.quiet.scream"
                    | "aw.quiet.sleep"
                    | "aw.quiet.wake"
                    | "aw.predict"
                    | "aw.recover.list"
                    | "aw.relay"
                    | "aw.repl"
                    | "aw.settings.sync"
                    | "aw.share.status" => {
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("harness"));
                        if let Some(s) = surfaces.get("right") {
                            s.dispatch_js("aw-verb", &json!({ "verb": cmd, "arg": arg }));
                        }
                        let verb = cmd.to_string();
                        std::thread::spawn(move || {
                            let _ = ureq::post(&format!("http://127.0.0.1:{port}/api/mc/exec"))
                                .timeout(Duration::from_secs(5))
                                .send_json(json!({ "cmd": verb }));
                        });
                        show_osd(&surfaces, &mut osd_hide_at, cmd, "Aither Stack");
                    }
                    "rolodex.launch" => {
                        let inner_cmd = arg
                            .and_then(|a| {
                                a.get("cmd")
                                    .or_else(|| a.get("command"))
                                    .and_then(|x| x.as_str())
                            })
                            .map(|s| s.trim().to_string())
                            .filter(|s| !s.is_empty() && s != "rolodex.launch");
                        let url_tgt = arg
                            .and_then(|a| {
                                a.get("url")
                                    .or_else(|| a.get("target"))
                                    .and_then(|x| x.as_str())
                            })
                            .map(|s| s.trim().to_string())
                            .filter(|s| {
                                let low = s.to_ascii_lowercase();
                                (low.starts_with("http://")
                                    || low.starts_with("https://")
                                    || low.starts_with("aither://"))
                                    && is_safe_launch_target(s)
                            });
                        let file_tgt = arg
                            .and_then(|a| {
                                a.get("path")
                                    .or_else(|| a.get("exe"))
                                    .or_else(|| a.get("target"))
                                    .and_then(|x| x.as_str())
                            })
                            .map(|s| s.trim().to_string())
                            .filter(|s| !s.is_empty() && is_safe_launch_target(s));
                        if let Some(ic) = inner_cmd {
                            dispatch_queue.push((ic, arg.cloned()));
                        } else if let Some(u) = url_tgt {
                            open_browser(&mut native_browser, &u, "human", left_visible);
                        } else if let Some(ft) = file_tgt {
                            win32_ops::open_url(&ft);
                        } else {
                            open_panel(
                                &mut surfaces,
                                &mut win_to_role,
                                "launcher",
                                "AitherOS App Launcher",
                                "/launcher",
                                760.0,
                                600.0,
                                false,
                            );
                        }
                    }
                    "desk.overlays.clear" => {
                        set_radial_open(&surfaces, &mut avatar_fairy, false, 0);
                        set_command_center_open(
                            &surfaces,
                            false,
                            &mut command_center_open,
                            &mut command_center_opened_at,
                        );
                        set_workspace_menu_open(&surfaces, false, &mut workspace_menu_open, &mut workspace_menu_opened_at);
                        set_calendar_open(&surfaces, false, &mut calendar_open, &mut calendar_opened_at);
                        hotbar_visible = false;
                        winstrip_visible = false;
                        for role in [
                            "bubble",
                            "osd",
                            "hotbar",
                            "winstrip",
                            "capture-studio",
                            "stratagem",
                            "dictate",
                        ] {
                            if let Some(s) = surfaces.get(role) {
                                s.window.set_visible(false);
                            }
                        }
                        let cur_ry = rail_y_phys.get();
                        let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                        show_osd(&surfaces, &mut osd_hide_at, "Overlays Cleared", "Desktop");
                    }
                    "desktop.overlay.toggle" => {
                        hotbar_visible = !hotbar_visible;
                        if let Some(hb) = surfaces.get("hotbar") {
                            hb.set_visible(hotbar_visible);
                            if hotbar_visible {
                                hb.dispatch_js("windows-changed", &win32_ops::list_open_windows());
                            }
                        }
                        let cur_ry = rail_y_phys.get();
                        let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            if hotbar_visible { "Overlay: ON" } else { "Overlay: OFF" },
                            "Desktop",
                        );
                    }
                    "ink.toggle" => {
                        let vis = surfaces
                            .get("capture-studio")
                            .map(|s| s.window.is_visible())
                            .unwrap_or(false);
                        if vis {
                            if let Some(s) = surfaces.get("capture-studio") {
                                s.window.set_visible(false);
                            }
                        } else {
                            open_panel(
                                &mut surfaces,
                                &mut win_to_role,
                                "capture-studio",
                                "AitherOS Capture Markup Studio",
                                "/capture-studio",
                                1040.0,
                                720.0,
                                false,
                            );
                        }
                    }
                    "stage.open" => open_native_app(
                        &mut surfaces,
                        &mut win_to_role,
                        &mut native_app_urls,
                        "app:dark-matters",
                        "Dark Matters · The Lattice Realm",
                        "http://127.0.0.1:9446/apps/dark-matters/",
                        1400.0,
                        900.0,
                    ),
                    "rooms.toggle" | "osapp.spaces" => {
                        set_workspace_menu_open(
                            &surfaces,
                            !workspace_menu_open,
                            &mut workspace_menu_open,
                            &mut workspace_menu_opened_at,
                        );
                    }
                    "brain.compact" | "brain.prune_stale" | "brain.warm_kv" => {
                        let verb = cmd.to_string();
                        if let Some(s) = surfaces.get("right") {
                            s.dispatch_js("aw-verb", &json!({ "verb": &verb, "arg": arg }));
                        }
                        let v_clone = verb.clone();
                        std::thread::spawn(move || {
                            let _ = ureq::post(&format!("http://127.0.0.1:{port}/api/mc/exec"))
                                .timeout(Duration::from_secs(5))
                                .send_json(json!({ "cmd": v_clone }));
                        });
                        let label = match cmd {
                            "brain.compact" => "Brain Compact",
                            "brain.prune_stale" => "Brain Prune Stale",
                            _ => "Brain Warm KV",
                        };
                        show_osd(&surfaces, &mut osd_hide_at, label, "AitherMemory");
                    }
                    "agent.do" => {
                        let prompt = arg
                            .and_then(|a| {
                                a.as_str()
                                    .or_else(|| a.get("prompt").and_then(|x| x.as_str()))
                                    .or_else(|| a.get("text").and_then(|x| x.as_str()))
                            })
                            .unwrap_or("")
                            .trim()
                            .to_string();
                        if prompt.is_empty() {
                            set_radial_open(&surfaces, &mut avatar_fairy, false, 0);
                            set_command_center_open(
                                &surfaces,
                                true,
                                &mut command_center_open,
                                &mut command_center_opened_at,
                            );
                        } else {
                            open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("connect"));
                            if let Some(s) = surfaces.get("right") {
                                s.dispatch_js("a2ui-prompt", &json!({ "prompt": &prompt }));
                            }
                            std::thread::spawn(move || {
                                let _ = ureq::post(&format!("http://127.0.0.1:{port}/api/ask"))
                                    .timeout(Duration::from_secs(15))
                                    .send_json(json!({ "prompt": prompt }));
                            });
                        }
                    }
                    "orb.ask-screen" => {
                        open_panel(
                            &mut surfaces,
                            &mut win_to_role,
                            "capture-studio",
                            "AitherOS Capture Markup Studio",
                            "/capture-studio",
                            1040.0,
                            720.0,
                            false,
                        );
                        open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("connect"));
                        if let Some(s) = surfaces.get("right") {
                            s.dispatch_js("chat-context", &json!({ "mode": "ask-screen" }));
                        }
                        show_osd(&surfaces, &mut osd_hide_at, "Ask About Screen", "Capture & Vision");
                    }
                    "power.menu" => {
                        set_radial_open(&surfaces, &mut avatar_fairy, false, 0);
                        set_command_center_open(
                            &surfaces,
                            true,
                            &mut command_center_open,
                            &mut command_center_opened_at,
                        );
                        if let Some(cc) = surfaces.get("command-center") {
                            cc.dispatch_js("command-center:seed", &json!({ "query": "power" }));
                        }
                        show_osd(
                            &surfaces,
                            &mut osd_hide_at,
                            "Power Menu",
                            "Lock · Sleep · Hibernate · Stay Awake",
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
                            open_browser(&mut native_browser, other, "human", left_visible);
                        } else if let Some(u) = arg.and_then(|a| a.as_str()) {
                            if u.starts_with("http://") || u.starts_with("https://") {
                                open_browser(&mut native_browser, u, "human", left_visible);
                            }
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
                        "right" => {
                            right_visible = false;
                            if let Ok(mut st) = state_arc.lock() {
                                st.right_open = false;
                                save_persisted_state(&st);
                                let v = st.to_electron_json();
                                broadcast_state(&surfaces, &v);
                            }
                            let cur_ry = rail_y_phys.get();
                            let rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                            sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rh, left_w_phys, right_w_phys, true);
                        }
                        "left" => {
                            left_visible = false;
                            let cur_ry = rail_y_phys.get();
                            let rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                            sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rh, left_w_phys, right_w_phys, true);
                        }
                        "workspace-menu" => workspace_menu_open = false,
                        "calendar" => calendar_open = false,
                        "command-center" => {
                            command_center_open = false;
                            command_center_opened_at = None;
                        }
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
                if win_to_role.get(&window_id).map(|r| r.as_str()) == Some("right") {
                    let min_w = (360.0 * scale).round() as i32;
                    let max_w = (580.0 * scale).round() as i32;
                    let clamped_w = (new_size.width as i32).clamp(min_w, max_w);
                    if clamped_w != right_w_phys && clamped_w >= min_w {
                        right_w_phys = clamped_w;
                        if !right_dragged.get() {
                            if let Some(r) = surfaces.get("right") {
                                let cur_ry = rail_y_phys.get();
                                let rail_h_now = (work_bottom_phys.get() - cur_ry)
                                    .max((420.0 * scale).round() as i32);
                                let rx = mon_x_phys + mon_w_phys - right_w_phys;
                                r.window.set_outer_position(PhysicalPosition::new(rx, cur_ry));
                                #[cfg(windows)]
                                win32_ops::appbar::set_exact_bounds(
                                    r.window.hwnd(),
                                    rx,
                                    cur_ry,
                                    right_w_phys,
                                    rail_h_now,
                                );
                                sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                            }
                        }
                    }
                }
            }
            Event::WindowEvent {
                window_id,
                event: WindowEvent::Moved(_),
                ..
            } => {
                // Windows' SPI_SETWORKAREA clamp shifts borderless AppBar windows into the
                // shrunk work area immediately after ABM_SETPOS; snap topbar, winstrip, and
                // hotbar right back into their reserved edge strips so zero gap or overlap forms.
                if let Some(ws) = surfaces.get("winstrip") {
                    if ws.window.id() == window_id && ws.window.is_visible() {
                        let expected_ws_y = rail_y_phys.get();
                        let vis_left = if left_visible && !left_dragged.get() {
                            mon_x_phys + left_w_phys
                        } else {
                            mon_x_phys
                        };
                        let vis_right = if right_visible && !right_dragged.get() {
                            mon_x_phys + mon_w_phys - right_w_phys
                        } else {
                            mon_x_phys + mon_w_phys
                        };
                        let ws_w = (vis_right - vis_left).max((480.0 * scale).round() as i32);
                        let drifted = ws
                            .window
                            .outer_position()
                            .map(|p| p.y != expected_ws_y || p.x != vis_left)
                            .unwrap_or(false);
                        if drifted {
                            ws.window.set_outer_position(PhysicalPosition::new(vis_left, expected_ws_y));
                            #[cfg(windows)]
                            win32_ops::appbar::set_exact_bounds(
                                ws.window.hwnd(),
                                vis_left,
                                expected_ws_y,
                                ws_w,
                                winstrip_h_phys,
                            );
                        }
                    }
                }
                if let Some(hb) = surfaces.get("hotbar") {
                    if hb.window.id() == window_id && hb.window.is_visible() {
                        let dip = |v: f64| -> i32 { (v * scale).round() as i32 };
                        let hotbar_h = dip(HOTBAR_HEIGHT_DIP);
                        let vis_left = if left_visible && !left_dragged.get() {
                            mon_x_phys + left_w_phys
                        } else {
                            mon_x_phys
                        };
                        let vis_right = if right_visible && !right_dragged.get() {
                            mon_x_phys + mon_w_phys - right_w_phys
                        } else {
                            mon_x_phys + mon_w_phys
                        };
                        let hb_avail_w = (vis_right - vis_left - dip(12.0)).max(dip(560.0));
                        let hb_w = hb_avail_w.min(dip(1940.0));
                        let hb_x = vis_left + ((vis_right - vis_left) - hb_w) / 2;
                        let hb_y = work_bottom_phys.get() - hotbar_h - dip(4.0);
                        let drifted = hb
                            .window
                            .outer_position()
                            .map(|p| (p.y - hb_y).abs() > 2 || (p.x - hb_x).abs() > 2)
                            .unwrap_or(false);
                        if drifted {
                            hb.window.set_outer_position(PhysicalPosition::new(hb_x, hb_y));
                            #[cfg(windows)]
                            win32_ops::appbar::set_exact_bounds(
                                hb.window.hwnd(),
                                hb_x,
                                hb_y,
                                hb_w,
                                hotbar_h,
                            );
                        }
                    }
                }
                if let Some(tb) = surfaces.get("topbar") {
                    if tb.window.id() == window_id && tb.window.is_visible() {
                        let drifted = tb
                            .window
                            .outer_position()
                            .map(|p| p.y != mon_y_phys || p.x != mon_x_phys)
                            .unwrap_or(false);
                        if drifted {
                            tb.window
                                .set_outer_position(PhysicalPosition::new(mon_x_phys, mon_y_phys));
                            #[cfg(windows)]
                            win32_ops::appbar::set_exact_bounds(
                                tb.window.hwnd(),
                                mon_x_phys,
                                mon_y_phys,
                                mon_w_phys,
                                top_h_phys,
                            );
                            let expected_rail_y = mon_y_phys + top_h_phys;
                            rail_y_phys.set(expected_rail_y);
                            let rail_h_now = (work_bottom_phys.get() - expected_rail_y)
                                .max((420.0 * scale).round() as i32);
                            if !left_dragged.get() {
                                if let Some(l) = surfaces.get("left") {
                                    l.window.set_outer_position(PhysicalPosition::new(
                                        mon_x_phys,
                                        expected_rail_y,
                                    ));
                                    #[cfg(windows)]
                                    win32_ops::appbar::set_exact_bounds(
                                        l.window.hwnd(),
                                        mon_x_phys,
                                        expected_rail_y,
                                        left_w_phys,
                                        rail_h_now,
                                    );
                                }
                            }
                            if !right_dragged.get() {
                                if let Some(r) = surfaces.get("right") {
                                    let rx = mon_x_phys + mon_w_phys - right_w_phys;
                                    r.window
                                        .set_outer_position(PhysicalPosition::new(rx, expected_rail_y));
                                    #[cfg(windows)]
                                    win32_ops::appbar::set_exact_bounds(
                                        r.window.hwnd(),
                                        rx,
                                        expected_rail_y,
                                        right_w_phys,
                                        rail_h_now,
                                    );
                                }
                            }
                        }
                    }
                }
            }
            Event::WindowEvent {
                window_id,
                event: WindowEvent::ScaleFactorChanged { scale_factor, .. },
                ..
            } => {
                if let Some(ref mut nb) = native_browser {
                    if nb.window.id() == window_id {
                        nb.handle_scale_factor_changed(scale_factor);
                        return;
                    }
                }
                scale = scale_factor.max(1.0);
                if let Some((mx, my, mw, mh)) = elwt.primary_monitor().map(|m| {
                    let p = m.position();
                    let s = m.size();
                    (p.x, p.y, s.width as i32, s.height as i32)
                }) {
                    mon_x_phys = mx;
                    mon_y_phys = my;
                    mon_w_phys = mw;
                    mon_h_phys = mh;
                }
                let (wax, way, waw, _wah) =
                    win32_ops::get_work_area(mon_x_phys, mon_y_phys, mon_w_phys, mon_h_phys);
                wa_x_phys = wax;
                wa_w_phys = waw;
                work_bottom_phys.set(win32_ops::get_taskbar_top(mon_y_phys, mon_h_phys));
                top_h_phys = (TOPBAR_HEIGHT_DIP * scale).round() as i32;
                winstrip_h_phys = (WINSTRIP_HEIGHT_DIP * scale).round() as i32;
                left_w_phys = (LEFT_WIDTH_DIP * scale).round() as i32;
                right_w_phys = (RIGHT_WIDTH_DIP * scale).round() as i32;
                let _hotbar_h_phys = (HOTBAR_HEIGHT_DIP * scale).round() as i32;
                let top_vis = surfaces
                    .get("topbar")
                    .map(|s| s.window.is_visible())
                    .unwrap_or(true);
                let cur_rail_y = if top_vis {
                    mon_y_phys + top_h_phys
                } else {
                    way
                };
                rail_y_phys.set(cur_rail_y);
                let rail_h_phys = (work_bottom_phys.get() - cur_rail_y).max((420.0 * scale).round() as i32);

                let set_rect = |role: &str, x: i32, y: i32, w: i32, h: i32| {
                    if let Some(s) = surfaces.get(role) {
                        s.window.set_outer_position(PhysicalPosition::new(x, y));
                        s.window
                            .set_inner_size(PhysicalSize::new(w.max(1) as u32, h.max(1) as u32));
                        let _ = s.webview.zoom(base_webview_zoom());
                    }
                };
                set_rect("topbar", mon_x_phys, mon_y_phys, mon_w_phys, top_h_phys);
                #[cfg(windows)]
                if let Some(top) = surfaces.get("topbar") {
                    if top.window.is_visible() {
                        if owns_47931 {
                            win32_ops::appbar::reserve_edge(
                                top.window.hwnd(),
                                "top",
                                mon_x_phys,
                                mon_y_phys,
                                mon_x_phys + mon_w_phys,
                                mon_y_phys + top_h_phys,
                            );
                        }
                        win32_ops::appbar::set_exact_bounds(
                            top.window.hwnd(),
                            mon_x_phys,
                            mon_y_phys,
                            mon_w_phys,
                            top_h_phys,
                        );
                    }
                }
                if !left_dragged.get() {
                    set_rect("left", mon_x_phys, cur_rail_y, left_w_phys, rail_h_phys);
                } else if let Some(l) = surfaces.get("left") {
                    let _ = l.webview.zoom(base_webview_zoom());
                }
                if !right_dragged.get() {
                    set_rect(
                        "right",
                        mon_x_phys + mon_w_phys - right_w_phys,
                        cur_rail_y,
                        right_w_phys,
                        rail_h_phys,
                    );
                } else if let Some(r) = surfaces.get("right") {
                    let _ = r.webview.zoom(base_webview_zoom());
                }
                let wm_w = (320.0 * scale).round() as i32;
                let wm_h = (500.0 * scale).round() as i32;
                set_rect(
                    "workspace-menu",
                    mon_x_phys + (6.0 * scale).round() as i32,
                    mon_y_phys + top_h_phys + (4.0 * scale).round() as i32,
                    wm_w,
                    wm_h,
                );
                let cal_w = (316.0 * scale).round() as i32;
                let cal_h = (346.0 * scale).round() as i32;
                set_rect(
                    "calendar",
                    mon_x_phys + (mon_w_phys - cal_w) / 2,
                    mon_y_phys + top_h_phys + (6.0 * scale).round() as i32,
                    cal_w,
                    cal_h,
                );
                let bub_w = (440.0 * scale).round() as i32;
                let bub_h = (320.0 * scale).round() as i32;
                set_rect(
                    "bubble",
                    mon_x_phys + mon_w_phys - bub_w - (18.0 * scale).round() as i32,
                    mon_y_phys + top_h_phys + (14.0 * scale).round() as i32,
                    bub_w,
                    bub_h,
                );
                let osd_w = (360.0 * scale).round() as i32;
                let osd_h = (76.0 * scale).round() as i32;
                set_rect(
                    "osd",
                    mon_x_phys + (mon_w_phys - osd_w) / 2,
                    work_bottom_phys.get() - osd_h - (26.0 * scale).round() as i32,
                    osd_w,
                    osd_h,
                );
                reposition_hotbar_surface(
                    &surfaces,
                    left_visible,
                    right_visible,
                    left_dragged.get(),
                    right_dragged.get(),
                    mon_x_phys,
                    mon_w_phys,
                    work_bottom_phys.get(),
                    scale,
                    left_w_phys,
                    right_w_phys,
                );
                set_rect(
                    "winstrip",
                    mon_x_phys,
                    cur_rail_y,
                    mon_w_phys,
                    winstrip_h_phys,
                );
                let cc_w = (680.0 * scale).round() as i32;
                let cc_h = (480.0 * scale).round() as i32;
                set_rect(
                    "command-center",
                    mon_x_phys + (mon_w_phys - cc_w) / 2,
                    mon_y_phys + ((mon_h_phys - cc_h) / 2).max(top_h_phys + (24.0 * scale).round() as i32),
                    cc_w,
                    cc_h,
                );
                ui_avatar_fairy::reflow_avatar_and_fairy(
                    &surfaces,
                    &mut avatar_fairy,
                    mon_x_phys,
                    mon_y_phys,
                    mon_w_phys,
                    mon_h_phys,
                    work_bottom_phys.get(),
                    top_h_phys,
                    scale,
                );
                let zoom = base_webview_zoom();
                for (role, s) in &surfaces {
                    let _ = s.webview.zoom(zoom);
                    let panel_dims = match role.as_str() {
                        "mission-control" => Some((1540.0, 960.0)),
                        "launcher" => Some((760.0, 600.0)),
                        "mesh" => Some((960.0, 680.0)),
                        "beadspace" => Some((1240.0, 820.0)),
                        "capture-studio" => Some((1040.0, 720.0)),
                        "pins-board" => Some((980.0, 680.0)),
                        "oobe" => Some((760.0, 640.0)),
                        "dictate" => Some((420.0, 260.0)),
                        "expedition" => Some((760.0, 580.0)),
                        "stratagem" => Some((560.0, 420.0)),
                        "tenant" => Some((1120.0, 760.0)),
                        _ => None,
                    };
                    if let Some((wd, hd)) = panel_dims {
                        let max_w = ((wa_w_phys as f64) * 0.92).round() as i32;
                        let max_h = (((work_bottom_phys.get() - cur_rail_y) as f64) * 0.92).round() as i32;
                        let pw = ((wd * scale).round() as i32).min(max_w).max(360);
                        let ph = ((hd * scale).round() as i32).min(max_h).max(240);
                        let px = wa_x_phys + ((wa_w_phys - pw) / 2).max(16);
                        let py = cur_rail_y + (((work_bottom_phys.get() - cur_rail_y) - ph) / 2).max(12);
                        s.window.set_outer_position(PhysicalPosition::new(px, py));
                        s.window
                            .set_inner_size(PhysicalSize::new(pw as u32, ph as u32));
                    }
                }
            }
            Event::WindowEvent {
                window_id,
                event: WindowEvent::KeyboardInput { event: key_ev, .. },
                ..
            } => {
                if key_ev.state == ElementState::Pressed && key_ev.physical_key == KeyCode::Escape {
                    if let Some(ref mut nb) = native_browser {
                        if nb.menu_window_id() == Some(window_id)
                            || (nb.window.id() == window_id && nb.menu_open)
                        {
                            nb.close_menu();
                            return;
                        }
                    }
                    if let Some(role) = win_to_role.get(&window_id).cloned() {
                        match role.as_str() {
                            "radial" => set_radial_open(&surfaces, &mut avatar_fairy, false, 0),
                            "command-center" => set_command_center_open(
                                &surfaces,
                                false,
                                &mut command_center_open,
                                &mut command_center_opened_at,
                            ),
                            "calendar" => set_calendar_open(&surfaces, false, &mut calendar_open, &mut calendar_opened_at),
                            "workspace-menu" => {
                                set_workspace_menu_open(&surfaces, false, &mut workspace_menu_open, &mut workspace_menu_opened_at)
                            }
                            "mission-control"
                            | "launcher"
                            | "mesh"
                            | "beadspace"
                            | "capture-studio"
                            | "pins-board"
                            | "oobe"
                            | "dictate"
                            | "expedition"
                            | "stratagem"
                            | "bubble"
                            | "tenant" => {
                                if let Some(s) = surfaces.get(&role) {
                                    s.window.set_visible(false);
                                }
                            }
                            _ => {}
                        }
                    }
                }
            }
            Event::WindowEvent {
                window_id,
                event: WindowEvent::Focused(true),
                ..
            } => {
                if let Some(ref mut nb) = native_browser {
                    if nb.window.id() == window_id && nb.menu_open {
                        let within_grace = nb
                            .menu_opened_at
                            .map(|t| t.elapsed() < Duration::from_millis(250))
                            .unwrap_or(false);
                        if !within_grace {
                            nb.close_menu();
                        }
                    }
                }
            }
            Event::WindowEvent {
                window_id,
                event: WindowEvent::Focused(false),
                ..
            } => {
                if let Some(ref mut nb) = native_browser {
                    if nb.menu_window_id() == Some(window_id) {
                        nb.handle_menu_focus_lost();
                        return;
                    }
                }
                if let Some(role) = win_to_role.get(&window_id) {
                    if role == "workspace-menu" && workspace_menu_open {
                        let within_grace = workspace_menu_opened_at
                            .map(|t| t.elapsed() < Duration::from_millis(450))
                            .unwrap_or(false);
                        #[cfg(windows)]
                        let still_focused = surfaces
                            .get("workspace-menu")
                            .map(|w| win32_ops::is_window_or_child_focused(w.window.hwnd()))
                            .unwrap_or(false);
                        #[cfg(not(windows))]
                        let still_focused = false;
                        if !within_grace && !still_focused {
                            set_workspace_menu_open(
                                &surfaces,
                                false,
                                &mut workspace_menu_open,
                                &mut workspace_menu_opened_at,
                            );
                        }
                    } else if role == "calendar" && calendar_open {
                        let within_grace = calendar_opened_at
                            .map(|t| t.elapsed() < Duration::from_millis(450))
                            .unwrap_or(false);
                        #[cfg(windows)]
                        let still_focused = surfaces
                            .get("calendar")
                            .map(|c| win32_ops::is_window_or_child_focused(c.window.hwnd()))
                            .unwrap_or(false);
                        #[cfg(not(windows))]
                        let still_focused = false;
                        if !within_grace && !still_focused {
                            set_calendar_open(
                                &surfaces,
                                false,
                                &mut calendar_open,
                                &mut calendar_opened_at,
                            );
                        }
                    } else if role == "command-center" && command_center_open {
                        let within_grace = command_center_opened_at
                            .map(|t| t.elapsed() < Duration::from_millis(450))
                            .unwrap_or(false);
                        #[cfg(windows)]
                        let still_focused = surfaces
                            .get("command-center")
                            .map(|cc| win32_ops::is_window_or_child_focused(cc.window.hwnd()))
                            .unwrap_or(false);
                        #[cfg(not(windows))]
                        let still_focused = false;
                        if !within_grace && !still_focused {
                            set_command_center_open(
                                &surfaces,
                                false,
                                &mut command_center_open,
                                &mut command_center_opened_at,
                            );
                        }
                    }
                }
            }
            Event::UserEvent(UserEvent::MouseChordM4M5) => {
                cycle_mouse_mode(&surfaces, &mut osd_hide_at);
            }
            Event::UserEvent(UserEvent::BrowserRelayout(w_dip, h_dip)) => {
                #[cfg(target_os = "linux")]
                if let Some(ref nb) = native_browser {
                    nb.layout_logical(w_dip, h_dip);
                }
                #[cfg(not(target_os = "linux"))]
                let _ = (w_dip, h_dip);
            }
            Event::UserEvent(UserEvent::EdgeHoverTick) => {
                edge_tick_pending.store(false, Ordering::Release);
                // Drain HTTP /api/browser/* commands queued from :47931
                let gap = (8.0 * scale).round() as i32;
                let bx = if left_visible {
                    mon_x_phys + left_w_phys + gap
                } else {
                    mon_x_phys
                };
                let bw = if left_visible {
                    (mon_w_phys - left_w_phys - gap).max(640)
                } else {
                    mon_w_phys
                };
                let cur_rail_y = rail_y_phys.get();
                let bh = (work_bottom_phys.get() - cur_rail_y).max(480);
                handle_browser_http_cmds(
                    &mut native_browser,
                    elwt,
                    &proxy,
                    port,
                    bx,
                    cur_rail_y,
                    bw,
                    bh,
                    scale,
                    &browser_arc,
                );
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
                    ui_avatar_fairy::tick_hit_test(&surfaces, &mut avatar_fairy, cx, cy);

                    // Drawable Edge Tab interactive drag-to-pull / push & click-to-toggle
                    // (ZERO mouse-proximity auto-open or accidental mouse-leave auto-hide!)
                    if let Some(mut drag) = active_drawer_drag {
                        let dip = |v: f64| -> i32 { (v * scale).round() as i32 };
                        let cur_ry = rail_y_phys.get();
                        let rh = (work_bottom_phys.get() - cur_ry).max(dip(420.0));
                        let tab_w = dip(DRAWER_TAB_WIDTH_DIP);
                        let (panel_w, tab_h, panel_role, tab_role) = if drag.side == "right" {
                            (right_w_phys, dip(DRAWER_TAB_RIGHT_HEIGHT_DIP), "right", "right-tab")
                        } else {
                            (left_w_phys, dip(DRAWER_TAB_LEFT_HEIGHT_DIP), "left", "left-tab")
                        };
                        let tab_y = cur_ry + (((rh - tab_h) as f64) * 0.44).round() as i32;
                        let (panel_x, tab_x, progress, moved_now) = compute_drawer_drag_frame(
                            drag.side,
                            drag.start_cx,
                            cx,
                            drag.was_open,
                            mon_x_phys,
                            mon_w_phys,
                            panel_w,
                            tab_w,
                        );
                        if moved_now {
                            drag.moved = true;
                        }
                        drag.last_progress = progress;
                        let mouse_down = win32_ops::appbar::is_left_mouse_down();

                        if mouse_down {
                            let cx_changed = cx != drag.last_cx;
                            drag.last_cx = cx;
                            if drag.moved && cx_changed {
                                let panel_show = progress > 0.02;
                                if let Some(p) = surfaces.get(panel_role) {
                                    win32_ops::appbar::set_exact_bounds(
                                        p.window.hwnd(),
                                        panel_x,
                                        cur_ry,
                                        panel_w,
                                        rh,
                                    );
                                    if panel_show != drag.panel_shown {
                                        p.set_visible(panel_show);
                                        drag.panel_shown = panel_show;
                                    }
                                }
                                if let Some(t) = surfaces.get(tab_role) {
                                    win32_ops::appbar::set_exact_bounds(
                                        t.window.hwnd(),
                                        tab_x,
                                        tab_y,
                                        tab_w,
                                        tab_h,
                                    );
                                    t.dispatch_js(
                                        "drawer-tab-state",
                                        &json!({
                                            "open": progress >= 0.5,
                                            "waiting": if drag.side == "right" { waiting_count_cell.get() } else { 0 },
                                            "dragging": true
                                        }),
                                    );
                                }
                            }
                            active_drawer_drag = Some(drag);
                        } else {
                            active_drawer_drag = None;
                            drawer_drag_active.store(false, Ordering::Relaxed);
                            let final_open = resolve_drawer_drag_release(
                                drag.was_open,
                                drag.moved,
                                drag.last_progress,
                            );
                            if drag.side == "right" {
                                right_dragged.set(false);
                                right_visible = final_open;
                                let rx = mon_x_phys + mon_w_phys - right_w_phys;
                                if let Some(r) = surfaces.get("right") {
                                    win32_ops::appbar::set_exact_bounds(
                                        r.window.hwnd(),
                                        rx,
                                        cur_ry,
                                        right_w_phys,
                                        rh,
                                    );
                                    r.set_visible(final_open);
                                    if final_open {
                                        r.window.set_focus();
                                        let _ = win32_ops::control_window(&r.window.hwnd().to_string(), "focus");
                                    }
                                }
                                if let Ok(mut st) = state_arc.lock() {
                                    st.right_open = final_open;
                                    save_persisted_state(&st);
                                    let v = st.to_electron_json();
                                    broadcast_state(&surfaces, &v);
                                }
                            } else {
                                left_dragged.set(false);
                                left_visible = final_open;
                                if let Some(l) = surfaces.get("left") {
                                    win32_ops::appbar::set_exact_bounds(
                                        l.window.hwnd(),
                                        mon_x_phys,
                                        cur_ry,
                                        left_w_phys,
                                        rh,
                                    );
                                    l.set_visible(final_open);
                                    if final_open {
                                        l.window.set_focus();
                                        let _ = win32_ops::control_window(&l.window.hwnd().to_string(), "focus");
                                    }
                                }
                                if let Ok(mut st) = state_arc.lock() {
                                    st.left_open = final_open;
                                    save_persisted_state(&st);
                                    let v = st.to_electron_json();
                                    broadcast_state(&surfaces, &v);
                                }
                            }
                            sync_shell_box(
                                &surfaces,
                                &mut avatar_fairy,
                                left_visible,
                                right_visible,
                                hotbar_visible,
                                winstrip_visible,
                                cur_ry,
                                rh,
                                left_w_phys,
                                right_w_phys,
                                false,
                            );
                            reposition_hotbar_surface(
                                &surfaces,
                                left_visible,
                                right_visible,
                                left_dragged.get(),
                                right_dragged.get(),
                                mon_x_phys,
                                mon_w_phys,
                                work_bottom_phys.get(),
                                scale,
                                left_w_phys,
                                right_w_phys,
                            );
                        }
                    }
                }
            }
            Event::UserEvent(UserEvent::PulseReady(snap)) => {
                pulse_pending.store(false, Ordering::Release);
                want_windows_poll.store(hotbar_visible || winstrip_visible, Ordering::Relaxed);
                let PulseSnapshot {
                    inbox,
                    telemetry: telem,
                    windows: wins_opt,
                } = *snap;
                let waiting = inbox.len();
                latest_inbox = inbox;
                waiting_count_cell.set(waiting);
                let r_dragging = active_drawer_drag.map(|d| d.side == "right").unwrap_or(false);
                let cur_rt_state = (right_visible, waiting, r_dragging);
                if last_right_tab_state != Some(cur_rt_state) {
                    last_right_tab_state = Some(cur_rt_state);
                    if let Some(rt) = surfaces.get("right-tab") {
                        if rt.window.is_visible() {
                            rt.dispatch_js(
                                "drawer-tab-state",
                                &json!({
                                    "open": right_visible,
                                    "waiting": waiting,
                                    "dragging": r_dragging
                                }),
                            );
                        }
                    }
                }
                let snoozed = bubble_snoozed_until
                    .map(|until| Instant::now() < until)
                    .unwrap_or(false);
                if !snoozed {
                    bubble_snoozed_until = None;
                    // Auto-pop Decision Card Bubble AND speak aloud via Chatterbox when brand-new decisions arrive
                    let mut newly_arrived: Vec<&Value> = Vec::new();
                    for card in &latest_inbox {
                        if let Some(cid) = card.get("id").and_then(|x| x.as_str()) {
                            if !cid.is_empty() && seen_decision_ids.insert(cid.to_string()) {
                                newly_arrived.push(card);
                            }
                        }
                    }
                    if let Some(top) = newly_arrived.first() {
                        let cid = top.get("id").and_then(|x| x.as_str()).unwrap_or("");
                        let title = top.get("title").and_then(|x| x.as_str()).unwrap_or("Decision Waiting");
                        let summary = top.get("summary").and_then(|x| x.as_str()).unwrap_or("");
                        let spirit = top.get("agent").and_then(|x| x.as_str()).unwrap_or("aither");
                        show_bubble(
                            &surfaces,
                            &mut last_bubble_payload,
                            right_visible,
                            winstrip_visible,
                            json!({
                                "cardId": cid,
                                "title": title,
                                "text": if summary.is_empty() { title } else { summary },
                                "summary": summary,
                                "spirit": spirit,
                                "agent": spirit,
                                "priority": top.get("urgency").cloned().unwrap_or_else(|| json!("high")),
                                "facts": top.get("facts").cloned().unwrap_or_else(|| json!([])),
                                "options": top.get("options").cloned().unwrap_or_else(|| json!([])),
                                "persistent": true
                            }),
                        );
                        let spoken_line: String = if newly_arrived.len() == 1 {
                            if summary.is_empty() || summary.eq_ignore_ascii_case(title) {
                                format!("David, Aither needs your call. {title}")
                            } else {
                                format!("David, Aither needs your call. {title}. {summary}")
                            }
                        } else {
                            format!(
                                "David, {} new decisions waiting. Top item: {title}.",
                                newly_arrived.len()
                            )
                        }
                        .chars()
                        .take(240)
                        .collect();
                        let voice_hint = avatar_stage::normalize_chatterbox_voice(Some(spirit));
                        let bus = cp_bus.clone();
                        let audio_store = latest_voice_audio_arc.clone();
                        std::thread::spawn(move || {
                            let _ = avatar_stage::synthesize_and_emit_voice(
                                &spoken_line,
                                Some(&voice_hint),
                                &bus,
                                &audio_store,
                            );
                        });
                    }
                }

                // Dispatch telemetry ONLY to visible surfaces that actually render telemetry,
                // avoiding 15x WebView2 STA ExecuteScript IPC calls to hidden popovers every 4s.
                for role in ["topbar", "left", "right", "hotbar", "mission-control"] {
                    if let Some(s) = surfaces.get(role) {
                        if s.window.is_visible() {
                            s.dispatch_js("telemetry-update", &telem);
                        }
                    }
                }
                if hotbar_visible || winstrip_visible {
                    if let Some(wins) = wins_opt {
                        if let Some(hb) = surfaces.get("hotbar") {
                            if hb.window.is_visible() {
                                hb.dispatch_js("windows-changed", &wins);
                            }
                        }
                        if let Some(ws) = surfaces.get("winstrip") {
                            if ws.window.is_visible() {
                                ws.dispatch_js("windows-changed", &wins);
                            }
                        }
                    }
                }
                // Keep newly opened / freshly maximized apps cleanly inside the reserved WorkArea box
                #[cfg(windows)]
                if owns_47931 && (left_visible || right_visible || hotbar_visible || winstrip_visible) {
                    let mut skip = Vec::new();
                    for role in ["topbar", "left", "right", "hotbar", "winstrip"] {
                        if let Some(s) = surfaces.get(role) {
                            skip.push(s.window.hwnd());
                        }
                    }
                    win32_ops::appbar::refit_overlapping_windows(&skip);
                }
                let (house, av_mode) = state_arc
                    .lock()
                    .map(|s| (s.house.clone(), s.avatar_mode.clone()))
                    .unwrap_or_else(|_| ("Aitherium".to_string(), "both".to_string()));
                if let Some(av) = surfaces.get("avatar") {
                    av.dispatch_js("avatar:badge", &json!({ "waiting": waiting, "mode": av_mode }));
                    // Self-heal WebView2 renderer if Chromium hit RESULT_CODE_KILLED under GPU load
                    // (only when the 3D VRM avatar stage is actually active and visible).
                    if avatar_fairy.avatar_visible
                        && crate::daemon::resolve_desk_dist_dir().is_some()
                        && last_avatar_alive.elapsed() > Duration::from_secs(16)
                        && last_avatar_reload.elapsed() > Duration::from_secs(20)
                    {
                        last_avatar_reload = Instant::now();
                        let reload_url = format!(
                            "http://127.0.0.1:{port}/desk-vrm/index.html?model=http%3A%2F%2F127.0.0.1%3A{port}%2Fdesk-vrm%2Fassets%2Fmodel-avreg-aither-v2.vrm&v=2"
                        );
                        crate::log_startup("Avatar WebView2 heartbeat stale (>16s); self-healing renderer reload");
                        let _ = av.webview.load_url(&reload_url);
                    }
                }
                if let Some(fy) = surfaces.get("fairy") {
                    fy.dispatch_js("avatar:badge", &json!({ "waiting": waiting, "mode": av_mode }));
                }
                // Keep winstrip & hotbar locked in their reserved edge strips (immune to SPI_SETWORKAREA clamp)
                if winstrip_visible {
                    if let Some(ws) = surfaces.get("winstrip") {
                        let expected_ws_y = rail_y_phys.get();
                        let vis_left = if left_visible && !left_dragged.get() {
                            mon_x_phys + left_w_phys
                        } else {
                            mon_x_phys
                        };
                        let vis_right = if right_visible && !right_dragged.get() {
                            mon_x_phys + mon_w_phys - right_w_phys
                        } else {
                            mon_x_phys + mon_w_phys
                        };
                        let ws_w = (vis_right - vis_left).max((480.0 * scale).round() as i32);
                        if ws
                            .window
                            .outer_position()
                            .map(|p| p.y != expected_ws_y || p.x != vis_left)
                            .unwrap_or(false)
                        {
                            ws.window.set_outer_position(PhysicalPosition::new(vis_left, expected_ws_y));
                            #[cfg(windows)]
                            win32_ops::appbar::set_exact_bounds(
                                ws.window.hwnd(),
                                vis_left,
                                expected_ws_y,
                                ws_w,
                                winstrip_h_phys,
                            );
                        }
                    }
                }
                if hotbar_visible {
                    if let Some(hb) = surfaces.get("hotbar") {
                        let dip = |v: f64| -> i32 { (v * scale).round() as i32 };
                        let hotbar_h = dip(HOTBAR_HEIGHT_DIP);
                        let vis_left = if left_visible && !left_dragged.get() {
                            mon_x_phys + left_w_phys
                        } else {
                            mon_x_phys
                        };
                        let vis_right = if right_visible && !right_dragged.get() {
                            mon_x_phys + mon_w_phys - right_w_phys
                        } else {
                            mon_x_phys + mon_w_phys
                        };
                        let hb_avail_w = (vis_right - vis_left - dip(12.0)).max(dip(560.0));
                        let hb_w = hb_avail_w.min(dip(1940.0));
                        let hb_x = vis_left + ((vis_right - vis_left) - hb_w) / 2;
                        let hb_y = work_bottom_phys.get() - hotbar_h - dip(4.0);
                        if hb
                            .window
                            .outer_position()
                            .map(|p| (p.y - hb_y).abs() > 2 || (p.x - hb_x).abs() > 2)
                            .unwrap_or(false)
                        {
                            hb.window.set_outer_position(PhysicalPosition::new(hb_x, hb_y));
                            #[cfg(windows)]
                            win32_ops::appbar::set_exact_bounds(
                                hb.window.hwnd(),
                                hb_x,
                                hb_y,
                                hb_w,
                                hotbar_h,
                            );
                        }
                    }
                }
                if let Some(tb) = surfaces.get("topbar") {
                    if tb.window.is_visible()
                        && tb
                            .window
                            .outer_position()
                            .map(|p| p.y != mon_y_phys)
                            .unwrap_or(false)
                    {
                        tb.window
                            .set_outer_position(PhysicalPosition::new(mon_x_phys, mon_y_phys));
                        #[cfg(windows)]
                        win32_ops::appbar::set_exact_bounds(
                            tb.window.hwnd(),
                            mon_x_phys,
                            mon_y_phys,
                            mon_w_phys,
                            top_h_phys,
                        );
                        let expected_rail_y = mon_y_phys + top_h_phys;
                        rail_y_phys.set(expected_rail_y);
                        let rail_h_now = (work_bottom_phys.get() - expected_rail_y)
                            .max((420.0 * scale).round() as i32);
                        if !left_dragged.get() {
                            if let Some(l) = surfaces.get("left") {
                                l.window.set_outer_position(PhysicalPosition::new(
                                    mon_x_phys,
                                    expected_rail_y,
                                ));
                                #[cfg(windows)]
                                win32_ops::appbar::set_exact_bounds(
                                    l.window.hwnd(),
                                    mon_x_phys,
                                    expected_rail_y,
                                    left_w_phys,
                                    rail_h_now,
                                );
                            }
                        }
                        if !right_dragged.get() {
                            if let Some(r) = surfaces.get("right") {
                                let rx = mon_x_phys + mon_w_phys - right_w_phys;
                                r.window
                                    .set_outer_position(PhysicalPosition::new(rx, expected_rail_y));
                                #[cfg(windows)]
                                win32_ops::appbar::set_exact_bounds(
                                    r.window.hwnd(),
                                    rx,
                                    expected_rail_y,
                                    right_w_phys,
                                    rail_h_now,
                                );
                            }
                        }
                    }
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
                if id == hk_alt_space.id() || id == hk_alt_shift_space.id() {
                    set_radial_open(&surfaces, &mut avatar_fairy, false, 0);
                    set_command_center_open(
                        &surfaces,
                        !command_center_open,
                        &mut command_center_open,
                        &mut command_center_opened_at,
                    );
                } else if id == hk_radial.id() || id == hk_alt_space_fb.id() {
                    set_command_center_open(
                        &surfaces,
                        false,
                        &mut command_center_open,
                        &mut command_center_opened_at,
                    );
                    let next = !avatar_fairy.radial_open;
                    set_radial_open(&surfaces, &mut avatar_fairy, next, 0);
                } else if id == hk_sidecar.id() {
                    dispatch_shell_cmd!("shell.sidecar", None::<&Value>);
                } else if id == hk_zen.id() {
                    dispatch_shell_cmd!("shell.layout-toggle", None::<&Value>);
                } else if id == hk_std.id() {
                    let cur_std = state_arc
                        .lock()
                        .map(|s| s.layout_mode.eq_ignore_ascii_case("standard"))
                        .unwrap_or(false);
                    apply_layout_mode(
                        &surfaces,
                        &mut avatar_fairy,
                        &mut osd_hide_at,
                        if cur_std { "zen" } else { "standard" },
                        &mut left_visible,
                        &mut right_visible,
                        &mut hotbar_visible,
                        &mut winstrip_visible,
                        &rail_y_phys,
                    );
                }
            }
            Event::UserEvent(UserEvent::TrayMenu(id)) => {
                if id == id_quit {
                    #[cfg(windows)]
                    win32_ops::appbar::unregister_all();
                    *control_flow = ControlFlow::Exit;
                } else if id == id_command_center {
                    set_radial_open(&surfaces, &mut avatar_fairy, false, 0);
                    set_command_center_open(
                        &surfaces,
                        !command_center_open,
                        &mut command_center_open,
                        &mut command_center_opened_at,
                    );
                } else if id == id_radial {
                    set_command_center_open(
                        &surfaces,
                        false,
                        &mut command_center_open,
                        &mut command_center_opened_at,
                    );
                    let next = !avatar_fairy.radial_open;
                    set_radial_open(&surfaces, &mut avatar_fairy, next, 0);
                } else if id == id_tier_hearth {
                    set_ui_tier(&surfaces, &mut osd_hide_at, "hearth");
                } else if id == id_tier_aither {
                    set_ui_tier(&surfaces, &mut osd_hide_at, "aitheros");
                } else if id == id_tier_uprize {
                    set_ui_tier(&surfaces, &mut osd_hide_at, "uprizeos");
                } else if id == id_tier_fairies {
                    set_ui_tier(&surfaces, &mut osd_hide_at, "fairies");
                } else if id == id_zen {
                    dispatch_shell_cmd!("shell.layout-toggle", None::<&Value>);
                } else if id == id_standard {
                    dispatch_shell_cmd!("shell.standard", None::<&Value>);
                } else if id == id_sidecar {
                    dispatch_shell_cmd!("shell.sidecar", None::<&Value>);
                } else if id == id_left_ah {
                    dispatch_shell_cmd!("shell.autohide-left", None::<&Value>);
                } else if id == id_right_ah {
                    dispatch_shell_cmd!("shell.autohide-right", None::<&Value>);
                } else if id == id_mouse {
                    cycle_mouse_mode(&surfaces, &mut osd_hide_at);
                } else if id == id_hotbar {
                    hotbar_visible = !hotbar_visible;
                    if let Some(hb) = surfaces.get("hotbar") {
                        hb.set_visible(hotbar_visible);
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
                    let cur_ry = rail_y_phys.get();
                    let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                    sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                } else if id == id_winstrip {
                    winstrip_visible = !winstrip_visible;
                    if let Some(ws) = surfaces.get("winstrip") {
                        ws.set_visible(winstrip_visible);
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
                    let cur_ry = rail_y_phys.get();
                    let rail_h_now = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                    sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rail_h_now, left_w_phys, right_w_phys, true);
                } else if id == id_browser {
                    open_browser(&mut native_browser, "aither://start", "human", left_visible);
                } else if id == id_fairy {
                    let next = toggle_avatar_fairy(&surfaces, &mut avatar_fairy);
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
                        false,
                    );
                } else if id == id_voice {
                    open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("connect"));
                } else if id == id_inbox {
                    open_right_tab(&surfaces, &mut avatar_fairy, left_visible, &mut right_visible, hotbar_visible, winstrip_visible, Some("inbox"));
                } else if id == id_mission {
                    open_panel(
                        &mut surfaces,
                        &mut win_to_role,
                        "mission-control",
                        "AitherOS Mission Control",
                        "/mission-control",
                        1540.0,
                        960.0,
                        false,
                    );
                }
            }
            Event::UserEvent(ev @ (UserEvent::IpcMessage(_) | UserEvent::WindowIpc(_, _))) => {
                let (sender_wid, raw) = match ev {
                    UserEvent::WindowIpc(wid, s) => (Some(wid), s),
                    UserEvent::IpcMessage(s) => (None, s),
                    _ => unreachable!(),
                };
                if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                    let typ = v.get("type").and_then(|x| x.as_str()).unwrap_or("");
                    if typ == "avatar:alive" {
                        last_avatar_alive = Instant::now();
                        return;
                    }
                    if typ == "browser:ctl"
                        && v.get("action").and_then(|x| x.as_str()) == Some("dock-rails")
                    {
                        if let Some(ref mut nb) = native_browser {
                            nb.rails_docked = !nb.rails_docked;
                            if nb.rails_docked {
                                let bp = nb
                                    .window
                                    .outer_position()
                                    .unwrap_or(PhysicalPosition::new(mon_x_phys + left_w_phys, rail_y_phys.get()));
                                let bs = nb.window.outer_size();
                                let bh = (bs.height as i32).max((420.0 * scale).round() as i32);
                                let lx = (bp.x - left_w_phys).max(mon_x_phys);
                                let rx = (bp.x + (bs.width as i32))
                                    .min(mon_x_phys + mon_w_phys - right_w_phys);
                                left_dragged.set(true);
                                right_dragged.set(true);
                                left_visible = true;
                                right_visible = true;
                                if let Some(l) = surfaces.get("left") {
                                    l.window.set_outer_position(PhysicalPosition::new(lx, bp.y));
                                    l.window.set_inner_size(PhysicalSize::new(
                                        left_w_phys.max(1) as u32,
                                        bh as u32,
                                    ));
                                    #[cfg(windows)]
                                    win32_ops::appbar::set_exact_bounds(
                                        l.window.hwnd(),
                                        lx,
                                        bp.y,
                                        left_w_phys,
                                        bh,
                                    );
                                    l.set_visible(true);
                                }
                                if let Some(r) = surfaces.get("right") {
                                    r.window.set_outer_position(PhysicalPosition::new(rx, bp.y));
                                    r.window.set_inner_size(PhysicalSize::new(
                                        right_w_phys.max(1) as u32,
                                        bh as u32,
                                    ));
                                    #[cfg(windows)]
                                    win32_ops::appbar::set_exact_bounds(
                                        r.window.hwnd(),
                                        rx,
                                        bp.y,
                                        right_w_phys,
                                        bh,
                                    );
                                    r.set_visible(true);
                                }
                                show_osd(
                                    &surfaces,
                                    &mut osd_hide_at,
                                    "Rails Attached to Browser",
                                    "Left Rail + Right awcopilot",
                                );
                            } else {
                                left_dragged.set(false);
                                right_dragged.set(false);
                                let cur_ry = rail_y_phys.get();
                                let rh = (work_bottom_phys.get() - cur_ry)
                                    .max((420.0 * scale).round() as i32);
                                if let Some(l) = surfaces.get("left") {
                                    l.window.set_outer_position(PhysicalPosition::new(mon_x_phys, cur_ry));
                                    l.window.set_inner_size(PhysicalSize::new(
                                        left_w_phys.max(1) as u32,
                                        rh as u32,
                                    ));
                                    #[cfg(windows)]
                                    win32_ops::appbar::set_exact_bounds(
                                        l.window.hwnd(),
                                        mon_x_phys,
                                        cur_ry,
                                        left_w_phys,
                                        rh,
                                    );
                                }
                                if let Some(r) = surfaces.get("right") {
                                    let rx = mon_x_phys + mon_w_phys - right_w_phys;
                                    r.window.set_outer_position(PhysicalPosition::new(rx, cur_ry));
                                    r.window.set_inner_size(PhysicalSize::new(
                                        right_w_phys.max(1) as u32,
                                        rh as u32,
                                    ));
                                    #[cfg(windows)]
                                    win32_ops::appbar::set_exact_bounds(
                                        r.window.hwnd(),
                                        rx,
                                        cur_ry,
                                        right_w_phys,
                                        rh,
                                    );
                                }
                                show_osd(
                                    &surfaces,
                                    &mut osd_hide_at,
                                    "Rails Detached to Screen Edges",
                                    "AitherOS Layout",
                                );
                            }
                            nb.sync_state(&browser_arc);
                        }
                        return;
                    }
                    if handle_browser_ipc(
                        typ,
                        &v,
                        &mut native_browser,
                        elwt,
                        &browser_arc,
                        &page_ctx_arc,
                    ) {
                        return;
                    }
                    if typ == "radial:open" {
                        set_command_center_open(
                            &surfaces,
                            false,
                            &mut command_center_open,
                            &mut command_center_opened_at,
                        );
                    }
                    if handle_avatar_fairy_ipc(
                        typ,
                        &v,
                        &surfaces,
                        &state_arc,
                        &mut avatar_fairy,
                        scale,
                        mon_x_phys,
                    ) {
                        return;
                    }
                    match typ {
                        "panel:close" => {
                            if let Some(r) =
                                resolve_surface_role(&v, sender_wid, &surfaces, &win_to_role)
                            {
                                if let Some(s) = surfaces.get(&r) {
                                    s.window.set_visible(false);
                                }
                                match r.as_str() {
                                    "workspace-menu" => workspace_menu_open = false,
                                    "calendar" => calendar_open = false,
                                    "command-center" => {
                                        command_center_open = false;
                                        command_center_opened_at = None;
                                    }
                                    "right" => {
                                        right_visible = false;
                                        if let Ok(mut st) = state_arc.lock() {
                                            st.right_open = false;
                                            save_persisted_state(&st);
                                            let st_v = st.to_electron_json();
                                            broadcast_state(&surfaces, &st_v);
                                        }
                                        let cur_ry = rail_y_phys.get();
                                        let rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rh, left_w_phys, right_w_phys, true);
                                    }
                                    "left" => {
                                        left_visible = false;
                                        let cur_ry = rail_y_phys.get();
                                        let rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                                        sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rh, left_w_phys, right_w_phys, true);
                                    }
                                    "radial" => avatar_fairy.radial_open = false,
                                    _ => {}
                                }
                            }
                        }
                        "drawer:drag-start" => {
                            let side_str = v.get("side").and_then(|x| x.as_str()).unwrap_or("left");
                            let side: &'static str = if side_str == "right" { "right" } else { "left" };
                            let was_open = if side == "right" { right_visible } else { left_visible };
                            #[cfg(windows)]
                            {
                                let start_cx = win32_ops::appbar::get_cursor_pos()
                                    .map(|(x, _)| x)
                                    .unwrap_or(if side == "right" { mon_x_phys + mon_w_phys } else { mon_x_phys });
                                active_drawer_drag = Some(ActiveDrawerDrag {
                                    side,
                                    start_cx,
                                    last_cx: start_cx,
                                    was_open,
                                    moved: false,
                                    panel_shown: was_open,
                                    last_progress: if was_open { 1.0 } else { 0.0 },
                                });
                                drawer_drag_active.store(true, Ordering::Relaxed);
                            }
                            #[cfg(not(windows))]
                            {
                                let cur_ry = rail_y_phys.get();
                                let rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                                if side == "right" {
                                    right_visible = !was_open;
                                    if let Some(r) = surfaces.get("right") {
                                        r.set_visible(right_visible);
                                    }
                                } else {
                                    left_visible = !was_open;
                                    if let Some(l) = surfaces.get("left") {
                                        l.set_visible(left_visible);
                                    }
                                }
                                sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rh, left_w_phys, right_w_phys, false);
                            }
                        }
                        "drawer:toggle" => {
                            let side_str = v.get("side").and_then(|x| x.as_str()).unwrap_or("left");
                            let cur_ry = rail_y_phys.get();
                            let rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                            if side_str == "right" {
                                right_dragged.set(false);
                                right_visible = !right_visible;
                                if let Some(r) = surfaces.get("right") {
                                    let rx = mon_x_phys + mon_w_phys - right_w_phys;
                                    r.window.set_outer_position(PhysicalPosition::new(rx, cur_ry));
                                    r.window.set_inner_size(PhysicalSize::new(right_w_phys.max(1) as u32, rh.max(1) as u32));
                                    #[cfg(windows)]
                                    win32_ops::appbar::set_exact_bounds(r.window.hwnd(), rx, cur_ry, right_w_phys, rh);
                                    r.set_visible(right_visible);
                                    if right_visible {
                                        r.window.set_focus();
                                    }
                                }
                                if let Ok(mut st) = state_arc.lock() {
                                    st.right_open = right_visible;
                                    save_persisted_state(&st);
                                    let st_v = st.to_electron_json();
                                    broadcast_state(&surfaces, &st_v);
                                }
                            } else {
                                left_dragged.set(false);
                                left_visible = !left_visible;
                                if let Some(l) = surfaces.get("left") {
                                    l.window.set_outer_position(PhysicalPosition::new(mon_x_phys, cur_ry));
                                    l.window.set_inner_size(PhysicalSize::new(left_w_phys.max(1) as u32, rh.max(1) as u32));
                                    #[cfg(windows)]
                                    win32_ops::appbar::set_exact_bounds(l.window.hwnd(), mon_x_phys, cur_ry, left_w_phys, rh);
                                    l.set_visible(left_visible);
                                    if left_visible {
                                        l.window.set_focus();
                                    }
                                }
                                if let Ok(mut st) = state_arc.lock() {
                                    st.left_open = left_visible;
                                    save_persisted_state(&st);
                                    let st_v = st.to_electron_json();
                                    broadcast_state(&surfaces, &st_v);
                                }
                            }
                            sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rh, left_w_phys, right_w_phys, false);
                        }
                        "panel:drag-start" => {
                            if let Some(r) =
                                resolve_surface_role(&v, sender_wid, &surfaces, &win_to_role)
                            {
                                if r == "left" {
                                    left_dragged.set(true);
                                    if let Some(lt) = surfaces.get("left-tab") {
                                        lt.set_visible(false);
                                    }
                                } else if r == "right" {
                                    right_dragged.set(true);
                                    if let Some(rt) = surfaces.get("right-tab") {
                                        rt.set_visible(false);
                                    }
                                }
                                if let Some(s) = surfaces.get(&r) {
                                    let _ = s.window.drag_window();
                                }
                            }
                        }
                        "command-center:close" => {
                            set_command_center_open(
                                &surfaces,
                                false,
                                &mut command_center_open,
                                &mut command_center_opened_at,
                            );
                        }
                        "command-center:radial" => {
                            set_command_center_open(
                                &surfaces,
                                false,
                                &mut command_center_open,
                                &mut command_center_opened_at,
                            );
                            set_radial_open(&surfaces, &mut avatar_fairy, true, 0);
                        }
                        "shell:workspace-menu" => {
                            set_workspace_menu_open(
                                &surfaces,
                                !workspace_menu_open,
                                &mut workspace_menu_open,
                                &mut workspace_menu_opened_at,
                            );
                        }
                        "shell:workspace-menu-close" => {
                            set_workspace_menu_open(
                                &surfaces,
                                false,
                                &mut workspace_menu_open,
                                &mut workspace_menu_opened_at,
                            );
                        }
                        "shell:set-layout" => {
                            let mode = v.get("mode").and_then(|x| x.as_str()).unwrap_or("zen");
                            apply_layout_mode(
                                &surfaces,
                                &mut avatar_fairy,
                                &mut osd_hide_at,
                                mode,
                                &mut left_visible,
                                &mut right_visible,
                                &mut hotbar_visible,
                                &mut winstrip_visible,
                                &rail_y_phys,
                            );
                            set_workspace_menu_open(
                                &surfaces,
                                false,
                                &mut workspace_menu_open,
                                &mut workspace_menu_opened_at,
                            );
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
                                &mut avatar_fairy,
                                &mut osd_hide_at,
                                "command",
                                &mut left_visible,
                                &mut right_visible,
                                &mut hotbar_visible,
                                &mut winstrip_visible,
                                &rail_y_phys,
                            );
                            set_workspace_menu_open(
                                &surfaces,
                                false,
                                &mut workspace_menu_open,
                                &mut workspace_menu_opened_at,
                            );
                        }
                        "shell:toggle-left-overlay" => {
                            left_visible = !left_visible;
                            if let Some(s) = surfaces.get("left") {
                                s.set_visible(left_visible);
                            }
                            let cur_ry = rail_y_phys.get();
                            let rh = (work_bottom_phys.get() - cur_ry).max((420.0 * scale).round() as i32);
                            sync_shell_box(&surfaces, &mut avatar_fairy, left_visible, right_visible, hotbar_visible, winstrip_visible, cur_ry, rh, left_w_phys, right_w_phys, true);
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
                        "app:title" => {
                            if let Some(t) = v.get("title").and_then(|x| x.as_str()).map(|s| s.trim()).filter(|s| !s.is_empty()) {
                                if let Some(role) = resolve_surface_role(&v, sender_wid, &surfaces, &win_to_role) {
                                    if let Some(s) = surfaces.get(&role) {
                                        s.window.set_title(t);
                                    }
                                }
                            }
                        }
                        "app:navigate-local" => {
                            if let Some(u) = v.get("url").and_then(|x| x.as_str()).map(|s| s.trim()) {
                                if let Some(role) = resolve_surface_role(&v, sender_wid, &surfaces, &win_to_role) {
                                    if let Some(s) = surfaces.get(&role) {
                                        let _ = s.webview.load_url(u);
                                        native_app_urls.insert(role, u.to_string());
                                    }
                                }
                            }
                        }
                        "app:open-in-browser" => {
                            if let Some(u) = v.get("url").and_then(|x| x.as_str()).map(|s| s.trim()) {
                                let low = u.to_ascii_lowercase();
                                if is_safe_launch_target(u)
                                    && (low.starts_with("http://") || low.starts_with("https://"))
                                {
                                    open_browser(&mut native_browser, u, "human", left_visible);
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
                                set_radial_open(&surfaces, &mut avatar_fairy, false, 0);
                            } else if typ == "command-center:run" {
                                set_command_center_open(
                                    &surfaces,
                                    false,
                                    &mut command_center_open,
                                    &mut command_center_opened_at,
                                );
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
                let _ = &right_rail_ctx;
                #[cfg(windows)]
                win32_ops::appbar::unregister_all();
            }
            _ => {}
        }
    });
}

#[cfg(test)]
mod drawer_tab_tests {
    use super::*;

    #[test]
    fn drawer_drag_math_left_and_right_click_and_pull() {
        let (px, tx, prog, moved) = compute_drawer_drag_frame("left", 10, 14, false, 0, 1920, 288, 26);
        assert!(!moved);
        assert!(prog < 0.05);
        assert!(px <= 0 && tx >= 0);
        assert!(resolve_drawer_drag_release(false, moved, prog));

        let (px2, tx2, prog2, moved2) = compute_drawer_drag_frame("left", 10, 90, false, 0, 1920, 288, 26);
        assert!(moved2);
        assert_eq!(px2, -288 + 80);
        assert_eq!(tx2, 80);
        assert!(resolve_drawer_drag_release(false, moved2, prog2));

        let (_, _, prog3, moved3) = compute_drawer_drag_frame("left", 288, 120, true, 0, 1920, 288, 26);
        assert!(moved3);
        assert!(!resolve_drawer_drag_release(true, moved3, prog3));

        let (rpx, rtx, rprog, rmoved) = compute_drawer_drag_frame("right", 1910, 1810, false, 0, 1920, 432, 26);
        assert!(rmoved);
        assert_eq!(rpx, 1920 - 100);
        assert_eq!(rtx, 1920 - 100 - 26);
        assert!(resolve_drawer_drag_release(false, rmoved, rprog));

        let (_, _, rprog_click, rmoved_click) =
            compute_drawer_drag_frame("right", 1480, 1482, true, 0, 1920, 432, 26);
        assert!(!rmoved_click);
        assert!(!resolve_drawer_drag_release(true, rmoved_click, rprog_click));
    }

    #[test]
    fn native_nav_and_surfaces_use_obsidian_darkglass_tokens() {
        assert_eq!(OBSIDIAN_CANVAS_BG_RGBA, (7, 8, 11, 255));
        assert_eq!(OBSIDIAN_SURFACE_BG_RGBA, (9, 11, 16, 255));
        assert!(NATIVE_NAV_BAR_CSS.contains("#090b10"));
        assert!(NATIVE_NAV_BAR_CSS.contains("#141824"));
        assert!(NATIVE_NAV_BAR_CSS.contains("#38bdf8"));
        assert!(NATIVE_NAV_BAR_CSS.contains("border-radius:6px"));
        assert!(NATIVE_NAV_BAR_CSS.contains(":focus-visible"));
        assert!(NATIVE_NAV_BAR_CSS.contains("prefers-reduced-motion:reduce"));
        assert!(NATIVE_NAV_BAR_CSS.contains("data-reduce-motion=\"true\""));
        assert!(!NATIVE_NAV_BAR_CSS.contains("-apple-system"));
        assert!(!NATIVE_NAV_BAR_CSS.to_ascii_lowercase().contains("aether"));
    }
}
