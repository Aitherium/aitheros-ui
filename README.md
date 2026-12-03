# AitherOS UI (`aitheros-ui`)

The unified **AitherOS DarkGlass** design system, live-changeable color engine, and cross-platform desktop UI/UX surfaces for **AitherOS** across Web (`awkit`), Linux (`awnix`), and Windows (`awdesk`).

## What's Inside

- **`tokens/`** — Canonical DarkGlass CSS custom properties (`darkglass.css`) and shared 6-preset live palette schema (`presets.json` → `~/.aither/darkglass-theme.json`).
- **`packages/awkit-theme/`** — React `ThemeProvider` + `awkit-vars.css` with WCAG-checked DarkGlass tokens, `DARKGLASS_PRESETS`, and persistent runtime `setPaletteColors()`.
- **`desktop/gtk/`** — Native GTK3/GTK4 DarkGlass stylesheet (`gtk-darkglass.css`) for Linux file dialogs and desktop apps.
- **`desktop/windows/`** — Windows `awdesk` DarkGlass shells: left rail (`encasing-shell-left.html`), 3-row F1–F10 MMO hotbar (`encasing-shell-hotbar.html`), and simplified customer wrapper (`gargbot-shell.html`).
- **`desktop/linux/`** — Linux `awnix` desktop launchers (`awnix-strata-files`).

## Live Changeable Colors

All surfaces read from the same 6-preset DarkGlass palette schema (`obsidian`, `aither-gold`, `emerald-ops`, `crimson-ops`, `deep-violet`, `arctic-glass`) or any custom hex override persisted in `~/.aither/darkglass-theme.json` (desktop) and `localStorage` (`awkit-darkglass-override`, web).

## License

Apache-2.0 — see [LICENSE](LICENSE).
