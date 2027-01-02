/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native Rust `:47931` Control Plane (`awdesk-shell` v0.7.0):
//! - Shared Command & Event Bus (`ControlPlaneState`, SSE ring buffer capped at 200)
//! - Universal Command Registry & Dispatch (`GET /commands`, `POST /commands/run`, `POST /cmd`)
//! - Deterministic OS State & Control (`GET /os/state`, `POST /os/control`)
//! - Native Loopback MCP JSON-RPC 2.0 Server (`POST /mcp`, protocol `2024-11-05`)
//! - Chrome Extension (`awconnect`) Relay & Obscura Cookie Sync (`/chrome/*`, `/obscura/sync-from-chrome`)
//! - Attention & Active Window Context Helpers (`GET /needs-you`, `GET /orb/context`)

use crate::browser_engines;
use crate::daemon::{now_unix, save_persisted_state, BrowserApiState, DecisionCard, ShellState};
use crate::win32_ops;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};

#[allow(dead_code)]
pub const SSE_RING_CAP: usize = 200;
#[allow(dead_code)]
pub const PENDING_UI_CMDS_CAP: usize = 256;
#[allow(dead_code)]
pub const CHROME_QUEUE_CAP: usize = 32;
#[allow(dead_code)]
pub const CHROME_RESULTS_CAP: usize = 100;
#[allow(dead_code)]
pub const CHROME_CONNECTED_WINDOW_SECS: u64 = 40;
#[allow(dead_code)]
pub const MCP_PROTOCOL_VERSION: &str = "2024-11-05";
#[allow(dead_code)]
pub const OS_CONTROL_SCHEMA: &str = "aither.os_control.v1";

const MAX_NORMALIZED_COOKIES: usize = 2000;
const MAX_NORMALIZED_ORIGINS: usize = 200;

const ALLOWED_CHROME_ACTIONS: &[&str] = &[
    "tabs",
    "request_tab",
    "export_session",
    "read",
    "snapshot",
    "click",
    "type",
    "select",
    "check",
];

// ---------------------------------------------------------------------------
// 1. Shared Command & Event Bus
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
pub struct ControlPlaneInner {
    pub pending_ui_cmds: Vec<Value>,
    pub chrome_queue: Vec<Value>,
    pub chrome_results: HashMap<String, Value>,
    pub sse_events: Vec<(u64, String, Value)>,
    pub next_event_id: u64,
    pub active_context: Value,
    pub last_chrome_poll_unix: u64,
    pub next_chrome_id: u64,
}

impl Default for ControlPlaneInner {
    fn default() -> Self {
        Self {
            pending_ui_cmds: Vec::new(),
            chrome_queue: Vec::new(),
            chrome_results: HashMap::new(),
            sse_events: Vec::new(),
            next_event_id: 1,
            active_context: Value::Null,
            last_chrome_poll_unix: 0,
            next_chrome_id: 1,
        }
    }
}

/// Thread-safe shared command, Chrome relay, active-context, and SSE event bus.
/// Cheaply `Clone`able across the HTTP daemon thread and the GUI event loop.
#[derive(Debug, Clone, Default)]
pub struct ControlPlaneState {
    inner: Arc<Mutex<ControlPlaneInner>>,
}

impl ControlPlaneState {
    pub fn new() -> Self {
        Self::default()
    }

    #[allow(dead_code)]
    pub fn inner(&self) -> &Arc<Mutex<ControlPlaneInner>> {
        &self.inner
    }

    /// Push a structured event into the bounded SSE ring buffer (capped at `SSE_RING_CAP = 200`).
    /// Returns the monotonically increasing event ID.
    pub fn push_event(&self, event: &str, data: Value) -> u64 {
        let clean_event = sanitize_sse_event_name(event);
        if let Ok(mut guard) = self.inner.lock() {
            let id = guard.next_event_id;
            guard.next_event_id = guard.next_event_id.saturating_add(1);
            guard.sse_events.push((id, clean_event, data));
            if guard.sse_events.len() > SSE_RING_CAP {
                let excess = guard.sse_events.len() - SSE_RING_CAP;
                guard.sse_events.drain(0..excess);
            }
            id
        } else {
            0
        }
    }

    /// Return all buffered SSE events with `id > last_id` in chronological order.
    pub fn events_since(&self, last_id: u64) -> Vec<(u64, String, Value)> {
        if let Ok(guard) = self.inner.lock() {
            guard
                .sse_events
                .iter()
                .filter(|(id, _, _)| *id > last_id)
                .cloned()
                .collect()
        } else {
            Vec::new()
        }
    }

    /// Format a single SSE frame (`id`, `event`, compact JSON `data`, terminated by `\n\n`).
    #[allow(dead_code)]
    pub fn format_sse_chunk(id: u64, event: &str, data: &Value) -> String {
        format_sse_chunk(id, event, data)
    }

    /// Enqueue a UI command for `ui_gui.rs` to drain on its event tick and emit an SSE notification.
    pub fn enqueue_cmd(&self, cmd: &str, arg: Value) {
        let clean_cmd = cmd.trim();
        if clean_cmd.is_empty() {
            return;
        }
        let entry = json!({
            "cmd": clean_cmd,
            "arg": arg,
            "ts": now_unix(),
        });
        if let Ok(mut guard) = self.inner.lock() {
            guard.pending_ui_cmds.push(entry.clone());
            if guard.pending_ui_cmds.len() > PENDING_UI_CMDS_CAP {
                let excess = guard.pending_ui_cmds.len() - PENDING_UI_CMDS_CAP;
                guard.pending_ui_cmds.drain(0..excess);
            }
        }
        self.push_event("command", entry);
    }

    /// Drain all queued UI commands in FIFO order.
    #[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
    pub fn drain_cmds(&self) -> Vec<Value> {
        if let Ok(mut guard) = self.inner.lock() {
            std::mem::take(&mut guard.pending_ui_cmds)
        } else {
            Vec::new()
        }
    }

    /// Update the cached active foreground context.
    #[allow(dead_code)]
    pub fn set_active_context(&self, ctx: Value) {
        if let Ok(mut guard) = self.inner.lock() {
            guard.active_context = ctx.clone();
        }
        self.push_event("orb_context", ctx);
    }
}

fn sanitize_sse_event_name(event: &str) -> String {
    let cleaned: String = event
        .chars()
        .filter(|c| *c != '\r' && *c != '\n' && !c.is_control())
        .take(64)
        .collect();
    if cleaned.is_empty() {
        "message".to_string()
    } else {
        cleaned
    }
}

/// Format a single Server-Sent Events frame (`id`, `event`, compact JSON `data`, `\n\n`).
pub fn format_sse_chunk(id: u64, event: &str, data: &Value) -> String {
    let clean_event = sanitize_sse_event_name(event);
    let payload = serde_json::to_string(data).unwrap_or_else(|_| "{}".to_string());
    format!("id: {id}\nevent: {clean_event}\ndata: {payload}\n\n")
}

// ---------------------------------------------------------------------------
// 2. Universal Command Dispatch & OS Control
// ---------------------------------------------------------------------------

struct CommandSpec {
    id: &'static str,
    label: &'static str,
    category: &'static str,
    description: &'static str,
}

const CANONICAL_COMMANDS: &[CommandSpec] = &[
    CommandSpec {
        id: "radial.open",
        label: "Open Quick Radial",
        category: "navigation",
        description: "Toggle the unified Alt+Space radial action ring",
    },
    CommandSpec {
        id: "launcher.open",
        label: "Open App Launcher",
        category: "navigation",
        description: "Open the AitherOS universal app launcher and search palette",
    },
    CommandSpec {
        id: "browser.open",
        label: "Open AitherBrowser",
        category: "browser",
        description: "Open a human-profile tab in AitherBrowser",
    },
    CommandSpec {
        id: "browser.open_ui_app",
        label: "Open Universal UI Host App",
        category: "browser",
        description: "Open an A2UI / MCP App / awkit GenUI surface in AitherBrowser",
    },
    CommandSpec {
        id: "browser.agent-open",
        label: "Open Agent Browser Tab",
        category: "browser",
        description: "Open an isolated agent-profile tab in AitherBrowser",
    },
    CommandSpec {
        id: "browser.private-open",
        label: "Open InPrivate Browser Tab",
        category: "browser",
        description: "Open an ephemeral InPrivate tab in AitherBrowser",
    },
    CommandSpec {
        id: "browser.close",
        label: "Close Browser Tab",
        category: "browser",
        description: "Close an AitherBrowser tab by ID",
    },
    CommandSpec {
        id: "browser.sidecar",
        label: "Toggle Browser Sidecar",
        category: "browser",
        description: "Toggle the awconnect sidecar inside AitherBrowser",
    },
    CommandSpec {
        id: "awconnect.status",
        label: "awconnect Extension Status",
        category: "browser",
        description: "Inspect awconnect v5.2.2 installation and Chrome relay status",
    },
    CommandSpec {
        id: "awconnect.launch-chromium",
        label: "Launch Edge/Chrome with awconnect",
        category: "browser",
        description: "Launch Edge or Chrome with --load-extension awconnect",
    },
    CommandSpec {
        id: "command-center.open",
        label: "Open Command Center",
        category: "navigation",
        description: "Open the Alt+Space universal search Command Center",
    },
    CommandSpec {
        id: "chuzz.open",
        label: "Open Chuzz Browser",
        category: "browser",
        description: "Launch the native Rust/Blitz Chuzz browser",
    },
    CommandSpec {
        id: "obscura.start",
        label: "Start Obscura MCP",
        category: "browser",
        description: "Ensure the local Obscura stealth MCP server (:3000) is running",
    },
    CommandSpec {
        id: "snip.region",
        label: "Freeze-Frame Snip",
        category: "capture",
        description: "Start a screen region capture snip",
    },
    CommandSpec {
        id: "capture.studio",
        label: "Open Capture Studio",
        category: "capture",
        description: "Open the native DarkGlass capture markup studio",
    },
    CommandSpec {
        id: "terminal.open",
        label: "Open Terminal",
        category: "workspace",
        description: "Launch a terminal tab or window",
    },
    CommandSpec {
        id: "files.open",
        label: "Open Files",
        category: "workspace",
        description: "Open the native OS file manager",
    },
    CommandSpec {
        id: "voice.talk",
        label: "Voice Talk / Dictate",
        category: "voice",
        description: "Activate Aither voice conversation or dictation surface",
    },
    CommandSpec {
        id: "inbox.open",
        label: "Open Decisions Inbox",
        category: "attention",
        description: "Open the Needs-You decision inbox drawer",
    },
    CommandSpec {
        id: "settings.open",
        label: "Open Mission Control",
        category: "system",
        description: "Open Mission Control & Desk settings",
    },
    CommandSpec {
        id: "mesh.open",
        label: "Open AitherMesh",
        category: "network",
        description: "Open the sovereign Tailscale / AitherMesh panel",
    },
    CommandSpec {
        id: "shell.zen",
        label: "Zen Layout Mode",
        category: "shell",
        description: "Switch desktop shell to distraction-free Zen layout",
    },
    CommandSpec {
        id: "shell.command",
        label: "Command Cockpit Layout",
        category: "shell",
        description: "Switch desktop shell to full Command Cockpit layout",
    },
    CommandSpec {
        id: "shell.standard",
        label: "Standard Desktop Layout",
        category: "shell",
        description: "Switch desktop shell to Standard OS layout",
    },
    CommandSpec {
        id: "shell.sidecar",
        label: "Toggle awconnect Sidecar",
        category: "shell",
        description: "Toggle the right-hand awconnect sidecar panel",
    },
    CommandSpec {
        id: "display.mode.avatar",
        label: "Display Mode: Avatar",
        category: "companion",
        description: "Show the 3D Avatar companion mode",
    },
    CommandSpec {
        id: "display.mode.fairy",
        label: "Display Mode: Fairy",
        category: "companion",
        description: "Show the floating Fairy orb companion mode",
    },
    CommandSpec {
        id: "display.mode.both",
        label: "Display Mode: Both",
        category: "companion",
        description: "Show both Avatar and Fairy companion surfaces",
    },
    CommandSpec {
        id: "display.mode.swarm",
        label: "Display Mode: Swarm",
        category: "companion",
        description: "Show the multi-spirit Swarm companion display mode",
    },
    CommandSpec {
        id: "audio.volume",
        label: "Master Audio Control",
        category: "audio",
        description: "Adjust master speaker volume or toggle speaker/mic mute",
    },
    CommandSpec {
        id: "power.stay-awake",
        label: "Toggle Stay Awake",
        category: "power",
        description: "Prevent or allow display/system sleep",
    },
    CommandSpec {
        id: "power.lock",
        label: "Lock Workstation",
        category: "power",
        description: "Lock the active desktop session",
    },
    CommandSpec {
        id: "power.sleep",
        label: "Sleep Workstation",
        category: "power",
        description: "Suspend the workstation to sleep",
    },
];

