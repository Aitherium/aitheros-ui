use std::fmt;
use std::sync::{Arc, Mutex, RwLock};

use aitheros_shell_core::{
    DecisionActionResult, DeckState, HudMessage, HudSnapshot, RolodexDocument, RuntimeCapabilities,
    ServiceHealthProbe, ShellPaths, ShellSettings, WorkspaceProfile, answer_decision as core_answer,
    append_hud_turn, cancel_decision as core_cancel, list_workspaces as core_list_workspaces,
    load_deck_state, load_hud_snapshot, load_rolodex, load_settings, load_workspace,
    save_rolodex as core_save_rolodex, save_settings as core_save_settings,
    submit_credential as core_submit_credential, switch_workspace as core_switch_workspace,
};
use serde::Serialize;

use crate::bridge::{is_awsh_chat_bridge_online, post_awsh_chat, probe_all_services};

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BlitzDiagnosticsResult {
    pub enabled: bool,
}

pub type EventEmitter = Arc<dyn Fn(&str, serde_json::Value) + Send + Sync>;

pub struct ShellBackend {
    paths: ShellPaths,
    io_lock: Mutex<()>,
    event_emitter: RwLock<Option<EventEmitter>>,
}

impl fmt::Debug for ShellBackend {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ShellBackend")
            .field("paths", &self.paths)
            .finish_non_exhaustive()
    }
}

impl ShellBackend {
    #[must_use]
    pub fn new(paths: ShellPaths) -> Self {
        Self {
            paths,
            io_lock: Mutex::new(()),
            event_emitter: RwLock::new(None),
        }
    }

    pub fn set_event_emitter(&self, emitter: EventEmitter) {
        if let Ok(mut guard) = self.event_emitter.write() {
            *guard = Some(emitter);
        }
    }

    pub fn emit_event<T: Serialize>(&self, event: &str, payload: &T) {
        let Ok(value) = serde_json::to_value(payload) else {
            return;
        };
        let emitter = self
            .event_emitter
            .read()
            .ok()
            .and_then(|guard| guard.clone());
        if let Some(emit) = emitter {
            emit(event, value);
        }
    }

    pub fn emit_chat_chunk(
        &self,
        message_id: &str,
        delta: &str,
        model: Option<&str>,
        done: bool,
        status: Option<&str>,
    ) {
        self.emit_event(
            "chat_chunk",
            &serde_json::json!({
                "messageId": message_id,
                "delta": delta,
                "model": model,
                "done": done,
                "status": status,
            }),
        );
    }

    #[must_use]
    pub fn from_system() -> Self {
        Self::new(ShellPaths::from_system())
    }

    #[must_use]
    pub fn runtime_capabilities(&self) -> RuntimeCapabilities {
        #[cfg(feature = "blitz-runtime")]
        {
            RuntimeCapabilities {
                runtime: "blitz".to_owned(),
                supports_vrm: false,
                supports_control: true,
                is_desktop: true,
            }
        }
        #[cfg(feature = "webview-runtime")]
        {
            RuntimeCapabilities {
                runtime: "webview".to_owned(),
                supports_vrm: true,
                supports_control: false,
                is_desktop: true,
            }
        }
    }

    pub fn deck_state(&self) -> Result<DeckState, String> {
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        load_deck_state(&self.paths).map_err(|e| e.to_string())
    }

    pub fn answer(
        &self,
        id: &str,
        option_key: &str,
        note: Option<&str>,
    ) -> Result<DecisionActionResult, String> {
        let (result, deck) = {
            let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
            let result = core_answer(&self.paths, id, option_key, note).map_err(|e| e.to_string())?;
            let deck = load_deck_state(&self.paths).map_err(|e| e.to_string())?;
            (result, deck)
        };
        self.emit_event("deck_updated", &deck);
        Ok(result)
    }

    pub fn cancel(&self, id: &str) -> Result<DecisionActionResult, String> {
        let (result, deck) = {
            let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
            let result = core_cancel(&self.paths, id).map_err(|e| e.to_string())?;
            let deck = load_deck_state(&self.paths).map_err(|e| e.to_string())?;
            (result, deck)
        };
        self.emit_event("deck_updated", &deck);
        Ok(result)
    }

