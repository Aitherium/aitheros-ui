"use strict";

/**
 * decision-cards — Desk's window onto the decision-card plane.
 *
 * Desk is the surface that is ALWAYS on the owner's screen, which makes it the
 * right carrier for "a card is waiting on you": tray badge, native notification,
 * and one click into the queue window. Until 2026-08-25 nothing joined the two —
 * cards piled up in ~/.aither/decisions while every Desk surface stayed silent.
 *
 * READ side: the store directory directly. Same box, plain JSON files, and a
 * directory-signature fast path so polling costs two stats, not a full parse.
 *
 * WRITE side: deliberately NOT here. Answering a card must also deliver the
 * answer into the raising session's steer mailbox; that logic lives in the awask
 * store and re-implementing it in JS would be a rival store that drifts
 * (the DCS001 class). Desk opens the queue window (`awask window`) and the
 * owner answers there — one implementation, every surface.
 *
 * OFF THE FLEET PC (2026-10-14). A second laptop has no store directory and no
 * loopback gateway, so its decisions pane was empty while 90 cards waited on
 * the PC. When the loopback gateway does not answer (and a cloud gateway and a
 * session bearer exist), the watcher reads the SAME store through the gateway's
 * `decisions_list` and the write verbs go through `decisions_answer` /
 * `decisions_cancel` -- the daemon's own write path, so this is still not a
 * rival store. AWDESK_DECISIONS_SOURCE=local|gateway pins either side; the
 * default `auto` decides per poll and falls back to the local store when the
 * gateway read fails.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn, execFileSync } = require("node:child_process");
const cardUi = require("./card-ui.cjs");
// The ONE signed-approval implementation. This module used to carry its own
// hub URL (the mission-control decisions tab, no card id), so it opened the whole
// hub -- scope spinner, then a white screen -- instead of the card. `approveUrl`
// builds `/approve?card=<id>&choice=<key>`, the deep link main.cjs already uses.
const signedApproval = require("./signed-approval.cjs");

/**
 * The ABSOLUTE path to the awask binary, resolved once. Spawning a bare
 * "awask" inherits this process's PATH; an app launched from a context whose
 * PATH lacks the Python Scripts dir gets a shell that says "not recognized"
 * on a hidden console — and the spawn has already reported success, so an
 * answer that never ran reads as delivered (the silent no-op class). An
 * absolute path removes the PATH dependency; the close code reports the rest.
 */
let _awaskBin = null;
function awaskBin() {
  if (_awaskBin !== null) return _awaskBin;
  try {
    const where = process.platform === "win32" ? "where.exe" : "which";
    const out = execFileSync(where, ["awask"], { encoding: "utf8" });
    const first = out.split(/\r?\n/).map((l) => l.trim()).find(Boolean);
    _awaskBin = first || "awask";
  } catch {
    _awaskBin = "awask";
  }
  return _awaskBin;
}

const CARD_ID_RE = /^d-[A-Za-z0-9_-]{1,80}$/;
let lastSignedHandoff = null;
let openSignedAnswer = (url) => {
  try { require("electron").shell.openExternal(url); } catch { /* no electron (tests) */ }
};

/** Pure: does this raw card need a signed answer? Delegates to the ONE definition
 *  (signed-approval.requiresSignedAnswer): awstorage proposal/plan kinds and facts
 *  (`proposal_id:`/`plan_id:`) need a signed receipt exactly as a Claude permission
 *  grant (`permission_rule:`) does. Keeping a second, narrow copy here made this
 *  predicate answer "no" for an awstorage card the answer path routes signed. */
function needsSignedAnswer(raw) {
  return signedApproval.requiresSignedAnswer(raw);
}

/** The card's raw JSON from the store, or null (a bad id never becomes a path). */
function readCardRaw(id, dir = storeDir()) {
  if (typeof id !== "string" || !CARD_ID_RE.test(id)) return null;
  try {
    return JSON.parse(fs.readFileSync(path.join(dir, `${id}.json`), "utf8"));
  } catch {
    return null;
  }
}

function storeDir() {
  const env = (process.env.AITHER_DECISIONS_DIR || "").trim();
  return env || path.join(os.homedir(), ".aither", "decisions");
}

function isCardFile(name) {
  return name.startsWith("d-") && name.endsWith(".json");
}

/**
 * Cheap change token: "count:newestMtimeNs:totalBytes". Mirrors
 * awask.store.DecisionStore.signature() — the two must agree that "changed"
 * means a file was written, created or removed. An unreadable directory yields
 * a token no real directory produces, so the caller re-lists rather than
 * treating silence as "no change".
 */
function signature(dir = storeDir()) {
  let count = 0;
  let newest = 0n;
  let total = 0;
  let entries;
  try {
    entries = fs.readdirSync(dir);
  } catch {
    return "unreadable";
  }
  for (const name of entries) {
    if (!isCardFile(name)) continue;
    let info;
    try {
      info = fs.statSync(path.join(dir, name), { bigint: true });
    } catch {
      continue;
    }
    count += 1;
    total += Number(info.size);
    if (info.mtimeNs > newest) newest = info.mtimeNs;
  }
  return `${count}:${newest}:${total}`;
}

/**
 * The id grammar of a universe object: `platform` or `<kind>:<rest>`
 * (`svc:Secrets`, `secret:NAME`, `session:<id>`). A card's `subject` names the
 * object it concerns so the space view can draw it there; anything else is "".
 */
const SUBJECT_RE = /^(platform|[a-z]+:[A-Za-z0-9._/@:-]{1,160})$/;

/** `value` when it is a well-formed universe object id, else "". */
function subjectFromRaw(value) {
  if (typeof value !== "string") return "";
  const text = value.trim();
  return SUBJECT_RE.test(text) ? text : "";
}