/// Return the canonical registry of supported Desk commands for `GET /commands`.
pub fn list_commands() -> Value {
    let rows: Vec<Value> = CANONICAL_COMMANDS
        .iter()
        .map(|c| {
            json!({
                "id": c.id,
                "label": c.label,
                "category": c.category,
                "description": c.description,
            })
        })
        .collect();
    let count = rows.len();
    json!({
        "ok": true,
        "count": count,
        "commands": rows,
    })
}

fn is_safe_browser_url(raw: &str) -> bool {
    let s = raw.trim();
    if s.is_empty() || s.len() > 2048 || s.chars().any(|c| c.is_control()) {
        return false;
    }
    let lower = s.to_ascii_lowercase();
    lower.starts_with("http://") || lower.starts_with("https://") || lower.starts_with("aither://")
}

fn sanitize_browser_profile(raw: Option<&str>, default_profile: &str) -> &'static str {
    match raw.map(|s| s.trim().to_ascii_lowercase()).as_deref() {
        Some("agent") => "agent",
        Some("private") => "private",
        Some("human") => "human",
        _ => match default_profile {
            "agent" => "agent",
            "private" => "private",
            _ => "human",
        },
    }
}

fn extract_url_arg<'a>(body: &'a Value, arg: &'a Value) -> Option<&'a str> {
    arg.as_str()
        .or_else(|| arg.get("url").and_then(|x| x.as_str()))
        .or_else(|| body.get("url").and_then(|x| x.as_str()))
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
}

fn normalize_command_id(raw: &str) -> &str {
    match raw.trim() {
        "shell.off" => "shell.standard",
        "capture.markup" | "shell.capture-markup" => "capture.studio",
        "shell.voice-route" | "voice.route" => "voice.talk",
        "app.cmdctr" | "mission-control" => "settings.open",
        "rolodex.open" | "app.rolodex" | "search.universal" => "launcher.open",
        "mesh" => "mesh.open",
        "app.lock" => "power.lock",
        other => other,
    }
}

