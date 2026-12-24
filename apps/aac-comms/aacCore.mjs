/**
 * AitherAAC — Pure Deterministic AAC Board & Accessibility Core Engine
 * Zero DOM dependencies. Runs identically in browsers, Service Workers, and Node.js.
 *
 * Design foundations:
 *  - LAMP / Core-First Motor-Planning Stability (core words stay in fixed grid slots across categories)
 *  - Fitzgerald Key semantic color roles (Pronoun, Verb, Descriptor, Noun/Category, Social, Urgent)
 *  - Adaptive grid presets (2x2, 3x3, 4x4, 6x4) + Quick-Speak & Sentence-Strip modes
 *  - 1-Switch auto-scan & 2-Switch manual step/select state machine
 *  - Eyes-Only / Head / Mouth accessibility engine (dwell ring, involuntary blink rejection,
 *    wink/mouth/nod selection, hands-free Pause/Rest corner lock)
 *  - Strict schema-validated JSON import/export with URL sanitization (zero cloud lock-in)
 */

export const SCHEMA_VERSION = 1;
export const PAUSE_TARGET_ID = "__pause_rest__";
export const HOME_CATEGORY_ID = "home";

export const FITZGERALD_ROLES = Object.freeze({
  pronoun: {
    id: "pronoun",
    label: "People / Pronouns",
    colorName: "Yellow",
    accent: "#facc15",
    pastelBg: "#fef9c3",
    darkBg: "#2e2812",
  },
  verb: {
    id: "verb",
    label: "Verbs / Actions",
    colorName: "Green",
    accent: "#4ade80",
    pastelBg: "#dcfce7",
    darkBg: "#112b1f",
  },
  descriptor: {
    id: "descriptor",
    label: "Feelings / Descriptors",
    colorName: "Blue",
    accent: "#60a5fa",
    pastelBg: "#dbeafe",
    darkBg: "#13243b",
  },
  noun: {
    id: "noun",
    label: "Nouns / Things",
    colorName: "Orange",
    accent: "#fb923c",
    pastelBg: "#ffedd5",
    darkBg: "#332013",
  },
  category: {
    id: "category",
    label: "Category Folders",
    colorName: "Orange",
    accent: "#f97316",
    pastelBg: "#fed7aa",
    darkBg: "#381f10",
  },
  social: {
    id: "social",
    label: "Social / Polite",
    colorName: "Pink",
    accent: "#f472b6",
    pastelBg: "#fce7f3",
    darkBg: "#331729",
  },
  urgent: {
    id: "urgent",
    label: "Urgent / Safety",
    colorName: "Red",
    accent: "#f87171",
    pastelBg: "#fee2e2",
    darkBg: "#3b1418",
  },
});

export const VALID_ROLES = new Set(Object.keys(FITZGERALD_ROLES));

export const THEMES = Object.freeze({
  "calm-dark": { id: "calm-dark", label: "Calm Dark" },
  "soft-pastel": { id: "soft-pastel", label: "Soft Pastel" },
  "cvi-high-contrast": { id: "cvi-high-contrast", label: "High-Contrast CVI" },
});

export const GRID_PRESETS = Object.freeze({
  "2x2": { id: "2x2", label: "2×2 Early", cols: 2, rows: 2, capacity: 4, fixedCoreCount: 2 },
  "3x3": { id: "3x3", label: "3×3 Starter", cols: 3, rows: 3, capacity: 9, fixedCoreCount: 4 },
  "4x4": { id: "4x4", label: "4×4 Standard", cols: 4, rows: 4, capacity: 16, fixedCoreCount: 10 },
  "6x4": { id: "6x4", label: "6×4 Rich", cols: 6, rows: 4, capacity: 24, fixedCoreCount: 10 },
});

export const DEFAULT_URGENT_STRIP = Object.freeze([
  { id: "urgent-help", label: "HELP", speakText: "I need help please!", emoji: "🆘", role: "urgent", urgent: true },
  { id: "urgent-stop", label: "STOP", speakText: "Stop please!", emoji: "🛑", role: "urgent", urgent: true },
  { id: "urgent-hurt", label: "HURT", speakText: "Something hurts.", emoji: "🩹", role: "urgent", urgent: true },
  { id: "urgent-bathroom", label: "BATHROOM", speakText: "I need the bathroom.", emoji: "🚻", role: "urgent", urgent: true },
  { id: "urgent-break", label: "BREAK", speakText: "I need a break.", emoji: "🫧", role: "urgent", urgent: true },
]);

/**
 * Fixed motor-planning core words.
 * `coreSlot` (0..9) guarantees each core word stays at the exact same grid index
 * across every category switch and page so muscle memory develops automatically.
 */
export const DEFAULT_CORE_TILES = Object.freeze([
  { id: "core-i", coreSlot: 0, label: "I", speakText: "I", emoji: "🙋", role: "pronoun", core: true },
  { id: "core-want", coreSlot: 1, label: "want", speakText: "want", emoji: "🤲", role: "verb", core: true },
  { id: "core-more", coreSlot: 2, label: "more", speakText: "more", emoji: "➕", role: "descriptor", core: true },
  { id: "core-help", coreSlot: 3, label: "help", speakText: "help", emoji: "🤝", role: "verb", core: true },
  { id: "core-stop", coreSlot: 4, label: "stop", speakText: "stop", emoji: "✋", role: "verb", core: true },
  { id: "core-yes", coreSlot: 5, label: "yes", speakText: "yes", emoji: "✅", role: "social", core: true },
  { id: "core-no", coreSlot: 6, label: "no", speakText: "no", emoji: "❌", role: "social", core: true },
  { id: "core-go", coreSlot: 7, label: "go", speakText: "go", emoji: "🟢", role: "verb", core: true },
  { id: "core-like", coreSlot: 8, label: "like", speakText: "like", emoji: "❤️", role: "verb", core: true },
  { id: "core-all-done", coreSlot: 9, label: "all done", speakText: "all done", emoji: "🏁", role: "descriptor", core: true },
]);

export const DEFAULT_CATEGORIES = Object.freeze([
  { id: "food", label: "Food & Drink", emoji: "🍎", role: "category" },
  { id: "feelings", label: "Feelings", emoji: "💛", role: "category" },
  { id: "people", label: "People", emoji: "👨‍👩‍👧", role: "category" },
  { id: "play", label: "Play & Fun", emoji: "🧸", role: "category" },
  { id: "places", label: "Places", emoji: "🏠", role: "category" },
  { id: "social", label: "Social", emoji: "👋", role: "category" },
]);

