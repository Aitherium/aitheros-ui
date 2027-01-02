/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Universal Multi-Protocol UI Host for Zero-Electron Rust `awdesk-shell` (v0.8.5):
//! - **A2UI v0.9 Basic + Extended JSONL** (`createSurface`, `updateComponents`, `updateDataModel`, `deleteSurface`)
//!   with two-way `/path` JSON Pointer bindings & action POST-back to `POST /api/ag-ui/action`
//! - **SEP-1865 MCP Apps (`ui://`)** strict sandboxed iframe (`sandbox="allow-scripts allow-forms allow-downloads"`,
//!   ZERO `allow-same-origin`) with JSON-RPC 2.0 `postMessage` bridge (`ui/initialize`,
//!   `ui/notifications/tool-result`, `tools/call`, `ui/update-model-context`, `ui/size-change`, `ui/open-link`)
//! - **`awkit` GenUI blocks** (`form`, `card`, `choice_chips`, `quiz_question`, `table`, `chart`, `wizard_step`, `progress`)
//! - **AG-UI v1 SSE** (`GET /api/ag-ui/stream`, `RUN_STARTED`, `STATE_SNAPSHOT`, RFC 6902 `STATE_DELTA`, `CUSTOM`, `RUN_FINISHED`)

use crate::daemon::now_unix;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, VecDeque};
use std::io::Read;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

pub const UI_SURFACES_CAP: usize = 64;
pub const AGUI_EVENTS_CAP: usize = 400;
pub const AGUI_ACTIONS_CAP: usize = 256;
pub const VALID_UI_PROTOCOLS: &[&str] = &["a2ui", "mcp_app", "awkit", "webapp"];

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UiSurface {
    pub id: String,
    pub title: String,
    pub protocol: String,
    pub payload: Value,
    pub state: Value,
    pub revision: u64,
    pub created_at: u64,
    pub updated_at: u64,
}

#[derive(Debug, Clone)]
pub struct AgUiStreamEvent {
    pub seq: u64,
    pub surface_id: String,
    pub frame: Value,
}

#[derive(Debug, Default)]
struct UiHostInner {
    surfaces: BTreeMap<String, UiSurface>,
    surface_order: VecDeque<String>,
    next_surface_seq: u64,
    events: VecDeque<AgUiStreamEvent>,
    next_event_seq: u64,
    actions: VecDeque<Value>,
    next_action_seq: u64,
}

/// Thread-safe in-memory surface store + AG-UI SSE event bus + user action ring buffer.
#[derive(Debug, Clone, Default)]
pub struct UiHostState {
    inner: Arc<Mutex<UiHostInner>>,
}

/// Validate and normalize a surface identifier (`[A-Za-z0-9._-]{1,64}`, zero path traversal).
pub fn sanitize_surface_id(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 64 {
        return None;
    }
    if trimmed.contains("..")
        || trimmed.starts_with('.')
        || !trimmed
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
    {
        return None;
    }
    Some(trimmed.to_string())
}

pub fn normalize_protocol(raw: Option<&str>, payload: &Value) -> Option<&'static str> {
    if let Some(p) = raw.map(|s| s.trim().to_ascii_lowercase()) {
        if !p.is_empty() && p != "auto" {
            return match p.as_str() {
                "a2ui" | "a2ui_v09" | "a2ui.v0_9" => Some("a2ui"),
                "mcp_app" | "mcp-app" | "mcp" | "sep-1865" | "mcp.ui_resource" => Some("mcp_app"),
                "awkit" | "awkit_genui" | "awkit.panel" | "genui" => Some("awkit"),
                "webapp" | "html" | "aither.webapp" => Some("webapp"),
                _ => None,
            };
        }
    }
    if payload.get("resourceUri").is_some()
        || payload
            .get("uri")
            .and_then(|v| v.as_str())
            .map(|u| u.starts_with("ui://"))
            .unwrap_or(false)
    {
        return Some("mcp_app");
    }
    if payload.get("jsonl").is_some()
        || payload.get("messages").is_some()
        || payload.get("components").is_some()
    {
        return Some("a2ui");
    }
    if payload.get("blocks").is_some() || payload.get("schema").is_some() {
        return Some("awkit");
    }
    if payload.get("html").is_some() {
        return Some("webapp");
    }
    Some("a2ui")
}

pub fn custom_event_name_for_protocol(protocol: &str) -> &'static str {
    match protocol {
        "a2ui" => "a2ui.v0_9",
        "mcp_app" => "mcp.ui_resource",
        "awkit" => "awkit.panel",
        _ => "aither.webapp",
    }
}

/// Advertise AG-UI v1, A2UI v0.9 Basic+Extended, SEP-1865 MCP Apps, and `awkit` GenUI capabilities.
pub fn capabilities_json() -> Value {
    json!({
        "ok": true,
        "service": "awdesk-shell",
        "runtime": "rust-wry",
        "version": env!("CARGO_PKG_VERSION"),
        "hostUrl": "/aither-page/ui-host",
        "command": "browser.open_ui_app",
        "protocols": {
            "a2ui": {
                "supported": true,
                "version": "0.9",
                "dialects": ["basic", "extended"],
                "jsonl": true,
                "twoWayBinding": true,
                "customEvent": "a2ui.v0_9"
            },
            "mcpApps": {
                "supported": true,
                "spec": "SEP-1865",
                "scheme": "ui://",
                "sandbox": "allow-scripts allow-forms allow-downloads",
                "allowSameOrigin": false,
                "jsonRpc": "2.0",
                "methods": [
                    "ui/initialize",
                    "ui/notifications/tool-result",
                    "tools/call",
                    "ui/update-model-context",
                    "ui/size-change",
                    "ui/open-link"
                ],
                "customEvent": "mcp.ui_resource"
            },
            "awkit": {
                "supported": true,
                "version": "1.0",
                "components": [
                    "form",
                    "card",
                    "choice_chips",
                    "quiz_question",
                    "table",
                    "chart",
                    "wizard_step",
                    "progress"
                ],
                "customEvent": "awkit.panel"
            },
            "agUi": {
                "supported": true,
                "version": "1.0",
                "transport": "sse",
                "stream": "/api/ag-ui/stream",
                "action": "/api/ag-ui/action",
                "actions": "/api/ag-ui/actions",
                "surfaces": "/api/ui/surfaces",
                "patchStandard": "RFC-6902",
                "events": [
                    "RUN_STARTED",
                    "STATE_SNAPSHOT",
                    "STATE_DELTA",
                    "CUSTOM",
                    "RUN_FINISHED"
                ]
            }
        }
    })
}

fn decode_pointer_segment(seg: &str) -> Result<String, String> {
    let mut out = String::with_capacity(seg.len());
    let mut chars = seg.chars();
    while let Some(c) = chars.next() {
        if c == '~' {
            match chars.next() {
                Some('0') => out.push('~'),
                Some('1') => out.push('/'),
                _ => return Err(format!("invalid JSON pointer escape in segment '{seg}'")),
            }
        } else {
            out.push(c);
        }
    }
    if matches!(out.as_str(), "__proto__" | "constructor" | "prototype") {
        return Err(format!("forbidden JSON pointer key '{out}'"));
    }
    Ok(out)
}

fn parse_json_pointer(path: &str) -> Result<Vec<String>, String> {
    if path.is_empty() {
        return Ok(Vec::new());
    }
    if !path.starts_with('/') {
        return Err(format!("JSON pointer must start with '/': '{path}'"));
    }
    path[1..]
        .split('/')
        .map(decode_pointer_segment)
        .collect()
}

