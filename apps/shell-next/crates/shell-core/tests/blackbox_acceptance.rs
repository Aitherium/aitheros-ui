use std::collections::BTreeMap;
use std::fs;

use aitheros_shell_core::{
    ColorMode, DARKGLASS_PRESETS, DeckDecision, HudMessageStatus, MIN_ROLODEX_SCHEMA_VERSION,
    PLATFORM_TENANT_ID, ROLODEX_SCHEMA_VERSION, RolodexDocument, RolodexItem, ShellPaths,
    SubmitCredentialPayload, WORKSPACE_SCHEMA_VERSION, answer_decision, append_hud_turn,
    build_theme_config, cancel_decision, clean_option_label, default_workspaces, format_age,
    is_credential_card, list_workspaces, load_deck_state, load_hud_snapshot, load_rolodex,
    load_workspace, offline_hud_reply, other_choices, preset_by_id, primary_choice, save_rolodex,
    split_flipper, submit_credential, switch_workspace, sync_darkglass_files, transport_note,
    validate_decision_id,
};
use serde_json::Value;

fn temp_shell_paths() -> (tempfile::TempDir, ShellPaths) {
    let dir = tempfile::tempdir().expect("create tempdir");
    let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));
    (dir, paths)
}

#[test]
fn decision_id_regex_contract_enforced() {
    assert!(validate_decision_id("d-1"));
    assert!(validate_decision_id("d-Aither_OS-09"));
    let max_valid = format!("d-{}", "X".repeat(80));
    assert!(validate_decision_id(&max_valid));

    assert!(!validate_decision_id(""));
    assert!(!validate_decision_id("d-"));
    assert!(!validate_decision_id("x-123"));
    assert!(!validate_decision_id("d-../etc/passwd"));
    assert!(!validate_decision_id("d-has space"));
    assert!(!validate_decision_id("d-has.dot"));
    let too_long = format!("d-{}", "X".repeat(81));
    assert!(!validate_decision_id(&too_long));
}

#[test]
fn decision_camel_and_snake_case_alias_roundtrip() {
    let snake_json = r#"{
        "id": "d-alias-snake-1",
        "title": "Start with: Approve sovereign deploy",
        "summary": "Verify alias parsing",
        "kind": "decision",
        "urgency": "high",
        "created_at": 1734134400,
        "options": [
            {
                "key": "approve",
                "label": "Start with: Approve sovereign deploy",
                "recommended": true,
                "consequence": "Proceeds locally"
            },
            {
                "key": "hold",
                "label": "Hold",
                "recommended": false
            }
        ],
        "default_key": "approve",
        "tab": "Ops",
        "cwd": "/var/mnt/c/AitherOS-Fresh",
        "agent": "atlas",
        "session_id": "sess-42",
        "dedupe_key": "deploy-42",
        "blocking": true,
        "secret_name": "DEPLOY_TOKEN",
        "credential_scope": "aitheros/lockbox",
        "credential_format": "tok_...",
        "credential_description": "Masked input only"
    }"#;

    let parsed: DeckDecision = serde_json::from_str(snake_json).expect("parse snake_case aliases");
    assert_eq!(parsed.created_at, 1_734_134_400);
    assert_eq!(parsed.default_key, "approve");
    assert_eq!(parsed.session_id.as_deref(), Some("sess-42"));
    assert_eq!(parsed.dedupe_key.as_deref(), Some("deploy-42"));
    assert_eq!(parsed.secret_name.as_deref(), Some("DEPLOY_TOKEN"));
    assert_eq!(parsed.credential_scope.as_deref(), Some("aitheros/lockbox"));
    assert_eq!(parsed.credential_format.as_deref(), Some("tok_..."));
    assert_eq!(
        parsed.credential_description.as_deref(),
        Some("Masked input only")
    );
    assert!(is_credential_card(&parsed));

    let serialized = serde_json::to_string(&parsed).expect("serialize to camelCase");
    assert!(serialized.contains("\"createdAt\":1734134400"));
    assert!(serialized.contains("\"defaultKey\":\"approve\""));
    assert!(serialized.contains("\"sessionId\":\"sess-42\""));
    assert!(serialized.contains("\"secretName\":\"DEPLOY_TOKEN\""));
    assert!(serialized.contains("\"credentialScope\":\"aitheros/lockbox\""));

    let reparsed: DeckDecision = serde_json::from_str(&serialized).expect("reparse camelCase");
    assert_eq!(reparsed, parsed);

    // Verify option label cleanup and deduplication helpers.
    assert_eq!(
        clean_option_label("Start with: Approve sovereign deploy", "Approve sovereign deploy"),
        "Go ahead"
    );
    let primary = primary_choice(&parsed).expect("primary choice");
    assert_eq!(primary.key, "approve");
    let others = other_choices(&parsed);
    assert_eq!(others.len(), 1);
    assert_eq!(others[0].key, "hold");
}

