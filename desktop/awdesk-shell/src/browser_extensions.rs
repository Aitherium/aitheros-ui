/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! AitherBrowser v0.8.0 Extensions, Encrypted Local Password Vault, Cross-Device Sync & Chromium Fallback:
//! - Native MV3 Content-Script & Userscript Loader (`~/.aither/browser-extensions/`, auto-discovers `awconnect`)
//! - Encrypted Local Passwords & Autofill Vault (`~/.aither/browser-vault.json`, `~/.aither/vault.key` mode 0600,
//!   pure-Rust SHA-256 CTR + Encrypt-then-MAC HMAC-SHA256, zero new crates)
//! - Cross-Device Browser Sync Bundle (`export_sync_bundle` / `import_sync_bundle` — never exports vault keys/secrets)
//! - Full-Chrome Fallback Helper (`launch_chromium_with_extensions` — strict URL validation, zero shell injection)
//! - Obsidian Internal Pages (`aither://extensions`, `aither://passwords` — strictly DOM-safe, zero `innerHTML`)

use crate::browser_engines::{self, BookmarkEntry, BrowserLibrary};
use crate::browser_parity::{self, AdblockConfig};
use crate::daemon::{aither_home, now_unix};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::hash_map::RandomState;
use std::collections::{BTreeMap, HashSet};
use std::fs::{self, OpenOptions};
use std::hash::{BuildHasher, Hasher};
use std::io::Write;
use std::path::{Component, Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
const MAX_EXTENSIONS_SCRIPT_BYTES: usize = 512 * 1024;
const MAX_SINGLE_SCRIPT_BYTES: usize = 256 * 1024;
const MAX_SYNC_BOOKMARKS: usize = 750;
const MAX_SYNC_ADBLOCK_RULES: usize = 500;
const MAX_VAULT_ENTRIES: usize = 2000;

static VAULT_SEQ: AtomicU64 = AtomicU64::new(1);
static RNG_SEQ: AtomicU64 = AtomicU64::new(1);

// ---------------------------------------------------------------------------
// Shared OS & File Security Helpers
// ---------------------------------------------------------------------------

fn user_home() -> PathBuf {
    #[cfg(windows)]
    if let Ok(p) = std::env::var("USERPROFILE") {
        if !p.trim().is_empty() {
            return PathBuf::from(p);
        }
    }
    if let Ok(p) = std::env::var("HOME") {
        if !p.trim().is_empty() {
            return PathBuf::from(p);
        }
    }
    PathBuf::from(".")
}

fn write_private_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("failed to create dir: {e}"))?;
    }

    #[cfg(unix)]
    {
        use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
        let mut file = OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .mode(0o600)
            .open(path)
            .map_err(|e| format!("failed to open private file: {e}"))?;
        file.write_all(bytes)
            .map_err(|e| format!("failed to write private file: {e}"))?;
        file.sync_all()
            .map_err(|e| format!("failed to sync private file: {e}"))?;
        fs::set_permissions(path, fs::Permissions::from_mode(0o600))
            .map_err(|e| format!("failed to set 0600 permissions: {e}"))?;
        Ok(())
    }

    #[cfg(not(unix))]
    {
        let mut file = OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .open(path)
            .map_err(|e| format!("failed to open private file: {e}"))?;
        file.write_all(bytes)
            .map_err(|e| format!("failed to write private file: {e}"))?;
        let _ = file.sync_all();
        Ok(())
    }
}

fn sanitize_id(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut prev_dash = false;
    for ch in raw.trim().chars() {
        let lc = ch.to_ascii_lowercase();
        if lc.is_ascii_alphanumeric() || lc == '_' {
            out.push(lc);
            prev_dash = false;
        } else if (lc == '-' || lc == '.' || lc == ' ') && !prev_dash && !out.is_empty() {
            out.push('-');
            prev_dash = true;
        }
    }
    while out.ends_with('-') {
        out.pop();
    }
    if out.len() > 64 {
        out.truncate(64);
    }
    out
}

// ---------------------------------------------------------------------------
// Pure-Rust Cryptographic Primitives (FIPS 180-4 SHA-256 + RFC 2104 HMAC-SHA256)
// ---------------------------------------------------------------------------

const SHA256_K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

fn sha256(data: &[u8]) -> [u8; 32] {
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ];

    let bit_len = (data.len() as u64).wrapping_mul(8);
    let mut msg = Vec::with_capacity(data.len() + 72);
    msg.extend_from_slice(data);
    msg.push(0x80);
    while (msg.len() % 64) != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());

    for chunk in msg.chunks_exact(64) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([
                chunk[i * 4],
                chunk[i * 4 + 1],
                chunk[i * 4 + 2],
                chunk[i * 4 + 3],
            ]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }

        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let temp1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(SHA256_K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let temp2 = s0.wrapping_add(maj);

            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(temp1);
            d = c;
            c = b;
            b = a;
            a = temp1.wrapping_add(temp2);
        }

        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
        h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g);
        h[7] = h[7].wrapping_add(hh);
    }

    let mut out = [0u8; 32];
    for (i, word) in h.iter().enumerate() {
        out[i * 4..i * 4 + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

fn hmac_sha256(key: &[u8], msg: &[u8]) -> [u8; 32] {
    let mut k_block = [0u8; 64];
    if key.len() > 64 {
        let digest = sha256(key);
        k_block[..32].copy_from_slice(&digest);
    } else {
        k_block[..key.len()].copy_from_slice(key);
    }

    let mut ipad = [0x36u8; 64];
    let mut opad = [0x5cu8; 64];
    for i in 0..64 {
        ipad[i] ^= k_block[i];
        opad[i] ^= k_block[i];
    }

    let mut inner = Vec::with_capacity(64 + msg.len());
    inner.extend_from_slice(&ipad);
    inner.extend_from_slice(msg);
    let inner_hash = sha256(&inner);

    let mut outer = Vec::with_capacity(64 + 32);
    outer.extend_from_slice(&opad);
    outer.extend_from_slice(&inner_hash);
    sha256(&outer)
}

fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff: u8 = 0;
    for (&x, &y) in a.iter().zip(b.iter()) {
        diff |= x ^ y;
    }
    diff == 0
}

fn hex_encode(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

fn hex_decode(hex: &str) -> Result<Vec<u8>, String> {
    let s = hex.trim();
    if s.len() % 2 != 0 {
        return Err("odd hex length".to_string());
    }
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len() / 2);
    let nibble = |b: u8| -> Result<u8, String> {
        match b {
            b'0'..=b'9' => Ok(b - b'0'),
            b'a'..=b'f' => Ok(b - b'a' + 10),
            b'A'..=b'F' => Ok(b - b'A' + 10),
            _ => Err("invalid hex character".to_string()),
        }
    };
    for pair in bytes.chunks_exact(2) {
        let hi = nibble(pair[0])?;
        let lo = nibble(pair[1])?;
        out.push((hi << 4) | lo);
    }
    Ok(out)
}

fn generate_random_bytes(len: usize) -> Vec<u8> {
    let mut seed = Vec::with_capacity(128);

    // Prefer OS CSPRNG from /dev/urandom on Unix
    #[cfg(unix)]
    if let Ok(mut f) = fs::File::open("/dev/urandom") {
        use std::io::Read;
        let mut buf = [0u8; 48];
        if f.read_exact(&mut buf).is_ok() {
            seed.extend_from_slice(&buf);
        }
    }

    // Mix Rust std RandomState (seeded from OS CSPRNG on both Windows & Unix) + high-res timing
    for i in 0..6u64 {
        let rs = RandomState::new();
        let mut hasher = rs.build_hasher();
        hasher.write_u64(i);
        hasher.write_u64(RNG_SEQ.fetch_add(1, Ordering::Relaxed));
        seed.extend_from_slice(&hasher.finish().to_le_bytes());
    }
    if let Ok(dur) = SystemTime::now().duration_since(UNIX_EPOCH) {
        seed.extend_from_slice(&dur.as_nanos().to_le_bytes());
    }
    let inst = Instant::now();
    seed.extend_from_slice(&format!("{inst:?}").into_bytes());
    seed.extend_from_slice(&std::process::id().to_le_bytes());

    let mut out = Vec::with_capacity(len);
    let mut ctr: u32 = 0;
    while out.len() < len {
        let mut block_in = Vec::with_capacity(seed.len() + 4);
        block_in.extend_from_slice(&seed);
        block_in.extend_from_slice(&ctr.to_be_bytes());
        let block = sha256(&block_in);
        let take = (len - out.len()).min(block.len());
        out.extend_from_slice(&block[..take]);
        ctr = ctr.wrapping_add(1);
    }
    out
}

fn vault_aad(origin: &str, username: &str, nonce: &[u8], ciphertext: &[u8]) -> Vec<u8> {
    let o = origin.as_bytes();
    let u = username.as_bytes();
    let mut aad = Vec::with_capacity(24 + o.len() + u.len() + nonce.len() + ciphertext.len());
    aad.extend_from_slice(b"aither-vault-aad-v1|");
    aad.extend_from_slice(&(o.len() as u32).to_be_bytes());
    aad.extend_from_slice(o);
    aad.extend_from_slice(&(u.len() as u32).to_be_bytes());
    aad.extend_from_slice(u);
    aad.extend_from_slice(nonce);
    aad.extend_from_slice(ciphertext);
    aad
}

fn encrypt_secret(
    master_key: &[u8; 32],
    origin: &str,
    username: &str,
    plaintext: &str,
) -> (String, String, String) {
    let nonce = generate_random_bytes(16);
    let mut enc_ctx = Vec::with_capacity(32 + nonce.len());
    enc_ctx.extend_from_slice(b"aither-vault-enc-v1");
    enc_ctx.extend_from_slice(&nonce);
    let enc_key = hmac_sha256(master_key, &enc_ctx);

    let mut mac_ctx = Vec::with_capacity(32 + nonce.len());
    mac_ctx.extend_from_slice(b"aither-vault-mac-v1");
    mac_ctx.extend_from_slice(&nonce);
    let mac_key = hmac_sha256(master_key, &mac_ctx);

    let plain_bytes = plaintext.as_bytes();
    let mut ciphertext = Vec::with_capacity(plain_bytes.len());
    let mut counter: u32 = 0;
    let mut offset = 0usize;
    while offset < plain_bytes.len() {
        let mut ks_in = Vec::with_capacity(32 + nonce.len() + 4);
        ks_in.extend_from_slice(&enc_key);
        ks_in.extend_from_slice(&nonce);
        ks_in.extend_from_slice(&counter.to_be_bytes());
        let ks = sha256(&ks_in);
        let chunk_len = (plain_bytes.len() - offset).min(32);
        for i in 0..chunk_len {
            ciphertext.push(plain_bytes[offset + i] ^ ks[i]);
        }
        offset += chunk_len;
        counter = counter.wrapping_add(1);
    }

    let aad = vault_aad(origin, username, &nonce, &ciphertext);
    let tag = hmac_sha256(&mac_key, &aad);

    (hex_encode(&nonce), hex_encode(&ciphertext), hex_encode(&tag))
}

fn decrypt_secret(
    master_key: &[u8; 32],
    origin: &str,
    username: &str,
    nonce_hex: &str,
    ciphertext_hex: &str,
    tag_hex: &str,
) -> Result<String, String> {
    let nonce = hex_decode(nonce_hex)?;
    if nonce.len() != 16 {
        return Err("invalid vault nonce length".to_string());
    }
    let ciphertext = hex_decode(ciphertext_hex)?;
    let tag = hex_decode(tag_hex)?;
    if tag.len() != 32 {
        return Err("invalid vault tag length".to_string());
    }

    let mut mac_ctx = Vec::with_capacity(32 + nonce.len());
    mac_ctx.extend_from_slice(b"aither-vault-mac-v1");
    mac_ctx.extend_from_slice(&nonce);
    let mac_key = hmac_sha256(master_key, &mac_ctx);

    let aad = vault_aad(origin, username, &nonce, &ciphertext);
    let expected_tag = hmac_sha256(&mac_key, &aad);
    if !ct_eq(&expected_tag, &tag) {
        return Err("vault authentication failed".to_string());
    }

    let mut enc_ctx = Vec::with_capacity(32 + nonce.len());
    enc_ctx.extend_from_slice(b"aither-vault-enc-v1");
    enc_ctx.extend_from_slice(&nonce);
    let enc_key = hmac_sha256(master_key, &enc_ctx);

    let mut plain = Vec::with_capacity(ciphertext.len());
    let mut counter: u32 = 0;
    let mut offset = 0usize;
    while offset < ciphertext.len() {
        let mut ks_in = Vec::with_capacity(32 + nonce.len() + 4);
        ks_in.extend_from_slice(&enc_key);
        ks_in.extend_from_slice(&nonce);
        ks_in.extend_from_slice(&counter.to_be_bytes());
        let ks = sha256(&ks_in);
        let chunk_len = (ciphertext.len() - offset).min(32);
        for i in 0..chunk_len {
            plain.push(ciphertext[offset + i] ^ ks[i]);
        }
        offset += chunk_len;
        counter = counter.wrapping_add(1);
    }

    String::from_utf8(plain).map_err(|_| "vault plaintext is not valid UTF-8".to_string())
}

// ---------------------------------------------------------------------------
// 1. Native MV3 Content-Script & Userscript Extension Loader
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ExtensionInfo {
    pub id: String,
    pub name: String,
    pub version: String,
    pub description: String,
    pub enabled: bool,
    pub path: String,
    pub content_scripts_count: usize,
    pub matches: Vec<String>,
}

#[derive(Debug, Clone)]
#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
struct LoadedContentScript {
    matches: Vec<String>,
    run_at: String,
    code: String,
}

#[derive(Debug, Clone)]
struct DiscoveredExtension {
    info: ExtensionInfo,
    #[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
    scripts: Vec<LoadedContentScript>,
}

fn extensions_dir() -> PathBuf {
    aither_home().join("browser-extensions")
}

fn extensions_state_path() -> PathBuf {
    aither_home().join("browser-extensions-state.json")
}

fn discover_awconnect_dirs() -> Vec<PathBuf> {
    let home = user_home();
    vec![
        aither_home().join("awconnect").join("current"),
        home.join(".local").join("share").join("awconnect-awnix"),
        PathBuf::from(r"C:\AitherOS-Data\awconnect"),
        PathBuf::from(r"C:\AitherOS-Fresh\AitherOS\apps\awconnect-next\dist"),
    ]
}

/// Checks whether a URL belongs to an allowlisted Aitherium or loopback origin
/// permitted to receive `aither-host/1` identity metadata (never in `private` tabs).
#[cfg_attr(not(test), allow(dead_code))]
pub fn is_allowlisted_host_origin(raw_url: &str) -> bool {
    let trimmed = raw_url.trim();
    let Some((scheme, rest)) = trimmed.split_once("://") else {
        return false;
    };
    let scheme_lc = scheme.to_ascii_lowercase();
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let host_port = authority.rsplit('@').next().unwrap_or("");
    let host = if host_port.starts_with('[') {
        host_port
            .trim_start_matches('[')
            .split(']')
            .next()
            .unwrap_or("")
            .to_ascii_lowercase()
    } else {
        host_port.split(':').next().unwrap_or("").to_ascii_lowercase()
    };
    if scheme_lc == "https" {
        return host == "aitherium.com" || host.ends_with(".aitherium.com");
    }
    if scheme_lc == "http" {
        return matches!(host.as_str(), "127.0.0.1" | "localhost" | "::1");
    }
    false
}

fn read_shared_auth_metadata_from(auth_path: &Path) -> Value {
    let Ok(raw) = fs::read_to_string(auth_path) else {
        return json!({
            "loggedIn": false,
            "activeProfile": "",
            "activeTenantId": "",
            "hasToken": false,
            "identity": Value::Null,
        });
    };
    let Ok(val) = serde_json::from_str::<Value>(&raw) else {
        return json!({
            "loggedIn": false,
            "activeProfile": "",
            "activeTenantId": "",
            "hasToken": false,
            "identity": Value::Null,
        });
    };

    let active_profile = val
        .get("active_profile")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let active_tenant_id = val
        .get("active_tenant_id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();

    let profiles = val.get("profiles").and_then(|v| v.as_object());
    let chosen = profiles.and_then(|map| {
        if !active_profile.is_empty() {
            map.get(&active_profile)
        } else {
            None
        }
        .or_else(|| map.get("cloud"))
        .or_else(|| map.values().next())
    });

    let has_token = chosen
        .and_then(|p| p.get("access_token").and_then(|t| t.as_str()))
        .map(|s| !s.trim().is_empty())
        .unwrap_or(false);

    let identity = chosen
        .and_then(|p| p.get("user"))
        .map(|u| {
            let username = u
                .get("username")
                .and_then(|x| x.as_str())
                .unwrap_or("")
                .trim();
            let display_name = u
                .get("display_name")
                .or_else(|| u.get("name"))
                .and_then(|x| x.as_str())
                .unwrap_or(username)
                .trim();
            let tenant_id = u
                .get("tenant_id")
                .and_then(|x| x.as_str())
                .unwrap_or(&active_tenant_id)
                .trim();
            json!({
                "username": username,
                "displayName": display_name,
                "tenantId": tenant_id,
            })
        })
        .unwrap_or(Value::Null);

    let logged_in = has_token || !identity.is_null();
    json!({
        "loggedIn": logged_in,
        "activeProfile": active_profile,
        "activeTenantId": active_tenant_id,
        "hasToken": has_token,
        "identity": identity,
    })
}

/// Reads safe metadata from `~/.aither/auth.json` without ever exposing raw tokens.
pub fn read_shared_auth_metadata() -> Value {
    read_shared_auth_metadata_from(&aither_home().join("auth.json"))
}

fn normalize_awconnect_label(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed.eq_ignore_ascii_case("awcopilot") {
        return "awconnect".to_string();
    }
    trimmed
        .replace("awcopilot", "awconnect")
        .replace("Awcopilot", "awconnect")
        .replace("AWCOPILOT", "awconnect")
}

/// Reports live `awconnect` extension discovery and pairing status
/// (accepting legacy `"name": "awcopilot"` in `manifest.json` while normalizing UI labels to `"awconnect"`)
/// without ever reading or returning secret token contents.
pub fn awconnect_status() -> Value {
    let paired = aither_home().join("awconnect").join("paired_tokens.json").is_file();
    let auth_meta = read_shared_auth_metadata();
    if let Some(dir) = find_unpacked_awconnect() {
        let manifest = fs::read_to_string(dir.join("manifest.json"))
            .ok()
            .and_then(|s| serde_json::from_str::<Value>(&s).ok());
        let raw_name = manifest
            .as_ref()
            .and_then(|m| m.get("name").and_then(|v| v.as_str()))
            .unwrap_or("awconnect")
            .to_string();
        let version = manifest
            .as_ref()
            .and_then(|m| m.get("version").and_then(|v| v.as_str()))
            .unwrap_or("0.0.0")
            .to_string();
        let has_sidepanel = dir.join("sidepanel.html").is_file();
        let has_living_os = dir.join("content").join("living-os-bridge.js").is_file();
        let has_host_protocol = dir.join("content").join("aither-host-protocol.json").is_file();
        json!({
            "ok": true,
            "installed": true,
            "name": "awconnect",
            "manifestName": raw_name,
            "version": version,
            "path": dir.to_string_lossy().to_string(),
            "paired": paired,
            "hasSidepanel": has_sidepanel,
            "hasLivingOsBridge": has_living_os,
            "hasHostProtocol": has_host_protocol,
            "protocol": "aither-host/1",
            "auth": auth_meta,
            "relayEndpoints": ["/chrome/status", "/chrome/next", "/chrome/result", "/terminal/open", "/obscura/sync-from-chrome"],
        })
    } else {
        json!({
            "ok": true,
            "installed": false,
            "name": "awconnect",
            "manifestName": "",
            "version": "",
            "path": "",
            "paired": paired,
            "hasSidepanel": false,
            "hasLivingOsBridge": false,
            "hasHostProtocol": false,
            "protocol": "aither-host/1",
            "auth": auth_meta,
            "relayEndpoints": ["/chrome/status", "/chrome/next", "/chrome/result", "/terminal/open", "/obscura/sync-from-chrome"],
        })
    }
}

fn load_extensions_state_at(path: &Path) -> BTreeMap<String, bool> {
    if let Ok(raw) = fs::read_to_string(path) {
        if let Ok(map) = serde_json::from_str::<BTreeMap<String, bool>>(&raw) {
            return map;
        }
    }
    BTreeMap::new()
}

fn save_extensions_state_at(path: &Path, state: &BTreeMap<String, bool>) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("failed to create state dir: {e}"))?;
    }
    let bytes =
        serde_json::to_vec_pretty(state).map_err(|e| format!("failed to serialize state: {e}"))?;
    fs::write(path, bytes).map_err(|e| format!("failed to write state: {e}"))
}

