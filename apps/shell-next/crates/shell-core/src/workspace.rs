use std::collections::BTreeMap;
use std::fs;
use std::io;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::store::{ShellPaths, atomic_write_json, now_iso8601_utc};

pub const WORKSPACE_SCHEMA_VERSION: u32 = 1;
pub const PLATFORM_TENANT_ID: &str = "tnt_aitherium";

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WorkspaceProfile {
    #[serde(default = "default_schema_version")]
    pub schema_version: u32,
    pub id: String,
    pub name: String,
    pub brand: String,
    #[serde(default)]
    pub brand_subtitle: String,
    pub slug: String,
    pub tenant_id: String,
    pub portal_url: String,
    pub api_base_url: String,
    pub oidc_issuer: String,
    pub accent: String,
    pub theme: String,
    #[serde(default = "default_tier")]
    pub tier: String,
    #[serde(default)]
    pub updated_at: String,
    #[serde(flatten)]
    pub extra: BTreeMap<String, Value>,
}

fn default_schema_version() -> u32 {
    WORKSPACE_SCHEMA_VERSION
}

fn default_tier() -> String {
    "tenant".to_owned()
}

#[must_use]
pub fn default_workspaces() -> Vec<WorkspaceProfile> {
    vec![
        WorkspaceProfile {
            schema_version: WORKSPACE_SCHEMA_VERSION,
            id: "aitherium".to_owned(),
            name: "Aitherium".to_owned(),
            brand: "Aitherium".to_owned(),
            brand_subtitle: "AitherOS Prime".to_owned(),
            slug: "aitherium".to_owned(),
            tenant_id: "tnt_aitherium".to_owned(),
            portal_url: "https://app.aitherium.com".to_owned(),
            api_base_url: "https://api.aitherium.com".to_owned(),
            oidc_issuer: "https://auth.aitherium.com".to_owned(),
            accent: "#00E5FF".to_owned(),
            theme: "aitherium-obsidian".to_owned(),
            tier: "prime".to_owned(),
            updated_at: "2026-12-14T00:00:00Z".to_owned(),
            extra: BTreeMap::new(),
        },
        WorkspaceProfile {
            schema_version: WORKSPACE_SCHEMA_VERSION,
            id: "garg".to_owned(),
            name: "GargBot".to_owned(),
            brand: "GargBot".to_owned(),
            brand_subtitle: "Garg Consulting".to_owned(),
            slug: "garg".to_owned(),
            tenant_id: "tnt_garg".to_owned(),
            portal_url: "https://garg.aitherium.com".to_owned(),
            api_base_url: "https://garg-api.aitherium.com".to_owned(),
            oidc_issuer: "https://auth.aitherium.com".to_owned(),
            accent: "#f4b740".to_owned(),
            theme: "gargbot".to_owned(),
            tier: "tenant".to_owned(),
            updated_at: "2026-12-14T00:00:00Z".to_owned(),
            extra: BTreeMap::new(),
        },
        WorkspaceProfile {
            schema_version: WORKSPACE_SCHEMA_VERSION,
            id: "uprize".to_owned(),
            name: "UprizeOS".to_owned(),
            brand: "UprizeOS".to_owned(),
            brand_subtitle: "Human-First Sovereign OS".to_owned(),
            slug: "uprize".to_owned(),
            tenant_id: "tnt_uprize".to_owned(),
            portal_url: "https://app.aitherium.com/uprize".to_owned(),
            api_base_url: "https://api.aitherium.com".to_owned(),
            oidc_issuer: "https://auth.aitherium.com".to_owned(),
            accent: "#10b981".to_owned(),
            theme: "uprizeos".to_owned(),
            tier: "upstream".to_owned(),
            updated_at: "2026-12-14T00:00:00Z".to_owned(),
            extra: BTreeMap::new(),
        },
    ]
}

pub fn load_workspace(paths: &ShellPaths) -> io::Result<WorkspaceProfile> {
    let path = paths.workspace_path();
    if !path.exists() {
        return Ok(default_workspaces().into_iter().next().unwrap());
    }
    let raw = fs::read_to_string(&path)?;
    let mut profile: WorkspaceProfile = serde_json::from_str(&raw)
        .map_err(|err| io::Error::new(io::ErrorKind::InvalidData, err))?;
    profile.schema_version = WORKSPACE_SCHEMA_VERSION;
    Ok(profile)
}

pub fn list_workspaces(paths: &ShellPaths) -> io::Result<Vec<WorkspaceProfile>> {
    let mut result = default_workspaces();
    let catalog_path = paths.workspaces_catalog_path();
    if catalog_path.exists() {
        if let Ok(raw) = fs::read_to_string(&catalog_path) {
            if let Ok(custom) = serde_json::from_str::<Vec<WorkspaceProfile>>(&raw) {
                for ws in custom {
                    if let Some(slot) = result.iter_mut().find(|existing| existing.id == ws.id) {
                        *slot = ws;
                    } else {
                        result.push(ws);
                    }
                }
            }
        }
    }
    if paths.workspace_path().exists() {
        if let Ok(active) = load_workspace(paths) {
            if let Some(slot) = result.iter_mut().find(|existing| existing.id == active.id) {
                *slot = active;
            } else {
                result.push(active);
            }
        }
    }
    Ok(result)
}

#[derive(Serialize)]
struct ActiveWorkspaceMirror {
    schema_version: u32,
    id: String,
    name: String,
    brand: String,
    slug: String,
    tenant_id: String,
    portal_url: String,
    api_base_url: String,
    oidc_issuer: String,
    accent: String,
    theme: String,
    #[serde(rename = "updatedAt")]
    updated_at_camel: String,
}