/** One stored card → the shape every desk surface reads, or null when it is not an open card. */
function cardFromRaw(raw) {
if (!raw || typeof raw !== "object" || raw.status !== "open") return null;
if (typeof raw.id !== "string" || raw.id.length === 0) return null;
  const source = raw.source && typeof raw.source === "object" ? raw.source : {};
  const kind = typeof raw.kind === "string" ? raw.kind : "decision";
  // A credential card asks the owner for a secret. The VALUE never travels on
  // this feed — the desk's masked field hands it to main, which pipes it into
  // the vault write and forgets it — but the desk must know WHICH key the card
  // wants, WHY, and into WHICH store, or its only options are the standalone
  // Tk dialog (the separate dialogue the owner vetoed, 2026-10-05) or nothing.
  // Carried for credential cards ONLY: on any other kind these fields do not
  // exist, and rendering them would be inventing an ask.
  const credential = String(kind).toLowerCase() === "credential";
  // The card's OWN answer choices, so a desk surface can offer exactly what
  // the raiser defined (a waiting notice is ack/later; a product decision may
  // be three options) instead of hardcoding buttons that do not exist on the
  // card. `defaultKey` is the raiser's "I recommend this one" hint.
  const options = Array.isArray(raw.options)
    ? raw.options
        .filter((o) => o && typeof o === "object" && typeof o.key === "string")
        .map((o) => ({
          key: o.key,
          label: typeof o.label === "string" ? o.label : o.key,
          // WHAT THE BUTTON DOES. A card recipe (awask.card_recipes) turns the
          // answer into an ACTION — "Disable this wake" runs
          // `awrise disable --name <job>` — and the raiser wrote that sentence
          // into the option. Dropping it here left Desk offering a button whose
          // effect is invisible until after it is pressed, which is the one
          // thing a decidable card must never do. Bounded: a desk button is not
          // a place to render 600 characters.
          consequence:
            typeof o.consequence === "string" ? o.consequence.slice(0, 200) : "",
          recommended: Boolean(o.recommended),
        }))
    : [];
  // The card's generated UI (A2UI v0.9, awdk card_ui): drawn ONLY when its
  // card_hash matches this card's text and it validates against the options
  // above (card-ui.cjs). Never on a credential card; bounded to 32 KB.
  const { ui, uiCurrent, uiTree } = cardUi.cardUi(raw, options.map((o) => o.key));
  return {
    id: raw.id,
    title: typeof raw.title === "string" ? raw.title : "Decision needed",
    summary: typeof raw.summary === "string" ? raw.summary : "",
    // The card's long form and its facts (2026-11-08: the Inbox showed only the
    // clipped summary, "not enough info"). Bounded: a row is not a document.
    detail: typeof raw.detail === "string" ? raw.detail.slice(0, 2000) : "",
    facts: Array.isArray(raw.facts)
      ? raw.facts.filter((f) => typeof f === "string" && f.trim()).slice(0, 6).map((f) => f.slice(0, 240))
      : [],
    kind,
    urgency: typeof raw.urgency === "string" ? raw.urgency : "normal",
    createdAt: Number(raw.created_at) || 0,
    // The deadline is the card's OWN answer: an unanswered recipe card applies
    // its declared default when this passes, so a surface that shows a card
    // without it is hiding the fact that not answering is also a choice.
    deadline: Number(raw.deadline) || 0,
    options,
    defaultKey: typeof raw.default_key === "string" ? raw.default_key : "",
    // The recipe this card was built from, "" for a hand-raised card. A desk
    // surface uses it to say the answer will DO something rather than merely be
    // recorded, and it is the only honest way to distinguish the two.
    recipe: typeof raw.card_recipe === "string" ? raw.card_recipe : "",
    // The producer's identity for the QUESTION ("this job, this failure
    // streak"). Desk never writes it — it is carried so a surface can group a
    // streak instead of showing what looks like a repeat card.
    dedupeKey: typeof raw.dedupe_key === "string" ? raw.dedupe_key : "",
    // WHERE the ask came from — a toast with no identity is noise the owner
    // cannot act on when a dozen sessions are open (owner report 2026-08-25).
    tab: typeof source.tab_title === "string" ? source.tab_title : "",
    cwd: typeof source.cwd === "string" ? source.cwd : "",
    agent: typeof source.agent === "string" ? source.agent : "",
    // WHICH session is waiting (the credential row's third line). An id, never
    // a transcript path: the path names the owner's home directory.
    sessionId: typeof source.session_id === "string" ? source.session_id.slice(0, 64) : "",
    // WHICH machine raised it, as the raiser labelled it (display only).
    host: typeof source.host === "string" ? source.host.slice(0, 120) : "",
    // The universe object this card concerns ("" = not attached to one). The
    // space view glows the card on it; it is NOT the dedupe identity above.
    subject: subjectFromRaw(raw.subject),
    branch: typeof source.branch === "string" ? source.branch.slice(0, 120) : "",
    // A session STOPPED on the owner (kind=blocked, or a raiser's explicit
    // blocking=true). With credential cards these are the needs-you strip.
    blocking: raw.blocking === true || String(kind).toLowerCase() === "blocked",
    // kind==='credential' only (see `credential` above); ""/null on every other
    // kind so a surface concatenating these into text never prints `undefined`.
    secretName: credential && typeof raw.secret_name === "string"
      ? raw.secret_name.slice(0, 120) : "",
    credentialScope: credential && typeof raw.credential_scope === "string"
      ? raw.credential_scope.slice(0, 40) : "",
    credentialDescription: credential && typeof raw.credential_description === "string"
      ? raw.credential_description.slice(0, 300) : "",
    credentialFormat: credential && typeof raw.credential_format === "string"
      ? raw.credential_format.slice(0, 40) : "",
    // The signed audit of a CLOSED card (what was vaulted, where, which door,
    // a digest — never the value). A listed card is open so this is normally
    // null; carried so a surface that found a closed one could show proof
    // rather than re-ask.
    credentialReceipt: credential && raw.credential_receipt
      && typeof raw.credential_receipt === "object" ? raw.credential_receipt : null,
    // null/false/null on a card with no (current, valid) ui: every surface then
    // draws the card exactly as it did before generated UI existed.
    ui,
    uiCurrent,
    uiTree,
  };
}

// ── ONE ranking (owner, 2026-10-14: "theres no fucking card in awdesk") ─────
//
// Oldest-first put the Proton Bridge credential card at #28 of 41: the one ask
// only the owner can answer sat under 27 PR reviews and CI notices. This is the
// SAME key as the awask/adk store's rank_key; both are pinned by the shared
// fixture awdk/tests/fixtures/card_rank_cases.json (decision-cards.test.cjs
// asserts these constants equal its fields, then runs every case):
//   1. credential / blocked first;
//   2. cards that ANSWER THEMSELVES (a deadline that applies its own default) or
//      whose suggestion is a no-op ("Skip") yield to every card needing a human;
//   3. urgency (unknown = normal);
//   4. fresh before straggler (open and older than stale_after_seconds);
//   5. created_at, oldest first;  6. id (code-point order, like Python's str <).
//
// Term 2 exists because of the 2026-11-10 owner report: a 43 h revenue-governor
// card that picks "Keep refusing" for him at its deadline, and awrise cards that
// pick "Keep it scheduled" in 19 h, floated on top of 99+ and hid a permission
// grant a live session was STOPPED on. A card that needs no answer is not a
// needs-you card, however old or urgent it is (kind still wins: a credential or
// blocked card leads even when it carries a default).
const RANK_RULES = Object.freeze({
  rank_first_kinds: Object.freeze(["credential", "blocked"]),
  // A suggested answer that changes nothing: the owner's own words for the
  // repeat offenders ("Skip", "Keep refusing", "Keep it scheduled").
  noop_labels: Object.freeze(["skip", "keep refusing", "keep it scheduled"]),
  // 1 = yields to every card with no default; 0 = needs the owner.
  auto_default_rank: 1,
  urgency_rank: Object.freeze({ critical: 0, high: 1, normal: 2, low: 3 }),
  stale_after_seconds: 604800,
});

