/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Alt+Space Universal Command Center Search & Obsidian Palette (`awdesk-shell` v0.7.0).
//!
//! Exports:
//! - [`search_everything`] — universal fuzzy search across waiting decisions, open
//!   AitherBrowser tabs, saved bookmarks & recent history, installed Windows apps, live
//!   `awsh` harness sessions, built-in Desk / OS Tier commands, and typed Alt+Space verbs
//!   (`go`, `agent`, `chuzz`, `obscura`, `tab`, `search`).
//! - [`extract_query_param`] — zero-dependency URL query parameter decoder for `/api/search?q=...`.
//! - [`AITHER_COMMAND_CENTER_HTML`] — frameless Obsidian DarkGlass Command Center palette
//!   served at `/command-center` with XSS-safe DOM rendering (`createElement` / `textContent`).

use crate::browser_engines::{self, BrowserLibrary};
use crate::daemon::BrowserTabMeta;
use serde_json::{json, Value};
use std::collections::HashSet;

const MAX_RESULTS: usize = 16;

#[derive(Debug, Clone)]
struct SearchRow {
    id: String,
    kind: &'static str,
    title: String,
    subtitle: String,
    badge: String,
    cmd: String,
    arg: Value,
    score: i32,
}

impl SearchRow {
    fn to_json(&self) -> Value {
        json!({
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "subtitle": self.subtitle,
            "badge": self.badge,
            "cmd": self.cmd,
            "arg": self.arg,
        })
    }
}

struct BuiltinCommand {
    id: &'static str,
    title: &'static str,
    subtitle: &'static str,
    badge: &'static str,
    cmd: &'static str,
    arg: Option<&'static str>,
    keywords: &'static str,
}

const BUILTIN_COMMANDS: &[BuiltinCommand] = &[
    // OS Shell Tiers
    BuiltinCommand {
        id: "cmd:tier:hearth",
        title: "HomeOS (Hearth) Tier",
        subtitle: "Switch OS Shell Tier to HomeOS / Hearth",
        badge: "OS TIER",
        cmd: "shell.tier.hearth",
        arg: Some("hearth"),
        keywords: "hearth homeos home family os shell tier",
    },
    BuiltinCommand {
        id: "cmd:tier:aitheros",
        title: "AitherOS (Workstation) Tier",
        subtitle: "Switch OS Shell Tier to AitherOS Workstation",
        badge: "OS TIER",
        cmd: "shell.tier.aitheros",
        arg: Some("aitheros"),
        keywords: "aitheros workstation default os shell tier",
    },
    BuiltinCommand {
        id: "cmd:tier:uprizeos",
        title: "UprizeOS (Enterprise) Tier",
        subtitle: "Switch OS Shell Tier to UprizeOS Enterprise",
        badge: "OS TIER",
        cmd: "shell.tier.uprizeos",
        arg: Some("uprizeos"),
        keywords: "uprizeos enterprise fleet os shell tier",
    },
    BuiltinCommand {
        id: "cmd:tier:fairies",
        title: "FAIRIES (HPC) Tier",
        subtitle: "Switch OS Shell Tier to FAIRIES HPC Cluster",
        badge: "OS TIER",
        cmd: "shell.tier.fairies",
        arg: Some("fairies"),
        keywords: "fairies hpc gpu cluster os shell tier",
    },
    // Shell Layouts
    BuiltinCommand {
        id: "cmd:layout:zen",
        title: "Zen Mode",
        subtitle: "Calm Top Bar layout without side rails",
        badge: "LAYOUT",
        cmd: "shell.zen",
        arg: Some("zen"),
        keywords: "zen calm minimal focus layout mode",
    },
    BuiltinCommand {
        id: "cmd:layout:command",
        title: "Command Cockpit",
        subtitle: "Full encasing rails + command deck layout",
        badge: "LAYOUT",
        cmd: "shell.command",
        arg: Some("command"),
        keywords: "command cockpit full rails encasing layout mode",
    },
    BuiltinCommand {
        id: "cmd:layout:standard",
        title: "Standard Desktop",
        subtitle: "Release AppBar and return to standard Windows desktop",
        badge: "LAYOUT",
        cmd: "shell.standard",
        arg: Some("standard"),
        keywords: "standard desktop windows native off layout mode",
    },
    // Companion & Display Modes
    BuiltinCommand {
        id: "cmd:display:avatar",
        title: "Companion Mode: Avatar",
        subtitle: "Display 3D VRM Avatar companion stage",
        badge: "COMPANION",
        cmd: "display.mode.avatar",
        arg: Some("avatar"),
        keywords: "avatar 3d vrm companion display mode",
    },
    BuiltinCommand {
        id: "cmd:display:fairy",
        title: "Companion Mode: Fairy",
        subtitle: "Display floating Obsidian Fairy orb",
        badge: "COMPANION",
        cmd: "display.mode.fairy",
        arg: Some("fairy"),
        keywords: "fairy orb floating companion display mode",
    },
    BuiltinCommand {
        id: "cmd:display:both",
        title: "Companion Mode: Both",
        subtitle: "Display both 3D Avatar and Fairy orb",
        badge: "COMPANION",
        cmd: "display.mode.both",
        arg: Some("both"),
        keywords: "both avatar fairy companion display mode",
    },
    BuiltinCommand {
        id: "cmd:display:swarm",
        title: "Companion Mode: Swarm",
        subtitle: "Display multi-spirit Swarm companion formation",
        badge: "COMPANION",
        cmd: "display.mode.swarm",
        arg: Some("swarm"),
        keywords: "swarm spirits multi agent companion display mode",
    },
    // Core Desk Tools & Panels
    BuiltinCommand {
        id: "cmd:radial",
        title: "Open Radial",
        subtitle: "Unified Alt+Space / Fairy Quick Radial Constellation",
        badge: "RADIAL",
        cmd: "radial.open",
        arg: None,
        keywords: "radial constellation ring wheel quick menu",
    },
    BuiltinCommand {
        id: "cmd:browser",
        title: "Open AitherBrowser",
        subtitle: "Dual-Profile Human & Isolated Agent WebView2 Browser",
        badge: "BROWSER",
        cmd: "browser.open",
        arg: Some("https://app.aitherium.com/one"),
        keywords: "browser aitherbrowser web aitherone webview2",
    },
    BuiltinCommand {
        id: "cmd:browser-agent",
        title: "New Isolated Agent Tab",
        subtitle: "Open isolated Agent profile tab in AitherBrowser",
        badge: "AGENT",
        cmd: "browser.agent-open",
        arg: Some("https://www.openaw.org"),
        keywords: "agent browser isolated tab profile sandbox",
    },
    BuiltinCommand {
        id: "cmd:chuzz",
        title: "Launch Chuzz",
        subtitle: "Native Rust / Blitz Browser Engine",
        badge: "ENGINE",
        cmd: "chuzz.open",
        arg: Some(""),
        keywords: "chuzz rust blitz browser engine native",
    },
    BuiltinCommand {
        id: "cmd:obscura",
        title: "Start Obscura",
        subtitle: "Stealth Agent MCP Browser (:3000)",
        badge: "STEALTH",
        cmd: "obscura.start",
        arg: None,
        keywords: "obscura stealth mcp browser start agent",
    },
    BuiltinCommand {
        id: "cmd:snip",
        title: "Freeze-Frame Snip",
        subtitle: "Capture screen region or annotate screenshot",
        badge: "CAPTURE",
        cmd: "snip.region",
        arg: None,
        keywords: "snip screenshot screenclip freeze frame capture region",
    },
    BuiltinCommand {
        id: "cmd:capture-studio",
        title: "Capture Markup Studio",
        subtitle: "Annotate, highlight, redact, and save PNG captures",
        badge: "CAPTURE",
        cmd: "capture.studio",
        arg: None,
        keywords: "capture studio markup annotate redact draw screenshot",
    },
    BuiltinCommand {
        id: "cmd:terminal",
        title: "Open Terminal",
        subtitle: "Launch Windows Terminal / shell session",
        badge: "SHELL",
        cmd: "terminal.open",
        arg: None,
        keywords: "terminal console shell wt powershell bash awsh",
    },
    BuiltinCommand {
        id: "cmd:files",
        title: "Open Files",
        subtitle: "Launch native File Explorer",
        badge: "FILES",
        cmd: "files.open",
        arg: None,
        keywords: "files explorer folder directory finder",
    },
    BuiltinCommand {
        id: "cmd:mesh",
        title: "AitherMesh",
        subtitle: "Tailscale sovereign mesh peers, status & latency ping",
        badge: "MESH",
        cmd: "mesh.open",
        arg: None,
        keywords: "mesh aithermesh tailscale vpn peers network ping",
    },
    BuiltinCommand {
        id: "cmd:mission-control",
        title: "Mission Control",
        subtitle: "Fleet operations, telemetry & AitherOS settings",
        badge: "PANEL",
        cmd: "settings.open",
        arg: None,
        keywords: "mission control settings preferences fleet ops dashboard",
    },
    BuiltinCommand {
        id: "cmd:sidecar",
        title: "Toggle awconnect Sidecar",
        subtitle: "Open or hide right-edge awconnect chat & voice rail",
        badge: "CHAT",
        cmd: "shell.sidecar",
        arg: None,
        keywords: "sidecar awconnect chat voice talk right rail",
    },
    BuiltinCommand {
        id: "cmd:inbox",
        title: "Inbox & Decisions",
        subtitle: "Review waiting agent Decision Cards",
        badge: "INBOX",
        cmd: "inbox.open",
        arg: None,
        keywords: "inbox decisions needs you approvals cards",
    },
    BuiltinCommand {
        id: "cmd:launcher",
        title: "App Launcher & Rolodex",
        subtitle: "Browse all installed apps and workspace shortcuts",
        badge: "APPS",
        cmd: "launcher.open",
        arg: None,
        keywords: "launcher rolodex apps directory",
    },
    BuiltinCommand {
        id: "cmd:beadspace",
        title: "BeadSpace",
        subtitle: "Open Aither BeadSpace board",
        badge: "PANEL",
        cmd: "beadspace",
        arg: None,
        keywords: "beadspace beads tasks board",
    },
    // Power Controls
    BuiltinCommand {
        id: "cmd:power:stay-awake",
        title: "Toggle Stay Awake",
        subtitle: "Prevent display and system sleep",
        badge: "POWER",
        cmd: "power.stay-awake",
        arg: None,
        keywords: "stay awake caffeinate keep awake display power",
    },
    BuiltinCommand {
        id: "cmd:power:lock",
        title: "Lock Workstation",
        subtitle: "Lock current OS session immediately",
        badge: "POWER",
        cmd: "power.lock",
        arg: None,
        keywords: "lock screen workstation security power",
    },
    BuiltinCommand {
        id: "cmd:power:sleep",
        title: "Sleep Workstation",
        subtitle: "Put workstation into low-power suspend state",
        badge: "POWER",
        cmd: "power.sleep",
        arg: None,
        keywords: "sleep suspend standby power",
    },
];