/// Dispatch a canonical Desk command for `POST /commands/run` and `POST /cmd`.
pub fn handle_command_run(
    cp: &ControlPlaneState,
    browser_state: &Arc<Mutex<BrowserApiState>>,
    body: &Value,
) -> Value {
    let raw_cmd = body
        .get("id")
        .or_else(|| body.get("cmd"))
        .or_else(|| body.get("command"))
        .or_else(|| body.get("action"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim();

    if raw_cmd.is_empty() {
        return json!({
            "ok": false,
            "error": "missing_command_id",
        });
    }

    let cmd = normalize_command_id(raw_cmd);
    let arg = body
        .get("arg")
        .or_else(|| body.get("args"))
        .cloned()
        .unwrap_or_else(|| Value::Null);

    match cmd {
        "browser.open" | "browser.agent-open" | "browser.private-open" => {
            let default_profile = if cmd == "browser.agent-open" {
                "agent"
            } else if cmd == "browser.private-open" {
                "private"
            } else {
                "human"
            };
            let url = extract_url_arg(body, &arg).unwrap_or("aither://start");
            if !is_safe_browser_url(url) {
                return json!({
                    "ok": false,
                    "error": "invalid_url",
                    "id": cmd,
                });
            }
            let profile = sanitize_browser_profile(
                arg.get("profile")
                    .or_else(|| body.get("profile"))
                    .and_then(|x| x.as_str()),
                default_profile,
            );
            if let Ok(mut b) = browser_state.lock() {
                b.pending_cmds.push(json!({
                    "action": "new-tab",
                    "profile": profile,
                    "url": url,
                }));
            }
            cp.push_event(
                "command",
                json!({ "id": cmd, "profile": profile, "url": url }),
            );
            json!({
                "ok": true,
                "id": cmd,
                "queued": true,
                "profile": profile,
                "url": url,
            })
        }
        "browser.open_ui_app" => {
            let raw_id = arg
                .as_str()
                .or_else(|| arg.get("id").and_then(|x| x.as_str()))
                .or_else(|| arg.get("surfaceId").and_then(|x| x.as_str()))
                .or_else(|| arg.get("surface_id").and_then(|x| x.as_str()))
                .or_else(|| body.get("surfaceId").and_then(|x| x.as_str()))
                .or_else(|| body.get("surface_id").and_then(|x| x.as_str()))
                .unwrap_or("")
                .trim();
            let clean_id = if raw_id.is_empty() {
                String::new()
            } else {
                match crate::ui_host::sanitize_surface_id(raw_id) {
                    Some(s) => s,
                    None => {
                        return json!({
                            "ok": false,
                            "error": "invalid_surface_id",
                            "id": cmd,
                        });
                    }
                }
            };
            let url = if clean_id.is_empty() {
                "aither://ui-host".to_string()
            } else {
                format!("aither://ui-host?id={clean_id}")
            };
            let profile = sanitize_browser_profile(
                arg.get("profile")
                    .or_else(|| body.get("profile"))
                    .and_then(|x| x.as_str()),
                "human",
            );
            cp.enqueue_cmd(
                "browser.open_ui_app",
                json!({
                    "id": clean_id,
                    "surfaceId": clean_id,
                    "profile": profile,
                    "url": url,
                }),
            );
            json!({
                "ok": true,
                "id": cmd,
                "queued": true,
                "surfaceId": clean_id,
                "profile": profile,
                "url": url,
            })
        }
        "browser.switch" | "browser.close" => {
            let tab_id = arg
                .as_u64()
                .or_else(|| arg.get("id").and_then(|x| x.as_u64()))
                .or_else(|| body.get("tabId").and_then(|x| x.as_u64()))
                .or_else(|| body.get("id").and_then(|x| x.as_u64()))
                .unwrap_or(0);
            if tab_id == 0 {
                return json!({ "ok": false, "error": "missing_tab_id", "id": cmd });
            }
            let act = if cmd == "browser.close" { "close-tab" } else { "switch-tab" };
            if let Ok(mut b) = browser_state.lock() {
                b.pending_cmds
                    .push(json!({ "action": act, "id": tab_id }));
            }
            cp.push_event("command", json!({ "id": cmd, "tabId": tab_id }));
            json!({ "ok": true, "id": cmd, "queued": true, "tabId": tab_id })
        }
        "browser.sidecar" | "browser.rail" | "browser.bookmarks-bar" | "browser.terminal" | "browser.reopen-tab" => {
            let act = match cmd {
                "browser.rail" => "toggle-rail",
                "browser.bookmarks-bar" => "toggle-bookmarks-bar",
                "browser.terminal" => "toggle-terminal",
                "browser.reopen-tab" => "reopen-closed-tab",
                _ => "toggle-sidecar",
            };
            if let Ok(mut b) = browser_state.lock() {
                b.pending_cmds.push(json!({ "action": act }));
            }
            cp.push_event("command", json!({ "id": cmd }));
            json!({ "ok": true, "id": cmd, "queued": true })
        }
        "awconnect.status" => {
            let mut st = crate::browser_extensions::awconnect_status();
            let relay = chrome_status(cp);
            if let Some(obj) = st.as_object_mut() {
                obj.insert("chromeRelay".to_string(), relay);
            }
            st
        }
        "awconnect.launch-chromium" => {
            let url = extract_url_arg(body, &arg).unwrap_or("");
            let res = crate::browser_extensions::launch_chromium_with_extensions(url);
            cp.push_event("command", json!({ "id": cmd, "url": url, "result": res }));
            res
        }
        "chuzz.open" => {
            let url = extract_url_arg(body, &arg).unwrap_or("");
            if !url.is_empty() && !browser_engines::is_web_url(url) {
                return json!({ "ok": false, "error": "invalid_url", "id": cmd });
            }
            let compare = arg
                .get("compareEngines")
                .or_else(|| body.get("compareEngines"))
                .and_then(|x| x.as_bool())
                .unwrap_or(false);
            let res = browser_engines::chuzz_open(url, compare);
            cp.push_event("command", json!({ "id": cmd, "url": url, "result": res }));
            res
        }
        "obscura.start" => {
            let res = browser_engines::obscura_start();
            cp.push_event("command", json!({ "id": cmd, "result": res }));
            res
        }
        "obscura.navigate" => {
            let url = extract_url_arg(body, &arg).unwrap_or("");
            if !browser_engines::is_web_url(url) {
                return json!({ "ok": false, "error": "invalid_url", "id": cmd });
            }
            let res = browser_engines::obscura_call("browser_navigate", json!({ "url": url }));
            cp.push_event("command", json!({ "id": cmd, "url": url }));
            res
        }
        "audio.volume" | "audio.mute" | "audio.volume.up" | "audio.volume.down" | "audio.mic.mute" => {
            let effective_arg = match cmd {
                "audio.mute" => json!("mute"),
                "audio.volume.up" => json!("up"),
                "audio.volume.down" => json!("down"),
                "audio.mic.mute" => json!("mic_mute"),
                _ => arg,
            };
            let res = apply_audio_action(body, &effective_arg);
            cp.push_event("audio", res.clone());
            json!({
                "ok": true,
                "id": cmd,
                "audio": res,
            })
        }
        "radial.open"
        | "command-center.open"
        | "launcher.open"
        | "snip.region"
        | "capture.studio"
        | "record.region"
        | "record.stop"
        | "record.pause"
        | "terminal.open"
        | "terminal.pwsh"
        | "files.open"
        | "voice.talk"
        | "voice.speak"
        | "read.aloud"
        | "inbox.open"
        | "chat.open"
        | "settings.open"
        | "settings.close"
        | "mission-control.close"
        | "app.cmdctr.close"
        | "launcher.close"
        | "mesh.open"
        | "mesh.close"
        | "beadspace"
        | "beadspace.close"
        | "capture-studio.close"
        | "capture.close"
        | "pins.open"
        | "pins.close"
        | "boards.open"
        | "boards.close"
        | "board.new"
        | "oobe.open"
        | "oobe.close"
        | "clipboard.open"
        | "app.calendar"
        | "calendar.close"
        | "bubble.close"
        | "bubble.dismiss"
        | "bubble.resize"
        | "bubble.snooze"
        | "expedition.open"
        | "expedition.close"
        | "stratagem.toggle"
        | "stratagem.open"
        | "stratagem.close"
        | "input.dictate"
        | "input.dictate-loop"
        | "input.dictate-close"
        | "input.qwerty"
        | "agent.do"
        | "orb.ask-screen"
        | "media.playpause"
        | "note.new"
        | "shell.zen"
        | "shell.command"
        | "shell.standard"
        | "shell.toggle"
        | "shell.sidecar"
        | "shell.sidecar-close"
        | "shell.hotbar"
        | "shell.autohide-left"
        | "shell.autohide-right"
        | "shell.minimize-left"
        | "shell.left-overlay"
        | "shell.mouse-cycle"
        | "shell.set-ui-shell"
        | "shell.tier.hearth"
        | "shell.tier.aitheros"
        | "shell.tier.uprizeos"
        | "shell.tier.fairies"
        | "shell.fleet-checkin"
        | "display.mode.avatar"
        | "display.mode.fairy"
        | "display.mode.both"
        | "display.mode.swarm"
        | "avatar.toggle"
        | "fairy.toggle"
        | "avatar.drawer.toggle"
        | "avatar.drawer.detach"
        | "power.stay-awake"
        | "power.lock"
        | "power.sleep"
        | "power.hibernate"
        | "power.settings"
        | "app.awgit"
        | "app.strata"
        | "app.nexus"
        | "app.lockbox"
        | "app.secrets"
        | "app.artcraft"
        | "app.business"
        | "app.ops"
        | "app.cmdctr"
        | "app.cmdctr.web"
        | "app.ctrlctr"
        | "app.pulse"
        | "app.pulse.web"
        | "app.expeditions"
        | "app.mail"
        | "app.dreams"
        | "app.fusion"
        | "app.mediaforge"
        | "app.iris"
        | "app.studio"
        | "app.aither-studio"
        | "app.eusyra"
        | "app.darkmatters"
        | "app.openaw"
        | "app.tenant"
        | "app.gargbot"
        | "app.gargtracker"
        | "app.obsidian"
        | "app.rolodex"
        | "app.rolodex.web"
        | "app.notes"
        | "app.audio"
        | "app.draw"
        | "app.clip"
        | "app.tasks"
        | "app.pillars"
        | "app.brain"
        | "app.flamegraph"
        | "app.neurons"
        | "app.skills"
        | "app.shop"
        | "app.magnify"
        | "app.agy"
        | "app.music"
        | "app.saga"
        | "app.awxr-studio"
        | "app.aitherone"
        | "app.calendar.web"
        | "shell.xr"
        | "shell.handcam"
        | "shell.user-hub"
        | "stage.open"
        | "brain.warm_kv"
        | "brain.compact"
        | "brain.prune_stale"
        | "spirit.aither"
        | "spirit.atlas"
        | "spirit.demiurge"
        | "spirit.lyra"
        | "spirit.iris"
        | "spirit.vera"
        | "spirit.saga"
        | "spirit.hera"
        | "spirit.athena"
        | "spirit.apollo"
        | "spirit.chaos"
        | "spirit.prometheus"
        | "spirit.genesis"
        | "spirit.scribe"
        | "spirit.terra"
        | "spirit.ignis"
        | "spirit.hydra"
        | "spirit.aeros"
        | "quit" => {
            let safe_arg = sanitize_ui_command_arg(cmd, &arg, body);
            cp.enqueue_cmd(cmd, safe_arg.clone());
            json!({
                "ok": true,
                "id": cmd,
                "queued": true,
                "arg": safe_arg,
            })
        }
        c if c.starts_with("input.key.")
            && c.len() <= 32
            && c.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'.' || b == b'_') =>
        {
            let safe_arg = sanitize_ui_command_arg(c, &arg, body);
            cp.enqueue_cmd(c, safe_arg.clone());
            json!({
                "ok": true,
                "id": c,
                "queued": true,
                "arg": safe_arg,
            })
        }
        _ => json!({
            "ok": false,
            "error": "unknown_command",
            "id": raw_cmd,
        }),
    }
}

fn sanitize_ui_command_arg(cmd: &str, arg: &Value, body: &Value) -> Value {
    match cmd {
        "terminal.open" => {
            let title = arg
                .get("title")
                .or_else(|| body.get("title"))
                .and_then(|x| x.as_str())
                .map(|s| {
                    s.chars()
                        .filter(|c| c.is_ascii_alphanumeric() || *c == ' ' || *c == '-' || *c == '_')
                        .take(48)
                        .collect::<String>()
                })
                .unwrap_or_default();
            if title.is_empty() {
                Value::Null
            } else {
                json!({ "title": title })
            }
        }
        "radial.open" => {
            let page = arg
                .get("page")
                .or_else(|| body.get("page"))
                .and_then(|x| x.as_u64())
                .unwrap_or(0)
                .min(4);
            json!({ "page": page })
        }
        _ => {
            if arg.is_null() {
                Value::Null
            } else {
                arg.clone()
            }
        }
    }
}

fn apply_audio_action(body: &Value, arg: &Value) -> Value {
    let op = arg
        .as_str()
        .or_else(|| arg.get("action").and_then(|x| x.as_str()))
        .or_else(|| body.get("op").and_then(|x| x.as_str()))
        .or_else(|| body.get("volumeAction").and_then(|x| x.as_str()))
        .or_else(|| body.get("action").and_then(|x| x.as_str()))
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();

    if let Some(level) = arg
        .as_i64()
        .or_else(|| arg.get("level").and_then(|x| x.as_i64()))
        .or_else(|| body.get("level").and_then(|x| x.as_i64()))
        .or_else(|| body.get("volume").and_then(|x| x.as_i64()))
    {
        let target = level.clamp(0, 100) as i32;
        let cur = win32_ops::read_master_volume();
        if let Some(cur_vol) = cur.get("volume").and_then(|x| x.as_i64()) {
            let delta = target - (cur_vol as i32);
            return win32_ops::adjust_volume(delta);
        }
        return win32_ops::adjust_volume(0);
    }

    if let Some(delta) = arg
        .get("delta")
        .or_else(|| body.get("delta"))
        .and_then(|x| x.as_i64())
    {
        return win32_ops::adjust_volume(delta.clamp(-100, 100) as i32);
    }

    match op.as_str() {
        "up" | "volume_up" | "louder" => win32_ops::adjust_volume(5),
        "down" | "volume_down" | "quieter" => win32_ops::adjust_volume(-5),
        "mute" | "toggle_mute" | "volume_mute" | "unmute" => win32_ops::toggle_volume_mute(),
        "mic_mute" | "toggle_mic_mute" => win32_ops::toggle_mic_mute(),
        _ => win32_ops::read_master_volume(),
    }
}

/// Return current deterministic OS & shell state for `GET /os/state`.
pub fn handle_os_state(shell_state: &Arc<Mutex<ShellState>>) -> Value {
    let shell_json = shell_state
        .lock()
        .map(|s| s.to_electron_json())
        .unwrap_or_else(|_| json!({}));
    let layout_mode = shell_json
        .get("layoutMode")
        .and_then(|x| x.as_str())
        .unwrap_or("zen");
    let ui_shell = shell_json
        .get("uiShell")
        .and_then(|x| x.as_str())
        .unwrap_or("aitheros");
    let avatar_mode = shell_json
        .get("avatarMode")
        .and_then(|x| x.as_str())
        .unwrap_or("both");
    let stay_awake = shell_json
        .get("stayAwake")
        .and_then(|x| x.as_bool())
        .unwrap_or(false);

    json!({
        "ok": true,
        "schema": OS_CONTROL_SCHEMA,
        "platform": if cfg!(windows) { "win32" } else { "linux" },
        "layoutMode": layout_mode,
        "uiShell": ui_shell,
        "avatarMode": avatar_mode,
        "stayAwake": stay_awake,
        "shell": shell_json,
        "audio": win32_ops::read_master_volume(),
        "virtualDesktops": win32_ops::read_virtual_desktops(),
        "domains": [
            "audio",
            "display",
            "power",
            "os.tier",
            "layout_mode",
            "virtual_desktop",
            "app_launch"
        ],
    })
}

fn contains_shell_metachar(s: &str) -> bool {
    s.chars().any(|c| {
        matches!(
            c,
            ';' | '|' | '&' | '`' | '$' | '>' | '<' | '\n' | '\r' | '\0'
        )
    })
}

fn resolve_safe_app_launch(target: &str) -> Option<(&'static str, Value)> {
    let clean = target.trim();
    if clean.is_empty() || clean.len() > 512 || contains_shell_metachar(clean) {
        return None;
    }
    match clean.to_ascii_lowercase().as_str() {
        "browser" | "aitherbrowser" => {
            return Some(("browser.open", json!({ "url": "https://app.aitherium.com/one" })));
        }
        "terminal" | "wt" | "shell" => return Some(("terminal.open", Value::Null)),
        "files" | "explorer" => return Some(("files.open", Value::Null)),
        "mission-control" | "settings" | "cmdctr" => return Some(("settings.open", Value::Null)),
        "mesh" | "aithermesh" => return Some(("mesh.open", Value::Null)),
        "launcher" | "apps" => return Some(("launcher.open", Value::Null)),
        "inbox" | "decisions" => return Some(("inbox.open", Value::Null)),
        "capture" | "capture-studio" => return Some(("capture.studio", Value::Null)),
        "snip" => return Some(("snip.region", Value::Null)),
        _ => {}
    }

    if is_safe_browser_url(clean) {
        return Some(("browser.open", json!({ "url": clean })));
    }

    // Only allow launching discovered Start Menu .lnk entries by exact name or exact path
    let installed = win32_ops::scan_installed_apps();
    if let Some(arr) = installed.as_array() {
        for item in arr {
            let name = item.get("name").and_then(|x| x.as_str()).unwrap_or("");
            let tgt = item.get("target").and_then(|x| x.as_str()).unwrap_or("");
            if !tgt.is_empty()
                && (name.eq_ignore_ascii_case(clean) || tgt.eq_ignore_ascii_case(clean))
            {
                return Some(("app.launch", json!({ "target": tgt, "name": name })));
            }
        }
    }

    None
}

/// Apply deterministic OS control changes for `POST /os/control`.
/// Handles volume, mute, layout, uiShell tier, virtual desktop switch, app launch, and stay-awake.
pub fn handle_os_control(
    cp: &ControlPlaneState,
    shell_state: &Arc<Mutex<ShellState>>,
    body: &Value,
) -> Value {
    let mut applied: Vec<Value> = Vec::new();
    let domain = body
        .get("domain")
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();
    let action = body
        .get("action")
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim()
        .to_ascii_lowercase();

    // 1. Layout mode ("zen" | "command" | "standard")
    let layout_opt = body
        .get("layout")
        .or_else(|| body.get("layoutMode"))
        .or_else(|| body.get("layout_mode"))
        .and_then(|x| x.as_str())
        .or_else(|| {
            if domain == "layout_mode" || action == "layout" || action == "set_layout" {
                body.get("value").or_else(|| body.get("mode")).and_then(|x| x.as_str())
            } else {
                None
            }
        });
    if let Some(raw_layout) = layout_opt {
        let mode = match raw_layout.trim().to_ascii_lowercase().as_str() {
            "zen" => Some("zen"),
            "command" | "cockpit" => Some("command"),
            "standard" | "off" => Some("standard"),
            _ => None,
        };
        let Some(clean_mode) = mode else {
            return json!({
                "ok": false,
                "schema": OS_CONTROL_SCHEMA,
                "error": "invalid_layout_mode",
                "allowed": ["zen", "command", "standard"],
            });
        };
        if let Ok(mut st) = shell_state.lock() {
            st.layout_mode = clean_mode.to_string();
            save_persisted_state(&st);
        }
        let ui_cmd = match clean_mode {
            "zen" => "shell.zen",
            "command" => "shell.command",
            _ => "shell.standard",
        };
        cp.enqueue_cmd(ui_cmd, json!({ "layoutMode": clean_mode }));
        applied.push(json!({ "domain": "layout_mode", "layoutMode": clean_mode }));
    }

    // 2. OS Shell tier ("hearth" | "aitheros" | "uprizeos" | "fairies")
    let tier_opt = body
        .get("uiShell")
        .or_else(|| body.get("ui_shell"))
        .or_else(|| body.get("tier"))
        .and_then(|x| x.as_str())
        .or_else(|| {
            if domain == "os.tier" || action == "set_tier" || action == "ui_shell" {
                body.get("value").and_then(|x| x.as_str())
            } else {
                None
            }
        });
    if let Some(raw_tier) = tier_opt {
        let clean_tier = match raw_tier.trim().to_ascii_lowercase().as_str() {
            "hearth" => Some("hearth"),
            "aitheros" => Some("aitheros"),
            "uprizeos" => Some("uprizeos"),
            "fairies" => Some("fairies"),
            _ => None,
        };
        let Some(tier) = clean_tier else {
            return json!({
                "ok": false,
                "schema": OS_CONTROL_SCHEMA,
                "error": "invalid_ui_shell_tier",
                "allowed": ["hearth", "aitheros", "uprizeos", "fairies"],
            });
        };
        if let Ok(mut st) = shell_state.lock() {
            st.ui_shell = tier.to_string();
            save_persisted_state(&st);
        }
        cp.enqueue_cmd("shell.set-ui-shell", json!({ "uiShell": tier }));
        applied.push(json!({ "domain": "os.tier", "uiShell": tier }));
    }

    // 3. Display / companion mode ("avatar" | "fairy" | "both" | "swarm")
    let avatar_opt = body
        .get("avatarMode")
        .or_else(|| body.get("avatar_mode"))
        .or_else(|| body.get("displayMode"))
        .and_then(|x| x.as_str());
    if let Some(raw_mode) = avatar_opt {
        let clean_mode = match raw_mode.trim().to_ascii_lowercase().as_str() {
            "avatar" => Some("avatar"),
            "fairy" => Some("fairy"),
            "both" => Some("both"),
            "swarm" => Some("swarm"),
            _ => None,
        };
        let Some(mode) = clean_mode else {
            return json!({
                "ok": false,
                "schema": OS_CONTROL_SCHEMA,
                "error": "invalid_display_mode",
                "allowed": ["avatar", "fairy", "both", "swarm"],
            });
        };
        if let Ok(mut st) = shell_state.lock() {
            st.avatar_mode = mode.to_string();
            save_persisted_state(&st);
        }
        cp.enqueue_cmd(&format!("display.mode.{mode}"), Value::Null);
        applied.push(json!({ "domain": "display", "avatarMode": mode }));
    }

    // 4. Audio volume & mute
    let has_audio = domain == "audio"
        || body.get("volume").is_some()
        || body.get("mute").is_some()
        || body.get("micMute").is_some()
        || matches!(
            action.as_str(),
            "volume" | "volume_up" | "volume_down" | "mute" | "unmute" | "mic_mute"
        );
    if has_audio {
        let audio_res = if body.get("micMute").and_then(|x| x.as_bool()).is_some()
            || action == "mic_mute"
        {
            win32_ops::toggle_mic_mute()
        } else if body.get("mute").and_then(|x| x.as_bool()).is_some()
            || matches!(action.as_str(), "mute" | "unmute")
        {
            win32_ops::toggle_volume_mute()
        } else if let Some(vol_str) = body.get("volume").and_then(|x| x.as_str()) {
            apply_audio_action(body, &json!(vol_str))
        } else {
            apply_audio_action(body, &Value::Null)
        };
        applied.push(json!({ "domain": "audio", "audio": audio_res }));
    }

    // 5. Stay-awake power lock
    let stay_opt = body
        .get("stayAwake")
        .or_else(|| body.get("stay_awake"))
        .and_then(|x| x.as_bool())
        .or_else(|| {
            if domain == "power" && (action == "stay_awake" || action == "stay-awake") {
                body.get("enabled")
                    .or_else(|| body.get("value"))
                    .and_then(|x| x.as_bool())
            } else {
                None
            }
        });
    let toggle_stay = action == "stay_awake" || action == "stay-awake" || action == "toggle_stay_awake";
    if stay_opt.is_some() || toggle_stay {
        let next = if let Ok(mut st) = shell_state.lock() {
            let val = stay_opt.unwrap_or(!st.stay_awake);
            st.stay_awake = val;
            let _ = win32_ops::set_stay_awake(val);
            save_persisted_state(&st);
            val
        } else {
            stay_opt.unwrap_or(false)
        };
        cp.enqueue_cmd("power.stay-awake", json!({ "enabled": next }));
        applied.push(json!({ "domain": "power", "stayAwake": next }));
    }

    // 6. Virtual desktop switch / new
    let vdesk_idx = body
        .get("virtualDesktop")
        .or_else(|| body.get("virtual_desktop"))
        .or_else(|| body.get("desktop"))
        .and_then(|x| x.as_u64())
        .or_else(|| {
            if domain == "virtual_desktop" || action == "switch_desktop" || action == "vdesk_switch"
            {
                body.get("index").and_then(|x| x.as_u64())
            } else {
                None
            }
        });
    if let Some(idx) = vdesk_idx {
        let clamped = (idx as usize).clamp(1, 16);
        let vd = win32_ops::switch_virtual_desktop(clamped);
        applied.push(json!({
            "domain": "virtual_desktop",
            "index": clamped,
            "virtualDesktops": vd,
        }));
    } else if action == "new_desktop" || action == "vdesk_new" {
        let vd = win32_ops::new_virtual_desktop();
        applied.push(json!({
            "domain": "virtual_desktop",
            "action": "new",
            "virtualDesktops": vd,
        }));
    }

    // 7. Safe allowlisted app launch (zero command injection)
    let launch_opt = body
        .get("launch")
        .or_else(|| body.get("app"))
        .and_then(|x| x.as_str())
        .or_else(|| {
            if domain == "app_launch" || action == "launch" || action == "app_launch" {
                body.get("target")
                    .or_else(|| body.get("name"))
                    .and_then(|x| x.as_str())
            } else {
                None
            }
        });
    if let Some(target) = launch_opt {
        let Some((cmd, arg)) = resolve_safe_app_launch(target) else {
            return json!({
                "ok": false,
                "schema": OS_CONTROL_SCHEMA,
                "error": "invalid_app_target",
                "target": target,
            });
        };
        cp.enqueue_cmd(cmd, arg.clone());
        applied.push(json!({
            "domain": "app_launch",
            "cmd": cmd,
            "arg": arg,
        }));
    }

    if applied.is_empty() {
        return json!({
            "ok": false,
            "schema": OS_CONTROL_SCHEMA,
            "error": "no_valid_control_action",
        });
    }

    let state = handle_os_state(shell_state);
    let receipt = json!({
        "ok": true,
        "schema": OS_CONTROL_SCHEMA,
        "applied": applied,
        "state": state,
    });
    cp.push_event("os_control", receipt.clone());
    receipt
}

// ---------------------------------------------------------------------------
// 3. Native Loopback MCP JSON-RPC 2.0 Server (POST /mcp)
// ---------------------------------------------------------------------------

fn mcp_tools_schema() -> Value {
    json!([
        {
            "name": "desk_health",
            "description": "Return health, version, and runtime info for awdesk-shell.",
            "inputSchema": { "type": "object", "properties": {}, "additionalProperties": false }
        },
        {
            "name": "desk_status",
            "description": "Return unified OS shell state, pending decisions, browser tab summary, Chrome relay status, and active foreground context.",
            "inputSchema": { "type": "object", "properties": {}, "additionalProperties": false }
        },
        {
            "name": "desk_commands",
            "description": "List all canonical Desk commands supported by desk_run.",
            "inputSchema": { "type": "object", "properties": {}, "additionalProperties": false }
        },
        {
            "name": "desk_run",
            "description": "Execute an allowlisted canonical Desk command by id.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "id": { "type": "string", "description": "Canonical command ID from desk_commands" },
                    "arg": { "description": "Optional command argument object or string" }
                },
                "required": ["id"]
            }
        },
        {
            "name": "desk_decisions_list",
            "description": "List waiting decision cards requiring owner attention (Needs You).",
            "inputSchema": { "type": "object", "properties": {}, "additionalProperties": false }
        },
        {
            "name": "desk_browser_tabs",
            "description": "List open AitherBrowser tabs (human, agent, private) and active tab ID.",
            "inputSchema": { "type": "object", "properties": {}, "additionalProperties": false }
        },
        {
            "name": "desk_browser_open",
            "description": "Open an http(s):// or aither:// URL in AitherBrowser under a selected profile.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": { "type": "string", "description": "Target http(s):// or aither:// URL" },
                    "profile": { "type": "string", "enum": ["human", "agent", "private"] }
                },
                "required": ["url"]
            }
        },
        {
            "name": "desk_obscura_call",
            "description": "Invoke an allowlisted Obscura Stealth Browser MCP tool on loopback :3000.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool": { "type": "string", "description": "Allowlisted Obscura browser_* tool name" },
                    "args": { "type": "object", "description": "Arguments forwarded to Obscura" }
                },
                "required": ["tool"]
            }
        },
        {
            "name": "desk_chuzz_render",
            "description": "Render an http(s):// URL through Chuzz native Rust/Blitz headless engine.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": { "type": "string", "description": "Target http(s):// URL" },
                    "mode": { "type": "string", "enum": ["text", "markdown", "html", "dom"] }
                },
                "required": ["url"]
            }
        },
        {
            "name": "desk_os_control",
            "description": "Apply deterministic OS control mutations (volume, mute, layout, uiShell tier, virtualDesktop, launch, stayAwake).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "volume": { "description": "Target volume 0..100 or 'up'/'down'/'mute'" },
                    "mute": { "type": "boolean" },
                    "layout": { "type": "string", "enum": ["zen", "command", "standard"] },
                    "uiShell": { "type": "string", "enum": ["hearth", "aitheros", "uprizeos", "fairies"] },
                    "virtualDesktop": { "type": "integer", "minimum": 1, "maximum": 16 },
                    "launch": { "type": "string" },
                    "stayAwake": { "type": "boolean" }
                }
            }
        }
    ])
}