#[derive(Serialize)]
struct DeskTenantMirror {
    tenant_id: String,
    slug: String,
    name: String,
    brand: String,
    host: String,
    accent: String,
    theme: String,
    portal_url: String,
    api_base_url: String,
    oidc_issuer: String,
    updated_at: String,
}

fn derive_host_from_portal_url(portal_url: &str) -> String {
    let trimmed = portal_url.trim();
    let without_scheme = trimmed
        .strip_prefix("https://")
        .or_else(|| trimmed.strip_prefix("http://"))
        .unwrap_or(trimmed);
    let authority = without_scheme.split('/').next().unwrap_or("");
    authority.split(':').next().unwrap_or("").to_owned()
}

pub fn switch_workspace(
    paths: &ShellPaths,
    mut workspace: WorkspaceProfile,
) -> io::Result<WorkspaceProfile> {
    workspace.schema_version = WORKSPACE_SCHEMA_VERSION;
    workspace.updated_at = now_iso8601_utc();
    // Never write layout_mode or top_bar_mode into workspace files.
    workspace.extra.remove("layout_mode");
    workspace.extra.remove("top_bar_mode");

    atomic_write_json(&paths.workspace_path(), &workspace)?;

    let active_mirror = ActiveWorkspaceMirror {
        schema_version: WORKSPACE_SCHEMA_VERSION,
        id: workspace.id.clone(),
        name: workspace.name.clone(),
        brand: workspace.brand.clone(),
        slug: workspace.slug.clone(),
        tenant_id: workspace.tenant_id.clone(),
        portal_url: workspace.portal_url.clone(),
        api_base_url: workspace.api_base_url.clone(),
        oidc_issuer: workspace.oidc_issuer.clone(),
        accent: workspace.accent.clone(),
        theme: workspace.theme.clone(),
        updated_at_camel: workspace.updated_at.clone(),
    };
    atomic_write_json(&paths.active_workspace_path(), &active_mirror)?;

    let desk_tenant = paths.desk_tenant_path();
    if workspace.tenant_id == PLATFORM_TENANT_ID {
        if desk_tenant.exists() {
            fs::remove_file(&desk_tenant)?;
        }
    } else {
        let host = workspace
            .extra
            .get("host")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(ToOwned::to_owned)
            .unwrap_or_else(|| derive_host_from_portal_url(&workspace.portal_url));
        let tenant_mirror = DeskTenantMirror {
            tenant_id: workspace.tenant_id.clone(),
            slug: workspace.slug.clone(),
            name: workspace.name.clone(),
            brand: workspace.brand.clone(),
            host,
            accent: workspace.accent.clone(),
            theme: workspace.theme.clone(),
            portal_url: workspace.portal_url.clone(),
            api_base_url: workspace.api_base_url.clone(),
            oidc_issuer: workspace.oidc_issuer.clone(),
            updated_at: workspace.updated_at.clone(),
        };
        atomic_write_json(&desk_tenant, &tenant_mirror)?;
    }

    Ok(workspace)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn workspace_switch_updates_mirrors_and_cleans_platform_desk_tenant() {
        let dir = tempfile::tempdir().expect("tempdir");
        let paths = ShellPaths::from_roots(dir.path().join("aither"), dir.path().join("awnix"));

        let mut garg = default_workspaces()
            .into_iter()
            .find(|w| w.tenant_id == "tnt_garg")
            .unwrap();
        garg.extra
            .insert("custom_region".into(), Value::String("us-east".into()));
        garg.extra
            .insert("layout_mode".into(), Value::String("ignored".into()));
        garg.extra
            .insert("top_bar_mode".into(), Value::String("ignored".into()));

        let switched = switch_workspace(&paths, garg).expect("switch to garg");
        assert_eq!(switched.tenant_id, "tnt_garg");
        assert!(paths.workspace_path().exists());
        assert!(paths.active_workspace_path().exists());
        assert!(paths.desk_tenant_path().exists());

        let ws_raw = fs::read_to_string(paths.workspace_path()).unwrap();
        assert!(!ws_raw.contains("layout_mode"));
        assert!(!ws_raw.contains("top_bar_mode"));
        assert!(ws_raw.contains("custom_region"));

        let active_raw = fs::read_to_string(paths.active_workspace_path()).unwrap();
        let active_json: Value = serde_json::from_str(&active_raw).unwrap();
        assert!(active_raw.contains("updatedAt"));
        assert_eq!(active_json["portal_url"], "https://garg.aitherium.com");
        assert_eq!(active_json["api_base_url"], "https://garg-api.aitherium.com");
        assert_eq!(active_json["oidc_issuer"], "https://auth.aitherium.com");

        let desk_raw = fs::read_to_string(paths.desk_tenant_path()).unwrap();
        let desk_json: Value = serde_json::from_str(&desk_raw).unwrap();
        assert_eq!(desk_json["host"], "garg.aitherium.com");
        assert_eq!(desk_json["name"], "GargBot");
        assert_eq!(desk_json["oidc_issuer"], "https://auth.aitherium.com");

        // Switch back to platform tenant tnt_aitherium -> desk-tenant.json must be removed.
        let prime = default_workspaces().into_iter().next().unwrap();
        switch_workspace(&paths, prime).expect("switch to aitherium");
        assert!(!paths.desk_tenant_path().exists());
    }
}