/// Extract and percent-decode a query parameter from a raw HTTP request URL
/// (e.g. `"/api/search?q=go%20github.com"` -> `"go github.com"`).
#[allow(dead_code)]
pub fn extract_query_param(raw_url: &str, key: &str) -> String {
    let Some((_, qs)) = raw_url.split_once('?') else {
        return String::new();
    };
    let qs = qs.split('#').next().unwrap_or(qs);
    for pair in qs.split('&') {
        if pair.is_empty() {
            continue;
        }
        let (k, v) = pair.split_once('=').unwrap_or((pair, ""));
        if k == key {
            return percent_decode(v);
        }
    }
    String::new()
}

fn percent_decode(raw: &str) -> String {
    let bytes = raw.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'+' => {
                out.push(b' ');
                i += 1;
            }
            b'%' if i + 2 < bytes.len() => {
                if let (Some(hi), Some(lo)) = (hex_nibble(bytes[i + 1]), hex_nibble(bytes[i + 2])) {
                    out.push((hi << 4) | lo);
                    i += 3;
                } else {
                    out.push(b'%');
                    i += 1;
                }
            }
            b => {
                out.push(b);
                i += 1;
            }
        }
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn hex_nibble(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

fn url_encode(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len() + 16);
    for &b in raw.as_bytes() {
        if b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.' | b'~') {
            out.push(b as char);
        } else {
            out.push('%');
            let hi = b >> 4;
            let lo = b & 0x0f;
            out.push(char::from(if hi < 10 { b'0' + hi } else { b'A' + hi - 10 }));
            out.push(char::from(if lo < 10 { b'0' + lo } else { b'A' + lo - 10 }));
        }
    }
    out
}

fn normalize_url(raw: &str) -> String {
    let clean = raw.trim();
    if clean.is_empty() {
        return String::new();
    }
    let low = clean.to_ascii_lowercase();
    if low.starts_with("http://") || low.starts_with("https://") || low.starts_with("aither://") {
        clean.to_string()
    } else if low.starts_with("localhost") || low.starts_with("127.0.0.1") {
        format!("http://{clean}")
    } else {
        format!("https://{clean}")
    }
}

fn looks_like_url_or_domain(raw: &str) -> bool {
    let s = raw.trim();
    if s.is_empty() || s.chars().any(char::is_whitespace) {
        return false;
    }
    let low = s.to_ascii_lowercase();
    if low.starts_with("http://") || low.starts_with("https://") || low.starts_with("aither://") {
        return true;
    }
    if low == "localhost" || low.starts_with("localhost:") || low.starts_with("localhost/") {
        return true;
    }
    let host_port = s
        .split(['/', '?', '#'])
        .next()
        .unwrap_or("");
    let host = host_port.split(':').next().unwrap_or("");
    if host.is_empty() || host.starts_with('.') || host.ends_with('.') || !host.contains('.') {
        return false;
    }
    let labels: Vec<&str> = host.split('.').collect();
    if labels.len() < 2 {
        return false;
    }
    // IPv4 literal (e.g. 127.0.0.1 or 203.0.113.10:8080)
    if labels.len() == 4 && labels.iter().all(|l| l.parse::<u8>().is_ok()) {
        return true;
    }
    if !labels.iter().all(|l| {
        !l.is_empty()
            && !l.starts_with('-')
            && !l.ends_with('-')
            && l.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
    }) {
        return false;
    }
    let tld = labels.last().copied().unwrap_or("");
    tld.len() >= 2 && tld.len() <= 24 && tld.chars().all(|c| c.is_ascii_alphabetic())
}

fn is_boundary(c: char) -> bool {
    matches!(c, ' ' | '-' | '_' | '/' | '.' | ':' | '(' | '[' | '@')
}

fn score_token_in_field(token: &str, field_low: &str) -> Option<i32> {
    if token.is_empty() || field_low.is_empty() {
        return None;
    }
    if field_low == token {
        return Some(180);
    }
    if field_low.starts_with(token) {
        let len_bonus = ((token.len() as i32) * 30 / (field_low.len().max(1) as i32)).min(30);
        return Some(125 + len_bonus);
    }
    if let Some(byte_idx) = field_low.find(token) {
        let at_word_start = byte_idx == 0
            || field_low[..byte_idx]
                .chars()
                .next_back()
                .map(is_boundary)
                .unwrap_or(false);
        let pos_penalty = (byte_idx as i32).min(40);
        if at_word_start {
            return Some(102 - pos_penalty / 2);
        }
        return Some(76 - pos_penalty / 2);
    }
    // Ordered character subsequence match
    let mut t_chars = token.chars().peekable();
    let mut prev_matched = false;
    let mut prev_char: Option<char> = None;
    let mut score: i32 = 28;
    let mut gaps: i32 = 0;
    let mut started = false;

    for ch in field_low.chars() {
        if let Some(&want) = t_chars.peek() {
            if ch == want {
                t_chars.next();
                if prev_matched {
                    score += 10;
                }
                if prev_char.map(is_boundary).unwrap_or(true) {
                    score += 12;
                }
                started = true;
                prev_matched = true;
            } else {
                if started {
                    gaps += 1;
                }
                prev_matched = false;
            }
        } else {
            break;
        }
        prev_char = Some(ch);
    }

    if t_chars.peek().is_none() {
        Some((score - gaps.min(28)).max(12))
    } else {
        None
    }
}

