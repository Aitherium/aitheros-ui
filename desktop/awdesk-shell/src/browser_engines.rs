/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native zero-Electron browser engine bridges & persistent browser library (`awdesk-shell` v0.6.0):
//! - Obscura MCP loopback bridge (`:3000`, JSON-RPC 2.0 with zero `Origin` header)
//! - Chuzz native Rust/Blitz bridge (`chuzz-gui`, `chuzz-headless`, `chuzz-agent`, `chuzz-control`)
//! - Persistent Bookmarks, History, Downloads & Engine settings (`~/.aither/browser-library.json`)
//! - Native `aither://` internal pages (`/aither-page/bookmarks`, `/aither-page/history`, `/aither-page/engines`)

use crate::daemon::{aither_home, now_unix};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs;
use std::net::{TcpStream, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

const DEFAULT_OBSCURA_URL: &str = "http://127.0.0.1:3000";
const MCP_PROTOCOL_VERSION: &str = "2024-11-05";

static OBSCURA_RPC_ID: AtomicU64 = AtomicU64::new(1);

const ALLOWED_OBSCURA_TOOLS: &[&str] = &[
    "browser_navigate",
    "browser_snapshot",
    "browser_markdown",
    "browser_links",
    "browser_interactive_elements",
    "browser_click",
    "browser_fill",
    "browser_type",
    "browser_press_key",
    "browser_select_option",
    "browser_scroll",
    "browser_evaluate",
    "browser_wait_for",
    "browser_wait_for_text",
    "browser_network_requests",
    "browser_console_messages",
    "browser_tab_new",
    "browser_tab_list",
    "browser_tab_switch",
    "browser_tab_close",
    "browser_screenshot",
    "browser_back",
    "browser_forward",
    "browser_reload",
    "browser_close",
];

pub fn is_web_url(raw: &str) -> bool {
    let s = raw.trim().to_ascii_lowercase();
    s.starts_with("http://") || s.starts_with("https://")
}

// ---------------------------------------------------------------------------
// 1. Native Rust Obscura MCP Bridge (:3000)
// ---------------------------------------------------------------------------

pub fn obscura_base_url() -> String {
    std::env::var("AWDESK_OBSCURA_URL")
        .or_else(|_| std::env::var("OBSCURA_MCP_URL"))
        .ok()
        .map(|s| s.trim().trim_end_matches('/').to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| DEFAULT_OBSCURA_URL.to_string())
}

fn obscura_rpc(base: &str, method: &str, params: Value, timeout_ms: u64) -> Result<Value, String> {
    let id = OBSCURA_RPC_ID.fetch_add(1, Ordering::Relaxed);
    let body = json!({
        "jsonrpc": "2.0",
        "id": id,
        "method": method,
        "params": params,
    });
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_millis(timeout_ms.min(4000)))
        .timeout(Duration::from_millis(timeout_ms))
        .build();
    let url = format!("{base}/mcp");
    let resp = agent
        .post(&url)
        .set("Content-Type", "application/json")
        .set("Accept", "application/json, text/event-stream")
        .send_json(body)
        .map_err(|e| format!("obscura transport error: {e}"))?;

    let v: Value = resp
        .into_json()
        .map_err(|e| format!("obscura non-JSON response: {e}"))?;
    if let Some(err) = v.get("error") {
        let msg = err
            .get("message")
            .and_then(|x| x.as_str())
            .map(|s| s.to_string())
            .unwrap_or_else(|| err.to_string());
        return Err(format!("obscura RPC error: {msg}"));
    }
    Ok(v.get("result").cloned().unwrap_or_else(|| json!({})))
}

fn obscura_init(base: &str, timeout_ms: u64) -> Result<(), String> {
    let _ = obscura_rpc(
        base,
        "initialize",
        json!({
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": { "name": "awdesk-shell-rust", "version": env!("CARGO_PKG_VERSION") }
        }),
        timeout_ms,
    )?;
    Ok(())
}

fn obscura_call_raw(base: &str, tool: &str, args: Value, timeout_ms: u64) -> Result<Value, String> {
    obscura_init(base, timeout_ms.min(3000))?;
    let result = obscura_rpc(
        base,
        "tools/call",
        json!({ "name": tool, "arguments": args }),
        timeout_ms,
    )?;
    let mut text = String::new();
    let mut png: Option<String> = None;
    if let Some(arr) = result.get("content").and_then(|x| x.as_array()) {
        for item in arr {
            match item.get("type").and_then(|x| x.as_str()) {
                Some("text") => {
                    if let Some(t) = item.get("text").and_then(|x| x.as_str()) {
                        text.push_str(t);
                    }
                }
                Some("image") => {
                    if png.is_none() {
                        png = item
                            .get("data")
                            .and_then(|x| x.as_str())
                            .map(|s| s.to_string());
                    }
                }
                _ => {}
            }
        }
    }
    if result.get("isError").and_then(|x| x.as_bool()).unwrap_or(false) {
        return Ok(json!({
            "ok": false,
            "error": if text.is_empty() { format!("obscura {tool} failed") } else { text },
            "engine": "obscura"
        }));
    }
    let mut out = json!({
        "ok": true,
        "text": text,
        "engine": "obscura"
    });
    if let Some(img) = png {
        out["png"] = json!(img);
    }
    Ok(out)
}