/// Strictly validates that a manifest-referenced script path stays inside `ext_dir`
/// (rejecting `..`, absolute paths, drive prefixes, NUL/control chars, and symlink escapes).
fn resolve_safe_extension_script(ext_dir: &Path, rel_js: &str) -> Result<PathBuf, String> {
    let clean = rel_js.trim();
    if clean.is_empty() || clean.chars().any(|c| c.is_control()) {
        return Err("invalid empty or control-char script path".to_string());
    }
    if clean.starts_with('/') || clean.starts_with('\\') {
        return Err(format!("absolute script path rejected: {clean}"));
    }
    // Reject Windows drive letter prefixes (e.g. C:\foo.js or C:foo.js) on any OS
    let bytes = clean.as_bytes();
    if bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':' {
        return Err(format!("drive-prefixed script path rejected: {clean}"));
    }
    // Check both POSIX and Windows separators for parent traversal segments
    for seg in clean.split(['/', '\\']) {
        if seg == ".." {
            return Err(format!("path traversal rejected: {clean}"));
        }
    }

    let rel_path = Path::new(clean);
    if rel_path.is_absolute() {
        return Err(format!("absolute script path rejected: {clean}"));
    }
    for comp in rel_path.components() {
        match comp {
            Component::Normal(_) | Component::CurDir => {}
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err(format!("unsafe path component rejected: {clean}"));
            }
        }
    }

    let canon_root = fs::canonicalize(ext_dir)
        .map_err(|e| format!("failed to canonicalize extension dir: {e}"))?;
    let joined = canon_root.join(rel_path);
    let canon_file =
        fs::canonicalize(&joined).map_err(|e| format!("script not found ({clean}): {e}"))?;

    if !canon_file.starts_with(&canon_root) {
        return Err(format!("script escapes extension root: {clean}"));
    }
    if !canon_file.is_file() {
        return Err(format!("script is not a regular file: {clean}"));
    }
    Ok(canon_file)
}

fn load_mv3_extension(
    ext_dir: &Path,
    forced_id: Option<&str>,
    state: &BTreeMap<String, bool>,
) -> Option<DiscoveredExtension> {
    let manifest_path = ext_dir.join("manifest.json");
    let raw = fs::read_to_string(&manifest_path).ok()?;
    let manifest: Value = serde_json::from_str(&raw).ok()?;

    let dir_name = ext_dir
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("extension");
    let raw_name = manifest
        .get("name")
        .and_then(|v| v.as_str())
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
        .unwrap_or(dir_name)
        .to_string();
    let version = manifest
        .get("version")
        .and_then(|v| v.as_str())
        .map(|s| s.trim())
        .filter(|s| !s.is_empty())
        .unwrap_or("0.0.0")
        .to_string();
    let raw_description = manifest
        .get("description")
        .and_then(|v| v.as_str())
        .map(|s| s.trim())
        .unwrap_or("")
        .to_string();

    let id = forced_id
        .map(sanitize_id)
        .filter(|s| !s.is_empty())
        .or_else(|| {
            let s = sanitize_id(dir_name);
            if s.is_empty() { None } else { Some(s) }
        })
        .unwrap_or_else(|| sanitize_id(&raw_name));
    if id.is_empty() {
        return None;
    }
    let name = if id == "awconnect" || raw_name.eq_ignore_ascii_case("awcopilot") {
        normalize_awconnect_label(&raw_name)
    } else {
        raw_name
    };
    let description = if id == "awconnect" {
        normalize_awconnect_label(&raw_description)
    } else {
        raw_description
    };

    let enabled = state.get(&id).copied().unwrap_or(true);
    let mut scripts: Vec<LoadedContentScript> = Vec::new();
    let mut all_matches: Vec<String> = Vec::new();
    let mut seen_matches: HashSet<String> = HashSet::new();

    if let Some(cs_list) = manifest.get("content_scripts").and_then(|v| v.as_array()) {
        for cs in cs_list {
            let matches: Vec<String> = cs
                .get("matches")
                .and_then(|v| v.as_array())
                .map(|arr| {
                    arr.iter()
                        .filter_map(|m| m.as_str().map(|s| s.trim().to_string()))
                        .filter(|s| !s.is_empty())
                        .collect()
                })
                .unwrap_or_default();

            let run_at = cs
                .get("run_at")
                .and_then(|v| v.as_str())
                .unwrap_or("document_idle")
                .trim()
                .to_string();

            if let Some(js_files) = cs.get("js").and_then(|v| v.as_array()) {
                for js_val in js_files {
                    let Some(rel_js) = js_val.as_str() else {
                        continue;
                    };
                    let Ok(safe_path) = resolve_safe_extension_script(ext_dir, rel_js) else {
                        // Path traversal or missing file strictly skipped
                        continue;
                    };
                    let Ok(meta) = fs::metadata(&safe_path) else {
                        continue;
                    };
                    if meta.len() as usize > MAX_SINGLE_SCRIPT_BYTES {
                        continue;
                    }
                    let Ok(raw_code) = fs::read_to_string(&safe_path) else {
                        continue;
                    };
                    let code = raw_code.trim_start_matches('\u{feff}').to_string();
                    for m in &matches {
                        if seen_matches.insert(m.clone()) {
                            all_matches.push(m.clone());
                        }
                    }
                    scripts.push(LoadedContentScript {
                        matches: matches.clone(),
                        run_at: run_at.clone(),
                        code,
                    });
                }
            }
        }
    }

    Some(DiscoveredExtension {
        info: ExtensionInfo {
            id,
            name,
            version,
            description,
            enabled,
            path: ext_dir.to_string_lossy().to_string(),
            content_scripts_count: scripts.len(),
            matches: all_matches,
        },
        scripts,
    })
}

