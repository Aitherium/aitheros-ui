/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native Rust `:47931` awdesk daemon + Encasing Shell loopback asset server.
//!
//! - Attempts to bind `127.0.0.1:47931` directly (taking over awdesk natively when Electron is quit).
//! - If `:47931` is already held by another process, binds `127.0.0.1:0` and proxies decision/status
//!   reads cleanly to `:47931` so side-by-side testing works without port conflicts.
//! - Routes chat/ask to persistent `:10001/chat` (`awsh-agent`) first, with fallback to local GPU
//!   endpoints (`:10000`, `:8126`, `:11434`).

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashSet;
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tiny_http::{Header, Method, Request, Response, Server, StatusCode};

pub const AWDESK_DEFAULT_PORT: u16 = 47931;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct ShellState {
    pub layout: String,
    pub ui_shell: String,
    pub zen_mode: bool,
    pub left_pinned: bool,
    pub right_pinned: bool,
    pub right_visible: bool,
    pub left_overlay: bool,
    pub mouse_mode: bool,
    pub house: String,
    pub workspace: String,
}

impl Default for ShellState {
    fn default() -> Self {
        Self {
            layout: "encasing".to_string(),
            ui_shell: "obsidian".to_string(),
            zen_mode: false,
            left_pinned: false,
            right_pinned: true,
            right_visible: false,
            left_overlay: true,
            mouse_mode: false,
            house: detect_house_name(),
            workspace: "Aitherium".to_string(),
        }
    }
}

pub struct AwdeskDaemonHandle {
    pub port: u16,
    pub owns_47931: bool,
    pub ui_dir: PathBuf,
    pub state: Arc<Mutex<ShellState>>,
    server: Arc<Server>,
}

impl AwdeskDaemonHandle {
    pub fn shutdown(&self) {
        self.server.unblock();
    }
}

impl Drop for AwdeskDaemonHandle {
    fn drop(&mut self) {
        self.shutdown();
    }
}

pub fn home_aither_dir() -> PathBuf {
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."));
    home.join(".aither")
}

pub fn shell_data_dir() -> PathBuf {
    let dir = home_aither_dir().join("awdesk-shell");
    let _ = fs::create_dir_all(&dir);
    dir
}

pub fn detect_house_name() -> String {
    let aither_dir = home_aither_dir();
    for cand in [
        aither_dir.join("house.json"),
        aither_dir.join("profile.json"),
        aither_dir.join("auth.json"),
    ] {
        if let Ok(raw) = fs::read_to_string(&cand) {
            if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                for ptr in ["/house", "/tenant", "/org", "/name", "/user/house", "/user/name"] {
                    if let Some(s) = v.pointer(ptr).and_then(|x| x.as_str()) {
                        let clean = s.trim();
                        if !clean.is_empty() && clean.to_ascii_lowercase() != "unknown" {
                            return clean.to_string();
                        }
                    }
                }
            }
        }
    }
    "Aitherium".to_string()
}

pub fn read_local_agent_token() -> Option<String> {
    if let Ok(t) = std::env::var("AITHER_LOCAL_TOKEN") {
        let trimmed = t.trim().to_string();
        if !trimmed.is_empty() {
            return Some(trimmed);
        }
    }
    for cand in [
        home_aither_dir().join("local_token"),
        home_aither_dir().join("awsh_token"),
    ] {
        if let Ok(raw) = fs::read_to_string(&cand) {
            let trimmed = raw.trim().to_string();
            if !trimmed.is_empty() {
                return Some(trimmed);
            }
        }
    }
    None
}

pub fn load_persisted_state() -> ShellState {
    let p = shell_data_dir().join("state.json");
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(mut st) = serde_json::from_str::<ShellState>(&raw) {
            if st.house.trim().is_empty() || st.house.eq_ignore_ascii_case("unknown") {
                st.house = detect_house_name();
            }
            return st;
        }
    }
    ShellState::default()
}

pub fn save_persisted_state(st: &ShellState) {
    let p = shell_data_dir().join("state.json");
    if let Ok(raw) = serde_json::to_string_pretty(st) {
        let _ = fs::write(p, raw);
    }
}

pub fn load_notes() -> String {
    fs::read_to_string(shell_data_dir().join("notes.md")).unwrap_or_default()
}

pub fn save_notes(text: &str) -> bool {
    fs::write(shell_data_dir().join("notes.md"), text).is_ok()
}

