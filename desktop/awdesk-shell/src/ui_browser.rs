/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native WebView2 / WebKitGTK AitherBrowser multi-tab window (`awdesk-shell`).

use crate::bridge::build_awdesk_init_script_with_cap;
use crate::browser_engines;
use crate::browser_extensions;
use crate::browser_parity;
use crate::daemon::{aither_home, now_unix, BrowserApiState, BrowserTabMeta};
use crate::ui_gui::{
    base_webview_zoom, build_aither_window_icon, build_window_webview, ManagedSurface, UserEvent,
};
#[cfg(windows)]
use crate::win32_ops;
use serde_json::{json, Value};

#[allow(unused_imports)]
pub(crate) use crate::browser_parity::{
    is_openaw_url, is_self_chrome_app_url, resolve_smart_pane_posture, SmartPaneOverride,
    SmartPanePosture,
};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tao::dpi::{PhysicalPosition, PhysicalSize};
use tao::event_loop::{EventLoopProxy, EventLoopWindowTarget};
use tao::window::{Window, WindowBuilder, WindowId};
use wry::{PageLoadEvent, Rect, WebContext, WebView, WebViewBuilder};

#[cfg(windows)]
use tao::platform::windows::{WindowBuilderExtWindows, WindowExtWindows};

const BROWSER_CHROME_DIP: f64 = 92.0;
const BROWSER_RAIL_COLLAPSED_DIP: f64 = 56.0;
const BROWSER_BG_RGBA: (u8, u8, u8, u8) = (7, 8, 11, 255);
const BROWSER_MENU_BG_RGBA: (u8, u8, u8, u8) = (12, 14, 19, 255);

pub(crate) struct BrowserTab {
    pub(crate) id: u64,
    pub(crate) url: String,
    pub(crate) title: String,
    pub(crate) profile: String,
    pub(crate) pinned: bool,
    pub(crate) webview: WebView,
}

pub(crate) struct PopoutBrowserWindow {
    pub(crate) window: Window,
    pub(crate) webview: WebView,
}

pub(crate) struct NativeBrowserWindow {
    pub(crate) window: Window,
    #[cfg(target_os = "linux")]
    pub(crate) gtk_scrolled: gtk::ScrolledWindow,
    #[cfg(target_os = "linux")]
    pub(crate) gtk_fixed: gtk::Fixed,
    pub(crate) chrome: WebView,
    pub(crate) rail: Option<WebView>,
    pub(crate) rail_open: bool,
    pub(crate) pref_rail_open: bool,
    pub(crate) rail_auto_collapsed: bool,
    pub(crate) rail_session_override: browser_parity::SmartPaneOverride,
    pub(crate) rail_collapsed: bool,
    pub(crate) rail_width_dip: u32,
    pub(crate) sidecar_width_dip: u32,
    pub(crate) terminal_height_dip: u32,
    pub(crate) ui_density: String,
    pub(crate) stages: browser_parity::BrowserStagesStore,
    pub(crate) bookmarks_bar_open: bool,
    pub(crate) closed_tabs: Vec<(String, String)>,
    pub(crate) sidecar: Option<WebView>,
    pub(crate) terminal: Option<WebView>,
    pub(crate) terminal_open: bool,
    pub(crate) rails_docked: bool,
    pub(crate) menu_popup: Option<ManagedSurface>,
    pub(crate) menu_open: bool,
    pub(crate) menu_mode: String,
    pub(crate) menu_opened_at: Option<Instant>,
    pub(crate) sidecar_open: bool,
    pub(crate) pref_sidecar_open: bool,
    pub(crate) sidecar_auto_hidden: bool,
    pub(crate) sidecar_session_override: browser_parity::SmartPaneOverride,
    pub(crate) split_open: bool,
    pub(crate) split_tab_id: Option<u64>,
    pub(crate) sidecar_ctx: Option<WebContext>,
    pub(crate) agent_ctx: Option<WebContext>,
    pub(crate) private_ctx: Option<WebContext>,
    pub(crate) private_dir: PathBuf,
    pub(crate) tabs: Vec<BrowserTab>,
    pub(crate) popouts: Vec<PopoutBrowserWindow>,
    pub(crate) active_tab_id: u64,
    pub(crate) next_tab_id: u64,
    pub(crate) zoom_pct: i32,
    pub(crate) scale: f64,
    pub(crate) chrome_h_dip: u32,
    pub(crate) chrome_h_phys: u32,
    pub(crate) port: u16,
    pub(crate) proxy: EventLoopProxy<UserEvent>,
}

impl Drop for NativeBrowserWindow {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.private_dir);
    }
}

pub(crate) fn normalize_browser_profile(profile: &str) -> &'static str {
    if profile.eq_ignore_ascii_case("agent") {
        "agent"
    } else if profile.eq_ignore_ascii_case("private") || profile.eq_ignore_ascii_case("inprivate") {
        "private"
    } else {
        "human"
    }
}

pub(crate) fn resolve_aither_url(raw: &str, port: u16) -> String {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.chars().any(|c| c.is_control()) {
        return format!("http://127.0.0.1:{port}/aither-page/start");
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
        } else if p == "ui-host" || p.starts_with("ui-host?") {
            let orig_rest = &trimmed["aither://".len()..];
            let raw_id = crate::command_center::extract_query_param(orig_rest, "id");
            if let Some(clean_id) = crate::ui_host::sanitize_surface_id(&raw_id) {
                return format!("http://127.0.0.1:{port}/aither-page/ui-host?id={clean_id}");
            }
            return format!("http://127.0.0.1:{port}/aither-page/ui-host");
        } else if p.starts_with("start") || p.starts_with("newtab") || p.is_empty() {
            return format!("http://127.0.0.1:{port}/aither-page/start");
        } else if p.starts_with("openaw") {
            return browser_parity::OPENAW_HOME_URL.to_string();
        } else if p.starts_with("agy") || p.starts_with("agents") {
            return browser_parity::AGY_HUB_URL.to_string();
        } else if p.starts_with("eusyra") || p.starts_with("iris") {
            return browser_parity::EUSYRA_URL.to_string();
        } else if p.starts_with("one") {
            return "https://app.aitherium.com/one".to_string();
        } else if p.starts_with("mission") {
            return "http://127.0.0.1:9446".to_string();
        } else if p.starts_with("studio") {
            return "https://app.aitherium.com/studio?mode=media".to_string();
        } else {
            return format!("http://127.0.0.1:{port}/aither-page/start");
        }
    }
    if lower.starts_with("http://") || lower.starts_with("https://") {
        trimmed.to_string()
    } else {
        format!("http://127.0.0.1:{port}/aither-page/start")
    }
}

fn is_allowed_tab_navigation(url: &str) -> bool {
    let low = url.trim().to_ascii_lowercase();
    low.starts_with("http://")
        || low.starts_with("https://")
        || low == "about:blank"
        || low.starts_with("about:srcdoc")
        || low.starts_with("blob:")
        || low.starts_with("data:")
}

fn build_shortcut_init_script(profile_json: &str, tab_id: u64, is_chrome: bool) -> String {
    let header = if is_chrome {
        "window.__aitherChromeShortcutsInstalled = true;".to_string()
    } else {
        format!("window.__aitherTabProfile = {profile_json};\n  window.__aitherTabId = {tab_id};")
    };
    let guard_flag = if is_chrome {
        "__aitherChromeShortcutListenerInstalled"
    } else {
        "__aitherTabShortcutsInstalled"
    };
    format!(
        r#"(function(){{
  {header}
  if (window.{guard_flag}) return;
  window.{guard_flag} = true;
  window.addEventListener("keydown", function(e) {{
    if (!e.ctrlKey || !window.ipc || typeof window.ipc.postMessage !== "function") return;
    var k = String(e.key || "").toLowerCase();
    var act = "";
    var extra = {{}};
    if (e.shiftKey && k === "n") {{
      act = "new-tab";
      extra = {{ profile: "private", url: "aither://start" }};
    }} else if (e.shiftKey && k === "a") {{
      act = "open-tab-manager";
    }} else if (e.shiftKey && k === "t") {{
      act = "reopen-closed-tab";
    }} else if (e.shiftKey && k === "b") {{
      act = "toggle-bookmarks-bar";
    }} else if (!e.shiftKey && k === "b") {{
      act = "toggle-rail";
    }} else if (!e.shiftKey && k === "d") {{
      act = "toggle-bookmark";
    }} else if (k === "`") {{
      act = "toggle-terminal";
    }} else if (e.key === "Tab") {{
      act = e.shiftKey ? "prev-tab" : "next-tab";
    }} else if (k === "t") {{
      act = "new-tab";
      extra = {{ profile: window.__aitherTabProfile || "human", url: "aither://start" }};
    }} else if (k === "w") {{
      act = "close-tab";
    }} else if (k === "l") {{
      act = "focus-url";
    }} else if (k === "f") {{
      act = "open-find";
    }} else if (k === "=" || k === "+" || e.code === "Equal" || e.code === "NumpadAdd") {{
      act = "zoom-in";
    }} else if (k === "-" || k === "_" || e.code === "Minus" || e.code === "NumpadSubtract") {{
      act = "zoom-out";
    }} else if (k === "0" || e.code === "Digit0" || e.code === "Numpad0") {{
      act = "zoom-reset";
    }}
    if (act) {{
      e.preventDefault();
      e.stopPropagation();
      window.ipc.postMessage(JSON.stringify(Object.assign({{ type: "browser:shortcut", action: act }}, extra)));
    }}
  }}, true);
}})();"#
    )
}

