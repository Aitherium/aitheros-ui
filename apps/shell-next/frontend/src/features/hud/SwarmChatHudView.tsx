import { Badge, Button, Card } from "@pathscale/ui";
import type { JSX } from "@solidjs/web";
import { createEffect, createSignal, For, Show } from "solid-js";
import { VrmAvatarPanel } from "~/components/VrmAvatarPanel";
import { formatAge } from "~/lib/deckHelpers";
import { shellStore } from "~/stores/shell";

export function SwarmChatHudView(): JSX.Element {
  const [draft, setDraft] = createSignal("");
  const [selectedSessionId, setSelectedSessionId] = createSignal<string | undefined>(
    undefined,
  );
  const [drawerOpen, setDrawerOpen] = createSignal(true);
  const [sending, setSending] = createSignal(false);

  let feedRef: HTMLDivElement | undefined;
  const hud = shellStore.hudSnapshot;

  createEffect(
    () => {
      const msgs = hud().messages;
      return `${msgs.length}:${msgs[msgs.length - 1]?.text.length ?? 0}`;
    },
    () => {
      if (feedRef) {
        feedRef.scrollTop = feedRef.scrollHeight;
      }
    },
  );

  const handleSend = async (ev: Event) => {
    ev.preventDefault();
    const text = draft().trim();
    if (!text || sending()) return;
    setSending(true);
    setDraft("");
    try {
      await shellStore.sendHudMessage(text, selectedSessionId());
    } finally {
      setSending(false);
    }
  };

  const contextPct = () => {
    const t = hud().telemetry;
    if (!t.p2_context_budget) return 0;
    return Math.min(100, Math.round((t.p2_context_used / t.p2_context_budget) * 100));
  };

  return (
    <section
      id="view-hud"
      data-testid="view-hud"
      aria-label="Swarm and Chat HUD"
      class="flex h-full min-h-0 flex-col gap-3"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <h1 class="text-base font-semibold tracking-tight text-[var(--text-primary)]">
            Swarm / Chat HUD
          </h1>
          <Badge
            size="sm"
            flavor={hud().bridgeStatus === "online" ? "success" : "warning"}
            data-testid="hud-bridge-status"
          >
            bridge: {hud().bridgeStatus}
          </Badge>
        </div>

        <Button
          id="toggle-six-pillars"
          data-testid="toggle-six-pillars"
          type="button"
          size="sm"
          variant="outline"
          aria-expanded={drawerOpen() ? "true" : "false"}
          onClick={() => setDrawerOpen((v) => !v)}
          class="rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1 text-xs"
        >
          {drawerOpen() ? "Hide Six Pillars" : "Show Six Pillars"}
        </Button>
      </div>

      <div class="grid min-h-0 flex-1 grid-cols-1 gap-3 lg:grid-cols-3">
        {/* Left/Center: Chronological Chat Feed & Composer */}
        <div class="flex min-h-[320px] flex-col gap-2 lg:col-span-2">
          <div
            ref={feedRef}
            id="hud-message-feed"
            data-testid="hud-message-feed"
            role="log"
            aria-label="Conversation transcript"
            class="obs-surface flex-1 space-y-2 overflow-y-auto p-3"
          >
            <For each={hud().messages}>
              {(msg) => (
                <div
                  data-testid={`hud-msg-${msg.id}`}
                  class={`rounded-md border px-3 py-2 text-xs ${
                    msg.role === "user"
                      ? "ml-6 border-[var(--border-default)] bg-[var(--bg-elevated)]"
                      : "mr-6 border-[var(--border-subtle)] bg-[var(--bg-base)]"
                  }`}
                >
                  <div class="mb-1 flex flex-wrap items-center justify-between gap-2 text-[10px] text-[var(--text-muted)]">
                    <span class="font-semibold text-[var(--text-secondary)]">
                      {msg.author}
                    </span>
                    <div class="flex items-center gap-1.5 obs-mono">
                      <span>{msg.model}</span>
                      <Show when={msg.status !== "complete"}>
                        <span
                          data-testid="hud-msg-status"
                          class={`rounded px-1.5 py-0.5 ${
                            msg.status === "streaming"
                              ? "bg-[var(--dg-accent-soft)] text-[var(--accent-primary)]"
                              : "bg-[var(--bg-elevated)] text-[var(--accent-warn)]"
                          }`}
                        >
                          {msg.status}
                        </span>
                      </Show>
                      <span>{formatAge(msg.timestamp)}</span>
                    </div>
                  </div>
                  <p class="whitespace-pre-wrap leading-relaxed text-[var(--text-primary)]">
                    {msg.text}
                  </p>
                </div>
              )}
            </For>
          </div>

          <form
            onSubmit={(e) => void handleSend(e)}
            class="flex items-center gap-2"
          >
            <input
              id="hud-chat-input"
              data-testid="hud-chat-input"
              type="text"
              value={draft()}
              onInput={(e) => setDraft(e.currentTarget.value)}
              placeholder="Message Aither (:10001/chat) or active awsh session…"
              aria-label="Message Aither"
              class="flex-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
            />
            <Button
              id="hud-chat-send"
              data-testid="hud-chat-send"
              type="submit"
              size="sm"
              variant="solid"
              flavor="primary"
              disabled={sending() || draft().trim().length === 0}
              class="rounded-md bg-[var(--accent-primary)] px-4 py-2 text-xs font-semibold text-[#07080b]"
            >
              {sending() ? "Sending…" : "Send"}
            </Button>
          </form>
        </div>

        {/* Right: Companion Orb/VRM + Active awsh Sessions + Six Pillars P1-P6 */}
        <div class="flex flex-col gap-3">
          <VrmAvatarPanel />

          <Card class="obs-surface space-y-2 p-3">
            <div class="text-xs font-semibold text-[var(--text-primary)]">
              Active awsh Sessions ({hud().sessions.length})
            </div>
            <div class="space-y-1.5">
              <For each={hud().sessions}>
                {(sess) => {
                  const selected = () => selectedSessionId() === sess.id;
                  return (
                    <button
                      id={`hud-session-${sess.id}`}
                      type="button"
                      onClick={() =>
                        setSelectedSessionId(selected() ? undefined : sess.id)
                      }
                      class={`w-full rounded-md border px-2.5 py-1.5 text-left text-[11px] transition-colors ${
                        selected()
                          ? "border-[var(--accent-primary)] bg-[var(--dg-accent-soft)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
                      }`}
                    >
                      <div class="flex items-center justify-between">
                        <span class="font-semibold text-[var(--text-primary)]">
                          {sess.name}
                        </span>
                        <span class="obs-mono text-[10px] text-[var(--accent-primary)]">
                          {sess.status}
                        </span>
                      </div>
                      <div class="obs-mono mt-0.5 truncate text-[10px] text-[var(--text-muted)]">
                        {sess.harness} · {sess.model}
                      </div>
                    </button>
                  );
                }}
              </For>
            </div>
          </Card>

          <Show when={drawerOpen()}>
            <Card
              id="six-pillars-drawer"
              data-testid="six-pillars-drawer"
              class="obs-surface space-y-2 p-3 text-[11px]"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-semibold text-[var(--text-primary)]">
                  Six Pillars Cognitive Spine
                </span>
                <span class="obs-mono text-[10px] text-[var(--accent-primary)]">
                  L{hud().telemetry.p1_effort}
                </span>
              </div>

              <div class="space-y-1.5 obs-mono text-[10px]">
                <div class="obs-elevated p-2">
                  <div class="text-[var(--text-muted)]">P1 Intent · Effort · Gate</div>
                  <div class="mt-0.5 text-[var(--text-primary)]">
                    {hud().telemetry.p1_intent}
                  </div>
                  <div class="mt-0.5 text-[var(--accent-primary)]">
                    L{hud().telemetry.p1_effort}/10 · conf{" "}
                    {Math.round(hud().telemetry.p1_confidence * 100)}%
                  </div>
                </div>

                <div class="obs-elevated p-2">
                  <div class="flex justify-between text-[var(--text-muted)]">
                    <span>P2 Context Pipeline</span>
                    <span>{contextPct()}%</span>
                  </div>
                  <div class="mt-1 h-1.5 w-full overflow-hidden rounded bg-[var(--bg-deep)]">
                    <div
                      class="h-full bg-[var(--accent-primary)]"
                      style={{ width: `${contextPct()}%` }}
                    />
                  </div>
                  <div class="mt-1 text-[var(--text-secondary)]">
                    {hud().telemetry.p2_context_used} /{" "}
                    {hud().telemetry.p2_context_budget} tok · evicted{" "}
                    {hud().telemetry.p2_evicted}
                  </div>
                </div>

                <div class="grid grid-cols-2 gap-1.5">
                  <div class="obs-elevated p-2">
                    <div class="text-[var(--text-muted)]">P3 MCTS</div>
                    <div class="text-[var(--text-primary)]">
                      {hud().telemetry.p3_mcts_rollouts} rollouts /{" "}
                      {hud().telemetry.p3_mcts_pruned} pruned
                    </div>
                  </div>
                  <div class="obs-elevated p-2">
                    <div class="text-[var(--text-muted)]">P4 / P5</div>
                    <div class="text-[var(--text-primary)]">
                      {hud().telemetry.p4_active_agents} agents ·{" "}
                      {hud().telemetry.p5_artifacts_created} artifacts
                    </div>
                  </div>
                </div>

                <div class="obs-elevated p-2">
                  <div class="text-[var(--text-muted)]">P6 Crystallization · Brier</div>
                  <div class="text-[var(--text-primary)]">
                    {hud().telemetry.p6_crystallized} rules · Brier{" "}
                    {hud().telemetry.p6_brier_score.toFixed(2)}
                  </div>
                </div>
              </div>
            </Card>
          </Show>
        </div>
      </div>
    </section>
  );
}
