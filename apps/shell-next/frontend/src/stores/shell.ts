import { createSignal } from "solid-js";
import { listenShellEvent, shellApi } from "~/api/client";
import type {
  AvatarMode,
  ChatChunkEvent,
  ColorMode,
  DarkGlassThemeConfig,
  DeckState,
  HudMessage,
  HudSnapshot,
  RolodexDocument,
  RolodexItem,
  RuntimeCapabilities,
  ServiceHealthProbe,
  ShellSettings,
  ShellViewId,
  WorkspaceProfile,
} from "~/api/types";
import { transportNote } from "~/lib/deckHelpers";
import {
  applyDarkGlassTheme,
  buildThemeConfig,
  loadSavedDarkGlassOverride,
  tenantDefaultPreset,
} from "~/stores/theme";

const [activeView, setActiveView] = createSignal<ShellViewId>("decisions");
const [runtimeCaps, setRuntimeCaps] = createSignal<RuntimeCapabilities>({
  runtime: "browser",
  supportsVrm: false,
  supportsControl: true,
  isDesktop: false,
});
const [bootStatus, setBootStatus] = createSignal<"loading" | "ready" | "error">(
  "loading",
);
const [bootError, setBootError] = createSignal<string | null>(null);
const [statusToast, setStatusToast] = createSignal<string | null>(null);

const [deckState, setDeckState] = createSignal<DeckState>({
  decisions: [],
  openCount: 0,
  totalCount: 0,
  endedCount: 0,
  needsYouIds: [],
  fyiIds: [],
  agent: "aither",
});

const [rolodexDoc, setRolodexDoc] = createSignal<RolodexDocument>({
  version: 19,
  items: [],
});

const [workspace, setWorkspace] = createSignal<WorkspaceProfile>({
  schema_version: 1,
  id: "aitherium",
  name: "Aitherium",
  brand: "Aitherium",
  brand_subtitle: "AitherOS Prime",
  slug: "aitherium",
  tenant_id: "tnt_aitherium",
  portal_url: "https://app.aitherium.com",
  api_base_url: "https://api.aitherium.com",
  oidc_issuer: "https://auth.aitherium.com",
  accent: "#00E5FF",
  theme: "aitherium-obsidian",
  tier: "prime",
  updated_at: new Date().toISOString(),
});
const [workspaces, setWorkspaces] = createSignal<WorkspaceProfile[]>([]);

const [settings, setSettings] = createSignal<ShellSettings>({
  theme: buildThemeConfig("aitherium-obsidian", "dark"),
  avatarMode: "orb2d",
  blitzDiagnostics: false,
});

const [serviceHealth, setServiceHealth] = createSignal<ServiceHealthProbe[]>(
  [],
);

const [hudSnapshot, setHudSnapshot] = createSignal<HudSnapshot>({
  messages: [],
  sessions: [],
  telemetry: {
    p1_intent: "Initializing cognitive spine…",
    p1_effort: 5,
    p1_confidence: 0,
    p2_context_used: 0,
    p2_context_budget: 65536,
    p2_evicted: 0,
    p3_mcts_rollouts: 0,
    p3_mcts_pruned: 0,
    p4_active_agents: 0,
    p5_artifacts_created: 0,
    p6_crystallized: 0,
    p6_brier_score: 0,
    updated_at: new Date().toISOString(),
  },
  bridgeStatus: "offline",
});

let listenersBound = false;