/** Same override the store honours (AITHER_DECISIONS_STALE_DAYS). */
function staleAfterSeconds(env = process.env) {
  const raw = String(env.AITHER_DECISIONS_STALE_DAYS || "").trim();
  const days = Number(raw);
  return raw && Number.isFinite(days) && days > 0 ? days * 86400 : RANK_RULES.stale_after_seconds;
}

/** A card only the OWNER can unblock: a secret to type, or a session stopped on him.
 *  (`blocking` is a raiser's explicit flag; the rank itself reads the kind only.) */
function isNeedsYou(card) {
  if (!card || typeof card !== "object") return false;
  const kind = String(card.kind || "").trim().toLowerCase();
  return RANK_RULES.rank_first_kinds.includes(kind) || card.blocking === true;
}

/** The label of the option this card suggests (`defaultKey`), "" when it has none. */
function suggestedLabel(card) {
  const key = String((card && card.defaultKey) || "").trim();
  if (!key) return "";
  const options = Array.isArray(card && card.options) ? card.options : [];
  const hit = options.find((o) => o && String(o.key) === key)
    || options.find((o) => o && String(o.key).toLowerCase() === key.toLowerCase());
  return hit ? String(hit.label || hit.key || "") : "";
}

/** Matches `noop` at the START of a label on a word boundary ("Skip", "Skip this", "Keep it scheduled (19 h)"). */
function startsWithWord(label, noop) {
  if (!label.startsWith(noop)) return false;
  const next = label.charAt(noop.length);
  return next === "" || !/[a-z0-9]/i.test(next);
}

/** The suggested answer changes nothing: "Skip", "Keep refusing", "Keep it scheduled". */
function isNoopSuggestion(card) {
  const label = suggestedLabel(card).trim().toLowerCase();
  if (!label) return false;
  return RANK_RULES.noop_labels.some((noop) => startsWithWord(label, noop));
}

/**
 * The card answers itself: a deadline that applies its declared default when it
 * passes. Not answering is then a choice the STORE makes, so the card never
 * needs the queue's top slot. Clock-independent on purpose -- the key must not
 * change as the deadline crosses.
 */
function hasAutoDefault(card) {
  if (!card || typeof card !== "object") return false;
  return Number(card.deadline) > 0 && String(card.defaultKey || "").trim() !== "";
}

/** A card the owner does not have to touch: it will answer itself, or its answer is a no-op. */
function isSelfAnswering(card) {
  return hasAutoDefault(card) || isNoopSuggestion(card);
}

/** The rank key as a tuple -- the store's rank_key, term for term. */
function rankKey(card, nowSec) {
  const kind = String(card.kind || "").trim().toLowerCase();
  const urgency = RANK_RULES.urgency_rank[String(card.urgency || "").trim().toLowerCase()];
  const created = Number(card.createdAt) || 0;
  return [
    RANK_RULES.rank_first_kinds.includes(kind) ? 0 : 1,
    isSelfAnswering(card) ? RANK_RULES.auto_default_rank : 0,
    urgency === undefined ? 2 : urgency,
    nowSec - created > staleAfterSeconds() ? 1 : 0,
    created,
    String(card.id || ""),
  ];
}

function compareKeys(a, b) {
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  return 0;
}

/** The cards in queue order (a new array; the input is not touched). */
function rankCards(cards, nowSec = Date.now() / 1000) {
  const keyed = (Array.isArray(cards) ? cards.filter(Boolean) : []).map((c) => [rankKey(c, nowSec), c]);
  keyed.sort((x, y) => compareKeys(x[0], y[0]));
  return keyed.map(([, c]) => c);
}

/**
 * Split a ranked list for the surfaces: `needsYou` (credential / blocked /
 * blocking — the pinned strip, the tray's row 0, the red key), `decisions`
 * (what the badge counts — triageCard === "decision", so the flipper's "N of M"
 * IS the badge) and `fyi` (everything else, collapsed below the flipper).
 * `snoozed` is a Set of ids the owner put off with "Later": they stay in the
 * flipper but leave the needs-you strip until the snooze runs out.
 */
function partitionCards(cards, { patterns, snoozed = null, nowSec, ended = null } = {}) {
  const ranked = rankCards(cards, nowSec);
  const decisions = [];
  const fyi = [];
  const fromEnded = [];
  for (const card of ranked) {
    // A card whose asking session has ended is nobody's waiting ask: it leaves the
    // number, the fairy and the strip, and is listed on its own line (`ended`).
    if (ended && typeof ended.has === "function" && ended.has(card.id)) { fromEnded.push(card); continue; }
    let verdict;
    try { verdict = triageCard(card, patterns); } catch { verdict = "decision"; }
    if (verdict === "decision" || isNeedsYou(card)) decisions.push(card);
    else fyi.push(card);
  }
  // needs-you cards lead the strip whatever the rank put between them.
  const needsYou = decisions.filter((c) => isNeedsYou(c) && !(snoozed && snoozed.has(c.id)));
  return { needsYou, decisions, fyi, ended: fromEnded };
}

/** Open cards in rank order (see rankCards) — credential/blocked first, then urgency, then oldest. */
function listOpen(dir = storeDir()) {
  let entries;
  try {
    entries = fs.readdirSync(dir);
  } catch {
    return [];
  }
  const cards = [];
  for (const name of entries) {
    if (!isCardFile(name)) continue;
    let raw;
    try {
      raw = JSON.parse(fs.readFileSync(path.join(dir, name), "utf8"));
    } catch {
      continue; // a half-written card must not take the list down
    }
    const card = cardFromRaw(raw);
    if (card) cards.push(card);
  }
  return rankCards(cards);
}

/**
 * Classify a card as DECISION or CONTEXT using triage rules.
 *
 * DECISION: has options, has a deadline, or is credential/blocked kind.
 * CONTEXT: info-only (status updates, hourly digests, etc).
 *
 * Returns "decision" or "context".
 */