fn apply_single_patch_op(doc: &mut Value, op_val: &Value) -> Result<(), String> {
    let obj = op_val
        .as_object()
        .ok_or_else(|| "patch operation must be an object".to_string())?;
    let op = obj
        .get("op")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "patch operation missing string 'op'".to_string())?;
    if !matches!(op, "add" | "replace" | "remove") {
        return Err(format!("unsupported JSON Patch op '{op}' (expected add|replace|remove)"));
    }
    let path = obj
        .get("path")
        .and_then(|v| v.as_str())
        .ok_or_else(|| "patch operation missing string 'path'".to_string())?;
    let segments = parse_json_pointer(path)?;

    if segments.is_empty() {
        return match op {
            "add" | "replace" => {
                let val = obj
                    .get("value")
                    .ok_or_else(|| format!("patch op '{op}' missing 'value'"))?;
                *doc = val.clone();
                Ok(())
            }
            "remove" => Err("cannot remove document root".to_string()),
            _ => unreachable!(),
        };
    }

    let (parent_segs, last_key) = (&segments[..segments.len() - 1], &segments[segments.len() - 1]);
    let mut cur = doc;
    for seg in parent_segs {
        match cur {
            Value::Object(map) => {
                cur = map
                    .get_mut(seg)
                    .ok_or_else(|| format!("missing parent object key '{seg}'"))?;
            }
            Value::Array(arr) => {
                let idx = seg
                    .parse::<usize>()
                    .map_err(|_| format!("invalid array index '{seg}'"))?;
                cur = arr
                    .get_mut(idx)
                    .ok_or_else(|| format!("array index {idx} out of bounds"))?;
            }
            _ => return Err(format!("cannot traverse non-container at '{seg}'")),
        }
    }

    match op {
        "add" => {
            let val = obj
                .get("value")
                .ok_or_else(|| "patch op 'add' missing 'value'".to_string())?
                .clone();
            match cur {
                Value::Object(map) => {
                    map.insert(last_key.clone(), val);
                    Ok(())
                }
                Value::Array(arr) => {
                    if last_key == "-" {
                        arr.push(val);
                        Ok(())
                    } else {
                        let idx = last_key
                            .parse::<usize>()
                            .map_err(|_| format!("invalid array index '{last_key}'"))?;
                        if idx > arr.len() {
                            return Err(format!("array add index {idx} > len {}", arr.len()));
                        }
                        arr.insert(idx, val);
                        Ok(())
                    }
                }
                _ => Err("cannot add into non-container target".to_string()),
            }
        }
        "replace" => {
            let val = obj
                .get("value")
                .ok_or_else(|| "patch op 'replace' missing 'value'".to_string())?
                .clone();
            match cur {
                Value::Object(map) => {
                    if !map.contains_key(last_key) {
                        return Err(format!("cannot replace missing key '{last_key}'"));
                    }
                    map.insert(last_key.clone(), val);
                    Ok(())
                }
                Value::Array(arr) => {
                    let idx = last_key
                        .parse::<usize>()
                        .map_err(|_| format!("invalid array index '{last_key}'"))?;
                    if idx >= arr.len() {
                        return Err(format!("array replace index {idx} out of bounds"));
                    }
                    arr[idx] = val;
                    Ok(())
                }
                _ => Err("cannot replace in non-container target".to_string()),
            }
        }
        "remove" => match cur {
            Value::Object(map) => {
                if map.remove(last_key).is_none() {
                    return Err(format!("cannot remove missing key '{last_key}'"));
                }
                Ok(())
            }
            Value::Array(arr) => {
                let idx = last_key
                    .parse::<usize>()
                    .map_err(|_| format!("invalid array index '{last_key}'"))?;
                if idx >= arr.len() {
                    return Err(format!("array remove index {idx} out of bounds"));
                }
                arr.remove(idx);
                Ok(())
            }
            _ => Err("cannot remove from non-container target".to_string()),
        },
        _ => unreachable!(),
    }
}

/// Atomically validate and apply RFC 6902 JSON Patch (`add` | `replace` | `remove`) operations.
pub fn apply_rfc6902_patch(doc: &mut Value, ops: &[Value]) -> Result<(), String> {
    if ops.len() > 256 {
        return Err("too many patch operations (max 256)".to_string());
    }
    let mut candidate = doc.clone();
    for op in ops {
        apply_single_patch_op(&mut candidate, op)?;
    }
    *doc = candidate;
    Ok(())
}

impl UiHostState {
    pub fn new() -> Self {
        Self::default()
    }

    fn push_event_locked(inner: &mut UiHostInner, surface_id: &str, frame: Value) -> u64 {
        inner.next_event_seq = inner.next_event_seq.saturating_add(1);
        let seq = inner.next_event_seq;
        inner.events.push_back(AgUiStreamEvent {
            seq,
            surface_id: surface_id.to_string(),
            frame,
        });
        while inner.events.len() > AGUI_EVENTS_CAP {
            inner.events.pop_front();
        }
        seq
    }

    /// Create or update a UI surface and broadcast `STATE_SNAPSHOT` + `CUSTOM` AG-UI events.
    pub fn upsert_surface(&self, body: &Value) -> Result<UiSurface, String> {
        let obj = body
            .as_object()
            .ok_or_else(|| "surface payload must be a JSON object".to_string())?;
        let payload = obj
            .get("payload")
            .cloned()
            .unwrap_or_else(|| Value::Object(serde_json::Map::new()));
        let protocol = normalize_protocol(
            obj.get("protocol").and_then(|v| v.as_str()),
            &payload,
        )
        .ok_or_else(|| {
            format!(
                "invalid protocol (expected one of: {})",
                VALID_UI_PROTOCOLS.join(", ")
            )
        })?;

        let state = obj
            .get("state")
            .cloned()
            .unwrap_or_else(|| json!({}));
        let now = now_unix();

        let mut guard = self
            .inner
            .lock()
            .map_err(|_| "ui_host state lock poisoned".to_string())?;

        let id = if let Some(raw_id) = obj.get("id").and_then(|v| v.as_str()) {
            sanitize_surface_id(raw_id)
                .ok_or_else(|| "invalid surface id (use [A-Za-z0-9._-], max 64 chars)".to_string())?
        } else {
            guard.next_surface_seq = guard.next_surface_seq.saturating_add(1);
            format!("surface-{}-{}", now, guard.next_surface_seq)
        };

        let title = obj
            .get("title")
            .and_then(|v| v.as_str())
            .map(|s| s.trim())
            .filter(|s| !s.is_empty())
            .map(|s| s.chars().take(120).collect::<String>())
            .unwrap_or_else(|| id.clone());

        let (created_at, revision) = if let Some(prev) = guard.surfaces.get(&id) {
            (prev.created_at, prev.revision.saturating_add(1))
        } else {
            (now, 1)
        };

        let surf = UiSurface {
            id: id.clone(),
            title,
            protocol: protocol.to_string(),
            payload,
            state,
            revision,
            created_at,
            updated_at: now,
        };

        if !guard.surfaces.contains_key(&id) {
            guard.surface_order.push_back(id.clone());
            while guard.surface_order.len() > UI_SURFACES_CAP {
                if let Some(evict) = guard.surface_order.pop_front() {
                    guard.surfaces.remove(&evict);
                }
            }
        }
        guard.surfaces.insert(id.clone(), surf.clone());

        Self::push_event_locked(
            &mut guard,
            &id,
            json!({
                "type": "STATE_SNAPSHOT",
                "surfaceId": id,
                "snapshot": surf.state,
                "revision": surf.revision,
                "timestamp": now,
            }),
        );
        Self::push_event_locked(
            &mut guard,
            &id,
            json!({
                "type": "CUSTOM",
                "surfaceId": id,
                "name": custom_event_name_for_protocol(&surf.protocol),
                "value": {
                    "id": surf.id,
                    "title": surf.title,
                    "protocol": surf.protocol,
                    "payload": surf.payload,
                    "state": surf.state,
                    "revision": surf.revision,
                },
                "timestamp": now,
            }),
        );

        Ok(surf)
    }

    pub fn list_surfaces(&self) -> Vec<UiSurface> {
        let Ok(guard) = self.inner.lock() else {
            return Vec::new();
        };
        guard.surfaces.values().cloned().collect()
    }