export const DEFAULT_FRINGE_TILES = Object.freeze([
  // Food & Drink
  { id: "food-water", categoryId: "food", label: "water", speakText: "water", emoji: "💧", role: "noun" },
  { id: "food-milk", categoryId: "food", label: "milk", speakText: "milk", emoji: "🥛", role: "noun" },
  { id: "food-juice", categoryId: "food", label: "juice", speakText: "juice", emoji: "🧃", role: "noun" },
  { id: "food-eat", categoryId: "food", label: "eat", speakText: "eat", emoji: "🍽️", role: "verb" },
  { id: "food-snack", categoryId: "food", label: "snack", speakText: "snack", emoji: "🥨", role: "noun" },
  { id: "food-apple", categoryId: "food", label: "apple", speakText: "apple", emoji: "🍎", role: "noun" },
  { id: "food-banana", categoryId: "food", label: "banana", speakText: "banana", emoji: "🍌", role: "noun" },
  { id: "food-pizza", categoryId: "food", label: "pizza", speakText: "pizza", emoji: "🍕", role: "noun" },
  { id: "food-cookie", categoryId: "food", label: "cookie", speakText: "cookie", emoji: "🍪", role: "noun" },
  { id: "food-hungry", categoryId: "food", label: "hungry", speakText: "hungry", emoji: "😋", role: "descriptor" },
  { id: "food-thirsty", categoryId: "food", label: "thirsty", speakText: "thirsty", emoji: "🥤", role: "descriptor" },
  { id: "food-hot", categoryId: "food", label: "hot", speakText: "hot", emoji: "🔥", role: "descriptor" },
  { id: "food-cold", categoryId: "food", label: "cold", speakText: "cold", emoji: "❄️", role: "descriptor" },

  // Feelings
  { id: "feel-happy", categoryId: "feelings", label: "happy", speakText: "happy", emoji: "😊", role: "descriptor" },
  { id: "feel-sad", categoryId: "feelings", label: "sad", speakText: "sad", emoji: "😢", role: "descriptor" },
  { id: "feel-mad", categoryId: "feelings", label: "mad", speakText: "mad", emoji: "😠", role: "descriptor" },
  { id: "feel-scared", categoryId: "feelings", label: "scared", speakText: "scared", emoji: "😨", role: "descriptor" },
  { id: "feel-tired", categoryId: "feelings", label: "tired", speakText: "tired", emoji: "😴", role: "descriptor" },
  { id: "feel-sick", categoryId: "feelings", label: "sick", speakText: "sick", emoji: "🤒", role: "descriptor" },
  { id: "feel-calm", categoryId: "feelings", label: "calm", speakText: "calm", emoji: "😌", role: "descriptor" },
  { id: "feel-excited", categoryId: "feelings", label: "excited", speakText: "excited", emoji: "🤩", role: "descriptor" },
  { id: "feel-loud", categoryId: "feelings", label: "too loud", speakText: "too loud", emoji: "🔊", role: "descriptor" },
  { id: "feel-quiet", categoryId: "feelings", label: "quiet", speakText: "quiet", emoji: "🤫", role: "descriptor" },
  { id: "feel-hug", categoryId: "feelings", label: "hug", speakText: "a hug", emoji: "🫂", role: "social" },

  // People
  { id: "ppl-mom", categoryId: "people", label: "Mom", speakText: "Mom", emoji: "👩", role: "pronoun" },
  { id: "ppl-dad", categoryId: "people", label: "Dad", speakText: "Dad", emoji: "👨", role: "pronoun" },
  { id: "ppl-teacher", categoryId: "people", label: "teacher", speakText: "teacher", emoji: "🧑‍🏫", role: "pronoun" },
  { id: "ppl-friend", categoryId: "people", label: "friend", speakText: "friend", emoji: "🧒", role: "pronoun" },
  { id: "ppl-sister", categoryId: "people", label: "sister", speakText: "sister", emoji: "👧", role: "pronoun" },
  { id: "ppl-brother", categoryId: "people", label: "brother", speakText: "brother", emoji: "👦", role: "pronoun" },
  { id: "ppl-you", categoryId: "people", label: "you", speakText: "you", emoji: "👉", role: "pronoun" },
  { id: "ppl-we", categoryId: "people", label: "we", speakText: "we", emoji: "🫶", role: "pronoun" },
  { id: "ppl-doctor", categoryId: "people", label: "doctor", speakText: "doctor", emoji: "🩺", role: "pronoun" },

  // Play & Fun
  { id: "play-play", categoryId: "play", label: "play", speakText: "play", emoji: "🎮", role: "verb" },
  { id: "play-music", categoryId: "play", label: "music", speakText: "music", emoji: "🎵", role: "noun" },
  { id: "play-book", categoryId: "play", label: "book", speakText: "book", emoji: "📖", role: "noun" },
  { id: "play-ball", categoryId: "play", label: "ball", speakText: "ball", emoji: "⚽", role: "noun" },
  { id: "play-bubbles", categoryId: "play", label: "bubbles", speakText: "bubbles", emoji: "🫧", role: "noun" },
  { id: "play-swing", categoryId: "play", label: "swing", speakText: "swing", emoji: "🛝", role: "noun" },
  { id: "play-draw", categoryId: "play", label: "draw", speakText: "draw", emoji: "🖍️", role: "verb" },
  { id: "play-tablet", categoryId: "play", label: "tablet", speakText: "tablet", emoji: "📱", role: "noun" },
  { id: "play-my-turn", categoryId: "play", label: "my turn", speakText: "my turn", emoji: "☝️", role: "social" },
  { id: "play-again", categoryId: "play", label: "again", speakText: "again", emoji: "🔁", role: "descriptor" },

  // Places
  { id: "place-home", categoryId: "places", label: "home", speakText: "home", emoji: "🏠", role: "noun" },
  { id: "place-school", categoryId: "places", label: "school", speakText: "school", emoji: "🏫", role: "noun" },
  { id: "place-park", categoryId: "places", label: "park", speakText: "park", emoji: "🌳", role: "noun" },
  { id: "place-outside", categoryId: "places", label: "outside", speakText: "outside", emoji: "☀️", role: "noun" },
  { id: "place-car", categoryId: "places", label: "car", speakText: "car", emoji: "🚗", role: "noun" },
  { id: "place-bed", categoryId: "places", label: "bed", speakText: "bed", emoji: "🛏️", role: "noun" },
  { id: "place-kitchen", categoryId: "places", label: "kitchen", speakText: "kitchen", emoji: "🍳", role: "noun" },
  { id: "place-room", categoryId: "places", label: "my room", speakText: "my room", emoji: "🚪", role: "noun" },

  // Social
  { id: "soc-hi", categoryId: "social", label: "hi", speakText: "hi!", emoji: "👋", role: "social" },
  { id: "soc-bye", categoryId: "social", label: "bye", speakText: "bye!", emoji: "🙋", role: "social" },
  { id: "soc-please", categoryId: "social", label: "please", speakText: "please", emoji: "🙏", role: "social" },
  { id: "soc-thank-you", categoryId: "social", label: "thank you", speakText: "thank you", emoji: "💖", role: "social" },
  { id: "soc-sorry", categoryId: "social", label: "sorry", speakText: "I am sorry", emoji: "🤍", role: "social" },
  { id: "soc-wait", categoryId: "social", label: "wait", speakText: "wait please", emoji: "⏳", role: "verb" },
  { id: "soc-look", categoryId: "social", label: "look", speakText: "look!", emoji: "👀", role: "verb" },
  { id: "soc-love-you", categoryId: "social", label: "love you", speakText: "I love you", emoji: "🥰", role: "social" },
]);