    pub fn submit_credential(
        &self,
        id: &str,
        secret_value: &str,
    ) -> Result<DecisionActionResult, String> {
        let (result, deck) = {
            let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
            let result = core_submit_credential(&self.paths, id, secret_value)
                .map_err(|e| e.to_string())?;
            let deck = load_deck_state(&self.paths).map_err(|e| e.to_string())?;
            (result, deck)
        };
        self.emit_event("deck_updated", &deck);
        Ok(result)
    }

    pub fn get_rolodex(&self) -> Result<RolodexDocument, String> {
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        load_rolodex(&self.paths).map_err(|e| e.to_string())
    }

    pub fn save_rolodex(&self, doc: RolodexDocument) -> Result<RolodexDocument, String> {
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        core_save_rolodex(&self.paths, doc).map_err(|e| e.to_string())
    }

    pub fn launch_rolodex_item(&self, id: &str) -> Result<DecisionActionResult, String> {
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        let rolodex = load_rolodex(&self.paths).map_err(|e| e.to_string())?;
        let Some(item) = rolodex.items.into_iter().find(|i| i.id == id) else {
            return Err(format!("unknown rolodex item: {id}"));
        };
        Ok(DecisionActionResult {
            ok: true,
            id: item.id,
            detail: Some(format!("Prepared launch for {} ({})", item.title, item.target)),
        })
    }

    pub fn get_workspace(&self) -> Result<WorkspaceProfile, String> {
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        load_workspace(&self.paths).map_err(|e| e.to_string())
    }

    pub fn list_workspaces(&self) -> Result<Vec<WorkspaceProfile>, String> {
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        core_list_workspaces(&self.paths).map_err(|e| e.to_string())
    }

    pub fn switch_workspace(
        &self,
        workspace: WorkspaceProfile,
    ) -> Result<WorkspaceProfile, String> {
        let switched = {
            let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
            core_switch_workspace(&self.paths, workspace).map_err(|e| e.to_string())?
        };
        self.emit_event("workspace_changed", &switched);
        Ok(switched)
    }

    pub fn get_settings(&self) -> Result<ShellSettings, String> {
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        load_settings(&self.paths).map_err(|e| e.to_string())
    }

    pub fn save_settings(&self, mut settings: ShellSettings) -> Result<ShellSettings, String> {
        if !self.runtime_capabilities().supports_vrm {
            settings.avatar_mode = aitheros_shell_core::AvatarMode::Orb2d;
        }
        let saved = {
            let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
            core_save_settings(&self.paths, settings).map_err(|e| e.to_string())?
        };
        self.emit_event("theme_changed", &saved.theme);
        Ok(saved)
    }

    #[must_use]
    pub fn service_health(&self) -> Vec<ServiceHealthProbe> {
        probe_all_services()
    }

    pub fn hud_snapshot(&self) -> Result<HudSnapshot, String> {
        let online = is_awsh_chat_bridge_online();
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        load_hud_snapshot(&self.paths, online).map_err(|e| e.to_string())
    }

    pub fn send_hud_message(
        &self,
        text: &str,
        session_id: Option<&str>,
    ) -> Result<HudMessage, String> {
        let online = is_awsh_chat_bridge_online();
        let reply = post_awsh_chat(text, session_id);
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        append_hud_turn(&self.paths, text, &reply, online).map_err(|e| e.to_string())?;
        Ok(reply)
    }

    pub fn set_blitz_diagnostics(&self, enabled: bool) -> Result<BlitzDiagnosticsResult, String> {
        #[cfg(all(feature = "blitz-inspector", unix))]
        {
            if let Err(err) = izumo::set_agent_control_enabled(enabled) {
                // In non-windowed / unit-test contexts izumo's event loop is not running;
                // persist the setting and return the requested state cleanly.
                let msg = err.to_string();
                if !msg.contains("not initialized") {
                    return Err(msg);
                }
            }
        }
        let _guard = self.io_lock.lock().map_err(|e| e.to_string())?;
        let mut settings = load_settings(&self.paths).map_err(|e| e.to_string())?;
        settings.blitz_diagnostics = enabled;
        let _ = core_save_settings(&self.paths, settings).map_err(|e| e.to_string())?;
        Ok(BlitzDiagnosticsResult { enabled })
    }
}

