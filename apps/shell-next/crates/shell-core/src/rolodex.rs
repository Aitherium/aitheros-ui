use std::collections::BTreeMap;
use std::fs;
use std::io;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::store::{ShellPaths, atomic_write_json};

pub const ROLODEX_SCHEMA_VERSION: u32 = 19;
pub const MIN_ROLODEX_SCHEMA_VERSION: u32 = 15;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RolodexItem {
    pub id: String,
    pub title: String,
    #[serde(default)]
    pub subtitle: String,
    pub kind: String,
    pub target: String,
    #[serde(default = "default_deck")]
    pub deck: String,
    #[serde(default)]
    pub favorite: bool,
    #[serde(default = "default_open_mode")]
    pub open_mode: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub desktop_file: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub icon: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub admin_only: Option<bool>,
    #[serde(default)]
    pub order: i64,
    #[serde(flatten)]
    pub extra: BTreeMap<String, Value>,
}

fn default_deck() -> String {
    "Custom".to_owned()
}

fn default_open_mode() -> String {
    "window".to_owned()
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct RolodexDocument {
    #[serde(default = "default_rolodex_version")]
    pub version: u32,
    #[serde(default)]
    pub items: Vec<RolodexItem>,
    #[serde(flatten)]
    pub extra: BTreeMap<String, Value>,
}

fn default_rolodex_version() -> u32 {
    ROLODEX_SCHEMA_VERSION
}

impl Default for RolodexDocument {
    fn default() -> Self {
        Self {
            version: ROLODEX_SCHEMA_VERSION,
            items: default_rolodex_items(),
            extra: BTreeMap::new(),
        }
    }
}

#[must_use]
pub fn default_rolodex_items() -> Vec<RolodexItem> {
    let item = |id: &str,
                title: &str,
                subtitle: &str,
                kind: &str,
                target: &str,
                deck: &str,
                favorite: bool,
                admin_only: Option<bool>,
                order: i64| RolodexItem {
        id: id.to_owned(),
        title: title.to_owned(),
        subtitle: subtitle.to_owned(),
        kind: kind.to_owned(),
        target: target.to_owned(),
        deck: deck.to_owned(),
        favorite,
        open_mode: "window".to_owned(),
        desktop_file: None,
        icon: None,
        admin_only,
        order,
        extra: BTreeMap::new(),
    };

    vec![
        item(
            "decisions",
            "Decisions",
            "Native Decision Cards Queue & Local Triage (:9446/decisions)",
            "app",
            "decisions",
            "Ops",
            true,
            None,
            0,
        ),
        item(
            "swarm-board",
            "Swarm Board",
            "Multi-agent Swarms & Local awsh Sessions (:9446/swarm)",
            "app",
            "swarm",
            "Ops",
            true,
            None,
            1,
        ),
        item(
            "fusion-center",
            "Fusion Center",
            "MicroScheduler, Model Tiers & Sovereign Routing (:8150)",
            "app",
            "fusion-center",
            "Ops",
            true,
            Some(true),
            2,
        ),
        item(
            "aitherone",
            "AitherOne Office",
            "Local-first Docs, Sheets, Slides & Notebooks (:8224)",
            "app",
            "aitherone",
            "Create",
            true,
            None,
            3,
        ),
        item(
            "iris-media",
            "Iris & Eusyra Studio",
            "Image, Video, Characters & Audio (:9446/studio)",
            "app",
            "media-studio",
            "Create",
            true,
            None,
            4,
        ),
        item(
            "darkmatters",
            "Dark Matters",
            "The Lattice Realm — 3D World & RPG",
            "app",
            "darkmatters",
            "Play",
            false,
            Some(true),
            5,
        ),
        item(
            "openaw",
            "openAW.org",
            "Open agentic collaboration & workspaces",
            "url",
            "https://www.openaw.org/",
            "Ops",
            true,
            None,
            6,
        ),
    ]
}

pub fn load_rolodex(paths: &ShellPaths) -> io::Result<RolodexDocument> {
    let path = paths.rolodex_path();
    if !path.exists() {
        return Ok(RolodexDocument::default());
    }
    let raw = fs::read_to_string(&path)?;
    let mut doc: RolodexDocument = serde_json::from_str(&raw)
        .map_err(|err| io::Error::new(io::ErrorKind::InvalidData, err))?;
    if doc.version < MIN_ROLODEX_SCHEMA_VERSION {
        doc.version = ROLODEX_SCHEMA_VERSION;
    }
    Ok(doc)
}

pub fn save_rolodex(paths: &ShellPaths, mut doc: RolodexDocument) -> io::Result<RolodexDocument> {
    let path = paths.rolodex_path();
    let existing_version = if path.exists() {
        fs::read_to_string(&path)
            .ok()
            .and_then(|raw| serde_json::from_str::<RolodexDocument>(&raw).ok())
            .map_or(0, |d| d.version)
    } else {
        0
    };
    doc.version = doc
        .version
        .max(existing_version)
        .max(ROLODEX_SCHEMA_VERSION);

    for (idx, item) in doc.items.iter_mut().enumerate() {
        item.order = idx as i64;
    }

    atomic_write_json(&path, &doc)?;
    Ok(doc)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rolodex_preserves_unknown_fields_and_never_downgrades_version() {
        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));

        fs::create_dir_all(paths.rolodex_path().parent().unwrap()).unwrap();
        let existing = serde_json::json!({
            "version": 21,
            "tenantScope": "tnt_aitherium",
            "items": [
                {
                    "id": "custom-1",
                    "title": "Custom Tool",
                    "subtitle": "Sub",
                    "kind": "app",
                    "target": "custom",
                    "deck": "Ops",
                    "favorite": true,
                    "openMode": "window",
                    "order": 0,
                    "customBadge": "beta"
                }
            ]
        });
        fs::write(
            paths.rolodex_path(),
            serde_json::to_vec_pretty(&existing).unwrap(),
        )
        .unwrap();

        let loaded = load_rolodex(&paths).expect("load");
        assert_eq!(loaded.version, 21);
        assert_eq!(
            loaded.extra.get("tenantScope"),
            Some(&Value::String("tnt_aitherium".into()))
        );
        assert_eq!(
            loaded.items[0].extra.get("customBadge"),
            Some(&Value::String("beta".into()))
        );

        let mut downgraded = loaded.clone();
        downgraded.version = 2;
        let saved = save_rolodex(&paths, downgraded).expect("save");
        assert_eq!(saved.version, 21);

        let reloaded = load_rolodex(&paths).expect("reload");
        assert_eq!(reloaded.version, 21);
        assert_eq!(
            reloaded.extra.get("tenantScope"),
            Some(&Value::String("tnt_aitherium".into()))
        );
        assert_eq!(
            reloaded.items[0].extra.get("customBadge"),
            Some(&Value::String("beta".into()))
        );
    }
}