// What the daemon's /decisions/triage-patterns says when it cannot be asked.
// The early `return "decision"` that stood here counted EVERY card while the
// daemon was down or the caller passed no patterns (main.cjs's bell does) --
// i.e. "3 decisions waiting" was one ask and two facts again, the exact noise
// the bell was rebuilt to stop (measured 2026-09-08 by the actionableCount test).
const DEFAULT_TRIAGE_PATTERNS = Object.freeze({
  decision_kinds: ["credential", "blocked"],
  context_phrases: [],
  context_kinds: ["info"],
});

// kind=info is a REPORT whatever else it carries. A deadline on an info card
// used to make it a "decision", so a digest with a deadline lit the bell — the
// noise the badge was rebuilt to keep out. Kept even when the daemon's patterns
// predate `context_kinds`, so an older daemon cannot re-open the leak.
const ALWAYS_CONTEXT_KINDS = Object.freeze(["info"]);

function triageCard(card, patterns) {
  if (!patterns || typeof patterns !== "object") patterns = DEFAULT_TRIAGE_PATTERNS;

  const kind = (card.kind || "decision").toLowerCase();
  const options = Array.isArray(card.options) ? card.options : [];
  const hasDeadline = card.deadline !== null && card.deadline !== undefined;

  // Info is never a decision, deadline or not (the store refuses an info card
  // with options, so an optionless one is the only shape that exists).
  const contextKinds = Array.isArray(patterns.context_kinds)
    ? patterns.context_kinds
    : ALWAYS_CONTEXT_KINDS;
  if (
    options.length === 0 &&
    (ALWAYS_CONTEXT_KINDS.includes(kind) || contextKinds.includes(kind))
  ) {
    return "context";
  }

  // Credentials and blocked cards are always decisions.
  if (patterns.decision_kinds && patterns.decision_kinds.includes(kind)) {
    return "decision";
  }

  // Has a future deadline? Decision.
  if (hasDeadline && card.deadline > Date.now() / 1000) {
    return "decision";
  }

  // Has actionable options? Decision.
  if (options.length > 0) {
    // Check if all options are status-only phrases (not actionable).
    const actionable = options.filter((o) => {
      const label = o.label || "";
      // Check against each status-only pattern.
      if (patterns.context_phrases) {
        for (const pattern of patterns.context_phrases) {
          try {
            const re = new RegExp(pattern, "i");
            if (re.test(label)) {
              return false; // status-only
            }
          } catch {
            // bad regex, skip
          }
        }
      }
      return true; // actionable
    });
    if (actionable.length > 0) {
      return "decision";
    }
  }

  // No options, no deadline, not credential/blocked. Info-only.
  return "context";
}

/**
 * How many of these cards are actually WAITING on the owner — i.e., DECISIONS.
 * Using triage classification to filter out context/info cards.
 * The tray bell counts decisions only, not digests or status updates.
 */
function actionableCount(cards, patterns) {
  return cards.filter((c) => triageCard(c, patterns) === "decision").length;
}

/**
 * Run an awask CLI subcommand detached and windowless (never blocks the app,
 * nothing flashes — the gate-1t class). Injectable spawnFn for tests.
 * awask is the single WRITE implementation of the card plane (store + steer
 * mailbox delivery); spawning it keeps Desk a read-only consumer, so the
 * two can never become rival stores (the DCS001 class).
 */
function runAwask(args, spawnFn = spawn) {
  try {
    const child = spawnFn(awaskBin(), args, {
      detached: true,
      stdio: "ignore",
      windowsHide: true,
    });
    child.unref();
    return true;
  } catch {
    return false;
  }
}

/**
 * Where a card surface should OPEN.
 *
 * Owner, 2026-09-08, on being shown the console: "I WANT TO CONSOLIDATE AND DEDUPE".
 * The awask Tk window was the last independent popup source on this box -- a third
 * place decision cards could appear, alongside the deck panel and the console's
 * Cards pane, none of which knew about the others. So these two functions no longer
 * decide; they ASK. main.cjs installs a router that lands the card in the console,
 * and only if the router declines (no console, or it failed) does the Tk window
 * spawn. Nothing is removed: the popup is still the fallback and still what awask
 * itself opens for other sessions.
 */
let windowRouter = null;

/** @param fn (kind: "queue"|"card", id: string|null) => boolean -- true = handled. */
function setWindowRouter(fn) {
  windowRouter = typeof fn === "function" ? fn : null;
}

function routed(kind, id) {
  if (!windowRouter) return false;
  try {
    return windowRouter(kind, id) === true;
  } catch {
    // A throwing router must not swallow the card: fall through to the popup,
    // which is the whole reason the fallback was kept.
    return false;
  }
}

/**
 * Open the shared queue. The console's Cards pane first; the detached Tk window
 * only if nothing hosted it. Detached so Desk never holds the window's lifetime,
 * windowless spawn so nothing flashes (the gate-1t class).
 */
function openQueueWindow() {
  if (routed("queue", null)) return true;
  return runAwask(["window"]);
}

/** Open ONE card. Same ladder: the console's Cards pane, else that card's own Tk
 *  pop-out (the flipper's "Pop out" button, one card at a time). */
function openCardWindow(id) {
  if (typeof id !== "string" || id.length === 0) return false;
  if (routed("card", id)) return true;
  return runAwask(["window", id]);
}

/**
 * Answer a card from a desk surface. `choice` is the card's OWN option key
 * (listOpen carries options for exactly this), and the awask store delivers
 * the answer into the raising session's steer mailbox — never re-implemented
 * here, so a desk button and the popup window are one implementation.
 */
function answerCard(id, choice, note = "", spawnFn = spawn) {
  if (typeof id !== "string" || id.length === 0) return false;
  if (typeof choice !== "string" || choice.length === 0) return false;
  // A card whose answer must be SIGNED (an awstorage proposal/plan or a Claude
  // permission grant) is approved where Genesis signs the answer for a fresh
  // passkey session; a local `awask answer` would be recorded unsigned and grant
  // nothing. The route is decided from the card FILE (or the gateway's raw card),
  // never from the renderer's payload, and it is the SAME route main.cjs uses --
  // one implementation, so a voice/index answer and a click cannot disagree.
  // The deep link carries the card id and the choice; declining stays local.
  const raw = rawCard(id) || readCardRaw(id);
  if (signedApproval.answerRoute(raw, choice) === "window") {
    const url = signedApproval.approveUrl(id, choice);
    lastSignedHandoff = { id, choice, url, at: Date.now() };
    openSignedAnswer(url);
    return true;
  }
  if (lastSource === "gateway") return answerRemote(id, choice, note);
  const args = ["answer", id, choice, "--via", "desk"];
  if (note) args.push("--note", String(note).slice(0, 2000));
  return runAwask(args, spawnFn);
}

