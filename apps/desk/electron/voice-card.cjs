"use strict";

/**
 * voice-card -- answer a decision card OUT LOUD (owner, 2026-09-22: "IT JUST
 * SPEAKS UPDATES ... NOT GETTING A CHANCE TO RESPOND OR ANSWER ANY KIND OF CARD").
 *
 * The desk already SAID a card arrived ("A decision needs you: <title>") and
 * then gave the owner nothing to say back to: the options were never read, and
 * the next sentence went to Command as a brand-new task. This turns the card
 * into a spoken question (cardPrompt) and the owner's reply into an answer
 * (matchReply): a number or an option's words picks that option, "yes" picks
 * the recommended one, and anything else is a STEER -- sent to the raising
 * session as a work order, the same as typing it into the card.
 *
 * Pure: no Electron, no awask. main.cjs wires it to voice-ask and
 * decision-cards.
 */

const NUMBER_WORDS = [
  ["one", "first", "1"],
  ["two", "second", "2"],
  ["three", "third", "3"],
  ["four", "fourth", "4"],
  ["five", "fifth", "5"],
  ["six", "sixth", "6"],
];
const SPOKEN = ["one", "two", "three", "four", "five", "six"];
const AFFIRM = /^(yes|yeah|yep|yup|sure|ok(ay)?|ship it|do it|let s do it|go( ahead)?|approve[d]?|sounds good|(the )?recommended( one)?)\b/;
const MAX_OPTIONS = SPOKEN.length;

