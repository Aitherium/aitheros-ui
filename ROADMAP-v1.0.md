# `aitheros-ui` v1.0.0 Roadmap — Target: January 1, 2027

**Mission:** One canonical cross-OS desktop UI & shell repository (`desktop/linux/` for `awnix` + `desktop/windows/` for `awdesk` Electron) delivering identical workspace switching, native AitherMesh & Network Management, Window Materialization FX, Decision Cards, and multi-tenant skinning across Linux and Windows — zero dual-repo drift.

---

## M1 (Dec 8–12) — Single Source of Truth (End `aitheros-ui` ↔ `awdesk` Drift)
- [x] Fold Windows 11 native parity (`encasing-shell-mesh.html`, `encasing-shell-winfx.html`, `window-fx-win.cjs`) into `desktop/windows/` (`07735d3`).
- [x] Ship Windows parity in `Aitherium/awdesk` `v0.1.49` (`#216`, `#220`).
- [x] Wire `Aitherium/awdesk` CI & Release workflows to sync/verify `desktop/windows/` directly from `Aitherium/aitheros-ui` `main` so Windows UI changes are authored once in `aitheros-ui` (`Aitherium/awdesk#221`, 4/4 CI green `47984860812`).
- [x] Add automated parity drift gate (`desktop/windows/` vs `awdesk/electron/`) in CI (`.github/workflows/ci.yml`, `sync-awkit-shell.cjs --check`, `parity-gate.test.cjs`, and offline Windows launcher checks).

## M2 (Dec 15–19) — Declarative Tenant Profiles & Fleet Auto-Rollout
- [x] Parameterize `api_base_url` and `portal_url` from `~/.aither/workspace.json` in `awnix-mission-control-server` (`1f1db8d`).
- [x] Enforce tenant skinning (`tnt_garg` Slate+Gold + zero `Dark Matters` vs `tnt_aitherium` Cyan) in `apply-brand` (`a739e0a`).
- [x] Unify `workspace.json` schema across Linux (`awnix`) and Windows (`awdesk`) so both OSes read `portal_url`, `api_base_url`, `oidc_issuer`, `brand`, and `accent` identically.
- [ ] Verify automated rollout via `ring_converger.py` + `awnix-fleet-checkin` across all fleet laptops (`awnix0`, `garg-jason`, `awnix-garg`) with `approval_required: true` on `prod`.

## M3 (Dec 22–26) — Sovereign Appliance Cutover (`garg-core.aithr.net`)
- [x] Declarative Podman Quadlet bundle for Framework Desktop (Strix Halo 128 GB) merged (`Aitherium/AitherOS` PR `#20786`).
- [x] Standalone offline Relay bypass & embedded SPA support merged (`Aitherium/AitherOS` PR `#20789`).
- [ ] Rebuild `ghcr.io/aitherium/gargbot` with fresh Vite `frontend-dist` baked in.
- [ ] Boot Garg Framework Desktop (`garg-core.aithr.net`), hydrate GargBot DB / Qdrant / Union Station Film Desk, and pass 100% **WAN-unplugged** verification.

## M4 (Dec 29–Jan 1) — Freeze, Cross-OS 10-Point QA & Tag `v1.0.0`
- [ ] Run 10-point live E2E QA sweep (including streaming `batch=1` LLM output, `/mesh`, Decision Cards, Window FX, Workspace Switcher, and tenant branding) on:
  - `rtx5070-awnix0` (Onyx Zero — Aitherium Cyan)
  - `garg-jason` (RTX 5070 — GargBot Slate+Gold)
  - `awnix-garg` (Zenbook Duo — GargBot Slate+Gold)
  - Windows 11 (`awdesk`)
  - `garg-core.aithr.net` (Framework Desktop sovereign appliance)
- [ ] Lock `VERSION` (`1.0.0` prepared), update `CHANGELOG.md` (prepared), and tag **`aitheros-ui v1.0.0`** after M2–M4 QA gates pass.