fn rpc_ok(id: Value, result: Value) -> Value {
    json!({
        "jsonrpc": "2.0",
        "id": id,
        "result": result,
    })
}

fn rpc_err(id: Value, code: i64, message: impl Into<String>) -> Value {
    json!({
        "jsonrpc": "2.0",
        "id": id,
        "error": {
            "code": code,
            "message": message.into(),
        }
    })
}

fn mcp_tool_wrap(payload: Value) -> Value {
    let is_err = payload
        .get("ok")
        .and_then(|x| x.as_bool())
        .map(|b| !b)
        .unwrap_or(false);
    let text = serde_json::to_string_pretty(&payload).unwrap_or_else(|_| "{}".to_string());
    json!({
        "content": [
            { "type": "text", "text": text }
        ],
        "structuredContent": payload,
        "isError": is_err,
    })
}

/// Handle a loopback JSON-RPC 2.0 MCP request (`POST /mcp`).
pub fn handle_mcp_rpc(
    cp: &ControlPlaneState,
    shell_state: &Arc<Mutex<ShellState>>,
    decisions: &Arc<Mutex<Vec<DecisionCard>>>,
    browser_state: &Arc<Mutex<BrowserApiState>>,
    body: &Value,
) -> Value {
    let id = body.get("id").cloned().unwrap_or(Value::Null);
    let Some(method) = body.get("method").and_then(|x| x.as_str()) else {
        return rpc_err(id, -32600, "Invalid Request: missing method");
    };
    let params = body.get("params").cloned().unwrap_or_else(|| json!({}));

    match method {
        "initialize" => rpc_ok(
            id,
            json!({
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {
                    "tools": { "listChanged": false }
                },
                "serverInfo": {
                    "name": "awdesk-shell",
                    "version": env!("CARGO_PKG_VERSION")
                }
            }),
        ),
        "notifications/initialized" | "ping" => rpc_ok(id, json!({})),
        "tools/list" => rpc_ok(id, json!({ "tools": mcp_tools_schema() })),
        "tools/call" => {
            let tool_name = params
                .get("name")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .trim();
            let args = params
                .get("arguments")
                .cloned()
                .unwrap_or_else(|| json!({}));

            let payload = match tool_name {
                "desk_health" => json!({
                    "ok": true,
                    "service": "awdesk-shell",
                    "runtime": "rust-wry",
                    "version": env!("CARGO_PKG_VERSION"),
                    "platform": if cfg!(windows) { "win32" } else { "linux" },
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                }),
                "desk_status" => {
                    let os = handle_os_state(shell_state);
                    let needs = needs_you_summary(decisions);
                    let tabs_info = browser_state
                        .lock()
                        .map(|b| {
                            json!({
                                "count": b.tabs.len(),
                                "activeTabId": b.active_tab_id,
                                "sidecarOpen": b.sidecar_open,
                            })
                        })
                        .unwrap_or_else(|_| json!({ "count": 0, "activeTabId": 0, "sidecarOpen": false }));
                    json!({
                        "ok": true,
                        "service": "awdesk-shell",
                        "version": env!("CARGO_PKG_VERSION"),
                        "os": os,
                        "needsYou": {
                            "count": needs["count"],
                            "urgentCount": needs["urgentCount"],
                        },
                        "browser": tabs_info,
                        "chrome": chrome_status(cp),
                        "context": orb_context(cp),
                    })
                }
                "desk_commands" => list_commands(),
                "desk_run" => handle_command_run(cp, browser_state, &args),
                "desk_decisions_list" => needs_you_summary(decisions),
                "desk_browser_tabs" => browser_state
                    .lock()
                    .map(|b| {
                        json!({
                            "ok": true,
                            "activeTabId": b.active_tab_id,
                            "sidecarOpen": b.sidecar_open,
                            "count": b.tabs.len(),
                            "tabs": b.tabs,
                            "dualProfileIsolation": true,
                        })
                    })
                    .unwrap_or_else(|_| json!({ "ok": false, "tabs": [] })),
                "desk_browser_open" => {
                    let url = args.get("url").and_then(|x| x.as_str()).unwrap_or("").trim();
                    if !is_safe_browser_url(url) {
                        json!({ "ok": false, "error": "invalid_url" })
                    } else {
                        let profile = sanitize_browser_profile(
                            args.get("profile").and_then(|x| x.as_str()),
                            "human",
                        );
                        if let Ok(mut b) = browser_state.lock() {
                            b.pending_cmds.push(json!({
                                "action": "new-tab",
                                "profile": profile,
                                "url": url,
                            }));
                        }
                        cp.push_event(
                            "browser_open",
                            json!({ "profile": profile, "url": url }),
                        );
                        json!({ "ok": true, "queued": true, "profile": profile, "url": url })
                    }
                }
                "desk_obscura_call" => {
                    let tool = args.get("tool").and_then(|x| x.as_str()).unwrap_or("");
                    let tool_args = args.get("args").cloned().unwrap_or_else(|| json!({}));
                    browser_engines::obscura_call(tool, tool_args)
                }
                "desk_chuzz_render" => {
                    let url = args.get("url").and_then(|x| x.as_str()).unwrap_or("");
                    let mode = args.get("mode").and_then(|x| x.as_str()).unwrap_or("text");
                    browser_engines::chuzz_render(url, mode)
                }
                "desk_os_control" => handle_os_control(cp, shell_state, &args),
                _ => {
                    return rpc_err(
                        id,
                        -32602,
                        format!("Unknown or disallowed MCP tool: {tool_name}"),
                    );
                }
            };

            rpc_ok(id, mcp_tool_wrap(payload))
        }
        _ => rpc_err(id, -32601, format!("Method not found: {method}")),
    }
}