fn fuzzy_score(query: &str, primary: &str, secondary: &str, keywords: &str) -> Option<i32> {
    let q_low = query.trim().to_ascii_lowercase();
    if q_low.is_empty() {
        return Some(0);
    }
    let p_low = primary.to_ascii_lowercase();
    let s_low = secondary.to_ascii_lowercase();
    let k_low = keywords.to_ascii_lowercase();

    let mut total: i32 = 0;
    if p_low == q_low {
        total += 220;
    } else if p_low.starts_with(&q_low) {
        total += 90;
    } else if p_low.contains(&q_low) {
        total += 45;
    } else if k_low.contains(&q_low) {
        total += 30;
    }

    let tokens: Vec<&str> = q_low.split_whitespace().collect();
    for tok in &tokens {
        let bp = score_token_in_field(tok, &p_low);
        let bk = score_token_in_field(tok, &k_low).map(|v| (v * 85) / 100);
        let bs = score_token_in_field(tok, &s_low).map(|v| (v * 68) / 100);
        let best = [bp, bk, bs].into_iter().flatten().max()?;
        total += best;
    }
    Some(total)
}

fn decision_is_waiting(d: &Value) -> bool {
    match d.get("status").and_then(|x| x.as_str()) {
        None | Some("") | Some("waiting") | Some("pending") | Some("open") => true,
        Some(other) => other.eq_ignore_ascii_case("waiting") || other.eq_ignore_ascii_case("pending"),
    }
}

fn decision_row(d: &Value, idx: usize, score: i32) -> SearchRow {
    let cid = d
        .get("id")
        .and_then(|x| x.as_str())
        .filter(|s| !s.is_empty())
        .map(|s| s.to_string())
        .unwrap_or_else(|| format!("dec-{idx}"));
    let title_raw = d.get("title").and_then(|x| x.as_str()).unwrap_or("").trim();
    let summary = d.get("summary").and_then(|x| x.as_str()).unwrap_or("").trim();
    let agent = d.get("agent").and_then(|x| x.as_str()).unwrap_or("aither").trim();
    let urgent = d.get("urgent").and_then(|x| x.as_bool()).unwrap_or(false);

    let title = if !title_raw.is_empty() {
        title_raw.to_string()
    } else if !summary.is_empty() {
        summary.to_string()
    } else {
        "Decision Waiting".to_string()
    };
    let subtitle = if !summary.is_empty() && summary != title {
        format!("Needs You · {agent} — {summary}")
    } else {
        format!("Needs You · {agent}")
    };

    SearchRow {
        id: format!("decision:{cid}"),
        kind: "decision",
        title,
        subtitle,
        badge: if urgent { "URGENT".to_string() } else { "NEEDS YOU".to_string() },
        cmd: "inbox.open".to_string(),
        arg: json!({ "decisionId": cid }),
        score,
    }
}

fn tab_row(tab: &BrowserTabMeta, score: i32) -> SearchRow {
    let is_agent = tab.profile.eq_ignore_ascii_case("agent");
    let title = if !tab.title.trim().is_empty() {
        tab.title.trim().to_string()
    } else if !tab.url.trim().is_empty() {
        tab.url.trim().to_string()
    } else {
        format!("Tab #{}", tab.id)
    };
    SearchRow {
        id: format!("tab:{}", tab.id),
        kind: "tab",
        title,
        subtitle: tab.url.clone(),
        badge: if is_agent { "AGENT TAB".to_string() } else { "TAB".to_string() },
        cmd: "browser.switch".to_string(),
        arg: json!(tab.id),
        score,
    }
}

fn empty_query_results(tabs: &[BrowserTabMeta], decisions: &[Value]) -> Vec<SearchRow> {
    let mut rows: Vec<SearchRow> = Vec::with_capacity(MAX_RESULTS);

    // 1. Curated "Needs You" waiting decisions (urgent first, up to 4)
    let mut waiting: Vec<(bool, usize, &Value)> = decisions
        .iter()
        .enumerate()
        .filter(|(_, d)| decision_is_waiting(d))
        .map(|(i, d)| (d.get("urgent").and_then(|x| x.as_bool()).unwrap_or(false), i, d))
        .collect();
    waiting.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
    for (urgent, idx, d) in waiting.into_iter().take(4) {
        let base = if urgent { 1000 } else { 900 };
        rows.push(decision_row(d, idx, base));
    }

    // 2. Open AitherBrowser tabs (up to 4)
    for (i, tab) in tabs.iter().take(4).enumerate() {
        rows.push(tab_row(tab, 800 - (i as i32)));
    }

    // 3. Curated top quick actions
    let quick_actions: &[(&str, &str, &str, &str, &str, Value)] = &[
        (
            "quick:browser",
            "Open AitherBrowser",
            "Dual-Profile Human & Isolated Agent Browser",
            "ACTION",
            "browser.open",
            json!("https://app.aitherium.com/one"),
        ),
        (
            "quick:chuzz",
            "Launch Chuzz",
            "Native Rust / Blitz Browser Engine",
            "ENGINE",
            "chuzz.open",
            json!(""),
        ),
        (
            "quick:obscura",
            "Start Obscura",
            "Stealth Agent MCP Browser (:3000)",
            "STEALTH",
            "obscura.start",
            Value::Null,
        ),
        (
            "quick:mission",
            "Mission Control",
            "Fleet operations, telemetry & settings",
            "PANEL",
            "settings.open",
            Value::Null,
        ),
        (
            "quick:mesh",
            "AitherMesh",
            "Tailscale sovereign mesh peers & latency",
            "MESH",
            "mesh.open",
            Value::Null,
        ),
        (
            "quick:snip",
            "Freeze-Frame Snip",
            "Capture region & open markup studio",
            "CAPTURE",
            "snip.region",
            Value::Null,
        ),
        (
            "quick:radial",
            "Open Radial",
            "Unified Quick Radial Constellation (Ctrl+Alt+R)",
            "RADIAL",
            "radial.open",
            Value::Null,
        ),
    ];

    for (i, (id, title, subtitle, badge, cmd, arg)) in quick_actions.iter().enumerate() {
        rows.push(SearchRow {
            id: (*id).to_string(),
            kind: "command",
            title: (*title).to_string(),
            subtitle: (*subtitle).to_string(),
            badge: (*badge).to_string(),
            cmd: (*cmd).to_string(),
            arg: arg.clone(),
            score: 700 - (i as i32),
        });
    }

    rows.truncate(MAX_RESULTS);
    rows
}

fn split_verb(trimmed: &str) -> (&str, &str) {
    match trimmed.split_once(char::is_whitespace) {
        Some((head, rest)) => (head, rest.trim()),
        None => (trimmed, ""),
    }
}

fn extract_apps_slice(apps: &Value) -> &[Value] {
    if let Some(arr) = apps.as_array() {
        arr.as_slice()
    } else if let Some(arr) = apps.get("apps").and_then(|x| x.as_array()) {
        arr.as_slice()
    } else {
        &[]
    }
}

fn extract_sessions_slice(sessions: &Value) -> &[Value] {
    if let Some(arr) = sessions.as_array() {
        arr.as_slice()
    } else if let Some(arr) = sessions.get("sessions").and_then(|x| x.as_array()) {
        arr.as_slice()
    } else if let Some(arr) = sessions.get("rows").and_then(|x| x.as_array()) {
        arr.as_slice()
    } else {
        &[]
    }
}

/// Universal fuzzy search across decisions, open browser tabs, bookmarks & history
/// (`browser_engines::load_library()`), installed Windows apps, live `awsh` harness
/// sessions, built-in Desk / OS Tier commands, and typed Alt+Space verbs.
///
/// Returns `{ ok: true, query, results: [{ id, kind, title, subtitle, badge, cmd, arg }] }`
/// capped at 16 results.
pub fn search_everything(
    query: &str,
    apps: &Value,
    tabs: &[BrowserTabMeta],
    decisions: &[Value],
    sessions: &Value,
) -> Value {
    let library = browser_engines::load_library();
    search_everything_with_library(query, apps, tabs, decisions, sessions, &library)
}