pub const ALL_COMMAND_NAMES: &[&str] = &[
    "get_runtime_capabilities",
    "get_deck_state",
    "answer_decision",
    "cancel_decision",
    "submit_credential",
    "get_rolodex",
    "save_rolodex",
    "launch_rolodex_item",
    "get_workspace",
    "list_workspaces",
    "switch_workspace",
    "get_settings",
    "save_settings",
    "get_service_health",
    "get_hud_snapshot",
    "send_hud_message",
    "set_blitz_diagnostics",
];

pub fn dispatch_json_command(
    backend: &ShellBackend,
    cmd: &str,
    args: &serde_json::Value,
) -> Result<serde_json::Value, String> {
    let str_arg = |key: &str| args.get(key).and_then(|v| v.as_str()).unwrap_or("");
    let opt_str_arg = |key: &str| args.get(key).and_then(|v| v.as_str());

    match cmd {
        "get_runtime_capabilities" => {
            serde_json::to_value(backend.runtime_capabilities()).map_err(|e| e.to_string())
        }
        "get_deck_state" => serde_json::to_value(backend.deck_state()?).map_err(|e| e.to_string()),
        "answer_decision" => {
            let id = str_arg("id");
            let option_key = args
                .get("optionKey")
                .or_else(|| args.get("option_key"))
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let note = opt_str_arg("note");
            serde_json::to_value(backend.answer(id, option_key, note)?).map_err(|e| e.to_string())
        }
        "cancel_decision" => {
            serde_json::to_value(backend.cancel(str_arg("id"))?).map_err(|e| e.to_string())
        }
        "submit_credential" => {
            let id = str_arg("id");
            let secret = args
                .get("secretValue")
                .or_else(|| args.get("secret_value"))
                .and_then(|v| v.as_str())
                .unwrap_or("");
            serde_json::to_value(backend.submit_credential(id, secret)?).map_err(|e| e.to_string())
        }
        "get_rolodex" => serde_json::to_value(backend.get_rolodex()?).map_err(|e| e.to_string()),
        "save_rolodex" => {
            let doc: RolodexDocument = serde_json::from_value(
                args.get("doc").cloned().unwrap_or(serde_json::Value::Null),
            )
            .map_err(|e| e.to_string())?;
            serde_json::to_value(backend.save_rolodex(doc)?).map_err(|e| e.to_string())
        }
        "launch_rolodex_item" => {
            serde_json::to_value(backend.launch_rolodex_item(str_arg("id"))?)
                .map_err(|e| e.to_string())
        }
        "get_workspace" => {
            serde_json::to_value(backend.get_workspace()?).map_err(|e| e.to_string())
        }
        "list_workspaces" => {
            serde_json::to_value(backend.list_workspaces()?).map_err(|e| e.to_string())
        }
        "switch_workspace" => {
            let ws: WorkspaceProfile = serde_json::from_value(
                args.get("workspace")
                    .cloned()
                    .unwrap_or(serde_json::Value::Null),
            )
            .map_err(|e| e.to_string())?;
            serde_json::to_value(backend.switch_workspace(ws)?).map_err(|e| e.to_string())
        }
        "get_settings" => serde_json::to_value(backend.get_settings()?).map_err(|e| e.to_string()),
        "save_settings" => {
            let settings: ShellSettings = serde_json::from_value(
                args.get("settings")
                    .cloned()
                    .unwrap_or(serde_json::Value::Null),
            )
            .map_err(|e| e.to_string())?;
            serde_json::to_value(backend.save_settings(settings)?).map_err(|e| e.to_string())
        }
        "get_service_health" => {
            serde_json::to_value(backend.service_health()).map_err(|e| e.to_string())
        }
        "get_hud_snapshot" => {
            serde_json::to_value(backend.hud_snapshot()?).map_err(|e| e.to_string())
        }
        "send_hud_message" => {
            let text = str_arg("text");
            let session_id = args
                .get("sessionId")
                .or_else(|| args.get("session_id"))
                .and_then(|v| v.as_str());
            serde_json::to_value(backend.send_hud_message(text, session_id)?)
                .map_err(|e| e.to_string())
        }
        "set_blitz_diagnostics" => {
            let enabled = args
                .get("enabled")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            serde_json::to_value(backend.set_blitz_diagnostics(enabled)?)
                .map_err(|e| e.to_string())
        }
        "plugin:event|listen" => Ok(serde_json::Value::from(1)),
        "plugin:event|unlisten" => Ok(serde_json::Value::Null),
        other => Err(format!("unknown command: {other}")),
    }
}

