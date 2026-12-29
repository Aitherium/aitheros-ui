/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Workspace Productivity Tools, Native Recorder, `<50ms` Voice Command Router & First-Boot OOBE
//! (`awdesk-shell` v0.8.0):
//!
//! 1. **Clipboard History & OS Sync** (`~/.aither/clipboard-history.json`, capped at 50 entries,
//!    64 KB max per entry):
//!    - [`ClipboardEntry`], [`load_clipboard_history`], [`push_clipboard_text`],
//!      [`clear_clipboard_history`], [`read_os_clipboard`], [`write_os_clipboard`].
//! 2. **Desktop Pins & Scratchpad Boards** (`~/.aither/pins.json`, `~/.aither/boards.json`):
//!    - [`PinItem`], [`BoardItem`], [`list_pins`], [`add_pin`], [`remove_pin`],
//!      [`list_boards`], [`save_board`], [`delete_board`], [`AITHER_PINS_BOARD_HTML`].
//! 3. **Native Screen Recorder** (`RecorderState`, `Arc<Mutex<RecorderInner>>`):
//!    - [`RecorderInner`], [`RecorderState`], [`new_recorder_state`], [`recording_status`],
//!      [`start_recording`], [`stop_recording`].
//! 4. **Deterministic `<50ms` Voice Command Router**:
//!    - [`route_voice_transcript`].
//! 5. **First-Boot OOBE Surface** (`~/.aither/oobe-done.json`):
//!    - [`OobeConfig`], [`oobe_status`], [`complete_oobe`], [`AITHER_OOBE_HTML`].

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[allow(dead_code)]
pub const CLIPBOARD_MAX_ENTRIES: usize = 50;
#[allow(dead_code)]
pub const CLIPBOARD_MAX_ENTRY_BYTES: usize = 64 * 1024;
#[allow(dead_code)]
pub const PINS_MAX_ENTRIES: usize = 200;
#[allow(dead_code)]
pub const BOARDS_MAX_ENTRIES: usize = 100;
#[allow(dead_code)]
pub const BOARD_MAX_MARKDOWN_BYTES: usize = 256 * 1024;

static NEXT_SEQ: AtomicU64 = AtomicU64::new(1);

fn now_unix() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn now_unix_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0)
}

fn next_id(prefix: &str) -> String {
    let seq = NEXT_SEQ.fetch_add(1, Ordering::Relaxed);
    format!("{prefix}-{}-{seq}", now_unix_ms())
}

fn aither_home() -> PathBuf {
    let base = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_else(|_| ".".to_string());
    let dir = PathBuf::from(base).join(".aither");
    let _ = fs::create_dir_all(&dir);
    dir
}

fn videos_recordings_dir() -> PathBuf {
    let base = std::env::var("USERPROFILE")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_else(|_| ".".to_string());
    let dir = PathBuf::from(base)
        .join("Videos")
        .join("AitherRecordings");
    let _ = fs::create_dir_all(&dir);
    dir
}

fn truncate_utf8_bytes(s: &str, max_bytes: usize) -> &str {
    if s.len() <= max_bytes {
        return s;
    }
    let mut end = max_bytes;
    while end > 0 && !s.is_char_boundary(end) {
        end -= 1;
    }
    &s[..end]
}

fn write_json_file<T: Serialize>(path: &Path, value: &T) -> bool {
    if let Some(parent) = path.parent() {
        if fs::create_dir_all(parent).is_err() {
            return false;
        }
    }
    match serde_json::to_string_pretty(value) {
        Ok(raw) => fs::write(path, raw).is_ok(),
        Err(_) => false,
    }
}

// ===========================================================================
// 1. Clipboard History & OS Sync (~/.aither/clipboard-history.json)
// ===========================================================================

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ClipboardEntry {
    pub id: String,
    pub text: String,
    pub preview: String,
    pub copied_at: u64,
}

fn clipboard_history_path() -> PathBuf {
    aither_home().join("clipboard-history.json")
}

fn build_preview(text: &str) -> String {
    let collapsed = text
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    let mut out = String::new();
    let mut count = 0usize;
    for ch in collapsed.chars() {
        if count >= 120 {
            out.push_str("...");
            break;
        }
        out.push(ch);
        count += 1;
    }
    out
}

fn load_clipboard_history_at(path: &Path) -> Vec<ClipboardEntry> {
    let Ok(raw) = fs::read_to_string(path) else {
        return Vec::new();
    };
    let mut entries = serde_json::from_str::<Vec<ClipboardEntry>>(&raw).unwrap_or_default();
    entries.truncate(CLIPBOARD_MAX_ENTRIES);
    entries
}

fn push_clipboard_text_at(path: &Path, text: &str) -> Value {
    if text.trim().is_empty() {
        return json!({
            "ok": false,
            "error": "empty_clipboard_text",
        });
    }

    let clean = text.replace('\0', "");
    let truncated = clean.len() > CLIPBOARD_MAX_ENTRY_BYTES;
    let capped = truncate_utf8_bytes(&clean, CLIPBOARD_MAX_ENTRY_BYTES).to_string();
    let preview = build_preview(&capped);

    let mut entries = load_clipboard_history_at(path);
    entries.retain(|e| e.text != capped);

    let entry = ClipboardEntry {
        id: next_id("clip"),
        text: capped,
        preview,
        copied_at: now_unix(),
    };
    entries.insert(0, entry.clone());
    entries.truncate(CLIPBOARD_MAX_ENTRIES);

    let saved = write_json_file(path, &entries);
    json!({
        "ok": saved,
        "truncated": truncated,
        "entry": entry,
        "count": entries.len(),
        "entries": entries,
    })
}

fn clear_clipboard_history_at(path: &Path) -> Value {
    let empty: Vec<ClipboardEntry> = Vec::new();
    let saved = write_json_file(path, &empty);
    json!({
        "ok": saved,
        "count": 0,
        "entries": empty,
    })
}

/// Load persisted clipboard history from `~/.aither/clipboard-history.json` (max 50 entries).
pub fn load_clipboard_history() -> Vec<ClipboardEntry> {
    load_clipboard_history_at(&clipboard_history_path())
}

/// Push text into clipboard history (deduplicated, capped at 50 entries and 64 KB per entry).
pub fn push_clipboard_text(text: &str) -> Value {
    push_clipboard_text_at(&clipboard_history_path(), text)
}

/// Clear all persisted clipboard history entries.
pub fn clear_clipboard_history() -> Value {
    clear_clipboard_history_at(&clipboard_history_path())
}

/// Read the current OS clipboard text safely (never interpolates shell arguments).
/// Uses PowerShell `Get-Clipboard -Raw` on Windows and `wl-paste` (with `xclip`/`xsel` fallback) on Linux.
#[allow(dead_code)]
pub fn read_os_clipboard() -> Option<String> {
    #[cfg(windows)]
    {
        let mut cmd = Command::new("powershell.exe");
        cmd.args([
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Get-Clipboard -Raw",
        ]);
        cmd.stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        cmd.creation_flags(CREATE_NO_WINDOW);
        let out = cmd.output().ok()?;
        if !out.status.success() {
            return None;
        }
        let s = String::from_utf8_lossy(&out.stdout)
            .trim_end_matches(&['\r', '\n'][..])
            .to_string();
        if s.is_empty() {
            return None;
        }
        Some(truncate_utf8_bytes(&s, CLIPBOARD_MAX_ENTRY_BYTES).to_string())
    }

    #[cfg(not(windows))]
    {
        let candidates: &[(&str, &[&str])] = &[
            ("wl-paste", &["--no-newline"]),
            ("xclip", &["-o", "-selection", "clipboard"]),
            ("xsel", &["--clipboard", "--output"]),
        ];
        for (bin, args) in candidates {
            let Ok(out) = Command::new(bin)
                .args(*args)
                .stdin(Stdio::null())
                .stdout(Stdio::piped())
                .stderr(Stdio::null())
                .output()
            else {
                continue;
            };
            if out.status.success() {
                let s = String::from_utf8_lossy(&out.stdout).to_string();
                if !s.is_empty() {
                    return Some(truncate_utf8_bytes(&s, CLIPBOARD_MAX_ENTRY_BYTES).to_string());
                }
            }
        }
        None
    }
}

/// Write text into the OS clipboard safely via stdin piping (NEVER interpolates text into a command string).
/// Uses PowerShell `Set-Clipboard` reading `[System.Console]::In.ReadToEnd()` on Windows,
/// and `wl-copy` (with `xclip`/`xsel` fallback) on Linux.
#[allow(dead_code)]
pub fn write_os_clipboard(text: &str) -> bool {
    let clean = text.replace('\0', "");
    let capped = truncate_utf8_bytes(&clean, CLIPBOARD_MAX_ENTRY_BYTES);

    #[cfg(windows)]
    {
        let mut cmd = Command::new("powershell.exe");
        cmd.args([
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; [System.Console]::In.ReadToEnd() | Set-Clipboard",
        ]);
        cmd.stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        cmd.creation_flags(CREATE_NO_WINDOW);
        let Ok(mut child) = cmd.spawn() else {
            return false;
        };
        if let Some(mut stdin) = child.stdin.take() {
            if stdin.write_all(capped.as_bytes()).is_err() {
                let _ = child.kill();
                let _ = child.wait();
                return false;
            }
        }
        child.wait().map(|s| s.success()).unwrap_or(false)
    }

    #[cfg(not(windows))]
    {
        let candidates: &[(&str, &[&str])] = &[
            ("wl-copy", &[]),
            ("xclip", &["-i", "-selection", "clipboard"]),
            ("xsel", &["--clipboard", "--input"]),
        ];
        for (bin, args) in candidates {
            let Ok(mut child) = Command::new(bin)
                .args(*args)
                .stdin(Stdio::piped())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
            else {
                continue;
            };
            let wrote = if let Some(mut stdin) = child.stdin.take() {
                stdin.write_all(capped.as_bytes()).is_ok()
            } else {
                false
            };
            if !wrote {
                let _ = child.kill();
                let _ = child.wait();
                continue;
            }
            if child.wait().map(|s| s.success()).unwrap_or(false) {
                return true;
            }
        }
        false
    }
}

// ===========================================================================
// 2. Desktop Pins & Scratchpad Boards (~/.aither/pins.json, ~/.aither/boards.json)
// ===========================================================================

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct PinItem {
    pub id: String,
    pub kind: String,
    pub title: String,
    pub target: String,
    pub created_at: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BoardItem {
    pub id: String,
    pub title: String,
    pub markdown: String,
    pub updated_at: u64,
}

fn pins_path() -> PathBuf {
    aither_home().join("pins.json")
}

fn boards_path() -> PathBuf {
    aither_home().join("boards.json")
}

fn is_safe_pin_url(raw: &str) -> bool {
    let s = raw.trim();
    if s.is_empty() || s.len() > 2048 {
        return false;
    }
    if s.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return false;
    }
    let lower = s.to_ascii_lowercase();
    if !(lower.starts_with("http://")
        || lower.starts_with("https://")
        || lower.starts_with("aither://"))
    {
        return false;
    }
    // Must have a non-empty host/authority after scheme
    let after = if let Some(rest) = lower.strip_prefix("https://") {
        rest
    } else if let Some(rest) = lower.strip_prefix("http://") {
        rest
    } else if let Some(rest) = lower.strip_prefix("aither://") {
        rest
    } else {
        ""
    };
    !after.is_empty() && !after.starts_with('/')
}