// ---------------------------------------------------------------------------
// 4. Chrome Extension Relay & Obscura Cookie Sync
// ---------------------------------------------------------------------------

/// Enqueue an allowlisted Chrome extension (`awconnect`) relay command.
#[allow(dead_code)]
pub fn chrome_enqueue(cp: &ControlPlaneState, action: &str, args: Value) -> Value {
    let clean = action.trim();
    if !ALLOWED_CHROME_ACTIONS.contains(&clean) {
        return json!({
            "ok": false,
            "error": format!("chrome action not allowed: {clean}"),
        });
    }
    if let Ok(mut guard) = cp.inner.lock() {
        if guard.chrome_queue.len() >= CHROME_QUEUE_CAP {
            return json!({
                "ok": false,
                "error": "chrome_queue_full",
            });
        }
        let id = guard.next_chrome_id;
        guard.next_chrome_id = guard.next_chrome_id.saturating_add(1);
        let id_str = id.to_string();
        let req = json!({
            "id": id_str,
            "action": clean,
            "args": if args.is_object() { args } else { json!({}) },
            "enqueuedAt": now_unix(),
        });
        guard.chrome_queue.push(req);
        json!({ "ok": true, "id": id_str, "action": clean })
    } else {
        json!({ "ok": false, "error": "state_lock_poisoned" })
    }
}

