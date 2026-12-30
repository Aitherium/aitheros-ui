/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! P1 AitherBrowser Daily-Driver Parity Modules (`awdesk-shell` v0.7.0):
//! - Adblock & Privacy Engine (`AdblockConfig`, `~/.aither/browser-adblock.json`, cosmetic + network JS)
//! - Downloads Manager (`DownloadEntry`, `~/.aither/browser-downloads.json`, `aither://downloads`)
//! - Chromium (Edge / Chrome / Chromium) Bookmark Importer
//! - Live "This Page" DOM Context Bridge (`PageContextSnapshot` + `THIS_PAGE_EXTRACT_JS`)
//! - Windows HKCU Default Browser Registration (`reg.exe`, safe no-op on Linux)
//! - Upgraded AitherBrowser Chrome v2 HTML (`AITHER_BROWSER_CHROME_V2_HTML`, zero `innerHTML`)

use crate::browser_engines::{self, BookmarkEntry, BrowserLibrary};
use crate::daemon::{aither_home, now_unix};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

// ---------------------------------------------------------------------------
// 1. Adblock & Privacy Engine (~/.aither/browser-adblock.json)
// ---------------------------------------------------------------------------

pub const DEFAULT_BLOCKED_DOMAINS: &[&str] = &[
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "google-analytics.com",
    "googletagmanager.com",
    "googletagservices.com",
    "adservice.google.com",
    "taboola.com",
    "outbrain.com",
    "facebook.net",
    "pixel.facebook.com",
    "ads.twitter.com",
    "analytics.twitter.com",
    "amazon-adsystem.com",
    "adnxs.com",
    "criteo.com",
    "criteo.net",
    "scorecardresearch.com",
    "quantserve.com",
    "rubiconproject.com",
    "pubmatic.com",
    "openx.net",
    "casalemedia.com",
    "advertising.com",
    "adsrvr.org",
    "moatads.com",
    "hotjar.com",
    "mixpanel.com",
    "segment.io",
    "amplitude.com",
    "clarity.ms",
    "bat.bing.com",
    "ads.linkedin.com",
    "snap.licdn.com",
    "analytics.tiktok.com",
    "ads.yahoo.com",
    "zedo.com",
    "popads.net",
    "revcontent.com",
    "mgid.com",
    "chartbeat.com",
    "nr-data.net",
    "omtrdc.net",
    "demdex.net",
    "krxd.net",
    "bluekai.com",
    "tapad.com",
    "rlcdn.com",
];

fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct AdblockConfig {
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(default)]
    pub allowlist: Vec<String>,
    #[serde(default)]
    pub custom_blocklist: Vec<String>,
    #[serde(default)]
    pub blocked_count: u64,
    #[serde(default)]
    pub blocked_by_domain: BTreeMap<String, u64>,
}

impl Default for AdblockConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            allowlist: Vec::new(),
            custom_blocklist: Vec::new(),
            blocked_count: 0,
            blocked_by_domain: BTreeMap::new(),
        }
    }
}

fn adblock_path() -> PathBuf {
    aither_home().join("browser-adblock.json")
}

fn load_adblock_at(path: &Path) -> AdblockConfig {
    if let Ok(raw) = fs::read_to_string(path) {
        if let Ok(cfg) = serde_json::from_str::<AdblockConfig>(&raw) {
            return cfg;
        }
    }
    AdblockConfig::default()
}

fn save_adblock_at(path: &Path, cfg: &AdblockConfig) {
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(bytes) = serde_json::to_vec_pretty(cfg) {
        let _ = fs::write(path, bytes);
    }
}

pub fn load_adblock() -> AdblockConfig {
    load_adblock_at(&adblock_path())
}

pub fn save_adblock(cfg: &AdblockConfig) {
    save_adblock_at(&adblock_path(), cfg);
}

pub fn toggle_adblock(enabled: bool) -> AdblockConfig {
    let mut cfg = load_adblock();
    cfg.enabled = enabled;
    save_adblock(&cfg);
    cfg
}

pub fn extract_host(url_or_host: &str) -> String {
    let mut s = url_or_host.trim();
    if s.is_empty() {
        return String::new();
    }
    if let Some(idx) = s.find("://") {
        s = &s[idx + 3..];
    } else if let Some(stripped) = s.strip_prefix("//") {
        s = stripped;
    }
    let authority = s.split(['/', '?', '#']).next().unwrap_or("");
    let host_port = authority.rsplit('@').next().unwrap_or("");
    let host = if host_port.starts_with('[') {
        host_port
            .trim_start_matches('[')
            .split(']')
            .next()
            .unwrap_or("")
    } else {
        host_port.split(':').next().unwrap_or("")
    };
    host.trim().trim_end_matches('.').to_ascii_lowercase()
}

#[cfg_attr(not(test), allow(dead_code))]
pub fn host_matches_domain(host: &str, domain: &str) -> bool {
    let h = extract_host(host);
    let d = extract_host(domain);
    if h.is_empty() || d.is_empty() {
        return false;
    }
    if h == d {
        return true;
    }
    h.len() > d.len() && h.ends_with(&d) && h.as_bytes()[h.len() - d.len() - 1] == b'.'
}

#[cfg_attr(not(test), allow(dead_code))]
fn is_loopback_host(host: &str) -> bool {
    matches!(host, "localhost" | "127.0.0.1" | "::1" | "0.0.0.0")
        || host.ends_with(".localhost")
}

pub fn toggle_site_allow(host: &str) -> (bool, AdblockConfig) {
    let mut cfg = load_adblock();
    let allowed = toggle_site_allow_in(&mut cfg, host);
    save_adblock(&cfg);
    (allowed, cfg)
}

fn toggle_site_allow_in(cfg: &mut AdblockConfig, host: &str) -> bool {
    let clean = extract_host(host);
    if clean.is_empty() {
        return false;
    }
    if let Some(pos) = cfg
        .allowlist
        .iter()
        .position(|item| extract_host(item) == clean)
    {
        cfg.allowlist.remove(pos);
        false
    } else {
        cfg.allowlist.push(clean);
        cfg.allowlist.sort();
        cfg.allowlist.dedup();
        true
    }
}

#[cfg_attr(not(test), allow(dead_code))]
pub fn should_block_url(cfg: &AdblockConfig, url: &str, page_host: &str) -> bool {
    if !cfg.enabled {
        return false;
    }
    let page = extract_host(page_host);
    if !page.is_empty() {
        if is_loopback_host(&page) {
            return false;
        }
        if cfg
            .allowlist
            .iter()
            .any(|allowed| host_matches_domain(&page, allowed))
        {
            return false;
        }
    }
    let target = extract_host(url);
    if target.is_empty() || is_loopback_host(&target) {
        return false;
    }
    DEFAULT_BLOCKED_DOMAINS
        .iter()
        .any(|d| host_matches_domain(&target, d))
        || cfg
            .custom_blocklist
            .iter()
            .any(|d| host_matches_domain(&target, d))
}

fn record_block_in(cfg: &mut AdblockConfig, domain: &str) {
    let clean = extract_host(domain);
    cfg.blocked_count = cfg.blocked_count.saturating_add(1);
    if !clean.is_empty() {
        let entry = cfg.blocked_by_domain.entry(clean).or_insert(0);
        *entry = entry.saturating_add(1);
        if cfg.blocked_by_domain.len() > 120 {
            if let Some(min_key) = cfg
                .blocked_by_domain
                .iter()
                .min_by_key(|(_, v)| **v)
                .map(|(k, _)| k.clone())
            {
                cfg.blocked_by_domain.remove(&min_key);
            }
        }
    }
}

pub fn record_block(domain: &str) -> AdblockConfig {
    let mut cfg = load_adblock();
    record_block_in(&mut cfg, domain);
    save_adblock(&cfg);
    cfg
}

pub fn adblock_status_json(cfg: &AdblockConfig) -> Value {
    json!({
        "ok": true,
        "enabled": cfg.enabled,
        "blockedCount": cfg.blocked_count,
        "allowlist": cfg.allowlist,
        "customBlocklist": cfg.custom_blocklist,
        "ruleCount": DEFAULT_BLOCKED_DOMAINS.len() + cfg.custom_blocklist.len(),
        "blockedByDomain": cfg.blocked_by_domain,
    })
}

