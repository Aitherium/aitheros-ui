/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native WebView2 / WebKitGTK AitherBrowser multi-tab window (`awdesk-shell`).

use crate::bridge::build_awdesk_init_script_with_cap;
use crate::browser_engines;
use crate::browser_extensions;
use crate::browser_parity;
use crate::daemon::{aither_home, now_unix, BrowserApiState, BrowserTabMeta};
use crate::ui_gui::{base_webview_zoom, build_aither_window_icon, build_window_webview, UserEvent};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tao::dpi::{PhysicalPosition, PhysicalSize};
use tao::event_loop::{EventLoopProxy, EventLoopWindowTarget};
use tao::window::{Window, WindowBuilder};
use wry::{PageLoadEvent, Rect, WebContext, WebView, WebViewBuilder};

const BROWSER_CHROME_DIP: f64 = 92.0;
const BROWSER_SIDECAR_DIP: f64 = 380.0;

pub(crate) struct BrowserTab {
    pub(crate) id: u64,
    pub(crate) url: String,
    pub(crate) title: String,
    pub(crate) profile: String,
    pub(crate) webview: WebView,
}

pub(crate) struct PopoutBrowserWindow {
    pub(crate) window: Window,
    pub(crate) webview: WebView,
}

pub(crate) struct NativeBrowserWindow {
    pub(crate) window: Window,
    #[cfg(target_os = "linux")]
    pub(crate) gtk_fixed: gtk::Fixed,
    pub(crate) chrome: WebView,
    pub(crate) sidecar: Option<WebView>,
    pub(crate) sidecar_open: bool,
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
        } else if p.starts_with("start") || p.starts_with("newtab") || p.is_empty() {
            return format!("http://127.0.0.1:{port}/aither-page/start");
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

    pub(crate) fn layout(&self, w_in: u32, h_in: u32) {
        let live_scale = self.window.scale_factor().max(1.0);
        let min_ch = (BROWSER_CHROME_DIP * live_scale).ceil() as u32;
        let ch = self.chrome_h_phys.max(min_ch);
        let w = w_in.max(480);
        let h = h_in.max(ch + 160);
        let content_h = h.saturating_sub(ch);
        let sw = if self.sidecar_open {
            ((BROWSER_SIDECAR_DIP * live_scale).round() as u32).min(w / 2)
        } else {
            0
        };
        let content_w = w.saturating_sub(sw);
        let base_zoom = base_webview_zoom();
        let tab_zoom = base_zoom * ((self.zoom_pct as f64) / 100.0);

        let _ = self.chrome.zoom(base_zoom);
        let _ = self.chrome.set_bounds(Rect {
            position: PhysicalPosition::new(0, 0).into(),
            size: PhysicalSize::new(w, ch).into(),
        });
        if let Some(ref sc) = self.sidecar {
            let _ = sc.zoom(base_zoom);
            let _ = sc.set_visible(self.sidecar_open);
            if self.sidecar_open {
                let _ = sc.set_bounds(Rect {
                    position: PhysicalPosition::new(content_w as i32, ch as i32).into(),
                    size: PhysicalSize::new(sw, content_h).into(),
                });
            }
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
                let _ = t.webview.zoom(tab_zoom);
                let _ = t.webview.set_bounds(Rect {
                    position: PhysicalPosition::new(0, ch as i32).into(),
                    size: PhysicalSize::new(left_w, content_h).into(),
                });
            } else if is_split {
                let _ = t.webview.zoom(tab_zoom);
                let _ = t.webview.set_bounds(Rect {
                    position: PhysicalPosition::new(left_w as i32, ch as i32).into(),
                    size: PhysicalSize::new(right_w, content_h).into(),
                });
            }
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

    pub(crate) fn open_tab(&mut self, profile: &str, url: &str, api: &Arc<Mutex<BrowserApiState>>) {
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
            ((BROWSER_SIDECAR_DIP * live_scale).round() as u32).min(sz.width.max(480) / 2)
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
            build_awdesk_init_script_with_cap("right", self.port, sidecar_cap.as_deref());
        let proxy_sc = self.proxy.clone();
        let sz = self.window.inner_size();
        let live_scale = self.window.scale_factor().max(1.0);
        let min_ch = (BROWSER_CHROME_DIP * live_scale).ceil() as u32;
        let ch = self.chrome_h_phys.max(min_ch);
        let w = sz.width.max(480);
        let sw = ((BROWSER_SIDECAR_DIP * live_scale).round() as u32).min(w / 2);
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
        }
    }

    pub(crate) fn toggle_sidecar(&mut self, api: &Arc<Mutex<BrowserApiState>>) {
        self.sidecar_open = !self.sidecar_open;
        if self.sidecar_open {
            self.ensure_sidecar(api);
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

    #[allow(dead_code)]
    pub(crate) fn handle_scale_factor_changed(&mut self, new_scale: f64) {
        self.scale = new_scale.max(1.0);
        self.chrome_h_phys = (BROWSER_CHROME_DIP * self.scale).ceil() as u32;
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

    let window = WindowBuilder::new()
        .with_title("AitherBrowser")
        .with_window_icon(build_aither_window_icon())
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

    crate::log_startup("AitherBrowser spawn [1/3]: building chrome webview...");
    let chrome_url = format!("http://127.0.0.1:{port}/browser-chrome");
    let chrome_shortcut_js = build_shortcut_init_script("\"human\"", 0, true);
    let proxy_chrome = proxy.clone();
    let chrome_builder = WebViewBuilder::new()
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

    let nb = NativeBrowserWindow {
        window,
        #[cfg(target_os = "linux")]
        gtk_fixed,
        chrome,
        sidecar: None,
        sidecar_open: false,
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
        b.window.set_visible(true);
        b.window.set_focus();
        b.open_tab(profile, &target, browser_arc);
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
        browser_arc,
    ) {
        *browser_slot = Some(nb);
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
    let clamped_dip = needed_css.clamp(BROWSER_CHROME_DIP, 680.0);
    let live_scale = nb.window.scale_factor().max(1.0);
    nb.scale = live_scale;
    let target = (clamped_dip * live_scale).ceil() as u32;
    if target != nb.chrome_h_phys {
        crate::log_startup(&format!(
            "AitherBrowser chrome-height layout: neededCss={needed_css:.0} clamped={clamped_dip:.0} scale={live_scale:.2} -> {target}px (was {}px)",
            nb.chrome_h_phys
        ));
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
                    "toggle-sidecar" => nb.toggle_sidecar(browser_arc),
                    "toggle-split" => nb.toggle_split(browser_arc),
                    "popout-tab" => nb.popout_tab(elwt, tid, browser_arc),
                    "adblock-sync" => nb.sync_adblock(browser_arc),
                    "zoom-in" => nb.adjust_zoom(10),
                    "zoom-out" => nb.adjust_zoom(-10),
                    "zoom-reset" => {
                        nb.zoom_pct = 100;
                        nb.adjust_zoom(0);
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
                    "zoom-in" => nb.adjust_zoom(10),
                    "zoom-out" => nb.adjust_zoom(-10),
                    "zoom-reset" => {
                        nb.zoom_pct = 100;
                        nb.adjust_zoom(0);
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
    }
}
