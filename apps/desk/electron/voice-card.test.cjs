"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {
  cardPrompt,
  matchReply,
  classifyCapture,
  gateReply,
  CAPTURE_PUSH_TO_TALK,
  CAPTURE_OPEN_MIC,
} = require("./voice-card.cjs");

const card = {
  id: "c1",
  title: "Restart the scheduler?",
  defaultKey: "later",
  options: [
    { key: "restart", label: "Restart now", recommended: true },
    { key: "later", label: "Later tonight" },
    { key: "restart-hard", label: "Restart now and clear the queue" },
  ],
};

test("the prompt reads the title and numbers every option, marking the recommended one", () => {
  assert.equal(
    cardPrompt(card),
    "A decision needs you: Restart the scheduler?. Options: one, Restart now, recommended; "
      + "two, Later tonight; three, Restart now and clear the queue. Say Aither, then a number, later, or what to do instead.",
  );
  assert.match(cardPrompt({ title: "Free text", options: [] }), /Say Aither and what to do\.$/);
});

test("a number picks that option however it is said", () => {
  for (const said of ["two", "Option two.", "the second one", "2"]) {
    assert.deepEqual(matchReply(card, said), { kind: "answer", key: "later", label: "Later tonight" }, said);
  }
});

test("the option's own words pick it, the longest match winning", () => {
  assert.equal(matchReply(card, "later tonight please").key, "later");
  assert.equal(matchReply(card, "restart now and clear the queue").key, "restart-hard");
  assert.equal(matchReply(card, "restart now").key, "restart");
});

test("a bare yes means the recommended option", () => {
  assert.equal(matchReply(card, "Yes, do it").key, "restart");
  const noRec = { ...card, options: card.options.map((o) => ({ ...o, recommended: false })) };
  assert.equal(matchReply(noRec, "yes").key, "later", "falls back to the card's default");
});

test("anything else is a steer to the session, never a guessed option", () => {
  assert.deepEqual(matchReply(card, "No -- wait until the ARC run finishes, then restart"), {
    kind: "steer",
    text: "No -- wait until the ARC run finishes, then restart",
  });
  // A long sentence that merely CONTAINS a number is not a pick.
  assert.equal(matchReply(card, "I think one of them is fine but check the logs first").kind, "steer");
});

test("silence is nothing, and a card without options only steers", () => {
  assert.deepEqual(matchReply(card, "   "), { kind: "none" });
  assert.equal(matchReply({ title: "t", options: [] }, "yes").kind, "steer");
});

test("'later' / 'not now' puts the card off -- unless the card's own option says it", () => {
  const plain = { id: "c2", title: "Ship it?", options: [{ key: "yes", label: "Ship" }, { key: "no", label: "Hold" }] };
  for (const said of ["later", "Later.", "not now", "ask me later", "remind me later please"]) {
    assert.deepEqual(matchReply(plain, said), { kind: "later" }, said);
  }
  assert.equal(matchReply(card, "later").kind, "answer", "an option named later wins");
  assert.equal(matchReply(plain, "do it later after the deploy").kind, "steer");
});

test("an ambient (open-mic) transcript is UNVERIFIED and never becomes a steer or answer", () => {
  const stray = "as we saw here in Lowell Massachusetts where the law sided with the community";
  const g = gateReply(card, stray, { capture: CAPTURE_OPEN_MIC });
  assert.equal(g.kind, "unverified", "ambient speech must not be steered");
  assert.equal(g.verified, false);
  assert.equal(g.reason, "ambient");
  assert.equal(g.text, stray, "the caller may show it, but must not apply it");
  assert.equal(gateReply(card, "Restart now", { capture: CAPTURE_OPEN_MIC }).kind, "unverified");
  assert.equal(gateReply(card, "Restart now").kind, "unverified");
});

test("a transcript taken while media is playing is UNVERIFIED even on push-to-talk", () => {
  assert.deepEqual(
    classifyCapture({ capture: CAPTURE_PUSH_TO_TALK, mediaPlaying: true }),
    { verified: false, reason: "media-playing" },
  );
  assert.equal(
    gateReply(card, "do the other one", { capture: CAPTURE_PUSH_TO_TALK, mediaPlaying: true }).kind,
    "unverified",
  );
});

test("a positive speaker match makes the transcript verified and still steers/answers", () => {
  assert.deepEqual(
    classifyCapture({ capture: CAPTURE_OPEN_MIC, speakerVerified: true, mediaPlaying: true }),
    { verified: true, reason: "speaker-match" },
  );
  assert.deepEqual(
    gateReply(card, "wait until the ARC run finishes", { speakerVerified: true }),
    { kind: "steer", text: "wait until the ARC run finishes", verified: true },
  );
  assert.deepEqual(
    gateReply(card, "two", { speakerVerified: true }),
    { kind: "answer", key: "later", label: "Later tonight", verified: true },
  );
});

test("an explicit push-to-talk with no media is verified and still steers", () => {
  assert.deepEqual(
    classifyCapture({ capture: CAPTURE_PUSH_TO_TALK, mediaPlaying: false }),
    { verified: true, reason: "explicit-push-to-talk" },
  );
  assert.deepEqual(
    gateReply(card, "wait until the ARC run finishes", { capture: CAPTURE_PUSH_TO_TALK }),
    { kind: "steer", text: "wait until the ARC run finishes", verified: true },
  );
});

test("empty speech gates to none, never unverified noise", () => {
  assert.deepEqual(gateReply(card, "   ", { capture: CAPTURE_OPEN_MIC }), {
    kind: "none",
    verified: false,
    reason: "empty",
  });
});