pub fn load_rolodex() -> Value {
    let p = shell_data_dir().join("rolodex.json");
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            if v.is_array() {
                return v;
            }
        }
    }
    json!([
        { "id": "aitherium", "label": "Aitherium OS", "url": "https://aitherium.com", "icon": "✦" },
        { "id": "darkmatter", "label": "DarkMatter 3D", "url": "https://darkmatter-core.agentvs.ai", "icon": "🪐" },
        { "id": "iris", "label": "Iris Studio", "url": "https://app.aitherium.com/studio?mode=media", "icon": "◆" },
        { "id": "openaw", "label": "openAW", "url": "https://www.openaw.org", "icon": "◈" }
    ])
}

pub fn save_rolodex(items: &Value) -> bool {
    let p = shell_data_dir().join("rolodex.json");
    serde_json::to_string_pretty(items)
        .ok()
        .map(|raw| fs::write(p, raw).is_ok())
        .unwrap_or(false)
}

pub fn load_theme() -> Value {
    let p = shell_data_dir().join("theme.json");
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            return v;
        }
    }
    json!({
        "name": "Aitherium Obsidian",
        "bg": "#07080B",
        "surface": "#0C0E13",
        "accent": "#38BDF8",
        "gold": "#E3B56A",
        "text": "#ECEFF4"
    })
}

pub fn save_theme(palette: &Value) -> bool {
    let p = shell_data_dir().join("theme.json");
    serde_json::to_string_pretty(palette)
        .ok()
        .map(|raw| fs::write(p, raw).is_ok())
        .unwrap_or(false)
}

pub fn fetch_decisions(owns_47931: bool, answered: &HashSet<String>) -> Vec<Value> {
    if !owns_47931 {
        let agent = ureq::AgentBuilder::new()
            .timeout_connect(Duration::from_millis(350))
            .timeout(Duration::from_millis(600))
            .build();
        for ep in [
            "http://127.0.0.1:47931/decisions",
            "http://127.0.0.1:47931/api/decisions",
        ] {
            if let Ok(resp) = agent.get(ep).call() {
                if let Ok(v) = resp.into_json::<Value>() {
                    if let Some(arr) = v
                        .as_array()
                        .or_else(|| v.get("decisions").and_then(|x| x.as_array()))
                        .or_else(|| v.get("cards").and_then(|x| x.as_array()))
                    {
                        return arr.clone();
                    }
                }
            }
        }
    }

    let mut out = Vec::new();
    let dir = home_aither_dir().join("decisions");
    if let Ok(entries) = fs::read_dir(&dir) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.extension().and_then(|e| e.to_str()) == Some("json") {
                if let Ok(raw) = fs::read_to_string(&p) {
                    if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                        let id = v.get("id").and_then(|x| x.as_str()).unwrap_or("");
                        let status = v.get("status").and_then(|x| x.as_str()).unwrap_or("pending");
                        if status == "pending" && !id.is_empty() && !answered.contains(id) {
                            out.push(v);
                        }
                    }
                }
            }
        }
    }
    out
}

pub fn answer_decision_card(
    owns_47931: bool,
    answered: &Mutex<HashSet<String>>,
    id: &str,
    choice: &str,
) -> Value {
    if id.trim().is_empty() {
        return json!({ "ok": false, "error": "missing_id" });
    }
    answered
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .insert(id.to_string());

    if !owns_47931 {
        let agent = ureq::AgentBuilder::new()
            .timeout_connect(Duration::from_millis(350))
            .timeout(Duration::from_millis(800))
            .build();
        let _ = agent
            .post("http://127.0.0.1:47931/decisions/answer")
            .send_json(json!({ "id": id, "choice": choice, "key": choice }));
    }

    // Update decision file on disk if present in ~/.aither/decisions
    let dir = home_aither_dir().join("decisions");
    if let Ok(entries) = fs::read_dir(&dir) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.extension().and_then(|e| e.to_str()) == Some("json") {
                if let Ok(raw) = fs::read_to_string(&p) {
                    if let Ok(mut v) = serde_json::from_str::<Value>(&raw) {
                        if v.get("id").and_then(|x| x.as_str()) == Some(id) {
                            if let Some(obj) = v.as_object_mut() {
                                obj.insert("status".to_string(), json!("answered"));
                                obj.insert("answer".to_string(), json!(choice));
                                obj.insert(
                                    "answeredAt".to_string(),
                                    json!(SystemTime::now()
                                        .duration_since(UNIX_EPOCH)
                                        .map(|d| d.as_secs())
                                        .unwrap_or(0)),
                                );
                            }
                            if let Ok(updated) = serde_json::to_string_pretty(&v) {
                                let _ = fs::write(&p, updated);
                            }
                            break;
                        }
                    }
                }
            }
        }
    }

    json!({ "ok": true, "id": id, "choice": choice })
}

