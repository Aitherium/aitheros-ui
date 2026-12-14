import type {
  DeckDecision,
  DeckState,
  RawDeckDecision,
} from "~/api/types";

const START_WITH_PREFIX = /^\s*start with\s*[:\-—]\s*/i;

function squash(text: string): string {
  return String(text || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

/** Normalize camelCase + snake_case DeckDecision payloads from Rust/gateway/fixtures. */
export function normalizeDecision(raw: RawDeckDecision): DeckDecision {
  return {
    id: String(raw.id ?? "d-unknown"),
    title: String(raw.title ?? "Untitled Decision"),
    summary: String(raw.summary ?? ""),
    kind: raw.kind ?? "decision",
    urgency: String(raw.urgency ?? "normal"),
    createdAt: Number(raw.createdAt ?? raw.created_at ?? Math.floor(Date.now() / 1000)),
    options: Array.isArray(raw.options) ? raw.options : [],
    defaultKey: String(raw.defaultKey ?? raw.default_key ?? ""),
    tab: String(raw.tab ?? ""),
    cwd: String(raw.cwd ?? ""),
    agent: String(raw.agent ?? "aither"),
    sessionId: raw.sessionId ?? raw.session_id,
    session: raw.session,
    detail: raw.detail,
    facts: Array.isArray(raw.facts) ? raw.facts : undefined,
    subject: raw.subject,
    host: raw.host,
    dedupeKey: raw.dedupeKey ?? raw.dedupe_key,
    recipe: raw.recipe,
    branch: raw.branch,
    blocking: raw.blocking,
    secretName: raw.secretName ?? raw.secret_name,
    credentialScope: raw.credentialScope ?? raw.credential_scope,
    credentialFormat: raw.credentialFormat ?? raw.credential_format,
    credentialDescription: raw.credentialDescription ?? raw.credential_description,
  };
}

export function cardWhere(card: DeckDecision): string {
  return card.tab || card.cwd || card.agent;
}

export function formatAge(createdAtSec: number, nowMs: number = Date.now()): string {
  const seconds = Math.max(0, Math.floor(nowMs / 1000) - createdAtSec);
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

export function cleanOptionLabel(label: string, title = ""): string {
  const raw = String(label ?? "").replace(/\s+/g, " ").trim();
  if (!raw) return raw;
  const stripped = raw.replace(START_WITH_PREFIX, "");
  if (stripped === raw) return raw;
  const body = stripped.trim();
  if (!body) return "Go ahead";
  const a = squash(body);
  const b = squash(title);
  const repeatsTitle =
    Boolean(b) &&
    (a === b ||
      (a.length >= 20 && b.startsWith(a.slice(0, 40))) ||
      (b.length >= 20 && a.startsWith(b.slice(0, 40))));
  return repeatsTitle ? "Go ahead" : body;
}

export function clampTitle(text: string, max = 160): string {
  const t = String(text ?? "").replace(/\s+/g, " ").trim();
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

export function primaryChoice(
  card: DeckDecision,
): { key: string; label: string; consequence?: string } | null {
  const first = card.options[0];
  if (!first) return null;
  const byKey = (key: string) => card.options.find((o) => o.key === key);
  const pick =
    byKey(card.defaultKey) ?? card.options.find((o) => o.recommended) ?? first;
  return {
    key: pick.key,
    label: clampTitle(cleanOptionLabel(pick.label, card.title), 110),
    consequence: pick.consequence,
  };
}

export function otherChoices(
  card: DeckDecision,
): Array<{ key: string; label: string; consequence?: string }> {
  const primary = primaryChoice(card);
  if (!primary) return [];
  const rest = card.options.filter((o) => o.key !== primary.key);
  const ordered = [
    ...rest.filter((o) => !o.recommended),
    ...rest.filter((o) => o.recommended),
  ];
  const seen = new Set([primary.label.trim().toLowerCase()]);
  return ordered.map((o) => {
    const clean = clampTitle(cleanOptionLabel(o.label, card.title), 110);
    const plain = clean.trim().toLowerCase();
    const label = seen.has(plain) ? `${clean} (${o.key})` : clean;
    seen.add(plain);
    return { key: o.key, label, consequence: o.consequence };
  });
}

export function splitFlipper(
  state: Pick<DeckState, "decisions" | "needsYouIds" | "fyiIds">,
): {
  flipper: DeckDecision[];
  fyi: DeckDecision[];
} {
  const fyiSet = new Set(state.fyiIds ?? []);
  const pinned = state.needsYouIds ?? [];
  const byId = new Map(state.decisions.map((c) => [c.id, c]));
  const head = pinned
    .map((id) => byId.get(id))
    .filter((c): c is DeckDecision => Boolean(c));
  const headIds = new Set(head.map((c) => c.id));
  const rest = state.decisions.filter(
    (c) => !headIds.has(c.id) && !fyiSet.has(c.id),
  );
  return {
    flipper: [...head, ...rest],
    fyi: state.decisions.filter(
      (c) => fyiSet.has(c.id) && !headIds.has(c.id),
    ),
  };
}

const KNOWN_PORTS: Record<string, string> = {
  "8182": "the MCP gateway",
  "8362": "the adk daemon",
  "47931": "the desk bridge",
  "8205": "the relay",
  "8768": "awvoice",
  "10001": "the awsh chat bridge",
};

export function transportNote(note: string): string {
  const text = String(note || "").replace(/^ERROR:\s*/i, "").trim();
  const address = text.match(/ECONNREFUSED\s+(\S+)/i);
  const port = address
    ? address[1].slice(address[1].lastIndexOf(":") + 1).replace(/\D/g, "")
    : "";
  if (port) {
    return `${KNOWN_PORTS[port] ?? `port ${port}`} is not answering (:${port})`;
  }
  if (/ETIMEDOUT|timed? ?out|aborted/i.test(text)) {
    return `no answer in time — ${text}`;
  }
  if (/\b401\b|unauthor/i.test(text)) {
    return "not signed in (401) — re-mint the session bearer";
  }
  return text;
}

export function isCredentialCard(card: DeckDecision): boolean {
  return Boolean(card.secretName && card.secretName.trim().length > 0);
}
