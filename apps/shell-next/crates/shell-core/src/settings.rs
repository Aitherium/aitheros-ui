use std::fs;
use std::io;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::store::{ShellPaths, atomic_write_json, file_mtime_secs, now_unix_secs};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ThemePresetDefinition {
    pub id: &'static str,
    pub label: &'static str,
    pub accent: &'static str,
    pub accent_secondary: &'static str,
    pub bg_deep: &'static str,
    pub bg_base: &'static str,
    pub bg_surface: &'static str,
    pub bg_elevated: &'static str,
    pub border: &'static str,
}

pub const DARKGLASS_PRESETS: &[ThemePresetDefinition] = &[
    ThemePresetDefinition {
        id: "obsidian",
        label: "Obsidian",
        accent: "#22d3ee",
        accent_secondary: "#a78bfa",
        bg_deep: "#06080E",
        bg_base: "#090b10",
        bg_surface: "#0C0E13",
        bg_elevated: "#141925",
        border: "#1e2433",
    },
    ThemePresetDefinition {
        id: "aitherium-obsidian",
        label: "Aitherium Obsidian",
        accent: "#00E5FF",
        accent_secondary: "#b8c6db",
        bg_deep: "#07080B",
        bg_base: "#090B10",
        bg_surface: "#0E1118",
        bg_elevated: "#141925",
        border: "#1e2433",
    },
    ThemePresetDefinition {
        id: "uprizeos",
        label: "UprizeOS",
        accent: "#10b981",
        accent_secondary: "#f97316",
        bg_deep: "#080A0C",
        bg_base: "#0e1115",
        bg_surface: "#141920",
        bg_elevated: "#1d2530",
        border: "#1f2937",
    },
    ThemePresetDefinition {
        id: "gargbot",
        label: "GargBot",
        accent: "#f4b740",
        accent_secondary: "#3b82f6",
        bg_deep: "#0D1117",
        bg_base: "#161b22",
        bg_surface: "#1C2230",
        bg_elevated: "#262d3d",
        border: "#262d3d",
    },
    ThemePresetDefinition {
        id: "aither-gold",
        label: "Aither Gold",
        accent: "#f59e0b",
        accent_secondary: "#fbbf24",
        bg_deep: "#080705",
        bg_base: "#0e0c08",
        bg_surface: "#12100B",
        bg_elevated: "#1d1a11",
        border: "#2b2518",
    },
    ThemePresetDefinition {
        id: "emerald-ops",
        label: "Emerald Ops",
        accent: "#10b981",
        accent_secondary: "#34d399",
        bg_deep: "#050A08",
        bg_base: "#08100d",
        bg_surface: "#0B1410",
        bg_elevated: "#12211b",
        border: "#1a3028",
    },
    ThemePresetDefinition {
        id: "crimson-ops",
        label: "Crimson Ops",
        accent: "#f43f5e",
        accent_secondary: "#fb7185",
        bg_deep: "#0A0507",
        bg_base: "#10080b",
        bg_surface: "#140B0E",
        bg_elevated: "#211217",
        border: "#301920",
    },
    ThemePresetDefinition {
        id: "deep-violet",
        label: "Deep Violet",
        accent: "#a855f7",
        accent_secondary: "#c084fc",
        bg_deep: "#08060E",
        bg_base: "#0d0917",
        bg_surface: "#110C1B",
        bg_elevated: "#1b132b",
        border: "#291d40",
    },
    ThemePresetDefinition {
        id: "arctic-glass",
        label: "Arctic Glass",
        accent: "#38bdf8",
        accent_secondary: "#818cf8",
        bg_deep: "#060911",
        bg_base: "#0a0f1c",
        bg_surface: "#0D1320",
        bg_elevated: "#151e33",
        border: "#1e2b47",
    },
];

#[must_use]
pub fn preset_by_id(id: &str) -> &'static ThemePresetDefinition {
    DARKGLASS_PRESETS
        .iter()
        .find(|p| p.id == id)
        .unwrap_or(&DARKGLASS_PRESETS[1])
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ColorMode {
    Dark,
    Light,
}

