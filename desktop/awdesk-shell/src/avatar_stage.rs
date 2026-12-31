/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native Zero-Electron Companion Avatar Stage, Chatterbox Voice Bridge,
//! and Capture Markup Studio for `awdesk-shell` v0.8.0.
//!
//! Exports:
//! - Safe local `.vrm` / `.glb` avatar discovery (`list_local_avatars`, `resolve_avatar_file`)
//! - Honest local `AitherVoice` (:8084 / `AITHER_VOICE_URL`) TTS bridge (`voice_status`, `speak_aither`)
//! - Combined avatar stage state summary (`avatar_stage_state_json`)
//! - Upgraded GPU WebGL2 3D companion stage HTML (`AITHER_AVATAR_STAGE_V2_HTML`) for `/avatar`
//! - Native Obsidian Capture Markup Studio HTML (`AITHER_CAPTURE_STUDIO_HTML`) for `/capture-studio`
//! - Pure-Rust bounded PNG capture decoder & saver (`save_capture_png`)

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashSet;
use std::fs;
use std::io::Read;
use std::net::{TcpStream, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

pub const DEFAULT_VOICE_URL: &str = "http://127.0.0.1:8098";
pub const DEFAULT_VOICE: &str = "chatterbox:aither";
pub const VOICE_CONNECT_TIMEOUT_MS: u64 = 800;
pub const VOICE_READ_TIMEOUT_SECS: u64 = 45;
pub const MAX_CAPTURE_PNG_BYTES: usize = 16 * 1024 * 1024; // 16 MiB hard cap
pub const MAX_VOICE_AUDIO_BYTES: usize = 16 * 1024 * 1024;
const MAX_SPEAK_TEXT_CHARS: usize = 4096;
const PNG_SIGNATURE: [u8; 8] = [0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];

static CAPTURE_SEQ: AtomicU64 = AtomicU64::new(0);
static VOICE_SPEECH_SEQ: AtomicU64 = AtomicU64::new(1);

// ---------------------------------------------------------------------------
// 1. Local Avatar Asset Discovery & Safe Serving (Zero Path Traversal)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct AvatarAsset {
    pub id: String,
    pub name: String,
    pub path: String,
    pub kind: String,
}

fn user_home_dir() -> PathBuf {
    std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from("."))
}

fn default_avatar_scan_roots() -> Vec<PathBuf> {
    let mut roots = Vec::with_capacity(7);
    roots.push(user_home_dir().join(".aither").join("avatars"));

    #[cfg(windows)]
    {
        roots.push(PathBuf::from(r"C:\AitherOS-Data\avatars"));
        roots.push(PathBuf::from(r"D:\aitheros-ui\apps\desk\dist\assets"));
        roots.push(PathBuf::from(r"D:\aitheros-ui\apps\desk\public\assets"));
    }

    #[cfg(not(windows))]
    {
        roots.push(PathBuf::from(r"C:\AitherOS-Data\avatars"));
        roots.push(PathBuf::from("/var/mnt/c/AitherOS-Data/avatars"));
        roots.push(PathBuf::from(r"D:\aitheros-ui\apps\desk\dist\assets"));
        roots.push(PathBuf::from("/var/mnt/d/aitheros-ui/apps/desk/dist/assets"));
        roots.push(PathBuf::from("/mnt/d/aitheros-ui/apps/desk/dist/assets"));
        roots.push(PathBuf::from(r"D:\aitheros-ui\apps\desk\public\assets"));
        roots.push(PathBuf::from("/var/mnt/d/aitheros-ui/apps/desk/public/assets"));
        roots.push(PathBuf::from("/mnt/d/aitheros-ui/apps/desk/public/assets"));
    }

    roots
}

fn avatar_kind_for_path(path: &Path) -> Option<&'static str> {
    let ext = path.extension()?.to_str()?.to_ascii_lowercase();
    match ext.as_str() {
        "vrm" => Some("vrm"),
        "glb" => Some("glb"),
        _ => None,
    }
}

fn slugify_id(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut prev_dash = false;
    for ch in raw.chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
            prev_dash = false;
        } else if ch == '_' || ch == '-' {
            if !out.is_empty() && !prev_dash {
                out.push(ch);
                prev_dash = true;
            }
        } else if !out.is_empty() && !prev_dash {
            out.push('-');
            prev_dash = true;
        }
    }
    let trimmed = out.trim_matches(|c| c == '-' || c == '_');
    if trimmed.is_empty() {
        "avatar".to_string()
    } else {
        trimmed.to_string()
    }
}

fn collect_avatar_file(
    root_canon: &Path,
    file_path: &Path,
    sub_prefix: Option<&str>,
    seen_paths: &mut HashSet<PathBuf>,
    used_ids: &mut HashSet<String>,
    out: &mut Vec<AvatarAsset>,
) {
    let Some(kind) = avatar_kind_for_path(file_path) else {
        return;
    };
    let Ok(meta) = fs::symlink_metadata(file_path) else {
        return;
    };
    if !meta.file_type().is_file() {
        return;
    }
    let Ok(canon) = fs::canonicalize(file_path) else {
        return;
    };
    if !canon.starts_with(root_canon) {
        return;
    }
    if !seen_paths.insert(canon.clone()) {
        return;
    }

    let file_name = match file_path.file_name().and_then(|n| n.to_str()) {
        Some(n) if !n.is_empty() => n.to_string(),
        _ => return,
    };
    let stem = file_path
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or(&file_name);

    let base_id = match sub_prefix {
        Some(sub) if !sub.is_empty() => slugify_id(&format!("{sub}-{stem}")),
        _ => slugify_id(stem),
    };
    let mut unique_id = base_id.clone();
    let mut suffix = 2u32;
    while !used_ids.insert(unique_id.clone()) {
        unique_id = format!("{base_id}-{suffix}");
        suffix += 1;
    }

    out.push(AvatarAsset {
        id: unique_id,
        name: file_name,
        path: canon.to_string_lossy().to_string(),
        kind: kind.to_string(),
    });
}

/// Scans the given root directories (depth 0 + depth 1 only) for `.vrm` and `.glb` files.
/// Rejects symlinks and any path escaping its canonical root.
pub fn list_avatars_in_roots(roots: &[PathBuf]) -> Vec<AvatarAsset> {
    let mut out = Vec::new();
    let mut seen_paths: HashSet<PathBuf> = HashSet::new();
    let mut used_ids: HashSet<String> = HashSet::new();

    for root in roots {
        if !root.is_dir() {
            continue;
        }
        let Ok(root_canon) = fs::canonicalize(root) else {
            continue;
        };
        let Ok(entries) = fs::read_dir(&root_canon) else {
            continue;
        };

        let mut dir_entries: Vec<PathBuf> = entries
            .filter_map(|e| e.ok().map(|entry| entry.path()))
            .collect();
        dir_entries.sort();

        for entry_path in dir_entries {
            let Ok(meta) = fs::symlink_metadata(&entry_path) else {
                continue;
            };
            if meta.file_type().is_file() {
                collect_avatar_file(
                    &root_canon,
                    &entry_path,
                    None,
                    &mut seen_paths,
                    &mut used_ids,
                    &mut out,
                );
            } else if meta.file_type().is_dir() {
                // Depth 1 only (never recurse deeper and never follow symlinked dirs).
                let sub_name = entry_path.file_name().and_then(|n| n.to_str());
                if let Ok(sub_entries) = fs::read_dir(&entry_path) {
                    let mut sub_paths: Vec<PathBuf> = sub_entries
                        .filter_map(|e| e.ok().map(|entry| entry.path()))
                        .collect();
                    sub_paths.sort();
                    for sub_path in sub_paths {
                        collect_avatar_file(
                            &root_canon,
                            &sub_path,
                            sub_name,
                            &mut seen_paths,
                            &mut used_ids,
                            &mut out,
                        );
                    }
                }
            }
        }
    }

    out.sort_by(|a, b| a.id.cmp(&b.id).then_with(|| a.name.cmp(&b.name)));
    out
}

/// Discovers local `.vrm` and `.glb` avatars across `~/.aither/avatars/`,
/// `C:\AitherOS-Data\avatars\`, and `D:\aitheros-ui\apps\desk\public\assets\`
/// (non-recursive + 1 level deep).
pub fn list_local_avatars() -> Vec<AvatarAsset> {
    list_avatars_in_roots(&default_avatar_scan_roots())
}

/// JSON envelope convenience wrapper for `GET /api/avatar/list`.
#[allow(dead_code)]
pub fn list_local_avatars_json() -> Value {
    let avatars = list_local_avatars();
    json!({
        "ok": true,
        "count": avatars.len(),
        "avatars": avatars,
    })
}

fn is_safe_avatar_lookup_key(key: &str) -> bool {
    let trimmed = key.trim();
    if trimmed.is_empty() || trimmed == "." || trimmed == ".." {
        return false;
    }
    if trimmed.contains('/')
        || trimmed.contains('\\')
        || trimmed.contains("..")
        || trimmed.contains('\0')
        || trimmed.contains(':')
    {
        return false;
    }
    true
}

/// Strictly resolves `id_or_name` against an enumerated allowlist of `AvatarAsset`s.
/// Never joins untrusted input directly to a filesystem path.
pub fn resolve_avatar_file_in(id_or_name: &str, assets: &[AvatarAsset]) -> Option<PathBuf> {
    if !is_safe_avatar_lookup_key(id_or_name) {
        return None;
    }
    let needle = id_or_name.trim();
    for asset in assets {
        if asset.id == needle
            || asset.name == needle
            || asset.id.eq_ignore_ascii_case(needle)
            || asset.name.eq_ignore_ascii_case(needle)
        {
            let p = PathBuf::from(&asset.path);
            if p.is_file() && avatar_kind_for_path(&p).is_some() {
                return Some(p);
            }
        }
    }
    None
}

/// Strictly matches `id_or_name` against `list_local_avatars()` (zero path traversal).
pub fn resolve_avatar_file(id_or_name: &str) -> Option<PathBuf> {
    if !is_safe_avatar_lookup_key(id_or_name) {
        return None;
    }
    let assets = list_local_avatars();
    resolve_avatar_file_in(id_or_name, &assets)
}

/// Safe MIME type for serving `.vrm`, `.vrma`, and `.glb` models.
#[allow(dead_code)]
pub fn content_type_for_avatar(path: &Path) -> &'static str {
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase());
    match ext.as_deref() {
        Some("vrm") | Some("vrma") | Some("glb") => "model/gltf-binary",
        Some("gltf") => "model/gltf+json",
        _ => "application/octet-stream",
    }
}

/// Safe MIME type for all `/desk-vrm/` static bundle files (Three.js, `.vrm`, `.vrma`, `.wasm`, `.css`, `.js`).
#[allow(dead_code)]
pub fn content_type_for_desk_vrm(path: &Path) -> &'static str {
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase());
    match ext.as_deref() {
        Some("html") => "text/html; charset=utf-8",
        Some("js") | Some("mjs") => "application/javascript; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        Some("json") => "application/json; charset=utf-8",
        Some("svg") => "image/svg+xml",
        Some("png") => "image/png",
        Some("jpg") | Some("jpeg") => "image/jpeg",
        Some("woff2") => "font/woff2",
        Some("vrm") | Some("vrma") | Some("glb") => "model/gltf-binary",
        Some("gltf") => "model/gltf+json",
        Some("wasm") => "application/wasm",
        _ => "application/octet-stream",
    }
}

/// Safely resolves a relative path inside `/desk-vrm/` against `dist_root`, rejecting traversal (`..`, `\`, `\0`).
#[allow(dead_code)]
pub fn resolve_desk_vrm_asset(rel: &str, dist_root: &Path) -> Option<PathBuf> {
    let clean = rel.trim().trim_start_matches('/');
    let rel_path = if clean.is_empty() { "index.html" } else { clean };
    if rel_path.contains("..")
        || rel_path.contains('\\')
        || rel_path.contains('\0')
        || rel_path.contains(':')
    {
        return None;
    }
    let root_canon = fs::canonicalize(dist_root).ok()?;
    let target_canon = fs::canonicalize(root_canon.join(rel_path)).ok()?;
    if target_canon.starts_with(&root_canon) && target_canon.is_file() {
        Some(target_canon)
    } else {
        None
    }
}

/// Lists available `.vrma` motion-capture files inside `dist_root/assets/animations/`.
#[allow(dead_code)]
pub fn list_desk_vrm_animations(dist_root: &Path) -> Vec<String> {
    let anim_dir = dist_root.join("assets").join("animations");
    let Ok(root_canon) = fs::canonicalize(&anim_dir) else {
        return Vec::new();
    };
    let Ok(entries) = fs::read_dir(&root_canon) else {
        return Vec::new();
    };
    let mut out: Vec<String> = entries
        .filter_map(|e| e.ok())
        .filter_map(|e| {
            let p = e.path();
            if p.is_file()
                && p.extension()
                    .and_then(|x| x.to_str())
                    .map(|x| x.eq_ignore_ascii_case("vrma"))
                    .unwrap_or(false)
            {
                p.file_name()
                    .and_then(|n| n.to_str())
                    .map(|s| s.to_string())
            } else {
                None
            }
        })
        .collect();
    out.sort();
    out
}

/// Resolves the local Aither V2 portrait PNG for `/api/avatar/preview` (used by Left Rail `#avWrap`).
#[allow(dead_code)]
pub fn resolve_avatar_preview_path() -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join("characters").join("aither-v2").join("preview.png"));
            candidates.push(dir.join("ui").join("aither-v2-preview.png"));
        }
    }
    let home = user_home_dir();
    candidates.push(home.join(".aither").join("avatars").join("aither-v2").join("preview.png"));
    candidates.push(PathBuf::from(r"C:\AitherOS-Data\avatars\aither-v2\preview.png"));
    candidates.push(PathBuf::from(r"D:\aitheros-ui\apps\desk\characters\aither-v2\preview.png"));
    #[cfg(not(windows))]
    {
        candidates.push(PathBuf::from("/var/mnt/d/aitheros-ui/apps/desk/characters/aither-v2/preview.png"));
        candidates.push(PathBuf::from("/mnt/d/aitheros-ui/apps/desk/characters/aither-v2/preview.png"));
    }
    candidates.into_iter().find(|p| p.is_file())
}

/// Returns validated PNG bytes for `GET /api/avatar/preview` (real Aither V2 portrait if on disk).
#[allow(dead_code)]
pub fn avatar_preview_png() -> Option<Vec<u8>> {
    let path = resolve_avatar_preview_path()?;
    let bytes = fs::read(path).ok()?;
    if bytes.len() >= PNG_SIGNATURE.len() && bytes[..PNG_SIGNATURE.len()] == PNG_SIGNATURE {
        Some(bytes)
    } else {
        None
    }
}

// ---------------------------------------------------------------------------
// 2. Voice & Chatterbox TTS Bridge (Plane-1 :8098 / :8768 / :8084 / AITHER_VOICE_URL)
// ---------------------------------------------------------------------------

pub fn voice_candidate_urls() -> Vec<String> {
    if let Ok(raw) = std::env::var("AITHER_VOICE_URL") {
        let trimmed = raw.trim().trim_end_matches('/');
        if (trimmed.starts_with("http://") || trimmed.starts_with("https://"))
            && parse_host_port(trimmed).is_some()
        {
            return vec![trimmed.to_string()];
        }
    }
    vec![
        DEFAULT_VOICE_URL.to_string(),
        "http://127.0.0.1:8768".to_string(),
        "http://127.0.0.1:10004".to_string(),
        "http://127.0.0.1:8084".to_string(),
    ]
}

#[allow(dead_code)]
pub fn resolve_voice_base_url() -> String {
    let candidates = voice_candidate_urls();
    for url in &candidates {
        if tcp_reachable(url, 180).is_ok() {
            return url.clone();
        }
    }
    candidates
        .into_iter()
        .next()
        .unwrap_or_else(|| DEFAULT_VOICE_URL.to_string())
}

pub fn normalize_chatterbox_voice(raw: Option<&str>) -> String {
    let trimmed = raw.map(str::trim).unwrap_or("");
    if trimmed.is_empty() {
        return DEFAULT_VOICE.to_string();
    }
    let lowered = trimmed.to_ascii_lowercase();
    let bare = lowered
        .strip_prefix("chatterbox:")
        .or_else(|| lowered.strip_prefix("local:"))
        .unwrap_or(&lowered)
        .trim();
    match bare {
        "aither" | "atlas" | "demi" | "demiurge" | "lyra" | "iris" | "vera" | "hera"
        | "plutus" | "themis" | "saga" | "chaos" | "prometheus" | "athena" | "apollo"
        | "scribe" => {
            let canonical = if bare == "demiurge" { "demi" } else { bare };
            format!("chatterbox:{canonical}")
        }
        _ => DEFAULT_VOICE.to_string(),
    }
}

pub fn apply_tts_phonetics(text: &str) -> String {
    let mut out = text.trim().to_string();
    for (pat, rep) in [
        ("Aitherium", "Eigh-therium"),
        ("aitherium", "Eigh-therium"),
        ("AitherOS", "Eye-ther O S"),
        ("aitheros", "Eye-ther O S"),
        ("a30.sh", "A thirty dot S H"),
        ("opencopilot.dev", "Open Copilot dot dev"),
        ("openaw.org", "Open A W dot org"),
        ("awdesk", "A W desk"),
        ("awdk", "A W D K"),
    ] {
        out = out.replace(pat, rep);
    }
    out
}

fn extract_audio_b64_from_json(body: &Value) -> Option<String> {
    for key in ["audioBase64", "audio_base64", "audio_b64", "audio"] {
        if let Some(raw) = body.get(key).and_then(|x| x.as_str()) {
            let trimmed = raw.trim();
            if trimmed.is_empty() {
                continue;
            }
            let stripped = match trimmed.split_once(',') {
                Some((prefix, rest)) if prefix.to_ascii_lowercase().contains("base64") => rest.trim(),
                _ => trimmed,
            };
            if !stripped.is_empty() {
                return Some(stripped.to_string());
            }
        }
    }
    None
}

#[cfg(all(windows, not(test)))]
struct NativeWavJob {
    wav: Vec<u8>,
    cp: crate::control_plane::ControlPlaneState,
    voice: String,
    speech_id: u64,
}