/// Return connection and queue status for the Chrome extension relay (`GET /chrome/status`).
pub fn chrome_status(cp: &ControlPlaneState) -> Value {
    if let Ok(guard) = cp.inner.lock() {
        let now = now_unix();
        let connected = guard.last_chrome_poll_unix > 0
            && now.saturating_sub(guard.last_chrome_poll_unix) < CHROME_CONNECTED_WINDOW_SECS;
        json!({
            "ok": true,
            "connected": connected,
            "waiting": guard.chrome_queue.len(),
            "resultsCached": guard.chrome_results.len(),
            "lastPollAt": guard.last_chrome_poll_unix,
        })
    } else {
        json!({
            "ok": false,
            "connected": false,
            "waiting": 0,
            "resultsCached": 0,
            "lastPollAt": 0,
        })
    }
}

/// Pop the next queued Chrome extension command (`GET /chrome/next` or `POST /chrome/next`).
pub fn chrome_next(cp: &ControlPlaneState) -> Value {
    if let Ok(mut guard) = cp.inner.lock() {
        guard.last_chrome_poll_unix = now_unix();
        if !guard.chrome_queue.is_empty() {
            let item = guard.chrome_queue.remove(0);
            return json!({
                "ok": true,
                "hasWork": true,
                "id": item.get("id").cloned().unwrap_or(Value::Null),
                "action": item.get("action").cloned().unwrap_or(Value::Null),
                "args": item.get("args").cloned().unwrap_or_else(|| json!({})),
                "command": item,
            });
        }
        json!({
            "ok": true,
            "hasWork": false,
            "command": Value::Null,
        })
    } else {
        json!({ "ok": false, "hasWork": false, "error": "state_lock_poisoned" })
    }
}

/// Record a Chrome extension relay result (`POST /chrome/result`).
pub fn chrome_result(cp: &ControlPlaneState, body: &Value) -> Value {
    let id = match body.get("id") {
        Some(Value::String(s)) => s.trim().to_string(),
        Some(Value::Number(n)) => n.to_string(),
        _ => String::new(),
    };
    if id.is_empty() {
        return json!({ "ok": false, "accepted": false, "error": "missing_id" });
    }
    let result_val = body.get("result").cloned().unwrap_or_else(|| body.clone());
    if let Ok(mut guard) = cp.inner.lock() {
        guard.last_chrome_poll_unix = now_unix();
        if guard.chrome_results.len() >= CHROME_RESULTS_CAP && !guard.chrome_results.contains_key(&id) {
            if let Some(evict_key) = guard.chrome_results.keys().next().cloned() {
                guard.chrome_results.remove(&evict_key);
            }
        }
        guard.chrome_results.insert(id.clone(), result_val.clone());
    } else {
        return json!({ "ok": false, "accepted": false, "error": "state_lock_poisoned" });
    }
    cp.push_event("chrome_result", json!({ "id": id, "result": result_val }));
    json!({ "ok": true, "accepted": true, "id": id })
}

fn domain_matches(candidate: &str, target: &str) -> bool {
    let cand = candidate.trim().trim_start_matches('.').to_ascii_lowercase();
    let want = target.trim().trim_start_matches('.').to_ascii_lowercase();
    if cand.is_empty() || want.is_empty() {
        return false;
    }
    cand == want || cand.ends_with(&format!(".{want}"))
}

fn normalize_same_site(raw: Option<&str>) -> &'static str {
    match raw.map(|s| s.trim().to_ascii_lowercase()).as_deref() {
        Some("none") | Some("no_restriction") => "None",
        Some("strict") => "Strict",
        _ => "Lax",
    }
}

fn normalize_kv_pairs(val: Option<&Value>) -> Vec<Value> {
    let Some(v) = val else {
        return Vec::new();
    };
    let mut out = Vec::new();
    if let Some(arr) = v.as_array() {
        for item in arr {
            if let Some(pair) = item.as_array() {
                if pair.len() == 2 {
                    let k = pair[0].as_str().unwrap_or("");
                    let val_s = pair[1].as_str().unwrap_or("");
                    if !k.is_empty() {
                        out.push(json!([k, val_s]));
                    }
                }
            } else if let Some(obj) = item.as_object() {
                if let Some(name) = obj.get("name").and_then(|x| x.as_str()) {
                    let val_s = obj.get("value").and_then(|x| x.as_str()).unwrap_or("");
                    out.push(json!([name, val_s]));
                }
            }
        }
    } else if let Some(obj) = v.as_object() {
        for (k, val_v) in obj {
            let val_s = val_v.as_str().unwrap_or("");
            out.push(json!([k, val_s]));
        }
    }
    out
}

fn extract_origin_host(origin: &str) -> &str {
    let without_scheme = origin
        .split_once("://")
        .map(|(_, rest)| rest)
        .unwrap_or(origin);
    let host_port = without_scheme.split('/').next().unwrap_or("");
    host_port.split(':').next().unwrap_or("")
}

/// Normalize Chrome extension / Playwright cookie payloads into Obscura's `browser_set_storage_state` schema.
pub fn normalize_chrome_cookies(body: &Value) -> Result<Value, String> {
    let domain_filter = body
        .get("domainFilter")
        .or_else(|| body.get("domain"))
        .and_then(|x| x.as_str())
        .unwrap_or("")
        .trim();

    let (raw_cookies, raw_origins) = if let Some(arr) = body.as_array() {
        (arr.as_slice(), &[][..])
    } else if let Some(obj) = body.as_object() {
        let inner = match obj.get("state").and_then(|x| x.as_object()) {
            Some(st) if !obj.get("cookies").map(|c| c.is_array()).unwrap_or(false) => st,
            _ => obj,
        };
        let cookies_slice = inner
            .get("cookies")
            .and_then(|x| x.as_array())
            .map(|v| v.as_slice())
            .unwrap_or(&[]);
        let origins_slice = inner
            .get("origins")
            .and_then(|x| x.as_array())
            .map(|v| v.as_slice())
            .unwrap_or(&[]);
        (cookies_slice, origins_slice)
    } else {
        return Err("storage state must be a JSON object or cookie array".to_string());
    };

    let mut cookies = Vec::new();
    for c in raw_cookies.iter().take(MAX_NORMALIZED_COOKIES) {
        let Some(obj) = c.as_object() else { continue };
        let name = obj
            .get("name")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .trim();
        let domain = obj
            .get("domain")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .trim();
        if name.is_empty() || domain.is_empty() {
            continue;
        }
        if !domain_filter.is_empty() && !domain_matches(domain, domain_filter) {
            continue;
        }
        let value = obj.get("value").and_then(|x| x.as_str()).unwrap_or("");
        let path = obj.get("path").and_then(|x| x.as_str()).unwrap_or("/");
        let secure = obj.get("secure").and_then(|x| x.as_bool()).unwrap_or(true);
        let http_only = obj
            .get("http_only")
            .or_else(|| obj.get("httpOnly"))
            .and_then(|x| x.as_bool())
            .unwrap_or(false);
        let same_site = normalize_same_site(
            obj.get("same_site")
                .or_else(|| obj.get("sameSite"))
                .and_then(|x| x.as_str()),
        );
        let expires = obj
            .get("expires")
            .or_else(|| obj.get("expirationDate"))
            .and_then(|x| x.as_f64())
            .filter(|n| n.is_finite() && *n > 0.0)
            .map(|n| json!(n.floor() as i64))
            .unwrap_or(Value::Null);

        cookies.push(json!({
            "name": name,
            "value": value,
            "domain": domain,
            "path": if path.is_empty() { "/" } else { path },
            "secure": secure,
            "http_only": http_only,
            "same_site": same_site,
            "expires": expires,
        }));
    }

    let mut origins = Vec::new();
    for o in raw_origins.iter().take(MAX_NORMALIZED_ORIGINS) {
        let Some(obj) = o.as_object() else { continue };
        let origin = obj
            .get("origin")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .trim();
        if origin.is_empty() {
            continue;
        }
        if !domain_filter.is_empty() && !domain_matches(extract_origin_host(origin), domain_filter) {
            continue;
        }
        origins.push(json!({
            "origin": origin,
            "localStorage": normalize_kv_pairs(obj.get("localStorage")),
            "sessionStorage": normalize_kv_pairs(obj.get("sessionStorage")),
        }));
    }

    Ok(json!({
        "cookies": cookies,
        "origins": origins,
    }))
}

