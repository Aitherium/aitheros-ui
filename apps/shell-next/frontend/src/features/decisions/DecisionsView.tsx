import { Badge, Button, Card } from "@pathscale/ui";
import type { JSX } from "@solidjs/web";
import { createMemo, createSignal, For, Show } from "solid-js";
import type { DeckDecision } from "~/api/types";
import {
  cardWhere,
  clampTitle,
  formatAge,
  isCredentialCard,
  otherChoices,
  primaryChoice,
  splitFlipper,
} from "~/lib/deckHelpers";
import { shellStore } from "~/stores/shell";

function DecisionCardRow(props: {
  card: DeckDecision;
  isNeedsYou: boolean;
  isFyi?: boolean;
}): JSX.Element {
  const [note, setNote] = createSignal("");
  const [secretInput, setSecretInput] = createSignal("");
  const [busy, setBusy] = createSignal(false);

  const primary = createMemo(() => primaryChoice(props.card));
  const others = createMemo(() => otherChoices(props.card));
  const isCred = createMemo(() => isCredentialCard(props.card));

  const runAnswer = async (optionKey: string) => {
    setBusy(true);
    try {
      await shellStore.answerDecision(
        props.card.id,
        optionKey,
        note().trim() || undefined,
      );
      setNote("");
    } finally {
      setBusy(false);
    }
  };

  const runCredential = async (ev: Event) => {
    ev.preventDefault();
    const val = secretInput();
    if (!val.trim()) return;
    setBusy(true);
    try {
      await shellStore.submitCredential(props.card.id, val);
    } finally {
      // Immediately scrub local secret state.
      setSecretInput("");
      setBusy(false);
    }
  };

  const runCancel = async () => {
    setBusy(true);
    try {
      await shellStore.cancelDecision(props.card.id);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      id={`decision-card-${props.card.id}`}
      data-testid={`decision-card-${props.card.id}`}
      class={`obs-surface p-3.5 transition-colors ${
        props.isNeedsYou
          ? "border-[var(--accent-primary)]"
          : "border-[var(--border-subtle)]"
      }`}
    >
      <div class="flex flex-wrap items-start justify-between gap-2">
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-1.5">
            <Show when={props.isNeedsYou}>
              <Badge size="sm" flavor="primary" data-testid="needs-you-badge">
                Needs You
              </Badge>
            </Show>
            <Show when={isCred()}>
              <Badge size="sm" flavor="warning">
                Credential
              </Badge>
            </Show>
            <Show when={props.isFyi}>
              <Badge size="sm" variant="outline">
                FYI
              </Badge>
            </Show>
            <span class="obs-mono text-[11px] text-[var(--text-muted)]">
              {cardWhere(props.card)} · {formatAge(props.card.createdAt)}
            </span>
          </div>

          <h3 class="mt-1.5 text-sm font-semibold text-[var(--text-primary)]">
            {clampTitle(props.card.title)}
          </h3>
          <p class="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
            {props.card.summary}
          </p>
        </div>

        <Button
          id={`decision-cancel-${props.card.id}`}
          data-testid={`decision-cancel-${props.card.id}`}
          type="button"
          size="sm"
          variant="ghost"
          disabled={busy()}
          aria-label={`Dismiss ${props.card.title}`}
          onClick={() => void runCancel()}
          class="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)]"
        >
          Dismiss
        </Button>
      </div>

      <Show when={props.card.facts && props.card.facts.length > 0}>
        <ul class="mt-2 flex flex-wrap gap-1.5">
          <For each={props.card.facts}>
            {(fact) => (
              <li class="obs-mono rounded border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)]">
                {fact}
              </li>
            )}
          </For>
        </ul>
      </Show>

      <Show when={isCred()}>
        <form onSubmit={(e) => void runCredential(e)} class="mt-3 space-y-2">
          <div class="obs-mono text-[11px] text-[var(--text-muted)]">
            Target key: <span class="text-[var(--accent-primary)]">{props.card.secretName}</span>
            <Show when={props.card.credentialScope}>
              {" "}· scope {props.card.credentialScope}
            </Show>
          </div>
          <Show when={props.card.credentialDescription}>
            <p class="text-[11px] text-[var(--text-muted)]">
              {props.card.credentialDescription}
            </p>
          </Show>
          <div class="flex items-center gap-2">
            <input
              id={`cred-input-${props.card.id}`}
              data-testid="credential-secret-input"
              type="password"
              autocomplete="off"
              spellcheck={false}
              value={secretInput()}
              onInput={(e) => setSecretInput(e.currentTarget.value)}
              placeholder={props.card.credentialFormat || "Enter secret value…"}
              aria-label={`Secret value for ${props.card.secretName}`}
              class="obs-mono flex-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] focus:border-[var(--accent-primary)] focus:outline-none"
            />
            <Button
              id={`cred-submit-${props.card.id}`}
              data-testid="credential-submit-btn"
              type="submit"
              size="sm"
              variant="solid"
              flavor="primary"
              disabled={busy() || secretInput().trim().length === 0}
              class="rounded-md bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-semibold text-[#07080b]"
            >
              Save to Lockbox
            </Button>
          </div>
        </form>
      </Show>

      <Show when={!isCred()}>
        <div class="mt-3 space-y-2">
          <Show when={primary()?.consequence}>
            <p class="text-[11px] text-[var(--text-muted)]">
              Recommended: {primary()?.consequence}
            </p>
          </Show>
          <div class="flex flex-wrap items-center gap-2">
            <Show when={primary()}>
              {(p) => (
                <Button
                  id={`decision-primary-${props.card.id}`}
                  data-testid={`decision-primary-${props.card.id}`}
                  type="button"
                  size="sm"
                  variant="solid"
                  flavor="primary"
                  disabled={busy()}
                  onClick={() => void runAnswer(p().key)}
                  class="rounded-md bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-semibold text-[#07080b]"
                >
                  {p().label}
                </Button>
              )}
            </Show>
            <For each={others()}>
              {(opt) => (
                <Button
                  id={`decision-opt-${props.card.id}-${opt.key}`}
                  data-testid={`decision-opt-${props.card.id}-${opt.key}`}
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busy()}
                  onClick={() => void runAnswer(opt.key)}
                  class="rounded-md border border-[var(--border-default)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
                >
                  {opt.label}
                </Button>
              )}
            </For>
          </div>
          <input
            id={`decision-note-${props.card.id}`}
            type="text"
            value={note()}
            onInput={(e) => setNote(e.currentTarget.value)}
            placeholder="Optional note for the agent…"
            aria-label={`Optional note for ${props.card.title}`}
            class="w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-deep)] px-2.5 py-1 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
          />
        </div>
      </Show>
    </Card>
  );
}

