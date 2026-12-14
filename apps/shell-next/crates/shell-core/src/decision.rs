use std::collections::{HashMap, HashSet};
use std::fs;
use std::io;

use serde::{Deserialize, Serialize};

use crate::store::{ShellPaths, atomic_write_bytes, atomic_write_json, now_unix_secs};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DecisionOption {
    pub key: String,
    pub label: String,
    #[serde(default)]
    pub recommended: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub consequence: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DecisionSessionMeta {
    pub live: bool,
    pub status: String,
    pub name: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ended: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DeckDecision {
    pub id: String,
    pub title: String,
    #[serde(default)]
    pub summary: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub kind: Option<String>,
    #[serde(default = "default_urgency")]
    pub urgency: String,
    #[serde(default, alias = "created_at")]
    pub created_at: u64,
    #[serde(default)]
    pub options: Vec<DecisionOption>,
    #[serde(default, alias = "default_key")]
    pub default_key: String,
    #[serde(default)]
    pub tab: String,
    #[serde(default)]
    pub cwd: String,
    #[serde(default = "default_agent")]
    pub agent: String,
    #[serde(default, alias = "session_id", skip_serializing_if = "Option::is_none")]
    pub session_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub session: Option<DecisionSessionMeta>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub facts: Option<Vec<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub subject: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub host: Option<String>,
    #[serde(default, alias = "dedupe_key", skip_serializing_if = "Option::is_none")]
    pub dedupe_key: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub recipe: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub branch: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub blocking: Option<bool>,
    #[serde(default, alias = "secret_name", skip_serializing_if = "Option::is_none")]
    pub secret_name: Option<String>,
    #[serde(default, alias = "credential_scope", skip_serializing_if = "Option::is_none")]
    pub credential_scope: Option<String>,
    #[serde(default, alias = "credential_format", skip_serializing_if = "Option::is_none")]
    pub credential_format: Option<String>,
    #[serde(default, alias = "credential_description", skip_serializing_if = "Option::is_none")]
    pub credential_description: Option<String>,
}

fn default_urgency() -> String {
    "normal".to_owned()
}

fn default_agent() -> String {
    "aither".to_owned()
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DeckState {
    pub decisions: Vec<DeckDecision>,
    pub open_count: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub total_count: Option<usize>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ended_count: Option<usize>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub needs_you_ids: Option<Vec<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fyi_ids: Option<Vec<String>>,
    pub agent: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct AnswerDecisionPayload {
    pub id: String,
    pub option_key: String,
    #[serde(default)]
    pub note: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CancelDecisionPayload {
    pub id: String,
}

#[derive(Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SubmitCredentialPayload {
    pub id: String,
    pub secret_value: String,
}

impl std::fmt::Debug for SubmitCredentialPayload {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("SubmitCredentialPayload")
            .field("id", &self.id)
            .field("secret_value", &"<redacted>")
            .finish()
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct DecisionActionResult {
    pub ok: bool,
    pub id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChoiceSummary {
    pub key: String,
    pub label: String,
    pub consequence: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SplitFlipper {
    pub flipper: Vec<DeckDecision>,
    pub fyi: Vec<DeckDecision>,
}

/// Validates decision IDs against `^d-[A-Za-z0-9_-]{1,80}$`.
#[must_use]
pub fn validate_decision_id(id: &str) -> bool {
    let Some(rest) = id.strip_prefix("d-") else {
        return false;
    };
    !rest.is_empty()
        && rest.len() <= 80
        && rest
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

fn validate_secret_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 128
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-' || b == b'.')
}

fn squash(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut prev_space = true;
    for ch in text.chars().flat_map(char::to_lowercase) {
        if ch.is_ascii_alphanumeric() {
            out.push(ch);
            prev_space = false;
        } else if !prev_space {
            out.push(' ');
            prev_space = true;
        }
    }
    out.trim().to_owned()
}

fn collapse_whitespace(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}

#[must_use]
pub fn clean_option_label(label: &str, title: &str) -> String {
    let raw = collapse_whitespace(label);
    if raw.is_empty() {
        return raw;
    }
    let lower = raw.to_ascii_lowercase();
    let Some(after_prefix) = lower.strip_prefix("start with") else {
        return raw;
    };
    let trimmed_after = after_prefix.trim_start();
    let Some(first_ch) = trimmed_after.chars().next() else {
        return raw;
    };
    if !matches!(first_ch, ':' | '-' | '—') {
        return raw;
    }
    let offset_in_raw = raw.len() - trimmed_after.len() + first_ch.len_utf8();
    let body = raw[offset_in_raw..].trim();
    if body.is_empty() {
        return "Go ahead".to_owned();
    }
    let a = squash(body);
    let b = squash(title);
    let prefix_match = |left: &str, right: &str| {
        left.len() >= 20 && right.starts_with(&left.chars().take(40).collect::<String>())
    };
    let repeats_title = !b.is_empty() && (a == b || prefix_match(&a, &b) || prefix_match(&b, &a));
    if repeats_title {
        "Go ahead".to_owned()
    } else {
        body.to_owned()
    }
}

#[must_use]
pub fn clamp_title(text: &str, max: usize) -> String {
    let collapsed = collapse_whitespace(text);
    if collapsed.chars().count() <= max {
        return collapsed;
    }
    let prefix: String = collapsed.chars().take(max.saturating_sub(1)).collect();
    format!("{}…", prefix.trim_end())
}

#[must_use]
pub fn primary_choice(card: &DeckDecision) -> Option<ChoiceSummary> {
    let first = card.options.first()?;
    let pick = card
        .options
        .iter()
        .find(|o| o.key == card.default_key)
        .or_else(|| card.options.iter().find(|o| o.recommended))
        .unwrap_or(first);
    Some(ChoiceSummary {
        key: pick.key.clone(),
        label: clamp_title(&clean_option_label(&pick.label, &card.title), 110),
        consequence: pick.consequence.clone(),
    })
}

#[must_use]
pub fn other_choices(card: &DeckDecision) -> Vec<ChoiceSummary> {
    let Some(primary) = primary_choice(card) else {
        return Vec::new();
    };
    let rest: Vec<&DecisionOption> = card
        .options
        .iter()
        .filter(|o| o.key != primary.key)
        .collect();
    let ordered = rest
        .iter()
        .filter(|o| !o.recommended)
        .chain(rest.iter().filter(|o| o.recommended));
    let mut seen = HashSet::new();
    seen.insert(primary.label.trim().to_ascii_lowercase());
    ordered
        .map(|o| {
            let clean = clamp_title(&clean_option_label(&o.label, &card.title), 110);
            let plain = clean.trim().to_ascii_lowercase();
            let label = if seen.contains(&plain) {
                format!("{clean} ({})", o.key)
            } else {
                clean
            };
            seen.insert(plain);
            ChoiceSummary {
                key: o.key.clone(),
                label,
                consequence: o.consequence.clone(),
            }
        })
        .collect()
}

#[must_use]
pub fn split_flipper(state: &DeckState) -> SplitFlipper {
    let fyi_set: HashSet<&str> = state
        .fyi_ids
        .as_deref()
        .unwrap_or(&[])
        .iter()
        .map(String::as_str)
        .collect();
    let pinned = state.needs_you_ids.as_deref().unwrap_or(&[]);
    let by_id: HashMap<&str, &DeckDecision> = state
        .decisions
        .iter()
        .map(|d| (d.id.as_str(), d))
        .collect();

    let mut head = Vec::new();
    let mut head_ids = HashSet::new();
    for id in pinned {
        if let Some(card) = by_id.get(id.as_str()) {
            if head_ids.insert(card.id.as_str()) {
                head.push((*card).clone());
            }
        }
    }
    let rest: Vec<DeckDecision> = state
        .decisions
        .iter()
        .filter(|c| !head_ids.contains(c.id.as_str()) && !fyi_set.contains(c.id.as_str()))
        .cloned()
        .collect();
    let fyi: Vec<DeckDecision> = state
        .decisions
        .iter()
        .filter(|c| fyi_set.contains(c.id.as_str()) && !head_ids.contains(c.id.as_str()))
        .cloned()
        .collect();

    head.extend(rest);
    SplitFlipper { flipper: head, fyi }
}

#[must_use]
pub fn format_age(created_at_sec: u64, now_sec: u64) -> String {
    let seconds = now_sec.saturating_sub(created_at_sec);
    if seconds < 60 {
        return "just now".to_owned();
    }
    let minutes = seconds / 60;
    if minutes < 60 {
        return format!("{minutes}m");
    }
    let hours = minutes / 60;
    if hours < 24 {
        return format!("{hours}h");
    }
    format!("{}d", hours / 24)
}

#[must_use]
pub fn transport_note(note: &str) -> String {
    let trimmed = note.trim();
    let text = trimmed
        .strip_prefix("ERROR:")
        .or_else(|| trimmed.strip_prefix("error:"))
        .map_or(trimmed, str::trim);

    let lower = text.to_ascii_lowercase();
    if let Some(idx) = lower.find("econnrefused") {
        let after = text[idx + "econnrefused".len()..].trim_start();
        let addr = after.split_whitespace().next().unwrap_or("");
        if let Some(colon) = addr.rfind(':') {
            let port: String = addr[colon + 1..]
                .chars()
                .filter(char::is_ascii_digit)
                .collect();
            if !port.is_empty() {
                let name = match port.as_str() {
                    "8182" => "the MCP gateway",
                    "8362" => "the adk daemon",
                    "47931" => "the desk bridge",
                    "8205" => "the relay",
                    "8768" => "awvoice",
                    "10001" => "the awsh chat bridge",
                    _ => "",
                };
                return if name.is_empty() {
                    format!("port {port} is not answering (:{port})")
                } else {
                    format!("{name} is not answering (:{port})")
                };
            }
        }
    }

    if lower.contains("etimedout")
        || lower.contains("timed out")
        || lower.contains("timeout")
        || lower.contains("aborted")
    {
        return format!("no answer in time — {text}");
    }

    if lower.contains("401") || lower.contains("unauthor") {
        return "not signed in (401) — re-mint the session bearer".to_owned();
    }

    text.to_owned()
}

#[must_use]
pub fn is_credential_card(card: &DeckDecision) -> bool {
    card.secret_name
        .as_deref()
        .is_some_and(|s| !s.trim().is_empty())
}

pub fn load_deck_state(paths: &ShellPaths) -> io::Result<DeckState> {
    let dir = paths.decisions_dir();
    if !dir.exists() {
        return Ok(DeckState {
            decisions: Vec::new(),
            open_count: 0,
            total_count: Some(0),
            ended_count: Some(0),
            needs_you_ids: Some(Vec::new()),
            fyi_ids: Some(Vec::new()),
            agent: "aither".to_owned(),
        });
    }

    let mut decisions = Vec::new();
    for entry in fs::read_dir(&dir)? {
        let entry = entry?;
        let path = entry.path();
        if !path.is_file() || path.extension().and_then(|e| e.to_str()) != Some("json") {
            continue;
        }
        let stem = path.file_stem().and_then(|s| s.to_str()).unwrap_or("");
        if !validate_decision_id(stem) {
            continue;
        }
        let Ok(raw) = fs::read_to_string(&path) else {
            continue;
        };
        let Ok(mut card) = serde_json::from_str::<DeckDecision>(&raw) else {
            continue;
        };
        if !validate_decision_id(&card.id) {
            card.id = stem.to_owned();
        }
        decisions.push(card);
    }

    decisions.sort_by(|a, b| {
        b.created_at
            .cmp(&a.created_at)
            .then_with(|| a.id.cmp(&b.id))
    });

    let mut needs_you_ids = Vec::new();
    let mut fyi_ids = Vec::new();
    let mut ended_count = 0usize;
    for card in &decisions {
        let is_fyi = card.kind.as_deref() == Some("fyi");
        if is_fyi {
            fyi_ids.push(card.id.clone());
        } else if card.blocking == Some(true)
            || is_credential_card(card)
            || matches!(card.urgency.as_str(), "high" | "critical")
        {
            needs_you_ids.push(card.id.clone());
        }
        if card.session.as_ref().and_then(|s| s.ended) == Some(true) {
            ended_count += 1;
        }
    }

    let fyi_set: HashSet<&str> = fyi_ids.iter().map(String::as_str).collect();
    let open_count = decisions
        .iter()
        .filter(|d| !fyi_set.contains(d.id.as_str()))
        .count();
    let total_count = decisions.len();

    Ok(DeckState {
        decisions,
        open_count,
        total_count: Some(total_count),
        ended_count: Some(ended_count),
        needs_you_ids: Some(needs_you_ids),
        fyi_ids: Some(fyi_ids),
        agent: "aither".to_owned(),
    })
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct AnsweredRecord {
    id: String,
    action: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    option_key: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    note: Option<String>,
    answered_at: u64,
}

pub fn answer_decision(
    paths: &ShellPaths,
    id: &str,
    option_key: &str,
    note: Option<&str>,
) -> io::Result<DecisionActionResult> {
    if !validate_decision_id(id) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("invalid decision id: {id}"),
        ));
    }
    if option_key.trim().is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "optionKey cannot be empty",
        ));
    }

    let card_path = paths.decisions_dir().join(format!("{id}.json"));
    let answer_path = paths.decision_answers_dir().join(format!("{id}.json"));
    let record = AnsweredRecord {
        id: id.to_owned(),
        action: "answered",
        option_key: Some(option_key.to_owned()),
        note: note.map(str::trim).filter(|s| !s.is_empty()).map(str::to_owned),
        answered_at: now_unix_secs(),
    };
    atomic_write_json(&answer_path, &record)?;
    if card_path.exists() {
        fs::remove_file(&card_path)?;
    }
    Ok(DecisionActionResult {
        ok: true,
        id: id.to_owned(),
        detail: Some(format!("Answered {option_key}")),
    })
}

pub fn cancel_decision(paths: &ShellPaths, id: &str) -> io::Result<DecisionActionResult> {
    if !validate_decision_id(id) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("invalid decision id: {id}"),
        ));
    }
    let card_path = paths.decisions_dir().join(format!("{id}.json"));
    let answer_path = paths.decision_answers_dir().join(format!("{id}.json"));
    let record = AnsweredRecord {
        id: id.to_owned(),
        action: "cancelled",
        option_key: None,
        note: None,
        answered_at: now_unix_secs(),
    };
    atomic_write_json(&answer_path, &record)?;
    if card_path.exists() {
        fs::remove_file(&card_path)?;
    }
    Ok(DecisionActionResult {
        ok: true,
        id: id.to_owned(),
        detail: Some("Dismissed".to_owned()),
    })
}