    pub fn get_surface(&self, id: &str) -> Option<UiSurface> {
        let clean = sanitize_surface_id(id)?;
        let guard = self.inner.lock().ok()?;
        guard.surfaces.get(&clean).cloned()
    }

    /// Validate & apply RFC 6902 JSON Patch (`add|replace|remove`) to surface state and broadcast `STATE_DELTA`.
    pub fn patch_surface(&self, id: &str, ops: &[Value]) -> Result<UiSurface, (u16, String)> {
        let clean = sanitize_surface_id(id)
            .ok_or_else(|| (400, "invalid surface id".to_string()))?;
        let mut guard = self
            .inner
            .lock()
            .map_err(|_| (500, "ui_host state lock poisoned".to_string()))?;
        let Some(surf) = guard.surfaces.get_mut(&clean) else {
            return Err((404, "surface_not_found".to_string()));
        };
        apply_rfc6902_patch(&mut surf.state, ops).map_err(|e| (400, e))?;
        let now = now_unix();
        surf.revision = surf.revision.saturating_add(1);
        surf.updated_at = now;
        let updated = surf.clone();

        Self::push_event_locked(
            &mut guard,
            &clean,
            json!({
                "type": "STATE_DELTA",
                "surfaceId": clean,
                "delta": ops,
                "revision": updated.revision,
                "timestamp": now,
            }),
        );

        Ok(updated)
    }

    /// Record a user UI action (A2UI action, `awkit` submit/choice, or SEP-1865 `tools/call`).
    pub fn record_action(&self, body: &Value) -> Result<Value, String> {
        let obj = body
            .as_object()
            .ok_or_else(|| "action body must be a JSON object".to_string())?;
        let surface_id = obj
            .get("surfaceId")
            .or_else(|| obj.get("surface_id"))
            .and_then(|v| v.as_str())
            .and_then(sanitize_surface_id)
            .unwrap_or_else(|| "default".to_string());
        let action_name = obj
            .get("action")
            .or_else(|| obj.get("name"))
            .or_else(|| obj.get("method"))
            .and_then(|v| v.as_str())
            .map(|s| s.trim())
            .filter(|s| !s.is_empty())
            .ok_or_else(|| "action body missing 'action' or 'method'".to_string())?
            .chars()
            .take(128)
            .collect::<String>();
        let method = obj
            .get("method")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().chars().take(64).collect::<String>())
            .unwrap_or_else(|| "ui/action".to_string());
        let payload = obj
            .get("payload")
            .or_else(|| obj.get("params"))
            .or_else(|| obj.get("context"))
            .cloned()
            .unwrap_or_else(|| json!({}));
        let now = now_unix();

        let mut guard = self
            .inner
            .lock()
            .map_err(|_| "ui_host state lock poisoned".to_string())?;

        // Apply optional RFC 6902 statePatch / dataPatch atomically if the surface exists
        if let Some(patch_ops) = obj
            .get("statePatch")
            .or_else(|| obj.get("delta"))
            .and_then(|v| v.as_array())
        {
            if let Some(surf) = guard.surfaces.get_mut(&surface_id) {
                if apply_rfc6902_patch(&mut surf.state, patch_ops).is_ok() {
                    surf.revision = surf.revision.saturating_add(1);
                    surf.updated_at = now;
                    let rev = surf.revision;
                    Self::push_event_locked(
                        &mut guard,
                        &surface_id,
                        json!({
                            "type": "STATE_DELTA",
                            "surfaceId": surface_id,
                            "delta": patch_ops,
                            "revision": rev,
                            "timestamp": now,
                        }),
                    );
                }
            }
        }

        guard.next_action_seq = guard.next_action_seq.saturating_add(1);
        let id = guard.next_action_seq;
        let entry = json!({
            "id": id,
            "surfaceId": surface_id,
            "action": action_name,
            "method": method,
            "payload": payload,
            "timestamp": now,
        });
        guard.actions.push_back(entry.clone());
        while guard.actions.len() > AGUI_ACTIONS_CAP {
            guard.actions.pop_front();
        }
        Self::push_event_locked(
            &mut guard,
            &surface_id,
            json!({
                "type": "CUSTOM",
                "surfaceId": surface_id,
                "name": "ag_ui.action",
                "value": entry,
                "timestamp": now,
            }),
        );
        Ok(entry)
    }

    pub fn list_actions(&self, surface_id: Option<&str>, since: u64) -> Vec<Value> {
        let filter = surface_id.and_then(sanitize_surface_id);
        let Ok(guard) = self.inner.lock() else {
            return Vec::new();
        };
        guard
            .actions
            .iter()
            .filter(|a| {
                let id_ok = a.get("id").and_then(|v| v.as_u64()).unwrap_or(0) > since;
                let surf_ok = match &filter {
                    Some(sid) => a.get("surfaceId").and_then(|v| v.as_str()) == Some(sid.as_str()),
                    None => true,
                };
                id_ok && surf_ok
            })
            .cloned()
            .collect()
    }

    pub fn events_since(&self, surface_id: Option<&str>, since_seq: u64) -> Vec<AgUiStreamEvent> {
        let Ok(guard) = self.inner.lock() else {
            return Vec::new();
        };
        guard
            .events
            .iter()
            .filter(|e| {
                e.seq > since_seq
                    && match surface_id {
                        Some(sid) if !sid.is_empty() => e.surface_id == sid,
                        _ => true,
                    }
            })
            .cloned()
            .collect()
    }

    pub fn latest_event_seq(&self) -> u64 {
        self.inner
            .lock()
            .map(|g| g.next_event_seq)
            .unwrap_or(0)
    }
}

pub fn format_agui_sse_frame(seq: Option<u64>, frame: &Value) -> String {
    let payload = serde_json::to_string(frame).unwrap_or_else(|_| "{}".to_string());
    if let Some(id) = seq {
        format!("id: {id}\ndata: {payload}\n\n")
    } else {
        format!("data: {payload}\n\n")
    }
}

/// Compliant `text/event-stream` SSE reader for `GET /api/ag-ui/stream`.
pub struct AgUiSseReader {
    host: UiHostState,
    surface_id: Option<String>,
    last_seq: u64,
    oneshot: bool,
    buf: Vec<u8>,
    pos: usize,
    started: Instant,
    last_ping: Instant,
    sent_initial: bool,
    done: bool,
}

impl AgUiSseReader {
    pub fn new(host: UiHostState, surface_id: Option<String>, last_seq: u64, oneshot: bool) -> Self {
        let now = Instant::now();
        Self {
            host,
            surface_id,
            last_seq,
            oneshot,
            buf: Vec::new(),
            pos: 0,
            started: now,
            last_ping: now,
            sent_initial: false,
            done: false,
        }
    }
}

impl Read for AgUiSseReader {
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
            let ts = now_unix();
            let sid_str = self.surface_id.as_deref().unwrap_or("");
            let mut chunk = String::from(": awdesk-shell ag-ui sse\n\n");
            chunk.push_str(&format_agui_sse_frame(
                None,
                &json!({
                    "type": "RUN_STARTED",
                    "threadId": if sid_str.is_empty() { "awdesk-ui-host" } else { sid_str },
                    "runId": format!("run-{ts}"),
                    "surfaceId": sid_str,
                    "timestamp": ts,
                }),
            ));

