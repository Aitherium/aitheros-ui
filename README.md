# AitherOS UI (`aitheros-ui`)

The **single canonical cross-OS desktop UI & shell repository** for **AitherOS** across Linux (`awnix`), cross-platform Desktop (`apps/desk` — Windows 11, Linux, macOS), and Web (`awkit`) — uniting the DarkGlass design system, **Hearth** (calm non-technical shell), **Aither Business Desk** (`aither://business`), **AitherOne**, Decision Cards, and multi-tenant branding with zero multi-repo drift.

> **Why `opencopilot` / `awdk` / `awsh` had no screenshots:** Those repos are the headless open-source runtime, router, and security engine. **`aitheros-ui` is the unified graphical face** across Windows, macOS, and Linux — built for non-technical business teams as well as engineers.

## Live UI Showcase

| Calm Non-Technical Shell (**Hearth · `$0` Local Only**) | Business Workflows (**SalesCompel CRM + AitherOne Proposals**) |
| :---: | :---: |
| ![Hearth calm local AI desktop with Local Only $0 toggle and AitherCore model sizing](docs/screenshots/hearth-local-ai.png) | ![SalesCompel Sovereign CRM Kanban wired to AitherOne Proposals, Visuals, and Email](docs/screenshots/salescompel-crm-aitherone.png) |

| Privacy & Governance (**Personal ↔ Company Brain + Decision Cards**) | Agent Workforce (**`.WORKFORCE` Twins + Dynamic MCP-to-UI**) |
| :---: | :---: |
| ![Personal vs Company Memory isolation with Decision Card gate](docs/screenshots/company-brain-decision-gate.png) | ![.WORKFORCE Agent BeadSpace and Dynamic MCP-to-UI Forms](docs/screenshots/workforce-mcp-ui.png) |

## Deterministic Sandbox & Blast-Radius Security

LLMs are probabilistic; containment must be mechanical. Every agent surface in `aitheros-ui` enforces six hard blast-radius boundaries:

1. **Isolated Execution & Dual-Profile Browser (`awrun` + `AitherBrowser`):** Agents execute inside isolated container/namespace sandboxes. `AitherBrowser` runs two strictly separated Chromium profiles — agents can never access your logged-in human session cookies or tabs.
2. **Fail-Closed Network Egress (`awwall`):** Local-Only mode locks external endpoints via deterministic `OUTPUT DROP` egress allowlists (`AITHER_OFFLINE=1` / `0 bytes` cloud egress). Even a prompt-injected agent cannot exfiltrate data.
3. **Real-Time AI Firewall & Zero-Libc Security (`opencopilot shield` + `AitherMicroSec`):** `<2ms` prompt-injection & PII/secret redaction plus a `14.8 KB` static ELF / `13.5 KB` WASM deterministic security triage runtime.
4. **Human-in-the-Loop Side-Effect Gate (`Decision Cards` / `HTTP 428`):** Agents can read, extract, and draft inside their sandbox, but external sends, invoice exports, and Personal → Company memory promotions fail closed until a human clicks **Approve**.
5. **Zero Raw Credentials in Context (`ZeroAuthy` + `Lockbox`):** Per-agent OIDC/RBAC identities and ephemeral secret leases — agents never hold raw passwords or long-lived API keys.
6. **Signed Audit Receipts (`awseal` + `.anb`):** Every run produces a tamper-evident, replayable `.anb` Agent Notebook sealed with Ed25519 recording model SHA-256, tool calls, approval actor, and `cloud_egress_bytes`.

> **Target `v1.0.0` (January 1, 2027):** See **[ROADMAP-v1.0.md](ROADMAP-v1.0.md)** for milestone status across M1–M4.

---

## Quick Start

