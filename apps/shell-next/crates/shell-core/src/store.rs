use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Serialize;

static TEMP_COUNTER: AtomicU64 = AtomicU64::new(1);

#[derive(Debug, Clone)]
pub struct ShellPaths {
    pub aither_dir: PathBuf,
    pub awnix_config_dir: PathBuf,
}

impl ShellPaths {
    #[must_use]
    pub fn from_system() -> Self {
        let home = dirs::home_dir().unwrap_or_else(|| PathBuf::from("."));
        let aither_dir = home.join(".aither");
        let awnix_config_dir = home.join(".config").join("awnix");
        Self {
            aither_dir,
            awnix_config_dir,
        }
    }

    #[must_use]
    pub fn from_roots(aither_dir: impl Into<PathBuf>, awnix_config_dir: impl Into<PathBuf>) -> Self {
        Self {
            aither_dir: aither_dir.into(),
            awnix_config_dir: awnix_config_dir.into(),
        }
    }

    #[must_use]
    pub fn decisions_dir(&self) -> PathBuf {
        self.aither_dir.join("decisions")
    }

    #[must_use]
    pub fn decision_answers_dir(&self) -> PathBuf {
        self.decisions_dir().join("answered")
    }

    #[must_use]
    pub fn credentials_dir(&self) -> PathBuf {
        self.aither_dir.join("credentials")
    }

    #[must_use]
    pub fn rolodex_path(&self) -> PathBuf {
        self.awnix_config_dir.join("rolodex.json")
    }

    #[must_use]
    pub fn workspace_path(&self) -> PathBuf {
        self.aither_dir.join("workspace.json")
    }

    #[must_use]
    pub fn workspaces_catalog_path(&self) -> PathBuf {
        self.aither_dir.join("workspaces.json")
    }

    #[must_use]
    pub fn active_workspace_path(&self) -> PathBuf {
        self.aither_dir.join("active-workspace.json")
    }

    #[must_use]
    pub fn desk_tenant_path(&self) -> PathBuf {
        self.aither_dir.join("desk-tenant.json")
    }

    #[must_use]
    pub fn aither_darkglass_path(&self) -> PathBuf {
        self.aither_dir.join("darkglass-theme.json")
    }

    #[must_use]
    pub fn awnix_darkglass_path(&self) -> PathBuf {
        self.awnix_config_dir.join("theme").join("darkglass-live.json")
    }

    #[must_use]
    pub fn shell_settings_path(&self) -> PathBuf {
        self.aither_dir.join("shell-settings.json")
    }

    #[must_use]
    pub fn hud_state_path(&self) -> PathBuf {
        self.aither_dir.join("hud-state.json")
    }
}

#[must_use]
pub fn now_unix_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs())
}

#[must_use]
pub fn now_iso8601_utc() -> String {
    // Civil-from-days formatting without pulling in chrono.
    let secs = now_unix_secs();
    let days = (secs / 86_400) as i64;
    let rem = secs % 86_400;
    let hour = rem / 3_600;
    let minute = (rem % 3_600) / 60;
    let second = rem % 60;

    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = (z - era * 146_097) as u64;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let y = (yoe as i64) + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = y + if m <= 2 { 1 } else { 0 };
    format!("{year:04}-{m:02}-{d:02}T{hour:02}:{minute:02}:{second:02}Z")
}

pub fn atomic_write_bytes(path: &Path, bytes: &[u8], _secret_mode: bool) -> io::Result<()> {
    let parent = path
        .parent()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "path has no parent"))?;
    fs::create_dir_all(parent)?;

    let seq = TEMP_COUNTER.fetch_add(1, Ordering::Relaxed);
    let pid = std::process::id();
    let file_name = path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("data");
    let tmp_path = parent.join(format!(".{file_name}.tmp.{pid}.{seq}"));

    {
        let mut options = fs::OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        if _secret_mode {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        let mut file = options.open(&tmp_path)?;
        file.write_all(bytes)?;
        file.sync_all()?;
    }

    #[cfg(unix)]
    if _secret_mode {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&tmp_path, fs::Permissions::from_mode(0o600));
    }

    match fs::rename(&tmp_path, path) {
        Ok(()) => Ok(()),
        Err(err) => {
            // On some Windows filesystems replacing an existing file via rename can fail
            // if attributes or concurrent readers exist; retry after removing target.
            #[cfg(windows)]
            {
                if path.exists() {
                    let _ = fs::remove_file(path);
                    if fs::rename(&tmp_path, path).is_ok() {
                        return Ok(());
                    }
                }
            }
            let _ = fs::remove_file(&tmp_path);
            Err(err)
        }
    }
}

pub fn atomic_write_json<T: Serialize>(path: &Path, value: &T) -> io::Result<()> {
    let json = serde_json::to_vec_pretty(value)
        .map_err(|err| io::Error::new(io::ErrorKind::InvalidData, err))?;
    atomic_write_bytes(path, &json, false)
}

pub fn file_mtime_secs(path: &Path) -> Option<u64> {
    fs::metadata(path)
        .ok()?
        .modified()
        .ok()?
        .duration_since(UNIX_EPOCH)
        .ok()
        .map(|d| d.as_secs())
}