pub fn ask_aither_agent(prompt: &str, persona: &str) -> Value {
    let clean = prompt.trim();
    if clean.is_empty() {
        return json!({ "ok": true, "reply": "", "backend": "empty" });
    }
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_millis(500))
        .timeout(Duration::from_secs(25))
        .build();

    // 1. Mandatory persistent local awsh-agent (:10001/chat) first
    let mut req = agent.post("http://127.0.0.1:10001/chat");
    if let Some(tok) = read_local_agent_token() {
        req = req.set("X-Aither-Local-Token", &tok);
    }
    if let Ok(resp) = req.send_json(json!({
        "message": clean,
        "persona": persona,
        "source": "awdesk-shell-rust",
    })) {
        if let Ok(j) = resp.into_json::<Value>() {
            if let Some(reply) = j
                .get("reply")
                .or_else(|| j.get("response"))
                .or_else(|| j.get("text"))
                .and_then(|v| v.as_str())
            {
                return json!({ "ok": true, "reply": reply, "backend": "awsh-agent :10001" });
            }
        }
    }

    // 2. Fallback to local GPU OpenAI endpoints (:10000 awzeal, :8126 aitherzeal-35b, :11434 Ollama)
    for (label, url, model) in [
        ("awzeal :10000", "http://127.0.0.1:10000/v1/chat/completions", "aitherzeal-35b"),
        ("aitherzeal :8126", "http://127.0.0.1:8126/v1/chat/completions", "aitherzeal-35b"),
        ("ollama :11434", "http://127.0.0.1:11434/v1/chat/completions", "llama3.2"),
    ] {
        if let Ok(resp) = agent.post(url).send_json(json!({
            "model": model,
            "messages": [
                { "role": "system", "content": "You are Aither, Prime Spirit of AitherOS. Direct, sharp, zero filler." },
                { "role": "user", "content": clean }
            ],
            "max_tokens": 360,
            "temperature": 0.3
        })) {
            if let Ok(j) = resp.into_json::<Value>() {
                if let Some(reply) = j.pointer("/choices/0/message/content").and_then(|v| v.as_str()) {
                    return json!({ "ok": true, "reply": reply.trim(), "backend": label });
                }
            }
        }
    }

    json!({
        "ok": false,
        "reply": "No local Aither agent backend (:10001 / :10000 / :8126 / :11434) responded.",
        "backend": "offline",
    })
}

pub fn probe_live_telemetry(owns_47931: bool, pending_decisions: usize, house: &str) -> Value {
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_millis(220))
        .timeout(Duration::from_millis(320))
        .build();
    let check = |url: &str| agent.get(url).call().map(|r| r.status() < 500).unwrap_or(false);

    let awsh_agent = check("http://127.0.0.1:10001/health");
    let awsh_daemon = check("http://127.0.0.1:8362/health");
    let awzeal = check("http://127.0.0.1:10000/v1/models") || check("http://127.0.0.1:8126/v1/models");
    let darkmatter = check("http://127.0.0.1:8480/healthz");

    let online_count = [awsh_agent, awsh_daemon, awzeal, true]
        .iter()
        .filter(|&&b| b)
        .count();

    json!({
        "ok": true,
        "runtime": "rust-wry",
        "house": house,
        "owns47931": owns_47931,
        "decisionsWaiting": pending_decisions,
        "servicesOnline": online_count,
        "servicesTotal": 4,
        "services": {
            "awdesk": true,
            "awshAgent": awsh_agent,
            "awshDaemon": awsh_daemon,
            "localGpu": awzeal,
            "darkmatter": darkmatter
        },
        "ts": SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
    })
}

fn mime_for_ext(ext: &str) -> &'static str {
    match ext.to_ascii_lowercase().as_str() {
        "html" | "htm" => "text/html; charset=utf-8",
        "js" | "mjs" | "cjs" => "application/javascript; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "json" => "application/json; charset=utf-8",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "webp" => "image/webp",
        "woff2" => "font/woff2",
        "vrm" | "vrma" | "glb" => "model/gltf-binary",
        _ => "application/octet-stream",
    }
}

fn safe_resolve_under(root: &Path, raw_rel: &str) -> Option<PathBuf> {
    let trimmed = raw_rel.split('?').next().unwrap_or("");
    let rel = trimmed.trim_start_matches('/');
    let mut out = root.to_path_buf();
    for comp in Path::new(rel).components() {
        match comp {
            Component::Normal(seg) => out.push(seg),
            Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => return None,
        }
    }
    let root_canon = fs::canonicalize(root).ok()?;
    let out_canon = fs::canonicalize(&out).ok()?;
    if out_canon.starts_with(&root_canon) && out_canon.is_file() {
        Some(out_canon)
    } else {
        None
    }
}