#[cfg(all(windows, not(test)))]
static NATIVE_WAV_TX: std::sync::OnceLock<std::sync::mpsc::Sender<NativeWavJob>> =
    std::sync::OnceLock::new();

#[cfg(all(windows, not(test)))]
fn play_wav_memory_sync(wav: &[u8]) -> bool {
    if wav.len() < 44 || &wav[..4] != b"RIFF" {
        return false;
    }
    #[link(name = "winmm")]
    extern "system" {
        fn PlaySoundW(psz_sound: *const u8, hmod: isize, fdw_sound: u32) -> i32;
    }
    const SND_SYNC: u32 = 0x0000;
    const SND_NODEFAULT: u32 = 0x0002;
    const SND_MEMORY: u32 = 0x0004;
    // SAFETY: `wav` is a live immutable RIFF buffer held for the entire synchronous call.
    unsafe { PlaySoundW(wav.as_ptr(), 0, SND_MEMORY | SND_SYNC | SND_NODEFAULT) != 0 }
}

/// Plays a WAV buffer natively on Windows speakers via serialized `winmm::PlaySoundW`,
/// bypassing WebView2 autoplay restrictions while keeping SSE speaking state accurate.
/// Returns `true` when native playback was enqueued (so WebView surfaces skip duplicate playback).
pub fn enqueue_native_wav_playback(
    wav: Vec<u8>,
    cp: crate::control_plane::ControlPlaneState,
    voice: String,
    speech_id: u64,
) -> bool {
    #[cfg(all(windows, not(test)))]
    {
        if wav.len() < 44 || &wav[..4] != b"RIFF" {
            return false;
        }
        let tx = NATIVE_WAV_TX.get_or_init(|| {
            let (tx, rx) = std::sync::mpsc::channel::<NativeWavJob>();
            std::thread::spawn(move || {
                while let Ok(job) = rx.recv() {
                    let _ = play_wav_memory_sync(&job.wav);
                    job.cp.push_event(
                        "voice",
                        json!({
                            "speaking": false,
                            "viseme": "sil",
                            "amplitude": 0.0,
                            "voice": job.voice,
                            "speechId": job.speech_id,
                            "nativeAudioPlayed": true,
                        }),
                    );
                }
            });
            tx
        });
        tx.send(NativeWavJob {
            wav,
            cp,
            voice,
            speech_id,
        })
        .is_ok()
    }
    #[cfg(not(all(windows, not(test))))]
    {
        let _ = (wav, cp, voice, speech_id);
        false
    }
}

/// Synthesizes speech via `speak_aither`, stores WAV into `latest_voice_audio` (`/api/voice/audio/latest`),
/// plays natively through Windows speakers (serialized, zero autoplay blocks), and emits the
/// `voice` SSE event for Fairy/Avatar orb animation.
pub fn synthesize_and_emit_voice(
    text: &str,
    voice: Option<&str>,
    cp: &crate::control_plane::ControlPlaneState,
    latest_voice_audio: &std::sync::Arc<std::sync::Mutex<Option<(String, Vec<u8>)>>>,
) -> Value {
    let mut res = speak_aither(text, voice);
    let clean_text = text.trim().to_string();
    if clean_text.is_empty() {
        return res;
    }
    let speech_id = VOICE_SPEECH_SEQ.fetch_add(1, Ordering::Relaxed);
    let mut audio_url: Option<String> = res
        .pointer("/data/audio_url")
        .or_else(|| res.pointer("/data/audioUrl"))
        .and_then(|x| x.as_str())
        .map(|s| s.to_string());
    let mut wav_bytes_opt: Option<Vec<u8>> = None;

    if let Some(b64) = res.get("audioBase64").and_then(|x| x.as_str()) {
        if let Ok(bytes) = decode_base64_strict(b64, MAX_VOICE_AUDIO_BYTES) {
            let ct = res
                .get("contentType")
                .and_then(|x| x.as_str())
                .filter(|s| !s.is_empty())
                .unwrap_or("audio/wav")
                .to_string();
            if let Ok(mut guard) = latest_voice_audio.lock() {
                *guard = Some((ct, bytes.clone()));
            }
            wav_bytes_opt = Some(bytes);
            audio_url = Some("/api/voice/audio/latest".to_string());
            if let Some(obj) = res.as_object_mut() {
                obj.insert("audioUrl".to_string(), json!("/api/voice/audio/latest"));
                obj.insert("speechId".to_string(), json!(speech_id));
            }
        }
    }

    let voice_name = res
        .get("voice")
        .and_then(|x| x.as_str())
        .unwrap_or(DEFAULT_VOICE)
        .to_string();
    let ok_flag = res.get("ok").and_then(|x| x.as_bool()).unwrap_or(false);
    let native_played = if let Some(wav_bytes) = wav_bytes_opt {
        enqueue_native_wav_playback(wav_bytes, cp.clone(), voice_name.clone(), speech_id)
    } else {
        false
    };
    if let Some(obj) = res.as_object_mut() {
        obj.insert("nativeAudioPlayed".to_string(), json!(native_played));
    }

    cp.push_event(
        "voice",
        json!({
            "speaking": true,
            "viseme": "aa",
            "amplitude": 0.82,
            "audioUrl": audio_url,
            "audioBase64": if native_played { Value::Null } else { res.get("audioBase64").cloned().unwrap_or(Value::Null) },
            "nativeAudioPlayed": native_played,
            "speechId": speech_id,
            "text": clean_text,
            "spokenReply": clean_text,
            "voice": voice_name,
            "ok": ok_flag,
        }),
    );

    if !native_played {
        let cp_timer = cp.clone();
        let v_name_bg = voice_name;
        let word_count = clean_text.split_whitespace().count().clamp(2, 16);
        std::thread::spawn(move || {
            const VISEMES: &[(&str, f64)] = &[
                ("oh", 0.85),
                ("ee", 0.62),
                ("aa", 0.92),
                ("ou", 0.54),
            ];
            let steps = word_count.min(8);
            for idx in 0..steps {
                std::thread::sleep(Duration::from_millis(140));
                let (viseme, amp) = VISEMES[idx % VISEMES.len()];
                cp_timer.push_event(
                    "voice",
                    json!({
                        "speaking": true,
                        "viseme": viseme,
                        "amplitude": amp,
                        "voice": v_name_bg,
                        "speechId": speech_id,
                        "nativeAudioPlayed": false,
                    }),
                );
            }
            std::thread::sleep(Duration::from_millis(140));
            cp_timer.push_event(
                "voice",
                json!({
                    "speaking": false,
                    "viseme": "sil",
                    "amplitude": 0.0,
                    "voice": v_name_bg,
                    "speechId": speech_id,
                    "nativeAudioPlayed": false,
                }),
            );
        });
    }

    res
}

fn parse_host_port(base_url: &str) -> Option<(String, u16)> {
    let (scheme, rest) = if let Some(r) = base_url.strip_prefix("http://") {
        ("http", r)
    } else if let Some(r) = base_url.strip_prefix("https://") {
        ("https", r)
    } else {
        return None;
    };
    let authority = rest.split('/').next()?.trim();
    if authority.is_empty() {
        return None;
    }
    // Strip optional userinfo if ever supplied
    let host_port = authority.rsplit('@').next().unwrap_or(authority);
    let default_port = if scheme == "https" { 443 } else { 80 };

    if let Some(bracketed) = host_port.strip_prefix('[') {
        let end = bracketed.find(']')?;
        let host = bracketed[..end].to_string();
        let after = &bracketed[end + 1..];
        let port = if let Some(p_str) = after.strip_prefix(':') {
            p_str.parse::<u16>().ok()?
        } else {
            default_port
        };
        return Some((host, port));
    }

    match host_port.rsplit_once(':') {
        Some((h, p_str)) if !h.is_empty() => {
            let port = p_str.parse::<u16>().ok()?;
            Some((h.to_string(), port))
        }
        _ => Some((host_port.to_string(), default_port)),
    }
}

fn tcp_reachable(base_url: &str, timeout_ms: u64) -> Result<(), String> {
    let (host, port) =
        parse_host_port(base_url).ok_or_else(|| format!("invalid voice endpoint: {base_url}"))?;
    let addrs: Vec<_> = (host.as_str(), port)
        .to_socket_addrs()
        .map_err(|e| format!("dns/addr error for {host}:{port}: {e}"))?
        .collect();
    if addrs.is_empty() {
        return Err(format!("no socket addresses for {host}:{port}"));
    }
    let timeout = Duration::from_millis(timeout_ms);
    let mut last_err = String::from("connection failed");
    for addr in addrs {
        match TcpStream::connect_timeout(&addr, timeout) {
            Ok(_) => return Ok(()),
            Err(e) => last_err = e.to_string(),
        }
    }
    Err(last_err)
}

/// Checks AitherVoice reachability at a specific base URL using an 800ms connect timeout.
/// Reports honest `{ ok: false, offline: true, endpoint }` when unreachable.
pub fn voice_status_for(base_url: &str) -> Value {
    let base = base_url.trim().trim_end_matches('/');
    if let Err(reason) = tcp_reachable(base, VOICE_CONNECT_TIMEOUT_MS) {
        return json!({
            "ok": false,
            "online": false,
            "offline": true,
            "endpoint": base,
            "defaultVoice": DEFAULT_VOICE,
            "error": reason,
        });
    }

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_millis(VOICE_CONNECT_TIMEOUT_MS))
        .timeout(Duration::from_millis(1200))
        .build();

    for path in ["/health", "/v1/chatterbox/status", "/status", "/"] {
        let probe_url = format!("{base}{path}");
        match agent.get(&probe_url).set("Accept", "application/json").call() {
            Ok(resp) => {
                let status = resp.status();
                let health = resp.into_json::<Value>().ok();
                if let Some(ref h) = health {
                    if h.get("chatterbox_ready").and_then(|x| x.as_bool()) == Some(false) {
                        return json!({
                            "ok": false,
                            "online": true,
                            "offline": false,
                            "endpoint": base,
                            "probe": probe_url,
                            "status": status,
                            "defaultVoice": DEFAULT_VOICE,
                            "health": h,
                            "error": "chatterbox_ready is false",
                        });
                    }
                }
                return json!({
                    "ok": true,
                    "online": true,
                    "offline": false,
                    "endpoint": base,
                    "probe": probe_url,
                    "status": status,
                    "defaultVoice": DEFAULT_VOICE,
                    "health": health,
                });
            }
            Err(ureq::Error::Status(code, _)) if code == 404 => continue,
            Err(ureq::Error::Status(code, _)) => {
                return json!({
                    "ok": false,
                    "online": true,
                    "offline": false,
                    "endpoint": base,
                    "probe": probe_url,
                    "status": code,
                    "defaultVoice": DEFAULT_VOICE,
                    "error": format!("AitherVoice returned HTTP {code}"),
                });
            }
            Err(ureq::Error::Transport(t)) => {
                return json!({
                    "ok": false,
                    "online": false,
                    "offline": true,
                    "endpoint": base,
                    "defaultVoice": DEFAULT_VOICE,
                    "error": t.to_string(),
                });
            }
        }
    }

    json!({
        "ok": true,
        "online": true,
        "offline": false,
        "endpoint": base,
        "defaultVoice": DEFAULT_VOICE,
    })
}

/// Checks local Chatterbox TTS (`http://127.0.0.1:8098` Plane-1 -> `:8768` -> `:10004` -> `:8084`,
/// or `AITHER_VOICE_URL` if set) reachability with a short 800ms connect timeout.
pub fn voice_status() -> Value {
    let candidates = voice_candidate_urls();
    let mut first_err: Option<Value> = None;
    for base in &candidates {
        let st = voice_status_for(base);
        if st.get("ok").and_then(|x| x.as_bool()) == Some(true) {
            return st;
        }
        if first_err.is_none() {
            first_err = Some(st);
        }
    }
    first_err.unwrap_or_else(|| voice_status_for(DEFAULT_VOICE_URL))
}

/// Synthesizes speech via a specific AitherVoice / awzeal-plane1 base URL (default voice `chatterbox:aither`).
/// Never fabricates success: returns honest `{ ok: false, offline: true, endpoint }` when offline.
pub fn speak_aither_at(base_url: &str, text: &str, voice: Option<&str>) -> Value {
    let base = base_url.trim().trim_end_matches('/');
    let chosen_voice = normalize_chatterbox_voice(voice);
    let chosen_voice = chosen_voice.as_str();
    let clean_text = text.trim();

    if clean_text.is_empty() {
        return json!({
            "ok": false,
            "offline": false,
            "endpoint": base,
            "voice": chosen_voice,
            "error": "text is required",
        });
    }
    if clean_text.chars().count() > MAX_SPEAK_TEXT_CHARS {
        return json!({
            "ok": false,
            "offline": false,
            "endpoint": base,
            "voice": chosen_voice,
            "error": format!("text exceeds {MAX_SPEAK_TEXT_CHARS} character limit"),
        });
    }

    if let Err(reason) = tcp_reachable(base, VOICE_CONNECT_TIMEOUT_MS) {
        return json!({
            "ok": false,
            "offline": true,
            "endpoint": base,
            "voice": chosen_voice,
            "error": reason,
        });
    }

    let tts_text = apply_tts_phonetics(clean_text);
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_millis(VOICE_CONNECT_TIMEOUT_MS))
        .timeout(Duration::from_secs(VOICE_READ_TIMEOUT_SECS))
        .build();

    let routes: [(&str, Value); 5] = [
        (
            "/v1/audio/speech",
            json!({
                "model": "chatterbox-turbo",
                "input": tts_text,
                "voice": chosen_voice,
                "speed": 1.0,
                "response_format": "wav",
            }),
        ),
        (
            "/v1/speech/synthesize",
            json!({
                "text": tts_text,
                "voice": chosen_voice,
                "backend": "local",
                "format": "wav",
                "language": "en",
            }),
        ),
        (
            "/voice/synthesize",
            json!({
                "text": tts_text,
                "voice": chosen_voice,
                "format": "wav",
            }),
        ),
        (
            "/api/tts",
            json!({
                "text": tts_text,
                "voice": chosen_voice,
                "format": "wav",
            }),
        ),
        (
            "/speak",
            json!({
                "text": tts_text,
                "voice": chosen_voice,
                "format": "wav",
            }),
        ),
    ];

    for (path, payload) in routes {
        let url = format!("{base}{path}");
        match agent
            .post(&url)
            .set("Accept", "audio/wav, audio/*, application/json")
            .set("Content-Type", "application/json")
            .set("X-Priority", "critical")
            .set("X-Caller-Priority", "0")
            .send_json(payload)
        {
            Ok(resp) => {
                let status = resp.status();
                let ct = resp.content_type().to_ascii_lowercase();
                if ct.contains("json") {
                    match resp.into_json::<Value>() {
                        Ok(body) => {
                            let server_ok =
                                body.get("ok").and_then(|x| x.as_bool()).unwrap_or(true);
                            let mut out = json!({
                                "ok": server_ok,
                                "offline": false,
                                "endpoint": url,
                                "voice": chosen_voice,
                                "status": status,
                                "data": body,
                            });
                            if let Some(b64) = extract_audio_b64_from_json(&out["data"]) {
                                if let Ok(raw_bytes) = decode_base64_strict(&b64, MAX_VOICE_AUDIO_BYTES) {
                                    if let Some(obj) = out.as_object_mut() {
                                        obj.insert("contentType".to_string(), json!("audio/wav"));
                                        obj.insert("bytes".to_string(), json!(raw_bytes.len()));
                                        obj.insert("audioBase64".to_string(), json!(b64));
                                    }
                                }
                            }
                            return out;
                        }
                        Err(e) => {
                            return json!({
                                "ok": false,
                                "offline": false,
                                "endpoint": url,
                                "voice": chosen_voice,
                                "status": status,
                                "error": format!("invalid json from voice service: {e}"),
                            });
                        }
                    }
                }

                // Raw audio response (wav/mp3/ogg), strictly capped at MAX_VOICE_AUDIO_BYTES
                let mut buf = Vec::new();
                let mut reader = resp.into_reader().take((MAX_VOICE_AUDIO_BYTES + 1) as u64);
                if let Err(e) = reader.read_to_end(&mut buf) {
                    return json!({
                        "ok": false,
                        "offline": false,
                        "endpoint": url,
                        "voice": chosen_voice,
                        "error": format!("failed reading voice audio stream: {e}"),
                    });
                }
                if buf.len() > MAX_VOICE_AUDIO_BYTES {
                    return json!({
                        "ok": false,
                        "offline": false,
                        "endpoint": url,
                        "voice": chosen_voice,
                        "error": "voice audio payload exceeded 16 MiB cap",
                    });
                }
                let encoded = encode_base64(&buf);
                return json!({
                    "ok": true,
                    "offline": false,
                    "endpoint": url,
                    "voice": chosen_voice,
                    "status": status,
                    "contentType": if ct.is_empty() { "audio/wav".to_string() } else { ct },
                    "bytes": buf.len(),
                    "audioBase64": encoded,
                });
            }
            Err(ureq::Error::Status(code, _)) if code == 404 => continue,
            Err(ureq::Error::Status(code, resp)) => {
                let detail = resp.into_string().unwrap_or_default();
                return json!({
                    "ok": false,
                    "offline": false,
                    "endpoint": url,
                    "voice": chosen_voice,
                    "status": code,
                    "error": if detail.is_empty() {
                        format!("AitherVoice returned HTTP {code}")
                    } else {
                        detail.chars().take(240).collect()
                    },
                });
            }
            Err(ureq::Error::Transport(t)) => {
                return json!({
                    "ok": false,
                    "offline": true,
                    "endpoint": base,
                    "voice": chosen_voice,
                    "error": t.to_string(),
                });
            }
        }
    }

    json!({
        "ok": false,
        "offline": false,
        "endpoint": base,
        "voice": chosen_voice,
        "error": "no supported synthesis route found on AitherVoice endpoint",
    })
}

