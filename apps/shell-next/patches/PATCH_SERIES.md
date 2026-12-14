# Windows MSVC & Public Engine Patch Series

Upstream-ready `git format-patch` series exported from local `fix/windows-msvc-port` branches across the 5 browser stack repositories. No remote pushes or remote PRs were created.

## Repository Inventory

| Repo | Branch | Base SHA | Head SHA | Patch Count | Tree Match Check |
| :--- | :--- | :--- | :--- | :---: | :--- |
| `ekostd` | `fix/windows-msvc-port` | `a98d992e54923a50ef2b889debf54b4aa154a604` | `ed769a0b66c9601c12bd44e231b019050ca80193` | 3 | `git am` exact tree match |
| `nagoya` | `fix/windows-msvc-port` | `37766e790cd595c1eff9cf0693bcf0cbb44e334b` | `60ece46c533756704169daa26e20c98daac9bdef` | 2 | `git am` exact tree match |
| `ps-blitz` | `fix/windows-msvc-port` (shallow) | `49015b14d83876408047bb11a2ebb2423ff65e4e` | `6bd389feb0b3ebcb706909f7570e1c4124462950` | 3 | `git am` exact tree match |
| `izumo` | `fix/windows-msvc-port` (shallow) | `d5b723ba8b7da0fcc5e243fd07b946b211c4c247` | `446f0437e4d4d9d2b378f15c537ff3c35a480d1b` | 1 | `git am` exact tree match |
| `chuzz` | `fix/windows-msvc-port` | `c964181d67004aa2be04bf718ba42d879679e899` | `7b3246e9913374c1dd030896a034107269118dcb` | 2 | `git am` exact tree match |

## Patch Files

### `patches/ekostd/`
1. `0001-Add-Windows-MSVC-platform-support-across-UCRT-Win32-.patch` (`2dc1b26`)
2. `0002-Add-complete-UCRT-errno-constants-including-EPROTO-f.patch` (`e41fb10`)
3. `0003-windows-back-ThreadLocal-with-FLS-destructors-and-te.patch` (`ed769a0`)

### `patches/nagoya/`
1. `0001-Add-Windows-MSVC-support-across-reactor-socket-resol.patch` (`ba9c69c`)
2. `0002-reactor-windows-fix-WakeSocket-wake-drain-race-and-h.patch` (`60ece46`)

### `patches/ps-blitz/`
1. `0001-Box-ApplicationHandler-for-winit-0.31-run_app-and-fi.patch` (`62df014`)
2. `0002-Support-async-methods-in-JS-object-literal-parser.patch` (`e3940ea`)
3. `0003-Implement-Function.prototype.length-for-functions-an.patch` (`6bd389f`)

### `patches/izumo/`
1. `0001-Enable-Windows-MSVC-runtime-and-tauri-compat-support.patch` (`446f043`)

### `patches/chuzz/`
1. `0001-Port-chuzz-and-chuzz-control-to-Windows-MSVC-with-pu.patch` (`0a28329`)
   - Isolates `crates.vip` (`ekojit`, `blitz-script-ekojit` removed from default dependency graph; `[registries.vip]` commented in `.cargo/config.toml`; `"dep:backend-se"` removed from `javascript`).
   - Adds public `ps-boa-engine ^1.1.4` (`boa` feature) and `page_public_driver.rs` on `ps-blitz-script::native::Guest` + `boa_engine`, gating `page_ekojit_*`, `page_native_driver`, and ekojit profile hooks behind `#[cfg(feature = "ekojit")]`.
   - Removes hard `bun` requirement in `apps/chuzz/build.rs` and `apps/chuzz/frontend/package.json` (`CHUZZ_PREBUILT_FRONTEND`, `CHUZZ_SKIP_FRONTEND_BUILD`, `bun`/`npm`/`pnpm` fallback, placeholder fallback, `scripts/solid-2-boundary.mjs`).
   - Replaces `system-fonts`/`device-audio` in Linux `gui` defaults with `headless-fonts` so Linux builds cleanly without fontconfig/ALSA dev headers.
   - Ports `chuzz-control` and `chuzz` to `x86_64-pc-windows-msvc` (loopback TCP control transport `tcp://127.0.0.1:<port>` + Win32 process liveness in `chuzz-control`; platform gating for Unix sockets, signals, `libc`, and sandboxing in `chuzz`).
