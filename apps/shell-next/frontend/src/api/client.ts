import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import type {
  AnswerDecisionPayload,
  CancelDecisionPayload,
  ChatChunkEvent,
  DarkGlassThemeConfig,
  DecisionActionResult,
  DeckState,
  HudMessage,
  HudSnapshot,
  RawDeckDecision,
  RolodexDocument,
  RolodexItem,
  RuntimeCapabilities,
  ServiceHealthProbe,
  ShellSettings,
  SubmitCredentialPayload,
  WorkspaceProfile,
} from "~/api/types";
import { normalizeDecision } from "~/lib/deckHelpers";
import { buildThemeConfig } from "~/stores/theme";

const MOCK_STORAGE_KEY = "aitheros-shell-mock-v1";

export const DEFAULT_WORKSPACES: WorkspaceProfile[] = [
  {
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
    updated_at: "2026-12-14T00:00:00Z",
  },
  {
    schema_version: 1,
    id: "garg",
    name: "GargBot",
    brand: "GargBot",
    brand_subtitle: "Garg Consulting",
    slug: "garg",
    tenant_id: "tnt_garg",
    portal_url: "https://garg.aitherium.com",
    api_base_url: "https://garg-api.aitherium.com",
    oidc_issuer: "https://auth.aitherium.com",
    accent: "#f4b740",
    theme: "gargbot",
    tier: "tenant",
    updated_at: "2026-12-14T00:00:00Z",
  },
  {
    schema_version: 1,
    id: "uprize",
    name: "UprizeOS",
    brand: "UprizeOS",
    brand_subtitle: "Human-First Sovereign OS",
    slug: "uprize",
    tenant_id: "tnt_uprize",
    portal_url: "https://app.aitherium.com/uprize",
    api_base_url: "https://api.aitherium.com",
    oidc_issuer: "https://auth.aitherium.com",
    accent: "#10b981",
    theme: "uprizeos",
    tier: "upstream",
    updated_at: "2026-12-14T00:00:00Z",
  },
];

export const DEFAULT_ROLODEX_ITEMS: RolodexItem[] = [
  {
    id: "decisions",
    title: "Decisions",
    subtitle: "Native Decision Cards Queue & Local Triage (:9446/decisions)",
    kind: "app",
    target: "decisions",
    deck: "Ops",
    favorite: true,
    openMode: "window",
    order: 0,
  },
  {
    id: "swarm-board",
    title: "Swarm Board",
    subtitle: "Multi-agent Swarms & Local awsh Sessions (:9446/swarm)",
    kind: "app",
    target: "swarm",
    deck: "Ops",
    favorite: true,
    openMode: "window",
    order: 1,
  },
  {
    id: "fusion-center",
    title: "Fusion Center",
    subtitle: "MicroScheduler, Model Tiers & Sovereign Routing (:8150)",
    kind: "app",
    target: "fusion-center",
    deck: "Ops",
    favorite: true,
    openMode: "window",
    adminOnly: true,
    order: 2,
  },
  {
    id: "aitherone",
    title: "AitherOne Office",
    subtitle: "Local-first Docs, Sheets, Slides & Notebooks (:8224)",
    kind: "app",
    target: "aitherone",
    deck: "Create",
    favorite: true,
    openMode: "window",
    order: 3,
  },
  {
    id: "iris-media",
    title: "Iris & Eusyra Studio",
    subtitle: "Image, Video, Characters & Audio (:9446/studio)",
    kind: "app",
    target: "media-studio",
    deck: "Create",
    favorite: true,
    openMode: "window",
    order: 4,
  },
  {
    id: "darkmatters",
    title: "Dark Matters",
    subtitle: "The Lattice Realm — 3D World & RPG",
    kind: "app",
    target: "darkmatters",
    deck: "Play",
    favorite: false,
    openMode: "window",
    adminOnly: true,
    order: 5,
  },
  {
    id: "openaw",
    title: "openAW.org",
    subtitle: "Open agentic collaboration & workspaces",
    kind: "url",
    target: "https://www.openaw.org/",
    deck: "Ops",
    favorite: true,
    openMode: "window",
    order: 6,
  },
];

