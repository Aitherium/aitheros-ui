import { describe, expect, it } from "vitest";
import {
  cleanOptionLabel,
  formatAge,
  isCredentialCard,
  normalizeDecision,
  otherChoices,
  primaryChoice,
  splitFlipper,
  transportNote,
} from "~/lib/deckHelpers";

describe("deckHelpers", () => {
  it("normalizes both camelCase and snake_case DeckDecision payloads", () => {
    const card = normalizeDecision({
      id: "d-snake-1",
      title: "Provide API key",
      summary: "Needs secret",
      urgency: "high",
      created_at: 1700000000,
      default_key: "allow",
      session_id: "sess-1",
      secret_name: "OPENAI_KEY",
      credential_scope: "lockbox",
      credential_format: "sk-...",
      credential_description: "Stored encrypted",
      options: [{ key: "allow", label: "Allow", recommended: true }],
    });

    expect(card.createdAt).toBe(1700000000);
    expect(card.defaultKey).toBe("allow");
    expect(card.sessionId).toBe("sess-1");
    expect(card.secretName).toBe("OPENAI_KEY");
    expect(card.credentialScope).toBe("lockbox");
    expect(isCredentialCard(card)).toBe(true);
  });

  it("strips 'Start with:' prefix and replaces title-repeating labels", () => {
    expect(cleanOptionLabel("Start with: Deploy sovereign stack", "Other")).toBe(
      "Deploy sovereign stack",
    );
    expect(
      cleanOptionLabel(
        "Start with: Keep Fusion policy pinned to sovereign local",
        "Keep Fusion policy pinned to sovereign local",
      ),
    ).toBe("Go ahead");
  });

  it("picks primaryChoice and deduplicates/disambiguates otherChoices", () => {
    const card = normalizeDecision({
      id: "d-choices",
      title: "Choose route",
      summary: "Pick one",
      urgency: "normal",
      createdAt: 1000,
      defaultKey: "opt-a",
      options: [
        { key: "opt-a", label: "Keep owner-only", recommended: false },
        { key: "opt-b", label: "Keep owner-only", recommended: true },
        { key: "opt-c", label: "Share with team", recommended: false },
      ],
    });

    const primary = primaryChoice(card);
    expect(primary).toEqual({
      key: "opt-a",
      label: "Keep owner-only",
      consequence: undefined,
    });

    const others = otherChoices(card);
    expect(others.map((o) => o.key)).toEqual(["opt-c", "opt-b"]);
    expect(others.find((o) => o.key === "opt-b")?.label).toBe(
      "Keep owner-only (opt-b)",
    );
  });

  it("splits flipper with needsYouIds pinned first and fyiIds collapsed", () => {
    const d1 = normalizeDecision({ id: "d-1", title: "Normal", options: [] });
    const d2 = normalizeDecision({ id: "d-2", title: "Needs you", options: [] });
    const d3 = normalizeDecision({ id: "d-3", title: "FYI", options: [] });

    const { flipper, fyi } = splitFlipper({
      decisions: [d1, d2, d3],
      needsYouIds: ["d-2"],
      fyiIds: ["d-3"],
    });

    expect(flipper.map((c) => c.id)).toEqual(["d-2", "d-1"]);
    expect(fyi.map((c) => c.id)).toEqual(["d-3"]);
  });

  it("formats age and humanizes transport errors", () => {
    expect(formatAge(100, 130_000)).toBe("just now");
    expect(formatAge(100, 400_000)).toBe("5m");
    expect(transportNote("ERROR: connect ECONNREFUSED 127.0.0.1:8182")).toBe(
      "the MCP gateway is not answering (:8182)",
    );
    expect(transportNote("connect ECONNREFUSED ::1:8362")).toBe(
      "the adk daemon is not answering (:8362)",
    );
    expect(transportNote("401 unauthorized")).toContain("not signed in (401)");
  });
});
