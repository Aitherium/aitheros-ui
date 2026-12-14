#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

#[cfg(all(feature = "blitz-runtime", feature = "webview-runtime"))]
compile_error!(
    "`blitz-runtime` and `webview-runtime` are mutually exclusive; select `--no-default-features --features webview-runtime` or `--no-default-features --features blitz-runtime`."
);

#[cfg(not(any(feature = "blitz-runtime", feature = "webview-runtime")))]
compile_error!("Either `blitz-runtime` or `webview-runtime` must be enabled for aitheros-shell.");

#[cfg(feature = "blitz-runtime")]
pub mod blitz_host;
pub mod bridge;
pub mod commands;

use std::sync::Arc;

use commands::ShellBackend;

#[cfg(any(not(target_os = "linux"), feature = "webview-runtime", feature = "tauri-shell"))]
fn run_tauri_shell(backend: Arc<ShellBackend>) {
    use commands::tauri_commands;
    use tauri::{Emitter, Manager};

    #[cfg(feature = "blitz-runtime")]
    {
        izumo::set_document_factory(blitz_host::create_blitz_application_document);
    }

    #[cfg(feature = "blitz-runtime")]
    let builder = izumo::builder();
    #[cfg(feature = "webview-runtime")]
    let builder = tauri::Builder::default();

    let backend_for_setup = Arc::clone(&backend);

    let app = builder
        .manage(backend)
        .invoke_handler(tauri::generate_handler![
            tauri_commands::get_runtime_capabilities,
            tauri_commands::get_deck_state,
            tauri_commands::answer_decision,
            tauri_commands::cancel_decision,
            tauri_commands::submit_credential,
            tauri_commands::get_rolodex,
            tauri_commands::save_rolodex,
            tauri_commands::launch_rolodex_item,
            tauri_commands::get_workspace,
            tauri_commands::list_workspaces,
            tauri_commands::switch_workspace,
            tauri_commands::get_settings,
            tauri_commands::save_settings,
            tauri_commands::get_service_health,
            tauri_commands::get_hud_snapshot,
            tauri_commands::send_hud_message,
            tauri_commands::set_blitz_diagnostics,
        ])
        .setup(move |app| {
            #[cfg(all(feature = "blitz-inspector", unix))]
            {
                let cli_control = std::env::args().any(|arg| arg == "--blitz-control");
                let saved_control = backend_for_setup
                    .get_settings()
                    .map(|s| s.blitz_diagnostics)
                    .unwrap_or(false);
                if cli_control || saved_control {
                    let _ = izumo::set_agent_control_enabled(true);
                }
            }
            #[cfg(not(all(feature = "blitz-inspector", unix)))]
            let _ = &backend_for_setup;

            let app_handle = app.handle().clone();
            backend_for_setup.set_event_emitter(Arc::new(move |event, payload| {
                let _ = app_handle.emit(event, payload);
            }));

            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building aitheros-shell");

    app.run(|_app_handle, _event| {});
}

#[cfg(all(target_os = "linux", feature = "blitz-runtime", not(feature = "tauri-shell")))]
fn run_izumo_standalone_shell(backend: Arc<ShellBackend>) {
    izumo::set_document_factory(blitz_host::create_blitz_application_document);

    let mut builder = izumo::App::builder().window(izumo::WindowSpec {
        label: "main".to_owned(),
        identifier: "com.aitherium.aitheros-shell.blitz".to_owned(),
        url: "tauri://localhost/index.html".to_owned(),
        title: "AitherOS Companion Shell".to_owned(),
        width: 1280.0,
        height: 840.0,
        min_width: Some(900.0),
        min_height: Some(600.0),
        ..Default::default()
    });

    let izumo_handle = builder.handle();
    backend.set_event_emitter(Arc::new(move |event, payload| {
        let _ = izumo_handle.emit(event, payload);
    }));

    for &cmd in commands::ALL_COMMAND_NAMES {
        let backend_ref = Arc::clone(&backend);
        builder = builder.command(cmd, move |args| {
            commands::dispatch_json_command(&backend_ref, cmd, &args)
        });
    }

    let backend_for_setup = Arc::clone(&backend);
    builder
        .manage(backend)
        .setup(move |handle| {
            #[cfg(feature = "blitz-inspector")]
            {
                let cli_control = std::env::args().any(|arg| arg == "--blitz-control");
                let saved_control = backend_for_setup
                    .get_settings()
                    .map(|s| s.blitz_diagnostics)
                    .unwrap_or(false);
                if cli_control || saved_control {
                    let _ = izumo::set_agent_control_enabled(true);
                }
            }
            #[cfg(not(feature = "blitz-inspector"))]
            let _ = &backend_for_setup;
            handle.show()?;
            Ok(())
        })
        .run()
        .expect("error while running aitheros-shell (izumo)");
}

fn main() {
    let backend = Arc::new(ShellBackend::from_system());

    #[cfg(any(not(target_os = "linux"), feature = "webview-runtime", feature = "tauri-shell"))]
    run_tauri_shell(backend);

    #[cfg(all(target_os = "linux", feature = "blitz-runtime", not(feature = "tauri-shell")))]
    run_izumo_standalone_shell(backend);
}
