import { Badge, Button, Card, Switch } from "@pathscale/ui";
import type { JSX } from "@solidjs/web";
import { For } from "solid-js";
import { VrmAvatarPanel } from "~/components/VrmAvatarPanel";
import { shellStore } from "~/stores/shell";
import { DARKGLASS_PRESETS, getActiveTheme } from "~/stores/theme";

export function SettingsView(): JSX.Element {
  const settings = shellStore.settings;
  const caps = shellStore.runtimeCaps;
  const avatarMode = shellStore.avatarMode;
  const health = shellStore.serviceHealth;
  const activeTheme = getActiveTheme;

  return (
    <section
      id="view-settings"
      data-testid="view-settings"
      aria-label="Shell Settings & DarkGlass"
      class="flex flex-col gap-4"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 class="text-base font-semibold tracking-tight text-[var(--text-primary)]">
            Settings & DarkGlass Theme
          </h1>
          <p class="text-xs text-[var(--text-muted)]">
            Syncs ~/.aither/darkglass-theme.json, darkglass-live.json, avatar gate, and local service health.
          </p>
        </div>
        <Button
          id="theme-mode-toggle"
          data-testid="theme-mode-toggle"
          type="button"
          size="sm"
          variant="outline"
          onClick={() =>
            void shellStore.updateThemePreset(
              activeTheme().preset,
              activeTheme().mode === "dark" ? "light" : "dark",
            )
          }
          class="rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-1 text-xs"
        >
          Mode: {activeTheme().mode === "dark" ? "Dark Obsidian" : "Light"}
        </Button>
      </div>

      {/* DarkGlass Presets */}
      <Card class="obs-surface space-y-3 p-3.5">
        <div class="flex items-center justify-between">
          <span class="text-xs font-semibold text-[var(--text-primary)]">
            DarkGlass Presets
          </span>
          <span class="obs-mono text-[11px] text-[var(--accent-primary)]">
            {activeTheme().preset}
          </span>
        </div>

        <div class="grid grid-cols-2 gap-2 sm:grid-cols-3">
          <For each={DARKGLASS_PRESETS}>
            {(preset) => {
              const selected = () => activeTheme().preset === preset.id;
              return (
                <Button
                  id={`preset-btn-${preset.id}`}
                  data-testid={`preset-btn-${preset.id}`}
                  type="button"
                  size="sm"
                  variant={selected() ? "solid" : "outline"}
                  onClick={() => void shellStore.updateThemePreset(preset.id)}
                  class={`flex items-center justify-between rounded-md px-2.5 py-2 text-left text-xs ${
                    selected()
                      ? "border border-[var(--accent-primary)] bg-[var(--dg-accent-soft)] text-[var(--text-primary)]"
                      : "border border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                  }`}
                >
                  <span class="truncate">{preset.label}</span>
                  <span class="flex items-center gap-1">
                    <span
                      class="inline-block size-2.5 rounded-full border border-white/20"
                      style={{ "background-color": preset.accent }}
                    />
                    <span
                      class="inline-block size-2.5 rounded-full border border-white/20"
                      style={{ "background-color": preset.bgSurface }}
                    />
                  </span>
                </Button>
              );
            }}
          </For>
        </div>

        {/* Custom Hex Pickers */}
        <div class="grid grid-cols-1 gap-2 border-t border-[var(--border-subtle)] pt-3 sm:grid-cols-3">
          <label class="flex items-center justify-between rounded-md border border-[var(--border-subtle)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs">
            <span class="text-[var(--text-secondary)]">Accent Primary</span>
            <input
              id="color-accent-primary"
              data-testid="color-accent-primary"
              type="color"
              value={activeTheme().accent_primary}
              onInput={(e) =>
                void shellStore.updateThemePreset(activeTheme().preset, undefined, {
                  accent: e.currentTarget.value,
                  accent_primary: e.currentTarget.value,
                })
              }
              class="h-5 w-7 cursor-pointer border-0 bg-transparent p-0"
            />
          </label>
          <label class="flex items-center justify-between rounded-md border border-[var(--border-subtle)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs">
            <span class="text-[var(--text-secondary)]">Accent Secondary</span>
            <input
              id="color-accent-secondary"
              data-testid="color-accent-secondary"
              type="color"
              value={activeTheme().accent_secondary}
              onInput={(e) =>
                void shellStore.updateThemePreset(activeTheme().preset, undefined, {
                  accent_alt: e.currentTarget.value,
                  accent_secondary: e.currentTarget.value,
                })
              }
              class="h-5 w-7 cursor-pointer border-0 bg-transparent p-0"
            />
          </label>
          <label class="flex items-center justify-between rounded-md border border-[var(--border-subtle)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs">
            <span class="text-[var(--text-secondary)]">Surface Hex</span>
            <input
              id="color-bg-surface"
              data-testid="color-bg-surface"
              type="color"
              value={activeTheme().bg_surface}
              onInput={(e) =>
                void shellStore.updateThemePreset(activeTheme().preset, undefined, {
                  bg_surface: e.currentTarget.value,
                })
              }
              class="h-5 w-7 cursor-pointer border-0 bg-transparent p-0"
            />
          </label>
        </div>
      </Card>

      {/* Avatar Mode & VRM Gate */}
      <Card class="obs-surface space-y-3 p-3.5">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div>
            <div class="text-xs font-semibold text-[var(--text-primary)]">
              Companion Avatar Surface
            </div>
            <p class="text-[11px] text-[var(--text-muted)]">
              2D Fairy Orb runs identically on Blitz & WebView. 3D VRM is hard-gated to webview-runtime.
            </p>
          </div>
          <div class="flex items-center gap-2">
            <Button
              id="avatar-mode-orb2d"
              data-testid="avatar-mode-orb2d"
              type="button"
              size="sm"
              variant={avatarMode() === "orb2d" ? "solid" : "outline"}
              onClick={() => void shellStore.updateAvatarMode("orb2d")}
              class={`rounded-md px-2.5 py-1 text-xs ${
                avatarMode() === "orb2d"
                  ? "bg-[var(--accent-primary)] font-semibold text-[#07080b]"
                  : "border border-[var(--border-default)] text-[var(--text-secondary)]"
              }`}
            >
              2D Orb
            </Button>
            <Button
              id="avatar-mode-vrm"
              data-testid="avatar-mode-vrm"
              type="button"
              size="sm"
              variant={avatarMode() === "vrm-ondemand" ? "solid" : "outline"}
              disabled={!caps().supportsVrm}
              onClick={() => void shellStore.updateAvatarMode("vrm-ondemand")}
              class={`rounded-md px-2.5 py-1 text-xs ${
                !caps().supportsVrm
                  ? "cursor-not-allowed border border-[var(--border-subtle)] opacity-50 text-[var(--text-muted)]"
                  : avatarMode() === "vrm-ondemand"
                    ? "bg-[var(--accent-primary)] font-semibold text-[#07080b]"
                    : "border border-[var(--border-default)] text-[var(--text-secondary)]"
              }`}
            >
              VRM On-Demand {caps().supportsVrm ? "" : "(WebView Only)"}
            </Button>
          </div>
        </div>

        <VrmAvatarPanel />
      </Card>

      {/* Diagnostics & Endpoint Health */}
      <Card class="obs-surface space-y-3 p-3.5">
        <div class="flex items-center justify-between">
          <div>
            <div class="text-xs font-semibold text-[var(--text-primary)]">
              Blitz Control Diagnostics
            </div>
            <div class="text-[11px] text-[var(--text-muted)]">
              Enables blitz-dom layout phase timing & blitz-control-protocol inspector hooks.
            </div>
          </div>
          <Switch
            id="blitz-diagnostics-toggle"
            data-testid="blitz-diagnostics-toggle"
            checked={settings().blitzDiagnostics}
            aria-label="Toggle Blitz Control Diagnostics"
            onChange={(checked) => void shellStore.setBlitzDiagnostics(checked)}
          />
        </div>

        <div class="border-t border-[var(--border-subtle)] pt-3">
          <div class="mb-2 flex items-center justify-between">
            <span class="text-xs font-semibold text-[var(--text-primary)]">
              Local Endpoint Health
            </span>
            <Button
              id="health-refresh-btn"
              data-testid="health-refresh-btn"
              type="button"
              size="sm"
              variant="outline"
              onClick={() => void shellStore.refreshHealth()}
              class="rounded border border-[var(--border-default)] px-2.5 py-1 text-[11px]"
            >
              Probe Ports
            </Button>
          </div>
          <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <For each={health()}>
              {(probe) => (
                <div
                  data-testid={`health-probe-${probe.port}`}
                  class="obs-elevated flex items-center justify-between gap-2 px-2.5 py-2"
                >
                  <div class="min-w-0">
                    <div class="flex items-center gap-1.5 text-xs font-medium text-[var(--text-primary)]">
                      <span>{probe.name}</span>
                      <span class="obs-mono text-[10px] text-[var(--text-muted)]">
                        :{probe.port}
                      </span>
                    </div>
                    <div class="truncate text-[10px] text-[var(--text-muted)]">
                      {probe.detail || probe.url}
                    </div>
                  </div>
                  <Badge
                    size="sm"
                    flavor={
                      probe.status === "ok"
                        ? "success"
                        : probe.status === "degraded"
                          ? "warning"
                          : "danger"
                    }
                  >
                    {probe.status}
                  </Badge>
                </div>
              )}
            </For>
          </div>
        </div>
      </Card>
    </section>
  );
}
