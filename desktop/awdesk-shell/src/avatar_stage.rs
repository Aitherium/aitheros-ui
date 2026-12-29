/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Native Zero-Electron Companion Avatar Stage, Chatterbox Voice Bridge,
//! and Capture Markup Studio for `awdesk-shell` v0.7.0.
//!
//! Exports:
//! - Safe local `.vrm` / `.glb` avatar discovery (`list_local_avatars`, `resolve_avatar_file`)
//! - Honest local `AitherVoice` (:8084 / `AITHER_VOICE_URL`) TTS bridge (`voice_status`, `speak_aither`)
//! - Upgraded transparent companion stage HTML (`AITHER_AVATAR_STAGE_V2_HTML`) for `/avatar`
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

pub const DEFAULT_VOICE_URL: &str = "http://127.0.0.1:8084";
pub const DEFAULT_VOICE: &str = "chatterbox:aither";
pub const VOICE_CONNECT_TIMEOUT_MS: u64 = 800;
pub const MAX_CAPTURE_PNG_BYTES: usize = 16 * 1024 * 1024; // 16 MiB hard cap
pub const MAX_VOICE_AUDIO_BYTES: usize = 16 * 1024 * 1024;
const MAX_SPEAK_TEXT_CHARS: usize = 4096;
const PNG_SIGNATURE: [u8; 8] = [0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];

static CAPTURE_SEQ: AtomicU64 = AtomicU64::new(0);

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
    let mut roots = Vec::with_capacity(5);
    roots.push(user_home_dir().join(".aither").join("avatars"));

    #[cfg(windows)]
    {
        roots.push(PathBuf::from(r"C:\AitherOS-Data\avatars"));
        roots.push(PathBuf::from(r"D:\aitheros-ui\apps\desk\public\assets"));
    }

    #[cfg(not(windows))]
    {
        roots.push(PathBuf::from(r"C:\AitherOS-Data\avatars"));
        roots.push(PathBuf::from("/var/mnt/c/AitherOS-Data/avatars"));
        roots.push(PathBuf::from(r"D:\aitheros-ui\apps\desk\public\assets"));
        roots.push(PathBuf::from("/var/mnt/d/aitheros-ui/apps/desk/public/assets"));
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

/// Safe MIME type for serving `.vrm` and `.glb` models.
#[allow(dead_code)]
pub fn content_type_for_avatar(path: &Path) -> &'static str {
    match avatar_kind_for_path(path) {
        Some("vrm") | Some("glb") => "model/gltf-binary",
        _ => "application/octet-stream",
    }
}

// ---------------------------------------------------------------------------
// 2. Voice & Chatterbox TTS Bridge (AitherVoice :8084 / AITHER_VOICE_URL)
// ---------------------------------------------------------------------------

