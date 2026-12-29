"use strict";

const fs = require("node:fs");
const path = require("node:path");
const classifier = require("./shared/window-classifier.js");
const winControls = require("./shared/win-controls.js");
const workspaceSync = require("./shared/workspace-sync.js");

const PACKAGE_ROOT = __dirname;
const SURFACES_DIR = path.join(PACKAGE_ROOT, "surfaces");
const SHARED_DIR = path.join(PACKAGE_ROOT, "shared");
const LINUX_DIR = path.join(PACKAGE_ROOT, "linux");
const MANIFEST_PATH = path.join(SHARED_DIR, "hotbar-manifest.json");
const WIN_CONTROLS_CSS_PATH = path.join(SHARED_DIR, "win-controls.css");
const WIN_CONTROLS_JS_PATH = path.join(SHARED_DIR, "win-controls.js");
const WORKSPACE_SYNC_CONTRACT_PATH = path.join(SHARED_DIR, "workspace-sync-contract.json");
const HYPR_RULES_PATH = path.join(LINUX_DIR, "70-awkit-unified-shell.conf");

const SURFACE_MAP = Object.freeze({
  hotbar: "encasing-shell-hotbar.html",
  winstrip: "encasing-shell-winstrip.html",
  topbar: "encasing-shell-topbar.html",
  workspaceMenu: "encasing-shell-workspace-menu.html",
  left: "encasing-shell-left.html",
  right: "encasing-shell-right.html",
  bubble: "encasing-shell-bubble.html",
  osd: "encasing-shell-osd.html",
  radial: "radial-constellation.html",
  launcher: "encasing-shell-launcher.html",
  missionControl: "encasing-shell-mission-control.html",
  mesh: "encasing-shell-mesh.html",
  winfx: "encasing-shell-winfx.html",
  tenant: "tenant-shell.html",
  homeos: "homeos-shell.html",
  uprizeos: "uprizeos-shell.html",
  aitherBeadspace: "aither-beadspace.html",
});

function resolveSurfacePath(nameOrFilename) {
  const mapped = SURFACE_MAP[nameOrFilename] || String(nameOrFilename || "");
  const clean = path.basename(mapped);
  const full = path.join(SURFACES_DIR, clean);
  if (!fs.existsSync(full) && /beadspace\.html$/i.test(clean)) {
    const canonical = path.join(SURFACES_DIR, "aither-beadspace.html");
    if (fs.existsSync(canonical)) return canonical;
  }
  return fs.existsSync(full) ? full : null;
}

function readHotbarManifest() {
  try {
    return JSON.parse(fs.readFileSync(MANIFEST_PATH, "utf8"));
  } catch {
    return null;
  }
}

function readWorkspaceSyncContract() {
  try {
    return JSON.parse(fs.readFileSync(WORKSPACE_SYNC_CONTRACT_PATH, "utf8"));
  } catch {
    return null;
  }
}

module.exports = {
  PACKAGE_ROOT,
  SURFACES_DIR,
  SHARED_DIR,
  LINUX_DIR,
  MANIFEST_PATH,
  WIN_CONTROLS_CSS_PATH,
  WIN_CONTROLS_JS_PATH,
  WORKSPACE_SYNC_CONTRACT_PATH,
  HYPR_RULES_PATH,
  SURFACE_MAP,
  resolveSurfacePath,
  readHotbarManifest,
  readWorkspaceSyncContract,
  winControls,
  workspaceSync,
  ...classifier,
};