fn is_safe_pin_app_target(raw: &str) -> bool {
    let s = raw.trim();
    if s.is_empty() || s.len() > 256 {
        return false;
    }
    if s.contains("..") {
        return false;
    }
    const FORBIDDEN: &[char] = &[';', '|', '&', '`', '$', '<', '>', '\n', '\r', '\0', '"', '\''];
    !s.chars().any(|c| c.is_control() || FORBIDDEN.contains(&c))
}

fn sanitize_single_line(raw: &str, max_chars: usize) -> String {
    raw.chars()
        .filter(|c| !c.is_control())
        .take(max_chars)
        .collect::<String>()
        .trim()
        .to_string()
}

fn sanitize_board_id(raw: &str) -> String {
    raw.trim()
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
        .take(64)
        .collect()
}

fn load_pins_at(path: &Path) -> Vec<PinItem> {
    let Ok(raw) = fs::read_to_string(path) else {
        return Vec::new();
    };
    let mut pins = serde_json::from_str::<Vec<PinItem>>(&raw).unwrap_or_default();
    pins.truncate(PINS_MAX_ENTRIES);
    pins
}

fn list_pins_at(path: &Path) -> Value {
    let pins = load_pins_at(path);
    json!({
        "ok": true,
        "count": pins.len(),
        "pins": pins,
    })
}

fn add_pin_at(path: &Path, kind: &str, title: &str, target: &str) -> Value {
    let norm_kind = match kind.trim().to_ascii_lowercase().as_str() {
        "url" => "url",
        "note" => "note",
        "app" => "app",
        _ => {
            return json!({
                "ok": false,
                "error": "invalid_pin_kind",
            });
        }
    };

    let clean_target = match norm_kind {
        "url" => {
            let t = target.trim();
            if !is_safe_pin_url(t) {
                return json!({
                    "ok": false,
                    "error": "invalid_pin_url",
                });
            }
            t.to_string()
        }
        "app" => {
            let t = target.trim();
            if !is_safe_pin_app_target(t) {
                return json!({
                    "ok": false,
                    "error": "invalid_pin_app_target",
                });
            }
            t.to_string()
        }
        "note" => {
            let t = target.replace('\0', "");
            let trimmed = t.trim();
            if trimmed.is_empty() && title.trim().is_empty() {
                return json!({
                    "ok": false,
                    "error": "empty_pin_note",
                });
            }
            truncate_utf8_bytes(trimmed, 4096).to_string()
        }
        _ => unreachable!(),
    };

    let mut clean_title = sanitize_single_line(title, 160);
    if clean_title.is_empty() {
        clean_title = sanitize_single_line(&clean_target, 80);
    }
    if clean_title.is_empty() {
        return json!({
            "ok": false,
            "error": "empty_pin_title",
        });
    }

    let mut pins = load_pins_at(path);
    let pin = PinItem {
        id: next_id("pin"),
        kind: norm_kind.to_string(),
        title: clean_title,
        target: clean_target,
        created_at: now_unix(),
    };
    pins.insert(0, pin.clone());
    pins.truncate(PINS_MAX_ENTRIES);

    let saved = write_json_file(path, &pins);
    json!({
        "ok": saved,
        "pin": pin,
        "count": pins.len(),
        "pins": pins,
    })
}

fn remove_pin_at(path: &Path, id: &str) -> Value {
    let clean_id = id.trim();
    if clean_id.is_empty() {
        return json!({
            "ok": false,
            "error": "missing_pin_id",
        });
    }
    let mut pins = load_pins_at(path);
    let before = pins.len();
    pins.retain(|p| p.id != clean_id);
    let removed = pins.len() < before;
    let saved = write_json_file(path, &pins);
    json!({
        "ok": saved,
        "removed": removed,
        "id": clean_id,
        "count": pins.len(),
        "pins": pins,
    })
}

fn load_boards_at(path: &Path) -> Vec<BoardItem> {
    let Ok(raw) = fs::read_to_string(path) else {
        return Vec::new();
    };
    let mut boards = serde_json::from_str::<Vec<BoardItem>>(&raw).unwrap_or_default();
    boards.sort_by(|a, b| b.updated_at.cmp(&a.updated_at).then_with(|| a.id.cmp(&b.id)));
    boards.truncate(BOARDS_MAX_ENTRIES);
    boards
}

fn list_boards_at(path: &Path) -> Value {
    let boards = load_boards_at(path);
    json!({
        "ok": true,
        "count": boards.len(),
        "boards": boards,
    })
}

fn save_board_at(path: &Path, id: &str, title: &str, markdown: &str) -> Value {
    let mut clean_title = sanitize_single_line(title, 160);
    if clean_title.is_empty() {
        clean_title = "Untitled Board".to_string();
    }
    let clean_md_owned = markdown.replace('\0', "");
    let clean_md = truncate_utf8_bytes(&clean_md_owned, BOARD_MAX_MARKDOWN_BYTES).to_string();

    let requested_id = sanitize_board_id(id);
    let final_id = if requested_id.is_empty() {
        next_id("board")
    } else {
        requested_id
    };

    let mut boards = load_boards_at(path);
    let ts = now_unix();
    let item = BoardItem {
        id: final_id.clone(),
        title: clean_title,
        markdown: clean_md,
        updated_at: ts,
    };

    if let Some(existing) = boards.iter_mut().find(|b| b.id == final_id) {
        *existing = item.clone();
    } else {
        boards.insert(0, item.clone());
    }
    boards.sort_by(|a, b| b.updated_at.cmp(&a.updated_at).then_with(|| a.id.cmp(&b.id)));
    boards.truncate(BOARDS_MAX_ENTRIES);

    let saved = write_json_file(path, &boards);
    json!({
        "ok": saved,
        "board": item,
        "count": boards.len(),
        "boards": boards,
    })
}

fn delete_board_at(path: &Path, id: &str) -> Value {
    let clean_id = id.trim();
    if clean_id.is_empty() {
        return json!({
            "ok": false,
            "error": "missing_board_id",
        });
    }
    let mut boards = load_boards_at(path);
    let before = boards.len();
    boards.retain(|b| b.id != clean_id);
    let deleted = boards.len() < before;
    let saved = write_json_file(path, &boards);
    json!({
        "ok": saved,
        "deleted": deleted,
        "id": clean_id,
        "count": boards.len(),
        "boards": boards,
    })
}

/// List all Desktop Pins stored in `~/.aither/pins.json`.
pub fn list_pins() -> Value {
    list_pins_at(&pins_path())
}

/// Add a validated Desktop Pin (`kind`: `"url"` | `"note"` | `"app"`) to `~/.aither/pins.json`.
pub fn add_pin(kind: &str, title: &str, target: &str) -> Value {
    add_pin_at(&pins_path(), kind, title, target)
}

/// Remove a Desktop Pin by `id`.
pub fn remove_pin(id: &str) -> Value {
    remove_pin_at(&pins_path(), id)
}

/// List all Markdown Scratchpad Boards stored in `~/.aither/boards.json`.
pub fn list_boards() -> Value {
    list_boards_at(&boards_path())
}

/// Create or update a Markdown Scratchpad Board in `~/.aither/boards.json`.
pub fn save_board(id: &str, title: &str, markdown: &str) -> Value {
    save_board_at(&boards_path(), id, title, markdown)
}

/// Delete a Scratchpad Board by `id`.
pub fn delete_board(id: &str) -> Value {
    delete_board_at(&boards_path(), id)
}

// ===========================================================================
// 3. Native Screen Recorder (RecorderState = Arc<Mutex<RecorderInner>>)
// ===========================================================================

#[derive(Debug, Default)]
pub struct RecorderInner {
    pub recording: bool,
    pub mode: String,
    pub output_path: Option<PathBuf>,
    pub started_at: u64,
    pub pid: Option<u32>,
    pub backend: String,
    pub child: Option<Child>,
    pub last_file: Option<PathBuf>,
    pub last_bytes: u64,
}

pub type RecorderState = Arc<Mutex<RecorderInner>>;

#[allow(dead_code)]
pub fn new_recorder_state() -> RecorderState {
    Arc::new(Mutex::new(RecorderInner::default()))
}

fn normalize_recording_mode(mode: &str) -> &'static str {
    match mode.trim().to_ascii_lowercase().as_str() {
        "region" | "area" => "region",
        "window" => "window",
        _ => "screen",
    }
}

fn find_in_path(bin: &str) -> Option<PathBuf> {
    let path_var = std::env::var_os("PATH")?;
    for dir in std::env::split_paths(&path_var) {
        let candidate = dir.join(bin);
        if candidate.is_file() {
            return Some(candidate);
        }
        #[cfg(windows)]
        {
            if !bin.to_ascii_lowercase().ends_with(".exe") {
                let exe = dir.join(format!("{bin}.exe"));
                if exe.is_file() {
                    return Some(exe);
                }
            }
        }
    }
    None
}

#[cfg(not(windows))]
fn sanitize_x11_display(raw: &str) -> String {
    let s = raw.trim();
    if !s.is_empty()
        && s.len() <= 32
        && s.starts_with(':')
        && s.chars().all(|c| c.is_ascii_digit() || c == ':' || c == '.')
    {
        s.to_string()
    } else {
        ":0.0".to_string()
    }
}

fn refresh_recorder_child(inner: &mut RecorderInner) {
    if let Some(ref mut child) = inner.child {
        if let Ok(Some(_status)) = child.try_wait() {
            inner.recording = false;
            inner.pid = None;
            inner.child = None;
            if let Some(path) = inner.output_path.take() {
                inner.last_bytes = fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
                inner.last_file = Some(path);
            }
        }
    }
}

/// Return current screen recorder status JSON.
pub fn recording_status(rec: &RecorderState) -> Value {
    let Ok(mut inner) = rec.lock() else {
        return json!({
            "ok": false,
            "recording": false,
            "paused": false,
            "state": "error",
            "error": "recorder_lock_poisoned",
        });
    };
    refresh_recorder_child(&mut inner);
    let elapsed = if inner.recording && inner.started_at > 0 {
        now_unix().saturating_sub(inner.started_at)
    } else {
        0
    };
    json!({
        "ok": true,
        "recording": inner.recording,
        "paused": false,
        "state": if inner.recording { "recording" } else { "idle" },
        "mode": if inner.mode.is_empty() { "screen" } else { inner.mode.as_str() },
        "pid": inner.pid,
        "backend": inner.backend,
        "file": inner.output_path.as_ref().map(|p| p.to_string_lossy().to_string()),
        "startedAt": inner.started_at,
        "elapsedSecs": elapsed,
        "lastFile": inner.last_file.as_ref().map(|p| p.to_string_lossy().to_string()),
        "lastBytes": inner.last_bytes,
    })
}

