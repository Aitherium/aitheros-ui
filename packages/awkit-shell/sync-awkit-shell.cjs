#!/usr/bin/env node
"use strict";

/**
 * sync-awkit-shell.cjs — Single-source-of-truth sync & zero-drift verifier for @aitherium/awkit-shell.
 *
 * Canonical source:
 *   D:\aitheros-ui\packages\awkit-shell\
 *     ├── package.json
 *     ├── index.cjs
 *     ├── shared/window-classifier.js
 *     ├── shared/hotbar-manifest.json
 *     └── surfaces/*.{html,css}
 *
 * Sync targets (kept byte-identical so Windows & Linux never drift):
 *   1. D:\aitheros-ui\tokens\hotbar-manifest.json
 *   2. D:\aitheros-ui\desktop\windows\*.{html,css}
 *   3. D:\desk\vendor\hotbar-manifest.json
 *   4. D:\desk\vendor\awkit-shell\** (bundled inside app.asar for both Windows & Linux)
 *   5. D:\desk\electron\*.{html,css} (fallback copies for any legacy direct-path loader)
 *
 * Usage:
 *   node sync-awkit-shell.cjs          # sync all targets
 *   node sync-awkit-shell.cjs --check  # exit 0 iff zero drift, exit 1 with diff list otherwise
 */

const fs = require("node:fs");
const path = require("node:path");

const PKG_ROOT = __dirname;
const UI_ROOT = path.resolve(PKG_ROOT, "..", "..");

function resolveDeskRoot(override) {
  if (override) return path.resolve(override);
  if (process.env.AWDESK_ROOT) return path.resolve(process.env.AWDESK_ROOT);
  const inRepo = path.resolve(UI_ROOT, "apps", "desk");
  if (fs.existsSync(path.join(inRepo, "package.json"))) return inRepo;
  const sibling = path.resolve(UI_ROOT, "..", "desk");
  if (fs.existsSync(path.join(sibling, "package.json"))) return sibling;
  const winDefault = process.platform === "win32" ? "D:\\desk" : "/var/mnt/d/desk";
  if (fs.existsSync(path.join(winDefault, "package.json"))) return winDefault;
  return inRepo;
}

function buildSyncPairs(deskRoot = resolveDeskRoot()) {
  const pairs = [];
  const surfacesDir = path.join(PKG_ROOT, "surfaces");
  const sharedDir = path.join(PKG_ROOT, "shared");
  const deskVendorPkg = path.join(deskRoot, "vendor", "awkit-shell");

  // Core package files -> D:\desk\vendor\awkit-shell\
  for (const rel of ["package.json", "index.cjs"]) {
    pairs.push({
      src: path.join(PKG_ROOT, rel),
      dst: path.join(deskVendorPkg, rel),
      group: "vendor-pkg",
    });
  }

  // Shared modules, styles & manifests
  const sharedFiles = fs.readdirSync(sharedDir).filter((f) => /\.(js|cjs|json|css)$/i.test(f)).sort();
  for (const f of sharedFiles) {
    const src = path.join(sharedDir, f);
    pairs.push({ src, dst: path.join(deskVendorPkg, "shared", f), group: "vendor-shared" });
    pairs.push({ src, dst: path.join(UI_ROOT, "desktop", "windows", "shared", f), group: "windows-shared" });
    pairs.push({ src, dst: path.join(deskRoot, "electron", "shared", f), group: "desk-electron-shared" });
  }

  // Linux Hyprland / platform drop-ins (synced into vendor/awkit-shell/linux/)
  const linuxDir = path.join(PKG_ROOT, "linux");
  if (fs.existsSync(linuxDir)) {
    const linuxFiles = fs.readdirSync(linuxDir).filter((f) => /\.(conf|json|sh)$/i.test(f)).sort();
    for (const f of linuxFiles) {
      const src = path.join(linuxDir, f);
      pairs.push({ src, dst: path.join(deskVendorPkg, "linux", f), group: "vendor-linux" });
    }
  }

  // Canonical hotbar manifest -> tokens/ and D:\desk\vendor\
  const manifestSrc = path.join(sharedDir, "hotbar-manifest.json");
  pairs.push({
    src: manifestSrc,
    dst: path.join(UI_ROOT, "tokens", "hotbar-manifest.json"),
    group: "tokens-manifest",
  });
  pairs.push({
    src: manifestSrc,
    dst: path.join(deskRoot, "vendor", "hotbar-manifest.json"),
    group: "desk-manifest",
  });

  // Canonical HTML/CSS surfaces -> vendor/awkit-shell/surfaces, desktop/windows, and desk/electron
  const surfaceFiles = fs.readdirSync(surfacesDir).filter((f) => /\.(html|css)$/i.test(f)).sort();
  for (const f of surfaceFiles) {
    const src = path.join(surfacesDir, f);
    pairs.push({ src, dst: path.join(deskVendorPkg, "surfaces", f), group: "vendor-surfaces" });
    pairs.push({ src, dst: path.join(UI_ROOT, "desktop", "windows", f), group: "ui-windows" });
    pairs.push({ src, dst: path.join(deskRoot, "electron", f), group: "desk-electron" });
  }

  // Canonical Win32 window-fx module -> apps/desk/electron/window-fx-win.cjs
  const winFxSrc = path.join(UI_ROOT, "desktop", "windows", "window-fx-win.cjs");
  if (fs.existsSync(winFxSrc)) {
    pairs.push({
      src: winFxSrc,
      dst: path.join(deskRoot, "electron", "window-fx-win.cjs"),
      group: "desk-window-fx",
    });
  }

  return pairs;
}