export const DEFAULT_SETTINGS = Object.freeze({
  gridSize: "6x4",
  theme: "calm-dark",
  speakMode: "sentence", // "sentence" | "quick"
  speakWordOnTap: true,
  accessMode: "touch", // "touch" | "1-switch" | "2-switch" | "eye"
  touchHoldMs: 0, // 0..600 ms hold-to-select for tremor protection
  touchDebounceMs: 220,
  scanIntervalMs: 1400, // 500..3500 ms
  maxColLoops: 2,
  dwellMs: 900, // 400..2000 ms
  pauseDwellMs: 1000,
  winkSelectEnabled: true,
  mouthSelectEnabled: true,
  nodSelectEnabled: false,
  voiceName: "",
  speechRate: 0.95,
  speechPitch: 1.05,
  aitherVoiceUrl: "",
  caregiverPin: "", // empty = 3-second hold unlock; 4 digits = PIN unlock
  caregiverHoldMs: 3000,
});

function deepClone(obj) {
  return JSON.parse(JSON.stringify(obj));
}

export function clamp(val, min, max) {
  const n = Number(val);
  if (!Number.isFinite(n)) return min;
  return Math.max(min, Math.min(max, n));
}

export function sanitizeText(value, maxLen = 80) {
  if (typeof value !== "string") return "";
  return value.replace(/[\u0000-\u001f\u007f]/g, "").trim().slice(0, maxLen);
}

/**
 * Allows only safe local data URLs for images/audio (blocks javascript:, data:text/html, remote trackers).
 */
export function sanitizeMediaUrl(url, kind = "image") {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (!trimmed) return "";
  if (kind === "image") {
    if (/^data:image\/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(trimmed)) {
      return trimmed.slice(0, 600_000);
    }
    return "";
  }
  if (kind === "audio") {
    if (/^data:audio\/(webm|ogg|mp4|mpeg|wav|mp3)(;codecs=[A-Za-z0-9._-]+)?;base64,[A-Za-z0-9+/=]+$/i.test(trimmed)) {
      return trimmed.slice(0, 2_000_000);
    }
    return "";
  }
  return "";
}

export function sanitizeLocalEndpoint(url) {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (!trimmed) return "";
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    const h = parsed.hostname;
    const isLocal =
      h === "localhost" ||
      h === "127.0.0.1" ||
      h === "::1" ||
      h.startsWith("192.168.") ||
      h.startsWith("10.") ||
      /^172\.(1[6-9]|2\d|3[01])\./.test(h);
    return isLocal ? parsed.toString() : "";
  } catch {
    return "";
  }
}

export function createDefaultBoard() {
  return {
    schemaVersion: SCHEMA_VERSION,
    id: "aither-aac-default",
    name: "My Voice Board",
    updatedAt: new Date().toISOString(),
    settings: deepClone(DEFAULT_SETTINGS),
    urgentStrip: deepClone(DEFAULT_URGENT_STRIP),
    coreTiles: deepClone(DEFAULT_CORE_TILES),
    categories: deepClone(DEFAULT_CATEGORIES),
    fringeTiles: deepClone(DEFAULT_FRINGE_TILES),
  };
}

/**
 * Returns the exact grid preset specification for a grid size string.
 */
export function getGridPreset(gridSize) {
  return GRID_PRESETS[gridSize] || GRID_PRESETS["6x4"];
}

/**
 * Builds the deterministic motor-planning grid for the active category & grid size.
 *
 * Motor-Planning Invariant:
 *   Every core tile whose `coreSlot < preset.fixedCoreCount` is placed at EXACT
 *   index `coreSlot` (row = floor(slot/cols), col = slot % cols) regardless of
 *   which category or page is active. Hidden core tiles keep their slot blank
 *   ("masking" in LAMP/AAC therapy) so neighboring words NEVER shift!
 */
export function buildBoardGrid(
  board,
  { categoryId = HOME_CATEGORY_ID, gridSize = null, page = 0, includeHidden = false } = {}
) {
  const effectiveGrid = gridSize || board?.settings?.gridSize || "6x4";
  const preset = getGridPreset(effectiveGrid);
  const cells = new Array(preset.capacity).fill(null);

  const coreTiles = Array.isArray(board?.coreTiles) ? board.coreTiles : [];
  for (const tile of coreTiles) {
    const slot = Number.isInteger(tile.coreSlot) ? tile.coreSlot : -1;
    if (slot < 0 || slot >= preset.fixedCoreCount || slot >= preset.capacity) continue;
    if (tile.hidden && !includeHidden) {
      // Masking: preserve empty space so other core words NEVER shift slots
      cells[slot] = {
        id: `masked-${tile.id}`,
        masked: true,
        core: true,
        coreSlot: slot,
        label: "",
        role: tile.role || "noun",
      };
      continue;
    }
    cells[slot] = { ...tile, core: true, coreSlot: slot };
  }

  const dynamicStart = preset.fixedCoreCount;
  const dynamicSlots = Math.max(0, preset.capacity - dynamicStart);

  const isHome = !categoryId || categoryId === HOME_CATEGORY_ID;
  let items = [];

  if (isHome) {
    const categories = Array.isArray(board?.categories) ? board.categories : [];
    items = categories
      .filter((c) => includeHidden || !c.hidden)
      .map((cat) => ({
        id: `cat-${cat.id}`,
        isCategory: true,
        targetCategoryId: cat.id,
        label: cat.label,
        speakText: "",
        emoji: cat.emoji || "📁",
        photoUrl: cat.photoUrl || "",
        role: "category",
        hidden: Boolean(cat.hidden),
      }));
  } else {
    const fringe = Array.isArray(board?.fringeTiles) ? board.fringeTiles : [];
    items = fringe
      .filter((t) => t.categoryId === categoryId && (includeHidden || !t.hidden))
      .map((t) => ({ ...t, core: false }));
  }

  // Reserve slot `dynamicStart` for Home button when inside a category
  let navPrefix = [];
  if (!isHome && dynamicSlots > 0) {
    navPrefix.push({
      id: "nav-home",
      isNavHome: true,
      label: "Home",
      speakText: "",
      emoji: "⬅️",
      role: "category",
    });
  }

  const slotsForContent = Math.max(0, dynamicSlots - navPrefix.length);
  let totalPages = 1;
  let pageSlice = items;

  if (slotsForContent > 0 && items.length > slotsForContent) {
    // Reserve 1 slot for Next Page toggle when paginated
    const perPage = Math.max(1, slotsForContent - 1);
    totalPages = Math.max(1, Math.ceil(items.length / perPage));
    const safePage = ((page % totalPages) + totalPages) % totalPages;
    const startIdx = safePage * perPage;
    pageSlice = items.slice(startIdx, startIdx + perPage);
    pageSlice.push({
      id: "nav-next-page",
      isNextPage: true,
      label: `More (${safePage + 1}/${totalPages})`,
      speakText: "",
      emoji: "➡️",
      role: "category",
    });
  }

  const combined = [...navPrefix, ...pageSlice];
  for (let i = 0; i < combined.length && dynamicStart + i < preset.capacity; i++) {
    cells[dynamicStart + i] = combined[i];
  }

  const safePage = totalPages > 1 ? ((page % totalPages) + totalPages) % totalPages : 0;

  return {
    gridSize: preset.id,
    cols: preset.cols,
    rows: preset.rows,
    capacity: preset.capacity,
    fixedCoreCount: preset.fixedCoreCount,
    categoryId: isHome ? HOME_CATEGORY_ID : categoryId,
    page: safePage,
    totalPages,
    cells: cells.map((cell, index) => ({
      index,
      row: Math.floor(index / preset.cols),
      col: index % preset.cols,
      tile: cell,
    })),
  };
}