/// Deterministic variant of [`search_everything`] accepting an explicit [`BrowserLibrary`]
/// (used directly by unit tests and callers that already loaded the library).
pub fn search_everything_with_library(
    query: &str,
    apps: &Value,
    tabs: &[BrowserTabMeta],
    decisions: &[Value],
    sessions: &Value,
    library: &BrowserLibrary,
) -> Value {
    let trimmed = query.trim();

    if trimmed.is_empty() {
        let rows = empty_query_results(tabs, decisions);
        return json!({
            "ok": true,
            "query": "",
            "results": rows.iter().map(SearchRow::to_json).collect::<Vec<_>>(),
        });
    }

    let (head, rest) = split_verb(trimmed);
    let head_low = head.to_ascii_lowercase();

    // Exclusive tab verb: `tab <words>` (or bare `tab`)
    if head_low == "tab" && (trimmed.contains(char::is_whitespace) || trimmed.eq_ignore_ascii_case("tab")) {
        let mut matched_tabs: Vec<SearchRow> = Vec::new();
        for (i, tab) in tabs.iter().enumerate() {
            if rest.is_empty() {
                matched_tabs.push(tab_row(tab, 500 - (i as i32)));
            } else if let Some(sc) = fuzzy_score(rest, &tab.title, &tab.url, &format!("{} {}", tab.profile, tab.id)) {
                matched_tabs.push(tab_row(tab, sc + 100));
            }
        }
        matched_tabs.sort_by(|a, b| b.score.cmp(&a.score).then_with(|| a.title.cmp(&b.title)));
        matched_tabs.truncate(MAX_RESULTS);
        return json!({
            "ok": true,
            "query": trimmed,
            "results": matched_tabs.iter().map(SearchRow::to_json).collect::<Vec<_>>(),
        });
    }

    // Typed URL / Search verbs
    if !rest.is_empty() {
        match head_low.as_str() {
            "go" => {
                let url = normalize_url(rest);
                let rows = vec![
                    SearchRow {
                        id: "verb:go".to_string(),
                        kind: "url",
                        title: format!("Open {url} in AitherBrowser"),
                        subtitle: "Human WebView2 profile".to_string(),
                        badge: "GO".to_string(),
                        cmd: "browser.open".to_string(),
                        arg: json!(url),
                        score: 2000,
                    },
                    SearchRow {
                        id: "verb:go:agent".to_string(),
                        kind: "url",
                        title: format!("Open {url} in Isolated Agent Tab"),
                        subtitle: "Separate WebView2 Agent UserDataFolder".to_string(),
                        badge: "AGENT".to_string(),
                        cmd: "browser.agent-open".to_string(),
                        arg: json!(url),
                        score: 1900,
                    },
                    SearchRow {
                        id: "verb:go:chuzz".to_string(),
                        kind: "url",
                        title: format!("Open {url} in Chuzz (Rust/Blitz)"),
                        subtitle: "Native Rust/Blitz rendering engine".to_string(),
                        badge: "CHUZZ".to_string(),
                        cmd: "chuzz.open".to_string(),
                        arg: json!(url),
                        score: 1800,
                    },
                ];
                return json!({
                    "ok": true,
                    "query": trimmed,
                    "results": rows.iter().map(SearchRow::to_json).collect::<Vec<_>>(),
                });
            }
            "agent" => {
                let url = normalize_url(rest);
                let rows = vec![
                    SearchRow {
                        id: "verb:agent".to_string(),
                        kind: "url",
                        title: format!("Open {url} in Isolated Agent Tab"),
                        subtitle: "Separate WebView2 Agent UserDataFolder".to_string(),
                        badge: "AGENT".to_string(),
                        cmd: "browser.agent-open".to_string(),
                        arg: json!(url),
                        score: 2000,
                    },
                    SearchRow {
                        id: "verb:agent:obscura".to_string(),
                        kind: "url",
                        title: format!("Navigate Obscura Stealth to {url}"),
                        subtitle: "Stealth Agent MCP (:3000)".to_string(),
                        badge: "OBSCURA".to_string(),
                        cmd: "obscura.navigate".to_string(),
                        arg: json!(url),
                        score: 1900,
                    },
                ];
                return json!({
                    "ok": true,
                    "query": trimmed,
                    "results": rows.iter().map(SearchRow::to_json).collect::<Vec<_>>(),
                });
            }
            "chuzz" => {
                let url = normalize_url(rest);
                let rows = vec![SearchRow {
                    id: "verb:chuzz".to_string(),
                    kind: "url",
                    title: format!("Open {url} in Chuzz (Rust/Blitz)"),
                    subtitle: "Native Rust/Blitz rendering engine".to_string(),
                    badge: "CHUZZ".to_string(),
                    cmd: "chuzz.open".to_string(),
                    arg: json!(url),
                    score: 2000,
                }];
                return json!({
                    "ok": true,
                    "query": trimmed,
                    "results": rows.iter().map(SearchRow::to_json).collect::<Vec<_>>(),
                });
            }
            "obscura" => {
                let url = normalize_url(rest);
                let rows = vec![SearchRow {
                    id: "verb:obscura".to_string(),
                    kind: "url",
                    title: format!("Navigate Obscura Stealth to {url}"),
                    subtitle: "Stealth Agent MCP (:3000) browser_navigate".to_string(),
                    badge: "OBSCURA".to_string(),
                    cmd: "obscura.navigate".to_string(),
                    arg: json!(url),
                    score: 2000,
                }];
                return json!({
                    "ok": true,
                    "query": trimmed,
                    "results": rows.iter().map(SearchRow::to_json).collect::<Vec<_>>(),
                });
            }
            "search" => {
                let ddg = format!("https://duckduckgo.com/?q={}", url_encode(rest));
                let rows = vec![
                    SearchRow {
                        id: "verb:search".to_string(),
                        kind: "url",
                        title: format!("Search DuckDuckGo for \"{rest}\""),
                        subtitle: ddg.clone(),
                        badge: "SEARCH".to_string(),
                        cmd: "browser.open".to_string(),
                        arg: json!(ddg),
                        score: 2000,
                    },
                    SearchRow {
                        id: "verb:search:agent".to_string(),
                        kind: "url",
                        title: format!("Search DuckDuckGo for \"{rest}\" (Isolated Agent Tab)"),
                        subtitle: "Separate WebView2 Agent UserDataFolder".to_string(),
                        badge: "AGENT".to_string(),
                        cmd: "browser.agent-open".to_string(),
                        arg: json!(format!("https://duckduckgo.com/?q={}", url_encode(rest))),
                        score: 1900,
                    },
                ];
                return json!({
                    "ok": true,
                    "query": trimmed,
                    "results": rows.iter().map(SearchRow::to_json).collect::<Vec<_>>(),
                });
            }
            _ => {}
        }
    }

    let mut rows: Vec<SearchRow> = Vec::new();

    // Bare domain or direct URL -> top row "Open <url> in AitherBrowser"
    if looks_like_url_or_domain(trimmed) {
        let url = normalize_url(trimmed);
        rows.push(SearchRow {
            id: "verb:domain:browser".to_string(),
            kind: "url",
            title: format!("Open {url} in AitherBrowser"),
            subtitle: "Human WebView2 profile".to_string(),
            badge: "GO".to_string(),
            cmd: "browser.open".to_string(),
            arg: json!(url),
            score: 2500,
        });
        rows.push(SearchRow {
            id: "verb:domain:agent".to_string(),
            kind: "url",
            title: format!("Open {url} in Isolated Agent Tab"),
            subtitle: "Separate WebView2 Agent UserDataFolder".to_string(),
            badge: "AGENT".to_string(),
            cmd: "browser.agent-open".to_string(),
            arg: json!(url),
            score: 2400,
        });
        rows.push(SearchRow {
            id: "verb:domain:chuzz".to_string(),
            kind: "url",
            title: format!("Open {url} in Chuzz (Rust/Blitz)"),
            subtitle: "Native Rust/Blitz rendering engine".to_string(),
            badge: "CHUZZ".to_string(),
            cmd: "chuzz.open".to_string(),
            arg: json!(url),
            score: 2350,
        });
        rows.push(SearchRow {
            id: "verb:domain:obscura".to_string(),
            kind: "url",
            title: format!("Navigate Obscura Stealth to {url}"),
            subtitle: "Stealth Agent MCP (:3000)".to_string(),
            badge: "OBSCURA".to_string(),
            cmd: "obscura.navigate".to_string(),
            arg: json!(url),
            score: 2300,
        });
    }

    // a) Waiting Decision Cards
    for (idx, d) in decisions.iter().enumerate() {
        if !decision_is_waiting(d) {
            continue;
        }
        let title = d.get("title").and_then(|x| x.as_str()).unwrap_or("");
        let summary = d.get("summary").and_then(|x| x.as_str()).unwrap_or("");
        let agent = d.get("agent").and_then(|x| x.as_str()).unwrap_or("aither");
        let cid = d.get("id").and_then(|x| x.as_str()).unwrap_or("");
        let urgent = d.get("urgent").and_then(|x| x.as_bool()).unwrap_or(false);
        let kw = format!("decision needs you {agent} {cid}");
        if let Some(sc) = fuzzy_score(trimmed, title, summary, &kw) {
            let bonus = if urgent { 35 } else { 25 };
            rows.push(decision_row(d, idx, sc + bonus));
        }
    }

    // b) Open AitherBrowser Tabs
    let mut tab_urls: HashSet<String> = HashSet::new();
    for tab in tabs {
        tab_urls.insert(tab.url.clone());
        let kw = format!("tab browser {}", tab.profile);
        if let Some(sc) = fuzzy_score(trimmed, &tab.title, &tab.url, &kw) {
            rows.push(tab_row(tab, sc + 20));
        }
    }

    // c) Saved Bookmarks & Recent History from BrowserLibrary
    let mut bookmark_urls: HashSet<String> = HashSet::new();
    for (idx, bm) in library.bookmarks.iter().enumerate() {
        bookmark_urls.insert(bm.url.clone());
        if let Some(sc) = fuzzy_score(trimmed, &bm.title, &bm.url, "bookmark saved") {
            rows.push(SearchRow {
                id: format!("bookmark:{idx}"),
                kind: "bookmark",
                title: if bm.title.trim().is_empty() { bm.url.clone() } else { bm.title.clone() },
                subtitle: bm.url.clone(),
                badge: "BOOKMARK".to_string(),
                cmd: "browser.open".to_string(),
                arg: json!(bm.url),
                score: sc + 10,
            });
        }
    }
    for (idx, hist) in library.history.iter().enumerate() {
        if bookmark_urls.contains(&hist.url) || tab_urls.contains(&hist.url) {
            continue;
        }
        let is_agent = hist.profile.eq_ignore_ascii_case("agent");
        let kw = format!("history recent {}", hist.profile);
        if let Some(sc) = fuzzy_score(trimmed, &hist.title, &hist.url, &kw) {
            rows.push(SearchRow {
                id: format!("history:{idx}"),
                kind: "history",
                title: if hist.title.trim().is_empty() { hist.url.clone() } else { hist.title.clone() },
                subtitle: hist.url.clone(),
                badge: if is_agent { "AGENT HIST".to_string() } else { "HISTORY".to_string() },
                cmd: if is_agent { "browser.agent-open".to_string() } else { "browser.open".to_string() },
                arg: json!(hist.url),
                score: sc + 4,
            });
        }
    }

    // d) Installed Windows Apps
    for (idx, app) in extract_apps_slice(apps).iter().enumerate() {
        let name = app
            .get("name")
            .or_else(|| app.get("label"))
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .trim();
        if name.is_empty() {
            continue;
        }
        let target = app
            .get("target")
            .or_else(|| app.get("path"))
            .and_then(|x| x.as_str())
            .unwrap_or("");
        let category = app
            .get("category")
            .and_then(|x| x.as_str())
            .unwrap_or("Installed App");
        let kw = format!("app program launch {category}");
        if let Some(sc) = fuzzy_score(trimmed, name, target, &kw) {
            rows.push(SearchRow {
                id: format!("app:{idx}"),
                kind: "app",
                title: name.to_string(),
                subtitle: if target.is_empty() { category.to_string() } else { target.to_string() },
                badge: "APP".to_string(),
                cmd: "app.launch".to_string(),
                arg: json!({ "target": target, "name": name }),
                score: sc + 12,
            });
        }
    }

    // e) Live `awsh` Harness Sessions
    for (idx, sess) in extract_sessions_slice(sessions).iter().enumerate() {
        let sid = sess
            .get("id")
            .or_else(|| sess.get("session_id"))
            .or_else(|| sess.get("pid"))
            .map(|v| match v.as_str() {
                Some(s) => s.to_string(),
                None => v.to_string(),
            })
            .unwrap_or_else(|| format!("sess-{idx}"));
        let title = sess
            .get("title")
            .or_else(|| sess.get("name"))
            .or_else(|| sess.get("label"))
            .or_else(|| sess.get("command"))
            .and_then(|x| x.as_str())
            .filter(|s| !s.trim().is_empty())
            .map(|s| s.trim().to_string())
            .unwrap_or_else(|| format!("awsh session {sid}"));
        let lane = sess.get("lane").and_then(|x| x.as_str()).unwrap_or("wsl");
        let daemon = sess
            .get("daemon")
            .and_then(|x| x.as_str())
            .unwrap_or("http://127.0.0.1:8362");
        let cwd = sess
            .get("cwd")
            .or_else(|| sess.get("workspace"))
            .and_then(|x| x.as_str())
            .unwrap_or("");
        let status = sess
            .get("status")
            .or_else(|| sess.get("state"))
            .and_then(|x| x.as_str())
            .unwrap_or("live");
        let subtitle = if cwd.is_empty() {
            format!("awsh ({lane}) · {status} · {sid}")
        } else {
            format!("awsh ({lane}) · {status} · {cwd}")
        };
        let kw = format!("awsh harness session {lane} {status} {sid}");
        if let Some(sc) = fuzzy_score(trimmed, &title, &subtitle, &kw) {
            rows.push(SearchRow {
                id: format!("session:{sid}"),
                kind: "session",
                title,
                subtitle,
                badge: format!("AWSH {}", lane.to_ascii_uppercase()),
                cmd: "shell.harness".to_string(),
                arg: json!({ "sessionId": sid, "lane": lane, "daemon": daemon }),
                score: sc + 8,
            });
        }
    }

    // f) Built-in Desk & OS Tier Commands
    for bc in BUILTIN_COMMANDS {
        if let Some(sc) = fuzzy_score(trimmed, bc.title, bc.subtitle, bc.keywords) {
            rows.push(SearchRow {
                id: bc.id.to_string(),
                kind: "command",
                title: bc.title.to_string(),
                subtitle: bc.subtitle.to_string(),
                badge: bc.badge.to_string(),
                cmd: bc.cmd.to_string(),
                arg: match bc.arg {
                    Some(s) => json!(s),
                    None => Value::Null,
                },
                score: sc + 15,
            });
        }
    }

    // Sort by descending score, stable tie-breaker by title
    rows.sort_by(|a, b| b.score.cmp(&a.score).then_with(|| a.title.cmp(&b.title)));
    rows.truncate(MAX_RESULTS);

    // If no direct hits or spare capacity, offer web search fallback at the bottom
    if !looks_like_url_or_domain(trimmed) && rows.len() < MAX_RESULTS {
        let ddg = format!("https://duckduckgo.com/?q={}", url_encode(trimmed));
        rows.push(SearchRow {
            id: "fallback:ddg".to_string(),
            kind: "url",
            title: format!("Search DuckDuckGo for \"{trimmed}\""),
            subtitle: ddg.clone(),
            badge: "WEB".to_string(),
            cmd: "browser.open".to_string(),
            arg: json!(ddg),
            score: 1,
        });
    }

    json!({
        "ok": true,
        "query": trimmed,
        "results": rows.iter().map(SearchRow::to_json).collect::<Vec<_>>(),
    })
}