fn load_userscript_file(
    script_path: &Path,
    state: &BTreeMap<String, bool>,
) -> Option<DiscoveredExtension> {
    let meta = fs::metadata(script_path).ok()?;
    if !meta.is_file() || meta.len() as usize > MAX_SINGLE_SCRIPT_BYTES {
        return None;
    }
    let raw_code = fs::read_to_string(script_path).ok()?;
    let code = raw_code.trim_start_matches('\u{feff}').to_string();
    let fname = script_path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("userscript.user.js");
    let stem = fname
        .strip_suffix(".user.js")
        .or_else(|| fname.strip_suffix(".USER.JS"))
        .unwrap_or(fname);
    let id = sanitize_id(stem);
    if id.is_empty() {
        return None;
    }

    let mut name = stem.to_string();
    let mut version = "1.0.0".to_string();
    let mut description = "Standalone userscript".to_string();
    let mut run_at = "document_idle".to_string();
    let mut matches: Vec<String> = Vec::new();
    let mut seen_matches: HashSet<String> = HashSet::new();

    let mut in_header = false;
    for line in code.lines() {
        let trimmed = line.trim();
        if trimmed.contains("==UserScript==") {
            in_header = true;
            continue;
        }
        if trimmed.contains("==/UserScript==") {
            break;
        }
        if !in_header {
            continue;
        }
        let body = trimmed.trim_start_matches("//").trim();
        if !body.starts_with('@') {
            continue;
        }
        let mut parts = body.splitn(2, char::is_whitespace);
        let key = parts.next().unwrap_or("").trim();
        let val = parts.next().unwrap_or("").trim();
        if val.is_empty() {
            continue;
        }
        match key {
            "@name" => name = val.to_string(),
            "@version" => version = val.to_string(),
            "@description" => description = val.to_string(),
            "@run-at" => {
                run_at = match val {
                    "document-start" | "document_start" => "document_start".to_string(),
                    "document-end" | "document_end" => "document_end".to_string(),
                    _ => "document_idle".to_string(),
                };
            }
            "@match" | "@include" => {
                if seen_matches.insert(val.to_string()) {
                    matches.push(val.to_string());
                }
            }
            _ => {}
        }
    }

    if matches.is_empty() {
        matches.push("<all_urls>".to_string());
    }

    let enabled = state.get(&id).copied().unwrap_or(true);
    let script = LoadedContentScript {
        matches: matches.clone(),
        run_at,
        code,
    };

    Some(DiscoveredExtension {
        info: ExtensionInfo {
            id,
            name,
            version,
            description,
            enabled,
            path: script_path.to_string_lossy().to_string(),
            content_scripts_count: 1,
            matches,
        },
        scripts: vec![script],
    })
}

fn discover_extensions_in(
    ext_root: &Path,
    extra_unpacked: &[(&str, PathBuf)],
    state_path: &Path,
) -> Vec<DiscoveredExtension> {
    let state = load_extensions_state_at(state_path);
    let mut found: Vec<DiscoveredExtension> = Vec::new();
    let mut seen_ids: HashSet<String> = HashSet::new();

    if let Ok(rd) = fs::read_dir(ext_root) {
        let mut entries: Vec<PathBuf> = rd.flatten().map(|e| e.path()).collect();
        entries.sort();
        for path in entries {
            if path.is_dir() && path.join("manifest.json").is_file() {
                if let Some(ext) = load_mv3_extension(&path, None, &state) {
                    if seen_ids.insert(ext.info.id.clone()) {
                        found.push(ext);
                    }
                }
            } else if path.is_file() {
                let lower = path
                    .file_name()
                    .and_then(|s| s.to_str())
                    .map(|s| s.to_ascii_lowercase())
                    .unwrap_or_default();
                if lower.ends_with(".user.js") {
                    if let Some(ext) = load_userscript_file(&path, &state) {
                        if seen_ids.insert(ext.info.id.clone()) {
                            found.push(ext);
                        }
                    }
                }
            }
        }
    }

    for (forced_id, dir) in extra_unpacked {
        if dir.is_dir() && dir.join("manifest.json").is_file() {
            if let Some(ext) = load_mv3_extension(dir, Some(forced_id), &state) {
                if seen_ids.insert(ext.info.id.clone()) {
                    found.push(ext);
                }
            }
        }
    }

    found.sort_by(|a, b| a.info.id.cmp(&b.info.id));
    found
}

fn discover_all_extensions() -> Vec<DiscoveredExtension> {
    let extras: Vec<(&str, PathBuf)> = discover_awconnect_dirs()
        .into_iter()
        .map(|p| ("awconnect", p))
        .collect();
    discover_extensions_in(&extensions_dir(), &extras, &extensions_state_path())
}

fn wildcard_match(text: &str, pattern: &str) -> bool {
    let t: Vec<char> = text.chars().collect();
    let p: Vec<char> = pattern.chars().collect();
    let (mut ti, mut pi) = (0usize, 0usize);
    let mut star_pi: Option<usize> = None;
    let mut star_ti: usize = 0;

    while ti < t.len() {
        if pi < p.len() && p[pi] == '*' {
            star_pi = Some(pi);
            pi += 1;
            star_ti = ti;
        } else if pi < p.len() && p[pi] == t[ti] {
            ti += 1;
            pi += 1;
        } else if let Some(sp) = star_pi {
            pi = sp + 1;
            star_ti += 1;
            ti = star_ti;
        } else {
            return false;
        }
    }
    while pi < p.len() && p[pi] == '*' {
        pi += 1;
    }
    pi == p.len()
}

fn is_internal_daemon_url(url: &str) -> bool {
    let u = url.trim();
    let Some((_, rest)) = u.split_once("://") else {
        return false;
    };
    let (auth, path_raw) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, "/"),
    };
    let host_port = auth.rsplit('@').next().unwrap_or("");
    let host = if host_port.starts_with('[') {
        host_port
            .trim_start_matches('[')
            .split(']')
            .next()
            .unwrap_or("")
            .to_ascii_lowercase()
    } else {
        host_port
            .split(':')
            .next()
            .unwrap_or("")
            .to_ascii_lowercase()
    };
    if !matches!(host.as_str(), "127.0.0.1" | "localhost" | "::1") {
        return false;
    }
    let seg = path_raw
        .trim_start_matches('/')
        .split(['/', '?', '#'])
        .next()
        .unwrap_or("")
        .to_ascii_lowercase();
    matches!(
        seg.as_str(),
        "aither-page"
            | "pins-board"
            | "oobe"
            | "avatar"
            | "capture"
            | "desk"
            | "dock"
            | "radial"
            | "api"
    )
}

/// Evaluates MV3 `matches` patterns and userscript `@match`/`@include` patterns against a URL.
#[allow(dead_code)]
pub fn url_matches_pattern(url: &str, pattern: &str) -> bool {
    let u = url.trim();
    let pat = pattern.trim();
    if u.is_empty() || pat.is_empty() {
        return false;
    }
    let u_lower = u.to_ascii_lowercase();
    if !(u_lower.starts_with("http://") || u_lower.starts_with("https://")) {
        return false;
    }
    if is_internal_daemon_url(u) {
        return false;
    }
    if pat == "<all_urls>" || pat == "*" || pat == "*://*/*" {
        return true;
    }

    if let Some((pat_scheme, pat_rest)) = pat.split_once("://") {
        let Some((url_scheme, url_rest)) = u.split_once("://") else {
            return false;
        };
        let ps = pat_scheme.to_ascii_lowercase();
        let us = url_scheme.to_ascii_lowercase();
        if ps != "*" && ps != us {
            return false;
        }

        let (pat_host_raw, pat_path) = match pat_rest.find('/') {
            Some(idx) => (&pat_rest[..idx], &pat_rest[idx..]),
            None => (pat_rest, "/*"),
        };
        let (url_auth, url_path) = match url_rest.find('/') {
            Some(idx) => (&url_rest[..idx], &url_rest[idx..]),
            None => (url_rest, "/"),
        };
        let pat_host = pat_host_raw
            .split(':')
            .next()
            .unwrap_or("")
            .to_ascii_lowercase();
        let url_host = url_auth
            .rsplit('@')
            .next()
            .unwrap_or("")
            .split(':')
            .next()
            .unwrap_or("")
            .to_ascii_lowercase();

        let host_ok = if pat_host == "*" {
            !url_host.is_empty()
        } else if let Some(base) = pat_host.strip_prefix("*.") {
            url_host == base
                || (url_host.len() > base.len()
                    && url_host.ends_with(base)
                    && url_host.as_bytes()[url_host.len() - base.len() - 1] == b'.')
        } else {
            url_host == pat_host
        };
        if !host_ok {
            return false;
        }
        return wildcard_match(url_path, pat_path);
    }

    wildcard_match(&u_lower, &pat.to_ascii_lowercase())
}

pub fn list_extensions() -> Value {
    let list: Vec<ExtensionInfo> = discover_all_extensions()
        .into_iter()
        .map(|d| d.info)
        .collect();
    let enabled_count = list.iter().filter(|e| e.enabled).count();
    json!({
        "ok": true,
        "extensions": list,
        "count": list.len(),
        "enabledCount": enabled_count,
        "extensionsDir": extensions_dir().to_string_lossy(),
    })
}

fn toggle_extension_at(
    ext_root: &Path,
    extra_unpacked: &[(&str, PathBuf)],
    state_path: &Path,
    id: &str,
    enabled: bool,
) -> Value {
    let clean_id = sanitize_id(id);
    if clean_id.is_empty() {
        return json!({ "ok": false, "error": "extension id is required" });
    }
    let mut state = load_extensions_state_at(state_path);
    state.insert(clean_id.clone(), enabled);
    if let Err(err) = save_extensions_state_at(state_path, &state) {
        return json!({ "ok": false, "error": err });
    }
    let list: Vec<ExtensionInfo> = discover_extensions_in(ext_root, extra_unpacked, state_path)
        .into_iter()
        .map(|d| d.info)
        .collect();
    let enabled_count = list.iter().filter(|e| e.enabled).count();
    json!({
        "ok": true,
        "id": clean_id,
        "enabled": enabled,
        "extensions": list,
        "count": list.len(),
        "enabledCount": enabled_count,
    })
}

pub fn toggle_extension(id: &str, enabled: bool) -> Value {
    let extras: Vec<(&str, PathBuf)> = discover_awconnect_dirs()
        .into_iter()
        .map(|p| ("awconnect", p))
        .collect();
    toggle_extension_at(
        &extensions_dir(),
        &extras,
        &extensions_state_path(),
        id,
        enabled,
    )
}