fn parse_obscura_tabs(text: &str) -> Vec<Value> {
    let mut tabs = Vec::new();
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let active = trimmed.starts_with('*');
        let body = if active {
            trimmed.trim_start_matches('*').trim()
        } else {
            trimmed
        };
        let mut parts = body.splitn(3, char::is_whitespace);
        let tab_id = parts.next().unwrap_or("");
        let url = parts.next().unwrap_or("");
        let title = parts.next().unwrap_or("").trim().trim_matches('"');
        if tab_id.starts_with("tab-") && !url.is_empty() {
            let id_num = tab_id
                .trim_start_matches("tab-")
                .parse::<u64>()
                .unwrap_or((tabs.len() + 1) as u64);
            tabs.push(json!({
                "id": id_num,
                "tabId": tab_id,
                "by": "agent",
                "active": active,
                "agentTarget": active,
                "url": url,
                "title": title,
            }));
        }
    }
    tabs
}

pub fn resolve_obscura_bin() -> Option<PathBuf> {
    let home = user_home();
    let extras = vec![
        std::env::var("OBSCURA_BIN").map(PathBuf::from).unwrap_or_default(),
        home.join(".local").join("bin").join("obscura"),
        #[cfg(windows)]
        PathBuf::from(r"C:\AitherOS-Data\obscura\obscura.exe"),
    ];
    find_executable(&["obscura"], &extras)
}

pub fn obscura_start() -> Value {
    let base = obscura_base_url();
    if obscura_init(&base, 1200).is_ok() {
        return json!({ "ok": true, "alreadyRunning": true, "url": base });
    }
    let Some(bin) = resolve_obscura_bin() else {
        let hint = if cfg!(windows) {
            r"obscura binary not found (install C:\AitherOS-Data\obscura\obscura.exe or ~/.local/bin/obscura)"
        } else {
            "obscura binary not found (install ~/.local/bin/obscura or add obscura to PATH)"
        };
        return json!({
            "ok": false,
            "error": hint
        });
    };
    let mut cmd = Command::new(&bin);
    cmd.args([
        "mcp",
        "--http",
        "--host",
        "127.0.0.1",
        "--port",
        "3000",
        "--stealth",
        "--platform",
        if cfg!(windows) { "windows" } else { "linux" },
    ])
    .stdin(Stdio::null())
    .stdout(Stdio::null())
    .stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    match cmd.spawn() {
        Ok(child) => json!({
            "ok": true,
            "started": true,
            "binary": bin.to_string_lossy(),
            "pid": child.id(),
            "url": base
        }),
        Err(e) => json!({ "ok": false, "error": format!("obscura launch failed: {e}") }),
    }
}

fn obscura_tcp_preflight(base: &str, timeout_ms: u64) -> Result<(), String> {
    let trimmed = base.trim();
    let (default_port, rest) = if let Some(s) = trimmed.strip_prefix("https://") {
        (443u16, s)
    } else if let Some(s) = trimmed.strip_prefix("http://") {
        (80u16, s)
    } else {
        (3000u16, trimmed)
    };
    let authority = rest.split('/').next().unwrap_or("").trim();
    if authority.is_empty() {
        return Err("invalid obscura URL".to_string());
    }
    let host_port = if authority.starts_with('[') {
        if authority.contains("]:") {
            authority.to_string()
        } else {
            format!("{authority}:{default_port}")
        }
    } else if authority.contains(':') {
        authority.to_string()
    } else {
        format!("{authority}:{default_port}")
    };
    let addr = host_port
        .to_socket_addrs()
        .map_err(|e| format!("obscura resolve error: {e}"))?
        .next()
        .ok_or_else(|| "obscura resolve produced no address".to_string())?;
    TcpStream::connect_timeout(&addr, Duration::from_millis(timeout_ms))
        .map(|_| ())
        .map_err(|e| format!("obscura tcp preflight failed: {e}"))
}

pub fn obscura_status() -> Value {
    let base = obscura_base_url();
    let bin_str = resolve_obscura_bin()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();
    if let Err(err) = obscura_tcp_preflight(&base, 250) {
        return json!({
            "ok": true,
            "reachable": false,
            "installed": !bin_str.is_empty(),
            "binary": bin_str,
            "url": base,
            "toolsCount": 0,
            "tabs": [],
            "error": err,
        });
    }
    if let Err(err) = obscura_init(&base, 500) {
        return json!({
            "ok": true,
            "reachable": false,
            "installed": !bin_str.is_empty(),
            "binary": bin_str,
            "url": base,
            "toolsCount": 0,
            "tabs": [],
            "error": err,
        });
    }
    let tools_count = obscura_rpc(&base, "tools/list", json!({}), 800)
        .ok()
        .and_then(|v| v.get("tools").and_then(|t| t.as_array()).map(|a| a.len()))
        .unwrap_or(0);
    let tabs = obscura_call_raw(&base, "browser_tab_list", json!({}), 800)
        .ok()
        .and_then(|v| {
            if v.get("ok").and_then(|x| x.as_bool()).unwrap_or(false) {
                v.get("text")
                    .and_then(|x| x.as_str())
                    .map(parse_obscura_tabs)
            } else {
                None
            }
        })
        .unwrap_or_default();
    json!({
        "ok": true,
        "reachable": true,
        "installed": !bin_str.is_empty(),
        "binary": bin_str,
        "url": base,
        "toolsCount": tools_count,
        "tabs": tabs,
    })
}