            // Hydrate existing surface immediately when connecting fresh (last_seq == 0)
            if self.last_seq == 0 && !sid_str.is_empty() {
                if let Some(surf) = self.host.get_surface(sid_str) {
                    let cur_seq = self.host.latest_event_seq();
                    chunk.push_str(&format_agui_sse_frame(
                        Some(cur_seq),
                        &json!({
                            "type": "STATE_SNAPSHOT",
                            "surfaceId": surf.id,
                            "snapshot": surf.state,
                            "revision": surf.revision,
                            "timestamp": surf.updated_at,
                        }),
                    ));
                    chunk.push_str(&format_agui_sse_frame(
                        Some(cur_seq),
                        &json!({
                            "type": "CUSTOM",
                            "surfaceId": surf.id,
                            "name": custom_event_name_for_protocol(&surf.protocol),
                            "value": {
                                "id": surf.id,
                                "title": surf.title,
                                "protocol": surf.protocol,
                                "payload": surf.payload,
                                "state": surf.state,
                                "revision": surf.revision,
                            },
                            "timestamp": surf.updated_at,
                        }),
                    ));
                    self.last_seq = cur_seq;
                }
            } else {
                let evs = self.host.events_since(self.surface_id.as_deref(), self.last_seq);
                for ev in evs {
                    self.last_seq = ev.seq;
                    chunk.push_str(&format_agui_sse_frame(Some(ev.seq), &ev.frame));
                }
            }

            if self.oneshot {
                chunk.push_str(&format_agui_sse_frame(
                    None,
                    &json!({
                        "type": "RUN_FINISHED",
                        "threadId": if sid_str.is_empty() { "awdesk-ui-host" } else { sid_str },
                        "runId": format!("run-{ts}"),
                        "timestamp": now_unix(),
                    }),
                ));
                self.done = true;
            }
            self.buf = chunk.into_bytes();
            self.pos = 0;
            return self.read(out);
        }

        while self.started.elapsed() < Duration::from_secs(30) {
            let evs = self.host.events_since(self.surface_id.as_deref(), self.last_seq);
            if !evs.is_empty() {
                let mut chunk = String::new();
                for ev in evs {
                    self.last_seq = ev.seq;
                    chunk.push_str(&format_agui_sse_frame(Some(ev.seq), &ev.frame));
                }
                self.buf = chunk.into_bytes();
                self.pos = 0;
                return self.read(out);
            }
            if self.last_ping.elapsed() >= Duration::from_secs(10) {
                self.last_ping = Instant::now();
                self.buf = b": ping\n\n".to_vec();
                self.pos = 0;
                return self.read(out);
            }
            thread::sleep(Duration::from_millis(80));
        }

        self.done = true;
        Ok(0)
    }
}

/// Render the embedded Obsidian DarkGlass Universal UI Host page (`GET /aither-page/ui-host?id=<id>`).
pub fn render_ui_host_page(port: u16, initial_surface_id: &str) -> String {
    let clean_id = sanitize_surface_id(initial_surface_id).unwrap_or_default();
    let initial_id_json = serde_json::to_string(&clean_id).unwrap_or_else(|_| "\"\"".to_string());
    UI_HOST_HTML_TEMPLATE
        .replace("__PORT__", &port.to_string())
        .replace("__INITIAL_SURFACE_ID__", &initial_id_json)
}