/// Obsidian DarkGlass Command Center HTML served at `/command-center`.
///
/// Security: never uses `innerHTML` for search results — every row is built with
/// `document.createElement` and `textContent`.
pub const AITHER_COMMAND_CENTER_HTML: &str = r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Aither Command Center</title>
<style>
  :root {
    --dg-canvas: #07080b;
    --dg-base: #090b10;
    --dg-surface: #0c0e13;
    --dg-elevated: #141824;
    --dg-ink: #f1f5f9;
    --dg-dim: #94a3b8;
    --dg-muted: #7b8ba1;
    --dg-accent: #38bdf8;
    --dg-border: rgba(255, 255, 255, 0.09);
    --dg-border-subtle: rgba(255, 255, 255, 0.06);
    --dg-specular: inset 0 1px 0 rgba(255, 255, 255, 0.08);
    --ease-fluid: cubic-bezier(0.22, 1, 0.36, 1);
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden; background: rgba(0, 0, 0, 0);
    font-family: Inter, "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif;
    color: var(--dg-ink); user-select: none; -webkit-font-smoothing: antialiased;
  }
  #backdrop {
    position: fixed; inset: 0; display: flex; align-items: flex-start; justify-content: center;
    padding: 12px;
    background: rgba(0, 0, 0, 0);
  }
  #palette {
    width: min(680px, calc(100vw - 24px));
    max-height: calc(100vh - 24px);
    display: flex; flex-direction: column; overflow: hidden;
    border-radius: 16px;
    background: linear-gradient(180deg, rgba(12, 14, 19, 0.98) 0%, rgba(7, 8, 11, 0.99) 100%);
    border: 1px solid rgba(56, 189, 248, 0.28);
    box-shadow:
      var(--dg-specular),
      0 0 28px rgba(56, 189, 248, 0.10),
      0 16px 38px rgba(0, 0, 0, 0.72);
  }
  .header {
    display: flex; align-items: center; gap: 10px;
    padding: 13px 16px;
    background: var(--dg-surface);
    border-bottom: 1px solid var(--dg-border);
  }
  .glyph {
    font-size: 18px; color: var(--dg-accent); line-height: 1; flex-shrink: 0;
    text-shadow: 0 0 12px rgba(56, 189, 248, 0.48);
  }
  #q {
    flex: 1; min-width: 0; border: 0; outline: 0; background: transparent;
    color: var(--dg-ink); font-size: 16px; font-weight: 500; caret-color: var(--dg-accent);
    font-family: inherit;
  }
  #q::placeholder { color: var(--dg-muted); }
  #radialBtn {
    flex-shrink: 0; cursor: pointer;
    padding: 5px 11px; border-radius: 999px;
    background: rgba(56, 189, 248, 0.10);
    border: 1px solid rgba(56, 189, 248, 0.45);
    color: var(--dg-accent);
    font: 700 11.5px/1.2 "JetBrains Mono", Consolas, monospace;
    letter-spacing: 0.04em;
    box-shadow: var(--dg-specular);
    transition: background 140ms var(--ease-fluid), border-color 140ms var(--ease-fluid), color 140ms var(--ease-fluid), transform 140ms var(--ease-fluid);
  }
  #radialBtn:hover {
    background: rgba(56, 189, 248, 0.22);
    border-color: var(--dg-accent);
    color: #ffffff;
    transform: translateY(-1px);
  }
  #radialBtn:focus-visible, .row:focus-visible {
    outline: 2px solid var(--dg-accent);
    outline-offset: 2px;
  }
  .hintbar {
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    padding: 7px 16px;
    background: var(--dg-canvas);
    border-bottom: 1px solid var(--dg-border-subtle);
    font: 500 11px/1.3 "JetBrains Mono", Consolas, monospace;
    color: var(--dg-muted);
  }
  .hintbar .verbs { color: var(--dg-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .hintbar .verbs strong { color: var(--dg-dim); font-weight: 600; }
  #results {
    flex: 1; overflow-y: auto; padding: 8px;
    background: var(--dg-canvas);
  }
  #results::-webkit-scrollbar { width: 6px; }
  #results::-webkit-scrollbar-thumb { background: var(--dg-elevated); border-radius: 999px; }
  .row {
    display: flex; align-items: center; gap: 12px;
    padding: 10px 12px; border-radius: 8px;
    border: 1px solid transparent;
    cursor: pointer;
    transition: background 140ms var(--ease-fluid), border-color 140ms var(--ease-fluid);
  }
  .row + .row { margin-top: 2px; }
  .row:hover {
    background: rgba(148, 163, 184, 0.08);
  }
  .row.active {
    background: rgba(56, 189, 248, 0.12);
    border-color: rgba(56, 189, 248, 0.42);
    box-shadow: var(--dg-specular), 0 0 18px rgba(56, 189, 248, 0.08) inset;
  }
  .icon {
    width: 30px; height: 30px; border-radius: 8px; flex-shrink: 0;
    display: grid; place-items: center;
    background: var(--dg-surface); border: 1px solid var(--dg-border);
    color: var(--dg-accent); font-size: 14px; font-weight: 700;
  }
  .row.kind-decision .icon { color: #f5a642; border-color: rgba(245, 166, 66, 0.42); }
  .row.kind-tab .icon { color: var(--dg-accent); border-color: rgba(56, 189, 248, 0.36); }
  .row.kind-session .icon { color: #a78bfa; border-color: rgba(167, 139, 250, 0.36); }
  .row.kind-app .icon { color: #34d399; border-color: rgba(52, 211, 153, 0.34); }
  .meta { flex: 1; min-width: 0; }
  .title {
    font-size: 13.5px; font-weight: 600; color: var(--dg-ink);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .subtitle {
    margin-top: 2px;
    font: 400 11.5px/1.3 "JetBrains Mono", Consolas, monospace;
    color: var(--dg-dim);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .badge {
    flex-shrink: 0;
    padding: 3px 8px; border-radius: 999px;
    background: var(--dg-surface); border: 1px solid var(--dg-border);
    color: var(--dg-accent);
    font: 700 10px/1.2 "JetBrains Mono", Consolas, monospace;
    font-variant-numeric: tabular-nums;
    letter-spacing: 0.06em; text-transform: uppercase;
  }
  .row.kind-decision .badge { color: #f5a642; border-color: rgba(245, 166, 66, 0.50); }
  .row.kind-session .badge { color: #c4b5fd; border-color: rgba(139, 92, 246, 0.50); }
  .row.kind-app .badge { color: #6ee7b7; border-color: rgba(52, 211, 153, 0.45); }
  .empty {
    padding: 28px 16px; text-align: center;
    color: var(--dg-dim); font-size: 13px;
  }
  .footer {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 8px 16px;
    background: var(--dg-surface);
    border-top: 1px solid var(--dg-border);
    font: 500 10.5px/1.2 "JetBrains Mono", Consolas, monospace;
    font-variant-numeric: tabular-nums;
    color: var(--dg-muted);
  }
  .keys { display: flex; gap: 12px; align-items: center; }
  .kbd {
    padding: 1px 6px; border-radius: 6px;
    background: var(--dg-elevated); border: 1px solid var(--dg-border); color: var(--dg-ink);
  }
  @media (prefers-reduced-motion: reduce) {
    #radialBtn, .row { transition: none !important; }
    #radialBtn:hover { transform: none; }
  }
  [data-reduce-motion="true"] #radialBtn,
  [data-reduce-motion="true"] .row { transition: none !important; }
  [data-reduce-motion="true"] #radialBtn:hover { transform: none; }
</style>
</head>
<body>
<div id="backdrop">
  <div id="palette" role="dialog" aria-label="Aither Command Center">
    <div class="header">
      <span class="glyph" aria-hidden="true">◈</span>
      <input
        id="q"
        type="text"
        autocomplete="off"
        spellcheck="false"
        placeholder="Search apps, tabs, decisions, commands… (go · agent · chuzz · obscura · tab)"
        autofocus
      />
      <button id="radialBtn" type="button" title="Switch to Quick Radial">✦ Radial</button>
    </div>
    <div class="hintbar">
      <span>Tap Alt+Space: Search · Ctrl+Alt+R / Avatar Right-Click: Radial</span>
      <span class="verbs"><strong>go</strong> · <strong>agent</strong> · <strong>chuzz</strong> · <strong>obscura</strong> · <strong>tab</strong> · <strong>search</strong></span>
    </div>
    <div id="results" role="listbox" aria-label="Search Results"></div>
    <div class="footer">
      <span id="statusText">Ready</span>
      <div class="keys">
        <span><span class="kbd">↑</span><span class="kbd">↓</span> Move</span>
        <span><span class="kbd">↵</span> Run</span>
        <span><span class="kbd">Esc</span> Close</span>
      </div>
    </div>
  </div>
</div>
<script>
(() => {
  const input = document.getElementById("q");
  const listEl = document.getElementById("results");
  const statusEl = document.getElementById("statusText");
  const radialBtn = document.getElementById("radialBtn");
  const backdrop = document.getElementById("backdrop");
  const palette = document.getElementById("palette");

  let items = [];
  let activeIdx = 0;
  let debounceTimer = null;
  let reqSeq = 0;

  function postIpc(payload) {
    if (window.ipc && typeof window.ipc.postMessage === "function") {
      window.ipc.postMessage(JSON.stringify(payload));
    }
  }

  function closePalette() {
    postIpc({ type: "command-center:close" });
  }

  function openRadial() {
    postIpc({ type: "command-center:radial" });
  }

  function runItem(item) {
    if (!item) return;
    postIpc({
      type: "command-center:run",
      cmd: item.cmd || "",
      arg: item.arg === undefined ? null : item.arg,
    });
  }

  function glyphFor(kind) {
    switch (kind) {
      case "decision": return "◔";
      case "tab": return "◈";
      case "bookmark": return "★";
      case "history": return "↺";
      case "app": return "⊞";
      case "session": return "▸";
      case "url": return "↗";
      default: return "✦";
    }
  }

  function clearChildren(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function render() {
    clearChildren(listEl);
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "No matching results.";
      listEl.appendChild(empty);
      statusEl.textContent = "0 results";
      return;
    }

    if (activeIdx >= items.length) activeIdx = 0;
    if (activeIdx < 0) activeIdx = items.length - 1;

    items.forEach((item, idx) => {
      const kind = String(item.kind || "command").replace(/[^a-z0-9_-]/gi, "");
      const row = document.createElement("div");
      row.className = "row kind-" + kind + (idx === activeIdx ? " active" : "");
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", idx === activeIdx ? "true" : "false");

      const icon = document.createElement("div");
      icon.className = "icon";
      icon.textContent = glyphFor(kind);

      const meta = document.createElement("div");
      meta.className = "meta";

      const title = document.createElement("div");
      title.className = "title";
      title.textContent = String(item.title || "");

      const subtitle = document.createElement("div");
      subtitle.className = "subtitle";
      subtitle.textContent = String(item.subtitle || "");

      meta.appendChild(title);
      meta.appendChild(subtitle);

      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = String(item.badge || kind);

      row.appendChild(icon);
      row.appendChild(meta);
      row.appendChild(badge);

      row.addEventListener("mouseenter", () => {
        if (activeIdx !== idx) {
          activeIdx = idx;
          updateActiveHighlight();
        }
      });
      row.addEventListener("click", (ev) => {
        ev.stopPropagation();
        runItem(item);
      });

      listEl.appendChild(row);
    });

    statusEl.textContent = items.length + (items.length === 1 ? " result" : " results");
    ensureActiveVisible();
  }

  function updateActiveHighlight() {
    const children = listEl.children;
    for (let i = 0; i < children.length; i++) {
      const on = i === activeIdx;
      children[i].classList.toggle("active", on);
      children[i].setAttribute("aria-selected", on ? "true" : "false");
    }
    ensureActiveVisible();
  }

  function ensureActiveVisible() {
    const el = listEl.children[activeIdx];
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ block: "nearest" });
    }
  }

  async function fetchSearch(query) {
    const mySeq = ++reqSeq;
    try {
      const resp = await fetch("/api/search?q=" + encodeURIComponent(query), { cache: "no-store" });
      if (!resp.ok) return;
      const data = await resp.json();
      if (mySeq !== reqSeq) return;
      items = Array.isArray(data && data.results) ? data.results : [];
      activeIdx = 0;
      render();
    } catch (_err) {
      if (mySeq !== reqSeq) return;
      statusEl.textContent = "Search unavailable";
    }
  }

  function scheduleSearch() {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      fetchSearch(input.value);
    }, 45);
  }

  input.addEventListener("input", scheduleSearch);

  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      closePalette();
      return;
    }
    if (e.key === "ArrowDown" || (e.ctrlKey && e.key.toLowerCase() === "n")) {
      e.preventDefault();
      if (items.length) {
        activeIdx = (activeIdx + 1) % items.length;
        updateActiveHighlight();
      }
      return;
    }
    if (e.key === "ArrowUp" || (e.ctrlKey && e.key.toLowerCase() === "p")) {
      e.preventDefault();
      if (items.length) {
        activeIdx = (activeIdx - 1 + items.length) % items.length;
        updateActiveHighlight();
      }
      return;
    }
    if (e.key === "Home") {
      e.preventDefault();
      if (items.length) {
        activeIdx = 0;
        updateActiveHighlight();
      }
      return;
    }
    if (e.key === "End") {
      e.preventDefault();
      if (items.length) {
        activeIdx = items.length - 1;
        updateActiveHighlight();
      }
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      if (items[activeIdx]) runItem(items[activeIdx]);
    }
  });

  window.addEventListener("focus", () => {
    input.focus();
  });

  radialBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    openRadial();
  });

  palette.addEventListener("click", (e) => e.stopPropagation());
  backdrop.addEventListener("click", () => closePalette());

  window.__aitherDispatch = (ch, payload) => {
    if (ch === "command-center:open" || ch === "command-center:focus") {
      if (payload && typeof payload.query === "string") {
        input.value = payload.query;
      } else {
        input.value = "";
      }
      input.focus();
      input.select();
      fetchSearch(input.value);
    }
  };

  input.focus();
  fetchSearch("");
})();
</script>
</body>
</html>"#;