/// Queries local Chatterbox TTS (`http://127.0.0.1:8098` Plane-1 -> `:8768` -> `:10004` -> `:8084`,
/// or `AITHER_VOICE_URL`, default voice `chatterbox:aither`) or reports honest offline status.
pub fn speak_aither(text: &str, voice: Option<&str>) -> Value {
    let clean = text.trim();
    if clean.is_empty() || clean.chars().count() > MAX_SPEAK_TEXT_CHARS {
        return speak_aither_at(DEFAULT_VOICE_URL, text, voice);
    }
    let candidates = voice_candidate_urls();
    let mut first_err: Option<Value> = None;
    for base in &candidates {
        let res = speak_aither_at(base, text, voice);
        if res.get("ok").and_then(|x| x.as_bool()) == Some(true) {
            return res;
        }
        // If a non-default spirit voice failed on an online server, retry with chatterbox:aither
        if res.get("offline").and_then(|x| x.as_bool()) == Some(false)
            && normalize_chatterbox_voice(voice) != DEFAULT_VOICE
        {
            let retry = speak_aither_at(base, text, Some(DEFAULT_VOICE));
            if retry.get("ok").and_then(|x| x.as_bool()) == Some(true) {
                return retry;
            }
        }
        if first_err.is_none() {
            first_err = Some(res);
        }
    }
    first_err.unwrap_or_else(|| speak_aither_at(DEFAULT_VOICE_URL, text, voice))
}

fn normalize_avatar_mode(mode: &str) -> &'static str {
    match mode.trim().to_ascii_lowercase().as_str() {
        "avatar" => "avatar",
        "fairy" => "fairy",
        "swarm" => "swarm",
        _ => "both",
    }
}

/// Returns a unified JSON snapshot of the companion avatar stage state, local `.vrm`/`.glb`
/// discovery list, and live AitherVoice reachability for `GET /api/avatar/state`.
#[allow(dead_code)]
pub fn avatar_stage_state_json(mode: &str, docked: bool) -> Value {
    let normalized_mode = normalize_avatar_mode(mode);
    let avatars = list_local_avatars();
    let voice = voice_status();
    let desk_dist = crate::daemon::resolve_desk_dist_dir();
    let animations = desk_dist
        .as_deref()
        .map(list_desk_vrm_animations)
        .unwrap_or_default();
    json!({
        "ok": true,
        "mode": normalized_mode,
        "docked": docked,
        "deskVrmAvailable": desk_dist.is_some(),
        "previewAvailable": resolve_avatar_preview_path().is_some(),
        "animations": animations,
        "avatars": avatars,
        "voice": voice,
    })
}

// ---------------------------------------------------------------------------
// 3. Pure-Rust Base64 Codec & Bounded Capture PNG Persistence
// ---------------------------------------------------------------------------