/// Start native screen recording writing to `~/Videos/AitherRecordings/rec-<ts>.mp4`.
/// Returns an honest `{ ok: false, error: "ffmpeg not found in PATH" }` when no recorder binary exists.
pub fn start_recording(rec: &RecorderState, mode: &str) -> Value {
    let norm_mode = normalize_recording_mode(mode);
    let Ok(mut inner) = rec.lock() else {
        return json!({
            "ok": false,
            "recording": false,
            "error": "recorder_lock_poisoned",
        });
    };
    refresh_recorder_child(&mut inner);
    if inner.recording {
        return json!({
            "ok": false,
            "recording": true,
            "state": "recording",
            "error": "already_recording",
            "pid": inner.pid,
            "file": inner.output_path.as_ref().map(|p| p.to_string_lossy().to_string()),
        });
    }

    let out_dir = videos_recordings_dir();
    let ts = now_unix();
    let out_path = out_dir.join(format!("rec-{ts}.mp4"));
    let out_str = out_path.to_string_lossy().to_string();

    #[cfg(windows)]
    let spawn_res: Result<(Child, &'static str), String> = {
        if let Some(ffmpeg_bin) = find_in_path("ffmpeg") {
            let mut cmd = Command::new(ffmpeg_bin);
            cmd.args([
                "-y",
                "-f",
                "gdigrab",
                "-framerate",
                "30",
                "-i",
                "desktop",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                &out_str,
            ]);
            cmd.stdin(Stdio::piped())
                .stdout(Stdio::null())
                .stderr(Stdio::null());
            cmd.creation_flags(CREATE_NO_WINDOW);
            cmd.spawn()
                .map(|c| (c, "ffmpeg-gdigrab"))
                .map_err(|e| format!("failed to spawn ffmpeg: {e}"))
        } else {
            Err("ffmpeg not found in PATH".to_string())
        }
    };

    #[cfg(not(windows))]
    let spawn_res: Result<(Child, &'static str), String> = {
        let has_wayland = std::env::var("WAYLAND_DISPLAY")
            .map(|v| !v.trim().is_empty())
            .unwrap_or(false);
        if has_wayland {
            if let Some(wf_bin) = find_in_path("wf-recorder") {
                Command::new(wf_bin)
                    .args(["-f", &out_str])
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .spawn()
                    .map(|c| (c, "wf-recorder"))
                    .map_err(|e| format!("failed to spawn wf-recorder: {e}"))
            } else if let Some(ffmpeg_bin) = find_in_path("ffmpeg") {
                let disp = sanitize_x11_display(
                    &std::env::var("DISPLAY").unwrap_or_else(|_| ":0.0".to_string()),
                );
                Command::new(ffmpeg_bin)
                    .args([
                        "-y",
                        "-f",
                        "x11grab",
                        "-framerate",
                        "30",
                        "-i",
                        &disp,
                        "-c:v",
                        "libx264",
                        "-preset",
                        "ultrafast",
                        "-pix_fmt",
                        "yuv420p",
                        "-movflags",
                        "+faststart",
                        &out_str,
                    ])
                    .stdin(Stdio::piped())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .spawn()
                    .map(|c| (c, "ffmpeg-x11grab"))
                    .map_err(|e| format!("failed to spawn ffmpeg: {e}"))
            } else {
                Err("ffmpeg not found in PATH".to_string())
            }
        } else if let Some(ffmpeg_bin) = find_in_path("ffmpeg") {
            let disp = sanitize_x11_display(
                &std::env::var("DISPLAY").unwrap_or_else(|_| ":0.0".to_string()),
            );
            Command::new(ffmpeg_bin)
                .args([
                    "-y",
                    "-f",
                    "x11grab",
                    "-framerate",
                    "30",
                    "-i",
                    &disp,
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    &out_str,
                ])
                .stdin(Stdio::piped())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .map(|c| (c, "ffmpeg-x11grab"))
                .map_err(|e| format!("failed to spawn ffmpeg: {e}"))
        } else {
            Err("ffmpeg not found in PATH".to_string())
        }
    };

    match spawn_res {
        Ok((child, backend)) => {
            let pid = child.id();
            inner.recording = true;
            inner.mode = norm_mode.to_string();
            inner.output_path = Some(out_path);
            inner.started_at = ts;
            inner.pid = Some(pid);
            inner.backend = backend.to_string();
            inner.child = Some(child);
            json!({
                "ok": true,
                "recording": true,
                "state": "recording",
                "mode": norm_mode,
                "backend": backend,
                "pid": pid,
                "file": out_str,
                "startedAt": ts,
            })
        }
        Err(err) => json!({
            "ok": false,
            "recording": false,
            "state": "idle",
            "error": err,
        }),
    }
}

/// Cleanly stop an active screen recording and return the output file path and byte size.
pub fn stop_recording(rec: &RecorderState) -> Value {
    let Ok(mut inner) = rec.lock() else {
        return json!({
            "ok": false,
            "recording": false,
            "error": "recorder_lock_poisoned",
        });
    };
    refresh_recorder_child(&mut inner);
    if !inner.recording && inner.child.is_none() {
        return json!({
            "ok": false,
            "recording": false,
            "state": "idle",
            "error": "not_recording",
            "file": inner.last_file.as_ref().map(|p| p.to_string_lossy().to_string()),
            "bytes": inner.last_bytes,
        });
    }

    let started_at = inner.started_at;
    let out_path = inner.output_path.take();
    let backend = inner.backend.clone();

    if let Some(mut child) = inner.child.take() {
        // Attempt graceful finalization so MP4 moov atom is written cleanly
        if let Some(mut stdin) = child.stdin.take() {
            let _ = stdin.write_all(b"q\n");
            let _ = stdin.flush();
        } else {
            #[cfg(not(windows))]
            if backend == "wf-recorder" {
                let pid_str = child.id().to_string();
                let _ = Command::new("kill")
                    .args(["-INT", &pid_str])
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
            }
        }

        let mut exited = false;
        for _ in 0..40 {
            if let Ok(Some(_)) = child.try_wait() {
                exited = true;
                break;
            }
            thread::sleep(Duration::from_millis(50));
        }
        if !exited {
            let _ = child.kill();
            let _ = child.wait();
        }
    }

    let bytes = out_path
        .as_ref()
        .and_then(|p| fs::metadata(p).ok())
        .map(|m| m.len())
        .unwrap_or(0);
    let file_str = out_path
        .as_ref()
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();

    inner.recording = false;
    inner.pid = None;
    inner.last_file = out_path;
    inner.last_bytes = bytes;
    let duration = if started_at > 0 {
        now_unix().saturating_sub(started_at)
    } else {
        0
    };

    json!({
        "ok": true,
        "recording": false,
        "state": "idle",
        "backend": backend,
        "file": file_str,
        "bytes": bytes,
        "durationSecs": duration,
    })
}

// ===========================================================================
// 4. <50ms Deterministic Voice Command Router
// ===========================================================================

fn normalize_voice_text(raw: &str) -> String {
    let mut s = raw
        .trim()
        .to_ascii_lowercase()
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric()
                || matches!(c, ' ' | '.' | ':' | '/' | '-' | '_' | '?' | '=' | '&' | '+')
            {
                c
            } else {
                ' '
            }
        })
        .collect::<String>();

    // Collapse whitespace
    s = s.split_whitespace().collect::<Vec<_>>().join(" ");

    // Strip optional wake prefixes cleanly
    for prefix in [
        "hey aither ",
        "ok aither ",
        "okay aither ",
        "aither ",
        "please ",
        "can you ",
        "could you ",
    ] {
        if let Some(rest) = s.strip_prefix(prefix) {
            s = rest.trim().to_string();
        }
    }

    // Strip trailing sentence punctuation
    s.trim_end_matches(&['.', '!', '?', ','][..])
        .trim()
        .to_string()
}

fn parse_spoken_url(raw_target: &str) -> Option<(String, String)> {
    let cleaned = raw_target
        .trim()
        .trim_end_matches(&['.', '!', '?', ','][..])
        .replace(" dot ", ".")
        .replace(" slash ", "/");

    if cleaned.is_empty() || cleaned.len() > 1024 || cleaned.contains(char::is_whitespace) {
        return None;
    }

    let lower = cleaned.to_ascii_lowercase();
    // Strictly block dangerous URI schemes
    for bad in [
        "javascript:",
        "data:",
        "vbscript:",
        "file:",
        "blob:",
        "about:",
    ] {
        if lower.starts_with(bad) {
            return None;
        }
    }

    let url = if lower.starts_with("http://")
        || lower.starts_with("https://")
        || lower.starts_with("aither://")
    {
        cleaned.clone()
    } else {
        // Must look like a valid domain (contains a dot and valid host characters)
        let host_part = cleaned.split('/').next().unwrap_or("");
        let valid_host = host_part.contains('.')
            && !host_part.starts_with('.')
            && !host_part.ends_with('.')
            && !host_part.contains("..")
            && host_part
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-' || c == ':');
        if !valid_host {
            return None;
        }
        format!("https://{cleaned}")
    };

    if !is_safe_pin_url(&url) {
        return None;
    }

    let display = url
        .trim_start_matches("https://")
        .trim_start_matches("http://")
        .split('/')
        .next()
        .unwrap_or(&url)
        .to_string();

    Some((url, display))
}

fn voice_match(cmd: &str, arg: Value, reply: &str, original: &str, started: Instant) -> Value {
    json!({
        "matched": true,
        "cmd": cmd,
        "arg": arg,
        "spokenReply": reply,
        "transcript": original,
        "latencyUs": started.elapsed().as_micros() as u64,
    })
}