/**
 * Sentence Strip Builder + Quick-Speak state manager with tremor debounce.
 */
export class SentenceStrip {
  constructor({ mode = "sentence", debounceMs = 200, maxTokens = 24 } = {}) {
    this.mode = mode === "quick" ? "quick" : "sentence";
    this.debounceMs = clamp(debounceMs, 0, 2000);
    this.maxTokens = clamp(maxTokens, 1, 64);
    this.tokens = [];
    this._lastTileId = null;
    this._lastTapMs = -Infinity;
  }

  setMode(mode) {
    this.mode = mode === "quick" ? "quick" : "sentence";
  }

  setDebounceMs(ms) {
    this.debounceMs = clamp(ms, 0, 2000);
  }

  /**
   * Handles a tile activation.
   * Returns { accepted, speakNow, text, sentenceText, token }
   */
  activate(tile, nowMs = Date.now()) {
    if (!tile || tile.masked || tile.isCategory || tile.isNavHome || tile.isNextPage) {
      return { accepted: false, speakNow: false, text: "", sentenceText: this.getText(), token: null };
    }
    const text = sanitizeText(tile.speakText || tile.label || "", 120);
    if (!text) {
      return { accepted: false, speakNow: false, text: "", sentenceText: this.getText(), token: null };
    }
    if (tile.id === this._lastTileId && nowMs - this._lastTapMs < this.debounceMs) {
      return { accepted: false, debounced: true, speakNow: false, text: "", sentenceText: this.getText(), token: null };
    }
    this._lastTileId = tile.id;
    this._lastTapMs = nowMs;

    const token = {
      id: tile.id,
      label: sanitizeText(tile.label || text, 40),
      speakText: text,
      emoji: tile.emoji || "",
      photoUrl: tile.photoUrl || "",
      audioUrl: tile.audioUrl || "",
      role: VALID_ROLES.has(tile.role) ? tile.role : "noun",
    };

    if (tile.urgent || this.mode === "quick") {
      return {
        accepted: true,
        speakNow: true,
        urgent: Boolean(tile.urgent),
        text,
        sentenceText: this.getText(),
        token,
      };
    }

    if (this.tokens.length >= this.maxTokens) {
      this.tokens.shift();
    }
    this.tokens.push(token);
    return {
      accepted: true,
      speakNow: false,
      text,
      sentenceText: this.getText(),
      token,
    };
  }

  undo() {
    const removed = this.tokens.pop() || null;
    return { removed, sentenceText: this.getText(), count: this.tokens.length };
  }

  clear() {
    this.tokens = [];
    this._lastTileId = null;
    return { sentenceText: "", count: 0 };
  }

  getTokens() {
    return this.tokens.map((t) => ({ ...t }));
  }

  getText() {
    return this.tokens
      .map((t) => t.speakText)
      .filter(Boolean)
      .join(" ")
      .replace(/\s+/g, " ")
      .trim();
  }
}

/**
 * 1-Switch Auto-Scan and 2-Switch Step+Select State Machine.
 *
 * Phases:
 *  - "row": highlights an entire row (activeRow in 0..rows-1)
 *  - "col": highlights a single cell (activeRow, activeCol)
 *
 * In 1-switch mode:
 *  - tick(nowMs) advances the highlight every `scanIntervalMs`.
 *  - pressSelect() in "row" locks row & starts scanning columns.
 *  - pressSelect() in "col" returns `{ action: "select", row, col, index }` and resets to "row".
 *  - After `maxColLoops` full column sweeps without selection, automatically returns to "row".
 *
 * In 2-switch mode:
 *  - pressStep() advances row (in "row" phase) or col (in "col" phase).
 *  - pressSelect() locks row or selects the active cell.
 */
export class SwitchScanner {
  constructor({
    mode = "off",
    rows = 4,
    cols = 6,
    scanIntervalMs = 1400,
    maxColLoops = 2,
  } = {}) {
    this.mode = ["off", "1-switch", "2-switch"].includes(mode) ? mode : "off";
    this.rows = Math.max(1, rows);
    this.cols = Math.max(1, cols);
    this.scanIntervalMs = clamp(scanIntervalMs, 300, 5000);
    this.maxColLoops = Math.max(1, maxColLoops);
    this.phase = "row"; // "row" | "col"
    this.activeRow = 0;
    this.activeCol = 0;
    this.colLoops = 0;
    this.lastAdvanceMs = 0;
  }

  configure({ mode, rows, cols, scanIntervalMs, maxColLoops } = {}) {
    if (mode !== undefined && ["off", "1-switch", "2-switch"].includes(mode)) {
      this.mode = mode;
      this.reset();
    }
    if (rows !== undefined) this.rows = Math.max(1, rows);
    if (cols !== undefined) this.cols = Math.max(1, cols);
    if (scanIntervalMs !== undefined) this.scanIntervalMs = clamp(scanIntervalMs, 300, 5000);
    if (maxColLoops !== undefined) this.maxColLoops = Math.max(1, maxColLoops);
    if (this.activeRow >= this.rows) this.activeRow = 0;
    if (this.activeCol >= this.cols) this.activeCol = 0;
  }

  reset(nowMs = 0) {
    this.phase = "row";
    this.activeRow = 0;
    this.activeCol = 0;
    this.colLoops = 0;
    this.lastAdvanceMs = nowMs;
  }