/// Normalize Chrome cookies/origins and forward to `browser_engines::obscura_sync_session`
/// (`POST /obscura/sync-from-chrome`).
pub fn obscura_sync_from_chrome(body: &Value) -> Value {
    let normalized = match normalize_chrome_cookies(body) {
        Ok(v) => v,
        Err(e) => {
            return json!({
                "ok": false,
                "error": e,
                "engine": "obscura",
            });
        }
    };
    let cookie_count = normalized
        .get("cookies")
        .and_then(|x| x.as_array())
        .map(|a| a.len())
        .unwrap_or(0);
    let origin_count = normalized
        .get("origins")
        .and_then(|x| x.as_array())
        .map(|a| a.len())
        .unwrap_or(0);

    if cookie_count == 0 && origin_count == 0 {
        return json!({
            "ok": false,
            "error": "no_matching_cookies_or_origins",
            "cookiesNormalized": 0,
            "originsNormalized": 0,
            "engine": "obscura",
        });
    }

    let mut res = browser_engines::obscura_sync_session(normalized);
    if let Some(obj) = res.as_object_mut() {
        obj.insert("cookiesNormalized".to_string(), json!(cookie_count));
        obj.insert("originsNormalized".to_string(), json!(origin_count));
    }
    res
}

// ---------------------------------------------------------------------------
// 5. Attention & Context Helpers
// ---------------------------------------------------------------------------

/// Summarize waiting decision cards requiring owner attention (`GET /needs-you`).
pub fn needs_you_summary(decisions: &Arc<Mutex<Vec<DecisionCard>>>) -> Value {
    let mut waiting: Vec<DecisionCard> = decisions
        .lock()
        .map(|list| {
            list.iter()
                .filter(|d| d.status == "waiting")
                .cloned()
                .collect()
        })
        .unwrap_or_default();

    waiting.sort_by(|a, b| {
        b.urgent
            .cmp(&a.urgent)
            .then_with(|| b.created_at.cmp(&a.created_at))
    });

    let urgent_count = waiting.iter().filter(|d| d.urgent).count();
    let items: Vec<Value> = waiting
        .iter()
        .map(|c| serde_json::to_value(c).unwrap_or_else(|_| json!({})))
        .collect();

    json!({
        "ok": true,
        "count": items.len(),
        "urgentCount": urgent_count,
        "needs_you": items,
        "decisions": items,
    })
}

/// Return current foreground window title via `win32_ops` or fall back to cached `active_context`
/// (`GET /orb/context`).
pub fn orb_context(cp: &ControlPlaneState) -> Value {
    let windows = win32_ops::list_open_windows();
    if let Some(arr) = windows.as_array() {
        if let Some(fg) = arr
            .iter()
            .find(|w| w.get("active").and_then(|x| x.as_bool()).unwrap_or(false))
        {
            let title = fg.get("title").and_then(|x| x.as_str()).unwrap_or("");
            let hwnd = fg.get("hwnd").and_then(|x| x.as_str()).unwrap_or("");
            let ctx = json!({
                "ok": true,
                "title": title,
                "hwnd": hwnd,
                "windowCount": arr.len(),
                "source": "win32",
                "updatedAt": now_unix(),
            });
            if let Ok(mut guard) = cp.inner.lock() {
                guard.active_context = ctx.clone();
            }
            return ctx;
        }
    }

    if let Ok(guard) = cp.inner.lock() {
        if !guard.active_context.is_null() {
            let mut cached = guard.active_context.clone();
            if let Some(obj) = cached.as_object_mut() {
                obj.entry("ok".to_string()).or_insert_with(|| json!(true));
                obj.entry("source".to_string())
                    .or_insert_with(|| json!("cached"));
            }
            return cached;
        }
    }

    json!({
        "ok": true,
        "title": "",
        "hwnd": "",
        "windowCount": 0,
        "source": "none",
        "updatedAt": now_unix(),
    })
}