fn b64_val(byte: u8) -> Option<u8> {
    match byte {
        b'A'..=b'Z' => Some(byte - b'A'),
        b'a'..=b'z' => Some(byte - b'a' + 26),
        b'0'..=b'9' => Some(byte - b'0' + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

/// Pure-Rust strict standard Base64 decoder with hard decoded byte cap.
pub fn decode_base64_strict(input: &str, max_bytes: usize) -> Result<Vec<u8>, String> {
    let cleaned: Vec<u8> = input
        .bytes()
        .filter(|b| !b.is_ascii_whitespace())
        .collect();
    if cleaned.is_empty() {
        return Ok(Vec::new());
    }
    if cleaned.len() % 4 != 0 {
        return Err("invalid base64 length".to_string());
    }

    let pad = if cleaned.ends_with(b"==") {
        2
    } else if cleaned.ends_with(b"=") {
        1
    } else {
        0
    };
    let estimated_len = (cleaned.len() / 4)
        .checked_mul(3)
        .ok_or_else(|| "base64 size overflow".to_string())?
        .saturating_sub(pad);
    if estimated_len > max_bytes {
        return Err(format!(
            "decoded payload ({estimated_len} bytes) exceeds {max_bytes} byte cap"
        ));
    }

    let mut out = Vec::with_capacity(estimated_len);
    let chunks = cleaned.chunks_exact(4);
    let total_chunks = cleaned.len() / 4;

    for (idx, chunk) in chunks.enumerate() {
        let is_last = idx + 1 == total_chunks;
        let a = b64_val(chunk[0]).ok_or_else(|| "invalid base64 character".to_string())?;
        let b = b64_val(chunk[1]).ok_or_else(|| "invalid base64 character".to_string())?;

        let c_pad = chunk[2] == b'=';
        let d_pad = chunk[3] == b'=';
        if (c_pad || d_pad) && !is_last {
            return Err("unexpected base64 padding before end".to_string());
        }
        if c_pad && !d_pad {
            return Err("malformed base64 padding".to_string());
        }

        let c = if c_pad {
            0
        } else {
            b64_val(chunk[2]).ok_or_else(|| "invalid base64 character".to_string())?
        };
        let d = if d_pad {
            0
        } else {
            b64_val(chunk[3]).ok_or_else(|| "invalid base64 character".to_string())?
        };

        let triple = ((a as u32) << 18) | ((b as u32) << 12) | ((c as u32) << 6) | (d as u32);
        out.push(((triple >> 16) & 0xFF) as u8);
        if !c_pad {
            out.push(((triple >> 8) & 0xFF) as u8);
        }
        if !d_pad {
            out.push((triple & 0xFF) as u8);
        }
        if out.len() > max_bytes {
            return Err(format!("decoded payload exceeds {max_bytes} byte cap"));
        }
    }

    Ok(out)
}

fn encode_base64(input: &[u8]) -> String {
    const TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(((input.len() + 2) / 3) * 4);
    for chunk in input.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let triple = (b0 << 16) | (b1 << 8) | b2;
        out.push(TABLE[((triple >> 18) & 0x3F) as usize] as char);
        out.push(TABLE[((triple >> 12) & 0x3F) as usize] as char);
        out.push(if chunk.len() > 1 {
            TABLE[((triple >> 6) & 0x3F) as usize] as char
        } else {
            '='
        });
        out.push(if chunk.len() > 2 {
            TABLE[(triple & 0x3F) as usize] as char
        } else {
            '='
        });
    }
    out
}

fn default_captures_dir() -> PathBuf {
    user_home_dir().join("Pictures").join("AitherCaptures")
}

fn strip_png_data_url_prefix(raw: &str) -> &str {
    let trimmed = raw.trim();
    const PREFIX: &str = "data:image/png;base64,";
    if trimmed.len() >= PREFIX.len() && trimmed[..PREFIX.len()].eq_ignore_ascii_case(PREFIX) {
        &trimmed[PREFIX.len()..]
    } else {
        trimmed
    }
}

/// Decodes a base64 PNG (stripping optional `data:image/png;base64,` prefix, enforcing the
/// 16 MiB cap and PNG magic header) and writes `snip-<ts>.png` into `target_dir`.
pub fn save_capture_png_to_dir(base64_png: &str, target_dir: &Path) -> Value {
    let payload = strip_png_data_url_prefix(base64_png);
    if payload.trim().is_empty() {
        return json!({
            "ok": false,
            "error": "empty PNG payload",
        });
    }

    let bytes = match decode_base64_strict(payload, MAX_CAPTURE_PNG_BYTES) {
        Ok(b) => b,
        Err(e) => {
            return json!({
                "ok": false,
                "error": e,
            });
        }
    };

    if bytes.len() < PNG_SIGNATURE.len() || bytes[..PNG_SIGNATURE.len()] != PNG_SIGNATURE {
        return json!({
            "ok": false,
            "error": "payload is not a valid PNG image",
        });
    }

    if let Err(e) = fs::create_dir_all(target_dir) {
        return json!({
            "ok": false,
            "error": format!("failed to create capture directory: {e}"),
        });
    }

    let ts_ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let seq = CAPTURE_SEQ.fetch_add(1, Ordering::Relaxed);
    let filename = if seq == 0 {
        format!("snip-{ts_ms}.png")
    } else {
        format!("snip-{ts_ms}-{seq}.png")
    };
    let dest = target_dir.join(&filename);

    if let Err(e) = fs::write(&dest, &bytes) {
        return json!({
            "ok": false,
            "error": format!("failed to write capture PNG: {e}"),
        });
    }

    json!({
        "ok": true,
        "path": dest.to_string_lossy(),
        "filename": filename,
        "bytes": bytes.len(),
    })
}

/// Decodes a base64 PNG (16 MiB cap) and saves it to `~/Pictures/AitherCaptures/snip-<ts>.png`.
pub fn save_capture_png(base64_png: &str) -> Value {
    save_capture_png_to_dir(base64_png, &default_captures_dir())
}

// ---------------------------------------------------------------------------
// 4. Upgraded GPU WebGL2 3D Companion Avatar & Fairy Stage HTML (`/avatar`)
// ---------------------------------------------------------------------------

pub const AITHER_AVATAR_STAGE_V2_HTML: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Aither Companion Stage v2 · WebGL2 3D</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden; background: transparent !important;
    border: none !important; outline: none !important; box-shadow: none !important;
    font-family: Inter, "Segoe UI", system-ui, sans-serif; user-select: none;
    display: grid; place-items: center; color: #e2e8f0;
  }
  .stage {
    position: relative; width: 120px; height: 120px;
    display: grid; place-items: center;
  }
  .gl-stage {
    position: absolute; inset: 2px; width: 116px; height: 116px;
    pointer-events: none; z-index: 2; border-radius: 50%;
  }
  .voice-ring, .voice-ring-2 {
    position: absolute; inset: 4px; border-radius: 50%; pointer-events: none;
    border: 1.5px solid rgba(56, 189, 248, 0.0); z-index: 1;
    transform: scale(0.92); opacity: 0;
    transition: opacity 160ms ease, transform 160ms ease, border-color 160ms ease;
  }
  .voice-ring-2 {
    inset: 0px; border-color: rgba(139, 92, 246, 0.0);
  }
  .stage.speaking .voice-ring {
    border-color: rgba(56, 189, 248, 0.88);
    box-shadow: 0 0 20px rgba(56, 189, 248, 0.5);
    opacity: 1;
    animation: voicePulse 1.1s ease-out infinite;
  }
  .stage.speaking .voice-ring-2 {
    border-color: rgba(139, 92, 246, 0.76);
    opacity: 0.92;
    animation: voicePulse 1.1s ease-out 0.36s infinite;
  }
  .stage.decision-ping .voice-ring {
    border-color: rgba(56, 189, 248, 0.95);
    box-shadow: 0 0 22px rgba(56, 189, 248, 0.65);
    opacity: 1;
    animation: voicePulse 0.85s ease-out 2;
  }
  .halo {
    position: absolute; inset: 10px; border-radius: 50%; pointer-events: none; z-index: 0;
    background: radial-gradient(circle, rgba(56,189,248,0.34) 0%, rgba(139,92,246,0.16) 54%, transparent 74%);
    animation: breathe 3.4s ease-in-out infinite;
  }
  .stage[data-mode="fairy"] .halo {
    background: radial-gradient(circle, rgba(56,189,248,0.44) 0%, rgba(168,85,247,0.24) 55%, transparent 76%);
  }
  .stage[data-mode="avatar"] .halo {
    background: radial-gradient(circle, rgba(96,165,250,0.34) 0%, rgba(56,189,248,0.18) 56%, transparent 76%);
  }
  .stage[data-mode="swarm"] .halo {
    background: radial-gradient(circle, rgba(245,158,11,0.34) 0%, rgba(56,189,248,0.20) 56%, transparent 76%);
  }
  .orbit {
    position: absolute; inset: 12px; border-radius: 50%; pointer-events: none; z-index: 1;
    animation: spinOrbit 9s linear infinite;
  }
  .stage.gl-ready .orbit { opacity: 0.25; }
  .spark {
    position: absolute; width: 6px; height: 6px; border-radius: 50%;
    background: #93c5fd; box-shadow: 0 0 10px #38bdf8;
    top: -2px; left: 50%; margin-left: -3px;
    opacity: 0.85;
  }
  .spark.s2, .spark.s3 { display: none; }
  .stage[data-mode="swarm"] .spark.s2 {
    display: block; top: auto; bottom: 8px; left: 8px; margin-left: 0;
    background: #c084fc; box-shadow: 0 0 10px #a855f7;
  }
  .stage[data-mode="swarm"] .spark.s3 {
    display: block; top: auto; bottom: 8px; left: auto; right: 8px; margin-left: 0;
    background: #fbbf24; box-shadow: 0 0 10px #f59e0b;
  }
  .stage[data-mode="avatar"] .spark { display: none; }
  .orb-btn {
    position: relative; z-index: 3; width: 66px; height: 66px; border-radius: 50%;
    cursor: pointer; border: 1.5px solid rgba(255,255,255,0.58);
    background: radial-gradient(circle at 36% 30%, #ffffff 0%, #93c5fd 30%, #38bdf8 58%, #101628 100%);
    box-shadow: 0 0 24px rgba(56,189,248,0.52), inset 0 0 12px rgba(255,255,255,0.62);
    display: grid; place-items: center; color: #070a12; font-size: 22px; font-weight: 800;
    transition: transform 140ms ease, box-shadow 140ms ease, border-color 140ms ease, background 140ms ease;
    outline: none;
  }
  .stage.gl-ready .orb-btn {
    background: transparent;
    border-color: rgba(147, 197, 253, 0.22);
    box-shadow: none;
    color: transparent;
  }
  .stage.gl-ready .orb-btn:hover {
    border-color: rgba(56, 189, 248, 0.72);
    box-shadow: 0 0 18px rgba(56, 189, 248, 0.35);
    transform: scale(1.04);
  }
  .stage[data-mode="avatar"]:not(.gl-ready) .orb-btn {
    background: radial-gradient(circle at 38% 30%, #e4e8f0 0%, #60a5fa 36%, #2563eb 68%, #0b1020 100%);
    box-shadow: 0 0 22px rgba(96,165,250,0.52), inset 0 0 10px rgba(255,255,255,0.55);
  }
  .stage[data-mode="swarm"]:not(.gl-ready) .orb-btn {
    background: radial-gradient(circle at 38% 30%, #fef3c7 0%, #38bdf8 38%, #6366f1 70%, #0b1020 100%);
  }
  .orb-btn:hover { transform: scale(1.06); border-color: #ffffff; }
  .orb-btn:active { transform: scale(0.95); }
  .stage.speaking:not(.gl-ready) .orb-btn {
    box-shadow: 0 0 30px rgba(56,189,248,0.9), inset 0 0 14px rgba(255,255,255,0.85);
  }
  .badge {
    position: absolute; top: 2px; right: 2px; z-index: 5;
    min-width: 24px; height: 19px; padding: 0 6px;
    border-radius: 999px; background: rgba(11, 16, 28, 0.94); color: #38bdf8;
    border: 1px solid rgba(56,189,248,0.75);
    font: 700 9.5px/17px "JetBrains Mono", Consolas, monospace;
    text-align: center; box-shadow: 0 4px 12px rgba(0,0,0,0.68);
    display: none; pointer-events: none; white-space: nowrap;
  }
  .badge.on { display: inline-block; }
  .micro-btn {
    position: absolute; z-index: 5; height: 21px; min-width: 21px; padding: 0 5px;
    border-radius: 999px; cursor: pointer;
    background: rgba(10, 14, 24, 0.92); color: #cbd5e1;
    border: 1px solid rgba(148, 163, 184, 0.36);
    font: 700 9px/19px "JetBrains Mono", Consolas, monospace;
    display: inline-flex; align-items: center; justify-content: center;
    box-shadow: 0 4px 10px rgba(0,0,0,0.55);
    transition: border-color 120ms ease, color 120ms ease, transform 120ms ease, background 120ms ease;
    outline: none;
  }
  .micro-btn:hover {
    border-color: #38bdf8; color: #ffffff; background: rgba(56, 189, 248, 0.18);
    transform: scale(1.06);
  }
  .dock-btn { top: 2px; left: 2px; }
  .dock-btn.docked {
    border-color: rgba(56, 189, 248, 0.8); color: #38bdf8;
    background: rgba(56, 189, 248, 0.16);
  }
  .vrm-btn {
    bottom: 22px; right: 1px; display: none;
    border-color: rgba(168, 85, 247, 0.7); color: #e9d5ff;
  }
  .vrm-btn.ready { display: inline-flex; }
  .model-pill {
    position: absolute; bottom: 22px; left: 1px; z-index: 5;
    display: none; align-items: center;
    max-width: 68px; height: 20px; padding: 0 5px;
    border-radius: 999px; background: rgba(9, 13, 24, 0.94);
    border: 1px solid rgba(56, 189, 248, 0.55);
    box-shadow: 0 4px 10px rgba(0,0,0,0.6);
  }
  .model-pill.ready { display: inline-flex; }
  .model-select {
    width: 100%; max-width: 58px; border: none; background: transparent;
    color: #bfdbfe; outline: none; cursor: pointer;
    font: 700 8.5px/1 "JetBrains Mono", Consolas, monospace;
    text-overflow: ellipsis;
  }
  .model-select option { background: #0b101d; color: #e2e8f0; }
  .vrm-meta {
    position: absolute; top: 24px; left: 50%; transform: translateX(-50%);
    z-index: 6; max-width: 114px; padding: 2px 6px; border-radius: 6px;
    background: rgba(7, 10, 18, 0.92); border: 1px solid rgba(168, 85, 247, 0.52);
    color: #e9d5ff; font: 600 8px/1.2 "JetBrains Mono", Consolas, monospace;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    pointer-events: none; opacity: 0; transition: opacity 150ms ease;
  }
  .stage:hover .vrm-meta.loaded, .vrm-meta.flash { opacity: 1; }
  .sse-dot {
    position: absolute; bottom: 5px; right: 6px; z-index: 5;
    width: 6px; height: 6px; border-radius: 50%; pointer-events: none;
    background: rgba(148, 163, 184, 0.45);
    transition: background 200ms ease, box-shadow 200ms ease;
  }
  .sse-dot.live {
    background: #34d399; box-shadow: 0 0 8px rgba(52, 211, 153, 0.9);
  }
  .mode-chip {
    position: absolute; bottom: 1px; left: 50%; transform: translateX(-50%); z-index: 5;
    padding: 2px 8px; border-radius: 999px; cursor: pointer;
    background: rgba(7, 9, 14, 0.92);
    border: 1px solid rgba(56,189,248,0.42); color: #cbd5e1;
    font: 700 8.5px/1.25 "JetBrains Mono", Consolas, monospace;
    letter-spacing: 0.08em; text-transform: uppercase; white-space: nowrap;
    outline: none; transition: border-color 120ms ease, color 120ms ease;
  }
  .mode-chip:hover { border-color: #38bdf8; color: #ffffff; }
  @keyframes breathe {
    0%, 100% { transform: scale(0.95); opacity: 0.85; }
    50% { transform: scale(1.08); opacity: 1; }
  }
  @keyframes spinOrbit {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
  }
  @keyframes voicePulse {
    0% { transform: scale(0.86); opacity: 0.95; }
    100% { transform: scale(1.16); opacity: 0; }
  }
</style>
</head>
<body>
<div class="stage" id="stage" data-mode="both">
  <div class="voice-ring" id="voiceRing"></div>
  <div class="voice-ring-2" id="voiceRing2"></div>
  <div class="halo"></div>
  <div class="orbit" aria-hidden="true">
    <span class="spark s1"></span>
    <span class="spark s2"></span>
    <span class="spark s3"></span>
  </div>
  <canvas id="glStage" class="gl-stage" width="232" height="232" aria-hidden="true"></canvas>
  <button type="button" class="micro-btn dock-btn" id="dockBtn" title="Toggle Left-Drawer Dock / Float" aria-label="Toggle Left-Drawer Dock or Float">◧</button>
  <button type="button" class="orb-btn" id="orbBtn" title="Click: Inbox & Decisions · Double-click: Cycle Mode · Right-click: Alt+Space Radial" aria-label="Aither Companion">✦</button>
  <div class="badge" id="badge" aria-live="polite">0 waiting</div>
  <div class="vrm-meta" id="vrmMeta" aria-live="polite"></div>
  <div class="model-pill" id="modelPill" title="Select local VRM / GLB avatar model">
    <select id="modelSelect" class="model-select" aria-label="Local 3D Avatar Model"></select>
  </div>
  <button type="button" class="micro-btn vrm-btn" id="vrmBtn" title="Launch full 3D VRM / FAIRIES.exe Stage" aria-label="Launch 3D VRM Stage">3D</button>
  <button type="button" class="mode-chip" id="modeTag" title="Click to cycle companion mode">BOTH</button>
  <span class="sse-dot" id="sseDot" title="SSE Event Stream"></span>
</div>
<script>
(() => {
  const MODES = ["both", "avatar", "fairy", "swarm"];
  const GLYPHS = { both: "✦", avatar: "◎", fairy: "✧", swarm: "❖" };
  const MODE_PALETTES = {
    both:   { a: [0.22, 0.74, 0.97], b: [0.38, 0.65, 0.98], eye: [0.91, 0.95, 1.00] },
    avatar: { a: [0.38, 0.65, 0.98], b: [0.55, 0.36, 0.96], eye: [0.91, 0.95, 1.00] },
    fairy:  { a: [0.22, 0.74, 0.97], b: [0.55, 0.36, 0.96], eye: [0.95, 0.94, 1.00] },
    swarm:  { a: [0.96, 0.68, 0.16], b: [0.38, 0.65, 0.98], eye: [1.00, 0.97, 0.88] },
  };

  const stage = document.getElementById("stage");
  const glCanvas = document.getElementById("glStage");
  const orbBtn = document.getElementById("orbBtn");
  const badge = document.getElementById("badge");
  const modeTag = document.getElementById("modeTag");
  const dockBtn = document.getElementById("dockBtn");
  const vrmBtn = document.getElementById("vrmBtn");
  const modelPill = document.getElementById("modelPill");
  const modelSelect = document.getElementById("modelSelect");
  const vrmMeta = document.getElementById("vrmMeta");
  const voiceRing = document.getElementById("voiceRing");
  const sseDot = document.getElementById("sseDot");

  let currentMode = "both";
  let isDocked = false;
  let clickTimer = null;
  let voiceClearTimer = null;
  let decisionPingTimer = null;
  let metaFlashTimer = null;
  let discoveredModels = [];
  let selectedModel = null;
  let loadedModelMeta = null;
  let modelFetchCtrl = null;
  let eventSource = null;

  // Live animation state shared with the 60fps WebGL2 renderer
  const anim = {
    targetYaw: 0,
    targetPitch: 0,
    curQuat: [0, 0, 0, 1],
    pointerActiveAt: 0,
    voiceTarget: 0,
    voiceEnergy: 0,
    speaking: false,
    decisionGlow: 0,
    blinkTimer: 2.8,
    blinkAmount: 0,
    vrmHueShift: 0,
  };

  function post(type, extra) {
    if (window.ipc && window.ipc.postMessage) {
      window.ipc.postMessage(JSON.stringify(Object.assign({ type }, extra || {})));
    }
  }

  function applyMode(mode) {
    const clean = String(mode || "both").toLowerCase();
    currentMode = MODES.includes(clean) ? clean : "both";
    stage.setAttribute("data-mode", currentMode);
    modeTag.textContent = currentMode.toUpperCase();
    orbBtn.textContent = GLYPHS[currentMode] || "✦";
  }

  function cycleMode() {
    const idx = MODES.indexOf(currentMode);
    const next = MODES[(idx + 1) % MODES.length];
    applyMode(next);
    post("shell:run", { cmd: "display.mode." + next });
  }

  function applyDock(docked) {
    isDocked = Boolean(docked);
    dockBtn.classList.toggle("docked", isDocked);
    dockBtn.textContent = isDocked ? "◫" : "◧";
    dockBtn.title = isDocked
      ? "Docked in Left Drawer (click to Float)"
      : "Floating Companion (click to Dock Left Drawer)";
  }

  function applyBadgeCount(count) {
    const n = Math.max(0, Number(count || 0) || 0);
    badge.textContent = n + " waiting";
    badge.title = n + " waiting";
    badge.classList.toggle("on", n > 0);
  }

  function triggerDecisionPing() {
    anim.decisionGlow = 1.0;
    stage.classList.remove("decision-ping");
    void stage.offsetWidth;
    stage.classList.add("decision-ping");
    if (decisionPingTimer) clearTimeout(decisionPingTimer);
    decisionPingTimer = setTimeout(() => {
      stage.classList.remove("decision-ping");
    }, 1750);
  }

  let activeAudioCtx = null;
  let activeAudioSrc = null;

  function playVoiceAudio(p) {
    const b64 = typeof p.audioBase64 === "string" ? p.audioBase64.trim() : "";
    const audioUrl = typeof p.audioUrl === "string" ? p.audioUrl.trim() : "";
    if (!b64 && !audioUrl) return;
    try {
      if (activeAudioSrc) {
        try { activeAudioSrc.stop(); } catch (_) {}
        activeAudioSrc = null;
      }
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!activeAudioCtx) activeAudioCtx = new AC();
      if (activeAudioCtx.state === "suspended") activeAudioCtx.resume().catch(() => {});
      const decodeAndPlay = (buf) => {
        activeAudioCtx.decodeAudioData(buf).then((decoded) => {
          const src = activeAudioCtx.createBufferSource();
          src.buffer = decoded;
          const analyser = activeAudioCtx.createAnalyser();
          analyser.fftSize = 256;
          src.connect(analyser);
          analyser.connect(activeAudioCtx.destination);
          activeAudioSrc = src;
          const data = new Uint8Array(analyser.frequencyBinCount);
          anim.speaking = true;
          stage.classList.add("speaking");
          const pump = () => {
            if (activeAudioSrc !== src) return;
            analyser.getByteFrequencyData(data);
            let sum = 0;
            for (let i = 0; i < data.length; i++) sum += data[i];
            const lvl = Math.min(1, (sum / Math.max(1, data.length)) / 72);
            anim.voiceTarget = Math.max(0.18, lvl);
            requestAnimationFrame(pump);
          };
          src.onended = () => {
            if (activeAudioSrc === src) activeAudioSrc = null;
            anim.speaking = false;
            anim.voiceTarget = 0;
            stage.classList.remove("speaking");
          };
          src.start(0);
          requestAnimationFrame(pump);
        }).catch(() => {});
      };
      if (b64) {
        const raw = atob(b64);
        const bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
        decodeAndPlay(bytes.buffer);
      } else if (audioUrl) {
        fetch(audioUrl).then((r) => r.arrayBuffer()).then(decodeAndPlay).catch(() => {});
      }
    } catch (_) {}
  }

  function applyVoicePulse(payload) {
    const p = payload || {};
    const spokenText = typeof p.text === "string"
      ? p.text
      : (typeof p.spokenReply === "string" ? p.spokenReply : "");
    const rawLevel = typeof p.level === "number" ? p.level : (typeof p.amplitude === "number" ? p.amplitude : null);
    const active = p.speaking === false
      ? false
      : Boolean(p.speaking || p.active || Number(rawLevel || 0) > 0.05 || spokenText.trim().length > 0);
    const level = rawLevel !== null
      ? Math.max(0, Math.min(1, rawLevel))
      : (active ? 0.78 : 0);

    anim.speaking = active;
    anim.voiceTarget = active ? Math.max(0.32, level) : 0;
    stage.classList.toggle("speaking", active);

    if (active) {
      if (p.nativeAudioPlayed !== true) playVoiceAudio(p);
      voiceRing.style.borderWidth = (1.5 + level * 2.0).toFixed(1) + "px";
      if (voiceClearTimer) clearTimeout(voiceClearTimer);
      const estimatedMs = spokenText ? Math.max(1400, Math.min(9000, spokenText.length * 65)) : 3200;
      const ttl = Number(p.durationMs) || estimatedMs;
      if (p.speaking !== true || spokenText.length > 0) {
        voiceClearTimer = setTimeout(() => {
          anim.speaking = false;
          anim.voiceTarget = 0;
          stage.classList.remove("speaking");
        }, Math.max(450, Math.min(15000, ttl)));
      }
    } else if (voiceClearTimer) {
      clearTimeout(voiceClearTimer);
      voiceClearTimer = null;
    }
  }

  // Track pointer for smooth 3D quaternion eye-tracking
  window.addEventListener("pointermove", (e) => {
    const rect = stage.getBoundingClientRect();
    const cx = rect.left + rect.width * 0.5;
    const cy = rect.top + rect.height * 0.5;
    const nx = Math.max(-1, Math.min(1, (e.clientX - cx) / Math.max(48, rect.width * 0.75)));
    const ny = Math.max(-1, Math.min(1, (e.clientY - cy) / Math.max(48, rect.height * 0.75)));
    anim.targetYaw = nx * 0.58;
    anim.targetPitch = ny * 0.42;
    anim.pointerActiveAt = performance.now();
  });

  window.addEventListener("pointerleave", () => {
    anim.targetYaw = 0;
    anim.targetPitch = 0;
  });

  // Left-click: Inbox/Decisions (debounced so double-click cleanly cycles mode)
  orbBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (clickTimer) {
      clearTimeout(clickTimer);
      clickTimer = null;
      return;
    }
    clickTimer = setTimeout(() => {
      clickTimer = null;
      post("shell:run", { cmd: "inbox.open" });
    }, 210);
  });

  // Double-click: cycle display.mode
  orbBtn.addEventListener("dblclick", (e) => {
    e.stopPropagation();
    if (clickTimer) {
      clearTimeout(clickTimer);
      clickTimer = null;
    }
    cycleMode();
  });

  // Mode chip cycles display mode directly
  modeTag.addEventListener("click", (e) => {
    e.stopPropagation();
    cycleMode();
  });

  // Left-Drawer Dock / Float toggle
  dockBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    applyDock(!isDocked);
    post("shell:toggle-left-overlay");
    post("avatar:dock", { docked: isDocked });
  });

  // 1-click full 3D VRM / Rust FAIRIES.exe stage launcher
  vrmBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const activeModel = selectedModel || discoveredModels[0] || null;
    post("shell:run", {
      cmd: "fairy.toggle",
      arg: activeModel ? { modelId: activeModel.id, modelName: activeModel.name } : undefined,
    });
  });

  // Right-click ALWAYS opens the unified Alt+Space Radial on Page 1
  document.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    post("radial:open", { page: 1 });
  });

  window.__aitherDispatch = (ch, payload) => {
    if (ch === "avatar:badge" && payload) {
      applyBadgeCount(payload.waiting);
      if (payload.mode) applyMode(payload.mode);
      if (typeof payload.docked === "boolean") applyDock(payload.docked);
    } else if (ch === "avatar:voice") {
      applyVoicePulse(payload || {});
    } else if (ch === "avatar:mode" && payload && payload.mode) {
      applyMode(payload.mode);
    } else if (ch === "avatar:dock" && payload && typeof payload.docked === "boolean") {
      applyDock(payload.docked);
    }
  };

  // -------------------------------------------------------------------------
  // Binary GLB / VRM Header & JSON Chunk Inspector (Pure JS, Zero CDN)
  // -------------------------------------------------------------------------
  function parseGlbMetadata(buffer, fallbackName) {
    if (!buffer || buffer.byteLength < 20) {
      return { title: fallbackName || "Avatar", author: "Local", bones: 0, format: "binary" };
    }
    const view = new DataView(buffer);
    const magic = view.getUint32(0, true);
    if (magic !== 0x46546C67) {
      return { title: fallbackName || "Avatar", author: "Local", bones: 0, format: "raw" };
    }
    const version = view.getUint32(4, true);
    const totalLen = Math.min(buffer.byteLength, view.getUint32(8, true));
    let offset = 12;
    let gltf = null;

    while (offset + 8 <= totalLen) {
      const chunkLen = view.getUint32(offset, true);
      const chunkType = view.getUint32(offset + 4, true);
      offset += 8;
      if (offset + chunkLen > totalLen) break;
      if (chunkType === 0x4E4F534A) {
        const jsonBytes = new Uint8Array(buffer, offset, chunkLen);
        const text = new TextDecoder("utf-8").decode(jsonBytes);
        try {
          gltf = JSON.parse(text);
        } catch (_) {
          gltf = null;
        }
        break;
      }
      offset += chunkLen;
    }

    if (!gltf || typeof gltf !== "object") {
      return { title: fallbackName || "glTF", author: "Unknown", bones: 0, format: "glTF " + version };
    }

    const exts = gltf.extensions || {};
    const vrm1 = exts.VRMC_vrm || null;
    const vrm0 = exts.VRM || null;
    const vrm1Meta = (vrm1 && vrm1.meta) || {};
    const vrm0Meta = (vrm0 && vrm0.meta) || {};
    const asset = gltf.asset || {};

    const title = String(
      vrm1Meta.name || vrm0Meta.title || (asset.extras && asset.extras.title) || fallbackName || "Aither VRM"
    ).trim();

    let author = "";
    if (Array.isArray(vrm1Meta.authors) && vrm1Meta.authors.length > 0) {
      author = vrm1Meta.authors.map((s) => String(s || "").trim()).filter(Boolean).join(", ");
    } else if (typeof vrm0Meta.author === "string" && vrm0Meta.author.trim()) {
      author = vrm0Meta.author.trim();
    } else if (typeof asset.generator === "string" && asset.generator.trim()) {
      author = asset.generator.trim();
    } else {
      author = "Local VRM";
    }

    let bones = 0;
    if (vrm1 && vrm1.humanoid && vrm1.humanoid.humanBones && typeof vrm1.humanoid.humanBones === "object") {
      bones = Object.keys(vrm1.humanoid.humanBones).length;
    } else if (vrm0 && vrm0.humanoid && Array.isArray(vrm0.humanoid.humanBones)) {
      bones = vrm0.humanoid.humanBones.length;
    } else if (Array.isArray(gltf.skins) && gltf.skins[0] && Array.isArray(gltf.skins[0].joints)) {
      bones = gltf.skins[0].joints.length;
    } else if (Array.isArray(gltf.nodes)) {
      bones = gltf.nodes.length;
    }

    const format = vrm1 ? "VRM 1.0" : (vrm0 ? "VRM 0.x" : ("glTF " + version));
    return { title, author, bones, format };
  }

  function showModelMeta(meta, model) {
    loadedModelMeta = meta;
    const summary = meta.title + " · " + meta.bones + "b";
    const fullTip = meta.title + " (" + meta.format + ") · by " + meta.author + " · " + meta.bones + " bones — click 3D to launch FAIRIES.exe";
    vrmMeta.textContent = summary;
    vrmMeta.title = fullTip;
    vrmMeta.classList.add("loaded", "flash");
    vrmBtn.title = fullTip;
    if (model && typeof model.id === "string") {
      let hash = 0;
      for (let i = 0; i < model.id.length; i++) hash = ((hash * 31) + model.id.charCodeAt(i)) & 0xFFFF;
      anim.vrmHueShift = ((hash % 100) / 100 - 0.5) * 0.14;
    }
    if (metaFlashTimer) clearTimeout(metaFlashTimer);
    metaFlashTimer = setTimeout(() => {
      vrmMeta.classList.remove("flash");
    }, 3400);
  }

  async function inspectLocalModel(model) {
    if (!model || !model.id) return;
    selectedModel = model;
    if (modelFetchCtrl) {
      try { modelFetchCtrl.abort(); } catch (_) {}
    }
    modelFetchCtrl = typeof AbortController === "function" ? new AbortController() : null;
    try {
      const url = "/api/avatar/model?id=" + encodeURIComponent(model.id);
      const resp = await fetch(url, {
        cache: "no-store",
        signal: modelFetchCtrl ? modelFetchCtrl.signal : undefined,
      });
      if (!resp.ok) return;
      const buf = await resp.arrayBuffer();
      const meta = parseGlbMetadata(buf, model.name || model.id);
      showModelMeta(meta, model);
    } catch (_) {
      // Ignore abort or offline fetch cleanly
    }
  }

  function renderModelSelector(models) {
    while (modelSelect.firstChild) {
      modelSelect.removeChild(modelSelect.firstChild);
    }
    models.forEach((m) => {
      const opt = document.createElement("option");
      opt.value = m.id;
      opt.textContent = String(m.name || m.id).replace(/\.(vrm|glb)$/i, "");
      modelSelect.appendChild(opt);
    });
    const hasModels = models.length > 0;
    modelPill.classList.toggle("ready", hasModels);
    vrmBtn.classList.toggle("ready", hasModels);
    if (hasModels) {
      const lead = models[0];
      modelSelect.value = lead.id;
      vrmBtn.title = "3D Stage (" + models.length + " local models · " + String(lead.name || lead.id) + ")";
      inspectLocalModel(lead);
    } else {
      selectedModel = null;
      loadedModelMeta = null;
      vrmMeta.textContent = "";
      vrmMeta.classList.remove("loaded", "flash");
    }
  }

  modelSelect.addEventListener("change", (e) => {
    e.stopPropagation();
    const chosen = discoveredModels.find((m) => m.id === modelSelect.value);
    if (chosen) inspectLocalModel(chosen);
  });

  async function discoverLocalModels() {
    try {
      const resp = await fetch("/api/avatar/list", { cache: "no-store" });
      if (!resp.ok) return;
      const data = await resp.json();
      const list = Array.isArray(data) ? data : (Array.isArray(data.avatars) ? data.avatars : []);
      discoveredModels = list.filter((item) => item && typeof item.id === "string");
      renderModelSelector(discoveredModels);
    } catch (_) {
      // Daemon offline or no models available; keep 3D crystal stage calm
    }
  }

  async function refreshDecisionBadge() {
    try {
      const resp = await fetch("/decisions", { cache: "no-store" });
      if (!resp.ok) return;
      const data = await resp.json();
      const count = typeof data.count === "number"
        ? data.count
        : (Array.isArray(data.decisions) ? data.decisions.length : 0);
      applyBadgeCount(count);
    } catch (_) {}
  }

  // -------------------------------------------------------------------------
  // Live SSE Subscription (`/events`) for Instant Badge, Voice & Mode Updates
  // -------------------------------------------------------------------------
  function safeParseJson(raw) {
    try { return JSON.parse(raw); } catch (_) { return null; }
  }

  function handleSsePayload(kind, data) {
    if (!data || typeof data !== "object") return;
    if (kind === "voice" || data.speaking !== undefined || data.spokenReply !== undefined || data.voice !== undefined) {
      applyVoicePulse(data);
    }
    if (kind === "decision") {
      if (typeof data.waiting === "number") {
        applyBadgeCount(data.waiting);
      } else if (typeof data.count === "number") {
        applyBadgeCount(data.count);
      } else {
        refreshDecisionBadge();
      }
      if (data.action !== "answered") {
        triggerDecisionPing();
      }
    }
    if (kind === "command" && typeof data.id === "string" && data.id.startsWith("display.mode.")) {
      applyMode(data.id.slice("display.mode.".length));
    }
    if (typeof data.mode === "string" && MODES.includes(data.mode.toLowerCase())) {
      applyMode(data.mode);
    }
    if (typeof data.docked === "boolean") {
      applyDock(data.docked);
    }
    if (kind === "avatar" && data.reloadModels) {
      discoverLocalModels();
    }
  }

  function connectEventStream() {
    if (typeof EventSource !== "function") return;
    try {
      if (eventSource) {
        try { eventSource.close(); } catch (_) {}
      }
      eventSource = new EventSource("/events");
      eventSource.onopen = () => {
        sseDot.classList.add("live");
        sseDot.title = "SSE /events connected";
      };
      eventSource.onerror = () => {
        sseDot.classList.remove("live");
        sseDot.title = "SSE /events reconnecting";
      };
      eventSource.addEventListener("decision", (e) => handleSsePayload("decision", safeParseJson(e.data)));
      eventSource.addEventListener("voice", (e) => handleSsePayload("voice", safeParseJson(e.data)));
      eventSource.addEventListener("command", (e) => handleSsePayload("command", safeParseJson(e.data)));
      eventSource.addEventListener("avatar", (e) => handleSsePayload("avatar", safeParseJson(e.data)));
      eventSource.onmessage = (e) => handleSsePayload("message", safeParseJson(e.data));
    } catch (_) {
      sseDot.classList.remove("live");
    }
  }

  // -------------------------------------------------------------------------
  // Self-Contained GPU WebGL2 3D Holographic Aither Avatar & Spirit Renderer
  // -------------------------------------------------------------------------
  function initWebGL2Stage() {
    const gl = glCanvas.getContext("webgl2", {
      alpha: true,
      antialias: true,
      premultipliedAlpha: true,
      powerPreference: "low-power",
    });
    if (!gl) return false;

    const vsSrc = `#version 300 es
precision highp float;
layout(location = 0) in vec3 aPos;
layout(location = 1) in vec3 aNorm;
uniform mat4 uMvp;
uniform mat3 uNormalMat;
uniform float uTime;
uniform float uVoice;
uniform float uBreath;
uniform int uKind;
out vec3 vNorm;
out vec3 vLocal;
void main() {
  vec3 pos = aPos;
  if (uKind == 0) {
    float ripple = sin(pos.y * 7.0 + uTime * 10.0) * 0.045 * uVoice;
    pos *= (1.0 + uBreath * 0.042 + ripple);
  } else if (uKind == 1) {
    pos *= (1.0 + uVoice * 0.14 + uBreath * 0.025);
  } else if (uKind == 3) {
    float wave = sin(pos.x * 18.0 + uTime * 16.0) * 0.5 + 0.5;
    float openAmp = 0.18 + uVoice * (0.95 + wave * 0.65);
    pos.y = pos.y * openAmp;
  }
  vNorm = normalize(uNormalMat * aNorm);
  vLocal = aPos;
  gl_Position = uMvp * vec4(pos, 1.0);
}`;

    const fsSrc = `#version 300 es
precision highp float;
in vec3 vNorm;
in vec3 vLocal;
uniform vec3 uColorA;
uniform vec3 uColorB;
uniform vec3 uEyeColor;
uniform float uVoice;
uniform float uGlow;
uniform float uTime;
uniform int uKind;
out vec4 fragColor;
void main() {
  vec3 N = normalize(vNorm);
  vec3 V = vec3(0.0, 0.0, 1.0);
  vec3 L1 = normalize(vec3(0.42, 0.70, 0.85));
  vec3 L2 = normalize(vec3(-0.62, -0.35, 0.65));
  float ndl1 = max(dot(N, L1), 0.0);
  float ndl2 = max(dot(N, L2), 0.0);
  float fresnel = pow(1.0 - max(dot(N, V), 0.0), 2.2);
  vec3 H = normalize(L1 + V);
  float spec = pow(max(dot(N, H), 0.0), 28.0);

  vec3 col;
  float alpha = 0.92;
  if (uKind == 0) {
    float grad = clamp(vLocal.y * 0.65 + 0.5, 0.0, 1.0);
    vec3 base = mix(uColorB, uColorA, grad);
    col = base * (0.34 + ndl1 * 0.78 + ndl2 * 0.25)
        + uColorA * fresnel * (0.85 + uVoice * 0.65 + uGlow * 0.55)
        + vec3(1.0) * spec * 0.75;
    alpha = 0.86 + fresnel * 0.14;
  } else if (uKind == 1) {
    float pulse = 0.65 + 0.35 * sin(uTime * 5.0 + vLocal.x * 6.0);
    col = mix(uColorA, uColorB, 0.4) * (0.9 + uVoice * 0.7 + uGlow * 0.6) * pulse + vec3(0.4) * spec;
    alpha = 0.72 + uVoice * 0.24;
  } else if (uKind == 2) {
    col = uEyeColor * (1.15 + uGlow * 0.4);
    alpha = 0.98;
  } else if (uKind == 3) {
    col = mix(uColorA, vec3(1.0), 0.42 + uVoice * 0.45);
    alpha = 0.55 + uVoice * 0.45;
  } else {
    col = mix(uColorA, vec3(1.0), 0.55) * (1.0 + uVoice * 0.5);
    alpha = 0.92;
  }
  fragColor = vec4(col * alpha, alpha);
}`;

    function compile(type, src) {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
        gl.deleteShader(sh);
        return null;
      }
      return sh;
    }

    const vs = compile(gl.VERTEX_SHADER, vsSrc);
    const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
    if (!vs || !fs) return false;
    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      gl.deleteProgram(prog);
      return false;
    }

    const uMvp = gl.getUniformLocation(prog, "uMvp");
    const uNormalMat = gl.getUniformLocation(prog, "uNormalMat");
    const uTime = gl.getUniformLocation(prog, "uTime");
    const uVoice = gl.getUniformLocation(prog, "uVoice");
    const uBreath = gl.getUniformLocation(prog, "uBreath");
    const uKind = gl.getUniformLocation(prog, "uKind");
    const uColorA = gl.getUniformLocation(prog, "uColorA");
    const uColorB = gl.getUniformLocation(prog, "uColorB");
    const uEyeColor = gl.getUniformLocation(prog, "uEyeColor");
    const uGlow = gl.getUniformLocation(prog, "uGlow");

    function createMesh(verts) {
      const vao = gl.createVertexArray();
      gl.bindVertexArray(vao);
      const vbo = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 24, 0);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 24, 12);
      gl.bindVertexArray(null);
      return { vao, count: verts.length / 6 };
    }

    function pushTri(out, a, b, c) {
      const ux = b[0] - a[0], uy = b[1] - a[1], uz = b[2] - a[2];
      const vx = c[0] - a[0], vy = c[1] - a[1], vz = c[2] - a[2];
      let nx = uy * vz - uz * vy;
      let ny = uz * vx - ux * vz;
      let nz = ux * vy - uy * vx;
      const len = Math.hypot(nx, ny, nz) || 1;
      nx /= len; ny /= len; nz /= len;
      out.push(
        a[0], a[1], a[2], nx, ny, nz,
        b[0], b[1], b[2], nx, ny, nz,
        c[0], c[1], c[2], nx, ny, nz
      );
    }

    function norm3(v, r) {
      const l = Math.hypot(v[0], v[1], v[2]) || 1;
      return [(v[0] / l) * r, (v[1] / l) * r, (v[2] / l) * r];
    }

    function buildIcosphere(radius, depth) {
      const t = (1 + Math.sqrt(5)) / 2;
      const raw = [
        [-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0],
        [0, -1, t], [0, 1, t], [0, -1, -t], [0, 1, -t],
        [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1],
      ].map((v) => norm3(v, radius));
      let tris = [
        [0,11,5],[0,5,1],[0,1,7],[0,7,10],[0,10,11],
        [1,5,9],[5,11,4],[11,10,2],[10,7,6],[7,1,8],
        [3,9,4],[3,4,2],[3,2,6],[3,6,8],[3,8,9],
        [4,9,5],[2,4,11],[6,2,10],[8,6,7],[9,8,1],
      ].map(([i, j, k]) => [raw[i], raw[j], raw[k]]);

      for (let d = 0; d < depth; d++) {
        const next = [];
        for (const [a, b, c] of tris) {
          const ab = norm3([(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5], radius);
          const bc = norm3([(b[0] + c[0]) * 0.5, (b[1] + c[1]) * 0.5, (b[2] + c[2]) * 0.5], radius);
          const ca = norm3([(c[0] + a[0]) * 0.5, (c[1] + a[1]) * 0.5, (c[2] + a[2]) * 0.5], radius);
          next.push([a, ab, ca], [b, bc, ab], [c, ca, bc], [ab, bc, ca]);
        }
        tris = next;
      }
      const out = [];
      for (const [a, b, c] of tris) pushTri(out, a, b, c);
      return createMesh(out);
    }

    function buildTorus(majorR, minorR, segU, segV) {
      const out = [];
      function pt(u, v) {
        const cu = Math.cos(u), su = Math.sin(u);
        const cv = Math.cos(v), sv = Math.sin(v);
        const r = majorR + minorR * cv;
        return [r * cu, minorR * sv, r * su];
      }
      for (let i = 0; i < segU; i++) {
        const u0 = (i / segU) * Math.PI * 2;
        const u1 = ((i + 1) / segU) * Math.PI * 2;
        for (let j = 0; j < segV; j++) {
          const v0 = (j / segV) * Math.PI * 2;
          const v1 = ((j + 1) / segV) * Math.PI * 2;
          const p00 = pt(u0, v0), p10 = pt(u1, v0), p11 = pt(u1, v1), p01 = pt(u0, v1);
          pushTri(out, p00, p10, p11);
          pushTri(out, p00, p11, p01);
        }
      }
      return createMesh(out);
    }

    function buildDiamond(r) {
      const top = [0, r * 1.4, 0], bot = [0, -r * 1.4, 0];
      const ring = [[r, 0, 0], [0, 0, r], [-r, 0, 0], [0, 0, -r]];
      const out = [];
      for (let i = 0; i < 4; i++) {
        const a = ring[i], b = ring[(i + 1) % 4];
        pushTri(out, top, a, b);
        pushTri(out, bot, b, a);
      }
      return createMesh(out);
    }

    function buildEyeDisc(r, segs) {
      const out = [];
      const center = [0, 0, 0];
      for (let i = 0; i < segs; i++) {
        const a0 = (i / segs) * Math.PI * 2;
        const a1 = ((i + 1) / segs) * Math.PI * 2;
        pushTri(out, center, [Math.cos(a0) * r, Math.sin(a0) * r, 0], [Math.cos(a1) * r, Math.sin(a1) * r, 0]);
      }
      return createMesh(out);
    }

    function buildMouthRibbon(segs) {
      const out = [];
      const halfW = 0.24;
      const halfH = 0.048;
      for (let i = 0; i < segs; i++) {
        const t0 = i / segs;
        const t1 = (i + 1) / segs;
        const x0 = (t0 * 2 - 1) * halfW;
        const x1 = (t1 * 2 - 1) * halfW;
        const env0 = Math.sin(t0 * Math.PI);
        const env1 = Math.sin(t1 * Math.PI);
        const z0 = Math.sqrt(Math.max(0.05, 0.36 - x0 * x0)) * 0.22;
        const z1 = Math.sqrt(Math.max(0.05, 0.36 - x1 * x1)) * 0.22;
        const p00 = [x0, -halfH * env0, z0];
        const p01 = [x0,  halfH * env0, z0];
        const p10 = [x1, -halfH * env1, z1];
        const p11 = [x1,  halfH * env1, z1];
        pushTri(out, p00, p10, p11);
        pushTri(out, p00, p11, p01);
      }
      return createMesh(out);
    }

    const coreMesh = buildIcosphere(0.58, 1);
    const haloMesh = buildTorus(0.92, 0.032, 40, 10);
    const sparkMesh = buildDiamond(0.085);
    const eyeMesh = buildEyeDisc(0.068, 14);
    const mouthMesh = buildMouthRibbon(20);

    function mat4Perspective(fov, aspect, near, far) {
      const f = 1 / Math.tan(fov * 0.5);
      const nf = 1 / (near - far);
      return new Float32Array([
        f / aspect, 0, 0, 0,
        0, f, 0, 0,
        0, 0, (far + near) * nf, -1,
        0, 0, 2 * far * near * nf, 0,
      ]);
    }

    function mat4Mul(a, b) {
      const out = new Float32Array(16);
      for (let c = 0; c < 4; c++) {
        for (let r = 0; r < 4; r++) {
          out[c * 4 + r] =
            a[0 * 4 + r] * b[c * 4 + 0] +
            a[1 * 4 + r] * b[c * 4 + 1] +
            a[2 * 4 + r] * b[c * 4 + 2] +
            a[3 * 4 + r] * b[c * 4 + 3];
        }
      }
      return out;
    }

    function quatFromEuler(pitch, yaw, roll) {
      const cx = Math.cos(pitch * 0.5), sx = Math.sin(pitch * 0.5);
      const cy = Math.cos(yaw * 0.5), sy = Math.sin(yaw * 0.5);
      const cz = Math.cos(roll * 0.5), sz = Math.sin(roll * 0.5);
      return [
        sx * cy * cz - cx * sy * sz,
        cx * sy * cz + sx * cy * sz,
        cx * cy * sz - sx * sy * cz,
        cx * cy * cz + sx * sy * sz,
      ];
    }

    function quatNlerp(a, b, t) {
      let dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3];
      const s = dot < 0 ? -1 : 1;
      const q = [
        a[0] + (s * b[0] - a[0]) * t,
        a[1] + (s * b[1] - a[1]) * t,
        a[2] + (s * b[2] - a[2]) * t,
        a[3] + (s * b[3] - a[3]) * t,
      ];
      const len = Math.hypot(q[0], q[1], q[2], q[3]) || 1;
      return [q[0] / len, q[1] / len, q[2] / len, q[3] / len];
    }

    function mat4FromQuatTRS(q, tx, ty, tz, sx, sy, sz) {
      const [x, y, z, w] = q;
      const x2 = x + x, y2 = y + y, z2 = z + z;
      const xx = x * x2, xy = x * y2, xz = x * z2;
      const yy = y * y2, yz = y * z2, zz = z * z2;
      const wx = w * x2, wy = w * y2, wz = w * z2;
      return new Float32Array([
        (1 - (yy + zz)) * sx, (xy + wz) * sx,       (xz - wy) * sx,       0,
        (xy - wz) * sy,       (1 - (xx + zz)) * sy, (yz + wx) * sy,       0,
        (xz + wy) * sz,       (yz - wx) * sz,       (1 - (xx + yy)) * sz, 0,
        tx,                   ty,                   tz,                   1,
      ]);
    }

    function normalMat3(m) {
      return new Float32Array([
        m[0], m[1], m[2],
        m[4], m[5], m[6],
        m[8], m[9], m[10],
      ]);
    }

    function resizeCanvas() {
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const rect = glCanvas.getBoundingClientRect();
      const w = Math.max(120, Math.round((rect.width || 116) * dpr));
      const h = Math.max(120, Math.round((rect.height || 116) * dpr));
      if (glCanvas.width !== w || glCanvas.height !== h) {
        glCanvas.width = w;
        glCanvas.height = h;
      }
      gl.viewport(0, 0, glCanvas.width, glCanvas.height);
    }

    function drawMesh(mesh, modelMat, vpMat, kind) {
      const mvp = mat4Mul(vpMat, modelMat);
      gl.uniformMatrix4fv(uMvp, false, mvp);
      gl.uniformMatrix3fv(uNormalMat, false, normalMat3(modelMat));
      gl.uniform1i(uKind, kind);
      gl.bindVertexArray(mesh.vao);
      gl.drawArrays(gl.TRIANGLES, 0, mesh.count);
    }

    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    stage.classList.add("gl-ready");

    let lastTs = performance.now();
    function frame(now) {
      const dt = Math.min(0.05, Math.max(0.001, (now - lastTs) * 0.001));
      lastTs = now;
      const t = now * 0.001;

      resizeCanvas();
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.useProgram(prog);

      // Smooth breathing physics + syllable-cadence lip-sync envelope
      const breath = Math.sin(t * 1.9) * 0.5 + 0.5;
      const speechMod = anim.speaking
        ? (0.45 + 0.55 * Math.abs(Math.sin(t * 12.8) * Math.cos(t * 6.7)))
        : 0.0;
      const desiredVoice = anim.speaking ? anim.voiceTarget * speechMod : 0.0;
      anim.voiceEnergy += (desiredVoice - anim.voiceEnergy) * Math.min(1, dt * 14);
      anim.decisionGlow = Math.max(0, anim.decisionGlow - dt * 1.1);

      // Natural eye blink every ~3.6 - 5.4s
      anim.blinkTimer -= dt;
      if (anim.blinkTimer <= 0) {
        anim.blinkAmount = Math.sin(Math.min(1, -anim.blinkTimer / 0.14) * Math.PI);
        if (anim.blinkTimer < -0.14) {
          anim.blinkTimer = 3.4 + ((Math.sin(t * 17.3) * 0.5 + 0.5) * 2.0);
          anim.blinkAmount = 0;
        }
      }

      // Smooth quaternion eye-tracking with subtle idle sway
      const idleAge = (now - anim.pointerActiveAt) * 0.001;
      const idleYaw = idleAge > 2.2 ? Math.sin(t * 0.85) * 0.16 : 0;
      const idlePitch = idleAge > 2.2 ? Math.cos(t * 0.65) * 0.09 : 0;
      const desiredQ = quatFromEuler(
        anim.targetPitch + idlePitch,
        anim.targetYaw + idleYaw,
        Math.sin(t * 1.1) * 0.05
      );
      anim.curQuat = quatNlerp(anim.curQuat, desiredQ, Math.min(1, dt * 8.5));

      const pal = MODE_PALETTES[currentMode] || MODE_PALETTES.both;
      const shift = anim.vrmHueShift;
      gl.uniform3f(uColorA, Math.min(1, Math.max(0, pal.a[0] + shift)), pal.a[1], Math.min(1, Math.max(0, pal.a[2] - shift)));
      gl.uniform3f(uColorB, pal.b[0], Math.min(1, Math.max(0, pal.b[1] + shift * 0.5)), pal.b[2]);
      gl.uniform3f(uEyeColor, pal.eye[0], pal.eye[1], pal.eye[2]);
      gl.uniform1f(uTime, t);
      gl.uniform1f(uVoice, anim.voiceEnergy);
      gl.uniform1f(uBreath, breath);
      gl.uniform1f(uGlow, anim.decisionGlow);

      const proj = mat4Perspective(0.86, glCanvas.width / Math.max(1, glCanvas.height), 0.1, 20.0);
      const view = new Float32Array([
        1, 0, 0, 0,
        0, 1, 0, 0,
        0, 0, 1, 0,
        0, 0, -2.95, 1,
      ]);
      const vp = mat4Mul(proj, view);
      const hoverY = Math.sin(t * 1.9) * 0.055;

      // 1. Crystalline Aither Core
      const coreMat = mat4FromQuatTRS(anim.curQuat, 0, hoverY, 0, 1, 1, 1);
      drawMesh(coreMesh, coreMat, vp, 0);

      // 2. Twin Eye-Tracking Luminous Eyes (mounted on core local frame)
      const eyeScaleY = Math.max(0.12, 1.0 - anim.blinkAmount * 0.88);
      const leftEyeLocal = mat4FromQuatTRS([0, 0, 0, 1], -0.175, 0.11, 0.57, 1.0, eyeScaleY, 1.0);
      const rightEyeLocal = mat4FromQuatTRS([0, 0, 0, 1], 0.175, 0.11, 0.57, 1.0, eyeScaleY, 1.0);
      drawMesh(eyeMesh, mat4Mul(coreMat, leftEyeLocal), vp, 2);
      drawMesh(eyeMesh, mat4Mul(coreMat, rightEyeLocal), vp, 2);

      // 3. Audio-Reactive 3D Lip-Sync Mouth-Wave Ribbon
      const mouthLocal = mat4FromQuatTRS([0, 0, 0, 1], 0, -0.16, 0.49, 1.0, 1.0, 1.0);
      drawMesh(mouthMesh, mat4Mul(coreMat, mouthLocal), vp, 3);

      // 4. Orbital Holographic Halo Ring
      const haloQ = quatFromEuler(0.62 + Math.sin(t * 0.9) * 0.12, t * 0.75, 0.25);
      const haloMat = mat4FromQuatTRS(haloQ, 0, hoverY * 0.5, 0, 1, 1, 1);
      drawMesh(haloMesh, haloMat, vp, 1);

      // 5. Orbiting Spirit Sparks (fairy / both / swarm modes)
      const sparkCount = currentMode === "swarm" ? 3 : (currentMode === "avatar" ? 0 : 1);
      for (let i = 0; i < sparkCount; i++) {
        const angle = t * (1.55 + i * 0.25) + (i * Math.PI * 2) / Math.max(1, sparkCount);
        const radius = 0.98 + anim.voiceEnergy * 0.16;
        const sx = Math.cos(angle) * radius;
        const sy = Math.sin(angle * 1.4) * 0.34 + hoverY;
        const sz = Math.sin(angle) * radius * 0.65;
        const sq = quatFromEuler(t * 1.8, t * 2.2 + i, 0);
        const sparkMat = mat4FromQuatTRS(sq, sx, sy, sz, 1, 1, 1);
        drawMesh(sparkMesh, sparkMat, vp, 4);
      }

      requestAnimationFrame(frame);
    }

    requestAnimationFrame(frame);
    return true;
  }

  applyMode("both");
  applyDock(false);
  initWebGL2Stage();
  discoverLocalModels();
  refreshDecisionBadge();
  connectEventStream();

  // Report tight stage silhouette box for dynamic Win32 click-through when /avatar is mounted directly
  function reportStageBox() {
    try {
      const r = stage.getBoundingClientRect();
      if (r.width > 4 && r.height > 4) {
        post("avatar:boxes", { boxes: [{ x: r.left, y: r.top, w: r.width, h: r.height }] });
      }
    } catch (_) {}
  }
  reportStageBox();
  window.addEventListener("resize", reportStageBox);
})();
</script>
</body>
</html>"##;

