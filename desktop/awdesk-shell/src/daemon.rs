/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Full-parity native Rust backend daemon for AitherOS Desktop (`awdesk-shell` v0.8.0).
//! Matches Electron `encasing-shell.cjs` / `bridge-server.cjs` / `shell-telemetry.cjs` / `harness-bridge.cjs` / `fleet-power.cjs`
//! and serves all Encasing Shell HTML surfaces, Control Plane + MCP + SSE, AitherBrowser v2 (+ MV3 Extensions, Vault, Sync),
//! Command Center, WebGL2 3D Avatar/Capture Studio, Clipboard/Pins/Boards, Screen Recorder, `<50ms` Voice Router, and OOBE.

use crate::avatar_stage;
use crate::browser_engines;
use crate::browser_extensions;
use crate::browser_parity;
use crate::command_center;
use crate::control_plane::{self, ControlPlaneState};
use crate::ui_host;
use crate::win32_ops;
use crate::workspace_tools;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::io::Read;
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    mpsc, Arc, Mutex,
};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tiny_http::{Header, Method, Response, Server, StatusCode};

pub const DEFAULT_AWDESK_PORT: u16 = 47931;
pub const DEFAULT_OPENAW_BROWSER_URL: &str = "https://www.openaw.org/";

/// Decide whether X11/Win32 `GlobalHotKeyManager` should be initialized.
///
/// On Linux, `global-hotkey` calls X11 `XOpenDisplay`/`XGrabKey` without an X error handler,
/// which aborts with `BadAccess` when another shell/WM (Hyprland or Electron Desk) already
/// grabbed the chord on XWayland and SIGSEGVs when `DISPLAY` is unset. Skip it on Linux
/// whenever Wayland is active, `DISPLAY` is absent, `--browser-only` is enabled, or this
/// process is not the primary `:47931` shell owner.
#[allow(dead_code)]
pub fn should_enable_global_hotkeys(
    is_linux: bool,
    wayland_display: Option<&str>,
    x11_display: Option<&str>,
    browser_only: bool,
    owns_47931: bool,
) -> bool {
    if browser_only {
        return false;
    }
    if is_linux {
        let has_wayland = wayland_display
            .map(|s| !s.trim().is_empty())
            .unwrap_or(false);
        let has_x11 = x11_display.map(|s| !s.trim().is_empty()).unwrap_or(false);
        if has_wayland || !has_x11 || !owns_47931 {
            return false;
        }
    }
    true
}

/// Pure helper deciding whether Windows-style encasing-shell windows (`AitherOS Top Bar`,
/// `Aither Left Drawer Tab`, `AitherOS Decision Bubble`, etc.) should be spawned.
///
/// - On Windows/macOS (`is_linux == false`): always `true` (100% unchanged).
/// - On Linux (`is_linux == true`): `false` by default because native GTK4 LayerShell owns
///   those surfaces on Hyprland/awnix; `true` ONLY when `AWDESK_LINUX_ENCASING_SHELL` is
///   explicitly set to `"1"`, `"true"`, or `"yes"`.
#[allow(dead_code)]
pub fn should_spawn_encasing_shell_surfaces_from(
    is_linux: bool,
    opt_in_env: Option<&str>,
) -> bool {
    if !is_linux {
        return true;
    }
    matches!(
        opt_in_env.map(|s| s.trim().to_ascii_lowercase()).as_deref(),
        Some("1" | "true" | "yes")
    )
}

#[allow(dead_code)]
pub fn should_spawn_encasing_shell_surfaces() -> bool {
    should_spawn_encasing_shell_surfaces_from(
        cfg!(target_os = "linux"),
        std::env::var("AWDESK_LINUX_ENCASING_SHELL").ok().as_deref(),
    )
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DecisionCard {
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub agent: String,
    #[serde(default = "default_waiting")]
    pub status: String,
    #[serde(default)]
    pub urgent: bool,
    #[serde(default)]
    pub facts: Vec<String>,
    #[serde(default)]
    pub options: Vec<Value>,
    #[serde(default)]
    pub recommend: String,
    #[serde(default)]
    pub default_key: String,
    #[serde(default)]
    pub created_at: u64,
    #[serde(default)]
    pub answer_key: Option<String>,
}

fn default_waiting() -> String {
    "waiting".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ShellState {
    #[serde(default = "default_true")]
    pub active: bool,
    #[serde(default = "default_layout")]
    pub layout_mode: String,
    #[serde(default = "default_ui_shell")]
    pub ui_shell: String,
    #[serde(default = "default_true")]
    pub auto_hide_left: bool,
    #[serde(default)]
    pub left_overlay: bool,
    #[serde(default)]
    pub auto_hide_right: bool,
    #[serde(default)]
    pub right_open: bool,
    #[serde(default)]
    pub left_open: bool,
    #[serde(default)]
    pub hotbar_open: bool,
    #[serde(default)]
    pub win_strip_open: bool,
    #[serde(default = "default_mouse_mode")]
    pub mouse_mode: String,
    #[serde(default = "default_house")]
    pub house: String,
    #[serde(default)]
    pub stay_awake: bool,
    #[serde(default = "default_avatar_mode")]
    pub avatar_mode: String,
    #[serde(default)]
    pub avatar_docked: bool,
}

fn default_true() -> bool {
    true
}
fn default_layout() -> String {
    "zen".to_string()
}
fn default_ui_shell() -> String {
    "aitheros".to_string()
}
fn default_mouse_mode() -> String {
    "off".to_string()
}
fn default_house() -> String {
    "Aitherium".to_string()
}
fn default_avatar_mode() -> String {
    "both".to_string()
}

impl Default for ShellState {
    fn default() -> Self {
        Self {
            active: true,
            layout_mode: "zen".to_string(),
            ui_shell: "aitheros".to_string(),
            auto_hide_left: true,
            left_overlay: false,
            auto_hide_right: false,
            right_open: false,
            left_open: false,
            hotbar_open: false,
            win_strip_open: false,
            mouse_mode: "off".to_string(),
            house: resolve_house_name(),
            stay_awake: false,
            avatar_mode: "both".to_string(),
            avatar_docked: false,
        }
    }
}

impl ShellState {
    pub fn to_electron_json(&self) -> Value {
        let is_zen = self.layout_mode.eq_ignore_ascii_case("zen");
        json!({
            "active": self.active,
            "topBarOpen": true,
            "winStripOpen": self.win_strip_open,
            "leftOpen": self.left_open,
            "rightOpen": self.right_open,
            "hotbarOpen": self.hotbar_open,
            "autoHideLeft": self.auto_hide_left,
            "leftOverlay": self.left_overlay,
            "leftMode": if self.left_overlay { "overlay" } else { "push" },
            "autoHideRight": self.auto_hide_right,
            "layoutMode": self.layout_mode,
            "layout_mode": self.layout_mode,
            "uiShell": self.ui_shell,
            "ui_shell": self.ui_shell,
            "avatarMode": self.avatar_mode,
            "avatarDocked": self.avatar_docked,
            "zen": is_zen,
            "stayAwake": self.stay_awake,
            "mouseMode": self.mouse_mode,
            "house": self.house,
            "platform": if cfg!(windows) { "win32" } else { "linux" },
            "appBarSupported": cfg!(windows),
        })
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BrowserTabMeta {
    pub id: u64,
    pub url: String,
    pub title: String,
    /// Strictly separated profile: "human" or "agent" (isolated WebContext / UserDataFolder).
    pub profile: String,
}

#[derive(Debug, Default, Clone)]
pub struct BrowserApiState {
    pub tabs: Vec<BrowserTabMeta>,
    pub active_tab_id: u64,
    pub sidecar_open: bool,
    pub pending_cmds: Vec<Value>,
    pub sidecar_cap: String,
}

struct CachedValue {
    ts: Instant,
    value: Value,
}

#[derive(Default)]
pub struct TelemetryCache {
    host: Option<CachedValue>,
    pulse: Option<CachedValue>,
    vdesk: Option<CachedValue>,
    harness_health: Option<CachedValue>,
    harness_sessions: Option<CachedValue>,
    installed_apps: Option<CachedValue>,
    mesh: Option<CachedValue>,
}

#[allow(dead_code)]
pub struct AwdeskDaemonHandle {
    pub port: u16,
    pub owns_47931: bool,
    pub browser_only: Arc<AtomicBool>,
    pub ui_dir: PathBuf,
    pub sidecar_cap: String,
    pub state: Arc<Mutex<ShellState>>,
    pub decisions: Arc<Mutex<Vec<DecisionCard>>>,
    pub cache: Arc<Mutex<TelemetryCache>>,
    pub browser_state: Arc<Mutex<BrowserApiState>>,
    pub control_plane: ControlPlaneState,
    pub page_context: browser_parity::SharedPageContext,
    pub recorder: workspace_tools::RecorderState,
    pub latest_voice_audio: Arc<Mutex<Option<(String, Vec<u8>)>>>,
    pub ui_host: ui_host::UiHostState,
}

fn ct_eq_bytes(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for (&x, &y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

fn generate_sidecar_cap_fallback(bytes: &mut [u8; 32]) {
    use std::collections::hash_map::RandomState;
    use std::hash::{BuildHasher, Hasher};

    let pid = std::process::id() as u64;
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos() as u64)
        .unwrap_or(0);
    for (idx, chunk) in bytes.chunks_mut(8).enumerate() {
        let mut h = RandomState::new().build_hasher();
        h.write_u64(pid);
        h.write_u64(nanos);
        h.write_usize(idx);
        let val = h.finish().to_le_bytes();
        chunk.copy_from_slice(&val[..chunk.len()]);
    }
}

fn generate_sidecar_cap() -> String {
    let mut buf = [0u8; 32];
    let mut ok = false;

    #[cfg(unix)]
    {
        if let Ok(mut f) = fs::File::open("/dev/urandom") {
            if f.read_exact(&mut buf).is_ok() {
                ok = true;
            }
        }
    }

    #[cfg(windows)]
    {
        #[link(name = "bcrypt")]
        extern "system" {
            fn BCryptGenRandom(
                hAlgorithm: *mut core::ffi::c_void,
                pbBuffer: *mut u8,
                cbBuffer: u32,
                dwFlags: u32,
            ) -> i32;
        }
        const BCRYPT_USE_SYSTEM_PREFERRED_RNG: u32 = 0x00000002;
        // SAFETY: `buf` is a valid 32-byte writable stack buffer; `hAlgorithm` is null with system RNG flag.
        let status = unsafe {
            BCryptGenRandom(
                core::ptr::null_mut(),
                buf.as_mut_ptr(),
                buf.len() as u32,
                BCRYPT_USE_SYSTEM_PREFERRED_RNG,
            )
        };
        if status == 0 {
            ok = true;
        }
    }

    if !ok {
        generate_sidecar_cap_fallback(&mut buf);
    }

    let mut out = String::with_capacity(64);
    for b in buf {
        out.push_str(&format!("{b:02x}"));
    }
    out
}

pub fn now_unix() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

pub fn aither_home() -> PathBuf {
    let base = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_else(|_| ".".to_string());
    let dir = PathBuf::from(base).join(".aither");
    let _ = fs::create_dir_all(&dir);
    dir
}

pub fn resolve_house_name() -> String {
    let home = aither_home();
    for file in ["active-workspace.json", "house.json", "profile.json"] {
        let p = home.join(file);
        if let Ok(raw) = fs::read_to_string(&p) {
            if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                for key in ["brand", "house", "house_name", "name"] {
                    if let Some(s) = v.get(key).and_then(|x| x.as_str()) {
                        let clean = s.trim();
                        if !clean.is_empty() && !clean.eq_ignore_ascii_case("unknown") {
                            return clean.to_string();
                        }
                    }
                }
            }
        }
    }
    "Aitherium".to_string()
}

pub fn resolve_user_label() -> String {
    let home = aither_home();
    if let Ok(raw) = fs::read_to_string(home.join("auth.json")) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            if let Some(ap) = v.get("active_profile").and_then(|x| x.as_str()) {
                if let Some(user) = v.pointer(&format!("/profiles/{ap}/user")) {
                    for k in ["display_name", "username", "name"] {
                        if let Some(s) = user.get(k).and_then(|x| x.as_str()) {
                            let clean = s.trim();
                            if !clean.is_empty() && !clean.eq_ignore_ascii_case("root") {
                                return clean.to_string();
                            }
                        }
                    }
                }
            }
            if let Some(profs) = v.get("profiles").and_then(|x| x.as_object()) {
                for (_k, pv) in profs {
                    if let Some(user) = pv.get("user") {
                        if let Some(s) = user.get("display_name").and_then(|x| x.as_str()) {
                            let clean = s.trim();
                            if !clean.is_empty() && !clean.eq_ignore_ascii_case("root") {
                                return clean.to_string();
                            }
                        }
                    }
                }
            }
        }
    }
    std::env::var("USERNAME")
        .or_else(|_| std::env::var("USER"))
        .unwrap_or_else(|_| "Hub".to_string())
}

fn read_awconnect_local_session_in(auth_path: &Path) -> Option<Value> {
    let raw = fs::read_to_string(auth_path).ok()?;
    let v = serde_json::from_str::<Value>(&raw).ok()?;
    let active_profile = v
        .get("active_profile")
        .and_then(|x| x.as_str())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());

    let extract_token = |obj: &Value| -> Option<String> {
        for k in ["user_bearer", "access_token", "token"] {
            if let Some(s) = obj.get(k).and_then(|x| x.as_str()) {
                let clean = s.trim();
                if !clean.is_empty() {
                    return Some(clean.to_string());
                }
            }
        }
        None
    };

    let (chosen_profile, prof_val) = if let Some(profs) = v.get("profiles").and_then(|x| x.as_object()) {
        if let Some(ap) = active_profile.as_deref() {
            if let Some(p) = profs.get(ap).filter(|p| extract_token(p).is_some()) {
                (Some(ap.to_string()), p.clone())
            } else if let Some((k, p)) = profs.iter().find(|(_k, p)| extract_token(p).is_some()) {
                (Some(k.clone()), p.clone())
            } else {
                return None;
            }
        } else if let Some((k, p)) = profs.iter().find(|(_k, p)| extract_token(p).is_some()) {
            (Some(k.clone()), p.clone())
        } else {
            return None;
        }
    } else if extract_token(&v).is_some() {
        (active_profile.clone(), v.clone())
    } else {
        return None;
    };

    let bearer = extract_token(&prof_val)?;
    let mut rec = serde_json::Map::new();
    rec.insert("user_bearer".to_string(), Value::String(bearer.clone()));
    rec.insert("access_token".to_string(), Value::String(bearer));
    if let Some(ap) = chosen_profile.or(active_profile) {
        rec.insert("active_profile".to_string(), Value::String(ap));
    }
    if let Some(at) = v.get("active_tenant_id").filter(|x| !x.is_null()) {
        rec.insert("active_tenant_id".to_string(), at.clone());
    }
    for k in [
        "token_type",
        "tenant_id",
        "tenant_slug",
        "workspace_id",
        "workspace_slug",
        "username",
        "email",
        "user",
        "api_url",
        "base_url",
        "mcp_url",
        "identity_url",
        "gateway_inference_url",
        "genesis_url",
        "endpoint",
        "issuer",
        "issued_at",
        "expires_at",
        "account_tier",
        "account_tier_label",
        "scopes",
    ] {
        if let Some(val) = prof_val.get(k).filter(|x| !x.is_null()) {
            rec.insert(k.to_string(), val.clone());
        }
    }
    Some(Value::Object(rec))
}

fn resolve_hub_decisions_auth() -> Option<(String, String)> {
    let sess = read_awconnect_local_session_in(&aither_home().join("auth.json"))?;
    let bearer = sess
        .get("user_bearer")
        .or_else(|| sess.get("access_token"))
        .and_then(|x| x.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())?
        .to_string();
    let base = std::env::var("AITHER_DECISIONS_HUB_URL")
        .ok()
        .map(|s| s.trim().trim_end_matches('/').to_string())
        .filter(|s| s.starts_with("http://") || s.starts_with("https://"))
        .unwrap_or_else(|| "https://app.aitherium.com/api/decisions".to_string());
    Some((base, bearer))
}

pub fn write_desk_alive_heartbeat(port: u16, attention: &str) {
    let dir = aither_home().join("decisions");
    let _ = fs::create_dir_all(&dir);
    let payload = json!({
        "pid": std::process::id(),
        "at": now_unix(),
        "port": port,
        "attention": attention,
        "surface": "awdesk-shell",
        "version": env!("CARGO_PKG_VERSION"),
    });
    if let Ok(raw) = serde_json::to_string(&payload) {
        let _ = fs::write(dir.join(".desk-alive"), raw);
    }
}

fn resolve_harness_token() -> String {
    if let Ok(t) = std::env::var("AITHER_HARNESS_TOKEN") {
        let s = t.trim().to_string();
        if !s.is_empty() {
            return s;
        }
    }
    let home = aither_home();
    for fname in ["harness_token", "awsh.token", "harness.token"] {
        if let Ok(raw) = fs::read_to_string(home.join(fname)) {
            let s = raw.trim().to_string();
            if !s.is_empty() {
                return s;
            }
        }
    }
    String::new()
}

static PERSISTED_STATE_IO_LOCK: Mutex<()> = Mutex::new(());

pub fn load_persisted_state_from(path: &Path) -> ShellState {
    let mut st = ShellState::default();
    let _guard = PERSISTED_STATE_IO_LOCK.lock().ok();
    if let Ok(raw) = fs::read_to_string(path) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            if let Some(lm) = v.get("layout_mode").or_else(|| v.get("layoutMode")).and_then(|x| x.as_str()) {
                st.layout_mode = lm.to_string();
            }
            if let Some(sh) = v.get("ui_shell").or_else(|| v.get("uiShell")).and_then(|x| x.as_str()) {
                st.ui_shell = sh.to_string();
            }
            if let Some(b) = v.get("autoHideLeft").and_then(|x| x.as_bool()) {
                st.auto_hide_left = b;
            }
            if let Some(b) = v.get("leftOverlay").and_then(|x| x.as_bool()) {
                st.left_overlay = b;
            }
            if let Some(b) = v.get("autoHideRight").and_then(|x| x.as_bool()) {
                st.auto_hide_right = b;
            }
            if let Some(b) = v.get("rightOpen").and_then(|x| x.as_bool()) {
                st.right_open = b;
            }
            if let Some(b) = v.get("hotbarOpen").and_then(|x| x.as_bool()) {
                st.hotbar_open = b;
            }
            if let Some(b) = v.get("winStripOpen").and_then(|x| x.as_bool()) {
                st.win_strip_open = b;
            }
            if let Some(b) = v.get("active").and_then(|x| x.as_bool()) {
                st.active = b;
            }
            if let Some(am) = v.get("avatarMode").or_else(|| v.get("avatar_mode")).and_then(|x| x.as_str()) {
                let low = am.trim().to_ascii_lowercase();
                if matches!(low.as_str(), "avatar" | "fairy" | "both" | "swarm") {
                    st.avatar_mode = low;
                }
            }
            if let Some(b) = v.get("avatarDocked").or_else(|| v.get("avatar_docked")).and_then(|x| x.as_bool()) {
                st.avatar_docked = b;
            }
        }
    }
    st.house = resolve_house_name();
    st
}

pub fn load_persisted_state() -> ShellState {
    load_persisted_state_from(&aither_home().join("encasing-shell-state.json"))
}

pub fn save_persisted_state_to(path: &Path, st: &ShellState) {
    let _guard = PERSISTED_STATE_IO_LOCK.lock().ok();
    let mut doc = fs::read_to_string(path)
        .ok()
        .and_then(|r| serde_json::from_str::<Value>(&r).ok())
        .unwrap_or_else(|| json!({}));
    if let Some(obj) = doc.as_object_mut() {
        obj.insert("active".into(), json!(st.active));
        obj.insert("layout_mode".into(), json!(st.layout_mode));
        obj.insert("ui_shell".into(), json!(st.ui_shell));
        obj.insert("autoHideLeft".into(), json!(st.auto_hide_left));
        obj.insert("leftOverlay".into(), json!(st.left_overlay));
        obj.insert("autoHideRight".into(), json!(st.auto_hide_right));
        obj.insert("rightOpen".into(), json!(st.right_open));
        obj.insert("hotbarOpen".into(), json!(st.hotbar_open));
        obj.insert("winStripOpen".into(), json!(st.win_strip_open));
        obj.insert("avatarMode".into(), json!(st.avatar_mode));
        obj.insert("avatarDocked".into(), json!(st.avatar_docked));
    }
    if let Ok(pretty) = serde_json::to_string_pretty(&doc) {
        let _ = fs::write(path, pretty);
    }
}

pub fn save_persisted_state(st: &ShellState) {
    save_persisted_state_to(&aither_home().join("encasing-shell-state.json"), st);
}

pub fn load_theme() -> Value {
    let p = aither_home().join("darkglass-theme.json");
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            return v;
        }
    }
    json!({
        "id": "aither",
        "preset": "aither",
        "name": "Aither",
        "bg_deep": "#06070a",
        "bg_base": "#090b10",
        "bg_surface": "#0e1118",
        "bg_elevated": "#141925",
        "fg": "#e8edf5",
        "fg_dim": "#b8c6db",
        "muted": "#7c88a6",
        "border": "#1c2538",
        "accent_primary": "#38BDF8",
        "accent_secondary": "#8B5CF6",
        "accent": "#38BDF8",
        "accent_alt": "#8B5CF6"
    })
}

pub fn save_theme(palette: &Value) -> bool {
    let p = aither_home().join("darkglass-theme.json");
    let mut cur = load_theme();
    if let (Some(dst), Some(src)) = (cur.as_object_mut(), palette.as_object()) {
        for (k, v) in src {
            dst.insert(k.clone(), v.clone());
        }
    }
    if let Ok(raw) = serde_json::to_string_pretty(&cur) {
        return fs::write(p, raw).is_ok();
    }
    false
}

pub fn load_workspaces() -> Value {
    let home = aither_home();
    let active_rec = fs::read_to_string(home.join("active-workspace.json"))
        .ok()
        .and_then(|r| serde_json::from_str::<Value>(&r).ok())
        .unwrap_or_else(|| {
            json!({
                "id": "aitherium",
                "name": "Aitherium",
                "brand": "Aitherium",
                "slug": "aitherium",
                "tenant_id": "tnt_aitherium",
                "portal_url": "https://app.aitherium.com",
                "api_base_url": "https://api.aitherium.com",
                "oidc_issuer": "https://idp.aitherium.com",
                "accent": "#38BDF8"
            })
        });

    let mut list: Vec<Value> = fs::read_to_string(home.join("workspaces.json"))
        .ok()
        .and_then(|r| serde_json::from_str::<Value>(&r).ok())
        .and_then(|v| {
            v.as_array()
                .cloned()
                .or_else(|| v.get("workspaces").and_then(|w| w.as_array()).cloned())
        })
        .unwrap_or_default();

    if list.is_empty() {
        list.push(active_rec.clone());
        list.push(json!({
            "id": "garg",
            "name": "GargBot",
            "brand": "GargBot",
            "slug": "garg",
            "tenant_id": "tnt_garg",
            "portal_url": "https://garg.aitherium.com",
            "oidc_issuer": "https://idp.aitherium.com",
            "accent": "#E8B84B"
        }));
    }

    let active_brand = active_rec
        .get("brand")
        .or_else(|| active_rec.get("name"))
        .and_then(|x| x.as_str())
        .unwrap_or("Aitherium");
    let active_slug = active_rec
        .get("slug")
        .or_else(|| active_rec.get("id"))
        .and_then(|x| x.as_str())
        .unwrap_or("aitherium");
    let user_label = resolve_user_label();

    json!({
        "active": active_brand,
        "activeBrand": active_brand,
        "activeSlug": active_slug,
        "slug": active_slug,
        "tenant_id": active_rec.get("tenant_id").and_then(|x| x.as_str()).unwrap_or("tnt_aitherium"),
        "userLabel": user_label,
        "activeRecord": active_rec,
        "workspaces": list,
        "status": "local"
    })
}

pub fn set_active_workspace(name_or_slug: &str) -> Value {
    let needle = name_or_slug.trim().to_lowercase();
    let cur = load_workspaces();
    if let Some(arr) = cur.get("workspaces").and_then(|x| x.as_array()) {
        for item in arr {
            let slug = item.get("slug").and_then(|x| x.as_str()).unwrap_or("").to_lowercase();
            let name = item.get("name").and_then(|x| x.as_str()).unwrap_or("").to_lowercase();
            let brand = item.get("brand").and_then(|x| x.as_str()).unwrap_or("").to_lowercase();
            if slug == needle || name == needle || brand == needle {
                if let Ok(raw) = serde_json::to_string_pretty(item) {
                    let _ = fs::write(aither_home().join("active-workspace.json"), raw);
                }
                break;
            }
        }
    }
    load_workspaces()
}

pub fn load_notes() -> String {
    fs::read_to_string(aither_home().join("scratchpad.md")).unwrap_or_default()
}

pub fn save_notes(text: &str) -> bool {
    fs::write(aither_home().join("scratchpad.md"), text).is_ok()
}

pub fn load_rolodex() -> Value {
    let p = aither_home().join("rolodex.json");
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            return v;
        }
    }
    json!([
        { "id": "aitherone", "title": "AitherOne", "url": "https://app.aitherium.com/one", "category": "Workspace" },
        { "id": "studio", "title": "Eusyra Studio", "url": "https://app.aitherium.com/studio?mode=media", "category": "Creative" },
        { "id": "darkmatter", "title": "darkmatter", "url": "https://aitherium.com/?app=darkmatters", "category": "3D Engine" },
        { "id": "mission", "title": "Mission Control", "url": "http://127.0.0.1:9446", "category": "Fleet" },
        { "id": "openaw", "title": "openAW", "url": "https://www.openaw.org", "category": "Community" }
    ])
}

pub fn save_rolodex(items: &Value) -> bool {
    let p = aither_home().join("rolodex.json");
    if let Ok(raw) = serde_json::to_string_pretty(items) {
        return fs::write(p, raw).is_ok();
    }
    false
}

pub fn resolve_ui_dir(exe_dir: &Path, cli_override: Option<&Path>) -> PathBuf {
    if let Some(p) = cli_override {
        if p.exists() {
            return p.to_path_buf();
        }
    }
    let candidates = [
        exe_dir.join("ui"),
        exe_dir.join("windows"),
        exe_dir.join("..").join("windows"),
        PathBuf::from(r"D:\aitheros-ui\desktop\windows"),
        PathBuf::from("/var/mnt/d/aitheros-ui/desktop/windows"),
        PathBuf::from(r"C:\AitherOS-Data\awdesk-rust\ui"),
    ];
    for c in candidates {
        if c.join("encasing-shell-topbar.html").exists() {
            return c;
        }
    }
    exe_dir.to_path_buf()
}

fn tcp_alive(addr: &str, timeout_ms: u64) -> bool {
    addr.parse()
        .ok()
        .and_then(|sa| TcpStream::connect_timeout(&sa, Duration::from_millis(timeout_ms)).ok())
        .is_some()
}

fn resolve_relay_base_urls() -> Vec<String> {
    let mut urls = Vec::new();
    let normalize = |raw: &str| -> Option<String> {
        let s = raw.trim().trim_end_matches('/');
        if s.is_empty() {
            return None;
        }
        if s.to_ascii_lowercase().ends_with("/api/relay") {
            Some(format!("{s}/v1"))
        } else {
            Some(s.to_string())
        }
    };
    for key in ["AWRELAY_URL", "AITHER_RELAY_URL"] {
        if let Ok(v) = std::env::var(key) {
            if let Some(u) = normalize(&v) {
                urls.push(u);
            }
        }
    }
    if let Ok(raw) = fs::read_to_string(aither_home().join("relay.json")) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            for k in ["url", "relay_url"] {
                if let Some(s) = v.get(k).and_then(|x| x.as_str()) {
                    if let Some(u) = normalize(s) {
                        if !urls.contains(&u) {
                            urls.push(u);
                        }
                    }
                }
            }
        }
    }
    for fallback in [
        "https://relay.aitherium.com/api/relay/v1",
        "http://127.0.0.1:3000/api/relay/v1",
    ] {
        let s = fallback.to_string();
        if !urls.contains(&s) {
            urls.push(s);
        }
    }
    urls
}

fn resolve_relay_token() -> String {
    for key in ["AWRELAY_TOKEN", "AITHER_RELAY_TOKEN"] {
        if let Ok(v) = std::env::var(key) {
            let t = v.trim();
            if !t.is_empty() {
                return t.to_string();
            }
        }
    }
    let home = aither_home();
    if let Ok(raw) = fs::read_to_string(home.join("session-bearer")) {
        let t = raw.trim();
        if !t.is_empty() {
            return t.to_string();
        }
    }
    if let Ok(raw) = fs::read_to_string(home.join("auth.json")) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            for k in ["relay_token", "access_token", "token", "bearer"] {
                if let Some(s) = v.get(k).and_then(|x| x.as_str()) {
                    let t = s.trim();
                    if !t.is_empty() {
                        return t.to_string();
                    }
                }
            }
        }
    }
    String::new()
}

fn resolve_relay_nick() -> String {
    for key in ["AWRELAY_NICK", "AITHER_RELAY_NICK"] {
        if let Ok(v) = std::env::var(key) {
            let t = v.trim();
            if !t.is_empty() {
                return t.to_string();
            }
        }
    }
    if let Ok(raw) = fs::read_to_string(aither_home().join("auth.json")) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            for k in ["nick", "username", "handle"] {
                if let Some(s) = v.get(k).and_then(|x| x.as_str()) {
                    let t = s.trim();
                    if !t.is_empty() {
                        return t.to_string();
                    }
                }
            }
        }
    }
    std::env::var("USERNAME")
        .or_else(|_| std::env::var("USER"))
        .unwrap_or_else(|_| "operator".to_string())
}

fn relay_percent_encode(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(b as char);
            }
            _ => out.push_str(&format!("%{:02X}", b)),
        }
    }
    out
}

fn relay_query_param(raw_url: &str, key: &str) -> Option<String> {
    let q = raw_url.split_once('?')?.1;
    for pair in q.split('&') {
        let (k, v) = pair.split_once('=').unwrap_or((pair, ""));
        if k == key {
            let mut decoded = String::new();
            let bytes = v.as_bytes();
            let mut i = 0;
            while i < bytes.len() {
                if bytes[i] == b'%' && i + 2 < bytes.len() {
                    if let Ok(hex) = u8::from_str_radix(
                        std::str::from_utf8(&bytes[i + 1..i + 3]).unwrap_or(""),
                        16,
                    ) {
                        decoded.push(hex as char);
                        i += 3;
                        continue;
                    }
                } else if bytes[i] == b'+' {
                    decoded.push(' ');
                    i += 1;
                    continue;
                }
                decoded.push(bytes[i] as char);
                i += 1;
            }
            return Some(decoded);
        }
    }
    None
}

fn relay_get_first(suffix: &str, token: &str, timeout_ms: u64) -> Option<(String, Value)> {
    for base in resolve_relay_base_urls() {
        let full = format!("{base}{suffix}");
        if let Some(v) = http_get_json(&full, token, timeout_ms) {
            if v.is_object() || v.is_array() {
                return Some((base, v));
            }
        }
    }
    None
}

fn relay_post_first(suffix: &str, token: &str, body: &Value, timeout_ms: u64) -> Option<(String, Value)> {
    for base in resolve_relay_base_urls() {
        let full = format!("{base}{suffix}");
        if let Some(v) = http_post_json(&full, token, body, timeout_ms) {
            return Some((base, v));
        }
    }
    None
}