fn send_json(req: Request, status: u16, val: &Value) {
    let body = serde_json::to_vec(val).unwrap_or_else(|_| b"{}".to_vec());
    let mut resp = Response::from_data(body).with_status_code(StatusCode(status));
    if let Ok(h) = Header::from_bytes(&b"Content-Type"[..], &b"application/json; charset=utf-8"[..]) {
        resp.add_header(h);
    }
    if let Ok(h) = Header::from_bytes(&b"Cache-Control"[..], &b"no-store"[..]) {
        resp.add_header(h);
    }
    let _ = req.respond(resp);
}

fn read_json_body(req: &mut Request) -> Value {
    let mut buf = String::new();
    let _ = req.as_reader().read_to_string(&mut buf);
    if buf.trim().is_empty() {
        json!({})
    } else {
        serde_json::from_str(&buf).unwrap_or_else(|_| json!({}))
    }
}

pub fn resolve_ui_dir(exe_dir: &Path, explicit: Option<&Path>) -> PathBuf {
    if let Some(p) = explicit {
        if p.is_dir() {
            return p.to_path_buf();
        }
    }
    let candidates = [
        exe_dir.join("ui"),
        exe_dir.to_path_buf(),
        exe_dir.join("..").join("windows"),
        PathBuf::from(r"D:\aitheros-ui\desktop\windows"),
        PathBuf::from("/var/mnt/d/aitheros-ui/desktop/windows"),
    ];
    for c in candidates {
        if c.join("encasing-shell-topbar.html").is_file() {
            return c;
        }
    }
    exe_dir.to_path_buf()
}