#[test]
fn decision_lifecycle_answer_cancel_and_secret_redaction() {
    let (_dir, paths) = temp_shell_paths();
    fs::create_dir_all(paths.decisions_dir()).expect("create decisions dir");

    let card_decision = serde_json::json!({
        "id": "d-route-1",
        "title": "Pin sovereign fusion",
        "summary": "Keep $0 local",
        "kind": "decision",
        "urgency": "high",
        "createdAt": 1734134500,
        "options": [
            { "key": "pin", "label": "Pin", "recommended": true },
            { "key": "skip", "label": "Skip", "recommended": false }
        ],
        "defaultKey": "pin",
        "blocking": true
    });
    let card_fyi = serde_json::json!({
        "id": "d-fyi-1",
        "title": "Snapshot complete",
        "summary": "All chunks verified",
        "kind": "fyi",
        "urgency": "low",
        "createdAt": 1734134100,
        "options": [{ "key": "ack", "label": "Acknowledge", "recommended": true }],
        "defaultKey": "ack"
    });
    let card_cred = serde_json::json!({
        "id": "d-cred-1",
        "title": "Provide Lockbox API Secret",
        "summary": "Needed for verification",
        "kind": "credential",
        "urgency": "critical",
        "createdAt": 1734134600,
        "secretName": "BLACKBOX_TEST_SECRET",
        "blocking": true
    });
    // Invalid ID file should be ignored by load_deck_state.
    let invalid_id_card = serde_json::json!({
        "id": "bad-id",
        "title": "Should be ignored"
    });

    fs::write(
        paths.decisions_dir().join("d-route-1.json"),
        serde_json::to_vec_pretty(&card_decision).unwrap(),
    )
    .unwrap();
    fs::write(
        paths.decisions_dir().join("d-fyi-1.json"),
        serde_json::to_vec_pretty(&card_fyi).unwrap(),
    )
    .unwrap();
    fs::write(
        paths.decisions_dir().join("d-cred-1.json"),
        serde_json::to_vec_pretty(&card_cred).unwrap(),
    )
    .unwrap();
    fs::write(
        paths.decisions_dir().join("bad-id.json"),
        serde_json::to_vec_pretty(&invalid_id_card).unwrap(),
    )
    .unwrap();

    let state = load_deck_state(&paths).expect("load_deck_state");
    assert_eq!(state.decisions.len(), 3);
    assert_eq!(state.open_count, 2);
    assert_eq!(state.total_count, Some(3));
    let flipper = split_flipper(&state);
    assert_eq!(flipper.flipper.len(), 2);
    assert_eq!(flipper.fyi.len(), 1);
    assert_eq!(flipper.fyi[0].id, "d-fyi-1");

    // Answer d-route-1.
    let ans = answer_decision(&paths, "d-route-1", "pin", Some("sovereign only"))
        .expect("answer_decision");
    assert!(ans.ok);
    assert!(!paths.decisions_dir().join("d-route-1.json").exists());
    assert!(paths.decision_answers_dir().join("d-route-1.json").exists());

    // Cancel d-fyi-1.
    let cancel = cancel_decision(&paths, "d-fyi-1").expect("cancel_decision");
    assert!(cancel.ok);
    assert!(!paths.decisions_dir().join("d-fyi-1.json").exists());
    assert!(paths.decision_answers_dir().join("d-fyi-1.json").exists());

    // Submit credential for d-cred-1 and assert secret is never echoed anywhere except lockbox file.
    let sentinel_secret = "ait_secret_sentinel_value_99887766";
    let payload = SubmitCredentialPayload {
        id: "d-cred-1".to_owned(),
        secret_value: sentinel_secret.to_owned(),
    };
    let debug_repr = format!("{payload:?}");
    assert!(!debug_repr.contains(sentinel_secret));

    let cred_res = submit_credential(&paths, &payload.id, &payload.secret_value)
        .expect("submit_credential");
    assert!(cred_res.ok);
    let cred_res_json = serde_json::to_string(&cred_res).unwrap();
    assert!(!cred_res_json.contains(sentinel_secret));

    let answer_raw =
        fs::read_to_string(paths.decision_answers_dir().join("d-cred-1.json")).unwrap();
    assert!(!answer_raw.contains(sentinel_secret));

    let lockbox_file = paths.credentials_dir().join("BLACKBOX_TEST_SECRET.secret");
    assert_eq!(fs::read_to_string(&lockbox_file).unwrap(), sentinel_secret);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = fs::metadata(&lockbox_file).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600);
    }

    let final_state = load_deck_state(&paths).expect("final load_deck_state");
    assert_eq!(final_state.decisions.len(), 0);
    assert_eq!(final_state.open_count, 0);
    let final_state_json = serde_json::to_string(&final_state).unwrap();
    assert!(!final_state_json.contains(sentinel_secret));

    // Helper checks.
    assert_eq!(format_age(1000, 1010), "just now");
    assert_eq!(format_age(1000, 1300), "5m");
    assert_eq!(
        transport_note("ERROR: ECONNREFUSED 127.0.0.1:47931"),
        "the desk bridge is not answering (:47931)"
    );
}