// ---------------------------------------------------------------------------
// 5. Native Capture Markup Studio HTML (`/capture-studio`)
// ---------------------------------------------------------------------------

pub const AITHER_CAPTURE_STUDIO_HTML: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>AitherOS Capture Markup Studio</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root {
    --bg: #07080b;
    --panel: #0c0e13;
    --border: rgba(148, 163, 184, 0.22);
    --accent: #38bdf8;
    --text: #e4e8f0;
    --muted: #94a3b8;
  }
  html, body {
    width: 100%; height: 100%; overflow: hidden;
    background: var(--bg); color: var(--text);
    font-family: Inter, "Segoe UI", system-ui, sans-serif;
    display: flex; flex-direction: column;
  }
  .toolbar {
    display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
    padding: 10px 14px; background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  .brand {
    font: 700 12px/1 "JetBrains Mono", Consolas, monospace;
    letter-spacing: 0.08em; text-transform: uppercase; color: var(--accent);
    margin-right: 6px;
  }
  .group {
    display: inline-flex; align-items: center; gap: 4px;
    padding-right: 8px; border-right: 1px solid var(--border);
  }
  .group:last-child { border-right: none; margin-left: auto; padding-right: 0; }
  .btn {
    height: 30px; padding: 0 10px; border-radius: 7px; cursor: pointer;
    border: 1px solid var(--border); background: #141b2d; color: var(--text);
    font: 600 12px/1 Inter, "Segoe UI", sans-serif;
    display: inline-flex; align-items: center; gap: 5px;
    transition: border-color 120ms ease, background 120ms ease, color 120ms ease;
  }
  .btn:hover { border-color: var(--accent); color: #ffffff; }
  .btn.active {
    background: rgba(56, 189, 248, 0.16); border-color: var(--accent); color: var(--accent);
  }
  .btn.primary {
    background: rgba(56, 189, 248, 0.18); border-color: rgba(56, 189, 248, 0.65); color: #e4e8f0;
  }
  .btn.danger:hover { border-color: #ef4444; color: #fecaca; }
  .swatch {
    width: 20px; height: 20px; border-radius: 50%; cursor: pointer;
    border: 2px solid transparent; outline: none;
  }
  .swatch.active { border-color: #ffffff; transform: scale(1.1); }
  .size-range { width: 74px; accent-color: var(--accent); cursor: pointer; }
  .workspace {
    flex: 1; position: relative; overflow: auto;
    display: grid; place-items: center; padding: 18px;
    background:
      radial-gradient(circle at 20% 20%, rgba(56, 189, 248, 0.05), transparent 45%),
      repeating-conic-gradient(#0b101b 0% 25%, #0f1624 0% 50%) 50% / 20px 20px;
  }
  canvas {
    max-width: 100%; max-height: 100%;
    border-radius: 10px; border: 1px solid rgba(56, 189, 248, 0.28);
    box-shadow: 0 18px 48px rgba(0, 0, 0, 0.65);
    cursor: crosshair; touch-action: none; background: #0c111d;
  }
  .statusbar {
    height: 30px; padding: 0 14px; background: var(--panel);
    border-top: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    font: 500 11.5px/1 "JetBrains Mono", Consolas, monospace; color: var(--muted);
  }
  .status-msg { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .status-msg.ok { color: #34d399; }
  .status-msg.err { color: #f87171; }
  .hidden-input { display: none; }
</style>
</head>
<body>
<div class="toolbar" role="toolbar" aria-label="Capture Markup Tools">
  <span class="brand">✦ Capture Studio</span>
  <div class="group" id="toolGroup">
    <button type="button" class="btn active" data-tool="pen" title="Pen (1)">✎ Pen</button>
    <button type="button" class="btn" data-tool="arrow" title="Arrow (2)">↗ Arrow</button>
    <button type="button" class="btn" data-tool="rect" title="Rectangle (3)">▭ Rect</button>
    <button type="button" class="btn" data-tool="highlighter" title="Highlighter (4)">Marker</button>
    <button type="button" class="btn" data-tool="redact" title="Blur / Redact (5)">▦ Blur/Redact</button>
  </div>
  <div class="group" id="colorGroup" aria-label="Stroke Color"></div>
  <div class="group">
    <label for="sizeRange" style="font-size:11px;color:#94a3b8;">Size</label>
    <input id="sizeRange" class="size-range" type="range" min="2" max="28" value="4" />
  </div>
  <div class="group">
    <button type="button" class="btn" id="openBtn" title="Load PNG/JPG">Open</button>
    <button type="button" class="btn" id="undoBtn" title="Undo (Ctrl+Z)">↶ Undo</button>
    <button type="button" class="btn danger" id="clearBtn" title="Clear Canvas">✕ Clear</button>
  </div>
  <div class="group">
    <button type="button" class="btn" id="copyBtn" title="Copy PNG to Clipboard (Ctrl+C)">⧉ Copy PNG</button>
    <button type="button" class="btn primary" id="saveBtn" title="Save PNG to ~/Pictures/AitherCaptures (Ctrl+S)">⬇ Save PNG</button>
  </div>
  <input id="fileInput" class="hidden-input" type="file" accept="image/png,image/jpeg,image/webp" />
</div>
<div class="workspace" id="workspace">
  <canvas id="canvas" width="1280" height="720"></canvas>
</div>
<div class="statusbar">
  <span class="status-msg" id="statusMsg">Ready · Paste an image (Ctrl+V), drop a screenshot, or annotate directly.</span>
  <span id="dimLabel">1280 × 720</span>
</div>
<script>
(() => {
  const SWATCHES = ["#38bdf8", "#f59e0b", "#ef4444", "#60a5fa", "#e4e8f0", "#07080b"];
  const MAX_HISTORY = 32;

  const canvas = document.getElementById("canvas");
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const toolGroup = document.getElementById("toolGroup");
  const colorGroup = document.getElementById("colorGroup");
  const sizeRange = document.getElementById("sizeRange");
  const statusMsg = document.getElementById("statusMsg");
  const dimLabel = document.getElementById("dimLabel");
  const fileInput = document.getElementById("fileInput");

  let activeTool = "pen";
  let activeColor = SWATCHES[0];
  let drawing = false;
  let startX = 0;
  let startY = 0;
  let snapshot = null;
  let history = [];

  function setStatus(text, kind) {
    statusMsg.textContent = String(text || "");
    statusMsg.classList.remove("ok", "err");
    if (kind === "ok") statusMsg.classList.add("ok");
    if (kind === "err") statusMsg.classList.add("err");
  }

  function updateDims() {
    dimLabel.textContent = canvas.width + " × " + canvas.height;
  }

  function pushHistory() {
    try {
      const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
      history.push(img);
      if (history.length > MAX_HISTORY) history.shift();
    } catch (_) {}
  }

  function fillObsidianBase() {
    ctx.save();
    ctx.fillStyle = "#0b101b";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.restore();
  }

  function loadImageDataUrl(dataUrl) {
    const img = new Image();
    img.onload = () => {
      const maxW = 3840;
      const maxH = 2160;
      const scale = Math.min(1, maxW / img.width, maxH / img.height);
      canvas.width = Math.max(1, Math.round(img.width * scale));
      canvas.height = Math.max(1, Math.round(img.height * scale));
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      history = [];
      pushHistory();
      updateDims();
      setStatus("Loaded capture (" + canvas.width + "×" + canvas.height + ")", "ok");
    };
    img.onerror = () => setStatus("Failed to decode image.", "err");
    img.src = dataUrl;
  }

  function canvasPoint(e) {
    const r = canvas.getBoundingClientRect();
    const sx = canvas.width / Math.max(1, r.width);
    const sy = canvas.height / Math.max(1, r.height);
    return { x: (e.clientX - r.left) * sx, y: (e.clientY - r.top) * sy };
  }

  function drawArrow(x1, y1, x2, y2, width, color) {
    const headLen = Math.max(12, width * 3.8);
    const angle = Math.atan2(y2 - y1, x2 - x1);
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(x2, y2);
    ctx.lineTo(x2 - headLen * Math.cos(angle - Math.PI / 6), y2 - headLen * Math.sin(angle - Math.PI / 6));
    ctx.lineTo(x2 - headLen * Math.cos(angle + Math.PI / 6), y2 - headLen * Math.sin(angle + Math.PI / 6));
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  function applyPixelateRedact(x1, y1, x2, y2) {
    const rx = Math.max(0, Math.floor(Math.min(x1, x2)));
    const ry = Math.max(0, Math.floor(Math.min(y1, y2)));
    const rw = Math.min(canvas.width - rx, Math.ceil(Math.abs(x2 - x1)));
    const rh = Math.min(canvas.height - ry, Math.ceil(Math.abs(y2 - y1)));
    if (rw < 4 || rh < 4) return;

    const block = Math.max(10, Math.min(28, Number(sizeRange.value) * 2));
    const img = ctx.getImageData(rx, ry, rw, rh);
    const d = img.data;
    for (let by = 0; by < rh; by += block) {
      for (let bx = 0; bx < rw; bx += block) {
        let r = 0, g = 0, b = 0, count = 0;
        const maxY = Math.min(rh, by + block);
        const maxX = Math.min(rw, bx + block);
        for (let py = by; py < maxY; py++) {
          for (let px = bx; px < maxX; px++) {
            const idx = (py * rw + px) * 4;
            r += d[idx]; g += d[idx + 1]; b += d[idx + 2];
            count++;
          }
        }
        const ar = Math.round(r / Math.max(1, count));
        const ag = Math.round(g / Math.max(1, count));
        const ab = Math.round(b / Math.max(1, count));
        for (let py = by; py < maxY; py++) {
          for (let px = bx; px < maxX; px++) {
            const idx = (py * rw + px) * 4;
            d[idx] = ar; d[idx + 1] = ag; d[idx + 2] = ab; d[idx + 3] = 255;
          }
        }
      }
    }
    ctx.putImageData(img, rx, ry);
  }

  function selectTool(tool) {
    activeTool = tool;
    toolGroup.querySelectorAll("button[data-tool]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-tool") === tool);
    });
  }

  // Build color swatches using safe DOM nodes
  SWATCHES.forEach((hex, idx) => {
    const sw = document.createElement("button");
    sw.type = "button";
    sw.className = "swatch" + (idx === 0 ? " active" : "");
    sw.style.backgroundColor = hex;
    sw.title = hex;
    sw.setAttribute("aria-label", "Color " + hex);
    sw.addEventListener("click", () => {
      activeColor = hex;
      colorGroup.querySelectorAll(".swatch").forEach((el) => el.classList.remove("active"));
      sw.classList.add("active");
    });
    colorGroup.appendChild(sw);
  });

  toolGroup.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-tool]");
    if (btn) selectTool(btn.getAttribute("data-tool"));
  });

  canvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    canvas.setPointerCapture(e.pointerId);
    const pt = canvasPoint(e);
    startX = pt.x;
    startY = pt.y;
    drawing = true;
    pushHistory();
    snapshot = ctx.getImageData(0, 0, canvas.width, canvas.height);

    if (activeTool === "pen" || activeTool === "highlighter") {
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(pt.x, pt.y);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = activeColor;
      ctx.globalAlpha = activeTool === "highlighter" ? 0.34 : 1.0;
      ctx.lineWidth = activeTool === "highlighter" ? Number(sizeRange.value) * 3.5 : Number(sizeRange.value);
    }
  });

  canvas.addEventListener("pointermove", (e) => {
    if (!drawing) return;
    const pt = canvasPoint(e);
    const width = Number(sizeRange.value);

    if (activeTool === "pen" || activeTool === "highlighter") {
      ctx.lineTo(pt.x, pt.y);
      ctx.stroke();
    } else if (snapshot) {
      ctx.putImageData(snapshot, 0, 0);
      if (activeTool === "arrow") {
        drawArrow(startX, startY, pt.x, pt.y, width, activeColor);
      } else if (activeTool === "rect") {
        ctx.save();
        ctx.strokeStyle = activeColor;
        ctx.lineWidth = width;
        ctx.strokeRect(startX, startY, pt.x - startX, pt.y - startY);
        ctx.restore();
      } else if (activeTool === "redact") {
        applyPixelateRedact(startX, startY, pt.x, pt.y);
        ctx.save();
        ctx.strokeStyle = "rgba(56, 189, 248, 0.7)";
        ctx.setLineDash([5, 4]);
        ctx.lineWidth = 1.5;
        ctx.strokeRect(startX, startY, pt.x - startX, pt.y - startY);
        ctx.restore();
      }
    }
  });

  function finishStroke(e) {
    if (!drawing) return;
    drawing = false;
    const pt = e ? canvasPoint(e) : { x: startX, y: startY };
    if (activeTool === "pen" || activeTool === "highlighter") {
      ctx.restore();
    } else if (activeTool === "redact" && snapshot) {
      ctx.putImageData(snapshot, 0, 0);
      applyPixelateRedact(startX, startY, pt.x, pt.y);
    }
    snapshot = null;
  }

  canvas.addEventListener("pointerup", finishStroke);
  canvas.addEventListener("pointercancel", finishStroke);

  document.getElementById("undoBtn").addEventListener("click", () => {
    if (history.length > 0) {
      const prev = history.pop();
      ctx.putImageData(prev, 0, 0);
      setStatus("Undid last stroke.", "ok");
    } else {
      setStatus("Nothing to undo.");
    }
  });

  document.getElementById("clearBtn").addEventListener("click", () => {
    pushHistory();
    fillObsidianBase();
    setStatus("Canvas cleared.", "ok");
  });

  document.getElementById("openBtn").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    const f = fileInput.files && fileInput.files[0];
    if (!f) return;
    const reader = new FileReader();
    reader.onload = () => loadImageDataUrl(String(reader.result || ""));
    reader.readAsDataURL(f);
  });

  async function copyPng() {
    try {
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
      if (!blob) throw new Error("PNG export failed");
      if (navigator.clipboard && window.ClipboardItem) {
        await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
        setStatus("Copied PNG to clipboard (" + blob.size + " bytes).", "ok");
      } else {
        setStatus("Clipboard API unavailable in this WebView context.", "err");
      }
    } catch (err) {
      setStatus("Clipboard copy failed: " + String(err && err.message || err), "err");
    }
  }

  async function savePng() {
    setStatus("Saving PNG...");
    try {
      const dataUrl = canvas.toDataURL("image/png");
      const resp = await fetch("/api/capture/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ image: dataUrl }),
      });
      const res = await resp.json();
      if (resp.ok && res && res.ok) {
        setStatus("Saved " + String(res.path || res.filename || "capture.png"), "ok");
      } else {
        setStatus("Save failed: " + String((res && res.error) || ("HTTP " + resp.status)), "err");
      }
    } catch (err) {
      setStatus("Save failed: " + String(err && err.message || err), "err");
    }
  }

  document.getElementById("copyBtn").addEventListener("click", copyPng);
  document.getElementById("saveBtn").addEventListener("click", savePng);

  window.addEventListener("paste", (e) => {
    const items = e.clipboardData && e.clipboardData.items;
    if (!items) return;
    for (const item of items) {
      if (item.type && item.type.startsWith("image/")) {
        const blob = item.getAsFile();
        if (blob) {
          const reader = new FileReader();
          reader.onload = () => loadImageDataUrl(String(reader.result || ""));
          reader.readAsDataURL(blob);
          break;
        }
      }
    }
  });

  document.getElementById("workspace").addEventListener("dragover", (e) => e.preventDefault());
  document.getElementById("workspace").addEventListener("drop", (e) => {
    e.preventDefault();
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (!f) return;
    const reader = new FileReader();
    reader.onload = () => loadImageDataUrl(String(reader.result || ""));
    reader.readAsDataURL(f);
  });

  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.key.toLowerCase() === "z") {
      e.preventDefault();
      document.getElementById("undoBtn").click();
    } else if (e.ctrlKey && e.key.toLowerCase() === "s") {
      e.preventDefault();
      savePng();
    } else if (e.ctrlKey && e.key.toLowerCase() === "c") {
      e.preventDefault();
      copyPng();
    } else if (!e.ctrlKey && !e.altKey) {
      const map = { "1": "pen", "2": "arrow", "3": "rect", "4": "highlighter", "5": "redact" };
      if (map[e.key]) selectTool(map[e.key]);
    }
  });

  window.__aitherDispatch = (ch, payload) => {
    if (ch === "capture:image" && payload && typeof payload.dataUrl === "string") {
      loadImageDataUrl(payload.dataUrl);
    }
  };

  fillObsidianBase();
  updateDims();
})();
</script>
</body>
</html>"##;