  getState() {
    return {
      mode: this.mode,
      phase: this.phase,
      activeRow: this.activeRow,
      activeCol: this.activeCol,
      activeIndex: this.activeRow * this.cols + this.activeCol,
      rows: this.rows,
      cols: this.cols,
      colLoops: this.colLoops,
    };
  }

  tick(nowMs) {
    if (this.mode !== "1-switch") {
      return { changed: false, state: this.getState() };
    }
    if (this.lastAdvanceMs === 0) {
      this.lastAdvanceMs = nowMs;
      return { changed: false, state: this.getState() };
    }
    if (nowMs - this.lastAdvanceMs < this.scanIntervalMs) {
      return { changed: false, state: this.getState() };
    }
    this.lastAdvanceMs = nowMs;

    if (this.phase === "row") {
      this.activeRow = (this.activeRow + 1) % this.rows;
      return { changed: true, action: "row-step", state: this.getState() };
    }

    // phase === "col"
    const nextCol = this.activeCol + 1;
    if (nextCol >= this.cols) {
      this.colLoops += 1;
      if (this.colLoops >= this.maxColLoops) {
        this.phase = "row";
        this.activeCol = 0;
        this.colLoops = 0;
        this.activeRow = (this.activeRow + 1) % this.rows;
        return { changed: true, action: "loop-out-to-row", state: this.getState() };
      }
      this.activeCol = 0;
    } else {
      this.activeCol = nextCol;
    }
    return { changed: true, action: "col-step", state: this.getState() };
  }

  /**
   * Switch 1 in 2-switch mode (manual advance).
   */
  pressStep(nowMs = 0) {
    if (this.mode === "off") return { action: "noop", state: this.getState() };
    this.lastAdvanceMs = nowMs;
    if (this.phase === "row") {
      this.activeRow = (this.activeRow + 1) % this.rows;
      return { action: "row-step", state: this.getState() };
    }
    const nextCol = this.activeCol + 1;
    if (nextCol >= this.cols) {
      this.activeCol = 0;
    } else {
      this.activeCol = nextCol;
    }
    return { action: "col-step", state: this.getState() };
  }

  /**
   * Primary switch in 1-switch mode, or Switch 2 in 2-switch mode.
   */
  pressSelect(nowMs = 0) {
    if (this.mode === "off") return { action: "noop", state: this.getState() };
    this.lastAdvanceMs = nowMs;
    if (this.phase === "row") {
      this.phase = "col";
      this.activeCol = 0;
      this.colLoops = 0;
      return {
        action: "lock-row",
        row: this.activeRow,
        state: this.getState(),
      };
    }

    const row = this.activeRow;
    const col = this.activeCol;
    const index = row * this.cols + col;
    this.phase = "row";
    this.activeRow = 0;
    this.activeCol = 0;
    this.colLoops = 0;
    return {
      action: "select",
      row,
      col,
      index,
      state: this.getState(),
    };
  }

  pressBack(nowMs = 0) {
    if (this.mode === "off") return { action: "noop", state: this.getState() };
    this.lastAdvanceMs = nowMs;
    this.phase = "row";
    this.activeCol = 0;
    this.colLoops = 0;
    return { action: "back-to-row", state: this.getState() };
  }
}

/**
 * Eye / Head / Mouth Hands-Free Accessibility State Machine.
 *
 * Safety & clinical ergonomics:
 *  - Involuntary bilateral blink rejection: freezes gaze coordinates and pauses dwell
 *    without resetting progress or causing accidental activations.
 *  - Dwell-to-select SVG ring (400–2000 ms) with micro-saccade grace window + post-select lock.
 *  - Optional deliberate asymmetric wink select, mouth-open select (with close-before-retrigger),
 *    and head-nod select.
 *  - Hands-free Pause/Rest corner target (`__pause_rest__`): dwelling toggles pause;
 *    while paused, ALL non-pause selections are blocked so the child can rest safely.
 */
export class EyeAccessEngine {
  constructor(options = {}) {
    this.dwellMs = clamp(options.dwellMs ?? 900, 300, 3000);
    this.pauseDwellMs = clamp(options.pauseDwellMs ?? 1000, 400, 3000);
    this.offTargetGraceMs = clamp(options.offTargetGraceMs ?? 150, 0, 500);
    this.retriggerCooldownMs = clamp(options.retriggerCooldownMs ?? 1100, 300, 4000);
    this.emaAlpha = clamp(options.emaAlpha ?? 0.35, 0.05, 1.0);

    // Blink & gesture thresholds
    this.blinkEarThreshold = options.blinkEarThreshold ?? 0.17;
    this.openEarThreshold = options.openEarThreshold ?? 0.23;
    this.maxNaturalBlinkMs = options.maxNaturalBlinkMs ?? 380;

    this.winkSelectEnabled = options.winkSelectEnabled ?? true;
    this.winkHoldMs = clamp(options.winkHoldMs ?? 240, 120, 900);

    this.mouthSelectEnabled = options.mouthSelectEnabled ?? true;
    this.mouthOpenThreshold = options.mouthOpenThreshold ?? 0.38;
    this.mouthCloseThreshold = options.mouthCloseThreshold ?? 0.22;
    this.mouthHoldMs = clamp(options.mouthHoldMs ?? 240, 120, 900);

    this.nodSelectEnabled = options.nodSelectEnabled ?? false;
    this.nodThresholdDeg = options.nodThresholdDeg ?? 12;
    this.nodReturnDeg = options.nodReturnDeg ?? 5;
    this.nodWindowMs = options.nodWindowMs ?? 700;

    this.reset();
  }

  configure(options = {}) {
    if (options.dwellMs !== undefined) this.dwellMs = clamp(options.dwellMs, 300, 3000);
    if (options.pauseDwellMs !== undefined) this.pauseDwellMs = clamp(options.pauseDwellMs, 400, 3000);
    if (options.winkSelectEnabled !== undefined) this.winkSelectEnabled = Boolean(options.winkSelectEnabled);
    if (options.mouthSelectEnabled !== undefined) this.mouthSelectEnabled = Boolean(options.mouthSelectEnabled);
    if (options.nodSelectEnabled !== undefined) this.nodSelectEnabled = Boolean(options.nodSelectEnabled);
  }

  reset() {
    this.paused = false;
    this.smoothX = 0.5;
    this.smoothY = 0.5;
    this._hasSample = false;
    this._lastTimeMs = null;

    // Dwell tracking
    this.dwellTargetId = null;
    this.dwellElapsedMs = 0;
    this.dwellProgress = 0;
    this._offTargetMs = 0;
    this._lockedTargetId = null;
    this._lockedUntilMs = -Infinity;

    // Blink rejection
    this.blinking = false;
    this._blinkStartMs = null;

    // Wink tracking
    this._winkStartMs = null;
    this._winkSide = null;
    this._winkFired = false;

    // Mouth tracking
    this._mouthStartMs = null;
    this._mouthArmed = true;

    // Head-nod tracking
    this._baselinePitch = 0;
    this._nodDownMs = null;
    this._lastGestureMs = -Infinity;
  }

