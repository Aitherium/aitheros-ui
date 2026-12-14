import { Badge, Button, Card } from "@pathscale/ui";
import type { JSX } from "@solidjs/web";
import { createMemo, createSignal, For, Show } from "solid-js";
import type { RolodexDeck, RolodexItem } from "~/api/types";
import { shellStore } from "~/stores/shell";

const DECK_FILTERS: Array<{ id: string; label: string }> = [
  { id: "All", label: "All" },
  { id: "Favorites", label: "Favorites" },
  { id: "Ops", label: "Ops" },
  { id: "Create", label: "Create" },
  { id: "Play", label: "Play" },
  { id: "Custom", label: "Custom" },
];

export function RolodexView(): JSX.Element {
  const [search, setSearch] = createSignal("");
  const [deckFilter, setDeckFilter] = createSignal("All");
  const [showAdd, setShowAdd] = createSignal(false);
  const [newTitle, setNewTitle] = createSignal("");
  const [newTarget, setNewTarget] = createSignal("");
  const [newKind, setNewKind] = createSignal<"app" | "url">("url");
  const [newDeck, setNewDeck] = createSignal<RolodexDeck>("Custom");

  const doc = shellStore.rolodexDoc;

  const filteredItems = createMemo(() => {
    const q = search().trim().toLowerCase();
    const deck = deckFilter();
    return doc().items.filter((item) => {
      if (deck === "Favorites" && !item.favorite) return false;
      if (deck !== "All" && deck !== "Favorites" && item.deck !== deck) {
        return false;
      }
      if (!q) return true;
      return (
        item.title.toLowerCase().includes(q) ||
        item.subtitle.toLowerCase().includes(q) ||
        item.target.toLowerCase().includes(q)
      );
    });
  });

  const handleAdd = async (ev: Event) => {
    ev.preventDefault();
    const title = newTitle().trim();
    const target = newTarget().trim();
    if (!title || !target) return;
    const id = `custom-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
    await shellStore.addRolodexItem({
      id,
      title,
      subtitle: newKind() === "url" ? target : `Native ${target}`,
      kind: newKind(),
      target,
      deck: newDeck(),
      favorite: true,
      openMode: "window",
    });
    setNewTitle("");
    setNewTarget("");
    setShowAdd(false);
  };

  return (
    <section
      id="view-rolodex"
      data-testid="view-rolodex"
      aria-label="Rolodex Launcher"
      class="flex flex-col gap-4"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div class="flex items-center gap-2">
            <h1 class="text-base font-semibold tracking-tight text-[var(--text-primary)]">
              Rolodex
            </h1>
            <span class="obs-mono rounded border border-[var(--border-subtle)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]">
              v{doc().version}
            </span>
          </div>
          <p class="text-xs text-[var(--text-muted)]">
            Synced launcher deck preserving schema v{doc().version} across desktop and mobile.
          </p>
        </div>

        <Button
          id="rolodex-add-toggle"
          data-testid="rolodex-add-toggle"
          type="button"
          size="sm"
          variant="outline"
          onClick={() => setShowAdd((v) => !v)}
          class="rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-1 text-xs"
        >
          {showAdd() ? "Close Form" : "+ Add Entry"}
        </Button>
      </div>

      <Show when={showAdd()}>
        <form
          onSubmit={(e) => void handleAdd(e)}
          class="obs-surface grid grid-cols-1 gap-2 p-3 sm:grid-cols-4"
        >
          <input
            id="rolodex-new-title"
            type="text"
            value={newTitle()}
            onInput={(e) => setNewTitle(e.currentTarget.value)}
            placeholder="App or site title"
            aria-label="New Rolodex title"
            class="rounded-md border border-[var(--border-default)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
          />
          <input
            id="rolodex-new-target"
            type="text"
            value={newTarget()}
            onInput={(e) => setNewTarget(e.currentTarget.value)}
            placeholder="https://... or app target"
            aria-label="New Rolodex target"
            class="rounded-md border border-[var(--border-default)] bg-[var(--bg-deep)] px-2.5 py-1.5 text-xs text-[var(--text-primary)] sm:col-span-2"
          />
          <div class="flex items-center gap-2">
            <select
              aria-label="New Rolodex kind"
              value={newKind()}
              onChange={(e) =>
                setNewKind(e.currentTarget.value === "app" ? "app" : "url")
              }
              class="rounded-md border border-[var(--border-default)] bg-[var(--bg-deep)] px-2 py-1.5 text-xs text-[var(--text-primary)]"
            >
              <option value="url">url</option>
              <option value="app">app</option>
            </select>
            <select
              aria-label="New Rolodex deck"
              value={newDeck()}
              onChange={(e) => setNewDeck(e.currentTarget.value)}
              class="rounded-md border border-[var(--border-default)] bg-[var(--bg-deep)] px-2 py-1.5 text-xs text-[var(--text-primary)]"
            >
              <option value="Custom">Custom</option>
              <option value="Ops">Ops</option>
              <option value="Create">Create</option>
              <option value="Play">Play</option>
            </select>
            <Button
              id="rolodex-add-submit"
              data-testid="rolodex-add-submit"
              type="submit"
              size="sm"
              variant="solid"
              flavor="primary"
              class="rounded-md bg-[var(--accent-primary)] px-3 py-1.5 text-xs font-semibold text-[#07080b]"
            >
              Save
            </Button>
          </div>
        </form>
      </Show>

      {/* Search & Deck Filter Row */}
      <div class="flex flex-wrap items-center gap-2">
        <input
          id="rolodex-search"
          data-testid="rolodex-search"
          type="search"
          value={search()}
          onInput={(e) => setSearch(e.currentTarget.value)}
          placeholder="Filter apps, surfaces, or URLs…"
          aria-label="Search Rolodex"
          class="min-w-[200px] flex-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-1.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-primary)] focus:outline-none"
        />
        <div class="flex flex-wrap items-center gap-1" role="tablist" aria-label="Rolodex decks">
          <For each={DECK_FILTERS}>
            {(tab) => {
              const active = () => deckFilter() === tab.id;
              return (
                <Button
                  id={`rolodex-deck-${tab.id.toLowerCase()}`}
                  type="button"
                  size="sm"
                  variant={active() ? "solid" : "ghost"}
                  onClick={() => setDeckFilter(tab.id)}
                  class={`rounded-md px-2.5 py-1 text-xs ${
                    active()
                      ? "border border-[var(--accent-primary)] bg-[var(--dg-accent-soft)] text-[var(--text-primary)]"
                      : "border border-[var(--border-subtle)] text-[var(--text-secondary)]"
                  }`}
                >
                  {tab.label}
                </Button>
              );
            }}
          </For>
        </div>
      </div>

      {/* Cards Grid */}
      <div class="grid grid-cols-1 gap-2.5 md:grid-cols-2">
        <For each={filteredItems()}>
          {(item: RolodexItem) => (
            <Card
              id={`rolodex-item-${item.id}`}
              data-testid={`rolodex-item-${item.id}`}
              class="obs-surface flex flex-col justify-between gap-2 p-3"
            >
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <span class="truncate text-sm font-semibold text-[var(--text-primary)]">
                      {item.title}
                    </span>
                    <Badge size="sm" variant="outline">
                      {item.deck}
                    </Badge>
                  </div>
                  <p class="mt-1 line-clamp-2 text-xs text-[var(--text-muted)]">
                    {item.subtitle}
                  </p>
                </div>

                <Button
                  id={`rolodex-fav-${item.id}`}
                  data-testid={`rolodex-fav-${item.id}`}
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label={
                    item.favorite
                      ? `Unfavorite ${item.title}`
                      : `Favorite ${item.title}`
                  }
                  onClick={() => void shellStore.toggleFavoriteRolodex(item.id)}
                  class={`text-xs ${
                    item.favorite
                      ? "text-[var(--accent-primary)]"
                      : "text-[var(--text-muted)]"
                  }`}
                >
                  {item.favorite ? "★" : "☆"}
                </Button>
              </div>

              <div class="flex items-center justify-between gap-2 border-t border-[var(--border-subtle)] pt-2">
                <span class="obs-mono truncate text-[10px] text-[var(--text-muted)]">
                  {item.kind}:{item.target}
                </span>
                <div class="flex items-center gap-1.5">
                  <Button
                    id={`rolodex-remove-${item.id}`}
                    type="button"
                    size="sm"
                    variant="ghost"
                    aria-label={`Remove ${item.title}`}
                    onClick={() => void shellStore.removeRolodexItem(item.id)}
                    class="text-[11px] text-[var(--text-muted)] hover:text-[var(--accent-danger)]"
                  >
                    Remove
                  </Button>
                  <Button
                    id={`rolodex-launch-${item.id}`}
                    data-testid={`rolodex-launch-${item.id}`}
                    type="button"
                    size="sm"
                    variant="solid"
                    flavor="primary"
                    onClick={() => void shellStore.launchRolodexItem(item)}
                    class="rounded bg-[var(--accent-primary)] px-2.5 py-1 text-xs font-semibold text-[#07080b]"
                  >
                    Launch
                  </Button>
                </div>
              </div>
            </Card>
          )}
        </For>
      </div>
    </section>
  );
}