#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
fn build_extensions_init_script_from(
    ext_root: &Path,
    extra_unpacked: &[(&str, PathBuf)],
    state_path: &Path,
) -> String {
    let discovered = discover_extensions_in(ext_root, extra_unpacked, state_path);
    let enabled_exts: Vec<&DiscoveredExtension> = discovered
        .iter()
        .filter(|e| e.info.enabled && !e.scripts.is_empty())
        .collect();
    if enabled_exts.is_empty() {
        return String::new();
    }

    const HEADER: &str = r#"(function(){
  if (window.__aitherExtensionsLoaded) return;
  window.__aitherExtensionsLoaded = true;
  var __href = String(location.href || "");
  if (!/^https?:\/\//i.test(__href)) return;
  if (/^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?\/(aither-page|pins-board|oobe|avatar|capture|desk|dock|radial|api)(\/|$|\?|#)/i.test(__href)) return;
  function __wc(str, pat) {
    var esc = String(pat || "").replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*");
    try { return new RegExp("^" + esc + "$").test(str); } catch (_) { return false; }
  }
  function __matchOne(href, pat) {
    var p = String(pat || "").trim();
    if (!p) return false;
    if (p === "<all_urls>" || p === "*" || p === "*://*/*") return true;
    var sep = p.indexOf("://");
    if (sep !== -1) {
      try {
        var u = new URL(href);
        var ps = p.slice(0, sep).toLowerCase();
        var us = u.protocol.replace(/:$/, "").toLowerCase();
        if (ps !== "*" && ps !== us) return false;
        var rest = p.slice(sep + 3);
        var slash = rest.indexOf("/");
        var ph = (slash === -1 ? rest : rest.slice(0, slash)).split(":")[0].toLowerCase();
        var pp = slash === -1 ? "/*" : rest.slice(slash);
        var uh = u.hostname.toLowerCase();
        var hostOk = false;
        if (ph === "*") { hostOk = !!uh; }
        else if (ph.slice(0, 2) === "*.") {
          var base = ph.slice(2);
          hostOk = uh === base || (uh.length > base.length && uh.endsWith("." + base));
        } else { hostOk = uh === ph; }
        if (!hostOk) return false;
        return __wc(u.pathname + u.search, pp);
      } catch (_) { return false; }
    }
    return __wc(href.toLowerCase(), p.toLowerCase());
  }
  function __matchAny(href, pats) {
    if (!Array.isArray(pats) || !pats.length) return false;
    for (var i = 0; i < pats.length; i++) {
      if (__matchOne(href, pats[i])) return true;
    }
    return false;
  }
  function __runAt(mode, fn) {
    if (mode === "document_start" || document.readyState !== "loading") {
      try { fn(); } catch (_) {}
    } else {
      document.addEventListener("DOMContentLoaded", function() { try { fn(); } catch (_) {} }, { once: true });
    }
  }
"#;
    const FOOTER: &str = "})();\n";

    let mut out = String::with_capacity(4096);
    out.push_str(HEADER);

    for ext in enabled_exts {
        for script in &ext.scripts {
            let id_json = serde_json::to_string(&ext.info.id).unwrap_or_else(|_| "\"ext\"".into());
            let matches_json =
                serde_json::to_string(&script.matches).unwrap_or_else(|_| "[]".into());
            let run_at_json =
                serde_json::to_string(&script.run_at).unwrap_or_else(|_| "\"document_idle\"".into());

            let block = format!(
                "  if (__matchAny(__href, {matches_json})) {{\n    __runAt({run_at_json}, function() {{\n      try {{\n        /* aither-ext:{id_json} */\n        (function(){{\n{code}\n        }})();\n      }} catch (_) {{}}\n    }});\n  }}\n",
                code = script.code
            );

            if out.len() + block.len() + FOOTER.len() > MAX_EXTENSIONS_SCRIPT_BYTES {
                break;
            }
            out.push_str(&block);
        }
        if out.len() + FOOTER.len() >= MAX_EXTENSIONS_SCRIPT_BYTES {
            break;
        }
    }

    out.push_str(FOOTER);
    out
}

#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
pub fn build_extensions_init_script() -> String {
    let extras: Vec<(&str, PathBuf)> = discover_awconnect_dirs()
        .into_iter()
        .map(|p| ("awconnect", p))
        .collect();
    build_extensions_init_script_from(&extensions_dir(), &extras, &extensions_state_path())
}

/// Builds the `aither-host/1` (`aither-host-protocol.json`) handshake script for non-private
/// browser tabs. Strictly skips `private` tabs and never exposes raw tokens or `~/.aither/auth.json`
/// metadata to non-allowlisted third-party origins.
#[cfg_attr(not(any(windows, feature = "linux-webview")), allow(dead_code))]
pub fn build_aither_host_init_script(port: u16, profile: &str) -> String {
    if profile.eq_ignore_ascii_case("private") {
        return String::new();
    }
    let auth_meta = read_shared_auth_metadata();
    let identity_json =
        serde_json::to_string(&auth_meta.get("identity").cloned().unwrap_or(Value::Null))
            .unwrap_or_else(|_| "null".to_string());
    let profile_json = serde_json::to_string(profile).unwrap_or_else(|_| "\"human\"".to_string());
    format!(
        r#"(function(){{
  if (window.__aitherHostBridgeInstalled) return;
  window.__aitherHostBridgeInstalled = true;
  var TAB_PROFILE = {profile_json};
  if (TAB_PROFILE === "private" || window.__aitherTabProfile === "private") return;

  var API = "http://127.0.0.1:{port}";
  var PROTOCOL = "aither-host/1";
  var PLANES = ["handshake", "context", "identity", "daemon", "command", "desk"];
  var ALLOW_DAEMON_PATHS = ["/health", "/api/awconnect/status", "/chrome/status", "/os/state", "/commands"];
  var ALLOW_CMDS = ["awsh.open", "browser.open", "terminal.open", "inbox.open", "settings.open", "radial.open"];
  var HOST_IDENTITY = {identity_json};

  function isAllowlistedOrigin() {{
    try {{
      var proto = String(location.protocol || "").toLowerCase();
      var host = String(location.hostname || "").toLowerCase();
      if (proto === "https:") return host === "aitherium.com" || host.endsWith(".aitherium.com");
      if (proto === "http:") return host === "127.0.0.1" || host === "localhost" || host === "::1";
      return false;
    }} catch (_) {{
      return false;
    }}
  }}

  if (!isAllowlistedOrigin()) return;

  window.addEventListener("message", function(event) {{
    if (event.source !== window) return;
    var msg = event.data;
    if (!msg || typeof msg !== "object") return;
    var kind = msg.__aither;
    if (!kind) return;

    if (kind === "os-hello" || kind === "os-ready") {{
      window.postMessage({{
        __aither: "host-hello",
        protocol: PROTOCOL,
        host: "awconnect",
        planes: PLANES.slice(),
        chrome: {{ taskbar: "os" }}
      }}, window.location.origin);
      return;
    }}
    if (kind === "host-hello") {{
      window.postMessage({{
        __aither: "os-hello",
        protocol: PROTOCOL,
        planes: PLANES.slice()
      }}, window.location.origin);
      return;
    }}
    if (kind === "os-identity-request") {{
      window.postMessage({{
        __aither: "os-identity",
        identity: HOST_IDENTITY
      }}, window.location.origin);
      return;
    }}
    if (kind === "os-token-request") {{
      // Never expose raw ~/.aither/auth.json bearer tokens over window.postMessage
      window.postMessage({{
        __aither: "os-token",
        token: null
      }}, window.location.origin);
      return;
    }}
    if (kind === "os-page-context-request") {{
      var ctx = typeof window.__aitherExtractPageContext === "function"
        ? window.__aitherExtractPageContext()
        : {{ url: String(location.href || ""), title: String(document.title || "") }};
      window.postMessage({{
        __aither: "os-page-context",
        context: ctx
      }}, window.location.origin);
      return;
    }}
    if (kind === "os-daemon-call") {{
      var reqId = msg.reqId;
      var path = String(msg.path || "");
      var method = String(msg.method || "GET").toUpperCase();
      if (ALLOW_DAEMON_PATHS.indexOf(path) === -1 || method !== "GET") {{
        window.postMessage({{
          __aither: "os-daemon-result",
          reqId: reqId,
          ok: false,
          status: 403,
          error: "daemon path not allowlisted"
        }}, window.location.origin);
        return;
      }}
      fetch(API + path, {{ method: "GET" }})
        .then(function(r) {{ return r.json().then(function(data) {{ return {{ ok: r.ok, status: r.status, data: data }}; }}); }})
        .then(function(res) {{
          window.postMessage({{
            __aither: "os-daemon-result",
            reqId: reqId,
            ok: res.ok,
            status: res.status,
            data: res.data,
            baseUrl: API
          }}, window.location.origin);
        }})
        .catch(function(err) {{
          window.postMessage({{
            __aither: "os-daemon-result",
            reqId: reqId,
            ok: false,
            status: 0,
            error: String((err && err.message) || err)
          }}, window.location.origin);
        }});
      return;
    }}
    if (kind === "os-command") {{
      var cmdId = String(msg.id || "");
      if (ALLOW_CMDS.indexOf(cmdId) === -1) return;
      if (window.ipc && typeof window.ipc.postMessage === "function") {{
        window.ipc.postMessage(JSON.stringify({{ type: "shell:run", cmd: cmdId, arg: msg.args || null }}));
      }}
      return;
    }}
    if (kind === "portal→ext") {{
      var pReq = msg.reqId;
      var pType = String(msg.type || "");
      if (pType === "aitherconnect-ping") {{
        window.postMessage({{ __aither: "ext→portal", reqId: pReq, response: {{ ok: true, host: "awconnect", protocol: PROTOCOL }} }}, window.location.origin);
      }} else if (pType === "open-panel") {{
        if (window.ipc && typeof window.ipc.postMessage === "function") {{
          window.ipc.postMessage(JSON.stringify({{ type: "browser:ctl", action: "toggle-sidecar" }}));
        }}
        window.postMessage({{ __aither: "ext→portal", reqId: pReq, response: {{ ok: true }} }}, window.location.origin);
      }} else {{
        window.postMessage({{ __aither: "ext→portal", reqId: pReq, response: {{ ok: false, error: "unsupported: " + pType.slice(0, 64) }} }}, window.location.origin);
      }}
    }}
  }});

  window.postMessage({{
    __aither: "host-hello",
    protocol: PROTOCOL,
    host: "awconnect",
    planes: PLANES.slice(),
    chrome: {{ taskbar: "os" }}
  }}, window.location.origin);
  if (HOST_IDENTITY) {{
    window.postMessage({{
      __aither: "os-identity",
      identity: HOST_IDENTITY
    }}, window.location.origin);
  }}
}})();"#
    )
}