/**
 * Withdraw a card from a desk surface (the "this is not now" path for cards
 * whose own options do not include a defer choice). The awask store cancels
 * it AND notifies the raising session, so the agent stops waiting.
 */
function cancelCard(id, note = "", spawnFn = spawn) {
  if (typeof id !== "string" || id.length === 0) return false;
  if (lastSource === "gateway") return remoteWrite("decisions_cancel", { decision_id: id, note: String(note || "").slice(0, 500) });
  const args = ["cancel", id, "--note", String(note || "").slice(0, 2000)];
  return runAwask(args, spawnFn);
}

/**
 * STEER a card: send the raising session a work order instead of picking one of
 * its options. This is the verb that turns a card from a multiple-choice quiz
 * into a conversation -- "none of these; do X instead" -- and until 2026-09-08
 * the deck could answer and cancel but not steer, so every card whose right
 * answer was not on the card had to be retyped in a terminal (integration-map
 * gap 3). Same doctrine as answer/cancel: awask is the single WRITE
 * implementation, Desk stays a read-only consumer of the store.
 */
function steerCard(id, text, spawnFn = spawn) {
  if (typeof id !== "string" || id.length === 0) return false;
  const body = String(text || "").trim();
  if (!body) return false;
  // The gateway has no steer verb: steering writes the raising session's local
  // mailbox, which only the PC can reach. Say no rather than pretend.
  if (lastSource === "gateway") {
    lastRemoteError = "steer needs the fleet PC (the gateway has no steer verb)";
    return false;
  }
  // `awask steer <id> <text...>` -- the text is positional and variadic; pass it
  // as ONE argv element so a sentence is not re-split into flags.
  return runAwask(["steer", id, body.slice(0, 2000), "--via", "desk"], spawnFn);
}

/**
 * A launcher-sized snapshot of the open queue: the same order every other
 * surface uses (rankCards == the store's rank_key), flattened for a list that is
 * read on a keypress. Read-only; nothing here can answer or write.
 *
 * It prefers the watcher's cache (lastOpen) because walking a store that has
 * held thousands of answered cards, synchronously, on every Alt+Space keystroke
 * is what makes a launcher feel dead. `cards` is injectable for a caller that
 * already has the list.
 */
function listSnapshot({ dir = storeDir(), nowSec = Date.now() / 1000, cards } = {}) {
  const source = Array.isArray(cards) ? cards : lastOpen(dir);
  const staleAfter = staleAfterSeconds();
  return rankCards(source, nowSec).map((card, position) => ({
    id: card.id,
    title: card.title,
    summary: card.summary,
    kind: card.kind,
    urgency: card.urgency,
    createdAt: card.createdAt,
    deadline: card.deadline,
    defaultKey: card.defaultKey,
    needsYou: isNeedsYou(card),
    stale: nowSec - card.createdAt > staleAfter,
    // 0-based position in the ONE ranking, so a surface can say "N of M" without
    // ranking a second way.
    position,
    // `index` is 1-based: the number key the owner presses (1-9). The card's
    // own key travels beside it so an answer can always be sent as a key too.
    options: (Array.isArray(card.options) ? card.options : []).map((o, i) => ({
      index: i + 1,
      key: o.key,
      label: o.label,
      consequence: o.consequence,
      recommended: o.recommended === true,
    })),
  }));
}

/**
 * Answer card `id` with the Nth option (1-based), for the launcher's 1-9 keys.
 *
 * `awask answer` takes the option KEY, not an index, so the index is resolved
 * here against the card's own options and then answered through the exact same
 * path as answerCard(). That keeps awask the only writer (DCS001) and means a
 * number key and a click are one implementation.
 */
function answerCardIndex(id, index, { note = "", spawnFn = spawn, dir = storeDir(), cards } = {}) {
  if (typeof id !== "string" || id.length === 0) return false;
  const n = Number(index);
  if (!Number.isInteger(n) || n < 1) return false;
  const source = Array.isArray(cards) ? cards : lastOpen(dir);
  const card = source.find((c) => c.id === id);
  const option = card && Array.isArray(card.options) ? card.options[n - 1] : null;
  if (!option || typeof option.key !== "string") return false;
  return answerCard(id, option.key, note, spawnFn);
}

/**
 * The option the owner TYPED, as the card's own option. Exact key first, then
 * exact label, then the single label that starts with the text (2+ characters --
 * "n" is how you find a card, not how you answer it). Ambiguous text is null;
 * guessing which of Ack / Not-now "n" meant is how a card gets answered wrong.
 * The deck's answerByQuery (src/deck/inbox-view.ts) is the same rule.
 */
function optionFromText(options, text) {
  const want = String(text || "").trim().toLowerCase();
  if (!want) return null;
  const list = Array.isArray(options) ? options : [];
  const byKey = list.find((o) => String(o.key || "").toLowerCase() === want);
  if (byKey) return byKey;
  const byLabel = list.find((o) => String(o.label || "").toLowerCase() === want);
  if (byLabel) return byLabel;
  if (want.length < 2) return null;
  const prefixed = list.filter((o) => String(o.label || "").toLowerCase().startsWith(want));
  return prefixed.length === 1 ? prefixed[0] : null;
}

/** Answer a card with the option the owner typed (the launcher's free-text path). */
function answerCardText(id, text, { note = "", spawnFn = spawn, dir = storeDir(), cards } = {}) {
  if (typeof id !== "string" || id.length === 0) return false;
  const source = Array.isArray(cards) ? cards : lastOpen(dir);
  const card = source.find((c) => c.id === id);
  const option = card ? optionFromText(card.options, text) : null;
  if (!option || typeof option.key !== "string") return false;
  return answerCard(id, option.key, note, spawnFn);
}

// ── off-PC: the same store through the gateway (see the module header) ─────

/** How often a gateway-backed watcher re-reads: no fs.watch event exists for a
 *  card raised or answered on another machine, so keep this snappy (5 s) so cards
 *  answered on Windows PC dismiss cleanly on awnix0 without a 90 s voice timeout. */
const REMOTE_POLL_MS = 5_000;
// decisions_list defaults to 50; the PC queue has held 90+ open cards.
const REMOTE_LIST_LIMIT = 500;

let gatewayImpl = null; // test injection; null = gateway-mcp.cjs
function gateway() {
  return gatewayImpl || require("./gateway-mcp.cjs");
}