pub fn start_awdesk_daemon(
    ui_dir: PathBuf,
    preferred_port: Option<u16>,
) -> Result<AwdeskDaemonHandle, String> {
    let target_port = preferred_port.unwrap_or(AWDESK_DEFAULT_PORT);
    let (server, owns_47931) = match Server::http(format!("127.0.0.1:{target_port}")) {
        Ok(s) => (s, target_port == AWDESK_DEFAULT_PORT),
        Err(_) => {
            let s = Server::http("127.0.0.1:0")
                .map_err(|e| format!("Failed to bind awdesk-shell HTTP server: {e}"))?;
            (s, false)
        }
    };
    let port = server
        .server_addr()
        .to_ip()
        .map(|a| a.port())
        .ok_or_else(|| "Unable to determine bound port".to_string())?;

    let server = Arc::new(server);
    let srv_clone = Arc::clone(&server);
    let state = Arc::new(Mutex::new(load_persisted_state()));
    let state_clone = Arc::clone(&state);
    let answered = Arc::new(Mutex::new(HashSet::<String>::new()));
    let ui_clone = ui_dir.clone();

    thread::spawn(move || {
        for mut req in srv_clone.incoming_requests() {
            let url = req.url().to_string();
            let path_only = url.split('?').next().unwrap_or("/");
            let method = req.method().clone();

            match (method.clone(), path_only) {
                (Method::Get, "/health") | (Method::Get, "/status") => {
                    let house = state_clone
                        .lock()
                        .map(|s| s.house.clone())
                        .unwrap_or_else(|_| "Aitherium".to_string());
                    let decs = {
                        let ans = answered.lock().unwrap_or_else(|e| e.into_inner());
                        fetch_decisions(owns_47931, &ans)
                    };
                    send_json(
                        req,
                        200,
                        &json!({
                            "ok": true,
                            "service": "awdesk-shell",
                            "runtime": "rust-wry",
                            "version": "0.2.0",
                            "owns47931": owns_47931,
                            "house": house,
                            "decisionsWaiting": decs.len(),
                        }),
                    );
                }
                (Method::Get, "/decisions") | (Method::Get, "/api/decisions") => {
                    let ans = answered.lock().unwrap_or_else(|e| e.into_inner());
                    let decs = fetch_decisions(owns_47931, &ans);
                    send_json(req, 200, &json!({ "ok": true, "decisions": decs, "count": decs.len() }));
                }
                (Method::Post, "/decisions/answer") | (Method::Post, "/api/decisions/answer") => {
                    let body = read_json_body(&mut req);
                    let id = body.get("id").and_then(|v| v.as_str()).unwrap_or("");
                    let choice = body
                        .get("choice")
                        .or_else(|| body.get("key"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("");
                    let res = answer_decision_card(owns_47931, &answered, id, choice);
                    send_json(req, if res["ok"] == true { 200 } else { 400 }, &res);
                }
                (Method::Post, "/ask") | (Method::Post, "/chat") => {
                    let body = read_json_body(&mut req);
                    let prompt = body
                        .get("prompt")
                        .or_else(|| body.get("message"))
                        .and_then(|v| v.as_str())
                        .unwrap_or("");
                    let persona = body.get("persona").and_then(|v| v.as_str()).unwrap_or("Aither");
                    let res = ask_aither_agent(prompt, persona);
                    send_json(req, 200, &res);
                }
                (Method::Get, "/api/telemetry") => {
                    let house = state_clone
                        .lock()
                        .map(|s| s.house.clone())
                        .unwrap_or_else(|_| "Aitherium".to_string());
                    let count = {
                        let ans = answered.lock().unwrap_or_else(|e| e.into_inner());
                        fetch_decisions(owns_47931, &ans).len()
                    };
                    let tel = probe_live_telemetry(owns_47931, count, &house);
                    send_json(req, 200, &tel);
                }
                (Method::Get, _) | (Method::Head, _) => {
                    let rel = match path_only {
                        "/" => "/encasing-shell-topbar.html",
                        "/radial" => "/radial-constellation.html",
                        "/left" => "/encasing-shell-left.html",
                        "/right" | "/copilot" => "/encasing-shell-right.html",
                        "/mission-control" => "/encasing-shell-mission-control.html",
                        "/launcher" => "/encasing-shell-launcher.html",
                        "/mesh" => "/encasing-shell-mesh.html",
                        "/beadspace" => "/aither-beadspace.html",
                        other => other,
                    };
                    if let Some(fp) = safe_resolve_under(&ui_clone, rel) {
                        let ext = fp.extension().and_then(|e| e.to_str()).unwrap_or("");
                        let ctype = mime_for_ext(ext);
                        if ext.eq_ignore_ascii_case("html") {
                            if let Ok(mut html) = fs::read_to_string(&fp) {
                                // Relax file:-only CSP meta tags when serving from loopback HTTP
                                html = html.replace(
                                    "img-src data: file:;",
                                    "img-src 'self' data: blob: http://127.0.0.1:* https:;",
                                );
                                let mut resp = Response::from_string(html);
                                if let Ok(h) = Header::from_bytes(&b"Content-Type"[..], ctype.as_bytes()) {
                                    resp.add_header(h);
                                }
                                if let Ok(h) = Header::from_bytes(&b"Cache-Control"[..], &b"no-store"[..]) {
                                    resp.add_header(h);
                                }
                                let _ = req.respond(resp);
                            } else {
                                let _ = req.respond(Response::empty(StatusCode(500)));
                            }
                        } else if let Ok(file) = fs::File::open(&fp) {
                            let mut resp = Response::from_file(file);
                            if let Ok(h) = Header::from_bytes(&b"Content-Type"[..], ctype.as_bytes()) {
                                resp.add_header(h);
                            }
                            let _ = req.respond(resp);
                        } else {
                            let _ = req.respond(Response::empty(StatusCode(500)));
                        }
                    } else {
                        let _ = req.respond(
                            Response::from_string("Not found").with_status_code(StatusCode(404)),
                        );
                    }
                }
                _ => send_json(req, 405, &json!({ "ok": false, "error": "method_not_allowed" })),
            }
        }
    });

    Ok(AwdeskDaemonHandle {
        port,
        owns_47931,
        ui_dir,
        state,
        server,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn awdesk_daemon_serves_health_decisions_and_encasing_html() {
        let tmp = std::env::temp_dir().join(format!(
            "awdesk_shell_test_{}",
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
        ));
        fs::create_dir_all(&tmp).unwrap();
        fs::write(tmp.join("encasing-shell-topbar.html"), "<html>topbar</html>").unwrap();
        fs::write(tmp.join("radial-constellation.html"), "<html>radial</html>").unwrap();

        let h = start_awdesk_daemon(tmp.clone(), Some(0)).unwrap();
        let health: Value = ureq::get(&format!("http://127.0.0.1:{}/health", h.port))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(health["ok"], true);
        assert_eq!(health["runtime"], "rust-wry");
        assert_ne!(health["house"], "unknown");

        let topbar = ureq::get(&format!("http://127.0.0.1:{}/", h.port))
            .call()
            .unwrap()
            .into_string()
            .unwrap();
        assert!(topbar.contains("<html>topbar</html>"));

        let radial = ureq::get(&format!("http://127.0.0.1:{}/radial", h.port))
            .call()
            .unwrap()
            .into_string()
            .unwrap();
        assert!(radial.contains("<html>radial</html>"));

        h.shutdown();
        let _ = fs::remove_dir_all(&tmp);
    }
}