#[cfg(test)]
mod tests {
    use super::*;
    use crate::browser_engines::{BookmarkEntry, HistoryEntry};

    fn sample_tabs() -> Vec<BrowserTabMeta> {
        vec![
            BrowserTabMeta {
                id: 1,
                url: "https://app.aitherium.com/one".to_string(),
                title: "AitherOne Workspace".to_string(),
                profile: "human".to_string(),
            },
            BrowserTabMeta {
                id: 42,
                url: "https://github.com/Aitherium/AitherOS".to_string(),
                title: "AitherOS Repository — GitHub".to_string(),
                profile: "agent".to_string(),
            },
        ]
    }

    fn sample_decisions() -> Vec<Value> {
        vec![
            json!({
                "id": "dec-1",
                "title": "Approve Production Deploy",
                "summary": "Release awdesk-shell v0.7.0 to workstation fleet",
                "agent": "atlas",
                "status": "waiting",
                "urgent": true
            }),
            json!({
                "id": "dec-2",
                "title": "Old Answered Card",
                "summary": "Already handled",
                "agent": "lyra",
                "status": "answered",
                "urgent": false
            }),
        ]
    }

    fn sample_apps() -> Value {
        json!([
            {
                "name": "Visual Studio Code",
                "label": "Visual Studio Code",
                "kind": "lnk",
                "target": "C:\\Users\\demo\\AppData\\Local\\Programs\\Microsoft VS Code\\Code.exe",
                "category": "Installed App"
            },
            {
                "name": "Blender 5.2",
                "label": "Blender 5.2",
                "kind": "lnk",
                "target": "C:\\Program Files\\Blender Foundation\\Blender 5.2\\blender.exe",
                "category": "Installed App"
            }
        ])
    }