// Which side the watcher last read: "local" (the store directory) or "gateway".
// The write verbs follow it, so a card is answered where it was read.
let lastSource = "local";
let lastRemoteError = "";
// id -> the raw card the gateway returned, for callers that need more than the
// shaped card (the signed-approval route reads `kind`/facts off the raw card).
const remoteRaw = new Map();

function sourceSetting(env = process.env) {
  const v = String(env.AWDESK_DECISIONS_SOURCE || "auto").trim().toLowerCase();
  return v === "local" || v === "gateway" ? v : "auto";
}

/** Should this poll read through the gateway? Never throws; any doubt is local. */
async function useRemote() {
  const setting = sourceSetting();
  if (setting === "local") return false;
  if (setting === "gateway") return true;
  try {
    const g = gateway();
    if (!g.gatewayStatus().cloud || !g.bearer()) return false;
    return !(await g.primaryReachable());
  } catch {
    return false;
  }
}

/** Open cards via `decisions_list`. Throws on anything that is not a card list
 *  (a refusal, a Genesis error), so the caller falls back instead of showing
 *  an empty queue that is really an outage. */
async function scanRemote() {
  const g = gateway();
  const text = await g.callTool("decisions_list", { status: "open", limit: REMOTE_LIST_LIMIT });
  const parsed = g.parseMaybeJson(text);
  if (parsed && !Array.isArray(parsed) && parsed.error) {
    throw new Error(`decisions_list: ${g.errorText(parsed.error)}`);
  }
  const rows = Array.isArray(parsed) ? parsed : parsed && Array.isArray(parsed.decisions) ? parsed.decisions : null;
  if (!rows) throw new Error("decisions_list: not a card list");
  const cards = [];
  const raws = new Map();
  for (const raw of rows) {
    const card = cardFromRaw(raw);
    if (!card) continue;
    cards.push(card);
    raws.set(card.id, raw);
  }
  remoteRaw.clear();
  for (const [id, raw] of raws) remoteRaw.set(id, raw);
  const ranked = rankCards(cards);
  const ids = ranked.map((c) => c.id).sort().join(",");
  return { signature: `gateway:${ranked.length}:${ids}`, cards: ranked };
}

/** The raw card the gateway last returned for `id`, or null (local mode). */
function rawCard(id) {
  return lastSource === "gateway" ? remoteRaw.get(id) || null : null;
}

/** Where the watcher is reading and why the last gateway step failed. */
function sourceStatus() {
  return { source: lastSource, setting: sourceSetting(), lastRemoteError };
}

let remoteWriteHook = null; // the watcher's "re-read now", set while it runs

/** Fire one gateway write. Same contract as runAwask: true = sent (the store
 *  decides; the next read shows the effect), false = refused before sending. */
function remoteWrite(tool, args) {
  try {
    void gateway().callTool(tool, args)
      .then((text) => {
        const parsed = gateway().parseMaybeJson(text);
        lastRemoteError = parsed && parsed.error ? `${tool}: ${gateway().errorText(parsed.error)}` : "";
      })
      .catch((error) => {
        lastRemoteError = `${tool}: ${String((error && error.message) || error).slice(0, 200)}`;
      })
      .finally(() => {
        if (remoteWriteHook) remoteWriteHook();
      });
    return true;
  } catch {
    return false;
  }
}

function answerRemote(id, choice, note) {
  // A destructive card is approved only by a SIGNED answer (signed-approval.cjs).
  // decisions_answer is unsigned, so it may carry a decline but never an approve:
  // main routes those to the approval window using rawCard().
  try {
    const { answerRoute } = require("./signed-approval.cjs");
    if (answerRoute(remoteRaw.get(id) || null, choice) === "window") {
      lastRemoteError = `${id}: a signed approval cannot go through decisions_answer`;
      return false;
    }
  } catch {
    return false; // cannot judge the card: refuse rather than answer unsigned
  }
  const args = { decision_id: id, choice, via: "desk" };
  if (note) args.note = String(note).slice(0, 1000);
  return remoteWrite("decisions_answer", args);
}

/**
 * The store, read WITHOUT blocking the event loop.
 *
 * Answered cards are never removed from the directory: measured 2026-09-18 it
 * held 2,788 files, the 15 s watcher `statSync`ed every one (903 ms of blocked
 * main process per 25 s, scripts/main-profile.cjs) and every change -- and every
 * /decisions request -- `readFileSync`ed and parsed all of them (1.4-3.6 s
 * blocks on /health.stage.mainLag; the perf gate's first MCP call was reset).
 *
 * `scanAsync` stats in bounded batches and re-reads ONLY files whose
 * (mtimeNs, size) moved; `cache` carries the parsed result between scans.
 * Returns the same signature token as `signature()` plus the open cards.
 */
async function scanAsync(dir = storeDir(), cache = new Map(), fsp = fs.promises, batch = 64) {
  let entries;
  try {
    entries = await fsp.readdir(dir);
  } catch {
    return { signature: "unreadable", cards: [] };
  }
  const names = entries.filter(isCardFile);
  let count = 0;
  let newest = 0n;
  let total = 0;
  const seen = new Set();
  for (let i = 0; i < names.length; i += batch) {
    await Promise.all(
      names.slice(i, i + batch).map(async (name) => {
        let info;
        try {
          info = await fsp.stat(path.join(dir, name), { bigint: true });
        } catch {
          return;
        }
        count += 1;
        total += Number(info.size);
        if (info.mtimeNs > newest) newest = info.mtimeNs;
        seen.add(name);
        const stamp = `${info.mtimeNs}:${info.size}`;
        const hit = cache.get(name);
        if (hit && hit.stamp === stamp) return;
        let card;
        try {
          card = cardFromRaw(JSON.parse(await fsp.readFile(path.join(dir, name), "utf8")));
        } catch {
          return; // half-written: leave it uncached so the next scan retries
        }
        cache.set(name, { stamp, card });
      }),
    );
  }
  for (const name of [...cache.keys()]) if (!seen.has(name)) cache.delete(name);
  const cards = rankCards([...cache.values()].map((v) => v.card));
  return { signature: `${count}:${newest}:${total}`, cards };
}

// ── the bridge's /decisions = the daemon's list (one count, every surface) ──
//
// Measured 2026-10-14: the bridge said 41 open while the harness daemon said
// 30 -- the daemon EXPIRES due cards as it lists them, the file reader below
// does not. The bridge therefore proxies the daemon and reads the files only
// when the daemon cannot answer, saying so (`stale: true`).
const DAEMON_READ_TIMEOUT_MS = 2500;

function daemonBase(env = process.env) {
  const host = String(env.AITHER_HARNESS_HOST || "").trim() || "127.0.0.1";
  const port = String(env.AITHER_HARNESS_PORT || "").trim() || "8362";
  return `http://${host}:${port}`;
}

