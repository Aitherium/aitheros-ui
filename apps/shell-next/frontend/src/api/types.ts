export type RuntimeKind = "blitz" | "webview" | "browser";

export interface RuntimeCapabilities {
  runtime: RuntimeKind;
  supportsVrm: boolean;
  supportsControl: boolean;
  isDesktop: boolean;
}

export type ShellViewId =
  | "decisions"
  | "rolodex"
  | "workspace"
  | "settings"
  | "hud";

export interface DecisionOption {
  key: string;
  label: string;
  recommended: boolean;
  consequence?: string;
}

export interface DecisionSessionMeta {
  live: boolean;
  status: string;
  name: string;
  ended?: boolean;
}

export interface DeckDecision {
  id: string;
  title: string;
  summary: string;
  kind?: string;
  urgency: string;
  createdAt: number;
  options: DecisionOption[];
  defaultKey: string;
  tab: string;
  cwd: string;
  agent: string;
  sessionId?: string;
  session?: DecisionSessionMeta;
  detail?: string;
  facts?: string[];
  subject?: string;
  host?: string;
  dedupeKey?: string;
  recipe?: string;
  branch?: string;
  blocking?: boolean;
  secretName?: string;
  credentialScope?: string;
  credentialFormat?: string;
  credentialDescription?: string;
}

/** Raw payload that may arrive with snake_case aliases from older/Rust producers. */
export type RawDeckDecision = Partial<DeckDecision> & {
  created_at?: number;
  default_key?: string;
  session_id?: string;
  dedupe_key?: string;
  secret_name?: string;
  credential_scope?: string;
  credential_format?: string;
  credential_description?: string;
};

export interface DeckState {
  decisions: DeckDecision[];
  openCount: number;
  totalCount?: number;
  endedCount?: number;
  needsYouIds?: string[];
  fyiIds?: string[];
  agent: string;
}

export interface AnswerDecisionPayload {
  id: string;
  optionKey: string;
  note?: string;
}

export interface CancelDecisionPayload {
  id: string;
}

export interface SubmitCredentialPayload {
  id: string;
  secretValue: string;
}

export interface DecisionActionResult {
  ok: boolean;
  id: string;
  detail?: string;
}

export type RolodexDeck = "Play" | "Create" | "Ops" | "Custom" | string;

export interface RolodexItem {
  id: string;
  title: string;
  subtitle: string;
  kind: "app" | "url";
  target: string;
  deck: RolodexDeck;
  favorite: boolean;
  openMode: "window" | "tab";
  desktopFile?: string;
  icon?: string;
  adminOnly?: boolean;
  order: number;
  [extra: string]: unknown;
}

export interface RolodexDocument {
  version: number;
  items: RolodexItem[];
  [extra: string]: unknown;
}

export type TenantId = "tnt_aitherium" | "tnt_garg" | "tnt_uprize" | string;

export interface WorkspaceProfile {
  schema_version: number;
  id: string;
  name: string;
  brand: string;
  brand_subtitle: string;
  slug: string;
  tenant_id: TenantId;
  portal_url: string;
  api_base_url: string;
  oidc_issuer: string;
  accent: string;
  theme: string;
  tier: string;
  updated_at: string;
  [extra: string]: unknown;
}

export type ThemePresetId =
  | "obsidian"
  | "aitherium-obsidian"
  | "uprizeos"
  | "gargbot"
  | "aither-gold"
  | "emerald-ops"
  | "crimson-ops"
  | "deep-violet"
  | "arctic-glass";

export type ColorMode = "dark" | "light";

export interface DarkGlassThemeConfig {
  preset: ThemePresetId | string;
  mode: ColorMode;
  accent: string;
  accent_alt: string;
  accent_primary: string;
  accent_secondary: string;
  bg_deep: string;
  bg_base: string;
  bg_surface: string;
  bg_elevated: string;
  border: string;
  updated_at: number;
}

export type AvatarMode = "orb2d" | "vrm-ondemand";

export interface ShellSettings {
  theme: DarkGlassThemeConfig;
  avatarMode: AvatarMode;
  blitzDiagnostics: boolean;
}

export interface ServiceHealthProbe {
  id: string;
  name: string;
  port: number;
  url: string;
  status: "ok" | "offline" | "degraded";
  latencyMs: number | null;
  detail?: string;
}

export interface SixPillarsTelemetry {
  p1_intent: string;
  p1_effort: number;
  p1_confidence: number;
  p2_context_used: number;
  p2_context_budget: number;
  p2_evicted: number;
  p3_mcts_rollouts: number;
  p3_mcts_pruned: number;
  p4_active_agents: number;
  p5_artifacts_created: number;
  p6_crystallized: number;
  p6_brier_score: number;
  updated_at: string;
}

export type HudMessageStatus =
  | "streaming"
  | "complete"
  | "offline"
  | "fallback (timeout)";

export interface HudMessage {
  id: string;
  role: "user" | "assistant" | "system";
  author: string;
  text: string;
  timestamp: number;
  model: string;
  status: HudMessageStatus;
}

export interface AwshSession {
  id: string;
  name: string;
  harness: string;
  status: "running" | "idle" | "ended";
  model: string;
  cwd: string;
  updatedAt: number;
}

export interface HudSnapshot {
  messages: HudMessage[];
  sessions: AwshSession[];
  telemetry: SixPillarsTelemetry;
  bridgeStatus: "online" | "offline";
}

export interface ChatChunkEvent {
  messageId: string;
  delta: string;
  done: boolean;
  model?: string;
  status?: HudMessageStatus;
}