const UI_HOST_HTML_TEMPLATE: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'self' http://127.0.0.1:*; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self' http://127.0.0.1:*; img-src 'self' data: blob: https:; frame-src about: blob: data:;">
<title>AitherOS Universal UI Host</title>
<style>
:root{--bg:#07080b;--surface:#0e1118;--elev:#141925;--border:rgba(255,255,255,0.09);--fg:#e8edf5;--muted:#8b97b1;--accent:#38bdf8;--violet:#a78bfa;--ok:#34d399;--warn:#fbbf24;--err:#f87171;--radius:10px;--mono:'JetBrains Mono',ui-monospace,monospace;--sans:'Inter',system-ui,-apple-system,sans-serif;}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--fg);font:14px/1.45 var(--sans);overflow:hidden}
.shell{display:flex;flex-direction:column;height:100vh}
.bar{display:flex;align-items:center;gap:10px;padding:10px 14px;background:var(--surface);border-bottom:1px solid var(--border);flex-shrink:0}
.brand{font-weight:700;letter-spacing:0.02em;color:var(--fg)}
.badge{padding:2px 8px;border-radius:999px;font:600 11px/1.5 var(--mono);border:1px solid var(--border);background:var(--elev);color:var(--accent)}
.badge.ok{color:var(--ok);border-color:rgba(52,211,153,0.35)}
.badge.warn{color:var(--warn);border-color:rgba(251,191,36,0.35)}
.spacer{flex:1}
select,button,input,textarea{background:var(--elev);color:var(--fg);border:1px solid var(--border);border-radius:8px;padding:6px 10px;font:13px/1.3 var(--sans)}
button{cursor:pointer;font-weight:600}
button:hover{border-color:var(--accent)}
button.primary{background:rgba(56,189,248,0.16);border-color:rgba(56,189,248,0.45);color:#fff}
.main{flex:1;min-height:0;display:flex;overflow:hidden}
.stage{flex:1;min-width:0;overflow:auto;padding:16px}
.inspector{width:320px;border-left:1px solid var(--border);background:var(--surface);padding:12px;overflow:auto;font:12px/1.4 var(--mono);display:none}
.inspector.open{display:block}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:14px;margin-bottom:12px}
.col{display:flex;flex-direction:column;gap:10px}
.row{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
.field{display:flex;flex-direction:column;gap:4px;min-width:180px}
.field label{font-size:12px;color:var(--muted)}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{padding:5px 11px;border-radius:999px;border:1px solid var(--border);background:var(--elev);cursor:pointer;font-size:12px}
.chip.active{border-color:var(--accent);background:rgba(56,189,248,0.18);color:#fff}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid var(--border)}
th{color:var(--muted);font-weight:600}
.prog{height:8px;border-radius:999px;background:rgba(255,255,255,0.08);overflow:hidden}
.prog>div{height:100%;background:linear-gradient(90deg,var(--accent),var(--violet))}
.mcp-frame{width:100%;min-height:420px;border:1px solid var(--border);border-radius:var(--radius);background:#090b10}
.empty{max-width:620px;margin:48px auto;text-align:center;color:var(--muted)}
.empty h2{color:var(--fg);margin:0 0 8px}
pre.code{background:#090b10;border:1px solid var(--border);border-radius:8px;padding:10px;overflow:auto;font:12px/1.45 var(--mono)}
.kanban{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.kcol{background:var(--elev);border:1px solid var(--border);border-radius:8px;padding:10px}
.kcol h4{margin:0 0 8px;font-size:12px;color:var(--muted);text-transform:uppercase}
</style>
</head>
<body>
<div class="shell">
  <header class="bar">
    <span class="brand" id="ui-title">AitherOS UI Host</span>
    <span class="badge" id="ui-proto">READY</span>
    <span class="badge warn" id="ui-stream">CONNECTING</span>
    <div class="spacer"></div>
    <select id="ui-select" aria-label="Active UI surfaces"></select>
    <button id="ui-btn-inspect" type="button">State</button>
  </header>
  <div class="main">
    <main class="stage" id="ui-stage"></main>
    <aside class="inspector" id="ui-inspector"></aside>
  </div>
</div>
<script>
(function(){
  "use strict";
  const PORT = __PORT__;
  const BASE = "http://127.0.0.1:" + PORT;
  const params = new URLSearchParams(location.search);
  let activeId = (params.get("id") || __INITIAL_SURFACE_ID__ || "").trim();
  let surface = null;
  let surfaceState = {};
  let activeFrame = null;
  let sse = null;

  const elTitle = document.getElementById("ui-title");
  const elProto = document.getElementById("ui-proto");
  const elStream = document.getElementById("ui-stream");
  const elSelect = document.getElementById("ui-select");
  const elStage = document.getElementById("ui-stage");
  const elInspect = document.getElementById("ui-inspector");
  const elBtnInspect = document.getElementById("ui-btn-inspect");

  elBtnInspect.addEventListener("click", function(){
    elInspect.classList.toggle("open");
    renderInspector();
  });

  elSelect.addEventListener("change", function(){
    const nextId = elSelect.value;
    if (nextId && nextId !== activeId) {
      activeId = nextId;
      loadSurface(activeId);
      connectStream(activeId);
    }
  });

  function clearEl(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function decodePtrSeg(seg) {
    return seg.replace(/~1/g, "/").replace(/~0/g, "~");
  }

  function getByPointer(obj, ptr) {
    if (!ptr || ptr === "/") return obj;
    const parts = String(ptr).replace(/^\//, "").split("/").map(decodePtrSeg);
    let cur = obj;
    for (const p of parts) {
      if (cur == null || typeof cur !== "object") return undefined;
      cur = cur[p];
    }
    return cur;
  }

  function setByPointer(obj, ptr, val) {
    if (!ptr || ptr === "/") return;
    const parts = String(ptr).replace(/^\//, "").split("/").map(decodePtrSeg);
    let cur = obj;
    for (let i = 0; i < parts.length - 1; i++) {
      const k = parts[i];
      if (k === "__proto__" || k === "constructor" || k === "prototype") return;
      if (cur[k] == null || typeof cur[k] !== "object") cur[k] = {};
      cur = cur[k];
    }
    const last = parts[parts.length - 1];
    if (last === "__proto__" || last === "constructor" || last === "prototype") return;
    cur[last] = val;
  }

  function applyRfc6902(target, ops) {
    if (!Array.isArray(ops)) return target;
    let doc = target && typeof target === "object" ? JSON.parse(JSON.stringify(target)) : {};
    for (const op of ops) {
      if (!op || typeof op !== "object" || typeof op.path !== "string") continue;
      if (op.path === "") {
        if (op.op === "add" || op.op === "replace") doc = op.value;
        continue;
      }
      const parts = op.path.replace(/^\//, "").split("/").map(decodePtrSeg);
      const last = parts.pop();
      if (last === "__proto__" || last === "constructor" || last === "prototype") continue;
      let cur = doc;
      for (const p of parts) {
        if (p === "__proto__" || p === "constructor" || p === "prototype") { cur = null; break; }
        if (cur == null || typeof cur !== "object") { cur = null; break; }
        cur = cur[p];
      }
      if (!cur || typeof cur !== "object") continue;
      if (op.op === "add") {
        if (Array.isArray(cur)) {
          if (last === "-") cur.push(op.value);
          else cur.splice(Number(last), 0, op.value);
        } else {
          cur[last] = op.value;
        }
      } else if (op.op === "replace") {
        if (Array.isArray(cur)) cur[Number(last)] = op.value;
        else cur[last] = op.value;
      } else if (op.op === "remove") {
        if (Array.isArray(cur)) cur.splice(Number(last), 1);
        else delete cur[last];
      }
    }
    return doc;
  }

  async function postAction(actionName, payload, method, statePatch) {
    const body = {
      surfaceId: activeId || "default",
      action: actionName,
      method: method || "ui/action",
      payload: payload || {},
    };
    if (Array.isArray(statePatch) && statePatch.length) body.statePatch = statePatch;
    const res = await fetch(BASE + "/api/ag-ui/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return res.json();
  }

  function renderInspector() {
    if (!elInspect.classList.contains("open")) return;
    elInspect.textContent = JSON.stringify({
      surfaceId: activeId,
      protocol: surface ? surface.protocol : null,
      revision: surface ? surface.revision : 0,
      state: surfaceState,
    }, null, 2);
  }

  function resolveBoundValue(spec) {
    if (spec && typeof spec === "object") {
      if (typeof spec.path === "string") {
        const v = getByPointer(surfaceState, spec.path);
        return v !== undefined ? v : (spec.default !== undefined ? spec.default : "");
      }
      if (spec.literalString !== undefined) return spec.literalString;
      if (spec.literalNumber !== undefined) return spec.literalNumber;
      if (spec.literalBoolean !== undefined) return spec.literalBoolean;
    }
    return spec;
  }

  function normalizeA2uiPayload(payload) {
    const msgs = [];
    if (typeof payload === "string") {
      for (const line of payload.split(/\r?\n/)) {
        const s = line.trim();
        if (!s) continue;
        try { msgs.push(JSON.parse(s)); } catch (_) {}
      }
    } else if (payload && typeof payload.jsonl === "string") {
      for (const line of payload.jsonl.split(/\r?\n/)) {
        const s = line.trim();
        if (!s) continue;
        try { msgs.push(JSON.parse(s)); } catch (_) {}
      }
    } else if (payload && Array.isArray(payload.messages)) {
      msgs.push(...payload.messages);
    } else if (Array.isArray(payload)) {
      msgs.push(...payload);
    }

    const byId = new Map();
    let rootIds = [];
    for (const m of msgs) {
      if (!m || typeof m !== "object") continue;
      if (m.updateDataModel && typeof m.updateDataModel === "object") {
        const dm = m.updateDataModel;
        if (typeof dm.path === "string") setByPointer(surfaceState, dm.path, dm.value);
        else if (dm.contents && typeof dm.contents === "object") Object.assign(surfaceState, dm.contents);
      }
      if (m.updateComponents && Array.isArray(m.updateComponents.components)) {
        for (const c of m.updateComponents.components) {
          if (c && c.id) byId.set(c.id, c);
        }
      }
      if (m.createSurface && m.createSurface.root) rootIds.push(m.createSurface.root);
    }
    if (payload && Array.isArray(payload.components)) {
      for (const c of payload.components) {
        if (c && c.id) byId.set(c.id, c);
      }
    }
    if (payload && payload.root) rootIds.push(payload.root);
    if (!rootIds.length && byId.size) {
      const firstKey = byId.keys().next().value;
      if (byId.has("root")) rootIds = ["root"];
      else if (firstKey) rootIds = [firstKey];
    }
    return { byId, rootIds };
  }

  function renderA2uiNode(comp, byId, depth) {
    if (!comp || depth > 24) return document.createTextNode("");
    const kind = String(comp.component || comp.type || "Text");
    const props = comp.props && typeof comp.props === "object" ? comp.props : comp;

    if (kind === "Column" || kind === "Row" || kind === "Card" || kind === "Section") {
      const box = document.createElement("div");
      box.className = kind === "Row" ? "row" : (kind === "Card" || kind === "Section" ? "card col" : "col");
      if (props.title) {
        const h = document.createElement("h3");
        h.style.margin = "0 0 6px";
        h.textContent = String(resolveBoundValue(props.title));
        box.appendChild(h);
      }
      const children = Array.isArray(props.children) ? props.children : (Array.isArray(comp.children) ? comp.children : []);
      for (const ch of children) {
        const childComp = typeof ch === "string" ? byId.get(ch) : ch;
        if (childComp) box.appendChild(renderA2uiNode(childComp, byId, depth + 1));
      }
      return box;
    }

    if (kind === "Text" || kind === "Heading" || kind === "Markdown") {
      const el = document.createElement(kind === "Heading" ? "h2" : "div");
      if (kind === "Heading") el.style.margin = "0 0 4px";
      el.textContent = String(resolveBoundValue(props.text !== undefined ? props.text : props.content) ?? "");
      return el;
    }

    if (kind === "Code") {
      const pre = document.createElement("pre");
      pre.className = "code";
      pre.textContent = String(resolveBoundValue(props.code !== undefined ? props.code : props.text) ?? "");
      return pre;
    }

    if (kind === "Button") {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = props.variant === "primary" ? "primary" : "";
      btn.textContent = String(resolveBoundValue(props.label !== undefined ? props.label : props.text) || "Action");
      btn.addEventListener("click", function(){
        const act = props.action || {};
        const name = typeof act === "string" ? act : (act.name || comp.id || "button.click");
        const ctx = {};
        if (act && typeof act.context === "object" && act.context) {
          for (const [k, v] of Object.entries(act.context)) ctx[k] = resolveBoundValue(v);
        }
        postAction(name, { componentId: comp.id, context: ctx, state: surfaceState }, "a2ui/action");
      });
      return btn;
    }

    if (kind === "TextField" || kind === "Input" || kind === "TextArea") {
      const wrap = document.createElement("div");
      wrap.className = "field";
      if (props.label) {
        const lb = document.createElement("label");
        lb.textContent = String(resolveBoundValue(props.label));
        wrap.appendChild(lb);
      }
      const inp = document.createElement(kind === "TextArea" ? "textarea" : "input");
      const bindPath = typeof props.bind === "string" ? props.bind : (props.value && typeof props.value.path === "string" ? props.value.path : "");
      inp.value = String(resolveBoundValue(props.value !== undefined ? props.value : (bindPath ? { path: bindPath } : "")) ?? "");
      if (props.placeholder) inp.placeholder = String(props.placeholder);
      inp.addEventListener("input", function(){
        if (bindPath) {
          setByPointer(surfaceState, bindPath, inp.value);
          renderInspector();
        }
      });
      inp.addEventListener("change", function(){
        if (bindPath) {
          postAction("a2ui.input", { path: bindPath, value: inp.value }, "a2ui/binding", [
            { op: "add", path: bindPath, value: inp.value }
          ]);
        }
      });
      wrap.appendChild(inp);
      return wrap;
    }

    if (kind === "CheckBox" || kind === "Toggle") {
      const lb = document.createElement("label");
      lb.className = "row";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      const bindPath = typeof props.bind === "string" ? props.bind : (props.value && typeof props.value.path === "string" ? props.value.path : "");
      cb.checked = Boolean(resolveBoundValue(props.value !== undefined ? props.value : (bindPath ? { path: bindPath } : false)));
      cb.addEventListener("change", function(){
        if (bindPath) {
          setByPointer(surfaceState, bindPath, cb.checked);
          renderInspector();
          postAction("a2ui.toggle", { path: bindPath, value: cb.checked }, "a2ui/binding", [
            { op: "add", path: bindPath, value: cb.checked }
          ]);
        }
      });
      const sp = document.createElement("span");
      sp.textContent = String(resolveBoundValue(props.label) || "");
      lb.appendChild(cb);
      lb.appendChild(sp);
      return lb;
    }

    if (kind === "Progress") {
      return renderProgressBar(Number(resolveBoundValue(props.value) || 0), Number(props.max || 100), props.label);
    }

    if (kind === "Table") {
      return renderTableBlock(props.columns || [], resolveBoundValue(props.rows) || []);
    }

    if (kind === "Chart") {
      return renderChartBlock(resolveBoundValue(props.data || props.series) || [], props.title);
    }

    if (kind === "Kanban") {
      const kb = document.createElement("div");
      kb.className = "kanban";
      const cols = resolveBoundValue(props.columns) || [];
      for (const col of cols) {
        const cEl = document.createElement("div");
        cEl.className = "kcol";
        const h4 = document.createElement("h4");
        h4.textContent = String(col.title || col.id || "Column");
        cEl.appendChild(h4);
        for (const item of (col.items || [])) {
          const it = document.createElement("div");
          it.className = "card";
          it.style.padding = "8px";
          it.textContent = typeof item === "string" ? item : String(item.title || item.text || "");
          cEl.appendChild(it);
        }
        kb.appendChild(cEl);
      }
      return kb;
    }

    const fallback = document.createElement("div");
    fallback.className = "card";
    fallback.textContent = kind + ": " + String(resolveBoundValue(props.text || props.label || "") || "");
    return fallback;
  }

  function renderProgressBar(val, max, label) {
    const wrap = document.createElement("div");
    wrap.className = "col";
    const pct = Math.max(0, Math.min(100, max > 0 ? (val / max) * 100 : 0));
    if (label) {
      const lb = document.createElement("div");
      lb.style.fontSize = "12px";
      lb.style.color = "var(--muted)";
      lb.textContent = String(label) + " (" + Math.round(pct) + "%)";
      wrap.appendChild(lb);
    }
    const track = document.createElement("div");
    track.className = "prog";
    const fill = document.createElement("div");
    fill.style.width = pct + "%";
    track.appendChild(fill);
    wrap.appendChild(track);
    return wrap;
  }

  function renderTableBlock(columns, rows) {
    const card = document.createElement("div");
    card.className = "card";
    const tbl = document.createElement("table");
    if (columns.length) {
      const thead = document.createElement("thead");
      const tr = document.createElement("tr");
      for (const c of columns) {
        const th = document.createElement("th");
        th.textContent = typeof c === "string" ? c : String(c.label || c.key || "");
        tr.appendChild(th);
      }
      thead.appendChild(tr);
      tbl.appendChild(thead);
    }
    const tbody = document.createElement("tbody");
    for (const r of (Array.isArray(rows) ? rows : [])) {
      const tr = document.createElement("tr");
      if (Array.isArray(r)) {
        for (const cell of r) {
          const td = document.createElement("td");
          td.textContent = String(cell ?? "");
          tr.appendChild(td);
        }
      } else if (r && typeof r === "object") {
        const keys = columns.length ? columns.map(c => typeof c === "string" ? c : (c.key || c.label)) : Object.keys(r);
        for (const k of keys) {
          const td = document.createElement("td");
          td.textContent = String(r[k] ?? "");
          tr.appendChild(td);
        }
      }
      tbody.appendChild(tr);
    }
    tbl.appendChild(tbody);
    card.appendChild(tbl);
    return card;
  }

  function renderChartBlock(series, title) {
    const card = document.createElement("div");
    card.className = "card";
    if (title) {
      const h = document.createElement("h4");
      h.style.margin = "0 0 8px";
      h.textContent = String(title);
      card.appendChild(h);
    }
    const items = Array.isArray(series) ? series : [];
    const maxV = Math.max(1, ...items.map(d => Number(typeof d === "number" ? d : (d.value || 0))));
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 420 120");
    svg.style.width = "100%";
    svg.style.height = "120px";
    const step = items.length ? 400 / items.length : 40;
    items.forEach(function(d, idx){
      const v = Number(typeof d === "number" ? d : (d.value || 0));
      const bh = Math.max(2, (v / maxV) * 96);
      const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      rect.setAttribute("x", String(10 + idx * step + 4));
      rect.setAttribute("y", String(106 - bh));
      rect.setAttribute("width", String(Math.max(6, step - 8)));
      rect.setAttribute("height", String(bh));
      rect.setAttribute("rx", "4");
      rect.setAttribute("fill", "#38bdf8");
      svg.appendChild(rect);
    });
    card.appendChild(svg);
    return card;
  }

  function renderAwkitBlock(blk) {
    const kind = String((blk && (blk.kind || blk.type)) || "card");
    if (kind === "card") {
      const c = document.createElement("div");
      c.className = "card col";
      if (blk.title) { const h = document.createElement("h3"); h.style.margin = "0"; h.textContent = String(blk.title); c.appendChild(h); }
      if (blk.body || blk.text) { const p = document.createElement("div"); p.textContent = String(blk.body || blk.text); c.appendChild(p); }
      if (Array.isArray(blk.actions)) {
        const r = document.createElement("div"); r.className = "row";
        for (const a of blk.actions) {
          const b = document.createElement("button"); b.type = "button";
          b.textContent = String(a.label || a.id || "Run");
          b.addEventListener("click", function(){ postAction(a.id || a.action || "awkit.card.action", a, "awkit/action"); });
          r.appendChild(b);
        }
        c.appendChild(r);
      }
      return c;
    }
    if (kind === "choice_chips" || kind === "quiz_question") {
      const c = document.createElement("div");
      c.className = "card col";
      const h = document.createElement("div");
      h.style.fontWeight = "600";
      h.textContent = String(blk.question || blk.title || blk.label || "Choose an option");
      c.appendChild(h);
      const chips = document.createElement("div");
      chips.className = "chips";
      const opts = blk.options || blk.choices || [];
      for (const opt of opts) {
        const label = typeof opt === "string" ? opt : String(opt.label || opt.value || "");
        const val = typeof opt === "string" ? opt : (opt.value !== undefined ? opt.value : label);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chip" + (surfaceState[blk.id || kind] === val ? " active" : "");
        btn.textContent = label;
        btn.addEventListener("click", function(){
          const k = blk.id || kind;
          surfaceState[k] = val;
          renderSurface();
          postAction("awkit." + kind, { id: k, value: val }, "awkit/action", [{ op: "add", path: "/" + k, value: val }]);
        });
        chips.appendChild(btn);
      }
      c.appendChild(chips);
      return c;
    }
    if (kind === "form") {
      const form = document.createElement("form");
      form.className = "card col";
      if (blk.title) { const h = document.createElement("h3"); h.style.margin = "0"; h.textContent = String(blk.title); form.appendChild(h); }
      const vals = {};
      for (const f of (blk.fields || [])) {
        const w = document.createElement("div"); w.className = "field";
        const lb = document.createElement("label"); lb.textContent = String(f.label || f.name || "Field"); w.appendChild(lb);
        const inp = document.createElement(f.type === "textarea" ? "textarea" : "input");
        inp.value = String(surfaceState[f.name] ?? f.default ?? "");
        vals[f.name] = inp.value;
        inp.addEventListener("input", function(){ vals[f.name] = inp.value; });
        w.appendChild(inp);
        form.appendChild(w);
      }
      const sub = document.createElement("button");
      sub.type = "submit"; sub.className = "primary"; sub.textContent = String(blk.submitLabel || "Submit");
      form.appendChild(sub);
      form.addEventListener("submit", function(ev){
        ev.preventDefault();
        Object.assign(surfaceState, vals);
        renderInspector();
        postAction("awkit.form.submit", { id: blk.id || "form", values: vals }, "awkit/action");
      });
      return form;
    }
    if (kind === "table") return renderTableBlock(blk.columns || [], blk.rows || []);
    if (kind === "chart") return renderChartBlock(blk.data || blk.series || [], blk.title);
    if (kind === "progress") return renderProgressBar(Number(blk.value || 0), Number(blk.max || 100), blk.label || blk.title);
    if (kind === "wizard_step") {
      const c = document.createElement("div"); c.className = "card col";
      const h = document.createElement("h3"); h.style.margin = "0";
      h.textContent = "Step " + String(blk.step || 1) + (blk.total ? " / " + blk.total : "") + ": " + String(blk.title || "");
      c.appendChild(h);
      if (blk.description) { const p = document.createElement("div"); p.textContent = String(blk.description); c.appendChild(p); }
      const r = document.createElement("div"); r.className = "row";
      const nextBtn = document.createElement("button"); nextBtn.type = "button"; nextBtn.className = "primary"; nextBtn.textContent = String(blk.nextLabel || "Continue");
      nextBtn.addEventListener("click", function(){ postAction("awkit.wizard.next", { step: blk.step || 1, id: blk.id || "wizard" }, "awkit/action"); });
      r.appendChild(nextBtn);
      c.appendChild(r);
      return c;
    }
    const d = document.createElement("div"); d.className = "card"; d.textContent = JSON.stringify(blk); return d;
  }

  function buildSandboxedSrcdoc(rawHtml) {
    const csp = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob: https:; font-src data:;\">";
    const s = String(rawHtml || "<!doctype html><html><body></body></html>");
    if (/<head[^>]*>/i.test(s)) return s.replace(/<head[^>]*>/i, function(m){ return m + csp; });
    return "<!doctype html><html><head>" + csp + "</head><body>" + s + "</body></html>";
  }

  function renderSandboxedMcpOrWebapp(payload, isMcp) {
    const frame = document.createElement("iframe");
    frame.className = "mcp-frame";
    frame.setAttribute("sandbox", "allow-scripts allow-forms allow-downloads");
    frame.setAttribute("referrerpolicy", "no-referrer");
    frame.srcdoc = buildSandboxedSrcdoc(payload && payload.html ? payload.html : "");
    activeFrame = frame;
    if (isMcp) {
      frame.addEventListener("load", function(){
        if (payload && payload.toolResult !== undefined && frame.contentWindow) {
          frame.contentWindow.postMessage({
            jsonrpc: "2.0",
            method: "ui/notifications/tool-result",
            params: { toolInput: payload.toolInput || {}, toolResult: payload.toolResult, state: surfaceState }
          }, "*");
        }
      });
    }
    return frame;
  }

  window.addEventListener("message", async function(ev){
    if (!activeFrame || ev.source !== activeFrame.contentWindow) return;
    const msg = ev.data;
    if (!msg || typeof msg !== "object" || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") return;
    const reply = function(result, error){
      if (msg.id === undefined || !activeFrame || !activeFrame.contentWindow) return;
      const out = { jsonrpc: "2.0", id: msg.id };
      if (error) out.error = error; else out.result = result;
      activeFrame.contentWindow.postMessage(out, "*");
    };
    if (msg.method === "ui/initialize") {
      reply({
        protocolVersion: "2026-01-26",
        hostInfo: { name: "awdesk-shell", version: "0.8.5" },
        hostCapabilities: { tools: { call: true }, modelContext: true, openLinks: true },
        hostContext: {
          theme: "dark",
          surfaceId: activeId,
          resourceUri: surface && surface.payload ? (surface.payload.resourceUri || surface.payload.uri || "") : "",
          state: surfaceState
        }
      });
      if (surface && surface.payload && surface.payload.toolResult !== undefined && activeFrame.contentWindow) {
        activeFrame.contentWindow.postMessage({
          jsonrpc: "2.0",
          method: "ui/notifications/tool-result",
          params: { toolInput: surface.payload.toolInput || {}, toolResult: surface.payload.toolResult, state: surfaceState }
        }, "*");
      }
      return;
    }
    if (msg.method === "tools/call") {
      const p = msg.params || {};
      const act = await postAction(String(p.name || "tools/call"), p, "tools/call");
      reply({ ok: Boolean(act && act.ok), content: [{ type: "text", text: JSON.stringify(act) }], action: act.action });
      return;
    }
    if (msg.method === "ui/update-model-context") {
      await postAction("ui/update-model-context", msg.params || {}, "ui/update-model-context");
      reply({ ok: true });
      return;
    }
    if (msg.method === "ui/size-change") {
      const h = Number((msg.params && msg.params.height) || 0);
      if (h > 0) activeFrame.style.height = Math.max(180, Math.min(4000, Math.round(h))) + "px";
      reply({ ok: true });
      return;
    }
    if (msg.method === "ui/open-link") {
      const u = String((msg.params && msg.params.url) || "").trim();
      if (u.startsWith("https://") || u.startsWith("http://")) {
        await fetch(BASE + "/browser/open", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: u })
        });
        reply({ ok: true });
      } else {
        reply(null, { code: -32602, message: "Only http/https links are permitted" });
      }
      return;
    }
    reply(null, { code: -32601, message: "Method not found: " + msg.method });
  });

  function renderSurface() {
    activeFrame = null;
    clearEl(elStage);
    renderInspector();
    if (!surface) {
      const empty = document.createElement("div");
      empty.className = "empty";
      const h = document.createElement("h2"); h.textContent = "AitherOS Universal UI Host"; empty.appendChild(h);
      const p = document.createElement("p");
      p.textContent = "Ready for A2UI v0.9, SEP-1865 MCP Apps (ui://), awkit GenUI, and live AG-UI SSE surfaces via POST /api/ui/surfaces.";
      empty.appendChild(p);
      elStage.appendChild(empty);
      return;
    }
    elTitle.textContent = surface.title || surface.id;
    elProto.textContent = String(surface.protocol || "a2ui").toUpperCase();
    if (surface.protocol === "a2ui") {
      const parsed = normalizeA2uiPayload(surface.payload);
      const wrap = document.createElement("div");
      wrap.className = "col";
      for (const rid of parsed.rootIds) {
        const node = parsed.byId.get(rid);
        if (node) wrap.appendChild(renderA2uiNode(node, parsed.byId, 0));
      }
      elStage.appendChild(wrap);
    } else if (surface.protocol === "mcp_app") {
      elStage.appendChild(renderSandboxedMcpOrWebapp(surface.payload, true));
    } else if (surface.protocol === "awkit") {
      const wrap = document.createElement("div");
      wrap.className = "col";
      const blocks = Array.isArray(surface.payload && surface.payload.blocks) ? surface.payload.blocks : [surface.payload];
      for (const blk of blocks) wrap.appendChild(renderAwkitBlock(blk));
      elStage.appendChild(wrap);
    } else {
      elStage.appendChild(renderSandboxedMcpOrWebapp(surface.payload, false));
    }
  }

  async function refreshList() {
    try {
      const r = await fetch(BASE + "/api/ui/surfaces");
      const d = await r.json();
      const list = Array.isArray(d.surfaces) ? d.surfaces : [];
      clearEl(elSelect);
      if (!list.length) {
        const opt = document.createElement("option"); opt.value = ""; opt.textContent = "No active surfaces"; elSelect.appendChild(opt);
        return;
      }
      for (const s of list) {
        const opt = document.createElement("option");
        opt.value = s.id;
        opt.textContent = (s.title || s.id) + " [" + s.protocol + "]";
        if (s.id === activeId) opt.selected = true;
        elSelect.appendChild(opt);
      }
      if (!activeId && list.length) {
        activeId = list[0].id;
        elSelect.value = activeId;
      }
    } catch (_) {}
  }

  async function loadSurface(id) {
    if (!id) { surface = null; surfaceState = {}; renderSurface(); return; }
    try {
      const r = await fetch(BASE + "/api/ui/surfaces/" + encodeURIComponent(id));
      if (!r.ok) { surface = null; surfaceState = {}; renderSurface(); return; }
      const d = await r.json();
      if (d && d.surface) {
        surface = d.surface;
        surfaceState = surface.state && typeof surface.state === "object" ? JSON.parse(JSON.stringify(surface.state)) : {};
        renderSurface();
      }
    } catch (_) {}
  }

  function connectStream(id) {
    if (sse) { try { sse.close(); } catch (_) {} sse = null; }
    const q = id ? ("?surface_id=" + encodeURIComponent(id)) : "";
    sse = new EventSource(BASE + "/api/ag-ui/stream" + q);
    sse.onopen = function(){ elStream.textContent = "AG-UI LIVE"; elStream.className = "badge ok"; };
    sse.onerror = function(){ elStream.textContent = "RECONNECTING"; elStream.className = "badge warn"; };
    sse.onmessage = function(ev){
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "STATE_SNAPSHOT") {
        surfaceState = msg.snapshot && typeof msg.snapshot === "object" ? JSON.parse(JSON.stringify(msg.snapshot)) : {};
        if (surface) surface.revision = msg.revision || surface.revision;
        renderSurface();
      } else if (msg.type === "STATE_DELTA") {
        surfaceState = applyRfc6902(surfaceState, msg.delta || []);
        if (surface) surface.revision = msg.revision || surface.revision;
        if (surface && surface.protocol === "mcp_app" && activeFrame && activeFrame.contentWindow) {
          activeFrame.contentWindow.postMessage({ jsonrpc: "2.0", method: "ui/notifications/state-delta", params: { delta: msg.delta, state: surfaceState } }, "*");
          renderInspector();
        } else {
          renderSurface();
        }
      } else if (msg.type === "CUSTOM" && msg.value && msg.value.id) {
        if (msg.name === "a2ui.v0_9" || msg.name === "mcp.ui_resource" || msg.name === "awkit.panel" || msg.name === "aither.webapp") {
          surface = msg.value;
          if (msg.value.state && typeof msg.value.state === "object") {
            surfaceState = JSON.parse(JSON.stringify(msg.value.state));
          }
          activeId = surface.id;
          refreshList();
          renderSurface();
        }
      }
    };
  }

  refreshList().then(function(){
    loadSurface(activeId);
    connectStream(activeId);
  });
})();
</script>
</body>
</html>
"##;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn surface_store_crud_and_rfc6902_state_delta_patch_work() {
        let host = UiHostState::new();
        let created = host
            .upsert_surface(&json!({
                "id": "demo-a2ui",
                "title": "Demo Dashboard",
                "protocol": "a2ui",
                "payload": { "jsonl": "{\"createSurface\":{\"surfaceId\":\"demo-a2ui\",\"root\":\"root\"}}" },
                "state": { "count": 1, "items": ["alpha"], "user": { "name": "Ada" } }
            }))
            .expect("upsert succeeds");
        assert_eq!(created.id, "demo-a2ui");
        assert_eq!(created.protocol, "a2ui");
        assert_eq!(created.revision, 1);

        // Apply atomic RFC 6902 add + replace + remove
        let patched = host
            .patch_surface(
                "demo-a2ui",
                &[
                    json!({ "op": "replace", "path": "/count", "value": 42 }),
                    json!({ "op": "add", "path": "/items/-", "value": "beta" }),
                    json!({ "op": "add", "path": "/user/role", "value": "operator" }),
                    json!({ "op": "remove", "path": "/user/name" }),
                ],
            )
            .expect("patch succeeds");
        assert_eq!(patched.revision, 2);
        assert_eq!(patched.state["count"], 42);
        assert_eq!(patched.state["items"], json!(["alpha", "beta"]));
        assert_eq!(patched.state["user"], json!({ "role": "operator" }));

        // Failed patch is atomic (leaves prior state untouched) and rejects prototype pollution
        let bad = host.patch_surface(
            "demo-a2ui",
            &[
                json!({ "op": "replace", "path": "/count", "value": 999 }),
                json!({ "op": "add", "path": "/__proto__/polluted", "value": true }),
            ],
        );
        assert!(bad.is_err());
        assert_eq!(host.get_surface("demo-a2ui").unwrap().state["count"], 42);

        // Events include STATE_SNAPSHOT, CUSTOM (a2ui.v0_9), and STATE_DELTA
        let evs = host.events_since(Some("demo-a2ui"), 0);
        let types: Vec<&str> = evs
            .iter()
            .filter_map(|e| e.frame.get("type").and_then(|v| v.as_str()))
            .collect();
        assert_eq!(types, vec!["STATE_SNAPSHOT", "CUSTOM", "STATE_DELTA"]);
        assert_eq!(evs[1].frame["name"], "a2ui.v0_9");
    }

    #[test]
    fn ui_host_html_enforces_sep1865_sandbox_without_allow_same_origin_and_csp() {
        let html = render_ui_host_page(47941, "mcp-weather");
        assert!(html.contains("Content-Security-Policy"));
        assert!(html.contains("allow-scripts allow-forms allow-downloads"));
        assert!(!html.contains("allow-same-origin"));
        assert!(html.contains("ev.source !== activeFrame.contentWindow"));
        assert!(html.contains("ui/initialize"));
        assert!(html.contains("ui/notifications/tool-result"));
        assert!(html.contains("tools/call"));
        assert!(html.contains("ui/update-model-context"));
        assert!(html.contains("ui/size-change"));
        assert!(html.contains("/api/ag-ui/stream"));
        assert!(html.contains("/api/ag-ui/action"));
        assert!(html.contains("choice_chips"));
        assert!(html.contains("quiz_question"));
        assert!(html.contains("wizard_step"));
        assert!(!html.to_ascii_lowercase().contains("aether"));
    }

    #[test]
    fn agui_capabilities_advertise_all_four_protocols() {
        let cap = capabilities_json();
        assert_eq!(cap["ok"], true);
        assert_eq!(cap["protocols"]["a2ui"]["version"], "0.9");
        assert_eq!(cap["protocols"]["mcpApps"]["spec"], "SEP-1865");
        assert_eq!(cap["protocols"]["mcpApps"]["allowSameOrigin"], false);
        assert_eq!(cap["protocols"]["awkit"]["components"].as_array().unwrap().len(), 8);
        assert_eq!(cap["protocols"]["agUi"]["patchStandard"], "RFC-6902");
    }
}
