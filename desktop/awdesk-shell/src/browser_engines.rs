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
    find_executable(
        &["obscura"],
        &[
            std::env::var("OBSCURA_BIN").map(PathBuf::from).unwrap_or_default(),
            PathBuf::from(r"C:\AitherOS-Data\obscura\obscura.exe"),
            home.join(".local").join("bin").join("obscura"),
        ],
    )
}

pub fn obscura_start() -> Value {
    let base = obscura_base_url();
    if obscura_init(&base, 1200).is_ok() {
        return json!({ "ok": true, "alreadyRunning": true, "url": base });
    }
    let Some(bin) = resolve_obscura_bin() else {
        return json!({
            "ok": false,
            "error": "obscura binary not found (install C:\\AitherOS-Data\\obscura\\obscura.exe or ~/.local/bin/obscura)"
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

pub fn obscura_status() -> Value {
    let base = obscura_base_url();
    let bin_str = resolve_obscura_bin()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();
    if let Err(err) = obscura_init(&base, 2000) {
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
    let tools_count = obscura_rpc(&base, "tools/list", json!({}), 2000)
        .ok()
        .and_then(|v| v.get("tools").and_then(|t| t.as_array()).map(|a| a.len()))
        .unwrap_or(0);
    let tabs = obscura_call_raw(&base, "browser_tab_list", json!({}), 2000)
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
    let gui = find_executable(
        &["chuzz-gui", "chuzz"],
        &[
            std::env::var("CHUZZ_GUI_BIN").map(PathBuf::from).unwrap_or_default(),
            home.join(".local").join("bin").join("chuzz-gui"),
            PathBuf::from(r"C:\AitherOS-Data\chuzz\chuzz-gui.exe"),
            home.join("dev").join("chuzz").join("target-gui").join("release").join("chuzz-gui"),
            home.join("dev").join("chuzz").join("target").join("release").join("chuzz-gui"),
        ],
    );
    let headless = find_executable(
        &["chuzz-headless"],
        &[
            std::env::var("CHUZZ_HEADLESS_BIN").map(PathBuf::from).unwrap_or_default(),
            home.join(".local").join("bin").join("chuzz-headless"),
            PathBuf::from(r"C:\AitherOS-Data\chuzz\chuzz-headless.exe"),
            home.join("dev").join("chuzz").join("target").join("release").join("chuzz-headless"),
        ],
    );
    let agent = find_executable(
        &["chuzz-agent"],
        &[
            std::env::var("CHUZZ_AGENT_BIN").map(PathBuf::from).unwrap_or_default(),
            home.join(".local").join("bin").join("chuzz-agent"),
            PathBuf::from(r"C:\AitherOS-Data\chuzz\chuzz-agent.exe"),
            home.join("dev").join("chuzz").join("target").join("release").join("chuzz-agent"),
        ],
    );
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
        return json!({
            "ok": false,
            "error": "chuzz-gui binary not found (install chuzz-gui in PATH, ~/.local/bin, or C:\\AitherOS-Data\\chuzz\\chuzz-gui.exe)"
        });
    };
    let clean = url.trim();
    if !clean.is_empty() && !is_web_url(clean) {
        return json!({ "ok": false, "error": "chuzz only opens http(s) URLs" });
    }
    let mut cmd = Command::new(&bin);
    cmd.env("AWNIX_BROWSER_REENTRY", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    if compare_engines {
        cmd.arg("--compare-engines");
    }
    if !clean.is_empty() {
        cmd.arg(clean);
    }
    match cmd.spawn() {
        Ok(child) => json!({
            "ok": true,
            "launched": true,
            "binary": bin.to_string_lossy(),
            "url": if clean.is_empty() { Value::Null } else { json!(clean) },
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
                    url: "https://app.aitherium.com/one".to_string(),
                    title: "AitherOne".to_string(),
                    added_at: 0,
                },
                BookmarkEntry {
                    url: "https://www.openaw.org".to_string(),
                    title: "openAW".to_string(),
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
    if clean.is_empty() || clean.starts_with("http://127.0.0.1") && clean.contains("/aither-page/") {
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

pub fn render_internal_page(section: &str, port: u16) -> String {
    let tab = match section {
        "bookmarks" => "bookmarks",
        "engines" | "settings" => "engines",
        _ => "history",
    };
    format!(
        r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser — {tab}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #07080b; color: #e8edf5; font-family: Inter, "Segoe UI", system-ui, sans-serif;
    padding: 28px 36px; max-width: 980px; margin: 0 auto;
  }}
  h1 {{ font-size: 20px; font-weight: 700; color: #f8fafc; margin-bottom: 14px; display: flex; align-items: center; gap: 10px; }}
  .nav {{ display: flex; gap: 8px; margin-bottom: 22px; border-bottom: 1px solid #1c2538; padding-bottom: 12px; }}
  .nav a {{
    text-decoration: none; color: #94a3b8; font-size: 13px; font-weight: 600;
    padding: 6px 12px; border-radius: 8px; border: 1px solid #1c2538; background: #0c0e13;
  }}
  .nav a.on {{ color: #00e5ff; border-color: rgba(0,229,255,0.55); background: rgba(0,229,255,0.10); }}
  .card {{
    background: #0c0e13; border: 1px solid #1c2538; border-radius: 10px; padding: 14px 16px;
    margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }}
  .meta {{ min-width: 0; flex: 1; }}
  .title {{ font-size: 13.5px; font-weight: 600; color: #f1f5f9; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .url {{ font: 11.5px "JetBrains Mono", Consolas, monospace; color: #64748b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 2px; }}
  button {{
    background: #141925; color: #d8e2f0; border: 1px solid #26324a; border-radius: 6px;
    padding: 6px 11px; font-size: 12px; cursor: pointer;
  }}
  button:hover {{ border-color: #00e5ff; color: #ffffff; }}
  .badge {{ font: 700 10px "JetBrains Mono", monospace; padding: 3px 7px; border-radius: 999px; border: 1px solid #26324a; color: #00e5ff; }}
  .badge.off {{ color: #94a3b8; }}
  .badge.agent {{ color: #fbbf24; border-color: rgba(245,158,11,0.5); }}
</style>
</head>
<body>
<h1>◈ AitherBrowser</h1>
<div class="nav">
  <a href="/aither-page/bookmarks" class="{b_on}">Bookmarks</a>
  <a href="/aither-page/history" class="{h_on}">History</a>
  <a href="/aither-page/engines" class="{e_on}">Engines (WebView2 · Chuzz · Obscura)</a>
</div>
<div id="root">Loading…</div>
<script>
const API = "http://127.0.0.1:{port}";
const TAB = "{tab}";
async function load() {{
  const root = document.getElementById("root");
  if (TAB === "engines") {{
    const eng = await fetch(API + "/api/browser/engines").then(r => r.json());
    const obs = eng.obscura || {{}};
    const ch = eng.chuzz || {{}};
    root.innerHTML = "";
    const rows = [
      ["WebView2 (Dual-Profile Human / Agent)", "LIVE", "Active default interactive engine inside awdesk-shell (separate UserDataFolders)", "webview2"],
      ["Chuzz (Native Rust / Blitz)", ch.installed ? "INSTALLED" : "NOT INSTALLED", ch.binaries?.gui || ch.binaries?.headless || "Install chuzz-gui / chuzz-headless", "chuzz"],
      ["Obscura (Stealth Agent MCP :3000)", obs.reachable ? ("LIVE · " + (obs.toolsCount || 0) + " tools") : "OFFLINE", obs.url || "http://127.0.0.1:3000", "obscura"],
    ];
    for (const [name, status, sub, id] of rows) {{
      const c = document.createElement("div");
      c.className = "card";
      const isDef = eng.defaultEngine === id;
      c.innerHTML = `<div class="meta"><div class="title">${{name}}</div><div class="url">${{sub}}</div></div>`;
      const right = document.createElement("div");
      right.style.display = "flex"; right.style.gap = "8px"; right.style.alignItems = "center";
      const b = document.createElement("span");
      b.className = "badge" + (status.includes("OFF") || status.includes("NOT") ? " off" : "");
      b.textContent = status;
      const btn = document.createElement("button");
      btn.textContent = isDef ? "Default ✓" : "Set Default";
      btn.onclick = async () => {{
        await fetch(API + "/api/browser/engine", {{ method: "POST", headers: {{"Content-Type":"application/json"}}, body: JSON.stringify({{ engine: id }}) }});
        load();
      }};
      if (id === "obscura" && !obs.reachable && obs.installed) {{
        const startBtn = document.createElement("button");
        startBtn.textContent = "Start Stealth MCP";
        startBtn.onclick = async () => {{
          await fetch(API + "/obscura/start", {{ method: "POST" }});
          setTimeout(load, 1500);
        }};
        right.append(startBtn);
      }}
      right.append(b, btn);
      c.append(right);
      root.append(c);
    }}
    return;
  }}
  const lib = await fetch(API + "/api/browser/library").then(r => r.json());
  const list = TAB === "bookmarks" ? (lib.bookmarks || []) : (lib.history || []);
  root.innerHTML = "";
  if (TAB === "history" && list.length) {{
    const clr = document.createElement("button");
    clr.textContent = "Clear History";
    clr.style.marginBottom = "12px";
    clr.onclick = async () => {{ await fetch(API + "/api/browser/history/clear", {{ method: "POST" }}); load(); }};
    root.append(clr);
  }}
  if (!list.length) {{
    root.textContent = TAB === "bookmarks" ? "No bookmarks saved yet." : "No browsing history yet.";
    return;
  }}
  for (const item of list) {{
    const c = document.createElement("div");
    c.className = "card";
    const meta = document.createElement("div");
    meta.className = "meta";
    const t = document.createElement("div"); t.className = "title"; t.textContent = item.title || item.url;
    const u = document.createElement("div"); u.className = "url"; u.textContent = item.url;
    meta.append(t, u);
    const acts = document.createElement("div");
    acts.style.display = "flex"; acts.style.gap = "8px";
    const openBtn = document.createElement("button");
    openBtn.textContent = "Open";
    openBtn.onclick = () => {{ window.location.href = item.url; }};
    acts.append(openBtn);
    if (TAB === "bookmarks") {{
      const rm = document.createElement("button");
      rm.textContent = "Remove";
      rm.onclick = async () => {{
        await fetch(API + "/api/browser/bookmarks/remove", {{ method: "POST", headers: {{"Content-Type":"application/json"}}, body: JSON.stringify({{ url: item.url }}) }});
        load();
      }};
      acts.append(rm);
    }}
    c.append(meta, acts);
    root.append(c);
  }}
}}
load();
</script>
</body>
</html>"#,
        b_on = if tab == "bookmarks" { "on" } else { "" },
        h_on = if tab == "history" { "on" } else { "" },
        e_on = if tab == "engines" { "on" } else { "" },
    )
}