function createInitialMockState() {
  const nowSec = Math.floor(Date.now() / 1000);
  const decisions: RawDeckDecision[] = [
    {
      id: "d-credential-gh",
      title: "Provide GitHub release token for open-core check",
      summary: "AitherSec needs a scoped read-only token stored in Lockbox.",
      kind: "credential",
      urgency: "high",
      createdAt: nowSec - 180,
      options: [],
      defaultKey: "",
      tab: "Security",
      cwd: "/var/mnt/c/AitherOS-Fresh",
      agent: "ignis",
      blocking: true,
      secretName: "GH_READONLY_TOKEN",
      credentialScope: "aitheros/lockbox",
      credentialFormat: "ghp_... or github_pat_...",
      credentialDescription: "Value is written straight to Lockbox and never echoed.",
    },
    {
      id: "d-sovereign-route",
      title: "Keep Fusion policy pinned to sovereign ($0 local)",
      summary: "Route engineering verification across RTX 5090 + DGX Spark.",
      kind: "decision",
      urgency: "normal",
      createdAt: nowSec - 420,
      options: [
        {
          key: "pin-sovereign",
          label: "Pin sovereign ($0 local)",
          recommended: true,
          consequence: "Keeps cloud egress disabled and uses local AitherZeal-35B + Qwen4.",
        },
        {
          key: "defer",
          label: "Defer until next wake",
          recommended: false,
          consequence: "Leaves current router policy unchanged.",
        },
      ],
      defaultKey: "pin-sovereign",
      tab: "Router",
      cwd: "/var/mnt/c/AitherOS-Fresh",
      agent: "atlas",
      facts: ["RTX 5090 :8126 online", "DGX Spark 100.64.0.1:8124 online"],
    },
    {
      id: "d-fyi-backup",
      title: "Nightly AitherStrata snapshot completed",
      summary: "Verified 482 chunks deduplicated with SHA-256 parity.",
      kind: "fyi",
      urgency: "low",
      createdAt: nowSec - 3600,
      options: [
        {
          key: "ack",
          label: "Acknowledge",
          recommended: true,
          consequence: "Dismisses this status card.",
        },
      ],
      defaultKey: "ack",
      tab: "Strata",
      cwd: "/var/mnt/d/aitheros-ui",
      agent: "terra",
    },
  ];

  const settings: ShellSettings = {
    theme: buildThemeConfig("aitherium-obsidian", "dark"),
    avatarMode: "orb2d",
    blitzDiagnostics: false,
  };

  const hud: HudSnapshot = {
    bridgeStatus: "offline",
    messages: [
      {
        id: "msg-boot-1",
        role: "system",
        author: "AitherOS Shell",
        text: "Connected to local companion surface. Six Pillars cognitive telemetry active.",
        timestamp: nowSec - 60,
        model: "aitherzeal-35b",
        status: "complete",
      },
    ],
    sessions: [
      {
        id: "sess-awsh-1",
        name: "aither-prime",
        harness: "awdk",
        status: "running",
        model: "aitherzeal-35b",
        cwd: "/var/mnt/c/AitherOS-Fresh",
        updatedAt: nowSec - 15,
      },
      {
        id: "sess-demi-2",
        name: "demiurge-forge",
        harness: "codex",
        status: "idle",
        model: "qwen4-35b-q4-dgx",
        cwd: "/var/mnt/d/aitheros-ui",
        updatedAt: nowSec - 210,
      },
    ],
    telemetry: {
      p1_intent: "Unify 2D companion surfaces under Obsidian tokens",
      p1_effort: 7,
      p1_confidence: 0.91,
      p2_context_used: 18420,
      p2_context_budget: 65536,
      p2_evicted: 2,
      p3_mcts_rollouts: 16,
      p3_mcts_pruned: 5,
      p4_active_agents: 2,
      p5_artifacts_created: 4,
      p6_crystallized: 12,
      p6_brier_score: 0.08,
      updated_at: new Date().toISOString(),
    },
  };

  return {
    decisions: decisions.map(normalizeDecision),
    needsYouIds: ["d-credential-gh"],
    fyiIds: ["d-fyi-backup"],
    rolodex: {
      version: 19,
      items: DEFAULT_ROLODEX_ITEMS,
    } satisfies RolodexDocument,
    workspace: DEFAULT_WORKSPACES[0],
    workspaces: DEFAULT_WORKSPACES,
    settings,
    hud,
  };
}

