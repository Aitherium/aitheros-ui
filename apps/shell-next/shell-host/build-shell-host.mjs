#!/usr/bin/env node
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(__dirname, "../../..");
const surfacesSrc = join(repoRoot, "packages/awkit-shell/surfaces");
const tokensSrc = join(repoRoot, "tokens");
const outDir = resolve(process.argv[2] || join(repoRoot, "docs/shell-next"));

if (!existsSync(surfacesSrc)) {
  throw new Error(`Canonical surfaces directory missing: ${surfacesSrc}`);
}

rmSync(outDir, { recursive: true, force: true });
mkdirSync(join(outDir, "surfaces"), { recursive: true });
mkdirSync(join(outDir, "tokens"), { recursive: true });

// 1. Copy canonical tokens (hotbar-manifest.json, presets.json, stratagems.json, darkglass.css)
cpSync(tokensSrc, join(outDir, "tokens"), { recursive: true });

// 2. Copy canonical awkit-shell surfaces untouched, injecting only the thin bridge shim
//    into the generated output copy so canonical packages/awkit-shell/surfaces/ stays byte-identical.
const shimTag = '<script src="./aither-bridge-shim.js"></script>';
for (const entry of readdirSync(surfacesSrc)) {
  const srcPath = join(surfacesSrc, entry);
  const dstPath = join(outDir, "surfaces", entry);
  if (entry.endsWith(".html")) {
    let html = readFileSync(srcPath, "utf8");
    if (html.includes("<head>")) {
      html = html.replace("<head>", `<head>\n${shimTag}`);
    } else if (html.includes("<head ")) {
      html = html.replace(/<head\b[^>]*>/, (m) => `${m}\n${shimTag}`);
    } else {
      html = `${shimTag}\n${html}`;
    }
    // Relax restrictive default-src 'none' CSP in the copied demo surface ONLY so
    // the same-origin bridge shim script can execute cleanly in browser previews.
    html = html.replace(
      /<meta\s+http-equiv="Content-Security-Policy"[^>]*>/i,
      '<meta http-equiv="Content-Security-Policy" content="default-src \'self\' \'unsafe-inline\' \'unsafe-eval\' data: blob: https:; img-src \'self\' data: blob: https: file:;" />',
    );
    writeFileSync(dstPath, html, "utf8");
  } else {
    cpSync(srcPath, dstPath, { recursive: true });
  }
}

// 3. Copy host compositor & bridge files
cpSync(join(__dirname, "aither-bridge-shim.js"), join(outDir, "surfaces/aither-bridge-shim.js"));
cpSync(join(__dirname, "index.html"), join(outDir, "index.html"));
cpSync(join(__dirname, "host-bridge.js"), join(outDir, "host-bridge.js"));

const surfaceCount = readdirSync(join(outDir, "surfaces")).filter((f) => f.endsWith(".html")).length;
console.log(`Built zero-rewrite AitherOS encasing shell (${surfaceCount} real awkit-shell surfaces) -> ${outDir}`);