fn handle_business_relay_get(path_only: &str, raw_url: &str) -> Value {
    let tok = resolve_relay_token();
    let nick = resolve_relay_nick();
    match path_only {
        "/business/relay/buddies" | "/business/relay/channels" => {
            let ch_hit = relay_get_first("/channels", &tok, 3000)
                .or_else(|| relay_get_first("/channels?scope=community", &tok, 3000));
            let (relay_url, ch_data) = match ch_hit {
                Some((u, v)) => (u, Some(v)),
                None => (
                    resolve_relay_base_urls()
                        .into_iter()
                        .next()
                        .unwrap_or_else(|| "https://relay.aitherium.com/api/relay/v1".to_string()),
                    None,
                ),
            };
            let online = ch_data.is_some();
            let raw_ch = ch_data
                .as_ref()
                .and_then(|v| v.get("channels").and_then(|c| c.as_array()).or_else(|| v.as_array()))
                .cloned()
                .unwrap_or_default();
            let channels: Vec<Value> = raw_ch
                .into_iter()
                .filter_map(|c| {
                    if let Some(s) = c.as_str() {
                        let name = if s.starts_with('#') { s.to_string() } else { format!("#{s}") };
                        return Some(json!({ "name": name, "topic": "", "here": 0 }));
                    }
                    let name = c
                        .get("name")
                        .or_else(|| c.get("channel"))
                        .and_then(|x| x.as_str())?
                        .trim();
                    if name.is_empty() {
                        return None;
                    }
                    let norm = if name.starts_with('#') { name.to_string() } else { format!("#{name}") };
                    let topic = c.get("topic").and_then(|x| x.as_str()).unwrap_or("");
                    let here = c
                        .get("here")
                        .or_else(|| c.get("users_online"))
                        .or_else(|| c.get("member_count"))
                        .or_else(|| c.get("online"))
                        .and_then(|x| x.as_u64())
                        .unwrap_or(0);
                    Some(json!({ "name": norm, "topic": topic, "here": here }))
                })
                .collect();

            let dm_partners = http_get_json(
                &format!("{relay_url}/dms/partners?nick={}", relay_percent_encode(&nick)),
                &tok,
                2000,
            )
            .and_then(|v| v.get("partners").and_then(|p| p.as_array()).cloned())
            .unwrap_or_default();

            let users_raw = http_get_json(&format!("{relay_url}/presence"), &tok, 1800)
                .or_else(|| http_get_json(&format!("{relay_url}/users"), &tok, 1800));
            let mut people = Vec::new();
            let mut agents = Vec::new();
            if let Some(uv) = users_raw {
                let arr = uv
                    .get("users")
                    .and_then(|x| x.as_array())
                    .or_else(|| uv.as_array())
                    .cloned()
                    .unwrap_or_default();
                for u in arr {
                    let n = u
                        .get("nick")
                        .or_else(|| u.get("name"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .trim();
                    if n.is_empty() || n.eq_ignore_ascii_case(&nick) {
                        continue;
                    }
                    let is_agent = u.get("is_agent").and_then(|x| x.as_bool()).unwrap_or(false)
                        || u.get("agent").and_then(|x| x.as_bool()).unwrap_or(false)
                        || u.get("kind").and_then(|x| x.as_str()) == Some("agent");
                    let status = u
                        .get("status")
                        .and_then(|x| x.as_str())
                        .unwrap_or("online")
                        .to_ascii_lowercase();
                    let row = json!({
                        "nick": n,
                        "status": status,
                        "online": status != "offline",
                        "is_agent": is_agent,
                        "unread": 0
                    });
                    if is_agent {
                        agents.push(row);
                    } else {
                        people.push(row);
                    }
                }
            }

            json!({
                "ok": online,
                "online": online,
                "relay_url": relay_url,
                "nick": nick,
                "aim_status": "online",
                "away_message": "",
                "channels": channels,
                "people": people,
                "agents": agents,
                "dm_partners": dm_partners,
                "error": if online { "" } else { "AitherRelay unreachable" }
            })
        }
        "/business/relay/messages" => {
            let raw_ch = relay_query_param(raw_url, "channel").unwrap_or_else(|| "#general".to_string());
            let ch = if raw_ch.starts_with('#') { raw_ch } else { format!("#{raw_ch}") };
            let limit: u32 = relay_query_param(raw_url, "limit")
                .and_then(|s| s.parse().ok())
                .unwrap_or(40)
                .clamp(1, 100);
            let suffix = format!("/channels/{}/messages?limit={limit}", relay_percent_encode(&ch));
            match relay_get_first(&suffix, &tok, 3000) {
                Some((_, v)) => {
                    let msgs = v
                        .get("messages")
                        .and_then(|x| x.as_array())
                        .cloned()
                        .unwrap_or_default();
                    json!({ "ok": true, "channel": ch, "messages": msgs, "error": "" })
                }
                None => json!({ "ok": false, "channel": ch, "messages": [], "error": "AitherRelay unreachable" }),
            }
        }
        "/business/relay/dms" => {
            let suffix = format!("/dms/partners?nick={}", relay_percent_encode(&nick));
            match relay_get_first(&suffix, &tok, 3000) {
                Some((_, v)) => json!({
                    "ok": true,
                    "partners": v.get("partners").cloned().unwrap_or_else(|| json!([])),
                    "error": ""
                }),
                None => json!({ "ok": false, "partners": [], "error": "AitherRelay unreachable" }),
            }
        }
        p if p.starts_with("/business/relay/dms/") => {
            let partner = p.trim_start_matches("/business/relay/dms/");
            let limit: u32 = relay_query_param(raw_url, "limit")
                .and_then(|s| s.parse().ok())
                .unwrap_or(50)
                .clamp(1, 100);
            let suffix = format!(
                "/dms/{}?nick={}&limit={limit}",
                relay_percent_encode(partner),
                relay_percent_encode(&nick)
            );
            match relay_get_first(&suffix, &tok, 3000) {
                Some((_, v)) => json!({
                    "ok": true,
                    "partner": partner,
                    "messages": v.get("messages").cloned().unwrap_or_else(|| json!([])),
                    "error": ""
                }),
                None => json!({ "ok": false, "partner": partner, "messages": [], "error": "AitherRelay unreachable" }),
            }
        }
        "/business/relay/forums/categories" => match relay_get_first("/forum/categories", &tok, 3000) {
            Some((_, v)) => json!({
                "ok": true,
                "categories": v.get("categories").cloned().unwrap_or_else(|| json!([])),
                "error": ""
            }),
            None => json!({ "ok": false, "categories": [], "error": "AitherRelay unreachable" }),
        },
        _ => json!({ "ok": false, "error": format!("unknown business relay route: {path_only}") }),
    }
}

fn handle_business_relay_post(path_only: &str, body: &Value) -> Value {
    let tok = resolve_relay_token();
    let nick = resolve_relay_nick();
    match path_only {
        "/business/relay/messages" => {
            let raw_ch = body.get("channel").and_then(|x| x.as_str()).unwrap_or("#general");
            let ch = if raw_ch.starts_with('#') { raw_ch.to_string() } else { format!("#{raw_ch}") };
            let text = body
                .get("content")
                .or_else(|| body.get("text"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .trim();
            if text.is_empty() {
                return json!({ "ok": false, "error": "message content cannot be empty" });
            }
            let suffix = format!("/channels/{}/messages", relay_percent_encode(&ch));
            match relay_post_first(&suffix, &tok, &json!({ "nick": nick, "content": text }), 4000) {
                Some((_, v)) => json!({ "ok": true, "channel": ch, "data": v, "error": "" }),
                None => json!({ "ok": false, "channel": ch, "error": "Failed to send message to AitherRelay" }),
            }
        }
        "/business/relay/dms" => {
            let partner = body
                .get("partner")
                .or_else(|| body.get("to_nick"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .trim();
            let text = body
                .get("content")
                .or_else(|| body.get("text"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .trim();
            if partner.is_empty() || text.is_empty() {
                return json!({ "ok": false, "error": "partner and content are required" });
            }
            let suffix = format!("/dms?nick={}", relay_percent_encode(&nick));
            match relay_post_first(&suffix, &tok, &json!({ "to_nick": partner, "content": text }), 4000) {
                Some((_, v)) => json!({ "ok": true, "partner": partner, "data": v, "error": "" }),
                None => json!({ "ok": false, "partner": partner, "error": "Failed to send DM" }),
            }
        }
        "/business/relay/presence" => {
            let status = body.get("status").and_then(|x| x.as_str()).unwrap_or("online");
            let away_message = body.get("away_message").and_then(|x| x.as_str()).unwrap_or("");
            let synced = relay_post_first(
                "/presence",
                &tok,
                &json!({ "nick": nick, "status": status, "away_message": away_message }),
                2500,
            )
            .is_some();
            json!({
                "ok": true,
                "synced": synced,
                "presence": { "status": status, "away_message": away_message }
            })
        }
        _ => json!({ "ok": false, "error": format!("unknown business relay route: {path_only}") }),
    }
}

fn http_get_json(url: &str, token: &str, timeout_ms: u64) -> Option<Value> {
    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_millis(timeout_ms))
        .build();
    let mut req = agent.get(url).set("Accept", "application/json");
    if !token.is_empty() {
        req = req
            .set("Authorization", &format!("Bearer {token}"))
            .set("X-Aither-Harness-Token", token);
    }
    req.call().ok()?.into_json::<Value>().ok()
}

fn http_post_json(url: &str, token: &str, body: &Value, timeout_ms: u64) -> Option<Value> {
    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_millis(timeout_ms))
        .build();
    let mut req = agent
        .post(url)
        .set("Accept", "application/json")
        .set("Content-Type", "application/json");
    if !token.is_empty() {
        req = req
            .set("Authorization", &format!("Bearer {token}"))
            .set("X-Aither-Harness-Token", token);
    }
    req.send_json(body.clone()).ok()?.into_json::<Value>().ok()
}

pub fn fetch_pulse_cached(cache: &Arc<Mutex<TelemetryCache>>) -> Value {
    if let Ok(c) = cache.lock() {
        if let Some(ref entry) = c.pulse {
            if entry.ts.elapsed() < Duration::from_secs(15) {
                return entry.value.clone();
            }
        }
    }
    let val = http_get_json("https://pulse.aitherium.com/status", "", 3000)
        .unwrap_or_else(|| json!({ "ok": false, "hosts": [] }));
    if let Ok(mut c) = cache.lock() {
        c.pulse = Some(CachedValue {
            ts: Instant::now(),
            value: val.clone(),
        });
    }
    val
}

static HOST_TELEM_IN_FLIGHT: std::sync::atomic::AtomicBool =
    std::sync::atomic::AtomicBool::new(false);

pub fn fetch_host_telemetry_cached(cache: &Arc<Mutex<TelemetryCache>>, force: bool) -> Value {
    let stale = if let Ok(c) = cache.lock() {
        if let Some(ref entry) = c.host {
            if !force && entry.ts.elapsed() < Duration::from_secs(5) {
                return entry.value.clone();
            }
            Some(entry.value.clone())
        } else {
            None
        }
    } else {
        None
    };
    if !force
        && HOST_TELEM_IN_FLIGHT
            .compare_exchange(
                false,
                true,
                std::sync::atomic::Ordering::SeqCst,
                std::sync::atomic::Ordering::SeqCst,
            )
            .is_err()
    {
        return stale.unwrap_or_else(|| win32_ops::read_host_telemetry_fast(false));
    }
    struct ResetGuard;
    impl Drop for ResetGuard {
        fn drop(&mut self) {
            HOST_TELEM_IN_FLIGHT.store(false, std::sync::atomic::Ordering::SeqCst);
        }
    }
    let _reset = if !force { Some(ResetGuard) } else { None };
    let awsh_ok = tcp_alive("127.0.0.1:8362", 180) || tcp_alive("127.0.0.1:8363", 180);
    let val = win32_ops::read_host_telemetry(awsh_ok);
    if let Ok(mut c) = cache.lock() {
        c.host = Some(CachedValue {
            ts: Instant::now(),
            value: val.clone(),
        });
    }
    val
}

pub fn fetch_vdesk_cached(cache: &Arc<Mutex<TelemetryCache>>, force: bool) -> Value {
    if !force {
        if let Ok(c) = cache.lock() {
            if let Some(ref entry) = c.vdesk {
                if entry.ts.elapsed() < Duration::from_secs(5) {
                    return entry.value.clone();
                }
            }
        }
    }
    let val = win32_ops::read_virtual_desktops();
    if let Ok(mut c) = cache.lock() {
        c.vdesk = Some(CachedValue {
            ts: Instant::now(),
            value: val.clone(),
        });
    }
    val
}

pub fn fetch_installed_apps_cached(cache: &Arc<Mutex<TelemetryCache>>) -> Value {
    if let Ok(c) = cache.lock() {
        if let Some(ref entry) = c.installed_apps {
            if entry.ts.elapsed() < Duration::from_secs(120) {
                return entry.value.clone();
            }
        }
    }
    let val = win32_ops::scan_installed_apps();
    if let Ok(mut c) = cache.lock() {
        c.installed_apps = Some(CachedValue {
            ts: Instant::now(),
            value: val.clone(),
        });
    }
    val
}

pub fn fetch_mesh_cached(cache: &Arc<Mutex<TelemetryCache>>, force: bool) -> Value {
    if !force {
        if let Ok(c) = cache.lock() {
            if let Some(ref entry) = c.mesh {
                if entry.ts.elapsed() < Duration::from_secs(8) {
                    return entry.value.clone();
                }
            }
        }
    }
    let val = win32_ops::read_mesh_status();
    if let Ok(mut c) = cache.lock() {
        c.mesh = Some(CachedValue {
            ts: Instant::now(),
            value: val.clone(),
        });
    }
    val
}

pub fn fetch_harness_health_cached(cache: &Arc<Mutex<TelemetryCache>>) -> Value {
    if let Ok(c) = cache.lock() {
        if let Some(ref entry) = c.harness_health {
            if entry.ts.elapsed() < Duration::from_secs(4) {
                return entry.value.clone();
            }
        }
    }
    let tok = resolve_harness_token();
    let targets = [
        ("wsl", "http://127.0.0.1:8362"),
        ("win", "http://127.0.0.1:8363"),
    ];
    let mut daemons = Vec::new();
    let mut total_sessions: u64 = 0;
    let mut any_ok = false;

    for (lane, base) in targets {
        if let Some(v) = http_get_json(&format!("{base}/health"), &tok, 1200) {
            let ok = v.get("ok").and_then(|x| x.as_bool()).unwrap_or(true);
            let dir_rows = v.pointer("/directory/rows").and_then(|x| x.as_u64()).unwrap_or(0);
            let live_sess = v.get("sessions").and_then(|x| x.as_u64()).unwrap_or(0);
            let count = dir_rows.max(live_sess);
            if ok {
                any_ok = true;
            }
            total_sessions += live_sess;
            daemons.push(json!({
                "lane": lane,
                "url": base,
                "ok": ok,
                "sessions": count,
                "activeSessions": live_sess,
                "directoryRows": dir_rows,
            }));
        } else {
            daemons.push(json!({
                "lane": lane,
                "url": base,
                "ok": false,
                "sessions": 0,
            }));
        }
    }

    let val = json!({
        "ok": any_ok,
        "sessions": total_sessions,
        "daemons": daemons
    });
    if let Ok(mut c) = cache.lock() {
        c.harness_health = Some(CachedValue {
            ts: Instant::now(),
            value: val.clone(),
        });
    }
    val
}

pub fn fetch_harness_sessions_cached(cache: &Arc<Mutex<TelemetryCache>>) -> Value {
    if let Ok(c) = cache.lock() {
        if let Some(ref entry) = c.harness_sessions {
            if entry.ts.elapsed() < Duration::from_secs(4) {
                return entry.value.clone();
            }
        }
    }
    let tok = resolve_harness_token();
    let targets = [
        ("wsl", "http://127.0.0.1:8362"),
        ("win", "http://127.0.0.1:8363"),
    ];
    let mut merged: Vec<Value> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    let mut any_ok = false;

    for (lane, base) in targets {
        let mut rows: Option<Vec<Value>> = None;
        for ep in ["/sessions/unified", "/sessions", "/directory"] {
            if let Some(v) = http_get_json(&format!("{base}{ep}"), &tok, 1800) {
                any_ok = true;
                if let Some(arr) = v
                    .get("sessions")
                    .or_else(|| v.get("rows"))
                    .and_then(|x| x.as_array())
                {
                    if !arr.is_empty() {
                        rows = Some(arr.clone());
                        break;
                    }
                } else if let Some(arr) = v.as_array() {
                    if !arr.is_empty() {
                        rows = Some(arr.clone());
                        break;
                    }
                }
            }
        }
        if let Some(list) = rows {
            for mut item in list {
                let id = item
                    .get("id")
                    .or_else(|| item.get("session_id"))
                    .or_else(|| item.get("pid"))
                    .map(|x| x.to_string())
                    .unwrap_or_default();
                let key = if id.is_empty() {
                    format!("{lane}:{}", merged.len())
                } else {
                    id
                };
                if seen.insert(key) {
                    if let Some(obj) = item.as_object_mut() {
                        obj.entry("lane").or_insert_with(|| json!(lane));
                        obj.entry("daemon").or_insert_with(|| json!(base));
                    }
                    merged.push(item);
                }
            }
        }
    }

    let val = json!({
        "ok": any_ok,
        "sessions": merged,
        "count": merged.len()
    });
    if let Ok(mut c) = cache.lock() {
        c.harness_sessions = Some(CachedValue {
            ts: Instant::now(),
            value: val.clone(),
        });
    }
    val
}

fn normalize_decision_card_value(c: &Value) -> Option<Value> {
    let id = c.get("id").and_then(|x| x.as_str()).map(str::trim).unwrap_or("");
    if id.is_empty() {
        return None;
    }
    let status = c
        .get("status")
        .and_then(|x| x.as_str())
        .map(|s| s.trim().to_ascii_lowercase())
        .unwrap_or_default();
    if !matches!(status.as_str(), "open" | "pending" | "waiting") {
        return None;
    }
    let summary = c.get("summary").and_then(|x| x.as_str()).unwrap_or("").trim();
    let title = c
        .get("title")
        .and_then(|x| x.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(summary);
    let agent = c
        .get("agent")
        .and_then(|x| x.as_str())
        .or_else(|| c.pointer("/source/agent").and_then(|x| x.as_str()))
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("aither");
    let urgency = c
        .get("urgency")
        .and_then(|x| x.as_str())
        .map(|s| s.trim().to_ascii_lowercase())
        .unwrap_or_default();
    let urgent = c.get("urgent").and_then(|x| x.as_bool()).unwrap_or_else(|| {
        matches!(urgency.as_str(), "high" | "critical" | "urgent")
    });
    let recommend = c.get("recommend").and_then(|x| x.as_str()).unwrap_or("");
    let default_key = c
        .get("defaultKey")
        .or_else(|| c.get("default_key"))
        .and_then(|x| x.as_str())
        .unwrap_or("");
    let created_at = c
        .get("created_at")
        .and_then(|x| x.as_f64().or_else(|| x.as_u64().map(|u| u as f64)))
        .unwrap_or(0.0);

    let dedupe_key = c
        .get("dedupe_key")
        .or_else(|| c.get("dedupeKey"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim();

    Some(json!({
        "id": id,
        "title": title,
        "summary": if summary.is_empty() { title } else { summary },
        "agent": agent,
        "status": status,
        "state": status,
        "urgent": urgent,
        "urgency": if urgency.is_empty() { if urgent { "high" } else { "normal" } } else { urgency.as_str() },
        "facts": c.get("facts").cloned().unwrap_or_else(|| json!([])),
        "options": c.get("options").cloned().unwrap_or_else(|| json!([])),
        "recommend": recommend,
        "defaultKey": default_key,
        "dedupeKey": dedupe_key,
        "created_at": created_at,
    }))
}

pub fn read_disk_decision_cards_in(dir: &Path) -> Vec<Value> {
    let mut cards: Vec<(bool, f64, Value)> = Vec::new();
    let Ok(rd) = fs::read_dir(dir) else {
        return Vec::new();
    };
    for entry in rd.flatten() {
        let p = entry.path();
        let Some(fname) = p.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if fname.starts_with('.') || !fname.ends_with(".json") || !p.is_file() {
            continue;
        }
        let Ok(raw) = fs::read_to_string(&p) else {
            continue;
        };
        let Ok(v) = serde_json::from_str::<Value>(&raw) else {
            continue;
        };
        if let Some(norm) = normalize_decision_card_value(&v) {
            let urg = norm.get("urgent").and_then(|x| x.as_bool()).unwrap_or(false);
            let ts = norm.get("created_at").and_then(|x| x.as_f64()).unwrap_or(0.0);
            cards.push((urg, ts, norm));
        }
    }
    cards.sort_by(|a, b| {
        b.0.cmp(&a.0)
            .then_with(|| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal))
    });
    cards.into_iter().map(|(_, _, v)| v).collect()
}

static DISK_DECISIONS_CACHE: std::sync::OnceLock<Mutex<Option<(Instant, Vec<Value>)>>> =
    std::sync::OnceLock::new();
static HARNESS_DECISIONS_CACHE: std::sync::OnceLock<Mutex<Option<(Instant, Vec<Value>)>>> =
    std::sync::OnceLock::new();
static HUB_DECISIONS_CACHE: std::sync::OnceLock<Mutex<Option<(Instant, Vec<Value>)>>> =
    std::sync::OnceLock::new();

pub fn read_disk_decision_cards() -> Vec<Value> {
    let lock = DISK_DECISIONS_CACHE.get_or_init(|| Mutex::new(None));
    if let Ok(guard) = lock.lock() {
        if let Some((ts, ref cached)) = *guard {
            if ts.elapsed() < Duration::from_millis(1500) {
                return cached.clone();
            }
        }
    }
    let fresh = read_disk_decision_cards_in(&aither_home().join("decisions"));
    if let Ok(mut guard) = lock.lock() {
        *guard = Some((Instant::now(), fresh.clone()));
    }
    fresh
}

fn invalidate_disk_decisions_cache() {
    for cell in [&DISK_DECISIONS_CACHE, &HARNESS_DECISIONS_CACHE, &HUB_DECISIONS_CACHE] {
        if let Some(lock) = cell.get() {
            if let Ok(mut guard) = lock.lock() {
                *guard = None;
            }
        }
    }
}

fn fetch_harness_decision_cards(timeout_ms: u64) -> Vec<Value> {
    if timeout_ms == 0 {
        return Vec::new();
    }
    let lock = HARNESS_DECISIONS_CACHE.get_or_init(|| Mutex::new(None));
    if let Ok(guard) = lock.lock() {
        if let Some((ts, ref cached)) = *guard {
            if ts.elapsed() < Duration::from_secs(3) {
                return cached.clone();
            }
        }
    }
    let tok = resolve_harness_token();
    let mut cards = Vec::new();
    let mut seen = HashSet::new();
    for base in ["http://127.0.0.1:8362", "http://127.0.0.1:8363"] {
        if let Some(v) = http_get_json(&format!("{base}/decisions?status=open"), &tok, timeout_ms.min(600)) {
            let arr = v
                .get("decisions")
                .and_then(|x| x.as_array())
                .or_else(|| v.as_array());
            if let Some(list) = arr {
                for c in list {
                    if let Some(norm) = normalize_decision_card_value(c) {
                        let cid = norm.get("id").and_then(|x| x.as_str()).unwrap_or("").to_string();
                        if !cid.is_empty() && seen.insert(cid) {
                            cards.push(norm);
                        }
                    }
                }
            }
        }
    }
    if let Ok(mut guard) = lock.lock() {
        *guard = Some((Instant::now(), cards.clone()));
    }
    cards
}

fn fetch_hub_decision_cards(timeout_ms: u64) -> Vec<Value> {
    if timeout_ms < 400 {
        return Vec::new();
    }
    let lock = HUB_DECISIONS_CACHE.get_or_init(|| Mutex::new(None));
    if let Ok(guard) = lock.lock() {
        if let Some((ts, ref cached)) = *guard {
            if ts.elapsed() < Duration::from_secs(8) {
                return cached.clone();
            }
        }
    }
    let mut cards = Vec::new();
    if let Some((base, bearer)) = resolve_hub_decisions_auth() {
        if let Some(v) = http_get_json(&format!("{base}?status=open"), &bearer, timeout_ms.min(1800)) {
            let arr = v
                .get("decisions")
                .and_then(|x| x.as_array())
                .or_else(|| v.as_array());
            if let Some(list) = arr {
                for c in list {
                    if let Some(norm) = normalize_decision_card_value(c) {
                        cards.push(norm);
                    }
                }
            }
        }
    }
    if let Ok(mut guard) = lock.lock() {
        *guard = Some((Instant::now(), cards.clone()));
    }
    cards
}

fn decision_alias_keys(card: &Value) -> Vec<String> {
    let mut keys = Vec::new();
    if let Some(id) = card.get("id").and_then(|x| x.as_str()).map(str::trim).filter(|s| !s.is_empty()) {
        keys.push(id.to_string());
    }
    if let Some(dk) = card
        .get("dedupeKey")
        .or_else(|| card.get("dedupe_key"))
        .and_then(|x| x.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        keys.push(format!("dk:{dk}"));
        if let Some(rest) = dk.strip_prefix("mesh:") {
            if let Some((_, local_id)) = rest.rsplit_once(':') {
                if !local_id.is_empty() {
                    keys.push(local_id.to_string());
                }
            }
        } else if let Some(hub_id) = dk.strip_prefix("hub-mirror:") {
            if !hub_id.is_empty() {
                keys.push(hub_id.to_string());
            }
        }
    }
    keys
}

pub fn answer_disk_decision_in(dir: &Path, id: &str, key: &str) -> bool {
    let clean = id.trim();
    if clean.is_empty()
        || clean.contains('/')
        || clean.contains('\\')
        || clean.contains("..")
        || clean.contains('\0')
        || clean.contains(':')
    {
        return false;
    }
    let candidate = dir.join(format!("{clean}.json"));
    if !candidate.is_file() {
        return false;
    }
    let Ok(raw) = fs::read_to_string(&candidate) else {
        return false;
    };
    let Ok(mut doc) = serde_json::from_str::<Value>(&raw) else {
        return false;
    };
    if let Some(obj) = doc.as_object_mut() {
        obj.insert("status".to_string(), json!("answered"));
        obj.insert("answer".to_string(), json!(key));
        obj.insert("answer_key".to_string(), json!(key));
        obj.insert("answered_at".to_string(), json!(now_unix()));
        obj.insert("answered_via".to_string(), json!("awdesk-shell"));
    }
    if let Ok(pretty) = serde_json::to_string_pretty(&doc) {
        let ok = fs::write(&candidate, pretty).is_ok();
        if ok {
            invalidate_disk_decisions_cache();
        }
        return ok;
    }
    false
}

pub fn fetch_waiting_inbox_with_timeout(
    owns_47931: bool,
    local: &Arc<Mutex<Vec<DecisionCard>>>,
    remote_timeout_ms: u64,
) -> Vec<Value> {
    let mut out: Vec<Value> = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    let mut answered_ids: HashSet<String> = HashSet::new();

    if let Ok(list) = local.lock() {
        for d in list.iter() {
            let st = d.status.trim().to_ascii_lowercase();
            if matches!(st.as_str(), "waiting" | "open" | "pending") {
                if !d.id.is_empty() && seen.insert(d.id.clone()) {
                    out.push(serde_json::to_value(d).unwrap_or_else(|_| json!({})));
                }
            } else if !d.id.is_empty() {
                answered_ids.insert(d.id.clone());
            }
        }
    }

    let push_if_new = |card: Value, out: &mut Vec<Value>, seen: &mut HashSet<String>, answered: &HashSet<String>| {
        let aliases = decision_alias_keys(&card);
        if aliases.is_empty() {
            return;
        }
        if aliases.iter().any(|k| answered.contains(k) || seen.contains(k)) {
            return;
        }
        for k in aliases {
            seen.insert(k);
        }
        out.push(card);
    };

    if !owns_47931 && remote_timeout_ms > 0 {
        if let Some(v) = http_get_json("http://127.0.0.1:47931/decisions", "", remote_timeout_ms) {
            if let Some(arr) = v.get("decisions").and_then(|x| x.as_array()) {
                for c in arr {
                    if let Some(norm) = normalize_decision_card_value(c) {
                        push_if_new(norm, &mut out, &mut seen, &answered_ids);
                    }
                }
            }
        }
    }

    // Live local/WSL2 harness (:8362/:8363) first so fresh WSL2 cards surface in <4s (not 15m fanout)
    for harness_card in fetch_harness_decision_cards(remote_timeout_ms) {
        push_if_new(harness_card, &mut out, &mut seen, &answered_ids);
    }

    for disk_card in read_disk_decision_cards() {
        push_if_new(disk_card, &mut out, &mut seen, &answered_ids);
    }

    // Mesh Hub fallback so cards raised on Onyx Zero / phone / remote nodes surface too
    for hub_card in fetch_hub_decision_cards(remote_timeout_ms) {
        push_if_new(hub_card, &mut out, &mut seen, &answered_ids);
    }

    out.sort_by(|a, b| {
        let ua = a.get("urgent").and_then(|x| x.as_bool()).unwrap_or(false);
        let ub = b.get("urgent").and_then(|x| x.as_bool()).unwrap_or(false);
        let ta = a.get("created_at").and_then(|x| x.as_f64()).unwrap_or(0.0);
        let tb = b.get("created_at").and_then(|x| x.as_f64()).unwrap_or(0.0);
        ub.cmp(&ua)
            .then_with(|| tb.partial_cmp(&ta).unwrap_or(std::cmp::Ordering::Equal))
    });

    out
}

pub fn fetch_waiting_inbox(owns_47931: bool, local: &Arc<Mutex<Vec<DecisionCard>>>) -> Vec<Value> {
    fetch_waiting_inbox_with_timeout(owns_47931, local, 1000)
}

pub fn fetch_waiting_count_fast(owns_47931: bool, local: &Arc<Mutex<Vec<DecisionCard>>>) -> usize {
    fetch_waiting_inbox_with_timeout(owns_47931, local, 150).len()
}

fn fetch_mc_snapshot() -> Value {
    if let Some(v) = http_get_json("http://127.0.0.1:9446/api/snapshot", "", 1500) {
        return v;
    }
    let awsh_up = tcp_alive("127.0.0.1:8362", 120) || tcp_alive("127.0.0.1:8363", 120);
    let mc_up = tcp_alive("127.0.0.1:9446", 120);
    let gpu_up = tcp_alive("127.0.0.1:8126", 120) || tcp_alive("127.0.0.1:10000", 120);
    let voice_up = tcp_alive("127.0.0.1:8084", 120);
    let router_up = tcp_alive("127.0.0.1:8150", 120);
    let one_up = tcp_alive("127.0.0.1:8224", 120);
    let strata_up = tcp_alive("127.0.0.1:9445", 120);
    let nexus_up = tcp_alive("127.0.0.1:8225", 120);
    let flags = [awsh_up, mc_up, gpu_up, voice_up, router_up, one_up, strata_up, nexus_up];
    let services_up = flags.iter().filter(|&&b| b).count();
    json!({
        "ok": true,
        "house": resolve_house_name(),
        "servicesUp": services_up,
        "servicesTotal": flags.len(),
        "services": {
            "awsh": awsh_up,
            "missionControl": mc_up,
            "localGpu": gpu_up,
            "aitherVoice": voice_up,
            "router": router_up,
            "aitherOne": one_up,
            "strata": strata_up,
            "nexus": nexus_up
        }
    })
}

fn load_expeditions_list(cache: &Arc<Mutex<TelemetryCache>>) -> Vec<Value> {
    let mut items: Vec<Value> = Vec::new();
    let mut seen_ids: HashSet<String> = HashSet::new();

    if let Some(v) = http_get_json("http://127.0.0.1:9446/api/expeditions", "", 1200) {
        let arr = v
            .as_array()
            .cloned()
            .or_else(|| v.get("expeditions").and_then(|x| x.as_array()).cloned())
            .unwrap_or_default();
        for it in arr {
            let id = it
                .get("fullId")
                .or_else(|| it.get("id"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            if id.is_empty() || seen_ids.insert(id) {
                items.push(it);
            }
        }
    }

    if items.is_empty() {
        let p = aither_home().join("expeditions.json");
        if let Ok(raw) = fs::read_to_string(&p) {
            if let Ok(v) = serde_json::from_str::<Value>(&raw) {
                let arr = v
                    .as_array()
                    .cloned()
                    .or_else(|| v.get("expeditions").and_then(|x| x.as_array()).cloned())
                    .unwrap_or_default();
                for mut it in arr {
                    if let Some(obj) = it.as_object_mut() {
                        obj.entry("kind").or_insert_with(|| json!("expedition"));
                    }
                    let id = it
                        .get("fullId")
                        .or_else(|| it.get("id"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .to_string();
                    if id.is_empty() || seen_ids.insert(id) {
                        items.push(it);
                    }
                }
            }
        }
    }

    let sess_res = fetch_harness_sessions_cached(cache);
    if let Some(arr) = sess_res.get("sessions").and_then(|x| x.as_array()) {
        for s in arr.iter().take(6) {
            let sid = s
                .get("session_id")
                .or_else(|| s.get("id"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            if !sid.is_empty() && seen_ids.contains(&sid) {
                continue;
            }
            let st = s
                .get("status")
                .or_else(|| s.get("state"))
                .and_then(|x| x.as_str())
                .unwrap_or("active");
            if matches!(
                st.to_ascii_lowercase().as_str(),
                "ended" | "stopped" | "exited" | "closed" | "dead"
            ) {
                continue;
            }
            let title = s
                .get("title")
                .or_else(|| s.pointer("/focus/latest"))
                .or_else(|| s.pointer("/focus/goal"))
                .or_else(|| s.get("cwd"))
                .and_then(|x| x.as_str())
                .unwrap_or("awsh run");
            if !sid.is_empty() {
                seen_ids.insert(sid.clone());
            }
            items.push(json!({
                "id": sid,
                "title": title,
                "status": st,
                "kind": "run",
                "pending_gates": 0
            }));
        }
    }

    items
}

fn load_mc_mdm_state() -> Value {
    let p = aither_home().join("mc-mdm.json");
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(mut v) = serde_json::from_str::<Value>(&raw) {
            if let Some(obj) = v.as_object_mut() {
                obj.entry("meshTarget").or_insert_with(|| json!({ "target": "auto", "posture": "fleet-multi" }));
                obj.entry("workerLending").or_insert_with(|| json!({
                    "worker_on": false, "kv_lending": false, "only_charging": true, "only_wifi": true, "parallel": 1
                }));
                obj.entry("hearthConsent").or_insert_with(|| json!({
                    "calendar_read_only": false, "mail_read_only": false, "continuous_voice": false, "wear_style": "aither"
                }));
                obj.entry("devicePolicy").or_insert_with(|| json!({ "profile_kind": "owner", "child_restricted": false }));
            }
            return v;
        }
    }
    json!({
        "meshTarget": { "target": "auto", "posture": "fleet-multi" },
        "workerLending": { "worker_on": false, "kv_lending": false, "only_charging": true, "only_wifi": true, "parallel": 1 },
        "hearthConsent": { "calendar_read_only": false, "mail_read_only": false, "continuous_voice": false, "wear_style": "aither" },
        "devicePolicy": { "profile_kind": "owner", "child_restricted": false }
    })
}

fn save_mc_mdm_state(v: &Value) {
    let p = aither_home().join("mc-mdm.json");
    if let Ok(raw) = serde_json::to_string_pretty(v) {
        let _ = fs::write(p, raw);
    }
}

fn parse_bool_str(s: &str) -> Option<bool> {
    match s.trim().to_ascii_lowercase().as_str() {
        "true" | "1" | "on" | "yes" => Some(true),
        "false" | "0" | "off" | "no" => Some(false),
        _ => None,
    }
}

fn local_mc_exec_fallback(
    cmd: &str,
    cache: &Arc<Mutex<TelemetryCache>>,
) -> Value {
    let clean = cmd.trim();
    let low = clean.to_ascii_lowercase();
    if low == "awsh status" || low == "status" {
        let hh = fetch_harness_health_cached(cache);
        let hs = fetch_harness_sessions_cached(cache);
        let ok = hh.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
        let count = hs.get("count").and_then(|x| x.as_u64()).unwrap_or(0);
        let daemons = hh
            .get("daemons")
            .and_then(|x| x.as_array())
            .map(|arr| {
                arr.iter()
                    .map(|d| {
                        format!(
                            "  {} ({}) : {}",
                            d.get("lane").and_then(|x| x.as_str()).unwrap_or("?"),
                            d.get("url").and_then(|x| x.as_str()).unwrap_or(""),
                            if d.get("ok").and_then(|x| x.as_bool()).unwrap_or(false) { "UP" } else { "OFF" }
                        )
                    })
                    .collect::<Vec<_>>()
                    .join("\n")
            })
            .unwrap_or_default();
        return json!({
            "ok": true,
            "localFallback": true,
            "output": format!("awsh daemon: {}\nlive sessions: {}\n{}", if ok { "ONLINE" } else { "OFFLINE" }, count, daemons)
        });
    }
    if low == "gpu" {
        let tel = fetch_host_telemetry_cached(cache, true);
        let gpu_name = tel.get("gpuName").and_then(|x| x.as_str()).filter(|s| !s.is_empty()).unwrap_or("No GPU detected");
        let used_mib = tel.get("vramUsed").and_then(|x| x.as_f64()).unwrap_or(0.0);
        let tot_mib = tel.get("vramTot").and_then(|x| x.as_f64()).unwrap_or(0.0);
        let util = tel.get("gpuUtil").and_then(|x| x.as_u64()).unwrap_or(0);
        let temp = tel.get("gpuTemp").and_then(|x| x.as_u64()).unwrap_or(0);
        let ram_u = tel.get("ramUsedGb").and_then(|x| x.as_str()).unwrap_or("?");
        let ram_t = tel.get("ramTotGb").and_then(|x| x.as_str()).unwrap_or("?");
        let ram_p = tel.get("ramPct").and_then(|x| x.as_u64()).unwrap_or(0);
        return json!({
            "ok": true,
            "localFallback": true,
            "output": format!(
                "GPU: {} | VRAM: {:.2}/{:.2} GiB ({:.0}/{:.0} MiB) | Util: {}% | Temp: {}C\nHost RAM: {}/{} GB ({}%)",
                gpu_name, used_mib / 1024.0, tot_mib / 1024.0, used_mib, tot_mib, util, temp, ram_u, ram_t, ram_p
            )
        });
    }
    if low == "adk doctor" || low == "doctor" {
        let checks = [
            ("awdesk-shell :47931", tcp_alive("127.0.0.1:47931", 120)),
            ("awsh-wsl     :8362", tcp_alive("127.0.0.1:8362", 120)),
            ("awsh-win     :8363", tcp_alive("127.0.0.1:8363", 120)),
            ("awzeal-35b   :8126", tcp_alive("127.0.0.1:8126", 120)),
            ("router       :8150", tcp_alive("127.0.0.1:8150", 120)),
            ("aither-voice :8084", tcp_alive("127.0.0.1:8084", 120)),
            ("mission-ctrl :9446", tcp_alive("127.0.0.1:9446", 120)),
            ("obscura-mcp  :3000", tcp_alive("127.0.0.1:3000", 120)),
            ("aitherone    :8224", tcp_alive("127.0.0.1:8224", 120)),
            ("strata       :9445", tcp_alive("127.0.0.1:9445", 120)),
        ];
        let lines: Vec<String> = checks
            .iter()
            .map(|(lbl, up)| format!("  [{}] {}", if *up { "OK" } else { "--" }, lbl))
            .collect();
        return json!({
            "ok": true,
            "localFallback": true,
            "output": format!("adk doctor (local probe):\n{}", lines.join("\n"))
        });
    }
    if low == "fleet" {
        let pulse = fetch_pulse_cached(cache);
        let mesh = fetch_mesh_cached(cache, false);
        let host_lines: Vec<String> = pulse
            .get("hosts")
            .and_then(|x| x.as_array())
            .map(|arr| {
                arr.iter()
                    .map(|h| {
                        format!(
                            "  {} {}/{} up (stale={})",
                            h.get("host").and_then(|x| x.as_str()).unwrap_or("?"),
                            h.get("units_active").and_then(|x| x.as_u64()).unwrap_or(0),
                            h.get("units_total").and_then(|x| x.as_u64()).unwrap_or(0),
                            h.get("stale").and_then(|x| x.as_bool()).unwrap_or(false),
                        )
                    })
                    .collect()
            })
            .unwrap_or_default();
        let peer_lines: Vec<String> = mesh
            .get("peers")
            .and_then(|x| x.as_array())
            .map(|arr| {
                arr.iter()
                    .take(8)
                    .map(|p| {
                        format!(
                            "  {} {} ({})",
                            p.get("hostname").and_then(|x| x.as_str()).unwrap_or("?"),
                            p.get("ip4").and_then(|x| x.as_str()).unwrap_or(""),
                            if p.get("online").and_then(|x| x.as_bool()).unwrap_or(false) { "online" } else { "offline" }
                        )
                    })
                    .collect()
            })
            .unwrap_or_default();
        return json!({
            "ok": true,
            "localFallback": true,
            "output": format!(
                "Pulse hosts ({}):\n{}\nMesh peers ({}):\n{}",
                host_lines.len(),
                if host_lines.is_empty() { "  (none)".to_string() } else { host_lines.join("\n") },
                peer_lines.len(),
                if peer_lines.is_empty() { "  (none)".to_string() } else { peer_lines.join("\n") }
            )
        });
    }
    if let Some(rest) = clean.strip_prefix("mesh.target ") {
        let mut mdm = load_mc_mdm_state();
        let parts: Vec<&str> = rest.split_whitespace().collect();
        if let Some(target) = parts.first() {
            mdm["meshTarget"]["target"] = json!(target);
        }
        if let Some(posture) = parts.get(1) {
            mdm["meshTarget"]["posture"] = json!(posture);
        }
        save_mc_mdm_state(&mdm);
        return json!({ "ok": true, "localFallback": true, "output": format!("mesh.target updated: {}", rest.trim()) });
    }
    if let Some(rest) = clean.strip_prefix("worker.set ") {
        let mut mdm = load_mc_mdm_state();
        let restricted = mdm.pointer("/devicePolicy/child_restricted").and_then(|x| x.as_bool()).unwrap_or(false);
        if restricted {
            return json!({ "ok": false, "error": "child_restricted" });
        }
        let r = rest.trim();
        if let Ok(obj) = serde_json::from_str::<Value>(r) {
            if let (Some(dst), Some(src)) = (mdm.get_mut("workerLending").and_then(|x| x.as_object_mut()), obj.as_object()) {
                for (k, v) in src {
                    dst.insert(k.clone(), v.clone());
                }
            }
        } else if let Some((k, v)) = r.split_once('=') {
            if let Some(dst) = mdm.get_mut("workerLending").and_then(|x| x.as_object_mut()) {
                if let Some(b) = parse_bool_str(v) {
                    dst.insert(k.trim().to_string(), json!(b));
                } else if let Ok(n) = v.trim().parse::<u64>() {
                    dst.insert(k.trim().to_string(), json!(n));
                } else {
                    dst.insert(k.trim().to_string(), json!(v.trim()));
                }
            }
        }
        save_mc_mdm_state(&mdm);
        return json!({ "ok": true, "localFallback": true, "output": format!("worker.set updated: {r}") });
    }
    if let Some(rest) = clean.strip_prefix("hearth.consent ") {
        let mut mdm = load_mc_mdm_state();
        let r = rest.trim();
        if let Ok(obj) = serde_json::from_str::<Value>(r) {
            if let (Some(dst), Some(src)) = (mdm.get_mut("hearthConsent").and_then(|x| x.as_object_mut()), obj.as_object()) {
                for (k, v) in src {
                    dst.insert(k.clone(), v.clone());
                }
            }
        } else if let Some((k, v)) = r.split_once('=') {
            if let Some(dst) = mdm.get_mut("hearthConsent").and_then(|x| x.as_object_mut()) {
                if let Some(b) = parse_bool_str(v) {
                    dst.insert(k.trim().to_string(), json!(b));
                } else {
                    dst.insert(k.trim().to_string(), json!(v.trim()));
                }
            }
        }
        save_mc_mdm_state(&mdm);
        return json!({ "ok": true, "localFallback": true, "output": format!("hearth.consent updated: {r}") });
    }
    if let Some(rest) = clean.strip_prefix("pair.code ") {
        let code = rest.trim();
        if code.len() < 4 {
            return json!({ "ok": false, "error": "Invalid pair code" });
        }
        return json!({
            "ok": false,
            "error": "Mission Control (:9446) offline for cloud pair code exchange"
        });
    }
    json!({
        "ok": false,
        "error": format!("Mission Control (:9446) offline; local commands: awsh status, gpu, adk doctor, fleet (got: {clean})")
    })
}

fn load_model_route_state() -> Value {
    let p = aither_home().join("model-route.json");
    if let Ok(raw) = fs::read_to_string(&p) {
        if let Ok(v) = serde_json::from_str::<Value>(&raw) {
            return v;
        }
    }
    json!({
        "routing_mode": "local_first",
        "fusion_preset": "sovereign"
    })
}

fn save_model_route_state(v: &Value) {
    let p = aither_home().join("model-route.json");
    if let Ok(raw) = serde_json::to_string_pretty(v) {
        let _ = fs::write(p, raw);
    }
}

fn probe_http_ema_ms(url: &str) -> (bool, Option<u128>) {
    let t0 = Instant::now();
    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_millis(450))
        .build();
    match agent.get(url).call() {
        Ok(resp) if resp.status() < 500 => (true, Some(t0.elapsed().as_millis())),
        _ => (false, None),
    }
}

fn build_model_route_snapshot() -> Value {
    let st = load_model_route_state();
    let routing_mode = st
        .get("routing_mode")
        .and_then(|x| x.as_str())
        .unwrap_or("local_first");
    let fusion_preset = st
        .get("fusion_preset")
        .and_then(|x| x.as_str())
        .unwrap_or("sovereign");

    let (zeal_up, zeal_ms) = probe_http_ema_ms("http://127.0.0.1:8126/health");
    let (router_up, router_ms) = probe_http_ema_ms("http://127.0.0.1:8150/health");
    let (orch_up, orch_ms) = probe_http_ema_ms("http://127.0.0.1:10000/health");

    let (selected_model, selected_endpoint) = if zeal_up {
        ("aitherzeal-35b", "http://127.0.0.1:8126")
    } else if router_up {
        ("aither-router", "http://127.0.0.1:8150")
    } else if orch_up {
        ("aither-orchestrator", "http://127.0.0.1:10000")
    } else {
        ("aitherzeal-35b (offline)", "http://127.0.0.1:8126")
    };

    json!({
        "ok": true,
        "routing_mode": routing_mode,
        "fusion_preset": fusion_preset,
        "route": {
            "selected_model": selected_model,
            "selected_endpoint": selected_endpoint,
            "task_class": "desktop_copilot"
        },
        "health": {
            "5090:8126": { "inCooldown": !zeal_up, "emaMs": zeal_ms },
            "router:8150": { "inCooldown": !router_up, "emaMs": router_ms },
            "local:10000": { "inCooldown": !orch_up, "emaMs": orch_ms }
        }
    })
}

fn build_quota_snapshot() -> Value {
    if let Some(v) = http_get_json("http://127.0.0.1:8150/usage", "", 800) {
        if v.get("local").is_some() {
            return v;
        }
    }
    let st = load_model_route_state();
    let mode = st.get("routing_mode").and_then(|x| x.as_str()).unwrap_or("local_first");
    let local_up = tcp_alive("127.0.0.1:8126", 120) || tcp_alive("127.0.0.1:8150", 120);
    json!({
        "ok": true,
        "local": {
            "requests": 0,
            "tokens": 0,
            "rate_tps": if local_up { 0.0 } else { 0.0 },
            "quota_remaining": Value::Null,
            "online": local_up
        },
        "cloud": {
            "ok": false,
            "total_usd": 0.0,
            "requests": 0,
            "reason": if mode == "local_only" { "local_only policy ($0.00)" } else { "sovereign $0.00 local-first" }
        }
    })
}

fn build_edge_status() -> Value {
    let st = load_model_route_state();
    let routing_mode = st
        .get("routing_mode")
        .and_then(|x| x.as_str())
        .unwrap_or("local_first");
    if routing_mode == "local_only" {
        return json!({
            "ok": true,
            "routing_mode": "local_only",
            "workers": [
                { "id": "awzeal-swarm10k", "label": "Swarm10K", "ok": false, "status": "blocked", "reason": "routing_mode=local_only" },
                { "id": "awzeal-swarm100k", "label": "Swarm100K", "ok": false, "status": "blocked", "reason": "routing_mode=local_only" },
                { "id": "aitheros-gateway", "label": "Gateway", "ok": false, "status": "blocked", "reason": "routing_mode=local_only" }
            ]
        });
    }
    let router_up = tcp_alive("127.0.0.1:8150", 120);
    let gw_up = tcp_alive("127.0.0.1:8182", 120);
    json!({
        "ok": true,
        "routing_mode": routing_mode,
        "workers": [
            {
                "id": "awzeal-swarm10k",
                "label": "Swarm10K",
                "ok": router_up,
                "status": if router_up { "ready" } else { "offline" },
                "reason": if router_up { "" } else { "Router :8150 offline" }
            },
            {
                "id": "awzeal-swarm100k",
                "label": "Swarm100K",
                "ok": router_up,
                "status": if router_up { "ready" } else { "offline" },
                "reason": if router_up { "" } else { "Router :8150 offline" }
            },
            {
                "id": "aitheros-gateway",
                "label": "Gateway",
                "ok": gw_up,
                "status": if gw_up { "ready" } else { "offline" },
                "reason": if gw_up { "" } else { "Gateway :8182 offline" }
            }
        ]
    })
}

fn run_edge_triage(body: &Value) -> Value {
    let worker = body
        .get("worker")
        .and_then(|x| x.as_str())
        .unwrap_or("awzeal-swarm10k");
    let target = body
        .get("target")
        .and_then(|x| x.as_str())
        .unwrap_or("desk-c2");
    let st = load_model_route_state();
    let mode = st.get("routing_mode").and_then(|x| x.as_str()).unwrap_or("local_first");
    if mode == "local_only" {
        return json!({
            "ok": false,
            "worker": worker,
            "target": target,
            "status": "blocked",
            "reason": "Blocked by local_only routing posture"
        });
    }
    let t0 = Instant::now();
    if let Some(v) = http_post_json("http://127.0.0.1:8150/edge/triage", "", body, 1500) {
        return v;
    }
    let latency = t0.elapsed().as_millis();
    json!({
        "ok": false,
        "worker": worker,
        "target": target,
        "latency_ms": latency,
        "status": "offline",
        "reason": "Edge router (:8150) unreachable"
    })
}

fn build_swarm_telemetry() -> Value {
    let awsh_up = tcp_alive("127.0.0.1:8362", 120) || tcp_alive("127.0.0.1:8363", 120);
    let fusion_up = tcp_alive("127.0.0.1:8150", 120);
    let microsec_up = tcp_alive("127.0.0.1:8240", 120);
    let awdive_up = tcp_alive("127.0.0.1:9452", 120);
    json!({
        "ok": true,
        "lanes": {
            "awsh": { "lane": "awsh", "ok": awsh_up, "status": if awsh_up { "online" } else { "offline" }, "reason": if awsh_up { "" } else { ":8362/:8363 offline" } },
            "fusion": { "lane": "fusion", "ok": fusion_up, "status": if fusion_up { "online" } else { "offline" }, "reason": if fusion_up { "" } else { ":8150 offline" } },
            "microsec": { "lane": "microsec", "ok": microsec_up, "status": if microsec_up { "online" } else { "offline" }, "reason": if microsec_up { "" } else { ":8240 offline" } },
            "awdive": { "lane": "awdive", "ok": awdive_up, "status": if awdive_up { "online" } else { "offline" }, "reason": if awdive_up { "" } else { ":9452 offline" } }
        }
    })
}

fn dispatch_swarm_task(body: &Value) -> Value {
    let lane = body.get("lane").and_then(|x| x.as_str()).unwrap_or("awsh");
    let goal = body.get("goal").and_then(|x| x.as_str()).unwrap_or("").trim();
    if goal.is_empty() {
        return json!({ "ok": false, "lane": lane, "status": "invalid", "error": "goal is required" });
    }
    let tok = resolve_harness_token();
    match lane {
        "awsh" => {
            let payload = json!({ "harness": "awdk", "prompt": goal, "title": goal.chars().take(48).collect::<String>() });
            if let Some(v) = http_post_json("http://127.0.0.1:8362/sessions", &tok, &payload, 3000)
                .or_else(|| http_post_json("http://127.0.0.1:8363/sessions", &tok, &payload, 3000))
            {
                return v;
            }
            json!({ "ok": false, "lane": lane, "status": "offline", "reason": "awsh (:8362/:8363) offline" })
        }
        "fusion" => {
            if let Some(v) = http_post_json("http://127.0.0.1:8150/fusion/run", "", &json!({ "goal": goal, "preset": "sovereign" }), 3000) {
                return v;
            }
            json!({ "ok": false, "lane": lane, "status": "offline", "reason": "Fusion (:8150) offline" })
        }
        "microsec" => {
            if let Some(v) = http_post_json("http://127.0.0.1:8240/triage", "", &json!({ "target": goal }), 2500) {
                return v;
            }
            json!({ "ok": false, "lane": lane, "status": "offline", "reason": "MicroSec (:8240) offline" })
        }
        _ => json!({ "ok": false, "lane": lane, "status": "offline", "reason": format!("{lane} lane offline") }),
    }
}

fn percent_decode_path(raw: &str) -> Option<String> {
    let bytes = raw.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' {
            if i + 2 >= bytes.len() {
                return None;
            }
            let hi = (bytes[i + 1] as char).to_digit(16)? as u8;
            let lo = (bytes[i + 2] as char).to_digit(16)? as u8;
            out.push((hi << 4) | lo);
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    String::from_utf8(out).ok()
}

fn resolve_safe_static_file(base: &Path, clean_rel: &str) -> Option<PathBuf> {
    if clean_rel.is_empty()
        || clean_rel.contains("..")
        || clean_rel.contains('\\')
        || clean_rel.contains('\0')
        || clean_rel.contains(':')
    {
        return None;
    }
    let decoded = percent_decode_path(clean_rel)?;
    let trimmed = decoded.trim_start_matches('/');
    if trimmed.is_empty()
        || trimmed.contains("..")
        || trimmed.contains('\\')
        || trimmed.contains('\0')
        || trimmed.contains(':')
    {
        return None;
    }
    let root_canon = fs::canonicalize(base).ok()?;
    let target_canon = fs::canonicalize(root_canon.join(trimmed)).ok()?;
    if target_canon.starts_with(&root_canon) && target_canon.is_file() {
        Some(target_canon)
    } else {
        None
    }
}

fn ask_local_agent(prompt: &str) -> Value {
    let token = std::env::var("AITHER_LOCAL_TOKEN")
        .or_else(|_| fs::read_to_string(aither_home().join("local_token")).map(|s| s.trim().to_string()))
        .unwrap_or_default();

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(2))
        .timeout(Duration::from_secs(45))
        .build();

    let mut req = agent
        .post("http://127.0.0.1:10001/chat")
        .set("Content-Type", "application/json");
    if !token.is_empty() {
        req = req.set("X-Aither-Local-Token", &token);
    }
    if let Ok(resp) = req.send_json(json!({ "message": prompt, "prompt": prompt })) {
        if let Ok(v) = resp.into_json::<Value>() {
            let reply = v
                .get("reply")
                .or_else(|| v.get("response"))
                .or_else(|| v.get("text"))
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .to_string();
            if !reply.is_empty() {
                return json!({ "ok": true, "reply": reply, "text": reply, "backend": "awsh-agent:10001" });
            }
        }
    }

    for (url, model) in [
        ("http://127.0.0.1:8126/v1/chat/completions", "aitherzeal-35b"),
        ("http://127.0.0.1:8150/v1/chat/completions", "aitherzeal-35b"),
        ("http://127.0.0.1:10000/v1/chat/completions", "aither-orchestrator"),
        ("http://127.0.0.1:11434/v1/chat/completions", "aither"),
    ] {
        if let Ok(resp) = agent
            .post(url)
            .set("Content-Type", "application/json")
            .set("X-Priority", "critical")
            .set("X-Caller-Priority", "0")
            .set("X-Caller-Source", "awdesk-bubble")
            .send_json(json!({
                "model": model,
                "messages": [
                    { "role": "system", "content": "You are Aither, the Prime Spirit and local-first orchestrator of AitherOS. Be concise, direct, and sharp." },
                    { "role": "user", "content": prompt }
                ],
                "temperature": 0.4,
                "max_tokens": 512,
                "chat_template_kwargs": { "enable_thinking": false },
                "reasoning_budget": 0
            }))
        {
            if let Ok(v) = resp.into_json::<Value>() {
                if let Some(txt) = v.pointer("/choices/0/message/content").and_then(|x| x.as_str()) {
                    let clean = txt.trim();
                    if !clean.is_empty() {
                        return json!({ "ok": true, "reply": clean, "text": clean, "backend": url });
                    }
                }
            }
        }
    }

    json!({
        "ok": false,
        "reply": "No local Aither agent (:10001) or LLM (:8126 / :10000) responded.",
        "text": "No local Aither agent (:10001) or LLM (:8126 / :10000) responded.",
        "backend": "offline"
    })
}

pub const AITHER_DRAWER_TAB_HTML: &str = r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Aither Drawer Tab</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden;
    background: transparent !important;
    user-select: none; -webkit-user-select: none;
    font-family: Inter, "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif;
  }
  .tab-btn {
    all: unset; box-sizing: border-box;
    width: 100%; height: 100%;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: 6px; padding: 8px 0;
    cursor: ew-resize;
    background: rgba(11, 14, 21, 0.94);
    border: 1px solid rgba(56, 189, 248, 0.34);
    color: #CBD5E1;
    position: relative;
    transition: background 110ms ease, border-color 110ms ease, color 110ms ease;
  }
  body.side-left .tab-btn {
    border-left: none;
    border-radius: 0 11px 11px 0;
    box-shadow: inset 2px 0 0 rgba(56, 189, 248, 0.85);
  }
  body.side-right .tab-btn {
    border-right: none;
    border-radius: 11px 0 0 11px;
    box-shadow: inset -2px 0 0 rgba(56, 189, 248, 0.85);
  }
  .tab-btn:hover, .tab-btn.dragging {
    background: rgba(18, 25, 42, 0.98);
    border-color: rgba(56, 189, 248, 0.85);
    color: #FFFFFF;
  }
  .tab-btn.dragging { cursor: grabbing; }
  .spark {
    font-size: 11px; line-height: 1; color: #38BDF8;
    text-shadow: 0 0 8px rgba(56, 189, 248, 0.65);
  }
  .chev-svg {
    width: 12px; height: 12px; flex: none; display: block; color: #38BDF8;
    transition: transform 140ms ease;
  }
  .lbl {
    writing-mode: vertical-rl;
    text-orientation: mixed;
    font: 700 8.5px/1 "JetBrains Mono", Consolas, monospace;
    letter-spacing: 0.14em;
    color: #94A3B8;
  }
  .tab-btn:hover .lbl, .tab-btn.open .lbl { color: #E2E8F0; }
  body.side-left .lbl { transform: rotate(180deg); }
  .grip {
    display: flex; flex-direction: column; gap: 2.5px; opacity: 0.7;
  }
  .grip span {
    width: 3px; height: 3px; border-radius: 50%; background: #38BDF8;
  }
  .badge {
    display: none; min-width: 17px; height: 16px; padding: 0 4px;
    border-radius: 999px; background: #EF4444; color: #FFFFFF;
    font: 700 9px/16px "JetBrains Mono", Consolas, monospace;
    text-align: center; box-shadow: 0 0 8px rgba(239, 68, 68, 0.55);
  }
  .badge.on { display: inline-block; }
</style>
</head>
<body>
<button class="tab-btn" id="tabBtn" type="button" aria-label="Pull or click to toggle drawer">
  <span class="spark" id="sparkEl">◈</span>
  <svg class="chev-svg" id="chevSvg" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <polyline id="chevPoly" points="4,2 8,6 4,10"></polyline>
  </svg>
  <span class="lbl" id="lblEl">AITHER</span>
  <span class="grip" aria-hidden="true"><span></span><span></span><span></span></span>
  <span class="badge" id="badgeEl"></span>
</button>
<script>
(() => {
  const API = window.location.origin;
  const params = new URLSearchParams(window.location.search || "");
  const side = params.get("side") === "right" ? "right" : "left";
  document.body.classList.add("side-" + side);

  const btn = document.getElementById("tabBtn");
  const spark = document.getElementById("sparkEl");
  const chevPoly = document.getElementById("chevPoly");
  const lbl = document.getElementById("lblEl");
  const badge = document.getElementById("badgeEl");

  spark.textContent = side === "right" ? "✦" : "◈";
  lbl.textContent = side === "right" ? "COPILOT" : "AITHER";
  btn.title = side === "right"
    ? "Click or drag left to open/close awcopilot"
    : "Click or drag right to open/close Aither Left Rail";

  let isOpen = false;
  let lastWaiting = 0;
  function render(st) {
    if (st && typeof st.open === "boolean") isOpen = st.open;
    if (st && typeof st.waiting === "number") lastWaiting = st.waiting;
    const dragging = Boolean(st && st.dragging);
    btn.classList.toggle("open", isOpen);
    btn.classList.toggle("dragging", dragging);
    // Point right ("4,2 8,6 4,10") when pulling right or pushing right; point left ("8,2 4,6 8,10") otherwise.
    const pointRight = (side === "left" && !isOpen) || (side === "right" && isOpen);
    chevPoly.setAttribute("points", pointRight ? "4,2 8,6 4,10" : "8,2 4,6 8,10");
    if (side === "right" && lastWaiting > 0) {
      badge.textContent = lastWaiting > 99 ? "99" : String(lastWaiting);
      badge.classList.add("on");
    } else {
      badge.textContent = "";
      badge.classList.remove("on");
    }
  }
  render({ open: false, waiting: 0, dragging: false });

  async function pollLive() {
    try {
      const [h, s] = await Promise.all([
        fetch(API + "/health", { cache: "no-store" }).then((r) => r.json()).catch(() => null),
        fetch(API + "/api/shell/state", { cache: "no-store" }).then((r) => r.json()).catch(() => null),
      ]);
      const next = {};
      if (h && typeof h.decisionsWaiting === "number") next.waiting = h.decisionsWaiting;
      if (s && typeof s === "object") {
        if (side === "right" && typeof s.rightOpen === "boolean") next.open = s.rightOpen;
        if (side === "left" && typeof s.leftOpen === "boolean") next.open = s.leftOpen;
      }
      render(next);
    } catch (_) {}
  }

  function post(obj) {
    try {
      if (window.ipc && typeof window.ipc.postMessage === "function") {
        window.ipc.postMessage(JSON.stringify(obj));
      }
    } catch (_) {}
  }

  document.addEventListener("contextmenu", (e) => e.preventDefault());
  btn.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    post({ type: "drawer:drag-start", side });
  });
  btn.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      post({ type: "drawer:toggle", side });
    }
  });

  const prevDispatch = window.__aitherDispatch;
  window.__aitherDispatch = function(channel, payload) {
    if (channel === "drawer-tab-state") render(payload);
    if (typeof prevDispatch === "function") prevDispatch(channel, payload);
  };
  pollLive();
  setInterval(pollLive, 3500);
})();
</script>
</body>
</html>"#;

const AITHER_QUICK_RADIAL_HTML: &str = r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Aither Quick Radial</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden; background: transparent;
    font-family: Inter, "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif;
    color: #f1f5f9; user-select: none;
  }
  #stage { position: fixed; inset: 0; cursor: crosshair; }
  #ring {
    position: absolute; left: 50%; top: 50%; width: 386px; height: 386px;
    margin: -193px 0 0 -193px; border-radius: 50%;
    background: radial-gradient(circle at 50% 50%,
      rgba(110,168,254,0.08) 0%, rgba(15,18,26,0.90) 44%,
      rgba(9,11,16,0.96) 74%, rgba(18,22,32,0.98) 100%);
    border: 1px solid rgba(110,168,254,0.28);
    box-shadow: 0 0 28px rgba(110,168,254,0.14) inset, 0 22px 60px rgba(0,0,0,0.75);
  }
  #beam {
    position: absolute; left: 50%; top: 50%; width: 2px; height: 142px;
    margin: -142px 0 0 -1px; transform-origin: 50% 100%;
    background: linear-gradient(to top, rgba(110,168,254,0) 0%, rgba(56,189,248,0.95) 100%);
    box-shadow: 0 0 12px rgba(56,189,248,0.65); opacity: 0; pointer-events: none;
    transition: opacity 60ms ease;
  }
  #beam.on { opacity: 1; }
  #hub {
    position: absolute; left: 50%; top: 50%; width: 102px; height: 102px;
    margin: -51px 0 0 -51px; border-radius: 50%; cursor: pointer;
    display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px;
    background: radial-gradient(circle at 50% 35%, rgba(20,26,38,0.97), rgba(7,9,14,0.99));
    border: 1px solid rgba(255,255,255,0.16); text-align: center;
  }
  #hub .g { font-size: 20px; color: #38bdf8; line-height: 1; }
  #hub .t { font-size: 11px; font-weight: 600; color: #cbd5e1; max-width: 84px; overflow: hidden; text-overflow: ellipsis; }
  #pageTag {
    position: absolute; left: 50%; top: calc(50% + 60px); transform: translateX(-50%);
    font: 700 9.5px/1 "JetBrains Mono", Consolas, monospace; letter-spacing: 0.10em;
    text-transform: uppercase; color: #94a3b8; padding: 3px 8px; border-radius: 999px;
    background: rgba(7,9,14,0.86); border: 1px solid rgba(255,255,255,0.08); pointer-events: none;
  }
  .slice {
    position: absolute; width: 74px; height: 74px; margin: -37px 0 0 -37px;
    border-radius: 50%; cursor: pointer; border: 1px solid rgba(255,255,255,0.12);
    background: radial-gradient(circle at 50% 30%, rgba(28,34,48,0.96), rgba(12,15,22,0.96));
    color: #dbeafe; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px;
    box-shadow: 0 8px 20px rgba(0,0,0,0.55); transition: transform 65ms ease, border-color 65ms ease;
  }
  .slice:hover, .slice.hot {
    transform: scale(1.14); border-color: #38bdf8; color: #ffffff; z-index: 4;
    background: radial-gradient(circle at 50% 30%, rgba(56,189,248,0.24), rgba(15,18,26,0.98));
    box-shadow: 0 0 20px rgba(56,189,248,0.40), 0 10px 24px rgba(0,0,0,0.65);
  }
  .slice .g { font-size: 19px; line-height: 1; }
  .slice .l { font-size: 10.5px; font-weight: 600; white-space: nowrap; }
  .slice .k {
    position: absolute; top: -3px; right: -3px; min-width: 16px; height: 16px; padding: 0 4px;
    border-radius: 999px; background: #101622; color: #38bdf8; border: 1px solid rgba(56,189,248,0.45);
    font: 700 9px/14px "JetBrains Mono", monospace; text-align: center;
  }
</style>
</head>
<body>
<div id="stage">
  <div id="ring"></div>
  <div id="beam"></div>
  <div id="pageTag">TOOLS 1/2</div>
  <div id="hub" title="Close (Esc)"><span class="g" id="hg">✦</span><span class="t" id="ht">Aither</span></div>
</div>
<script>
(() => {
  const PAGES = [
    {
      label: "TOOLS",
      items: [
        { id: "snip.region", g: "✂", l: "Snip" },
        { id: "browser.open", g: "◈", l: "Browser" },
        { id: "terminal.open", g: "▸", l: "Terminal" },
        { id: "files.open", g: "⊞", l: "Files" },
        { id: "shell.sidecar", g: "◌", l: "Chat" },
        { id: "inbox.open", g: "◔", l: "Inbox" },
        { id: "settings.open", g: "⚙", l: "Mission" },
        { id: "mesh.open", g: "⬡", l: "Mesh" },
        { id: "launcher.open", g: "⌕", l: "Apps" },
        { id: "page:1", g: "›", l: "Fairy ›" },
      ],
    },
    {
      label: "FAIRY & AVATAR",
      items: [
        { id: "display.mode.avatar", g: "◎", l: "Avatar" },
        { id: "display.mode.fairy", g: "✦", l: "Fairy" },
        { id: "display.mode.both", g: "❖", l: "Both" },
        { id: "display.mode.swarm", g: "✧", l: "Swarm" },
        { id: "fairy.toggle", g: "✨", l: "3D Stage" },
        { id: "shell.sidecar", g: "◌", l: "awcopilot" },
        { id: "shell.layout-toggle", g: "⇄", l: "Zen / Cmd" },
        { id: "console.open", g: "⌘", l: "AitherOne" },
        { id: "page:0", g: "‹", l: "‹ Tools" },
      ],
    },
  ];
  const stage = document.getElementById("stage");
  const beam = document.getElementById("beam");
  const hg = document.getElementById("hg");
  const ht = document.getElementById("ht");
  const pageTag = document.getElementById("pageTag");
  let page = 0;
  let nodes = [];

  function post(type, extra) {
    if (window.ipc && window.ipc.postMessage) {
      window.ipc.postMessage(JSON.stringify(Object.assign({ type }, extra || {})));
    }
  }
  function close() { post("radial:close"); }
  function pick(item) {
    if (!item) return;
    if (item.id.startsWith("page:")) {
      page = Number(item.id.split(":")[1]) || 0;
      hotIdx = 0;
      render();
      return;
    }
    post("radial:run", { cmd: item.id });
  }
  let hotIdx = -1;
  function setHot(idx) {
    const p = PAGES[page] || PAGES[0];
    if (!nodes.length) return;
    hotIdx = ((idx % nodes.length) + nodes.length) % nodes.length;
    nodes.forEach((n, i) => n.classList.toggle("hot", i === hotIdx));
    const it = p.items[hotIdx];
    const step = 360 / p.items.length;
    const ang = -90 + hotIdx * step;
    beam.style.transform = `rotate(${ang + 90}deg)`;
    beam.classList.add("on");
    hg.textContent = it.g;
    ht.textContent = it.l;
  }
  function clearHot() {
    hotIdx = -1;
    nodes.forEach((n) => n.classList.remove("hot"));
    beam.classList.remove("on");
    hg.textContent = "✦";
    ht.textContent = "Aither";
  }
  function render() {
    for (const n of nodes) n.remove();
    nodes = [];
    const p = PAGES[page] || PAGES[0];
    pageTag.textContent = `${p.label} ${page + 1}/${PAGES.length}`;
    const cx = window.innerWidth / 2;
    const cy = window.innerHeight / 2;
    const maxR = Math.max(96, Math.min(142, Math.floor(Math.min(window.innerWidth, window.innerHeight) / 2) - 48));
    const r = maxR;
    const step = 360 / p.items.length;
    p.items.forEach((it, idx) => {
      const ang = -90 + idx * step;
      const rad = (ang * Math.PI) / 180;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "slice" + (idx === hotIdx ? " hot" : "");
      btn.style.left = `${cx + r * Math.cos(rad)}px`;
      btn.style.top = `${cy + r * Math.sin(rad)}px`;
      const kSpan = document.createElement("span");
      kSpan.className = "k";
      kSpan.textContent = idx + 1 <= 9 ? String(idx + 1) : "0";
      const gSpan = document.createElement("span");
      gSpan.className = "g";
      gSpan.textContent = it.g;
      const lSpan = document.createElement("span");
      lSpan.className = "l";
      lSpan.textContent = it.l;
      btn.append(kSpan, gSpan, lSpan);
      btn.addEventListener("mouseenter", () => setHot(idx));
      btn.addEventListener("mouseleave", () => clearHot());
      btn.addEventListener("click", (e) => { e.stopPropagation(); pick(it); });
      stage.appendChild(btn);
      nodes.push(btn);
    });
    if (hotIdx >= 0 && hotIdx < nodes.length) setHot(hotIdx);
  }
  document.getElementById("hub").addEventListener("click", (e) => { e.stopPropagation(); close(); });
  stage.addEventListener("click", () => close());
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") return close();
    const p = PAGES[page] || PAGES[0];
    if (e.key === "Tab") {
      e.preventDefault();
      page = (page + 1) % PAGES.length;
      hotIdx = 0;
      render();
      return;
    }
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      e.preventDefault();
      setHot(hotIdx < 0 ? 0 : hotIdx + 1);
      return;
    }
    if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      e.preventDefault();
      setHot(hotIdx < 0 ? p.items.length - 1 : hotIdx - 1);
      return;
    }
    if (e.key === "Enter" && hotIdx >= 0 && hotIdx < p.items.length) {
      e.preventDefault();
      return pick(p.items[hotIdx]);
    }
    if (e.key === "0" && p.items.length >= 10) {
      return pick(p.items[9]);
    }
    const n = Number(e.key);
    if (n >= 1 && n <= p.items.length) pick(p.items[n - 1]);
  });
  window.addEventListener("resize", render);
  let lastWheelAt = 0;
  window.addEventListener("wheel", (e) => {
    e.preventDefault();
    const now = Date.now();
    if (now - lastWheelAt < 140) return;
    lastWheelAt = now;
    const dir = (e.deltaY || e.deltaX || 0) >= 0 ? 1 : -1;
    page = (page + dir + PAGES.length) % PAGES.length;
    hotIdx = -1;
    clearHot();
    render();
  }, { passive: false });
  window.__setRadialPage = (p) => {
    page = Math.max(0, Math.min(PAGES.length - 1, Number(p) || 0));
    hotIdx = -1;
    clearHot();
    render();
  };
  window.__aitherDispatch = (ch, payload) => {
    if (ch === "radial:state" && payload && typeof payload.page === "number") {
      window.__setRadialPage(payload.page);
    }
  };
  render();
})();
</script>
</body>
</html>"#;

