import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "@rsbuild/core";
import { pluginBabel } from "@rsbuild/plugin-babel";
import { pluginSolid } from "@rsbuild/plugin-solid";
import { pluginSolidLayoutsApplication } from "rsbuild-plugin-solid-layouts";
import { pluginBlitzDomCompat } from "./scripts/rsbuild-blitz-dom-plugin";

const __dirname = dirname(fileURLToPath(import.meta.url));

function packageVersion(name: string): string {
  const pkgPath = resolve(__dirname, "node_modules", name, "package.json");
  return (JSON.parse(readFileSync(pkgPath, "utf8")) as { version: string }).version;
}

const solidVersion = packageVersion("solid-js");
const solidWebVersion = packageVersion("@solidjs/web");

if (solidVersion !== solidWebVersion || !solidVersion.startsWith("2.")) {
  throw new Error(
    `AitherOS shell requires one matching Solid 2 runtime; resolved solid-js=${solidVersion}, @solidjs/web=${solidWebVersion}`,
  );
}

export default defineConfig({
  plugins: [
    // Must run BEFORE pluginBabel and pluginSolid so JSX components from @pathscale/ui
    // resolve against layouts.manifest.json before _$createComponent lowering.
    pluginSolidLayoutsApplication({ layouts: ["@pathscale/ui"] }),
    pluginBabel({ include: /\.(?:jsx|tsx|ts)$/ }),
    pluginSolid({ solidPresetOptions: { moduleName: "@solidjs/web" } }),
    pluginBlitzDomCompat(),
  ],
  resolve: {
    alias: {
      "~": resolve(__dirname, "./src"),
      "@solidjs/web": resolve(__dirname, "node_modules/@solidjs/web/dist/web.js"),
      "solid-js": resolve(__dirname, "node_modules/solid-js/dist/solid.js"),
    },
  },
  html: {
    meta: {
      viewport: "width=device-width, initial-scale=1",
      "theme-color": "#00E5FF",
    },
    title: "AitherOS Companion Shell",
    mountId: "root",
  },
  dev: {
    hmr: true,
    liveReload: true,
  },
  server: {
    port: 3015,
  },
  tools: {
    rspack: {
      optimization: {
        splitChunks: false,
        runtimeChunk: false,
      },
    },
  },
  output: {
    distPath: { root: "../apps/shell/dist" },
    cleanDistPath: true,
    assetPrefix: "./",
    inlineStyles: false,
    legalComments: "none",
  },
});