2. `0002-Match-debug-control-cfg-on-PageDocumentHost-service_.patch` (`7b3246e`)
   - Defines `debug-control = ["izumo?/debug-control"]` on `chuzz` (enabled in `gui`) and gates `PageDocumentHost::service_debug_controller` under `#[cfg(feature = "debug-control")]` to match `izumo::DocumentHost`.

## Verification Results

### Post-Repair Checks (`ekostd` `ed769a0`, `nagoya` `60ece46`, `chuzz` `7b3246e`)
- `cargo fmt --all -- --check`: **EXIT 0**.
- `cargo check --config .cargo/local-engine.toml -p chuzz` (Linux): **EXIT 0**.
- `cargo test --config .cargo/local-engine.toml -p chuzz-control` (Linux): **15 passed, 0 failed** (`lib`) + 0 bin/doc tests (**EXIT 0**).
- `cargo xwin check --config .cargo/local-engine.toml --workspace --target x86_64-pc-windows-msvc`: **EXIT 0**.
- `git am` verification across all 5 repos in clean `/tmp/` clones from base SHAs: **EXIT 0** (`EXACT TREE MATCH: OK` for all 5 repos).

### Baseline M2 Full Suite (`chuzz` `0a28329`, `ekostd` `e41fb10`, `nagoya` `ba9c69c`)
- Dependency graph isolation: `cargo tree --config .cargo/local-engine.toml -p chuzz | grep -iE "ekojit|vip"` -> `ZERO ekojit/vip nodes`; `--features boa` resolves `ps-blitz-script v0.7.1` and `ps-boa-engine v1.1.4`.
- Linux (`x86_64-unknown-linux-gnu`):
  - `cargo check --workspace` / headless `cargo check` / `cargo clippy --workspace --features boa`: **EXIT 0**.
  - `cargo test --lib --features boa`: **108 passed, 1 failed, 1 ignored** (`webgpu::compressed_tests::compressed_tail_mips_write_and_copy_through_webgpu_paths` failed on WSL2 software Vulkan returning zeros; `cookie_store::tests::a_copied_damaged_profile_opens_empty` ignored).
  - `cargo test --lib` (default features): **107 passed, 1 failed, 1 ignored** (same software Vulkan failure and ignored test).
  - Integration tests (`--test "*" --features boa --no-fail-fast`): `follows_a_link` **1/1 passed**, `js_event_property_semantics` **1/1 passed**, `serves_inspection` **1/1 passed**; `page-host-runtime` failed (`ReferenceError: history is not defined`, targets `ekojit` runtime globals).
- Windows 11 MSVC (`x86_64-pc-windows-msvc` via `cargo-xwin`):
  - `cargo xwin build` (`chuzz-control`, `chuzz` headless, `chuzz` gui `--features boa`): **EXIT 0**.
  - Native Windows 11 `.exe` execution via `cmd.exe`:
    - `chuzz_control`: **15 passed, 0 failed, 0 ignored** (0.20s) — **EXIT 0**.
    - `chuzz_inspect`: **0 passed, 0 failed, 0 ignored** (0.00s) — **EXIT 0**.
    - `chuzz` (`--lib --features boa`): **106 passed, 0 failed, 1 ignored** (7.46s, including `webgpu::compressed_tests::compressed_tail_mips_write_and_copy_through_webgpu_paths`, `page_public_driver::tests::*`, `capture::tests::*`, `frontend::tests::*`; `a_copied_damaged_profile_opens_empty` ignored) — **EXIT 0**.

## Apply Instructions

From a clean checkout of each repository at its listed base SHA:

```bash
git am /path/to/patches/<repo>/*.patch
```

For local multi-repo Cargo resolution without committing `path =` overrides in `chuzz`, configure `.cargo/local-engine.toml` (gitignored) and pass `--config .cargo/local-engine.toml`.