fn content_type_for(path: &Path) -> &'static str {
    match path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .as_deref()
    {
        Some("html") => "text/html; charset=utf-8",
        Some("js") | Some("mjs") => "application/javascript; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        Some("json") => "application/json; charset=utf-8",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("jpg") | Some("jpeg") => "image/jpeg",
        Some("webp") => "image/webp",
        Some("ico") => "image/x-icon",
        Some("woff") => "font/woff",
        Some("woff2") => "font/woff2",
        Some("vrm") | Some("vrma") | Some("glb") => "model/gltf-binary",
        Some("gltf") => "model/gltf+json",
        Some("wasm") => "application/wasm",
        _ => "application/octet-stream",
    }
}

pub fn resolve_desk_dist_dir() -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join("desk-dist"));
        }
    }
    candidates.push(PathBuf::from(r"C:\AitherOS-Data\desk-dist"));
    candidates.push(PathBuf::from(r"D:\aitheros-ui\apps\desk\dist"));
    candidates.push(PathBuf::from("/var/mnt/d/aitheros-ui/apps/desk/dist"));
    for c in candidates {
        if c.join("index.html").is_file() {
            return Some(c);
        }
    }
    None
}

fn is_sensitive_local_route(path: &str) -> bool {
    path.starts_with("/api/browser/passwords")
        || path.starts_with("/api/browser/extensions")
        || path.starts_with("/api/browser/sync")
        || path == "/api/browser/launch-chromium-ext"
        || path.starts_with("/api/clipboard")
        || path.starts_with("/api/recording")
        || path.starts_with("/api/voice/")
        || path.starts_with("/api/fairy/")
        || path.starts_with("/api/pins")
        || path.starts_with("/api/boards")
        || path.starts_with("/api/oobe")
        || path.starts_with("/api/capture/")
        || path.starts_with("/chrome/")
        || path.starts_with("/obscura/")
        || path == "/terminal/open"
        || path == "/commands/run"
        || path == "/cmd"
        || path == "/console/open"
        || path == "/decisions/show"
        || path == "/events"
        || path == "/speak"
        || path == "/os/control"
        || path == "/mcp"
        || path == "/api/awconnect/local-session"
        || path == "/api/debug/webview-metrics"
        || path == "/api/mc/exec"
        || path == "/api/ui/surfaces"
        || path.starts_with("/api/ui/surfaces/")
        || path == "/api/ag-ui/action"
        || path == "/api/ag-ui/actions"
        || path == "/api/ag-ui/stream"
}