/// Initialization script injected into WebView2 content tabs for cosmetic ad/cookie-wall
/// hiding and tracker fetch/XHR interception. Respects `window.__aitherAdblock.enabled`
/// and `window.__aitherAdblock.allowlist` (and never interferes with loopback pages/APIs).
#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
pub const ADBLOCK_INIT_SCRIPT: &str = r#"(function(){
  if (window.__aitherAdblockInstalled) return;
  window.__aitherAdblockInstalled = true;

  var DEFAULT_DOMAINS = [
    "doubleclick.net","googlesyndication.com","googleadservices.com","google-analytics.com",
    "googletagmanager.com","googletagservices.com","adservice.google.com","taboola.com",
    "outbrain.com","facebook.net","pixel.facebook.com","ads.twitter.com","analytics.twitter.com",
    "amazon-adsystem.com","adnxs.com","criteo.com","criteo.net","scorecardresearch.com",
    "quantserve.com","rubiconproject.com","pubmatic.com","openx.net","casalemedia.com",
    "advertising.com","adsrvr.org","moatads.com","hotjar.com","mixpanel.com","segment.io",
    "amplitude.com","clarity.ms","bat.bing.com","ads.linkedin.com","snap.licdn.com",
    "analytics.tiktok.com","ads.yahoo.com","zedo.com","popads.net","revcontent.com",
    "mgid.com","chartbeat.com","nr-data.net","omtrdc.net","demdex.net","krxd.net",
    "bluekai.com","tapad.com","rlcdn.com"
  ];

  var COSMETIC_CSS = [
    'ins.adsbygoogle', '.adsbygoogle', '[id*="google_ads"]', '[id^="div-gpt-ad"]',
    '[data-ad-slot]', '[data-ad-unit]', '.ad-banner', '.ad-container', '.ad-slot',
    '.sponsored-content', '.taboola-widget', '#taboola-below-article-thumbnails',
    '.OUTBRAIN', '[data-widget-id*="outbrain"]', '#onetrust-consent-sdk',
    '[id*="onetrust-banner"]', '.cc-window', '.cookie-banner', '.cookie-consent',
    '#cookie-law-info-bar', '#CybotCookiebotDialog', '[aria-label*="cookie" i][role="dialog"]'
  ].join(', ') + ' { display: none !important; visibility: hidden !important; pointer-events: none !important; }';

  var state = window.__aitherAdblock = Object.assign({
    enabled: true,
    allowlist: [],
    customBlocklist: [],
    sessionBlocked: 0,
    reportUrl: ""
  }, window.__aitherAdblock || {});

  function normHost(h) {
    return String(h || "").trim().replace(/\.+$/, "").toLowerCase();
  }
  function isLoopback(h) {
    return h === "localhost" || h === "127.0.0.1" || h === "::1" || h.endsWith(".localhost");
  }
  function hostMatches(host, domain) {
    var h = normHost(host), d = normHost(domain);
    if (!h || !d) return false;
    return h === d || (h.length > d.length && h.endsWith("." + d));
  }
  function pageAllowlisted() {
    var page = normHost(location.hostname);
    if (!page || isLoopback(page)) return true;
    var list = Array.isArray(state.allowlist) ? state.allowlist : [];
    for (var i = 0; i < list.length; i++) {
      if (hostMatches(page, list[i])) return true;
    }
    return false;
  }
  function extractUrlHost(raw) {
    try { return normHost(new URL(String(raw || ""), location.href).hostname); }
    catch (_) { return ""; }
  }
  function shouldBlock(rawUrl) {
    if (!state.enabled || pageAllowlisted()) return "";
    var h = extractUrlHost(rawUrl);
    if (!h || isLoopback(h)) return "";
    for (var i = 0; i < DEFAULT_DOMAINS.length; i++) {
      if (hostMatches(h, DEFAULT_DOMAINS[i])) return DEFAULT_DOMAINS[i];
    }
    var custom = Array.isArray(state.customBlocklist) ? state.customBlocklist : [];
    for (var j = 0; j < custom.length; j++) {
      if (hostMatches(h, custom[j])) return normHost(custom[j]);
    }
    return "";
  }

  var origFetch = typeof window.fetch === "function" ? window.fetch.bind(window) : null;

  function reportBlocked(domain) {
    state.sessionBlocked = (state.sessionBlocked || 0) + 1;
    try {
      if (window.ipc && typeof window.ipc.postMessage === "function") {
        window.ipc.postMessage(JSON.stringify({ type: "browser:adblock-hit", domain: domain }));
        return;
      }
      if (state.reportUrl && origFetch) {
        origFetch(state.reportUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ domain: domain }),
          keepalive: true
        }).catch(function(){});
      }
    } catch (_) {}
  }

  function applyCosmetic() {
    var styleId = "__aither_adblock_css";
    var existing = document.getElementById(styleId);
    if (!state.enabled || pageAllowlisted()) {
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
      return;
    }
    if (!existing) {
      var st = document.createElement("style");
      st.id = styleId;
      st.textContent = COSMETIC_CSS;
      (document.head || document.documentElement).appendChild(st);
    }
  }

  if (origFetch) {
    window.fetch = function(input, init) {
      var url = typeof input === "string" ? input : (input && input.url ? input.url : "");
      var matched = shouldBlock(url);
      if (matched) {
        reportBlocked(matched);
        return Promise.resolve(new Response("", { status: 204, statusText: "Blocked by AitherShield" }));
      }
      return origFetch(input, init);
    };
  }

  if (window.XMLHttpRequest && XMLHttpRequest.prototype) {
    var origOpen = XMLHttpRequest.prototype.open;
    var origSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(method, url) {
      this.__aitherBlockedDomain = shouldBlock(url);
      return origOpen.apply(this, arguments);
    };
    XMLHttpRequest.prototype.send = function() {
      if (this.__aitherBlockedDomain) {
        reportBlocked(this.__aitherBlockedDomain);
        try { this.abort(); } catch (_) {}
        return;
      }
      return origSend.apply(this, arguments);
    };
  }

  window.__aitherSetAdblock = function(nextCfg) {
    if (nextCfg && typeof nextCfg === "object") {
      if (typeof nextCfg.enabled === "boolean") state.enabled = nextCfg.enabled;
      if (Array.isArray(nextCfg.allowlist)) state.allowlist = nextCfg.allowlist;
      if (Array.isArray(nextCfg.customBlocklist)) state.customBlocklist = nextCfg.customBlocklist;
      if (typeof nextCfg.reportUrl === "string") state.reportUrl = nextCfg.reportUrl;
    }
    applyCosmetic();
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", applyCosmetic, { once: true });
  } else {
    applyCosmetic();
  }
})();"#;

/// Builds a hydrated adblock initialization script pre-populated with persisted config and daemon port.
#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
pub fn build_adblock_init_script(cfg: &AdblockConfig, port: u16) -> String {
    let seed = json!({
        "enabled": cfg.enabled,
        "allowlist": cfg.allowlist,
        "customBlocklist": cfg.custom_blocklist,
        "reportUrl": format!("http://127.0.0.1:{port}/api/browser/adblock/hit"),
    });
    let seed_json = serde_json::to_string(&seed).unwrap_or_else(|_| "{}".to_string());
    format!("window.__aitherAdblock = {seed_json};\n{ADBLOCK_INIT_SCRIPT}")
}

// ---------------------------------------------------------------------------
// 2. Downloads Manager (~/.aither/browser-downloads.json & aither://downloads)
// ---------------------------------------------------------------------------

static DOWNLOAD_SEQ: AtomicU64 = AtomicU64::new(1);

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DownloadEntry {
    pub id: String,
    pub url: String,
    pub filename: String,
    pub path: String,
    pub bytes: u64,
    pub status: String,
    pub started_at: u64,
}

fn downloads_path() -> PathBuf {
    aither_home().join("browser-downloads.json")
}

fn load_downloads_at(path: &Path) -> Vec<DownloadEntry> {
    if let Ok(raw) = fs::read_to_string(path) {
        if let Ok(list) = serde_json::from_str::<Vec<DownloadEntry>>(&raw) {
            return list;
        }
    }
    Vec::new()
}

fn save_downloads_at(path: &Path, list: &[DownloadEntry]) {
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(bytes) = serde_json::to_vec_pretty(list) {
        let _ = fs::write(path, bytes);
    }
}

fn derive_download_filename(url: &str, filename: &str, path: &str) -> String {
    let clean_name = filename.trim();
    if !clean_name.is_empty() {
        return clean_name.to_string();
    }
    if !path.trim().is_empty() {
        if let Some(name) = Path::new(path.trim()).file_name().and_then(|s| s.to_str()) {
            if !name.is_empty() {
                return name.to_string();
            }
        }
    }
    let url_no_query = url.trim().split(['?', '#']).next().unwrap_or("");
    if let Some(seg) = url_no_query.rsplit('/').next() {
        if !seg.is_empty() && !seg.contains(':') {
            return seg.to_string();
        }
    }
    "download".to_string()
}

fn record_download_at(
    store_path: &Path,
    url: &str,
    filename: &str,
    path: &str,
    bytes: u64,
    status: &str,
) -> DownloadEntry {
    let now = now_unix();
    let seq = DOWNLOAD_SEQ.fetch_add(1, Ordering::Relaxed);
    let normalized_status = match status.trim().to_ascii_lowercase().as_str() {
        "in_progress" | "downloading" => "in_progress",
        "failed" | "error" => "failed",
        "cancelled" | "canceled" => "cancelled",
        _ => "completed",
    };
    let entry = DownloadEntry {
        id: format!("dl-{now}-{seq}"),
        url: url.trim().to_string(),
        filename: derive_download_filename(url, filename, path),
        path: path.trim().to_string(),
        bytes,
        status: normalized_status.to_string(),
        started_at: now,
    };
    let mut list = load_downloads_at(store_path);
    list.insert(0, entry.clone());
    if list.len() > 500 {
        list.truncate(500);
    }
    save_downloads_at(store_path, &list);
    entry
}

fn clear_downloads_at(store_path: &Path) -> Vec<DownloadEntry> {
    let empty: Vec<DownloadEntry> = Vec::new();
    save_downloads_at(store_path, &empty);
    empty
}

pub fn load_downloads() -> Vec<DownloadEntry> {
    load_downloads_at(&downloads_path())
}

pub fn record_download(
    url: &str,
    filename: &str,
    path: &str,
    bytes: u64,
    status: &str,
) -> DownloadEntry {
    record_download_at(&downloads_path(), url, filename, path, bytes, status)
}

pub fn clear_downloads() -> Vec<DownloadEntry> {
    clear_downloads_at(&downloads_path())
}

