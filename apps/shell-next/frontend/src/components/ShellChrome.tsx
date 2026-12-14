import { Badge, Button, Flex } from "@pathscale/ui";
import type { JSX } from "@solidjs/web";
import { For, Show } from "solid-js";
import { recipe } from "solid-layouts/solid-2";
import type { ShellViewId } from "~/api/types";
import { Orb2d } from "~/components/Orb2d";
import { shellStore } from "~/stores/shell";
import { getActiveTheme } from "~/stores/theme";

interface NavItem {
  id: ShellViewId;
  label: string;
  shortLabel: string;
  testId: string;
}

const NAV_ITEMS: NavItem[] = [
  { id: "decisions", label: "Decisions", shortLabel: "DEC", testId: "nav-decisions" },
  { id: "rolodex", label: "Rolodex", shortLabel: "RLX", testId: "nav-rolodex" },
  { id: "workspace", label: "Workspaces", shortLabel: "WKS", testId: "nav-workspace" },
  { id: "hud", label: "Swarm / HUD", shortLabel: "HUD", testId: "nav-hud" },
  { id: "settings", label: "Settings", shortLabel: "SET", testId: "nav-settings" },
];

const shellSurfaceRecipe = recipe({
  component: "aither-shell-surface",
  slots: {
    root: {
      base: "flex h-full w-full flex-col overflow-hidden bg-[var(--bg-deep)] text-[var(--text-primary)]",
    },
  },
});

export function ShellChrome(props: { children: JSX.Element }): JSX.Element {
  const ws = shellStore.workspace;
  const caps = shellStore.runtimeCaps;
  const deck = shellStore.deckState;
  const active = shellStore.activeView;
  const theme = getActiveTheme;
  const shellAttrs = shellSurfaceRecipe.resolve({}).root;

  return (
    <div
      id="aitheros-shell-root"
      {...shellAttrs}
    >
      {/* Top Bar */}
      <header
        role="banner"
        aria-label="AitherOS Shell Topbar"
        class="flex h-12 shrink-0 items-center justify-between border-b border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3"
      >
        <Flex align="center" gap="sm" class="min-w-0">
          <Orb2d
            size={28}
            status={shellStore.hudSnapshot().bridgeStatus === "online" ? "online" : "offline"}
          />
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <span
                data-testid="shell-brand-name"
                class="truncate text-sm font-semibold tracking-tight text-[var(--text-primary)]"
              >
                {ws().brand}
              </span>
              <span class="obs-mono rounded px-1.5 py-0.5 text-[10px] border border-[var(--border-subtle)] text-[var(--accent-primary)]">
                {ws().tenant_id}
              </span>
            </div>
          </div>
        </Flex>

        <Flex align="center" gap="sm">
          <Badge
            size="sm"
            variant="outline"
            data-testid="runtime-badge"
            aria-label={`Runtime ${caps().runtime}`}
          >
            {caps().runtime}
          </Badge>
          <span
            data-testid="theme-preset-badge"
            class="obs-mono hidden sm:inline-block rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2 py-0.5 text-[10px] text-[var(--text-muted)]"
          >
            {theme().preset}
          </span>
          <Show when={deck().openCount > 0}>
            <span
              data-testid="open-decisions-count"
              class="obs-mono rounded-full bg-[var(--accent-primary)] px-2 py-0.5 text-[10px] font-bold text-[#07080b]"
            >
              {deck().openCount} waiting
            </span>
          </Show>
        </Flex>
      </header>

      {/* Main Split: Left Navigation Rail + Content Surface */}
      <div class="flex min-h-0 flex-1 overflow-hidden">
        <nav
          role="navigation"
          aria-label="Companion surfaces"
          class="flex w-44 shrink-0 flex-col gap-1 border-r border-[var(--border-subtle)] bg-[var(--bg-base)] p-2"
        >
          <For each={NAV_ITEMS}>
            {(item) => {
              const isSelected = () => active() === item.id;
              return (
                <Button
                  id={`nav-${item.id}`}
                  data-testid={item.testId}
                  type="button"
                  role="button"
                  variant={isSelected() ? "solid" : "ghost"}
                  flavor={isSelected() ? "primary" : "neutral"}
                  aria-current={isSelected() ? "page" : undefined}
                  aria-label={item.label}
                  onClick={() => shellStore.setActiveView(item.id)}
                  class={`flex w-full items-center justify-between rounded-md px-2.5 py-2 text-left text-xs font-medium transition-colors ${
                    isSelected()
                      ? "border border-[var(--accent-primary)] bg-[var(--dg-accent-soft)] text-[var(--text-primary)]"
                      : "border border-transparent text-[var(--text-secondary)] hover:bg-[var(--bg-elevated)]"
                  }`}
                >
                  <span>{item.label}</span>
                  <span class="obs-mono text-[10px] text-[var(--text-muted)]">
                    {item.id === "decisions" && deck().openCount > 0
                      ? String(deck().openCount)
                      : item.shortLabel}
                  </span>
                </Button>
              );
            }}
          </For>

          <div class="mt-auto border-t border-[var(--border-subtle)] pt-2">
            <div class="px-2 py-1 text-[10px] text-[var(--text-muted)] obs-mono">
              <div>{ws().brand_subtitle}</div>
              <div class="truncate opacity-75">{ws().portal_url}</div>
            </div>
          </div>
        </nav>

        <main
          role="main"
          aria-label="Active companion view"
          class="flex min-w-0 flex-1 flex-col overflow-y-auto bg-[var(--bg-deep)] p-4"
        >
          <Show when={shellStore.statusToast()}>
            {(msg) => (
              <div
                role="status"
                data-testid="shell-status-toast"
                class="mb-3 flex items-center justify-between rounded-md border border-[var(--border-default)] bg-[var(--bg-elevated)] px-3 py-1.5 text-xs text-[var(--text-primary)]"
              >
                <span>{msg()}</span>
                <button
                  type="button"
                  aria-label="Dismiss notification"
                  onClick={() => shellStore.setStatusToast(null)}
                  class="ml-3 text-[11px] text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                >
                  Dismiss
                </button>
              </div>
            )}
          </Show>
          {props.children}
        </main>
      </div>
    </div>
  );
}