export function DecisionsView(): JSX.Element {
  const [fyiOpen, setFyiOpen] = createSignal(false);
  const deck = shellStore.deckState;
  const split = createMemo(() => splitFlipper(deck()));
  const needsYouSet = createMemo(() => new Set(deck().needsYouIds ?? []));

  return (
    <section
      id="view-decisions"
      data-testid="view-decisions"
      aria-label="Decision Cards Queue"
      class="flex flex-col gap-4"
    >
      <div class="flex items-center justify-between">
        <div>
          <h1 class="text-base font-semibold tracking-tight text-[var(--text-primary)]">
            Decision Cards
          </h1>
          <p class="text-xs text-[var(--text-muted)]">
            Needs-you and credential cards pinned first; FYI cards collapsed below.
          </p>
        </div>
        <Button
          id="decisions-refresh-btn"
          type="button"
          size="sm"
          variant="outline"
          onClick={() => void shellStore.refreshDeck()}
          class="rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1 text-xs"
        >
          Refresh
        </Button>
      </div>

      <Show
        when={split().flipper.length > 0}
        fallback={
          <div
            data-testid="decisions-empty"
            class="obs-surface p-6 text-center text-xs text-[var(--text-muted)]"
          >
            No pending decisions waiting on you.
          </div>
        }
      >
        <div data-testid="decisions-flipper-list" class="flex flex-col gap-3">
          <For each={split().flipper}>
            {(card) => (
              <DecisionCardRow
                card={card}
                isNeedsYou={needsYouSet().has(card.id)}
              />
            )}
          </For>
        </div>
      </Show>

      <Show when={split().fyi.length > 0}>
        <div class="border-t border-[var(--border-subtle)] pt-3">
          <Button
            id="toggle-fyi-section"
            data-testid="toggle-fyi-section"
            type="button"
            size="sm"
            variant="ghost"
            aria-expanded={fyiOpen() ? "true" : "false"}
            onClick={() => setFyiOpen((prev) => !prev)}
            class="text-xs font-medium text-[var(--text-secondary)]"
          >
            {fyiOpen() ? "Hide" : "Show"} FYI cards ({split().fyi.length})
          </Button>
          <Show when={fyiOpen()}>
            <div data-testid="decisions-fyi-list" class="mt-2 flex flex-col gap-2">
              <For each={split().fyi}>
                {(card) => (
                  <DecisionCardRow card={card} isNeedsYou={false} isFyi />
                )}
              </For>
            </div>
          </Show>
        </div>
      </Show>
    </section>
  );
}