pub type SharedShellBackend = Arc<ShellBackend>;

#[cfg(any(not(target_os = "linux"), feature = "webview-runtime", feature = "tauri-shell"))]
pub mod tauri_commands {
    use super::*;

    #[tauri::command]
    pub fn get_runtime_capabilities(
        backend: tauri::State<'_, SharedShellBackend>,
    ) -> RuntimeCapabilities {
        backend.runtime_capabilities()
    }

    #[tauri::command]
    pub fn get_deck_state(
        backend: tauri::State<'_, SharedShellBackend>,
    ) -> Result<DeckState, String> {
        backend.deck_state()
    }

    #[tauri::command]
    pub fn answer_decision(
        backend: tauri::State<'_, SharedShellBackend>,
        id: String,
        option_key: String,
        note: Option<String>,
    ) -> Result<DecisionActionResult, String> {
        backend.answer(&id, &option_key, note.as_deref())
    }

    #[tauri::command]
    pub fn cancel_decision(
        backend: tauri::State<'_, SharedShellBackend>,
        id: String,
    ) -> Result<DecisionActionResult, String> {
        backend.cancel(&id)
    }

    #[tauri::command]
    pub fn submit_credential(
        backend: tauri::State<'_, SharedShellBackend>,
        id: String,
        secret_value: String,
    ) -> Result<DecisionActionResult, String> {
        backend.submit_credential(&id, &secret_value)
    }

    #[tauri::command]
    pub fn get_rolodex(
        backend: tauri::State<'_, SharedShellBackend>,
    ) -> Result<RolodexDocument, String> {
        backend.get_rolodex()
    }

    #[tauri::command]
    pub fn save_rolodex(
        backend: tauri::State<'_, SharedShellBackend>,
        doc: RolodexDocument,
    ) -> Result<RolodexDocument, String> {
        backend.save_rolodex(doc)
    }

    #[tauri::command]
    pub fn launch_rolodex_item(
        backend: tauri::State<'_, SharedShellBackend>,
        id: String,
    ) -> Result<DecisionActionResult, String> {
        backend.launch_rolodex_item(&id)
    }

    #[tauri::command]
    pub fn get_workspace(
        backend: tauri::State<'_, SharedShellBackend>,
    ) -> Result<WorkspaceProfile, String> {
        backend.get_workspace()
    }

    #[tauri::command]
    pub fn list_workspaces(
        backend: tauri::State<'_, SharedShellBackend>,
    ) -> Result<Vec<WorkspaceProfile>, String> {
        backend.list_workspaces()
    }

    #[tauri::command]
    pub fn switch_workspace(
        backend: tauri::State<'_, SharedShellBackend>,
        workspace: WorkspaceProfile,
    ) -> Result<WorkspaceProfile, String> {
        backend.switch_workspace(workspace)
    }

    #[tauri::command]
    pub fn get_settings(
        backend: tauri::State<'_, SharedShellBackend>,
    ) -> Result<ShellSettings, String> {
        backend.get_settings()
    }

    #[tauri::command]
    pub fn save_settings(
        backend: tauri::State<'_, SharedShellBackend>,
        settings: ShellSettings,
    ) -> Result<ShellSettings, String> {
        backend.save_settings(settings)
    }

    #[tauri::command]
    pub fn get_service_health(
        backend: tauri::State<'_, SharedShellBackend>,
    ) -> Vec<ServiceHealthProbe> {
        backend.service_health()
    }

    #[tauri::command]
    pub fn get_hud_snapshot(
        backend: tauri::State<'_, SharedShellBackend>,
    ) -> Result<HudSnapshot, String> {
        backend.hud_snapshot()
    }

    #[tauri::command]
    pub fn send_hud_message(
        backend: tauri::State<'_, SharedShellBackend>,
        text: String,
        session_id: Option<String>,
    ) -> Result<HudMessage, String> {
        backend.send_hud_message(&text, session_id.as_deref())
    }

    #[tauri::command]
    pub fn set_blitz_diagnostics(
        backend: tauri::State<'_, SharedShellBackend>,
        enabled: bool,
    ) -> Result<BlitzDiagnosticsResult, String> {
        backend.set_blitz_diagnostics(enabled)
    }
}