  setPaused(paused) {
    this.paused = Boolean(paused);
    this.dwellTargetId = null;
    this.dwellElapsedMs = 0;
    this.dwellProgress = 0;
  }

  /**
   * Process one face/gaze frame at timestamp `nowMs`.
   * @param {object} sample { x, y, earL, earR, mar, headPitch, headYaw, targetId, confidence }
   * @param {number} nowMs monotonic timestamp in milliseconds
   */
  step(sample, nowMs = Date.now()) {
    const dt = this._lastTimeMs === null ? 0 : Math.max(0, Math.min(250, nowMs - this._lastTimeMs));
    this._lastTimeMs = nowMs;

    const earL = Number.isFinite(sample?.earL) ? sample.earL : 0.30;
    const earR = Number.isFinite(sample?.earR) ? sample.earR : 0.30;
    const mar = Number.isFinite(sample?.mar) ? sample.mar : 0.05;
    const headPitch = Number.isFinite(sample?.headPitch) ? sample.headPitch : 0;
    const confidence = Number.isFinite(sample?.confidence) ? sample.confidence : 1.0;

    const leftClosed = earL < this.blinkEarThreshold;
    const rightClosed = earR < this.blinkEarThreshold;
    const bilateralBlink = leftClosed && rightClosed;

    const events = [];

    // 1. Involuntary bilateral blink rejection:
    // Freeze gaze & pause dwell cleanly so a natural blink NEVER shifts gaze or fires a click.
    if (bilateralBlink) {
      if (!this.blinking) {
        this.blinking = true;
        this._blinkStartMs = nowMs;
      }
      this._winkStartMs = null;
      this._winkSide = null;
      return {
        x: this.smoothX,
        y: this.smoothY,
        paused: this.paused,
        blinking: true,
        blinkDurationMs: nowMs - this._blinkStartMs,
        dwellTargetId: this.dwellTargetId,
        dwellProgress: this.dwellProgress,
        events,
      };
    } else if (this.blinking) {
      this.blinking = false;
      this._blinkStartMs = null;
    }

    // 2. Smooth gaze coordinates when eyes are open & confidence is valid
    if (confidence >= 0.25 && Number.isFinite(sample?.x) && Number.isFinite(sample?.y)) {
      const rx = clamp(sample.x, 0, 1);
      const ry = clamp(sample.y, 0, 1);
      if (!this._hasSample) {
        this.smoothX = rx;
        this.smoothY = ry;
        this._hasSample = true;
      } else {
        this.smoothX = this.smoothX + this.emaAlpha * (rx - this.smoothX);
        this.smoothY = this.smoothY + this.emaAlpha * (ry - this.smoothY);
      }
    }

    const targetId = sample?.targetId || null;

    // Release post-select lock once gaze moves off tile or cooldown expires
    if (this._lockedTargetId && (targetId !== this._lockedTargetId || nowMs >= this._lockedUntilMs)) {
      this._lockedTargetId = null;
    }

    const isPauseTarget = targetId === PAUSE_TARGET_ID;

    // 3. Dwell-to-select (Pause target works even while paused so user can unpause hands-free!)
    const canDwellTarget = Boolean(targetId) && (!this.paused || isPauseTarget) && targetId !== this._lockedTargetId;

    if (canDwellTarget) {
      if (targetId === this.dwellTargetId) {
        this._offTargetMs = 0;
        this.dwellElapsedMs += dt;
      } else {
        this.dwellTargetId = targetId;
        this.dwellElapsedMs = 0;
        this._offTargetMs = 0;
      }

      const requiredMs = isPauseTarget ? this.pauseDwellMs : this.dwellMs;
      this.dwellProgress = clamp(this.dwellElapsedMs / requiredMs, 0, 1);

      if (this.dwellElapsedMs >= requiredMs) {
        if (isPauseTarget) {
          this.paused = !this.paused;
          events.push({
            type: "pause-toggle",
            paused: this.paused,
            via: "dwell",
            targetId: PAUSE_TARGET_ID,
          });
        } else {
          events.push({
            type: "select",
            via: "dwell",
            targetId,
          });
        }
        this._lockedTargetId = targetId;
        this._lockedUntilMs = nowMs + this.retriggerCooldownMs;
        this.dwellTargetId = null;
        this.dwellElapsedMs = 0;
        this.dwellProgress = 0;
      }
    } else {
      // Micro-saccade grace window before clearing dwell
      if (this.dwellTargetId && !this.paused) {
        this._offTargetMs += dt;
        if (this._offTargetMs >= this.offTargetGraceMs) {
          this.dwellTargetId = null;
          this.dwellElapsedMs = 0;
          this.dwellProgress = 0;
          this._offTargetMs = 0;
        }
      } else {
        this.dwellTargetId = null;
        this.dwellElapsedMs = 0;
        this.dwellProgress = 0;
        this._offTargetMs = 0;
      }
    }

    // While paused, block all voluntary gesture selections on non-pause tiles
    const allowGestureSelect =
      !this.paused &&
      Boolean(targetId) &&
      !isPauseTarget &&
      nowMs - this._lastGestureMs >= this.retriggerCooldownMs;

    // 4. Deliberate asymmetric wink select (one eye closed, other clearly open)
    const leftWink = leftClosed && earR >= this.openEarThreshold;
    const rightWink = rightClosed && earL >= this.openEarThreshold;
    const activeWinkSide = leftWink ? "left" : rightWink ? "right" : null;

    if (this.winkSelectEnabled && activeWinkSide) {
      if (this._winkSide !== activeWinkSide) {
        this._winkSide = activeWinkSide;
        this._winkStartMs = nowMs;
        this._winkFired = false;
      } else if (!this._winkFired && nowMs - this._winkStartMs >= this.winkHoldMs && allowGestureSelect) {
        this._winkFired = true;
        this._lastGestureMs = nowMs;
        this._lockedTargetId = targetId;
        this._lockedUntilMs = nowMs + this.retriggerCooldownMs;
        this.dwellElapsedMs = 0;
        this.dwellProgress = 0;
        events.push({ type: "select", via: "wink", side: activeWinkSide, targetId });
      }
    } else {
      this._winkSide = null;
      this._winkStartMs = null;
      this._winkFired = false;
    }

    // 5. Mouth-open select (must close mouth before re-arming)
    if (this.mouthSelectEnabled) {
      if (mar >= this.mouthOpenThreshold) {
        if (this._mouthStartMs === null) {
          this._mouthStartMs = nowMs;
        }
        if (this._mouthArmed && nowMs - this._mouthStartMs >= this.mouthHoldMs && allowGestureSelect) {
          this._mouthArmed = false;
          this._lastGestureMs = nowMs;
          this._lockedTargetId = targetId;
          this._lockedUntilMs = nowMs + this.retriggerCooldownMs;
          this.dwellElapsedMs = 0;
          this.dwellProgress = 0;
          events.push({ type: "select", via: "mouth", targetId });
        }
      } else {
        this._mouthStartMs = null;
        if (mar <= this.mouthCloseThreshold) {
          this._mouthArmed = true;
        }
      }
    }

    // 6. Head-nod select (downward pitch spike returning to neutral within nodWindowMs)
    if (this.nodSelectEnabled) {
      const pitchDelta = headPitch - this._baselinePitch;
      if (pitchDelta >= this.nodThresholdDeg) {
        if (this._nodDownMs === null) {
          this._nodDownMs = nowMs;
        }
      } else if (this._nodDownMs !== null) {
        const elapsed = nowMs - this._nodDownMs;
        if (elapsed <= this.nodWindowMs && pitchDelta <= this.nodReturnDeg && allowGestureSelect) {
          this._nodDownMs = null;
          this._lastGestureMs = nowMs;
          this._lockedTargetId = targetId;
          this._lockedUntilMs = nowMs + this.retriggerCooldownMs;
          this.dwellElapsedMs = 0;
          this.dwellProgress = 0;
          events.push({ type: "select", via: "nod", targetId });
        } else if (elapsed > this.nodWindowMs) {
          this._nodDownMs = null;
        }
      } else {
        // Slowly adapt baseline pitch while head is steady
        this._baselinePitch = this._baselinePitch * 0.92 + headPitch * 0.08;
      }
    }

    return {
      x: this.smoothX,
      y: this.smoothY,
      paused: this.paused,
      blinking: false,
      dwellTargetId: this.dwellTargetId,
      dwellProgress: this.dwellProgress,
      events,
    };
  }
}