/** GET <daemon>/decisions?status=open -> ranked shaped cards. Throws on anything else. */
async function fetchDaemonOpen({
  fetchFn = globalThis.fetch,
  base = daemonBase(),
  token = null,
  timeoutMs = DAEMON_READ_TIMEOUT_MS,
} = {}) {
  if (!token) {
    try { token = require("./bridge-server.cjs").readBridgeToken(); } catch { token = null; }
  }
  if (!token) throw new Error("no harness token");
  if (typeof fetchFn !== "function") throw new Error("no fetch");
  const response = await fetchFn(`${base}/decisions?status=open`, {
    method: "GET",
    headers: { Authorization: `Bearer ${token}`, accept: "application/json" },
    signal: AbortSignal.timeout(timeoutMs),
  });
  const status = Number(response && response.status) || 0;
  if (status < 200 || status >= 300) throw new Error(`daemon HTTP ${status}`);
  const payload = await response.json();
  const rows = payload && Array.isArray(payload.decisions) ? payload.decisions : null;
  if (!rows) throw new Error("daemon answered no card list");
  return rankCards(rows.map(cardFromRaw));
}

/**
 * THE number: how many open cards are waiting on the owner. The tray, the fairy badge,
 * the Inbox header and (through the bridge's `waiting`) the AitherOS taskbar bell all
 * read this one function; `count` is every open card, reports included, and is not a
 * "waiting" number anywhere a person reads it. Owner 2026-11-16: bell 22, fairy 40,
 * launcher fairy 39 -- three answers to one question.
 */
function waitingCount(cards, patterns, ended = null) {
  try {
    return partitionCards(cards, { patterns, ended }).decisions.length;
  } catch {
    return actionableCount(cards, patterns);
  }
}

/**
 * The queue as the bridge serves it: the daemon's list when it answers
 * (`source: "daemon"`), else the watcher's local read labelled `stale: true`
 * with the reason. Never throws.
 */
async function bridgeQueue({ fetchOpen = fetchDaemonOpen, localOpen = () => lastOpen(), endedOf = () => null } = {}) {
  const endedSet = (cards) => { try { return endedOf(cards) || null; } catch { return null; } };
  try {
    const decisions = await fetchOpen();
    const ended = endedSet(decisions);
    return {
      decisions, count: decisions.length, waiting: waitingCount(decisions, undefined, ended),
      endedSessions: ended ? ended.size : 0, source: "daemon", stale: false,
    };
  } catch (error) {
    let decisions;
    try { decisions = rankCards(localOpen()); } catch { decisions = []; }
    return {
      decisions,
      count: decisions.length,
      waiting: waitingCount(decisions, undefined, endedSet(decisions)),
      endedSessions: (endedSet(decisions) || { size: 0 }).size,
      source: "local",
      stale: true,
      error: String((error && error.message) || error).slice(0, 200),
    };
  }
}

/** GET /needs-you: bridgeQueue narrowed to the needs-you cards (snoozes removed). */
async function bridgeNeedsYou({ snoozed = null, ...queueOpts } = {}) {
  const queue = await bridgeQueue(queueOpts);
  let ended = null;
  try { ended = (queueOpts.endedOf && queueOpts.endedOf(queue.decisions)) || null; } catch { /* count them all */ }
  const list = partitionCards(queue.decisions, { snoozed, ended }).needsYou;
  return { ...queue, decisions: list, count: list.length };
}

// What the watcher last saw -- the answer for synchronous readers (the bridge's
// /decisions, the deck state) that must not walk the store themselves.
let lastOpenCards = null;
function lastOpen(dir = storeDir()) {
  // The cache is the OWNER store's (local or via the gateway); a caller reading
  // any other directory (tests, a scratch store) must not be handed it.
  return dir === storeDir() && lastOpenCards ? lastOpenCards : listOpen(dir);
}

/** fs.watch fires a burst of events per write (tmp create, rename, ...); one scan
 *  per burst is enough, and the signature diff makes an extra scan harmless. */
const WATCH_DEBOUNCE_MS = 300;

/** The FALLBACK poll cadence. fs.watch is the primary mechanism (a card must be on
 *  the owner's screen within ~a second of the write, not up to 15 s later — the
 *  awask Tk window it replaces appeared instantly, and a desk that is slower reads
 *  as "the desk never showed it"). The interval stays as the safety net for a
 *  directory fs.watch cannot watch (a network mount, a watcher error). */
const WATCH_FALLBACK_MS = 30_000;

/**
 * Watch the store; call onChange(cards) when the signature moves (and once at
 * start). Primary mechanism: `fs.watch` on the directory with a ~300 ms
 * debounce; fallback: a 30 s interval, used automatically when the OS watcher
 * cannot be created (or dies) and whenever the injected interval is ticked by
 * hand in tests. A poll never stacks (the `running` guard) and a quiet poll
 * never fires onChange (the signature diff). Injectable pieces for tests.
 * Returns a stop function that closes both mechanisms.
 */
