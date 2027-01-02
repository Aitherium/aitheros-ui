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
  .nav a.on {{ color: #38bdf8; border-color: rgba(56,189,248,0.55); background: rgba(56,189,248,0.10); }}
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
  button:hover {{ border-color: #38bdf8; color: #ffffff; }}
  .badge {{ font: 700 10px "JetBrains Mono", Consolas, monospace; padding: 3px 7px; border-radius: 999px; border: 1px solid #26324a; color: #38bdf8; text-transform: uppercase; }}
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
// 5b. awnix0-Parity Browser Layout, openAW Max-3-Pane Posture, 14 AGY Roster & Stages
// ---------------------------------------------------------------------------

#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
pub const OPENAW_HOME_URL: &str = "https://www.openaw.org/";
pub const AGY_HUB_URL: &str = "https://aitherium.com/agents";
pub const EUSYRA_URL: &str = "https://eusyra.com";

/// Canonical `aitherium.com` AGY routes that render their own left navigation chrome.
#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
pub const AGY_SELF_CHROME_PATHS: &[&str] = &[
    "/agy",
    "/agents",
    "/workforce",
    "/atlas",
    "/themis",
    "/lyra",
    "/vera",
    "/hera",
    "/saga",
    "/plutus",
    "/prospero",
    "/demiurge",
    "/code",
    "/hydra",
    "/microsec",
    "/athena",
    "/prometheus",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AgyWorkbenchEntry {
    pub id: &'static str,
    pub name: &'static str,
    pub role: &'static str,
    pub department: &'static str,
    pub url: &'static str,
    pub badge: &'static str,
}

/// Primary openAW & AGY Hub destinations surfaced above the 14 canonical AGY Workbenches.
pub const AGY_HUB_LINKS: &[(&str, &str, &str)] = &[
    ("openaw", "openAW", "https://www.openaw.org"),
    ("agy-hub", "AGY Hub", AGY_HUB_URL),
];

/// All 14 canonical AGY Agent Workbenches (Iris folded cleanly into `Eusyra (Iris)` -> `https://eusyra.com`).
pub const AGY_WORKBENCH_ROSTER: &[AgyWorkbenchEntry] = &[
    AgyWorkbenchEntry {
        id: "aither",
        name: "Aither",
        role: "HomeOS Prime & Living OS Shell",
        department: "executive",
        url: "https://aitherium.com/agy",
        badge: "AI",
    },
    AgyWorkbenchEntry {
        id: "atlas",
        name: "Atlas",
        role: "Platform Brain & Executive Orchestrator",
        department: "executive",
        url: "https://aitherium.com/atlas",
        badge: "AT",
    },
    AgyWorkbenchEntry {
        id: "themis",
        name: "Themis",
        role: "Governance, Legal & Decision Cards",
        department: "executive",
        url: "https://aitherium.com/themis",
        badge: "TH",
    },
    AgyWorkbenchEntry {
        id: "lyra",
        name: "Lyra",
        role: "Research & Knowledge Synthesis Lead",
        department: "research",
        url: "https://aitherium.com/lyra",
        badge: "LY",
    },
    AgyWorkbenchEntry {
        id: "vera",
        name: "Vera",
        role: "Technical Documentation & Release Writer",
        department: "research",
        url: "https://aitherium.com/vera",
        badge: "VR",
    },
    AgyWorkbenchEntry {
        id: "iris",
        name: "Eusyra (Iris)",
        role: "Visual Artisan & Eusyra Creative Director",
        department: "growth",
        url: EUSYRA_URL,
        badge: "EU",
    },
    AgyWorkbenchEntry {
        id: "hera",
        name: "Hera",
        role: "Chief Marketing Officer & Newsroom Wire",
        department: "growth",
        url: "https://aitherium.com/hera",
        badge: "HR",
    },
    AgyWorkbenchEntry {
        id: "saga",
        name: "Saga",
        role: "Storytelling, Narrative & World Director",
        department: "growth",
        url: "https://aitherium.com/saga",
        badge: "SG",
    },
    AgyWorkbenchEntry {
        id: "plutus",
        name: "Plutus",
        role: "Chief Finance Officer & Financial Governance",
        department: "revenue",
        url: "https://aitherium.com/plutus",
        badge: "PL",
    },
    AgyWorkbenchEntry {
        id: "prospero",
        name: "Prospero",
        role: "VP Sales & Revenue Pipeline",
        department: "revenue",
        url: "https://aitherium.com/prospero",
        badge: "PR",
    },
    AgyWorkbenchEntry {
        id: "demiurge",
        name: "Demiurge",
        role: "Code Architect & Software Craftsman",
        department: "engineering",
        url: "https://aitherium.com/demiurge",
        badge: "DM",
    },
    AgyWorkbenchEntry {
        id: "hydra",
        name: "Hydra",
        role: "QA & Code Review Guardian",
        department: "engineering",
        url: "https://aitherium.com/hydra",
        badge: "HY",
    },
    AgyWorkbenchEntry {
        id: "athena",
        name: "Athena",
        role: "Security & Compliance Oracle (MicroSec SOC)",
        department: "security",
        url: "https://aitherium.com/microsec",
        badge: "AN",
    },
    AgyWorkbenchEntry {
        id: "prometheus",
        name: "Prometheus",
        role: "Infrastructure & DevOps Titan",
        department: "security",
        url: "https://aitherium.com/prometheus",
        badge: "PM",
    },
];

#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
fn extract_http_host_and_path(raw: &str) -> Option<(String, String)> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.chars().any(|c| c.is_control()) {
        return None;
    }
    let rest = if let Some(r) = trimmed
        .strip_prefix("https://")
        .or_else(|| trimmed.strip_prefix("HTTPS://"))
        .or_else(|| trimmed.strip_prefix("http://"))
        .or_else(|| trimmed.strip_prefix("HTTP://"))
    {
        r
    } else {
        let low = trimmed.to_ascii_lowercase();
        if let Some(idx) = low.find("://") {
            let scheme = &low[..idx];
            if scheme == "http" || scheme == "https" {
                &trimmed[idx + 3..]
            } else {
                return None;
            }
        } else {
            return None;
        }
    };
    let (authority, path_and_more) = match rest.find(['/', '?', '#']) {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, ""),
    };
    let host_port = authority.rsplit('@').next().unwrap_or("");
    let host_raw = if host_port.starts_with('[') {
        host_port
            .trim_start_matches('[')
            .split(']')
            .next()
            .unwrap_or("")
    } else {
        host_port.split(':').next().unwrap_or("")
    };
    let host = host_raw.trim().trim_end_matches('.').to_ascii_lowercase();
    if host.is_empty() {
        return None;
    }
    let path_only = if path_and_more.starts_with('/') {
        path_and_more.split(['?', '#']).next().unwrap_or("/")
    } else {
        "/"
    };
    let trimmed_path = path_only.trim_end_matches('/').to_ascii_lowercase();
    let norm_path = if trimmed_path.is_empty() {
        "/".to_string()
    } else {
        trimmed_path
    };
    Some((host, norm_path))
}

/// True when `url` is `openaw.org` (including `www.openaw.org` and subdomains).
/// Used to auto-hide the right `awcopilot` sidecar so `openaw.org` tabs never stack duplicate chat boxes.
#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
pub fn is_openaw_url(url: &str) -> bool {
    let Some((host, _)) = extract_http_host_and_path(url) else {
        return false;
    };
    host == "openaw.org" || host.ends_with(".openaw.org")
}

/// True when `url` renders its own internal left sidebar navigation:
/// `openaw.org`, `eusyra.com`, and the canonical `aitherium.com` AGY workbench routes.
/// Used to auto-collapse the browser's left destination rail so AitherBrowser NEVER stacks two left sidebars.
#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
pub fn is_self_chrome_app_url(url: &str) -> bool {
    if is_openaw_url(url) {
        return true;
    }
    let Some((host, path)) = extract_http_host_and_path(url) else {
        return false;
    };
    if host == "eusyra.com" || host.ends_with(".eusyra.com") {
        return true;
    }
    if host == "aitherium.com" || host == "www.aitherium.com" {
        return AGY_SELF_CHROME_PATHS.iter().any(|route| {
            path == *route
                || (path.len() > route.len()
                    && path.starts_with(*route)
                    && path.as_bytes()[route.len()] == b'/')
        });
    }
    false
}

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SmartPaneOverride {
    Auto,
    Open,
    Closed,
}

#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SmartPanePosture {
    pub self_chrome_app: bool,
    pub is_openaw: bool,
    pub rail_open: bool,
    pub rail_auto_collapsed: bool,
    pub sidecar_open: bool,
    pub sidecar_auto_hidden: bool,
}

/// Pure max-3-pane `openAW`-first posture resolver for `awdesk-shell`:
/// - Left `rail` auto-collapses (`rail_open = false`) on `openaw.org`, `eusyra.com`, and all 14 canonical
///   `aitherium.com` AGY routes unless explicitly opened for the session (`SmartPaneOverride::Open`).
/// - Right `sidecar` (`awcopilot`) auto-hides (`sidecar_open = false`) on `openaw.org` tabs unless
///   explicitly toggled open by the user (`SmartPaneOverride::Open`).
#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
pub fn resolve_smart_pane_posture(
    url: &str,
    pref_rail_open: bool,
    pref_sidecar_open: bool,
    rail_override: SmartPaneOverride,
    sidecar_override: SmartPaneOverride,
) -> SmartPanePosture {
    let self_chrome_app = is_self_chrome_app_url(url);
    let is_openaw = is_openaw_url(url);

    let (rail_open, rail_auto_collapsed) = if self_chrome_app {
        match rail_override {
            SmartPaneOverride::Open => (true, false),
            SmartPaneOverride::Auto | SmartPaneOverride::Closed => (false, true),
        }
    } else {
        let open = match rail_override {
            SmartPaneOverride::Open => true,
            SmartPaneOverride::Closed => false,
            SmartPaneOverride::Auto => pref_rail_open,
        };
        (open, false)
    };

    let (sidecar_open, sidecar_auto_hidden) = if is_openaw {
        match sidecar_override {
            SmartPaneOverride::Open => (true, false),
            SmartPaneOverride::Auto | SmartPaneOverride::Closed => (false, true),
        }
    } else {
        let open = match sidecar_override {
            SmartPaneOverride::Open => true,
            SmartPaneOverride::Closed => false,
            SmartPaneOverride::Auto => pref_sidecar_open,
        };
        (open, false)
    };

    SmartPanePosture {
        self_chrome_app,
        is_openaw,
        rail_open,
        rail_auto_collapsed,
        sidecar_open,
        sidecar_auto_hidden,
    }
}

#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BrowserLayoutRect {
    pub x: i32,
    pub y: i32,
    pub w: u32,
    pub h: u32,
}

#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BrowserPaneLayoutInput {
    pub win_w: u32,
    pub win_h: u32,
    pub min_win_w: u32,
    pub scale: f64,
    pub chrome_h: u32,
    pub min_chrome_h: u32,
    pub rail_open: bool,
    pub rail_dip: f64,
    pub sidecar_open: bool,
    pub sidecar_width_dip: u32,
    pub terminal_open: bool,
    pub terminal_height_dip: u32,
    pub split_open: bool,
}

#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BrowserPaneRects {
    pub container_w: u32,
    pub container_h: u32,
    pub chrome: BrowserLayoutRect,
    pub rail: Option<BrowserLayoutRect>,
    pub sidecar: Option<BrowserLayoutRect>,
    pub terminal: Option<BrowserLayoutRect>,
    pub active_tab: BrowserLayoutRect,
    pub split_tab: Option<BrowserLayoutRect>,
}

/// Pure multi-pane geometry calculator for `NativeBrowserWindow`.
///
/// Pass `scale = 1.0` with GTK logical DIP dimensions on Linux (eliminating double-scaling and
/// ensuring zero overlap across chrome, rail, sidecar, terminal, active tab, and split tab),
/// or `scale = window.scale_factor()` with physical pixel dimensions on Windows.
#[cfg_attr(not(any(windows, feature = "linux-webview", test)), allow(dead_code))]
pub fn compute_browser_pane_rects(inp: BrowserPaneLayoutInput) -> BrowserPaneRects {
    let scale = inp.scale.max(1.0);
    let ch = inp.chrome_h.max(inp.min_chrome_h).max(1);
    let w = inp.win_w.max(inp.min_win_w.max(320));
    let h = inp.win_h.max(ch + 160);
    let content_h = h.saturating_sub(ch);

    let rw = if inp.rail_open {
        ((inp.rail_dip * scale).round().max(0.0) as u32).min(w / 3)
    } else {
        0
    };
    let sw = if inp.sidecar_open {
        (((inp.sidecar_width_dip.clamp(280, 640) as f64) * scale).round() as u32)
            .min(w.saturating_sub(rw) / 2)
    } else {
        0
    };
    let content_w = w.saturating_sub(rw + sw);
    let term_h = if inp.terminal_open {
        (((inp.terminal_height_dip.clamp(140, 640) as f64) * scale).round() as u32)
            .min(content_h / 2)
    } else {
        0
    };
    let body_h = content_h.saturating_sub(term_h);

    let left_w = if inp.split_open {
        content_w / 2
    } else {
        content_w
    };
    let right_w = content_w.saturating_sub(left_w);

    BrowserPaneRects {
        container_w: w,
        container_h: h,
        chrome: BrowserLayoutRect {
            x: 0,
            y: 0,
            w,
            h: ch,
        },
        rail: if inp.rail_open && rw > 0 {
            Some(BrowserLayoutRect {
                x: 0,
                y: ch as i32,
                w: rw,
                h: content_h,
            })
        } else {
            None
        },
        sidecar: if inp.sidecar_open && sw > 0 {
            Some(BrowserLayoutRect {
                x: (rw + content_w) as i32,
                y: ch as i32,
                w: sw,
                h: content_h,
            })
        } else {
            None
        },
        terminal: if inp.terminal_open && term_h > 0 {
            Some(BrowserLayoutRect {
                x: rw as i32,
                y: (ch + body_h) as i32,
                w: content_w,
                h: term_h,
            })
        } else {
            None
        },
        active_tab: BrowserLayoutRect {
            x: rw as i32,
            y: ch as i32,
            w: left_w,
            h: body_h,
        },
        split_tab: if inp.split_open {
            Some(BrowserLayoutRect {
                x: (rw + left_w) as i32,
                y: ch as i32,
                w: right_w,
                h: body_h,
            })
        } else {
            None
        },
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BrowserLayoutConfig {
    #[serde(default = "default_true")]
    pub rail_open: bool,
    #[serde(default)]
    pub rail_collapsed: bool,
    #[serde(default = "default_rail_width")]
    pub rail_width: u32,
    #[serde(default = "default_sidecar_width")]
    pub sidecar_width: u32,
    #[serde(default = "default_terminal_height")]
    pub terminal_height: u32,
    #[serde(default)]
    pub bookmarks_bar_open: bool,
    #[serde(default = "default_ui_density")]
    pub ui_density: String,
    #[serde(default)]
    pub agent_cookie_sites: Vec<String>,
}

fn default_rail_width() -> u32 {
    248
}
fn default_sidecar_width() -> u32 {
    432
}
fn default_terminal_height() -> u32 {
    240
}
fn default_ui_density() -> String {
    "cozy".to_string()
}

impl Default for BrowserLayoutConfig {
    fn default() -> Self {
        Self {
            rail_open: true,
            rail_collapsed: false,
            rail_width: default_rail_width(),
            sidecar_width: default_sidecar_width(),
            terminal_height: default_terminal_height(),
            bookmarks_bar_open: false,
            ui_density: default_ui_density(),
            agent_cookie_sites: Vec::new(),
        }
    }
}

fn browser_layout_path() -> PathBuf {
    aither_home().join("browser-layout.json")
}

pub fn load_browser_layout_at(path: &Path) -> BrowserLayoutConfig {
    let mut cfg = fs::read_to_string(path)
        .ok()
        .and_then(|raw| serde_json::from_str::<BrowserLayoutConfig>(&raw).ok())
        .unwrap_or_default();
    cfg.rail_width = cfg.rail_width.clamp(180, 420);
    cfg.sidecar_width = cfg.sidecar_width.clamp(280, 640);
    cfg.terminal_height = cfg.terminal_height.clamp(140, 640);
    let d = cfg.ui_density.trim().to_ascii_lowercase();
    cfg.ui_density = match d.as_str() {
        "compact" | "cozy" | "comfortable" => d,
        _ => "cozy".to_string(),
    };
    cfg
}

pub fn save_browser_layout_at(path: &Path, cfg: &BrowserLayoutConfig) {
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(bytes) = serde_json::to_vec_pretty(cfg) {
        let _ = fs::write(path, bytes);
    }
}

pub fn load_browser_layout() -> BrowserLayoutConfig {
    load_browser_layout_at(&browser_layout_path())
}

pub fn save_browser_layout(cfg: &BrowserLayoutConfig) {
    save_browser_layout_at(&browser_layout_path(), cfg);
}

pub fn update_browser_layout_from_json(patch: &Value) -> BrowserLayoutConfig {
    let mut cfg = load_browser_layout();
    if let Some(v) = patch.get("railOpen").or_else(|| patch.get("rail_open")).and_then(|x| x.as_bool()) {
        cfg.rail_open = v;
    }
    if let Some(v) = patch.get("railCollapsed").or_else(|| patch.get("rail_collapsed")).and_then(|x| x.as_bool()) {
        cfg.rail_collapsed = v;
    }
    if let Some(v) = patch.get("railWidth").or_else(|| patch.get("rail_width")).and_then(|x| x.as_u64()) {
        cfg.rail_width = (v as u32).clamp(180, 420);
    }
    if let Some(v) = patch.get("sidecarWidth").or_else(|| patch.get("sidecar_width")).and_then(|x| x.as_u64()) {
        cfg.sidecar_width = (v as u32).clamp(280, 640);
    }
    if let Some(v) = patch.get("terminalHeight").or_else(|| patch.get("terminal_height")).and_then(|x| x.as_u64()) {
        cfg.terminal_height = (v as u32).clamp(140, 640);
    }
    if let Some(v) = patch.get("bookmarksBarOpen").or_else(|| patch.get("bookmarks_bar_open")).and_then(|x| x.as_bool()) {
        cfg.bookmarks_bar_open = v;
    }
    if let Some(d) = patch.get("uiDensity").or_else(|| patch.get("ui_density")).and_then(|x| x.as_str()) {
        let low = d.trim().to_ascii_lowercase();
        if matches!(low.as_str(), "compact" | "cozy" | "comfortable") {
            cfg.ui_density = low;
        }
    }
    save_browser_layout(&cfg);
    cfg
}

pub fn toggle_agent_signin_site_in(cfg: &mut BrowserLayoutConfig, host: &str, allow: Option<bool>) -> bool {
    let clean = extract_host(host);
    if clean.is_empty() || is_loopback_host(&clean) {
        return false;
    }
    let currently = cfg.agent_cookie_sites.iter().any(|s| extract_host(s) == clean);
    let next = allow.unwrap_or(!currently);
    cfg.agent_cookie_sites.retain(|s| extract_host(s) != clean);
    if next {
        cfg.agent_cookie_sites.push(clean);
        cfg.agent_cookie_sites.sort();
        cfg.agent_cookie_sites.dedup();
    }
    next
}

pub fn toggle_agent_signin_site(host: &str, allow: Option<bool>) -> (bool, BrowserLayoutConfig) {
    let mut cfg = load_browser_layout();
    let allowed = toggle_agent_signin_site_in(&mut cfg, host, allow);
    save_browser_layout(&cfg);
    (allowed, cfg)
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct SavedStageTab {
    pub url: String,
    #[serde(default)]
    pub title: String,
    #[serde(default = "default_human_profile")]
    pub profile: String,
    #[serde(default)]
    pub pinned: bool,
}

fn default_human_profile() -> String {
    "human".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BrowserStage {
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub workspace: String,
    #[serde(default)]
    pub tabs: Vec<SavedStageTab>,
    #[serde(default)]
    pub active_index: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BrowserStagesStore {
    pub active_id: String,
    pub stages: Vec<BrowserStage>,
}

impl Default for BrowserStagesStore {
    fn default() -> Self {
        Self {
            active_id: "stage-1".to_string(),
            stages: vec![BrowserStage {
                id: "stage-1".to_string(),
                name: "Stage 1".to_string(),
                workspace: String::new(),
                tabs: vec![SavedStageTab {
                    url: "aither://start".to_string(),
                    title: "Obsidian Start".to_string(),
                    profile: "human".to_string(),
                    pinned: false,
                }],
                active_index: 0,
            }],
        }
    }
}

fn browser_stages_path() -> PathBuf {
    aither_home().join("browser-stages.json")
}

pub fn load_stages_at(path: &Path) -> BrowserStagesStore {
    let mut store = fs::read_to_string(path)
        .ok()
        .and_then(|raw| serde_json::from_str::<BrowserStagesStore>(&raw).ok())
        .unwrap_or_default();
    if store.stages.is_empty() {
        store = BrowserStagesStore::default();
    }
    if !store.stages.iter().any(|s| s.id == store.active_id) {
        store.active_id = store.stages[0].id.clone();
    }
    store
}

pub fn save_stages_at(path: &Path, store: &BrowserStagesStore) {
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(bytes) = serde_json::to_vec_pretty(store) {
        let _ = fs::write(path, bytes);
    }
}

pub fn load_stages() -> BrowserStagesStore {
    load_stages_at(&browser_stages_path())
}

pub fn save_stages(store: &BrowserStagesStore) {
    save_stages_at(&browser_stages_path(), store);
}

pub fn stages_summary_json(store: &BrowserStagesStore) -> Value {
    let active_stage = store
        .stages
        .iter()
        .find(|s| s.id == store.active_id)
        .or_else(|| store.stages.first());
    let list: Vec<Value> = store
        .stages
        .iter()
        .map(|s| {
            json!({
                "id": s.id,
                "name": s.name,
                "workspace": s.workspace,
                "tabs": s.tabs.len(),
                "active": s.id == store.active_id,
            })
        })
        .collect();
    json!({
        "ok": true,
        "activeId": store.active_id,
        "activeName": active_stage.map(|s| s.name.as_str()).unwrap_or("Stage 1"),
        "workspace": active_stage.map(|s| s.workspace.as_str()).unwrap_or(""),
        "list": list,
    })
}

pub fn create_stage_in(store: &mut BrowserStagesStore, name: &str, workspace: &str) -> BrowserStage {
    let next_n = store.stages.len() + 1;
    let clean_name = name.trim();
    let final_name = if clean_name.is_empty() {
        format!("Stage {next_n}")
    } else {
        clean_name.chars().take(40).collect()
    };
    let clean_ws: String = workspace
        .trim()
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
        .take(48)
        .collect();
    let id = format!("stage-{}-{}", now_unix(), next_n);
    let stage = BrowserStage {
        id: id.clone(),
        name: final_name,
        workspace: clean_ws,
        tabs: vec![SavedStageTab {
            url: "aither://start".to_string(),
            title: "Obsidian Start".to_string(),
            profile: "human".to_string(),
            pinned: false,
        }],
        active_index: 0,
    };
    store.stages.push(stage.clone());
    store.active_id = id;
    stage
}

pub fn suggest_urls(query: &str) -> Vec<Value> {
    let q = query.trim().to_ascii_lowercase();
    let lib = browser_engines::load_library();
    let mut out = Vec::new();
    let mut seen = HashSet::new();

    for bm in &lib.bookmarks {
        if seen.len() >= 12 {
            break;
        }
        if q.is_empty()
            || bm.url.to_ascii_lowercase().contains(&q)
            || bm.title.to_ascii_lowercase().contains(&q)
        {
            if seen.insert(bm.url.clone()) {
                out.push(json!({
                    "kind": "bookmark",
                    "url": bm.url,
                    "title": bm.title,
                }));
            }
        }
    }
    for h in &lib.history {
        if seen.len() >= 12 {
            break;
        }
        if q.is_empty()
            || h.url.to_ascii_lowercase().contains(&q)
            || h.title.to_ascii_lowercase().contains(&q)
        {
            if seen.insert(h.url.clone()) {
                out.push(json!({
                    "kind": if h.profile == "agent" { "agent" } else { "history" },
                    "url": h.url,
                    "title": h.title,
                }));
            }
        }
    }
    let mut builtins: Vec<(&str, &str)> = AGY_HUB_LINKS
        .iter()
        .map(|(_, title, url)| (*url, *title))
        .collect();
    builtins.extend([
        ("aither://start", "Obsidian Start"),
        ("aither://bookmarks", "Bookmarks"),
        ("aither://history", "History"),
        ("aither://downloads", "Downloads"),
        ("aither://passwords", "Passwords"),
        ("aither://extensions", "Extensions"),
        ("aither://engines", "Engines (Chuzz / Obscura)"),
        ("aither://pins", "Pins & Boards"),
        ("https://app.aitherium.com/one", "AitherOne"),
        ("http://127.0.0.1:9446", "Mission Control"),
    ]);
    for agent in AGY_WORKBENCH_ROSTER {
        builtins.push((agent.url, agent.name));
    }
    for (u, t) in builtins {
        if seen.len() >= 12 {
            break;
        }
        if q.is_empty() || u.contains(&q) || t.to_ascii_lowercase().contains(&q) {
            if seen.insert(u.to_string()) {
                out.push(json!({
                    "kind": "aither",
                    "url": u,
                    "title": t,
                }));
            }
        }
    }
    out
}

// ---------------------------------------------------------------------------
// 6. Upgraded AitherBrowser Chrome v2 HTML (awnix0 Parity + DarkGlass Obsidian, zero innerHTML)
// ---------------------------------------------------------------------------

pub const AITHER_BROWSER_CHROME_V2_HTML: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root {
    --tabbar-h: 38px;
    --tab-h: 29px;
    --bar-h: 44px;
    --ctl-h: 28px;
    --fs-ui: 11.5px;
  }
  body[data-density="compact"] {
    --tabbar-h: 34px;
    --tab-h: 26px;
    --bar-h: 38px;
    --ctl-h: 25px;
    --fs-ui: 11px;
  }
  body[data-density="comfortable"] {
    --tabbar-h: 42px;
    --tab-h: 33px;
    --bar-h: 48px;
    --ctl-h: 31px;
    --fs-ui: 12.5px;
  }
  html, body {
    height: 100%; width: 100%; overflow: hidden;
    background: #07080b; color: #e8edf5;
    font-family: Inter, "Segoe UI", system-ui, sans-serif;
    user-select: none;
  }
  .chrome-root {
    width: 100%; display: flex; flex-direction: column;
    background: #07080b; overflow: visible; position: relative;
    border: 1px solid #26324a; border-bottom: none;
  }
  .tabs {
    height: var(--tabbar-h); display: flex; align-items: flex-end; gap: 4px;
    padding: 4px 6px 0 8px; background: #07080b; border-bottom: 1px solid #161d2d;
    overflow: hidden;
  }
  .brand-mark {
    width: 22px; height: 28px; margin-bottom: 2px; display: grid; place-items: center;
    color: #38bdf8; font-size: 13px; flex-shrink: 0; cursor: grab;
  }
  #stageBtn {
    height: 25px; max-width: 156px; margin-bottom: 3px; padding: 0 8px;
    display: inline-flex; align-items: center; gap: 5px; flex-shrink: 0;
    border-radius: 7px; border: 1px solid #1f2a3f; background: #101521;
    color: #dbe6f5; font-size: 11px; font-weight: 600; cursor: pointer;
  }
  #stageBtn:hover, #stageBtn.active-toggle { border-color: #38bdf8; color: #ffffff; }
  #stageBtn .sdot {
    width: 7px; height: 7px; border-radius: 50%; flex: none;
    background: #475569;
  }
  #stageBtn.bound .sdot { background: #38bdf8; box-shadow: 0 0 6px rgba(56,189,248,0.65); }
  #stageName { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  #stageBtn .caret { color: #64748b; font-size: 9px; flex: none; }
  .tab-scroll-btn {
    width: 20px; height: 24px; margin-bottom: 3px; padding: 0; border-radius: 6px;
    background: transparent; border: 1px solid transparent; color: #94a3b8;
    font-size: 14px; flex-shrink: 0;
  }
  .tab-scroll-btn[hidden] { display: none; }
  .tab-scroll-btn:hover { background: #141b29; border-color: #26324a; color: #fff; }
  .tabs-list {
    display: flex; align-items: flex-end; gap: 3px; min-width: 0; flex: 0 1 auto;
    overflow-x: auto; overflow-y: hidden; scrollbar-width: none; scroll-behavior: smooth;
  }
  .tabs-list::-webkit-scrollbar { display: none; }
  .tabs-list.more-left { -webkit-mask-image: linear-gradient(to right, transparent, #000 18px); mask-image: linear-gradient(to right, transparent, #000 18px); }
  .tabs-list.more-right { -webkit-mask-image: linear-gradient(to left, transparent, #000 18px); mask-image: linear-gradient(to left, transparent, #000 18px); }
  .tabs-list.more-left.more-right {
    -webkit-mask-image: linear-gradient(to right, transparent, #000 18px, #000 calc(100% - 18px), transparent);
    mask-image: linear-gradient(to right, transparent, #000 18px, #000 calc(100% - 18px), transparent);
  }
  .tab-actions {
    display: flex; align-items: center; gap: 3px; margin-bottom: 3px; flex-shrink: 0;
  }
  .drag-spacer {
    flex: 1 1 28px; min-width: 24px; height: 32px; cursor: grab;
  }
  .drag-spacer:active { cursor: grabbing; }
  .win-ctls {
    display: flex; align-items: center; gap: 3px; margin-bottom: 4px; flex-shrink: 0;
  }
  .win-btn {
    width: 28px; height: 25px; padding: 0; border-radius: 6px; font-size: 12px; font-weight: 600;
    background: transparent; border: 1px solid transparent; color: #94a3b8;
  }
  .win-btn:hover { background: #141b29; border-color: #26324a; color: #ffffff; }
  .win-btn.close-win:hover { background: rgba(239,68,68,0.22); border-color: rgba(239,68,68,0.55); color: #fecaca; }
  .tab {
    position: relative;
    height: var(--tab-h); max-width: 220px; min-width: 120px; display: flex; align-items: center; gap: 6px;
    padding: 0 8px 0 9px; border-radius: 7px 7px 0 0; cursor: pointer;
    background: #0d111a; color: #94a3b8; border: 1px solid #182033; border-bottom: none;
    font-size: var(--fs-ui); transition: background 80ms ease, color 80ms ease, border-color 80ms ease;
    flex: 0 0 auto;
  }
  .tab.pinned { min-width: 0; max-width: 136px; padding: 0 8px; }
  .tab.drop-before { box-shadow: inset 2px 0 0 #38bdf8; }
  .tab.drop-after { box-shadow: inset -2px 0 0 #38bdf8; }
  .tab:hover { background: #141b29; color: #e2e8f0; }
  .tab.active {
    background: #0c0e13; color: #ffffff; border-color: rgba(56,189,248,0.45);
    box-shadow: inset 0 2px 0 #38bdf8;
  }
  .tab.agent { border-color: rgba(245,158,11,0.35); }
  .tab.agent.active { border-color: rgba(245,158,11,0.75); box-shadow: inset 0 2px 0 #f59e0b; }
  .tab.private { border-color: rgba(168,85,247,0.38); font-style: italic; }
  .tab.private.active { border-color: rgba(168,85,247,0.78); box-shadow: inset 0 2px 0 #a855f7; }
  .tab .badge {
    font: 700 9px/1 "JetBrains Mono", Consolas, monospace; padding: 2px 4px; border-radius: 4px;
    flex-shrink: 0; font-style: normal;
  }
  .tab.human .badge { color: #38bdf8; background: rgba(56,189,248,0.10); }
  .tab.agent .badge { color: #fbbf24; background: rgba(245,158,11,0.14); }
  .tab.private .badge { color: #c084fc; background: rgba(168,85,247,0.16); }
  .tab .pin-ic { font-size: 9.5px; color: #38bdf8; flex-shrink: 0; font-style: normal; }
  .tab .title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .tab .close {
    width: 16px; height: 16px; display: grid; place-items: center; border-radius: 4px;
    font-size: 12px; color: #64748b; flex-shrink: 0; font-style: normal;
  }
  .tab .close:hover { background: rgba(239,68,68,0.22); color: #fca5a5; }
  .tab-add {
    height: 24px; padding: 0 7px; border-radius: 6px; font-size: 11px; font-weight: 600;
    background: #111622; color: #cbd5e1; border: 1px solid #1e293b; cursor: pointer; flex-shrink: 0;
  }
  .tab-add:hover { border-color: #38bdf8; color: #ffffff; }
  .tab-add.plus-btn { width: 25px; padding: 0; font-size: 14px; font-weight: 700; }
  .tab-add.agent-btn { color: #fbbf24; border-color: rgba(245,158,11,0.35); }
  .tab-add.agent-btn:hover { border-color: #f59e0b; color: #fef3c7; }
  .tab-add.private-btn { color: #c084fc; border-color: rgba(168,85,247,0.38); }
  .tab-add.private-btn:hover { border-color: #a855f7; color: #f3e8ff; }
  #tabsAllBtn {
    height: 24px; min-width: 34px; padding: 0 7px; border-radius: 6px;
    background: #101521; color: #dbe6f5; border: 1px solid #1e293b;
    font: 600 10.5px/1 "JetBrains Mono", Consolas, monospace; gap: 3px;
  }
  #tabsAllBtn:hover, #tabsAllBtn.active-toggle { border-color: #38bdf8; color: #ffffff; }
  .profile-pill {
    margin-bottom: 5px; margin-right: 4px;
    font: 700 9.5px/1 "JetBrains Mono", Consolas, monospace; padding: 4px 7px; border-radius: 999px;
    border: 1px solid rgba(56,189,248,0.32); color: #38bdf8; background: rgba(56,189,248,0.08);
    white-space: nowrap; flex-shrink: 0;
  }
  .profile-pill.agent {
    border-color: rgba(245,158,11,0.55); color: #fbbf24; background: rgba(245,158,11,0.12);
  }
  .profile-pill.private {
    border-color: rgba(168,85,247,0.58); color: #c084fc; background: rgba(168,85,247,0.14);
  }
  .bar {
    height: var(--bar-h); display: flex; align-items: center; gap: 5px;
    padding: 4px 8px; background: #0c0e13; border-bottom: 1px solid #1c2538;
    overflow: hidden;
  }
  .nav-group, .right-group {
    display: flex; align-items: center; gap: 4px; flex-shrink: 0;
  }
  button {
    height: var(--ctl-h); display: inline-flex; align-items: center; justify-content: center;
    background: #141925; color: #d8e2f0; border: 1px solid #1c2538;
    border-radius: 7px; padding: 0 8px; font-size: var(--fs-ui); line-height: 1; cursor: pointer;
    white-space: nowrap; flex-shrink: 0;
  }
  button:hover { border-color: #38bdf8; color: #ffffff; }
  button.active-toggle {
    border-color: #38bdf8; color: #38bdf8; background: rgba(56,189,248,0.12);
  }
  .nav-btn { width: var(--ctl-h); padding: 0; font-size: 12.5px; font-weight: 600; }
  .omnibox {
    flex: 1 1 auto; min-width: min(180px, 28vw); height: calc(var(--ctl-h) + 3px);
    display: flex; align-items: center; gap: 4px;
    padding: 0 4px 0 10px; border-radius: 9px;
    background: #07080b; border: 1px solid #26324a;
  }
  .omnibox:focus-within { border-color: #38bdf8; box-shadow: 0 0 0 1px rgba(56,189,248,0.18); }
  #urlIn {
    flex: 1 1 auto; min-width: 110px; height: 26px; border: none; background: transparent;
    color: #f1f5f9; font-family: "JetBrains Mono", Consolas, monospace; font-size: 12px; outline: none;
  }
  .omni-btn {
    height: 23px; padding: 0 7px; border-radius: 6px; font-size: 11px;
    background: #111622; border-color: #1e293b;
  }
  #starBtn { width: 25px; padding: 0; font-size: 13px; }
  #starBtn.saved { color: #facc15; border-color: rgba(250,204,21,0.55); }
  #agentLoginBtn { width: 26px; padding: 0; font-size: 11.5px; color: #94a3b8; }
  #agentLoginBtn.allowed {
    color: #fbbf24; border-color: rgba(245,158,11,0.55); background: rgba(245,158,11,0.14);
  }
  #zoomBadge {
    display: none; height: 23px; padding: 0 6px; border-radius: 6px;
    font: 600 10.5px/1 "JetBrains Mono", Consolas, monospace;
    color: #38bdf8; background: rgba(56,189,248,0.10); border-color: rgba(56,189,248,0.38);
  }
  #zoomBadge.on { display: inline-flex; }
  .shield-btn {
    height: 23px; font: 600 10.5px/1 "JetBrains Mono", Consolas, monospace;
    padding: 0 7px; display: inline-flex; align-items: center; gap: 4px;
    color: #94a3b8; border-color: #1e293b; border-radius: 6px; background: #111622;
  }
  .shield-btn.on {
    color: #38bdf8; border-color: rgba(56,189,248,0.45); background: rgba(56,189,248,0.10);
  }
  .eng-pill {
    height: var(--ctl-h); display: inline-flex; align-items: center; gap: 5px;
    padding: 0 7px; border-radius: 7px; background: #111622; border: 1px solid #1c2538;
    font-size: 11px; color: #94a3b8; cursor: pointer;
  }
  .eng-pill:hover { border-color: #38bdf8; color: #ffffff; }
  .dot { width: 6px; height: 6px; border-radius: 50%; background: #475569; display: inline-block; flex-shrink: 0; }
  .dot.on { background: #22c55e; box-shadow: 0 0 6px #22c55e; }
  .dot.warn { background: #f59e0b; box-shadow: 0 0 6px #f59e0b; }
  #agentBanner {
    height: var(--ctl-h); display: inline-flex; align-items: center; gap: 5px;
    padding: 0 7px; border-radius: 7px; border: 1px solid #1c2538; background: #101521;
    font-size: 10.5px; color: #94a3b8; cursor: pointer;
  }
  #agentBanner:not(.agent-active) #agentBannerTxt { display: none; }
  #agentBanner.agent-active {
    border-color: rgba(168,85,247,0.55); background: rgba(168,85,247,0.16); color: #f3e8ff;
  }
  #agentBanner .adot {
    width: 7px; height: 7px; border-radius: 50%; background: #475569; flex: none;
  }
  #agentBanner.agent-active .adot { background: #a855f7; box-shadow: 0 0 7px #a855f7; }
  #menuBtn { width: 30px; padding: 0; font-size: 14px; font-weight: 700; letter-spacing: 1px; }
  #findWrap {
    display: none; align-items: center; gap: 6px; height: 38px;
    padding: 4px 10px; background: #0c0e13; border-bottom: 1px solid #1c2538;
  }
  #findWrap.open { display: flex; }
  #findIn {
    flex: 0 1 240px; height: 26px; padding: 0 9px; border-radius: 6px;
    background: #07080b; color: #f8fafc; border: 1px solid #38bdf8;
    font: 11.5px "JetBrains Mono", Consolas, monospace; outline: none;
  }
  #bmBar {
    display: none; align-items: center; gap: 4px; height: 30px;
    padding: 0 8px; background: #090c12; border-bottom: 1px solid #1c2538;
    overflow-x: auto; overflow-y: hidden; scrollbar-width: none;
  }
  #bmBar::-webkit-scrollbar { display: none; }
  #bmBar.open { display: flex; }
  .bm-chip {
    height: 22px; max-width: 170px; padding: 0 8px; border-radius: 6px;
    background: #101521; border: 1px solid #1c2538; color: #cbd5e1;
    font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .bm-chip:hover { border-color: #38bdf8; color: #fff; background: #161e2e; }
  .bm-add { color: #38bdf8; border-color: rgba(56,189,248,0.32); }
</style>
</head>
<body data-density="cozy">
<div class="chrome-root">
  <div class="tabs" id="tabBar">
    <span class="brand-mark" id="brandDrag" title="AitherBrowser">◈</span>
    <button id="stageBtn" title="Stages: saved tab arrangements per workspace"><span class="sdot"></span><span id="stageName">Stage 1</span><span class="caret">▾</span></button>
    <button class="tab-scroll-btn" id="tabsScrollLeft" hidden title="Scroll tabs left">‹</button>
    <div class="tabs-list" id="tabStrip"></div>
    <button class="tab-scroll-btn" id="tabsScrollRight" hidden title="Scroll tabs right">›</button>
    <div class="tab-actions">
      <button class="tab-add plus-btn" id="newHumanTab" title="New Human Tab (Ctrl+T)">+</button>
      <button class="tab-add agent-btn" id="newAgentTab" title="New Isolated Agent Tab (Separate Cookies)">+ Agent</button>
      <button class="tab-add private-btn" id="newPrivateTab" title="New InPrivate Ephemeral Tab (Ctrl+Shift+N)">+ Private</button>
      <button id="tabsAllBtn" title="Search &amp; Manage Tabs (Ctrl+Shift+A)"><span id="tabsAllCount">1</span> ▾</button>
    </div>
    <div class="drag-spacer" id="winDragSpacer" title="Drag window · Double-click to maximize"></div>
    <span class="profile-pill" id="profilePill">HUMAN</span>
    <div class="win-ctls">
      <button class="win-btn" id="winMinBtn" title="Minimize">─</button>
      <button class="win-btn" id="winMaxBtn" title="Maximize / Restore">□</button>
      <button class="win-btn close-win" id="winCloseBtn" title="Close AitherBrowser">✕</button>
    </div>
  </div>
  <div class="bar">
    <div class="nav-group">
      <button id="railBtn" title="Toggle Aither Destination Rail (Ctrl+B)">Rail</button>
      <button class="nav-btn" id="backBtn" title="Back">&lt;</button>
      <button class="nav-btn" id="fwdBtn" title="Forward">&gt;</button>
      <button class="nav-btn" id="relBtn" title="Reload">↻</button>
    </div>
    <div class="omnibox">
      <input id="urlIn" type="text" list="urlSugg" value="aither://start" spellcheck="false" placeholder="Search or enter an address (aither://start, aither://engines)..." />
      <datalist id="urlSugg"></datalist>
      <button class="omni-btn" id="starBtn" title="Bookmark Page (Ctrl+D)">☆</button>
      <button class="omni-btn" id="agentLoginBtn" title="Let agent use my sign-in on this site (off by default)">⚷</button>
      <button class="omni-btn" id="zoomBadge" title="Zoom level — click to reset to 100% (Ctrl+0)">100%</button>
      <button class="shield-btn on" id="shieldBtn" title="Toggle AitherShield Adblock &amp; Tracker Blocker">Shield <span id="shieldCount">0</span></button>
      <button class="omni-btn" id="goBtn">Go</button>
    </div>
    <div class="right-group">
      <button id="splitBtn" title="Toggle Split-Pane View">Split</button>
      <button id="termBtn" title="Toggle Bottom awsh Terminal Drawer (Ctrl+`)">Term</button>
      <button id="dockRailsBtn" title="Attach/Detach Left Rail &amp; Right awcopilot to Browser Edges">Dock</button>
      <button id="sidecarBtn" title="Toggle awcopilot Sidecar">awcopilot</button>
      <button class="eng-pill" id="engPill" title="Browser Engines (Chuzz / Obscura)">
        <span class="dot" id="chuzzDot"></span>
        <span class="dot" id="obscuraDot"></span>
        <span>Engines</span>
      </button>
      <button id="agentBanner" title="You are browsing. Click to open an isolated Agent tab or hand off."><span class="adot"></span><span id="agentBannerTxt">Human</span></button>
      <button id="menuBtn" title="More Tools, Density &amp; Pages">⋯</button>
    </div>
  </div>
  <div id="bmBar" role="toolbar" aria-label="Bookmarks Bar"></div>
  <div id="findWrap">
    <input id="findIn" type="text" placeholder="Find in page..." spellcheck="false" />
    <button id="findPrev" title="Previous">Prev</button>
    <button id="findNext" title="Next">Next</button>
    <button id="findClose" title="Close Find">x</button>
  </div>
</div>
<script>
(() => {
  const API = window.location.origin;
  const inp = document.getElementById("urlIn");
  const urlSugg = document.getElementById("urlSugg");
  const tabStrip = document.getElementById("tabStrip");
  const tabsScrollLeft = document.getElementById("tabsScrollLeft");
  const tabsScrollRight = document.getElementById("tabsScrollRight");
  const stageBtn = document.getElementById("stageBtn");
  const stageName = document.getElementById("stageName");
  const tabsAllBtn = document.getElementById("tabsAllBtn");
  const tabsAllCount = document.getElementById("tabsAllCount");
  const newHumanBtn = document.getElementById("newHumanTab");
  const newAgentBtn = document.getElementById("newAgentTab");
  const newPrivateBtn = document.getElementById("newPrivateTab");
  const profilePill = document.getElementById("profilePill");
  const railBtn = document.getElementById("railBtn");
  const sidecarBtn = document.getElementById("sidecarBtn");
  const splitBtn = document.getElementById("splitBtn");
  const termBtn = document.getElementById("termBtn");
  const dockRailsBtn = document.getElementById("dockRailsBtn");
  const shieldBtn = document.getElementById("shieldBtn");
  const shieldCount = document.getElementById("shieldCount");
  const starBtn = document.getElementById("starBtn");
  const agentLoginBtn = document.getElementById("agentLoginBtn");
  const zoomBadge = document.getElementById("zoomBadge");
  const agentBanner = document.getElementById("agentBanner");
  const agentBannerTxt = document.getElementById("agentBannerTxt");
  const bmBar = document.getElementById("bmBar");
  const findWrap = document.getElementById("findWrap");
  const findIn = document.getElementById("findIn");
  const menuBtn = document.getElementById("menuBtn");
  const chuzzDot = document.getElementById("chuzzDot");
  const obscuraDot = document.getElementById("obscuraDot");
  let activeId = 1;
  let bookmarkedUrls = new Set();
  let bookmarksCache = [];
  let bookmarksBarOpen = false;
  let adblockEnabled = true;
  let agentCookieSites = new Set();
  let dragTabId = 0;
  let suggestSeq = 0;

  document.addEventListener("contextmenu", (e) => {
    if (e.target && e.target.closest && e.target.closest("input, textarea")) return;
    e.preventDefault();
  });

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
  function computeTargetChromeCss() {
    const d = document.body.dataset.density || "cozy";
    const base = d === "compact" ? 76 : (d === "comfortable" ? 94 : 86);
    return Math.max(92, base) + (bookmarksBarOpen ? 30 : 0) + (findWrap.classList.contains("open") ? 38 : 0);
  }
  function updateStripOverflow() {
    const over = tabStrip.scrollWidth > tabStrip.clientWidth + 2;
    const moreL = over && tabStrip.scrollLeft > 2;
    const moreR = over && (tabStrip.scrollLeft + tabStrip.clientWidth < tabStrip.scrollWidth - 2);
    tabStrip.classList.toggle("more-left", moreL);
    tabStrip.classList.toggle("more-right", moreR);
    tabsScrollLeft.hidden = !over;
    tabsScrollRight.hidden = !over;
  }
  tabsScrollLeft.addEventListener("click", () => { tabStrip.scrollLeft -= 180; setTimeout(updateStripOverflow, 140); });
  tabsScrollRight.addEventListener("click", () => { tabStrip.scrollLeft += 180; setTimeout(updateStripOverflow, 140); });
  tabStrip.addEventListener("scroll", updateStripOverflow);
  tabStrip.addEventListener("wheel", (e) => {
    if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
      tabStrip.scrollLeft += e.deltaY;
      updateStripOverflow();
    }
  }, { passive: true });
  tabStrip.addEventListener("dblclick", (e) => {
    if (e.target === tabStrip) send("new-tab", { profile: "human", url: "aither://start" });
  });

  function renderBookmarksBar() {
    if (!bmBar) return;
    bmBar.textContent = "";
    const defaults = [
      { title: "Start", url: "aither://start" },
      { title: "AitherOne", url: "https://app.aitherium.com/one" },
      { title: "openAW", url: "https://www.openaw.org" },
      { title: "Mission Control", url: "http://127.0.0.1:9446" },
      { title: "Engines", url: "aither://engines" },
    ];
    const items = bookmarksCache.length > 0 ? bookmarksCache.slice(0, 14) : defaults;
    for (const bm of items) {
      const btn = document.createElement("button");
      btn.className = "bm-chip";
      btn.textContent = String(bm.title || bm.url || "Bookmark").slice(0, 26);
      btn.title = String(bm.url || "");
      btn.addEventListener("click", () => send("navigate", { url: bm.url }));
      btn.addEventListener("auxclick", (ev) => {
        if (ev.button === 1) { ev.preventDefault(); send("new-tab", { profile: "human", url: bm.url }); }
      });
      bmBar.appendChild(btn);
    }
    const manageBtn = document.createElement("button");
    manageBtn.className = "bm-chip bm-add";
    manageBtn.textContent = "All Bookmarks";
    manageBtn.addEventListener("click", () => send("navigate", { url: "aither://bookmarks" }));
    bmBar.appendChild(manageBtn);
  }
  function setBookmarksBarOpen(open) {
    bookmarksBarOpen = Boolean(open);
    if (bmBar) bmBar.classList.toggle("open", bookmarksBarOpen);
    if (bookmarksBarOpen) renderBookmarksBar();
    postChromeHeight(computeTargetChromeCss());
  }
  function setFindOpen(open) {
    const next = Boolean(open);
    findWrap.classList.toggle("open", next);
    postChromeHeight(computeTargetChromeCss());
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
  function hostOf(raw) {
    try {
      const u = new URL(String(raw || ""));
      return (u.protocol === "http:" || u.protocol === "https:") ? u.hostname.toLowerCase() : "";
    } catch { return ""; }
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
      else if (p.startsWith("pins") || p.startsWith("boards")) u = API + "/pins-board";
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
  function refreshStarAndSignIn() {
    const cur = inp.value.trim();
    const saved = bookmarkedUrls.has(cur);
    starBtn.textContent = saved ? "★" : "☆";
    starBtn.classList.toggle("saved", saved);
    const h = hostOf(cur);
    const isLocal = !h || h === "127.0.0.1" || h === "localhost";
    agentLoginBtn.disabled = isLocal;
    const allowed = !isLocal && agentCookieSites.has(h);
    agentLoginBtn.classList.toggle("allowed", allowed);
    agentLoginBtn.title = isLocal
      ? "Agent sign-in sharing applies to external websites"
      : (allowed
        ? "Agent sign-in ALLOWED on " + h + " — click to revoke"
        : "Let agent use my sign-in on " + h + " (off by default)");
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
      const [eng, lib, adb, lay] = await Promise.all([
        fetch(API + "/api/browser/engines").then((r) => r.json()).catch(() => null),
        fetch(API + "/api/browser/library").then((r) => r.json()).catch(() => null),
        fetch(API + "/api/browser/adblock").then((r) => r.json()).catch(() => null),
        fetch(API + "/api/browser/layout").then((r) => r.json()).catch(() => null),
      ]);
      if (eng) {
        chuzzDot.className = "dot" + (eng.chuzz && eng.chuzz.installed ? " on" : "");
        obscuraDot.className = "dot" + (eng.obscura && eng.obscura.reachable ? " warn" : "");
      }
      if (lib && Array.isArray(lib.bookmarks)) {
        bookmarksCache = lib.bookmarks;
        bookmarkedUrls = new Set(lib.bookmarks.map((b) => b.url));
      }
      if (lay && Array.isArray(lay.agent_cookie_sites)) {
        agentCookieSites = new Set(lay.agent_cookie_sites.map((s) => String(s || "").toLowerCase()));
      }
      refreshStarAndSignIn();
      if (adb) renderShield(adb);
    } catch {}
  }
  function nav(raw) {
    const u = normUrl(raw);
    if (!u) return;
    inp.value = u;
    refreshStarAndSignIn();
    send("close-menu");
    send("navigate", { url: u });
  }
  inp.addEventListener("input", async () => {
    const seq = ++suggestSeq;
    try {
      const res = await fetch(API + "/api/browser/suggest?q=" + encodeURIComponent(inp.value.trim()))
        .then((r) => r.json())
        .catch(() => null);
      if (seq !== suggestSeq || !res || !Array.isArray(res.items)) return;
      urlSugg.textContent = "";
      for (const row of res.items) {
        const opt = document.createElement("option");
        opt.value = String(row.url || "");
        const prefix = row.kind === "bookmark" ? "★ " : (row.kind === "agent" ? "agent · " : "");
        opt.label = prefix + String(row.title || row.url || "");
        urlSugg.appendChild(opt);
      }
    } catch {}
  });
  document.getElementById("winDragSpacer").addEventListener("mousedown", (e) => {
    if (e.button === 0) send("win-drag");
  });
  document.getElementById("winDragSpacer").addEventListener("dblclick", () => send("win-maximize"));
  document.getElementById("brandDrag").addEventListener("mousedown", (e) => {
    if (e.button === 0) send("win-drag");
  });
  document.getElementById("winMinBtn").addEventListener("click", () => send("win-minimize"));
  document.getElementById("winMaxBtn").addEventListener("click", () => send("win-maximize"));
  document.getElementById("winCloseBtn").addEventListener("click", () => send("win-close"));

  stageBtn.addEventListener("click", (e) => { e.stopPropagation(); send("toggle-stages"); });
  tabsAllBtn.addEventListener("click", (e) => { e.stopPropagation(); send("toggle-tab-manager"); });
  document.getElementById("goBtn").addEventListener("click", () => nav(inp.value));
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") nav(inp.value); });
  document.getElementById("backBtn").addEventListener("click", () => send("back"));
  document.getElementById("fwdBtn").addEventListener("click", () => send("forward"));
  document.getElementById("relBtn").addEventListener("click", () => send("reload"));
  document.getElementById("engPill").addEventListener("click", () => nav("aither://engines"));
  zoomBadge.addEventListener("click", () => send("zoom-reset"));
  agentBanner.addEventListener("click", () => send("new-tab", { profile: "agent", url: normUrl(inp.value) || "aither://start" }));
  menuBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    send("toggle-menu", { url: normUrl(inp.value) });
  });
  agentLoginBtn.addEventListener("click", async () => {
    const h = hostOf(inp.value.trim());
    if (!h) return;
    try {
      const res = await fetch(API + "/api/browser/agent-signin", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host: h }),
      }).then((r) => r.json());
      if (res && Array.isArray(res.sites)) {
        agentCookieSites = new Set(res.sites.map((s) => String(s || "").toLowerCase()));
        refreshStarAndSignIn();
      }
    } catch {}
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
        bookmarksCache = res.bookmarks;
        bookmarkedUrls = new Set(res.bookmarks.map((b) => b.url));
        refreshStarAndSignIn();
        if (bookmarksBarOpen) renderBookmarksBar();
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
  document.getElementById("findClose").addEventListener("click", () => setFindOpen(false));
  document.getElementById("findNext").addEventListener("click", () => send("find", { query: findIn.value, backward: false }));
  document.getElementById("findPrev").addEventListener("click", () => send("find", { query: findIn.value, backward: true }));
  findIn.addEventListener("keydown", (e) => {
    if (e.key === "Enter") send("find", { query: findIn.value, backward: e.shiftKey });
    else if (e.key === "Escape") setFindOpen(false);
  });
  newHumanBtn.addEventListener("click", () => send("new-tab", { profile: "human", url: "aither://start" }));
  newAgentBtn.addEventListener("click", () => send("new-tab", { profile: "agent", url: "aither://start" }));
  newPrivateBtn.addEventListener("click", () => send("new-tab", { profile: "private", url: "aither://start" }));
  railBtn.addEventListener("click", () => send("toggle-rail"));
  splitBtn.addEventListener("click", () => send("toggle-split"));
  termBtn.addEventListener("click", () => send("toggle-terminal"));
  dockRailsBtn.addEventListener("click", () => send("dock-rails"));
  sidecarBtn.addEventListener("click", () => send("toggle-sidecar"));
  window.__handleBrowserShortcut = (kind) => {
    if (kind === "focus-url") { send("close-menu"); inp.focus(); inp.select(); }
    else if (kind === "open-find") { send("close-menu"); setFindOpen(true); }
    else if (kind === "toggle-bookmarks-bar") { send("close-menu"); setBookmarksBarOpen(!bookmarksBarOpen); }
    else if (kind === "open-tab-manager") { send("toggle-tab-manager"); }
    else if (kind === "toggle-bookmark") { starBtn.click(); }
  };
  window.__setBrowserMenuOpen = (open, mode) => {
    menuBtn.classList.toggle("active-toggle", Boolean(open) && (!mode || mode === "main"));
    stageBtn.classList.toggle("active-toggle", Boolean(open) && mode === "stages");
    tabsAllBtn.classList.toggle("active-toggle", Boolean(open) && mode === "tabmanager");
  };
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      send("close-menu");
      if (findWrap.classList.contains("open")) setFindOpen(false);
      return;
    }
    if (window.__aitherChromeShortcutsInstalled) return;
    if (!e.ctrlKey) return;
    const k = String(e.key || "").toLowerCase();
    if (e.shiftKey && k === "n") {
      e.preventDefault();
      send("new-tab", { profile: "private", url: "aither://start" });
    } else if (e.shiftKey && k === "a") {
      e.preventDefault();
      send("toggle-tab-manager");
    } else if (e.shiftKey && k === "t") {
      e.preventDefault();
      send("reopen-closed-tab");
    } else if (e.shiftKey && k === "b") {
      e.preventDefault();
      setBookmarksBarOpen(!bookmarksBarOpen);
    } else if (!e.shiftKey && k === "b") {
      e.preventDefault();
      send("toggle-rail");
    } else if (!e.shiftKey && k === "d") {
      e.preventDefault();
      starBtn.click();
    } else if (k === "`") {
      e.preventDefault();
      send("toggle-terminal");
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
      const rootEl = document.querySelector(".chrome-root");
      const measured = rootEl ? rootEl.getBoundingClientRect().height : computeTargetChromeCss();
      postChromeHeight(Math.max(92, Math.min(176, Math.ceil(measured || computeTargetChromeCss()))));
    } catch {}
  }
  window.addEventListener("resize", () => {
    setTimeout(reportChromeHeight, 30);
    setTimeout(reportWebviewMetrics, 50);
    setTimeout(updateStripOverflow, 60);
  });
  setTimeout(reportChromeHeight, 60);
  setTimeout(reportChromeHeight, 350);
  setTimeout(reportWebviewMetrics, 120);
  syncEnginesAndLibrary();
  setInterval(syncEnginesAndLibrary, 15000);

  window.__setBrowserUrl = (u) => { if (u) { inp.value = u; refreshStarAndSignIn(); } };
  window.__setBrowserState = (st) => {
    if (!st || !Array.isArray(st.tabs)) return;
    activeId = st.activeTabId || 0;
    if (st.uiDensity && document.body.dataset.density !== st.uiDensity) {
      document.body.dataset.density = st.uiDensity;
      setTimeout(reportChromeHeight, 30);
    }
    const z = Number(st.zoomPct) || 100;
    zoomBadge.textContent = z + "%";
    zoomBadge.classList.toggle("on", z !== 100);
    if (st.stage) {
      stageName.textContent = String(st.stage.activeName || "Stage 1");
      const ws = String(st.stage.workspace || "").trim();
      stageBtn.classList.toggle("bound", Boolean(ws));
      stageBtn.title = ws ? ("Stage: " + stageName.textContent + " · Workspace " + ws) : ("Stage: " + stageName.textContent + " · Personal session");
    }
    tabsAllCount.textContent = String(st.tabs.length);
    railBtn.classList.toggle("active-toggle", Boolean(st.railOpen));
    sidecarBtn.classList.toggle("active-toggle", Boolean(st.sidecarOpen));
    splitBtn.classList.toggle("active-toggle", Boolean(st.splitOpen));
    termBtn.classList.toggle("active-toggle", Boolean(st.terminalOpen));
    dockRailsBtn.classList.toggle("active-toggle", Boolean(st.railsDocked));
    if (typeof st.bookmarksBarOpen === "boolean" && st.bookmarksBarOpen !== bookmarksBarOpen) {
      setBookmarksBarOpen(st.bookmarksBarOpen);
    }
    if (st.adblock) renderShield(st.adblock);
    tabStrip.textContent = "";
    let activeTab = null;
    let activeEl = null;
    let hasAgentTab = false;
    for (const t of st.tabs) {
      const prof = String(t.profile || "human").toLowerCase();
      if (prof === "agent") hasAgentTab = true;
      const cls = prof === "agent" ? "agent" : (prof === "private" ? "private" : "human");
      const el = document.createElement("div");
      el.className = "tab " + cls + (t.id === activeId ? " active" : "") + (t.pinned ? " pinned" : "");
      el.draggable = true;
      if (t.id === activeId) { activeTab = t; activeEl = el; }
      if (t.pinned) {
        const pinIc = document.createElement("span");
        pinIc.className = "pin-ic";
        pinIc.textContent = "●";
        pinIc.title = "Pinned tab";
        el.appendChild(pinIc);
      }
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = cls === "agent" ? "AGENT" : (cls === "private" ? "PRIV" : "◈");
      const title = document.createElement("span");
      title.className = "title";
      title.textContent = String(t.title || t.url || "Tab");
      el.append(badge, title);
      if (!t.pinned) {
        const close = document.createElement("span");
        close.className = "close";
        close.textContent = "×";
        close.title = "Close Tab";
        close.addEventListener("click", (ev) => { ev.stopPropagation(); send("close-tab", { id: t.id }); });
        el.appendChild(close);
      }
      el.addEventListener("click", () => send("switch-tab", { id: t.id }));
      el.addEventListener("auxclick", (ev) => {
        if (ev.button === 1 && !t.pinned) { ev.preventDefault(); send("close-tab", { id: t.id }); }
      });
      el.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        send("open-tab-menu", { id: t.id, x: Math.round(ev.clientX), y: Math.round(ev.clientY) });
      });
      el.addEventListener("dragstart", (ev) => {
        dragTabId = t.id;
        if (ev.dataTransfer) ev.dataTransfer.effectAllowed = "move";
      });
      el.addEventListener("dragover", (ev) => {
        if (!dragTabId || dragTabId === t.id) return;
        ev.preventDefault();
        el.classList.add("drop-before");
      });
      el.addEventListener("dragleave", () => { el.classList.remove("drop-before", "drop-after"); });
      el.addEventListener("drop", (ev) => {
        ev.preventDefault();
        el.classList.remove("drop-before", "drop-after");
        if (dragTabId && dragTabId !== t.id) {
          send("reorder-tab", { fromId: dragTabId, toId: t.id });
        }
        dragTabId = 0;
      });
      tabStrip.appendChild(el);
    }
    if (activeEl && activeEl.scrollIntoView) {
      activeEl.scrollIntoView({ inline: "nearest", block: "nearest" });
    }
    updateStripOverflow();
    if (activeTab) {
      if (document.activeElement !== inp && activeTab.url) inp.value = String(activeTab.url);
      const prof = String(activeTab.profile || "human").toLowerCase();
      profilePill.textContent = prof === "agent" ? "AGENT" : (prof === "private" ? "PRIVATE" : "HUMAN");
      profilePill.classList.toggle("agent", prof === "agent");
      profilePill.classList.toggle("private", prof === "private");
      agentBanner.classList.toggle("agent-active", prof === "agent" || hasAgentTab);
      agentBannerTxt.textContent = prof === "agent" ? "Agent Tab" : (hasAgentTab ? "Agent Live" : "Human");
      refreshStarAndSignIn();
    }
  };
})();
</script>
</body>
</html>"##;

/// Dedicated floating frameless Obsidian popup for AitherBrowser (`⋯` overflow, tab context menu,
/// `awnix0` Stages switcher, and `Ctrl+Shift+A` Tab Manager). Floats cleanly over live pages.
pub const AITHER_BROWSER_MENU_HTML: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser Menu</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden;
    background: #0c0e13; color: #e8edf5;
    font-family: Inter, "Segoe UI", system-ui, sans-serif;
    user-select: none;
  }
  .menu-shell {
    width: 100%; height: 100%; display: flex; flex-direction: column; gap: 3px;
    padding: 7px; background: #0c0e13; border: 1px solid #26324a; border-radius: 10px;
    overflow: hidden;
  }
  .menu-item {
    width: 100%; height: 27px; display: flex; align-items: center; justify-content: space-between;
    padding: 0 9px; background: transparent; border: 1px solid transparent; border-radius: 6px;
    font-size: 11.5px; color: #d8e2f0; cursor: pointer; flex: none;
  }
  .menu-item:hover { background: #141b29; border-color: rgba(56,189,248,0.35); color: #ffffff; }
  .menu-item .k { font: 600 10px/1 "JetBrains Mono", Consolas, monospace; color: #64748b; }
  .menu-sep { height: 1px; background: #1c2538; margin: 3px 2px; flex: none; }
  .menu-row {
    display: flex; align-items: center; justify-content: space-between; gap: 4px; padding: 2px 4px; flex: none;
  }
  .menu-lbl { font-size: 11px; color: #94a3b8; padding-left: 5px; }
  .z-grp { display: flex; align-items: center; gap: 4px; }
  .menu-z {
    height: 23px; padding: 0 7px; border-radius: 6px; font-size: 10.5px; cursor: pointer;
    background: #141925; color: #d8e2f0; border: 1px solid #1c2538;
  }
  .menu-z:hover, .menu-z.on { border-color: #38bdf8; color: #ffffff; background: rgba(56,189,248,0.14); }
  .hidden { display: none !important; }
  .pop-title {
    font: 700 10.5px/1 "JetBrains Mono", Consolas, monospace; letter-spacing: 0.08em;
    text-transform: uppercase; color: #38bdf8; padding: 2px 4px 4px;
  }
  .pop-in {
    width: 100%; height: 28px; padding: 0 9px; border-radius: 7px;
    background: #07080b; border: 1px solid #26324a; color: #f8fafc;
    font: 11.5px Inter, "Segoe UI", sans-serif; outline: none; flex: 1; min-width: 0;
  }
  .pop-in:focus { border-color: #38bdf8; }
  .pop-row { display: flex; align-items: center; gap: 4px; flex: none; }
  .pop-btn {
    height: 26px; padding: 0 8px; border-radius: 6px; border: 1px solid #1e293b;
    background: #141925; color: #dbe6f5; font-size: 11px; font-weight: 600; cursor: pointer; flex: none;
  }
  .pop-btn:hover { border-color: #38bdf8; color: #ffffff; }
  .pop-btn.danger:hover { border-color: #f43f5e; color: #fda4af; }
  .pop-list {
    flex: 1 1 auto; min-height: 0; overflow-y: auto; display: flex; flex-direction: column; gap: 3px;
    padding-right: 2px;
  }
  .pop-list::-webkit-scrollbar { width: 4px; }
  .pop-list::-webkit-scrollbar-thumb { background: #1e293b; border-radius: 99px; }
  .pop-sec {
    font: 700 9.5px/1 "JetBrains Mono", Consolas, monospace; letter-spacing: 0.07em;
    text-transform: uppercase; color: #64748b; padding: 5px 4px 2px;
  }
  .pop-card {
    display: flex; align-items: center; gap: 6px; padding: 6px 8px; border-radius: 7px;
    border: 1px solid #182033; background: #0f131d; color: #e2e8f0; cursor: pointer;
  }
  .pop-card:hover { border-color: rgba(56,189,248,0.45); background: #141b29; }
  .pop-card.active { border-color: #38bdf8; background: rgba(56,189,248,0.12); }
  .pop-card-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
  .pop-card-t { font-size: 11.5px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .pop-card-s { font-size: 10px; color: #64748b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .pop-chip {
    padding: 1px 5px; border-radius: 4px; font: 600 9.5px/1.3 "JetBrains Mono", Consolas, monospace;
    background: #141b29; border: 1px solid #26324a; color: #38bdf8; flex: none;
  }
  .pop-icon {
    width: 22px; height: 22px; border-radius: 5px; border: none; background: transparent;
    color: #94a3b8; cursor: pointer; font-size: 11px; flex: none;
  }
  .pop-icon:hover { background: #1e293b; color: #fff; }
  .pop-note { font-size: 10.5px; color: #64748b; padding: 2px 4px; }
</style>
</head>
<body>
<div class="menu-shell" id="mainMenu">
  <button class="menu-item" data-u="aither://start"><span>Obsidian Start</span><span class="k">aither://start</span></button>
  <button class="menu-item" data-u="aither://bookmarks"><span>Bookmarks</span><span class="k">Ctrl+Shift+O</span></button>
  <button class="menu-item" data-u="aither://history"><span>History</span><span class="k">Ctrl+H</span></button>
  <button class="menu-item" data-u="aither://downloads"><span>Downloads</span><span class="k">Ctrl+J</span></button>
  <button class="menu-item" data-u="aither://passwords"><span>Passwords</span><span class="k">Vault</span></button>
  <button class="menu-item" data-u="aither://extensions"><span>Extensions</span><span class="k">awconnect</span></button>
  <button class="menu-item" data-u="aither://engines"><span>Engines</span><span class="k">WebView2 / Chuzz</span></button>
  <div class="menu-sep"></div>
  <button class="menu-item" id="findBtn"><span>Find in Page</span><span class="k">Ctrl+F</span></button>
  <div class="menu-row">
    <span class="menu-lbl">Zoom</span>
    <div class="z-grp">
      <button class="menu-z" id="zoomOutBtn">-</button>
      <button class="menu-z" id="zoomResetBtn">100%</button>
      <button class="menu-z" id="zoomInBtn">+</button>
    </div>
  </div>
  <div class="menu-row">
    <span class="menu-lbl">Density</span>
    <div class="z-grp">
      <button class="menu-z" data-dens="compact">Compact</button>
      <button class="menu-z" data-dens="cozy">Cozy</button>
      <button class="menu-z" data-dens="comfortable">Comfy</button>
    </div>
  </div>
  <button class="menu-item" id="bmBarBtn"><span>Bookmarks Bar</span><span class="k">Ctrl+Shift+B</span></button>
  <button class="menu-item" id="railToggleBtn"><span>Destination Rail</span><span class="k">Ctrl+B</span></button>
  <button class="menu-item" id="reopenTabBtn"><span>Reopen Closed Tab</span><span class="k">Ctrl+Shift+T</span></button>
  <div class="menu-sep"></div>
  <button class="menu-item" id="importBtn"><span>Import Bookmarks</span><span class="k">Edge / Chrome</span></button>
  <button class="menu-item" id="popoutBtn"><span>Popout Tab</span><span class="k">New Window</span></button>
  <button class="menu-item" id="chuzzBtn"><span>Open in Chuzz</span><span class="k">Blitz</span></button>
  <button class="menu-item" id="obscuraBtn"><span>Open in Obscura</span><span class="k">:3000</span></button>
  <button class="menu-item" id="chromiumExtBtn"><span>Open in Chromium</span><span class="k">CRX / MV3</span></button>
</div>

<div class="menu-shell hidden" id="tabMenu">
  <button class="menu-item" id="tmReload"><span>Reload Tab</span><span class="k">Ctrl+R</span></button>
  <button class="menu-item" id="tmPin"><span id="tmPinLbl">Pin Tab</span><span class="k">Keep left</span></button>
  <button class="menu-item" id="tmDup"><span>Duplicate Tab</span><span class="k">Clone</span></button>
  <button class="menu-item" id="tmPopout"><span>Popout to Window</span><span class="k">Window</span></button>
  <div class="menu-sep"></div>
  <button class="menu-item" id="tmCloseOthers"><span>Close Other Tabs</span><span class="k">Unpinned</span></button>
  <button class="menu-item" id="tmClose"><span>Close Tab</span><span class="k">Ctrl+W</span></button>
</div>

<div class="menu-shell hidden" id="stagesMenu">
  <div class="pop-title">Stages · Workspace Tab Sets</div>
  <div class="pop-list" id="stagesList"></div>
  <div class="menu-sep"></div>
  <div class="pop-row">
    <input class="pop-in" id="stageNameIn" type="text" maxlength="40" placeholder="Stage name (e.g. Aitherium)" />
    <button class="pop-btn" id="stageNewBtn">New</button>
    <button class="pop-btn" id="stageRenameBtn">Rename</button>
  </div>
  <div class="pop-row">
    <input class="pop-in" id="stageWsIn" type="text" maxlength="48" placeholder="Workspace slug (garg, aitherium)" />
    <button class="pop-btn" id="stageAssignBtn">Assign</button>
    <button class="pop-btn danger" id="stageDelBtn">Delete</button>
  </div>
  <div class="pop-note" id="stageNote">Each stage remembers its own open tabs and workspace label.</div>
</div>

<div class="menu-shell hidden" id="tabManagerMenu">
  <div class="pop-title">Tab Manager · Ctrl+Shift+A</div>
  <div class="pop-row">
    <input class="pop-in" id="tmSearchIn" type="search" placeholder="Search open &amp; recently closed tabs..." />
  </div>
  <div class="pop-row">
    <button class="pop-btn" id="tmNewBtn">+ New</button>
    <button class="pop-btn" id="tmReopenBtn">↻ Reopen</button>
    <button class="pop-btn" id="tmCloseOthersBtn">Close others</button>
    <button class="pop-btn danger" id="tmCloseAllBtn">Close all</button>
  </div>
  <div class="pop-list" id="tmList"></div>
</div>

<script>
(() => {
  const API = window.location.origin;
  const mainMenu = document.getElementById("mainMenu");
  const tabMenu = document.getElementById("tabMenu");
  const stagesMenu = document.getElementById("stagesMenu");
  const tabManagerMenu = document.getElementById("tabManagerMenu");
  const zoomResetBtn = document.getElementById("zoomResetBtn");
  const tmPinLbl = document.getElementById("tmPinLbl");
  const stagesList = document.getElementById("stagesList");
  const stageNameIn = document.getElementById("stageNameIn");
  const stageWsIn = document.getElementById("stageWsIn");
  const stageDelBtn = document.getElementById("stageDelBtn");
  const stageNote = document.getElementById("stageNote");
  const tmSearchIn = document.getElementById("tmSearchIn");
  const tmList = document.getElementById("tmList");
  let currentUrl = "";
  let targetTabId = 0;
  let activeStageId = "";
  let cachedTabs = [];
  let cachedClosed = [];
  let cachedActiveTabId = 0;

  document.addEventListener("contextmenu", (e) => e.preventDefault());
  function send(act, extra) {
    if (window.ipc && window.ipc.postMessage) {
      window.ipc.postMessage(JSON.stringify(Object.assign({ type: "browser:ctl", action: act }, extra || {})));
    }
  }
  function renderStagesPopup(st) {
    stagesList.textContent = "";
    const list = (st && Array.isArray(st.list)) ? st.list : [];
    activeStageId = String((st && st.activeId) || "");
    for (const s of list) {
      const card = document.createElement("div");
      card.className = "pop-card" + (s.active ? " active" : "");
      const main = document.createElement("div");
      main.className = "pop-card-main";
      const t = document.createElement("div");
      t.className = "pop-card-t";
      t.textContent = String(s.name || "Stage");
      const sub = document.createElement("div");
      sub.className = "pop-card-s";
      sub.textContent = (s.tabs || 0) + " tab(s)" + (s.workspace ? (" · workspace " + s.workspace) : " · personal");
      main.append(t, sub);
      card.appendChild(main);
      if (s.workspace) {
        const chip = document.createElement("span");
        chip.className = "pop-chip";
        chip.textContent = String(s.workspace);
        card.appendChild(chip);
      }
      card.addEventListener("click", () => {
        send("close-menu");
        if (!s.active) send("stage-switch", { stageId: s.id });
      });
      stagesList.appendChild(card);
    }
    stageDelBtn.disabled = list.length <= 1;
    stageNameIn.value = String((st && st.activeName) || "");
    stageWsIn.value = String((st && st.workspace) || "");
    stageNote.textContent = (st && st.workspace)
      ? ("Active stage bound to workspace " + st.workspace + ".")
      : "Personal session stage. Assign a workspace label or create a new stage.";
  }
  function renderTabManager() {
    tmList.textContent = "";
    const q = tmSearchIn.value.trim().toLowerCase();
    const openMatches = cachedTabs.filter((t) =>
      !q || String(t.title || "").toLowerCase().includes(q) || String(t.url || "").toLowerCase().includes(q)
    );
    const sec1 = document.createElement("div");
    sec1.className = "pop-sec";
    sec1.textContent = "Open Tabs (" + openMatches.length + ")";
    tmList.appendChild(sec1);
    for (const t of openMatches) {
      const row = document.createElement("div");
      row.className = "pop-card" + (t.id === cachedActiveTabId ? " active" : "");
      const main = document.createElement("div");
      main.className = "pop-card-main";
      const tt = document.createElement("div");
      tt.className = "pop-card-t";
      tt.textContent = (t.pinned ? "● " : "") + String(t.title || t.url || "Tab");
      const ss = document.createElement("div");
      ss.className = "pop-card-s";
      ss.textContent = String(t.url || "");
      main.append(tt, ss);
      const pinB = document.createElement("button");
      pinB.className = "pop-icon";
      pinB.textContent = t.pinned ? "◆" : "◇";
      pinB.title = t.pinned ? "Unpin tab" : "Pin tab";
      pinB.addEventListener("click", (ev) => { ev.stopPropagation(); send("pin-tab", { id: t.id }); send("close-menu"); });
      const xB = document.createElement("button");
      xB.className = "pop-icon";
      xB.textContent = "×";
      xB.title = "Close tab";
      xB.addEventListener("click", (ev) => { ev.stopPropagation(); send("close-tab", { id: t.id }); send("close-menu"); });
      row.append(main, pinB, xB);
      row.addEventListener("click", () => { send("switch-tab", { id: t.id }); send("close-menu"); });
      tmList.appendChild(row);
    }
    const closedMatches = cachedClosed.filter((c) =>
      !q || String(c.url || "").toLowerCase().includes(q)
    );
    if (closedMatches.length > 0) {
      const sec2 = document.createElement("div");
      sec2.className = "pop-sec";
      sec2.textContent = "Recently Closed (" + closedMatches.length + ")";
      tmList.appendChild(sec2);
      for (const c of closedMatches.slice(0, 8)) {
        const row = document.createElement("div");
        row.className = "pop-card";
        const main = document.createElement("div");
        main.className = "pop-card-main";
        const tt = document.createElement("div");
        tt.className = "pop-card-t";
        tt.textContent = String(c.url || "").replace(/^https?:\/\//, "");
        const ss = document.createElement("div");
        ss.className = "pop-card-s";
        ss.textContent = "Click to reopen (" + String(c.profile || "human") + ")";
        main.append(tt, ss);
        row.appendChild(main);
        row.addEventListener("click", () => {
          send("new-tab", { profile: c.profile || "human", url: c.url });
          send("close-menu");
        });
        tmList.appendChild(row);
      }
    }
  }
  window.__setBrowserMenuMode = (opts) => {
    const o = opts || {};
    currentUrl = String(o.url || "");
    targetTabId = Number(o.tabId || 0);
    if (o.zoomPct) zoomResetBtn.textContent = String(o.zoomPct) + "%";
    tmPinLbl.textContent = o.pinned ? "Unpin Tab" : "Pin Tab";
    const dens = String(o.uiDensity || "cozy");
    document.querySelectorAll("[data-dens]").forEach((b) => b.classList.toggle("on", b.dataset.dens === dens));
    const mode = String(o.mode || "main");
    mainMenu.classList.toggle("hidden", mode !== "main");
    tabMenu.classList.toggle("hidden", mode !== "tab");
    stagesMenu.classList.toggle("hidden", mode !== "stages");
    tabManagerMenu.classList.toggle("hidden", mode !== "tabmanager");
    if (mode === "stages") {
      renderStagesPopup(o.stages || {});
    } else if (mode === "tabmanager") {
      cachedTabs = Array.isArray(o.tabs) ? o.tabs : [];
      cachedClosed = Array.isArray(o.closedTabs) ? o.closedTabs : [];
      cachedActiveTabId = Number(o.activeTabId || 0);
      tmSearchIn.value = "";
      renderTabManager();
      setTimeout(() => tmSearchIn.focus(), 30);
    }
  };
  document.querySelectorAll("[data-u]").forEach((b) => {
    b.addEventListener("click", () => {
      send("close-menu");
      send("navigate", { url: b.dataset.u });
    });
  });
  document.querySelectorAll("[data-dens]").forEach((b) => {
    b.addEventListener("click", () => {
      send("set-density", { density: b.dataset.dens });
      send("close-menu");
    });
  });
  document.getElementById("findBtn").addEventListener("click", () => { send("close-menu"); send("menu-find"); });
  document.getElementById("bmBarBtn").addEventListener("click", () => { send("close-menu"); send("toggle-bookmarks-bar"); });
  document.getElementById("railToggleBtn").addEventListener("click", () => { send("close-menu"); send("toggle-rail"); });
  document.getElementById("reopenTabBtn").addEventListener("click", () => { send("close-menu"); send("reopen-closed-tab"); });
  document.getElementById("zoomOutBtn").addEventListener("click", () => send("zoom-out"));
  document.getElementById("zoomResetBtn").addEventListener("click", () => send("zoom-reset"));
  document.getElementById("zoomInBtn").addEventListener("click", () => send("zoom-in"));
  document.getElementById("popoutBtn").addEventListener("click", () => { send("close-menu"); send("popout-tab", { id: 0 }); });
  document.getElementById("importBtn").addEventListener("click", async () => {
    const lbl = document.querySelector("#importBtn span");
    if (lbl) lbl.textContent = "Importing...";
    try {
      const res = await fetch(API + "/browser/import-chromium", { method: "POST" }).then((r) => r.json());
      const added = Number(res && res.imported) || 0;
      if (lbl) lbl.textContent = added > 0 ? ("Imported +" + added) : "Bookmarks Synced";
    } catch {
      if (lbl) lbl.textContent = "Import Err";
    }
    setTimeout(() => { if (lbl) lbl.textContent = "Import Bookmarks"; send("close-menu"); }, 900);
  });
  document.getElementById("chuzzBtn").addEventListener("click", async () => {
    send("close-menu");
    try {
      const r = await fetch(API + "/chuzz/open", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: currentUrl }),
      }).then((x) => x.json());
      if (!r || !r.ok) send("navigate", { url: "aither://engines" });
    } catch { send("navigate", { url: "aither://engines" }); }
  });
  document.getElementById("obscuraBtn").addEventListener("click", async () => {
    send("close-menu");
    try {
      const r = await fetch(API + "/obscura/call", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tool: "browser_navigate", args: { url: currentUrl || "https://www.openaw.org" } }),
      }).then((x) => x.json());
      if (!r || !r.ok) send("navigate", { url: "aither://engines" });
    } catch { send("navigate", { url: "aither://engines" }); }
  });
  document.getElementById("chromiumExtBtn").addEventListener("click", async () => {
    send("close-menu");
    try {
      await fetch(API + "/api/browser/launch-chromium-ext", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: currentUrl || "https://www.openaw.org" }),
      });
    } catch {}
  });
  document.getElementById("tmReload").addEventListener("click", () => { send("close-menu"); send("reload-tab", { id: targetTabId }); });
  document.getElementById("tmPin").addEventListener("click", () => { send("close-menu"); send("pin-tab", { id: targetTabId }); });
  document.getElementById("tmDup").addEventListener("click", () => { send("close-menu"); send("duplicate-tab", { id: targetTabId }); });
  document.getElementById("tmPopout").addEventListener("click", () => { send("close-menu"); send("popout-tab", { id: targetTabId }); });
  document.getElementById("tmCloseOthers").addEventListener("click", () => { send("close-menu"); send("close-other-tabs", { id: targetTabId }); });
  document.getElementById("tmClose").addEventListener("click", () => { send("close-menu"); send("close-tab", { id: targetTabId }); });

  document.getElementById("stageNewBtn").addEventListener("click", () => {
    send("stage-create", { name: stageNameIn.value.trim(), workspace: stageWsIn.value.trim() });
    send("close-menu");
  });
  document.getElementById("stageRenameBtn").addEventListener("click", () => {
    const nm = stageNameIn.value.trim();
    if (!nm) return;
    send("stage-rename", { stageId: activeStageId, name: nm });
    send("close-menu");
  });
  document.getElementById("stageAssignBtn").addEventListener("click", () => {
    send("stage-assign", { stageId: activeStageId, workspace: stageWsIn.value.trim() });
    send("close-menu");
  });
  stageDelBtn.addEventListener("click", () => {
    send("stage-delete", { stageId: activeStageId });
    send("close-menu");
  });

  tmSearchIn.addEventListener("input", renderTabManager);
  document.getElementById("tmNewBtn").addEventListener("click", () => { send("new-tab", { profile: "human", url: "aither://start" }); send("close-menu"); });
  document.getElementById("tmReopenBtn").addEventListener("click", () => { send("reopen-closed-tab"); send("close-menu"); });
  document.getElementById("tmCloseOthersBtn").addEventListener("click", () => { send("close-other-tabs", { id: cachedActiveTabId }); send("close-menu"); });
  document.getElementById("tmCloseAllBtn").addEventListener("click", () => { send("close-all-unpinned"); send("close-menu"); });

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") send("close-menu");
  });
})();
</script>
</body>
</html>"##;

/// Embedded bottom interactive `awsh` / command terminal drawer for AitherBrowser (`/browser-terminal`).
pub const AITHER_BROWSER_TERMINAL_HTML: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser Terminal</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden;
    background: #07080b; color: #e2e8f0;
    font: 12px/1.45 "JetBrains Mono", Consolas, monospace;
  }
  .term-root {
    width: 100%; height: 100%; display: flex; flex-direction: column;
    border-top: 1px solid #26324a; background: #07080b;
  }
  .term-bar {
    height: 28px; flex: none; display: flex; align-items: center; gap: 6px;
    padding: 0 8px; background: #0c0e13; border-bottom: 1px solid #1c2538;
    font-size: 11px; color: #94a3b8; user-select: none;
  }
  .term-title { color: #38bdf8; font-weight: 700; letter-spacing: 0.04em; }
  .term-bar .sp { flex: 1; }
  .tbtn {
    height: 20px; padding: 0 7px; border-radius: 5px; cursor: pointer;
    background: #141925; color: #cbd5e1; border: 1px solid #1e293b;
    font: 600 10.5px/1 Inter, "Segoe UI", sans-serif;
  }
  .tbtn:hover { border-color: #38bdf8; color: #ffffff; }
  #termOut {
    flex: 1; min-height: 0; overflow-y: auto; padding: 8px 10px;
    white-space: pre-wrap; word-break: break-word; font-size: 11.5px; color: #cbd5e1;
  }
  .line-cmd { color: #38bdf8; margin-top: 4px; }
  .line-err { color: #f87171; }
  .term-in-row {
    height: 32px; flex: none; display: flex; align-items: center; gap: 6px;
    padding: 0 10px; background: #0a0d14; border-top: 1px solid #1c2538;
  }
  .prompt { color: #38bdf8; font-weight: 700; }
  #termIn {
    flex: 1; height: 26px; background: transparent; border: none; outline: none;
    color: #f8fafc; font: 12px "JetBrains Mono", Consolas, monospace;
  }
</style>
</head>
<body>
<div class="term-root">
  <div class="term-bar">
    <span class="term-title">awsh · TERMINAL</span>
    <button class="tbtn" data-q="status">status</button>
    <button class="tbtn" data-q="health">health</button>
    <button class="tbtn" data-q="gpu">gpu</button>
    <button class="tbtn" data-q="mesh">mesh</button>
    <span class="sp"></span>
    <button class="tbtn" id="openWtBtn" title="Open full external terminal">Popout Terminal</button>
    <button class="tbtn" id="clearBtn">Clear</button>
    <button class="tbtn" id="closeBtn" title="Hide Terminal">✕</button>
  </div>
  <div id="termOut"></div>
  <div class="term-in-row">
    <span class="prompt">&gt;</span>
    <input id="termIn" type="text" placeholder="Run awsh / shell command (e.g. status, health, gpu, mesh, help)..." spellcheck="false" />
  </div>
</div>
<script>
(() => {
  const API = window.location.origin;
  const out = document.getElementById("termOut");
  const inp = document.getElementById("termIn");
  const hist = [];
  let hIdx = -1;

  document.addEventListener("contextmenu", (e) => {
    if (e.target && e.target.closest && e.target.closest("input, #termOut")) return;
    e.preventDefault();
  });

  function appendLine(text, cls) {
    const d = document.createElement("div");
    if (cls) d.className = cls;
    d.textContent = String(text || "");
    out.appendChild(d);
    out.scrollTop = out.scrollHeight;
  }

  async function runCmd(raw) {
    const cmd = String(raw || "").trim();
    if (!cmd) return;
    hist.unshift(cmd);
    if (hist.length > 50) hist.pop();
    hIdx = -1;
    appendLine("> " + cmd, "line-cmd");
    if (cmd === "clear") { out.textContent = ""; return; }
    try {
      const res = await fetch(API + "/api/mc/exec", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ cmd }),
      }).then((r) => r.json());
      const body = (res && (res.output || res.text || res.stdout || res.message))
        || JSON.stringify(res, null, 2);
      appendLine(body, res && res.ok === false ? "line-err" : "");
    } catch (e) {
      appendLine("exec error: " + String(e), "line-err");
    }
  }

  appendLine("AitherOS Bottom Terminal ready — type a command or click Popout Terminal for an external shell.", "");
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      const v = inp.value;
      inp.value = "";
      runCmd(v);
    } else if (e.key === "ArrowUp" && hist.length) {
      e.preventDefault();
      hIdx = Math.min(hist.length - 1, hIdx + 1);
      inp.value = hist[hIdx];
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      hIdx = Math.max(-1, hIdx - 1);
      inp.value = hIdx >= 0 ? hist[hIdx] : "";
    }
  });
  document.querySelectorAll("[data-q]").forEach((b) => b.addEventListener("click", () => runCmd(b.dataset.q)));
  document.getElementById("clearBtn").addEventListener("click", () => { out.textContent = ""; });
  document.getElementById("openWtBtn").addEventListener("click", () => {
    fetch(API + "/terminal/open", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: "awsh" }),
    }).catch(() => {});
  });
  document.getElementById("closeBtn").addEventListener("click", () => {
    if (window.ipc && window.ipc.postMessage) {
      window.ipc.postMessage(JSON.stringify({ type: "browser:ctl", action: "toggle-terminal" }));
    }
  });
})();
</script>
</body>
</html>"##;

/// Collapsible & resizable `awnix0`-parity AitherBrowser Destination Rail (`/browser-rail`).
pub const AITHER_BROWSER_RAIL_HTML: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser Destination Rail</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden;
    background: #0a0d14; color: #e2e8f0;
    font: 12px/1.35 "Inter", "Segoe UI", system-ui, sans-serif;
    user-select: none;
  }
  .rail-root {
    width: 100%; height: 100%; display: flex; flex-direction: column; position: relative;
    border-right: 1px solid #26324a; background: #0a0d14;
  }
  .rail-hdr {
    height: 38px; flex: 0 0 38px; display: flex; align-items: center; gap: 5px;
    padding: 0 8px; border-bottom: 1px solid #1c2538; background: #0c0e13;
  }
  .rail-brand {
    flex: 1; min-width: 0; display: inline-flex; align-items: center; gap: 6px;
    font: 700 11.5px/1 "JetBrains Mono", Consolas, monospace; color: #38bdf8; letter-spacing: 0.04em;
    overflow: hidden; white-space: nowrap;
  }
  .rail-ctl {
    width: 24px; height: 24px; border-radius: 6px; border: 1px solid #1c2538;
    background: #141925; color: #94a3b8; cursor: pointer; font-size: 11px; flex: none;
  }
  .rail-ctl:hover { border-color: #38bdf8; color: #fff; }
  .rail-scroll {
    flex: 1 1 auto; overflow-y: auto; overflow-x: hidden;
    padding: 6px 6px 8px; display: flex; flex-direction: column; gap: 8px;
  }
  .rail-scroll::-webkit-scrollbar { width: 4px; }
  .rail-scroll::-webkit-scrollbar-thumb { background: #1c2538; border-radius: 99px; }
  .sec-hdr {
    width: 100%; display: flex; align-items: center; justify-content: space-between;
    padding: 2px 6px; border: none; background: transparent; cursor: pointer;
    font: 700 9.5px/1.2 "JetBrains Mono", Consolas, monospace;
    letter-spacing: 0.08em; text-transform: uppercase; color: #64748b;
  }
  .sec-hdr:hover { color: #cbd5e1; }
  .sec-list { display: flex; flex-direction: column; gap: 2px; margin-top: 2px; }
  .sec-wrap.folded .sec-list { display: none; }
  .r-item {
    width: 100%; height: 28px; display: flex; align-items: center; gap: 8px;
    padding: 0 7px; border-radius: 7px; border: 1px solid transparent;
    background: transparent; color: #cbd5e1; font-size: 12px; text-align: left; cursor: pointer;
  }
  .r-item:hover { background: #131926; border-color: rgba(56,189,248,0.28); color: #fff; }
  .r-item.active { background: rgba(56,189,248,0.12); border-color: rgba(56,189,248,0.45); color: #fff; }
  .r-ic {
    width: 20px; height: 20px; border-radius: 5px; flex: 0 0 20px;
    display: grid; place-items: center; font: 700 10px/1 "JetBrains Mono", Consolas, monospace;
    background: #141b29; color: #38bdf8; border: 1px solid #1e293b;
  }
  .r-dot { width: 7px; height: 7px; border-radius: 50%; flex: 0 0 7px; background: #38bdf8; }
  .r-dot.agent { background: #fbbf24; }
  .r-dot.private { background: #c084fc; }
  .r-txt { flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .r-x {
    width: 18px; height: 18px; border-radius: 4px; border: none; background: transparent;
    color: #64748b; font-size: 11px; cursor: pointer; flex: 0 0 18px;
  }
  .r-x:hover { background: rgba(244,63,94,0.2); color: #fda4af; }
  .more-btn {
    width: 100%; height: 26px; display: flex; align-items: center; gap: 8px;
    padding: 0 7px; border-radius: 7px; border: 1px dashed #1e293b; background: transparent;
    color: #94a3b8; font-size: 11px; cursor: pointer;
  }
  .more-btn:hover { border-color: #38bdf8; color: #fff; }
  .rail-layers {
    flex: 0 0 auto; padding: 7px; border-top: 1px solid #1c2538; background: #0c0e13;
    display: grid; grid-template-columns: 1fr 1fr; gap: 4px;
  }
  .l-btn {
    height: 34px; border-radius: 7px; border: 1px solid #1c2538; background: #131926;
    color: #cbd5e1; padding: 0 7px; cursor: pointer; text-align: left;
    display: flex; flex-direction: column; justify-content: center; gap: 1px;
  }
  .l-btn b { font-size: 11px; font-weight: 700; color: #f1f5f9; line-height: 1.1; }
  .l-btn span { font-size: 9.5px; color: #64748b; line-height: 1.1; }
  .l-btn:hover { border-color: #38bdf8; }
  .l-btn.on { border-color: #38bdf8; background: rgba(56,189,248,0.12); }
  .l-btn.on b, .l-btn.on span { color: #38bdf8; }
  .width-row {
    grid-column: 1 / -1; display: flex; align-items: center; justify-content: space-between;
    padding-top: 2px; gap: 4px;
  }
  .w-btn {
    flex: 1; height: 22px; border-radius: 5px; border: 1px solid #1c2538; background: #0f1420;
    color: #94a3b8; font: 600 10px/1 "JetBrains Mono", Consolas, monospace; cursor: pointer;
  }
  .w-btn:hover { border-color: #38bdf8; color: #fff; }
  body.collapsed .rail-hdr { flex-direction: column; height: auto; padding: 6px 0; gap: 4px; }
  body.collapsed .rail-brand span.btxt,
  body.collapsed .sec-hdr,
  body.collapsed .r-txt,
  body.collapsed .r-x,
  body.collapsed .l-btn span,
  body.collapsed .width-row { display: none; }
  body.collapsed .r-item { justify-content: center; padding: 0; }
  body.collapsed .rail-layers { grid-template-columns: 1fr; padding: 5px 4px; }
  body.collapsed .l-btn { align-items: center; height: 26px; padding: 0; }
</style>
</head>
<body>
<div class="rail-root">
  <div class="rail-hdr">
    <span class="rail-brand"><span>◈</span><span class="btxt">AITHER</span></span>
    <button class="rail-ctl" id="collapseIconBtn" title="Collapse to icon strip (56px)">«</button>
    <button class="rail-ctl" id="closeRailBtn" title="Hide Rail (Ctrl+B)">✕</button>
  </div>
  <div class="rail-scroll">
    <div class="sec-wrap" data-sec="today">
      <button class="sec-hdr" type="button"><span>Today</span><span>▾</span></button>
      <div class="sec-list">
        <button class="r-item" data-url="aither://start" title="Obsidian Start"><span class="r-ic">◈</span><span class="r-txt">Start Page</span></button>
        <button class="r-item" data-url="http://127.0.0.1:9446" title="Mission Control"><span class="r-ic">MC</span><span class="r-txt">Mission Control</span></button>
        <button class="r-item" data-url="https://app.aitherium.com/one" title="AitherOne"><span class="r-ic">1</span><span class="r-txt">AitherOne</span></button>
      </div>
    </div>
    <div class="sec-wrap" data-sec="agents">
      <button class="sec-hdr" type="button"><span>AGY Agents (14)</span><span>▾</span></button>
      <div class="sec-list">
        <button class="r-item" data-url="https://www.openaw.org" title="openAW — Open Agentic Web"><span class="r-ic">AW</span><span class="r-txt">openAW</span></button>
        <button class="r-item" data-url="https://aitherium.com/agents" title="AGY Hub — All 14 Canonical Agent Workbenches"><span class="r-ic">AG</span><span class="r-txt">AGY Hub</span></button>
        <button class="r-item" data-agent="aither" data-url="https://aitherium.com/agy" title="Aither — HomeOS Prime &amp; Living OS Shell"><span class="r-ic">AI</span><span class="r-txt">Aither</span></button>
        <button class="r-item" data-agent="atlas" data-url="https://aitherium.com/atlas" title="Atlas — Platform Brain &amp; Executive Orchestrator"><span class="r-ic">AT</span><span class="r-txt">Atlas</span></button>
        <button class="r-item" data-agent="themis" data-url="https://aitherium.com/themis" title="Themis — Governance, Legal &amp; Decision Cards"><span class="r-ic">TH</span><span class="r-txt">Themis</span></button>
        <button class="r-item" data-agent="lyra" data-url="https://aitherium.com/lyra" title="Lyra — Research &amp; Knowledge Synthesis Lead"><span class="r-ic">LY</span><span class="r-txt">Lyra</span></button>
        <button class="r-item" data-agent="vera" data-url="https://aitherium.com/vera" title="Vera — Technical Documentation &amp; Release Writer"><span class="r-ic">VR</span><span class="r-txt">Vera</span></button>
        <button class="r-item" data-agent="iris" data-url="https://eusyra.com" title="Eusyra (Iris) — Visual Artisan &amp; Creative Director"><span class="r-ic">EU</span><span class="r-txt">Eusyra (Iris)</span></button>
        <button class="r-item" data-agent="hera" data-url="https://aitherium.com/hera" title="Hera — Chief Marketing Officer &amp; Newsroom Wire"><span class="r-ic">HR</span><span class="r-txt">Hera</span></button>
        <button class="r-item" data-agent="saga" data-url="https://aitherium.com/saga" title="Saga — Storytelling, Narrative &amp; World Director"><span class="r-ic">SG</span><span class="r-txt">Saga</span></button>
        <button class="r-item" data-agent="plutus" data-url="https://aitherium.com/plutus" title="Plutus — Chief Finance Officer &amp; Financial Governance"><span class="r-ic">PL</span><span class="r-txt">Plutus</span></button>
        <button class="r-item" data-agent="prospero" data-url="https://aitherium.com/prospero" title="Prospero — VP Sales &amp; Revenue Pipeline"><span class="r-ic">PR</span><span class="r-txt">Prospero</span></button>
        <button class="r-item" data-agent="demiurge" data-url="https://aitherium.com/demiurge" title="Demiurge — Code Architect &amp; Software Craftsman"><span class="r-ic">DM</span><span class="r-txt">Demiurge</span></button>
        <button class="r-item" data-agent="hydra" data-url="https://aitherium.com/hydra" title="Hydra — QA &amp; Code Review Guardian"><span class="r-ic">HY</span><span class="r-txt">Hydra</span></button>
        <button class="r-item" data-agent="athena" data-url="https://aitherium.com/microsec" title="Athena — Security &amp; Compliance Oracle (MicroSec SOC)"><span class="r-ic">AN</span><span class="r-txt">Athena</span></button>
        <button class="r-item" data-agent="prometheus" data-url="https://aitherium.com/prometheus" title="Prometheus — Infrastructure &amp; DevOps Titan"><span class="r-ic">PM</span><span class="r-txt">Prometheus</span></button>
      </div>
    </div>
    <div class="sec-wrap" data-sec="talk">
      <button class="sec-hdr" type="button"><span>Talk</span><span>▾</span></button>
      <div class="sec-list">
        <button class="r-item" data-url="https://www.openaw.org" title="openAW"><span class="r-ic">AW</span><span class="r-txt">openAW</span></button>
        <button class="r-item" data-url="https://127.0.0.1:8205" title="AitherMail"><span class="r-ic">✉</span><span class="r-txt">AitherMail</span></button>
        <button class="r-item" data-url="https://app.aitherium.com/relay" title="Relay"><span class="r-ic">#</span><span class="r-txt">Relay</span></button>
      </div>
    </div>
    <div class="sec-wrap" data-sec="work">
      <button class="sec-hdr" type="button"><span>Work</span><span>▾</span></button>
      <div class="sec-list">
        <button class="r-item" data-url="https://app.aitherium.com/workspace/business" title="BusinessPilot"><span class="r-ic">BP</span><span class="r-txt">BusinessPilot</span></button>
        <button class="r-item" data-url="http://127.0.0.1:9445" title="Files / Strata"><span class="r-ic">FS</span><span class="r-txt">Files / Strata</span></button>
        <button class="r-item" data-url="aither://pins" title="Pins &amp; Boards"><span class="r-ic">PB</span><span class="r-txt">Pins &amp; Boards</span></button>
      </div>
    </div>
    <div class="sec-wrap" data-sec="create">
      <button class="sec-hdr" type="button"><span>Create</span><span>▾</span></button>
      <div class="sec-list">
        <button class="r-item" data-url="https://app.aitherium.com/studio?mode=media" title="Aither Studio"><span class="r-ic">ST</span><span class="r-txt">Aither Studio</span></button>
        <button class="r-item" data-url="http://127.0.0.1:4195" title="Eusyra Sound"><span class="r-ic">♪</span><span class="r-txt">Eusyra Sound</span></button>
      </div>
    </div>
    <div class="sec-wrap" data-sec="know">
      <button class="sec-hdr" type="button"><span>Know</span><span>▾</span></button>
      <div class="sec-list">
        <button class="r-item" data-url="aither://bookmarks" title="Bookmarks"><span class="r-ic">★</span><span class="r-txt">Bookmarks</span></button>
        <button class="r-item" data-url="aither://history" title="History"><span class="r-ic">◷</span><span class="r-txt">History</span></button>
        <button class="r-item" data-url="aither://downloads" title="Downloads"><span class="r-ic">↓</span><span class="r-txt">Downloads</span></button>
      </div>
    </div>
    <button class="more-btn" id="moreDestBtn" type="button"><span class="r-ic">⋯</span><span class="r-txt" id="moreDestTxt">More destinations</span></button>
    <div class="sec-wrap folded" id="platformWrap" data-sec="platform">
      <button class="sec-hdr" type="button"><span>Platform</span><span>▾</span></button>
      <div class="sec-list">
        <button class="r-item" data-url="aither://passwords" title="Passwords"><span class="r-ic">⚷</span><span class="r-txt">Passwords</span></button>
        <button class="r-item" data-url="aither://extensions" title="Extensions"><span class="r-ic">❖</span><span class="r-txt">Extensions</span></button>
        <button class="r-item" data-url="aither://engines" title="Chuzz &amp; Obscura"><span class="r-ic">⚡</span><span class="r-txt">Chuzz &amp; Obscura</span></button>
        <button class="r-item" data-url="http://127.0.0.1:3002/" title="Grafana"><span class="r-ic">GR</span><span class="r-txt">Grafana</span></button>
      </div>
    </div>
    <div class="sec-wrap" data-sec="tabs">
      <button class="sec-hdr" type="button"><span>Open Tabs</span><span id="railTabCount">1</span></button>
      <div class="sec-list" id="railTabs"></div>
    </div>
  </div>
  <div class="rail-layers">
    <button class="l-btn" id="rTerm"><b>awsh</b><span>Terminal</span></button>
    <button class="l-btn" id="rSplit"><b>Split</b><span>Dual Pane</span></button>
    <button class="l-btn" id="rDock"><b>Dock</b><span>Desktop Rails</span></button>
    <button class="l-btn" id="rSidecar"><b>awcopilot</b><span>Sidecar</span></button>
    <div class="width-row">
      <button class="w-btn" id="wNarrow" title="Narrower rail">− Width</button>
      <button class="w-btn" id="wWide" title="Wider rail">+ Width</button>
    </div>
  </div>
</div>
<script>
(() => {
  const railTabs = document.getElementById("railTabs");
  const railTabCount = document.getElementById("railTabCount");
  const collapseIconBtn = document.getElementById("collapseIconBtn");
  const moreDestBtn = document.getElementById("moreDestBtn");
  const moreDestTxt = document.getElementById("moreDestTxt");
  const platformWrap = document.getElementById("platformWrap");
  const rSplit = document.getElementById("rSplit");
  const rTerm = document.getElementById("rTerm");
  const rDock = document.getElementById("rDock");
  const rSidecar = document.getElementById("rSidecar");
  let railCollapsed = false;

  document.addEventListener("contextmenu", (e) => e.preventDefault());
  function send(act, extra) {
    if (window.ipc && window.ipc.postMessage) {
      window.ipc.postMessage(JSON.stringify(Object.assign({ type: "browser:ctl", action: act }, extra || {})));
    }
  }
  document.querySelectorAll(".sec-hdr").forEach((h) => {
    h.addEventListener("click", () => {
      const wrap = h.closest(".sec-wrap");
      if (wrap) wrap.classList.toggle("folded");
    });
  });
  moreDestBtn.addEventListener("click", () => {
    const folded = platformWrap.classList.toggle("folded");
    moreDestTxt.textContent = folded ? "More destinations" : "Less destinations";
  });
  document.querySelectorAll("[data-url]").forEach((b) => {
    b.addEventListener("click", () => send("navigate", { url: b.dataset.url }));
  });
  collapseIconBtn.addEventListener("click", () => send("toggle-rail-collapsed"));
  document.getElementById("closeRailBtn").addEventListener("click", () => send("toggle-rail"));
  document.getElementById("wNarrow").addEventListener("click", () => send("resize-rail", { delta: -28 }));
  document.getElementById("wWide").addEventListener("click", () => send("resize-rail", { delta: 28 }));
  rSplit.addEventListener("click", () => send("toggle-split"));
  rTerm.addEventListener("click", () => send("toggle-terminal"));
  rDock.addEventListener("click", () => send("dock-rails"));
  rSidecar.addEventListener("click", () => send("toggle-sidecar"));

  window.__setBrowserRailState = (st) => {
    if (!st || !Array.isArray(st.tabs)) return;
    railCollapsed = Boolean(st.railCollapsed);
    document.body.classList.toggle("collapsed", railCollapsed);
    collapseIconBtn.textContent = railCollapsed ? "»" : "«";
    collapseIconBtn.title = railCollapsed ? "Expand rail (248px)" : "Collapse to icon strip (56px)";
    rSplit.classList.toggle("on", Boolean(st.splitOpen));
    rTerm.classList.toggle("on", Boolean(st.terminalOpen));
    rDock.classList.toggle("on", Boolean(st.railsDocked));
    rSidecar.classList.toggle("on", Boolean(st.sidecarOpen));
    railTabCount.textContent = String(st.tabs.length);
    railTabs.textContent = "";
    for (const t of st.tabs) {
      const row = document.createElement("div");
      row.className = "r-item" + (t.id === st.activeTabId ? " active" : "");
      row.title = String(t.title || t.url || "Tab");
      const dot = document.createElement("span");
      const p = String(t.profile || "human").toLowerCase();
      dot.className = "r-dot" + (p === "agent" ? " agent" : (p === "private" ? " private" : ""));
      const txt = document.createElement("span");
      txt.className = "r-txt";
      txt.textContent = (t.pinned ? "● " : "") + String(t.title || t.url || "Tab");
      row.append(dot, txt);
      if (!t.pinned) {
        const x = document.createElement("button");
        x.className = "r-x";
        x.textContent = "×";
        x.addEventListener("click", (ev) => { ev.stopPropagation(); send("close-tab", { id: t.id }); });
        row.appendChild(x);
      }
      row.addEventListener("click", () => send("switch-tab", { id: t.id }));
      railTabs.appendChild(row);
    }
  };
})();
</script>
</body>
</html>"##;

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
        assert!(html.contains("#38bdf8"));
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
        let menu = AITHER_BROWSER_MENU_HTML;

        // Frameless browser chrome controls + tab/address/window buttons
        for needle in [
            "AitherBrowser",
            "newHumanTab",
            "newAgentTab",
            "newPrivateTab",
            "+ Private",
            "profile: \"private\"",
            "backBtn",
            "fwdBtn",
            "relBtn",
            "urlIn",
            "starBtn",
            "findWrap",
            "sidecarBtn",
            "awcopilot",
            "termBtn",
            "dockRailsBtn",
            "splitBtn",
            "Split",
            "toggle-split",
            "shieldBtn",
            "shieldCount",
            "/api/browser/adblock",
            "menuBtn",
            "toggle-menu",
            "open-tab-menu",
            "winDragSpacer",
            "winMinBtn",
            "winMaxBtn",
            "winCloseBtn",
            "contextmenu",
            "omnibox",
            "chrome-root",
            "browser:chrome-height",
            "__handleBrowserShortcut",
            "/api/debug/webview-metrics",
            "next-tab",
            "prev-tab",
        ] {
            assert!(html.contains(needle), "missing browser chrome control: {needle}");
        }

        // Dedicated floating overflow + tab context menu controls (zero chrome resize / zero flash)
        for needle in [
            "aither://start",
            "aither://bookmarks",
            "aither://history",
            "aither://downloads",
            "aither://passwords",
            "aither://extensions",
            "aither://engines",
            "zoomOutBtn",
            "zoomResetBtn",
            "zoomInBtn",
            "zoom-reset",
            "importBtn",
            "Import Bookmarks",
            "/browser/import-chromium",
            "popoutBtn",
            "Popout Tab",
            "popout-tab",
            "chuzzBtn",
            "obscuraBtn",
            "tmReload",
            "tmDup",
            "tmPopout",
            "tmClose",
            "__setBrowserMenuMode",
        ] {
            assert!(menu.contains(needle), "missing browser menu control: {needle}");
        }

        // Security: no unescaped innerHTML or document.write
        assert!(!html.contains("innerHTML"), "chrome v2 must never use innerHTML");
        assert!(!html.contains("document.write"), "chrome v2 must never use document.write");
        assert!(!menu.contains("innerHTML"), "browser menu must never use innerHTML");
        assert!(!menu.contains("document.write"), "browser menu must never use document.write");
        assert!(AITHER_BROWSER_TERMINAL_HTML.contains("/api/mc/exec"));
        assert!(!AITHER_BROWSER_TERMINAL_HTML.contains("innerHTML"));
        assert!(!AITHER_BROWSER_TERMINAL_HTML.contains("document.write"));

        // Adblock init script checks
        assert!(ADBLOCK_INIT_SCRIPT.contains("window.fetch"));
        assert!(ADBLOCK_INIT_SCRIPT.contains("XMLHttpRequest"));
        assert!(ADBLOCK_INIT_SCRIPT.contains("pageAllowlisted"));
        assert!(ADBLOCK_INIT_SCRIPT.contains("applyCosmetic"));

        // awnix0-parity browser chrome, menu, stages, tabmanager & destination rail checks
        for needle in [
            "stageBtn",
            "tabsAllBtn",
            "tabsScrollLeft",
            "tabsScrollRight",
            "agentLoginBtn",
            "zoomBadge",
            "agentBanner",
            "urlSugg",
            "/api/browser/suggest",
            "/api/browser/agent-signin",
            "reorder-tab",
            "toggle-stages",
            "toggle-tab-manager",
        ] {
            assert!(html.contains(needle), "missing awnix0 chrome control: {needle}");
        }
        for needle in [
            "stagesMenu",
            "tabManagerMenu",
            "tmPin",
            "tmCloseOthers",
            "chromiumExtBtn",
            "stageNewBtn",
            "tmSearchIn",
            "data-dens",
        ] {
            assert!(menu.contains(needle), "missing awnix0 menu/popup control: {needle}");
        }
        let rail = AITHER_BROWSER_RAIL_HTML;
        for needle in [
            "collapseIconBtn",
            "toggle-rail-collapsed",
            "resize-rail",
            "More destinations",
            "Mission Control",
            "BusinessPilot",
            "Aither Studio",
            "railTabs",
        ] {
            assert!(rail.contains(needle), "missing awnix0 rail control: {needle}");
        }
        assert!(!rail.contains("innerHTML"));
        assert!(!rail.contains("document.write"));
    }

    #[test]
    fn awnix0_layout_stages_signin_and_suggest_roundtrip() {
        let dir = temp_test_dir("awnix0_parity");
        let layout_path = dir.join("browser-layout.json");
        let mut cfg = load_browser_layout_at(&layout_path);
        assert!(cfg.rail_open);
        assert_eq!(cfg.rail_width, 248);
        assert_eq!(cfg.ui_density, "cozy");

        assert!(toggle_agent_signin_site_in(&mut cfg, "https://github.com/Aitherium", None));
        assert_eq!(cfg.agent_cookie_sites, vec!["github.com".to_string()]);
        assert!(!toggle_agent_signin_site_in(&mut cfg, "http://127.0.0.1:47931/", Some(true)));
        cfg.rail_width = 999;
        cfg.ui_density = "compact".to_string();
        save_browser_layout_at(&layout_path, &cfg);

        let reloaded = load_browser_layout_at(&layout_path);
        assert_eq!(reloaded.rail_width, 420);
        assert_eq!(reloaded.ui_density, "compact");
        assert_eq!(reloaded.agent_cookie_sites, vec!["github.com".to_string()]);

        let stages_path = dir.join("browser-stages.json");
        let mut st = load_stages_at(&stages_path);
        assert_eq!(st.stages.len(), 1);
        let created = create_stage_in(&mut st, "Aitherium Ops", "aitherium");
        assert_eq!(created.name, "Aitherium Ops");
        assert_eq!(created.workspace, "aitherium");
        save_stages_at(&stages_path, &st);

        let st2 = load_stages_at(&stages_path);
        assert_eq!(st2.stages.len(), 2);
        assert_eq!(st2.active_id, created.id);
        let summary = stages_summary_json(&st2);
        assert_eq!(summary["activeName"], "Aitherium Ops");
        assert_eq!(summary["workspace"], "aitherium");

        let sugg = suggest_urls("aither://");
        assert!(!sugg.is_empty());

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn self_chrome_app_url_matches_openaw_eusyra_and_all_17_agy_routes() {
        // openAW (root, www, subdomains, deep paths)
        assert!(is_openaw_url(OPENAW_HOME_URL));
        for u in [
            "https://openaw.org",
            OPENAW_HOME_URL,
            "https://www.openaw.org/workforce?agent=atlas",
            "https://app.openaw.org/home",
            "HTTP://OPENAW.ORG/chat",
        ] {
            assert!(is_openaw_url(u), "expected openAW URL: {u}");
            assert!(is_self_chrome_app_url(u), "expected self-chrome URL: {u}");
        }

        // Eusyra (Iris folded cleanly into eusyra.com)
        for u in [
            "https://eusyra.com",
            "https://eusyra.com/",
            "https://studio.eusyra.com/canvas",
        ] {
            assert!(!is_openaw_url(u), "eusyra must not be classified as openaw: {u}");
            assert!(is_self_chrome_app_url(u), "expected self-chrome URL: {u}");
        }

        // All 17 canonical aitherium.com AGY routes (exact + nested paths + www)
        assert_eq!(AGY_SELF_CHROME_PATHS.len(), 17);
        for route in AGY_SELF_CHROME_PATHS {
            let exact = format!("https://aitherium.com{route}");
            let trailing = format!("https://www.aitherium.com{route}/");
            let nested = format!("https://aitherium.com{route}/session/42?tab=live");
            for u in [&exact, &trailing, &nested] {
                assert!(!is_openaw_url(u), "aitherium route is not openaw: {u}");
                assert!(is_self_chrome_app_url(u), "expected AGY self-chrome route: {u}");
            }
        }

        // External sites, non-AGY paths, prefix collisions & non-HTTP schemes must NOT match
        for u in [
            "",
            "aither://start",
            "aither://bookmarks",
            "javascript:alert(1)",
            "https://github.com/Aitherium/aitheros-ui",
            "http://127.0.0.1:9446/agents",
            "https://app.aitherium.com/one",
            "https://aitherium.com/",
            "https://aitherium.com/blog",
            "https://aitherium.com/atlasx",
            "https://notopenaw.org/",
            "https://openaw.org.evil.example/",
            "https://noteusyra.com/",
        ] {
            assert!(!is_openaw_url(u), "false positive openaw URL: {u}");
            assert!(!is_self_chrome_app_url(u), "false positive self-chrome URL: {u}");
        }
    }

    #[test]
    fn smart_pane_posture_auto_collapses_rail_and_hides_openaw_sidecar_with_override() {
        // 1. openAW tab: auto-collapses left rail AND auto-hides right awcopilot sidecar (max-3-pane, zero duplicate chat!)
        let openaw = resolve_smart_pane_posture(
            "https://www.openaw.org/",
            true,
            true,
            SmartPaneOverride::Auto,
            SmartPaneOverride::Auto,
        );
        assert!(openaw.self_chrome_app && openaw.is_openaw);
        assert!(!openaw.rail_open && openaw.rail_auto_collapsed);
        assert!(!openaw.sidecar_open && openaw.sidecar_auto_hidden);

        // 2. Explicit user override opens rail or sidecar even on openAW
        let openaw_override = resolve_smart_pane_posture(
            "https://www.openaw.org/workforce",
            true,
            false,
            SmartPaneOverride::Open,
            SmartPaneOverride::Open,
        );
        assert!(openaw_override.rail_open && !openaw_override.rail_auto_collapsed);
        assert!(openaw_override.sidecar_open && !openaw_override.sidecar_auto_hidden);

        // 3. Canonical AGY workbench (e.g. Atlas, Eusyra): auto-collapses left rail (zero double sidebars), respects sidecar pref
        let atlas = resolve_smart_pane_posture(
            "https://aitherium.com/atlas",
            true,
            false,
            SmartPaneOverride::Auto,
            SmartPaneOverride::Auto,
        );
        assert!(atlas.self_chrome_app && !atlas.is_openaw);
        assert!(!atlas.rail_open && atlas.rail_auto_collapsed);
        assert!(!atlas.sidecar_open && !atlas.sidecar_auto_hidden);

        let eusyra = resolve_smart_pane_posture(
            "https://eusyra.com",
            true,
            true,
            SmartPaneOverride::Auto,
            SmartPaneOverride::Auto,
        );
        assert!(eusyra.self_chrome_app && !eusyra.is_openaw);
        assert!(!eusyra.rail_open && eusyra.rail_auto_collapsed);
        assert!(eusyra.sidecar_open && !eusyra.sidecar_auto_hidden);

        // 4. External web tab (e.g. GitHub): preserves saved rail & sidecar preferences, respects explicit Closed override
        let ext = resolve_smart_pane_posture(
            "https://github.com/Aitherium",
            true,
            true,
            SmartPaneOverride::Auto,
            SmartPaneOverride::Auto,
        );
        assert!(!ext.self_chrome_app && !ext.is_openaw);
        assert!(ext.rail_open && !ext.rail_auto_collapsed);
        assert!(ext.sidecar_open && !ext.sidecar_auto_hidden);

        let ext_closed = resolve_smart_pane_posture(
            "https://github.com/Aitherium",
            true,
            true,
            SmartPaneOverride::Closed,
            SmartPaneOverride::Closed,
        );
        assert!(!ext_closed.rail_open && !ext_closed.rail_auto_collapsed);
        assert!(!ext_closed.sidecar_open && !ext_closed.sidecar_auto_hidden);
    }

    #[test]
    fn canonical_14_agy_workbenches_roster_and_rail_parity() {
        assert_eq!(AGY_WORKBENCH_ROSTER.len(), 14, "must expose exactly 14 canonical AGY workbenches");
        let expected_ids = [
            "aither",
            "atlas",
            "themis",
            "lyra",
            "vera",
            "iris",
            "hera",
            "saga",
            "plutus",
            "prospero",
            "demiurge",
            "hydra",
            "athena",
            "prometheus",
        ];
        let got_ids: Vec<&str> = AGY_WORKBENCH_ROSTER.iter().map(|a| a.id).collect();
        assert_eq!(got_ids, expected_ids);

        // Iris is folded into `Eusyra (Iris)` -> `https://eusyra.com` (zero duplicate standalone Iris route)
        let iris_entry = AGY_WORKBENCH_ROSTER.iter().find(|a| a.id == "iris").unwrap();
        assert_eq!(iris_entry.name, "Eusyra (Iris)");
        assert_eq!(iris_entry.url, "https://eusyra.com");
        assert!(
            !AGY_WORKBENCH_ROSTER.iter().any(|a| a.url.contains("/iris")),
            "standalone /iris workbench route must be retired"
        );

        // Every roster entry & hub link must classify as a self-chrome app URL and appear in AITHER_BROWSER_RAIL_HTML
        let rail = AITHER_BROWSER_RAIL_HTML;
        assert!(rail.contains("https://www.openaw.org"));
        assert!(rail.contains("https://aitherium.com/agents"));
        assert!(rail.contains("AGY Hub"));
        assert!(rail.contains("Eusyra (Iris)"));
        assert!(!rail.contains("https://aitherium.com/iris"));
        for agent in AGY_WORKBENCH_ROSTER {
            assert!(
                is_self_chrome_app_url(agent.url),
                "workbench {} ({}) must trigger rail auto-collapse",
                agent.name,
                agent.url
            );
            assert!(
                rail.contains(agent.url) && rail.contains(agent.name),
                "rail HTML missing workbench {} ({})",
                agent.name,
                agent.url
            );
        }

        // Terminal HTML has zero Windows-only labels on Linux
        assert!(!AITHER_BROWSER_TERMINAL_HTML.contains("Windows Terminal"));
        assert!(!AITHER_BROWSER_TERMINAL_HTML.contains("Popout wt"));
    }

    #[test]
    fn linux_logical_dip_browser_pane_layout_fills_edge_to_edge_without_overlap() {
        // 1. Full tiled Hyprland window (1894x1142 logical DIPs), rail closed -> full 1894x1050 content below 92px chrome
        let full = compute_browser_pane_rects(BrowserPaneLayoutInput {
            win_w: 1894,
            win_h: 1142,
            min_win_w: 320,
            scale: 1.0,
            chrome_h: 92,
            min_chrome_h: 92,
            rail_open: false,
            rail_dip: 0.0,
            sidecar_open: false,
            sidecar_width_dip: 380,
            terminal_open: false,
            terminal_height_dip: 220,
            split_open: false,
        });
        assert_eq!(full.chrome, BrowserLayoutRect { x: 0, y: 0, w: 1894, h: 92 });
        assert_eq!(full.rail, None);
        assert_eq!(full.sidecar, None);
        assert_eq!(full.terminal, None);
        assert_eq!(full.active_tab, BrowserLayoutRect { x: 0, y: 92, w: 1894, h: 1050 });
        assert_eq!(full.split_tab, None);

        // 2. Rail toggled open (240 DIP) -> rail occupies [0..240), tab shifts cleanly to x=240 with w=1654 (ZERO overlap!)
        let with_rail = compute_browser_pane_rects(BrowserPaneLayoutInput {
            win_w: 1894,
            win_h: 1142,
            min_win_w: 320,
            scale: 1.0,
            chrome_h: 92,
            min_chrome_h: 92,
            rail_open: true,
            rail_dip: 240.0,
            sidecar_open: false,
            sidecar_width_dip: 380,
            terminal_open: false,
            terminal_height_dip: 220,
            split_open: false,
        });
        assert_eq!(with_rail.rail, Some(BrowserLayoutRect { x: 0, y: 92, w: 240, h: 1050 }));
        assert_eq!(with_rail.active_tab, BrowserLayoutRect { x: 240, y: 92, w: 1654, h: 1050 });
        assert_eq!(with_rail.rail.unwrap().w + with_rail.active_tab.w, 1894);

        // 3. Rail + Sidecar + Terminal + Split all open -> exact partition with zero overlap
        let all_open = compute_browser_pane_rects(BrowserPaneLayoutInput {
            win_w: 1894,
            win_h: 1142,
            min_win_w: 320,
            scale: 1.0,
            chrome_h: 92,
            min_chrome_h: 92,
            rail_open: true,
            rail_dip: 240.0,
            sidecar_open: true,
            sidecar_width_dip: 380,
            terminal_open: true,
            terminal_height_dip: 220,
            split_open: true,
        });
        assert_eq!(all_open.rail, Some(BrowserLayoutRect { x: 0, y: 92, w: 240, h: 1050 }));
        assert_eq!(all_open.sidecar, Some(BrowserLayoutRect { x: 1514, y: 92, w: 380, h: 1050 }));
        assert_eq!(all_open.terminal, Some(BrowserLayoutRect { x: 240, y: 922, w: 1274, h: 220 }));
        assert_eq!(all_open.active_tab, BrowserLayoutRect { x: 240, y: 92, w: 637, h: 830 });
        assert_eq!(all_open.split_tab, Some(BrowserLayoutRect { x: 877, y: 92, w: 637, h: 830 }));
        assert_eq!(
            all_open.rail.unwrap().w
                + all_open.active_tab.w
                + all_open.split_tab.unwrap().w
                + all_open.sidecar.unwrap().w,
            1894
        );
        assert_eq!(all_open.chrome.h + all_open.active_tab.h + all_open.terminal.unwrap().h, 1142);

        // 4. Shrinking Hyprland window 1894 -> 940 (side-by-side split tile) recomputes all panes cleanly
        let shrunk = compute_browser_pane_rects(BrowserPaneLayoutInput {
            win_w: 940,
            win_h: 1142,
            min_win_w: 320,
            scale: 1.0,
            chrome_h: 92,
            min_chrome_h: 92,
            rail_open: true,
            rail_dip: 240.0,
            sidecar_open: false,
            sidecar_width_dip: 380,
            terminal_open: false,
            terminal_height_dip: 220,
            split_open: false,
        });
        assert_eq!(shrunk.chrome, BrowserLayoutRect { x: 0, y: 0, w: 940, h: 92 });
        assert_eq!(shrunk.rail, Some(BrowserLayoutRect { x: 0, y: 92, w: 240, h: 1050 }));
        assert_eq!(shrunk.active_tab, BrowserLayoutRect { x: 240, y: 92, w: 700, h: 1050 });

        // 5. Windows 2x HiDPI physical pixel coordinates stay bit-for-bit consistent
        let win_2x = compute_browser_pane_rects(BrowserPaneLayoutInput {
            win_w: 3788,
            win_h: 2284,
            min_win_w: 480,
            scale: 2.0,
            chrome_h: 184,
            min_chrome_h: 184,
            rail_open: true,
            rail_dip: 240.0,
            sidecar_open: false,
            sidecar_width_dip: 380,
            terminal_open: false,
            terminal_height_dip: 220,
            split_open: false,
        });
        assert_eq!(win_2x.chrome, BrowserLayoutRect { x: 0, y: 0, w: 3788, h: 184 });
        assert_eq!(win_2x.rail, Some(BrowserLayoutRect { x: 0, y: 184, w: 480, h: 2100 }));
        assert_eq!(win_2x.active_tab, BrowserLayoutRect { x: 480, y: 184, w: 3308, h: 2100 });
    }
}