export const shellStore = {
  activeView,
  setActiveView,
  runtimeCaps,
  bootStatus,
  bootError,
  statusToast,
  setStatusToast,
  deckState,
  rolodexDoc,
  workspace,
  workspaces,
  settings,
  avatarMode: () => {
    const mode = settings().avatarMode;
    // Hard gate: never allow vrm-ondemand when runtime cannot support VRM.
    return runtimeCaps().supportsVrm ? mode : "orb2d";
  },
  serviceHealth,
  hudSnapshot,

  async bootstrap(): Promise<void> {
    setBootStatus("loading");
    setBootError(null);
    try {
      const [caps, deck, rolodex, ws, wsList, loadedSettings, health, hud] =
        await Promise.all([
          shellApi.getRuntimeCapabilities(),
          shellApi.getDeckState(),
          shellApi.getRolodex(),
          shellApi.getWorkspace(),
          shellApi.listWorkspaces(),
          shellApi.getSettings(),
          shellApi.getServiceHealth(),
          shellApi.getHudSnapshot(),
        ]);

      setRuntimeCaps(caps);
      if (typeof document !== "undefined" && caps.runtime === "blitz") {
        document.documentElement.setAttribute("data-blitz-renderer", "");
      }

      setDeckState(deck);
      setRolodexDoc(rolodex);
      setWorkspace(ws);
      setWorkspaces(wsList);

      const localOverride = loadSavedDarkGlassOverride();
      const mergedTheme: DarkGlassThemeConfig =
        localOverride &&
        Number(localOverride.updated_at ?? 0) >
          Number(loadedSettings.theme.updated_at ?? 0)
          ? buildThemeConfig(
              localOverride.preset ?? loadedSettings.theme.preset,
              localOverride.mode ?? loadedSettings.theme.mode,
              localOverride,
            )
          : loadedSettings.theme;

      const safeAvatarMode: AvatarMode = caps.supportsVrm
        ? loadedSettings.avatarMode
        : "orb2d";

      const effectiveSettings: ShellSettings = {
        ...loadedSettings,
        theme: mergedTheme,
        avatarMode: safeAvatarMode,
      };
      setSettings(effectiveSettings);
      applyDarkGlassTheme(effectiveSettings.theme, false);

      setServiceHealth(health);
      setHudSnapshot(hud);
      setBootStatus("ready");

      if (!listenersBound) {
        listenersBound = true;
        void listenShellEvent<DeckState>("deck_updated", (nextDeck) => {
          setDeckState(nextDeck);
        });
        void listenShellEvent<ChatChunkEvent>("chat_chunk", (chunk) => {
          setHudSnapshot((prev) => {
            const idx = prev.messages.findIndex((m) => m.id === chunk.messageId);
            if (idx === -1) {
              const created: HudMessage = {
                id: chunk.messageId,
                role: "assistant",
                author: "Aither",
                text: chunk.delta,
                timestamp: Math.floor(Date.now() / 1000),
                model: chunk.model ?? "local",
                status: chunk.done ? chunk.status ?? "complete" : "streaming",
              };
              return { ...prev, messages: [...prev.messages, created] };
            }
            const nextMessages = prev.messages.slice();
            const existing = nextMessages[idx];
            nextMessages[idx] = {
              ...existing,
              text: existing.text + chunk.delta,
              model: chunk.model ?? existing.model,
              status: chunk.done
                ? chunk.status ?? "complete"
                : "streaming",
            };
            return { ...prev, messages: nextMessages };
          });
        });
        void listenShellEvent<WorkspaceProfile>("workspace_changed", (nextWs) => {
          setWorkspace(nextWs);
        });
        void listenShellEvent<DarkGlassThemeConfig>("theme_changed", (cfg) => {
          applyDarkGlassTheme(cfg, true);
          setSettings((prev) => ({ ...prev, theme: cfg }));
        });
      }
    } catch (err) {
      setBootError(transportNote(String(err)));
      setBootStatus("error");
    }
  },

  async refreshDeck(): Promise<void> {
    const deck = await shellApi.getDeckState();
    setDeckState(deck);
  },

  async answerDecision(
    id: string,
    optionKey: string,
    note?: string,
  ): Promise<void> {
    const res = await shellApi.answerDecision({ id, optionKey, note });
    setStatusToast(res.detail ?? `Answered ${id}`);
    await this.refreshDeck();
  },

  async cancelDecision(id: string): Promise<void> {
    const res = await shellApi.cancelDecision({ id });
    setStatusToast(res.detail ?? `Dismissed ${id}`);
    await this.refreshDeck();
  },

  async submitCredential(id: string, secretValue: string): Promise<void> {
    const res = await shellApi.submitCredential({ id, secretValue });
    setStatusToast(res.detail ?? "Credential saved");
    await this.refreshDeck();
  },

  async toggleFavoriteRolodex(id: string): Promise<void> {
    const current = rolodexDoc();
    const next: RolodexDocument = {
      ...current,
      version: Math.max(19, current.version),
      items: current.items.map((item) =>
        item.id === id ? { ...item, favorite: !item.favorite } : item,
      ),
    };
    const saved = await shellApi.saveRolodex(next);
    setRolodexDoc(saved);
  },

  async addRolodexItem(input: {
    id: string;
    title: string;
    subtitle: string;
    kind: "app" | "url";
    target: string;
    deck: RolodexItem["deck"];
    favorite: boolean;
    openMode: "window" | "tab";
    desktopFile?: string;
    icon?: string;
    adminOnly?: boolean;
  }): Promise<void> {
    const current = rolodexDoc();
    const created: RolodexItem = {
      ...input,
      order: current.items.length,
    };
    const next: RolodexDocument = {
      ...current,
      version: Math.max(19, current.version),
      items: [
        ...current.items.filter((i) => i.id !== input.id),
        created,
      ],
    };
    const saved = await shellApi.saveRolodex(next);
    setRolodexDoc(saved);
    setStatusToast(`Added ${input.title} to Rolodex`);
  },

  async removeRolodexItem(id: string): Promise<void> {
    const current = rolodexDoc();
    const next: RolodexDocument = {
      ...current,
      version: Math.max(19, current.version),
      items: current.items.filter((i) => i.id !== id),
    };
    const saved = await shellApi.saveRolodex(next);
    setRolodexDoc(saved);
  },

  async launchRolodexItem(item: RolodexItem): Promise<void> {
    const res = await shellApi.launchRolodexItem(item.id);
    setStatusToast(res.detail ?? `Launched ${item.title}`);
  },

  async switchWorkspace(nextWs: WorkspaceProfile): Promise<void> {
    const saved = await shellApi.switchWorkspace(nextWs);
    setWorkspace(saved);
    setWorkspaces((prev) =>
      prev.some((w) => w.id === saved.id)
        ? prev.map((w) => (w.id === saved.id ? saved : w))
        : [...prev, saved],
    );
    const presetId =
      saved.theme || tenantDefaultPreset(saved.tenant_id);
    const nextTheme = buildThemeConfig(presetId, settings().theme.mode, {
      accent: saved.accent,
      accent_primary: saved.accent,
    });
    const nextSettings: ShellSettings = { ...settings(), theme: nextTheme };
    setSettings(nextSettings);
    applyDarkGlassTheme(nextTheme, true);
    await shellApi.saveSettings(nextSettings);
    setStatusToast(`Switched workspace to ${saved.brand}`);
  },

  async updateThemePreset(
    presetId: string,
    mode?: ColorMode,
    overrides?: Partial<DarkGlassThemeConfig>,
  ): Promise<void> {
    const targetMode = mode ?? settings().theme.mode;
    const nextTheme = buildThemeConfig(presetId, targetMode, overrides);
    const nextSettings: ShellSettings = { ...settings(), theme: nextTheme };
    setSettings(nextSettings);
    applyDarkGlassTheme(nextTheme, true);
    const saved = await shellApi.saveSettings(nextSettings);
    setSettings(saved);
  },

  async updateAvatarMode(mode: AvatarMode): Promise<void> {
    if (mode === "vrm-ondemand" && !runtimeCaps().supportsVrm) {
      setStatusToast("3D VRM is disabled under Blitz; staying on 2D Fairy Orb.");
      return;
    }
    const nextSettings: ShellSettings = { ...settings(), avatarMode: mode };
    const saved = await shellApi.saveSettings(nextSettings);
    setSettings(saved);
  },

  async setBlitzDiagnostics(enabled: boolean): Promise<void> {
    await shellApi.setBlitzDiagnostics(enabled);
    const nextSettings: ShellSettings = {
      ...settings(),
      blitzDiagnostics: enabled,
    };
    const saved = await shellApi.saveSettings(nextSettings);
    setSettings(saved);
  },

  async refreshHealth(): Promise<void> {
    const probes = await shellApi.getServiceHealth();
    setServiceHealth(probes);
  },

  async sendHudMessage(text: string, sessionId?: string): Promise<void> {
    const trimmed = text.trim();
    if (!trimmed) return;
    const userMsg: HudMessage = {
      id: `local-user-${Date.now()}`,
      role: "user",
      author: "Owner",
      text: trimmed,
      timestamp: Math.floor(Date.now() / 1000),
      model: "user",
      status: "complete",
    };
    setHudSnapshot((prev) => ({
      ...prev,
      messages: [...prev.messages, userMsg],
    }));

    try {
      const reply = await shellApi.sendHudMessage(trimmed, sessionId);
      setHudSnapshot((prev) => ({
        ...prev,
        bridgeStatus: reply.status === "offline" ? "offline" : "online",
        messages: prev.messages.some((m) => m.id === reply.id)
          ? prev.messages
          : [...prev.messages, reply],
      }));
    } catch (err) {
      const errText = transportNote(String(err));
      const isTimeout = /no answer in time/i.test(errText);
      const fallbackMsg: HudMessage = {
        id: `local-err-${Date.now()}`,
        role: "assistant",
        author: "Aither Bridge",
        text: errText,
        timestamp: Math.floor(Date.now() / 1000),
        model: isTimeout ? "fallback (timeout)" : "offline",
        status: isTimeout ? "fallback (timeout)" : "offline",
      };
      setHudSnapshot((prev) => ({
        ...prev,
        bridgeStatus: "offline",
        messages: [...prev.messages, fallbackMsg],
      }));
    }
  },
};