function transformSurfaceForTarget(filename, group, buf) {
  if ((group === "ui-windows" || group === "desk-electron") && /\.html$/i.test(filename)) {
    const rewritten = buf.toString("utf8").replace(/(["'])\.\.\/shared\//g, "$1./shared/");
    return Buffer.from(rewritten, "utf8");
  }
  return buf;
}

function runSync({ check = false, deskRoot = resolveDeskRoot() } = {}) {
  const pairs = buildSyncPairs(deskRoot);
  const drifted = [];
  const synced = [];

  for (const p of pairs) {
    const rawSrcBuf = fs.readFileSync(p.src);
    const srcBuf = transformSurfaceForTarget(path.basename(p.src), p.group, rawSrcBuf);
    let dstBuf = null;
    try {
      dstBuf = fs.readFileSync(p.dst);
    } catch {
      dstBuf = null;
    }
    const norm = (b) => Buffer.from(b.toString("utf8").replace(/\r\n/g, "\n"), "utf8");
    const equal =
      dstBuf !== null &&
      (Buffer.compare(srcBuf, dstBuf) === 0 || Buffer.compare(norm(srcBuf), norm(dstBuf)) === 0);
    if (equal) continue;
    if (check) {
      drifted.push({ src: p.src, dst: p.dst, group: p.group, missing: dstBuf === null });
    } else {
      fs.mkdirSync(path.dirname(p.dst), { recursive: true });
      fs.writeFileSync(p.dst, srcBuf);
      synced.push({ src: p.src, dst: p.dst, group: p.group });
    }
  }

  return {
    ok: check ? drifted.length === 0 : true,
    total: pairs.length,
    synced,
    drifted,
    deskRoot,
  };
}

if (require.main === module) {
  const args = process.argv.slice(2);
  const check = args.includes("--check");
  const deskIdx = args.indexOf("--desk");
  const deskRoot = deskIdx >= 0 && args[deskIdx + 1] ? args[deskIdx + 1] : resolveDeskRoot();
  const res = runSync({ check, deskRoot });
  if (check) {
    if (res.ok) {
      console.log(`awkit-shell parity OK: ${res.total}/${res.total} files byte-identical (desk=${res.deskRoot})`);
      process.exit(0);
    } else {
      console.error(`awkit-shell DRIFT DETECTED (${res.drifted.length}/${res.total} files):`);
      for (const d of res.drifted) {
        console.error(`  [${d.group}] ${d.missing ? "MISSING" : "DIFF"} ${d.dst}  <-  ${d.src}`);
      }
      process.exit(1);
    }
  } else {
    console.log(`awkit-shell synced ${res.synced.length} updated file(s) (${res.total} tracked, desk=${res.deskRoot})`);
    process.exit(0);
  }
}

module.exports = {
  PKG_ROOT,
  UI_ROOT,
  resolveDeskRoot,
  buildSyncPairs,
  transformSurfaceForTarget,
  runSync,
};