fn is_loopback_origin(origin: &str) -> bool {
    let trimmed = origin.trim();
    if trimmed.is_empty() || trimmed.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return false;
    }
    let Some(authority) = trimmed.strip_prefix("http://") else {
        return false;
    };
    if authority.is_empty()
        || authority.contains('/')
        || authority.contains('?')
        || authority.contains('#')
        || authority.contains('@')
    {
        return false;
    }
    let (host, port_opt) = if let Some(rest) = authority.strip_prefix("[::1]") {
        if rest.is_empty() {
            ("[::1]", None)
        } else if let Some(p) = rest.strip_prefix(':') {
            ("[::1]", Some(p))
        } else {
            return false;
        }
    } else if let Some((h, p)) = authority.split_once(':') {
        (h, Some(p))
    } else {
        (authority, None)
    };

    if !(host == "127.0.0.1" || host.eq_ignore_ascii_case("localhost") || host == "[::1]") {
        return false;
    }
    if let Some(p) = port_opt {
        if p.is_empty() || !p.chars().all(|c| c.is_ascii_digit()) {
            return false;
        }
        matches!(p.parse::<u16>(), Ok(n) if n >= 1)
    } else {
        true
    }
}

fn json_resp(code: u16, v: &Value) -> Response<std::io::Cursor<Vec<u8>>> {
    let bytes = serde_json::to_vec(v).unwrap_or_else(|_| b"{}".to_vec());
    Response::from_data(bytes)
        .with_status_code(StatusCode(code))
        .with_header(Header::from_bytes("Content-Type", "application/json; charset=utf-8").unwrap())
        .with_header(Header::from_bytes("Access-Control-Allow-Origin", "*").unwrap())
        .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap())
}

fn json_resp_private(
    code: u16,
    v: &Value,
    loopback_origin: Option<&str>,
) -> Response<std::io::Cursor<Vec<u8>>> {
    let bytes = serde_json::to_vec(v).unwrap_or_else(|_| b"{}".to_vec());
    let mut resp = Response::from_data(bytes)
        .with_status_code(StatusCode(code))
        .with_header(Header::from_bytes("Content-Type", "application/json; charset=utf-8").unwrap())
        .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap())
        .with_header(Header::from_bytes("Vary", "Origin").unwrap());
    if let Some(orig) = loopback_origin {
        if is_loopback_origin(orig) {
            if let Ok(h) = Header::from_bytes("Access-Control-Allow-Origin", orig.as_bytes()) {
                resp = resp.with_header(h);
            }
        }
    }
    resp
}

fn serve_file(path: &Path) -> Response<std::io::Cursor<Vec<u8>>> {
    match fs::read(path) {
        Ok(mut data) => {
            if path.extension().and_then(|e| e.to_str()) == Some("html") {
                if let Ok(s) = String::from_utf8(data.clone()) {
                    let mut relaxed = s.replace(
                        "default-src 'none'",
                        "default-src 'self' http://127.0.0.1:* http://localhost:* https: data: blob:",
                    );
                    if !relaxed.contains("default-src 'self' http://127.0.0.1:*") {
                        relaxed = relaxed.replace(
                            "default-src 'self'",
                            "default-src 'self' http://127.0.0.1:* http://localhost:* https: data: blob:",
                        );
                    }
                    relaxed = relaxed
                        .replace(
                            "img-src file: data:",
                            "img-src 'self' http://127.0.0.1:* http://localhost:* file: data: blob:",
                        )
                        .replace(
                            "img-src data: file:",
                            "img-src 'self' http://127.0.0.1:* http://localhost:* file: data: blob:",
                        )
                        .replace(
                            "frame-src file: 'self'",
                            "frame-src 'self' http://127.0.0.1:* http://localhost:* file:",
                        );
                    if !relaxed.contains("connect-src 'self' http://127.0.0.1:*") {
                        relaxed = relaxed.replace(
                            "connect-src 'self'",
                            "connect-src 'self' http://127.0.0.1:* http://localhost:*",
                        );
                    }
                    data = relaxed.into_bytes();
                }
            }
            Response::from_data(data)
                .with_status_code(StatusCode(200))
                .with_header(Header::from_bytes("Content-Type", content_type_for(path)).unwrap())
                .with_header(Header::from_bytes("Access-Control-Allow-Origin", "*").unwrap())
                .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap())
        }
        Err(_) => {
            let is_html = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("html") || e.eq_ignore_ascii_case("htm"))
                .unwrap_or(false);
            if is_html {
                Response::from_string(
                    "<!doctype html><html lang=\"en\" style=\"background:#07080b;color:#cbd5e1;font-family:system-ui,-apple-system,sans-serif\"><head><meta charset=\"utf-8\"><title>AitherOS</title></head><body style=\"margin:0;min-height:100vh;display:grid;place-items:center;background:#07080b;color:#cbd5e1\"><div style=\"padding:14px 18px;border-radius:10px;border:1px solid rgba(255,255,255,0.08);background:#0e1118;font-size:13px\">Surface unavailable</div></body></html>",
                )
                .with_status_code(StatusCode(404))
                .with_header(
                    Header::from_bytes("Content-Type", "text/html; charset=utf-8").unwrap(),
                )
                .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap())
            } else {
                Response::from_string("Not Found")
                    .with_status_code(StatusCode(404))
                    .with_header(
                        Header::from_bytes("Content-Type", "text/plain; charset=utf-8").unwrap(),
                    )
                    .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap())
            }
        }
    }
}

fn resolve_html_with_home(ui_dir: &Path, filename: &str, home_dir: Option<&Path>) -> PathBuf {
    let direct = ui_dir.join(filename);
    if direct.is_file() {
        return direct;
    }
    let mut fallbacks: Vec<PathBuf> = Vec::new();
    if let Some(home) = home_dir {
        fallbacks.push(home.join(".local/share/awkit-shell/surfaces").join(filename));
        fallbacks.push(
            home.join(".local/share/aitheros-ui/repo/packages/awkit-shell/surfaces")
                .join(filename),
        );
        fallbacks.push(
            home.join(".local/share/aitheros-ui/repo/apps/desk/electron")
                .join(filename),
        );
    }
    fallbacks.push(PathBuf::from("/usr/share/awkit-shell/surfaces").join(filename));
    if let Some(home) = home_dir {
        fallbacks.push(
            home.join(".local/share/awdesk/current/resources/app.asar.unpacked/electron")
                .join(filename),
        );
    }
    fallbacks.extend([
        PathBuf::from(r"D:\aitheros-ui\apps\desk\electron").join(filename),
        PathBuf::from("/var/mnt/d/aitheros-ui/apps/desk/electron").join(filename),
        PathBuf::from(r"D:\desk\electron").join(filename),
        PathBuf::from("/var/mnt/d/desk/electron").join(filename),
    ]);
    for f in fallbacks {
        if f.is_file() {
            return f;
        }
    }
    direct
}

fn resolve_html(ui_dir: &Path, filename: &str) -> PathBuf {
    let home = std::env::var_os("HOME").map(PathBuf::from);
    resolve_html_with_home(ui_dir, filename, home.as_deref())
}

fn html_resp(html: impl Into<String>) -> Response<std::io::Cursor<Vec<u8>>> {
    Response::from_string(html.into())
        .with_status_code(StatusCode(200))
        .with_header(Header::from_bytes("Content-Type", "text/html; charset=utf-8").unwrap())
        .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap())
}

const DEFAULT_MAX_BODY_BYTES: u64 = 2 * 1024 * 1024;
const CAPTURE_MAX_BODY_BYTES: u64 = 24 * 1024 * 1024;

fn read_body_json_capped(req: &mut tiny_http::Request, max_bytes: u64) -> Value {
    if matches!(req.method(), Method::Get | Method::Head | Method::Options)
        || req.body_length() == Some(0)
    {
        return json!({});
    }
    let mut raw = String::new();
    let _ = req.as_reader().take(max_bytes).read_to_string(&mut raw);
    if raw.trim().is_empty() {
        return json!({});
    }
    serde_json::from_str(&raw).unwrap_or_else(|_| json!({}))
}

fn read_body_json(req: &mut tiny_http::Request) -> Value {
    read_body_json_capped(req, DEFAULT_MAX_BODY_BYTES)
}

struct SseStreamReader {
    cp: ControlPlaneState,
    last_id: u64,
    buf: Vec<u8>,
    pos: usize,
    oneshot: bool,
    started: Instant,
    last_ping: Instant,
    sent_initial: bool,
    done: bool,
}

impl SseStreamReader {
    fn new(cp: ControlPlaneState, last_id: u64, oneshot: bool) -> Self {
        let now = Instant::now();
        Self {
            cp,
            last_id,
            buf: Vec::new(),
            pos: 0,
            oneshot,
            started: now,
            last_ping: now,
            sent_initial: false,
            done: false,
        }
    }
}

impl Read for SseStreamReader {
    fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
        if self.pos < self.buf.len() {
            let n = (self.buf.len() - self.pos).min(out.len());
            out[..n].copy_from_slice(&self.buf[self.pos..self.pos + n]);
            self.pos += n;
            if self.pos >= self.buf.len() {
                self.buf.clear();
                self.pos = 0;
            }
            return Ok(n);
        }
        if self.done {
            return Ok(0);
        }

        if !self.sent_initial {
            self.sent_initial = true;
            let mut chunk = String::from(": awdesk-shell sse\n\n");
            let evs = self.cp.events_since(self.last_id);
            for (id, ev, data) in evs {
                self.last_id = id;
                chunk.push_str(&control_plane::format_sse_chunk(id, &ev, &data));
            }
            if self.oneshot {
                self.done = true;
            }
            self.buf = chunk.into_bytes();
            self.pos = 0;
            return self.read(out);
        }

        // Stream live events in bounded 30s windows (EventSource auto-reconnects with Last-Event-ID).
        while self.started.elapsed() < Duration::from_secs(30) {
            let evs = self.cp.events_since(self.last_id);
            if !evs.is_empty() {
                let mut chunk = String::new();
                for (id, ev, data) in evs {
                    self.last_id = id;
                    chunk.push_str(&control_plane::format_sse_chunk(id, &ev, &data));
                }
                self.buf = chunk.into_bytes();
                self.pos = 0;
                self.last_ping = Instant::now();
                return self.read(out);
            }
            if self.last_ping.elapsed() >= Duration::from_secs(10) {
                self.last_ping = Instant::now();
                self.buf = b": keepalive\n\n".to_vec();
                self.pos = 0;
                return self.read(out);
            }
            thread::sleep(Duration::from_millis(200));
        }

        self.done = true;
        Ok(0)
    }
}

pub fn start_awdesk_daemon(
    ui_dir: PathBuf,
    port_override: Option<u16>,
) -> Result<AwdeskDaemonHandle, String> {
    let (server, owns_47931) = if let Some(p) = port_override {
        let s = Server::http(format!("127.0.0.1:{p}"))
            .map_err(|e| format!("Failed to bind 127.0.0.1:{p}: {e}"))?;
        (s, p == DEFAULT_AWDESK_PORT)
    } else {
        // Retry briefly when taking over :47931 right after an old process exits
        let mut bound = None;
        for attempt in 0..12 {
            match Server::http(format!("127.0.0.1:{DEFAULT_AWDESK_PORT}")) {
                Ok(s) => {
                    bound = Some(s);
                    break;
                }
                Err(_) if attempt < 11 => {
                    thread::sleep(Duration::from_millis(200));
                }
                Err(_) => {}
            }
        }
        if let Some(s) = bound {
            (s, true)
        } else {
            let s = Server::http("127.0.0.1:0")
                .map_err(|e| format!("Failed to bind ephemeral awdesk port: {e}"))?;
            (s, false)
        }
    };

    let port = server
        .server_addr()
        .to_ip()
        .map(|a| a.port())
        .ok_or_else(|| "Unable to determine bound port".to_string())?;

    let sidecar_cap = generate_sidecar_cap();
    let state = Arc::new(Mutex::new(load_persisted_state()));
    let decisions = Arc::new(Mutex::new(Vec::<DecisionCard>::new()));
    let cache = Arc::new(Mutex::new(TelemetryCache::default()));
    let browser_state = Arc::new(Mutex::new(BrowserApiState {
        sidecar_cap: sidecar_cap.clone(),
        ..BrowserApiState::default()
    }));
    let control_plane = ControlPlaneState::new();
    let page_context = browser_parity::new_page_context_store();
    let recorder = workspace_tools::new_recorder_state();
    let latest_voice_audio: Arc<Mutex<Option<(String, Vec<u8>)>>> = Arc::new(Mutex::new(None));
    let webview_metrics: Arc<Mutex<BTreeMap<String, Value>>> = Arc::new(Mutex::new(BTreeMap::new()));
    let ui_host = ui_host::UiHostState::new();
    let browser_only = Arc::new(AtomicBool::new(false));

    control_plane.push_event(
        "ready",
        json!({
            "service": "awdesk-shell",
            "version": env!("CARGO_PKG_VERSION"),
            "port": port,
            "owns47931": owns_47931,
        }),
    );

    let ctx = Arc::new(DaemonCtx {
        port,
        owns_47931,
        browser_only: browser_only.clone(),
        ui_dir: ui_dir.clone(),
        sidecar_cap: sidecar_cap.clone(),
        state: state.clone(),
        decisions: decisions.clone(),
        cache: cache.clone(),
        browser_state: browser_state.clone(),
        control_plane: control_plane.clone(),
        page_context: page_context.clone(),
        recorder: recorder.clone(),
        latest_voice_audio: latest_voice_audio.clone(),
        webview_metrics: webview_metrics.clone(),
        ui_host: ui_host.clone(),
    });

    let (fast_tx, fast_rx) = mpsc::channel::<tiny_http::Request>();
    let fast_rx = Arc::new(Mutex::new(fast_rx));
    for _ in 0..4 {
        let rx_w = fast_rx.clone();
        let ctx_w = ctx.clone();
        thread::spawn(move || loop {
            let req = {
                let Ok(guard) = rx_w.lock() else {
                    break;
                };
                guard.recv()
            };
            match req {
                Ok(r) => handle_http_request(r, &ctx_w),
                Err(_) => break,
            }
        });
    }

    let (work_tx, work_rx) = mpsc::channel::<tiny_http::Request>();
    let work_rx = Arc::new(Mutex::new(work_rx));
    for _ in 0..16 {
        let rx_w = work_rx.clone();
        let ctx_w = ctx.clone();
        thread::spawn(move || loop {
            let req = {
                let Ok(guard) = rx_w.lock() else {
                    break;
                };
                guard.recv()
            };
            match req {
                Ok(r) => handle_http_request(r, &ctx_w),
                Err(_) => break,
            }
        });
    }

    let cp_accept = control_plane.clone();
    let ui_host_accept = ui_host.clone();
    thread::spawn(move || {
        for req in server.incoming_requests() {
            let method = req.method().clone();
            let raw_url = req.url().to_string();
            let path_only = raw_url.split('?').next().unwrap_or("/");

            // Non-blocking Server-Sent Events stream (`GET /events`) gets its own dedicated streaming thread.
            if method == Method::Get && path_only == "/events" {
                let header_last_id = req
                    .headers()
                    .iter()
                    .find(|h| h.field.as_str().as_str().eq_ignore_ascii_case("Last-Event-ID"))
                    .and_then(|h| h.value.as_str().trim().parse::<u64>().ok());
                let query_since = command_center::extract_query_param(&raw_url, "since")
                    .parse::<u64>()
                    .ok();
                let last_id = query_since.or(header_last_id).unwrap_or(0);
                let oneshot = raw_url.contains("oneshot=1");
                let cp_sse = cp_accept.clone();
                thread::spawn(move || {
                    let reader = SseStreamReader::new(cp_sse, last_id, oneshot);
                    let headers = vec![
                        Header::from_bytes("Content-Type", "text/event-stream; charset=utf-8").unwrap(),
                        Header::from_bytes("Cache-Control", "no-cache").unwrap(),
                        Header::from_bytes("Connection", "keep-alive").unwrap(),
                        Header::from_bytes("Access-Control-Allow-Origin", "*").unwrap(),
                    ];
                    let resp = Response::new(StatusCode(200), headers, reader, None, None);
                    let _ = req.respond(resp);
                });
                continue;
            }

            // Dedicated AG-UI v1 SSE stream (`GET /api/ag-ui/stream`) with strict loopback Origin enforcement.
            if method == Method::Get && path_only == "/api/ag-ui/stream" {
                let req_origin = req
                    .headers()
                    .iter()
                    .find(|h| h.field.as_str().as_str().eq_ignore_ascii_case("Origin"))
                    .map(|h| h.value.as_str().trim().to_string());
                if let Some(ref orig) = req_origin {
                    if !is_loopback_origin(orig) {
                        let _ = req.respond(json_resp_private(
                            403,
                            &json!({ "ok": false, "error": "cross_origin_forbidden" }),
                            None,
                        ));
                        continue;
                    }
                }
                let header_last_id = req
                    .headers()
                    .iter()
                    .find(|h| h.field.as_str().as_str().eq_ignore_ascii_case("Last-Event-ID"))
                    .and_then(|h| h.value.as_str().trim().parse::<u64>().ok());
                let query_since = command_center::extract_query_param(&raw_url, "since")
                    .parse::<u64>()
                    .ok();
                let last_id = query_since.or(header_last_id).unwrap_or(0);
                let raw_sid = {
                    let s1 = command_center::extract_query_param(&raw_url, "surface_id");
                    if !s1.is_empty() {
                        s1
                    } else {
                        command_center::extract_query_param(&raw_url, "id")
                    }
                };
                let surface_id = if raw_sid.is_empty() {
                    None
                } else {
                    match ui_host::sanitize_surface_id(&raw_sid) {
                        Some(clean) => Some(clean),
                        None => {
                            let _ = req.respond(json_resp_private(
                                400,
                                &json!({ "ok": false, "error": "invalid_surface_id" }),
                                req_origin.as_deref(),
                            ));
                            continue;
                        }
                    }
                };
                let oneshot = raw_url.contains("oneshot=1");
                let host_sse = ui_host_accept.clone();
                let valid_origin = req_origin.filter(|o| is_loopback_origin(o));
                thread::spawn(move || {
                    let reader = ui_host::AgUiSseReader::new(host_sse, surface_id, last_id, oneshot);
                    let mut headers = vec![
                        Header::from_bytes("Content-Type", "text/event-stream; charset=utf-8").unwrap(),
                        Header::from_bytes("Cache-Control", "no-cache").unwrap(),
                        Header::from_bytes("Connection", "keep-alive").unwrap(),
                        Header::from_bytes("X-Accel-Buffering", "no").unwrap(),
                        Header::from_bytes("Vary", "Origin").unwrap(),
                    ];
                    if let Some(orig) = valid_origin {
                        if let Ok(h) = Header::from_bytes("Access-Control-Allow-Origin", orig.as_bytes()) {
                            headers.push(h);
                        }
                    }
                    let resp = Response::new(StatusCode(200), headers, reader, None, None);
                    let _ = req.respond(resp);
                });
                continue;
            }

            if is_fast_lane_route(&method, path_only) {
                if fast_tx.send(req).is_err() {
                    break;
                }
            } else if work_tx.send(req).is_err() {
                break;
            }
        }
    });

    if owns_47931 {
        let hb_state = state.clone();
        thread::spawn(move || loop {
            let mode = hb_state
                .lock()
                .map(|s| s.avatar_mode.clone())
                .unwrap_or_else(|_| "fairy".to_string());
            write_desk_alive_heartbeat(port, &mode);
            thread::sleep(Duration::from_secs(25));
        });
    }

    Ok(AwdeskDaemonHandle {
        port,
        owns_47931,
        browser_only,
        ui_dir,
        sidecar_cap,
        state,
        decisions,
        cache,
        browser_state,
        control_plane,
        page_context,
        recorder,
        latest_voice_audio,
        ui_host,
    })
}

struct DaemonCtx {
    port: u16,
    owns_47931: bool,
    browser_only: Arc<AtomicBool>,
    ui_dir: PathBuf,
    sidecar_cap: String,
    state: Arc<Mutex<ShellState>>,
    decisions: Arc<Mutex<Vec<DecisionCard>>>,
    cache: Arc<Mutex<TelemetryCache>>,
    browser_state: Arc<Mutex<BrowserApiState>>,
    control_plane: ControlPlaneState,
    page_context: browser_parity::SharedPageContext,
    recorder: workspace_tools::RecorderState,
    latest_voice_audio: Arc<Mutex<Option<(String, Vec<u8>)>>>,
    webview_metrics: Arc<Mutex<BTreeMap<String, Value>>>,
    ui_host: ui_host::UiHostState,
}

fn is_fast_lane_route(method: &Method, path_only: &str) -> bool {
    if *method == Method::Options {
        return true;
    }
    if path_only == "/aither-page/ui-host"
        || path_only == "/api/ag-ui/capabilities"
        || path_only == "/api/ag-ui/action"
        || path_only == "/api/ag-ui/actions"
        || path_only == "/api/ui/surfaces"
        || path_only.starts_with("/api/ui/surfaces/")
    {
        return true;
    }
    matches!(
        (method, path_only),
        (&Method::Get, "/health")
            | (&Method::Post, "/console/open")
            | (&Method::Post, "/decisions/show")
            | (&Method::Post, "/events")
            | (&Method::Post, "/speak")
            | (&Method::Get, "/api/debug/webview-metrics")
            | (&Method::Post, "/api/debug/webview-metrics")
            | (&Method::Get, "/api/awconnect/local-session")
            | (&Method::Get, "/api/browser/tabs")
            | (&Method::Get, "/api/browser/commands")
            | (&Method::Post, "/api/browser/open")
            | (&Method::Post, "/api/browser/agent-open")
            | (&Method::Post, "/browser/open")
            | (&Method::Post, "/browser/agent-open")
            | (&Method::Post, "/api/browser/switch")
            | (&Method::Post, "/browser/switch")
            | (&Method::Post, "/api/browser/close")
            | (&Method::Post, "/browser/close")
            | (&Method::Post, "/api/browser/split")
            | (&Method::Post, "/browser/split")
            | (&Method::Post, "/api/browser/sidecar")
            | (&Method::Post, "/browser/sidecar")
    )
}