function watch({
  intervalMs = WATCH_FALLBACK_MS,
  onChange,
  dir = storeDir(),
  setIntervalFn = setInterval,
  clearIntervalFn = clearInterval,
  scanFn = scanAsync,
  watchFn = fs.watch,
  setTimeoutFn = setTimeout,
  clearTimeoutFn = clearTimeout,
  // Off-PC reads apply to the OWNER's store only: a watcher on any other
  // directory (tests, a scratch store) never reaches for the gateway.
  useRemoteFn = dir === storeDir() ? useRemote : async () => false,
  remoteScanFn = scanRemote,
  remotePollMs = REMOTE_POLL_MS,
} = {}) {
  if (typeof onChange !== "function") throw new TypeError("watch requires onChange");
  let lastSig = null;
  let running = false;
  let stopped = false;
  let remoteTimer = null;
  const cache = new Map();
  const scheduleRemote = () => {
    if (stopped || remoteTimer) return;
    remoteTimer = setTimeoutFn(() => {
      remoteTimer = null;
      void poll();
    }, remotePollMs);
    if (remoteTimer && typeof remoteTimer.unref === "function") remoteTimer.unref();
  };
  const read = async () => {
    let remote;
    try { remote = await useRemoteFn(); } catch { remote = false; }
    if (remote) {
      try {
        const result = await remoteScanFn();
        lastSource = "gateway";
        lastRemoteError = "";
        return result;
      } catch (error) {
        lastRemoteError = String((error && error.message) || error).slice(0, 200);
      }
    }
    const local = await scanFn(dir, cache);
    // A laptop's store is empty (or absent; the heartbeat creates the directory):
    // one failed gateway read must not blank a queue the gateway showed a moment
    // ago. Keep it; the next poll retries. sourceStatus() carries the error.
    if (remote && local.cards.length === 0 && lastSource === "gateway" && lastOpenCards) {
      return { signature: lastSig, cards: lastOpenCards };
    }
    lastSource = "local";
    return local;
  };
  const poll = async () => {
    if (running) return; // a slow disk must not stack scans
    running = true;
    try {
      const { signature: sig, cards } = await read();
      if (lastSource === "gateway") scheduleRemote();
      if (dir === storeDir() || lastSource === "gateway") lastOpenCards = cards;
      if (sig === lastSig) return;
      lastSig = sig;
      try {
        onChange(cards);
      } catch {
        /* a bad consumer must not kill the watcher */
      }
    } finally {
      running = false;
    }
  };
  void poll();
  const handle = setIntervalFn(() => poll(), intervalMs);
  // The OS watcher. `persistent: false` so a watcher never holds the process
  // open (tests, and a quit that is already in flight). Creation can throw
  // (missing dir, unsupported FS) and the watcher can error later (the dir
  // vanished); both fall back to the interval, which is why it stays.
  let watcher = null;
  let debounce = null;
  const onFsEvent = (_eventType, filename) => {
    // Ignore non-card writes like `.desk-alive` (touched every 20 s) so the heartbeat
    // never triggers a 2,000+ file stat scan across the decisions directory.
    if (filename && !isCardFile(String(filename))) return;
    if (debounce) clearTimeoutFn(debounce);
    debounce = setTimeoutFn(() => {
      debounce = null;
      void poll();
    }, WATCH_DEBOUNCE_MS);
    if (debounce && typeof debounce.unref === "function") debounce.unref();
  };
  try {
    watcher = watchFn(dir, { persistent: false }, onFsEvent);
    if (watcher && typeof watcher.on === "function") {
      watcher.on("error", () => {
        try { watcher.close(); } catch { /* already gone */ }
        watcher = null;
      });
    }
  } catch {
    watcher = null; // no OS watcher here: the interval carries the watch alone
  }
  // A gateway write re-reads at once, so the answered card leaves the pane
  // without waiting out REMOTE_POLL_MS.
  remoteWriteHook = () => { if (!stopped) void poll(); };
  return () => {
    stopped = true;
    remoteWriteHook = null;
    clearIntervalFn(handle);
    if (debounce) clearTimeoutFn(debounce);
    if (remoteTimer) clearTimeoutFn(remoteTimer);
    if (watcher) {
      try { watcher.close(); } catch { /* already gone */ }
      watcher = null;
    }
  };
}

// ── the desk's liveness heartbeat ───────────────────────────────────────────
//
// awask reads this file (adk.decisions.notify.desk_alive) before it spawns its
// own Tk card window: while the desk is up, the card is the DESK's to surface
// — the owner's words (2026-10-05): the notifications "need to actually come up
// in awdesk … not a separate thing". The MTIME is the signal: the file's
// content is informational, and a killed app leaves the file behind, so a
// heartbeat nobody is refreshing must read as dead (awask's staleness window is
// 90 s against this 20 s beat).
const DESK_ALIVE_FILENAME = ".desk-alive";
const HEARTBEAT_MS = 20_000;

/**
 * Write <store>/.desk-alive now and every `intervalMs`, until stop(). The beat
 * is UNREF'D (it must never hold the app open) and every failure is swallowed —
 * a heartbeat that cannot be written must not take the desk down; the cost is
 * only that awask falls back to its own Tk window.
 *
 * `claim()` (2026-11-08): returns {attention: "fairy"} while the fairy carries the
 * cards (it is on screen and its nudge loop runs -- orb-window ownsAttention), else
 * null. awask (adk.decisions.notify.desk_attention_claim) skips its Tk window ONLY
 * on a FRESH beat that carries the claim, so a dead desk or a hidden fairy brings
 * the window back: the claim is re-judged on every beat, never cached.
 */
function heartbeatBody(claim) {
  const body = { pid: process.pid, at: new Date().toISOString() };
  let extra;
  try { extra = typeof claim === "function" ? claim() : null; } catch { extra = null; }
  if (extra && typeof extra.attention === "string" && /^[a-z]{1,24}$/.test(extra.attention)) {
    body.attention = extra.attention;
  }
  return body;
}

function startHeartbeat({ dir = storeDir(), intervalMs = HEARTBEAT_MS, setIntervalFn = setInterval, clearIntervalFn = clearInterval, claim = null } = {}) {
  const beatPath = path.join(dir, DESK_ALIVE_FILENAME);
  const beat = () => {
    try {
      fs.mkdirSync(dir, { recursive: true });
      fs.writeFileSync(beatPath, JSON.stringify(heartbeatBody(claim)));
    } catch {
      /* best-effort: see above */
    }
  };
  beat();
  const handle = setIntervalFn(beat, intervalMs);
  if (handle && typeof handle.unref === "function") handle.unref();
  return () => {
    clearIntervalFn(handle);
    // Best-effort cleanup on quit: awask goes back to its own window the moment
    // this lands, instead of waiting out the staleness window.
    try { fs.rmSync(beatPath, { force: true }); } catch { /* best-effort */ }
  };
}

module.exports = {
  signedApproval,
  needsSignedAnswer,
  readCardRaw,
  lastSignedHandoff: () => lastSignedHandoff,
  setSignedAnswerOpener: (fn) => { openSignedAnswer = fn; },
  storeDir,
  signature,
  listOpen,
  listSnapshot,
  lastOpen,
  scanAsync,
  RANK_RULES,
  isNeedsYou,
  hasAutoDefault,
  isNoopSuggestion,
  isSelfAnswering,
  suggestedLabel,
  rankKey,
  rankCards,
  partitionCards,
  fetchDaemonOpen,
  bridgeQueue,
  waitingCount,
  bridgeNeedsYou,
  cardFromRaw,
  subjectFromRaw,
  SUBJECT_RE,
  triageCard,
  actionableCount,
  setWindowRouter,
  openQueueWindow,
  openCardWindow,
  answerCard,
  answerCardIndex,
  answerCardText,
  optionFromText,
  cancelCard,
  steerCard,
  watch,
  startHeartbeat,
  heartbeatBody,
  rawCard,
  scanRemote,
  sourceStatus,
  REMOTE_POLL_MS,
  _setGatewayForTests(g) {
    gatewayImpl = g || null;
    lastSource = "local";
    lastRemoteError = "";
    remoteRaw.clear();
  },
};