#[test]
fn rolodex_version_19_and_unknown_field_preservation() {
    const _: () = assert!(ROLODEX_SCHEMA_VERSION == 19);
    const _: () = assert!(ROLODEX_SCHEMA_VERSION >= 15);
    const _: () = assert!(MIN_ROLODEX_SCHEMA_VERSION == 15);

    let (_dir, paths) = temp_shell_paths();
    let default_doc = load_rolodex(&paths).expect("default rolodex");
    assert_eq!(default_doc.version, 19);
    assert!(!default_doc.items.is_empty());

    let mut root_extra = BTreeMap::new();
    root_extra.insert("customRootMeta".to_owned(), Value::String("preserve-me".into()));
    let mut item_extra = BTreeMap::new();
    item_extra.insert("customBadge".to_owned(), Value::String("alpha-ops".into()));

    let doc = RolodexDocument {
        version: 19,
        items: vec![RolodexItem {
            id: "custom-ops".to_owned(),
            title: "Custom Ops".to_owned(),
            subtitle: "Black-box entry".to_owned(),
            kind: "app".to_owned(),
            target: "custom-ops".to_owned(),
            deck: "Ops".to_owned(),
            favorite: true,
            open_mode: "window".to_owned(),
            desktop_file: Some("custom-ops.desktop".to_owned()),
            icon: Some("ops-icon".to_owned()),
            admin_only: Some(false),
            order: 42,
            extra: item_extra,
        }],
        extra: root_extra,
    };

    let saved = save_rolodex(&paths, doc).expect("save_rolodex");
    assert_eq!(saved.version, 19);

    let reloaded = load_rolodex(&paths).expect("load_rolodex");
    assert_eq!(reloaded.version, 19);
    assert_eq!(
        reloaded.extra.get("customRootMeta"),
        Some(&Value::String("preserve-me".into()))
    );
    assert_eq!(reloaded.items.len(), 1);
    assert_eq!(
        reloaded.items[0].extra.get("customBadge"),
        Some(&Value::String("alpha-ops".into()))
    );

    // Attempting to save with an older version (e.g. 2) must never downgrade below 19.
    let mut older_attempt = reloaded.clone();
    older_attempt.version = 2;
    let saved_again = save_rolodex(&paths, older_attempt).expect("save_rolodex non-downgrade");
    assert_eq!(saved_again.version, 19);
}