/// Deterministically route natural spoken voice commands into canonical `awdesk-shell` commands
/// in microseconds (guaranteed `<50ms`, zero network/LLM roundtrips, zero shell execution).
pub fn route_voice_transcript(transcript: &str) -> Value {
    let started = Instant::now();
    let original = transcript.trim();
    if original.is_empty() || original.len() > 512 {
        return json!({
            "matched": false,
            "transcript": truncate_utf8_bytes(original, 512),
            "latencyUs": started.elapsed().as_micros() as u64,
        });
    }

    let norm = normalize_voice_text(original);
    if norm.is_empty() {
        return json!({
            "matched": false,
            "transcript": original,
            "latencyUs": started.elapsed().as_micros() as u64,
        });
    }

    // 1. Exact & alias static command table (microsecond linear scan over ~35 entries)
    match norm.as_str() {
        "open browser" | "launch browser" | "open aither browser" | "aither browser"
        | "start browser" => {
            return voice_match(
                "browser.open",
                json!("https://app.aitherium.com/one"),
                "Opening AitherBrowser.",
                original,
                started,
            );
        }
        "open chuzz" | "launch chuzz" | "start chuzz" | "chuzz" => {
            return voice_match(
                "chuzz.open",
                json!(""),
                "Launching Chuzz native Rust browser.",
                original,
                started,
            );
        }
        "start obscura" | "open obscura" | "launch obscura" | "obscura" => {
            return voice_match(
                "obscura.start",
                Value::Null,
                "Starting Obscura stealth browser.",
                original,
                started,
            );
        }
        "take a snip" | "take snip" | "snip" | "snip screen" | "screenshot"
        | "take a screenshot" | "take screenshot" | "freeze frame snip" | "capture screen" => {
            return voice_match(
                "snip.region",
                Value::Null,
                "Opening Freeze-Frame Snip.",
                original,
                started,
            );
        }
        "start recording" | "begin recording" | "record screen" | "screen recording"
        | "start screen recording" => {
            return voice_match(
                "record.region",
                json!("screen"),
                "Starting screen recording.",
                original,
                started,
            );
        }
        "stop recording" | "end recording" | "finish recording" | "stop screen recording" => {
            return voice_match(
                "record.stop",
                Value::Null,
                "Stopping screen recording.",
                original,
                started,
            );
        }
        "zen mode" | "switch to zen" | "switch to zen mode" | "enable zen mode" | "calm mode" => {
            return voice_match(
                "shell.zen",
                json!("zen"),
                "Switching to Zen Mode.",
                original,
                started,
            );
        }
        "command cockpit" | "cockpit mode" | "command mode" | "switch to cockpit"
        | "switch to command cockpit" => {
            return voice_match(
                "shell.command",
                json!("command"),
                "Switching to Command Cockpit.",
                original,
                started,
            );
        }
        "standard desktop" | "standard mode" | "normal desktop" | "switch to standard"
        | "switch to standard desktop" => {
            return voice_match(
                "shell.standard",
                json!("standard"),
                "Switching to Standard Desktop.",
                original,
                started,
            );
        }
        "switch to hearth" | "hearth" | "hearth mode" | "home os" | "homeos"
        | "switch to home" | "switch to home os" => {
            return voice_match(
                "shell.tier.hearth",
                json!("hearth"),
                "Switching OS tier to HomeOS Hearth.",
                original,
                started,
            );
        }
        "switch to aitheros" | "switch to aither os" | "aitheros" | "workstation tier" => {
            return voice_match(
                "shell.tier.aitheros",
                json!("aitheros"),
                "Switching OS tier to AitherOS Workstation.",
                original,
                started,
            );
        }
        "switch to uprize" | "switch to uprize os" | "switch to uprizeos" | "uprize"
        | "uprize os" | "uprizeos" | "enterprise tier" => {
            return voice_match(
                "shell.tier.uprizeos",
                json!("uprizeos"),
                "Switching OS tier to UprizeOS Enterprise.",
                original,
                started,
            );
        }
        "switch to fairies" | "fairies" | "fairies mode" | "fairies tier" | "hpc tier" => {
            return voice_match(
                "shell.tier.fairies",
                json!("fairies"),
                "Switching OS tier to FAIRIES HPC.",
                original,
                started,
            );
        }
        "volume up" | "turn up volume" | "turn volume up" | "louder" | "increase volume"
        | "raise volume" => {
            return voice_match(
                "audio.volume",
                json!("up"),
                "Turning volume up.",
                original,
                started,
            );
        }
        "volume down" | "turn down volume" | "turn volume down" | "quieter"
        | "decrease volume" | "lower volume" => {
            return voice_match(
                "audio.volume",
                json!("down"),
                "Turning volume down.",
                original,
                started,
            );
        }
        "mute speaker" | "mute speakers" | "mute audio" | "mute sound" | "mute volume"
        | "unmute speaker" | "unmute audio" | "toggle mute" => {
            return voice_match(
                "audio.volume",
                json!("mute"),
                "Toggling speaker mute.",
                original,
                started,
            );
        }
        "mute mic" | "mute microphone" | "unmute mic" | "unmute microphone" | "toggle mic" => {
            return voice_match(
                "audio.volume",
                json!("mic_mute"),
                "Toggling microphone mute.",
                original,
                started,
            );
        }
        "open terminal" | "launch terminal" | "start terminal" | "open shell" | "terminal" => {
            return voice_match(
                "terminal.open",
                Value::Null,
                "Opening Terminal.",
                original,
                started,
            );
        }
        "open files" | "open file explorer" | "open explorer" | "file manager" | "files" => {
            return voice_match(
                "files.open",
                Value::Null,
                "Opening Files.",
                original,
                started,
            );
        }
        "mission control" | "open mission control" | "open settings" | "settings" => {
            return voice_match(
                "settings.open",
                Value::Null,
                "Opening Mission Control.",
                original,
                started,
            );
        }
        "show avatar" | "avatar mode" | "display avatar" | "open avatar" => {
            return voice_match(
                "display.mode.avatar",
                json!("avatar"),
                "Showing 3D Avatar stage.",
                original,
                started,
            );
        }
        "show fairy" | "fairy mode" | "display fairy" | "open fairy" => {
            return voice_match(
                "display.mode.fairy",
                json!("fairy"),
                "Showing floating Fairy orb.",
                original,
                started,
            );
        }
        "stay awake" | "keep awake" | "prevent sleep" | "toggle stay awake" => {
            return voice_match(
                "power.stay-awake",
                Value::Null,
                "Toggling Stay Awake.",
                original,
                started,
            );
        }
        "lock screen" | "lock computer" | "lock workstation" | "lock pc" | "lock desktop" => {
            return voice_match(
                "power.lock",
                Value::Null,
                "Locking workstation.",
                original,
                started,
            );
        }
        "open pins" | "pins board" | "open boards" | "open clipboard" | "clipboard history" => {
            return voice_match(
                "pins.open",
                Value::Null,
                "Opening Pins, Boards, and Clipboard Manager.",
                original,
                started,
            );
        }
        "open inbox" | "open decisions" | "show inbox" => {
            return voice_match(
                "inbox.open",
                Value::Null,
                "Opening Decisions Inbox.",
                original,
                started,
            );
        }
        "open mesh" | "aither mesh" | "show mesh" => {
            return voice_match(
                "mesh.open",
                Value::Null,
                "Opening AitherMesh.",
                original,
                started,
            );
        }
        _ => {}
    }

    // 2. Dynamic URL / domain navigation: "open <url/domain>", "go to <url/domain>", "visit <url/domain>"
    for prefix in ["open ", "go to ", "goto ", "visit ", "browse "] {
        if let Some(rest) = norm.strip_prefix(prefix) {
            if let Some((url, display)) = parse_spoken_url(rest) {
                let reply = format!("Opening {display} in AitherBrowser.");
                return voice_match("browser.open", json!(url), &reply, original, started);
            }
        }
    }

    json!({
        "matched": false,
        "transcript": original,
        "latencyUs": started.elapsed().as_micros() as u64,
    })
}

// ===========================================================================
// 5. First-Boot OOBE Persistence (~/.aither/oobe-done.json)
// ===========================================================================

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct OobeConfig {
    pub completed: bool,
    pub tier: String,
    pub local_only: bool,
    pub bookmarks_imported: bool,
    pub default_browser_set: bool,
    pub completed_at: u64,
}

impl Default for OobeConfig {
    fn default() -> Self {
        Self {
            completed: false,
            tier: "aitheros".to_string(),
            local_only: true,
            bookmarks_imported: false,
            default_browser_set: false,
            completed_at: 0,
        }
    }
}

fn oobe_path() -> PathBuf {
    aither_home().join("oobe-done.json")
}

fn normalize_os_tier(raw: Option<&str>) -> &'static str {
    match raw.map(|s| s.trim().to_ascii_lowercase()).as_deref() {
        Some("hearth") | Some("homeos") | Some("home") => "hearth",
        Some("uprizeos") | Some("uprize") | Some("enterprise") => "uprizeos",
        Some("fairies") | Some("hpc") => "fairies",
        _ => "aitheros",
    }
}

fn oobe_to_json(cfg: &OobeConfig, saved: Option<bool>) -> Value {
    let mut obj = json!({
        "ok": true,
        "completed": cfg.completed,
        "firstBoot": !cfg.completed,
        "tier": cfg.tier,
        "localOnly": cfg.local_only,
        "bookmarksImported": cfg.bookmarks_imported,
        "defaultBrowserSet": cfg.default_browser_set,
        "completedAt": cfg.completed_at,
    });
    if let (Some(s), Some(map)) = (saved, obj.as_object_mut()) {
        map.insert("saved".to_string(), json!(s));
        if !s {
            map.insert("ok".to_string(), json!(false));
        }
    }
    obj
}

fn oobe_status_at(path: &Path) -> Value {
    let cfg = fs::read_to_string(path)
        .ok()
        .and_then(|raw| serde_json::from_str::<OobeConfig>(&raw).ok())
        .unwrap_or_default();
    oobe_to_json(&cfg, None)
}

fn complete_oobe_at(path: &Path, body: &Value) -> Value {
    let existing = fs::read_to_string(path)
        .ok()
        .and_then(|raw| serde_json::from_str::<OobeConfig>(&raw).ok())
        .unwrap_or_default();

    let tier = normalize_os_tier(
        body.get("tier")
            .or_else(|| body.get("uiShell"))
            .or_else(|| body.get("ui_shell"))
            .and_then(|x| x.as_str())
            .or(Some(existing.tier.as_str())),
    )
    .to_string();

    let local_only = body
        .get("localOnly")
        .or_else(|| body.get("local_only"))
        .and_then(|x| x.as_bool())
        .unwrap_or(existing.local_only);

    let bookmarks_imported = body
        .get("bookmarksImported")
        .or_else(|| body.get("bookmarks_imported"))
        .and_then(|x| x.as_bool())
        .unwrap_or(existing.bookmarks_imported);

    let default_browser_set = body
        .get("defaultBrowserSet")
        .or_else(|| body.get("default_browser_set"))
        .and_then(|x| x.as_bool())
        .unwrap_or(existing.default_browser_set);

    let completed = body
        .get("completed")
        .and_then(|x| x.as_bool())
        .unwrap_or(true);

    let cfg = OobeConfig {
        completed,
        tier,
        local_only,
        bookmarks_imported,
        default_browser_set,
        completed_at: if completed { now_unix() } else { 0 },
    };

    let saved = write_json_file(path, &cfg);
    oobe_to_json(&cfg, Some(saved))
}

/// Read First-Boot OOBE completion status from `~/.aither/oobe-done.json`.
pub fn oobe_status() -> Value {
    oobe_status_at(&oobe_path())
}

/// Persist First-Boot OOBE selections into `~/.aither/oobe-done.json`.
pub fn complete_oobe(body: &Value) -> Value {
    complete_oobe_at(&oobe_path(), body)
}

// ===========================================================================
// 6. Obsidian Dark-Glass HTML Surfaces (ZERO innerHTML — createElement + textContent)
// ===========================================================================

