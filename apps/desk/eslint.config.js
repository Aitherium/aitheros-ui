import js from '@eslint/js';
import globals from 'globals';
import reactHooks from 'eslint-plugin-react-hooks';
import reactRefresh from 'eslint-plugin-react-refresh';
import tseslint from 'typescript-eslint';

export default tseslint.config(
  {
    // dist.abandoned-src-build and .orphaned-session-work-* are local session
    // junk (old trees left by a 2026-08-24 session); they never exist in CI
    // but dominated the local lint output (4,2xx of 4,272 errors).
    ignores: [
      // vendored verbatim from D:\aitheros-ui\packages\awkit-shell (byte-identical gate: npm run awkit:check)
      'vendor/awkit-shell/**',
      // vendored verbatim from awdk/adk/webui/kvholder (linted there; kv-lend.test.cjs pins it)
      'electron/kvholder/**',
      // vendored verbatim: the xterm terminal bundle (electron/vendor/xterm/,
      // landed with the layered shell #11816). Minified third-party code --
      // scanning it turned every leg of the v0.1.11 release red with ~1,800
      // no-useless-escape / no-unused-expressions (run 37423763500), the same
      // class kvholder/** is ignored for.
      'electron/vendor/**',
      // the bead-space engine's minified browser build (vendor_bead_space.py; linted
      // and tested as source in AitherOS/apps/packages/bead-space)
      'src/vendor/bead-space/engine/**',
      'dist/**',
      'release/**',
      'node_modules/**',
      'dist.abandoned-src-build/**',
      '.orphaned-session-work-*/**',
      'fairy-click-swarm/**',
      'characters/**',
      '__pycache__/**',
      // docs/ is the GitHub Pages site. Its scripts are browser code written
      // by AitherOS/scripts/publish_ecosystem_surfaces.py (the shared,
      // byte-identical aither-constellation.js), not this app's source; linting
      // them under the default node-less scope failed CI on all four OS legs
      // with no-undef document/window/fetch (run 35815216886).
      'docs/**',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    languageOptions: {
      parserOptions: {
        tsconfigRootDir: import.meta.dirname,
      },
    },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    languageOptions: {
      globals: globals.browser,
    },
    plugins: {
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      'react-hooks/set-state-in-effect': 'off',
      // The three.js scene is deliberately imperative: "latest value" refs
      // written during render (transformRef.current = transform) are the
      // measured de-jank mechanism — a per-pointermove setState was the
      // "janky as fuck" stutter the owner reported. Handlers read these refs
      // only after commit, so the concurrent-render hazard the rule guards
      // does not apply here. rules-of-hooks stays ON — it caught a real
      // conditional-hook bug in App.tsx (2026-08-25).
      'react-hooks/refs': 'off',
      'react-refresh/only-export-components': ['warn', { allowConstantExport: true }],
    },
  },
  {
    files: ['electron/**/*.cjs', 'scripts/**/*.cjs'],
    languageOptions: {
      globals: globals.node,
      sourceType: 'commonjs',
    },
    rules: {
      '@typescript-eslint/no-require-imports': 'off',
    },
  },
  {
    // ESM siblings get node globals WITHOUT the commonjs wrapper — declaring
    // `const __dirname = ...` is correct runtime code in a real .mjs and must
    // not be reported as a redeclare of a builtin.
    files: ['electron/**/*.mjs', 'scripts/**/*.mjs'],
    languageOptions: {
      globals: globals.node,
    },
    rules: {
      '@typescript-eslint/no-require-imports': 'off',
    },
  },
  {
    // The preload bridges run in the renderer with contextIsolation, so they
    // legitimately reach DOM globals the electron/node scope omits.
    files: ['electron/preload.cjs', 'electron/living-desktop-preload.cjs', 'electron/browser-taskbar-preload.cjs', 'electron/awcopilot-preload.cjs', 'electron/unified/desktop-preload.cjs'],
    languageOptions: {
      globals: {
        ...globals.node,
        window: 'readonly',
        document: 'readonly',
        Element: 'readonly',
      },
    },
  },
  {
    files: ['vite.config.ts', 'vitest.config.ts'],
    languageOptions: {
      globals: globals.node,
    },
  },
);