type MockStore = ReturnType<typeof createInitialMockState>;

function readMockStore(): MockStore {
  if (typeof window === "undefined") return createInitialMockState();
  try {
    const raw = window.localStorage.getItem(MOCK_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as MockStore;
      if (parsed && Array.isArray(parsed.decisions) && parsed.rolodex) {
        return parsed;
      }
    }
  } catch {
    /* ignore */
  }
  return createInitialMockState();
}

function writeMockStore(store: MockStore): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(MOCK_STORAGE_KEY, JSON.stringify(store));
  } catch {
    /* ignore */
  }
}

export interface IzumoBridge {
  invoke: <T = unknown>(
    cmd: string,
    args?: Record<string, unknown>,
  ) => Promise<T>;
  listen?: <T = unknown>(
    event: string,
    callback: (ev: { event?: string; id?: number; payload?: T } | T) => void,
  ) => Promise<() => void> | (() => void);
}

function hasNativeTauriInternals(): boolean {
  if (typeof window === "undefined") return false;
  const w = window as unknown as Record<string, unknown>;
  return Boolean(w.__TAURI_INTERNALS__);
}

function getIzumoBridge(): IzumoBridge | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { __IZUMO__?: Partial<IzumoBridge> };
  if (w.__IZUMO__ && typeof w.__IZUMO__.invoke === "function") {
    return w.__IZUMO__ as IzumoBridge;
  }
  return null;
}

export function hasTauriRuntime(): boolean {
  return hasNativeTauriInternals() || getIzumoBridge() !== null;
}

export const hasNativeDesktopRuntime = hasTauriRuntime;

async function tauriInvoke<T>(
  cmd: string,
  args?: Record<string, unknown>,
): Promise<T> {
  if (hasNativeTauriInternals()) {
    return invoke<T>(cmd, args);
  }
  const izumo = getIzumoBridge();
  if (izumo) {
    return izumo.invoke<T>(cmd, args ?? {});
  }
  throw new Error(
    `No desktop IPC bridge (__TAURI_INTERNALS__ or __IZUMO__) for command ${cmd}`,
  );
}

export async function listenShellEvent<T>(
  event: string,
  handler: (payload: T) => void,
): Promise<() => void> {
  if (hasNativeTauriInternals()) {
    try {
      return await listen<T>(event, (ev) => handler(ev.payload));
    } catch {
      return () => {};
    }
  }
  const izumo = getIzumoBridge();
  if (izumo && typeof izumo.listen === "function") {
    try {
      const unlisten = await izumo.listen<T>(event, (ev) => {
        if (
          ev !== null &&
          typeof ev === "object" &&
          "payload" in (ev as Record<string, unknown>)
        ) {
          handler((ev as { payload: T }).payload);
        } else {
          handler(ev as T);
        }
      });
      return typeof unlisten === "function" ? unlisten : () => {};
    } catch {
      return () => {};
    }
  }
  return () => {};
}