pub fn resolve_voice_base_url() -> String {
    if let Ok(raw) = std::env::var("AITHER_VOICE_URL") {
        let trimmed = raw.trim().trim_end_matches('/');
        if (trimmed.starts_with("http://") || trimmed.starts_with("https://"))
            && parse_host_port(trimmed).is_some()
        {
            return trimmed.to_string();
        }
    }
    DEFAULT_VOICE_URL.to_string()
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

    for path in ["/health", "/status", "/"] {
        let probe_url = format!("{base}{path}");
        match agent.get(&probe_url).set("Accept", "application/json").call() {
            Ok(resp) => {
                let status = resp.status();
                let health = resp.into_json::<Value>().ok();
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

/// Checks local `AitherVoice` (`http://127.0.0.1:8084` / `AITHER_VOICE_URL`) reachability
/// with a short 800ms connect timeout.
pub fn voice_status() -> Value {
    let base = resolve_voice_base_url();
    voice_status_for(&base)
}

/// Synthesizes speech via a specific AitherVoice base URL (default voice `chatterbox:aither`).
/// Never fabricates success: returns honest `{ ok: false, offline: true, endpoint }` when offline.
pub fn speak_aither_at(base_url: &str, text: &str, voice: Option<&str>) -> Value {
    let base = base_url.trim().trim_end_matches('/');
    let chosen_voice = voice
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or(DEFAULT_VOICE);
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

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_millis(VOICE_CONNECT_TIMEOUT_MS))
        .timeout(Duration::from_secs(15))
        .build();

    let payload = json!({
        "text": clean_text,
        "voice": chosen_voice,
        "format": "wav",
    });

    for path in ["/voice/synthesize", "/api/tts", "/speak"] {
        let url = format!("{base}{path}");
        match agent
            .post(&url)
            .set("Accept", "application/json, audio/*")
            .set("Content-Type", "application/json")
            .send_json(payload.clone())
        {
            Ok(resp) => {
                let status = resp.status();
                let ct = resp.content_type().to_ascii_lowercase();
                if ct.contains("json") {
                    match resp.into_json::<Value>() {
                        Ok(body) => {
                            let server_ok =
                                body.get("ok").and_then(|x| x.as_bool()).unwrap_or(true);
                            return json!({
                                "ok": server_ok,
                                "offline": false,
                                "endpoint": url,
                                "voice": chosen_voice,
                                "status": status,
                                "data": body,
                            });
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
                    "contentType": ct,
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

/// Queries local `AitherVoice` (`http://127.0.0.1:8084` / `AITHER_VOICE_URL`, default voice
/// `chatterbox:aither`) or reports honest `{ ok: false, offline: true, endpoint }` if offline.
pub fn speak_aither(text: &str, voice: Option<&str>) -> Value {
    let base = resolve_voice_base_url();
    speak_aither_at(&base, text, voice)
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
// 4. Upgraded Companion Avatar & Fairy Stage HTML (`/avatar`)
// ---------------------------------------------------------------------------

pub const AITHER_AVATAR_STAGE_V2_HTML: &str = r##"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Aither Companion Stage v2</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    width: 100%; height: 100%; overflow: hidden; background: transparent;
    font-family: Inter, "Segoe UI", system-ui, sans-serif; user-select: none;
    display: grid; place-items: center; color: #e2e8f0;
  }
  .stage {
    position: relative; width: 118px; height: 118px;
    display: grid; place-items: center;
  }
  .voice-ring, .voice-ring-2 {
    position: absolute; inset: 4px; border-radius: 50%; pointer-events: none;
    border: 1.5px solid rgba(0, 229, 255, 0.0);
    transform: scale(0.92); opacity: 0;
    transition: opacity 160ms ease, transform 160ms ease, border-color 160ms ease;
  }
  .voice-ring-2 {
    inset: 0px; border-color: rgba(139, 92, 246, 0.0);
  }
  .stage.speaking .voice-ring {
    border-color: rgba(0, 229, 255, 0.85);
    box-shadow: 0 0 18px rgba(0, 229, 255, 0.45);
    opacity: 1;
    animation: voicePulse 1.15s ease-out infinite;
  }
  .stage.speaking .voice-ring-2 {
    border-color: rgba(139, 92, 246, 0.72);
    opacity: 0.9;
    animation: voicePulse 1.15s ease-out 0.38s infinite;
  }
  .halo {
    position: absolute; inset: 10px; border-radius: 50%; pointer-events: none;
    background: radial-gradient(circle, rgba(0,229,255,0.36) 0%, rgba(139,92,246,0.18) 54%, transparent 74%);
    animation: breathe 3.4s ease-in-out infinite;
  }
  .stage[data-mode="fairy"] .halo {
    background: radial-gradient(circle, rgba(56,189,248,0.46) 0%, rgba(168,85,247,0.26) 55%, transparent 76%);
  }
  .stage[data-mode="avatar"] .halo {
    background: radial-gradient(circle, rgba(16,185,129,0.34) 0%, rgba(0,229,255,0.18) 56%, transparent 76%);
  }
  .stage[data-mode="swarm"] .halo {
    background: radial-gradient(circle, rgba(245,158,11,0.34) 0%, rgba(0,229,255,0.20) 56%, transparent 76%);
  }
  .orbit {
    position: absolute; inset: 12px; border-radius: 50%; pointer-events: none;
    animation: spinOrbit 9s linear infinite;
  }
  .spark {
    position: absolute; width: 7px; height: 7px; border-radius: 50%;
    background: #7dd3fc; box-shadow: 0 0 10px #00e5ff;
    top: -2px; left: 50%; margin-left: -3.5px;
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
    position: relative; width: 62px; height: 62px; border-radius: 50%;
    cursor: pointer; border: 1.5px solid rgba(255,255,255,0.62);
    background: radial-gradient(circle at 36% 30%, #ffffff 0%, #7dd3fc 30%, #00e5ff 58%, #101628 100%);
    box-shadow: 0 0 24px rgba(0,229,255,0.58), inset 0 0 12px rgba(255,255,255,0.65);
    display: grid; place-items: center; color: #070a12; font-size: 23px; font-weight: 800;
    transition: transform 140ms ease, box-shadow 140ms ease, border-color 140ms ease;
    outline: none;
  }
  .stage[data-mode="avatar"] .orb-btn {
    background: radial-gradient(circle at 38% 30%, #ecfeff 0%, #34d399 36%, #0284c7 68%, #0b1020 100%);
    box-shadow: 0 0 22px rgba(52,211,153,0.52), inset 0 0 10px rgba(255,255,255,0.55);
  }
  .stage[data-mode="swarm"] .orb-btn {
    background: radial-gradient(circle at 38% 30%, #fef3c7 0%, #38bdf8 38%, #6366f1 70%, #0b1020 100%);
  }
  .orb-btn:hover { transform: scale(1.08); border-color: #ffffff; }
  .orb-btn:active { transform: scale(0.96); }
  .stage.speaking .orb-btn {
    box-shadow: 0 0 30px rgba(0,229,255,0.9), inset 0 0 14px rgba(255,255,255,0.85);
  }
  .badge {
    position: absolute; top: 4px; right: 2px; min-width: 24px; height: 20px; padding: 0 6px;
    border-radius: 999px; background: rgba(11, 16, 28, 0.94); color: #38bdf8;
    border: 1px solid rgba(56,189,248,0.72);
    font: 700 10px/18px "JetBrains Mono", Consolas, monospace;
    text-align: center; box-shadow: 0 4px 12px rgba(0,0,0,0.65);
    display: none; pointer-events: none; white-space: nowrap;
  }
  .badge.on { display: inline-block; }
  .micro-btn {
    position: absolute; height: 22px; min-width: 22px; padding: 0 5px;
    border-radius: 999px; cursor: pointer;
    background: rgba(10, 14, 24, 0.92); color: #cbd5e1;
    border: 1px solid rgba(148, 163, 184, 0.36);
    font: 700 9.5px/20px "JetBrains Mono", Consolas, monospace;
    display: inline-flex; align-items: center; justify-content: center;
    box-shadow: 0 4px 10px rgba(0,0,0,0.55);
    transition: border-color 120ms ease, color 120ms ease, transform 120ms ease, background 120ms ease;
    outline: none;
  }
  .micro-btn:hover {
    border-color: #00e5ff; color: #ffffff; background: rgba(0, 229, 255, 0.18);
    transform: scale(1.06);
  }
  .dock-btn { top: 4px; left: 2px; }
  .dock-btn.docked {
    border-color: rgba(0, 229, 255, 0.8); color: #00e5ff;
    background: rgba(0, 229, 255, 0.16);
  }
  .vrm-btn {
    bottom: 22px; right: 0px; display: none;
    border-color: rgba(168, 85, 247, 0.65); color: #e9d5ff;
  }
  .vrm-btn.ready { display: inline-flex; }
  .mode-chip {
    position: absolute; bottom: 2px; left: 50%; transform: translateX(-50%);
    padding: 2px 8px; border-radius: 999px; cursor: pointer;
    background: rgba(7, 9, 14, 0.92);
    border: 1px solid rgba(0,229,255,0.38); color: #cbd5e1;
    font: 700 9px/1.25 "JetBrains Mono", Consolas, monospace;
    letter-spacing: 0.08em; text-transform: uppercase; white-space: nowrap;
    outline: none; transition: border-color 120ms ease, color 120ms ease;
  }
  .mode-chip:hover { border-color: #00e5ff; color: #ffffff; }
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
  <button type="button" class="micro-btn dock-btn" id="dockBtn" title="Toggle Left-Drawer Dock / Float" aria-label="Toggle Left-Drawer Dock or Float">◧</button>
  <button type="button" class="orb-btn" id="orbBtn" title="Click: Inbox & Decisions · Double-click: Cycle Mode · Right-click: Alt+Space Radial" aria-label="Aither Companion">✦</button>
  <div class="badge" id="badge" aria-live="polite">0 waiting</div>
  <button type="button" class="micro-btn vrm-btn" id="vrmBtn" title="Launch 3D VRM / FAIRIES Stage" aria-label="Launch 3D VRM Stage">3D</button>
  <button type="button" class="mode-chip" id="modeTag" title="Click to cycle companion mode">BOTH</button>
</div>
<script>
(() => {
  const MODES = ["both", "avatar", "fairy", "swarm"];
  const GLYPHS = { both: "✦", avatar: "◎", fairy: "✧", swarm: "❖" };

  const stage = document.getElementById("stage");
  const orbBtn = document.getElementById("orbBtn");
  const badge = document.getElementById("badge");
  const modeTag = document.getElementById("modeTag");
  const dockBtn = document.getElementById("dockBtn");
  const vrmBtn = document.getElementById("vrmBtn");
  const voiceRing = document.getElementById("voiceRing");

  let currentMode = "both";
  let isDocked = false;
  let clickTimer = null;
  let voiceClearTimer = null;
  let discoveredModels = [];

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

  function applyVoicePulse(payload) {
    const active = Boolean(
      payload && (payload.speaking || payload.active || Number(payload.level || 0) > 0.05)
    );
    const level = payload && typeof payload.level === "number"
      ? Math.max(0, Math.min(1, payload.level))
      : (active ? 0.7 : 0);
    stage.classList.toggle("speaking", active);
    if (active) {
      voiceRing.style.borderWidth = (1.5 + level * 2.0).toFixed(1) + "px";
      if (voiceClearTimer) clearTimeout(voiceClearTimer);
      const ttl = Number(payload && payload.durationMs) || 3200;
      if (payload && payload.speaking !== true) {
        voiceClearTimer = setTimeout(() => {
          stage.classList.remove("speaking");
        }, Math.max(400, Math.min(15000, ttl)));
      }
    } else if (voiceClearTimer) {
      clearTimeout(voiceClearTimer);
      voiceClearTimer = null;
    }
  }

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

  // 3D VRM / Rust FAIRIES.exe stage launcher (shown when local .vrm/.glb exists)
  vrmBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const first = discoveredModels[0] || null;
    post("shell:run", {
      cmd: "fairy.toggle",
      arg: first ? { modelId: first.id, modelName: first.name } : undefined,
    });
  });

  // Right-click ALWAYS opens the unified Alt+Space Radial on Page 1
  document.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    post("radial:open", { page: 1 });
  });

  window.__aitherDispatch = (ch, payload) => {
    if (ch === "avatar:badge" && payload) {
      const n = Math.max(0, Number(payload.waiting || 0) || 0);
      badge.textContent = n + " waiting";
      badge.title = n + " waiting";
      badge.classList.toggle("on", n > 0);
      if (payload.mode) applyMode(payload.mode);
      if (typeof payload.docked === "boolean") applyDock(payload.docked);
    } else if (ch === "avatar:voice") {
      applyVoicePulse(payload || {});
    } else if (ch === "avatar:mode" && payload && payload.mode) {
      applyMode(payload.mode);
    }
  };

  async function discoverLocalModels() {
    try {
      const resp = await fetch("/api/avatar/list", { cache: "no-store" });
      if (!resp.ok) return;
      const data = await resp.json();
      const list = Array.isArray(data) ? data : (Array.isArray(data.avatars) ? data.avatars : []);
      discoveredModels = list.filter((item) => item && typeof item.id === "string");
      if (discoveredModels.length > 0) {
        vrmBtn.classList.add("ready");
        const lead = discoveredModels[0];
        vrmBtn.title = "3D Stage (" + discoveredModels.length + " local models · " + String(lead.name || lead.id) + ")";
      } else {
        vrmBtn.classList.remove("ready");
      }
    } catch (_) {
      // Daemon offline or no models available; keep companion orb calm
    }
  }

  applyMode("both");
  applyDock(false);
  discoverLocalModels();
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
    --bg: #07090f;
    --panel: #0e1320;
    --border: rgba(148, 163, 184, 0.22);
    --cyan: #00e5ff;
    --text: #e2e8f0;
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
    letter-spacing: 0.08em; text-transform: uppercase; color: var(--cyan);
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
  .btn:hover { border-color: var(--cyan); color: #ffffff; }
  .btn.active {
    background: rgba(0, 229, 255, 0.16); border-color: var(--cyan); color: var(--cyan);
  }
  .btn.primary {
    background: rgba(0, 229, 255, 0.18); border-color: rgba(0, 229, 255, 0.65); color: #ecfeff;
  }
  .btn.danger:hover { border-color: #ef4444; color: #fecaca; }
  .swatch {
    width: 20px; height: 20px; border-radius: 50%; cursor: pointer;
    border: 2px solid transparent; outline: none;
  }
  .swatch.active { border-color: #ffffff; transform: scale(1.1); }
  .size-range { width: 74px; accent-color: var(--cyan); cursor: pointer; }
  .workspace {
    flex: 1; position: relative; overflow: auto;
    display: grid; place-items: center; padding: 18px;
    background:
      radial-gradient(circle at 20% 20%, rgba(0, 229, 255, 0.05), transparent 45%),
      repeating-conic-gradient(#0b101b 0% 25%, #0f1624 0% 50%) 50% / 20px 20px;
  }
  canvas {
    max-width: 100%; max-height: 100%;
    border-radius: 10px; border: 1px solid rgba(0, 229, 255, 0.28);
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
  const SWATCHES = ["#00e5ff", "#f59e0b", "#ef4444", "#10b981", "#f8fafc", "#0b0e14"];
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
        ctx.strokeStyle = "rgba(0, 229, 255, 0.7)";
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
}
