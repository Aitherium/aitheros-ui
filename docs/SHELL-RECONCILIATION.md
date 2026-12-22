# AitherOS Shell Reconciliation — One Runtime, One Shell Contract, One Web App Hub

**Status:** Phase 1 Active (Dec 21, 2026)  
**Machine-Readable Contract:** [`packages/shell-contract/shell-contract.json`](../packages/shell-contract/shell-contract.json)

## The Problem This Solves
Five overlapping UI shells evolved independently over one clean backend runtime:
1. Legacy `/desktop` (`?shell=aither-desktop` -> `DesktopTerminal` + `FileManagerPro`) booted a fake nested desktop inside `awdesk` (`TypeError: Failed to fetch` on static edge pages).
2. Living OS `/os` + `/embed/taskbar` rendered a second window manager and second taskbar inside hosts that already owned both.
3. `apps/desk/electron/main.cjs` (production `:47931` shell) vs. `apps/desk/electron/unified/unified-main.cjs` (unused duplicate Electron fork).
4. `desktop/linux/aither-desktop` (`:47936`) + `awnix-shell-mode` (`:47935`) + Waybar/Stage/Gestures diverging from `:47931` on Windows/macOS.

## The 3-Layer Reconciliation Architecture

### Layer 1 — Sovereign Runtime (`AitherOS` backend, already single-source)
- `awsh` (`:8362`): real PTY sessions (`terminal`, `awsh`, `aither`, `claude`, `codex`) + `/context/live` bus.
- `awzeal` (`:10000`), `AitherMCPGateway` (`:8182`), `awm`, `awdecide`, `awrise`, `awsettings`, Aionyn OIDC SSO.

### Layer 2 — One Cross-Platform Shell Contract (`aitheros-ui`)
- **Canonical Electron shell:** `apps/desk/electron/main.cjs` (`:47931`), modularized with detachable Left/Right Rails (`awcopilot` + Stack/Avatar/Decisions), `AitherShell` (`aither://terminal`), `AitherBrowser` (Obscura + Chuzz), Decision Cards, and Phone Twin across **Windows, macOS, and Linux**.
- **Retired duplicate fork:** `apps/desk/electron/unified/` and `apps/desk/src/unified/` are retired (zero dual Electron entrypoints).
- **Linux `awnix` compositor adapter:** `desktop/linux/` (`aither-desktop`, `awnix-stage`, `awnix-gestures`, `awnix-window-strip`, `awnix-shell-mode`) owns Hyprland window management, Stage Manager, touchpad gestures, Waybar, and monitor reserves — adhering strictly to `packages/shell-contract/shell-contract.json`.

### Layer 3 — Web App Hub (`AitherOS/apps/AitherVeil`)
- **Browser-only visitors** (no local host): get the full Living OS web desktop (`/os`).
- **Native host detected (`data-host="desk"` or `data-host="awnix"`):**
  - Zero duplicate taskbar (`[data-os-dock]`, `[data-host-hide]` hidden) and zero legacy `?shell=aither-desktop` fake desktop.
  - `openApp('terminal')` / `openApp('awsh')` delegates to native `AitherShell` (`POST :47931/terminal/open`, fallback `:47935/cmd`).
  - `openApp('files')` delegates to native `Strata Files` (`POST :47935/cmd {"action":"files"}` / `:47931/cmd`).
  - `DesktopTerminal` never dead-ends on `TypeError: Failed to fetch` — it hands off to local `AitherShell` (`:47931` / `:8362/shell`).

## Phased Rollout

### Phase 1 — Stop Nested Fake Desktops & Lock the Contract (Shipped Now)
- [x] Publish `packages/shell-contract/shell-contract.json` + `docs/SHELL-RECONCILIATION.md`.
- [x] `apps/desk/electron/living-desktop-window.cjs`: stop forcing `?shell=aither-desktop` (`DESKTOP_APP_SHELL = ""`), pass `?host=awnix` (on Linux/awnix) or `?host=desk` (Win/Mac/Linux), apply Linux HiDPI `zoomFactor`, and stamp `data-host` pre-hydration so duplicate chrome never paints.
- [x] `apps/desk/electron/bridge-server.cjs` + `main.cjs`: accept canonical `POST /cmd` (`action` / `cmd`) and allow first-party `https://*.aitherium.com` origins (with Private Network Access) on `/terminal/open` and `/cmd`.
- [x] Retire the unused `apps/desk/electron/unified/` & `apps/desk/src/unified/` fork cleanly.
- [x] `AitherVeil`: add `'awnix'` host chrome mode (`host-chrome.ts` + `globals.css`), wire `native-host-bridge.ts` delegation in `window-manager.tsx` for `terminal`/`files`, and eliminate `DesktopTerminal` `TypeError: Failed to fetch` dead-end.

### Phase 2 — Collapse Local Bridge Ports & Auto-Sync `app.asar`
- [ ] Route `:47935` (`awnix-shell-mode`) and `:47936/api/stack` (`aither-desktop`) through the shared `shell-contract.json` handler with `:47931` as the single cross-platform primary bridge.
- [ ] Add automated `app.asar` sync/build step into `awnix-fleet-checkin` so `awdesk` updates alongside `desktop/linux/*` automatically.
- [ ] Replace the opaque Wayland Chromium Zen bottom bar with a native transparent bar (GTK4 LayerShell or transparent `awdesk` bar) driven by the same pinned-app manifest as `app.aitherium.com`.

### Phase 3 — Modular Single-Shell Parity Across Windows, macOS & Linux
- [ ] Unify detachable Left Rail (`awdesk` Stack/Avatar/Decisions) + Right Rail (`awcopilot`) across Windows overlay (`desktop/windows/`), macOS (`desktop/macos/`), and Linux (`awnix` + standard GNOME/KDE).
- [ ] Ensure `awcopilot` browser extension auto-detects `data-host="desk" | "awnix"` and suppresses duplicate overlays automatically.