pub fn obscura_call(tool: &str, args: Value) -> Value {
    let name = tool.trim();
    if !ALLOWED_OBSCURA_TOOLS.contains(&name) {
        return json!({
            "ok": false,
            "error": format!("obscura tool not allowed: {name}"),
            "engine": "obscura"
        });
    }
    let base = obscura_base_url();
    if obscura_init(&base, 1200).is_err() && resolve_obscura_bin().is_some() {
        let _ = obscura_start();
        std::thread::sleep(Duration::from_millis(1200));
    }
    match obscura_call_raw(&base, name, args, 25_000) {
        Ok(v) => v,
        Err(e) => json!({ "ok": false, "error": e, "engine": "obscura" }),
    }
}

pub fn obscura_sync_session(state: Value) -> Value {
    let base = obscura_base_url();
    if obscura_init(&base, 1200).is_err() && resolve_obscura_bin().is_some() {
        let _ = obscura_start();
        std::thread::sleep(Duration::from_millis(1200));
    }
    let payload = if state.get("state").is_some() {
        state
    } else {
        json!({ "state": state })
    };
    match obscura_call_raw(&base, "browser_set_storage_state", payload, 15_000) {
        Ok(v) => v,
        Err(e) => json!({ "ok": false, "error": e, "engine": "obscura" }),
    }
}

// ---------------------------------------------------------------------------
// 2. Native Rust Chuzz Bridge (chuzz-gui, chuzz-headless, chuzz-agent, chuzz-control)
// ---------------------------------------------------------------------------

fn find_executable(names: &[&str], extras: &[PathBuf]) -> Option<PathBuf> {
    let mut cands: Vec<PathBuf> = Vec::new();
    for p in extras {
        if !p.as_os_str().is_empty() {
            cands.push(p.clone());
            #[cfg(windows)]
            if p.extension().is_none() {
                cands.push(p.with_extension("exe"));
            }
        }
    }
    if let Ok(path_env) = std::env::var("PATH") {
        let sep = if cfg!(windows) { ';' } else { ':' };
        for dir in path_env.split(sep).filter(|s| !s.is_empty()) {
            for name in names {
                cands.push(Path::new(dir).join(name));
                #[cfg(windows)]
                if !name.ends_with(".exe") {
                    cands.push(Path::new(dir).join(format!("{name}.exe")));
                }
            }
        }
    }
    cands.into_iter().find(|p| p.is_file())
}

fn user_home() -> PathBuf {
    #[cfg(windows)]
    if let Ok(p) = std::env::var("USERPROFILE") {
        return PathBuf::from(p);
    }
    if let Ok(p) = std::env::var("HOME") {
        return PathBuf::from(p);
    }
    PathBuf::from(".")
}

fn resolve_chuzz_bins() -> (Option<PathBuf>, Option<PathBuf>, Option<PathBuf>) {
    let home = user_home();
    let gui_extras = vec![
        std::env::var("CHUZZ_GUI_BIN").map(PathBuf::from).unwrap_or_default(),
        home.join(".local").join("bin").join("chuzz-gui"),
        #[cfg(windows)]
        PathBuf::from(r"C:\AitherOS-Data\chuzz\chuzz-gui.exe"),
        home.join("dev").join("chuzz").join("target-gui").join("release").join("chuzz-gui"),
        home.join("dev").join("chuzz").join("target").join("release").join("chuzz-gui"),
    ];
    let gui = find_executable(&["chuzz-gui", "chuzz"], &gui_extras);

    let headless_extras = vec![
        std::env::var("CHUZZ_HEADLESS_BIN").map(PathBuf::from).unwrap_or_default(),
        home.join(".local").join("bin").join("chuzz-headless"),
        #[cfg(windows)]
        PathBuf::from(r"C:\AitherOS-Data\chuzz\chuzz-headless.exe"),
        home.join("dev").join("chuzz").join("target").join("release").join("chuzz-headless"),
    ];
    let headless = find_executable(&["chuzz-headless"], &headless_extras);

    let agent_extras = vec![
        std::env::var("CHUZZ_AGENT_BIN").map(PathBuf::from).unwrap_or_default(),
        home.join(".local").join("bin").join("chuzz-agent"),
        #[cfg(windows)]
        PathBuf::from(r"C:\AitherOS-Data\chuzz\chuzz-agent.exe"),
        home.join("dev").join("chuzz").join("target").join("release").join("chuzz-agent"),
    ];
    let agent = find_executable(&["chuzz-agent"], &agent_extras);
    (gui, headless, agent)
}

fn discover_chuzz_instances() -> Vec<Value> {
    let mut dirs = Vec::new();
    if let Ok(d) = std::env::var("CHUZZ_CONTROL_DIR") {
        if !d.trim().is_empty() {
            dirs.push(PathBuf::from(d));
        }
    }
    if let Ok(d) = std::env::var("XDG_RUNTIME_DIR") {
        if !d.trim().is_empty() {
            dirs.push(PathBuf::from(d).join("chuzz-control"));
        }
    }
    dirs.push(std::env::temp_dir().join("chuzz-control"));

    let mut out = Vec::new();
    for dir in dirs {
        let Ok(rd) = fs::read_dir(&dir) else {
            continue;
        };
        for entry in rd.flatten() {
            let name = entry.file_name().to_string_lossy().to_ascii_lowercase();
            if !(name.starts_with("chuzz-") && name.ends_with(".json")) {
                continue;
            }
            if let Ok(raw) = fs::read_to_string(entry.path()) {
                if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                    out.push(json!({
                        "file": entry.path().to_string_lossy(),
                        "pid": v.get("pid").cloned().unwrap_or(Value::Null),
                        "socket": v.get("socket").or_else(|| v.get("socket_path")).and_then(|x| x.as_str()).unwrap_or(""),
                        "addr": v.get("addr").or_else(|| v.get("tcp")).and_then(|x| x.as_str()).unwrap_or(""),
                        "version": v.get("version").and_then(|x| x.as_str()).unwrap_or(""),
                    }));
                }
            }
        }
    }
    out
}