pub fn render_extensions_page(port: u16) -> String {
    let nav = browser_engines::aither_nav_html("extensions");
    format!(
        r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser — Extensions</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #07080b; color: #e8edf5; font-family: Inter, "Segoe UI", system-ui, sans-serif;
    padding: 28px 36px; max-width: 1040px; margin: 0 auto;
  }}
  h1 {{ font-size: 20px; font-weight: 700; color: #f8fafc; margin-bottom: 14px; display: flex; align-items: center; gap: 10px; }}
  .nav {{ display: flex; gap: 8px; margin-bottom: 22px; border-bottom: 1px solid #1c2538; padding-bottom: 12px; flex-wrap: wrap; }}
  .nav a {{
    text-decoration: none; color: #94a3b8; font-size: 13px; font-weight: 600;
    padding: 6px 12px; border-radius: 8px; border: 1px solid #1c2538; background: #0c0e13;
  }}
  .nav a.on {{ color: #38bdf8; border-color: rgba(56,189,248,0.55); background: rgba(56,189,248,0.10); }}
  .toolbar {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; flex-wrap: wrap; }}
  .summary {{ font: 12px "JetBrains Mono", Consolas, monospace; color: #94a3b8; }}
  .fallback-bar {{
    background: #0c0e13; border: 1px solid #1c2538; border-radius: 10px; padding: 12px 14px;
    margin-bottom: 14px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
  }}
  .fallback-bar input {{
    flex: 1; min-width: 240px; background: #07080b; color: #e8edf5; border: 1px solid #26324a;
    border-radius: 6px; padding: 7px 10px; font: 12px "JetBrains Mono", Consolas, monospace;
  }}
  .card {{
    background: #0c0e13; border: 1px solid #1c2538; border-radius: 10px; padding: 14px 16px;
    margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }}
  .meta {{ min-width: 0; flex: 1; }}
  .title-row {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .title {{ font-size: 13.5px; font-weight: 600; color: #f1f5f9; }}
  .ver {{ font: 11px "JetBrains Mono", Consolas, monospace; color: #64748b; }}
  .desc {{ font-size: 12.5px; color: #94a3b8; margin-top: 4px; }}
  .path {{ font: 11px "JetBrains Mono", Consolas, monospace; color: #64748b; margin-top: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .chips {{ display: flex; gap: 6px; flex-wrap: wrap; margin-top: 6px; }}
  .chip {{ font: 10.5px "JetBrains Mono", Consolas, monospace; color: #38bdf8; background: rgba(56,189,248,0.08); border: 1px solid rgba(56,189,248,0.28); border-radius: 999px; padding: 2px 8px; }}
  .acts {{ display: flex; gap: 8px; align-items: center; flex-shrink: 0; }}
  button {{
    background: #141925; color: #d8e2f0; border: 1px solid #26324a; border-radius: 6px;
    padding: 6px 11px; font-size: 12px; cursor: pointer;
  }}
  button:hover {{ border-color: #38bdf8; color: #ffffff; }}
  .badge {{ font: 700 10px "JetBrains Mono", Consolas, monospace; padding: 3px 7px; border-radius: 999px; border: 1px solid #26324a; color: #22c55e; border-color: rgba(34,197,94,0.45); }}
  .badge.off {{ color: #94a3b8; border-color: #26324a; }}
  .status {{ font: 11.5px "JetBrains Mono", Consolas, monospace; color: #38bdf8; margin-bottom: 10px; min-height: 16px; }}
</style>
</head>
<body>
<h1>◈ AitherBrowser — Extensions &amp; awconnect</h1>
{nav}
<div id="awconnectCard"></div>
<div class="fallback-bar">
  <input id="chromeUrl" type="url" placeholder="https://... (Full Chrome/Edge fallback with --load-extension awconnect)" />
  <button id="launchChromeBtn">Launch Edge/Chrome + awconnect</button>
</div>
<div class="status" id="statusMsg"></div>
<div class="toolbar">
  <span class="summary" id="summary">Loading…</span>
  <button id="refreshBtn">Refresh</button>
</div>
<div id="root">Loading…</div>
<script>
(() => {{
  const API = "http://127.0.0.1:{port}";
  const root = document.getElementById("root");
  const awconnectCard = document.getElementById("awconnectCard");
  const summary = document.getElementById("summary");
  const statusMsg = document.getElementById("statusMsg");
  const refreshBtn = document.getElementById("refreshBtn");
  const chromeUrl = document.getElementById("chromeUrl");
  const launchChromeBtn = document.getElementById("launchChromeBtn");

  function clearNode(el) {{
    while (el.firstChild) el.removeChild(el.firstChild);
  }}

  async function load() {{
    try {{
      const [data, awc] = await Promise.all([
        fetch(API + "/api/browser/extensions").then((r) => r.json()),
        fetch(API + "/api/awconnect/status").then((r) => r.json()).catch(() => null)
      ]);

      clearNode(awconnectCard);
      if (awc) {{
        const c = document.createElement("div");
        c.className = "card";
        const meta = document.createElement("div");
        meta.className = "meta";
        const tr = document.createElement("div");
        tr.className = "title-row";
        const t = document.createElement("span");
        t.className = "title";
        t.textContent = "awconnect Companion Extension";
        const v = document.createElement("span");
        v.className = "ver";
        const relay = awc.chromeRelay || {{}};
        v.textContent = "v" + (awc.version || "0.0.0") + " · " + (awc.protocol || "aither-host/1")
          + " · Relay: " + (relay.connected ? "CONNECTED" : "STANDBY");
        tr.append(t, v);
        const desc = document.createElement("div");
        desc.className = "desc";
        const ident = awc.auth && awc.auth.identity;
        const identStr = ident && (ident.displayName || ident.username)
          ? ("Signed in as " + (ident.displayName || ident.username))
          : "Local-first mode";
        desc.textContent = identStr + (awc.paired ? " · Paired" : " · Ready for Chrome/Edge --load-extension");
        const pEl = document.createElement("div");
        pEl.className = "path";
        pEl.textContent = awc.path || "C:\\Users\\wzns\\.aither\\awconnect\\current";
        meta.append(tr, desc, pEl);

        const acts = document.createElement("div");
        acts.className = "acts";
        const b = document.createElement("span");
        b.className = "badge" + (awc.installed ? "" : " off");
        b.textContent = awc.installed ? "INSTALLED" : "MISSING";
        acts.appendChild(b);

        const termBtn = document.createElement("button");
        termBtn.textContent = "Open Terminal";
        termBtn.addEventListener("click", async () => {{
          await fetch(API + "/terminal/open", {{ method: "POST", headers: {{ "Content-Type": "application/json" }}, body: JSON.stringify({{ title: "awconnect" }}) }});
          statusMsg.textContent = "Opened terminal.";
        }});
        acts.appendChild(termBtn);
        c.append(meta, acts);
        awconnectCard.appendChild(c);
      }}

      const list = Array.isArray(data.extensions) ? data.extensions : [];
      clearNode(root);
      const dirText = data.extensionsDir ? (" · " + data.extensionsDir) : "";
      summary.textContent = (data.enabledCount || 0) + " / " + list.length + " enabled" + dirText;
      if (!list.length) {{
        const empty = document.createElement("div");
        empty.className = "summary";
        empty.textContent = "No MV3 extensions or .user.js scripts found. Drop unpacked MV3 folders or .user.js files in ~/.aither/browser-extensions/.";
        root.appendChild(empty);
        return;
      }}
      for (const ext of list) {{
        const card = document.createElement("div");
        card.className = "card";

        const meta = document.createElement("div");
        meta.className = "meta";

        const titleRow = document.createElement("div");
        titleRow.className = "title-row";
        const title = document.createElement("span");
        title.className = "title";
        title.textContent = ext.name || ext.id || "Extension";
        const ver = document.createElement("span");
        ver.className = "ver";
        ver.textContent = "v" + String(ext.version || "0.0.0") + " · " + String(ext.content_scripts_count || 0) + " script(s)";
        titleRow.append(title, ver);

        const desc = document.createElement("div");
        desc.className = "desc";
        desc.textContent = ext.description || "MV3 content-script / userscript extension";

        const pathEl = document.createElement("div");
        pathEl.className = "path";
        pathEl.textContent = ext.path || "";

        meta.append(titleRow, desc, pathEl);

        if (Array.isArray(ext.matches) && ext.matches.length) {{
          const chips = document.createElement("div");
          chips.className = "chips";
          for (const pat of ext.matches.slice(0, 6)) {{
            const chip = document.createElement("span");
            chip.className = "chip";
            chip.textContent = String(pat);
            chips.appendChild(chip);
          }}
          meta.appendChild(chips);
        }}

        const acts = document.createElement("div");
        acts.className = "acts";
        const badge = document.createElement("span");
        badge.className = "badge" + (ext.enabled ? "" : " off");
        badge.textContent = ext.enabled ? "ENABLED" : "DISABLED";

        const toggleBtn = document.createElement("button");
        toggleBtn.textContent = ext.enabled ? "Disable" : "Enable";
        toggleBtn.addEventListener("click", async () => {{
          statusMsg.textContent = "Updating " + ext.id + "…";
          await fetch(API + "/api/browser/extensions", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ id: ext.id, enabled: !ext.enabled }})
          }});
          statusMsg.textContent = "Updated " + ext.id + " (applies to new/reloaded tabs).";
          load();
        }});

        acts.append(badge, toggleBtn);
        card.append(meta, acts);
        root.appendChild(card);
      }}
    }} catch (_) {{
      clearNode(root);
      const err = document.createElement("div");
      err.className = "summary";
      err.textContent = "Failed to load extensions.";
      root.appendChild(err);
    }}
  }}

  launchChromeBtn.addEventListener("click", async () => {{
    statusMsg.textContent = "Launching Chromium fallback…";
    try {{
      const resp = await fetch(API + "/api/browser/launch-chromium-ext", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{ url: chromeUrl.value.trim() }})
      }}).then((r) => r.json());
      statusMsg.textContent = resp.ok
        ? ("Launched " + (resp.binary || "Chromium") + (resp.loadedExtension ? " with awconnect" : ""))
        : ("Launch failed: " + (resp.error || "unknown error"));
    }} catch (_) {{
      statusMsg.textContent = "Chromium fallback request failed.";
    }}
  }});

  refreshBtn.addEventListener("click", load);
  load();
}})();
</script>
</body>
</html>"#
    )
}

// ---------------------------------------------------------------------------
// 2. Encrypted Local Passwords & Autofill Vault (~/.aither/browser-vault.json)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct CredentialMeta {
    pub id: String,
    pub origin: String,
    pub username: String,
    pub updated_at: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct VaultRecord {
    id: String,
    origin: String,
    username: String,
    nonce_hex: String,
    ciphertext_hex: String,
    tag_hex: String,
    updated_at: u64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
struct VaultStore {
    #[serde(default = "default_vault_version")]
    version: u32,
    #[serde(default)]
    entries: Vec<VaultRecord>,
}

fn default_vault_version() -> u32 {
    1
}

fn vault_file_path() -> PathBuf {
    aither_home().join("browser-vault.json")
}

fn vault_key_path() -> PathBuf {
    aither_home().join("vault.key")
}

fn load_or_create_vault_key_at(key_path: &Path) -> Result<[u8; 32], String> {
    if let Ok(raw) = fs::read_to_string(key_path) {
        if let Ok(bytes) = hex_decode(raw.trim()) {
            if bytes.len() == 32 {
                let mut key = [0u8; 32];
                key.copy_from_slice(&bytes);
                return Ok(key);
            }
        }
    }
    let fresh = generate_random_bytes(32);
    let mut key = [0u8; 32];
    key.copy_from_slice(&fresh[..32]);
    let hex_key = hex_encode(&key);
    write_private_file(key_path, hex_key.as_bytes())?;
    Ok(key)
}

fn load_vault_store_at(vault_path: &Path) -> VaultStore {
    if let Ok(raw) = fs::read_to_string(vault_path) {
        if let Ok(store) = serde_json::from_str::<VaultStore>(&raw) {
            return store;
        }
    }
    VaultStore {
        version: 1,
        entries: Vec::new(),
    }
}

fn save_vault_store_at(vault_path: &Path, store: &VaultStore) -> Result<(), String> {
    let bytes = serde_json::to_vec_pretty(store)
        .map_err(|e| format!("failed to serialize vault: {e}"))?;
    write_private_file(vault_path, &bytes)
}

fn normalize_origin(raw: &str) -> Result<String, String> {
    let clean = raw.trim();
    if clean.is_empty() || clean.chars().any(|c| c.is_control()) {
        return Err("origin is required".to_string());
    }
    if clean.len() > 256 {
        return Err("origin is too long".to_string());
    }
    if let Some((scheme, rest)) = clean.split_once("://") {
        let s = scheme.to_ascii_lowercase();
        if s != "http" && s != "https" {
            return Err("origin scheme must be http or https".to_string());
        }
        let authority = rest.split(['/', '?', '#']).next().unwrap_or("").trim();
        let host_port = authority.rsplit('@').next().unwrap_or("");
        if host_port.is_empty() {
            return Err("origin host is empty".to_string());
        }
        return Ok(format!("{s}://{}", host_port.to_ascii_lowercase()));
    }
    let host = browser_parity::extract_host(clean);
    if host.is_empty() {
        return Err("invalid origin".to_string());
    }
    Ok(format!("https://{host}"))
}

fn record_to_meta(r: &VaultRecord) -> CredentialMeta {
    CredentialMeta {
        id: r.id.clone(),
        origin: r.origin.clone(),
        username: r.username.clone(),
        updated_at: r.updated_at,
    }
}

fn list_credentials_at(vault_path: &Path) -> Value {
    let store = load_vault_store_at(vault_path);
    let list: Vec<CredentialMeta> = store.entries.iter().map(record_to_meta).collect();
    json!({
        "ok": true,
        "credentials": list,
        "count": list.len(),
    })
}

fn save_credential_at(
    vault_path: &Path,
    key_path: &Path,
    origin: &str,
    username: &str,
    password: &str,
) -> Value {
    let norm_origin = match normalize_origin(origin) {
        Ok(o) => o,
        Err(e) => return json!({ "ok": false, "error": e }),
    };
    let clean_user = username.trim();
    if clean_user.is_empty() || clean_user.chars().any(|c| c.is_control()) {
        return json!({ "ok": false, "error": "username is required" });
    }
    if clean_user.len() > 256 {
        return json!({ "ok": false, "error": "username is too long" });
    }
    if password.is_empty() {
        return json!({ "ok": false, "error": "password is required" });
    }
    if password.len() > 4096 {
        return json!({ "ok": false, "error": "password is too long" });
    }

    let key = match load_or_create_vault_key_at(key_path) {
        Ok(k) => k,
        Err(e) => return json!({ "ok": false, "error": e }),
    };

    let (nonce_hex, ciphertext_hex, tag_hex) =
        encrypt_secret(&key, &norm_origin, clean_user, password);
    let now = now_unix();

    let mut store = load_vault_store_at(vault_path);
    let meta = if let Some(existing) = store
        .entries
        .iter_mut()
        .find(|e| e.origin == norm_origin && e.username == clean_user)
    {
        existing.nonce_hex = nonce_hex;
        existing.ciphertext_hex = ciphertext_hex;
        existing.tag_hex = tag_hex;
        existing.updated_at = now;
        record_to_meta(existing)
    } else {
        if store.entries.len() >= MAX_VAULT_ENTRIES {
            return json!({ "ok": false, "error": "vault entry limit reached" });
        }
        let seq = VAULT_SEQ.fetch_add(1, Ordering::Relaxed);
        let rec = VaultRecord {
            id: format!("cred-{now}-{seq}"),
            origin: norm_origin,
            username: clean_user.to_string(),
            nonce_hex,
            ciphertext_hex,
            tag_hex,
            updated_at: now,
        };
        let meta = record_to_meta(&rec);
        store.entries.insert(0, rec);
        meta
    };

    if let Err(e) = save_vault_store_at(vault_path, &store) {
        return json!({ "ok": false, "error": e });
    }

    json!({
        "ok": true,
        "credential": meta,
        "count": store.entries.len(),
    })
}

fn delete_credential_at(vault_path: &Path, id: &str) -> Value {
    let clean_id = id.trim();
    if clean_id.is_empty() {
        return json!({ "ok": false, "error": "credential id is required" });
    }
    let mut store = load_vault_store_at(vault_path);
    let before = store.entries.len();
    store.entries.retain(|e| e.id != clean_id);
    let deleted = store.entries.len() < before;
    if deleted {
        if let Err(e) = save_vault_store_at(vault_path, &store) {
            return json!({ "ok": false, "error": e });
        }
    }
    json!({
        "ok": true,
        "deleted": deleted,
        "id": clean_id,
        "count": store.entries.len(),
    })
}

fn reveal_credential_at(vault_path: &Path, key_path: &Path, id: &str) -> Value {
    let clean_id = id.trim();
    if clean_id.is_empty() {
        return json!({ "ok": false, "error": "credential id is required" });
    }
    let store = load_vault_store_at(vault_path);
    let Some(rec) = store.entries.iter().find(|e| e.id == clean_id) else {
        return json!({ "ok": false, "error": "credential not found" });
    };
    let key = match load_or_create_vault_key_at(key_path) {
        Ok(k) => k,
        Err(e) => return json!({ "ok": false, "error": e }),
    };
    match decrypt_secret(
        &key,
        &rec.origin,
        &rec.username,
        &rec.nonce_hex,
        &rec.ciphertext_hex,
        &rec.tag_hex,
    ) {
        Ok(password) => json!({
            "ok": true,
            "id": rec.id,
            "origin": rec.origin,
            "username": rec.username,
            "password": password,
            "updated_at": rec.updated_at,
        }),
        Err(e) => json!({ "ok": false, "error": e }),
    }
}

pub fn list_credentials() -> Value {
    list_credentials_at(&vault_file_path())
}

pub fn save_credential(origin: &str, username: &str, password: &str) -> Value {
    save_credential_at(&vault_file_path(), &vault_key_path(), origin, username, password)
}

pub fn delete_credential(id: &str) -> Value {
    delete_credential_at(&vault_file_path(), id)
}

pub fn reveal_credential(id: &str) -> Value {
    reveal_credential_at(&vault_file_path(), &vault_key_path(), id)
}

pub fn render_passwords_page(port: u16) -> String {
    let nav = browser_engines::aither_nav_html("passwords");
    format!(
        r#"<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>AitherBrowser — Passwords Vault</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: #07080b; color: #e8edf5; font-family: Inter, "Segoe UI", system-ui, sans-serif;
    padding: 28px 36px; max-width: 1040px; margin: 0 auto;
  }}
  h1 {{ font-size: 20px; font-weight: 700; color: #f8fafc; margin-bottom: 14px; display: flex; align-items: center; gap: 10px; }}
  .nav {{ display: flex; gap: 8px; margin-bottom: 22px; border-bottom: 1px solid #1c2538; padding-bottom: 12px; flex-wrap: wrap; }}
  .nav a {{
    text-decoration: none; color: #94a3b8; font-size: 13px; font-weight: 600;
    padding: 6px 12px; border-radius: 8px; border: 1px solid #1c2538; background: #0c0e13;
  }}
  .nav a.on {{ color: #38bdf8; border-color: rgba(56,189,248,0.55); background: rgba(56,189,248,0.10); }}
  .notice {{
    background: rgba(56,189,248,0.06); border: 1px solid rgba(56,189,248,0.28); border-radius: 10px;
    padding: 10px 14px; font: 12px "JetBrains Mono", Consolas, monospace; color: #94a3b8; margin-bottom: 16px;
  }}
  .form-card {{
    background: #0c0e13; border: 1px solid #1c2538; border-radius: 10px; padding: 14px 16px;
    margin-bottom: 16px; display: grid; grid-template-columns: 1.2fr 1fr 1fr auto; gap: 8px;
  }}
  .form-card input {{
    background: #07080b; color: #e8edf5; border: 1px solid #26324a; border-radius: 6px;
    padding: 7px 10px; font-size: 12.5px;
  }}
  .toolbar {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px; }}
  .summary {{ font: 12px "JetBrains Mono", Consolas, monospace; color: #94a3b8; }}
  .status {{ font: 11.5px "JetBrains Mono", Consolas, monospace; color: #38bdf8; margin-bottom: 10px; min-height: 16px; }}
  .card {{
    background: #0c0e13; border: 1px solid #1c2538; border-radius: 10px; padding: 14px 16px;
    margin-bottom: 10px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }}
  .meta {{ min-width: 0; flex: 1; }}
  .title {{ font-size: 13.5px; font-weight: 600; color: #f1f5f9; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .sub {{ font: 11.5px "JetBrains Mono", Consolas, monospace; color: #94a3b8; margin-top: 3px; }}
  .secret {{ font: 12px "JetBrains Mono", Consolas, monospace; color: #fbbf24; margin-top: 5px; word-break: break-all; }}
  .acts {{ display: flex; gap: 8px; align-items: center; flex-shrink: 0; }}
  button {{
    background: #141925; color: #d8e2f0; border: 1px solid #26324a; border-radius: 6px;
    padding: 6px 11px; font-size: 12px; cursor: pointer;
  }}
  button:hover {{ border-color: #38bdf8; color: #ffffff; }}
  button.danger:hover {{ border-color: #f87171; color: #f87171; }}
  @media (max-width: 720px) {{ .form-card {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<h1>◈ AitherBrowser — Local Passwords Vault</h1>
{nav}
<div class="notice">
  Encrypted locally with authenticated SHA-256 vault key (~/.aither/vault.key). Passwords are never listed in plaintext or included in cross-device sync bundles.
</div>
<form class="form-card" id="addForm">
  <input id="originIn" type="text" placeholder="https://example.com" required />
  <input id="userIn" type="text" placeholder="username or email" required />
  <input id="passIn" type="password" placeholder="password" required />
  <button type="submit">Save Entry</button>
</form>
<div class="status" id="statusMsg"></div>
<div class="toolbar">
  <span class="summary" id="summary">Loading…</span>
  <button id="refreshBtn" type="button">Refresh</button>
</div>
<div id="root">Loading…</div>
<script>
(() => {{
  const API = "http://127.0.0.1:{port}";
  const root = document.getElementById("root");
  const summary = document.getElementById("summary");
  const statusMsg = document.getElementById("statusMsg");
  const addForm = document.getElementById("addForm");
  const originIn = document.getElementById("originIn");
  const userIn = document.getElementById("userIn");
  const passIn = document.getElementById("passIn");
  const refreshBtn = document.getElementById("refreshBtn");

  function clearNode(el) {{
    while (el.firstChild) el.removeChild(el.firstChild);
  }}

  function fmtTime(ts) {{
    if (!ts) return "";
    try {{ return new Date(ts * 1000).toLocaleString(); }} catch (_) {{ return ""; }}
  }}

  async function load() {{
    try {{
      const data = await fetch(API + "/api/browser/passwords").then((r) => r.json());
      const list = Array.isArray(data.credentials) ? data.credentials : [];
      clearNode(root);
      summary.textContent = list.length + (list.length === 1 ? " saved credential" : " saved credentials");
      if (!list.length) {{
        const empty = document.createElement("div");
        empty.className = "summary";
        empty.textContent = "No saved credentials yet.";
        root.appendChild(empty);
        return;
      }}
      for (const item of list) {{
        const card = document.createElement("div");
        card.className = "card";

        const meta = document.createElement("div");
        meta.className = "meta";

        const title = document.createElement("div");
        title.className = "title";
        title.textContent = item.origin || "";

        const sub = document.createElement("div");
        sub.className = "sub";
        const when = fmtTime(item.updated_at);
        sub.textContent = (item.username || "") + (when ? (" · Updated " + when) : "");

        const secretEl = document.createElement("div");
        secretEl.className = "secret";
        secretEl.textContent = "••••••••••••";

        meta.append(title, sub, secretEl);

        const acts = document.createElement("div");
        acts.className = "acts";

        let revealed = false;
        let hideTimer = null;

        const revealBtn = document.createElement("button");
        revealBtn.type = "button";
        revealBtn.textContent = "Reveal";
        revealBtn.addEventListener("click", async () => {{
          if (revealed) {{
            revealed = false;
            if (hideTimer) clearTimeout(hideTimer);
            secretEl.textContent = "••••••••••••";
            revealBtn.textContent = "Reveal";
            return;
          }}
          const resp = await fetch(API + "/api/browser/passwords/reveal", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ id: item.id }})
          }}).then((r) => r.json());
          if (resp.ok && typeof resp.password === "string") {{
            revealed = true;
            secretEl.textContent = resp.password;
            revealBtn.textContent = "Hide";
            hideTimer = setTimeout(() => {{
              revealed = false;
              secretEl.textContent = "••••••••••••";
              revealBtn.textContent = "Reveal";
            }}, 15000);
          }} else {{
            statusMsg.textContent = "Reveal failed: " + (resp.error || "unknown error");
          }}
        }});

        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.textContent = "Copy";
        copyBtn.addEventListener("click", async () => {{
          const resp = await fetch(API + "/api/browser/passwords/reveal", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ id: item.id }})
          }}).then((r) => r.json());
          if (resp.ok && typeof resp.password === "string" && navigator.clipboard && navigator.clipboard.writeText) {{
            navigator.clipboard.writeText(resp.password).then(() => {{
              copyBtn.textContent = "Copied ✓";
              setTimeout(() => {{ copyBtn.textContent = "Copy"; }}, 1500);
            }}).catch(() => {{}});
          }}
        }});

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "danger";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", async () => {{
          await fetch(API + "/api/browser/passwords/delete", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify({{ id: item.id }})
          }});
          statusMsg.textContent = "Removed entry for " + (item.origin || "");
          load();
        }});

        acts.append(revealBtn, copyBtn, delBtn);
        card.append(meta, acts);
        root.appendChild(card);
      }}
    }} catch (_) {{
      clearNode(root);
      const err = document.createElement("div");
      err.className = "summary";
      err.textContent = "Failed to load saved credentials.";
      root.appendChild(err);
    }}
  }}

  addForm.addEventListener("submit", async (e) => {{
    e.preventDefault();
    statusMsg.textContent = "Encrypting and saving…";
    try {{
      const resp = await fetch(API + "/api/browser/passwords", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{
          origin: originIn.value.trim(),
          username: userIn.value.trim(),
          password: passIn.value
        }})
      }}).then((r) => r.json());
      if (resp.ok) {{
        originIn.value = "";
        userIn.value = "";
        passIn.value = "";
        statusMsg.textContent = "Saved credential to local encrypted vault.";
        load();
      }} else {{
        statusMsg.textContent = "Save failed: " + (resp.error || "unknown error");
      }}
    }} catch (_) {{
      statusMsg.textContent = "Save request failed.";
    }}
  }});

  refreshBtn.addEventListener("click", load);
  load();
}})();
</script>
</body>
</html>"#
    )
}

// ---------------------------------------------------------------------------
// 3. Cross-Device Browser Sync Bundle (Bookmarks + Adblock + Default Engine)
// ---------------------------------------------------------------------------

const SYNC_SCHEMA: &str = "aither-browser-sync-v1";

fn export_sync_bundle_from(lib: &BrowserLibrary, adblock: &AdblockConfig) -> Value {
    json!({
        "ok": true,
        "schema": SYNC_SCHEMA,
        "exported_at": now_unix(),
        "default_engine": lib.default_engine,
        "bookmarks": lib.bookmarks,
        "adblock": {
            "enabled": adblock.enabled,
            "allowlist": adblock.allowlist,
            "custom_blocklist": adblock.custom_blocklist,
        },
        "vault_excluded": true,
    })
}

fn import_sync_bundle_into(
    body: &Value,
    lib: &mut BrowserLibrary,
    adblock: &mut AdblockConfig,
) -> Value {
    let payload = body
        .get("bundle")
        .filter(|v| v.is_object())
        .unwrap_or(body);
    if !payload.is_object() {
        return json!({ "ok": false, "error": "sync bundle must be a JSON object" });
    }

    if let Some(eng) = payload
        .get("default_engine")
        .or_else(|| payload.get("defaultEngine"))
        .and_then(|v| v.as_str())
    {
        match eng.trim().to_ascii_lowercase().as_str() {
            "webview2" => lib.default_engine = "webview2".to_string(),
            "chuzz" => lib.default_engine = "chuzz".to_string(),
            "obscura" => lib.default_engine = "obscura".to_string(),
            _ => {}
        }
    }

    let mut existing_urls: HashSet<String> = lib.bookmarks.iter().map(|b| b.url.clone()).collect();
    let mut bookmarks_added: usize = 0;

    if let Some(arr) = payload.get("bookmarks").and_then(|v| v.as_array()) {
        for item in arr {
            if lib.bookmarks.len() >= MAX_SYNC_BOOKMARKS {
                break;
            }
            let Some(url_raw) = item.get("url").and_then(|v| v.as_str()) else {
                continue;
            };
            let clean_url = url_raw.trim();
            if !browser_engines::is_web_url(clean_url) {
                continue;
            }
            if !existing_urls.insert(clean_url.to_string()) {
                continue;
            }
            let title = item
                .get("title")
                .and_then(|v| v.as_str())
                .map(|s| s.trim())
                .filter(|s| !s.is_empty())
                .unwrap_or(clean_url)
                .chars()
                .take(256)
                .collect();
            let added_at = item
                .get("added_at")
                .and_then(|v| v.as_u64())
                .unwrap_or_else(now_unix);
            lib.bookmarks.push(BookmarkEntry {
                url: clean_url.to_string(),
                title,
                added_at,
            });
            bookmarks_added += 1;
        }
    }

    if let Some(ab) = payload.get("adblock").and_then(|v| v.as_object()) {
        if let Some(enabled) = ab.get("enabled").and_then(|v| v.as_bool()) {
            adblock.enabled = enabled;
        }
        if let Some(allow) = ab.get("allowlist").and_then(|v| v.as_array()) {
            for item in allow {
                if adblock.allowlist.len() >= MAX_SYNC_ADBLOCK_RULES {
                    break;
                }
                if let Some(s) = item.as_str() {
                    let host = browser_parity::extract_host(s);
                    if !host.is_empty() && !adblock.allowlist.contains(&host) {
                        adblock.allowlist.push(host);
                    }
                }
            }
            adblock.allowlist.sort();
            adblock.allowlist.dedup();
        }
        if let Some(custom) = ab
            .get("custom_blocklist")
            .or_else(|| ab.get("customBlocklist"))
            .and_then(|v| v.as_array())
        {
            for item in custom {
                if adblock.custom_blocklist.len() >= MAX_SYNC_ADBLOCK_RULES {
                    break;
                }
                if let Some(s) = item.as_str() {
                    let host = browser_parity::extract_host(s);
                    if !host.is_empty() && !adblock.custom_blocklist.contains(&host) {
                        adblock.custom_blocklist.push(host);
                    }
                }
            }
            adblock.custom_blocklist.sort();
            adblock.custom_blocklist.dedup();
        }
    }

    json!({
        "ok": true,
        "schema": SYNC_SCHEMA,
        "bookmarksAdded": bookmarks_added,
        "totalBookmarks": lib.bookmarks.len(),
        "defaultEngine": lib.default_engine,
        "adblockEnabled": adblock.enabled,
        "allowlistCount": adblock.allowlist.len(),
        "customBlocklistCount": adblock.custom_blocklist.len(),
        "vaultExcluded": true,
    })
}

pub fn export_sync_bundle() -> Value {
    let lib = browser_engines::load_library();
    let adblock = browser_parity::load_adblock();
    export_sync_bundle_from(&lib, &adblock)
}

pub fn import_sync_bundle(body: &Value) -> Value {
    let mut lib = browser_engines::load_library();
    let mut adblock = browser_parity::load_adblock();
    let res = import_sync_bundle_into(body, &mut lib, &mut adblock);
    if res.get("ok").and_then(|v| v.as_bool()).unwrap_or(false) {
        browser_engines::save_library(&lib);
        browser_parity::save_adblock(&adblock);
    }
    res
}

// ---------------------------------------------------------------------------
// 4. Full-Chrome Fallback Helper (Edge / Chrome / Chromium + awconnect)
// ---------------------------------------------------------------------------

fn validate_launch_url(raw: &str) -> Result<Option<String>, String> {
    if raw.chars().any(|c| c.is_control()) {
        return Err("URL contains control characters".to_string());
    }
    let clean = raw.trim();
    if clean.is_empty() {
        return Ok(None);
    }
    if clean.len() > 4096 {
        return Err("URL is too long".to_string());
    }
    if clean.chars().any(|c| c.is_whitespace()) {
        return Err("URL must not contain whitespace".to_string());
    }
    if !browser_engines::is_web_url(clean) {
        return Err("only http:// and https:// URLs are allowed".to_string());
    }
    Ok(Some(clean.to_string()))
}

fn find_chromium_binary() -> Option<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(override_bin) = std::env::var("AWDESK_CHROMIUM_BIN") {
        let trimmed = override_bin.trim();
        if !trimmed.is_empty() {
            let p = PathBuf::from(trimmed);
            #[cfg(windows)]
            let ok = p
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("exe"))
                .unwrap_or(false);
            #[cfg(not(windows))]
            let ok = true;
            if ok {
                candidates.push(p);
            }
        }
    }

    #[cfg(windows)]
    {
        for env_key in ["PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"] {
            if let Ok(base) = std::env::var(env_key) {
                let b = PathBuf::from(base);
                candidates.push(b.join("Microsoft").join("Edge").join("Application").join("msedge.exe"));
                candidates.push(b.join("Google").join("Chrome").join("Application").join("chrome.exe"));
                candidates.push(
                    b.join("BraveSoftware")
                        .join("Brave-Browser")
                        .join("Application")
                        .join("brave.exe"),
                );
            }
        }
    }

    let names: &[&str] = if cfg!(windows) {
        &["msedge.exe", "chrome.exe", "chromium.exe", "brave.exe"]
    } else {
        &[
            "microsoft-edge",
            "microsoft-edge-stable",
            "google-chrome",
            "google-chrome-stable",
            "chromium",
            "chromium-browser",
            "brave-browser",
        ]
    };

    if let Ok(path_env) = std::env::var("PATH") {
        let sep = if cfg!(windows) { ';' } else { ':' };
        for dir in path_env.split(sep).filter(|s| !s.is_empty()) {
            for name in names {
                candidates.push(Path::new(dir).join(name));
            }
        }
    }

    #[cfg(not(windows))]
    {
        for name in names {
            candidates.push(PathBuf::from("/usr/bin").join(name));
            candidates.push(PathBuf::from("/usr/local/bin").join(name));
        }
    }

    candidates.into_iter().find(|p| p.is_file())
}

fn find_unpacked_awconnect() -> Option<PathBuf> {
    let mut dirs = discover_awconnect_dirs();
    dirs.push(extensions_dir().join("awconnect"));
    dirs.into_iter()
        .find(|d| d.is_dir() && d.join("manifest.json").is_file())
}

pub fn launch_chromium_with_extensions(url: &str) -> Value {
    let valid_url = match validate_launch_url(url) {
        Ok(u) => u,
        Err(e) => return json!({ "ok": false, "error": e }),
    };

    let Some(bin) = find_chromium_binary() else {
        return json!({
            "ok": false,
            "error": "No local Edge, Chrome, or Chromium executable found"
        });
    };

    let profile_dir = aither_home()
        .join("browser-profiles")
        .join("chromium-ext");
    if let Err(e) = fs::create_dir_all(&profile_dir) {
        return json!({
            "ok": false,
            "error": format!("failed to prepare Chromium profile dir: {e}")
        });
    }

    let awconnect_dir = find_unpacked_awconnect();
    let mut cmd = Command::new(&bin);
    cmd.arg(format!("--user-data-dir={}", profile_dir.to_string_lossy()))
        .arg("--no-first-run")
        .arg("--no-default-browser-check")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    if let Some(ref ext_dir) = awconnect_dir {
        cmd.arg(format!("--load-extension={}", ext_dir.to_string_lossy()));
    }
    if let Some(ref target) = valid_url {
        cmd.arg(target);
    }

    match cmd.spawn() {
        Ok(child) => json!({
            "ok": true,
            "launched": true,
            "binary": bin.to_string_lossy(),
            "profileDir": profile_dir.to_string_lossy(),
            "loadedExtension": awconnect_dir.as_ref().map(|p| p.to_string_lossy().to_string()),
            "url": valid_url,
            "pid": child.id(),
        }),
        Err(e) => json!({
            "ok": false,
            "error": format!("Chromium fallback launch failed: {e}")
        }),
    }
}

// ---------------------------------------------------------------------------
// 5. Unit Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicU64;

    static TEST_DIR_SEQ: AtomicU64 = AtomicU64::new(1);

    fn temp_test_dir(tag: &str) -> PathBuf {
        let seq = TEST_DIR_SEQ.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!(
            "awdesk-ext-vault-test-{tag}-{}-{seq}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn sha256_and_hmac_nist_rfc_vectors() {
        assert_eq!(
            hex_encode(&sha256(b"")),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            hex_encode(&sha256(b"abc")),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        // RFC 4231 Test Case 2
        assert_eq!(
            hex_encode(&hmac_sha256(b"Jefe", b"what do ya want for nothing?")),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
    }

    #[test]
    fn mv3_manifest_loading_and_path_traversal_rejection() {
        let root = temp_test_dir("mv3");
        let ext_root = root.join("browser-extensions");
        let state_path = root.join("browser-extensions-state.json");
        let ext_dir = ext_root.join("sample-mv3");
        fs::create_dir_all(&ext_dir).unwrap();

        // Secret file outside extension directory that MUST NOT be loaded
        let secret_file = ext_root.join("secret.js");
        fs::write(&secret_file, "window.__LEAKED_SECRET = true;").unwrap();

        // Valid content script inside extension directory
        fs::write(
            ext_dir.join("content.js"),
            "window.__SAMPLE_MV3_OK = true;",
        )
        .unwrap();

        let manifest = json!({
            "manifest_version": 3,
            "name": "Sample MV3",
            "version": "1.2.3",
            "description": "Test MV3 extension",
            "content_scripts": [
                {
                    "matches": ["https://*.example.com/*"],
                    "js": ["content.js", "../secret.js", "/etc/passwd", "..\\secret.js", "C:\\Windows\\win.ini"],
                    "run_at": "document_end"
                }
            ]
        });
        fs::write(
            ext_dir.join("manifest.json"),
            serde_json::to_vec_pretty(&manifest).unwrap(),
        )
        .unwrap();

        // Explicit path traversal resolver assertions
        assert!(resolve_safe_extension_script(&ext_dir, "content.js").is_ok());
        assert!(resolve_safe_extension_script(&ext_dir, "../secret.js").is_err());
        assert!(resolve_safe_extension_script(&ext_dir, "..\\secret.js").is_err());
        assert!(resolve_safe_extension_script(&ext_dir, "/etc/passwd").is_err());
        assert!(resolve_safe_extension_script(&ext_dir, "C:\\Windows\\win.ini").is_err());

        // Symlink escape outside extension root must also be rejected on Unix
        #[cfg(unix)]
        {
            let link_path = ext_dir.join("escape-link.js");
            let _ = std::os::unix::fs::symlink(&secret_file, &link_path);
            assert!(resolve_safe_extension_script(&ext_dir, "escape-link.js").is_err());
        }

        let discovered = discover_extensions_in(&ext_root, &[], &state_path);
        assert_eq!(discovered.len(), 1);
        assert_eq!(discovered[0].info.id, "sample-mv3");
        assert_eq!(discovered[0].info.name, "Sample MV3");
        assert_eq!(discovered[0].info.version, "1.2.3");
        assert_eq!(discovered[0].info.content_scripts_count, 1);
        assert!(discovered[0].info.enabled);

        let compiled = build_extensions_init_script_from(&ext_root, &[], &state_path);
        assert!(compiled.contains("__SAMPLE_MV3_OK"));
        assert!(!compiled.contains("__LEAKED_SECRET"));
        assert!(compiled.len() <= MAX_EXTENSIONS_SCRIPT_BYTES);

        // Toggle disabled -> should not appear in compiled init script
        let toggled = toggle_extension_at(&ext_root, &[], &state_path, "sample-mv3", false);
        assert_eq!(toggled["ok"], true);
        assert_eq!(toggled["enabled"], false);
        let compiled_off = build_extensions_init_script_from(&ext_root, &[], &state_path);
        assert!(compiled_off.is_empty());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn userscript_discovery_and_url_pattern_matching() {
        let root = temp_test_dir("userscript");
        let ext_root = root.join("browser-extensions");
        let state_path = root.join("browser-extensions-state.json");
        fs::create_dir_all(&ext_root).unwrap();

        let script = r#"// ==UserScript==
// @name        Dark GitHub Helper
// @version     2.0.1
// @description Enhances GitHub PR pages
// @match       https://github.com/*
// @include     https://*.aitherium.com/*
// @run-at      document-start
// ==/UserScript==
console.log("dark-gh-active");
"#;
        fs::write(ext_root.join("dark-gh.user.js"), script).unwrap();

        let discovered = discover_extensions_in(&ext_root, &[], &state_path);
        assert_eq!(discovered.len(), 1);
        let info = &discovered[0].info;
        assert_eq!(info.id, "dark-gh");
        assert_eq!(info.name, "Dark GitHub Helper");
        assert_eq!(info.version, "2.0.1");
        assert_eq!(info.content_scripts_count, 1);
        assert_eq!(
            info.matches,
            vec![
                "https://github.com/*".to_string(),
                "https://*.aitherium.com/*".to_string(),
            ]
        );

        assert!(url_matches_pattern("https://github.com/Aitherium/AitherOS", "https://github.com/*"));
        assert!(!url_matches_pattern("http://github.com/Aitherium/AitherOS", "https://github.com/*"));
        assert!(url_matches_pattern("https://app.aitherium.com/one", "https://*.aitherium.com/*"));
        assert!(url_matches_pattern("https://aitherium.com/docs", "https://*.aitherium.com/*"));
        assert!(!url_matches_pattern("https://notaitherium.com/docs", "https://*.aitherium.com/*"));
        assert!(url_matches_pattern("https://example.org/x", "<all_urls>"));
        assert!(!url_matches_pattern("javascript:alert(1)", "<all_urls>"));

        let compiled = build_extensions_init_script_from(&ext_root, &[], &state_path);
        assert!(compiled.contains("dark-gh-active"));
        assert!(compiled.contains("document_start"));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn password_vault_roundtrip_and_zero_leak_in_list() {
        let root = temp_test_dir("vault");
        let vault_path = root.join("browser-vault.json");
        let key_path = root.join("vault.key");

        let secret_pw = "S0vereign!Vault#Pass-9876";
        let saved = save_credential_at(
            &vault_path,
            &key_path,
            "https://App.Aitherium.com/login?next=/one",
            "alice@aitherium.com",
            secret_pw,
        );
        assert_eq!(saved["ok"], true);
        let id = saved["credential"]["id"].as_str().unwrap().to_string();
        assert_eq!(saved["credential"]["origin"], "https://app.aitherium.com");
        assert!(!saved.to_string().contains(secret_pw));

        // Verify disk storage never contains plaintext password
        let raw_disk = fs::read_to_string(&vault_path).unwrap();
        assert!(!raw_disk.contains(secret_pw));

        // Verify Unix 0600 permissions on vault.key and browser-vault.json
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let key_mode = fs::metadata(&key_path).unwrap().permissions().mode() & 0o777;
            assert_eq!(key_mode, 0o600);
            let vault_mode = fs::metadata(&vault_path).unwrap().permissions().mode() & 0o777;
            assert_eq!(vault_mode, 0o600);
        }

        // List view MUST NEVER leak plaintext password or ciphertext
        let listed = list_credentials_at(&vault_path);
        assert_eq!(listed["ok"], true);
        assert_eq!(listed["count"], 1);
        let listed_str = listed.to_string();
        assert!(!listed_str.contains(secret_pw));
        assert!(!listed_str.contains("ciphertext"));
        assert!(!listed_str.contains("nonce"));

        // Explicit reveal returns decrypted password
        let revealed = reveal_credential_at(&vault_path, &key_path, &id);
        assert_eq!(revealed["ok"], true);
        assert_eq!(revealed["password"], secret_pw);
        assert_eq!(revealed["username"], "alice@aitherium.com");
        assert_eq!(revealed["origin"], "https://app.aitherium.com");

        // Tampering with ciphertext must fail HMAC authentication
        let mut store = load_vault_store_at(&vault_path);
        let orig_ct = store.entries[0].ciphertext_hex.clone();
        store.entries[0].ciphertext_hex = "deadbeef".to_string();
        save_vault_store_at(&vault_path, &store).unwrap();
        let tampered = reveal_credential_at(&vault_path, &key_path, &id);
        assert_eq!(tampered["ok"], false);

        // Restoring ciphertext but swapping origin must also fail AAD HMAC authentication
        store.entries[0].ciphertext_hex = orig_ct;
        store.entries[0].origin = "https://evil.example.com".to_string();
        save_vault_store_at(&vault_path, &store).unwrap();
        let swapped = reveal_credential_at(&vault_path, &key_path, &id);
        assert_eq!(swapped["ok"], false);

        // Upsert with same (origin, username) updates in-place without duplicating
        store.entries[0].origin = "https://app.aitherium.com".to_string();
        save_vault_store_at(&vault_path, &store).unwrap();
        let updated = save_credential_at(
            &vault_path,
            &key_path,
            "https://app.aitherium.com",
            "alice@aitherium.com",
            "Rotated!Pass-2026",
        );
        assert_eq!(updated["ok"], true);
        assert_eq!(updated["count"], 1);
        assert_eq!(updated["credential"]["id"], id);
        let rev2 = reveal_credential_at(&vault_path, &key_path, &id);
        assert_eq!(rev2["ok"], true);
        assert_eq!(rev2["password"], "Rotated!Pass-2026");

        // Delete removes entry cleanly
        let deleted = delete_credential_at(&vault_path, &id);
        assert_eq!(deleted["ok"], true);
        assert_eq!(deleted["deleted"], true);
        assert_eq!(deleted["count"], 0);

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn sync_bundle_roundtrip_excludes_vault_and_rejects_unsafe_urls() {
        let mut src_lib = BrowserLibrary::default();
        src_lib.default_engine = "chuzz".to_string();
        src_lib.bookmarks.push(BookmarkEntry {
            url: "https://docs.rs/".to_string(),
            title: "Docs.rs".to_string(),
            added_at: 12345,
        });
        let mut src_adblock = AdblockConfig::default();
        src_adblock.enabled = true;
        src_adblock.allowlist.push("trusted.example.com".to_string());
        src_adblock.custom_blocklist.push("tracker.evil.test".to_string());

        let bundle = export_sync_bundle_from(&src_lib, &src_adblock);
        assert_eq!(bundle["ok"], true);
        assert_eq!(bundle["schema"], SYNC_SCHEMA);
        assert_eq!(bundle["vault_excluded"], true);
        assert!(bundle.get("passwords").is_none());
        assert!(bundle.get("vault").is_none());
        assert!(bundle.get("vault_key").is_none());

        // Inject an unsafe javascript: bookmark to verify import rejects it
        let mut tampered_bundle = bundle.clone();
        tampered_bundle["bookmarks"]
            .as_array_mut()
            .unwrap()
            .push(json!({ "url": "javascript:alert(1)", "title": "XSS" }));

        let mut dst_lib = BrowserLibrary::default();
        let mut dst_adblock = AdblockConfig::default();
        dst_adblock.enabled = false;

        let res = import_sync_bundle_into(&tampered_bundle, &mut dst_lib, &mut dst_adblock);
        assert_eq!(res["ok"], true);
        assert_eq!(res["bookmarksAdded"], 1);
        assert_eq!(dst_lib.default_engine, "chuzz");
        assert!(dst_lib.bookmarks.iter().any(|b| b.url == "https://docs.rs/"));
        assert!(!dst_lib.bookmarks.iter().any(|b| b.url.starts_with("javascript:")));
        assert!(dst_adblock.enabled);
        assert!(dst_adblock.allowlist.contains(&"trusted.example.com".to_string()));
        assert!(dst_adblock.custom_blocklist.contains(&"tracker.evil.test".to_string()));
    }

    #[test]
    fn launch_url_validation_and_zero_innerhtml_pages() {
        assert_eq!(validate_launch_url("").unwrap(), None);
        assert_eq!(
            validate_launch_url("https://chromewebstore.google.com/").unwrap(),
            Some("https://chromewebstore.google.com/".to_string())
        );
        for bad in [
            "javascript:alert(1)",
            "file:///etc/passwd",
            "--remote-debugging-port=9222",
            "https://example.com --evil-flag",
            "https://example.com\n--evil",
            "cmd://calc.exe",
        ] {
            assert!(
                validate_launch_url(bad).is_err(),
                "expected invalid launch URL to fail: {bad:?}"
            );
        }

        let ext_html = render_extensions_page(47931);
        assert!(ext_html.contains("AitherBrowser — Extensions"));
        assert!(ext_html.contains("http://127.0.0.1:47931"));
        assert!(ext_html.contains("/api/browser/extensions"));
        assert!(ext_html.contains("/api/browser/launch-chromium-ext"));
        assert!(ext_html.contains("/api/awconnect/status"));
        assert!(ext_html.contains("/aither-page/start"));
        assert!(!ext_html.contains("innerHTML"));
        assert!(!ext_html.contains("outerHTML"));
        assert!(!ext_html.contains("document.write"));

        let pw_html = render_passwords_page(47931);
        assert!(pw_html.contains("AitherBrowser — Local Passwords Vault"));
        assert!(pw_html.contains("http://127.0.0.1:47931"));
        assert!(pw_html.contains("/api/browser/passwords"));
        assert!(pw_html.contains("/api/browser/passwords/reveal"));
        assert!(pw_html.contains("/api/browser/passwords/delete"));
        assert!(pw_html.contains("/aither-page/start"));
        assert!(!pw_html.contains("innerHTML"));
        assert!(!pw_html.contains("outerHTML"));
        assert!(!pw_html.contains("document.write"));
    }

    #[test]
    fn awconnect_normalizes_awcopilot_and_isolates_auth_and_private_tabs() {
        let root = temp_test_dir("awconnect-norm");
        let ext_root = root.join("browser-extensions");
        let awc_dir = root.join("awconnect");
        let state_path = root.join("browser-extensions-state.json");
        let auth_path = root.join("auth.json");
        fs::create_dir_all(&ext_root).unwrap();
        fs::create_dir_all(&awc_dir).unwrap();

        fs::write(
            awc_dir.join("manifest.json"),
            serde_json::to_vec_pretty(&json!({
                "manifest_version": 3,
                "name": "awcopilot",
                "short_name": "awcopilot",
                "version": "5.2.2",
                "description": "awcopilot for your browser",
                "content_scripts": [{ "matches": ["https://www.aitherium.com/*"], "js": ["bridge.js"] }]
            }))
            .unwrap(),
        )
        .unwrap();
        fs::write(awc_dir.join("bridge.js"), "window.__AWC = 1;").unwrap();

        let extras = [("awconnect", awc_dir)];
        let discovered = discover_extensions_in(&ext_root, &extras, &state_path);
        assert_eq!(discovered.len(), 1);
        assert_eq!(discovered[0].info.id, "awconnect");
        assert_eq!(discovered[0].info.name, "awconnect");
        assert_eq!(discovered[0].info.version, "5.2.2");
        assert!(!discovered[0].info.description.contains("awcopilot"));

        // auth.json metadata extraction must NEVER leak access_token
        fs::write(
            &auth_path,
            serde_json::to_vec_pretty(&json!({
                "version": 1,
                "active_profile": "cloud",
                "active_tenant_id": "tnt_aitherium",
                "profiles": {
                    "cloud": {
                        "access_token": "SECRET_RAW_BEARER_DO_NOT_LEAK",
                        "user": { "username": "wzns", "display_name": "David", "tenant_id": "tnt_aitherium" }
                    }
                }
            }))
            .unwrap(),
        )
        .unwrap();
        let meta = read_shared_auth_metadata_from(&auth_path);
        assert_eq!(meta["loggedIn"], true);
        assert_eq!(meta["hasToken"], true);
        assert_eq!(meta["identity"]["displayName"], "David");
        assert!(!meta.to_string().contains("SECRET_RAW_BEARER_DO_NOT_LEAK"));

        assert!(is_allowlisted_host_origin("https://app.aitherium.com/one"));
        assert!(is_allowlisted_host_origin("https://aitherium.com/"));
        assert!(is_allowlisted_host_origin("http://127.0.0.1:47931/"));
        assert!(!is_allowlisted_host_origin("https://evil.example.com/"));
        assert!(!is_allowlisted_host_origin("http://aitherium.com/"));

        assert!(build_aither_host_init_script(47931, "private").is_empty());
        let host_js = build_aither_host_init_script(47931, "human");
        assert!(host_js.contains("aither-host/1"));
        assert!(host_js.contains("host-hello"));
        assert!(host_js.contains("os-hello"));
        assert!(host_js.contains("isAllowlistedOrigin"));
        assert!(!host_js.contains("SECRET_RAW_BEARER_DO_NOT_LEAK"));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn extensions_init_script_enforces_512kb_cap_and_awconnect_autodiscovery() {
        let root = temp_test_dir("cap");
        let ext_root = root.join("browser-extensions");
        let awconnect_dir = root.join("awconnect-awnix");
        let state_path = root.join("browser-extensions-state.json");
        fs::create_dir_all(&ext_root).unwrap();
        fs::create_dir_all(&awconnect_dir).unwrap();

        // Create 4 large 200 KB userscripts (800 KB total > 512 KB cap)
        let big_payload = format!(
            "// ==UserScript==\n// @name BigScript\n// @match https://example.com/*\n// ==/UserScript==\nvar s = \"{}\";\n",
            "a".repeat(200 * 1024)
        );
        for i in 0..4 {
            fs::write(ext_root.join(format!("big-{i}.user.js")), &big_payload).unwrap();
        }

        // Auto-discovered unpacked awconnect extension
        fs::write(
            awconnect_dir.join("manifest.json"),
            serde_json::to_vec_pretty(&json!({
                "manifest_version": 3,
                "name": "awconnect",
                "version": "1.0.0",
                "content_scripts": [{ "matches": ["<all_urls>"], "js": ["hook.js"] }]
            }))
            .unwrap(),
        )
        .unwrap();
        fs::write(awconnect_dir.join("hook.js"), "window.__AWCONNECT_HOOK = 1;").unwrap();

        let extras = [("awconnect", awconnect_dir)];
        let discovered = discover_extensions_in(&ext_root, &extras, &state_path);
        assert!(discovered.iter().any(|e| e.info.id == "awconnect"));

        let compiled = build_extensions_init_script_from(&ext_root, &extras, &state_path);
        assert!(!compiled.is_empty());
        assert!(compiled.len() <= MAX_EXTENSIONS_SCRIPT_BYTES);
        assert!(compiled.ends_with("})();\n"));
        assert!(compiled.contains("__AWCONNECT_HOOK"));
        assert!(compiled.contains(
            r"/^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d+)?\/(aither-page|pins-board|oobe|avatar|capture|desk|dock|radial|api)(\/|$|\?|#)/i"
        ));

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn internal_daemon_pages_blocked_from_extension_injection() {
        for blocked in [
            "http://127.0.0.1:47931/aither-page/passwords",
            "http://127.0.0.1:47931/pins-board",
            "http://127.0.0.1:47931/pins-board?tab=1",
            "http://localhost:47931/oobe",
            "http://[::1]:47931/oobe#step2",
            "http://127.0.0.1:47931/avatar",
            "http://127.0.0.1:47931/capture",
            "http://127.0.0.1:47931/desk",
            "http://127.0.0.1:47931/dock",
            "http://127.0.0.1:47931/radial",
            "http://127.0.0.1:47931/api/browser/passwords/reveal",
            "http://[::1]:47931/api/browser/passwords",
        ] {
            assert!(
                !url_matches_pattern(blocked, "<all_urls>"),
                "expected internal daemon URL to be blocked: {blocked}"
            );
            assert!(
                !url_matches_pattern(blocked, "*://*/*"),
                "expected internal daemon URL to be blocked: {blocked}"
            );
        }

        // Normal local dev servers and public sites remain matchable
        assert!(url_matches_pattern("http://localhost:5173/dashboard", "<all_urls>"));
        assert!(url_matches_pattern("http://127.0.0.1:3000/home", "<all_urls>"));
        assert!(url_matches_pattern("https://example.com/api/v1", "<all_urls>"));
    }
}