pub fn submit_credential(
    paths: &ShellPaths,
    id: &str,
    secret_value: &str,
) -> io::Result<DecisionActionResult> {
    if !validate_decision_id(id) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("invalid decision id: {id}"),
        ));
    }
    if secret_value.trim().is_empty() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "secret value cannot be empty",
        ));
    }

    let card_path = paths.decisions_dir().join(format!("{id}.json"));
    let secret_name = if card_path.exists() {
        fs::read_to_string(&card_path)
            .ok()
            .and_then(|raw| serde_json::from_str::<DeckDecision>(&raw).ok())
            .and_then(|card| card.secret_name)
            .filter(|name| validate_secret_name(name))
            .unwrap_or_else(|| id.to_owned())
    } else {
        id.to_owned()
    };

    // Store secret in restricted 0600 file; NEVER echo secret_value into answered record or result.
    let secret_file = paths.credentials_dir().join(format!("{secret_name}.secret"));
    atomic_write_bytes(&secret_file, secret_value.as_bytes(), true)?;

    let answer_path = paths.decision_answers_dir().join(format!("{id}.json"));
    let record = AnsweredRecord {
        id: id.to_owned(),
        action: "credential_submitted",
        option_key: Some(secret_name),
        note: None,
        answered_at: now_unix_secs(),
    };
    atomic_write_json(&answer_path, &record)?;
    if card_path.exists() {
        fs::remove_file(&card_path)?;
    }

    Ok(DecisionActionResult {
        ok: true,
        id: id.to_owned(),
        detail: Some("Stored in Lockbox".to_owned()),
    })
}

