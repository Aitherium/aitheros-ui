# `aitheros-ui` v1.0.0 Roadmap — Target: January 1, 2027

**Mission:** One canonical cross-OS desktop UI & shell repository (`desktop/linux/` for `awnix`, `desktop/windows/` for Windows 11 parity, and `apps/desk/` for the cross-platform Electron desktop app) delivering identical workspace switching, native AitherMesh & Network Management, Window Materialization FX, Decision Cards, and multi-tenant skinning across Linux, Windows, and macOS — zero multi-repo drift.

---

## M1 (Dec 8–12) — Single Source of Truth (Fold `awdesk` into `aitheros-ui/apps/desk`)
- [x] Fold Windows 11 native parity (`encasing-shell-mesh.html`, `encasing-shell-winfx.html`, `window-fx-win.cjs`) into `desktop/windows/` (`07735d3`).
- [x] Fold the full cross-platform Electron desktop app into `apps/desk/` with reconciled `window-fx-win.cjs`, `isCanonicalPlatformCookie` SSO, proactive consent seeding, and fail-closed `:47931` WSL2 bridge.
- [x] Enforce in-repo byte-identical parity (`packages/awkit-shell/` ↔ `desktop/windows/` ↔ `apps/desk/electron/` + `apps/desk/vendor/awkit-shell/`) via `sync-awkit-shell.cjs --check` and `parity-gate.test.cjs`.
- [x] Wire unified CI (`.github/workflows/ci.yml`), `desk-v*.*.*` cross-platform release builds (`.github/workflows/release-desk.yml`), Windows 11 shell menu (`.github/workflows/shell-menu.yml`), and B2-gated legacy `Aitherium/awdesk` mirror/archive workflow (`.github/workflows/mirror-awdesk.yml`).

## M2 (Dec 15–19) — Declarative Tenant Profiles & Fleet Auto-Rollout
- [x] Parameterize `api_base_url` and `portal_url` from `~/.aither/workspace.json` in `awnix-mission-control-server` (`1f1db8d`).
- [x] Enforce declarative tenant skinning (custom workspace palette vs `tnt_aitherium` Cyan) in `apply-brand` (`a739e0a`).
- [x] Unify `workspace.json` schema across Linux (`awnix`) and `apps/desk/` so all OSes read `portal_url`, `api_base_url`, `oidc_issuer`, `brand`, and `accent` identically.
- [ ] Verify automated rollout via `ring_converger.py` + `awnix-fleet-checkin` across all fleet laptops with `approval_required: true` on `prod`.

## M3 (Dec 22–26) — Sovereign Appliance Cutover
- [x] Declarative Podman Quadlet bundle for Framework Desktop (Strix Halo 128 GB) merged.
- [x] Standalone offline Relay bypass & embedded SPA support merged.
- [ ] Rebuild tenant appliance container image with fresh Vite `frontend-dist` baked in.
- [ ] Boot sovereign appliance, hydrate local storage, and pass 100% **WAN-unplugged** verification.

## M4 (Dec 29–Jan 1) — Freeze, Cross-OS 10-Point QA & Tag `v1.0.0`
- [ ] Run 10-point live E2E QA sweep (including streaming `batch=1` LLM output, `/mesh`, Decision Cards, Window FX, Workspace Switcher, and tenant branding) across Linux (`awnix`), `apps/desk/` (Windows/macOS/Linux), and the sovereign appliance.
- [ ] Lock `VERSION` (`1.0.0` prepared), update `CHANGELOG.md` (prepared), and tag **`aitheros-ui v1.0.0`** (plus `desk-v*.*.*` desktop releases) after M2–M4 QA gates pass.