pub const AITHER_FAIRY_ORB_HTML: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Aither Fairy</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden;
    background: transparent !important;
    border: none !important; outline: none !important; box-shadow: none !important;
    user-select: none;
    font-family: Inter, "Segoe UI", system-ui, sans-serif;
  }
  body.rest #orb, body.rest #orb .halo, body.rest #orb .wing, body.rest #orb .spark {
    animation-play-state: paused;
  }
  #stage {
    position: relative; width: 100%; height: 100%; cursor: grab;
  }
  #stage:active { cursor: grabbing; }
  #orbBtn {
    position: absolute; inset: 0; width: 100%; height: 100%;
    border: none; background: transparent; padding: 0; margin: 0;
    cursor: inherit; outline: none; z-index: 1;
  }
  #orb {
    position: absolute; left: 50%; top: 52%; width: 58px; height: 58px;
    margin: -29px 0 0 -29px; border-radius: 50%; pointer-events: none; background: transparent;
    will-change: transform; transform: translateZ(0);
    animation: bob 3.2s ease-in-out infinite; z-index: 2;
  }
  #orb .halo {
    position: absolute; inset: -4px; border-radius: 50%; pointer-events: none;
    will-change: transform, opacity;
    background: radial-gradient(circle,
      rgba(255,255,255,0.74) 0%,
      rgba(255,224,150,0.44) 18%,
      rgba(255,200,87,0.22) 36%,
      rgba(56,189,248,0.08) 50%,
      rgba(255,255,255,0) 64%);
    animation: pulse 2.6s ease-in-out infinite;
  }
  #orb .core {
    position: absolute; left: 50%; top: 50%; width: 16px; height: 16px; margin: -8px 0 0 -8px;
    border-radius: 50%; pointer-events: none;
    background: radial-gradient(circle at 45% 40%, #fff 0%, #fff6dc 46%, rgba(255,236,186,0.92) 72%, rgba(255,255,255,0) 100%);
    box-shadow: 0 0 6px 2px rgba(255,255,255,0.96), 0 0 11px 4px rgba(255,200,87,0.64);
    filter: drop-shadow(0 0 1px rgba(8,12,20,0.55));
    transition: transform 140ms ease;
  }
  #orb:hover .core { transform: scale(1.18); }
  #orb:hover .halo { transform: scale(1.06); opacity: 1; }
  #orb .wing {
    position: absolute; left: 50%; top: 50%; border-radius: 82% 18% 82% 18%; pointer-events: none;
    will-change: transform;
    background: radial-gradient(ellipse at 25% 50%, rgba(255,255,255,0.90), rgba(186,232,255,0.42) 68%, rgba(255,255,255,0.08));
    border: 1px solid rgba(255,255,255,0.82); transform-origin: 0 50%;
    animation: flap 0.42s ease-in-out infinite alternate;
  }
  #orb .wing.up { width: 18px; height: 9.5px; margin-top: -10.5px; }
  #orb .wing.lo { width: 13px; height: 6.5px; margin-top: 1px; animation-delay: 0.05s; }
  #orb .wing.r.up { transform: rotate(-26deg); }
  #orb .wing.r.lo { transform: rotate(24deg); }
  #orb .wing.l { transform-origin: 100% 50%; border-radius: 18% 82% 18% 82%; }
  #orb .wing.l.up { margin-left: -18px; transform: rotate(26deg); }
  #orb .wing.l.lo { margin-left: -13px; transform: rotate(-24deg); }
  #orb .spark {
    position: absolute; width: 3px; height: 3px; border-radius: 50%; background: #fff; pointer-events: none;
    box-shadow: 0 0 4px 1px rgba(255,255,255,0.9); opacity: 0; animation: twinkle 2.8s ease-in-out infinite;
  }
  #orb .spark.a { left: 8px; top: 12px; }
  #orb .spark.b { right: 6px; top: 30px; animation-delay: 1.1s; }
  #orb .spark.c { left: 22px; bottom: 4px; animation-delay: 1.9s; }
  #orb.busy .halo { animation-duration: 0.9s; }
  #orb.busy .wing { animation-duration: 0.22s; }
  @keyframes bob { 0%, 100% { transform: translateY(-2px); } 50% { transform: translateY(3px); } }
  @keyframes pulse { 0%, 100% { opacity: 0.84; transform: scale(0.96); } 50% { opacity: 1; transform: scale(1.06); } }
  @keyframes flap { from { scale: 1 1; } to { scale: 0.9 0.34; } }
  @keyframes twinkle { 0%, 70%, 100% { opacity: 0; transform: scale(0.4); } 80% { opacity: 1; transform: scale(1); } }

  #badge {
    position: absolute; top: 4px; right: 4px; z-index: 5; min-width: 34px; height: 19px; padding: 0 6px;
    border-radius: 999px; border: none; cursor: pointer; display: none;
    background: #8fb8ff; color: #06101f;
    font: 700 11px/19px Inter, system-ui, sans-serif; text-align: center;
    box-shadow: 0 0 0 1px rgba(255,255,255,0.65), 0 2px 8px rgba(0,0,0,0.55);
    transition: transform 120ms ease, filter 120ms ease, box-shadow 120ms ease;
  }
  #badge.on { display: block; }
  #badge .badge-chev { font-weight: 800; opacity: 0.88; }
  #badge .badge-wait {
    position: absolute; left: 0; right: 0; top: 100%; margin-top: 2px;
    font: 700 7px/1 Inter, system-ui, sans-serif; letter-spacing: 0.04em;
    text-transform: uppercase; color: #fff; text-align: center;
    text-shadow: 0 1px 2px rgba(0,0,0,0.9); pointer-events: none;
  }
  #badge:hover {
    filter: brightness(1.16); transform: translateY(-1px) scale(1.06);
    box-shadow: 0 0 0 2px #fff, 0 3px 10px rgba(0,0,0,0.6);
  }