// ---------------------------------------------------------------------------
// 6. Unit Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use crate::daemon::BrowserTabMeta;

    fn make_fixtures() -> (
        ControlPlaneState,
        Arc<Mutex<ShellState>>,
        Arc<Mutex<Vec<DecisionCard>>>,
        Arc<Mutex<BrowserApiState>>,
    ) {
        let cp = ControlPlaneState::new();
        let shell_state = Arc::new(Mutex::new(ShellState::default()));
        let decisions = Arc::new(Mutex::new(vec![
            DecisionCard {
                id: "dec-normal".to_string(),
                title: "Routine sync".to_string(),
                summary: "Approve routine sync".to_string(),
                agent: "aither".to_string(),
                status: "waiting".to_string(),
                urgent: false,
                facts: vec!["low risk".to_string()],
                options: vec![json!({ "key": "approve", "label": "Approve" })],
                recommend: "approve".to_string(),
                default_key: "approve".to_string(),
                created_at: 100,
                answer_key: None,
            },
            DecisionCard {
                id: "dec-urgent".to_string(),
                title: "Urgent gate".to_string(),
                summary: "Approve deploy".to_string(),
                agent: "forge".to_string(),
                status: "waiting".to_string(),
                urgent: true,
                facts: vec![],
                options: vec![],
                recommend: "".to_string(),
                default_key: "".to_string(),
                created_at: 200,
                answer_key: None,
            },
            DecisionCard {
                id: "dec-done".to_string(),
                title: "Already answered".to_string(),
                summary: "Done".to_string(),
                agent: "aither".to_string(),
                status: "answered".to_string(),
                urgent: true,
                facts: vec![],
                options: vec![],
                recommend: "".to_string(),
                default_key: "".to_string(),
                created_at: 300,
                answer_key: Some("yes".to_string()),
            },
        ]));
        let browser_state = Arc::new(Mutex::new(BrowserApiState {
            tabs: vec![BrowserTabMeta {
                id: 1,
                url: "https://app.aitherium.com/one".to_string(),
                title: "AitherOne".to_string(),
                profile: "human".to_string(),
            }],
            active_tab_id: 1,
            sidecar_open: false,
            pending_cmds: Vec::new(),
            sidecar_cap: String::new(),
        }));
        (cp, shell_state, decisions, browser_state)
    }

    #[test]
    fn sse_ring_buffer_caps_at_200_and_formats_frames() {
        let cp = ControlPlaneState::new();
        for i in 1..=250u64 {
            let id = cp.push_event("tick", json!({ "n": i }));
            assert_eq!(id, i);
        }

        let all = cp.events_since(0);
        assert_eq!(all.len(), SSE_RING_CAP);
        assert_eq!(all.first().unwrap().0, 51);
        assert_eq!(all.last().unwrap().0, 250);

        let tail = cp.events_since(248);
        assert_eq!(tail.len(), 2);
        assert_eq!(tail[0].0, 249);
        assert_eq!(tail[1].0, 250);

        // Sanitize CR/LF in event name to prevent SSE header injection
        let chunk = format_sse_chunk(250, "bad\r\nevent", &json!({ "ok": true }));
        assert!(chunk.starts_with("id: 250\nevent: badevent\ndata: "));
        assert!(chunk.ends_with("\n\n"));
    }

    #[test]
    fn command_bus_and_commands_run_dispatch_properly() {
        let (cp, _shell, _dec, browser) = make_fixtures();

        // Registry lists all canonical commands
        let list = list_commands();
        assert_eq!(list["ok"], true);
        let ids: Vec<&str> = list["commands"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|v| v.get("id").and_then(|s| s.as_str()))
            .collect();
        for required in [
            "radial.open",
            "launcher.open",
            "browser.open",
            "browser.agent-open",
            "chuzz.open",
            "obscura.start",
            "snip.region",
            "capture.studio",
            "terminal.open",
            "files.open",
            "voice.talk",
            "inbox.open",
            "settings.open",
            "mesh.open",
            "shell.zen",
            "shell.command",
            "shell.standard",
            "shell.sidecar",
            "display.mode.avatar",
            "display.mode.fairy",
            "display.mode.both",
            "display.mode.swarm",
            "audio.volume",
            "power.stay-awake",
            "power.lock",
            "power.sleep",
        ] {
            assert!(ids.contains(&required), "missing canonical command {required}");
        }

        // POST /commands/run for UI command enqueues to cp
        let r1 = handle_command_run(&cp, &browser, &json!({ "id": "radial.open", "arg": { "page": 1 } }));
        assert_eq!(r1["ok"], true);
        let drained = cp.drain_cmds();
        assert_eq!(drained.len(), 1);
        assert_eq!(drained[0]["cmd"], "radial.open");
        assert_eq!(drained[0]["arg"]["page"], 1);
        assert!(cp.drain_cmds().is_empty());

        // POST /cmd for browser.agent-open queues into browser_state
        let r2 = handle_command_run(
            &cp,
            &browser,
            &json!({ "cmd": "browser.agent-open", "url": "https://example.com" }),
        );
        assert_eq!(r2["ok"], true);
        assert_eq!(r2["profile"], "agent");
        {
            let b = browser.lock().unwrap();
            assert_eq!(b.pending_cmds.len(), 1);
            assert_eq!(b.pending_cmds[0]["profile"], "agent");
            assert_eq!(b.pending_cmds[0]["url"], "https://example.com");
        }

        // Reject javascript: URLs and unknown commands
        let bad_url = handle_command_run(
            &cp,
            &browser,
            &json!({ "id": "browser.open", "url": "javascript:alert(1)" }),
        );
        assert_eq!(bad_url["ok"], false);
        assert_eq!(bad_url["error"], "invalid_url");

        // Browser private/sidecar/close & awconnect status commands
        let priv_open = handle_command_run(&cp, &browser, &json!({ "id": "browser.private-open" }));
        assert_eq!(priv_open["ok"], true);
        assert_eq!(priv_open["profile"], "private");
        assert_eq!(priv_open["url"], "aither://start");

        let sc = handle_command_run(&cp, &browser, &json!({ "id": "browser.sidecar" }));
        assert_eq!(sc["ok"], true);

        let awc_st = handle_command_run(&cp, &browser, &json!({ "id": "awconnect.status" }));
        assert_eq!(awc_st["ok"], true);
        assert_eq!(awc_st["name"], "awconnect");

        let cc_open = handle_command_run(&cp, &browser, &json!({ "id": "command-center.open" }));
        assert_eq!(cc_open["ok"], true);
        assert_eq!(cc_open["queued"], true);

        let unknown = handle_command_run(&cp, &browser, &json!({ "id": "rm.rf.slash" }));
        assert_eq!(unknown["ok"], false);
        assert_eq!(unknown["error"], "unknown_command");
    }

    #[test]
    fn os_control_updates_state_and_blocks_injection() {
        let (cp, shell, _dec, _browser) = make_fixtures();

        let initial = handle_os_state(&shell);
        assert_eq!(initial["ok"], true);
        assert_eq!(initial["schema"], OS_CONTROL_SCHEMA);

        let res = handle_os_control(
            &cp,
            &shell,
            &json!({
                "layout": "command",
                "uiShell": "uprizeos",
                "stayAwake": true,
                "virtualDesktop": 2,
                "volume": "up",
                "launch": "browser"
            }),
        );
        assert_eq!(res["ok"], true);
        assert_eq!(res["state"]["layoutMode"], "command");
        assert_eq!(res["state"]["uiShell"], "uprizeos");
        assert_eq!(res["state"]["stayAwake"], true);

        let cmds = cp.drain_cmds();
        assert!(cmds.iter().any(|c| c["cmd"] == "shell.command"));
        assert!(cmds.iter().any(|c| c["cmd"] == "shell.set-ui-shell"));
        assert!(cmds.iter().any(|c| c["cmd"] == "power.stay-awake"));
        assert!(cmds.iter().any(|c| c["cmd"] == "browser.open"));

        // Reject invalid layout / tier / shell injection in app launch
        let bad_layout = handle_os_control(&cp, &shell, &json!({ "layout": "evil" }));
        assert_eq!(bad_layout["ok"], false);

        let bad_tier = handle_os_control(&cp, &shell, &json!({ "uiShell": "rootkit" }));
        assert_eq!(bad_tier["ok"], false);

        let inj = handle_os_control(
            &cp,
            &shell,
            &json!({ "launch": "calc.exe; powershell -enc AAAA" }),
        );
        assert_eq!(inj["ok"], false);
        assert_eq!(inj["error"], "invalid_app_target");
    }

    #[test]
    fn mcp_rpc_initialize_list_and_call_work_with_strict_allowlist() {
        let (cp, shell, decisions, browser) = make_fixtures();

        // initialize
        let init = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({ "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {} }),
        );
        assert_eq!(init["jsonrpc"], "2.0");
        assert_eq!(init["id"], 1);
        assert_eq!(init["result"]["protocolVersion"], "2024-11-05");
        assert_eq!(init["result"]["serverInfo"]["name"], "awdesk-shell");

        // tools/list
        let list = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({ "jsonrpc": "2.0", "id": 2, "method": "tools/list" }),
        );
        let tools: Vec<&str> = list["result"]["tools"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|t| t.get("name").and_then(|s| s.as_str()))
            .collect();
        for expected in [
            "desk_health",
            "desk_status",
            "desk_commands",
            "desk_run",
            "desk_decisions_list",
            "desk_browser_tabs",
            "desk_browser_open",
            "desk_obscura_call",
            "desk_chuzz_render",
            "desk_os_control",
        ] {
            assert!(tools.contains(&expected), "missing MCP tool {expected}");
        }

        // tools/call -> desk_health
        let health = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": { "name": "desk_health", "arguments": {} }
            }),
        );
        assert_eq!(health["result"]["isError"], false);
        assert_eq!(health["result"]["structuredContent"]["ok"], true);

        // tools/call -> desk_decisions_list (urgent sorted first, answered filtered out)
        let decs = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": { "name": "desk_decisions_list", "arguments": {} }
            }),
        );
        assert_eq!(decs["result"]["structuredContent"]["count"], 2);
        assert_eq!(decs["result"]["structuredContent"]["urgentCount"], 1);
        assert_eq!(
            decs["result"]["structuredContent"]["needs_you"][0]["id"],
            "dec-urgent"
        );

        // tools/call -> desk_browser_tabs & desk_browser_open
        let tabs = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": { "name": "desk_browser_tabs", "arguments": {} }
            }),
        );
        assert_eq!(tabs["result"]["structuredContent"]["count"], 1);

        let open_res = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {
                    "name": "desk_browser_open",
                    "arguments": { "url": "https://www.openaw.org", "profile": "private" }
                }
            }),
        );
        assert_eq!(open_res["result"]["isError"], false);
        assert_eq!(open_res["result"]["structuredContent"]["profile"], "private");

        // tools/call -> desk_os_control
        let osc = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": { "name": "desk_os_control", "arguments": { "layout": "zen" } }
            }),
        );
        assert_eq!(osc["result"]["isError"], false);
        assert_eq!(osc["result"]["structuredContent"]["state"]["layoutMode"], "zen");

        // tools/call -> desk_status, desk_commands, desk_run
        let status = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 71,
                "method": "tools/call",
                "params": { "name": "desk_status", "arguments": {} }
            }),
        );
        assert_eq!(status["result"]["isError"], false);
        assert_eq!(status["result"]["structuredContent"]["ok"], true);
        assert_eq!(status["result"]["structuredContent"]["needsYou"]["count"], 2);

        let cmds = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 72,
                "method": "tools/call",
                "params": { "name": "desk_commands", "arguments": {} }
            }),
        );
        assert_eq!(cmds["result"]["isError"], false);
        assert!(cmds["result"]["structuredContent"]["count"].as_u64().unwrap() >= 26);

        let run_res = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 73,
                "method": "tools/call",
                "params": { "name": "desk_run", "arguments": { "id": "inbox.open" } }
            }),
        );
        assert_eq!(run_res["result"]["isError"], false);
        assert_eq!(run_res["result"]["structuredContent"]["queued"], true);

        // Obscura allowlist and Chuzz URL scheme guard via MCP
        let bad_obs = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 74,
                "method": "tools/call",
                "params": { "name": "desk_obscura_call", "arguments": { "tool": "exec_cmd", "args": {} } }
            }),
        );
        assert_eq!(bad_obs["result"]["isError"], true);

        let bad_chuzz = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 75,
                "method": "tools/call",
                "params": { "name": "desk_chuzz_render", "arguments": { "url": "file:///etc/passwd" } }
            }),
        );
        assert_eq!(bad_chuzz["result"]["isError"], true);

        // Disallowed tool must return JSON-RPC -32602 error
        let denied = handle_mcp_rpc(
            &cp,
            &shell,
            &decisions,
            &browser,
            &json!({
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": { "name": "desk_exec_shell", "arguments": {} }
            }),
        );
        assert_eq!(denied["error"]["code"], -32602);
    }

    #[test]
    fn chrome_relay_cookie_normalization_and_orb_context_work() {
        let cp = ControlPlaneState::new();

        // Initially disconnected
        let st0 = chrome_status(&cp);
        assert_eq!(st0["connected"], false);
        assert_eq!(st0["waiting"], 0);

        // Enqueue allowlisted action & reject disallowed action
        assert_eq!(chrome_enqueue(&cp, "evil_exec", json!({}))["ok"], false);
        let enq = chrome_enqueue(&cp, "tabs", json!({}));
        assert_eq!(enq["ok"], true);
        let req_id = enq["id"].as_str().unwrap().to_string();

        // chrome_next pops FIFO and marks extension connected
        let next1 = chrome_next(&cp);
        assert_eq!(next1["hasWork"], true);
        assert_eq!(next1["id"], req_id);
        assert_eq!(next1["action"], "tabs");

        let st1 = chrome_status(&cp);
        assert_eq!(st1["connected"], true);
        assert_eq!(st1["waiting"], 0);

        // Second poll returns hasWork: false
        let next2 = chrome_next(&cp);
        assert_eq!(next2["hasWork"], false);

        // Record result
        let res = chrome_result(
            &cp,
            &json!({ "id": req_id, "result": { "ok": true, "tabs": [] } }),
        );
        assert_eq!(res["ok"], true);
        assert_eq!(res["accepted"], true);
        assert_eq!(chrome_status(&cp)["resultsCached"], 1);

        // Cookie normalization matches Obscura wire shape and filters by domain
        let norm = normalize_chrome_cookies(&json!({
            "domain": "x.com",
            "cookies": [
                {
                    "name": "auth_token",
                    "value": "tok123",
                    "domain": ".x.com",
                    "httpOnly": true,
                    "sameSite": "no_restriction",
                    "expirationDate": 1900000000.5
                },
                {
                    "name": "other",
                    "value": "skip",
                    "domain": "example.org"
                }
            ],
            "origins": [
                {
                    "origin": "https://x.com",
                    "localStorage": { "theme": "dark" }
                }
            ]
        }))
        .unwrap();
        assert_eq!(norm["cookies"].as_array().unwrap().len(), 1);
        assert_eq!(norm["cookies"][0]["http_only"], true);
        assert_eq!(norm["cookies"][0]["same_site"], "None");
        assert_eq!(norm["cookies"][0]["expires"], 1900000000);
        assert_eq!(norm["origins"].as_array().unwrap().len(), 1);

        // Empty cookie payload fails cleanly without network call
        let empty_sync = obscura_sync_from_chrome(&json!({ "cookies": [] }));
        assert_eq!(empty_sync["ok"], false);

        // Active context cache fallback
        cp.set_active_context(json!({ "title": "AitherOS Studio", "hwnd": "12345" }));
        let ctx = orb_context(&cp);
        assert_eq!(ctx["ok"], true);
        assert_eq!(ctx["title"], "AitherOS Studio");
    }
}