    fn sample_sessions() -> Value {
        json!({
            "ok": true,
            "sessions": [
                {
                    "id": "sess-99",
                    "title": "cargo-build-release",
                    "lane": "wsl",
                    "status": "running",
                    "cwd": "/var/mnt/d/aitheros-ui/desktop/awdesk-shell",
                    "daemon": "http://127.0.0.1:8362"
                }
            ],
            "count": 1
        })
    }

    fn sample_library() -> BrowserLibrary {
        BrowserLibrary {
            default_engine: "webview2".to_string(),
            bookmarks: vec![BookmarkEntry {
                url: "https://docs.rs/wry".to_string(),
                title: "wry Rust WebView Docs".to_string(),
                added_at: 100,
            }],
            history: vec![HistoryEntry {
                url: "https://crates.io/crates/tiny_http".to_string(),
                title: "tiny_http crate".to_string(),
                visited_at: 200,
                profile: "human".to_string(),
            }],
        }
    }

    #[test]
    fn empty_query_returns_decisions_tabs_and_quick_actions() {
        let res = search_everything_with_library(
            "",
            &sample_apps(),
            &sample_tabs(),
            &sample_decisions(),
            &sample_sessions(),
            &sample_library(),
        );
        assert_eq!(res["ok"], true);
        assert_eq!(res["query"], "");
        let rows = res["results"].as_array().expect("results array");
        assert!(!rows.is_empty());
        assert!(rows.len() <= MAX_RESULTS);

        // Waiting decision is first; answered decision is excluded
        assert_eq!(rows[0]["kind"], "decision");
        assert_eq!(rows[0]["title"], "Approve Production Deploy");
        assert!(!rows.iter().any(|r| r["title"] == "Old Answered Card"));

        // Open tabs included with browser.switch
        assert!(rows.iter().any(|r| r["kind"] == "tab" && r["cmd"] == "browser.switch" && r["arg"] == 42));

        // All 7 curated quick actions present
        for expected in [
            "Open AitherBrowser",
            "Launch Chuzz",
            "Start Obscura",
            "Mission Control",
            "AitherMesh",
            "Freeze-Frame Snip",
            "Open Radial",
        ] {
            assert!(
                rows.iter().any(|r| r["title"] == expected),
                "missing quick action: {expected}"
            );
        }
    }