#[test]
fn workspace_switcher_atomic_mirrors_and_no_layout_mode_fields() {
    assert_eq!(WORKSPACE_SCHEMA_VERSION, 1);
    let (_dir, paths) = temp_shell_paths();

    let all = list_workspaces(&paths).expect("list_workspaces");
    let garg = all
        .iter()
        .find(|w| w.tenant_id == "tnt_garg")
        .expect("tnt_garg workspace exists")
        .clone();
    let mut garg_with_extra = garg.clone();
    garg_with_extra
        .extra
        .insert("custom_region".to_owned(), Value::String("ct-dot".into()));
    garg_with_extra
        .extra
        .insert("layout_mode".to_owned(), Value::String("forbidden".into()));
    garg_with_extra
        .extra
        .insert("top_bar_mode".to_owned(), Value::String("forbidden".into()));

    let switched = switch_workspace(&paths, garg_with_extra).expect("switch to tnt_garg");
    assert_eq!(switched.tenant_id, "tnt_garg");

    assert!(paths.workspace_path().exists());
    assert!(paths.active_workspace_path().exists());
    assert!(paths.desk_tenant_path().exists());

    for mirror_path in [
        paths.workspace_path(),
        paths.active_workspace_path(),
        paths.desk_tenant_path(),
    ] {
        let raw = fs::read_to_string(&mirror_path).expect("read workspace mirror");
        assert!(
            !raw.contains("layout_mode"),
            "layout_mode leaked into {}",
            mirror_path.display()
        );
        assert!(
            !raw.contains("top_bar_mode"),
            "top_bar_mode leaked into {}",
            mirror_path.display()
        );
    }

    let ws_raw = fs::read_to_string(paths.workspace_path()).unwrap();
    assert!(ws_raw.contains("custom_region"));

    let active_json: Value =
        serde_json::from_str(&fs::read_to_string(paths.active_workspace_path()).unwrap()).unwrap();
    assert_eq!(active_json["tenant_id"], "tnt_garg");
    assert!(active_json["updatedAt"].as_str().is_some());

    let tenant_json: Value =
        serde_json::from_str(&fs::read_to_string(paths.desk_tenant_path()).unwrap()).unwrap();
    assert_eq!(tenant_json["tenant_id"], "tnt_garg");
    assert_eq!(tenant_json["slug"], "garg");

    let loaded = load_workspace(&paths).expect("load_workspace");
    assert_eq!(loaded.tenant_id, "tnt_garg");

    // Switch back to tnt_aitherium -> desk-tenant.json must be removed.
    let prime = default_workspaces()
        .into_iter()
        .find(|w| w.tenant_id == PLATFORM_TENANT_ID)
        .expect("tnt_aitherium workspace");
    let switched_prime = switch_workspace(&paths, prime).expect("switch to tnt_aitherium");
    assert_eq!(switched_prime.tenant_id, PLATFORM_TENANT_ID);
    assert!(paths.workspace_path().exists());
    assert!(paths.active_workspace_path().exists());
    assert!(
        !paths.desk_tenant_path().exists(),
        "desk-tenant.json must be removed for platform tenant tnt_aitherium"
    );
}