</style>
</head>
<body>
<div id="stage">
  <button id="orbBtn" type="button" title="Aither Fairy - click: ask | drag: move | right-click: radial" aria-label="Aither Fairy"></button>
  <div id="orb" aria-hidden="true">
    <i class="halo"></i>
    <i class="wing l up"></i><i class="wing r up"></i>
    <i class="wing l lo"></i><i class="wing r lo"></i>
    <i class="core"></i>
    <i class="spark a"></i><i class="spark b"></i><i class="spark c"></i>
  </div>
  <button id="badge" type="button" title="0 waiting"><span id="badgeNum"></span><span class="badge-chev"> &gt;</span><span class="badge-wait"> waiting</span></button>
</div>
<script>
(() => {
  const BASE = window.location.origin;
  const stage = document.getElementById("stage");
  const orbBtn = document.getElementById("orbBtn");
  const orb = document.getElementById("orb");
  const badge = document.getElementById("badge");
  const badgeNum = document.getElementById("badgeNum");
  let downPos = null;
  let dragged = false;
  let dragAt = 0;
  let restTimer = null;
  let busyTimer = null;

  function wake() {
    document.body.classList.remove("rest");
    if (restTimer) clearTimeout(restTimer);
    restTimer = setTimeout(() => {
      if (!orb.classList.contains("busy")) document.body.classList.add("rest");
    }, 20000);
  }

  function post(type, payload) {
    try {
      if (window.ipc && typeof window.ipc.postMessage === "function") {
        window.ipc.postMessage(JSON.stringify({ type, role: "fairy", ...(payload || {}) }));
      }
    } catch (_) {}
  }

  let currentWaitingCount = 0;
  function setWaiting(n) {
    const count = Math.max(0, Number(n) || 0);
    currentWaitingCount = count;
    badgeNum.textContent = count > 0 ? String(count) : "";
    badge.classList.toggle("on", count > 0);
    badge.dataset.waiting = String(count);
    const label = count + " waiting";
    badge.title = count > 0 ? (label + " - click to review waiting decision") : "0 waiting";
    badge.setAttribute("aria-label", label);
  }

  async function refresh() {
    try {
      const r = await fetch(BASE + "/api/inbox", { cache: "no-store" });
      if (r.ok) {
        const data = await r.json();
        const count = Array.isArray(data)
          ? data.length
          : (typeof data?.count === "number" ? data.count : (Array.isArray(data?.decisions) ? data.decisions.length : 0));
        setWaiting(count);
        return;
      }
    } catch (_) {}
    try {
      const r = await fetch(BASE + "/decisions", { cache: "no-store" });
      if (r.ok) {
        const data = await r.json();
        const count = typeof data?.count === "number"
          ? data.count
          : (Array.isArray(data?.decisions) ? data.decisions.length : 0);
        setWaiting(count);
      }
    } catch (_) {}
  }

  stage.addEventListener("mousedown", (e) => {
    wake();
    if (e.button !== 0) return;
    if (e.target && e.target.closest && e.target.closest("#badge")) return;
    downPos = { x: e.screenX, y: e.screenY };
    dragged = false;
  }, true);

  window.addEventListener("mousemove", (e) => {
    wake();
    if (!downPos || dragged) return;
    const dx = Math.abs(e.screenX - downPos.x);
    const dy = Math.abs(e.screenY - downPos.y);
    if (dx > 4 || dy > 4) {
      dragged = true;
      dragAt = Date.now();
      downPos = null;
      post("fairy:drag-start", {});
    }
  }, true);

  window.addEventListener("mouseup", (e) => {
    if (e.button !== 0) return;
    downPos = null;
  }, true);

  orbBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    wake();
    const recentlyDragged = dragged || (Date.now() - dragAt < 450);
    dragged = false;
    if (!recentlyDragged) {
      if (currentWaitingCount > 0) {
        post("shell:run", { cmd: "bubble.toggle" });
      } else {
        post("shell:run", { cmd: "bubble.toggle" });
        post("shell:run", { cmd: "chat.open" });
      }
    }
  });

  orbBtn.addEventListener("dblclick", (e) => {
    e.stopPropagation();
    wake();
    post("radial:open", { page: 1 });
  });

  window.addEventListener("blur", () => { downPos = null; dragged = false; });

  badge.addEventListener("mousedown", (e) => { e.stopPropagation(); }, true);
  badge.addEventListener("click", (e) => {
    e.stopPropagation();
    wake();
    post("shell:run", { cmd: "bubble.open" });
    post("shell:run", { cmd: "inbox.open" });
  });

  // Right-click ALWAYS opens the single unified Alt+Space Radial on Page 1
  window.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    wake();
    post("radial:open", { page: 1 });
  });

  let fairyAudioCtx = null;
  let fairyAudioSrc = null;
  let fairyAudioEl = null;
  let lastPlayedSpeechKey = "";

  function playVoiceAudio(p) {
    if (!p || p.nativeAudioPlayed === true) return;
    const b64 = typeof p.audioBase64 === "string" ? p.audioBase64.trim() : "";
    const audioUrl = typeof p.audioUrl === "string" ? p.audioUrl.trim() : "";
    if (!b64 && !audioUrl) return;
    const key = p.speechId ? ("sid:" + String(p.speechId)) : (b64 ? ("b64:" + b64.slice(0, 48)) : ("url:" + audioUrl));
    if (key && key === lastPlayedSpeechKey) return;
    lastPlayedSpeechKey = key;
    try {
      if (fairyAudioSrc) { try { fairyAudioSrc.stop(); } catch (_) {} fairyAudioSrc = null; }
      if (fairyAudioEl) { try { fairyAudioEl.pause(); } catch (_) {} fairyAudioEl = null; }
      const AC = window.AudioContext || window.webkitAudioContext;
      const playViaElement = (srcUrl) => {
        try {
          const el = new Audio(srcUrl);
          fairyAudioEl = el;
          orb.classList.add("busy");
          el.onended = () => { if (fairyAudioEl === el) fairyAudioEl = null; orb.classList.remove("busy"); };
          el.onerror = () => { if (fairyAudioEl === el) fairyAudioEl = null; orb.classList.remove("busy"); };
          el.play().catch(() => { orb.classList.remove("busy"); });
        } catch (_) {}
      };
      if (!AC) {
        playViaElement(b64 ? ("data:audio/wav;base64," + b64) : (audioUrl.startsWith("/") ? (BASE + audioUrl) : audioUrl));
        return;
      }
      if (!fairyAudioCtx) fairyAudioCtx = new AC();
      if (fairyAudioCtx.state === "suspended") fairyAudioCtx.resume().catch(() => {});
      const decodeAndPlay = (buf) => {
        fairyAudioCtx.decodeAudioData(buf).then((decoded) => {
          const src = fairyAudioCtx.createBufferSource();
          src.buffer = decoded;
          src.connect(fairyAudioCtx.destination);
          fairyAudioSrc = src;
          orb.classList.add("busy");
          src.onended = () => {
            if (fairyAudioSrc === src) fairyAudioSrc = null;
            orb.classList.remove("busy");
          };
          src.start(0);
        }).catch(() => {
          playViaElement(b64 ? ("data:audio/wav;base64," + b64) : (audioUrl.startsWith("/") ? (BASE + audioUrl) : audioUrl));
        });
      };
      if (b64) {
        const raw = atob(b64);
        const bytes = new Uint8Array(raw.length);
        for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
        decodeAndPlay(bytes.buffer);
      } else if (audioUrl) {
        const fullUrl = audioUrl.startsWith("/") ? (BASE + audioUrl) : audioUrl;
        fetch(fullUrl, { cache: "no-store" }).then((r) => r.arrayBuffer()).then(decodeAndPlay).catch(() => {});
      }
    } catch (_) {}
  }

  function handleVoiceEvent(d) {
    if (!d) return;
    wake();
    if (busyTimer) clearTimeout(busyTimer);
    if (d.speaking === false) {
      orb.classList.remove("busy");
    } else if (d.speaking || Number(d.level || d.amplitude || 0) > 0.05 || d.audioBase64 || d.audioUrl) {
      orb.classList.add("busy");
      playVoiceAudio(d);
      busyTimer = setTimeout(() => orb.classList.remove("busy"), d.nativeAudioPlayed ? 18000 : 12000);
    }
  }

  try {
    const es = new EventSource(BASE + "/events");
    es.addEventListener("decision", (ev) => {
      wake();
      try {
        const d = JSON.parse(ev.data || "{}");
        if (typeof d.waiting === "number") setWaiting(d.waiting);
        else if (typeof d.count === "number") setWaiting(d.count);
        else refresh();
      } catch (_) {
        refresh();
      }
    });
    es.addEventListener("voice", (ev) => {
      try {
        handleVoiceEvent(JSON.parse(ev.data || "{}"));
      } catch (_) {}
    });
  } catch (_) {}

  window.__aitherDispatch = (ch, payload) => {
    if (ch === "avatar:badge" && payload && typeof payload.waiting === "number") {
      setWaiting(payload.waiting);
    } else if ((ch === "avatar:voice" || ch === "voice") && payload) {
      handleVoiceEvent(payload);
    }
  };

  wake();
  refresh();
  setInterval(refresh, 3000);
})();
</script>
</body>
</html>"##;