#[must_use]
pub fn seed_sample_decisions(paths: &ShellPaths) -> io::Result<()> {
    let now = now_unix_secs();
    let samples = [
        DeckDecision {
            id: "d-credential-gh".to_owned(),
            title: "Provide GitHub release token for open-core check".to_owned(),
            summary: "AitherSec needs a scoped read-only token stored in Lockbox.".to_owned(),
            kind: Some("credential".to_owned()),
            urgency: "high".to_owned(),
            created_at: now.saturating_sub(180),
            options: Vec::new(),
            default_key: String::new(),
            tab: "Security".to_owned(),
            cwd: "/var/mnt/c/AitherOS-Fresh".to_owned(),
            agent: "ignis".to_owned(),
            session_id: None,
            session: None,
            detail: None,
            facts: None,
            subject: None,
            host: None,
            dedupe_key: None,
            recipe: None,
            branch: None,
            blocking: Some(true),
            secret_name: Some("GH_READONLY_TOKEN".to_owned()),
            credential_scope: Some("aitheros/lockbox".to_owned()),
            credential_format: Some("ghp_... or github_pat_...".to_owned()),
            credential_description: Some(
                "Value is written straight to Lockbox and never echoed.".to_owned(),
            ),
        },
        DeckDecision {
            id: "d-sovereign-route".to_owned(),
            title: "Keep Fusion policy pinned to sovereign ($0 local)".to_owned(),
            summary: "Route engineering verification across RTX 5090 + DGX Spark.".to_owned(),
            kind: Some("decision".to_owned()),
            urgency: "normal".to_owned(),
            created_at: now.saturating_sub(420),
            options: vec![
                DecisionOption {
                    key: "pin-sovereign".to_owned(),
                    label: "Pin sovereign ($0 local)".to_owned(),
                    recommended: true,
                    consequence: Some(
                        "Keeps cloud egress disabled and uses local AitherZeal-35B + Qwen4."
                            .to_owned(),
                    ),
                },
                DecisionOption {
                    key: "defer".to_owned(),
                    label: "Defer until next wake".to_owned(),
                    recommended: false,
                    consequence: Some("Leaves current router policy unchanged.".to_owned()),
                },
            ],
            default_key: "pin-sovereign".to_owned(),
            tab: "Router".to_owned(),
            cwd: "/var/mnt/c/AitherOS-Fresh".to_owned(),
            agent: "atlas".to_owned(),
            session_id: None,
            session: None,
            detail: None,
            facts: Some(vec![
                "RTX 5090 :8126 online".to_owned(),
                "DGX Spark 100.64.0.1:8124 online".to_owned(),
            ]),
            subject: None,
            host: None,
            dedupe_key: None,
            recipe: None,
            branch: None,
            blocking: None,
            secret_name: None,
            credential_scope: None,
            credential_format: None,
            credential_description: None,
        },
        DeckDecision {
            id: "d-fyi-backup".to_owned(),
            title: "Nightly AitherStrata snapshot completed".to_owned(),
            summary: "Verified 482 chunks deduplicated with SHA-256 parity.".to_owned(),
            kind: Some("fyi".to_owned()),
            urgency: "low".to_owned(),
            created_at: now.saturating_sub(3600),
            options: vec![DecisionOption {
                key: "ack".to_owned(),
                label: "Acknowledge".to_owned(),
                recommended: true,
                consequence: Some("Dismisses this status card.".to_owned()),
            }],
            default_key: "ack".to_owned(),
            tab: "Strata".to_owned(),
            cwd: "/var/mnt/d/aitheros-ui".to_owned(),
            agent: "terra".to_owned(),
            session_id: None,
            session: None,
            detail: None,
            facts: None,
            subject: None,
            host: None,
            dedupe_key: None,
            recipe: None,
            branch: None,
            blocking: None,
            secret_name: None,
            credential_scope: None,
            credential_format: None,
            credential_description: None,
        },
    ];
    for card in &samples {
        atomic_write_json(&paths.decisions_dir().join(format!("{}.json", card.id)), card)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decision_id_validation_matches_regex() {
        assert!(validate_decision_id("d-123_abc-XYZ"));
        assert!(validate_decision_id("d-a"));
        assert!(!validate_decision_id("d-"));
        assert!(!validate_decision_id("not-d-123"));
        assert!(!validate_decision_id("d-../escape"));
        assert!(!validate_decision_id("d-spaces not allowed"));
        let too_long = format!("d-{}", "a".repeat(81));
        assert!(!validate_decision_id(&too_long));
    }

    #[test]
    fn snake_and_camel_case_deserialization() {
        let json = r#"{
            "id": "d-cred-1",
            "title": "Need token",
            "summary": "Enter key",
            "urgency": "high",
            "created_at": 1700000000,
            "default_key": "ok",
            "session_id": "sess-9",
            "secret_name": "TEST_TOKEN",
            "credential_scope": "lockbox",
            "credential_format": "tok_...",
            "credential_description": "Masked"
        }"#;
        let parsed: DeckDecision = serde_json::from_str(json).expect("parse snake_case");
        assert_eq!(parsed.created_at, 1_700_000_000);
        assert_eq!(parsed.default_key, "ok");
        assert_eq!(parsed.session_id.as_deref(), Some("sess-9"));
        assert_eq!(parsed.secret_name.as_deref(), Some("TEST_TOKEN"));
        let out = serde_json::to_string(&parsed).expect("serialize camelCase");
        assert!(out.contains("\"createdAt\":1700000000"));
        assert!(out.contains("\"secretName\":\"TEST_TOKEN\""));
    }

    #[test]
    fn choice_and_flipper_helpers_match_ts_contract() {
        assert_eq!(
            clean_option_label("Start with: Run tests", "Run tests"),
            "Go ahead"
        );
        assert_eq!(
            clean_option_label("Start with: Build release", "Different title"),
            "Build release"
        );
        assert_eq!(format_age(100, 130), "just now");
        assert_eq!(format_age(100, 220), "2m");
        assert_eq!(format_age(100, 7300), "2h");
        assert_eq!(format_age(0, 172_800), "2d");
        assert_eq!(
            transport_note("ERROR: connect ECONNREFUSED 127.0.0.1:8182"),
            "the MCP gateway is not answering (:8182)"
        );

        let card = DeckDecision {
            id: "d-1".into(),
            title: "Choose route".into(),
            summary: String::new(),
            kind: None,
            urgency: "normal".into(),
            created_at: 100,
            options: vec![
                DecisionOption {
                    key: "a".into(),
                    label: "Same".into(),
                    recommended: false,
                    consequence: None,
                },
                DecisionOption {
                    key: "b".into(),
                    label: "Same".into(),
                    recommended: true,
                    consequence: None,
                },
            ],
            default_key: "b".into(),
            tab: String::new(),
            cwd: String::new(),
            agent: "aither".into(),
            session_id: None,
            session: None,
            detail: None,
            facts: None,
            subject: None,
            host: None,
            dedupe_key: None,
            recipe: None,
            branch: None,
            blocking: None,
            secret_name: None,
            credential_scope: None,
            credential_format: None,
            credential_description: None,
        };
        assert_eq!(primary_choice(&card).unwrap().key, "b");
        let rest = other_choices(&card);
        assert_eq!(rest.len(), 1);
        assert_eq!(rest[0].label, "Same (a)");
    }

    #[test]
    fn credential_submission_never_leaks_secret_in_state_or_result() {
        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));
        seed_sample_decisions(&paths).expect("seed");

        let state = load_deck_state(&paths).expect("load");
        assert_eq!(state.decisions.len(), 3);
        assert_eq!(state.open_count, 2);

        let split = split_flipper(&state);
        assert_eq!(split.flipper.len(), 2);
        assert_eq!(split.flipper[0].id, "d-credential-gh");
        assert_eq!(split.fyi.len(), 1);

        let secret = "super-secret-value-xyz";
        let res = submit_credential(&paths, "d-credential-gh", secret).expect("submit");
        assert!(res.ok);
        assert!(!res.detail.as_deref().unwrap_or("").contains(secret));

        let answer_raw = fs::read_to_string(
            paths
                .decision_answers_dir()
                .join("d-credential-gh.json"),
        )
        .expect("answered file");
        assert!(!answer_raw.contains(secret));

        let stored_secret = fs::read_to_string(
            paths.credentials_dir().join("GH_READONLY_TOKEN.secret"),
        )
        .expect("secret file");
        assert_eq!(stored_secret, secret);

        let after = load_deck_state(&paths).expect("load after");
        assert_eq!(after.decisions.len(), 2);
        assert_eq!(after.open_count, 1);

        let ans = answer_decision(&paths, "d-sovereign-route", "pin-sovereign", Some("LGTM"))
            .expect("answer");
        assert!(ans.ok);
        let can = cancel_decision(&paths, "d-fyi-backup").expect("cancel");
        assert!(can.ok);
        assert_eq!(load_deck_state(&paths).unwrap().decisions.len(), 0);
    }
}