/**
 * Caregiver tile & board editing helpers (pure immutable-friendly mutations).
 */
export function upsertTile(board, tileInput) {
  const next = deepClone(board);
  const id = sanitizeText(tileInput.id || `tile-${Date.now().toString(36)}`, 64);
  const label = sanitizeText(tileInput.label || "Word", 40);
  const speakText = sanitizeText(tileInput.speakText || label, 120);
  const emoji = sanitizeText(tileInput.emoji || "💬", 12);
  const role = VALID_ROLES.has(tileInput.role) ? tileInput.role : "noun";
  const photoUrl = sanitizeMediaUrl(tileInput.photoUrl || "", "image");
  const audioUrl = sanitizeMediaUrl(tileInput.audioUrl || "", "audio");
  const hidden = Boolean(tileInput.hidden);

  if (tileInput.urgent) {
    const idx = next.urgentStrip.findIndex((t) => t.id === id);
    const record = { id, label, speakText, emoji, role: "urgent", urgent: true, photoUrl, audioUrl, hidden };
    if (idx >= 0) next.urgentStrip[idx] = record;
    else next.urgentStrip.push(record);
  } else if (tileInput.core) {
    const idx = next.coreTiles.findIndex((t) => t.id === id);
    const coreSlot = Number.isInteger(tileInput.coreSlot)
      ? clamp(tileInput.coreSlot, 0, 9)
      : idx >= 0
      ? next.coreTiles[idx].coreSlot
      : next.coreTiles.length;
    const record = { id, coreSlot, label, speakText, emoji, role, core: true, photoUrl, audioUrl, hidden };
    if (idx >= 0) next.coreTiles[idx] = record;
    else next.coreTiles.push(record);
  } else {
    const categoryId = sanitizeText(tileInput.categoryId || next.categories[0]?.id || "food", 40);
    const idx = next.fringeTiles.findIndex((t) => t.id === id);
    const record = { id, categoryId, label, speakText, emoji, role, core: false, photoUrl, audioUrl, hidden };
    if (idx >= 0) next.fringeTiles[idx] = record;
    else next.fringeTiles.push(record);
  }

  next.updatedAt = new Date().toISOString();
  return next;
}

export function deleteTile(board, tileId) {
  const next = deepClone(board);
  next.fringeTiles = next.fringeTiles.filter((t) => t.id !== tileId);
  // Core tiles are hidden/masked rather than deleted to preserve motor-planning coordinates
  for (const t of next.coreTiles) {
    if (t.id === tileId) t.hidden = true;
  }
  next.updatedAt = new Date().toISOString();
  return next;
}

export function toggleHideTile(board, tileId) {
  const next = deepClone(board);
  for (const list of [next.coreTiles, next.fringeTiles, next.urgentStrip]) {
    const found = list.find((t) => t.id === tileId);
    if (found) {
      found.hidden = !found.hidden;
      break;
    }
  }
  next.updatedAt = new Date().toISOString();
  return next;
}

export function reorderTile(board, tileId, direction = -1) {
  const next = deepClone(board);
  const delta = direction < 0 ? -1 : 1;

  // Reorder fringe tile within its category
  const target = next.fringeTiles.find((t) => t.id === tileId);
  if (target) {
    const sameCatIndices = [];
    next.fringeTiles.forEach((t, i) => {
      if (t.categoryId === target.categoryId) sameCatIndices.push(i);
    });
    const posInCat = sameCatIndices.findIndex((i) => next.fringeTiles[i].id === tileId);
    const swapPos = posInCat + delta;
    if (posInCat >= 0 && swapPos >= 0 && swapPos < sameCatIndices.length) {
      const iA = sameCatIndices[posInCat];
      const iB = sameCatIndices[swapPos];
      const tmp = next.fringeTiles[iA];
      next.fringeTiles[iA] = next.fringeTiles[iB];
      next.fringeTiles[iB] = tmp;
      next.updatedAt = new Date().toISOString();
    }
    return next;
  }

  // Reorder core tile by swapping coreSlot with neighbor
  const coreTile = next.coreTiles.find((t) => t.id === tileId);
  if (coreTile) {
    const targetSlot = clamp(coreTile.coreSlot + delta, 0, 9);
    const neighbor = next.coreTiles.find((t) => t.coreSlot === targetSlot);
    if (neighbor && neighbor.id !== coreTile.id) {
      neighbor.coreSlot = coreTile.coreSlot;
      coreTile.coreSlot = targetSlot;
      next.updatedAt = new Date().toISOString();
    }
  }
  return next;
}

