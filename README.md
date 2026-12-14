# AitherOS UI (`aitheros-ui`)

The **single canonical cross-OS desktop UI & shell repository** for **AitherOS** across Linux (`awnix`), cross-platform Desktop (`apps/desk` — Windows 11, Linux, macOS), and Web (`awkit`) — uniting the DarkGlass design system, workspace switching, native AitherMesh & Network Management, Window Materialization FX, Decision Cards, and multi-tenant branding with zero multi-repo drift.

> **Target `v1.0.0` (January 1, 2027):** See **[ROADMAP-v1.0.md](ROADMAP-v1.0.md)** for milestone status across M1–M4.

---

## Repository Architecture

### `apps/desk/` — Consolidated Cross-Platform Desktop App (`aitheros`, MIT)
Consolidated directly into `aitheros-ui` (superseding standalone `Aitherium/awdesk` development; `Aitherium/awdesk` is retained only for B2-gated mirror/archive):
- **Cross-Platform Desktop Runtime** (`electron/`, `src/`, `native/`, `scripts/`, `package.json`) — Electron 39 + React 19 + Three.js (`@pixiv/three-vrm`) + Vite 7 desktop companion, local `:47931` bridge, Living Desktop / Workbench / Avatar morph shell, Decision Cards inbox, and cross-OS SSO.
- **Release Packaging (`desk-v*.*.*`)** — Tagging `desk-v<version>` triggers `.github/workflows/release-desk.yml` to build and smoke-test Linux (`AppImage`, `.deb`), Windows (`nsis`), and macOS (`dmg`, `zip` arm64/x64) installers with `SHA256SUMS.txt` published to `Aitherium/aitheros-ui` releases.
- **Windows 11 Shell Menu** (`apps/desk/native/shell-menu/`) — Native `IExplorerCommand` COM DLL + sparse MSIX identity package built by `.github/workflows/shell-menu.yml`.
- **Single-Source `awkit-shell` Sync** — `npm run awkit:check` (`node ../../packages/awkit-shell/sync-awkit-shell.cjs --check`) enforces byte-identical parity across `packages/awkit-shell/`, `desktop/windows/`, `apps/desk/vendor/awkit-shell/`, and `apps/desk/electron/`.

### `apps/shell-next/` — Next-Gen SolidJS + PathScale Blitz / Tauri 2 Shell (Apache-2.0, Experimental)
Non-Electron companion shell built on **SolidJS 2**, **`@pathscale/ui`**, **`solid-layouts`**, and **`rsbuild`** inside a dual-feature Tauri 2 Rust host (`crates/shell-core` + `apps/shell`):
- **`--features blitz-runtime`** — Native 2D PathScale Blitz (`izumo` + `ps-blitz` + `ps-taffy` + `ps-vello` + public `ps-boa-engine`) with live `blitz-control-protocol` MCP UI control and zero Chromium/Three.js bundle overhead.
- **`--features webview-runtime`** — Tauri 2 native webview (`tauri/wry`) preserving WebGL2 / 3D VRM avatar rendering.
- See [`apps/shell-next/README.md`](apps/shell-next/README.md) for frontend build and dual-runtime Cargo test instructions.