// ---------------------------------------------------------------------------
// 6. Comprehensive Unit Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{BufRead, BufReader, Write};
    use std::net::TcpListener;

    fn make_temp_dir(label: &str) -> PathBuf {
        let ts = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let dir = std::env::temp_dir().join(format!(
            "awdesk-avatar-stage-test-{label}-{}-{ts}",
            std::process::id()
        ));
        fs::create_dir_all(&dir).expect("create temp test dir");
        dir
    }

    fn minimal_valid_png_bytes() -> Vec<u8> {
        // Valid 1x1 transparent PNG (67 bytes)
        vec![
            0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48,
            0x44, 0x52, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x08, 0x06, 0x00, 0x00,
            0x00, 0x1F, 0x15, 0xC4, 0x89, 0x00, 0x00, 0x00, 0x0A, 0x49, 0x44, 0x41, 0x54, 0x78,
            0x9C, 0x63, 0x00, 0x01, 0x00, 0x00, 0x05, 0x00, 0x01, 0x0D, 0x0A, 0x2D, 0xB4, 0x00,
            0x00, 0x00, 0x00, 0x49, 0x45, 0x4E, 0x44, 0xAE, 0x42, 0x60, 0x82,
        ]
    }

    #[test]
    fn discovery_scans_depth_0_and_1_and_filters_extensions() {
        let root = make_temp_dir("discovery");
        let depth1 = root.join("spirit");
        let depth2 = depth1.join("too-deep");
        fs::create_dir_all(&depth2).unwrap();

        fs::write(root.join("aither-v2.vrm"), b"glTF").unwrap();
        fs::write(root.join("ignored.png"), b"png").unwrap();
        fs::write(root.join("notes.txt"), b"txt").unwrap();
        fs::write(depth1.join("FairyOrb.GLB"), b"glTF").unwrap();
        fs::write(depth1.join("motion.vrma"), b"vrma").unwrap();
        fs::write(depth2.join("hidden.vrm"), b"glTF").unwrap();

        let assets = list_avatars_in_roots(&[root.clone()]);
        assert_eq!(assets.len(), 2, "should find exactly depth 0 .vrm and depth 1 .glb");

        let aither = assets.iter().find(|a| a.name == "aither-v2.vrm").unwrap();
        assert_eq!(aither.id, "aither-v2");
        assert_eq!(aither.kind, "vrm");

        let fairy = assets.iter().find(|a| a.name == "FairyOrb.GLB").unwrap();
        assert_eq!(fairy.id, "spirit-fairyorb");
        assert_eq!(fairy.kind, "glb");

        // Depth 2 must never be returned
        assert!(!assets.iter().any(|a| a.name == "hidden.vrm"));

        // Safe allowlist lookup succeeds by id and by exact filename
        assert!(resolve_avatar_file_in("aither-v2", &assets).is_some());
        assert!(resolve_avatar_file_in("FairyOrb.GLB", &assets).is_some());
        assert!(resolve_avatar_file_in("nonexistent", &assets).is_none());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn resolve_avatar_file_rejects_path_traversal() {
        let root = make_temp_dir("traversal");
        fs::write(root.join("safe.vrm"), b"glTF").unwrap();
        let assets = list_avatars_in_roots(&[root.clone()]);

        let attacks = [
            "../etc/passwd",
            "..\\..\\Windows\\System32\\cmd.exe",
            "/etc/passwd",
            r"C:\Windows\win.ini",
            "safe.vrm/../etc/passwd",
            "./safe.vrm",
            "sub/safe.vrm",
            "safe.vrm\0.png",
            "..",
            ".",
            "",
            "   ",
        ];
        for attack in attacks {
            assert!(
                resolve_avatar_file(attack).is_none(),
                "resolve_avatar_file must reject traversal input: {attack:?}"
            );
            assert!(
                resolve_avatar_file_in(attack, &assets).is_none(),
                "resolve_avatar_file_in must reject traversal input: {attack:?}"
            );
        }

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn pure_rust_base64_decode_and_size_cap() {
        assert_eq!(decode_base64_strict("", 16).unwrap(), b"");
        assert_eq!(decode_base64_strict("Zg==", 16).unwrap(), b"f");
        assert_eq!(decode_base64_strict("Zm8=", 16).unwrap(), b"fo");
        assert_eq!(decode_base64_strict("Zm9v", 16).unwrap(), b"foo");
        assert_eq!(decode_base64_strict("Zm9vYg==", 16).unwrap(), b"foob");
        assert_eq!(decode_base64_strict("Zm9vYmE=", 16).unwrap(), b"fooba");
        assert_eq!(decode_base64_strict("Zm9vYmFy", 16).unwrap(), b"foobar");
        assert_eq!(decode_base64_strict("Zm9v\r\nYmFy", 16).unwrap(), b"foobar");

        // Invalid base64 rejected
        assert!(decode_base64_strict("abc", 16).is_err());
        assert!(decode_base64_strict("@@@@", 16).is_err());
        assert!(decode_base64_strict("Zg=a", 16).is_err());
        assert!(decode_base64_strict("Zg==Zm9v", 16).is_err());

        // Size cap strictly enforced
        let err = decode_base64_strict("Zm9vYmFy", 4).unwrap_err();
        assert!(err.contains("exceeds"), "expected size cap error, got: {err}");

        // Over 16 MiB rejected cleanly without huge decode
        let oversized_len = ((MAX_CAPTURE_PNG_BYTES + 3) / 3) * 4 + 4;
        let oversized = "A".repeat(oversized_len);
        assert!(decode_base64_strict(&oversized, MAX_CAPTURE_PNG_BYTES).is_err());
    }

    #[test]
    fn save_capture_png_decodes_strips_prefix_and_writes_disk() {
        let dir = make_temp_dir("capture");
        let png = minimal_valid_png_bytes();
        let data_url = format!("data:image/png;base64,{}", encode_base64(&png));

        let res = save_capture_png_to_dir(&data_url, &dir);
        assert_eq!(res["ok"], json!(true), "save failed: {res}");
        assert_eq!(res["bytes"], json!(png.len()));

        let saved_path = PathBuf::from(res["path"].as_str().unwrap());
        assert!(saved_path.is_file());
        assert!(saved_path
            .file_name()
            .unwrap()
            .to_str()
            .unwrap()
            .starts_with("snip-"));
        assert_eq!(fs::read(&saved_path).unwrap(), png);

        // Non-PNG bytes must be rejected
        let bad = save_capture_png_to_dir("data:image/png;base64,Zm9vYmFy", &dir);
        assert_eq!(bad["ok"], json!(false));

        // Empty payload rejected
        let empty = save_capture_png_to_dir("data:image/png;base64,", &dir);
        assert_eq!(empty["ok"], json!(false));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn voice_bridge_reports_honest_offline_and_supports_live_mock() {
        // Reserve an ephemeral port and immediately drop it so nothing is listening.
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let closed_port = listener.local_addr().unwrap().port();
        drop(listener);
        let dead_url = format!("http://127.0.0.1:{closed_port}");

        let st = voice_status_for(&dead_url);
        assert_eq!(st["ok"], json!(false));
        assert_eq!(st["offline"], json!(true));
        assert_eq!(st["endpoint"], json!(dead_url));

        let sp = speak_aither_at(&dead_url, "Hello Aither", None);
        assert_eq!(sp["ok"], json!(false));
        assert_eq!(sp["offline"], json!(true));
        assert_eq!(sp["voice"], json!(DEFAULT_VOICE));
        assert_eq!(sp["endpoint"], json!(dead_url));

        // Empty text rejected honestly without claiming offline
        let empty = speak_aither_at(&dead_url, "   ", None);
        assert_eq!(empty["ok"], json!(false));
        assert_eq!(empty["offline"], json!(false));

        // Tiny local mock server proving live health + synthesize paths
        let mock = TcpListener::bind("127.0.0.1:0").unwrap();
        let mock_port = mock.local_addr().unwrap().port();
        let mock_url = format!("http://127.0.0.1:{mock_port}");

        let server_thread = std::thread::spawn(move || {
            // Serve 3 connections: tcp_reachable (status), GET /health, tcp_reachable (speak), POST /voice/synthesize
            for _ in 0..4 {
                if let Ok((mut stream, _)) = mock.accept() {
                    let _ = stream.set_read_timeout(Some(Duration::from_millis(250)));
                    let mut reader = BufReader::new(stream.try_clone().unwrap());
                    let mut req_line = String::new();
                    if reader.read_line(&mut req_line).unwrap_or(0) == 0 {
                        continue;
                    }
                    let body = if req_line.contains("/health") {
                        r#"{"status":"ready","engine":"chatterbox"}"#
                    } else {
                        r#"{"ok":true,"voice":"chatterbox:aither","audio_url":"/audio/test.wav"}"#
                    };
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                        body.len(),
                        body
                    );
                    let _ = stream.write_all(resp.as_bytes());
                }
            }
        });

        let live_status = voice_status_for(&mock_url);
        assert_eq!(live_status["ok"], json!(true));
        assert_eq!(live_status["offline"], json!(false));

        let live_speak = speak_aither_at(&mock_url, "Aither online.", Some("chatterbox:aither"));
        assert_eq!(live_speak["ok"], json!(true));
        assert_eq!(live_speak["offline"], json!(false));
        assert_eq!(live_speak["voice"], json!("chatterbox:aither"));

        let _ = server_thread.join();
    }

    #[test]
    fn plane1_audio_speech_json_and_phonetics_are_extracted() {
        assert_eq!(normalize_chatterbox_voice(Some("claude-code")), "chatterbox:aither");
        assert_eq!(normalize_chatterbox_voice(Some("chatterbox:claude-code")), "chatterbox:aither");
        assert_eq!(normalize_chatterbox_voice(Some("atlas")), "chatterbox:atlas");
        assert_eq!(normalize_chatterbox_voice(Some("demiurge")), "chatterbox:demi");
        assert_eq!(normalize_chatterbox_voice(None), "chatterbox:aither");
        assert_eq!(
            apply_tts_phonetics("Aitherium a30.sh opencopilot.dev"),
            "Eigh-therium A thirty dot S H Open Copilot dot dev"
        );
        let mock = TcpListener::bind("127.0.0.1:0").unwrap();
        let mock_port = mock.local_addr().unwrap().port();
        let mock_url = format!("http://127.0.0.1:{mock_port}");
        let sample_wav = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\xc0\x5d\x00\x00\x80\xbb\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00";
        let b64 = encode_base64(sample_wav);
        let b64_srv = b64.clone();
        let srv = std::thread::spawn(move || {
            for _ in 0..2 {
                if let Ok((mut stream, _)) = mock.accept() {
                    let _ = stream.set_read_timeout(Some(Duration::from_millis(250)));
                    let mut reader = BufReader::new(stream.try_clone().unwrap());
                    let mut req_line = String::new();
                    if reader.read_line(&mut req_line).unwrap_or(0) == 0 {
                        continue;
                    }
                    let body = format!(r#"{{"ok":true,"audio_base64":"{b64_srv}","voice":"aither"}}"#);
                    let resp = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                        body.len(),
                        body
                    );
                    let _ = stream.write_all(resp.as_bytes());
                }
            }
        });
        let res = speak_aither_at(&mock_url, "Aitherium online", None);
        assert_eq!(res["ok"], json!(true));
        assert_eq!(res["audioBase64"], json!(b64));
        assert_eq!(res["bytes"], json!(sample_wav.len()));
        assert_eq!(res["contentType"], json!("audio/wav"));
        assert!(AITHER_FAIRY_ORB_HTML.contains("playVoiceAudio"));
        let _ = srv.join();
    }

    #[test]
    fn html_surfaces_meet_parity_and_security_invariants() {
        // Avatar Stage v2 sanity
        for required in [
            "radial:open",
            "page: 1",
            "inbox.open",
            "fairy.toggle",
            "avatar:voice",
            "avatar:badge",
            "/api/avatar/list",
            "display.mode.",
            "\"avatar\"",
            "\"fairy\"",
            "\"both\"",
            "\"swarm\"",
            "shell:toggle-left-overlay",
        ] {
            assert!(
                AITHER_AVATAR_STAGE_V2_HTML.contains(required),
                "AITHER_AVATAR_STAGE_V2_HTML missing required token: {required}"
            );
        }

        // Capture Studio sanity
        for required in [
            "/api/capture/save",
            "data-tool=\"pen\"",
            "data-tool=\"arrow\"",
            "data-tool=\"rect\"",
            "data-tool=\"highlighter\"",
            "data-tool=\"redact\"",
            "undoBtn",
            "clearBtn",
            "copyBtn",
            "saveBtn",
            "toDataURL(\"image/png\")",
        ] {
            assert!(
                AITHER_CAPTURE_STUDIO_HTML.contains(required),
                "AITHER_CAPTURE_STUDIO_HTML missing required token: {required}"
            );
        }

        // Security gate: zero unescaped innerHTML / outerHTML / document.write
        for forbidden in ["innerHTML", "outerHTML", "document.write"] {
            assert!(
                !AITHER_AVATAR_STAGE_V2_HTML.contains(forbidden),
                "AITHER_AVATAR_STAGE_V2_HTML must not use {forbidden}"
            );
            assert!(
                !AITHER_CAPTURE_STUDIO_HTML.contains(forbidden),
                "AITHER_CAPTURE_STUDIO_HTML must not use {forbidden}"
            );
        }
    }

    #[test]
    fn avatar_stage_v2_webgl2_sse_and_vrm_parser_wiring() {
        for required in [
            "id=\"glStage\"",
            "getContext(\"webgl2\"",
            "#version 300 es",
            "new EventSource(\"/events\")",
            "addEventListener(\"voice\"",
            "addEventListener(\"decision\"",
            "addEventListener(\"command\"",
            "/api/avatar/model?id=",
            "parseGlbMetadata",
            "0x46546C67",
            "0x4E4F534A",
            "id=\"modelSelect\"",
            "avatar:dock",
            "quatNlerp",
            "buildMouthRibbon",
        ] {
            assert!(
                AITHER_AVATAR_STAGE_V2_HTML.contains(required),
                "AITHER_AVATAR_STAGE_V2_HTML missing v0.8.0 3D/SSE token: {required}"
            );
        }

        // Strict DOM-only safety (no eval / Function / innerHTML)
        for forbidden in ["innerHTML", "outerHTML", "document.write", "eval(", "new Function"] {
            assert!(
                !AITHER_AVATAR_STAGE_V2_HTML.contains(forbidden),
                "AITHER_AVATAR_STAGE_V2_HTML must not contain {forbidden}"
            );
        }
    }

    #[test]
    fn avatar_stage_state_json_returns_expected_schema() {
        let state = avatar_stage_state_json("FAIRY", true);
        assert_eq!(state["ok"], json!(true));
        assert_eq!(state["mode"], json!("fairy"));
        assert_eq!(state["docked"], json!(true));
        assert!(state["avatars"].is_array(), "avatars must be a JSON array");
        assert!(state["voice"].is_object(), "voice must be a JSON object");
        assert!(state["voice"].get("endpoint").is_some());

        // Unknown mode normalizes safely to "both"
        let fallback = avatar_stage_state_json("invalid-mode", false);
        assert_eq!(fallback["ok"], json!(true));
        assert_eq!(fallback["mode"], json!("both"));
        assert_eq!(fallback["docked"], json!(false));
    }

    #[test]
    fn desk_vrm_asset_resolver_and_fairy_html_invariants() {
        let root = make_temp_dir("desk-vrm");
        let assets = root.join("assets");
        let anims = assets.join("animations");
        fs::create_dir_all(&anims).unwrap();
        fs::write(root.join("index.html"), b"<html></html>").unwrap();
        fs::write(assets.join("model-avreg-aither-v2.vrm"), b"glTF").unwrap();
        fs::write(anims.join("idle.vrma"), b"glTF").unwrap();

        assert!(resolve_desk_vrm_asset("", &root).is_some());
        assert!(resolve_desk_vrm_asset("assets/model-avreg-aither-v2.vrm", &root).is_some());
        assert!(resolve_desk_vrm_asset("assets/animations/idle.vrma", &root).is_some());
        assert!(resolve_desk_vrm_asset("../secret.txt", &root).is_none());
        assert!(resolve_desk_vrm_asset("assets\\idle.vrma", &root).is_none());
        assert_eq!(
            content_type_for_desk_vrm(Path::new("idle.vrma")),
            "model/gltf-binary"
        );
        assert_eq!(
            content_type_for_desk_vrm(Path::new("three.wasm")),
            "application/wasm"
        );
        assert_eq!(list_desk_vrm_animations(&root), vec!["idle.vrma".to_string()]);

        // Fairy orb invariants: white-gold fairy, waiting badge, radial:open page 1, no innerHTML, no hardcoded 0 badge
        for required in [
            "fairy:drag-start",
            "chat.open",
            "inbox.open",
            "radial:open",
            "page: 1",
            "/api/inbox",
            "addEventListener(\"decision\"",
            "addEventListener(\"voice\"",
            "waiting",
            "id=\"orbBtn\"",
            "addEventListener(\"mousedown\"",
        ] {
            assert!(
                AITHER_FAIRY_ORB_HTML.contains(required),
                "AITHER_FAIRY_ORB_HTML missing {required}"
            );
        }
        for forbidden in ["innerHTML", "outerHTML", "document.write", "orb-radial-menu"] {
            assert!(
                !AITHER_FAIRY_ORB_HTML.contains(forbidden),
                "AITHER_FAIRY_ORB_HTML must not contain {forbidden}"
            );
        }

        let _ = fs::remove_dir_all(&root);
    }
}