export function addCategory(board, { id, label, emoji = "📁" }) {
  const next = deepClone(board);
  const cleanLabel = sanitizeText(label, 32);
  if (!cleanLabel) return next;
  const cleanId =
    sanitizeText(id || cleanLabel.toLowerCase().replace(/[^a-z0-9]+/g, "-"), 32) ||
    `cat-${Date.now().toString(36)}`;
  if (!next.categories.some((c) => c.id === cleanId)) {
    next.categories.push({
      id: cleanId,
      label: cleanLabel,
      emoji: sanitizeText(emoji, 12) || "📁",
      role: "category",
    });
    next.updatedAt = new Date().toISOString();
  }
  return next;
}

/**
 * Deterministic JSON export (strips nothing needed for AAC boards, never includes credentials).
 */
export function exportBoardJson(board) {
  const safe = sanitizeBoard(board);
  return JSON.stringify(safe, null, 2);
}

function sanitizeTileRecord(raw, defaults = {}) {
  const label = sanitizeText(raw?.label || defaults.label || "", 40);
  if (!label) return null;
  const speakText = sanitizeText(raw?.speakText || label, 120);
  const role = VALID_ROLES.has(raw?.role) ? raw.role : defaults.role || "noun";
  return {
    id: sanitizeText(raw?.id || `tile-${Math.random().toString(36).slice(2, 8)}`, 64),
    label,
    speakText,
    emoji: sanitizeText(raw?.emoji || "💬", 12),
    role,
    photoUrl: sanitizeMediaUrl(raw?.photoUrl || "", "image"),
    audioUrl: sanitizeMediaUrl(raw?.audioUrl || "", "audio"),
    hidden: Boolean(raw?.hidden),
    ...(defaults.core ? { core: true, coreSlot: clamp(raw?.coreSlot ?? defaults.coreSlot ?? 0, 0, 9) } : {}),
    ...(defaults.urgent ? { urgent: true, role: "urgent" } : {}),
    ...(defaults.categoryId ? { categoryId: sanitizeText(raw?.categoryId || defaults.categoryId, 40) } : {}),
  };
}

export function sanitizeBoard(raw) {
  const fallback = createDefaultBoard();
  if (!raw || typeof raw !== "object") return fallback;

  const s = raw.settings || {};
  const settings = {
    gridSize: GRID_PRESETS[s.gridSize] ? s.gridSize : fallback.settings.gridSize,
    theme: THEMES[s.theme] ? s.theme : fallback.settings.theme,
    speakMode: s.speakMode === "quick" ? "quick" : "sentence",
    speakWordOnTap: s.speakWordOnTap !== undefined ? Boolean(s.speakWordOnTap) : true,
    accessMode: ["touch", "1-switch", "2-switch", "eye"].includes(s.accessMode) ? s.accessMode : "touch",
    touchHoldMs: clamp(s.touchHoldMs ?? 0, 0, 600),
    touchDebounceMs: clamp(s.touchDebounceMs ?? 220, 0, 1200),
    scanIntervalMs: clamp(s.scanIntervalMs ?? 1400, 400, 4000),
    maxColLoops: clamp(s.maxColLoops ?? 2, 1, 5),
    dwellMs: clamp(s.dwellMs ?? 900, 400, 2000),
    pauseDwellMs: clamp(s.pauseDwellMs ?? 1000, 400, 2500),
    winkSelectEnabled: s.winkSelectEnabled !== undefined ? Boolean(s.winkSelectEnabled) : true,
    mouthSelectEnabled: s.mouthSelectEnabled !== undefined ? Boolean(s.mouthSelectEnabled) : true,
    nodSelectEnabled: Boolean(s.nodSelectEnabled),
    voiceName: sanitizeText(s.voiceName || "", 120),
    speechRate: clamp(s.speechRate ?? 0.95, 0.5, 1.6),
    speechPitch: clamp(s.speechPitch ?? 1.05, 0.6, 1.6),
    aitherVoiceUrl: sanitizeLocalEndpoint(s.aitherVoiceUrl || ""),
    caregiverPin: typeof s.caregiverPin === "string" && /^\d{4}$/.test(s.caregiverPin) ? s.caregiverPin : "",
    caregiverHoldMs: clamp(s.caregiverHoldMs ?? 3000, 1500, 5000),
  };

  const urgentStrip = Array.isArray(raw.urgentStrip) && raw.urgentStrip.length
    ? raw.urgentStrip.map((t) => sanitizeTileRecord(t, { urgent: true })).filter(Boolean)
    : fallback.urgentStrip;

  const coreTiles = Array.isArray(raw.coreTiles) && raw.coreTiles.length
    ? raw.coreTiles.map((t, i) => sanitizeTileRecord(t, { core: true, coreSlot: i })).filter(Boolean)
    : fallback.coreTiles;

  const categories = Array.isArray(raw.categories) && raw.categories.length
    ? raw.categories
        .map((c) => ({
          id: sanitizeText(c?.id || "", 40),
          label: sanitizeText(c?.label || "", 32),
          emoji: sanitizeText(c?.emoji || "📁", 12),
          photoUrl: sanitizeMediaUrl(c?.photoUrl || "", "image"),
          role: "category",
          hidden: Boolean(c?.hidden),
        }))
        .filter((c) => c.id && c.label)
    : fallback.categories;

  const validCatIds = new Set(categories.map((c) => c.id));
  const defaultCat = categories[0]?.id || "food";

  const fringeTiles = Array.isArray(raw.fringeTiles)
    ? raw.fringeTiles
        .map((t) => {
          const catId = validCatIds.has(t?.categoryId) ? t.categoryId : defaultCat;
          return sanitizeTileRecord(t, { categoryId: catId });
        })
        .filter(Boolean)
    : fallback.fringeTiles;

  return {
    schemaVersion: SCHEMA_VERSION,
    id: sanitizeText(raw.id || fallback.id, 64) || fallback.id,
    name: sanitizeText(raw.name || fallback.name, 64) || fallback.name,
    updatedAt: typeof raw.updatedAt === "string" ? raw.updatedAt : new Date().toISOString(),
    settings,
    urgentStrip,
    coreTiles,
    categories,
    fringeTiles,
  };
}

export function importBoardJson(rawInput) {
  try {
    const parsed = typeof rawInput === "string" ? JSON.parse(rawInput) : rawInput;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { ok: false, board: null, error: "Board JSON must be an object." };
    }
    if (parsed.schemaVersion !== undefined && parsed.schemaVersion !== SCHEMA_VERSION) {
      return {
        ok: false,
        board: null,
        error: `Unsupported schemaVersion: ${parsed.schemaVersion}`,
      };
    }
    if (!Array.isArray(parsed.coreTiles) && !Array.isArray(parsed.fringeTiles)) {
      return {
        ok: false,
        board: null,
        error: "JSON does not contain valid AAC coreTiles or fringeTiles.",
      };
    }
    const board = sanitizeBoard(parsed);
    return { ok: true, board, error: null };
  } catch (err) {
    return { ok: false, board: null, error: `Invalid JSON: ${err?.message || String(err)}` };
  }
}