### 1. Prebuilt Cross-Platform Desktop (`apps/desk`)
Download native installers from **[GitHub Releases](https://github.com/Aitherium/aitheros-ui/releases)** (`desk-v*.*.*` tags — Windows NSIS, macOS DMG/ZIP for `arm64` & `x64`, Linux AppImage & `.deb`, verified with `SHA256SUMS.txt`). The built-in setup wizard works in **Local-Only / Offline mode** without requiring an Aitherium account.

### 2. Run `apps/desk` from Source
Requires **Node.js >= 24** (uses the castLabs Widevine-enabled Electron fork):
```bash
cd apps/desk
npm install
npm run demo
```
Run headless Node tests and cross-OS shell parity checks without launching Electron:
```bash
cd apps/desk
npm run test:node
npm run awkit:check
```

### 3. Linux `awnix` Desktop Shell (`desktop/linux/`)
Linux shell binaries and Waybar/Hyprland configs are published under `ui-v*` tags and tested with Python 3.11+:
```bash
uv run --with pytest --with pyyaml --with cryptography pytest -q desktop/linux/tests
```

### 4. Local Consumption of `packages/awkit-theme` & `packages/awkit-shell`
`packages/awkit-theme` (`@aitherium/awkit-theme`) and `packages/awkit-shell` (`@aitherium/awkit-shell`) are currently consumed directly from this monorepo (neither package is published to the public npm registry yet). After editing any file under `packages/awkit-shell/`, run:
```bash
node packages/awkit-shell/sync-awkit-shell.cjs
node packages/awkit-shell/sync-awkit-shell.cjs --check
```

---

## Repository Architecture

### `apps/desk/` — Consolidated Cross-Platform Desktop App (`aitheros`, MITNC-1.0)
Consolidated directly into `aitheros-ui` (superseding standalone `Aitherium/awdesk` development; `Aitherium/awdesk` is retained only for B2-gated mirror/archive):
- **Cross-Platform Desktop Runtime** (`electron/`, `src/`, `native/`, `scripts/`, `package.json`) — Electron 39 + React 19 + Three.js (`@pixiv/three-vrm`) + Vite 7 desktop companion, local `:47931` bridge, Living Desktop / Workbench / Avatar morph shell, Decision Cards inbox, and cross-OS SSO.
- **Release Packaging (`desk-v*.*.*`)** — Tagging `desk-v<version>` triggers `.github/workflows/release-desk.yml` to build and smoke-test Linux (`AppImage`, `.deb`), Windows (`nsis`), and macOS (`dmg`, `zip` arm64/x64) installers with `SHA256SUMS.txt` published to `Aitherium/aitheros-ui` releases.
- **Windows 11 Shell Menu** (`apps/desk/native/shell-menu/`) — Native `IExplorerCommand` COM DLL + sparse MSIX identity package built by `.github/workflows/shell-menu.yml`.
- **Single-Source `awkit-shell` Sync** — `npm run awkit:check` (`node ../../packages/awkit-shell/sync-awkit-shell.cjs --check`) enforces byte-identical parity across `packages/awkit-shell/`, `desktop/windows/`, `apps/desk/vendor/awkit-shell/`, and `apps/desk/electron/`.

### `desktop/linux/` — `awnix` Hyprland + Waybar Desktop Shell
Canonical Linux desktop runtime and user-space services for `awnix` laptops and sovereign appliances:
- **Waybar & Workspace Switcher** (`waybar.jsonc`, `waybar-unified.jsonc`, `waybar.css`, `waybar-unified.css`) — includes the `custom/workspace` switcher for toggling between tenants and sovereign appliances.
- **Mission Control (`:9446`)** (`awnix-mission-control-server`, `awnix-mission-control`) — AitherOS Command Center, live hands-free multi-agent voice room, **Decision Cards** (`/decisions`), and **native `/mesh` AitherMesh & Network Manager** (`/api/mesh/status`, `/api/mesh/ping`, `/api/mesh/action`).
- **User Hub & Control Center** (`awnix-control-center`, `awnix-theme-studio`, `awnix-power`, `awnix-doctor`, `awnix-snapshot`) — native desktop controls, power/idle management, and fleet check-in (`awnix-fleet-checkin`).
- **Window Materialization FX & Shell Surfaces** (`awnix-window-fx`, `awnix-mmo-hotbar`, `awnix-palette`, `awnix-radial`, `awnix-fairy-voice`, `awnix-window-strip`, `aither-desktop`, `awnix-shell-mode`) — unified Hyprland rules (`awnix-user.conf`), DOCK-first hotbar, and native AitherOne / AitherStrata / AitherNexus launchers.
- **Cross-OS SSO & Workspace Config** — `awnix_sso.py` and `~/.aither/workspace.json` (`portal_url`, `api_base_url`, `oidc_issuer`, `brand`, `accent`) share identical semantics across Linux and `apps/desk/`.
- **Multi-Tenant Skinning** — enforces declarative tenant-isolated branding and palettes via `~/.aither/tenants.json` and `awnix-theme` / `apply-brand` (e.g. default **Aitherium Cyan** plus any user-configured tenant palette).

### `desktop/windows/` — Canonical Windows 11 Parity Surfaces & Launchers
Authored once alongside `packages/awkit-shell/` and kept byte-identical with `apps/desk/electron/` via CI parity gates:
- **Shell & Navigation:** `encasing-shell-left.html`, `encasing-shell-right.html`, `encasing-shell-topbar.html`, `encasing-shell-hotbar.html` (3-row F1–F10 MMO hotbar), `encasing-shell-launcher.html`, `encasing-shell-winstrip.html`, `encasing-shell-bubble.html`, `radial-constellation.html`.
- **Native Parity Modules:** `encasing-shell-mesh.html` (AitherMesh & Network Manager), `encasing-shell-mission-control.html` (Mission Control), `encasing-shell-winfx.html` + `window-fx-win.cjs` (Window Materialization FX), and declarative tenant-branded wrappers.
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

- Repository root (`desktop/`, `packages/`, `tokens/`, `docs/`, and `apps/desk/package.json`): **MIT + NO CLAUDE License (`MITNC-1.0` / `LicenseRef-MITNC-1.0`)** — see [LICENSE](LICENSE).
- `apps/desk/LICENSE` retains the upstream Desk MIT notice; user-enrolled character assets under `apps/desk/public/assets/` are excluded and never committed.