pub fn chuzz_status() -> Value {
    let (gui, headless, agent) = resolve_chuzz_bins();
    let instances = discover_chuzz_instances();
    let installed = gui.is_some() || headless.is_some() || agent.is_some();
    json!({
        "ok": true,
        "engine": "chuzz",
        "installed": installed,
        "running": !instances.is_empty(),
        "binaries": {
            "gui": gui.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
            "headless": headless.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
            "agent": agent.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        },
        "instances": instances,
    })
}

pub fn chuzz_open(url: &str, compare_engines: bool) -> Value {
    let (gui, _, _) = resolve_chuzz_bins();
    let Some(bin) = gui else {
        let hint = if cfg!(windows) {
            r"chuzz-gui binary not found (install chuzz-gui in PATH, ~/.local/bin, or C:\AitherOS-Data\chuzz\chuzz-gui.exe)"
        } else {
            "chuzz-gui binary not found (install chuzz-gui in PATH or ~/.local/bin/chuzz-gui)"
        };
        return json!({
            "ok": false,
            "error": hint
        });
    };
    let clean_raw = url.trim();
    if !clean_raw.is_empty() && !is_web_url(clean_raw) {
        return json!({ "ok": false, "error": "chuzz only opens http(s) URLs" });
    }
    // Chuzz (Blitz) is a pure-Rust static/HTML engine; default empty launches or internal
    // JS-driven `/aither-page/` URLs to a real live page so Chuzz never opens as a 0B blank window.
    let target_url = if clean_raw.is_empty()
        || clean_raw.to_ascii_lowercase().contains("/aither-page/")
    {
        "https://www.openaw.org"
    } else {
        clean_raw
    };
    let mut cmd = Command::new(&bin);
    cmd.env("AWNIX_BROWSER_REENTRY", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    if compare_engines {
        cmd.arg("--compare-engines");
    }
    cmd.arg(target_url);
    match cmd.spawn() {
        Ok(child) => json!({
            "ok": true,
            "launched": true,
            "binary": bin.to_string_lossy(),
            "url": json!(target_url),
            "pid": child.id(),
        }),
        Err(e) => json!({ "ok": false, "error": format!("chuzz-gui launch failed: {e}") }),
    }
}

pub fn chuzz_render(url: &str, mode: &str) -> Value {
    let clean = url.trim();
    if !is_web_url(clean) {
        return json!({ "ok": false, "error": "chuzz render requires an http(s) URL" });
    }
    let (_, headless, agent) = resolve_chuzz_bins();
    let Some(bin) = headless.or(agent) else {
        return json!({ "ok": false, "error": "chuzz-headless binary not found" });
    };
    let safe_mode = match mode.trim().to_ascii_lowercase().as_str() {
        "html" => "html",
        "dom" => "dom",
        "markdown" => "markdown",
        _ => "text",
    };
    let mut cmd = Command::new(&bin);
    if safe_mode == "html" {
        cmd.arg("--dump-dom");
    }
    cmd.arg(clean).stdin(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    match cmd.output() {
        Ok(out) if out.status.success() => {
            let mut text = String::from_utf8_lossy(&out.stdout).to_string();
            if text.len() > 120_000 {
                text.truncate(120_000);
            }
            json!({
                "ok": true,
                "engine": "chuzz",
                "mode": safe_mode,
                "url": clean,
                "content": text,
            })
        }
        Ok(out) => {
            let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
            json!({
                "ok": false,
                "engine": "chuzz",
                "url": clean,
                "error": if err.is_empty() { format!("chuzz exited with {:?}", out.status.code()) } else { err },
            })
        }
        Err(e) => json!({ "ok": false, "engine": "chuzz", "url": clean, "error": format!("chuzz render failed: {e}") }),
    }
}

// ---------------------------------------------------------------------------
// 3. Persistent Browser Library (Bookmarks, History, Downloads, Default Engine)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BookmarkEntry {
    pub url: String,
    pub title: String,
    pub added_at: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HistoryEntry {
    pub url: String,
    pub title: String,
    pub visited_at: u64,
    pub profile: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BrowserLibrary {
    #[serde(default = "default_engine")]
    pub default_engine: String,
    #[serde(default)]
    pub bookmarks: Vec<BookmarkEntry>,
    #[serde(default)]
    pub history: Vec<HistoryEntry>,
}

fn default_engine() -> String {
    "webview2".to_string()
}

impl Default for BrowserLibrary {
    fn default() -> Self {
        Self {
            default_engine: default_engine(),
            bookmarks: vec![
                BookmarkEntry {
                    url: "https://www.openaw.org".to_string(),
                    title: "openAW".to_string(),
                    added_at: 0,
                },
                BookmarkEntry {
                    url: "https://aitherium.com/agents".to_string(),
                    title: "AGY Hub".to_string(),
                    added_at: 0,
                },
                BookmarkEntry {
                    url: "https://eusyra.com".to_string(),
                    title: "Eusyra (Iris)".to_string(),
                    added_at: 0,
                },
                BookmarkEntry {
                    url: "https://app.aitherium.com/one".to_string(),
                    title: "AitherOne".to_string(),
                    added_at: 0,
                },
                BookmarkEntry {
                    url: "http://127.0.0.1:9446".to_string(),
                    title: "Mission Control".to_string(),
                    added_at: 0,
                },
            ],
            history: Vec::new(),
        }
    }
}

fn library_path() -> PathBuf {
    aither_home().join("browser-library.json")
}

pub fn load_library() -> BrowserLibrary {
    let p = library_path();
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(lib) = serde_json::from_str::<BrowserLibrary>(&raw) {
            return lib;
        }
    }
    BrowserLibrary::default()
}

pub fn save_library(lib: &BrowserLibrary) {
    let p = library_path();
    if let Some(parent) = p.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(bytes) = serde_json::to_vec_pretty(lib) {
        let _ = fs::write(&p, bytes);
    }
}

pub fn toggle_bookmark(url: &str, title: &str) -> (bool, BrowserLibrary) {
    let mut lib = load_library();
    let clean = url.trim();
    if clean.is_empty() {
        return (false, lib);
    }
    if let Some(pos) = lib.bookmarks.iter().position(|b| b.url == clean) {
        lib.bookmarks.remove(pos);
        save_library(&lib);
        (false, lib)
    } else {
        lib.bookmarks.insert(
            0,
            BookmarkEntry {
                url: clean.to_string(),
                title: if title.trim().is_empty() {
                    clean.to_string()
                } else {
                    title.trim().to_string()
                },
                added_at: now_unix(),
            },
        );
        if lib.bookmarks.len() > 250 {
            lib.bookmarks.truncate(250);
        }
        save_library(&lib);
        (true, lib)
    }
}

pub fn remove_bookmark(url: &str) -> BrowserLibrary {
    let mut lib = load_library();
    lib.bookmarks.retain(|b| b.url != url.trim());
    save_library(&lib);
    lib
}

pub fn record_history(url: &str, title: &str, profile: &str) {
    let clean = url.trim();
    if clean.is_empty()
        || clean.to_ascii_lowercase().starts_with("aither://")
        || (clean.starts_with("http://127.0.0.1") && clean.contains("/aither-page/"))
    {
        return;
    }
    let mut lib = load_library();
    lib.history.retain(|h| h.url != clean);
    lib.history.insert(
        0,
        HistoryEntry {
            url: clean.to_string(),
            title: if title.trim().is_empty() {
                clean.to_string()
            } else {
                title.trim().to_string()
            },
            visited_at: now_unix(),
            profile: profile.to_string(),
        },
    );
    if lib.history.len() > 400 {
        lib.history.truncate(400);
    }
    save_library(&lib);
}

pub fn clear_history() -> BrowserLibrary {
    let mut lib = load_library();
    lib.history.clear();
    save_library(&lib);
    lib
}

pub fn set_default_engine(engine: &str) -> BrowserLibrary {
    let mut lib = load_library();
    let clean = match engine.trim().to_ascii_lowercase().as_str() {
        "chuzz" => "chuzz",
        "obscura" => "obscura",
        _ => "webview2",
    };
    lib.default_engine = clean.to_string();
    save_library(&lib);
    lib
}

pub fn aither_nav_html(active: &str) -> String {
    let items = [
        ("start", "/aither-page/start", "Start"),
        ("bookmarks", "/aither-page/bookmarks", "Bookmarks"),
        ("history", "/aither-page/history", "History"),
        ("downloads", "/aither-page/downloads", "Downloads"),
        ("passwords", "/aither-page/passwords", "Passwords"),
        ("extensions", "/aither-page/extensions", "Extensions"),
        ("engines", "/aither-page/engines", "Engines"),
    ];
    let mut out = String::from("<div class=\"nav\">\n");
    for (id, href, label) in items {
        let cls = if active == id { " class=\"on\"" } else { "" };
        out.push_str(&format!("  <a href=\"{href}\"{cls}>{label}</a>\n"));
    }
    out.push_str("</div>");
    out
}

pub fn render_internal_page(section: &str, port: u16) -> String {
    let tab = match section.trim().to_ascii_lowercase().as_str() {
        "" | "start" | "newtab" => "start",
        "bookmarks" => "bookmarks",
        "engines" | "settings" => "engines",
        _ => "history",
    };
    let nav = aither_nav_html(tab);
    let heading = match tab {
        "start" => "AitherBrowser — Obsidian Start",
        "bookmarks" => "AitherBrowser — Bookmarks",
        "engines" => "AitherBrowser — Engines",
        _ => "AitherBrowser — History",
    };
    let native_engine_label = if cfg!(windows) {
        "WebView2 (Human / Agent / InPrivate)"
    } else {
        "WebKitGTK / WebView2 (Human / Agent / InPrivate)"
    };
    let chuzz_install_hint = if cfg!(windows) {
        r"Install C:\\AitherOS-Data\\chuzz\\chuzz-gui.exe"
    } else {
        "Install ~/.local/bin/chuzz-gui"
    };
    let awconnect_path_hint = if cfg!(windows) {
        r"%USERPROFILE%\\.aither\\awconnect\\current"
    } else {
        "~/.aither/awconnect/current"
    };
    format!(
        r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{heading}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #07080b; color: #e8edf5; font-family: Inter, "Segoe UI", system-ui, sans-serif;
    padding: 28px 36px; max-width: 1040px; margin: 0 auto;
  }}
  h1 {{ font-size: 20px; font-weight: 700; color: #f8fafc; margin-bottom: 14px; display: flex; align-items: center; gap: 10px; }}
  h2 {{ font-size: 13px; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; color: #94a3b8; margin: 18px 0 10px; }}
  .nav {{ display: flex; gap: 8px; margin-bottom: 22px; border-bottom: 1px solid #1c2538; padding-bottom: 12px; flex-wrap: wrap; }}
  .nav a {{
    text-decoration: none; color: #94a3b8; font-size: 13px; font-weight: 600;
    padding: 6px 12px; border-radius: 8px; border: 1px solid #1c2538; background: #0c0e13;
  }}
  .nav a.on {{ color: #38bdf8; border-color: rgba(56,189,248,0.55); background: rgba(56,189,248,0.10); }}
  .search-box {{
    display: flex; gap: 8px; margin-bottom: 18px; background: #0c0e13; border: 1px solid #26324a;
    border-radius: 12px; padding: 10px 12px;
  }}
  .search-box input {{
    flex: 1; background: #07080b; color: #f8fafc; border: 1px solid #1c2538; border-radius: 8px;
    padding: 10px 14px; font-size: 13.5px; outline: none;
  }}
  .search-box input:focus {{ border-color: #38bdf8; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; margin-bottom: 16px; }}
  .pin-card {{
    background: #0c0e13; border: 1px solid #1c2538; border-radius: 10px; padding: 12px 14px;
    cursor: pointer; display: flex; flex-direction: column; gap: 4px; text-align: left;
  }}
  .pin-card:hover {{ border-color: #38bdf8; background: #101520; }}
  .card {{
    background: #0c0e13; border: 1px solid #1c2538; border-radius: 10px; padding: 14px 16px;
    margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }}
  .meta {{ min-width: 0; flex: 1; }}
  .title {{ font-size: 13.5px; font-weight: 600; color: #f1f5f9; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .url {{ font: 11.5px "JetBrains Mono", Consolas, monospace; color: #64748b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 2px; }}
  .acts {{ display: flex; gap: 8px; align-items: center; flex-shrink: 0; }}
  button {{
    background: #141925; color: #d8e2f0; border: 1px solid #26324a; border-radius: 6px;
    padding: 6px 11px; font-size: 12px; cursor: pointer;
  }}
  button:hover {{ border-color: #38bdf8; color: #ffffff; }}
  .badge {{ font: 700 10px "JetBrains Mono", Consolas, monospace; padding: 3px 7px; border-radius: 999px; border: 1px solid #26324a; color: #38bdf8; }}
  .badge.off {{ color: #94a3b8; }}
  .badge.live {{ color: #22c55e; border-color: rgba(34,197,94,0.45); }}
  .summary {{ font: 12px "JetBrains Mono", Consolas, monospace; color: #94a3b8; margin-bottom: 10px; }}
</style>
</head>
<body>
<h1>◈ {heading}</h1>
{nav}
<div id="root">Loading…</div>
<script>
(() => {{
  const API = "http://127.0.0.1:{port}";
  const TAB = "{tab}";
  const root = document.getElementById("root");

  function clearNode(el) {{
    while (el.firstChild) el.removeChild(el.firstChild);
  }}

  function resolveSearchTarget(raw) {{
    const q = String(raw || "").trim();
    if (!q) return "";
    if (/^aither:\/\//i.test(q)) {{
      const p = q.slice(9).toLowerCase().replace(/^\/+/, "");
      if (p.startsWith("bookmarks")) return API + "/aither-page/bookmarks";
      if (p.startsWith("history")) return API + "/aither-page/history";
      if (p.startsWith("downloads")) return API + "/aither-page/downloads";
      if (p.startsWith("passwords")) return API + "/aither-page/passwords";
      if (p.startsWith("extensions")) return API + "/aither-page/extensions";
      if (p.startsWith("engines") || p.startsWith("settings")) return API + "/aither-page/engines";
      if (p.startsWith("start") || p.startsWith("newtab")) return API + "/aither-page/start";
      if (p.startsWith("openaw")) return "https://www.openaw.org/";
      if (p.startsWith("agy") || p.startsWith("agents")) return "https://aitherium.com/agents";
      if (p.startsWith("eusyra") || p.startsWith("iris")) return "https://eusyra.com";
      if (p.startsWith("mission")) return "http://127.0.0.1:9446";
      if (p.startsWith("one")) return "https://app.aitherium.com/one";
      if (p.startsWith("studio")) return "https://app.aitherium.com/studio?mode=media";
      return API + "/aither-page/start";
    }}
    if (/^https?:\/\//i.test(q)) return q;
    if (q.includes(".") && !q.includes(" ")) return "https://" + q;
    return "https://duckduckgo.com/?q=" + encodeURIComponent(q);
  }}

  function makeCard(titleText, subText, actions) {{
    const card = document.createElement("div");
    card.className = "card";
    const meta = document.createElement("div");
    meta.className = "meta";
    const title = document.createElement("div");
    title.className = "title";
    title.textContent = titleText;
    const sub = document.createElement("div");
    sub.className = "url";
    sub.textContent = subText;
    meta.append(title, sub);
    const right = document.createElement("div");
    right.className = "acts";
    for (const a of actions) right.appendChild(a);
    card.append(meta, right);
    return card;
  }}

  function makeBadge(label, cls) {{
    const b = document.createElement("span");
    b.className = "badge" + (cls ? (" " + cls) : "");
    b.textContent = label;
    return b;
  }}

  function buildEngineRows(eng, awc) {{
    const obs = (eng && eng.obscura) || {{}};
    const ch = (eng && eng.chuzz) || {{}};
    const rows = [
      {{
        id: "webview2",
        name: "{native_engine_label}",
        status: "LIVE",
        badgeCls: "live",
        sub: "Active daily-driver engine inside awdesk-shell with isolated WebContexts",
        extra: []
      }},
      {{
        id: "chuzz",
        name: "Chuzz (Native Rust / Blitz)",
        status: ch.installed ? (ch.running ? "RUNNING" : "INSTALLED") : "NOT INSTALLED",
        badgeCls: ch.installed ? "live" : "off",
        sub: (ch.binaries && (ch.binaries.gui || ch.binaries.headless)) || "{chuzz_install_hint}",
        extra: ch.installed ? [() => {{
          const openBtn = document.createElement("button");
          openBtn.textContent = "Launch Chuzz";
          openBtn.addEventListener("click", async () => {{
            await fetch(API + "/chuzz/open", {{
              method: "POST",
              headers: {{ "Content-Type": "application/json" }},
              body: JSON.stringify({{ url: "https://www.openaw.org" }})
            }});
            setTimeout(load, 900);
          }});
          return openBtn;
        }}] : []
      }},
      {{
        id: "obscura",
        name: "Obscura (Stealth Agent MCP :3000)",
        status: obs.reachable ? ("LIVE · " + (obs.toolsCount || 0) + " tools") : (obs.installed ? "OFFLINE" : "NOT INSTALLED"),
        badgeCls: obs.reachable ? "live" : "off",
        sub: obs.url || "http://127.0.0.1:3000",
        extra: (!obs.reachable && obs.installed) ? [() => {{
          const startBtn = document.createElement("button");
          startBtn.textContent = "Start Stealth MCP";
          startBtn.addEventListener("click", async () => {{
            await fetch(API + "/obscura/start", {{ method: "POST" }});
            setTimeout(load, 1500);
          }});
          return startBtn;
        }}] : []
      }}
    ];

    const frag = document.createDocumentFragment();
    for (const row of rows) {{
      const acts = [];
      for (const mk of row.extra) acts.push(mk());
      acts.push(makeBadge(row.status, row.badgeCls));
      const isDef = eng && eng.defaultEngine === row.id;
      const btn = document.createElement("button");
      btn.textContent = isDef ? "Default ✓" : "Set Default";
      btn.addEventListener("click", async () => {{
        await fetch(API + "/api/browser/engine", {{
          method: "POST",
          headers: {{ "Content-Type": "application/json" }},
          body: JSON.stringify({{ engine: row.id }})
        }});
        load();
      }});
      acts.push(btn);
      frag.appendChild(makeCard(row.name, row.sub, acts));
    }}

    if (awc) {{
      const relay = awc.chromeRelay || {{}};
      const awcActs = [
        makeBadge(
          awc.installed ? (relay.connected ? "RELAY LIVE" : ("v" + (awc.version || "5.2.2"))) : "NOT FOUND",
          awc.installed ? "live" : "off"
        )
      ];
      const extBtn = document.createElement("button");
      extBtn.textContent = "Manage";
      extBtn.addEventListener("click", () => {{ window.location.href = API + "/aither-page/extensions"; }});
      awcActs.push(extBtn);
      frag.appendChild(makeCard(
        "awconnect Companion Extension",
        awc.path || "{awconnect_path_hint}",
        awcActs
      ));
    }}
    return frag;
  }}

  async function renderStart() {{
    const [eng, lib, awc] = await Promise.all([
      fetch(API + "/api/browser/engines").then((r) => r.json()).catch(() => ({{}})),
      fetch(API + "/api/browser/library").then((r) => r.json()).catch(() => ({{ bookmarks: [] }})),
      fetch(API + "/api/awconnect/status").then((r) => r.json()).catch(() => null)
    ]);
    clearNode(root);

    const form = document.createElement("form");
    form.className = "search-box";
    form.id = "startSearchForm";
    const inp = document.createElement("input");
    inp.id = "startSearchIn";
    inp.type = "text";
    inp.placeholder = "Search DuckDuckGo or enter URL / aither://page (bookmarks, history, engines, extensions)...";
    inp.spellcheck = false;
    const goBtn = document.createElement("button");
    goBtn.type = "submit";
    goBtn.textContent = "Open";
    form.append(inp, goBtn);
    form.addEventListener("submit", (e) => {{
      e.preventDefault();
      const target = resolveSearchTarget(inp.value);
      if (target) window.location.href = target;
    }});
    root.appendChild(form);

    const hPinned = document.createElement("h2");
    hPinned.textContent = "Pinned Workspaces";
    root.appendChild(hPinned);

    const pins = [
      ["openAW", "https://www.openaw.org"],
      ["AGY Hub (14 Agents)", "https://aitherium.com/agents"],
      ["Eusyra (Iris)", "https://eusyra.com"],
      ["AitherOne", "https://app.aitherium.com/one"],
      ["Mission Control", "http://127.0.0.1:9446"],
      ["Extensions & awconnect", API + "/aither-page/extensions"],
      ["Encrypted Vault", API + "/aither-page/passwords"]
    ];
    const grid = document.createElement("div");
    grid.className = "grid";
    for (const [label, href] of pins) {{
      const card = document.createElement("button");
      card.type = "button";
      card.className = "pin-card";
      const t = document.createElement("div");
      t.className = "title";
      t.textContent = label;
      const u = document.createElement("div");
      u.className = "url";
      u.textContent = href;
      card.append(t, u);
      card.addEventListener("click", () => {{ window.location.href = href; }});
      grid.appendChild(card);
    }}
    root.appendChild(grid);

    const hBook = document.createElement("h2");
    hBook.textContent = "Recent Bookmarks";
    root.appendChild(hBook);
    const bookmarks = Array.isArray(lib && lib.bookmarks) ? lib.bookmarks.slice(0, 8) : [];
    if (!bookmarks.length) {{
      const empty = document.createElement("div");
      empty.className = "summary";
      empty.textContent = "No saved bookmarks yet.";
      root.appendChild(empty);
    }} else {{
      for (const bm of bookmarks) {{
        const openBtn = document.createElement("button");
        openBtn.textContent = "Open";
        openBtn.addEventListener("click", () => {{ window.location.href = bm.url; }});
        root.appendChild(makeCard(bm.title || bm.url, bm.url || "", [openBtn]));
      }}
    }}

    const hEng = document.createElement("h2");
    hEng.textContent = "Browser Engines & awconnect";
    root.appendChild(hEng);
    root.appendChild(buildEngineRows(eng, awc));
  }}

  async function load() {{
    try {{
      if (TAB === "start") {{
        await renderStart();
        return;
      }}
      if (TAB === "engines") {{
        const [eng, awc] = await Promise.all([
          fetch(API + "/api/browser/engines").then((r) => r.json()),
          fetch(API + "/api/awconnect/status").then((r) => r.json()).catch(() => null)
        ]);
        clearNode(root);
        root.appendChild(buildEngineRows(eng, awc));
        return;
      }}
      const lib = await fetch(API + "/api/browser/library").then((r) => r.json());
      const list = TAB === "bookmarks" ? (lib.bookmarks || []) : (lib.history || []);
      clearNode(root);
      if (TAB === "history" && list.length) {{
        const clr = document.createElement("button");
        clr.textContent = "Clear History";
        clr.style.marginBottom = "12px";
        clr.addEventListener("click", async () => {{
          await fetch(API + "/api/browser/history/clear", {{ method: "POST" }});
          load();
        }});
        root.appendChild(clr);
      }}
      if (!list.length) {{
        const empty = document.createElement("div");
        empty.className = "summary";
        empty.textContent = TAB === "bookmarks" ? "No bookmarks saved yet." : "No browsing history yet.";
        root.appendChild(empty);
        return;
      }}
      for (const item of list) {{
        const acts = [];
        const openBtn = document.createElement("button");
        openBtn.textContent = "Open";
        openBtn.addEventListener("click", () => {{ window.location.href = item.url; }});
        acts.push(openBtn);
        if (TAB === "bookmarks") {{
          const rm = document.createElement("button");
          rm.textContent = "Remove";
          rm.addEventListener("click", async () => {{
            await fetch(API + "/api/browser/bookmarks/remove", {{
              method: "POST",
              headers: {{ "Content-Type": "application/json" }},
              body: JSON.stringify({{ url: item.url }})
            }});
            load();
          }});
          acts.push(rm);
        }}
        root.appendChild(makeCard(item.title || item.url, item.url || "", acts));
      }}
    }} catch (_) {{
      clearNode(root);
      const err = document.createElement("div");
      err.className = "summary";
      err.textContent = "Failed to load browser page.";
      root.appendChild(err);
    }}
  }}
  load();
}})();
</script>
</body>
</html>"#
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn internal_pages_render_obsidian_start_and_zero_innerhtml() {
        for sec in ["start", "newtab", "bookmarks", "history", "engines"] {
            let html = render_internal_page(sec, 47931);
            assert!(!html.contains("innerHTML"), "{sec} page must not use innerHTML");
            assert!(!html.contains("outerHTML"), "{sec} page must not use outerHTML");
            assert!(!html.contains("document.write"), "{sec} page must not use document.write");
            for link in [
                "/aither-page/start",
                "/aither-page/bookmarks",
                "/aither-page/history",
                "/aither-page/downloads",
                "/aither-page/passwords",
                "/aither-page/extensions",
                "/aither-page/engines",
            ] {
                assert!(html.contains(link), "{sec} missing unified nav link {link}");
            }
        }

        let start = render_internal_page("start", 47931);
        assert!(start.contains("Obsidian Start"));
        assert!(start.contains("startSearchIn"));
        assert!(start.contains("Pinned Workspaces"));
        assert!(start.contains("Recent Bookmarks"));
        assert!(start.contains("WebView2"));
        assert!(start.contains("Chuzz"));
        assert!(start.contains("Obscura"));
        assert!(start.contains("awconnect"));
        assert!(start.contains("https://www.openaw.org"));
        assert!(start.contains("https://aitherium.com/agents"));
        assert!(start.contains("https://eusyra.com"));
        assert!(!start.contains(r"C:\Users\"), "internal page must never hardcode user home paths");
        #[cfg(not(windows))]
        {
            assert!(!start.contains(r"C:\AitherOS-Data"), "Linux start page must not leak Windows C:\\ paths");
            assert!(start.contains("WebKitGTK"));
            assert!(start.contains("~/.aither/awconnect/current"));
        }
    }

    #[test]
    fn obscura_tcp_preflight_fails_fast_when_closed() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind ephemeral port");
        let closed_port = listener.local_addr().unwrap().port();
        drop(listener);
        let t0 = std::time::Instant::now();
        let res = obscura_tcp_preflight(&format!("http://127.0.0.1:{closed_port}"), 250);
        assert!(res.is_err());
        assert!(t0.elapsed() < Duration::from_millis(500));
    }
}
