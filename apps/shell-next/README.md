# AitherOS Next-Gen Companion Shell (`apps/shell-next`)

SolidJS 2 + `@pathscale/ui` + `solid-layouts` + `rsbuild` frontend paired with a dual-runtime Tauri 2 Rust shell (`apps/shell` + `crates/shell-core`) supporting both:

- **`--features blitz-runtime`** (default via `blitz-inspector`): Native 2D PathScale Blitz rendering (`izumo` + `ps-blitz-dom` + `ps-taffy` + `ps-vello` + public `ps-boa-engine`) with `blitz-control-protocol` MCP UI control and zero Chromium/Electron runtime overhead.
- **`--features webview-runtime`**: Tauri 2 native webview (`tauri/wry`) preserving WebGL2 / 3D VRM avatar rendering.

`blitz-runtime` and `webview-runtime` are mutually exclusive (enforced at compile time via `compile_error!`).

## Surfaces

All core 2D desktop companion surfaces are unified under Aitherium Obsidian / DarkGlass tokens with a dual `window.__IZUMO__` + `window.__TAURI_INTERNALS__` IPC bridge:

- **Decision Cards** — live approve / reject / custom-reply queue backed by `shell-core`.
- **Rolodex v19** — launchable application cards with workspace/tenant awareness.
- **Workspace Switcher** — multi-tenant switching (`tnt_aitherium`, `tnt_garg`, custom endpoints) sharing `~/.aither/workspace.json` semantics.
- **Settings** — DarkGlass 6-preset live theme switching and runtime diagnostics.
- **Swarm / Chat HUD** — Six Pillars telemetry and live conversation feed.

3D VRM avatar rendering stays gated behind `webview-runtime` so the 2D `blitz-runtime` bundle ships with zero `three` / `WebGLRenderer` chunks.

## Quick Start

### 1. Build & Test Frontend

```bash
cd apps/shell-next/frontend
npm ci
npm run typecheck
npm run test:run
npm run build
```

`npm run build` outputs the single-bundle assets into `apps/shell-next/apps/shell/dist/` for embedding by `apps/shell/build.rs`.

### 2. Build & Test Rust Shell

```bash
cd apps/shell-next
# Pure core unit + black-box acceptance tests (crates.io standalone):
cargo test -p aitheros-shell-core
```

> **Upstream `winit 0.31.0-beta.5` / Windows MSVC patches:** Published `izumo v0.7.1` on crates.io currently fails against `winit 0.31.0-beta.5` (`Box::new(application)`) until the upstream patches in [`patches/PATCH_SERIES.md`](patches/PATCH_SERIES.md) land (`ekostd`, `nagoya`, `ps-blitz`, `izumo`, `chuzz`). Until then, apply the patches to local clones of those repos and pass `--config .cargo/local-engine.toml` (template in `.cargo/local-engine.toml.example`):

```bash
# Linux Blitz runtime + live blitz-control-protocol integration tests:
# (If crates.io resolves a newer unpatched ps-blitz-script patch release, pin to your patched version first:
#  cargo update --config .cargo/local-engine.toml -p ps-blitz-script --precise 0.7.1)
cargo test --config .cargo/local-engine.toml --no-default-features --features blitz-runtime,blitz-inspector

# Cross-check & build Windows MSVC targets via cargo-xwin:
cargo xwin check --config .cargo/local-engine.toml --target x86_64-pc-windows-msvc --no-default-features --features blitz-runtime
cargo xwin build --config .cargo/local-engine.toml --target x86_64-pc-windows-msvc --no-default-features --features webview-runtime
```

### 3. Upstream Windows MSVC & Public Engine Patch Series

All 11 `git format-patch` files for `ekostd`, `nagoya`, `ps-blitz`, `izumo`, and `chuzz` are bundled in [`patches/`](patches/) with full apply instructions and verification results in [`patches/PATCH_SERIES.md`](patches/PATCH_SERIES.md).

## License

Apache-2.0 — see root [LICENSE](../../LICENSE).
