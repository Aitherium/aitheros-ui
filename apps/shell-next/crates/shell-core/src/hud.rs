use std::fs;
use std::io;

use serde::{Deserialize, Serialize};

use crate::store::{ShellPaths, atomic_write_json, now_iso8601_utc, now_unix_secs};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeCapabilities {
    pub runtime: String,
    pub supports_vrm: bool,
    pub supports_control: bool,
    pub is_desktop: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ServiceHealthProbe {
    pub id: String,
    pub name: String,
    pub port: u16,
    pub url: String,
    pub status: String,
    pub latency_ms: Option<u64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SixPillarsTelemetry {
    pub p1_intent: String,
    pub p1_effort: u8,
    pub p1_confidence: f64,
    pub p2_context_used: u64,
    pub p2_context_budget: u64,
    pub p2_evicted: u64,
    pub p3_mcts_rollouts: u64,
    pub p3_mcts_pruned: u64,
    pub p4_active_agents: u64,
    pub p5_artifacts_created: u64,
    pub p6_crystallized: u64,
    pub p6_brier_score: f64,
    pub updated_at: String,
}

impl Default for SixPillarsTelemetry {
    fn default() -> Self {
        Self {
            p1_intent: "Companion shell ready — local cognitive spine standby".to_owned(),
            p1_effort: 5,
            p1_confidence: 0.90,
            p2_context_used: 12_480,
            p2_context_budget: 65_536,
            p2_evicted: 0,
            p3_mcts_rollouts: 8,
            p3_mcts_pruned: 2,
            p4_active_agents: 1,
            p5_artifacts_created: 0,
            p6_crystallized: 6,
            p6_brier_score: 0.09,
            updated_at: now_iso8601_utc(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum HudMessageStatus {
    #[serde(rename = "streaming")]
    Streaming,
    #[serde(rename = "complete")]
    Complete,
    #[serde(rename = "offline")]
    Offline,
    #[serde(rename = "fallback (timeout)")]
    FallbackTimeout,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct HudMessage {
    pub id: String,
    pub role: String,
    pub author: String,
    pub text: String,
    pub timestamp: u64,
    pub model: String,
    pub status: HudMessageStatus,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AwshSession {
    pub id: String,
    pub name: String,
    pub harness: String,
    pub status: String,
    pub model: String,
    pub cwd: String,
    pub updated_at: u64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct HudSnapshot {
    pub messages: Vec<HudMessage>,
    pub sessions: Vec<AwshSession>,
    pub telemetry: SixPillarsTelemetry,
    pub bridge_status: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ChatChunkEvent {
    pub message_id: String,
    pub delta: String,
    pub done: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub status: Option<HudMessageStatus>,
}

impl HudSnapshot {
    #[must_use]
    pub fn default_with_bridge(bridge_online: bool) -> Self {
        let now = now_unix_secs();
        Self {
            messages: vec![HudMessage {
                id: "msg-boot-1".to_owned(),
                role: "system".to_owned(),
                author: "AitherOS Shell".to_owned(),
                text: if bridge_online {
                    "Connected to local awsh chat bridge (:10001). Six Pillars cognitive telemetry active."
                } else {
                    "Companion shell ready. awsh chat bridge (:10001) is offline; live turns will label offline/fallback explicitly."
                }
                .to_owned(),
                timestamp: now,
                model: if bridge_online {
                    "aitherzeal-35b"
                } else {
                    "offline"
                }
                .to_owned(),
                status: if bridge_online {
                    HudMessageStatus::Complete
                } else {
                    HudMessageStatus::Offline
                },
            }],
            sessions: Vec::new(),
            telemetry: SixPillarsTelemetry::default(),
            bridge_status: if bridge_online {
                "online".to_owned()
            } else {
                "offline".to_owned()
            },
        }
    }
}

pub fn load_hud_snapshot(paths: &ShellPaths, bridge_online: bool) -> io::Result<HudSnapshot> {
    let path = paths.hud_state_path();
    let mut snapshot = if path.exists() {
        fs::read_to_string(&path)
            .ok()
            .and_then(|raw| serde_json::from_str::<HudSnapshot>(&raw).ok())
            .unwrap_or_else(|| HudSnapshot::default_with_bridge(bridge_online))
    } else {
        HudSnapshot::default_with_bridge(bridge_online)
    };
    snapshot.bridge_status = if bridge_online {
        "online".to_owned()
    } else {
        "offline".to_owned()
    };
    Ok(snapshot)
}

pub fn append_hud_turn(
    paths: &ShellPaths,
    user_text: &str,
    reply: &HudMessage,
    bridge_online: bool,
) -> io::Result<()> {
    let mut snapshot = load_hud_snapshot(paths, bridge_online)?;
    let now = now_unix_secs();
    snapshot.messages.push(HudMessage {
        id: format!("msg-user-{now}"),
        role: "user".to_owned(),
        author: "Owner".to_owned(),
        text: user_text.to_owned(),
        timestamp: now,
        model: "user".to_owned(),
        status: HudMessageStatus::Complete,
    });
    snapshot.messages.push(reply.clone());
    if snapshot.messages.len() > 200 {
        let drop_n = snapshot.messages.len() - 200;
        snapshot.messages.drain(0..drop_n);
    }
    atomic_write_json(&paths.hud_state_path(), &snapshot)
}

#[must_use]
pub fn offline_hud_reply(port: u16, timed_out: bool) -> HudMessage {
    let now = now_unix_secs();
    if timed_out {
        HudMessage {
            id: format!("msg-fallback-{now}"),
            role: "assistant".to_owned(),
            author: "Aither Bridge".to_owned(),
            text: format!(
                "awsh chat bridge (:{port}) timed out — returning honest fallback (timeout) without faking a model name."
            ),
            timestamp: now,
            model: "fallback (timeout)".to_owned(),
            status: HudMessageStatus::FallbackTimeout,
        }
    } else {
        HudMessage {
            id: format!("msg-offline-{now}"),
            role: "assistant".to_owned(),
            author: "Aither Bridge".to_owned(),
            text: format!(
                "the awsh chat bridge is not answering (:{port}) — start `adk daemon` or awsh-agent to stream live turns."
            ),
            timestamp: now,
            model: "offline".to_owned(),
            status: HudMessageStatus::Offline,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn offline_and_timeout_messages_never_fake_real_model_names() {
        let offline = offline_hud_reply(10001, false);
        assert_eq!(offline.status, HudMessageStatus::Offline);
        assert_eq!(offline.model, "offline");
        let json = serde_json::to_string(&offline).unwrap();
        assert!(json.contains("\"status\":\"offline\""));

        let timeout = offline_hud_reply(10001, true);
        assert_eq!(timeout.status, HudMessageStatus::FallbackTimeout);
        assert_eq!(timeout.model, "fallback (timeout)");
        let json_t = serde_json::to_string(&timeout).unwrap();
        assert!(json_t.contains("\"status\":\"fallback (timeout)\""));
    }
}