### `desktop/linux/` — `awnix` Hyprland + Waybar Desktop Shell
Canonical Linux desktop runtime and user-space services for `awnix` laptops and sovereign appliances:
- **Waybar & Workspace Switcher** (`waybar.jsonc`, `waybar-unified.jsonc`, `waybar.css`, `waybar-unified.css`) — includes the `custom/workspace` switcher for toggling between tenants and sovereign appliances.
- **Mission Control (`:9446`)** (`awnix-mission-control-server`, `awnix-mission-control`) — AitherOS Command Center, live hands-free multi-agent voice room, **Decision Cards** (`/decisions`), and **native `/mesh` AitherMesh & Network Manager** (`/api/mesh/status`, `/api/mesh/ping`, `/api/mesh/action`).
- **User Hub & Control Center** (`awnix-control-center`, `awnix-theme-studio`, `awnix-power`, `awnix-doctor`, `awnix-snapshot`) — native desktop controls, power/idle management, and fleet check-in (`awnix-fleet-checkin`).
- **Window Materialization FX & Shell Surfaces** (`awnix-window-fx`, `awnix-mmo-hotbar`, `awnix-palette`, `awnix-radial`, `awnix-fairy-voice`, `awnix-window-strip`, `aither-desktop`, `awnix-shell-mode`) — unified Hyprland rules (`awnix-user.conf`), DOCK-first hotbar, and native AitherOne / AitherStrata / AitherNexus launchers.
- **Cross-OS SSO & Workspace Config** — `awnix_sso.py` and `~/.aither/workspace.json` (`portal_url`, `api_base_url`, `oidc_issuer`, `brand`, `accent`) share identical semantics across Linux and `apps/desk/`.
- **Multi-Tenant Skinning** — enforces tenant-isolated branding and palettes via `awnix-theme` / `apply-brand`: **Aitherium Cyan** (`tnt_aitherium`) vs **GargBot Slate+Gold** (`tnt_garg`).

### `desktop/windows/` — Canonical Windows 11 Parity Surfaces & Launchers
Authored once alongside `packages/awkit-shell/` and kept byte-identical with `apps/desk/electron/` via CI parity gates:
- **Shell & Navigation:** `encasing-shell-left.html`, `encasing-shell-right.html`, `encasing-shell-topbar.html`, `encasing-shell-hotbar.html` (3-row F1–F10 MMO hotbar), `encasing-shell-launcher.html`, `encasing-shell-winstrip.html`, `encasing-shell-bubble.html`, `radial-constellation.html`.
- **Native Parity Modules:** `encasing-shell-mesh.html` (AitherMesh & Network Manager), `encasing-shell-mission-control.html` (Mission Control), `encasing-shell-winfx.html` + `window-fx-win.cjs` (Window Materialization FX), and `gargbot-shell.html` (tenant-branded wrapper).
- **Desktop Bridges:** `mission-control-desktop.cjs`, `aitherone-desktop.cjs`, `strata-desktop.cjs`, `nexus-desktop.cjs`, plus `darkglass-theme.css`.

### `tokens/`, `packages/`, & `desktop/gtk/` — DarkGlass Design System
- **`tokens/`** — Canonical DarkGlass CSS custom properties ([`darkglass.css`](tokens/darkglass.css)), 6-preset live palette schema ([`presets.json`](tokens/presets.json)), unified hotbar manifest ([`hotbar-manifest.json`](tokens/hotbar-manifest.json)), and stratagems ([`stratagems.json`](tokens/stratagems.json)).
- **`packages/awkit-theme/`** — React `ThemeProvider` + `awkit-vars.css` with WCAG-checked DarkGlass tokens, `DARKGLASS_PRESETS`, and persistent runtime `setPaletteColors()`.
- **`packages/awkit-shell/`** — Shared cross-OS shell primitives, `sync-awkit-shell.cjs`, and `tests/parity-gate.test.cjs`.
- **`desktop/gtk/`** — Native GTK3/GTK4 DarkGlass stylesheet ([`gtk-darkglass.css`](desktop/gtk/gtk-darkglass.css)) for Linux file dialogs and desktop apps.

---

## Live Changeable Colors

All surfaces read from the same 6-preset DarkGlass palette schema (`obsidian`, `aither-gold`, `emerald-ops`, `crimson-ops`, `deep-violet`, `arctic-glass`) or custom hex overrides persisted in `~/.aither/darkglass-theme.json` (desktop) and `localStorage` (`awkit-darkglass-override`, web).

## Roadmap

See **[ROADMAP-v1.0.md](ROADMAP-v1.0.md)** for the full milestone tracker toward **`aitheros-ui v1.0.0`** (January 1, 2027), covering `apps/desk/` consolidation, single-source `awkit-shell` parity, declarative tenant profiles, sovereign appliance cutover, and cross-OS 10-point QA.

## License

- Root repository (`desktop/`, `packages/`, `tokens/`, `docs/`): Apache-2.0 — see [LICENSE](LICENSE).
- `apps/desk/`: MIT — see [apps/desk/LICENSE](apps/desk/LICENSE).
