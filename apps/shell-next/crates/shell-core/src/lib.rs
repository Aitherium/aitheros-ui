pub mod decision;
pub mod hud;
pub mod rolodex;
pub mod settings;
pub mod store;
pub mod workspace;

pub use decision::{
    AnswerDecisionPayload, CancelDecisionPayload, ChoiceSummary, DecisionActionResult,
    DecisionOption, DecisionSessionMeta, DeckDecision, DeckState, SplitFlipper,
    SubmitCredentialPayload, answer_decision, cancel_decision, clamp_title, clean_option_label,
    format_age, is_credential_card, load_deck_state, other_choices, primary_choice,
    seed_sample_decisions, split_flipper, submit_credential, transport_note, validate_decision_id,
};
pub use hud::{
    AwshSession, ChatChunkEvent, HudMessage, HudMessageStatus, HudSnapshot, RuntimeCapabilities,
    ServiceHealthProbe, SixPillarsTelemetry, append_hud_turn, load_hud_snapshot, offline_hud_reply,
};
pub use rolodex::{
    MIN_ROLODEX_SCHEMA_VERSION, ROLODEX_SCHEMA_VERSION, RolodexDocument, RolodexItem,
    default_rolodex_items, load_rolodex, save_rolodex,
};
pub use settings::{
    AvatarMode, ColorMode, DARKGLASS_PRESETS, DarkGlassThemeConfig, ShellSettings,
    ThemePresetDefinition, build_theme_config, load_settings, normalize_theme_config, preset_by_id,
    save_settings, sync_darkglass_files,
};
pub use store::ShellPaths;
pub use workspace::{
    PLATFORM_TENANT_ID, WORKSPACE_SCHEMA_VERSION, WorkspaceProfile, default_workspaces,
    list_workspaces, load_workspace, switch_workspace,
};
