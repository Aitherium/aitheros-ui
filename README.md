# AitherOS UI (`aitheros-ui`)

The **single canonical cross-OS desktop UI & shell repository** for **AitherOS** across Linux (`awnix`), Windows 11 (`awdesk`), and Web (`awkit`) — uniting the DarkGlass design system, workspace switching, native AitherMesh & Network Management, Window Materialization FX, Film Desk Decision Cards, and multi-tenant branding with zero dual-repo drift.

> **Target `v1.0.0` (January 1, 2027):** See **[ROADMAP-v1.0.md](ROADMAP-v1.0.md)** for milestone status across M1–M4.

---

## Repository Architecture

### `desktop/linux/` — `awnix` Hyprland + Waybar Desktop Shell
Canonical Linux desktop runtime and user-space services for `awnix` laptops and sovereign appliances:
- **Waybar & Workspace Switcher** (`waybar.jsonc`, `waybar-unified.jsonc`, `waybar.css`, `waybar-unified.css`) — includes the `custom/workspace` switcher for toggling between tenants and sovereign appliances.
- **Mission Control (`:9446`)** (`awnix-mission-control-server`, `awnix-mission-control`) — AitherOS Command Center, live hands-free multi-agent voice room, **Film Desk Decision Cards** (`/decisions`), and **native `/mesh` AitherMesh & Network Manager** (`/api/mesh/status`, `/api/mesh/ping`, `/api/mesh/action`).
- **User Hub & Control Center** (`awnix-control-center`, `awnix-theme-studio`, `awnix-power`, `awnix-doctor`, `awnix-snapshot`) — native desktop controls, power/idle management, and fleet check-in (`awnix-fleet-checkin`).
- **Window Materialization FX & Shell Surfaces** (`awnix-window-fx`, `awnix-mmo-hotbar`, `awnix-palette`, `awnix-radial`, `awnix-fairy-voice`, `awnix-window-strip`, `aither-desktop`, `awnix-shell-mode`) — unified Hyprland rules (`awnix-user.conf`), DOCK-first hotbar, and native AitherOne / AitherStrata / AitherNexus launchers.
- **Dynamic `workspace.json` for Sovereign Appliances** — reads `~/.aither/workspace.json` (`portal_url`, `api_base_url`) to connect seamlessly to untethered sovereign appliances such as `garg-core.aithr.net` alongside hosted workspaces.
- **Multi-Tenant Skinning** — enforces tenant-isolated branding and palettes via `awnix-theme` / `apply-brand`: **Aitherium Cyan** (`tnt_aitherium`) vs **GargBot Slate+Gold** (`tnt_garg`, with strict customer-tenant hygiene).

### `desktop/windows/` — Canonical Windows 11 (`awdesk`) Parity Surfaces
Authored once here and **automatically synced into [`Aitherium/awdesk`](https://github.com/Aitherium/awdesk) CI & Releases on every build**:
- **Shell & Navigation:** `encasing-shell-left.html`, `encasing-shell-right.html`, `encasing-shell-topbar.html`, `encasing-shell-hotbar.html` (3-row F1–F10 MMO hotbar), `encasing-shell-launcher.html`, `encasing-shell-winstrip.html`, `encasing-shell-bubble.html`, `radial-constellation.html`.
- **Native Parity Modules:** `encasing-shell-mesh.html` (AitherMesh & Network Manager), `encasing-shell-mission-control.html` (Mission Control), `encasing-shell-winfx.html` + `window-fx-win.cjs` (Window Materialization FX), and `gargbot-shell.html` (tenant-branded wrapper).
- **Desktop Bridges:** `mission-control-desktop.cjs`, `aitherone-desktop.cjs`, `strata-desktop.cjs`, `nexus-desktop.cjs`, plus `darkglass-theme.css`.

### `tokens/`, `packages/`, & `desktop/gtk/` — DarkGlass Design System
- **`tokens/`** — Canonical DarkGlass CSS custom properties ([`darkglass.css`](tokens/darkglass.css)), 6-preset live palette schema ([`presets.json`](tokens/presets.json)), unified hotbar manifest ([`hotbar-manifest.json`](tokens/hotbar-manifest.json)), and stratagems ([`stratagems.json`](tokens/stratagems.json)).
- **`packages/awkit-theme/`** — React `ThemeProvider` + `awkit-vars.css` with WCAG-checked DarkGlass tokens, `DARKGLASS_PRESETS`, and persistent runtime `setPaletteColors()`.
- **`packages/awkit-shell/`** — Shared cross-OS shell primitives and manifest loader parity.
- **`desktop/gtk/`** — Native GTK3/GTK4 DarkGlass stylesheet ([`gtk-darkglass.css`](desktop/gtk/gtk-darkglass.css)) for Linux file dialogs and desktop apps.

---

## Live Changeable Colors

All surfaces read from the same 6-preset DarkGlass palette schema (`obsidian`, `aither-gold`, `emerald-ops`, `crimson-ops`, `deep-violet`, `arctic-glass`) or custom hex overrides persisted in `~/.aither/darkglass-theme.json` (desktop) and `localStorage` (`awkit-darkglass-override`, web).

## Roadmap

See **[ROADMAP-v1.0.md](ROADMAP-v1.0.md)** for the full milestone tracker toward **`aitheros-ui v1.0.0`** (January 1, 2027), covering single-source Windows parity sync, declarative tenant profiles & fleet rollout, sovereign appliance cutover (`garg-core.aithr.net`), and cross-OS 10-point QA.

## License

Apache-2.0 — see [LICENSE](LICENSE).