pub fn render_downloads_page(port: u16) -> String {
    let nav = browser_engines::aither_nav_html("downloads");
    format!(
        r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser — Downloads</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #07080b; color: #e8edf5; font-family: Inter, "Segoe UI", system-ui, sans-serif;
    padding: 28px 36px; max-width: 1040px; margin: 0 auto;
  }}
  h1 {{ font-size: 20px; font-weight: 700; color: #f8fafc; margin-bottom: 14px; display: flex; align-items: center; gap: 10px; }}
  .nav {{ display: flex; gap: 8px; margin-bottom: 22px; border-bottom: 1px solid #1c2538; padding-bottom: 12px; flex-wrap: wrap; }}
  .nav a {{
    text-decoration: none; color: #94a3b8; font-size: 13px; font-weight: 600;
    padding: 6px 12px; border-radius: 8px; border: 1px solid #1c2538; background: #0c0e13;
  }}
  .nav a.on {{ color: #00e5ff; border-color: rgba(0,229,255,0.55); background: rgba(0,229,255,0.10); }}
  .toolbar {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; }}
  .summary {{ font: 12px "JetBrains Mono", Consolas, monospace; color: #94a3b8; }}
  .card {{
    background: #0c0e13; border: 1px solid #1c2538; border-radius: 10px; padding: 14px 16px;
    margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }}
  .meta {{ min-width: 0; flex: 1; }}
  .title {{ font-size: 13.5px; font-weight: 600; color: #f1f5f9; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .url {{ font: 11.5px "JetBrains Mono", Consolas, monospace; color: #64748b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 2px; }}
  .sub {{ font: 11px "JetBrains Mono", Consolas, monospace; color: #94a3b8; margin-top: 4px; }}
  .acts {{ display: flex; gap: 8px; align-items: center; flex-shrink: 0; }}
  button {{
    background: #141925; color: #d8e2f0; border: 1px solid #26324a; border-radius: 6px;
    padding: 6px 11px; font-size: 12px; cursor: pointer;
  }}
  button:hover {{ border-color: #00e5ff; color: #ffffff; }}
  .badge {{ font: 700 10px "JetBrains Mono", Consolas, monospace; padding: 3px 7px; border-radius: 999px; border: 1px solid #26324a; color: #00e5ff; text-transform: uppercase; }}
  .badge.completed {{ color: #22c55e; border-color: rgba(34,197,94,0.45); }}
  .badge.failed {{ color: #f87171; border-color: rgba(248,113,113,0.45); }}
  .badge.cancelled {{ color: #fbbf24; border-color: rgba(251,191,36,0.45); }}
</style>
</head>
<body>
<h1>◈ AitherBrowser — Downloads</h1>
{nav}
<div class="toolbar">
  <span class="summary" id="summary">Loading…</span>
  <button id="clearBtn">Clear Downloads</button>
</div>
<div id="root">Loading…</div>
<script>
(() => {{
  const API = "http://127.0.0.1:{port}";
  const root = document.getElementById("root");
  const summary = document.getElementById("summary");
  const clearBtn = document.getElementById("clearBtn");

  function fmtBytes(n) {{
    const v = Number(n) || 0;
    if (v >= 1073741824) return (v / 1073741824).toFixed(2) + " GB";
    if (v >= 1048576) return (v / 1048576).toFixed(1) + " MB";
    if (v >= 1024) return (v / 1024).toFixed(1) + " KB";
    return v + " B";
  }}

  function fmtTime(ts) {{
    if (!ts) return "";
    try {{ return new Date(ts * 1000).toLocaleString(); }} catch (_) {{ return ""; }}
  }}

  async function load() {{
    try {{
      const data = await fetch(API + "/api/browser/downloads").then((r) => r.json());
      const list = Array.isArray(data) ? data : (Array.isArray(data.downloads) ? data.downloads : []);
      while (root.firstChild) root.removeChild(root.firstChild);
      summary.textContent = list.length + (list.length === 1 ? " download" : " downloads");
      if (!list.length) {{
        const empty = document.createElement("div");
        empty.className = "summary";
        empty.textContent = "No downloads recorded yet.";
        root.appendChild(empty);
        return;
      }}
      for (const item of list) {{
        const card = document.createElement("div");
        card.className = "card";
        const meta = document.createElement("div");
        meta.className = "meta";

        const title = document.createElement("div");
        title.className = "title";
        title.textContent = item.filename || item.url || "Download";

        const url = document.createElement("div");
        url.className = "url";
        url.textContent = item.url || "";

        const sub = document.createElement("div");
        sub.className = "sub";
        const parts = [fmtBytes(item.bytes)];
        if (item.path) parts.push(item.path);
        const when = fmtTime(item.started_at);
        if (when) parts.push(when);
        sub.textContent = parts.join(" · ");

        meta.append(title, url, sub);

        const acts = document.createElement("div");
        acts.className = "acts";
        const badge = document.createElement("span");
        const stRaw = String(item.status || "completed").toLowerCase();
        const st = ["completed", "in_progress", "failed", "cancelled"].includes(stRaw) ? stRaw : "completed";
        badge.className = "badge " + st;
        badge.textContent = st;
        acts.appendChild(badge);

        if (item.path) {{
          const copyBtn = document.createElement("button");
          copyBtn.textContent = "Copy Path";
          copyBtn.addEventListener("click", () => {{
            if (navigator.clipboard && navigator.clipboard.writeText) {{
              navigator.clipboard.writeText(item.path).then(() => {{
                copyBtn.textContent = "Copied ✓";
                setTimeout(() => {{ copyBtn.textContent = "Copy Path"; }}, 1500);
              }}).catch(() => {{}});
            }}
          }});
          acts.appendChild(copyBtn);
        }}

        card.append(meta, acts);
        root.appendChild(card);
      }}
    }} catch (_) {{
      root.textContent = "Failed to load downloads.";
    }}
  }}

  clearBtn.addEventListener("click", async () => {{
    await fetch(API + "/api/browser/downloads/clear", {{ method: "POST" }});
    load();
  }});

  load();
}})();
</script>
</body>
</html>"#
    )
}

// ---------------------------------------------------------------------------
// 3. Edge / Chrome / Chromium Bookmark Importer
// ---------------------------------------------------------------------------

const MAX_IMPORT_BOOKMARKS: usize = 500;
const MAX_BOOKMARK_TREE_DEPTH: usize = 64;

fn chromium_timestamp_to_unix(raw: Option<&Value>) -> u64 {
    // Chromium stores WebKit microseconds since 1601-01-01 UTC.
    // Offset between 1601-01-01 and 1970-01-01 is 11,644,473,600 seconds.
    const WEBKIT_TO_UNIX_SECS: u64 = 11_644_473_600;
    let micros = raw.and_then(|v| {
        v.as_str()
            .and_then(|s| s.parse::<u64>().ok())
            .or_else(|| v.as_u64())
    });
    match micros {
        Some(m) if m / 1_000_000 > WEBKIT_TO_UNIX_SECS => (m / 1_000_000) - WEBKIT_TO_UNIX_SECS,
        _ => now_unix(),
    }
}

fn collect_chromium_nodes(
    node: &Value,
    depth: usize,
    max_items: usize,
    seen: &mut HashSet<String>,
    out: &mut Vec<BookmarkEntry>,
) {
    if depth > MAX_BOOKMARK_TREE_DEPTH || out.len() >= max_items {
        return;
    }
    let Some(obj) = node.as_object() else {
        return;
    };
    let node_type = obj.get("type").and_then(|v| v.as_str()).unwrap_or("");
    if node_type == "url" {
        if let Some(url) = obj.get("url").and_then(|v| v.as_str()) {
            let clean = url.trim();
            if browser_engines::is_web_url(clean) && seen.insert(clean.to_string()) {
                let name = obj
                    .get("name")
                    .and_then(|v| v.as_str())
                    .map(|s| s.trim())
                    .filter(|s| !s.is_empty())
                    .unwrap_or(clean);
                out.push(BookmarkEntry {
                    url: clean.to_string(),
                    title: name.to_string(),
                    added_at: chromium_timestamp_to_unix(obj.get("date_added")),
                });
            }
        }
        return;
    }
    if let Some(children) = obj.get("children").and_then(|v| v.as_array()) {
        for child in children {
            if out.len() >= max_items {
                break;
            }
            collect_chromium_nodes(child, depth + 1, max_items, seen, out);
        }
    }
}

pub fn parse_chromium_bookmarks_json(raw: &str, max_items: usize) -> Vec<BookmarkEntry> {
    let Ok(val) = serde_json::from_str::<Value>(raw) else {
        return Vec::new();
    };
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    if let Some(roots) = val.get("roots").and_then(|v| v.as_object()) {
        for (_root_name, root_val) in roots {
            if out.len() >= max_items {
                break;
            }
            collect_chromium_nodes(root_val, 0, max_items, &mut seen, &mut out);
        }
    }
    out
}

fn discover_chromium_bookmark_files() -> Vec<(&'static str, PathBuf)> {
    let mut candidates = Vec::new();
    if let Ok(local_app_data) = std::env::var("LOCALAPPDATA") {
        let base = PathBuf::from(local_app_data);
        candidates.push((
            "edge",
            base.join("Microsoft")
                .join("Edge")
                .join("User Data")
                .join("Default")
                .join("Bookmarks"),
        ));
        candidates.push((
            "chrome",
            base.join("Google")
                .join("Chrome")
                .join("User Data")
                .join("Default")
                .join("Bookmarks"),
        ));
    }
    if let Ok(home) = std::env::var("HOME") {
        let cfg = PathBuf::from(home).join(".config");
        candidates.push((
            "chromium",
            cfg.join("chromium").join("Default").join("Bookmarks"),
        ));
        candidates.push((
            "chrome",
            cfg.join("google-chrome").join("Default").join("Bookmarks"),
        ));
        candidates.push((
            "edge",
            cfg.join("microsoft-edge").join("Default").join("Bookmarks"),
        ));
    }
    candidates
}

pub fn import_chromium_bookmarks_from_paths(
    paths: &[(&str, PathBuf)],
    lib: &mut BrowserLibrary,
) -> Value {
    let mut existing: HashSet<String> = lib.bookmarks.iter().map(|b| b.url.clone()).collect();
    let mut imported_entries: Vec<BookmarkEntry> = Vec::new();
    let mut sources: Vec<String> = Vec::new();

    for (label, path) in paths {
        if imported_entries.len() >= MAX_IMPORT_BOOKMARKS {
            break;
        }
        let Ok(raw) = fs::read_to_string(path) else {
            continue;
        };
        let remaining = MAX_IMPORT_BOOKMARKS - imported_entries.len();
        let parsed = parse_chromium_bookmarks_json(&raw, remaining);
        if parsed.is_empty() {
            continue;
        }
        sources.push(format!("{label}:{}", path.to_string_lossy()));
        for entry in parsed {
            if imported_entries.len() >= MAX_IMPORT_BOOKMARKS {
                break;
            }
            if existing.insert(entry.url.clone()) {
                imported_entries.push(entry);
            }
        }
    }

    let imported = imported_entries.len();
    lib.bookmarks.extend(imported_entries);
    if lib.bookmarks.len() > 750 {
        lib.bookmarks.truncate(750);
    }

    json!({
        "ok": true,
        "imported": imported,
        "totalBookmarks": lib.bookmarks.len(),
        "sources": sources,
    })
}

pub fn import_chromium_bookmarks() -> Value {
    let candidates = discover_chromium_bookmark_files();
    let mut lib = browser_engines::load_library();
    let result = import_chromium_bookmarks_from_paths(&candidates, &mut lib);
    if result["imported"].as_u64().unwrap_or(0) > 0 {
        browser_engines::save_library(&lib);
    }
    result
}

// ---------------------------------------------------------------------------
// 4. Live "This Page" DOM Context Bridge
// ---------------------------------------------------------------------------

pub const MAX_PAGE_TEXT_EXCERPT_CHARS: usize = 12_000;
const MAX_PAGE_SELECTION_CHARS: usize = 4_000;
const MAX_PAGE_TITLE_CHARS: usize = 512;

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct PageContextSnapshot {
    pub url: String,
    pub title: String,
    pub selection: String,
    pub text_excerpt: String,
    pub updated_at: u64,
}

pub type SharedPageContext = Arc<Mutex<PageContextSnapshot>>;

pub fn new_page_context_store() -> SharedPageContext {
    Arc::new(Mutex::new(PageContextSnapshot::default()))
}

fn truncate_chars(s: &str, max_chars: usize) -> String {
    s.chars().take(max_chars).collect()
}

pub fn update_page_context(
    store: &SharedPageContext,
    url: &str,
    title: &str,
    selection: &str,
    text_excerpt: &str,
) -> PageContextSnapshot {
    let snap = PageContextSnapshot {
        url: url.trim().to_string(),
        title: truncate_chars(title.trim(), MAX_PAGE_TITLE_CHARS),
        selection: truncate_chars(selection.trim(), MAX_PAGE_SELECTION_CHARS),
        text_excerpt: truncate_chars(text_excerpt.trim(), MAX_PAGE_TEXT_EXCERPT_CHARS),
        updated_at: now_unix(),
    };
    if let Ok(mut guard) = store.lock() {
        *guard = snap.clone();
    }
    snap
}

pub fn update_page_context_from_value(
    store: &SharedPageContext,
    body: &Value,
) -> PageContextSnapshot {
    let url = body.get("url").and_then(|v| v.as_str()).unwrap_or("");
    let title = body.get("title").and_then(|v| v.as_str()).unwrap_or("");
    let selection = body.get("selection").and_then(|v| v.as_str()).unwrap_or("");
    let text_excerpt = body
        .get("text_excerpt")
        .or_else(|| body.get("textExcerpt"))
        .and_then(|v| v.as_str())
        .unwrap_or("");
    update_page_context(store, url, title, selection, text_excerpt)
}

pub fn get_page_context(store: &SharedPageContext) -> PageContextSnapshot {
    store.lock().map(|g| g.clone()).unwrap_or_default()
}

/// Safe DOM snapshot extractor injected via `with_initialization_script` or evaluated on demand.
/// Hooks `DOMContentLoaded`, `load`, and debounced `selectionchange` (and runs immediately when
/// `document.readyState !== "loading"`), posting `{ url, title, selection, text_excerpt }` to
/// `window.ipc` and/or `http://127.0.0.1:<port>/api/browser/page-context`.
#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
pub const THIS_PAGE_EXTRACT_JS: &str = r#"(function(){
  function extractAndPost() {
    try {
      var sel = "";
      try {
        var s = window.getSelection && window.getSelection();
        sel = s ? String(s.toString() || "").slice(0, 4000) : "";
      } catch (_) {}
      var text = "";
      try {
        text = document.body && typeof document.body.innerText === "string"
          ? document.body.innerText.slice(0, 12000)
          : "";
      } catch (_) {}
      var payload = {
        url: String(location.href || ""),
        title: String(document.title || "").slice(0, 512),
        selection: sel,
        text_excerpt: text
      };
      if (window.ipc && typeof window.ipc.postMessage === "function") {
        window.ipc.postMessage(JSON.stringify(Object.assign({ type: "browser:page-context" }, payload)));
      }
      var port = Number(window.__aitherPort) || 47931;
      if (typeof fetch === "function") {
        fetch("http://127.0.0.1:" + port + "/api/browser/page-context", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          keepalive: true
        }).catch(function(){});
      }
      return payload;
    } catch (_) {
      return null;
    }
  }

  window.__aitherExtractPageContext = extractAndPost;

  if (!window.__aitherPageContextHooked) {
    window.__aitherPageContextHooked = true;
    var selTimer = null;
    document.addEventListener("DOMContentLoaded", extractAndPost, { once: true });
    window.addEventListener("load", extractAndPost, { once: true });
    document.addEventListener("selectionchange", function() {
      if (selTimer) clearTimeout(selTimer);
      selTimer = setTimeout(extractAndPost, 250);
    });
  }

  if (document.readyState !== "loading") {
    return extractAndPost();
  }
  return null;
})();"#;

/// Builds `THIS_PAGE_EXTRACT_JS` pinned to a specific loopback daemon port.
#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
pub fn build_this_page_extract_js(port: u16) -> String {
    format!("window.__aitherPort = {port};\n{THIS_PAGE_EXTRACT_JS}")
}

// ---------------------------------------------------------------------------
// 5. Windows Default Browser Registration (HKCU via reg.exe, safe no-op on Linux)
// ---------------------------------------------------------------------------

const AITHER_PROG_ID: &str = "AitherBrowserURL";

/// Validates a Windows executable path before writing it into HKCU shell open commands.
/// Rejects empty strings, control chars, shell metacharacters, quotes, trailing backslashes
/// (which could escape closing quotes in `"{exe}" "%1"`), and non-`.exe` targets.
#[cfg_attr(not(windows), allow(dead_code))]
pub fn validate_windows_exe_path(raw: &str) -> Result<String, String> {
    if raw.chars().any(|c| c.is_control()) {
        return Err("executable path contains control characters".to_string());
    }
    let clean = raw.trim();
    if clean.is_empty() {
        return Err("executable path is empty".to_string());
    }
    if clean.ends_with('\\') {
        return Err("executable path must not end with a trailing backslash".to_string());
    }
    if clean
        .chars()
        .any(|c| matches!(c, '"' | '%' | '&' | '|' | '<' | '>' | '^'))
    {
        return Err("executable path contains disallowed characters".to_string());
    }
    if !clean.to_ascii_lowercase().ends_with(".exe") {
        return Err("executable path must target a .exe binary".to_string());
    }
    Ok(clean.to_string())
}

#[cfg(windows)]
fn run_reg(args: &[&str]) -> Result<String, String> {
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};

    let out = Command::new("reg.exe")
        .args(args)
        .creation_flags(0x0800_0000) // CREATE_NO_WINDOW
        .stdin(Stdio::null())
        .output()
        .map_err(|e| format!("reg.exe failed to spawn: {e}"))?;
    if out.status.success() {
        Ok(String::from_utf8_lossy(&out.stdout).to_string())
    } else {
        let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
        Err(if stderr.is_empty() {
            format!("reg.exe exited with {:?}", out.status.code())
        } else {
            stderr
        })
    }
}

#[cfg(windows)]
pub fn default_browser_status() -> Value {
    let registered = run_reg(&[
        "query",
        r"HKCU\Software\RegisteredApplications",
        "/v",
        "AitherBrowser",
    ])
    .is_ok();

    let current_https = run_reg(&[
        "query",
        r"HKCU\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
        "/v",
        "ProgId",
    ])
    .ok()
    .and_then(|out| {
        out.lines()
            .find(|l| l.contains("ProgId"))
            .and_then(|l| l.split_whitespace().last())
            .map(|s| s.to_string())
    })
    .unwrap_or_default();

    let is_default_https = current_https.eq_ignore_ascii_case(AITHER_PROG_ID);

    json!({
        "ok": true,
        "platform": "windows",
        "supported": true,
        "registered": registered,
        "isDefaultHttps": is_default_https,
        "currentHttpsProgId": current_https,
        "progId": AITHER_PROG_ID,
    })
}

#[cfg(not(windows))]
pub fn default_browser_status() -> Value {
    json!({
        "ok": true,
        "platform": std::env::consts::OS,
        "supported": false,
        "registered": false,
        "isDefaultHttps": false,
        "currentHttpsProgId": "",
        "progId": AITHER_PROG_ID,
        "note": "HKCU Windows default browser registration is only supported on Windows.",
    })
}

#[cfg(windows)]
pub fn register_default_browser_hkcu(exe_path: &str) -> Value {
    let resolved = if exe_path.trim().is_empty() {
        std::env::current_exe()
            .ok()
            .map(|p| p.to_string_lossy().to_string())
            .unwrap_or_default()
    } else {
        exe_path.trim().to_string()
    };

    let resolved = match validate_windows_exe_path(&resolved) {
        Ok(valid) => valid,
        Err(reason) => {
            return json!({
                "ok": false,
                "platform": "windows",
                "supported": true,
                "registered": false,
                "error": format!("invalid executable path for HKCU default browser registration: {reason}"),
            });
        }
    };

    let open_cmd = format!(r#""{resolved}" "%1""#);
    let icon_val = format!("{resolved},0");

    let ops: Vec<Vec<&str>> = vec![
        vec![
            "add",
            r"HKCU\Software\RegisteredApplications",
            "/v",
            "AitherBrowser",
            "/t",
            "REG_SZ",
            "/d",
            r"Software\Clients\StartMenuInternet\AitherBrowser\Capabilities",
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Clients\StartMenuInternet\AitherBrowser",
            "/ve",
            "/t",
            "REG_SZ",
            "/d",
            "AitherBrowser",
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Clients\StartMenuInternet\AitherBrowser\Capabilities",
            "/v",
            "ApplicationName",
            "/t",
            "REG_SZ",
            "/d",
            "AitherBrowser",
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Clients\StartMenuInternet\AitherBrowser\Capabilities",
            "/v",
            "ApplicationDescription",
            "/t",
            "REG_SZ",
            "/d",
            "AitherOS Native Zero-Electron Browser",
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Clients\StartMenuInternet\AitherBrowser\Capabilities\Startmenu",
            "/v",
            "StartMenuInternet",
            "/t",
            "REG_SZ",
            "/d",
            "AitherBrowser",
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Clients\StartMenuInternet\AitherBrowser\Capabilities\URLAssociations",
            "/v",
            "http",
            "/t",
            "REG_SZ",
            "/d",
            AITHER_PROG_ID,
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Clients\StartMenuInternet\AitherBrowser\Capabilities\URLAssociations",
            "/v",
            "https",
            "/t",
            "REG_SZ",
            "/d",
            AITHER_PROG_ID,
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Clients\StartMenuInternet\AitherBrowser\shell\open\command",
            "/ve",
            "/t",
            "REG_SZ",
            "/d",
            &open_cmd,
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Classes\AitherBrowserURL",
            "/ve",
            "/t",
            "REG_SZ",
            "/d",
            "AitherBrowser URL",
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Classes\AitherBrowserURL",
            "/v",
            "URL Protocol",
            "/t",
            "REG_SZ",
            "/d",
            "",
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Classes\AitherBrowserURL\DefaultIcon",
            "/ve",
            "/t",
            "REG_SZ",
            "/d",
            &icon_val,
            "/f",
        ],
        vec![
            "add",
            r"HKCU\Software\Classes\AitherBrowserURL\shell\open\command",
            "/ve",
            "/t",
            "REG_SZ",
            "/d",
            &open_cmd,
            "/f",
        ],
    ];

    let mut errors = Vec::new();
    for args in &ops {
        if let Err(e) = run_reg(args) {
            errors.push(e);
        }
    }

    let ok = errors.is_empty();
    json!({
        "ok": ok,
        "platform": "windows",
        "supported": true,
        "registered": ok,
        "exePath": resolved,
        "progId": AITHER_PROG_ID,
        "errors": errors,
    })
}

#[cfg(not(windows))]
pub fn register_default_browser_hkcu(exe_path: &str) -> Value {
    json!({
        "ok": false,
        "platform": std::env::consts::OS,
        "supported": false,
        "registered": false,
        "exePath": exe_path.trim(),
        "progId": AITHER_PROG_ID,
        "note": "HKCU Windows default browser registration is a no-op on non-Windows hosts.",
    })
}

// ---------------------------------------------------------------------------
// 6. Upgraded AitherBrowser Chrome v2 HTML (DarkGlass Obsidian, zero innerHTML)
// ---------------------------------------------------------------------------

pub const AITHER_BROWSER_CHROME_V2_HTML: &str = r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    height: 100%; width: 100%; overflow: hidden;
    background: #07080b; color: #e8edf5;
    font-family: Inter, "Segoe UI", system-ui, sans-serif;
    user-select: none;
  }
  .chrome-root {
    width: 100%; display: flex; flex-direction: column;
    background: #07080b; overflow: visible; position: relative;
  }
  .tabs {
    height: 38px; display: flex; align-items: flex-end; gap: 4px;
    padding: 4px 8px 0; background: #07080b; border-bottom: 1px solid #161d2d;
    overflow-x: auto; overflow-y: hidden; scrollbar-width: none;
  }
  .tabs::-webkit-scrollbar { display: none; }
  .tab {
    height: 30px; max-width: 210px; min-width: 92px; display: flex; align-items: center; gap: 6px;
    padding: 0 8px 0 10px; border-radius: 7px 7px 0 0; cursor: pointer;
    background: #0d111a; color: #94a3b8; border: 1px solid #182033; border-bottom: none;
    font-size: 11.5px; transition: background 80ms ease, color 80ms ease, border-color 80ms ease;
    flex-shrink: 0;
  }
  .tab:hover { background: #141b29; color: #e2e8f0; }
  .tab.active {
    background: #0c0e13; color: #ffffff; border-color: rgba(0,229,255,0.45);
    box-shadow: inset 0 2px 0 #00e5ff;
  }
  .tab.agent { border-color: rgba(245,158,11,0.35); }
  .tab.agent.active { border-color: rgba(245,158,11,0.75); box-shadow: inset 0 2px 0 #f59e0b; }
  .tab.private { border-color: rgba(168,85,247,0.38); }
  .tab.private.active { border-color: rgba(168,85,247,0.78); box-shadow: inset 0 2px 0 #a855f7; }
  .tab .badge {
    font: 700 9px/1 "JetBrains Mono", Consolas, monospace; padding: 2px 4px; border-radius: 4px;
    flex-shrink: 0;
  }
  .tab.human .badge { color: #00e5ff; background: rgba(0,229,255,0.10); }
  .tab.agent .badge { color: #fbbf24; background: rgba(245,158,11,0.14); }
  .tab.private .badge { color: #c084fc; background: rgba(168,85,247,0.16); }
  .tab .title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .tab .close {
    width: 16px; height: 16px; display: grid; place-items: center; border-radius: 4px;
    font-size: 12px; color: #64748b; flex-shrink: 0;
  }
  .tab .close:hover { background: rgba(239,68,68,0.22); color: #fca5a5; }
  .tab-add {
    height: 24px; margin-bottom: 3px; padding: 0 8px; border-radius: 6px; font-size: 11px; font-weight: 600;
    background: #111622; color: #cbd5e1; border: 1px solid #1e293b; cursor: pointer; flex-shrink: 0;
  }
  .tab-add:hover { border-color: #00e5ff; color: #ffffff; }
  .tab-add.plus-btn { width: 26px; padding: 0; font-size: 14px; font-weight: 700; }
  .tab-add.agent-btn { color: #fbbf24; border-color: rgba(245,158,11,0.35); }
  .tab-add.agent-btn:hover { border-color: #f59e0b; color: #fef3c7; }
  .tab-add.private-btn { color: #c084fc; border-color: rgba(168,85,247,0.38); }
  .tab-add.private-btn:hover { border-color: #a855f7; color: #f3e8ff; }
  .profile-pill {
    margin-left: auto; margin-bottom: 5px;
    font: 700 9.5px/1 "JetBrains Mono", Consolas, monospace; padding: 4px 8px; border-radius: 999px;
    border: 1px solid rgba(0,229,255,0.32); color: #00e5ff; background: rgba(0,229,255,0.08);
    white-space: nowrap; flex-shrink: 0;
  }
  .profile-pill.agent {
    border-color: rgba(245,158,11,0.55); color: #fbbf24; background: rgba(245,158,11,0.12);
  }
  .profile-pill.private {
    border-color: rgba(168,85,247,0.58); color: #c084fc; background: rgba(168,85,247,0.14);
  }
  .bar {
    height: 46px; display: flex; align-items: center; gap: 6px;
    padding: 4px 8px; background: #0c0e13; border-bottom: 1px solid #1c2538;
    overflow: hidden;
  }
  .nav-group, .right-group {
    display: flex; align-items: center; gap: 4px; flex-shrink: 0;
  }
  button {
    height: 28px; display: inline-flex; align-items: center; justify-content: center;
    background: #141925; color: #d8e2f0; border: 1px solid #1c2538;
    border-radius: 7px; padding: 0 8px; font-size: 11.5px; line-height: 1; cursor: pointer;
    white-space: nowrap; flex-shrink: 0;
  }
  button:hover { border-color: #00e5ff; color: #ffffff; }
  button.active-toggle {
    border-color: #00e5ff; color: #00e5ff; background: rgba(0,229,255,0.12);
  }
  .nav-btn { width: 28px; padding: 0; font-size: 12.5px; font-weight: 600; }
  .omnibox {
    flex: 1 1 auto; min-width: min(320px, 46vw); height: 32px;
    display: flex; align-items: center; gap: 4px;
    padding: 0 4px 0 10px; border-radius: 9px;
    background: #07080b; border: 1px solid #26324a;
  }
  .omnibox:focus-within { border-color: #00e5ff; box-shadow: 0 0 0 1px rgba(0,229,255,0.18); }
  #urlIn {
    flex: 1 1 auto; min-width: 120px; height: 28px; border: none; background: transparent;
    color: #f1f5f9; font-family: "JetBrains Mono", Consolas, monospace; font-size: 12px; outline: none;
  }
  .omni-btn {
    height: 24px; padding: 0 7px; border-radius: 6px; font-size: 11px;
    background: #111622; border-color: #1e293b;
  }
  #starBtn { width: 26px; padding: 0; font-size: 13px; }
  #starBtn.saved { color: #facc15; border-color: rgba(250,204,21,0.55); }
  .shield-btn {
    height: 24px; font: 600 10.5px/1 "JetBrains Mono", Consolas, monospace;
    padding: 0 7px; display: inline-flex; align-items: center; gap: 4px;
    color: #94a3b8; border-color: #1e293b; border-radius: 6px; background: #111622;
  }
  .shield-btn.on {
    color: #00e5ff; border-color: rgba(0,229,255,0.45); background: rgba(0,229,255,0.10);
  }
  .eng-pill {
    height: 28px; display: inline-flex; align-items: center; gap: 6px;
    padding: 0 8px; border-radius: 7px; background: #111622; border: 1px solid #1c2538;
    font-size: 11px; color: #94a3b8; cursor: pointer;
  }
  .eng-pill:hover { border-color: #00e5ff; color: #ffffff; }
  .dot { width: 6px; height: 6px; border-radius: 50%; background: #475569; display: inline-block; flex-shrink: 0; }
  .dot.on { background: #22c55e; box-shadow: 0 0 6px #22c55e; }
  .dot.warn { background: #f59e0b; box-shadow: 0 0 6px #f59e0b; }
  #menuBtn { width: 30px; padding: 0; font-size: 14px; font-weight: 700; letter-spacing: 1px; }
  #findWrap {
    display: none; align-items: center; gap: 6px; height: 38px;
    padding: 4px 10px; background: #0c0e13; border-bottom: 1px solid #1c2538;
  }
  #findWrap.open { display: flex; }
  #findIn {
    flex: 0 1 240px; height: 26px; padding: 0 9px; border-radius: 6px;
    background: #07080b; color: #f8fafc; border: 1px solid #00e5ff;
    font: 11.5px "JetBrains Mono", Consolas, monospace; outline: none;
  }
  #moreMenu {
    display: none; position: fixed; top: 86px; right: 8px; width: 256px; z-index: 9999;
    background: #0c0e13; border: 1px solid #26324a; border-radius: 10px;
    padding: 6px; box-shadow: 0 12px 32px rgba(0,0,0,0.65);
    flex-direction: column; gap: 3px;
  }
  #moreMenu.open { display: flex; }
  .menu-item {
    width: 100%; height: 27px; justify-content: space-between; padding: 0 9px;
    background: transparent; border: 1px solid transparent; border-radius: 6px;
    font-size: 11.5px; color: #d8e2f0;
  }
  .menu-item:hover { background: #141b29; border-color: rgba(0,229,255,0.35); color: #ffffff; }
  .menu-sep { height: 1px; background: #1c2538; margin: 3px 2px; }
  .menu-row {
    display: flex; align-items: center; justify-content: space-between; gap: 4px;
    padding: 2px 4px;
  }
  .menu-lbl { font-size: 11px; color: #94a3b8; padding-left: 4px; }
  .menu-z { height: 24px; padding: 0 8px; font-size: 11px; }
</style>
</head>
<body>
<div class="chrome-root">
  <div class="tabs" id="tabStrip">
    <button class="tab-add plus-btn" id="newHumanTab" title="New Human Tab (Ctrl+T)">+</button>
    <button class="tab-add agent-btn" id="newAgentTab" title="New Isolated Agent Tab (Separate Cookies)">+ Agent</button>
    <button class="tab-add private-btn" id="newPrivateTab" title="New InPrivate Ephemeral Tab (Ctrl+Shift+N)">+ Private</button>
    <span class="profile-pill" id="profilePill">HUMAN</span>
  </div>
  <div class="bar">
    <div class="nav-group">
      <button class="nav-btn" id="backBtn" title="Back">&lt;</button>
      <button class="nav-btn" id="fwdBtn" title="Forward">&gt;</button>
      <button class="nav-btn" id="relBtn" title="Reload">↻</button>
    </div>
    <div class="omnibox">
      <input id="urlIn" type="text" value="aither://start" spellcheck="false" />
      <button class="omni-btn" id="starBtn" title="Bookmark Page">☆</button>
      <button class="shield-btn on" id="shieldBtn" title="Toggle AitherShield Adblock &amp; Tracker Blocker">Shield <span id="shieldCount">0</span></button>
      <button class="omni-btn" id="goBtn">Go</button>
    </div>
    <div class="right-group">
      <button id="splitBtn" title="Toggle Split-Pane View">Split</button>
      <button id="sidecarBtn" title="Toggle awconnect Sidecar">awconnect</button>
      <button class="eng-pill" id="engPill" title="Browser Engines (Chuzz / Obscura)">
        <span class="dot" id="chuzzDot"></span>
        <span class="dot" id="obscuraDot"></span>
        <span>Engines</span>
      </button>
      <button id="menuBtn" title="More Tools &amp; Pages">⋯</button>
    </div>
  </div>
  <div id="findWrap">
    <input id="findIn" type="text" placeholder="Find in page..." spellcheck="false" />
    <button id="findPrev" title="Previous">Prev</button>
    <button id="findNext" title="Next">Next</button>
    <button id="findClose" title="Close Find">x</button>
  </div>
</div>
<div id="moreMenu">
  <button class="menu-item" data-u="aither://start"><span>Obsidian Start</span><span>aither://start</span></button>
  <button class="menu-item" data-u="aither://bookmarks"><span>Bookmarks</span><span>Ctrl+B</span></button>
  <button class="menu-item" data-u="aither://history"><span>History</span><span>Ctrl+H</span></button>
  <button class="menu-item" data-u="aither://downloads"><span>Downloads</span><span>Ctrl+J</span></button>
  <button class="menu-item" data-u="aither://passwords"><span>Passwords</span><span>Vault</span></button>
  <button class="menu-item" data-u="aither://extensions"><span>Extensions</span><span>awconnect</span></button>
  <button class="menu-item" data-u="aither://engines"><span>Engines</span><span>WebView2 / Chuzz / Obscura</span></button>
  <div class="menu-sep"></div>
  <button class="menu-item" id="findBtn"><span>Find in Page</span><span>Ctrl+F</span></button>
  <div class="menu-row">
    <span class="menu-lbl">Zoom</span>
    <div class="nav-group">
      <button class="menu-z" id="zoomOutBtn" title="Zoom Out (Ctrl+-)">-</button>
      <button class="menu-z" id="zoomResetBtn" title="Reset Zoom (Ctrl+0)">100%</button>
      <button class="menu-z" id="zoomInBtn" title="Zoom In (Ctrl+=)">+</button>
    </div>
  </div>
  <button class="menu-item" id="importBtn"><span>Import Bookmarks</span><span>Edge / Chrome</span></button>
  <button class="menu-item" id="popoutBtn"><span>Popout Tab</span><span>New Window</span></button>
  <button class="menu-item" id="chuzzBtn"><span>Open in Chuzz</span><span>Blitz</span></button>
  <button class="menu-item" id="obscuraBtn"><span>Open in Obscura</span><span>:3000</span></button>
</div>
<script>
(() => {
  const API = window.location.origin;
  const inp = document.getElementById("urlIn");
  const tabStrip = document.getElementById("tabStrip");
  const newHumanBtn = document.getElementById("newHumanTab");
  const newAgentBtn = document.getElementById("newAgentTab");
  const newPrivateBtn = document.getElementById("newPrivateTab");
  const profilePill = document.getElementById("profilePill");
  const sidecarBtn = document.getElementById("sidecarBtn");
  const splitBtn = document.getElementById("splitBtn");
  const popoutBtn = document.getElementById("popoutBtn");
  const shieldBtn = document.getElementById("shieldBtn");
  const shieldCount = document.getElementById("shieldCount");
  const importBtn = document.getElementById("importBtn");
  const starBtn = document.getElementById("starBtn");
  const findWrap = document.getElementById("findWrap");
  const findIn = document.getElementById("findIn");
  const menuBtn = document.getElementById("menuBtn");
  const moreMenu = document.getElementById("moreMenu");
  const chuzzDot = document.getElementById("chuzzDot");
  const obscuraDot = document.getElementById("obscuraDot");
  let activeId = 1;
  let bookmarkedUrls = new Set();
  let adblockEnabled = true;

  function send(act, extra) {
    if (window.ipc && window.ipc.postMessage) {
      window.ipc.postMessage(JSON.stringify(Object.assign({ type: "browser:ctl", action: act }, extra || {})));
    }
  }
  function postChromeHeight(targetCss) {
    const height = Math.ceil(Number(targetCss) || 92);
    if (window.ipc && window.ipc.postMessage) {
      window.ipc.postMessage(JSON.stringify({
        type: "browser:chrome-height",
        height,
        neededCss: height,
        innerHeight: window.innerHeight || 0,
        dpr: Number(window.devicePixelRatio) || 1,
      }));
    }
  }
  function currentBaseChromeHeight() {
    return findWrap.classList.contains("open") ? 130 : 92;
  }
  function setMenuOpen(open) {
    const next = Boolean(open);
    moreMenu.classList.toggle("open", next);
    menuBtn.classList.toggle("active-toggle", next);
    if (next) {
      postChromeHeight(540);
      requestAnimationFrame(() => {
        if (!moreMenu.classList.contains("open")) return;
        const rect = moreMenu.getBoundingClientRect();
        const needed = Math.max(540, Math.ceil(rect.bottom + 14));
        postChromeHeight(needed);
      });
    } else {
      postChromeHeight(currentBaseChromeHeight());
    }
  }
  function setFindOpen(open) {
    const next = Boolean(open);
    findWrap.classList.toggle("open", next);
    if (!moreMenu.classList.contains("open")) {
      postChromeHeight(next ? 130 : 92);
    }
    if (next) {
      findIn.focus();
      findIn.select();
    }
  }
  function reportWebviewMetrics() {
    try {
      fetch(API + "/api/debug/webview-metrics", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          role: "browser-chrome",
          innerWidth: window.innerWidth || 0,
          innerHeight: window.innerHeight || 0,
          devicePixelRatio: Number(window.devicePixelRatio) || 1,
        }),
        keepalive: true,
      }).catch(() => {});
    } catch {}
  }
  function normUrl(raw) {
    let u = String(raw || "").trim();
    if (!u) return "";
    if (/^aither:\/\//i.test(u)) {
      const p = u.slice(9).toLowerCase().replace(/^\/+/, "");
      if (p.startsWith("bookmarks")) u = API + "/aither-page/bookmarks";
      else if (p.startsWith("history")) u = API + "/aither-page/history";
      else if (p.startsWith("downloads")) u = API + "/aither-page/downloads";
      else if (p.startsWith("extensions")) u = API + "/aither-page/extensions";
      else if (p.startsWith("passwords")) u = API + "/aither-page/passwords";
      else if (p.startsWith("engines") || p.startsWith("settings")) u = API + "/aither-page/engines";
      else if (p.startsWith("start") || p.startsWith("newtab") || p === "") u = API + "/aither-page/start";
      else if (p.startsWith("one")) u = "https://app.aitherium.com/one";
      else if (p.startsWith("mission")) u = "http://127.0.0.1:9446";
      else if (p.startsWith("studio")) u = "https://app.aitherium.com/studio?mode=media";
      else u = API + "/aither-page/start";
    } else if (!/^https?:\/\//i.test(u)) {
      u = u.includes(".") && !u.includes(" ") ? "https://" + u : "https://duckduckgo.com/?q=" + encodeURIComponent(u);
    }
    return u;
  }
  function refreshStar() {
    const saved = bookmarkedUrls.has(inp.value.trim());
    starBtn.textContent = saved ? "★" : "☆";
    starBtn.classList.toggle("saved", saved);
  }
  function renderShield(cfg) {
    if (!cfg || typeof cfg !== "object") return;
    if (typeof cfg.enabled === "boolean") adblockEnabled = cfg.enabled;
    const count = Number(cfg.blockedCount != null ? cfg.blockedCount : cfg.blocked_count) || 0;
    shieldCount.textContent = String(count);
    shieldBtn.classList.toggle("on", adblockEnabled);
    shieldBtn.title = adblockEnabled
      ? "AitherShield ON (" + count + " blocked) — click to pause"
      : "AitherShield PAUSED (" + count + " blocked) — click to enable";
  }
  async function syncEnginesAndLibrary() {
    try {
      const [eng, lib, adb] = await Promise.all([
        fetch(API + "/api/browser/engines").then((r) => r.json()).catch(() => null),
        fetch(API + "/api/browser/library").then((r) => r.json()).catch(() => null),
        fetch(API + "/api/browser/adblock").then((r) => r.json()).catch(() => null),
      ]);
      if (eng) {
        chuzzDot.className = "dot" + (eng.chuzz && eng.chuzz.installed ? " on" : "");
        obscuraDot.className = "dot" + (eng.obscura && eng.obscura.reachable ? " warn" : "");
      }
      if (lib && Array.isArray(lib.bookmarks)) {
        bookmarkedUrls = new Set(lib.bookmarks.map((b) => b.url));
        refreshStar();
      }
      if (adb) renderShield(adb);
    } catch {}
  }
  function nav(raw) {
    const u = normUrl(raw);
    if (!u) return;
    inp.value = u;
    refreshStar();
    setMenuOpen(false);
    send("navigate", { url: u });
  }
  document.getElementById("goBtn").addEventListener("click", () => nav(inp.value));
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") nav(inp.value); });
  document.getElementById("backBtn").addEventListener("click", () => send("back"));
  document.getElementById("fwdBtn").addEventListener("click", () => send("forward"));
  document.getElementById("relBtn").addEventListener("click", () => send("reload"));
  document.getElementById("engPill").addEventListener("click", () => nav("aither://engines"));
  document.getElementById("zoomOutBtn").addEventListener("click", () => send("zoom-out"));
  document.getElementById("zoomResetBtn").addEventListener("click", () => send("zoom-reset"));
  document.getElementById("zoomInBtn").addEventListener("click", () => send("zoom-in"));
  menuBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    setMenuOpen(!moreMenu.classList.contains("open"));
  });
  document.addEventListener("click", (e) => {
    if (moreMenu.classList.contains("open") && !moreMenu.contains(e.target) && e.target !== menuBtn) {
      setMenuOpen(false);
    }
  });
  starBtn.addEventListener("click", async () => {
    const u = inp.value.trim();
    if (!u) return;
    try {
      const res = await fetch(API + "/api/browser/bookmarks", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: u, title: u.replace(/^https?:\/\//, "").split("/")[0] || u }),
      }).then((r) => r.json());
      if (res && Array.isArray(res.bookmarks)) {
        bookmarkedUrls = new Set(res.bookmarks.map((b) => b.url));
        refreshStar();
      }
    } catch {}
  });
  shieldBtn.addEventListener("click", async () => {
    const next = !adblockEnabled;
    try {
      const res = await fetch(API + "/api/browser/adblock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: next }),
      }).then((r) => r.json());
      renderShield(res);
      send("adblock-sync", { enabled: next });
    } catch {}
  });
  importBtn.addEventListener("click", async () => {
    const lbl = importBtn.querySelector("span");
    if (lbl) lbl.textContent = "Importing…";
    try {
      const res = await fetch(API + "/browser/import-chromium", { method: "POST" }).then((r) => r.json());
      const added = Number(res && res.imported) || 0;
      if (lbl) lbl.textContent = added > 0 ? ("Imported +" + added) : "Bookmarks Synced";
      syncEnginesAndLibrary();
    } catch {
      if (lbl) lbl.textContent = "Import Err";
    }
    setTimeout(() => { if (lbl) lbl.textContent = "Import Bookmarks"; setMenuOpen(false); }, 1800);
  });
  document.getElementById("findBtn").addEventListener("click", () => {
    setMenuOpen(false);
    setFindOpen(!findWrap.classList.contains("open"));
  });
  document.getElementById("findClose").addEventListener("click", () => setFindOpen(false));
  document.getElementById("findNext").addEventListener("click", () => send("find", { query: findIn.value, backward: false }));
  document.getElementById("findPrev").addEventListener("click", () => send("find", { query: findIn.value, backward: true }));
  findIn.addEventListener("keydown", (e) => {
    if (e.key === "Enter") send("find", { query: findIn.value, backward: e.shiftKey });
    else if (e.key === "Escape") setFindOpen(false);
  });
  document.getElementById("chuzzBtn").addEventListener("click", async () => {
    const u = normUrl(inp.value);
    setMenuOpen(false);
    try {
      const r = await fetch(API + "/chuzz/open", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url: u }),
      }).then((x) => x.json());
      if (!r || !r.ok) nav("aither://engines");
    } catch { nav("aither://engines"); }
  });
  document.getElementById("obscuraBtn").addEventListener("click", async () => {
    const u = normUrl(inp.value);
    setMenuOpen(false);
    try {
      const r = await fetch(API + "/obscura/call", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tool: "browser_navigate", args: { url: u } }),
      }).then((x) => x.json());
      if (!r || !r.ok) nav("aither://engines");
    } catch { nav("aither://engines"); }
  });
  newHumanBtn.addEventListener("click", () => send("new-tab", { profile: "human", url: "aither://start" }));
  newAgentBtn.addEventListener("click", () => send("new-tab", { profile: "agent", url: "aither://start" }));
  newPrivateBtn.addEventListener("click", () => send("new-tab", { profile: "private", url: "aither://start" }));
  splitBtn.addEventListener("click", () => send("toggle-split"));
  popoutBtn.addEventListener("click", () => { setMenuOpen(false); send("popout-tab", { id: activeId }); });
  sidecarBtn.addEventListener("click", () => send("toggle-sidecar"));
  document.querySelectorAll("[data-u]").forEach((b) => b.addEventListener("click", () => nav(b.dataset.u)));
  window.__handleBrowserShortcut = (kind) => {
    if (kind === "focus-url") { setMenuOpen(false); inp.focus(); inp.select(); }
    else if (kind === "open-find") { setMenuOpen(false); setFindOpen(true); }
  };
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && moreMenu.classList.contains("open")) {
      e.preventDefault();
      setMenuOpen(false);
      return;
    }
    if (window.__aitherChromeShortcutsInstalled) return;
    if (!e.ctrlKey) return;
    const k = String(e.key || "").toLowerCase();
    if (e.shiftKey && k === "n") {
      e.preventDefault();
      send("new-tab", { profile: "private", url: "aither://start" });
    } else if (e.key === "Tab") {
      e.preventDefault();
      send(e.shiftKey ? "prev-tab" : "next-tab");
    } else if (k === "t") {
      e.preventDefault();
      send("new-tab", { profile: "human", url: "aither://start" });
    } else if (k === "w") {
      e.preventDefault();
      send("close-tab", { id: activeId });
    } else if (k === "l") {
      e.preventDefault();
      inp.focus();
      inp.select();
    } else if (k === "f") {
      e.preventDefault();
      setFindOpen(true);
    } else if (k === "=" || k === "+" || e.code === "Equal" || e.code === "NumpadAdd") {
      e.preventDefault();
      send("zoom-in");
    } else if (k === "-" || k === "_" || e.code === "Minus" || e.code === "NumpadSubtract") {
      e.preventDefault();
      send("zoom-out");
    } else if (k === "0" || e.code === "Digit0" || e.code === "Numpad0") {
      e.preventDefault();
      send("zoom-reset");
    }
  });
  function reportChromeHeight() {
    try {
      if (moreMenu.classList.contains("open")) {
        const rect = moreMenu.getBoundingClientRect();
        const needed = Math.max(540, Math.ceil(rect.bottom + 14));
        postChromeHeight(needed);
      } else {
        const rootEl = document.querySelector(".chrome-root");
        const measured = rootEl ? rootEl.getBoundingClientRect().height : 92;
        postChromeHeight(Math.max(92, Math.ceil(measured || 92)));
      }
    } catch {}
  }
  window.addEventListener("resize", () => {
    setTimeout(reportChromeHeight, 30);
    setTimeout(reportWebviewMetrics, 50);
  });
  setTimeout(reportChromeHeight, 60);
  setTimeout(reportChromeHeight, 350);
  setTimeout(reportWebviewMetrics, 120);
  syncEnginesAndLibrary();
  setInterval(syncEnginesAndLibrary, 15000);

  window.__setBrowserUrl = (u) => { if (u) { inp.value = u; refreshStar(); } };
  window.__setBrowserState = (st) => {
    if (!st || !Array.isArray(st.tabs)) return;
    activeId = st.activeTabId || 0;
    sidecarBtn.classList.toggle("active-toggle", Boolean(st.sidecarOpen));
    splitBtn.classList.toggle("active-toggle", Boolean(st.splitOpen));
    if (st.adblock) renderShield(st.adblock);
    while (tabStrip.firstChild && tabStrip.firstChild !== newHumanBtn) {
      tabStrip.removeChild(tabStrip.firstChild);
    }
    let activeTab = null;
    for (const t of st.tabs) {
      const prof = String(t.profile || "human").toLowerCase();
      const cls = prof === "agent" ? "agent" : (prof === "private" ? "private" : "human");
      const el = document.createElement("div");
      el.className = "tab " + cls + (t.id === activeId ? " active" : "");
      if (t.id === activeId) activeTab = t;
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = cls === "agent" ? "AGENT" : (cls === "private" ? "PRIV" : "◈");
      const title = document.createElement("span");
      title.className = "title";
      title.textContent = String(t.title || t.url || "Tab");
      const close = document.createElement("span");
      close.className = "close";
      close.textContent = "×";
      close.title = "Close Tab";
      close.addEventListener("click", (ev) => { ev.stopPropagation(); send("close-tab", { id: t.id }); });
      el.append(badge, title, close);
      el.addEventListener("click", () => send("switch-tab", { id: t.id }));
      tabStrip.insertBefore(el, newHumanBtn);
    }
    if (activeTab) {
      if (document.activeElement !== inp && activeTab.url) inp.value = String(activeTab.url);
      const prof = String(activeTab.profile || "human").toLowerCase();
      profilePill.textContent = prof === "agent" ? "AGENT" : (prof === "private" ? "PRIVATE" : "HUMAN");
      profilePill.classList.toggle("agent", prof === "agent");
      profilePill.classList.toggle("private", prof === "private");
      refreshStar();
    }
  };
})();
</script>
</body>
</html>"#;

// ---------------------------------------------------------------------------
// 7. Unit Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_test_dir(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "awdesk_browser_parity_{tag}_{}_{}",
            std::process::id(),
            DOWNLOAD_SEQ.fetch_add(1, Ordering::Relaxed)
        ));
        let _ = fs::create_dir_all(&dir);
        dir
    }

    #[test]
    fn adblock_domain_matching_and_allowlist() {
        let mut cfg = AdblockConfig::default();

        // Tracker & ad domains should be blocked
        assert!(should_block_url(
            &cfg,
            "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js",
            "news.example.com"
        ));
        assert!(should_block_url(
            &cfg,
            "https://stats.g.doubleclick.net/r/collect",
            "news.example.com"
        ));
        assert!(should_block_url(
            &cfg,
            "https://connect.facebook.net/en_US/fbevents.js",
            "shop.example.org"
        ));
        assert!(should_block_url(
            &cfg,
            "https://ads.twitter.com/uwt.js",
            "blog.example.org"
        ));
        assert!(should_block_url(
            &cfg,
            "https://c.amazon-adsystem.com/aax2/apstag.js",
            "docs.example.org"
        ));

        // Subdomain boundary safety & legitimate domains must NOT be blocked
        assert!(!should_block_url(
            &cfg,
            "https://notdoubleclick.net/script.js",
            "news.example.com"
        ));
        assert!(!should_block_url(
            &cfg,
            "https://app.aitherium.com/one",
            "app.aitherium.com"
        ));
        // Loopback targets & loopback pages must never be blocked
        assert!(!should_block_url(
            &cfg,
            "http://127.0.0.1:47931/api/browser/adblock",
            "news.example.com"
        ));
        assert!(!should_block_url(
            &cfg,
            "https://doubleclick.net/ad",
            "127.0.0.1"
        ));

        // Per-site allowlist exempts the site and its subdomains
        assert!(toggle_site_allow_in(&mut cfg, "https://Example.COM/article"));
        assert!(!should_block_url(
            &cfg,
            "https://doubleclick.net/ad",
            "example.com"
        ));
        assert!(!should_block_url(
            &cfg,
            "https://doubleclick.net/ad",
            "sub.example.com"
        ));
        assert!(should_block_url(
            &cfg,
            "https://doubleclick.net/ad",
            "other.com"
        ));

        // Toggling off site allowlist re-enables blocking
        assert!(!toggle_site_allow_in(&mut cfg, "example.com"));
        assert!(should_block_url(
            &cfg,
            "https://doubleclick.net/ad",
            "example.com"
        ));

        // Global disable turns off all blocking
        cfg.enabled = false;
        assert!(!should_block_url(
            &cfg,
            "https://doubleclick.net/ad",
            "other.com"
        ));
    }

    #[test]
    fn adblock_persistence_and_block_counter() {
        let dir = temp_test_dir("adblock");
        let path = dir.join("browser-adblock.json");

        let mut cfg = load_adblock_at(&path);
        assert!(cfg.enabled);
        assert_eq!(cfg.blocked_count, 0);

        record_block_in(&mut cfg, "https://stats.doubleclick.net/pixel");
        record_block_in(&mut cfg, "doubleclick.net");
        toggle_site_allow_in(&mut cfg, "trusted.dev");
        save_adblock_at(&path, &cfg);

        let reloaded = load_adblock_at(&path);
        assert_eq!(reloaded.blocked_count, 2);
        assert_eq!(reloaded.allowlist, vec!["trusted.dev".to_string()]);
        assert_eq!(reloaded.blocked_by_domain.get("doubleclick.net"), Some(&1));

        let status = adblock_status_json(&reloaded);
        assert_eq!(status["ok"], true);
        assert_eq!(status["blockedCount"], 2);
        assert!(status["ruleCount"].as_u64().unwrap_or(0) >= DEFAULT_BLOCKED_DOMAINS.len() as u64);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn downloads_persistence_and_page_rendering() {
        let dir = temp_test_dir("downloads");
        let path = dir.join("browser-downloads.json");

        assert!(load_downloads_at(&path).is_empty());

        let first = record_download_at(
            &path,
            "https://example.com/files/aither-sdk.zip",
            "",
            "/tmp/aither-sdk.zip",
            2_097_152,
            "completed",
        );
        assert_eq!(first.filename, "aither-sdk.zip");
        assert_eq!(first.status, "completed");

        let second = record_download_at(
            &path,
            "https://example.com/report.pdf?token=123",
            "quarterly-report.pdf",
            "/tmp/quarterly-report.pdf",
            512_000,
            "downloading",
        );
        assert_eq!(second.status, "in_progress");

        let loaded = load_downloads_at(&path);
        assert_eq!(loaded.len(), 2);
        assert_eq!(loaded[0].filename, "quarterly-report.pdf");
        assert_eq!(loaded[1].filename, "aither-sdk.zip");

        let cleared = clear_downloads_at(&path);
        assert!(cleared.is_empty());
        assert!(load_downloads_at(&path).is_empty());

        let html = render_downloads_page(47931);
        assert!(html.contains("AitherBrowser — Downloads"));
        assert!(html.contains("http://127.0.0.1:47931"));
        assert!(html.contains("/api/browser/downloads"));
        assert!(html.contains("#07080b"));
        assert!(html.contains("#00e5ff"));
        assert!(html.contains("/aither-page/start"));
        assert!(html.contains("/aither-page/extensions"));
        assert!(html.contains("/aither-page/passwords"));
        assert!(!html.contains("innerHTML"));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn chromium_bookmarks_tree_parser_and_dedupe_merge() {
        let dir = temp_test_dir("bookmarks");
        let fixture_path = dir.join("Bookmarks");
        let fixture = json!({
            "checksum": "abc",
            "version": 1,
            "roots": {
                "bookmark_bar": {
                    "type": "folder",
                    "name": "Bookmarks bar",
                    "children": [
                        {
                            "type": "url",
                            "name": "Rust Lang",
                            "url": "https://www.rust-lang.org/",
                            "date_added": "13350000000000000"
                        },
                        {
                            "type": "url",
                            "name": "Unsafe JS Bookmarklet",
                            "url": "javascript:alert(1)"
                        },
                        {
                            "type": "folder",
                            "name": "Nested",
                            "children": [
                                {
                                    "type": "url",
                                    "name": "AitherOne Duplicate",
                                    "url": "https://app.aitherium.com/one"
                                },
                                {
                                    "type": "url",
                                    "name": "WebView2 Docs",
                                    "url": "https://learn.microsoft.com/en-us/microsoft-edge/webview2/"
                                }
                            ]
                        }
                    ]
                },
                "other": {
                    "type": "folder",
                    "name": "Other bookmarks",
                    "children": [
                        {
                            "type": "url",
                            "name": "Rust Duplicate",
                            "url": "https://www.rust-lang.org/"
                        },
                        {
                            "type": "url",
                            "name": "Crates.io",
                            "url": "https://crates.io/"
                        }
                    ]
                }
            }
        });
        fs::write(&fixture_path, serde_json::to_vec_pretty(&fixture).unwrap()).unwrap();

        let mut lib = BrowserLibrary::default();
        let initial_len = lib.bookmarks.len();
        let res = import_chromium_bookmarks_from_paths(&[("edge", fixture_path)], &mut lib);

        assert_eq!(res["ok"], true);
        // Rust Lang + WebView2 Docs + Crates.io = 3 new (AitherOne already exists, javascript: rejected, duplicate Rust deduped)
        assert_eq!(res["imported"], 3);
        assert_eq!(res["totalBookmarks"], initial_len + 3);
        assert_eq!(res["sources"].as_array().map(|a| a.len()), Some(1));
        assert!(lib
            .bookmarks
            .iter()
            .any(|b| b.url == "https://www.rust-lang.org/" && b.title == "Rust Lang"));
        assert!(!lib
            .bookmarks
            .iter()
            .any(|b| b.url.starts_with("javascript:")));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn page_context_snapshot_and_default_browser_status() {
        let store = new_page_context_store();
        let long_text = "é".repeat(MAX_PAGE_TEXT_EXCERPT_CHARS + 500);
        let snap = update_page_context(
            &store,
            "https://example.com/docs",
            "Example Docs",
            "selected snippet",
            &long_text,
        );
        assert_eq!(snap.url, "https://example.com/docs");
        assert_eq!(snap.title, "Example Docs");
        assert_eq!(snap.selection, "selected snippet");
        assert_eq!(snap.text_excerpt.chars().count(), MAX_PAGE_TEXT_EXCERPT_CHARS);

        let fetched = get_page_context(&store);
        assert_eq!(fetched, snap);

        let js = build_this_page_extract_js(47931);
        assert!(js.contains("47931"));
        assert!(js.contains("/api/browser/page-context"));
        assert!(js.contains("innerText.slice(0, 12000)"));
        assert!(js.contains("DOMContentLoaded"));
        assert!(js.contains("selectionchange"));
        assert!(js.contains("document.readyState !== \"loading\""));

        assert!(validate_windows_exe_path(r"C:\AitherOS-Data\awdesk-rust\AitherOS.exe").is_ok());
        for bad in [
            "",
            r"C:\AitherOS-Data\awdesk-rust\AitherOS.exe\",
            r#"C:\AitherOS-Data\Aither"OS.exe"#,
            r"C:\AitherOS-Data\Aither%OS%.exe",
            r"C:\AitherOS-Data\Aither&calc.exe",
            r"C:\AitherOS-Data\Aither|calc.exe",
            r"C:\AitherOS-Data\Aither<calc>.exe",
            r"C:\AitherOS-Data\Aither^calc.exe",
            r"C:\AitherOS-Data\script.bat",
            "C:\\AitherOS-Data\\AitherOS.exe\n",
        ] {
            assert!(
                validate_windows_exe_path(bad).is_err(),
                "expected invalid windows exe path to fail: {bad:?}"
            );
        }

        let status = default_browser_status();
        assert_eq!(status["ok"], true);
        assert_eq!(status["progId"], AITHER_PROG_ID);

        #[cfg(not(windows))]
        {
            let reg = register_default_browser_hkcu("/usr/bin/awdesk-shell");
            assert_eq!(reg["ok"], false);
            assert_eq!(reg["supported"], false);
        }
    }

    #[test]
    fn chrome_v2_html_and_adblock_script_sanity() {
        let html = AITHER_BROWSER_CHROME_V2_HTML;

        // v0.6.0 preserved features
        for needle in [
            "AitherBrowser",
            "newHumanTab",
            "newAgentTab",
            "backBtn",
            "fwdBtn",
            "relBtn",
            "urlIn",
            "starBtn",
            "findWrap",
            "zoomOutBtn",
            "zoomInBtn",
            "chuzzBtn",
            "obscuraBtn",
            "sidecarBtn",
            "awconnect",
            "menuBtn",
            "moreMenu",
            "omnibox",
            "/api/debug/webview-metrics",
        ] {
            assert!(html.contains(needle), "missing v0.6.0/R3 control: {needle}");
        }

        // v0.7.0 + R3 parity additions
        for needle in [
            "newPrivateTab",
            "+ Private",
            "profile: \"private\"",
            "splitBtn",
            "Split",
            "toggle-split",
            "popoutBtn",
            "Popout",
            "popout-tab",
            "shieldBtn",
            "shieldCount",
            "/api/browser/adblock",
            "aither://start",
            "aither://downloads",
            "aither://extensions",
            "aither://engines",
            "zoomResetBtn",
            "zoom-reset",
            "next-tab",
            "prev-tab",
            "chrome-root",
            "browser:chrome-height",
            "__handleBrowserShortcut",
            "importBtn",
            "Import Bookmarks",
            "/browser/import-chromium",
        ] {
            assert!(html.contains(needle), "missing v0.7.0/R3 control: {needle}");
        }

        // Security: no unescaped innerHTML or document.write
        assert!(!html.contains("innerHTML"), "chrome v2 must never use innerHTML");
        assert!(!html.contains("document.write"), "chrome v2 must never use document.write");

        // Adblock init script checks
        assert!(ADBLOCK_INIT_SCRIPT.contains("window.fetch"));
        assert!(ADBLOCK_INIT_SCRIPT.contains("XMLHttpRequest"));
        assert!(ADBLOCK_INIT_SCRIPT.contains("pageAllowlisted"));
        assert!(ADBLOCK_INIT_SCRIPT.contains("applyCosmetic"));
    }
}
