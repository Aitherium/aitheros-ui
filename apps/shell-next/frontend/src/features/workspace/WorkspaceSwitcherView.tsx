import { Badge, Button, Card } from "@pathscale/ui";
import type { JSX } from "@solidjs/web";
import { createSignal, For } from "solid-js";
import type { WorkspaceProfile } from "~/api/types";
import { shellStore } from "~/stores/shell";

export function WorkspaceSwitcherView(): JSX.Element {
  const activeWs = shellStore.workspace;
  const allWorkspaces = shellStore.workspaces;

  const [customName, setCustomName] = createSignal("");
  const [customSlug, setCustomSlug] = createSignal("");
  const [customPortal, setCustomPortal] = createSignal("");
  const [customAccent, setCustomAccent] = createSignal("#00E5FF");

  const handleCustomSwitch = async (ev: Event) => {
    ev.preventDefault();
    const name = customName().trim();
    const slug =
      customSlug().trim().toLowerCase().replace(/[^a-z0-9-]+/g, "-") ||
      name.toLowerCase().replace(/[^a-z0-9-]+/g, "-");
    if (!name || !slug) return;
    const profile: WorkspaceProfile = {
      schema_version: 1,
      id: slug,
      name,
      brand: name,
      brand_subtitle: "Custom Workspace",
      slug,
      tenant_id: `tnt_${slug.replace(/-/g, "_")}`,
      portal_url: customPortal().trim() || `https://${slug}.aitherium.com`,
      api_base_url: "https://api.aitherium.com",
      oidc_issuer: "https://auth.aitherium.com",
      accent: customAccent(),
      theme: "aitherium-obsidian",
      tier: "workspace",
      updated_at: new Date().toISOString(),
    };
    await shellStore.switchWorkspace(profile);
    setCustomName("");
    setCustomSlug("");
    setCustomPortal("");
  };

  return (
    <section
      id="view-workspace"
      data-testid="view-workspace"
      aria-label="Workspace Switcher"
      class="flex flex-col gap-4"
    >
      <div>
        <h1 class="text-base font-semibold tracking-tight text-[var(--text-primary)]">
          Workspace & Tenant Switcher
        </h1>
        <p class="text-xs text-[var(--text-muted)]">
          Switches ~/.aither/workspace.json, mirrors active-workspace.json & desk-tenant.json, and updates live tokens.
        </p>
      </div>

      <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
        <For each={allWorkspaces()}>
          {(ws) => {
            const isActive = () => activeWs().tenant_id === ws.tenant_id;
            return (
              <Card
                id={`workspace-card-${ws.id}`}
                data-testid={`workspace-card-${ws.tenant_id}`}
                class={`obs-surface flex flex-col justify-between gap-3 p-3.5 ${
                  isActive()
                    ? "border-[var(--accent-primary)]"
                    : "border-[var(--border-subtle)]"
                }`}
              >
                <div>
                  <div class="flex items-center justify-between gap-2">
                    <span class="flex items-center gap-2 text-sm font-semibold text-[var(--text-primary)]">
                      <span
                        class="inline-block size-3 rounded-full border border-white/25"
                        style={{ "background-color": ws.accent }}
                      />
                      {ws.brand}
                    </span>
                    <ShowActiveBadge active={isActive()} tier={ws.tier} />
                  </div>
                  <p class="mt-1 text-xs text-[var(--text-secondary)]">
                    {ws.brand_subtitle}
                  </p>
                  <div class="obs-mono mt-2 space-y-0.5 text-[10px] text-[var(--text-muted)]">
                    <div>tenant: {ws.tenant_id}</div>
                    <div>theme: {ws.theme}</div>
                    <div class="truncate">portal: {ws.portal_url}</div>
                  </div>
                </div>

                <Button
                  id={`workspace-switch-${ws.id}`}
                  data-testid={`workspace-switch-${ws.tenant_id}`}
                  type="button"
                  size="sm"
                  variant={isActive() ? "outline" : "solid"}
                  disabled={isActive()}
                  onClick={() => void shellStore.switchWorkspace(ws)}
                  class={`w-full rounded-md py-1.5 text-xs font-semibold ${
                    isActive()
                      ? "border border-[var(--border-subtle)] text-[var(--text-muted)]"
                      : "bg-[var(--accent-primary)] text-[#07080b]"
                  }`}
                >
                  {isActive() ? "Active Workspace" : `Switch to ${ws.brand}`}
                </Button>
              </Card>
            );
          }}
        </For>
      </div>

      <form
        id="workspace-custom-form"
        onSubmit={(e) => void handleCustomSwitch(e)}
        class="obs-surface space-y-2.5 p-3.5"
      >
        <div class="text-xs font-semibold text-[var(--text-primary)]">
          Connect Custom Tenant Workspace
        </div>
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-4">
          <input
            id="workspace-custom-name"
            type="text"
            value={customName()}
            onInput={(e) => setCustomName(e.currentTarget.value)}
            placeholder="Workspace name"
            aria-label="Custom workspace name"
            class="rounded-md border border-[var(--border-default)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
          />
          <input
            id="workspace-custom-slug"
            type="text"
            value={customSlug()}
            onInput={(e) => setCustomSlug(e.currentTarget.value)}
            placeholder="slug (e.g. acme)"
            aria-label="Custom workspace slug"
            class="rounded-md border border-[var(--border-default)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
          />
          <input
            id="workspace-custom-portal"
            type="url"
            value={customPortal()}
            onInput={(e) => setCustomPortal(e.currentTarget.value)}
            placeholder="https://acme.aitherium.com"
            aria-label="Custom portal URL"
            class="rounded-md border border-[var(--border-default)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
          />
          <div class="flex items-center gap-2">
            <input
              id="workspace-custom-accent"
              type="color"
              value={customAccent()}
              onInput={(e) => setCustomAccent(e.currentTarget.value)}
              aria-label="Custom workspace accent color"
              class="h-7 w-9 cursor-pointer rounded border border-[var(--border-default)] bg-transparent"
            />
            <Button
              id="workspace-custom-submit"
              type="submit"
              size="sm"
              variant="solid"
              flavor="primary"
              class="flex-1 rounded-md bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-semibold text-[#07080b]"
            >
              Connect
            </Button>
          </div>
        </div>
      </form>
    </section>
  );
}

function ShowActiveBadge(props: { active: boolean; tier: string }): JSX.Element {
  return (
    <Badge
      size="sm"
      flavor={props.active ? "primary" : "neutral"}
      variant={props.active ? "solid" : "outline"}
    >
      {props.active ? "Active" : props.tier}
    </Badge>
  );
}