pub(crate) fn build_tab_init_script(port: u16, profile: &str, tab_id: u64) -> String {
    let clean_profile = normalize_browser_profile(profile);
    let profile_json = serde_json::to_string(clean_profile).unwrap_or_else(|_| "\"human\"".to_string());
    let adblock_cfg = browser_parity::load_adblock();
    let adblock_js = browser_parity::build_adblock_init_script(&adblock_cfg, port);
    let shortcut_js = build_shortcut_init_script(&profile_json, tab_id, false);

    if clean_profile == "private" {
        return format!("{shortcut_js}\n{adblock_js}");
    }

    let page_ctx_js = browser_parity::build_this_page_extract_js(port);
    let host_js = browser_extensions::build_aither_host_init_script(port, clean_profile);
    let title_sync_js = format!(
        r#"(function(){{
  if (window.__aitherTabTitleHooked) return;
  window.__aitherTabTitleHooked = true;
  function sendTitle() {{
    try {{
      if (window.ipc && typeof window.ipc.postMessage === "function") {{
        window.ipc.postMessage(JSON.stringify({{
          type: "browser:tab-title",
          id: {tab_id},
          url: String(location.href || ""),
          title: String(document.title || "").slice(0, 256)
        }}));
      }}
    }} catch (_) {{}}
  }}
  document.addEventListener("DOMContentLoaded", sendTitle, {{ once: true }});
  window.addEventListener("load", sendTitle, {{ once: true }});
  if (document.readyState !== "loading") sendTitle();
}})();"#
    );

    if clean_profile == "human" {
        let ext_js = browser_extensions::build_extensions_init_script();
        if !ext_js.is_empty() {
            return format!("{shortcut_js}\n{adblock_js}\n{page_ctx_js}\n{host_js}\n{title_sync_js}\n{ext_js}");
        }
    }
    format!("{shortcut_js}\n{adblock_js}\n{page_ctx_js}\n{host_js}\n{title_sync_js}")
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
    let low = url.trim().to_ascii_lowercase();
    if low.contains("/aither-page/extensions") {
        return "Extensions".to_string();
    } else if low.contains("/aither-page/engines") {
        return "Engines".to_string();
    } else if low.contains("/aither-page/bookmarks") {
        return "Bookmarks".to_string();
    } else if low.contains("/aither-page/history") {
        return "History".to_string();
    } else if low.contains("/aither-page/downloads") {
        return "Downloads".to_string();
    } else if low.contains("/aither-page/passwords") {
        return "Passwords".to_string();
    } else if low.contains("/aither-page/ui-host") {
        return "UI Host".to_string();
    } else if low.contains("/aither-page/start") {
        return "Obsidian Start".to_string();
    }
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

    fn effective_rail_dip(&self) -> f64 {
        if !self.rail_open {
            0.0
        } else if self.rail_collapsed {
            BROWSER_RAIL_COLLAPSED_DIP
        } else {
            self.rail_width_dip.clamp(180, 420) as f64
        }
    }

    fn active_tab_url(&self) -> &str {
        self.tabs
            .iter()
            .find(|t| t.id == self.active_tab_id)
            .map(|t| t.url.as_str())
            .unwrap_or("")
    }

    pub(crate) fn apply_smart_pane_posture(&mut self, api: &Arc<Mutex<BrowserApiState>>) -> bool {
        let active_url = self.active_tab_url().to_string();
        let posture = browser_parity::resolve_smart_pane_posture(
            &active_url,
            self.pref_rail_open,
            self.pref_sidecar_open,
            self.rail_session_override,
            self.sidecar_session_override,
        );
        let changed = self.rail_open != posture.rail_open
            || self.sidecar_open != posture.sidecar_open
            || self.rail_auto_collapsed != posture.rail_auto_collapsed
            || self.sidecar_auto_hidden != posture.sidecar_auto_hidden;
        self.rail_open = posture.rail_open;
        self.rail_auto_collapsed = posture.rail_auto_collapsed;
        self.sidecar_open = posture.sidecar_open;
        self.sidecar_auto_hidden = posture.sidecar_auto_hidden;
        if self.rail_open {
            self.ensure_rail();
        }
        if self.sidecar_open {
            self.ensure_sidecar(api);
        }
        changed
    }

    fn persist_layout(&self) {
        let mut cfg = browser_parity::load_browser_layout();
        cfg.rail_open = self.pref_rail_open;
        cfg.rail_collapsed = self.rail_collapsed;
        cfg.rail_width = self.rail_width_dip.clamp(180, 420);
        cfg.sidecar_width = self.sidecar_width_dip.clamp(280, 640);
        cfg.terminal_height = self.terminal_height_dip.clamp(140, 640);
        cfg.bookmarks_bar_open = self.bookmarks_bar_open;
        cfg.ui_density = self.ui_density.clone();
        browser_parity::save_browser_layout(&cfg);
    }

    fn snapshot_active_stage(&mut self) {
        let saved: Vec<browser_parity::SavedStageTab> = self
            .tabs
            .iter()
            .filter(|t| t.profile != "private")
            .map(|t| browser_parity::SavedStageTab {
                url: t.url.clone(),
                title: t.title.clone(),
                profile: t.profile.clone(),
                pinned: t.pinned,
            })
            .collect();
        let active_idx = self
            .tabs
            .iter()
            .filter(|t| t.profile != "private")
            .position(|t| t.id == self.active_tab_id)
            .unwrap_or(0);
        if let Some(st) = self
            .stages
            .stages
            .iter_mut()
            .find(|s| s.id == self.stages.active_id)
        {
            if !saved.is_empty() {
                st.tabs = saved;
                st.active_index = active_idx;
            }
        }
        browser_parity::save_stages(&self.stages);
    }

    #[cfg(target_os = "linux")]
    fn apply_child_bounds(&self, wv: &WebView, r: browser_parity::BrowserLayoutRect) {
        use gtk::prelude::*;
        use wry::dpi::{LogicalPosition, LogicalSize};
        use wry::WebViewExtUnix;

        let w_dip = r.w.max(1);
        let h_dip = r.h.max(1);
        let widget = wv.webview();
        widget.set_size_request(w_dip as i32, h_dip as i32);
        self.gtk_fixed.move_(&widget, r.x, r.y);
        let _ = wv.set_bounds(Rect {
            position: LogicalPosition::new(r.x, r.y).into(),
            size: LogicalSize::new(w_dip, h_dip).into(),
        });
    }

    #[cfg(not(target_os = "linux"))]
    fn apply_child_bounds(&self, wv: &WebView, r: browser_parity::BrowserLayoutRect) {
        let _ = wv.set_bounds(Rect {
            position: PhysicalPosition::new(r.x, r.y).into(),
            size: PhysicalSize::new(r.w.max(1), r.h.max(1)).into(),
        });
    }

    fn apply_pane_rects(&self, rects: browser_parity::BrowserPaneRects, split_id: Option<u64>) {
        let base_zoom = base_webview_zoom();
        let tab_zoom = base_zoom * ((self.zoom_pct as f64) / 100.0);

        let _ = self.chrome.zoom(base_zoom);
        self.apply_child_bounds(&self.chrome, rects.chrome);

        if let Some(ref rl) = self.rail {
            let _ = rl.zoom(base_zoom);
            let _ = rl.set_visible(self.rail_open);
            if let Some(rr) = rects.rail {
                self.apply_child_bounds(rl, rr);
            }
        }
        if let Some(ref sc) = self.sidecar {
            let _ = sc.zoom(base_zoom);
            let _ = sc.set_visible(self.sidecar_open);
            if let Some(sr) = rects.sidecar {
                self.apply_child_bounds(sc, sr);
            }
        }
        if let Some(ref tm) = self.terminal {
            let _ = tm.zoom(base_zoom);
            let _ = tm.set_visible(self.terminal_open);
            if let Some(tr) = rects.terminal {
                self.apply_child_bounds(tm, tr);
            }
        }

        for t in &self.tabs {
            let is_active = t.id == self.active_tab_id;
            let is_split = split_id == Some(t.id);
            let _ = t.webview.set_visible(is_active || is_split);
            if is_active {
                let _ = t.webview.zoom(tab_zoom);
                self.apply_child_bounds(&t.webview, rects.active_tab);
            } else if is_split {
                let _ = t.webview.zoom(tab_zoom);
                if let Some(spr) = rects.split_tab {
                    self.apply_child_bounds(&t.webview, spr);
                }
            }
        }
    }

    #[cfg(target_os = "linux")]
    pub(crate) fn layout_logical(&self, w_dip: u32, h_dip: u32) {
        use gtk::prelude::*;

        let split_id = self.resolved_split_tab();
        let rects = browser_parity::compute_browser_pane_rects(browser_parity::BrowserPaneLayoutInput {
            win_w: w_dip,
            win_h: h_dip,
            min_win_w: 320,
            scale: 1.0,
            chrome_h: self.chrome_h_dip,
            min_chrome_h: BROWSER_CHROME_DIP.ceil() as u32,
            rail_open: self.rail_open,
            rail_dip: self.effective_rail_dip(),
            sidecar_open: self.sidecar_open,
            sidecar_width_dip: self.sidecar_width_dip,
            terminal_open: self.terminal_open,
            terminal_height_dip: self.terminal_height_dip,
            split_open: split_id.is_some(),
        });
        self.gtk_fixed
            .set_size_request(rects.container_w as i32, rects.container_h as i32);
        self.apply_pane_rects(rects, split_id);
    }

    pub(crate) fn layout(&self, w_in: u32, h_in: u32) {
        #[cfg(target_os = "linux")]
        {
            use gtk::prelude::*;
            let live_scale = self.window.scale_factor().max(1.0);
            let alloc = self.gtk_scrolled.allocation();
            let (win_w_dip, win_h_dip) = if alloc.width() > 1 && alloc.height() > 1 {
                (alloc.width() as u32, alloc.height() as u32)
            } else {
                (
                    ((w_in as f64) / live_scale).round().max(320.0) as u32,
                    ((h_in as f64) / live_scale).round().max(240.0) as u32,
                )
            };
            self.layout_logical(win_w_dip, win_h_dip);
        }
        #[cfg(not(target_os = "linux"))]
        {
            let live_scale = self.window.scale_factor().max(1.0);
            let min_ch = (BROWSER_CHROME_DIP * live_scale).ceil() as u32;
            let split_id = self.resolved_split_tab();
            let rects = browser_parity::compute_browser_pane_rects(browser_parity::BrowserPaneLayoutInput {
                win_w: w_in,
                win_h: h_in,
                min_win_w: 480,
                scale: live_scale,
                chrome_h: self.chrome_h_phys,
                min_chrome_h: min_ch,
                rail_open: self.rail_open,
                rail_dip: self.effective_rail_dip(),
                sidecar_open: self.sidecar_open,
                sidecar_width_dip: self.sidecar_width_dip,
                terminal_open: self.terminal_open,
                terminal_height_dip: self.terminal_height_dip,
                split_open: split_id.is_some(),
            });
            self.apply_pane_rects(rects, split_id);
        }
    }

    pub(crate) fn sync_state(&self, api: &Arc<Mutex<BrowserApiState>>) {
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
        let tab_vals: Vec<Value> = self
            .tabs
            .iter()
            .map(|t| {
                json!({
                    "id": t.id,
                    "url": t.url,
                    "title": t.title,
                    "profile": t.profile,
                    "pinned": t.pinned,
                })
            })
            .collect();
        let payload = json!({
            "tabs": tab_vals,
            "activeTabId": self.active_tab_id,
            "railOpen": self.rail_open,
            "railAutoCollapsed": self.rail_auto_collapsed,
            "railCollapsed": self.rail_collapsed,
            "railWidth": self.rail_width_dip,
            "bookmarksBarOpen": self.bookmarks_bar_open,
            "sidecarOpen": self.sidecar_open,
            "sidecarAutoHidden": self.sidecar_auto_hidden,
            "selfChromeApp": browser_parity::is_self_chrome_app_url(self.active_tab_url()),
            "splitOpen": self.split_open && self.resolved_split_tab().is_some(),
            "terminalOpen": self.terminal_open,
            "railsDocked": self.rails_docked,
            "zoomPct": self.zoom_pct,
            "uiDensity": self.ui_density,
            "stage": browser_parity::stages_summary_json(&self.stages),
            "adblock": browser_parity::adblock_status_json(&adblock_cfg),
        });
        let payload_s = serde_json::to_string(&payload).unwrap_or_else(|_| "{}".to_string());
        let js = format!("window.__setBrowserState && window.__setBrowserState({payload_s});");
        let _ = self.chrome.evaluate_script(&js);
        if let Some(ref rl) = self.rail {
            let rjs = format!("window.__setBrowserRailState && window.__setBrowserRailState({payload_s});");
            let _ = rl.evaluate_script(&rjs);
        }
    }

    pub(crate) fn open_tab(&mut self, profile: &str, url: &str, api: &Arc<Mutex<BrowserApiState>>) {
        self.open_tab_with_pin(profile, url, false, api);
    }

    pub(crate) fn open_tab_with_pin(
        &mut self,
        profile: &str,
        url: &str,
        pinned: bool,
        api: &Arc<Mutex<BrowserApiState>>,
    ) {
        let clean_profile = normalize_browser_profile(profile);
        let target = if url.trim().is_empty() {
            format!("http://127.0.0.1:{}/aither-page/start", self.port)
        } else {
            resolve_aither_url(url, self.port)
        };
        let target = target.as_str();
        let id = self.next_tab_id;
        self.next_tab_id += 1;

        let sz = self.window.inner_size();
        let live_scale = self.window.scale_factor().max(1.0);
        let min_ch = (BROWSER_CHROME_DIP * live_scale).ceil() as u32;
        let ch = self.chrome_h_phys.max(min_ch);
        let sw = if self.sidecar_open {
            (((self.sidecar_width_dip.clamp(280, 640) as f64) * live_scale).round() as u32)
                .min(sz.width.max(480) / 2)
        } else {
            0
        };
        let cw = sz.width.max(480).saturating_sub(sw);
        let ch_body = sz.height.max(ch + 160).saturating_sub(ch);

        let init_js = build_tab_init_script(self.port, clean_profile, id);
        let proxy_tab = self.proxy.clone();
        let proxy_nav = self.proxy.clone();
        let proxy_load = self.proxy.clone();
        let base_builder = match clean_profile {
            "agent" => {
                let ctx = self.agent_ctx.get_or_insert_with(|| {
                    let dir = aither_home().join("browser-profiles").join("agent");
                    let _ = std::fs::create_dir_all(&dir);
                    WebContext::new(Some(dir))
                });
                WebViewBuilder::with_web_context(ctx)
            }
            "private" => {
                let priv_dir = self.private_dir.clone();
                let ctx = self.private_ctx.get_or_insert_with(|| {
                    let _ = std::fs::create_dir_all(&priv_dir);
                    WebContext::new(Some(priv_dir))
                });
                WebViewBuilder::with_web_context(ctx)
            }
            _ => WebViewBuilder::new(),
        };
        let wv_builder = base_builder
            .with_incognito(clean_profile == "private")
            .with_background_color(BROWSER_BG_RGBA)
            .with_url(target)
            .with_initialization_script(&init_js)
            .with_ipc_handler(move |req| {
                let _ = proxy_tab.send_event(UserEvent::IpcMessage(req.body().to_string()));
            })
            .with_navigation_handler(move |nav_url| {
                let allowed = is_allowed_tab_navigation(&nav_url);
                if allowed && browser_engines::is_web_url(&nav_url) {
                    let msg = json!({
                        "type": "browser:tab-nav",
                        "id": id,
                        "url": nav_url,
                        "finished": false
                    });
                    let _ = proxy_nav.send_event(UserEvent::IpcMessage(msg.to_string()));
                }
                allowed
            })
            .with_on_page_load_handler(move |event, load_url| {
                if matches!(event, PageLoadEvent::Finished) && browser_engines::is_web_url(&load_url) {
                    let msg = json!({
                        "type": "browser:tab-nav",
                        "id": id,
                        "url": load_url,
                        "finished": true
                    });
                    let _ = proxy_load.send_event(UserEvent::IpcMessage(msg.to_string()));
                }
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
            let _ = wv.zoom(base_webview_zoom() * ((self.zoom_pct as f64) / 100.0));
            let _ = wv.focus();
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
                pinned,
                webview: wv,
            });
            self.active_tab_id = id;
            if self.split_open && self.split_tab_id.is_none() && prev_active != id {
                self.split_tab_id = Some(prev_active);
            }
            self.apply_smart_pane_posture(api);
            self.snapshot_active_stage();
            self.layout(sz.width, sz.height);
            self.sync_state(api);
        }
    }

    pub(crate) fn pin_tab(&mut self, id: u64, api: &Arc<Mutex<BrowserApiState>>) {
        let tid = if id > 0 { id } else { self.active_tab_id };
        if let Some(pos) = self.tabs.iter().position(|t| t.id == tid) {
            let next_pin = !self.tabs[pos].pinned;
            let mut tab = self.tabs.remove(pos);
            tab.pinned = next_pin;
            let insert_at = self.tabs.iter().filter(|t| t.pinned).count();
            self.tabs.insert(insert_at, tab);
            self.snapshot_active_stage();
            self.sync_state(api);
        }
    }

    pub(crate) fn reorder_tab(&mut self, from_id: u64, to_id: u64, api: &Arc<Mutex<BrowserApiState>>) {
        if from_id == to_id || from_id == 0 || to_id == 0 {
            return;
        }
        let Some(from_idx) = self.tabs.iter().position(|t| t.id == from_id) else {
            return;
        };
        let Some(to_idx) = self.tabs.iter().position(|t| t.id == to_id) else {
            return;
        };
        if self.tabs[from_idx].pinned != self.tabs[to_idx].pinned {
            return;
        }
        let tab = self.tabs.remove(from_idx);
        let dest = to_idx.min(self.tabs.len());
        self.tabs.insert(dest, tab);
        self.snapshot_active_stage();
        self.sync_state(api);
    }

    pub(crate) fn close_other_tabs(&mut self, keep_id: u64, api: &Arc<Mutex<BrowserApiState>>) {
        let keep = if keep_id > 0 { keep_id } else { self.active_tab_id };
        let to_close: Vec<u64> = self
            .tabs
            .iter()
            .filter(|t| t.id != keep && !t.pinned)
            .map(|t| t.id)
            .collect();
        for tid in to_close {
            if self.tabs.len() > 1 {
                self.close_tab(tid, api);
            }
        }
    }

    pub(crate) fn close_all_unpinned(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        let to_close: Vec<u64> = self
            .tabs
            .iter()
            .filter(|t| !t.pinned)
            .map(|t| t.id)
            .collect();
        let has_pinned = self.tabs.iter().any(|t| t.pinned);
        if !has_pinned {
            let keep = self.active_tab_id;
            for tid in to_close {
                if tid != keep && self.tabs.len() > 1 {
                    self.close_tab(tid, api);
                }
            }
            self.navigate_active("aither://start", api);
            return;
        }
        for tid in to_close {
            if self.tabs.len() > 1 {
                self.close_tab(tid, api);
            }
        }
    }

    pub(crate) fn switch_stage(&mut self, target_stage_id: &str, api: &Arc<Mutex<BrowserApiState>>) {
        if target_stage_id == self.stages.active_id {
            return;
        }
        if !self.stages.stages.iter().any(|s| s.id == target_stage_id) {
            return;
        }
        self.snapshot_active_stage();
        self.stages.active_id = target_stage_id.to_string();
        browser_parity::save_stages(&self.stages);
        let saved_tabs = self
            .stages
            .stages
            .iter()
            .find(|s| s.id == self.stages.active_id)
            .map(|s| (s.tabs.clone(), s.active_index))
            .unwrap_or_else(|| (Vec::new(), 0));
        for old in self.tabs.drain(..) {
            let _ = old.webview.set_visible(false);
        }
        self.split_open = false;
        self.split_tab_id = None;
        if saved_tabs.0.is_empty() {
            self.open_tab_with_pin("human", "aither://start", false, api);
        } else {
            let mut opened_ids = Vec::new();
            for st in &saved_tabs.0 {
                self.open_tab_with_pin(&st.profile, &st.url, st.pinned, api);
                opened_ids.push(self.active_tab_id);
            }
            if let Some(&want_id) = opened_ids.get(saved_tabs.1) {
                self.switch_tab(want_id, api);
            }
        }
        self.sync_state(api);
    }

    pub(crate) fn create_stage(&mut self, name: &str, workspace: &str, api: &Arc<Mutex<BrowserApiState>>) {
        self.snapshot_active_stage();
        let created = browser_parity::create_stage_in(&mut self.stages, name, workspace);
        browser_parity::save_stages(&self.stages);
        for old in self.tabs.drain(..) {
            let _ = old.webview.set_visible(false);
        }
        self.split_open = false;
        self.split_tab_id = None;
        self.stages.active_id = created.id;
        self.open_tab_with_pin("human", "aither://start", false, api);
        self.sync_state(api);
    }

    pub(crate) fn rename_stage(&mut self, id: &str, name: &str, api: &Arc<Mutex<BrowserApiState>>) {
        let clean = name.trim();
        if clean.is_empty() {
            return;
        }
        if let Some(s) = self.stages.stages.iter_mut().find(|x| x.id == id) {
            s.name = clean.chars().take(40).collect();
            browser_parity::save_stages(&self.stages);
            self.sync_state(api);
        }
    }

    pub(crate) fn assign_stage_workspace(&mut self, id: &str, workspace: &str, api: &Arc<Mutex<BrowserApiState>>) {
        let clean: String = workspace
            .trim()
            .chars()
            .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
            .take(48)
            .collect();
        if let Some(s) = self.stages.stages.iter_mut().find(|x| x.id == id) {
            s.workspace = clean;
            browser_parity::save_stages(&self.stages);
            self.sync_state(api);
        }
    }

    pub(crate) fn delete_stage(&mut self, id: &str, api: &Arc<Mutex<BrowserApiState>>) {
        if self.stages.stages.len() <= 1 {
            return;
        }
        let deleting_active = self.stages.active_id == id;
        self.stages.stages.retain(|s| s.id != id);
        if deleting_active {
            let next_id = self.stages.stages[0].id.clone();
            self.stages.active_id = "__deleted__".to_string();
            self.switch_stage(&next_id, api);
        } else {
            browser_parity::save_stages(&self.stages);
            self.sync_state(api);
        }
    }

    pub(crate) fn cycle_tab(&mut self, delta: isize, api: &Arc<Mutex<BrowserApiState>>) {
        if self.tabs.len() < 2 {
            return;
        }
        let cur_idx = self
            .tabs
            .iter()
            .position(|t| t.id == self.active_tab_id)
            .unwrap_or(0) as isize;
        let len = self.tabs.len() as isize;
        let next_idx = ((cur_idx + delta) % len + len) % len;
        let next_id = self.tabs[next_idx as usize].id;
        self.switch_tab(next_id, api);
    }

    pub(crate) fn switch_tab(&mut self, id: u64, api: &Arc<Mutex<BrowserApiState>>) {
        if self.tabs.iter().any(|t| t.id == id) {
            if self.split_open && self.active_tab_id != id {
                self.split_tab_id = Some(self.active_tab_id);
            }
            self.active_tab_id = id;
            self.apply_smart_pane_posture(api);
            let sz = self.window.inner_size();
            self.layout(sz.width, sz.height);
            if let Some(t) = self.tabs.iter().find(|t| t.id == id) {
                let _ = t.webview.focus();
            }
            self.sync_state(api);
        }
    }

    pub(crate) fn close_tab(&mut self, id: u64, api: &Arc<Mutex<BrowserApiState>>) {
        if self.tabs.len() <= 1 {
            self.window.set_visible(false);
            return;
        }
        if let Some(pos) = self.tabs.iter().position(|t| t.id == id) {
            let removed = self.tabs.remove(pos);
            let _ = removed.webview.set_visible(false);
            if removed.profile != "private" && !removed.url.is_empty() {
                self.closed_tabs.push((removed.profile.clone(), removed.url.clone()));
                if self.closed_tabs.len() > 24 {
                    self.closed_tabs.remove(0);
                }
            }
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
            self.apply_smart_pane_posture(api);
            let sz = self.window.inner_size();
            self.layout(sz.width, sz.height);
            self.sync_state(api);
        }
    }

    pub(crate) fn navigate_active(&mut self, url: &str, api: &Arc<Mutex<BrowserApiState>>) {
        let resolved = resolve_aither_url(url, self.port);
        if let Some(t) = self.tabs.iter_mut().find(|t| t.id == self.active_tab_id) {
            t.url = resolved.clone();
            t.title = tab_title_from_url(&resolved);
            if t.profile != "private" {
                browser_engines::record_history(&t.url, &t.title, &t.profile);
            }
            let _ = t.webview.load_url(&resolved);
        }
        if self.apply_smart_pane_posture(api) {
            let sz = self.window.inner_size();
            self.layout(sz.width, sz.height);
        }
        self.sync_state(api);
    }

    fn apply_zoom(&self) {
        let tab_zoom = base_webview_zoom() * ((self.zoom_pct as f64) / 100.0);
        for t in &self.tabs {
            let _ = t.webview.zoom(tab_zoom);
        }
        for p in &self.popouts {
            let _ = p.webview.zoom(tab_zoom);
        }
    }

    pub(crate) fn adjust_zoom(&mut self, delta: i32) {
        self.zoom_pct = (self.zoom_pct + delta).clamp(50, 225);
        self.apply_zoom();
    }

    pub(crate) fn find_in_active(&self, query: &str, backward: bool) {
        if query.trim().is_empty() {
            return;
        }
        let q = serde_json::to_string(query).unwrap_or_else(|_| "\"\"".to_string());
        let back = if backward { "true" } else { "false" };
        self.eval_active(&format!(
            "window.find({q}, false, {back}, true, false, true, false);"
        ));
    }

    pub(crate) fn eval_active(&self, js: &str) {
        if let Some(t) = self.tabs.iter().find(|t| t.id == self.active_tab_id) {
            let _ = t.webview.evaluate_script(js);
        }
    }

    fn ensure_sidecar(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        if self.sidecar.is_some() {
            return;
        }
        let sidecar_cap = api
            .lock()
            .ok()
            .map(|b| b.sidecar_cap.clone())
            .filter(|s| !s.is_empty());
        let ext_sidepanel = aither_home()
            .join("awconnect")
            .join("current")
            .join("sidepanel.html")
            .is_file();
        let sidecar_url = if ext_sidepanel {
            format!("http://127.0.0.1:{}/awconnect-ext/sidepanel.html", self.port)
        } else {
            format!("http://127.0.0.1:{}/right", self.port)
        };
        let sidecar_init =
            build_awdesk_init_script_with_cap("browser-sidecar", self.port, sidecar_cap.as_deref());
        let proxy_sc = self.proxy.clone();
        let sz = self.window.inner_size();
        let live_scale = self.window.scale_factor().max(1.0);
        let min_ch = (BROWSER_CHROME_DIP * live_scale).ceil() as u32;
        let ch = self.chrome_h_phys.max(min_ch);
        let w = sz.width.max(480);
        let sw = ((self.sidecar_width_dip.clamp(280, 640) as f64 * live_scale).round() as u32).min(w / 2);
        let content_w = w.saturating_sub(sw);
        let content_h = sz.height.max(ch + 160).saturating_sub(ch);

        crate::log_startup(&format!(
            "AitherBrowser lazy sidecar: url={sidecar_url} isolated_ctx=awconnect-sidecar-browser"
        ));
        let sc_ctx = self.sidecar_ctx.get_or_insert_with(|| {
            let dir = aither_home()
                .join("browser-profiles")
                .join("awconnect-sidecar-browser");
            let _ = std::fs::create_dir_all(&dir);
            WebContext::new(Some(dir))
        });
        let sidecar_builder = WebViewBuilder::with_web_context(sc_ctx)
            .with_background_color(BROWSER_BG_RGBA)
            .with_url(&sidecar_url)
            .with_initialization_script(&sidecar_init)
            .with_bounds(Rect {
                position: PhysicalPosition::new(content_w as i32, ch as i32).into(),
                size: PhysicalSize::new(sw, content_h).into(),
            })
            .with_ipc_handler(move |req| {
                let _ = proxy_sc.send_event(UserEvent::IpcMessage(req.body().to_string()));
            });
        #[cfg(target_os = "linux")]
        let sc_res = build_browser_child(sidecar_builder, &self.window, &self.gtk_fixed);
        #[cfg(not(target_os = "linux"))]
        let sc_res = build_browser_child(sidecar_builder, &self.window);
        if let Ok(sc) = sc_res {
            let _ = sc.zoom(base_webview_zoom());
            self.sidecar = Some(sc);
            self.layout(sz.width, sz.height);
        }
    }

    pub(crate) fn toggle_sidecar(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        let next = !self.sidecar_open;
        self.sidecar_open = next;
        self.sidecar_auto_hidden = false;
        if browser_parity::is_openaw_url(self.active_tab_url()) {
            self.sidecar_session_override = if next {
                browser_parity::SmartPaneOverride::Open
            } else {
                browser_parity::SmartPaneOverride::Auto
            };
        } else {
            self.pref_sidecar_open = next;
            self.sidecar_session_override = browser_parity::SmartPaneOverride::Auto;
        }
        if self.sidecar_open {
            self.ensure_sidecar(api);
        }
        let sz = self.window.inner_size();
        self.layout(sz.width, sz.height);
        self.sync_state(api);
    }

    fn ensure_terminal(&mut self) {
        if self.terminal.is_some() {
            return;
        }
        let term_url = format!("http://127.0.0.1:{}/browser-terminal", self.port);
        let proxy_tm = self.proxy.clone();
        let sz = self.window.inner_size();
        let live_scale = self.window.scale_factor().max(1.0);
        let min_ch = (BROWSER_CHROME_DIP * live_scale).ceil() as u32;
        let ch = self.chrome_h_phys.max(min_ch);
        let w = sz.width.max(480);
        let sw = if self.sidecar_open {
            (((self.sidecar_width_dip.clamp(280, 640) as f64) * live_scale).round() as u32).min(w / 2)
        } else {
            0
        };
        let content_w = w.saturating_sub(sw);
        let content_h = sz.height.max(ch + 160).saturating_sub(ch);
        let term_h = (((self.terminal_height_dip.clamp(140, 640) as f64) * live_scale).round() as u32)
            .min(content_h / 2);
        let body_h = content_h.saturating_sub(term_h);

        let term_builder = WebViewBuilder::new()
            .with_background_color(BROWSER_BG_RGBA)
            .with_url(&term_url)
            .with_bounds(Rect {
                position: PhysicalPosition::new(0, (ch + body_h) as i32).into(),
                size: PhysicalSize::new(content_w, term_h).into(),
            })
            .with_ipc_handler(move |req| {
                let _ = proxy_tm.send_event(UserEvent::IpcMessage(req.body().to_string()));
            });
        #[cfg(target_os = "linux")]
        let tm_res = build_browser_child(term_builder, &self.window, &self.gtk_fixed);
        #[cfg(not(target_os = "linux"))]
        let tm_res = build_browser_child(term_builder, &self.window);
        if let Ok(tm) = tm_res {
            let _ = tm.zoom(base_webview_zoom());
            self.terminal = Some(tm);
            self.layout(sz.width, sz.height);
        }
    }

    fn ensure_rail(&mut self) {
        if self.rail.is_some() {
            return;
        }
        let rail_url = format!("http://127.0.0.1:{}/browser-rail", self.port);
        let proxy_rl = self.proxy.clone();
        let sz = self.window.inner_size();
        let live_scale = self.window.scale_factor().max(1.0);
        let min_ch = (BROWSER_CHROME_DIP * live_scale).ceil() as u32;
        let ch = self.chrome_h_phys.max(min_ch);
        let rw = ((self.effective_rail_dip().max(BROWSER_RAIL_COLLAPSED_DIP) * live_scale).round() as u32)
            .min(sz.width.max(480) / 3);
        let content_h = sz.height.max(ch + 160).saturating_sub(ch);

        let rail_builder = WebViewBuilder::new()
            .with_background_color(BROWSER_BG_RGBA)
            .with_url(&rail_url)
            .with_bounds(Rect {
                position: PhysicalPosition::new(0, ch as i32).into(),
                size: PhysicalSize::new(rw, content_h).into(),
            })
            .with_ipc_handler(move |req| {
                let _ = proxy_rl.send_event(UserEvent::IpcMessage(req.body().to_string()));
            });
        #[cfg(target_os = "linux")]
        let rl_res = build_browser_child(rail_builder, &self.window, &self.gtk_fixed);
        #[cfg(not(target_os = "linux"))]
        let rl_res = build_browser_child(rail_builder, &self.window);
        if let Ok(rl) = rl_res {
            let _ = rl.zoom(base_webview_zoom());
            self.rail = Some(rl);
            self.layout(sz.width, sz.height);
        }
    }

    pub(crate) fn toggle_rail(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        let next = !self.rail_open;
        self.rail_open = next;
        self.rail_auto_collapsed = false;
        if browser_parity::is_self_chrome_app_url(self.active_tab_url()) {
            self.rail_session_override = if next {
                browser_parity::SmartPaneOverride::Open
            } else {
                browser_parity::SmartPaneOverride::Auto
            };
        } else {
            self.pref_rail_open = next;
            self.rail_session_override = browser_parity::SmartPaneOverride::Auto;
            self.persist_layout();
        }
        if self.rail_open {
            self.ensure_rail();
        }
        let sz = self.window.inner_size();
        self.layout(sz.width, sz.height);
        self.sync_state(api);
    }

    pub(crate) fn toggle_rail_collapsed(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        if !self.rail_open {
            self.rail_open = true;
            self.rail_collapsed = false;
            self.rail_auto_collapsed = false;
            if browser_parity::is_self_chrome_app_url(self.active_tab_url()) {
                self.rail_session_override = browser_parity::SmartPaneOverride::Open;
            } else {
                self.pref_rail_open = true;
                self.rail_session_override = browser_parity::SmartPaneOverride::Auto;
            }
            self.ensure_rail();
        } else {
            self.rail_collapsed = !self.rail_collapsed;
        }
        self.persist_layout();
        let sz = self.window.inner_size();
        self.layout(sz.width, sz.height);
        self.sync_state(api);
    }

    pub(crate) fn resize_rail(&mut self, delta: i32, api: &Arc<Mutex<BrowserApiState>>) {
        self.rail_collapsed = false;
        let next = (self.rail_width_dip as i32 + delta).clamp(180, 420) as u32;
        self.rail_width_dip = next;
        self.persist_layout();
        let sz = self.window.inner_size();
        self.layout(sz.width, sz.height);
        self.sync_state(api);
    }

    pub(crate) fn set_density(&mut self, density: &str, api: &Arc<Mutex<BrowserApiState>>) {
        let low = density.trim().to_ascii_lowercase();
        if matches!(low.as_str(), "compact" | "cozy" | "comfortable") {
            self.ui_density = low;
            self.persist_layout();
            self.sync_state(api);
        }
    }

    pub(crate) fn toggle_bookmarks_bar(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        self.bookmarks_bar_open = !self.bookmarks_bar_open;
        self.persist_layout();
        let _ = self
            .chrome
            .evaluate_script("window.__handleBrowserShortcut && window.__handleBrowserShortcut('toggle-bookmarks-bar');");
        self.sync_state(api);
    }

    pub(crate) fn reopen_closed_tab(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        if let Some((prof, url)) = self.closed_tabs.pop() {
            self.open_tab(&prof, &url, api);
        }
    }

    pub(crate) fn toggle_terminal(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        self.terminal_open = !self.terminal_open;
        if self.terminal_open {
            self.ensure_terminal();
        }
        let sz = self.window.inner_size();
        self.layout(sz.width, sz.height);
        self.sync_state(api);
    }

    pub(crate) fn toggle_split(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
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
            self.open_tab("human", "aither://start", api);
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

    pub(crate) fn popout_tab(
        &mut self,
        elwt: &EventLoopWindowTarget<UserEvent>,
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
            .with_window_icon(build_aither_window_icon())
            .with_decorations(true)
            .with_resizable(true)
            .with_inner_size(PhysicalSize::new(w.max(640), h.max(480)))
            .build(elwt)
        else {
            return;
        };

        let init_js = build_tab_init_script(self.port, &profile, target_id);
        let proxy_pop = self.proxy.clone();
        let base_builder = match profile.as_str() {
            "agent" => {
                let ctx = self.agent_ctx.get_or_insert_with(|| {
                    let dir = aither_home().join("browser-profiles").join("agent");
                    let _ = std::fs::create_dir_all(&dir);
                    WebContext::new(Some(dir))
                });
                WebViewBuilder::with_web_context(ctx)
            }
            "private" => {
                let priv_dir = self.private_dir.clone();
                let ctx = self.private_ctx.get_or_insert_with(|| {
                    let _ = std::fs::create_dir_all(&priv_dir);
                    WebContext::new(Some(priv_dir))
                });
                WebViewBuilder::with_web_context(ctx)
            }
            _ => WebViewBuilder::new(),
        };
        let pop_builder = base_builder
            .with_incognito(profile == "private")
            .with_background_color(BROWSER_BG_RGBA)
            .with_url(&url)
            .with_initialization_script(&init_js)
            .with_ipc_handler(move |req| {
                let _ = proxy_pop.send_event(UserEvent::IpcMessage(req.body().to_string()));
            });
        if let Ok(wv) = build_window_webview(pop_builder, &win) {
            let _ = wv.zoom(base_webview_zoom() * ((self.zoom_pct as f64) / 100.0));
            self.popouts.push(PopoutBrowserWindow {
                window: win,
                webview: wv,
            });
            if self.tabs.len() > 1 {
                self.close_tab(target_id, api);
            }
        }
    }

    pub(crate) fn sync_adblock(&self, api: &Arc<Mutex<BrowserApiState>>) {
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

    pub(crate) fn close_menu(&mut self) {
        self.menu_open = false;
        self.menu_mode.clear();
        self.menu_opened_at = None;
        if let Some(ref mp) = self.menu_popup {
            mp.window.set_visible(false);
        }
        let _ = self
            .chrome
            .evaluate_script("window.__setBrowserMenuOpen && window.__setBrowserMenuOpen(false, '');");
    }

    pub(crate) fn menu_window_id(&self) -> Option<WindowId> {
        self.menu_popup.as_ref().map(|m| m.window.id())
    }

    pub(crate) fn handle_menu_focus_lost(&mut self) {
        if !self.menu_open {
            return;
        }
        let within_grace = self
            .menu_opened_at
            .map(|t| t.elapsed() < Duration::from_millis(250))
            .unwrap_or(false);
        #[cfg(windows)]
        let still_focused = self
            .menu_popup
            .as_ref()
            .map(|m| win32_ops::is_window_or_child_focused(m.window.hwnd()))
            .unwrap_or(false);
        #[cfg(not(windows))]
        let still_focused = false;
        if !within_grace && !still_focused {
            self.close_menu();
        }
    }

    pub(crate) fn open_menu_popup(
        &mut self,
        elwt: &EventLoopWindowTarget<UserEvent>,
        mode: &str,
        url: &str,
        tab_id: u64,
        anchor_x_dip: Option<f64>,
        anchor_y_dip: Option<f64>,
    ) {
        let live_scale = self.window.scale_factor().max(1.0);
        let (w_dip, h_dip) = match mode {
            "tab" => (208.0, 206.0),
            "stages" => (328.0, 390.0),
            "tabmanager" => (396.0, 470.0),
            _ => (272.0, 578.0),
        };
        let mw = (w_dip * live_scale).round() as i32;
        let mh = (h_dip * live_scale).round() as i32;
        let win_pos = self
            .window
            .outer_position()
            .unwrap_or(PhysicalPosition::new(100, 100));
        let inner = self.window.inner_size();
        let pad = (8.0 * live_scale).round() as i32;
        let (mx, my) = match mode {
            "tab" => {
                let ax = anchor_x_dip.unwrap_or(120.0);
                let ay = anchor_y_dip.unwrap_or(36.0);
                (
                    win_pos.x + (ax * live_scale).round() as i32,
                    win_pos.y + (ay * live_scale).round() as i32 + (4.0 * live_scale).round() as i32,
                )
            }
            "stages" => (
                win_pos.x + (30.0 * live_scale).round() as i32,
                win_pos.y + (42.0 * live_scale).round() as i32,
            ),
            "tabmanager" => (
                (win_pos.x + (inner.width as i32) - mw - (140.0 * live_scale).round() as i32)
                    .max(win_pos.x + pad),
                win_pos.y + (42.0 * live_scale).round() as i32,
            ),
            _ => (
                win_pos.x + (inner.width as i32) - mw - pad,
                win_pos.y + (self.chrome_h_phys as i32) + (4.0 * live_scale).round() as i32,
            ),
        };

        if self.menu_popup.is_none() {
            let mut wb = WindowBuilder::new()
                .with_title("AitherBrowser Menu")
                .with_decorations(false)
                .with_transparent(false)
                .with_always_on_top(true)
                .with_resizable(false)
                .with_visible(false)
                .with_inner_size(PhysicalSize::new(mw.max(1) as u32, mh.max(1) as u32))
                .with_position(PhysicalPosition::new(mx, my));
            #[cfg(windows)]
            {
                wb = wb.with_skip_taskbar(true).with_undecorated_shadow(true);
            }
            if let Ok(win) = wb.build(elwt) {
                #[cfg(windows)]
                {
                    let h = win.hwnd();
                    win32_ops::appbar::make_dock_toolwindow(h, false);
                    win32_ops::appbar::set_dark_window_backdrop(h);
                }
                let menu_url = format!("http://127.0.0.1:{}/browser-menu", self.port);
                let proxy_m = self.proxy.clone();
                let wv_builder = WebViewBuilder::new()
                    .with_background_color(BROWSER_MENU_BG_RGBA)
                    .with_url(&menu_url)
                    .with_ipc_handler(move |req| {
                        let _ = proxy_m.send_event(UserEvent::IpcMessage(req.body().to_string()));
                    });
                if let Ok(wv) = build_window_webview(wv_builder, &win) {
                    let _ = wv.zoom(base_webview_zoom());
                    self.menu_popup = Some(ManagedSurface {
                        window: win,
                        webview: wv,
                        transparent: false,
                    });
                }
            }
        }

        if let Some(ref mp) = self.menu_popup {
            mp.window.set_outer_position(PhysicalPosition::new(mx, my));
            mp.window
                .set_inner_size(PhysicalSize::new(mw.max(1) as u32, mh.max(1) as u32));
            #[cfg(windows)]
            win32_ops::appbar::set_exact_bounds(mp.window.hwnd(), mx, my, mw, mh);
            let _ = mp.webview.zoom(base_webview_zoom());
            let pinned_target = self
                .tabs
                .iter()
                .find(|t| t.id == tab_id)
                .map(|t| t.pinned)
                .unwrap_or(false);
            let tabs_json: Vec<Value> = self
                .tabs
                .iter()
                .map(|t| {
                    json!({
                        "id": t.id,
                        "url": t.url,
                        "title": t.title,
                        "profile": t.profile,
                        "pinned": t.pinned,
                    })
                })
                .collect();
            let closed_json: Vec<Value> = self
                .closed_tabs
                .iter()
                .rev()
                .map(|(prof, u)| json!({ "profile": prof, "url": u }))
                .collect();
            let payload = json!({
                "mode": mode,
                "url": url,
                "tabId": tab_id,
                "pinned": pinned_target,
                "zoomPct": self.zoom_pct,
                "uiDensity": self.ui_density,
                "stages": browser_parity::stages_summary_json(&self.stages),
                "tabs": tabs_json,
                "closedTabs": closed_json,
                "activeTabId": self.active_tab_id,
            });
            let js = format!(
                "window.__setBrowserMenuMode && window.__setBrowserMenuMode({});",
                serde_json::to_string(&payload).unwrap_or_else(|_| "{}".to_string())
            );
            let _ = mp.webview.evaluate_script(&js);
            mp.window.set_visible(true);
            mp.window.set_focus();
            self.menu_open = true;
            self.menu_mode = mode.to_string();
            self.menu_opened_at = Some(Instant::now());
            let mode_json = serde_json::to_string(mode).unwrap_or_else(|_| "\"main\"".to_string());
            let _ = self.chrome.evaluate_script(&format!(
                "window.__setBrowserMenuOpen && window.__setBrowserMenuOpen(true, {mode_json});"
            ));
        }
    }

    pub(crate) fn duplicate_tab(&mut self, tab_id: u64, api: &Arc<Mutex<BrowserApiState>>) {
        let tid = if tab_id > 0 { tab_id } else { self.active_tab_id };
        if let Some((url, prof)) = self
            .tabs
            .iter()
            .find(|t| t.id == tid)
            .map(|t| (t.url.clone(), t.profile.clone()))
        {
            self.open_tab(&prof, &url, api);
        }
    }

    pub(crate) fn reload_tab(&self, tab_id: u64) {
        let tid = if tab_id > 0 { tab_id } else { self.active_tab_id };
        if let Some(t) = self.tabs.iter().find(|t| t.id == tid) {
            let _ = t.webview.evaluate_script("location.reload();");
        }
    }

    #[allow(dead_code)]
    pub(crate) fn handle_scale_factor_changed(&mut self, new_scale: f64) {
        self.scale = new_scale.max(1.0);
        let eff_chrome_dip = (self.chrome_h_dip as f64).max(BROWSER_CHROME_DIP);
        self.chrome_h_phys = (eff_chrome_dip * self.scale).ceil() as u32;
        let base_zoom = base_webview_zoom();
        let _ = self.chrome.zoom(base_zoom);
        if let Some(ref sc) = self.sidecar {
            let _ = sc.zoom(base_zoom);
        }
        self.apply_zoom();
        let sz = self.window.inner_size();
        self.layout(sz.width, sz.height);
        let _ = self
            .chrome
            .evaluate_script("window.dispatchEvent(new Event('resize'));");
    }
}

pub(crate) fn spawn_native_browser(
    event_loop: &EventLoopWindowTarget<UserEvent>,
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

    let mut wb = WindowBuilder::new()
        .with_title("AitherBrowser")
        .with_window_icon(build_aither_window_icon())
        .with_decorations(false)
        .with_resizable(true)
        .with_inner_size(PhysicalSize::new(w.max(640) as u32, h.max(480) as u32))
        .with_position(PhysicalPosition::new(x, y));
    #[cfg(windows)]
    {
        wb = wb.with_undecorated_shadow(true);
    }
    let window = wb
        .build(event_loop)
        .map_err(|e| format!("Failed to build AitherBrowser window: {e}"))?;
    #[cfg(windows)]
    win32_ops::appbar::set_dark_window_backdrop(window.hwnd());

    let live_scale = window.scale_factor().max(scale).max(1.0);
    let inner = window.inner_size();
    let w = (inner.width as i32).max(640);
    let h = (inner.height as i32).max(480);
    let chrome_h = (BROWSER_CHROME_DIP * live_scale).ceil() as i32;
    crate::log_startup(&format!(
        "AitherBrowser spawn [0/3]: inner={w}x{h} scale={live_scale:.2} initial_chrome_h={chrome_h}"
    ));

    let private_dir = std::env::temp_dir().join(format!(
        "aither-browser-private-{}-{}",
        std::process::id(),
        now_unix()
    ));
    let clean_profile = normalize_browser_profile(initial_profile);
    let mut agent_ctx: Option<WebContext> = None;
    let mut private_ctx: Option<WebContext> = None;

    #[cfg(target_os = "linux")]
    let (gtk_scrolled, gtk_fixed) = {
        use gtk::prelude::*;
        use tao::platform::unix::WindowExtUnix;

        let scrolled = gtk::ScrolledWindow::new(
            Option::<&gtk::Adjustment>::None,
            Option::<&gtk::Adjustment>::None,
        );
        scrolled.set_policy(gtk::PolicyType::External, gtk::PolicyType::External);
        scrolled.set_min_content_width(320);
        scrolled.set_min_content_height(240);
        scrolled.set_shadow_type(gtk::ShadowType::None);
        scrolled.set_overlay_scrolling(false);

        let viewport = gtk::Viewport::new(
            Option::<&gtk::Adjustment>::None,
            Option::<&gtk::Adjustment>::None,
        );
        viewport.set_shadow_type(gtk::ShadowType::None);

        let fixed = gtk::Fixed::new();
        viewport.add(&fixed);
        scrolled.add(&viewport);

        let css = gtk::CssProvider::new();
        let _ = css.load_from_data(
            b"scrolledwindow, viewport, fixed { background-color: #07080b; border: 0; }",
        );
        scrolled
            .style_context()
            .add_provider(&css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
        viewport
            .style_context()
            .add_provider(&css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);
        fixed
            .style_context()
            .add_provider(&css, gtk::STYLE_PROVIDER_PRIORITY_APPLICATION);

        let last_alloc = std::cell::Cell::new((0i32, 0i32));
        let proxy_alloc = proxy.clone();
        scrolled.connect_size_allocate(move |_sw, alloc| {
            let aw = alloc.width();
            let ah = alloc.height();
            if aw > 1 && ah > 1 && last_alloc.get() != (aw, ah) {
                last_alloc.set((aw, ah));
                let _ = proxy_alloc.send_event(UserEvent::BrowserRelayout(aw as u32, ah as u32));
            }
        });

        if let Some(vbox) = window.default_vbox() {
            vbox.pack_start(&scrolled, true, true, 0);
            scrolled.show_all();
        }
        (scrolled, fixed)
    };

    crate::log_startup("AitherBrowser spawn [1/3]: building chrome webview...");
    let chrome_url = format!("http://127.0.0.1:{port}/browser-chrome");
    let chrome_shortcut_js = build_shortcut_init_script("\"human\"", 0, true);
    let proxy_chrome = proxy.clone();
    let chrome_builder = WebViewBuilder::new()
        .with_background_color(BROWSER_BG_RGBA)
        .with_url(&chrome_url)
        .with_initialization_script(&chrome_shortcut_js)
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
    let _ = chrome.zoom(base_webview_zoom());
    crate::log_startup("AitherBrowser spawn [2/3]: chrome ok; sidecar deferred (lazy)");

    let resolved_initial = resolve_aither_url(initial_url, port);
    crate::log_startup(&format!(
        "AitherBrowser spawn [3/3]: building initial tab (profile={clean_profile}, url={resolved_initial})..."
    ));
    let init_js = build_tab_init_script(port, clean_profile, 1);
    let proxy_tab = proxy.clone();
    let proxy_nav = proxy.clone();
    let proxy_load = proxy.clone();
    let first_builder = match clean_profile {
        "agent" => {
            let ctx = agent_ctx.get_or_insert_with(|| {
                let dir = aither_home().join("browser-profiles").join("agent");
                let _ = std::fs::create_dir_all(&dir);
                WebContext::new(Some(dir))
            });
            WebViewBuilder::with_web_context(ctx)
        }
        "private" => {
            let priv_dir = private_dir.clone();
            let ctx = private_ctx.get_or_insert_with(|| {
                let _ = std::fs::create_dir_all(&priv_dir);
                WebContext::new(Some(priv_dir))
            });
            WebViewBuilder::with_web_context(ctx)
        }
        _ => WebViewBuilder::new(),
    };
    let content_builder = first_builder
        .with_incognito(clean_profile == "private")
        .with_background_color(BROWSER_BG_RGBA)
        .with_url(&resolved_initial)
        .with_initialization_script(&init_js)
        .with_ipc_handler(move |req| {
            let _ = proxy_tab.send_event(UserEvent::IpcMessage(req.body().to_string()));
        })
        .with_navigation_handler(move |nav_url| {
            let allowed = is_allowed_tab_navigation(&nav_url);
            if allowed && browser_engines::is_web_url(&nav_url) {
                let msg = json!({
                    "type": "browser:tab-nav",
                    "id": 1,
                    "url": nav_url,
                    "finished": false
                });
                let _ = proxy_nav.send_event(UserEvent::IpcMessage(msg.to_string()));
            }
            allowed
        })
        .with_on_page_load_handler(move |event, load_url| {
            if matches!(event, PageLoadEvent::Finished) && browser_engines::is_web_url(&load_url) {
                let msg = json!({
                    "type": "browser:tab-nav",
                    "id": 1,
                    "url": load_url,
                    "finished": true
                });
                let _ = proxy_load.send_event(UserEvent::IpcMessage(msg.to_string()));
            }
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
    let _ = content.zoom(base_webview_zoom());
    let _ = content.focus();
    crate::log_startup(&format!(
        "AitherBrowser spawn: complete (ch={chrome_h}px, active_tab=1)"
    ));

    let layout_cfg = browser_parity::load_browser_layout();
    let stages_store = browser_parity::load_stages();
    let mut nb = NativeBrowserWindow {
        window,
        #[cfg(target_os = "linux")]
        gtk_scrolled,
        #[cfg(target_os = "linux")]
        gtk_fixed,
        chrome,
        rail: None,
        rail_open: layout_cfg.rail_open,
        pref_rail_open: layout_cfg.rail_open,
        rail_auto_collapsed: false,
        rail_session_override: browser_parity::SmartPaneOverride::Auto,
        rail_collapsed: layout_cfg.rail_collapsed,
        rail_width_dip: layout_cfg.rail_width,
        sidecar_width_dip: layout_cfg.sidecar_width,
        terminal_height_dip: layout_cfg.terminal_height,
        ui_density: layout_cfg.ui_density,
        stages: stages_store,
        bookmarks_bar_open: layout_cfg.bookmarks_bar_open,
        closed_tabs: Vec::new(),
        sidecar: None,
        terminal: None,
        terminal_open: false,
        rails_docked: false,
        menu_popup: None,
        menu_open: false,
        menu_mode: String::new(),
        menu_opened_at: None,
        sidecar_open: false,
        pref_sidecar_open: false,
        sidecar_auto_hidden: false,
        sidecar_session_override: browser_parity::SmartPaneOverride::Auto,
        split_open: false,
        split_tab_id: None,
        sidecar_ctx: None,
        agent_ctx,
        private_ctx,
        private_dir,
        tabs: vec![BrowserTab {
            id: 1,
            url: resolved_initial.clone(),
            title: tab_title_from_url(&resolved_initial),
            profile: clean_profile.to_string(),
            pinned: false,
            webview: content,
        }],
        popouts: Vec::new(),
        active_tab_id: 1,
        next_tab_id: 2,
        zoom_pct: 100,
        scale: live_scale,
        chrome_h_dip: BROWSER_CHROME_DIP.ceil() as u32,
        chrome_h_phys: chrome_h as u32,
        port,
        proxy,
    };
    nb.apply_smart_pane_posture(api);
    nb.layout(w as u32, h as u32);
    nb.sync_state(api);
    Ok(nb)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn open_browser(
    browser_slot: &mut Option<NativeBrowserWindow>,
    elwt: &EventLoopWindowTarget<UserEvent>,
    proxy: &EventLoopProxy<UserEvent>,
    port: u16,
    url: &str,
    profile: &str,
    mon_x_phys: i32,
    mon_y_phys: i32,
    mon_w_phys: i32,
    mon_h_phys: i32,
    scale: f64,
    browser_arc: &Arc<Mutex<BrowserApiState>>,
) {
    let target = resolve_aither_url(url, port);
    if let Some(ref mut b) = browser_slot {
        b.window.set_minimized(false);
        b.window.set_visible(true);
        let _ = b.chrome.set_visible(true);
        let sz = b.window.inner_size();
        b.layout(sz.width, sz.height);
        b.window.set_focus();
        #[cfg(windows)]
        {
            let _ = win32_ops::control_window(&b.window.hwnd().to_string(), "focus");
        }
        let is_default_start = url.trim().is_empty() || url.trim().eq_ignore_ascii_case("aither://start");
        if !is_default_start || b.tabs.is_empty() {
            b.open_tab(profile, &target, browser_arc);
        } else {
            b.sync_state(browser_arc);
        }
        return;
    }
    match spawn_native_browser(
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
        browser_arc,
    ) {
        Ok(nb) => *browser_slot = Some(nb),
        Err(e) => crate::log_startup(&format!("AitherBrowser spawn failed: {e}")),
    }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn handle_browser_http_cmds(
    browser_slot: &mut Option<NativeBrowserWindow>,
    elwt: &EventLoopWindowTarget<UserEvent>,
    proxy: &EventLoopProxy<UserEvent>,
    port: u16,
    mon_x_phys: i32,
    mon_y_phys: i32,
    mon_w_phys: i32,
    mon_h_phys: i32,
    scale: f64,
    browser_arc: &Arc<Mutex<BrowserApiState>>,
) {
    let pending_browser_cmds: Vec<Value> = browser_arc
        .lock()
        .map(|mut b| std::mem::take(&mut b.pending_cmds))
        .unwrap_or_default();
    for cmd in pending_browser_cmds {
        let act = cmd.get("action").and_then(|x| x.as_str()).unwrap_or("");
        match act {
            "new-tab" => {
                let prof = cmd.get("profile").and_then(|x| x.as_str()).unwrap_or("human");
                let u = cmd
                    .get("url")
                    .and_then(|x| x.as_str())
                    .unwrap_or("aither://start");
                open_browser(
                    browser_slot,
                    elwt,
                    proxy,
                    port,
                    u,
                    prof,
                    mon_x_phys,
                    mon_y_phys,
                    mon_w_phys,
                    mon_h_phys,
                    scale,
                    browser_arc,
                );
            }
            "switch-tab" => {
                let tid = cmd.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
                if let Some(ref mut nb) = browser_slot {
                    nb.switch_tab(tid, browser_arc);
                }
            }
            "close-tab" => {
                let tid = cmd.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
                if let Some(ref mut nb) = browser_slot {
                    nb.close_tab(tid, browser_arc);
                }
            }
            "toggle-sidecar" => {
                if let Some(ref mut nb) = browser_slot {
                    nb.toggle_sidecar(browser_arc);
                }
            }
            "toggle-rail" => {
                if let Some(ref mut nb) = browser_slot {
                    nb.toggle_rail(browser_arc);
                }
            }
            "toggle-bookmarks-bar" => {
                if let Some(ref mut nb) = browser_slot {
                    nb.toggle_bookmarks_bar(browser_arc);
                }
            }
            "toggle-terminal" => {
                if let Some(ref mut nb) = browser_slot {
                    nb.toggle_terminal(browser_arc);
                }
            }
            "reopen-closed-tab" => {
                if let Some(ref mut nb) = browser_slot {
                    nb.reopen_closed_tab(browser_arc);
                }
            }
            "toggle-split" => {
                if let Some(ref mut nb) = browser_slot {
                    nb.toggle_split(browser_arc);
                }
            }
            _ => {}
        }
    }
}

fn apply_chrome_height(nb: &mut NativeBrowserWindow, v: &Value) {
    let needed_css = v
        .get("height")
        .or_else(|| v.get("neededCss"))
        .and_then(|x| x.as_f64())
        .unwrap_or(BROWSER_CHROME_DIP);
    // Chrome height grows only for optional Bookmarks Bar (+30 DIPs) and Ctrl+F Find bar (+38 DIPs).
    // The `⋯` overflow menu floats in its own popup window so content NEVER jumps or flashes.
    let clamped_dip = needed_css.clamp(BROWSER_CHROME_DIP, 176.0);
    let target_dip = clamped_dip.ceil() as u32;
    let live_scale = nb.window.scale_factor().max(1.0);
    nb.scale = live_scale;
    let target = (clamped_dip * live_scale).ceil() as u32;
    if target != nb.chrome_h_phys || target_dip != nb.chrome_h_dip {
        crate::log_startup(&format!(
            "AitherBrowser chrome-height layout: neededCss={needed_css:.0} clamped={clamped_dip:.0} scale={live_scale:.2} -> {target}px / {target_dip}dip (was {}px / {}dip)",
            nb.chrome_h_phys, nb.chrome_h_dip
        ));
        nb.chrome_h_dip = target_dip;
        nb.chrome_h_phys = target;
        let sz = nb.window.inner_size();
        nb.layout(sz.width, sz.height);
    }
}

pub(crate) fn handle_browser_ipc(
    typ: &str,
    v: &Value,
    native_browser: &mut Option<NativeBrowserWindow>,
    elwt: &EventLoopWindowTarget<UserEvent>,
    browser_arc: &Arc<Mutex<BrowserApiState>>,
    page_ctx_arc: &browser_parity::SharedPageContext,
) -> bool {
    match typ {
        "browser:chrome-height" => {
            if let Some(ref mut nb) = native_browser {
                apply_chrome_height(nb, v);
            }
            true
        }
        "browser:ctl" => {
            let act = v.get("action").and_then(|x| x.as_str()).unwrap_or("");
            let url = v.get("url").and_then(|x| x.as_str()).unwrap_or("");
            let prof = v.get("profile").and_then(|x| x.as_str()).unwrap_or("human");
            let tid = v.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
            if let Some(ref mut nb) = native_browser {
                match act {
                    "navigate" if !url.is_empty() => nb.navigate_active(url, browser_arc),
                    "new-tab" => nb.open_tab(prof, url, browser_arc),
                    "switch-tab" => nb.switch_tab(tid, browser_arc),
                    "next-tab" => nb.cycle_tab(1, browser_arc),
                    "prev-tab" => nb.cycle_tab(-1, browser_arc),
                    "close-tab" => nb.close_tab(tid, browser_arc),
                    "pin-tab" => nb.pin_tab(tid, browser_arc),
                    "reorder-tab" => {
                        let from_id = v.get("fromId").and_then(|x| x.as_u64()).unwrap_or(0);
                        let to_id = v.get("toId").and_then(|x| x.as_u64()).unwrap_or(0);
                        nb.reorder_tab(from_id, to_id, browser_arc);
                    }
                    "close-other-tabs" => nb.close_other_tabs(tid, browser_arc),
                    "close-all-unpinned" => nb.close_all_unpinned(browser_arc),
                    "toggle-rail" => nb.toggle_rail(browser_arc),
                    "toggle-rail-collapsed" => nb.toggle_rail_collapsed(browser_arc),
                    "resize-rail" => {
                        let delta = v.get("delta").and_then(|x| x.as_i64()).unwrap_or(0) as i32;
                        nb.resize_rail(delta, browser_arc);
                    }
                    "set-density" => {
                        let d = v.get("density").and_then(|x| x.as_str()).unwrap_or("cozy");
                        nb.set_density(d, browser_arc);
                    }
                    "toggle-bookmarks-bar" => nb.toggle_bookmarks_bar(browser_arc),
                    "reopen-closed-tab" => nb.reopen_closed_tab(browser_arc),
                    "toggle-sidecar" => nb.toggle_sidecar(browser_arc),
                    "toggle-terminal" => nb.toggle_terminal(browser_arc),
                    "toggle-split" => nb.toggle_split(browser_arc),
                    "popout-tab" => nb.popout_tab(elwt, tid, browser_arc),
                    "adblock-sync" => nb.sync_adblock(browser_arc),
                    "stage-switch" => {
                        let sid = v.get("stageId").and_then(|x| x.as_str()).unwrap_or("");
                        nb.switch_stage(sid, browser_arc);
                    }
                    "stage-create" => {
                        let name = v.get("name").and_then(|x| x.as_str()).unwrap_or("");
                        let ws = v.get("workspace").and_then(|x| x.as_str()).unwrap_or("");
                        nb.create_stage(name, ws, browser_arc);
                    }
                    "stage-rename" => {
                        let sid = v.get("stageId").and_then(|x| x.as_str()).unwrap_or("");
                        let name = v.get("name").and_then(|x| x.as_str()).unwrap_or("");
                        nb.rename_stage(sid, name, browser_arc);
                    }
                    "stage-assign" => {
                        let sid = v.get("stageId").and_then(|x| x.as_str()).unwrap_or("");
                        let ws = v.get("workspace").and_then(|x| x.as_str()).unwrap_or("");
                        nb.assign_stage_workspace(sid, ws, browser_arc);
                    }
                    "stage-delete" => {
                        let sid = v.get("stageId").and_then(|x| x.as_str()).unwrap_or("");
                        nb.delete_stage(sid, browser_arc);
                    }
                    "toggle-stages" => {
                        if nb.menu_open && nb.menu_mode == "stages" {
                            nb.close_menu();
                        } else {
                            nb.open_menu_popup(elwt, "stages", "", nb.active_tab_id, None, None);
                        }
                    }
                    "toggle-tab-manager" => {
                        if nb.menu_open && nb.menu_mode == "tabmanager" {
                            nb.close_menu();
                        } else {
                            nb.open_menu_popup(elwt, "tabmanager", "", nb.active_tab_id, None, None);
                        }
                    }
                    "zoom-in" => {
                        nb.adjust_zoom(10);
                        nb.sync_state(browser_arc);
                    }
                    "zoom-out" => {
                        nb.adjust_zoom(-10);
                        nb.sync_state(browser_arc);
                    }
                    "zoom-reset" => {
                        nb.zoom_pct = 100;
                        nb.adjust_zoom(0);
                        nb.sync_state(browser_arc);
                    }
                    "chrome-height" => apply_chrome_height(nb, v),
                    "find" => {
                        let q = v.get("query").and_then(|x| x.as_str()).unwrap_or("");
                        let back = v
                            .get("backward")
                            .and_then(|x| x.as_bool())
                            .unwrap_or(false);
                        nb.find_in_active(q, back);
                    }
                    "back" => nb.eval_active("history.back();"),
                    "forward" => nb.eval_active("history.forward();"),
                    "reload" => nb.eval_active("location.reload();"),
                    "reload-tab" => nb.reload_tab(tid),
                    "duplicate-tab" => nb.duplicate_tab(tid, browser_arc),
                    "win-drag" => {
                        nb.close_menu();
                        let _ = nb.window.drag_window();
                    }
                    "win-minimize" => {
                        nb.close_menu();
                        nb.window.set_minimized(true);
                    }
                    "win-maximize" => {
                        nb.close_menu();
                        nb.window.set_maximized(!nb.window.is_maximized());
                    }
                    "win-close" => {
                        nb.close_menu();
                        nb.window.set_visible(false);
                    }
                    "toggle-menu" => {
                        if nb.menu_open && nb.menu_mode == "main" {
                            nb.close_menu();
                        } else {
                            let active_url = if !url.is_empty() {
                                url.to_string()
                            } else {
                                nb.tabs
                                    .iter()
                                    .find(|t| t.id == nb.active_tab_id)
                                    .map(|t| t.url.clone())
                                    .unwrap_or_default()
                            };
                            nb.open_menu_popup(elwt, "main", &active_url, nb.active_tab_id, None, None);
                        }
                    }
                    "open-tab-menu" => {
                        let ax = v.get("x").and_then(|x| x.as_f64());
                        let ay = v.get("y").and_then(|x| x.as_f64());
                        let tab_url = nb
                            .tabs
                            .iter()
                            .find(|t| t.id == tid)
                            .map(|t| t.url.clone())
                            .unwrap_or_default();
                        nb.open_menu_popup(elwt, "tab", &tab_url, tid, ax, ay);
                    }
                    "close-menu" => nb.close_menu(),
                    "menu-find" => {
                        let _ = nb.chrome.focus();
                        let _ = nb.chrome.evaluate_script(
                            "window.__handleBrowserShortcut && window.__handleBrowserShortcut('open-find');",
                        );
                    }
                    _ => {}
                }
            }
            true
        }
        "browser:tab-nav" => {
            let tid = v.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
            let nav_url = v.get("url").and_then(|x| x.as_str()).unwrap_or("").trim();
            let finished = v.get("finished").and_then(|x| x.as_bool()).unwrap_or(false);
            if let Some(ref mut nb) = native_browser {
                let mut is_active = false;
                if let Some(t) = nb.tabs.iter_mut().find(|t| t.id == tid) {
                    if !nav_url.is_empty() && browser_engines::is_web_url(nav_url) {
                        t.url = nav_url.to_string();
                        if t.title.is_empty() || !finished {
                            t.title = tab_title_from_url(nav_url);
                        }
                    }
                    is_active = t.id == nb.active_tab_id;
                    if finished && t.profile != "private" {
                        browser_engines::record_history(&t.url, &t.title, &t.profile);
                        let _ = t.webview.evaluate_script(
                            "window.__aitherExtractPageContext && window.__aitherExtractPageContext();",
                        );
                    }
                }
                if is_active && !nav_url.is_empty() {
                    let url_json = serde_json::to_string(nav_url).unwrap_or_else(|_| "\"\"".to_string());
                    let _ = nb.chrome.evaluate_script(&format!(
                        "window.__setBrowserUrl && window.__setBrowserUrl({url_json});"
                    ));
                    if nb.apply_smart_pane_posture(browser_arc) {
                        let sz = nb.window.inner_size();
                        nb.layout(sz.width, sz.height);
                    }
                }
                nb.sync_state(browser_arc);
            }
            true
        }
        "browser:tab-title" => {
            let tid = v.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
            let tab_url = v.get("url").and_then(|x| x.as_str()).unwrap_or("").trim();
            let tab_title = v.get("title").and_then(|x| x.as_str()).unwrap_or("").trim();
            if let Some(ref mut nb) = native_browser {
                let mut is_active = false;
                if let Some(t) = nb.tabs.iter_mut().find(|t| t.id == tid) {
                    if t.profile != "private" {
                        if !tab_url.is_empty() && browser_engines::is_web_url(tab_url) {
                            t.url = tab_url.to_string();
                        }
                        if !tab_title.is_empty() {
                            t.title = tab_title.to_string();
                        }
                        browser_engines::record_history(&t.url, &t.title, &t.profile);
                        is_active = t.id == nb.active_tab_id;
                    }
                }
                if is_active && !tab_url.is_empty() {
                    let url_json = serde_json::to_string(tab_url).unwrap_or_else(|_| "\"\"".to_string());
                    let _ = nb.chrome.evaluate_script(&format!(
                        "window.__setBrowserUrl && window.__setBrowserUrl({url_json});"
                    ));
                    if nb.apply_smart_pane_posture(browser_arc) {
                        let sz = nb.window.inner_size();
                        nb.layout(sz.width, sz.height);
                    }
                }
                nb.sync_state(browser_arc);
            }
            true
        }
        "browser:shortcut" => {
            let act = v.get("action").and_then(|x| x.as_str()).unwrap_or("");
            let url = v.get("url").and_then(|x| x.as_str()).unwrap_or("aither://start");
            let prof = v.get("profile").and_then(|x| x.as_str()).unwrap_or("human");
            if let Some(ref mut nb) = native_browser {
                match act {
                    "new-tab" => nb.open_tab(prof, url, browser_arc),
                    "close-tab" => {
                        let id = nb.active_tab_id;
                        nb.close_tab(id, browser_arc);
                    }
                    "next-tab" => nb.cycle_tab(1, browser_arc),
                    "prev-tab" => nb.cycle_tab(-1, browser_arc),
                    "zoom-in" => {
                        nb.adjust_zoom(10);
                        nb.sync_state(browser_arc);
                    }
                    "zoom-out" => {
                        nb.adjust_zoom(-10);
                        nb.sync_state(browser_arc);
                    }
                    "zoom-reset" => {
                        nb.zoom_pct = 100;
                        nb.adjust_zoom(0);
                        nb.sync_state(browser_arc);
                    }
                    "open-tab-manager" => {
                        if nb.menu_open && nb.menu_mode == "tabmanager" {
                            nb.close_menu();
                        } else {
                            nb.open_menu_popup(elwt, "tabmanager", "", nb.active_tab_id, None, None);
                        }
                    }
                    "reopen-closed-tab" => nb.reopen_closed_tab(browser_arc),
                    "toggle-bookmarks-bar" => nb.toggle_bookmarks_bar(browser_arc),
                    "toggle-rail" => nb.toggle_rail(browser_arc),
                    "toggle-terminal" => nb.toggle_terminal(browser_arc),
                    "toggle-bookmark" => {
                        let _ = nb.chrome.evaluate_script(
                            "window.__handleBrowserShortcut && window.__handleBrowserShortcut('toggle-bookmark');",
                        );
                    }
                    "focus-url" => {
                        let _ = nb.chrome.focus();
                        let _ = nb.chrome.evaluate_script(
                            "window.__handleBrowserShortcut && window.__handleBrowserShortcut('focus-url');",
                        );
                    }
                    "open-find" => {
                        let _ = nb.chrome.focus();
                        let _ = nb.chrome.evaluate_script(
                            "window.__handleBrowserShortcut && window.__handleBrowserShortcut('open-find');",
                        );
                    }
                    _ => {}
                }
            }
            true
        }
        "browser:page-context" => {
            let is_private = native_browser
                .as_ref()
                .and_then(|nb| nb.tabs.iter().find(|t| t.id == nb.active_tab_id))
                .map(|t| t.profile == "private")
                .unwrap_or(false);
            if !is_private {
                let _ = browser_parity::update_page_context_from_value(page_ctx_arc, v);
            }
            true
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
                nb.sync_state(browser_arc);
            }
            true
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolve_aither_urls_and_friendly_titles() {
        let ext = resolve_aither_url("aither://extensions", 47931);
        assert_eq!(ext, "http://127.0.0.1:47931/aither-page/extensions");
        assert_eq!(tab_title_from_url(&ext), "Extensions");

        let eng = resolve_aither_url("aither://engines", 47931);
        assert_eq!(eng, "http://127.0.0.1:47931/aither-page/engines");
        assert_eq!(tab_title_from_url(&eng), "Engines");

        let start = resolve_aither_url("aither://start", 47931);
        assert_eq!(start, "http://127.0.0.1:47931/aither-page/start");
        assert_eq!(tab_title_from_url(&start), "Obsidian Start");

        let uihost = resolve_aither_url("aither://ui-host?id=Demo_Surf-1", 47931);
        assert_eq!(uihost, "http://127.0.0.1:47931/aither-page/ui-host?id=Demo_Surf-1");
        assert_eq!(tab_title_from_url(&uihost), "UI Host");
        assert_eq!(
            resolve_aither_url("aither://ui-host?id=../bad", 47931),
            "http://127.0.0.1:47931/aither-page/ui-host"
        );

        assert_eq!(resolve_aither_url("aither://openaw", 47931), "https://www.openaw.org/");
        assert_eq!(resolve_aither_url("aither://agy", 47931), "https://aitherium.com/agents");
        assert_eq!(resolve_aither_url("aither://eusyra", 47931), "https://eusyra.com");
        assert_eq!(resolve_aither_url("aither://iris", 47931), "https://eusyra.com");
        assert!(is_self_chrome_app_url("https://www.openaw.org/"));
        assert!(is_self_chrome_app_url("https://aitherium.com/atlas"));
        assert!(is_self_chrome_app_url("https://eusyra.com"));
        assert!(!is_self_chrome_app_url("https://github.com/Aitherium"));
    }

    #[test]
    fn browser_surfaces_use_canonical_obsidian_darkglass_palette() {
        assert_eq!(BROWSER_BG_RGBA, (7, 8, 11, 255));
        assert_eq!(BROWSER_MENU_BG_RGBA, (12, 14, 19, 255));
        assert_eq!(normalize_browser_profile("agent"), "agent");
        assert_eq!(normalize_browser_profile("private"), "private");
        assert_eq!(normalize_browser_profile("human"), "human");
    }
}