/// Obsidian dark-glass Desktop Pins, Scratchpad Boards & Clipboard Manager UI served at `/pins-board`.
/// Strictly DOM-safe (`createElement` + `textContent`, zero `innerHTML`).
pub const AITHER_PINS_BOARD_HTML: &str = r####"<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AitherOS — Pins, Boards &amp; Clipboard</title>
<style>
  :root {
    --bg: #07090e;
    --panel: rgba(15, 20, 32, 0.86);
    --card: rgba(22, 29, 46, 0.78);
    --border: rgba(148, 163, 184, 0.16);
    --accent: #38bdf8;
    --accent2: #a855f7;
    --ok: #34d399;
    --danger: #f87171;
    --text: #e2e8f0;
    --muted: #94a3b8;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; height: 100%;
    background: radial-gradient(circle at 12% 10%, rgba(56,189,248,0.12), transparent 40%),
                radial-gradient(circle at 88% 85%, rgba(168,85,247,0.12), transparent 45%),
                var(--bg);
    color: var(--text);
    font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
    font-size: 13px;
  }
  .shell {
    display: flex; flex-direction: column; height: 100vh; max-width: 1220px;
    margin: 0 auto; padding: 16px; gap: 12px;
  }
  .topbar {
    display: flex; align-items: center; justify-content: space-between;
    background: var(--panel); border: 1px solid var(--border);
    border-radius: 14px; padding: 12px 16px; backdrop-filter: blur(16px);
  }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 15px; }
  .dot {
    width: 10px; height: 10px; border-radius: 999px;
    background: linear-gradient(135deg, var(--accent), var(--accent2));
    box-shadow: 0 0 12px rgba(56,189,248,0.65);
  }
  .tabs { display: flex; gap: 6px; }
  .tab-btn {
    border: 1px solid var(--border); background: transparent; color: var(--muted);
    padding: 7px 14px; border-radius: 10px; cursor: pointer; font-weight: 500;
    transition: all 0.15s ease;
  }
  .tab-btn.active {
    background: rgba(56, 189, 248, 0.16); color: #f8fafc;
    border-color: rgba(56, 189, 248, 0.5);
  }
  .status-pill {
    font-size: 12px; color: var(--ok); padding: 4px 10px;
    border-radius: 999px; background: rgba(52, 211, 153, 0.12);
    border: 1px solid rgba(52, 211, 153, 0.3); min-height: 24px;
  }
  .pane {
    flex: 1; min-height: 0; display: none; flex-direction: column; gap: 12px;
    background: var(--panel); border: 1px solid var(--border);
    border-radius: 14px; padding: 16px; overflow: hidden;
  }
  .pane.active { display: flex; }
  .form-row { display: flex; gap: 8px; flex-wrap: wrap; }
  input, select, textarea {
    background: rgba(7, 10, 18, 0.9); color: var(--text);
    border: 1px solid var(--border); border-radius: 10px;
    padding: 8px 11px; font-family: inherit; font-size: 13px; outline: none;
  }
  input:focus, select:focus, textarea:focus { border-color: var(--accent); }
  .grow { flex: 1; min-width: 160px; }
  .btn {
    border: 1px solid rgba(56,189,248,0.45); background: rgba(56,189,248,0.18);
    color: #f8fafc; padding: 8px 14px; border-radius: 10px; cursor: pointer;
    font-weight: 500;
  }
  .btn:hover { background: rgba(56,189,248,0.28); }
  .btn-ghost {
    border: 1px solid var(--border); background: rgba(255,255,255,0.03); color: var(--text);
  }
  .btn-danger {
    border: 1px solid rgba(248,113,113,0.45); background: rgba(248,113,113,0.14); color: #fecaca;
  }
  .list-scroll { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; padding-right: 4px; }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 10px 12px; display: flex; align-items: center; justify-content: space-between; gap: 10px;
  }
  .card-meta { min-width: 0; flex: 1; display: flex; flex-direction: column; gap: 3px; }
  .card-title { font-weight: 600; color: #f8fafc; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .card-sub { color: var(--muted); font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .badge {
    font-size: 10px; text-transform: uppercase; letter-spacing: 0.06em;
    padding: 2px 7px; border-radius: 999px; background: rgba(168,85,247,0.18);
    border: 1px solid rgba(168,85,247,0.4); color: #e9d5ff; align-self: flex-start;
  }
  .actions { display: flex; gap: 6px; flex-shrink: 0; }
  .boards-grid { flex: 1; min-height: 0; display: grid; grid-template-columns: 240px 1fr 1fr; gap: 12px; }
  .board-col { display: flex; flex-direction: column; gap: 8px; min-height: 0; }
  .board-editor { flex: 1; resize: none; font-family: ui-monospace, "Cascadia Code", monospace; line-height: 1.5; }
  .md-preview {
    flex: 1; overflow-y: auto; background: rgba(7, 10, 18, 0.72);
    border: 1px solid var(--border); border-radius: 10px; padding: 12px;
    display: flex; flex-direction: column; gap: 6px;
  }
  .md-h1 { font-size: 18px; font-weight: 700; color: #f8fafc; margin: 4px 0; }
  .md-h2 { font-size: 15px; font-weight: 600; color: var(--accent); margin: 4px 0; }
  .md-li { padding-left: 14px; color: var(--text); }
  .md-code {
    font-family: ui-monospace, monospace; font-size: 12px; padding: 4px 8px;
    background: rgba(56,189,248,0.08); border-radius: 6px; color: #bae6fd; white-space: pre-wrap;
  }
  .md-p { color: var(--text); line-height: 1.5; white-space: pre-wrap; }
  .empty { color: var(--muted); text-align: center; padding: 28px 12px; }
  @media (max-width: 860px) { .boards-grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<div class="shell">
  <div class="topbar">
    <div class="brand"><span class="dot"></span><span>AitherOS Workspace Tools</span></div>
    <div class="tabs">
      <button class="tab-btn active" data-tab="pins" id="tabPins">Desktop Pins</button>
      <button class="tab-btn" data-tab="boards" id="tabBoards">Scratchpad Boards</button>
      <button class="tab-btn" data-tab="clipboard" id="tabClipboard">Clipboard History</button>
    </div>
    <div class="status-pill" id="statusPill">Ready</div>
  </div>

  <section class="pane active" id="panePins">
    <div class="form-row">
      <select id="pinKind">
        <option value="url">URL</option>
        <option value="note">Note</option>
        <option value="app">App</option>
      </select>
      <input class="grow" id="pinTitle" placeholder="Pin title (e.g. AitherOne, Daily Standup, Terminal)">
      <input class="grow" id="pinTarget" placeholder="https://... or note text or app command">
      <button class="btn" id="btnAddPin">Add Pin</button>
    </div>
    <div class="list-scroll" id="pinsList"></div>
  </section>

  <section class="pane" id="paneBoards">
    <div class="form-row">
      <button class="btn btn-ghost" id="btnNewBoard">New Board</button>
      <input class="grow" id="boardTitle" placeholder="Board title">
      <button class="btn" id="btnSaveBoard">Save Board</button>
      <button class="btn btn-danger" id="btnDeleteBoard">Delete</button>
    </div>
    <div class="boards-grid">
      <div class="board-col">
        <div class="list-scroll" id="boardsList"></div>
      </div>
      <div class="board-col">
        <textarea class="board-editor" id="boardMarkdown" placeholder="# Scratchpad&#10;- Write notes in Markdown&#10;- Saved locally to ~/.aither/boards.json"></textarea>
      </div>
      <div class="board-col">
        <div class="md-preview" id="boardPreview"></div>
      </div>
    </div>
  </section>

  <section class="pane" id="paneClipboard">
    <div class="form-row">
      <input class="grow" id="clipInput" placeholder="Add text snippet to clipboard history & OS clipboard">
      <button class="btn" id="btnPushClip">Save &amp; Copy</button>
      <input id="clipSearch" placeholder="Filter history...">
      <button class="btn btn-danger" id="btnClearClip">Clear All</button>
    </div>
    <div class="list-scroll" id="clipList"></div>
  </section>
</div>
<script>
(function() {
  "use strict";
  var activeBoardId = "";
  var allBoards = [];
  var allClips = [];

  function setStatus(msg) {
    var pill = document.getElementById("statusPill");
    if (pill) pill.textContent = msg;
  }

  function clearEl(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function mk(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (typeof text === "string") el.textContent = text;
    return el;
  }

  function api(path, method, body) {
    var opts = { method: method || "GET", headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function(r) { return r.json(); });
  }

  function switchTab(name) {
    var map = { pins: "panePins", boards: "paneBoards", clipboard: "paneClipboard" };
    Object.keys(map).forEach(function(k) {
      var pane = document.getElementById(map[k]);
      if (pane) pane.classList.toggle("active", k === name);
    });
    document.querySelectorAll(".tab-btn").forEach(function(btn) {
      btn.classList.toggle("active", btn.getAttribute("data-tab") === name);
    });
  }

  document.querySelectorAll(".tab-btn").forEach(function(btn) {
    btn.addEventListener("click", function() {
      switchTab(btn.getAttribute("data-tab") || "pins");
    });
  });

  function renderPins(pins) {
    var list = document.getElementById("pinsList");
    clearEl(list);
    if (!pins || !pins.length) {
      list.appendChild(mk("div", "empty", "No Desktop Pins yet. Pin a URL, quick note, or app above."));
      return;
    }
    pins.forEach(function(pin) {
      var card = mk("div", "card");
      var meta = mk("div", "card-meta");
      meta.appendChild(mk("span", "badge", pin.kind || "pin"));
      meta.appendChild(mk("div", "card-title", pin.title || ""));
      meta.appendChild(mk("div", "card-sub", pin.target || ""));
      card.appendChild(meta);

      var actions = mk("div", "actions");
      if (pin.kind === "url") {
        var openBtn = mk("button", "btn btn-ghost", "Open");
        openBtn.addEventListener("click", function() {
          api("/commands/run", "POST", { id: "browser.open", arg: pin.target })
            .then(function() { setStatus("Opened pin in AitherBrowser"); })
            .catch(function() { setStatus("Open failed"); });
        });
        actions.appendChild(openBtn);
      }
      var copyBtn = mk("button", "btn btn-ghost", "Copy");
      copyBtn.addEventListener("click", function() {
        api("/api/clipboard", "POST", { text: pin.target, copy: true })
          .then(function() { setStatus("Copied to clipboard"); loadClipboard(); })
          .catch(function() { setStatus("Copy failed"); });
      });
      actions.appendChild(copyBtn);

      var delBtn = mk("button", "btn btn-danger", "Remove");
      delBtn.addEventListener("click", function() {
        api("/api/pins/remove", "POST", { id: pin.id })
          .then(function(d) { renderPins(d.pins || []); setStatus("Pin removed"); })
          .catch(function() { setStatus("Remove failed"); });
      });
      actions.appendChild(delBtn);
      card.appendChild(actions);
      list.appendChild(card);
    });
  }

  function loadPins() {
    api("/api/pins").then(function(d) { renderPins(d.pins || []); }).catch(function() {});
  }

  document.getElementById("btnAddPin").addEventListener("click", function() {
    var kind = document.getElementById("pinKind").value;
    var title = document.getElementById("pinTitle").value;
    var target = document.getElementById("pinTarget").value;
    api("/api/pins", "POST", { kind: kind, title: title, target: target })
      .then(function(d) {
        if (!d.ok) { setStatus("Error: " + (d.error || "invalid pin")); return; }
        document.getElementById("pinTitle").value = "";
        document.getElementById("pinTarget").value = "";
        renderPins(d.pins || []);
        setStatus("Pin saved");
      })
      .catch(function() { setStatus("Failed to save pin"); });
  });

  function renderMarkdownPreview(md) {
    var box = document.getElementById("boardPreview");
    clearEl(box);
    var lines = (md || "").split("\n");
    if (!lines.length || (lines.length === 1 && !lines[0].trim())) {
      box.appendChild(mk("div", "empty", "Live preview appears here."));
      return;
    }
    var inCode = false;
    lines.forEach(function(line) {
      if (line.trim().indexOf("```") === 0) { inCode = !inCode; return; }
      if (inCode) {
        box.appendChild(mk("div", "md-code", line));
      } else if (line.indexOf("## ") === 0) {
        box.appendChild(mk("div", "md-h2", line.slice(3)));
      } else if (line.indexOf("# ") === 0) {
        box.appendChild(mk("div", "md-h1", line.slice(2)));
      } else if (line.indexOf("- ") === 0 || line.indexOf("* ") === 0) {
        box.appendChild(mk("div", "md-li", "\u2022 " + line.slice(2)));
      } else if (line.trim().length > 0) {
        box.appendChild(mk("div", "md-p", line));
      }
    });
  }

  function selectBoard(b) {
    activeBoardId = b ? b.id : "";
    document.getElementById("boardTitle").value = b ? b.title : "";
    document.getElementById("boardMarkdown").value = b ? b.markdown : "";
    renderMarkdownPreview(b ? b.markdown : "");
    renderBoardsList();
  }

  function renderBoardsList() {
    var list = document.getElementById("boardsList");
    clearEl(list);
    if (!allBoards.length) {
      list.appendChild(mk("div", "empty", "No boards yet."));
      return;
    }
    allBoards.forEach(function(b) {
      var card = mk("div", "card");
      if (b.id === activeBoardId) card.style.borderColor = "rgba(56,189,248,0.65)";
      var meta = mk("div", "card-meta");
      meta.appendChild(mk("div", "card-title", b.title || "Untitled"));
      meta.appendChild(mk("div", "card-sub", (b.markdown || "").slice(0, 60)));
      card.appendChild(meta);
      card.style.cursor = "pointer";
      card.addEventListener("click", function() { selectBoard(b); });
      list.appendChild(card);
    });
  }

  function loadBoards() {
    api("/api/boards").then(function(d) {
      allBoards = d.boards || [];
      if (!activeBoardId && allBoards.length) selectBoard(allBoards[0]);
      else renderBoardsList();
    }).catch(function() {});
  }

  document.getElementById("boardMarkdown").addEventListener("input", function(e) {
    renderMarkdownPreview(e.target.value);
  });

  document.getElementById("btnNewBoard").addEventListener("click", function() {
    selectBoard(null);
    setStatus("New board draft");
  });

  document.getElementById("btnSaveBoard").addEventListener("click", function() {
    var title = document.getElementById("boardTitle").value;
    var markdown = document.getElementById("boardMarkdown").value;
    api("/api/boards", "POST", { id: activeBoardId, title: title, markdown: markdown })
      .then(function(d) {
        allBoards = d.boards || [];
        if (d.board && d.board.id) activeBoardId = d.board.id;
        renderBoardsList();
        setStatus("Board saved");
      })
      .catch(function() { setStatus("Save failed"); });
  });

  document.getElementById("btnDeleteBoard").addEventListener("click", function() {
    if (!activeBoardId) { setStatus("No board selected"); return; }
    api("/api/boards/delete", "POST", { id: activeBoardId })
      .then(function(d) {
        allBoards = d.boards || [];
        selectBoard(allBoards[0] || null);
        setStatus("Board deleted");
      })
      .catch(function() { setStatus("Delete failed"); });
  });

  function renderClipboard() {
    var list = document.getElementById("clipList");
    var q = (document.getElementById("clipSearch").value || "").trim().toLowerCase();
    clearEl(list);
    var filtered = allClips.filter(function(item) {
      if (!q) return true;
      return (item.text || "").toLowerCase().indexOf(q) !== -1;
    });
    if (!filtered.length) {
      list.appendChild(mk("div", "empty", "Clipboard history is empty."));
      return;
    }
    filtered.forEach(function(item) {
      var card = mk("div", "card");
      var meta = mk("div", "card-meta");
      meta.appendChild(mk("div", "card-title", item.preview || item.text || ""));
      meta.appendChild(mk("div", "card-sub", (item.text || "").length + " chars"));
      card.appendChild(meta);

      var actions = mk("div", "actions");
      var copyBtn = mk("button", "btn btn-ghost", "Copy");
      copyBtn.addEventListener("click", function() {
        api("/api/clipboard", "POST", { text: item.text, copy: true })
          .then(function(d) {
            if (d.entries) allClips = d.entries;
            renderClipboard();
            setStatus("Copied to OS clipboard");
          })
          .catch(function() { setStatus("Copy failed"); });
      });
      actions.appendChild(copyBtn);
      card.appendChild(actions);
      list.appendChild(card);
    });
  }

  function loadClipboard() {
    api("/api/clipboard").then(function(d) {
      allClips = d.entries || (Array.isArray(d) ? d : []);
      renderClipboard();
    }).catch(function() {});
  }

  document.getElementById("clipSearch").addEventListener("input", renderClipboard);

  document.getElementById("btnPushClip").addEventListener("click", function() {
    var input = document.getElementById("clipInput");
    var text = input.value;
    if (!text.trim()) return;
    api("/api/clipboard", "POST", { text: text, copy: true })
      .then(function(d) {
        if (d.ok) {
          input.value = "";
          allClips = d.entries || [];
          renderClipboard();
          setStatus("Saved & copied");
        }
      })
      .catch(function() { setStatus("Clipboard save failed"); });
  });

  document.getElementById("btnClearClip").addEventListener("click", function() {
    api("/api/clipboard/clear", "POST", {})
      .then(function() {
        allClips = [];
        renderClipboard();
        setStatus("Clipboard cleared");
      })
      .catch(function() { setStatus("Clear failed"); });
  });

  loadPins();
  loadBoards();
  loadClipboard();
})();
</script>
</body>
</html>
"####;

/// Obsidian dark-glass 4-step First-Boot OOBE Setup wizard served at `/oobe`.
/// Strictly DOM-safe (`createElement` + `textContent`, zero `innerHTML`).
pub const AITHER_OOBE_HTML: &str = r####"<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Welcome to AitherOS — First-Boot Setup</title>
<style>
  :root {
    --bg: #06080d;
    --panel: rgba(15, 20, 32, 0.9);
    --card: rgba(24, 32, 50, 0.8);
    --border: rgba(148, 163, 184, 0.18);
    --accent: #38bdf8;
    --accent2: #a855f7;
    --ok: #34d399;
    --warn: #fbbf24;
    --text: #e2e8f0;
    --muted: #94a3b8;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; min-height: 100%;
    background: radial-gradient(circle at 20% 15%, rgba(56,189,248,0.16), transparent 45%),
                radial-gradient(circle at 82% 85%, rgba(168,85,247,0.16), transparent 45%),
                var(--bg);
    color: var(--text);
    font-family: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
    display: flex; align-items: center; justify-content: center; padding: 24px;
  }
  .wizard {
    width: 100%; max-width: 780px; background: var(--panel);
    border: 1px solid var(--border); border-radius: 18px;
    padding: 24px 28px; box-shadow: 0 24px 80px rgba(0, 0, 0, 0.6);
    backdrop-filter: blur(20px); display: flex; flex-direction: column; gap: 18px;
  }
  .header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  .title { font-size: 20px; font-weight: 700; letter-spacing: -0.02em; }
  .subtitle { font-size: 13px; color: var(--muted); margin-top: 3px; }
  .steps { display: flex; gap: 8px; }
  .step-dot {
    padding: 5px 11px; border-radius: 999px; font-size: 11px; font-weight: 600;
    border: 1px solid var(--border); color: var(--muted);
  }
  .step-dot.active {
    background: rgba(56,189,248,0.18); border-color: rgba(56,189,248,0.55); color: #f8fafc;
  }
  .step-dot.done {
    background: rgba(52,211,153,0.14); border-color: rgba(52,211,153,0.45); color: var(--ok);
  }
  .step-pane { display: none; flex-direction: column; gap: 14px; min-height: 260px; }
  .step-pane.active { display: flex; }
  .tier-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  .tier-card {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    padding: 14px 16px; cursor: pointer; text-align: left; color: var(--text);
    transition: border-color 0.15s ease, transform 0.12s ease;
  }
  .tier-card:hover { transform: translateY(-1px); border-color: rgba(56,189,248,0.45); }
  .tier-card.selected {
    border-color: var(--accent); background: rgba(56,189,248,0.12);
    box-shadow: 0 0 0 1px rgba(56,189,248,0.35);
  }
  .tier-name { font-size: 15px; font-weight: 600; }
  .tier-desc { font-size: 12px; color: var(--muted); margin-top: 4px; line-height: 1.4; }
  .toggle-box {
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    padding: 16px; display: flex; align-items: center; justify-content: space-between; gap: 16px;
  }
  .switch {
    width: 48px; height: 26px; border-radius: 999px; border: 1px solid var(--border);
    background: rgba(148,163,184,0.22); position: relative; cursor: pointer; flex-shrink: 0;
  }
  .switch.on { background: rgba(52,211,153,0.35); border-color: var(--ok); }
  .knob {
    width: 20px; height: 20px; border-radius: 999px; background: #f8fafc;
    position: absolute; top: 2px; left: 3px; transition: left 0.15s ease;
  }
  .switch.on .knob { left: 23px; background: var(--ok); }
  .engine-list { display: flex; flex-direction: column; gap: 8px; }
  .engine-row {
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 11px 14px; display: flex; align-items: center; justify-content: space-between;
  }
  .pill {
    font-size: 11px; padding: 3px 10px; border-radius: 999px;
    border: 1px solid var(--border); color: var(--muted);
  }
  .pill.ready { border-color: rgba(52,211,153,0.45); color: var(--ok); background: rgba(52,211,153,0.12); }
  .pill.optional { border-color: rgba(251,191,36,0.4); color: var(--warn); background: rgba(251,191,36,0.1); }
  .action-row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
  .btn {
    border: 1px solid rgba(56,189,248,0.5); background: rgba(56,189,248,0.2);
    color: #f8fafc; padding: 9px 16px; border-radius: 10px; cursor: pointer; font-weight: 600;
  }
  .btn:hover { background: rgba(56,189,248,0.32); }
  .btn-ghost { border: 1px solid var(--border); background: rgba(255,255,255,0.04); color: var(--text); }
  .btn-ok { border-color: rgba(52,211,153,0.55); background: rgba(52,211,153,0.22); }
  .footer {
    display: flex; align-items: center; justify-content: space-between;
    border-top: 1px solid var(--border); padding-top: 14px;
  }
  .status-msg { font-size: 12px; color: var(--muted); }
  .summary-list { display: flex; flex-direction: column; gap: 8px; }
  @media (max-width: 640px) { .tier-grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<div class="wizard">
  <div class="header">
    <div>
      <div class="title">AitherOS Sovereign Setup</div>
      <div class="subtitle">Configure your native Rust desktop shell in four quick steps.</div>
    </div>
    <div class="steps" id="stepDots">
      <span class="step-dot active" data-step="1">1. Tier</span>
      <span class="step-dot" data-step="2">2. Sovereign</span>
      <span class="step-dot" data-step="3">3. Browsers</span>
      <span class="step-dot" data-step="4">4. Finish</span>
    </div>
  </div>

  <div class="step-pane active" id="step1">
    <div class="subtitle">Choose your OS Shell Tier (you can switch anytime from Alt+Space or Voice):</div>
    <div class="tier-grid" id="tierGrid"></div>
  </div>

  <div class="step-pane" id="step2">
    <div class="subtitle">Control how AitherOS routes intelligence and telemetry:</div>
    <div class="toggle-box">
      <div>
        <div class="tier-name">Local-Only $0 Sovereign Mode</div>
        <div class="tier-desc">Keep all voice routing, clipboard history, pins, boards, and browser data 100% local on this workstation with zero cloud billing.</div>
      </div>
      <button class="switch on" id="localToggle" type="button" aria-label="Toggle Local-Only Mode"><span class="knob"></span></button>
    </div>
    <div class="engine-row">
      <span>Control Plane Loopback</span>
      <span class="pill ready">127.0.0.1:47931 (Local Only)</span>
    </div>
    <div class="engine-row">
      <span>Zero-Cloud Persistence</span>
      <span class="pill ready">~/.aither/ JSON Vault</span>
    </div>
  </div>

  <div class="step-pane" id="step3">
    <div class="subtitle">Detected browser engines &amp; quick migration from Edge / Chrome:</div>
    <div class="engine-list" id="engineList"></div>
    <div class="action-row">
      <button class="btn" id="btnImportBookmarks" type="button">Import Edge / Chrome Bookmarks</button>
      <button class="btn btn-ghost" id="btnSetDefault" type="button">Register AitherBrowser Default</button>
      <span class="status-msg" id="importResult"></span>
    </div>
  </div>

  <div class="step-pane" id="step4">
    <div class="subtitle">Everything is ready. Review your sovereign workstation configuration:</div>
    <div class="summary-list" id="summaryList"></div>
  </div>

  <div class="footer">
    <span class="status-msg" id="wizardStatus">Step 1 of 4</span>
    <div class="action-row">
      <button class="btn btn-ghost" id="btnBack" type="button">Back</button>
      <button class="btn" id="btnNext" type="button">Next</button>
      <button class="btn btn-ok" id="btnFinish" type="button" style="display:none">Finish &amp; Launch AitherOS</button>
    </div>
  </div>
</div>
<script>
(function() {
  "use strict";
  var step = 1;
  var state = {
    tier: "aitheros",
    localOnly: true,
    bookmarksImported: false,
    defaultBrowserSet: false
  };

  var TIERS = [
    { id: "hearth", name: "HomeOS (Hearth)", desc: "Calm family & living-room desktop with gentle Zen layout." },
    { id: "aitheros", name: "AitherOS (Workstation)", desc: "Daily-driver sovereign workstation with AitherBrowser & Command Center." },
    { id: "uprizeos", name: "UprizeOS (Enterprise)", desc: "Fleet operations, decision inbox, and policy-governed workspace." },
    { id: "fairies", name: "FAIRIES (HPC)", desc: "Multi-GPU cluster cockpit and multi-spirit swarm stage." }
  ];

  function clearEl(el) { while (el.firstChild) el.removeChild(el.firstChild); }
  function mk(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (typeof text === "string") el.textContent = text;
    return el;
  }

  function api(path, method, body) {
    var opts = { method: method || "GET", headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function(r) { return r.json(); });
  }

  function renderTiers() {
    var grid = document.getElementById("tierGrid");
    clearEl(grid);
    TIERS.forEach(function(t) {
      var btn = mk("button", "tier-card" + (state.tier === t.id ? " selected" : ""));
      btn.type = "button";
      btn.appendChild(mk("div", "tier-name", t.name));
      btn.appendChild(mk("div", "tier-desc", t.desc));
      btn.addEventListener("click", function() {
        state.tier = t.id;
        renderTiers();
      });
      grid.appendChild(btn);
    });
  }

  function renderEngines(data) {
    var box = document.getElementById("engineList");
    clearEl(box);
    var rows = [
      { label: "WebView2 (Edge Native Engine)", ready: true, detail: "Built-in Dual Human / Agent Profile" },
      { label: "Chuzz (Rust / Blitz Engine)", ready: !!(data && data.chuzz && data.chuzz.available), detail: data && data.chuzz && data.chuzz.available ? "Detected" : "Optional Sidecar" },
      { label: "Obscura MCP Stealth Engine", ready: !!(data && data.obscura && (data.obscura.available || data.obscura.running)), detail: data && data.obscura && data.obscura.running ? "Running (:3000)" : (data && data.obscura && data.obscura.available ? "Detected" : "Optional Sidecar") }
    ];
    rows.forEach(function(r) {
      var row = mk("div", "engine-row");
      row.appendChild(mk("span", "", r.label));
      row.appendChild(mk("span", "pill " + (r.ready ? "ready" : "optional"), r.detail));
      box.appendChild(row);
    });
  }

  function loadEngines() {
    api("/api/browser/engines").then(renderEngines).catch(function() { renderEngines({}); });
  }

  function renderSummary() {
    var box = document.getElementById("summaryList");
    clearEl(box);
    var items = [
      ["OS Shell Tier", state.tier.toUpperCase()],
      ["Sovereign Local-Only ($0)", state.localOnly ? "Enabled (100% Local)" : "Hybrid Cloud Permitted"],
      ["Edge / Chrome Bookmarks", state.bookmarksImported ? "Imported" : "Skipped (Available anytime)"],
      ["Default Browser Registration", state.defaultBrowserSet ? "Registered" : "Kept current default"]
    ];
    items.forEach(function(pair) {
      var row = mk("div", "engine-row");
      row.appendChild(mk("span", "", pair[0]));
      row.appendChild(mk("span", "pill ready", pair[1]));
      box.appendChild(row);
    });
  }

  function updateStep() {
    for (var i = 1; i <= 4; i++) {
      var pane = document.getElementById("step" + i);
      if (pane) pane.classList.toggle("active", i === step);
    }
    document.querySelectorAll(".step-dot").forEach(function(dot) {
      var n = parseInt(dot.getAttribute("data-step") || "1", 10);
      dot.classList.toggle("active", n === step);
      dot.classList.toggle("done", n < step);
    });
    document.getElementById("btnBack").style.display = step > 1 ? "" : "none";
    document.getElementById("btnNext").style.display = step < 4 ? "" : "none";
    document.getElementById("btnFinish").style.display = step === 4 ? "" : "none";
    document.getElementById("wizardStatus").textContent = "Step " + step + " of 4";
    if (step === 3) loadEngines();
    if (step === 4) renderSummary();
  }

  document.getElementById("localToggle").addEventListener("click", function() {
    state.localOnly = !state.localOnly;
    this.classList.toggle("on", state.localOnly);
  });

  document.getElementById("btnImportBookmarks").addEventListener("click", function() {
    var msg = document.getElementById("importResult");
    msg.textContent = "Importing bookmarks...";
    api("/api/browser/import-chromium", "POST", {})
      .then(function(d) {
        state.bookmarksImported = true;
        var count = (d && typeof d.imported === "number") ? d.imported : 0;
        msg.textContent = "Imported " + count + " bookmarks from Edge/Chrome.";
      })
      .catch(function() { msg.textContent = "Bookmark import unavailable on this host."; });
  });

  document.getElementById("btnSetDefault").addEventListener("click", function() {
    var msg = document.getElementById("importResult");
    api("/api/browser/default", "POST", {})
      .then(function(d) {
        state.defaultBrowserSet = !!(d && d.ok);
        msg.textContent = state.defaultBrowserSet ? "AitherBrowser registered for HKCU." : "Default browser registration skipped.";
      })
      .catch(function() { msg.textContent = "Registration unavailable on this host."; });
  });

  document.getElementById("btnBack").addEventListener("click", function() {
    if (step > 1) { step -= 1; updateStep(); }
  });

  document.getElementById("btnNext").addEventListener("click", function() {
    if (step < 4) { step += 1; updateStep(); }
  });

  document.getElementById("btnFinish").addEventListener("click", function() {
    var status = document.getElementById("wizardStatus");
    status.textContent = "Saving preferences...";
    api("/api/shell/state", "POST", { ui_shell: state.tier })
      .catch(function() {})
      .then(function() {
        return api("/api/oobe", "POST", {
          completed: true,
          tier: state.tier,
          localOnly: state.localOnly,
          bookmarksImported: state.bookmarksImported,
          defaultBrowserSet: state.defaultBrowserSet
        });
      })
      .then(function(d) {
        status.textContent = (d && d.ok) ? "Setup complete! Welcome to AitherOS." : "Saved locally.";
      })
      .catch(function() { status.textContent = "Unable to reach :47931 daemon."; });
  });

  api("/api/oobe").then(function(d) {
    if (d && d.tier) state.tier = d.tier;
    if (d && typeof d.localOnly === "boolean") {
      state.localOnly = d.localOnly;
      document.getElementById("localToggle").classList.toggle("on", state.localOnly);
    }
    renderTiers();
  }).catch(function() { renderTiers(); });

  renderTiers();
  updateStep();
})();
</script>
</body>
</html>
"####;

// ===========================================================================
// 7. Comprehensive Unit Tests
// ===========================================================================

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_test_file(label: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "awdesk_workspace_tools_test_{}_{}_{}",
            std::process::id(),
            label,
            NEXT_SEQ.fetch_add(1, Ordering::Relaxed)
        ));
        let _ = fs::create_dir_all(&dir);
        dir.join("data.json")
    }

    #[test]
    fn clipboard_history_dedup_cap_truncation_and_clear() {
        let path = temp_test_file("clipboard");

        // Reject empty / whitespace-only
        let empty = push_clipboard_text_at(&path, "   \n\t  ");
        assert_eq!(empty["ok"], false);

        // Push 55 unique items -> capped at 50, most recent first
        for i in 0..55 {
            let res = push_clipboard_text_at(&path, &format!("clip-entry-{i}"));
            assert_eq!(res["ok"], true);
        }
        let hist = load_clipboard_history_at(&path);
        assert_eq!(hist.len(), CLIPBOARD_MAX_ENTRIES);
        assert_eq!(hist[0].text, "clip-entry-54");
        assert_eq!(hist[49].text, "clip-entry-5");

        // Dedup moves older entry back to index 0 without growing past 50
        let dup = push_clipboard_text_at(&path, "clip-entry-10");
        assert_eq!(dup["ok"], true);
        assert_eq!(dup["count"], CLIPBOARD_MAX_ENTRIES);
        let hist2 = load_clipboard_history_at(&path);
        assert_eq!(hist2.len(), CLIPBOARD_MAX_ENTRIES);
        assert_eq!(hist2[0].text, "clip-entry-10");
        assert_eq!(
            hist2.iter().filter(|e| e.text == "clip-entry-10").count(),
            1
        );

        // 64 KB cap with multi-byte UTF-8 characters (no panic on char boundary!)
        let big = "✨".repeat(30_000); // 90,000 bytes
        let big_res = push_clipboard_text_at(&path, &big);
        assert_eq!(big_res["ok"], true);
        assert_eq!(big_res["truncated"], true);
        let saved_big = big_res["entry"]["text"].as_str().unwrap();
        assert!(saved_big.len() <= CLIPBOARD_MAX_ENTRY_BYTES);
        assert!(!saved_big.is_empty());

        // Clear wipes history cleanly
        let cleared = clear_clipboard_history_at(&path);
        assert_eq!(cleared["ok"], true);
        assert_eq!(cleared["count"], 0);
        assert!(load_clipboard_history_at(&path).is_empty());

        let _ = fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn pins_crud_and_url_target_validation() {
        let path = temp_test_file("pins");

        let empty = list_pins_at(&path);
        assert_eq!(empty["ok"], true);
        assert_eq!(empty["count"], 0);

        // Valid URL, note, and app pins
        let p1 = add_pin_at(&path, "url", "AitherOne", "https://app.aitherium.com/one");
        assert_eq!(p1["ok"], true);
        let p1_id = p1["pin"]["id"].as_str().unwrap().to_string();

        let p2 = add_pin_at(&path, "note", "Daily Focus", "Ship awdesk-shell v0.8.0");
        assert_eq!(p2["ok"], true);

        let p3 = add_pin_at(&path, "app", "Terminal", "terminal.open");
        assert_eq!(p3["ok"], true);

        // Security validation: reject bad kind, javascript:/file: URLs, and shell metachars
        assert_eq!(add_pin_at(&path, "script", "Bad", "x")["ok"], false);
        assert_eq!(
            add_pin_at(&path, "url", "XSS", "javascript:alert(1)")["ok"],
            false
        );
        assert_eq!(
            add_pin_at(&path, "url", "Local", "file:///etc/passwd")["ok"],
            false
        );
        assert_eq!(
            add_pin_at(&path, "app", "Inject", "cmd; rm -rf /")["ok"],
            false
        );
        assert_eq!(
            add_pin_at(&path, "app", "Traverse", "../evil.exe")["ok"],
            false
        );

        let listed = list_pins_at(&path);
        assert_eq!(listed["count"], 3);

        // Remove pin
        let rem = remove_pin_at(&path, &p1_id);
        assert_eq!(rem["ok"], true);
        assert_eq!(rem["removed"], true);
        assert_eq!(rem["count"], 2);

        // Missing ID returns error
        assert_eq!(remove_pin_at(&path, "")["ok"], false);

        let _ = fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn boards_crud_and_in_place_update() {
        let path = temp_test_file("boards");

        assert_eq!(list_boards_at(&path)["count"], 0);

        let created = save_board_at(&path, "", "Architecture", "# Plan\n- Rust native");
        assert_eq!(created["ok"], true);
        let id = created["board"]["id"].as_str().unwrap().to_string();
        assert_eq!(created["count"], 1);

        // Update existing board in place
        let updated = save_board_at(&path, &id, "Architecture v2", "# Updated\n- Verified");
        assert_eq!(updated["ok"], true);
        assert_eq!(updated["count"], 1);
        assert_eq!(updated["board"]["title"], "Architecture v2");
        assert_eq!(updated["board"]["markdown"], "# Updated\n- Verified");

        // Second board
        let second = save_board_at(&path, "scratch-2", "Notes", "hello");
        assert_eq!(second["ok"], true);
        assert_eq!(second["count"], 2);

        // Delete board
        let del = delete_board_at(&path, &id);
        assert_eq!(del["ok"], true);
        assert_eq!(del["deleted"], true);
        assert_eq!(del["count"], 1);
        assert_eq!(delete_board_at(&path, "")["ok"], false);

        let _ = fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn recorder_state_idle_and_mode_whitelist() {
        let rec = new_recorder_state();
        let st = recording_status(&rec);
        assert_eq!(st["ok"], true);
        assert_eq!(st["recording"], false);
        assert_eq!(st["state"], "idle");

        // Stopping while idle returns clean non-crashing error
        let stop = stop_recording(&rec);
        assert_eq!(stop["ok"], false);
        assert_eq!(stop["error"], "not_recording");

        // Whitelist normalizes untrusted mode inputs safely
        assert_eq!(normalize_recording_mode("region"), "region");
        assert_eq!(normalize_recording_mode("window"), "window");
        assert_eq!(normalize_recording_mode("screen; rm -rf /"), "screen");
    }

    #[test]
    fn voice_command_router_sub_50ms_and_full_phrase_coverage() {
        let cases: &[(&str, &str, Option<&str>)] = &[
            ("open browser", "browser.open", Some("https://app.aitherium.com/one")),
            ("open chuzz", "chuzz.open", Some("")),
            ("start obscura", "obscura.start", None),
            ("Hey Aither, take a snip!", "snip.region", None),
            ("start recording", "record.region", Some("screen")),
            ("stop recording", "record.stop", None),
            ("zen mode", "shell.zen", Some("zen")),
            ("command cockpit", "shell.command", Some("command")),
            ("standard desktop", "shell.standard", Some("standard")),
            ("switch to hearth", "shell.tier.hearth", Some("hearth")),
            ("switch to uprize", "shell.tier.uprizeos", Some("uprizeos")),
            ("switch to fairies", "shell.tier.fairies", Some("fairies")),
            ("volume up", "audio.volume", Some("up")),
            ("volume down", "audio.volume", Some("down")),
            ("mute speaker", "audio.volume", Some("mute")),
            ("mute mic", "audio.volume", Some("mic_mute")),
            ("open terminal", "terminal.open", None),
            ("open files", "files.open", None),
            ("mission control", "settings.open", None),
            ("show avatar", "display.mode.avatar", Some("avatar")),
            ("show fairy", "display.mode.fairy", Some("fairy")),
            ("stay awake", "power.stay-awake", None),
            ("lock screen", "power.lock", None),
            ("open github.com", "browser.open", Some("https://github.com")),
            ("open openaw dot org", "browser.open", Some("https://openaw.org")),
            (
                "go to https://app.aitherium.com/one",
                "browser.open",
                Some("https://app.aitherium.com/one"),
            ),
        ];

        let started = Instant::now();
        for (phrase, expected_cmd, expected_arg) in cases {
            let res = route_voice_transcript(phrase);
            assert_eq!(res["matched"], true, "phrase failed to match: {phrase}");
            assert_eq!(
                res["cmd"], *expected_cmd,
                "wrong cmd for phrase: {phrase}"
            );
            if let Some(arg) = expected_arg {
                assert_eq!(res["arg"], *arg, "wrong arg for phrase: {phrase}");
            }
            assert!(
                !res["spokenReply"].as_str().unwrap_or("").is_empty(),
                "missing spokenReply for phrase: {phrase}"
            );
        }
        let elapsed_ms = started.elapsed().as_millis();
        assert!(
            elapsed_ms < 50,
            "voice router took {elapsed_ms}ms across {} phrases (expected <50ms)",
            cases.len()
        );

        // Unmatched conversational sentence & unsafe URL schemes must NOT match
        let nope = route_voice_transcript("tell me a poem about obsidian stars");
        assert_eq!(nope["matched"], false);
        assert_eq!(nope["transcript"], "tell me a poem about obsidian stars");

        let xss = route_voice_transcript("open javascript:alert(1)");
        assert_eq!(xss["matched"], false);

        let local = route_voice_transcript("open file:///etc/passwd");
        assert_eq!(local["matched"], false);
    }

    #[test]
    fn oobe_status_and_persistence() {
        let path = temp_test_file("oobe");

        let initial = oobe_status_at(&path);
        assert_eq!(initial["ok"], true);
        assert_eq!(initial["completed"], false);
        assert_eq!(initial["firstBoot"], true);
        assert_eq!(initial["tier"], "aitheros");
        assert_eq!(initial["localOnly"], true);

        let saved = complete_oobe_at(
            &path,
            &json!({
                "tier": "hearth",
                "localOnly": true,
                "bookmarksImported": true,
                "defaultBrowserSet": false,
                "completed": true
            }),
        );
        assert_eq!(saved["ok"], true);
        assert_eq!(saved["saved"], true);
        assert_eq!(saved["completed"], true);
        assert_eq!(saved["firstBoot"], false);
        assert_eq!(saved["tier"], "hearth");
        assert_eq!(saved["bookmarksImported"], true);

        // Reload from disk verifies persistence
        let reloaded = oobe_status_at(&path);
        assert_eq!(reloaded["completed"], true);
        assert_eq!(reloaded["tier"], "hearth");
        assert_eq!(reloaded["bookmarksImported"], true);

        // Invalid tier safely normalizes to "aitheros"
        let normalized = complete_oobe_at(&path, &json!({ "tier": "evil;tier" }));
        assert_eq!(normalized["tier"], "aitheros");

        let _ = fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn html_surfaces_have_zero_innerhtml_and_required_endpoints() {
        for (name, html) in [
            ("AITHER_PINS_BOARD_HTML", AITHER_PINS_BOARD_HTML),
            ("AITHER_OOBE_HTML", AITHER_OOBE_HTML),
        ] {
            let lower = html.to_ascii_lowercase();
            assert!(
                !lower.contains("innerhtml"),
                "{name} must not contain innerHTML"
            );
            assert!(
                !lower.contains("outerhtml"),
                "{name} must not contain outerHTML"
            );
            assert!(
                !lower.contains("insertadjacenthtml"),
                "{name} must not contain insertAdjacentHTML"
            );
            assert!(
                !lower.contains("document.write"),
                "{name} must not contain document.write"
            );
            assert!(
                html.contains("createElement") && html.contains("textContent"),
                "{name} must use createElement + textContent"
            );
        }

        assert!(AITHER_PINS_BOARD_HTML.contains("/api/pins"));
        assert!(AITHER_PINS_BOARD_HTML.contains("/api/boards"));
        assert!(AITHER_PINS_BOARD_HTML.contains("/api/clipboard"));

        assert!(AITHER_OOBE_HTML.contains("/api/oobe"));
        assert!(AITHER_OOBE_HTML.contains("/api/browser/engines"));
        assert!(AITHER_OOBE_HTML.contains("/api/browser/import-chromium"));
    }
}