function norm(text) {
  return String(text || "")
    .toLowerCase()
    .replace(/[^a-z0-9\s]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** The sentence the avatar asks. Options are numbered so "two" is an answer. */
/** A short reply that means "not now". */
const LATER = /^(?:(?:ok(?:ay)?|no|not now|maybe) )?(?:later|not now|ask me later|remind me later|not right now|snooze(?: it)?)(?: please| thanks)?$/;

/** Structured card context handed to the live agent chat loop for natural multi-turn discussion. */
function cardChatContext(card) {
  const id = String((card && card.id) || "").trim();
  const title = String((card && card.title) || "open decision").slice(0, 200);
  const agent = String((card && card.agent) || "").trim();
  const facts = (card && Array.isArray(card.facts) ? card.facts : [])
    .map((f) => String(f || "").trim())
    .filter(Boolean)
    .slice(0, 5);
  const options = (card && Array.isArray(card.options) ? card.options : [])
    .slice(0, MAX_OPTIONS)
    .map((o, i) => `${i + 1}. ${String(o.label || o.key)}${o.recommended ? " (recommended)" : ""}`);
  const lines = [`[Active decision card${id ? ` ${id}` : ""}${agent ? ` from ${agent}` : ""}: "${title}"]`];
  if (facts.length) lines.push(`Facts: ${facts.join(" | ")}`);
  if (options.length) lines.push(`Options: ${options.join("; ")}`);
  return lines.join("\n");
}

function cardPrompt(card) {
  const title = String((card && card.title) || "a decision").slice(0, 160);
  const options = (card && Array.isArray(card.options) ? card.options : []).slice(0, MAX_OPTIONS);
  // The voice gate requires a spoken card answer to address the desk: the desk
  // opened the microphone, so it cannot treat the next sentence in the room as
  // the owner's reply (that is how a media fragment became a steer, 2026-11-23).
  if (!options.length) return `A decision needs you: ${title}. Say Aither and what to do.`;
  const listed = options
    .map((o, i) => `${SPOKEN[i]}, ${String(o.label || o.key).slice(0, 80)}${o.recommended ? ", recommended" : ""}`)
    .join("; ");
  return `A decision needs you: ${title}. Options: ${listed}. Say Aither, then a number, later, or what to do instead.`;
}

/**
 * What the owner's reply means for this card:
 *   { kind: "answer", key, label } | { kind: "steer", text } | { kind: "none" }
 */
function matchReply(card, transcript) {
  const said = norm(transcript);
  if (!said) return { kind: "none" };
  const options = (card && Array.isArray(card.options) ? card.options : []).slice(0, MAX_OPTIONS);
  const pick = (o) => ({ kind: "answer", key: o.key, label: String(o.label || o.key) });
  if (options.length) {
    const words = said.split(" ");
    // "two" / "option two" / "the second one" -- a short reply naming a number.
    if (words.length <= 4) {
      const hits = [];
      for (let i = 0; i < options.length; i += 1) {
        if (NUMBER_WORDS[i].some((w) => words.includes(w))) hits.push(i);
      }
      // "the second one": the ordinal is the answer, "one" is a pronoun.
      const named = hits.length > 1 ? hits.filter((i) => i !== 0 || !words.includes("one") || words.includes("first") || words.includes("1")) : hits;
      if (named.length === 1) return pick(options[named[0]]);
    }
    // The option's own words: the longest label fully contained in the reply wins,
    // so "restart the service" beats "restart" when both are options. Only in a
    // SHORT reply -- a sentence that merely mentions an option's word is a steer.
    let best = null;
    for (const o of options) {
      for (const candidate of [norm(o.label), norm(o.key)]) {
        const fits = candidate && words.length <= candidate.split(" ").length + 3;
        if (fits && (` ${said} `).includes(` ${candidate} `)) {
          if (!best || candidate.length > best.len) best = { o, len: candidate.length };
        }
      }
    }
    if (best) return pick(best.o);
    // Token-overlap match: natural replies like "yes start setting up the local sandbox"
    // match "Approve #1 local sandbox prep" when >= 2 content tokens hit one option uniquely.
    const STOP = new Set(["the", "a", "an", "to", "for", "of", "on", "in", "it", "this", "that", "yes", "yeah", "yep", "ok", "okay", "please", "just", "go", "ahead", "and", "or", "with", "me", "my", "start", "setting", "up"]);
    const saidTokens = new Set(words.filter((w) => w.length >= 3 && !STOP.has(w)));
    if (saidTokens.size >= 2) {
      const scored = options.map((o) => {
        const optTokens = new Set(norm(`${o.label || ""} ${o.key || ""}`).split(" ").filter((w) => w.length >= 3 && !STOP.has(w)));
        let hits = 0;
        for (const t of saidTokens) if (optTokens.has(t)) hits += 1;
        return { o, hits };
      }).filter((x) => x.hits >= 2).sort((a, b) => b.hits - a.hits);
      if (scored.length === 1 || (scored.length > 1 && scored[0].hits > scored[1].hits)) {
        return pick(scored[0].o);
      }
    }
    // A bare yes/yeah/ship it means the raiser's recommendation -- or the first option.
    if (AFFIRM.test(said) && words.length <= 5) {
      const rec = options.find((o) => o.recommended)
        || options.find((o) => o.key === card.defaultKey)
        || options.find((o) => /\brecommended\b/i.test(String(o.label || "")))
        || options[0]
        || null;
      if (rec) return pick(rec);
    }
  }
  // "Later" / "not now" puts the card off (the fairy's Later), never a steer sent to
  // the session. Checked AFTER the options, so a card whose own option says "Later"
  // still gets that option.
  if (LATER.test(said)) return { kind: "later" };
  return { kind: "steer", text: String(transcript).trim() };
}

/** The owner pressed the talk key and spoke: an explicit, deliberate capture. */
const CAPTURE_PUSH_TO_TALK = "push-to-talk";
/** The always-on / auto-armed recorder: heard, but nobody chose to be heard. */
const CAPTURE_OPEN_MIC = "open-mic";

/**
 * Was this capture POSITIVELY the owner speaking? Returns {verified, reason}.
 */
function classifyCapture({ capture = CAPTURE_OPEN_MIC, speakerVerified = false, mediaPlaying = false } = {}) {
  if (speakerVerified === true) return { verified: true, reason: "speaker-match" };
  if (mediaPlaying === true) return { verified: false, reason: "media-playing" };
  if (capture === CAPTURE_PUSH_TO_TALK) return { verified: true, reason: "explicit-push-to-talk" };
  return { verified: false, reason: "ambient" };
}

/**
 * Gate a spoken reply to a card.
 */
function gateReply(card, transcript, options = {}) {
  const text = String(transcript || "").trim();
  if (!text) return { kind: "none", verified: false, reason: "empty" };
  const capture = classifyCapture(options);
  if (!capture.verified) {
    return { kind: "unverified", text, reason: capture.reason, verified: false };
  }
  return { ...matchReply(card, transcript), verified: true };
}

module.exports = {
  cardPrompt,
  cardChatContext,
  matchReply,
  norm,
  CAPTURE_PUSH_TO_TALK,
  CAPTURE_OPEN_MIC,
  classifyCapture,
  gateReply,
};