impl Default for ColorMode {
    fn default() -> Self {
        Self::Dark
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DarkGlassThemeConfig {
    #[serde(default = "default_preset_id")]
    pub preset: String,
    #[serde(default)]
    pub mode: ColorMode,
    #[serde(default)]
    pub accent: String,
    #[serde(default)]
    pub accent_alt: String,
    #[serde(default)]
    pub accent_primary: String,
    #[serde(default)]
    pub accent_secondary: String,
    #[serde(default)]
    pub bg_deep: String,
    #[serde(default)]
    pub bg_base: String,
    #[serde(default)]
    pub bg_surface: String,
    #[serde(default)]
    pub bg_elevated: String,
    #[serde(default)]
    pub border: String,
    #[serde(default)]
    pub updated_at: u64,
}

fn default_preset_id() -> String {
    "aitherium-obsidian".to_owned()
}

impl Default for DarkGlassThemeConfig {
    fn default() -> Self {
        build_theme_config("aitherium-obsidian", ColorMode::Dark)
    }
}

#[must_use]
pub fn build_theme_config(preset_id: &str, mode: ColorMode) -> DarkGlassThemeConfig {
    let p = preset_by_id(preset_id);
    DarkGlassThemeConfig {
        preset: p.id.to_owned(),
        mode,
        accent: p.accent.to_owned(),
        accent_alt: p.accent_secondary.to_owned(),
        accent_primary: p.accent.to_owned(),
        accent_secondary: p.accent_secondary.to_owned(),
        bg_deep: p.bg_deep.to_owned(),
        bg_base: p.bg_base.to_owned(),
        bg_surface: p.bg_surface.to_owned(),
        bg_elevated: p.bg_elevated.to_owned(),
        border: p.border.to_owned(),
        updated_at: now_unix_secs(),
    }
}

pub fn normalize_theme_config(mut theme: DarkGlassThemeConfig) -> DarkGlassThemeConfig {
    let p = preset_by_id(&theme.preset);
    if theme.preset.trim().is_empty() {
        theme.preset = p.id.to_owned();
    }
    let primary = if !theme.accent_primary.is_empty() {
        theme.accent_primary.clone()
    } else if !theme.accent.is_empty() {
        theme.accent.clone()
    } else {
        p.accent.to_owned()
    };
    let secondary = if !theme.accent_secondary.is_empty() {
        theme.accent_secondary.clone()
    } else if !theme.accent_alt.is_empty() {
        theme.accent_alt.clone()
    } else {
        p.accent_secondary.to_owned()
    };
    theme.accent = primary.clone();
    theme.accent_primary = primary;
    theme.accent_alt = secondary.clone();
    theme.accent_secondary = secondary;
    if theme.bg_deep.is_empty() {
        theme.bg_deep = p.bg_deep.to_owned();
    }
    if theme.bg_base.is_empty() {
        theme.bg_base = p.bg_base.to_owned();
    }
    if theme.bg_surface.is_empty() {
        theme.bg_surface = p.bg_surface.to_owned();
    }
    if theme.bg_elevated.is_empty() {
        theme.bg_elevated = p.bg_elevated.to_owned();
    }
    if theme.border.is_empty() {
        theme.border = p.border.to_owned();
    }
    theme
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum AvatarMode {
    #[serde(rename = "orb2d")]
    Orb2d,
    #[serde(rename = "vrm-ondemand")]
    VrmOndemand,
}

impl Default for AvatarMode {
    fn default() -> Self {
        Self::Orb2d
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct ShellSettings {
    #[serde(default)]
    pub theme: DarkGlassThemeConfig,
    #[serde(default, alias = "avatar_mode")]
    pub avatar_mode: AvatarMode,
    #[serde(default, alias = "blitz_diagnostics")]
    pub blitz_diagnostics: bool,
}

fn read_theme_file(path: &Path) -> Option<(DarkGlassThemeConfig, u64)> {
    let raw = fs::read_to_string(path).ok()?;
    let mut cfg: DarkGlassThemeConfig = serde_json::from_str(&raw).ok()?;
    let stamp = if cfg.updated_at > 0 {
        cfg.updated_at
    } else {
        file_mtime_secs(path).unwrap_or(0)
    };
    cfg.updated_at = stamp;
    Some((normalize_theme_config(cfg), stamp))
}

/// Synchronize `~/.aither/darkglass-theme.json` and `~/.config/awnix/theme/darkglass-live.json`
/// by newest `updated_at` timestamp (seconds).
pub fn sync_darkglass_files(paths: &ShellPaths) -> io::Result<DarkGlassThemeConfig> {
    let aither_path = paths.aither_darkglass_path();
    let awnix_path = paths.awnix_darkglass_path();

    let aither = read_theme_file(&aither_path);
    let awnix = read_theme_file(&awnix_path);

    match (aither, awnix) {
        (Some((a_cfg, a_ts)), Some((w_cfg, w_ts))) => {
            if a_ts > w_ts {
                atomic_write_json(&awnix_path, &a_cfg)?;
                Ok(a_cfg)
            } else if w_ts > a_ts {
                atomic_write_json(&aither_path, &w_cfg)?;
                Ok(w_cfg)
            } else {
                Ok(a_cfg)
            }
        }
        (Some((a_cfg, _)), None) => {
            atomic_write_json(&awnix_path, &a_cfg)?;
            Ok(a_cfg)
        }
        (None, Some((w_cfg, _))) => {
            atomic_write_json(&aither_path, &w_cfg)?;
            Ok(w_cfg)
        }
        (None, None) => Ok(DarkGlassThemeConfig::default()),
    }
}

pub fn load_settings(paths: &ShellPaths) -> io::Result<ShellSettings> {
    let mut settings = if paths.shell_settings_path().exists() {
        let raw = fs::read_to_string(paths.shell_settings_path())?;
        serde_json::from_str::<ShellSettings>(&raw).unwrap_or_default()
    } else {
        ShellSettings::default()
    };

    let synced_theme = sync_darkglass_files(paths)?;
    if paths.aither_darkglass_path().exists() || paths.awnix_darkglass_path().exists() {
        settings.theme = synced_theme;
    } else {
        settings.theme = normalize_theme_config(settings.theme);
    }
    Ok(settings)
}

pub fn save_settings(paths: &ShellPaths, mut settings: ShellSettings) -> io::Result<ShellSettings> {
    settings.theme = normalize_theme_config(settings.theme);
    settings.theme.updated_at = now_unix_secs();
    atomic_write_json(&paths.aither_darkglass_path(), &settings.theme)?;
    atomic_write_json(&paths.awnix_darkglass_path(), &settings.theme)?;
    atomic_write_json(&paths.shell_settings_path(), &settings)?;
    Ok(settings)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn darkglass_sync_picks_newest_updated_at() {
        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));

        let mut older = build_theme_config("obsidian", ColorMode::Dark);
        older.updated_at = 1_700_000_100;
        atomic_write_json(&paths.aither_darkglass_path(), &older).unwrap();

        let mut newer = build_theme_config("gargbot", ColorMode::Dark);
        newer.updated_at = 1_700_000_500;
        atomic_write_json(&paths.awnix_darkglass_path(), &newer).unwrap();

        let synced = sync_darkglass_files(&paths).expect("sync");
        assert_eq!(synced.preset, "gargbot");
        assert_eq!(synced.accent_primary, "#f4b740");

        let aither_reloaded: DarkGlassThemeConfig =
            serde_json::from_str(&fs::read_to_string(paths.aither_darkglass_path()).unwrap())
                .unwrap();
        assert_eq!(aither_reloaded.preset, "gargbot");
        assert_eq!(aither_reloaded.updated_at, 1_700_000_500);
    }

    #[test]
    fn save_and_load_settings_roundtrip() {
        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));

        let settings = ShellSettings {
            theme: build_theme_config("uprizeos", ColorMode::Light),
            avatar_mode: AvatarMode::VrmOndemand,
            blitz_diagnostics: true,
        };
        let saved = save_settings(&paths, settings).expect("save");
        assert!(paths.aither_darkglass_path().exists());
        assert!(paths.awnix_darkglass_path().exists());
        assert!(paths.shell_settings_path().exists());

        let loaded = load_settings(&paths).expect("load");
        assert_eq!(loaded.theme.preset, saved.theme.preset);
        assert_eq!(loaded.theme.mode, ColorMode::Light);
        assert_eq!(loaded.avatar_mode, AvatarMode::VrmOndemand);
        assert!(loaded.blitz_diagnostics);
    }
}
