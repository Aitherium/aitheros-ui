use std::fs;
use std::path::{Path, PathBuf};

fn shell_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn collect_files_with_ext(dir: &Path, ext: &str) -> Vec<PathBuf> {
    let mut out = Vec::new();
    if let Ok(entries) = fs::read_dir(dir) {
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                out.extend(collect_files_with_ext(&path, ext));
            } else if path.extension().and_then(|e| e.to_str()) == Some(ext) {
                out.push(path);
            }
        }
    }
    out
}

#[test]
fn dist_bundle_exists_and_is_single_bundle_without_three_or_webgl() {
    let dist_dir = shell_dir().join("dist");
    let index_html = dist_dir.join("index.html");
    assert!(
        index_html.is_file(),
        "expected built frontend entrypoint at {}",
        index_html.display()
    );

    let html = fs::read_to_string(&index_html).expect("read dist/index.html");
    assert!(html.contains("<div id=\"root\"></div>"));

    let js_files = collect_files_with_ext(&dist_dir.join("static"), "js");
    let css_files = collect_files_with_ext(&dist_dir.join("static"), "css");
    assert_eq!(
        js_files.len(),
        1,
        "Blitz requires a single JS bundle (no splitChunks), found: {js_files:?}"
    );
    assert_eq!(
        css_files.len(),
        1,
        "Blitz requires a single CSS bundle, found: {css_files:?}"
    );

    let js = fs::read_to_string(&js_files[0]).expect("read single JS bundle");
    let css = fs::read_to_string(&css_files[0]).expect("read single CSS bundle");

    // Zero three / WebGLRenderer / @pixiv/three-vrm references in the 2D/Blitz bundle.
    for forbidden in ["WebGLRenderer", "@pixiv/three-vrm", "three-vrm"] {
        assert!(
            !js.contains(forbidden),
            "forbidden WebGL/Three reference '{forbidden}' found in {}",
            js_files[0].display()
        );
    }
    let js_lower = js.to_ascii_lowercase();
    assert!(
        !js_lower.contains("webglrenderer") && !js_lower.contains("\"three\""),
        "forbidden three/WebGLRenderer token found in {}",
        js_files[0].display()
    );

    // Blitz DOM compat hooks must be compiled into the bundle.
    assert!(
        js.contains("__azSetSlot"),
        "expected __azSetSlot Blitz DOM compat hook in {}",
        js_files[0].display()
    );
    assert!(
        js.contains("__azAddEL"),
        "expected __azAddEL Blitz DOM compat hook in {}",
        js_files[0].display()
    );

    // Aitherium Obsidian design token CSS vars must be present.
    for token in [
        "--bg-deep",
        "--bg-surface",
        "--border-subtle",
        "--font-sans",
        "--font-mono",
    ] {
        assert!(
            css.contains(token),
            "expected Aitherium Obsidian CSS variable '{token}' in {}",
            css_files[0].display()
        );
    }
}

#[test]
fn shell_cargo_manifest_has_no_crates_vip_or_ekojit_and_declares_dual_runtimes() {
    let manifest_path = shell_dir().join("Cargo.toml");
    let cargo_toml = fs::read_to_string(&manifest_path).expect("read apps/shell/Cargo.toml");

    for forbidden in ["crates.vip", "registry = \"vip\"", "ekojit"] {
        assert!(
            !cargo_toml.contains(forbidden),
            "forbidden private dependency '{forbidden}' found in {}",
            manifest_path.display()
        );
    }

    assert!(
        cargo_toml.contains("webview-runtime ="),
        "expected webview-runtime feature declaration in Cargo.toml"
    );
    assert!(
        cargo_toml.contains("blitz-runtime ="),
        "expected blitz-runtime feature declaration in Cargo.toml"
    );

    // Verify workspace Cargo.toml also has zero crates.vip/ekojit references.
    let workspace_toml_path = shell_dir()
        .parent()
        .and_then(|p| p.parent())
        .expect("workspace root")
        .join("Cargo.toml");
    let workspace_toml = fs::read_to_string(&workspace_toml_path).expect("read root Cargo.toml");
    for forbidden in ["crates.vip", "registry = \"vip\"", "ekojit"] {
        assert!(
            !workspace_toml.contains(forbidden),
            "forbidden private dependency '{forbidden}' found in {}",
            workspace_toml_path.display()
        );
    }

    // Verify mutual exclusivity compile_error! guard in src/main.rs.
    let main_rs = fs::read_to_string(shell_dir().join("src/main.rs")).expect("read src/main.rs");
    assert!(
        main_rs.contains("all(feature = \"blitz-runtime\", feature = \"webview-runtime\")")
            && main_rs.contains("compile_error!"),
        "expected mutually exclusive blitz-runtime/webview-runtime compile_error! guard in src/main.rs"
    );
    assert!(
        main_rs.contains("not(any(feature = \"blitz-runtime\", feature = \"webview-runtime\"))")
            && main_rs.contains("compile_error!"),
        "expected missing runtime compile_error! guard in src/main.rs"
    );

    // Verify Tauri config points frontendDist at "dist".
    let tauri_conf: serde_json::Value = serde_json::from_str(
        &fs::read_to_string(shell_dir().join("tauri.conf.json")).expect("read tauri.conf.json"),
    )
    .expect("parse tauri.conf.json");
    assert_eq!(tauri_conf["build"]["frontendDist"], "dist");
}