export const shellApi = {
  async getRuntimeCapabilities(): Promise<RuntimeCapabilities> {
    if (hasTauriRuntime()) {
      return tauriInvoke<RuntimeCapabilities>("get_runtime_capabilities");
    }
    return {
      runtime: "browser",
      supportsVrm: false,
      supportsControl: true,
      isDesktop: false,
    };
  },

  async getDeckState(): Promise<DeckState> {
    if (hasTauriRuntime()) {
      const raw = await tauriInvoke<
        Omit<DeckState, "decisions"> & { decisions: RawDeckDecision[] }
      >("get_deck_state");
      return {
        ...raw,
        decisions: (raw.decisions ?? []).map(normalizeDecision),
      };
    }
    const mock = readMockStore();
    const openCount = mock.decisions.filter(
      (d) => !(mock.fyiIds ?? []).includes(d.id),
    ).length;
    return {
      decisions: mock.decisions.map(normalizeDecision),
      openCount,
      totalCount: mock.decisions.length,
      endedCount: 0,
      needsYouIds: mock.needsYouIds,
      fyiIds: mock.fyiIds,
      agent: "aither",
    };
  },

  async answerDecision(
    payload: AnswerDecisionPayload,
  ): Promise<DecisionActionResult> {
    if (hasTauriRuntime()) {
      return tauriInvoke<DecisionActionResult>("answer_decision", {
        id: payload.id,
        optionKey: payload.optionKey,
        note: payload.note ?? null,
      });
    }
    const mock = readMockStore();
    mock.decisions = mock.decisions.filter((d) => d.id !== payload.id);
    mock.needsYouIds = mock.needsYouIds.filter((id) => id !== payload.id);
    mock.fyiIds = mock.fyiIds.filter((id) => id !== payload.id);
    writeMockStore(mock);
    return { ok: true, id: payload.id, detail: `Answered ${payload.optionKey}` };
  },

  async cancelDecision(
    payload: CancelDecisionPayload,
  ): Promise<DecisionActionResult> {
    if (hasTauriRuntime()) {
      return tauriInvoke<DecisionActionResult>("cancel_decision", {
        id: payload.id,
      });
    }
    const mock = readMockStore();
    mock.decisions = mock.decisions.filter((d) => d.id !== payload.id);
    mock.needsYouIds = mock.needsYouIds.filter((id) => id !== payload.id);
    mock.fyiIds = mock.fyiIds.filter((id) => id !== payload.id);
    writeMockStore(mock);
    return { ok: true, id: payload.id, detail: "Dismissed" };
  },

  async submitCredential(
    payload: SubmitCredentialPayload,
  ): Promise<DecisionActionResult> {
    if (hasTauriRuntime()) {
      return tauriInvoke<DecisionActionResult>("submit_credential", {
        id: payload.id,
        secretValue: payload.secretValue,
      });
    }
    // Never log or store secretValue in mock persistence.
    const mock = readMockStore();
    mock.decisions = mock.decisions.filter((d) => d.id !== payload.id);
    mock.needsYouIds = mock.needsYouIds.filter((id) => id !== payload.id);
    writeMockStore(mock);
    return { ok: true, id: payload.id, detail: "Stored in Lockbox" };
  },

  async getRolodex(): Promise<RolodexDocument> {
    if (hasTauriRuntime()) {
      return tauriInvoke<RolodexDocument>("get_rolodex");
    }
    return readMockStore().rolodex;
  },

  async saveRolodex(doc: RolodexDocument): Promise<RolodexDocument> {
    const normalized: RolodexDocument = {
      ...doc,
      version: Math.max(19, Number(doc.version || 19)),
      items: doc.items.map((item, idx) => ({ ...item, order: idx })),
    };
    if (hasTauriRuntime()) {
      return tauriInvoke<RolodexDocument>("save_rolodex", { doc: normalized });
    }
    const mock = readMockStore();
    mock.rolodex = normalized;
    writeMockStore(mock);
    return normalized;
  },

  async launchRolodexItem(
    id: string,
  ): Promise<{ ok: boolean; id: string; detail?: string }> {
    if (hasTauriRuntime()) {
      return tauriInvoke<{ ok: boolean; id: string; detail?: string }>(
        "launch_rolodex_item",
        { id },
      );
    }
    return { ok: true, id, detail: `Browser mock launch queued for ${id}` };
  },

  async getWorkspace(): Promise<WorkspaceProfile> {
    if (hasTauriRuntime()) {
      return tauriInvoke<WorkspaceProfile>("get_workspace");
    }
    return readMockStore().workspace;
  },

  async listWorkspaces(): Promise<WorkspaceProfile[]> {
    if (hasTauriRuntime()) {
      return tauriInvoke<WorkspaceProfile[]>("list_workspaces");
    }
    return readMockStore().workspaces;
  },

  async switchWorkspace(
    workspace: WorkspaceProfile,
  ): Promise<WorkspaceProfile> {
    const updated: WorkspaceProfile = {
      ...workspace,
      schema_version: 1,
      updated_at: new Date().toISOString(),
    };
    if (hasTauriRuntime()) {
      return tauriInvoke<WorkspaceProfile>("switch_workspace", {
        workspace: updated,
      });
    }
    const mock = readMockStore();
    mock.workspace = updated;
    if (!mock.workspaces.some((w) => w.id === updated.id)) {
      mock.workspaces = [...mock.workspaces, updated];
    }
    writeMockStore(mock);
    return updated;
  },

  async getSettings(): Promise<ShellSettings> {
    if (hasTauriRuntime()) {
      return tauriInvoke<ShellSettings>("get_settings");
    }
    return readMockStore().settings;
  },

  async saveSettings(settings: ShellSettings): Promise<ShellSettings> {
    const updated: ShellSettings = {
      ...settings,
      theme: {
        ...settings.theme,
        updated_at: Math.floor(Date.now() / 1000),
      },
    };
    if (hasTauriRuntime()) {
      return tauriInvoke<ShellSettings>("save_settings", { settings: updated });
    }
    const mock = readMockStore();
    mock.settings = updated;
    writeMockStore(mock);
    return updated;
  },

  async getServiceHealth(): Promise<ServiceHealthProbe[]> {
    if (hasTauriRuntime()) {
      return tauriInvoke<ServiceHealthProbe[]>("get_service_health");
    }
    return [
      {
        id: "mcp-gateway",
        name: "MCP Gateway",
        port: 8182,
        url: "http://127.0.0.1:8182/health",
        status: "offline",
        latencyMs: null,
        detail: "the MCP gateway is not answering (:8182)",
      },
      {
        id: "adk-daemon",
        name: "ADK Daemon",
        port: 8362,
        url: "http://127.0.0.1:8362/health",
        status: "offline",
        latencyMs: null,
        detail: "the adk daemon is not answering (:8362)",
      },
      {
        id: "desk-bridge",
        name: "Desk Bridge",
        port: 47931,
        url: "http://127.0.0.1:47931/health",
        status: "offline",
        latencyMs: null,
        detail: "the desk bridge is not answering (:47931)",
      },
      {
        id: "awvoice",
        name: "AitherVoice",
        port: 8768,
        url: "http://127.0.0.1:8768/health",
        status: "offline",
        latencyMs: null,
        detail: "awvoice is not answering (:8768)",
      },
    ];
  },

  async getHudSnapshot(): Promise<HudSnapshot> {
    if (hasTauriRuntime()) {
      return tauriInvoke<HudSnapshot>("get_hud_snapshot");
    }
    return readMockStore().hud;
  },

  async sendHudMessage(
    text: string,
    sessionId?: string,
  ): Promise<HudMessage> {
    if (hasTauriRuntime()) {
      return tauriInvoke<HudMessage>("send_hud_message", {
        text,
        sessionId: sessionId ?? null,
      });
    }
    const nowSec = Math.floor(Date.now() / 1000);
    // Honest telemetry: never fabricate a real model reply when :10001/chat bridge is offline.
    const reply: HudMessage = {
      id: `msg-${Date.now()}`,
      role: "assistant",
      author: "Aither Bridge",
      text: "the awsh chat bridge is not answering (:10001) — start `adk daemon` or run inside desktop shell to stream live turns.",
      timestamp: nowSec,
      model: "offline",
      status: "offline",
    };
    const mock = readMockStore();
    mock.hud.messages = [
      ...mock.hud.messages,
      {
        id: `msg-user-${Date.now()}`,
        role: "user",
        author: "Owner",
        text,
        timestamp: nowSec,
        model: "user",
        status: "complete",
      },
      reply,
    ];
    writeMockStore(mock);
    return reply;
  },

  async setBlitzDiagnostics(enabled: boolean): Promise<{ enabled: boolean }> {
    if (hasTauriRuntime()) {
      return tauriInvoke<{ enabled: boolean }>("set_blitz_diagnostics", {
        enabled,
      });
    }
    const mock = readMockStore();
    mock.settings.blitzDiagnostics = enabled;
    writeMockStore(mock);
    return { enabled };
  },
};

export type { ChatChunkEvent, DarkGlassThemeConfig };
