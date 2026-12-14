use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use brotli::CompressorWriter;

const CSS_MARKER: &str = "__AITHEROS_EMBEDDED_CSS__";
const JS_URL: &str = "tauri://localhost/__aitheros__/app.js";

fn only_asset(dir: &Path, extension: &str) -> PathBuf {
    let mut matches = fs::read_dir(dir)
        .unwrap_or_else(|error| panic!("could not read {}: {error}", dir.display()))
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| path.extension().is_some_and(|ext| ext == extension));
    let asset = matches
        .next()
        .unwrap_or_else(|| panic!("no .{extension} asset in {}", dir.display()));
    assert!(
        matches.next().is_none(),
        "expected one .{extension} asset in {}",
        dir.display()
    );
    asset
}

fn compress_asset(path: &Path, output: &Path, quality: u32) -> usize {
    let input =
        fs::read(path).unwrap_or_else(|error| panic!("could not read {}: {error}", path.display()));
    let mut compressed = Vec::new();
    {
        let mut encoder = CompressorWriter::new(&mut compressed, 4096, quality, 22);
        encoder
            .write_all(&input)
            .unwrap_or_else(|error| panic!("could not compress {}: {error}", path.display()));
    }
    fs::write(output, compressed)
        .unwrap_or_else(|error| panic!("could not write embedded asset: {error}"));
    input.len()
}

fn embed_blitz_assets() {
    let manifest = PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR").unwrap());
    let dist = manifest.join("dist");
    let css_path = only_asset(&dist.join("static/css"), "css");
    let js_path = only_asset(&dist.join("static/js"), "js");
    let output_dir = PathBuf::from(std::env::var_os("OUT_DIR").unwrap());
    let quality = if std::env::var("PROFILE").as_deref() == Ok("release") {
        9
    } else {
        2
    };
    let css_len = compress_asset(&css_path, &output_dir.join("embedded.css.br"), quality);
    let js_len = compress_asset(&js_path, &output_dir.join("embedded.js.br"), quality);
    let html = format!(
        "<!doctype html><html><head><title>AitherOS Companion Shell</title><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><style>{CSS_MARKER}</style></head><body><div id=\"root\"></div></body></html>"
    );
    let generated = format!(
        "pub const BLITZ_SHELL_HTML: &str = {html:?};\n\
         pub const BLITZ_CSS_MARKER: &str = {CSS_MARKER:?};\n\
         pub const BLITZ_JS_URL: &str = {JS_URL:?};\n\
         pub const BLITZ_CSS_LEN: usize = {css_len};\n\
         pub const BLITZ_JS_LEN: usize = {js_len};\n\
         pub const BLITZ_CSS_BROTLI: &[u8] = include_bytes!(concat!(env!(\"OUT_DIR\"), \"/embedded.css.br\"));\n\
         pub const BLITZ_JS_BROTLI: &[u8] = include_bytes!(concat!(env!(\"OUT_DIR\"), \"/embedded.js.br\"));\n"
    );
    fs::write(output_dir.join("blitz_embedded.rs"), generated)
        .unwrap_or_else(|error| panic!("could not write Blitz embedded module: {error}"));
    println!("cargo:rerun-if-changed={}", css_path.display());
    println!("cargo:rerun-if-changed={}", js_path.display());
}

fn main() {
    println!("cargo:rerun-if-changed=src");
    println!("cargo:rerun-if-changed=Cargo.toml");
    println!("cargo:rerun-if-changed=tauri.conf.json");
    println!("cargo:rerun-if-changed=tauri.blitz.conf.json");
    println!("cargo:rerun-if-changed=capabilities/default.json");
    println!("cargo:rerun-if-changed=icons");

    if std::env::var_os("CARGO_FEATURE_BLITZ_RUNTIME").is_some() {
        embed_blitz_assets();
    }

    let target_os = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let needs_tauri_build = target_os != "linux"
        || std::env::var_os("CARGO_FEATURE_WEBVIEW_RUNTIME").is_some()
        || std::env::var_os("CARGO_FEATURE_TAURI_SHELL").is_some();
    if needs_tauri_build {
        tauri_build::build();
    }
}
