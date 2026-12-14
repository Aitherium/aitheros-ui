import type { JSX } from "@solidjs/web";
import { Match, onSettled, Switch } from "solid-js";
import { ShellChrome } from "~/components/ShellChrome";
import { DecisionsView } from "~/features/decisions/DecisionsView";
import { SwarmChatHudView } from "~/features/hud/SwarmChatHudView";
import { RolodexView } from "~/features/rolodex/RolodexView";
import { SettingsView } from "~/features/settings/SettingsView";
import { WorkspaceSwitcherView } from "~/features/workspace/WorkspaceSwitcherView";
import { shellStore } from "~/stores/shell";

export function App(): JSX.Element {
  onSettled(() => {
    void shellStore.bootstrap();
  });

  return (
    <ShellChrome>
      <Switch
        fallback={
          <div
            data-testid="shell-boot-error"
            class="obs-surface p-4 text-xs text-[var(--accent-danger)]"
          >
            Failed to initialize shell: {shellStore.bootError() ?? "unknown error"}
          </div>
        }
      >
        <Match when={shellStore.bootStatus() === "loading"}>
          <div
            role="status"
            data-testid="shell-loading"
            class="obs-surface p-6 text-center text-xs text-[var(--text-muted)]"
          >
            Loading AitherOS companion surfaces…
          </div>
        </Match>
        <Match when={shellStore.bootStatus() === "ready"}>
          <Switch>
            <Match when={shellStore.activeView() === "decisions"}>
              <DecisionsView />
            </Match>
            <Match when={shellStore.activeView() === "rolodex"}>
              <RolodexView />
            </Match>
            <Match when={shellStore.activeView() === "workspace"}>
              <WorkspaceSwitcherView />
            </Match>
            <Match when={shellStore.activeView() === "settings"}>
              <SettingsView />
            </Match>
            <Match when={shellStore.activeView() === "hud"}>
              <SwarmChatHudView />
            </Match>
          </Switch>
        </Match>
      </Switch>
    </ShellChrome>
  );
}

export default App;