    #[test]
    fn verbs_go_agent_chuzz_obscura_search_and_bare_domain() {
        let apps = sample_apps();
        let tabs = sample_tabs();
        let decs = sample_decisions();
        let sess = sample_sessions();
        let lib = sample_library();

        let r_go = search_everything_with_library("go github.com", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_go["results"][0]["title"], "Open https://github.com in AitherBrowser");
        assert_eq!(r_go["results"][0]["cmd"], "browser.open");
        assert_eq!(r_go["results"][0]["arg"], "https://github.com");

        let r_bare = search_everything_with_library("github.com", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_bare["results"][0]["title"], "Open https://github.com in AitherBrowser");
        assert_eq!(r_bare["results"][0]["cmd"], "browser.open");
        assert_eq!(r_bare["results"][0]["arg"], "https://github.com");

        let r_agent = search_everything_with_library("agent example.com/app", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_agent["results"][0]["title"], "Open https://example.com/app in Isolated Agent Tab");
        assert_eq!(r_agent["results"][0]["cmd"], "browser.agent-open");
        assert_eq!(r_agent["results"][0]["arg"], "https://example.com/app");

        let r_chuzz = search_everything_with_library("chuzz https://openaw.org", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_chuzz["results"][0]["title"], "Open https://openaw.org in Chuzz (Rust/Blitz)");
        assert_eq!(r_chuzz["results"][0]["cmd"], "chuzz.open");
        assert_eq!(r_chuzz["results"][0]["arg"], "https://openaw.org");

        let r_obs = search_everything_with_library("obscura aitherium.com", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_obs["results"][0]["title"], "Navigate Obscura Stealth to https://aitherium.com");
        assert_eq!(r_obs["results"][0]["cmd"], "obscura.navigate");
        assert_eq!(r_obs["results"][0]["arg"], "https://aitherium.com");

        let r_search = search_everything_with_library("search rust wry", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_search["results"][0]["cmd"], "browser.open");
        assert_eq!(r_search["results"][0]["arg"], "https://duckduckgo.com/?q=rust%20wry");

        let r_local = search_everything_with_library("127.0.0.1:9446", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_local["results"][0]["cmd"], "browser.open");
        assert_eq!(r_local["results"][0]["arg"], "http://127.0.0.1:9446");

        let r_pub = search_everything("zen", &apps, &tabs, &decs, &sess);
        assert_eq!(r_pub["ok"], true);
        assert!(r_pub["results"]
            .as_array()
            .unwrap()
            .iter()
            .any(|row| row["cmd"] == "shell.zen"));
    }

    #[test]
    fn verb_tab_fuzzy_matches_open_tabs() {
        let apps = sample_apps();
        let tabs = sample_tabs();
        let decs = sample_decisions();
        let sess = sample_sessions();
        let lib = sample_library();

        let r = search_everything_with_library("tab github", &apps, &tabs, &decs, &sess, &lib);
        let rows = r["results"].as_array().unwrap();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0]["kind"], "tab");
        assert_eq!(rows[0]["cmd"], "browser.switch");
        assert_eq!(rows[0]["arg"], 42);

        let r_all = search_everything_with_library("tab", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_all["results"].as_array().unwrap().len(), 2);
    }

    #[test]
    fn fuzzy_scoring_across_apps_tabs_decisions_sessions_library_and_commands() {
        let apps = sample_apps();
        let tabs = sample_tabs();
        let decs = sample_decisions();
        let sess = sample_sessions();
        let lib = sample_library();

        // App match
        let r_app = search_everything_with_library("blender", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_app["results"][0]["kind"], "app");
        assert_eq!(r_app["results"][0]["cmd"], "app.launch");
        assert_eq!(r_app["results"][0]["title"], "Blender 5.2");

        // Decision match
        let r_dec = search_everything_with_library("production deploy", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_dec["results"][0]["kind"], "decision");
        assert_eq!(r_dec["results"][0]["cmd"], "inbox.open");

        // Bookmark match
        let r_bm = search_everything_with_library("wry docs", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_bm["results"][0]["kind"], "bookmark");
        assert_eq!(r_bm["results"][0]["arg"], "https://docs.rs/wry");

        // History match
        let r_hist = search_everything_with_library("tiny_http", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_hist["results"][0]["kind"], "history");
        assert_eq!(r_hist["results"][0]["arg"], "https://crates.io/crates/tiny_http");

        // Harness session match
        let r_sess = search_everything_with_library("cargo-build", &apps, &tabs, &decs, &sess, &lib);
        assert_eq!(r_sess["results"][0]["kind"], "session");
        assert_eq!(r_sess["results"][0]["cmd"], "shell.harness");

        // Built-in Desk & OS Tier commands
        for (q, expected_cmd) in [
            ("hearth", "shell.tier.hearth"),
            ("aitheros", "shell.tier.aitheros"),
            ("uprizeos", "shell.tier.uprizeos"),
            ("fairies", "shell.tier.fairies"),
            ("zen", "shell.zen"),
            ("command cockpit", "shell.command"),
            ("standard desktop", "shell.standard"),
            ("radial", "radial.open"),
            ("snip", "snip.region"),
            ("terminal", "terminal.open"),
            ("files", "files.open"),
            ("mesh", "mesh.open"),
            ("mission control", "settings.open"),
            ("stay awake", "power.stay-awake"),
            ("lock", "power.lock"),
            ("sleep", "power.sleep"),
            ("avatar", "display.mode.avatar"),
            ("fairy", "display.mode.fairy"),
            ("both", "display.mode.both"),
            ("swarm", "display.mode.swarm"),
        ] {
            let r = search_everything_with_library(q, &apps, &tabs, &decs, &sess, &lib);
            let rows = r["results"].as_array().unwrap();
            assert!(
                rows.iter().any(|row| row["kind"] == "command" && row["cmd"] == expected_cmd),
                "query {q:?} did not match expected command {expected_cmd}"
            );
        }

        // Verify result cap <= 16
        let many_apps = Value::Array(
            (0..40)
                .map(|i| json!({ "name": format!("TestApp {i}"), "target": format!("C:\\app{i}.exe") }))
                .collect(),
        );
        let r_cap = search_everything_with_library("TestApp", &many_apps, &tabs, &decs, &sess, &lib);
        assert!(r_cap["results"].as_array().unwrap().len() <= MAX_RESULTS);
    }

    #[test]
    fn extract_query_param_decodes_percent_and_plus() {
        assert_eq!(
            extract_query_param("/api/search?q=go%20github.com%2Faither&limit=10", "q"),
            "go github.com/aither"
        );
        assert_eq!(
            extract_query_param("/api/search?foo=1&q=mission+control", "q"),
            "mission control"
        );
        assert_eq!(extract_query_param("/api/search", "q"), "");
    }

    #[test]
    fn command_center_html_is_xss_safe_and_complete() {
        let html = AITHER_COMMAND_CENTER_HTML;
        assert!(html.contains("/api/search?q="));
        assert!(html.contains("command-center:run"));
        assert!(html.contains("command-center:close"));
        assert!(html.contains("command-center:radial"));
        assert!(html.contains("✦ Radial"));
        assert!(html.contains("Tap Alt+Space: Search · Ctrl+Alt+R / Avatar Right-Click: Radial"));
        assert!(html.contains("document.createElement"));
        assert!(html.contains("textContent"));
        assert!(html.contains("#07080b"));
        assert!(html.contains("#0c0e13"));
        assert!(html.contains("#38bdf8"));
        assert!(html.contains(":focus-visible"));
        assert!(html.contains("prefers-reduced-motion: reduce"));
        assert!(html.contains("data-reduce-motion=\"true\""));
        assert!(!html.contains("-apple-system"));
        assert!(!html.contains("#64748b"));
        assert!(!html.to_ascii_lowercase().contains("aether"));

        // Strictly forbid unsafe HTML sinks
        assert!(!html.contains("innerHTML"));
        assert!(!html.contains("outerHTML"));
        assert!(!html.contains("insertAdjacentHTML"));
        assert!(!html.contains("document.write"));
    }
}
