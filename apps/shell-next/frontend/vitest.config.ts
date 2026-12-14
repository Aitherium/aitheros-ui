import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { transformAsync } from "@babel/core";
import { transformWithOxc } from "vite";
import { defineConfig } from "vitest/config";

const __dirname = dirname(fileURLToPath(import.meta.url));

function solid2BabelTestPlugin() {
  return {
    name: "solid2-babel-preset-solid",
    enforce: "pre" as const,
    async transform(code: string, id: string) {
      if (!/\.(?:tsx|jsx)$/.test(id.split("?")[0])) return null;
      const tsStripped = await transformWithOxc(code, id, {
        lang: id.endsWith(".tsx") ? "tsx" : "jsx",
        jsx: "preserve",
      });
      const result = await transformAsync(tsStripped.code, {
        filename: id,
        babelrc: false,
        configFile: false,
        sourceMaps: true,
        presets: [
          [
            "babel-preset-solid",
            {
              moduleName: "@solidjs/web",
              generate: "dom",
            },
          ],
        ],
        parserOpts: {
          plugins: ["jsx"],
        },
      });
      if (!result?.code) return null;
      return {
        code: result.code,
        map: result.map ?? null,
      };
    },
  };
}

export default defineConfig({
  plugins: [
    solid2BabelTestPlugin(),
    {
      name: "solid-prod-build-in-tests",
      enforce: "pre" as const,
      async resolveId(id: string, importer: string | undefined) {
        if (id === "solid-js") {
          return resolve(__dirname, "./node_modules/solid-js/dist/solid.js");
        }
        if (id === "@solidjs/web") {
          return resolve(__dirname, "./node_modules/@solidjs/web/dist/web.js");
        }
        if (!id.includes("@solidjs/signals") && !id.includes("solid-js")) return null;
        const resolved = await this.resolve(id, importer, { skipSelf: true });
        const target = resolved?.id ?? id;
        if (target.includes("@solidjs/signals") && target.includes("/dist/dev.js")) {
          return target.replace("/dist/dev.js", "/dist/prod/index.js");
        }
        if (target.endsWith("/solid-js/dist/server.js")) {
          return target.replace("/dist/server.js", "/dist/solid.js");
        }
        if (target.endsWith("/@solidjs/web/dist/server.js")) {
          return target.replace("/dist/server.js", "/dist/web.js");
        }
        return resolved;
      },
    },
  ],
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.{test,spec}.{ts,tsx}"],
    server: {
      deps: {
        inline: [
          "solid-js",
          "@solidjs/web",
          "@solidjs/signals",
          "@solidjs/testing-library",
          "@pathscale/ui",
          "solid-layouts",
        ],
      },
    },
  },
  resolve: {
    alias: {
      "~": resolve(__dirname, "./src"),
      "solid-js": resolve(__dirname, "./node_modules/solid-js/dist/solid.js"),
      "@solidjs/web": resolve(__dirname, "./node_modules/@solidjs/web/dist/web.js"),
    },
    conditions: ["browser", "import", "module", "default"],
  },
});