fn handle_http_request(mut req: tiny_http::Request, ctx: &DaemonCtx) {
    let port = ctx.port;
    let owns_47931 = ctx.owns_47931;
    let ui_clone = &ctx.ui_dir;
    let state_clone = &ctx.state;
    let dec_clone = &ctx.decisions;
    let cache_clone = &ctx.cache;
    let browser_clone = &ctx.browser_state;
    let cp_clone = &ctx.control_plane;
    let page_ctx_clone = &ctx.page_context;
    let rec_clone = &ctx.recorder;
    let voice_audio_clone = &ctx.latest_voice_audio;
    let webview_metrics_clone = &ctx.webview_metrics;

    let method = req.method().clone();
    let raw_url = req.url().to_string();
    let path_only = raw_url.split('?').next().unwrap_or("/");
    let req_origin: Option<String> = req
        .headers()
        .iter()
        .find(|h| h.field.as_str().as_str().eq_ignore_ascii_case("Origin"))
        .map(|h| h.value.as_str().trim().to_string());
    let sensitive_route = is_sensitive_local_route(path_only);

    if sensitive_route {
        if let Some(ref orig) = req_origin {
            if !is_loopback_origin(orig) {
                let _ = req.respond(json_resp_private(
                    403,
                    &json!({ "ok": false, "error": "cross_origin_forbidden" }),
                    None,
                ));
                return;
            }
        }
    }

    if method == Method::Options {
        let allow_headers = if path_only == "/api/awconnect/local-session" {
            "Content-Type,Authorization,Last-Event-ID,X-Aither-Sidecar-Cap"
        } else {
            "Content-Type,Authorization,Last-Event-ID"
        };
        let mut r = Response::from_string("")
            .with_status_code(StatusCode(204))
            .with_header(Header::from_bytes("Access-Control-Allow-Methods", "GET,POST,OPTIONS").unwrap())
            .with_header(Header::from_bytes("Access-Control-Allow-Headers", allow_headers).unwrap());
        if path_only == "/api/awconnect/local-session" {
            r = r.with_header(Header::from_bytes("Vary", "Origin").unwrap());
            let expected_origin = format!("http://127.0.0.1:{port}");
            if let Some(ref orig) = req_origin {
                if orig.trim() == expected_origin {
                    if let Ok(h) = Header::from_bytes("Access-Control-Allow-Origin", expected_origin.as_bytes()) {
                        r = r.with_header(h);
                    }
                }
            }
        } else if sensitive_route {
            r = r.with_header(Header::from_bytes("Vary", "Origin").unwrap());
            if let Some(ref orig) = req_origin {
                if let Ok(h) = Header::from_bytes("Access-Control-Allow-Origin", orig.as_bytes()) {
                    r = r.with_header(h);
                }
            }
        } else {
            r = r.with_header(Header::from_bytes("Access-Control-Allow-Origin", "*").unwrap());
        }
        let _ = req.respond(r);
        return;
    }
    let valid_loopback_origin = req_origin.as_deref().filter(|o| is_loopback_origin(o));
    let priv_json = |code: u16, v: &Value| json_resp_private(code, v, valid_loopback_origin);

    let resp = match (method, path_only) {
                (Method::Get, "/health") => {
                    let house = state_clone
                        .lock()
                        .map(|s| s.house.clone())
                        .unwrap_or_else(|_| "Aitherium".to_string());
                    let waiting = fetch_waiting_count_fast(owns_47931, dec_clone);
                    let is_browser_only = ctx.browser_only.load(Ordering::Relaxed);
                    json_resp(
                        200,
                        &json!({
                            "ok": true,
                            "service": "awdesk-shell",
                            "runtime": "rust-wry",
                            "version": env!("CARGO_PKG_VERSION"),
                            "owns47931": owns_47931,
                            "browserOnly": is_browser_only,
                            "house": house,
                            "user": resolve_user_label(),
                            "decisionsWaiting": waiting
                        }),
                    )
                }
                (Method::Get, "/api/telemetry") => {
                    let force = raw_url.contains("force=1");
                    json_resp(200, &fetch_host_telemetry_cached(&cache_clone, force))
                }
                (Method::Get, "/api/pulse") => json_resp(200, &fetch_pulse_cached(&cache_clone)),
                (Method::Get, "/api/volume") => json_resp(200, &win32_ops::read_master_volume()),
                (Method::Post, "/api/volume") => {
                    let body = read_body_json(&mut req);
                    let action = body.get("action").and_then(|x| x.as_str()).unwrap_or("");
                    let out = match action {
                        "up" => win32_ops::adjust_volume(5),
                        "down" => win32_ops::adjust_volume(-5),
                        "mute" => win32_ops::toggle_volume_mute(),
                        "mic_mute" => win32_ops::toggle_mic_mute(),
                        _ => win32_ops::read_master_volume(),
                    };
                    json_resp(200, &out)
                }
                (Method::Get, "/api/power") => {
                    let stay = state_clone.lock().map(|s| s.stay_awake).unwrap_or(false);
                    let hosts = win32_ops::load_wol_hosts(&aither_home());
                    json_resp(200, &json!({ "ok": true, "stayAwake": stay, "wolHosts": hosts }))
                }
                (Method::Post, "/api/power/wol") => {
                    let body = read_body_json(&mut req);
                    let target = body.get("target").and_then(|x| x.as_str()).unwrap_or("");
                    json_resp(200, &win32_ops::send_wol_magic_packet(&aither_home(), target))
                }
                (Method::Get, "/api/installed-apps") => {
                    json_resp(200, &fetch_installed_apps_cached(&cache_clone))
                }
                (Method::Get, "/api/virtual-desktops") => {
                    let force = raw_url.contains("force=1");
                    json_resp(200, &fetch_vdesk_cached(&cache_clone, force))
                }
                (Method::Post, "/api/virtual-desktops/switch") => {
                    let body = read_body_json(&mut req);
                    let idx = body.get("index").and_then(|x| x.as_u64()).unwrap_or(1) as usize;
                    let val = win32_ops::switch_virtual_desktop(idx);
                    if let Ok(mut c) = cache_clone.lock() {
                        c.vdesk = Some(CachedValue { ts: Instant::now(), value: val.clone() });
                    }
                    json_resp(200, &val)
                }
                (Method::Post, "/api/virtual-desktops/new") => {
                    let val = win32_ops::new_virtual_desktop();
                    if let Ok(mut c) = cache_clone.lock() {
                        c.vdesk = Some(CachedValue { ts: Instant::now(), value: val.clone() });
                    }
                    json_resp(200, &val)
                }
                (Method::Get, "/api/workspaces") => json_resp(200, &load_workspaces()),
                (Method::Post, "/api/workspaces/set") => {
                    let body = read_body_json(&mut req);
                    let target = body.get("name").and_then(|x| x.as_str()).unwrap_or("aitherium");
                    let ws = set_active_workspace(target);
                    if let Ok(mut st) = state_clone.lock() {
                        st.house = resolve_house_name();
                    }
                    json_resp(200, &ws)
                }
                (Method::Get, "/api/inbox") => {
                    let items = fetch_waiting_inbox(owns_47931, &dec_clone);
                    json_resp(200, &Value::Array(items))
                }
                (Method::Get, "/decisions") | (Method::Get, "/api/decisions") => {
                    let items = fetch_waiting_inbox(owns_47931, &dec_clone);
                    json_resp(200, &json!({ "ok": true, "count": items.len(), "decisions": items }))
                }
                (Method::Post, "/decisions") => {
                    let body = read_body_json(&mut req);
                    let id = body
                        .get("id")
                        .and_then(|x| x.as_str())
                        .map(|s| s.to_string())
                        .unwrap_or_else(|| format!("dec-{}", now_unix()));
                    let card = DecisionCard {
                        id: id.clone(),
                        title: body.get("title").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                        summary: body.get("summary").and_then(|x| x.as_str()).unwrap_or("Decision requested").to_string(),
                        agent: body.get("agent").and_then(|x| x.as_str()).unwrap_or("aither").to_string(),
                        status: "waiting".to_string(),
                        urgent: body.get("urgent").and_then(|x| x.as_bool()).unwrap_or(false),
                        facts: body
                            .get("facts")
                            .and_then(|x| x.as_array())
                            .map(|a| a.iter().filter_map(|v| v.as_str().map(|s| s.to_string())).collect())
                            .unwrap_or_default(),
                        options: body.get("options").and_then(|x| x.as_array()).cloned().unwrap_or_default(),
                        recommend: body.get("recommend").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                        default_key: body.get("defaultKey").and_then(|x| x.as_str()).unwrap_or("").to_string(),
                        created_at: now_unix(),
                        answer_key: None,
                    };
                    if let Ok(mut list) = dec_clone.lock() {
                        list.push(card);
                    }
                    cp_clone.push_event("decision", json!({ "action": "created", "id": id }));
                    cp_clone.enqueue_cmd("bubble.open", json!({ "card": id, "pane": "inbox", "force": true }));
                    json_resp(200, &json!({ "ok": true, "id": id }))
                }
                (Method::Post, "/console/open") | (Method::Post, "/decisions/show") => {
                    let body = read_body_json(&mut req);
                    let pane = body
                        .get("pane")
                        .and_then(|x| x.as_str())
                        .map(str::trim)
                        .filter(|s| !s.is_empty())
                        .unwrap_or("inbox");
                    let card_id = body
                        .get("card")
                        .or_else(|| body.get("cardId"))
                        .or_else(|| body.get("card_id"))
                        .or_else(|| body.get("id"))
                        .and_then(|x| x.as_str())
                        .map(str::trim)
                        .unwrap_or("");
                    invalidate_disk_decisions_cache();
                    cp_clone.enqueue_cmd(
                        "bubble.open",
                        json!({ "pane": pane, "card": card_id, "force": true }),
                    );
                    cp_clone.push_event(
                        "decision",
                        json!({ "action": "summon", "pane": pane, "id": card_id }),
                    );
                    json_resp(
                        200,
                        &json!({ "ok": true, "opened": "bubble", "pane": pane, "card": card_id }),
                    )
                }
                (Method::Post, "/events") => {
                    let body = read_body_json(&mut req);
                    let ev_type = body
                        .get("type")
                        .and_then(|x| x.as_str())
                        .unwrap_or("nudge")
                        .to_string();
                    cp_clone.push_event("avatar_event", body.clone());
                    json_resp(200, &json!({ "ok": true, "accepted": true, "type": ev_type }))
                }
                (Method::Post, "/speak") => {
                    let body = read_body_json(&mut req);
                    let text = body
                        .get("text")
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .trim()
                        .to_string();
                    if text.is_empty() {
                        json_resp(400, &json!({ "ok": false, "error": "text is required" }))
                    } else {
                        let voice_opt = body
                            .get("voice")
                            .or_else(|| body.get("agent"))
                            .and_then(|x| x.as_str());
                        let voice_hint = crate::avatar_stage::normalize_chatterbox_voice(voice_opt);
                        let bus = cp_clone.clone();
                        let audio_store = voice_audio_clone.clone();
                        let spoken_text: String = text.chars().take(320).collect();
                        std::thread::spawn(move || {
                            let _ = crate::avatar_stage::synthesize_and_emit_voice(
                                &spoken_text,
                                Some(&voice_hint),
                                &bus,
                                &audio_store,
                            );
                        });
                        json_resp(200, &json!({ "ok": true, "queued": true }))
                    }
                }
                (Method::Post, p) if p.starts_with("/decisions/") && p.ends_with("/answer") => {
                    let id = p.trim_start_matches("/decisions/").trim_end_matches("/answer");
                    let body = read_body_json(&mut req);
                    let key = body.get("key").and_then(|x| x.as_str()).unwrap_or("").to_string();
                    let mut answered = false;
                    if !owns_47931 {
                        if http_post_json(
                            &format!("http://127.0.0.1:47931/decisions/{id}/answer"),
                            "",
                            &json!({ "key": key }),
                            2000,
                        )
                        .is_some()
                        {
                            answered = true;
                        }
                    }
                    if let Ok(mut list) = dec_clone.lock() {
                        for d in list.iter_mut() {
                            if d.id == id {
                                d.status = "answered".to_string();
                                d.answer_key = Some(key.clone());
                                answered = true;
                            }
                        }
                    }
                    if answer_disk_decision_in(&aither_home().join("decisions"), id, &key) {
                        answered = true;
                    }
                    let tok = resolve_harness_token();
                    let answer_body = json!({ "key": key, "answer": key, "via": "awdesk-shell" });
                    for base in ["http://127.0.0.1:8362", "http://127.0.0.1:8363"] {
                        if http_post_json(&format!("{base}/decisions/{id}/answer"), &tok, &answer_body, 1200).is_some() {
                            answered = true;
                        }
                    }
                    if let Some((hub_base, bearer)) = resolve_hub_decisions_auth() {
                        if http_post_json(&format!("{hub_base}/{id}/answer"), &bearer, &answer_body, 2000).is_some() {
                            answered = true;
                        }
                    }
                    invalidate_disk_decisions_cache();
                    cp_clone.push_event("decision", json!({ "action": "answered", "id": id, "key": key }));
                    json_resp(200, &json!({ "ok": answered, "id": id, "key": key }))
                }
                (Method::Get, "/api/input-state") => {
                    let mode = state_clone
                        .lock()
                        .map(|s| s.mouse_mode.clone())
                        .unwrap_or_else(|_| "off".to_string());
                    json_resp(200, &json!({ "mouse_mode": mode }))
                }
                (Method::Post, "/api/input-state/cycle") => {
                    let mode = if let Ok(mut st) = state_clone.lock() {
                        st.mouse_mode = match st.mouse_mode.as_str() {
                            "off" => "browse",
                            "browse" => "nav",
                            _ => "off",
                        }
                        .to_string();
                        st.mouse_mode.clone()
                    } else {
                        "off".to_string()
                    };
                    json_resp(200, &json!({ "mouse_mode": mode }))
                }
                (Method::Get, "/api/harness/health") => {
                    json_resp(200, &fetch_harness_health_cached(&cache_clone))
                }
                (Method::Get, "/api/harness/sessions") => {
                    json_resp(200, &fetch_harness_sessions_cached(&cache_clone))
                }
                (Method::Get, "/api/harness/swarms") => {
                    let tok = resolve_harness_token();
                    let v = http_get_json("http://127.0.0.1:8362/swarms", &tok, 1500)
                        .or_else(|| http_get_json("http://127.0.0.1:8363/swarms", &tok, 1500))
                        .unwrap_or_else(|| json!({ "ok": true, "swarms": [] }));
                    json_resp(200, &v)
                }
                (Method::Post, "/api/harness/spawn") => {
                    let body = read_body_json(&mut req);
                    let tok = resolve_harness_token();
                    let v = http_post_json("http://127.0.0.1:8362/sessions", &tok, &body, 8000)
                        .or_else(|| http_post_json("http://127.0.0.1:8363/sessions", &tok, &body, 8000))
                        .unwrap_or_else(|| json!({ "ok": false, "error": "Harness daemon unreachable" }));
                    json_resp(200, &v)
                }
                (Method::Post, "/api/harness/steer") => {
                    let body = read_body_json(&mut req);
                    let sid = body.get("sessionId").and_then(|x| x.as_str()).unwrap_or("");
                    let text = body.get("text").and_then(|x| x.as_str()).unwrap_or("");
                    let daemon = body.get("daemon").and_then(|x| x.as_str()).unwrap_or("http://127.0.0.1:8362");
                    let tok = resolve_harness_token();
                    let v = http_post_json(
                        &format!("{daemon}/sessions/{sid}/send"),
                        &tok,
                        &json!({ "text": text }),
                        5000,
                    )
                    .unwrap_or_else(|| json!({ "ok": false, "error": "Steer failed" }));
                    json_resp(200, &v)
                }
                (Method::Post, "/api/harness/interrupt") => {
                    let body = read_body_json(&mut req);
                    let sid = body.get("sessionId").and_then(|x| x.as_str()).unwrap_or("");
                    let daemon = body.get("daemon").and_then(|x| x.as_str()).unwrap_or("http://127.0.0.1:8362");
                    let tok = resolve_harness_token();
                    let v = http_post_json(
                        &format!("{daemon}/sessions/{sid}/interrupt"),
                        &tok,
                        &json!({}),
                        3000,
                    )
                    .unwrap_or_else(|| json!({ "ok": false }));
                    json_resp(200, &v)
                }
                (Method::Get, "/api/windows") => json_resp(200, &win32_ops::list_open_windows()),
                (Method::Post, "/api/windows/control") => {
                    let body = read_body_json(&mut req);
                    let hwnd = body.get("hwnd").and_then(|x| x.as_str()).unwrap_or("");
                    let action = body.get("action").and_then(|x| x.as_str()).unwrap_or("focus");
                    let ok = win32_ops::control_window(hwnd, action);
                    json_resp(200, &json!({ "ok": ok }))
                }
                (Method::Get, "/api/mc/snapshot") => {
                    let mut snap = fetch_mc_snapshot();
                    let tel = fetch_host_telemetry_cached(&cache_clone, false);
                    let waiting_cards = fetch_waiting_inbox(owns_47931, &dec_clone);
                    let expeditions = load_expeditions_list(&cache_clone);
                    let mdm = load_mc_mdm_state();
                    if let Some(obj) = snap.as_object_mut() {
                        let gpu_name = tel
                            .get("gpuName")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .trim()
                            .to_string();
                        let vram_used_mib = tel.get("vramUsed").and_then(|x| x.as_f64()).unwrap_or(0.0);
                        let vram_tot_mib = tel.get("vramTot").and_then(|x| x.as_f64()).unwrap_or(0.0);
                        let gpu_util = tel.get("gpuUtil").and_then(|x| x.as_u64()).unwrap_or(0);
                        let gpu_temp = tel.get("gpuTemp").and_then(|x| x.as_u64()).unwrap_or(0);
                        let vram_used_gib = ((vram_used_mib / 1024.0) * 100.0).round() / 100.0;
                        let vram_tot_gib = if vram_tot_mib > 0.0 {
                            ((vram_tot_mib / 1024.0) * 100.0).round() / 100.0
                        } else {
                            0.0
                        };

                        if obj.get("vramUsed").and_then(|x| x.as_f64()).unwrap_or(0.0) <= 0.01 && vram_used_gib > 0.0 {
                            obj.insert("vramUsed".to_string(), json!(vram_used_gib));
                        }
                        if obj.get("vramTotal").and_then(|x| x.as_f64()).unwrap_or(0.0) <= 0.01 && vram_tot_gib > 0.0 {
                            obj.insert("vramTotal".to_string(), json!(vram_tot_gib));
                        }
                        if obj.get("gpuName").and_then(|x| x.as_str()).unwrap_or("").is_empty() && !gpu_name.is_empty() {
                            obj.insert("gpuName".to_string(), json!(gpu_name));
                        }
                        if obj.get("gpuTemp").and_then(|x| x.as_u64()).unwrap_or(0) == 0 && gpu_temp > 0 {
                            obj.insert("gpuTemp".to_string(), json!(gpu_temp));
                        }
                        if obj.get("gpuUtil").and_then(|x| x.as_u64()).unwrap_or(0) == 0 && gpu_util > 0 {
                            obj.insert("gpuUtil".to_string(), json!(gpu_util));
                        }

                        let existing_gpu_vram = obj
                            .get("gpu")
                            .and_then(|g| g.get("vram_used_gb"))
                            .and_then(|x| x.as_f64())
                            .unwrap_or(0.0);
                        if existing_gpu_vram <= 0.01 && (vram_tot_gib > 0.0 || !gpu_name.is_empty()) {
                            obj.insert(
                                "gpu".to_string(),
                                json!({
                                    "name": gpu_name,
                                    "vram_used_gb": vram_used_gib,
                                    "vram_total_gb": vram_tot_gib,
                                    "util": gpu_util,
                                    "temp": gpu_temp,
                                }),
                            );
                        }

                        let has_decisions = obj
                            .get("decisions")
                            .and_then(|x| x.as_array())
                            .map(|a| !a.is_empty())
                            .unwrap_or(false);
                        if !has_decisions {
                            obj.insert("decisions".to_string(), json!(waiting_cards));
                        }
                        let dec_len = obj
                            .get("decisions")
                            .and_then(|x| x.as_array())
                            .map(|a| a.len())
                            .unwrap_or(waiting_cards.len());
                        if obj.get("waiting_decisions").and_then(|x| x.as_u64()).unwrap_or(0) == 0 || dec_len > 0 {
                            obj.insert("waiting_decisions".to_string(), json!(dec_len));
                        }
                        if !obj.contains_key("expeditions") && !expeditions.is_empty() {
                            obj.insert("expeditions".to_string(), json!(expeditions));
                        }
                        if obj.get("updatedLabel").and_then(|x| x.as_str()).unwrap_or("").is_empty() {
                            obj.insert("updatedLabel".to_string(), json!("live"));
                        }
                        if !obj.contains_key("edgeUp") {
                            let edge = build_edge_status();
                            let workers = edge.get("workers").and_then(|x| x.as_array());
                            let up = workers
                                .map(|arr| arr.iter().filter(|w| w.get("ok").and_then(|x| x.as_bool()).unwrap_or(false)).count())
                                .unwrap_or(0);
                            let tot = workers.map(|arr| arr.len()).unwrap_or(0);
                            obj.insert("edgeUp".to_string(), json!(up));
                            obj.insert("edgeTotal".to_string(), json!(tot));
                        }
                        for key in ["meshTarget", "workerLending", "hearthConsent", "devicePolicy"] {
                            if !obj.contains_key(key) {
                                if let Some(val) = mdm.get(key) {
                                    obj.insert(key.to_string(), val.clone());
                                }
                            }
                        }
                    }
                    json_resp(200, &snap)
                }
                (Method::Post, "/api/mc/exec") => {
                    let body = read_body_json(&mut req);
                    let cmd_str = body.get("cmd").and_then(|x| x.as_str()).unwrap_or("");
                    let v = if matches!(cmd_str, "brain.warm_kv" | "brain.compact" | "brain.prune_stale") {
                        let action = cmd_str.trim_start_matches("brain.");
                        http_post_json(
                            "http://127.0.0.1:9446/api/cognitive/curate",
                            "",
                            &json!({ "action": action }),
                            4000,
                        )
                        .or_else(|| http_post_json("http://127.0.0.1:9446/api/exec", "", &body, 4000))
                        .unwrap_or_else(|| local_mc_exec_fallback(cmd_str, &cache_clone))
                    } else {
                        http_post_json("http://127.0.0.1:9446/api/exec", "", &body, 4000)
                            .unwrap_or_else(|| local_mc_exec_fallback(cmd_str, &cache_clone))
                    };
                    priv_json(200, &v)
                }
                (Method::Get, "/api/expeditions") => {
                    let list = load_expeditions_list(&cache_clone);
                    json_resp(200, &json!({ "ok": true, "count": list.len(), "expeditions": list }))
                }
                (Method::Get, "/api/model-route") => json_resp(200, &build_model_route_snapshot()),
                (Method::Post, "/api/model-route") => {
                    let body = read_body_json(&mut req);
                    let mut st = load_model_route_state();
                    if let Some(rm) = body
                        .get("routingMode")
                        .or_else(|| body.get("routing_mode"))
                        .and_then(|x| x.as_str())
                    {
                        let low = rm.trim().to_ascii_lowercase();
                        if matches!(low.as_str(), "local_only" | "local_first" | "hybrid_fusion" | "cloud_primary") {
                            st["routing_mode"] = json!(low);
                        }
                    }
                    if let Some(fp) = body
                        .get("fusionPreset")
                        .or_else(|| body.get("fusion_preset"))
                        .and_then(|x| x.as_str())
                    {
                        let low = fp.trim().to_ascii_lowercase();
                        if matches!(low.as_str(), "sovereign" | "balanced" | "max") {
                            st["fusion_preset"] = json!(low);
                        }
                    }
                    save_model_route_state(&st);
                    let _ = http_post_json("http://127.0.0.1:8150/policy", "", &st, 600);
                    json_resp(200, &build_model_route_snapshot())
                }
                (Method::Get, "/api/quota") => json_resp(200, &build_quota_snapshot()),
                (Method::Get, "/api/edge/status") => json_resp(200, &build_edge_status()),
                (Method::Post, "/api/edge/triage") => {
                    let body = read_body_json(&mut req);
                    json_resp(200, &run_edge_triage(&body))
                }
                (Method::Get, "/api/swarm/telemetry") => json_resp(200, &build_swarm_telemetry()),
                (Method::Post, "/api/swarm/dispatch") => {
                    let body = read_body_json(&mut req);
                    json_resp(200, &dispatch_swarm_task(&body))
                }
                (Method::Get, "/api/mesh/status") => {
                    let force = raw_url.contains("force=1");
                    json_resp(200, &fetch_mesh_cached(&cache_clone, force))
                }
                (Method::Post, "/api/mesh/ping") => {
                    let body = read_body_json(&mut req);
                    let target = body.get("target").and_then(|x| x.as_str()).unwrap_or("");
                    json_resp(200, &win32_ops::ping_mesh_peer(target))
                }
                (Method::Post, "/api/mesh/action") => {
                    let body = read_body_json(&mut req);
                    let action = body.get("action").and_then(|x| x.as_str()).unwrap_or("");
                    json_resp(200, &win32_ops::run_mesh_action(action))
                }
                (Method::Get, "/api/hotbar/manifest") => json_resp(
                    200,
                    &json!({
                        "apps": [
                            { "id": "browser", "label": "Browser", "cmd": "browser.open" },
                            { "id": "files", "label": "Files", "cmd": "files.open" },
                            { "id": "term", "label": "Terminal", "cmd": "terminal.open" },
                            { "id": "launcher", "label": "Apps", "cmd": "launcher.open" },
                            { "id": "mission", "label": "Mission", "cmd": "settings.open" },
                            { "id": "mesh", "label": "Mesh", "cmd": "mesh.open" },
                            { "id": "fairy", "label": "Fairy", "cmd": "fairy.toggle" }
                        ]
                    }),
                ),
                (Method::Get, "/api/recording") => {
                    priv_json(200, &workspace_tools::recording_status(&rec_clone))
                }
                (Method::Post, "/api/recording/start") => {
                    let body = read_body_json(&mut req);
                    let mode = body
                        .get("mode")
                        .and_then(|x| x.as_str())
                        .unwrap_or("screen");
                    let res = workspace_tools::start_recording(&rec_clone, mode);
                    cp_clone.push_event("recording", res.clone());
                    priv_json(200, &res)
                }
                (Method::Post, "/api/recording/stop") => {
                    let res = workspace_tools::stop_recording(&rec_clone);
                    cp_clone.push_event("recording", res.clone());
                    priv_json(200, &res)
                }
                // -----------------------------------------------------------
                // v0.8.0 Workspace Tools: Clipboard, Pins, Boards, Voice Router & OOBE
                // -----------------------------------------------------------
                (Method::Get, "/api/clipboard") => {
                    if raw_url.contains("sync=1") {
                        if let Some(os_txt) = workspace_tools::read_os_clipboard() {
                            if !os_txt.trim().is_empty() {
                                let _ = workspace_tools::push_clipboard_text(&os_txt);
                            }
                        }
                    }
                    let entries = workspace_tools::load_clipboard_history();
                    priv_json(
                        200,
                        &json!({ "ok": true, "count": entries.len(), "entries": entries }),
                    )
                }
                (Method::Post, "/api/clipboard") => {
                    let body = read_body_json(&mut req);
                    let text = body.get("text").and_then(|x| x.as_str()).unwrap_or("");
                    let copy_os = body.get("copy").and_then(|x| x.as_bool()).unwrap_or(false);
                    let mut res = workspace_tools::push_clipboard_text(text);
                    if copy_os && res.get("ok").and_then(|x| x.as_bool()).unwrap_or(false) {
                        let copied = workspace_tools::write_os_clipboard(text);
                        if let Some(obj) = res.as_object_mut() {
                            obj.insert("copiedToOs".to_string(), json!(copied));
                        }
                    }
                    priv_json(200, &res)
                }
                (Method::Post, "/api/clipboard/clear") => {
                    priv_json(200, &workspace_tools::clear_clipboard_history())
                }
                (Method::Get, "/api/pins") => priv_json(200, &workspace_tools::list_pins()),
                (Method::Post, "/api/pins") => {
                    let body = read_body_json(&mut req);
                    let kind = body.get("kind").and_then(|x| x.as_str()).unwrap_or("note");
                    let title = body.get("title").and_then(|x| x.as_str()).unwrap_or("");
                    let target = body.get("target").and_then(|x| x.as_str()).unwrap_or("");
                    priv_json(200, &workspace_tools::add_pin(kind, title, target))
                }
                (Method::Post, "/api/pins/remove") => {
                    let body = read_body_json(&mut req);
                    let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                    priv_json(200, &workspace_tools::remove_pin(id))
                }
                (Method::Get, "/api/boards") => priv_json(200, &workspace_tools::list_boards()),
                (Method::Post, "/api/boards") => {
                    let body = read_body_json(&mut req);
                    let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                    let title = body.get("title").and_then(|x| x.as_str()).unwrap_or("");
                    let markdown = body.get("markdown").and_then(|x| x.as_str()).unwrap_or("");
                    priv_json(200, &workspace_tools::save_board(id, title, markdown))
                }
                (Method::Post, "/api/boards/delete") => {
                    let body = read_body_json(&mut req);
                    let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                    priv_json(200, &workspace_tools::delete_board(id))
                }
                (Method::Get, "/pins-board") => html_resp(workspace_tools::AITHER_PINS_BOARD_HTML),
                (Method::Get, "/api/oobe") => priv_json(200, &workspace_tools::oobe_status()),
                (Method::Post, "/api/oobe") => {
                    let body = read_body_json(&mut req);
                    priv_json(200, &workspace_tools::complete_oobe(&body))
                }
                (Method::Get, "/oobe") => html_resp(workspace_tools::AITHER_OOBE_HTML),
                (Method::Get, p) if p.starts_with("/business/relay/") => {
                    let v = handle_business_relay_get(path_only, &raw_url);
                    json_resp(200, &v)
                }
                (Method::Post, p) if p.starts_with("/business/relay/") => {
                    let body = read_body_json(&mut req);
                    let v = handle_business_relay_post(path_only, &body);
                    json_resp(200, &v)
                }
                (Method::Get, "/api/widgets") => json_resp(200, &json!([])),
                (Method::Get, "/api/shell/state") => {
                    let v = state_clone
                        .lock()
                        .map(|s| s.to_electron_json())
                        .unwrap_or_else(|_| json!({}));
                    json_resp(200, &v)
                }
                (Method::Post, "/api/shell/state") => {
                    let body = read_body_json(&mut req);
                    let out = if let Ok(mut st) = state_clone.lock() {
                        if let Some(m) = body.get("layout_mode").or_else(|| body.get("layoutMode")).and_then(|x| x.as_str()) {
                            st.layout_mode = m.to_string();
                        }
                        if let Some(sh) = body.get("ui_shell").or_else(|| body.get("uiShell")).and_then(|x| x.as_str()) {
                            st.ui_shell = sh.to_string();
                        }
                        if let Some(b) = body.get("autoHideLeft").and_then(|x| x.as_bool()) {
                            st.auto_hide_left = b;
                        }
                        if let Some(b) = body.get("leftOverlay").and_then(|x| x.as_bool()) {
                            st.left_overlay = b;
                        }
                        if let Some(b) = body.get("autoHideRight").and_then(|x| x.as_bool()) {
                            st.auto_hide_right = b;
                        }
                        if let Some(b) = body.get("rightOpen").and_then(|x| x.as_bool()) {
                            st.right_open = b;
                        }
                        if let Some(b) = body.get("leftOpen").and_then(|x| x.as_bool()) {
                            st.left_open = b;
                        }
                        if let Some(b) = body.get("hotbarOpen").and_then(|x| x.as_bool()) {
                            st.hotbar_open = b;
                        }
                        if let Some(b) = body.get("winStripOpen").and_then(|x| x.as_bool()) {
                            st.win_strip_open = b;
                        }
                        if let Some(am) = body.get("avatarMode").or_else(|| body.get("avatar_mode")).and_then(|x| x.as_str()) {
                            let low = am.trim().to_ascii_lowercase();
                            if matches!(low.as_str(), "avatar" | "fairy" | "both" | "swarm") {
                                st.avatar_mode = low;
                            }
                        }
                        if let Some(b) = body.get("avatarDocked").or_else(|| body.get("avatar_docked")).and_then(|x| x.as_bool()) {
                            st.avatar_docked = b;
                        }
                        save_persisted_state(&st);
                        st.to_electron_json()
                    } else {
                        json!({})
                    };
                    json_resp(200, &out)
                }
                (Method::Get, "/api/notes") => json_resp(200, &json!({ "ok": true, "text": load_notes() })),
                (Method::Post, "/api/notes") => {
                    let body = read_body_json(&mut req);
                    let text = body.get("text").and_then(|x| x.as_str()).unwrap_or("");
                    json_resp(200, &json!({ "ok": save_notes(text) }))
                }
                (Method::Get, "/api/rolodex") => json_resp(200, &load_rolodex()),
                (Method::Post, "/api/rolodex") => {
                    let body = read_body_json(&mut req);
                    let items = body.get("items").unwrap_or(&body);
                    json_resp(200, &json!({ "ok": save_rolodex(items) }))
                }
                (Method::Get, "/api/theme") => json_resp(200, &load_theme()),
                (Method::Post, "/api/theme") => {
                    let body = read_body_json(&mut req);
                    let _ = save_theme(&body);
                    json_resp(200, &load_theme())
                }
                (Method::Post, "/ask") | (Method::Post, "/api/ask") => {
                    let body = read_body_json(&mut req);
                    let prompt = body
                        .get("prompt")
                        .or_else(|| body.get("message"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("");
                    json_resp(200, &ask_local_agent(prompt))
                }
                // -----------------------------------------------------------
                // v0.7.0 Control Plane, MCP, OS Control & Chrome Relay
                // -----------------------------------------------------------
                (Method::Post, "/mcp") => {
                    let body = read_body_json(&mut req);
                    priv_json(
                        200,
                        &control_plane::handle_mcp_rpc(
                            &cp_clone,
                            &state_clone,
                            &dec_clone,
                            &browser_clone,
                            &body,
                        ),
                    )
                }
                (Method::Get, "/commands") => json_resp(200, &control_plane::list_commands()),
                (Method::Post, "/commands/run") | (Method::Post, "/cmd") => {
                    let body = read_body_json(&mut req);
                    priv_json(
                        200,
                        &control_plane::handle_command_run(&cp_clone, &browser_clone, &body),
                    )
                }
                (Method::Get, "/os/state") => {
                    json_resp(200, &control_plane::handle_os_state(&state_clone))
                }
                (Method::Post, "/os/control") => {
                    let body = read_body_json(&mut req);
                    priv_json(
                        200,
                        &control_plane::handle_os_control(&cp_clone, &state_clone, &body),
                    )
                }
                (Method::Get, "/needs-you") => {
                    json_resp(200, &control_plane::needs_you_summary(&dec_clone))
                }
                (Method::Get, "/orb/context") => {
                    json_resp(200, &control_plane::orb_context(&cp_clone))
                }
                (Method::Get, "/chrome/status") => {
                    priv_json(200, &control_plane::chrome_status(&cp_clone))
                }
                (Method::Get, "/chrome/next") | (Method::Post, "/chrome/next") => {
                    priv_json(200, &control_plane::chrome_next(&cp_clone))
                }
                (Method::Post, "/chrome/result") => {
                    let body = read_body_json(&mut req);
                    priv_json(200, &control_plane::chrome_result(&cp_clone, &body))
                }
                (Method::Post, "/obscura/sync-from-chrome") => {
                    let body = read_body_json(&mut req);
                    priv_json(200, &control_plane::obscura_sync_from_chrome(&body))
                }

                // -----------------------------------------------------------
                // AitherBrowser Multi-Tab, Legacy Aliases & v0.7.0 Parity
                // -----------------------------------------------------------
                (Method::Get, "/api/browser/tabs") | (Method::Get, "/browser/tabs") => {
                    let v = browser_clone
                        .lock()
                        .map(|b| {
                            json!({
                                "ok": true,
                                "activeTabId": b.active_tab_id,
                                "sidecarOpen": b.sidecar_open,
                                "tabs": b.tabs,
                                "dualProfileIsolation": true
                            })
                        })
                        .unwrap_or_else(|_| json!({ "ok": false, "tabs": [] }));
                    json_resp(200, &v)
                }
                (Method::Post, "/api/browser/open")
                | (Method::Post, "/api/browser/agent-open")
                | (Method::Post, "/browser/open")
                | (Method::Post, "/browser/agent-open") => {
                    let body = read_body_json(&mut req);
                    let default_profile = if path_only.ends_with("agent-open") {
                        "agent"
                    } else {
                        "human"
                    };
                    let profile = match body
                        .get("profile")
                        .and_then(|x| x.as_str())
                        .map(|s| s.trim().to_ascii_lowercase())
                        .as_deref()
                    {
                        Some("agent") => "agent",
                        Some("private") | Some("inprivate") => "private",
                        Some("human") => "human",
                        _ => default_profile,
                    };
                    let url = body
                        .get("url")
                        .and_then(|x| x.as_str())
                        .map(|s| s.trim())
                        .filter(|s| !s.is_empty())
                        .unwrap_or("aither://start");
                    let url_lower = url.to_ascii_lowercase();
                    let valid_url = url.len() <= 2048
                        && !url.chars().any(|c| c.is_control())
                        && (url_lower.starts_with("http://")
                            || url_lower.starts_with("https://")
                            || url_lower.starts_with("aither://"));
                    if !valid_url {
                        json_resp(200, &json!({ "ok": false, "error": "invalid_url" }))
                    } else {
                        if let Ok(mut b) = browser_clone.lock() {
                            b.pending_cmds.push(json!({
                                "action": "new-tab",
                                "profile": profile,
                                "url": url
                            }));
                        }
                        json_resp(200, &json!({ "ok": true, "queued": true, "profile": profile, "url": url }))
                    }
                }
                (Method::Post, "/api/browser/switch") | (Method::Post, "/browser/switch") => {
                    let body = read_body_json(&mut req);
                    let id = body.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
                    if let Ok(mut b) = browser_clone.lock() {
                        b.pending_cmds.push(json!({ "action": "switch-tab", "id": id }));
                    }
                    json_resp(200, &json!({ "ok": true, "id": id }))
                }
                (Method::Post, "/api/browser/close") | (Method::Post, "/browser/close") => {
                    let body = read_body_json(&mut req);
                    let id = body.get("id").and_then(|x| x.as_u64()).unwrap_or(0);
                    if let Ok(mut b) = browser_clone.lock() {
                        b.pending_cmds.push(json!({ "action": "close-tab", "id": id }));
                    }
                    json_resp(200, &json!({ "ok": true, "id": id }))
                }
                (Method::Post, "/api/browser/sidecar") | (Method::Post, "/browser/sidecar") => {
                    if let Ok(mut b) = browser_clone.lock() {
                        b.pending_cmds.push(json!({ "action": "toggle-sidecar" }));
                    }
                    json_resp(200, &json!({ "ok": true }))
                }
                (Method::Post, "/api/browser/split") | (Method::Post, "/browser/split") => {
                    if let Ok(mut b) = browser_clone.lock() {
                        b.pending_cmds.push(json!({ "action": "toggle-split" }));
                    }
                    json_resp(200, &json!({ "ok": true, "queued": true, "action": "toggle-split" }))
                }
                (Method::Get, "/api/browser/adblock") => {
                    let cfg = browser_parity::load_adblock();
                    json_resp(200, &browser_parity::adblock_status_json(&cfg))
                }
                (Method::Post, "/api/browser/adblock") => {
                    let body = read_body_json(&mut req);
                    let cfg = if let Some(enabled) = body.get("enabled").and_then(|x| x.as_bool()) {
                        browser_parity::toggle_adblock(enabled)
                    } else if let Some(host) = body
                        .get("allowHost")
                        .or_else(|| body.get("toggleAllowHost"))
                        .or_else(|| body.get("host"))
                        .and_then(|x| x.as_str())
                    {
                        let (_allowed, updated) = browser_parity::toggle_site_allow(host);
                        updated
                    } else if let Some(dom) = body
                        .get("domain")
                        .or_else(|| body.get("blockedDomain"))
                        .and_then(|x| x.as_str())
                    {
                        browser_parity::record_block(dom)
                    } else {
                        browser_parity::load_adblock()
                    };
                    json_resp(200, &browser_parity::adblock_status_json(&cfg))
                }
                (Method::Post, "/api/browser/adblock/hit") => {
                    let body = read_body_json(&mut req);
                    let dom = body
                        .get("domain")
                        .or_else(|| body.get("host"))
                        .or_else(|| body.get("url"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("tracker");
                    let cfg = browser_parity::record_block(dom);
                    json_resp(200, &browser_parity::adblock_status_json(&cfg))
                }
                (Method::Get, "/api/browser/downloads") => {
                    let list = browser_parity::load_downloads();
                    json_resp(200, &json!({ "ok": true, "downloads": list }))
                }
                (Method::Post, "/api/browser/downloads") => {
                    let body = read_body_json(&mut req);
                    if body.get("action").and_then(|x| x.as_str()) == Some("clear") {
                        let list = browser_parity::clear_downloads();
                        json_resp(200, &json!({ "ok": true, "downloads": list }))
                    } else {
                        let url = body.get("url").and_then(|x| x.as_str()).unwrap_or("");
                        let filename = body.get("filename").and_then(|x| x.as_str()).unwrap_or("");
                        let path = body.get("path").and_then(|x| x.as_str()).unwrap_or("");
                        let bytes = body.get("bytes").and_then(|x| x.as_u64()).unwrap_or(0);
                        let status = body.get("status").and_then(|x| x.as_str()).unwrap_or("completed");
                        let entry = browser_parity::record_download(url, filename, path, bytes, status);
                        json_resp(200, &json!({ "ok": true, "download": entry }))
                    }
                }
                (Method::Post, "/api/browser/downloads/clear") => {
                    let list = browser_parity::clear_downloads();
                    json_resp(200, &json!({ "ok": true, "downloads": list }))
                }
                (Method::Get, "/api/browser/page-context") => {
                    let snap = browser_parity::get_page_context(&page_ctx_clone);
                    json_resp(
                        200,
                        &json!({
                            "ok": true,
                            "url": snap.url,
                            "title": snap.title,
                            "selection": snap.selection,
                            "text_excerpt": snap.text_excerpt,
                            "updated_at": snap.updated_at,
                        }),
                    )
                }
                (Method::Post, "/api/browser/page-context") => {
                    let body = read_body_json(&mut req);
                    let snap = browser_parity::update_page_context_from_value(&page_ctx_clone, &body);
                    json_resp(
                        200,
                        &json!({
                            "ok": true,
                            "url": snap.url,
                            "title": snap.title,
                            "selection": snap.selection,
                            "text_excerpt": snap.text_excerpt,
                            "updated_at": snap.updated_at,
                        }),
                    )
                }
                (Method::Post, "/browser/import-chromium")
                | (Method::Post, "/api/browser/import-chromium") => {
                    json_resp(200, &browser_parity::import_chromium_bookmarks())
                }
                (Method::Get, "/api/browser/default") => {
                    json_resp(200, &browser_parity::default_browser_status())
                }
                (Method::Post, "/api/browser/default") => {
                    // Always register the running binary (`current_exe()`) — never accept caller-supplied exe paths.
                    json_resp(200, &browser_parity::register_default_browser_hkcu(""))
                }
                // -----------------------------------------------------------
                // v0.8.0 Extensions, Encrypted Passwords Vault, Sync & Chromium Fallback
                // -----------------------------------------------------------
                (Method::Get, "/api/browser/extensions") => {
                    priv_json(200, &browser_extensions::list_extensions())
                }
                (Method::Post, "/api/browser/extensions") => {
                    let body = read_body_json(&mut req);
                    let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                    let enabled = body.get("enabled").and_then(|x| x.as_bool()).unwrap_or(true);
                    priv_json(200, &browser_extensions::toggle_extension(id, enabled))
                }
                (Method::Get, "/api/browser/passwords") => {
                    priv_json(200, &browser_extensions::list_credentials())
                }
                (Method::Post, "/api/browser/passwords") => {
                    let body = read_body_json(&mut req);
                    let origin = body.get("origin").and_then(|x| x.as_str()).unwrap_or("");
                    let username = body.get("username").and_then(|x| x.as_str()).unwrap_or("");
                    let password = body.get("password").and_then(|x| x.as_str()).unwrap_or("");
                    priv_json(
                        200,
                        &browser_extensions::save_credential(origin, username, password),
                    )
                }
                (Method::Post, "/api/browser/passwords/delete") => {
                    let body = read_body_json(&mut req);
                    let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                    priv_json(200, &browser_extensions::delete_credential(id))
                }
                (Method::Post, "/api/browser/passwords/reveal") => {
                    let body = read_body_json(&mut req);
                    let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                    priv_json(200, &browser_extensions::reveal_credential(id))
                }
                (Method::Get, "/api/browser/sync") => {
                    priv_json(200, &browser_extensions::export_sync_bundle())
                }
                (Method::Post, "/api/browser/sync") => {
                    let body = read_body_json(&mut req);
                    priv_json(200, &browser_extensions::import_sync_bundle(&body))
                }
                (Method::Post, "/api/browser/launch-chromium-ext") => {
                    let body = read_body_json(&mut req);
                    let url = body.get("url").and_then(|x| x.as_str()).unwrap_or("");
                    priv_json(
                        200,
                        &browser_extensions::launch_chromium_with_extensions(url),
                    )
                }
                (Method::Get, "/api/browser/layout") => {
                    let cfg = browser_parity::load_browser_layout();
                    json_resp(200, &json!(cfg))
                }
                (Method::Post, "/api/browser/layout") => {
                    let body = read_body_json(&mut req);
                    let cfg = browser_parity::update_browser_layout_from_json(&body);
                    json_resp(200, &json!({ "ok": true, "layout": cfg }))
                }
                (Method::Get, "/api/browser/agent-signin") => {
                    let cfg = browser_parity::load_browser_layout();
                    json_resp(200, &json!({ "ok": true, "sites": cfg.agent_cookie_sites }))
                }
                (Method::Post, "/api/browser/agent-signin") => {
                    let body = read_body_json(&mut req);
                    let host = body.get("host").and_then(|x| x.as_str()).unwrap_or("");
                    let allow = body.get("allow").and_then(|x| x.as_bool());
                    let (allowed, cfg) = browser_parity::toggle_agent_signin_site(host, allow);
                    json_resp(
                        200,
                        &json!({
                            "ok": true,
                            "host": browser_parity::extract_host(host),
                            "allowed": allowed,
                            "sites": cfg.agent_cookie_sites
                        }),
                    )
                }
                (Method::Get, "/api/browser/stages") => {
                    let st = browser_parity::load_stages();
                    json_resp(200, &browser_parity::stages_summary_json(&st))
                }
                (Method::Post, "/api/browser/stages") => {
                    let body = read_body_json(&mut req);
                    let act = body.get("action").and_then(|x| x.as_str()).unwrap_or("");
                    let mut st = browser_parity::load_stages();
                    match act {
                        "create" => {
                            let name = body.get("name").and_then(|x| x.as_str()).unwrap_or("");
                            let ws = body.get("workspace").and_then(|x| x.as_str()).unwrap_or("");
                            browser_parity::create_stage_in(&mut st, name, ws);
                            browser_parity::save_stages(&st);
                        }
                        "rename" => {
                            let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                            let name = body.get("name").and_then(|x| x.as_str()).unwrap_or("").trim();
                            if !name.is_empty() {
                                if let Some(s) = st.stages.iter_mut().find(|x| x.id == id) {
                                    s.name = name.chars().take(40).collect();
                                    browser_parity::save_stages(&st);
                                }
                            }
                        }
                        "assign" => {
                            let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                            let ws: String = body
                                .get("workspace")
                                .and_then(|x| x.as_str())
                                .unwrap_or("")
                                .trim()
                                .chars()
                                .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
                                .take(48)
                                .collect();
                            if let Some(s) = st.stages.iter_mut().find(|x| x.id == id) {
                                s.workspace = ws;
                                browser_parity::save_stages(&st);
                            }
                        }
                        "switch" => {
                            let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                            if st.stages.iter().any(|x| x.id == id) {
                                st.active_id = id.to_string();
                                browser_parity::save_stages(&st);
                            }
                        }
                        "delete" => {
                            let id = body.get("id").and_then(|x| x.as_str()).unwrap_or("");
                            if st.stages.len() > 1 {
                                st.stages.retain(|x| x.id != id);
                                if !st.stages.iter().any(|x| x.id == st.active_id) {
                                    st.active_id = st.stages[0].id.clone();
                                }
                                browser_parity::save_stages(&st);
                            }
                        }
                        _ => {}
                    }
                    json_resp(200, &browser_parity::stages_summary_json(&st))
                }
                (Method::Get, "/api/browser/suggest") => {
                    let q = relay_query_param(&raw_url, "q").unwrap_or_default();
                    let items = browser_parity::suggest_urls(&q);
                    json_resp(200, &json!({ "ok": true, "query": q, "items": items }))
                }

                // -----------------------------------------------------------
                // Command Center Universal Search (`/command-center`, `/api/search`)
                // -----------------------------------------------------------
                (Method::Get, "/command-center") => html_resp(command_center::AITHER_COMMAND_CENTER_HTML),
                (Method::Get, "/api/search") => {
                    let query = command_center::extract_query_param(&raw_url, "q");
                    let apps = fetch_installed_apps_cached(&cache_clone);
                    let tabs = browser_clone
                        .lock()
                        .map(|b| b.tabs.clone())
                        .unwrap_or_default();
                    let decs = fetch_waiting_inbox(owns_47931, &dec_clone);
                    let sessions = fetch_harness_sessions_cached(&cache_clone);
                    json_resp(
                        200,
                        &command_center::search_everything(&query, &apps, &tabs, &decs, &sessions),
                    )
                }

                // -----------------------------------------------------------
                // Avatar 3D Discovery, Voice Bridge & Capture Markup Studio
                // -----------------------------------------------------------
                (Method::Get, "/api/avatar/list") => {
                    json_resp(200, &avatar_stage::list_local_avatars_json())
                }
                (Method::Get, "/api/avatar/model") => {
                    let id = {
                        let q_id = command_center::extract_query_param(&raw_url, "id");
                        if !q_id.is_empty() {
                            q_id
                        } else {
                            command_center::extract_query_param(&raw_url, "name")
                        }
                    };
                    if let Some(path) = avatar_stage::resolve_avatar_file(&id) {
                        match fs::read(&path) {
                            Ok(bytes) => Response::from_data(bytes)
                                .with_status_code(StatusCode(200))
                                .with_header(
                                    Header::from_bytes("Content-Type", avatar_stage::content_type_for_avatar(&path)).unwrap(),
                                )
                                .with_header(Header::from_bytes("Access-Control-Allow-Origin", "*").unwrap())
                                .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap()),
                            Err(_) => json_resp(404, &json!({ "ok": false, "error": "avatar_read_failed" })),
                        }
                    } else {
                        json_resp(404, &json!({ "ok": false, "error": "avatar_not_found" }))
                    }
                }
                (Method::Get, p) if p.starts_with("/api/avatar/model/") => {
                    let id = p.trim_start_matches("/api/avatar/model/");
                    if let Some(path) = avatar_stage::resolve_avatar_file(id) {
                        match fs::read(&path) {
                            Ok(bytes) => Response::from_data(bytes)
                                .with_status_code(StatusCode(200))
                                .with_header(
                                    Header::from_bytes("Content-Type", avatar_stage::content_type_for_avatar(&path)).unwrap(),
                                )
                                .with_header(Header::from_bytes("Access-Control-Allow-Origin", "*").unwrap())
                                .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap()),
                            Err(_) => json_resp(404, &json!({ "ok": false, "error": "avatar_read_failed" })),
                        }
                    } else {
                        json_resp(404, &json!({ "ok": false, "error": "avatar_not_found" }))
                    }
                }
                (Method::Get, "/api/avatar/state") => {
                    let (mode, docked) = state_clone
                        .lock()
                        .map(|s| (s.avatar_mode.clone(), s.avatar_docked))
                        .unwrap_or_else(|_| ("both".to_string(), false));
                    json_resp(200, &avatar_stage::avatar_stage_state_json(&mode, docked))
                }
                (Method::Get, "/api/avatar/preview") => {
                    if let Some(bytes) = avatar_stage::avatar_preview_png() {
                        Response::from_data(bytes)
                            .with_status_code(StatusCode(200))
                            .with_header(Header::from_bytes("Content-Type", "image/png").unwrap())
                            .with_header(Header::from_bytes("Access-Control-Allow-Origin", "*").unwrap())
                            .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap())
                    } else {
                        json_resp(404, &json!({ "ok": false, "error": "preview_not_found" }))
                    }
                }
                (Method::Get, "/api/voice/status") => priv_json(200, &avatar_stage::voice_status()),
                (Method::Get, "/api/voice/audio/latest") => {
                    if let Ok(guard) = voice_audio_clone.lock() {
                        if let Some((ref ct, ref bytes)) = *guard {
                            let mut resp = Response::from_data(bytes.clone())
                                .with_status_code(StatusCode(200))
                                .with_header(Header::from_bytes("Content-Type", ct.as_bytes()).unwrap())
                                .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap())
                                .with_header(Header::from_bytes("Vary", "Origin").unwrap());
                            if let Some(orig) = valid_loopback_origin {
                                if let Ok(h) = Header::from_bytes("Access-Control-Allow-Origin", orig.as_bytes()) {
                                    resp = resp.with_header(h);
                                }
                            }
                            resp
                        } else {
                            priv_json(404, &json!({ "ok": false, "error": "no_voice_audio" }))
                        }
                    } else {
                        priv_json(500, &json!({ "ok": false, "error": "audio_lock_error" }))
                    }
                }
                (Method::Post, "/api/voice/speak") => {
                    let body = read_body_json(&mut req);
                    let text = body
                        .get("text")
                        .or_else(|| body.get("prompt"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("");
                    let voice = body.get("voice").and_then(|x| x.as_str());
                    let res = avatar_stage::synthesize_and_emit_voice(text, voice, cp_clone, voice_audio_clone);
                    priv_json(200, &res)
                }
                (Method::Post, "/api/fairy/announce") => {
                    let body = read_body_json(&mut req);
                    let title = body.get("title").and_then(|x| x.as_str()).unwrap_or("").trim();
                    let text = body
                        .get("text")
                        .or_else(|| body.get("summary"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("")
                        .trim();
                    if title.is_empty() && text.is_empty() {
                        priv_json(400, &json!({ "ok": false, "error": "title or text is required" }))
                    } else {
                        cp_clone.enqueue_cmd("fairy.announce", body.clone());
                        priv_json(200, &json!({
                            "ok": true,
                            "queued": true,
                            "title": title,
                            "speak": body.get("speak").and_then(|x| x.as_bool()).unwrap_or(true),
                        }))
                    }
                }
                (Method::Post, "/api/voice/command") => {
                    let body = read_body_json(&mut req);
                    let transcript = body
                        .get("transcript")
                        .or_else(|| body.get("text"))
                        .or_else(|| body.get("command"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("");
                    let mut routed = workspace_tools::route_voice_transcript(transcript);
                    let matched = routed
                        .get("matched")
                        .and_then(|x| x.as_bool())
                        .unwrap_or(false);
                    if matched {
                        let cmd = routed
                            .get("cmd")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string();
                        let arg = routed.get("arg").cloned().unwrap_or(Value::Null);
                        let spoken_reply = routed
                            .get("spokenReply")
                            .and_then(|x| x.as_str())
                            .unwrap_or("")
                            .to_string();
                        let exec_res = match cmd.as_str() {
                            "record.region" => {
                                let mode = arg.as_str().unwrap_or("screen");
                                let r = workspace_tools::start_recording(&rec_clone, mode);
                                cp_clone.push_event("recording", r.clone());
                                r
                            }
                            "record.stop" => {
                                let r = workspace_tools::stop_recording(&rec_clone);
                                cp_clone.push_event("recording", r.clone());
                                r
                            }
                            "shell.tier.hearth"
                            | "shell.tier.aitheros"
                            | "shell.tier.uprizeos"
                            | "shell.tier.fairies" => {
                                let tier = cmd.trim_start_matches("shell.tier.");
                                if let Ok(mut st) = state_clone.lock() {
                                    st.ui_shell = tier.to_string();
                                    save_persisted_state(&st);
                                }
                                cp_clone.enqueue_cmd(&cmd, arg.clone());
                                json!({ "ok": true, "id": cmd, "queued": true, "tier": tier })
                            }
                            "pins.open" | "board.new" | "oobe.open" => {
                                cp_clone.enqueue_cmd(&cmd, arg.clone());
                                json!({ "ok": true, "id": cmd, "queued": true })
                            }
                            _ => control_plane::handle_command_run(
                                &cp_clone,
                                &browser_clone,
                                &json!({ "id": cmd, "arg": arg }),
                            ),
                        };
                        cp_clone.push_event(
                            "voice",
                            json!({
                                "speaking": true,
                                "matched": true,
                                "cmd": cmd,
                                "arg": arg,
                                "transcript": transcript.trim(),
                                "spokenReply": spoken_reply,
                            }),
                        );
                        if let Some(obj) = routed.as_object_mut() {
                            obj.insert("ok".to_string(), json!(true));
                            obj.insert("result".to_string(), exec_res);
                        }
                    } else if let Some(obj) = routed.as_object_mut() {
                        obj.insert("ok".to_string(), json!(true));
                    }
                    priv_json(200, &routed)
                }
                (Method::Get, "/capture-studio") => html_resp(avatar_stage::AITHER_CAPTURE_STUDIO_HTML),
                (Method::Post, "/api/capture/save") => {
                    let body = read_body_json_capped(&mut req, CAPTURE_MAX_BODY_BYTES);
                    let raw_png = body
                        .get("image")
                        .or_else(|| body.get("dataUrl"))
                        .or_else(|| body.get("png"))
                        .or_else(|| body.get("base64"))
                        .and_then(|x| x.as_str())
                        .unwrap_or("");
                    priv_json(200, &avatar_stage::save_capture_png(raw_png))
                }

                (Method::Get, "/obscura/status") => priv_json(200, &browser_engines::obscura_status()),
                (Method::Post, "/obscura/start") => priv_json(200, &browser_engines::obscura_start()),
                (Method::Post, "/obscura/call") => {
                    let body = read_body_json(&mut req);
                    let tool = body.get("tool").and_then(|x| x.as_str()).unwrap_or("");
                    let args = body.get("args").cloned().unwrap_or_else(|| json!({}));
                    priv_json(200, &browser_engines::obscura_call(tool, args))
                }
                (Method::Post, "/obscura/sync-session") => {
                    let body = read_body_json(&mut req);
                    priv_json(200, &browser_engines::obscura_sync_session(body))
                }
                (Method::Get, "/chuzz/status") => json_resp(200, &browser_engines::chuzz_status()),
                (Method::Post, "/chuzz/open") => {
                    let body = read_body_json(&mut req);
                    let url = body.get("url").and_then(|x| x.as_str()).unwrap_or("");
                    let cmp = body.get("compareEngines").and_then(|x| x.as_bool()).unwrap_or(false);
                    json_resp(200, &browser_engines::chuzz_open(url, cmp))
                }
                (Method::Post, "/chuzz/render") => {
                    let body = read_body_json(&mut req);
                    let url = body.get("url").and_then(|x| x.as_str()).unwrap_or("");
                    let mode = body.get("mode").and_then(|x| x.as_str()).unwrap_or("text");
                    json_resp(200, &browser_engines::chuzz_render(url, mode))
                }
                (Method::Get, "/api/browser/engines") | (Method::Get, "/browser/engines") => {
                    let lib = browser_engines::load_library();
                    json_resp(
                        200,
                        &json!({
                            "ok": true,
                            "defaultEngine": lib.default_engine,
                            "webview2": { "available": true, "dualProfileIsolation": true },
                            "chuzz": browser_engines::chuzz_status(),
                            "obscura": browser_engines::obscura_status(),
                        }),
                    )
                }
                (Method::Post, "/api/browser/engine") => {
                    let body = read_body_json(&mut req);
                    let eng = body.get("engine").and_then(|x| x.as_str()).unwrap_or("webview2");
                    let lib = browser_engines::set_default_engine(eng);
                    json_resp(200, &json!({ "ok": true, "defaultEngine": lib.default_engine }))
                }
                (Method::Get, "/api/browser/library") => {
                    let lib = browser_engines::load_library();
                    json_resp(200, &json!({ "ok": true, "defaultEngine": lib.default_engine, "bookmarks": lib.bookmarks, "history": lib.history }))
                }
                (Method::Post, "/api/browser/bookmarks") => {
                    let body = read_body_json(&mut req);
                    let url = body.get("url").and_then(|x| x.as_str()).unwrap_or("");
                    let title = body.get("title").and_then(|x| x.as_str()).unwrap_or("");
                    let (saved, lib) = browser_engines::toggle_bookmark(url, title);
                    json_resp(200, &json!({ "ok": true, "saved": saved, "bookmarks": lib.bookmarks }))
                }
                (Method::Post, "/api/browser/bookmarks/remove") => {
                    let body = read_body_json(&mut req);
                    let url = body.get("url").and_then(|x| x.as_str()).unwrap_or("");
                    let lib = browser_engines::remove_bookmark(url);
                    json_resp(200, &json!({ "ok": true, "bookmarks": lib.bookmarks }))
                }
                (Method::Post, "/api/browser/history") => {
                    let body = read_body_json(&mut req);
                    let url = body.get("url").and_then(|x| x.as_str()).unwrap_or("");
                    let title = body.get("title").and_then(|x| x.as_str()).unwrap_or("");
                    let prof = body.get("profile").and_then(|x| x.as_str()).unwrap_or("human");
                    browser_engines::record_history(url, title, prof);
                    json_resp(200, &json!({ "ok": true }))
                }
                (Method::Post, "/api/browser/history/clear") => {
                    let _ = browser_engines::clear_history();
                    json_resp(200, &json!({ "ok": true }))
                }
                (Method::Get, "/aither-page/downloads") => {
                    html_resp(browser_parity::render_downloads_page(port))
                }
                (Method::Get, "/aither-page/extensions") => {
                    html_resp(browser_extensions::render_extensions_page(port))
                }
                (Method::Get, "/aither-page/passwords") => {
                    html_resp(browser_extensions::render_passwords_page(port))
                }
                (Method::Get, "/aither-page/ui-host") => {
                    let raw_id = command_center::extract_query_param(&raw_url, "id");
                    let clean_id = ui_host::sanitize_surface_id(&raw_id).unwrap_or_default();
                    html_resp(ui_host::render_ui_host_page(port, &clean_id))
                }
                (Method::Get, p) if p.starts_with("/aither-page/") => {
                    let sec = p.trim_start_matches("/aither-page/");
                    html_resp(browser_engines::render_internal_page(sec, port))
                }
                (Method::Get, "/api/ag-ui/capabilities") => {
                    json_resp(200, &ui_host::capabilities_json())
                }
                (Method::Get, "/api/ui/surfaces") | (Method::Get, "/api/ui/surfaces/") => {
                    priv_json(200, &json!({
                        "ok": true,
                        "surfaces": ctx.ui_host.list_surfaces(),
                    }))
                }
                (Method::Post, "/api/ui/surfaces") | (Method::Post, "/api/ui/surfaces/") => {
                    let body = read_body_json(&mut req);
                    let open_tab = body
                        .get("open_tab")
                        .or_else(|| body.get("openTab"))
                        .and_then(|v| v.as_bool())
                        .unwrap_or(false);
                    match ctx.ui_host.upsert_surface(&body) {
                        Ok(surf) => {
                            let host_url = format!("http://127.0.0.1:{port}/aither-page/ui-host?id={}", surf.id);
                            let mut opened_cmd = Value::Null;
                            if open_tab {
                                opened_cmd = control_plane::handle_command_run(
                                    cp_clone,
                                    browser_clone,
                                    &json!({
                                        "id": "browser.open_ui_app",
                                        "arg": { "id": surf.id },
                                    }),
                                );
                            }
                            priv_json(200, &json!({
                                "ok": true,
                                "surface": surf,
                                "url": host_url,
                                "openedTab": open_tab,
                                "command": opened_cmd,
                            }))
                        }
                        Err(msg) => priv_json(400, &json!({ "ok": false, "error": msg })),
                    }
                }
                (Method::Post, p) if p.starts_with("/api/ui/surfaces/") && p.ends_with("/patch") => {
                    let id = p
                        .strip_prefix("/api/ui/surfaces/")
                        .and_then(|rest| rest.strip_suffix("/patch"))
                        .unwrap_or("");
                    let body = read_body_json(&mut req);
                    let ops_opt = body
                        .as_array()
                        .or_else(|| body.get("ops").and_then(|v| v.as_array()))
                        .or_else(|| body.get("patch").and_then(|v| v.as_array()))
                        .or_else(|| body.get("delta").and_then(|v| v.as_array()));
                    match ops_opt {
                        Some(ops) => match ctx.ui_host.patch_surface(id, ops) {
                            Ok(surf) => priv_json(200, &json!({
                                "ok": true,
                                "surface": surf,
                                "delta": ops,
                            })),
                            Err((code, msg)) => priv_json(code, &json!({ "ok": false, "error": msg })),
                        },
                        None => priv_json(400, &json!({
                            "ok": false,
                            "error": "patch body must be a JSON array or object containing ops/patch/delta array",
                        })),
                    }
                }
                (Method::Get, p) if p.starts_with("/api/ui/surfaces/") => {
                    let id = p.trim_start_matches("/api/ui/surfaces/").trim_matches('/');
                    match ctx.ui_host.get_surface(id) {
                        Some(surf) => priv_json(200, &json!({ "ok": true, "surface": surf })),
                        None => priv_json(404, &json!({ "ok": false, "error": "surface_not_found" })),
                    }
                }
                (Method::Post, "/api/ag-ui/action") => {
                    let body = read_body_json(&mut req);
                    match ctx.ui_host.record_action(&body) {
                        Ok(action) => {
                            cp_clone.push_event("ag_ui_action", action.clone());
                            priv_json(200, &json!({ "ok": true, "action": action }))
                        }
                        Err(msg) => priv_json(400, &json!({ "ok": false, "error": msg })),
                    }
                }
                (Method::Get, "/api/ag-ui/actions") => {
                    let sid = command_center::extract_query_param(&raw_url, "surface_id");
                    let sid_opt = if sid.is_empty() { None } else { Some(sid.as_str()) };
                    let since = command_center::extract_query_param(&raw_url, "since")
                        .parse::<u64>()
                        .unwrap_or(0);
                    priv_json(200, &json!({
                        "ok": true,
                        "actions": ctx.ui_host.list_actions(sid_opt, since),
                    }))
                }
                (Method::Get, "/api/awconnect/status") | (Method::Get, "/api/awcopilot/status") => {
                    let mut st = browser_extensions::awconnect_status();
                    let relay = control_plane::chrome_status(&cp_clone);
                    if let Some(obj) = st.as_object_mut() {
                        obj.insert("chromeRelay".to_string(), relay);
                    }
                    json_resp(200, &st)
                }
                (Method::Get, "/api/awconnect/local-session") => {
                    let expected_origin = format!("http://127.0.0.1:{port}");
                    let origin_ok = match req_origin.as_deref() {
                        Some(orig) => orig.trim() == expected_origin,
                        None => true,
                    };
                    if !origin_ok {
                        json_resp_private(
                            403,
                            &json!({ "ok": false, "error": "sidecar_origin_forbidden" }),
                            None,
                        )
                    } else {
                        let supplied_cap = req
                            .headers()
                            .iter()
                            .find(|h| {
                                h.field
                                    .as_str()
                                    .as_str()
                                    .eq_ignore_ascii_case("X-Aither-Sidecar-Cap")
                            })
                            .map(|h| h.value.as_str().trim())
                            .unwrap_or("");
                        let exact_origin = req_origin
                            .as_deref()
                            .map(str::trim)
                            .filter(|o| *o == expected_origin);
                        if supplied_cap.is_empty()
                            || !ct_eq_bytes(supplied_cap.as_bytes(), ctx.sidecar_cap.as_bytes())
                        {
                            json_resp_private(
                                403,
                                &json!({ "ok": false, "error": "sidecar_capability_required" }),
                                exact_origin,
                            )
                        } else {
                            match read_awconnect_local_session_in(&aither_home().join("auth.json")) {
                                Some(record) => json_resp_private(
                                    200,
                                    &json!({ "ok": true, "record": record }),
                                    exact_origin,
                                ),
                                None => json_resp_private(
                                    200,
                                    &json!({ "ok": false, "error": "no_local_session", "record": null }),
                                    exact_origin,
                                ),
                            }
                        }
                    }
                }
                (Method::Get, "/api/debug/webview-metrics") => {
                    let metrics = webview_metrics_clone
                        .lock()
                        .map(|m| m.clone())
                        .unwrap_or_default();
                    priv_json(200, &json!({ "ok": true, "metrics": metrics }))
                }
                (Method::Post, "/api/debug/webview-metrics") => {
                    let body = read_body_json(&mut req);
                    let role = body
                        .get("role")
                        .and_then(|x| x.as_str())
                        .map(|s| s.trim())
                        .filter(|s| !s.is_empty() && s.len() <= 64 && !s.chars().any(|c| c.is_control()))
                        .unwrap_or("unknown")
                        .to_string();
                    let entry = json!({
                        "role": role,
                        "innerWidth": body.get("innerWidth").cloned().unwrap_or(Value::Null),
                        "innerHeight": body.get("innerHeight").cloned().unwrap_or(Value::Null),
                        "devicePixelRatio": body.get("devicePixelRatio").cloned().unwrap_or(Value::Null),
                        "ts": now_unix(),
                    });
                    if let Ok(mut map) = webview_metrics_clone.lock() {
                        if map.len() < 64 || map.contains_key(&role) {
                            map.insert(role.clone(), entry.clone());
                        }
                    }
                    priv_json(200, &json!({ "ok": true, "role": role, "metric": entry }))
                }
                (Method::Post, "/terminal/open") => {
                    let body = read_body_json(&mut req);
                    let title = body
                        .get("title")
                        .and_then(|x| x.as_str())
                        .map(|s| s.trim())
                        .filter(|s| !s.is_empty() && s.len() <= 80 && !s.chars().any(|c| c.is_control()));
                    win32_ops::open_terminal(false, title);
                    priv_json(200, &json!({ "ok": true, "opened": true }))
                }
                (Method::Get, "/browser-chrome") => html_resp(browser_parity::AITHER_BROWSER_CHROME_V2_HTML),
                (Method::Get, "/browser-menu") => html_resp(browser_parity::AITHER_BROWSER_MENU_HTML),
                (Method::Get, "/browser-terminal") => html_resp(browser_parity::AITHER_BROWSER_TERMINAL_HTML),
                (Method::Get, "/browser-rail") => html_resp(browser_parity::AITHER_BROWSER_RAIL_HTML),
                (Method::Get, p) if p == "/api/openaw-frame" || p.starts_with("/api/openaw-frame/") => {
                    // Strict host-pinned iframe proxy for awcopilot -> Messenger -> openAW (strips ONLY X-Frame-Options / frame-ancestors).
                    let sub_raw = req.url().strip_prefix("/api/openaw-frame").unwrap_or("");
                    let sub = if sub_raw.is_empty() { "/" } else { sub_raw };
                    if sub.contains("..") || sub.contains('\\') || sub.chars().any(|c| c.is_control()) {
                        Response::from_string("Forbidden").with_status_code(StatusCode(403))
                    } else {
                        let target_url = if sub.starts_with('/') {
                            format!("https://www.openaw.org{sub}")
                        } else {
                            format!("https://www.openaw.org/{sub}")
                        };
                        let agent = ureq::AgentBuilder::new()
                            .timeout(Duration::from_secs(12))
                            .redirects(3)
                            .build();
                        let mut builder = agent
                            .get(&target_url)
                            .set("User-Agent", "AitherOS-Desktop/0.8 (awcopilot)")
                            .set("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8");
                        if let Ok(raw) = fs::read_to_string(aither_home().join("auth.json")) {
                            if let Ok(av) = serde_json::from_str::<Value>(&raw) {
                                if let Some(tok) = av
                                    .get("access_token")
                                    .or_else(|| av.get("token"))
                                    .and_then(|x| x.as_str())
                                    .filter(|s| !s.is_empty() && !s.chars().any(|c| c.is_control()))
                                {
                                    builder = builder.set("Authorization", &format!("Bearer {tok}"));
                                }
                            }
                        }
                        match builder.call() {
                            Ok(r) => {
                                let final_url = r.get_url().to_string();
                                let allowed_host = final_url.starts_with("https://www.openaw.org/")
                                    || final_url == "https://www.openaw.org"
                                    || final_url.starts_with("https://openaw.org/")
                                    || final_url == "https://openaw.org";
                                if !allowed_host {
                                    Response::from_string("Blocked cross-origin redirect")
                                        .with_status_code(StatusCode(502))
                                } else {
                                    let status = r.status();
                                    let ct = r
                                        .header("Content-Type")
                                        .unwrap_or("text/html; charset=utf-8")
                                        .to_string();
                                    let mut bytes = Vec::new();
                                    let _ = std::io::Read::take(r.into_reader(), 4 * 1024 * 1024)
                                        .read_to_end(&mut bytes);
                                    if ct.to_ascii_lowercase().contains("text/html") {
                                        if let Ok(mut html) = String::from_utf8(bytes.clone()) {
                                            let base_tag = "<base href=\"https://www.openaw.org/\">";
                                            if !html.to_ascii_lowercase().contains("<base ") {
                                                if let Some(idx) = html.to_ascii_lowercase().find("<head>") {
                                                    html.insert_str(idx + 6, base_tag);
                                                } else if let Some(idx) = html.to_ascii_lowercase().find("<head ") {
                                                    if let Some(end) = html[idx..].find('>') {
                                                        html.insert_str(idx + end + 1, base_tag);
                                                    }
                                                } else {
                                                    html.insert_str(0, base_tag);
                                                }
                                            }
                                            bytes = html.into_bytes();
                                        }
                                    }
                                    let mut out = Response::from_data(bytes)
                                        .with_status_code(StatusCode(status))
                                        .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap());
                                    if let Ok(h) = Header::from_bytes("Content-Type", ct.as_bytes()) {
                                        out = out.with_header(h);
                                    }
                                    out
                                }
                            }
                            Err(ureq::Error::Status(code, r)) => {
                                let ct = r.header("Content-Type").unwrap_or("text/html; charset=utf-8").to_string();
                                let mut bytes = Vec::new();
                                let _ = std::io::Read::take(r.into_reader(), 1024 * 1024)
                                    .read_to_end(&mut bytes);
                                let mut out = Response::from_data(bytes)
                                    .with_status_code(StatusCode(code))
                                    .with_header(Header::from_bytes("Cache-Control", "no-store").unwrap());
                                if let Ok(h) = Header::from_bytes("Content-Type", ct.as_bytes()) {
                                    out = out.with_header(h);
                                }
                                out
                            }
                            Err(e) => html_resp(&format!(
                                "<!doctype html><html><body style='background:#07080B;color:#cbd5e1;font:13px/1.5 Inter,sans-serif;padding:24px'><h3>openAW unreachable</h3><p>{}</p></body></html>",
                                e.to_string().replace('<', "&lt;")
                            )),
                        }
                    }
                }
                (Method::Get, "/quick-radial") => html_resp(AITHER_QUICK_RADIAL_HTML),
                (Method::Get, "/drawer-tab") => html_resp(AITHER_DRAWER_TAB_HTML),
                (Method::Get, "/fairy") => html_resp(avatar_stage::AITHER_FAIRY_ORB_HTML),
                (Method::Get, "/avatar") => html_resp(avatar_stage::AITHER_AVATAR_STAGE_V2_HTML),
                (Method::Get, p) if p == "/awconnect-ext" || p.starts_with("/awconnect-ext/") => {
                    let ext_root = aither_home().join("awconnect").join("current");
                    if ext_root.is_dir() {
                        let rel = p.trim_start_matches("/awconnect-ext").trim_start_matches('/');
                        let rel = if rel.is_empty() { "sidepanel.html" } else { rel };
                        if let Some(target_canon) = resolve_safe_static_file(&ext_root, rel) {
                            serve_file(&target_canon)
                        } else if rel.contains("..")
                            || rel.contains('\\')
                            || rel.contains('\0')
                            || rel.to_ascii_lowercase().contains("%2e")
                        {
                            Response::from_string("Forbidden").with_status_code(StatusCode(403))
                        } else {
                            Response::from_string("Not Found").with_status_code(StatusCode(404))
                        }
                    } else {
                        Response::from_string("awconnect extension directory not found")
                            .with_status_code(StatusCode(404))
                    }
                }
                (Method::Get, p) if p == "/desk-vrm" || p.starts_with("/desk-vrm/") => {
                    if let Some(dist_root) = resolve_desk_dist_dir() {
                        let rel = p.trim_start_matches("/desk-vrm").trim_start_matches('/');
                        let rel = if rel.is_empty() { "index.html" } else { rel };
                        if let Some(target_canon) = resolve_safe_static_file(&dist_root, rel) {
                            serve_file(&target_canon)
                        } else if rel.contains("..") || rel.contains('\\') || rel.contains('\0') {
                            Response::from_string("Forbidden").with_status_code(StatusCode(403))
                        } else {
                            Response::from_string("Not Found").with_status_code(StatusCode(404))
                        }
                    } else {
                        Response::from_string("Desk VRM dist not found").with_status_code(StatusCode(404))
                    }
                }
                (Method::Get, "/") | (Method::Get, "/topbar") => {
                    serve_file(&resolve_html(&ui_clone, "encasing-shell-topbar.html"))
                }
                (Method::Get, "/left") => serve_file(&resolve_html(&ui_clone, "encasing-shell-left.html")),
                (Method::Get, "/right") => serve_file(&resolve_html(&ui_clone, "encasing-shell-right.html")),
                (Method::Get, "/radial") => serve_file(&resolve_html(&ui_clone, "radial-constellation.html")),
                (Method::Get, "/workspace-menu") => {
                    serve_file(&resolve_html(&ui_clone, "encasing-shell-workspace-menu.html"))
                }
                (Method::Get, "/calendar") => {
                    serve_file(&resolve_html(&ui_clone, "encasing-shell-calendar.html"))
                }
                (Method::Get, "/mission-control") => {
                    serve_file(&resolve_html(&ui_clone, "encasing-shell-mission-control.html"))
                }
                (Method::Get, "/launcher") => serve_file(&resolve_html(&ui_clone, "encasing-shell-launcher.html")),
                (Method::Get, "/mesh") => serve_file(&resolve_html(&ui_clone, "encasing-shell-mesh.html")),
                (Method::Get, "/bubble") => serve_file(&resolve_html(&ui_clone, "encasing-shell-bubble.html")),
                (Method::Get, "/hotbar") => serve_file(&resolve_html(&ui_clone, "encasing-shell-hotbar.html")),
                (Method::Get, "/winstrip") => serve_file(&resolve_html(&ui_clone, "encasing-shell-winstrip.html")),
                (Method::Get, "/osd") => serve_file(&resolve_html(&ui_clone, "encasing-shell-osd.html")),
                (Method::Get, "/beadspace") => serve_file(&resolve_html(&ui_clone, "aither-beadspace.html")),
                (Method::Get, "/dictate") => serve_file(&resolve_html(&ui_clone, "encasing-shell-dictate.html")),
                (Method::Get, "/expedition") => serve_file(&resolve_html(&ui_clone, "encasing-shell-expedition.html")),
                (Method::Get, "/stratagem") => serve_file(&resolve_html(&ui_clone, "encasing-shell-stratagem.html")),
                (Method::Get, "/gargbot") => serve_file(&resolve_html(&ui_clone, "gargbot-shell.html")),
                (Method::Get, p) => {
                    let clean = p.trim_start_matches('/');
                    if let Some(safe) = resolve_safe_static_file(&ui_clone, clean) {
                        serve_file(&safe)
                    } else if clean.contains("..")
                        || clean.contains('\\')
                        || clean.contains('\0')
                        || clean.to_ascii_lowercase().contains("%2e")
                        || clean.to_ascii_lowercase().contains("%5c")
                        || clean.to_ascii_lowercase().contains("%00")
                    {
                        Response::from_string("Forbidden").with_status_code(StatusCode(403))
                    } else {
                        Response::from_string("Not Found").with_status_code(StatusCode(404))
                    }
                }
                _ => json_resp(404, &json!({ "ok": false, "error": "not_found", "path": path_only })),
            };

    let _ = req.respond(resp);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn awdesk_daemon_serves_wave2_parity_schemas() {
        let ui = PathBuf::from("/var/mnt/d/aitheros-ui/desktop/windows");
        let handle = start_awdesk_daemon(ui, Some(0)).expect("daemon starts");
        let base = format!("http://127.0.0.1:{}", handle.port);

        let health: Value = ureq::get(&format!("{base}/health")).call().unwrap().into_json().unwrap();
        assert_eq!(health["ok"], true);
        assert_eq!(health["runtime"], "rust-wry");
        assert_eq!(health["version"], env!("CARGO_PKG_VERSION"));

        let power: Value = ureq::get(&format!("{base}/api/power")).call().unwrap().into_json().unwrap();
        assert_eq!(power["ok"], true);
        assert!(power["wolHosts"].is_array());

        let apps: Value = ureq::get(&format!("{base}/api/installed-apps")).call().unwrap().into_json().unwrap();
        assert!(apps.is_array());

        let hb: Value = ureq::get(&format!("{base}/api/hotbar/manifest")).call().unwrap().into_json().unwrap();
        assert!(hb["apps"].is_array());

        let chrome = ureq::get(&format!("{base}/browser-chrome")).call().unwrap().into_string().unwrap();
        assert!(chrome.contains("AitherBrowser"));
        assert!(chrome.contains("newAgentTab"));
        assert!(chrome.contains("newPrivateTab"));
        assert!(chrome.contains("toggle-split"));

        let radial = ureq::get(&format!("{base}/quick-radial")).call().unwrap().into_string().unwrap();
        assert!(radial.contains("FAIRY & AVATAR"));

        let dtab = ureq::get(&format!("{base}/drawer-tab?side=right")).call().unwrap().into_string().unwrap();
        assert!(dtab.contains("drawer:drag-start"));
        assert!(dtab.contains("drawer:toggle"));
        assert!(dtab.contains("COPILOT"));
        assert!(!dtab.contains("innerHTML"));
        assert!(!dtab.contains("document.write"));

        let layout_res: Value = ureq::get(&format!("{base}/api/browser/layout")).call().unwrap().into_json().unwrap();
        assert!(layout_res["rail_width"].as_u64().unwrap_or(0) >= 180);

        let stages_res: Value = ureq::get(&format!("{base}/api/browser/stages")).call().unwrap().into_json().unwrap();
        assert_eq!(stages_res["ok"], true);
        assert!(stages_res["list"].is_array());

        let sugg_res: Value = ureq::get(&format!("{base}/api/browser/suggest?q=aither")).call().unwrap().into_json().unwrap();
        assert_eq!(sugg_res["ok"], true);
        assert!(!sugg_res["items"].as_array().unwrap().is_empty());

        let avatar = ureq::get(&format!("{base}/avatar")).call().unwrap().into_string().unwrap();
        assert!(avatar.contains("radial:open"));
        assert!(avatar.contains("/api/avatar/list"));

        let btabs: Value = ureq::get(&format!("{base}/api/browser/tabs")).call().unwrap().into_json().unwrap();
        assert_eq!(btabs["ok"], true);
        assert_eq!(btabs["dualProfileIsolation"], true);

        let legacy_tabs: Value = ureq::get(&format!("{base}/browser/tabs")).call().unwrap().into_json().unwrap();
        assert_eq!(legacy_tabs["ok"], true);

        let chuzz: Value = ureq::get(&format!("{base}/chuzz/status")).call().unwrap().into_json().unwrap();
        assert_eq!(chuzz["ok"], true);
        assert_eq!(chuzz["engine"], "chuzz");

        let obs: Value = ureq::get(&format!("{base}/obscura/status")).call().unwrap().into_json().unwrap();
        assert_eq!(obs["ok"], true);

        let engs: Value = ureq::get(&format!("{base}/api/browser/engines")).call().unwrap().into_json().unwrap();
        assert_eq!(engs["ok"], true);
        assert_eq!(engs["webview2"]["dualProfileIsolation"], true);

        let legacy_engs: Value = ureq::get(&format!("{base}/browser/engines")).call().unwrap().into_json().unwrap();
        assert_eq!(legacy_engs["ok"], true);

        let lib: Value = ureq::get(&format!("{base}/api/browser/library")).call().unwrap().into_json().unwrap();
        assert_eq!(lib["ok"], true);
        assert!(lib["bookmarks"].is_array());

        let page = ureq::get(&format!("{base}/aither-page/engines")).call().unwrap().into_string().unwrap();
        assert!(page.contains("Chuzz"));
        assert!(page.contains("Obscura"));

        // v0.7.0 Control Plane, MCP, SSE, Browser Parity, Command Center & Avatar/Capture routes
        let cmds: Value = ureq::get(&format!("{base}/commands")).call().unwrap().into_json().unwrap();
        assert_eq!(cmds["ok"], true);
        assert!(cmds["commands"].is_array());

        let run_cmd: Value = ureq::post(&format!("{base}/commands/run"))
            .send_json(json!({ "id": "radial.open" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(run_cmd["ok"], true);
        assert_eq!(run_cmd["queued"], true);
        assert!(!handle.control_plane.drain_cmds().is_empty());

        let os_st: Value = ureq::get(&format!("{base}/os/state")).call().unwrap().into_json().unwrap();
        assert_eq!(os_st["ok"], true);

        let mcp: Value = ureq::post(&format!("{base}/mcp"))
            .send_json(json!({ "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {} }))
            .unwrap()
            .into_json()
            .unwrap();
        assert!(mcp["result"]["tools"].is_array());

        let sse = ureq::get(&format!("{base}/events?oneshot=1")).call().unwrap().into_string().unwrap();
        assert!(sse.contains("event: ready"));

        let needs_you: Value = ureq::get(&format!("{base}/needs-you")).call().unwrap().into_json().unwrap();
        assert_eq!(needs_you["ok"], true);

        let orb: Value = ureq::get(&format!("{base}/orb/context")).call().unwrap().into_json().unwrap();
        assert_eq!(orb["ok"], true);

        let ch_st: Value = ureq::get(&format!("{base}/chrome/status")).call().unwrap().into_json().unwrap();
        assert_eq!(ch_st["ok"], true);

        let adb: Value = ureq::get(&format!("{base}/api/browser/adblock")).call().unwrap().into_json().unwrap();
        assert_eq!(adb["ok"], true);

        let dl: Value = ureq::get(&format!("{base}/api/browser/downloads")).call().unwrap().into_json().unwrap();
        assert_eq!(dl["ok"], true);

        let dl_page = ureq::get(&format!("{base}/aither-page/downloads")).call().unwrap().into_string().unwrap();
        assert!(dl_page.contains("Downloads"));

        let pc_post: Value = ureq::post(&format!("{base}/api/browser/page-context"))
            .send_json(json!({ "url": "https://example.com", "title": "Example", "selection": "hi", "text_excerpt": "hello world" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(pc_post["ok"], true);
        let pc_get: Value = ureq::get(&format!("{base}/api/browser/page-context")).call().unwrap().into_json().unwrap();
        assert_eq!(pc_get["title"], "Example");

        let def_b: Value = ureq::get(&format!("{base}/api/browser/default")).call().unwrap().into_json().unwrap();
        assert_eq!(def_b["ok"], true);

        // /api/browser/open rejects unsafe URL schemes and normalizes profile
        let bad_open: Value = ureq::post(&format!("{base}/api/browser/open"))
            .send_json(json!({ "url": "javascript:alert(1)" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(bad_open["ok"], false);
        assert_eq!(bad_open["error"], "invalid_url");

        let bad_file: Value = ureq::post(&format!("{base}/browser/open"))
            .send_json(json!({ "url": "file:///etc/passwd" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(bad_file["ok"], false);
        assert_eq!(bad_file["error"], "invalid_url");

        let good_open: Value = ureq::post(&format!("{base}/api/browser/open"))
            .send_json(json!({ "url": "aither://downloads", "profile": "evil-profile" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(good_open["ok"], true);
        assert_eq!(good_open["profile"], "human");

        let cc_html = ureq::get(&format!("{base}/command-center")).call().unwrap().into_string().unwrap();
        assert!(cc_html.contains("command-center:run"));

        let search_res: Value = ureq::get(&format!("{base}/api/search?q=go%20github.com")).call().unwrap().into_json().unwrap();
        assert_eq!(search_res["ok"], true);
        assert!(search_res["results"].is_array());

        let av_list: Value = ureq::get(&format!("{base}/api/avatar/list")).call().unwrap().into_json().unwrap();
        assert_eq!(av_list["ok"], true);

        // Path traversal on /api/avatar/model must be rejected with 404
        let trav = ureq::get(&format!("{base}/api/avatar/model?id=..%2Fetc%2Fpasswd")).call();
        assert!(trav.is_err());

        let voice: Value = ureq::get(&format!("{base}/api/voice/status")).call().unwrap().into_json().unwrap();
        assert!(voice.get("endpoint").is_some());

        let cap_html = ureq::get(&format!("{base}/capture-studio")).call().unwrap().into_string().unwrap();
        assert!(cap_html.contains("/api/capture/save"));

        // v0.8.0 Extensions, Vault, Sync, Workspace Tools, Recorder, Voice Router, Avatar State & OOBE
        let ext_list: Value = ureq::get(&format!("{base}/api/browser/extensions")).call().unwrap().into_json().unwrap();
        assert_eq!(ext_list["ok"], true);
        assert!(ext_list["extensions"].is_array());

        let ext_page = ureq::get(&format!("{base}/aither-page/extensions")).call().unwrap().into_string().unwrap();
        assert!(ext_page.contains("/api/browser/extensions"));

        let pw_list: Value = ureq::get(&format!("{base}/api/browser/passwords")).call().unwrap().into_json().unwrap();
        assert_eq!(pw_list["ok"], true);
        assert!(pw_list["credentials"].is_array());

        let pw_page = ureq::get(&format!("{base}/aither-page/passwords")).call().unwrap().into_string().unwrap();
        assert!(pw_page.contains("/api/browser/passwords"));

        let sync_exp: Value = ureq::get(&format!("{base}/api/browser/sync")).call().unwrap().into_json().unwrap();
        assert_eq!(sync_exp["ok"], true);
        assert_eq!(sync_exp["vault_excluded"], true);

        let bad_chrome: Value = ureq::post(&format!("{base}/api/browser/launch-chromium-ext"))
            .send_json(json!({ "url": "javascript:alert(1)" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(bad_chrome["ok"], false);

        let clip_list: Value = ureq::get(&format!("{base}/api/clipboard")).call().unwrap().into_json().unwrap();
        assert_eq!(clip_list["ok"], true);
        assert!(clip_list["entries"].is_array());

        let pins_list: Value = ureq::get(&format!("{base}/api/pins")).call().unwrap().into_json().unwrap();
        assert_eq!(pins_list["ok"], true);
        assert!(pins_list["pins"].is_array());

        let boards_list: Value = ureq::get(&format!("{base}/api/boards")).call().unwrap().into_json().unwrap();
        assert_eq!(boards_list["ok"], true);
        assert!(boards_list["boards"].is_array());

        let pins_html = ureq::get(&format!("{base}/pins-board")).call().unwrap().into_string().unwrap();
        assert!(pins_html.contains("/api/pins"));

        let rec_st: Value = ureq::get(&format!("{base}/api/recording")).call().unwrap().into_json().unwrap();
        assert_eq!(rec_st["ok"], true);
        assert_eq!(rec_st["recording"], false);

        let rec_stop: Value = ureq::post(&format!("{base}/api/recording/stop"))
            .send_json(json!({}))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(rec_stop["ok"], false);

        let voice_cmd: Value = ureq::post(&format!("{base}/api/voice/command"))
            .send_json(json!({ "transcript": "zen mode" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(voice_cmd["ok"], true);
        assert_eq!(voice_cmd["matched"], true);
        assert_eq!(voice_cmd["cmd"], "shell.zen");

        // Speak triggers SSE "voice" event for live 3D avatar lip-sync
        let _speak_res: Value = ureq::post(&format!("{base}/api/voice/speak"))
            .send_json(json!({ "text": "Aither online" }))
            .unwrap()
            .into_json()
            .unwrap();
        let sse_voice = ureq::get(&format!("{base}/events?oneshot=1")).call().unwrap().into_string().unwrap();
        assert!(sse_voice.contains("event: voice"), "expected SSE voice event");

        let av_state: Value = ureq::get(&format!("{base}/api/avatar/state")).call().unwrap().into_json().unwrap();
        assert_eq!(av_state["ok"], true);
        assert!(av_state["avatars"].is_array());

        let oobe_st: Value = ureq::get(&format!("{base}/api/oobe")).call().unwrap().into_json().unwrap();
        assert_eq!(oobe_st["ok"], true);

        let oobe_html = ureq::get(&format!("{base}/oobe")).call().unwrap().into_string().unwrap();
        assert!(oobe_html.contains("/api/oobe"));
    }

    #[test]
    fn sensitive_local_routes_reject_cross_origin_and_never_emit_wildcard_cors() {
        assert!(is_loopback_origin("http://127.0.0.1"));
        assert!(is_loopback_origin("http://127.0.0.1:47931"));
        assert!(is_loopback_origin("http://localhost"));
        assert!(is_loopback_origin("http://localhost:47931"));
        assert!(is_loopback_origin("http://[::1]"));
        assert!(is_loopback_origin("http://[::1]:47931"));
        assert!(!is_loopback_origin("null"));
        assert!(!is_loopback_origin("https://evil.example"));
        assert!(!is_loopback_origin("http://127.0.0.1.evil.example"));
        assert!(!is_loopback_origin("http://localhost.evil.example"));
        assert!(!is_loopback_origin("http://127.0.0.1@evil.example"));
        assert!(!is_loopback_origin("http://127.0.0.1:0"));
        assert!(!is_loopback_origin("http://127.0.0.1:47931/path"));

        let ui = PathBuf::from("/var/mnt/d/aitheros-ui/desktop/windows");
        let handle = start_awdesk_daemon(ui, Some(0)).expect("daemon starts");
        let base = format!("http://127.0.0.1:{}", handle.port);

        // 1. Untrusted origins rejected with 403 and NO Access-Control-Allow-Origin
        for (method, path, origin) in [
            ("GET", "/api/browser/passwords", "https://evil.example"),
            ("GET", "/api/browser/passwords", "http://127.0.0.1.evil.example"),
            ("POST", "/api/browser/passwords/reveal", "https://evil.example"),
            ("POST", "/api/browser/passwords/reveal", "http://127.0.0.1.evil.example"),
            ("GET", "/api/clipboard", "https://evil.example"),
            ("GET", "/api/clipboard", "null"),
            ("OPTIONS", "/api/browser/passwords/reveal", "https://evil.example"),
            ("POST", "/api/voice/command", "https://evil.example"),
        ] {
            let req = match method {
                "POST" => ureq::post(&format!("{base}{path}")).set("Origin", origin),
                "OPTIONS" => ureq::request("OPTIONS", &format!("{base}{path}")).set("Origin", origin),
                _ => ureq::get(&format!("{base}{path}")).set("Origin", origin),
            };
            let res = if method == "POST" {
                req.send_json(json!({ "id": "test", "transcript": "zen mode" }))
            } else {
                req.call()
            };
            match res {
                Err(ureq::Error::Status(code, resp)) => {
                    assert_eq!(code, 403, "expected 403 for {method} {path} Origin={origin}");
                    assert!(
                        resp.header("Access-Control-Allow-Origin").is_none(),
                        "must not emit ACAO on rejected {method} {path}"
                    );
                    let body: Value = resp.into_json().unwrap();
                    assert_eq!(body["error"], "cross_origin_forbidden");
                }
                other => panic!("expected 403 for {method} {path} Origin={origin}, got {other:?}"),
            }
        }

        // 2. Absent Origin succeeds (200) and NEVER emits Access-Control-Allow-Origin: *
        let no_orig = ureq::get(&format!("{base}/api/browser/passwords")).call().unwrap();
        assert_eq!(no_orig.status(), 200);
        assert!(no_orig.header("Access-Control-Allow-Origin").is_none());

        // 3. Valid loopback Origin succeeds and reflects only exact loopback Origin with Vary: Origin
        let good_orig = format!("http://127.0.0.1:{}", handle.port);
        let ok_resp = ureq::get(&format!("{base}/api/browser/passwords"))
            .set("Origin", &good_orig)
            .call()
            .unwrap();
        assert_eq!(ok_resp.status(), 200);
        assert_eq!(ok_resp.header("Access-Control-Allow-Origin"), Some(good_orig.as_str()));
        assert_eq!(ok_resp.header("Vary"), Some("Origin"));

        let opt_ok = ureq::request("OPTIONS", &format!("{base}/api/clipboard"))
            .set("Origin", "http://localhost:47931")
            .call()
            .unwrap();
        assert_eq!(opt_ok.status(), 204);
        assert_eq!(opt_ok.header("Access-Control-Allow-Origin"), Some("http://localhost:47931"));
        assert_eq!(opt_ok.header("Vary"), Some("Origin"));

        // 4. Expanded R5 sensitive routes reject untrusted Origins with 403
        for (method, path) in [
            ("GET", "/api/voice/status"),
            ("POST", "/api/voice/speak"),
            ("POST", "/api/capture/save"),
            ("GET", "/chrome/status"),
            ("GET", "/obscura/status"),
            ("POST", "/terminal/open"),
            ("POST", "/commands/run"),
            ("POST", "/cmd"),
            ("POST", "/os/control"),
            ("POST", "/mcp"),
            ("POST", "/api/mc/exec"),
        ] {
            let req = if method == "POST" {
                ureq::post(&format!("{base}{path}")).set("Origin", "https://evil.example")
            } else {
                ureq::get(&format!("{base}{path}")).set("Origin", "https://evil.example")
            };
            let res = if method == "POST" {
                req.send_json(json!({ "cmd": "gpu" }))
            } else {
                req.call()
            };
            match res {
                Err(ureq::Error::Status(code, resp)) => {
                    assert_eq!(code, 403, "expected 403 on {method} {path}");
                    assert!(resp.header("Access-Control-Allow-Origin").is_none());
                }
                other => panic!("expected 403 for {method} {path}, got {other:?}"),
            }
        }
    }

    #[test]
    fn daemon_r4_r5_telemetry_routes_expeditions_and_static_traversal_guard() {
        // Isolated disk persistence roundtrip (never races with parallel tests on ~/.aither/)
        let tmp_state_path = std::env::temp_dir().join(format!(
            "awdesk-shell-state-test-{}-{}.json",
            std::process::id(),
            now_unix()
        ));
        let mut custom_st = ShellState::default();
        custom_st.avatar_mode = "swarm".to_string();
        custom_st.avatar_docked = true;
        save_persisted_state_to(&tmp_state_path, &custom_st);
        let reloaded = load_persisted_state_from(&tmp_state_path);
        let _ = fs::remove_file(&tmp_state_path);
        assert_eq!(reloaded.avatar_mode, "swarm");
        assert!(reloaded.avatar_docked);

        let ui = PathBuf::from("/var/mnt/d/aitheros-ui/desktop/windows");
        let handle = start_awdesk_daemon(ui, Some(0)).expect("daemon starts");
        let base = format!("http://127.0.0.1:{}", handle.port);

        // State HTTP endpoint updates avatarMode + avatarDocked cleanly
        let saved: Value = ureq::post(&format!("{base}/api/shell/state"))
            .send_json(json!({ "avatarMode": "swarm", "avatarDocked": true }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(saved["avatarMode"], "swarm");
        assert_eq!(saved["avatarDocked"], true);
        let fetched: Value = ureq::get(&format!("{base}/api/shell/state")).call().unwrap().into_json().unwrap();
        assert_eq!(fetched["avatarMode"], "swarm");
        assert_eq!(fetched["avatarDocked"], true);

        // /api/mc/snapshot + /api/mc/exec fallbacks
        let snap: Value = ureq::get(&format!("{base}/api/mc/snapshot")).call().unwrap().into_json().unwrap();
        assert_eq!(snap["ok"], true);

        // /console/open summons the Decision Card bubble for awask-fanout / raise_desk_inbox
        let summon: Value = ureq::post(&format!("{base}/console/open"))
            .send_json(json!({ "pane": "inbox", "card": "d-test99" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(summon["ok"], true);
        assert_eq!(summon["opened"], "bubble");
        assert_eq!(summon["card"], "d-test99");
        let cmds = handle.control_plane.drain_cmds();
        assert!(
            cmds.iter().any(|c| c["cmd"] == "bubble.open" && c["arg"]["card"] == "d-test99"),
            "expected bubble.open command in control_plane queue, got {cmds:?}"
        );

        // POST /events + POST /speak for escalate_decision_cards.py (_desk_nudge / _desk_speak)
        let nudge: Value = ureq::post(&format!("{base}/events"))
            .send_json(json!({ "type": "animation", "animation": "GREETING" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(nudge["ok"], true);
        let speak: Value = ureq::post(&format!("{base}/speak"))
            .send_json(json!({ "text": "Test decision waiting." }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(speak["ok"], true);
        assert!(snap["decisions"].is_array());
        assert!(snap["servicesTotal"].as_u64().unwrap_or(0) >= 1);

        let gpu_exec: Value = ureq::post(&format!("{base}/api/mc/exec"))
            .send_json(json!({ "cmd": "gpu" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(gpu_exec["ok"], true);
        assert!(gpu_exec["output"].as_str().unwrap_or("").contains("VRAM:"));

        // /api/expeditions & Right Rail routes
        let exps: Value = ureq::get(&format!("{base}/api/expeditions")).call().unwrap().into_json().unwrap();
        assert_eq!(exps["ok"], true);
        assert!(exps["expeditions"].is_array());

        let mr: Value = ureq::get(&format!("{base}/api/model-route")).call().unwrap().into_json().unwrap();
        assert_eq!(mr["ok"], true);
        assert!(mr["routing_mode"].is_string());

        let quota: Value = ureq::get(&format!("{base}/api/quota")).call().unwrap().into_json().unwrap();
        assert_eq!(quota["ok"], true);
        assert!(quota["local"].is_object());

        let edge: Value = ureq::get(&format!("{base}/api/edge/status")).call().unwrap().into_json().unwrap();
        assert_eq!(edge["ok"], true);
        assert!(edge["workers"].is_array());

        let swarm: Value = ureq::get(&format!("{base}/api/swarm/telemetry")).call().unwrap().into_json().unwrap();
        assert_eq!(swarm["ok"], true);
        assert!(swarm["lanes"].is_object());

        // Static traversal guard (including percent-encoded ..)
        for bad in ["/%2e%2e/Cargo.toml", "/../../etc/passwd", "/shared/..%5cCargo.toml"] {
            match ureq::get(&format!("{base}{bad}")).call() {
                Err(ureq::Error::Status(code, _)) => assert!(code == 403 || code == 404, "bad status {code} for {bad}"),
                Ok(r) => panic!("expected traversal error for {bad}, got {}", r.status()),
                Err(_) => {}
            }
        }

        // Empty-URL default fallback for /api/browser/open must be aither://start
        let default_open: Value = ureq::post(&format!("{base}/api/browser/open"))
            .send_json(json!({}))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(default_open["ok"], true);
        assert_eq!(default_open["url"], "aither://start");

        // /api/browser/split queues toggle-split
        let split_res: Value = ureq::post(&format!("{base}/api/browser/split"))
            .send_json(json!({}))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(split_res["ok"], true);
        assert_eq!(split_res["action"], "toggle-split");

        // Disk decision cards scanner + answer roundtrip in isolated temp dir
        let dec_dir = std::env::temp_dir().join(format!("awdesk-dec-test-{}-{}", std::process::id(), now_unix()));
        let _ = fs::create_dir_all(&dec_dir);
        fs::write(
            dec_dir.join("d-open1.json"),
            r#"{"id":"d-open1","title":"Test Open Card","summary":"Needs approval","urgency":"critical","status":"open","source":{"agent":"atlas"}}"#,
        ).unwrap();
        fs::write(
            dec_dir.join("d-done1.json"),
            r#"{"id":"d-done1","title":"Answered Card","status":"answered"}"#,
        ).unwrap();
        fs::write(
            dec_dir.join("channels.json"),
            r#"{"discord":{"enabled":true}}"#,
        ).unwrap();
        let disk_cards = read_disk_decision_cards_in(&dec_dir);
        assert_eq!(disk_cards.len(), 1);
        assert_eq!(disk_cards[0]["id"], "d-open1");
        assert_eq!(disk_cards[0]["urgent"], true);
        assert_eq!(disk_cards[0]["agent"], "atlas");
        assert!(answer_disk_decision_in(&dec_dir, "d-open1", "approve"));
        assert_eq!(read_disk_decision_cards_in(&dec_dir).len(), 0);
        assert!(!answer_disk_decision_in(&dec_dir, "../evil", "approve"));
        let _ = fs::remove_dir_all(&dec_dir);

        // /awconnect-ext traversal guard
        for bad in ["/awconnect-ext/%2e%2e/auth.json", "/awconnect-ext/../../etc/passwd"] {
            match ureq::get(&format!("{base}{bad}")).call() {
                Err(ureq::Error::Status(code, _)) => assert!(code == 403 || code == 404),
                Ok(r) => panic!("expected 403/404 for {bad}, got {}", r.status()),
                Err(_) => {}
            }
        }

        // /api/debug/webview-metrics roundtrip + loopback-only Origin enforcement
        let post_m: Value = ureq::post(&format!("{base}/api/debug/webview-metrics"))
            .set("Origin", "http://127.0.0.1:47931")
            .send_json(json!({
                "role": "left",
                "innerWidth": 300,
                "innerHeight": 1408,
                "devicePixelRatio": 1.5
            }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(post_m["ok"], true);
        assert_eq!(post_m["metric"]["innerWidth"], 300);
        let get_m: Value = ureq::get(&format!("{base}/api/debug/webview-metrics"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(get_m["metrics"]["left"]["devicePixelRatio"], 1.5);
        match ureq::get(&format!("{base}/api/debug/webview-metrics"))
            .set("Origin", "https://evil.example")
            .call()
        {
            Err(ureq::Error::Status(403, _)) => {}
            other => panic!("expected 403 for cross-origin webview-metrics, got {other:?}"),
        }

        // /api/awconnect/local-session capability + exact-origin + Cache-Control hardening
        assert_eq!(handle.sidecar_cap.len(), 64);
        assert!(handle.sidecar_cap.chars().all(|c| matches!(c, '0'..='9' | 'a'..='f')));
        assert_eq!(
            handle.browser_state.lock().unwrap().sidecar_cap,
            handle.sidecar_cap
        );
        let auth_tmp = std::env::temp_dir().join(format!("awdesk-auth-test-{}.json", std::process::id()));
        fs::write(
            &auth_tmp,
            r#"{"active_profile":"api.aitherium.com::tnt_aitherium","profiles":{"api.aitherium.com::tnt_aitherium":{"access_token":"tok_test_123","tenant_slug":"aitherium","username":"wzns"}}}"#,
        ).unwrap();
        let rec = read_awconnect_local_session_in(&auth_tmp).unwrap();
        assert_eq!(rec["user_bearer"], "tok_test_123");
        assert_eq!(rec["tenant_slug"], "aitherium");
        let _ = fs::remove_file(&auth_tmp);
        // 1. Missing X-Aither-Sidecar-Cap -> 403
        match ureq::get(&format!("{base}/api/awconnect/local-session")).call() {
            Err(ureq::Error::Status(403, _)) => {}
            other => panic!("expected 403 without sidecar cap, got {other:?}"),
        }
        // 2. Wrong X-Aither-Sidecar-Cap -> 403
        match ureq::get(&format!("{base}/api/awconnect/local-session"))
            .set("X-Aither-Sidecar-Cap", "0000")
            .call()
        {
            Err(ureq::Error::Status(403, _)) => {}
            other => panic!("expected 403 with wrong sidecar cap, got {other:?}"),
        }
        // 3. Valid cap + localhost origin -> 403 (exact 127.0.0.1:{port} only)
        match ureq::get(&format!("{base}/api/awconnect/local-session"))
            .set("X-Aither-Sidecar-Cap", &handle.sidecar_cap)
            .set("Origin", "http://localhost:3000")
            .call()
        {
            Err(ureq::Error::Status(403, _)) => {}
            other => panic!("expected 403 for localhost origin on local-session, got {other:?}"),
        }
        // 4. Valid cap + non-daemon port origin -> 403
        let wrong_port_origin = format!("http://127.0.0.1:{}", if handle.port == 47931 { 47932 } else { 47931 });
        match ureq::get(&format!("{base}/api/awconnect/local-session"))
            .set("X-Aither-Sidecar-Cap", &handle.sidecar_cap)
            .set("Origin", &wrong_port_origin)
            .call()
        {
            Err(ureq::Error::Status(403, _)) => {}
            other => panic!("expected 403 for wrong-port origin on local-session, got {other:?}"),
        }
        // 5. Valid cap + no Origin -> 200 + Cache-Control: no-store
        let ok_no_orig = ureq::get(&format!("{base}/api/awconnect/local-session"))
            .set("X-Aither-Sidecar-Cap", &handle.sidecar_cap)
            .call()
            .unwrap();
        assert_eq!(ok_no_orig.status(), 200);
        assert_eq!(ok_no_orig.header("Cache-Control"), Some("no-store"));
        // 6. Valid cap + exact http://127.0.0.1:{port} Origin -> 200 + exact ACAO
        let ok_exact = ureq::get(&format!("{base}/api/awconnect/local-session"))
            .set("X-Aither-Sidecar-Cap", &handle.sidecar_cap)
            .set("Origin", &base)
            .call()
            .unwrap();
        assert_eq!(ok_exact.status(), 200);
        assert_eq!(ok_exact.header("Access-Control-Allow-Origin"), Some(base.as_str()));
        assert_eq!(ok_exact.header("Cache-Control"), Some("no-store"));

        // webview_metrics caps at 64 entries max
        for idx in 0..70 {
            let _: Value = ureq::post(&format!("{base}/api/debug/webview-metrics"))
                .send_json(json!({ "role": format!("role-{idx}"), "innerWidth": 300 }))
                .unwrap()
                .into_json()
                .unwrap();
        }
        let capped_m: Value = ureq::get(&format!("{base}/api/debug/webview-metrics"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(capped_m["metrics"].as_object().unwrap().len(), 64);

        // Radial Page 1 global switcher exposed
        assert!(AITHER_QUICK_RADIAL_HTML.contains("window.__setRadialPage"));
    }

    #[test]
    fn concurrent_health_and_browser_routes_never_stall_behind_slow_telemetry() {
        let ui = PathBuf::from("/var/mnt/d/aitheros-ui/desktop/windows");
        let handle = start_awdesk_daemon(ui, Some(0)).expect("daemon starts");
        let base = format!("http://127.0.0.1:{}", handle.port);

        // Fire slow/heavy endpoints concurrently in background threads
        let mut slow_handles = Vec::new();
        for ep in ["/api/mc/snapshot", "/api/pulse", "/api/telemetry", "/api/expeditions"] {
            let url = format!("{base}{ep}");
            slow_handles.push(thread::spawn(move || {
                let _ = ureq::get(&url).timeout(Duration::from_secs(5)).call();
            }));
        }

        // Fast-lane /health, /api/debug/webview-metrics, and browser control routes must respond immediately
        let t0 = Instant::now();
        let health: Value = ureq::get(&format!("{base}/health"))
            .timeout(Duration::from_millis(800))
            .call()
            .expect("/health must not stall behind heavy routes")
            .into_json()
            .unwrap();
        assert_eq!(health["ok"], true);
        assert!(
            t0.elapsed() < Duration::from_millis(800),
            "/health took {:?} while slow routes ran concurrently",
            t0.elapsed()
        );

        let open_r: Value = ureq::post(&format!("{base}/api/browser/open"))
            .timeout(Duration::from_millis(800))
            .send_json(json!({ "url": "aither://engines" }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(open_r["ok"], true);

        let sw_r: Value = ureq::post(&format!("{base}/api/browser/switch"))
            .timeout(Duration::from_millis(800))
            .send_json(json!({ "id": 1 }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(sw_r["ok"], true);

        let cl_r: Value = ureq::post(&format!("{base}/api/browser/close"))
            .timeout(Duration::from_millis(800))
            .send_json(json!({ "id": 1 }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(cl_r["ok"], true);

        let sp_r: Value = ureq::post(&format!("{base}/api/browser/split"))
            .timeout(Duration::from_millis(800))
            .send_json(json!({}))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(sp_r["ok"], true);

        let sc_r: Value = ureq::post(&format!("{base}/api/browser/sidecar"))
            .timeout(Duration::from_millis(800))
            .send_json(json!({}))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(sc_r["ok"], true);

        for h in slow_handles {
            let _ = h.join();
        }
    }

    #[test]
    fn health_exposes_version_and_browser_only_flag() {
        let ui = PathBuf::from("/var/mnt/d/aitheros-ui/desktop/windows");
        let handle = start_awdesk_daemon(ui, Some(0)).expect("daemon starts");
        let base = format!("http://127.0.0.1:{}", handle.port);

        let h0: Value = ureq::get(&format!("{base}/health"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(h0["ok"], true);
        assert_eq!(h0["service"], "awdesk-shell");
        assert_eq!(h0["version"], env!("CARGO_PKG_VERSION"));
        assert_eq!(h0["version"], "0.8.5");
        assert_eq!(h0["browserOnly"], false);

        handle.browser_only.store(true, Ordering::Relaxed);
        let h1: Value = ureq::get(&format!("{base}/health"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(h1["browserOnly"], true);
        assert_eq!(h1["version"], "0.8.5");
    }

    #[test]
    fn encasing_shell_surfaces_disabled_by_default_on_linux_and_enabled_on_windows() {
        // Windows/macOS always spawn encasing shell surfaces regardless of env
        assert!(should_spawn_encasing_shell_surfaces_from(false, None));
        assert!(should_spawn_encasing_shell_surfaces_from(false, Some("0")));
        assert!(should_spawn_encasing_shell_surfaces_from(false, Some("false")));

        // Linux disables Windows encasing shell surfaces by default
        assert!(!should_spawn_encasing_shell_surfaces_from(true, None));
        assert!(!should_spawn_encasing_shell_surfaces_from(true, Some("")));
        assert!(!should_spawn_encasing_shell_surfaces_from(true, Some("0")));
        assert!(!should_spawn_encasing_shell_surfaces_from(true, Some("false")));
        assert!(!should_spawn_encasing_shell_surfaces_from(true, Some("no")));

        // Explicit opt-in on Linux
        assert!(should_spawn_encasing_shell_surfaces_from(true, Some("1")));
        assert!(should_spawn_encasing_shell_surfaces_from(true, Some("true")));
        assert!(should_spawn_encasing_shell_surfaces_from(true, Some("YES")));
        assert!(should_spawn_encasing_shell_surfaces_from(true, Some("  true  ")));
    }

    #[test]
    fn resolve_html_searches_linux_surface_directories() {
        let base = std::env::temp_dir().join(format!(
            "awdesk-resolve-html-test-{}-{}",
            std::process::id(),
            now_unix()
        ));
        let ui_dir = base.join("empty-ui");
        let home = base.join("home");
        let _ = fs::create_dir_all(&ui_dir);

        // Priority order: awkit-shell/surfaces -> repo/packages/awkit-shell/surfaces -> repo/apps/desk/electron -> unpacked electron
        let d_unpacked = home.join(".local/share/awdesk/current/resources/app.asar.unpacked/electron");
        let d_repo_elec = home.join(".local/share/aitheros-ui/repo/apps/desk/electron");
        let d_repo_surf = home.join(".local/share/aitheros-ui/repo/packages/awkit-shell/surfaces");
        let d_awkit_surf = home.join(".local/share/awkit-shell/surfaces");
        fs::create_dir_all(&d_unpacked).unwrap();
        let f_unpacked = d_unpacked.join("encasing-shell-bubble.html");
        fs::write(&f_unpacked, "<html>unpacked</html>").unwrap();
        assert_eq!(
            resolve_html_with_home(&ui_dir, "encasing-shell-bubble.html", Some(&home)),
            f_unpacked
        );

        fs::create_dir_all(&d_repo_elec).unwrap();
        let f_repo_elec = d_repo_elec.join("encasing-shell-bubble.html");
        fs::write(&f_repo_elec, "<html>repo-elec</html>").unwrap();
        assert_eq!(
            resolve_html_with_home(&ui_dir, "encasing-shell-bubble.html", Some(&home)),
            f_repo_elec
        );

        fs::create_dir_all(&d_repo_surf).unwrap();
        let f_repo_surf = d_repo_surf.join("encasing-shell-bubble.html");
        fs::write(&f_repo_surf, "<html>repo-surf</html>").unwrap();
        assert_eq!(
            resolve_html_with_home(&ui_dir, "encasing-shell-bubble.html", Some(&home)),
            f_repo_surf
        );

        fs::create_dir_all(&d_awkit_surf).unwrap();
        let f_awkit_surf = d_awkit_surf.join("encasing-shell-bubble.html");
        fs::write(&f_awkit_surf, "<html>awkit-surf</html>").unwrap();
        assert_eq!(
            resolve_html_with_home(&ui_dir, "encasing-shell-bubble.html", Some(&home)),
            f_awkit_surf
        );

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn serve_file_missing_html_returns_darkglass_404_without_path_disclosure() {
        let missing_dir = std::env::temp_dir().join(format!(
            "awdesk-missing-secret-dir-{}",
            std::process::id()
        ));
        let missing_html = missing_dir.join("encasing-shell-bubble.html");
        let resp = serve_file(&missing_html);
        assert_eq!(resp.status_code(), StatusCode(404));
        let ct = resp
            .headers()
            .iter()
            .find(|h| h.field.as_str().as_str().eq_ignore_ascii_case("Content-Type"))
            .map(|h| h.value.as_str().to_string())
            .unwrap_or_default();
        assert!(ct.contains("text/html"), "unexpected Content-Type: {ct}");
        let mut body = String::new();
        resp.into_reader().read_to_string(&mut body).unwrap();
        assert!(body.contains("#07080b"), "missing DarkGlass background: {body}");
        assert!(body.contains("Surface unavailable"), "missing clean label: {body}");
        assert!(
            !body.contains("awdesk-missing-secret-dir") && !body.contains("encasing-shell-bubble.html"),
            "404 HTML must NEVER disclose local filesystem paths: {body}"
        );

        // Non-HTML missing file also returns 404 without disclosing local filesystem paths
        let missing_js = missing_dir.join("secret-asset.js");
        let resp_js = serve_file(&missing_js);
        assert_eq!(resp_js.status_code(), StatusCode(404));
        let mut js_body = String::new();
        resp_js.into_reader().read_to_string(&mut js_body).unwrap();
        assert_eq!(js_body, "Not Found");
        assert!(!js_body.contains("awdesk-missing-secret-dir"));
    }

    #[test]
    fn global_hotkey_policy_skips_linux_wayland_secondary_and_browser_only() {
        // Linux Wayland (Hyprland/Sway) must NEVER call XGrabKey even when DISPLAY=:0 (XWayland) is set
        assert!(!should_enable_global_hotkeys(true, Some("wayland-1"), Some(":0"), false, true));
        // Linux without DISPLAY must NEVER invoke global-hotkey (prevents XOpenDisplay(NULL) SIGSEGV)
        assert!(!should_enable_global_hotkeys(true, None, None, false, true));
        assert!(!should_enable_global_hotkeys(true, None, Some("  "), false, true));
        // Linux secondary instance (!owns_47931, e.g. :47941 beside Electron Desk) skips XGrabKey
        assert!(!should_enable_global_hotkeys(true, None, Some(":0"), false, false));
        // Pure Linux X11 primary (:47931, no Wayland, not browser-only) keeps hotkeys enabled
        assert!(should_enable_global_hotkeys(true, None, Some(":0"), false, true));
        // --browser-only always skips global hotkeys on BOTH Linux and Windows
        assert!(!should_enable_global_hotkeys(true, None, Some(":0"), true, true));
        assert!(!should_enable_global_hotkeys(false, None, None, true, true));
        // Windows normal desktop shell preserves global hotkeys
        assert!(should_enable_global_hotkeys(false, None, None, false, true));
        assert!(should_enable_global_hotkeys(false, None, None, false, false));
    }

    #[test]
    fn wave4_ui_host_endpoints_sse_patch_actions_and_open_ui_app_command() {
        let ui = PathBuf::from("/var/mnt/d/aitheros-ui/desktop/windows");
        let handle = start_awdesk_daemon(ui, Some(0)).expect("daemon starts");
        let base = format!("http://127.0.0.1:{}", handle.port);

        // 1. Capabilities discovery advertises A2UI v0.9, SEP-1865 MCP Apps, awkit GenUI, AG-UI v1 SSE
        let caps: Value = ureq::get(&format!("{base}/api/ag-ui/capabilities"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(caps["ok"], true);
        assert_eq!(caps["version"], "0.8.5");
        assert_eq!(caps["protocols"]["a2ui"]["version"], "0.9");
        assert_eq!(caps["protocols"]["mcpApps"]["spec"], "SEP-1865");
        assert_eq!(caps["protocols"]["mcpApps"]["allowSameOrigin"], false);
        assert_eq!(caps["protocols"]["awkit"]["supported"], true);
        assert_eq!(caps["protocols"]["agUi"]["patchStandard"], "RFC-6902");

        // 2. Register an A2UI surface with open_tab=true and verify command queued
        let created: Value = ureq::post(&format!("{base}/api/ui/surfaces"))
            .set("Origin", &base)
            .send_json(json!({
                "id": "fleet-check",
                "title": "Fleet Readiness",
                "protocol": "a2ui",
                "open_tab": true,
                "state": { "status": "warming", "nodes": ["awnix0"] },
                "payload": {
                    "messages": [
                        { "createSurface": { "surfaceId": "fleet-check", "root": "root" } },
                        { "updateComponents": { "components": [
                            { "id": "root", "component": "Column", "children": ["h1", "t1"] },
                            { "id": "h1", "component": "Text", "text": "Fleet Readiness", "usageHint": "h2" },
                            { "id": "t1", "component": "TextField", "label": "Status", "value": { "path": "/status" } }
                        ] } }
                    ]
                }
            }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(created["ok"], true);
        assert_eq!(created["openedTab"], true);
        assert_eq!(created["surface"]["id"], "fleet-check");
        assert_eq!(created["surface"]["protocol"], "a2ui");
        assert_eq!(created["surface"]["revision"], 1);
        assert_eq!(
            created["url"],
            format!("http://127.0.0.1:{}/aither-page/ui-host?id=fleet-check", handle.port)
        );
        let queued_from_create = handle.control_plane.drain_cmds();
        assert!(queued_from_create.iter().any(|c| {
            c["cmd"] == "browser.open_ui_app"
                && c["arg"]["url"] == "aither://ui-host?id=fleet-check"
        }));

        // 3. List & Get surface
        let list_r: Value = ureq::get(&format!("{base}/api/ui/surfaces"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(list_r["ok"], true);
        assert_eq!(list_r["surfaces"].as_array().unwrap().len(), 1);
        let get_r: Value = ureq::get(&format!("{base}/api/ui/surfaces/fleet-check"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(get_r["surface"]["state"]["status"], "warming");

        // 4. Patch surface state via RFC 6902 JSON Patch
        let patch_r: Value = ureq::post(&format!("{base}/api/ui/surfaces/fleet-check/patch"))
            .send_json(json!({
                "ops": [
                    { "op": "replace", "path": "/status", "value": "ready" },
                    { "op": "add", "path": "/nodes/-", "value": "dgx-spark" }
                ]
            }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(patch_r["ok"], true);
        assert_eq!(patch_r["surface"]["revision"], 2);
        assert_eq!(patch_r["surface"]["state"]["status"], "ready");
        assert_eq!(patch_r["surface"]["state"]["nodes"][1], "dgx-spark");

        // 5. Post user action + statePatch and verify action ring & state update
        let act_r: Value = ureq::post(&format!("{base}/api/ag-ui/action"))
            .send_json(json!({
                "surfaceId": "fleet-check",
                "action": "approve",
                "payload": { "confirmed": true },
                "statePatch": [
                    { "op": "add", "path": "/approved", "value": true }
                ]
            }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(act_r["ok"], true);
        assert_eq!(act_r["action"]["action"], "approve");
        let actions_r: Value = ureq::get(&format!("{base}/api/ag-ui/actions?surface_id=fleet-check"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(actions_r["actions"].as_array().unwrap().len(), 1);
        let after_act: Value = ureq::get(&format!("{base}/api/ui/surfaces/fleet-check"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(after_act["surface"]["state"]["approved"], true);

        // 6. AG-UI v1 SSE stream (oneshot=1) delivers RUN_STARTED, STATE_SNAPSHOT, CUSTOM, RUN_FINISHED
        let sse_resp = ureq::get(&format!("{base}/api/ag-ui/stream?surface_id=fleet-check&oneshot=1"))
            .set("Origin", &base)
            .call()
            .unwrap();
        assert_eq!(sse_resp.status(), 200);
        assert!(sse_resp
            .header("Content-Type")
            .unwrap_or("")
            .contains("text/event-stream"));
        assert_eq!(sse_resp.header("Access-Control-Allow-Origin"), Some(base.as_str()));
        let sse_body = sse_resp.into_string().unwrap();
        assert!(sse_body.contains("\"type\":\"RUN_STARTED\""), "missing RUN_STARTED: {sse_body}");
        assert!(sse_body.contains("\"type\":\"STATE_SNAPSHOT\""), "missing STATE_SNAPSHOT: {sse_body}");
        assert!(sse_body.contains("\"type\":\"CUSTOM\""), "missing CUSTOM: {sse_body}");
        assert!(sse_body.contains("\"type\":\"RUN_FINISHED\""), "missing RUN_FINISHED: {sse_body}");

        // 7. Embedded Universal UI Host page renders cleanly with strict SEP-1865 sandbox
        let page_resp = ureq::get(&format!("{base}/aither-page/ui-host?id=fleet-check"))
            .call()
            .unwrap();
        assert_eq!(page_resp.status(), 200);
        let page_html = page_resp.into_string().unwrap();
        assert!(page_html.contains("Content-Security-Policy"));
        assert!(page_html.contains("allow-scripts allow-forms allow-downloads"));
        assert!(!page_html.contains("allow-same-origin"));
        assert!(page_html.contains("fleet-check"));

        // 8. Control-plane command catalog exposes browser.open_ui_app & dispatches cleanly
        let cmds_r: Value = ureq::get(&format!("{base}/commands"))
            .call()
            .unwrap()
            .into_json()
            .unwrap();
        assert!(cmds_r["commands"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["id"] == "browser.open_ui_app"));
        let run_r: Value = ureq::post(&format!("{base}/commands/run"))
            .send_json(json!({ "id": "browser.open_ui_app", "arg": { "id": "mcp-widget" } }))
            .unwrap()
            .into_json()
            .unwrap();
        assert_eq!(run_r["ok"], true);
        assert_eq!(run_r["url"], "aither://ui-host?id=mcp-widget");
        let drained = handle.control_plane.drain_cmds();
        assert!(drained.iter().any(|c| {
            c["cmd"] == "browser.open_ui_app" && c["arg"]["surfaceId"] == "mcp-widget"
        }));

        // 9. Cross-origin enforcement returns 403 on all sensitive UI Host & AG-UI endpoints
        for (method, ep) in [
            ("GET", "/api/ui/surfaces"),
            ("POST", "/api/ui/surfaces"),
            ("POST", "/api/ag-ui/action"),
            ("GET", "/api/ag-ui/stream?oneshot=1"),
        ] {
            let res = if method == "POST" {
                ureq::post(&format!("{base}{ep}"))
                    .set("Origin", "https://evil.example")
                    .send_json(json!({}))
            } else {
                ureq::get(&format!("{base}{ep}"))
                    .set("Origin", "https://evil.example")
                    .call()
            };
            match res {
                Err(ureq::Error::Status(403, _)) => {}
                other => panic!("expected 403 cross-origin block on {method} {ep}, got {other:?}"),
            }
        }
    }
}