#[test]
fn darkglass_sync_picks_newest_and_supports_all_presets() {
    let required_presets = [
        "obsidian",
        "aitherium-obsidian",
        "uprizeos",
        "gargbot",
        "aither-gold",
        "emerald-ops",
        "crimson-ops",
        "deep-violet",
        "arctic-glass",
    ];
    for id in required_presets {
        assert!(
            DARKGLASS_PRESETS.iter().any(|p| p.id == id),
            "missing DarkGlass preset {id}"
        );
        assert_eq!(preset_by_id(id).id, id);
    }

    // Direction 1: awnix newer than aither.
    let (_dir1, paths1) = temp_shell_paths();
    fs::create_dir_all(paths1.aither_darkglass_path().parent().unwrap()).unwrap();
    fs::create_dir_all(paths1.awnix_darkglass_path().parent().unwrap()).unwrap();

    let mut older_obsidian = build_theme_config("obsidian", ColorMode::Dark);
    older_obsidian.updated_at = 1_700_000_100;
    fs::write(
        paths1.aither_darkglass_path(),
        serde_json::to_vec_pretty(&older_obsidian).unwrap(),
    )
    .unwrap();

    let mut newer_prime = build_theme_config("aitherium-obsidian", ColorMode::Dark);
    newer_prime.updated_at = 1_700_000_900;
    fs::write(
        paths1.awnix_darkglass_path(),
        serde_json::to_vec_pretty(&newer_prime).unwrap(),
    )
    .unwrap();

    let synced1 = sync_darkglass_files(&paths1).expect("sync awnix->aither");
    assert_eq!(synced1.preset, "aitherium-obsidian");
    assert_eq!(synced1.updated_at, 1_700_000_900);
    let aither_after1: Value =
        serde_json::from_str(&fs::read_to_string(paths1.aither_darkglass_path()).unwrap()).unwrap();
    assert_eq!(aither_after1["preset"], "aitherium-obsidian");

    // Direction 2: aither newer than awnix.
    let (_dir2, paths2) = temp_shell_paths();
    fs::create_dir_all(paths2.aither_darkglass_path().parent().unwrap()).unwrap();
    fs::create_dir_all(paths2.awnix_darkglass_path().parent().unwrap()).unwrap();

    let mut newer_obsidian = build_theme_config("obsidian", ColorMode::Dark);
    newer_obsidian.updated_at = 1_700_002_000;
    fs::write(
        paths2.aither_darkglass_path(),
        serde_json::to_vec_pretty(&newer_obsidian).unwrap(),
    )
    .unwrap();

    let mut older_garg = build_theme_config("gargbot", ColorMode::Dark);
    older_garg.updated_at = 1_700_001_000;
    fs::write(
        paths2.awnix_darkglass_path(),
        serde_json::to_vec_pretty(&older_garg).unwrap(),
    )
    .unwrap();

    let synced2 = sync_darkglass_files(&paths2).expect("sync aither->awnix");
    assert_eq!(synced2.preset, "obsidian");
    assert_eq!(synced2.updated_at, 1_700_002_000);
    let awnix_after2: Value =
        serde_json::from_str(&fs::read_to_string(paths2.awnix_darkglass_path()).unwrap()).unwrap();
    assert_eq!(awnix_after2["preset"], "obsidian");
}

#[test]
fn hud_offline_and_timeout_honesty_never_fakes_model_name() {
    let (_dir, paths) = temp_shell_paths();

    let snap = load_hud_snapshot(&paths, false).expect("load offline hud snapshot");
    assert_eq!(snap.bridge_status, "offline");
    assert!(!snap.messages.is_empty());
    assert_eq!(snap.messages[0].status, HudMessageStatus::Offline);
    assert_eq!(snap.messages[0].model, "offline");

    let offline = offline_hud_reply(10001, false);
    assert_eq!(offline.status, HudMessageStatus::Offline);
    assert_eq!(offline.model, "offline");
    assert!(!offline.model.contains("aitherzeal"));
    assert!(!offline.model.contains("qwen"));
    assert!(!offline.model.contains("deepseek"));

    let timeout = offline_hud_reply(10001, true);
    assert_eq!(timeout.status, HudMessageStatus::FallbackTimeout);
    assert_eq!(timeout.model, "fallback (timeout)");
    assert!(!timeout.model.contains("aitherzeal"));
    assert!(!timeout.model.contains("qwen"));
    assert!(!timeout.model.contains("deepseek"));

    append_hud_turn(&paths, "ping", &timeout, false).expect("append_hud_turn");
    let updated = load_hud_snapshot(&paths, false).expect("reload hud snapshot");
    let last = updated.messages.last().expect("last message");
    assert_eq!(last.status, HudMessageStatus::FallbackTimeout);
    assert_eq!(last.model, "fallback (timeout)");
}
