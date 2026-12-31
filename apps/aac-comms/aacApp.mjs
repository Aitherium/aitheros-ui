/**
 * AitherAAC — Mobile-First Offline AAC Interactive Application
 * Connects aacCore.mjs to responsive touch, tremor hold-debounce, 1/2-switch scanning,
 * eye/head/mouth dwell + gesture access, Web Speech API + MediaRecorder parent clips,
 * IndexedDB/localStorage private persistence, and child-safe Caregiver Studio.
 */

import {
  FITZGERALD_ROLES,
  GRID_PRESETS,
  HOME_CATEGORY_ID,
  PAUSE_TARGET_ID,
  THEMES,
  EyeAccessEngine,
  SentenceStrip,
  SwitchScanner,
  addCategory,
  buildBoardGrid,
  clamp,
  createDefaultBoard,
  deleteTile,
  exportBoardJson,
  importBoardJson,
  reorderTile,
  sanitizeBoard,
  toggleHideTile,
  upsertTile,
} from "./aacCore.mjs";

const STORAGE_KEY = "aither_aac_board_v1";
const IDB_NAME = "aither_aac_private_db";
const IDB_STORE = "kv";

// --- Private On-Device Storage (localStorage + IndexedDB mirror for large media) ---
function openMediaDb() {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    try {
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = () => {
        if (!req.result.objectStoreNames.contains(IDB_STORE)) {
          req.result.createObjectStore(IDB_STORE);
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function saveBoardStorage(board) {
  const json = exportBoardJson(board);
  try {
    localStorage.setItem(STORAGE_KEY, json);
  } catch {
    // Fallback if photos/audio exceed localStorage quota: save in IndexedDB
  }
  const db = await openMediaDb();
  if (db) {
    try {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).put(json, STORAGE_KEY);
    } catch {
      // Ignore quota errors cleanly
    }
  }
}

async function loadBoardStorage() {
  try {
    const db = await openMediaDb();
    if (db) {
      const idbVal = await new Promise((resolve) => {
        try {
          const tx = db.transaction(IDB_STORE, "readonly");
          const req = tx.objectStore(IDB_STORE).get(STORAGE_KEY);
          req.onsuccess = () => resolve(req.result || null);
          req.onerror = () => resolve(null);
        } catch {
          resolve(null);
        }
      });
      if (idbVal) {
        const res = importBoardJson(idbVal);
        if (res.ok) return res.board;
      }
    }
  } catch {
    // Fallback to localStorage
  }
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const res = importBoardJson(raw);
      if (res.ok) return res.board;
    }
  } catch {
    // Use default board
  }
  return createDefaultBoard();
}

// --- Image Resize Helper (keeps parent photos fast & lightweight on-device) ---
function resizePhotoFile(file, maxDim = 256) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Could not read image file."));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error("Invalid image format."));
      img.onload = () => {
        const scale = Math.min(1, maxDim / Math.max(img.width || 1, img.height || 1));
        const w = Math.max(1, Math.round(img.width * scale));
        const h = Math.max(1, Math.round(img.height * scale));
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, w, h);
        resolve(canvas.toDataURL("image/jpeg", 0.82));
      };
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}

// --- Application State ---
const state = {
  board: createDefaultBoard(),
  activeCategory: HOME_CATEGORY_ID,
  page: 0,
  caregiverOpen: false,
  caregiverTab: "tiles",
  selectedEditTileId: null,
  lastSpoken: "",
  voices: [],
  recording: {
    active: false,
    recorder: null,
    chunks: [],
  },
  camera: {
    active: false,
    stream: null,
    rafId: 0,
    canvas: null,
    ctx: null,
    prevFrame: null,
  },
  lastFaceState: {
    x: 0.5,
    y: 0.5,
    paused: false,
    blinking: false,
    dwellTargetId: null,
    dwellProgress: 0,
  },
};

const sentence = new SentenceStrip();
const scanner = new SwitchScanner();
const eyeEngine = new EyeAccessEngine();

let scanTimerId = null;
let toastTimerId = null;
let caregiverHoldTimer = null;
let caregiverHoldStart = 0;

// --- DOM References ---
const dom = {
  urgentStrip: document.getElementById("urgent-strip"),
  pauseRestBtn: document.getElementById("pause-rest-btn"),
  pauseRestLabel: document.getElementById("pause-rest-label"),
  caregiverBtn: document.getElementById("caregiver-btn"),
  caregiverHoldFill: document.getElementById("caregiver-hold-fill"),
  sentenceTokens: document.getElementById("sentence-tokens"),
  btnSpeak: document.getElementById("btn-speak"),
  btnUndo: document.getElementById("btn-undo"),
  btnClear: document.getElementById("btn-clear"),
  categoryBadge: document.getElementById("category-badge"),
  accessStatusDot: document.getElementById("access-status-dot"),
  accessStatusText: document.getElementById("access-status-text"),
  btnSpeakMode: document.getElementById("btn-speak-mode"),
  btnAccessCycle: document.getElementById("btn-access-cycle"),
  btnThemeCycle: document.getElementById("btn-theme-cycle"),
  aacGrid: document.getElementById("aac-grid"),
  gazeReticle: document.getElementById("gaze-reticle"),
  gazeReticleRing: document.getElementById("gaze-reticle-ring"),
  camPreview: document.getElementById("cam-preview"),
  speechToast: document.getElementById("speech-toast"),
  pinModal: document.getElementById("pin-modal"),
  pinInput: document.getElementById("pin-input"),
  pinError: document.getElementById("pin-error"),
  pinSubmitBtn: document.getElementById("pin-submit-btn"),
  pinCancelBtn: document.getElementById("pin-cancel-btn"),
  pinCloseBtn: document.getElementById("pin-close-btn"),
  caregiverModal: document.getElementById("caregiver-modal"),
  caregiverCloseBtn: document.getElementById("caregiver-close-btn"),
  caregiverBody: document.getElementById("caregiver-body"),
};

// --- Speech & Audio Output ---
function showSpeechToast(text) {
  if (!text) return;
  state.lastSpoken = text;
  dom.speechToast.textContent = `🔊 ${text}`;
  dom.speechToast.classList.add("show");
  clearTimeout(toastTimerId);
  toastTimerId = setTimeout(() => {
    dom.speechToast.classList.remove("show");
  }, 2200);
}

async function speakText(text, { audioUrl = "" } = {}) {
  const clean = (text || "").trim();
  if (!clean && !audioUrl) return;
  showSpeechToast(clean || "Voice clip");

  // 1. Custom parent/family recorded voice clip (on-device data URL)
  if (audioUrl) {
    try {
      const audio = new Audio(audioUrl);
      await audio.play();
      return;
    } catch {
      // Fall through to Web Speech API
    }
  }

  // 2. Optional local AitherVoice HTTP TTS endpoint
  const localTts = state.board.settings.aitherVoiceUrl;
  if (localTts) {
    try {
      const resp = await fetch(localTts, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: clean }),
      });
      if (resp.ok) {
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audio.onended = () => URL.revokeObjectURL(url);
        await audio.play();
        return;
      }
    } catch {
      // Offline fallback to Web Speech API
    }
  }

  // 3. Built-in 100% offline Web Speech API
  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(clean);
      utter.rate = clamp(state.board.settings.speechRate, 0.5, 1.6);
      utter.pitch = clamp(state.board.settings.speechPitch, 0.6, 1.6);
      if (state.board.settings.voiceName) {
        const match = state.voices.find((v) => v.name === state.board.settings.voiceName);
        if (match) utter.voice = match;
      }
      window.speechSynthesis.speak(utter);
    } catch {
      // Visual toast already shown
    }
  }
}

function loadSpeechVoices() {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
  try {
    state.voices = window.speechSynthesis.getVoices() || [];
  } catch {
    state.voices = [];
  }
}

// --- Tile Activation ---
function flashElement(el) {
  if (!el) return;
  el.classList.add("is-fired");
  setTimeout(() => el.classList.remove("is-fired"), 180);
}

function findTileById(tileId) {
  const b = state.board;
  return (
    b.urgentStrip.find((t) => t.id === tileId) ||
    b.coreTiles.find((t) => t.id === tileId) ||
    b.fringeTiles.find((t) => t.id === tileId) ||
    null
  );
}

function activateTileObject(tile, el = null) {
  if (!tile || tile.masked) return;
  flashElement(el);

  if (tile.isCategory) {
    state.activeCategory = tile.targetCategoryId;
    state.page = 0;
    renderBoard();
    return;
  }
  if (tile.isNavHome) {
    state.activeCategory = HOME_CATEGORY_ID;
    state.page = 0;
    renderBoard();
    return;
  }
  if (tile.isNextPage) {
    state.page += 1;
    renderBoard();
    return;
  }

  const res = sentence.activate(tile, performance.now());
  if (!res.accepted) return;

  if (res.speakNow) {
    speakText(res.text, { audioUrl: tile.audioUrl || "" });
  } else {
    renderSentenceStrip();
    if (state.board.settings.speakWordOnTap) {
      speakText(res.text, { audioUrl: tile.audioUrl || "" });
    }
  }
}

function activateTargetId(targetId) {
  if (!targetId) return;
  if (targetId === "__speak__") {
    speakCurrentSentence();
    return;
  }
  if (targetId === "__undo__") {
    sentence.undo();
    renderSentenceStrip();
    return;
  }
  if (targetId === "__clear__") {
    sentence.clear();
    renderSentenceStrip();
    return;
  }
  if (targetId === PAUSE_TARGET_ID) {
    eyeEngine.setPaused(!eyeEngine.paused);
    state.lastFaceState.paused = eyeEngine.paused;
    updateAccessVisuals();
    return;
  }

  const el = document.querySelector(`[data-aac-target="${CSS.escape(targetId)}"]`);
  const grid = buildBoardGrid(state.board, {
    categoryId: state.activeCategory,
    gridSize: state.board.settings.gridSize,
    page: state.page,
  });
  const gridCell = grid.cells.find((c) => c.tile && c.tile.id === targetId);
  if (gridCell?.tile) {
    activateTileObject(gridCell.tile, el);
    return;
  }
  const found = findTileById(targetId);
  if (found) {
    activateTileObject(found, el);
  }
}

function speakCurrentSentence() {
  const tokens = sentence.getTokens();
  const text = sentence.getText();
  if (!text) return;
  const singleAudio = tokens.length === 1 ? tokens[0].audioUrl : "";
  speakText(text, { audioUrl: singleAudio });
}

// --- Touch Tremor Hold-to-Select Binding ---
function bindTremorSafeTap(button, onActivate) {
  let holdTimer = null;
  let rafId = 0;
  let startMs = 0;
  let activePointerId = null;

  const progressRect = button.querySelector(".dwell-progress");

  const clearHold = () => {
    if (holdTimer) {
      clearTimeout(holdTimer);
      holdTimer = null;
    }
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
    activePointerId = null;
    button.classList.remove("is-holding");
    if (progressRect && !button.classList.contains("is-dwelling")) {
      progressRect.setAttribute("stroke-dashoffset", "100");
    }
  };

  button.addEventListener("pointerdown", (e) => {
    if (state.board.settings.accessMode === "1-switch") return;
    if (e.button !== 0 && e.pointerType === "mouse") return;
    const holdMs = state.board.settings.touchHoldMs || 0;
    if (holdMs <= 0) {
      e.preventDefault();
      onActivate();
      return;
    }
    e.preventDefault();
    activePointerId = e.pointerId;
    startMs = performance.now();
    button.classList.add("is-holding");

    const tick = () => {
      if (activePointerId === null) return;
      const pct = clamp((performance.now() - startMs) / holdMs, 0, 1);
      if (progressRect) {
        progressRect.setAttribute("stroke-dashoffset", String((1 - pct) * 100));
      }
      if (pct < 1) {
        rafId = requestAnimationFrame(tick);
      }
    };
    rafId = requestAnimationFrame(tick);

    holdTimer = setTimeout(() => {
      clearHold();
      onActivate();
    }, holdMs);
  });

  button.addEventListener("pointerup", clearHold);
  button.addEventListener("pointercancel", clearHold);
  button.addEventListener("pointerleave", clearHold);
  button.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      if (state.board.settings.accessMode === "touch") {
        e.preventDefault();
        onActivate();
      }
    }
  });
}

// --- SVG Dwell Ring Markup ---
function createDwellSvg() {
  return `
    <svg class="dwell-ring-svg" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
      <rect x="3" y="3" width="94" height="94" rx="14" fill="none" stroke="rgba(255,255,255,0.18)" stroke-width="5" />
      <rect class="dwell-progress" x="3" y="3" width="94" height="94" rx="14" fill="none" stroke="var(--dwell-color)" stroke-width="7" pathLength="100" stroke-dasharray="100" stroke-dashoffset="100" />
    </svg>
  `;
}

// --- Rendering ---
function applyThemeAndSettings() {
  const s = state.board.settings;
  document.documentElement.setAttribute("data-theme", THEMES[s.theme] ? s.theme : "calm-dark");
  const metaTheme = document.querySelector('meta[name="theme-color"]');
  if (metaTheme) {
    metaTheme.setAttribute(
      "content",
      s.theme === "soft-pastel" ? "#f8f5ef" : s.theme === "cvi-high-contrast" ? "#000000" : "#0b1220"
    );
  }

  sentence.setMode(s.speakMode);
  sentence.setDebounceMs(s.touchDebounceMs);

  const preset = GRID_PRESETS[s.gridSize] || GRID_PRESETS["6x4"];
  scanner.configure({
    mode: s.accessMode === "1-switch" || s.accessMode === "2-switch" ? s.accessMode : "off",
    rows: preset.rows,
    cols: preset.cols,
    scanIntervalMs: s.scanIntervalMs,
    maxColLoops: s.maxColLoops,
  });

  eyeEngine.configure({
    dwellMs: s.dwellMs,
    pauseDwellMs: s.pauseDwellMs,
    winkSelectEnabled: s.winkSelectEnabled,
    mouthSelectEnabled: s.mouthSelectEnabled,
    nodSelectEnabled: s.nodSelectEnabled,
  });

  syncSwitchTimer();
  updateRibbon();
  updateAccessVisuals();
}

function renderUrgentStrip() {
  dom.urgentStrip.innerHTML = "";
  const items = state.board.urgentStrip.filter((t) => !t.hidden);
  dom.urgentStrip.style.gridTemplateColumns = `repeat(${Math.max(1, items.length)}, minmax(0, 1fr))`;

  for (const tile of items) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "urgent-btn";
    btn.dataset.aacTarget = tile.id;
    btn.setAttribute("aria-label", `Urgent: ${tile.label}`);
    btn.innerHTML = `<span>${tile.emoji || "🆘"}</span><span>${escapeHtml(tile.label)}</span>${createDwellSvg()}`;
    bindTremorSafeTap(btn, () => activateTileObject(tile, btn));
    dom.urgentStrip.appendChild(btn);
  }
}

function renderSentenceStrip() {
  const tokens = sentence.getTokens();
  dom.sentenceTokens.innerHTML = "";
  if (!tokens.length) {
    const span = document.createElement("span");
    span.className = "sentence-placeholder";
    span.textContent =
      state.board.settings.speakMode === "quick"
        ? "Quick-Speak ON — tap any word to speak immediately"
        : "Tap words to build a sentence…";
    dom.sentenceTokens.appendChild(span);
    return;
  }

  for (const tok of tokens) {
    const chip = document.createElement("span");
    chip.className = "sentence-chip";
    chip.style.setProperty("--chip-bg", `var(--fk-${tok.role}-chip)`);
    chip.style.setProperty("--chip-border", `var(--fk-${tok.role}-border)`);
    if (tok.photoUrl) {
      const img = document.createElement("img");
      img.src = tok.photoUrl;
      img.alt = tok.label;
      chip.appendChild(img);
    } else if (tok.emoji) {
      const em = document.createElement("span");
      em.textContent = tok.emoji;
      chip.appendChild(em);
    }
    const lbl = document.createElement("span");
    lbl.textContent = tok.label;
    chip.appendChild(lbl);
    dom.sentenceTokens.appendChild(chip);
  }
  dom.sentenceTokens.scrollLeft = dom.sentenceTokens.scrollWidth;
}

function renderBoard() {
  const grid = buildBoardGrid(state.board, {
    categoryId: state.activeCategory,
    gridSize: state.board.settings.gridSize,
    page: state.page,
  });
  state.page = grid.page;

  dom.aacGrid.style.setProperty("--cols", String(grid.cols));
  dom.aacGrid.style.setProperty("--rows", String(grid.rows));
  dom.aacGrid.dataset.grid = grid.gridSize;
  dom.aacGrid.innerHTML = "";

  const scanState = scanner.getState();

  for (const cell of grid.cells) {
    const tile = cell.tile;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "aac-tile";
    btn.dataset.row = String(cell.row);
    btn.dataset.col = String(cell.col);
    btn.dataset.index = String(cell.index);

    if (!tile) {
      btn.classList.add("is-empty");
      btn.disabled = true;
      dom.aacGrid.appendChild(btn);
      continue;
    }

    if (tile.masked) {
      btn.classList.add("is-masked");
      btn.disabled = true;
      dom.aacGrid.appendChild(btn);
      continue;
    }

    btn.dataset.role = tile.role || "noun";
    btn.dataset.aacTarget = tile.id;
    if (tile.core) btn.dataset.coreSlot = String(tile.coreSlot);
    btn.setAttribute("aria-label", tile.speakText || tile.label);

    if (scanState.mode !== "off") {
      if (scanState.phase === "row" && cell.row === scanState.activeRow) {
        btn.classList.add("scan-row");
      } else if (
        scanState.phase === "col" &&
        cell.row === scanState.activeRow &&
        cell.col === scanState.activeCol
      ) {
        btn.classList.add("scan-cell");
      }
    }

    const corePin = tile.core ? `<span class="core-pin" title="Fixed Core Word"></span>` : "";
    const folderTag = tile.isCategory ? `<span class="folder-tab">📁</span>` : "";
    const audioTag = tile.audioUrl ? `<span class="audio-badge" title="Custom voice recording">🎙️</span>` : "";
    const mediaHtml = tile.photoUrl
      ? `<img class="tile-photo" src="${tile.photoUrl}" alt="" />`
      : `<span class="tile-emoji">${escapeHtml(tile.emoji || "💬")}</span>`;

    btn.innerHTML = `${corePin}${folderTag}${audioTag}${mediaHtml}<span class="tile-label">${escapeHtml(
      tile.label
    )}</span>${createDwellSvg()}`;

    bindTremorSafeTap(btn, () => activateTileObject(tile, btn));
    dom.aacGrid.appendChild(btn);
  }

  updateRibbon();
  applyDwellRingVisuals();
}

function updateRibbon() {
  const s = state.board.settings;
  if (state.activeCategory === HOME_CATEGORY_ID) {
    dom.categoryBadge.textContent = "🏠 Home · Core Fixed";
  } else {
    const cat = state.board.categories.find((c) => c.id === state.activeCategory);
    dom.categoryBadge.textContent = `🏠 Home › ${cat ? `${cat.emoji} ${cat.label}` : state.activeCategory}`;
  }

  document.querySelectorAll("[data-quick-grid]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.quickGrid === s.gridSize);
  });

  dom.btnSpeakMode.textContent = s.speakMode === "quick" ? "⚡ Quick-Speak" : "💬 Sentence";
  dom.btnSpeakMode.classList.toggle("active", s.speakMode === "quick");

  const accessLabels = {
    touch: "Access: Touch",
    "1-switch": "Access: 1-Switch",
    "2-switch": "Access: 2-Switch",
    eye: "Access: Eyes/Head",
  };
  dom.btnAccessCycle.textContent = accessLabels[s.accessMode] || "Access: Touch";
  dom.btnAccessCycle.classList.toggle("active", s.accessMode !== "touch");

  const themeInfo = THEMES[s.theme] || THEMES["calm-dark"];
  dom.btnThemeCycle.textContent = `🎨 ${themeInfo.label}`;
}

function updateAccessVisuals() {
  const mode = state.board.settings.accessMode;
  const isEye = mode === "eye";
  dom.pauseRestBtn.classList.toggle("visible", isEye);
  dom.pauseRestBtn.classList.toggle("is-paused", eyeEngine.paused);
  dom.pauseRestLabel.textContent = eyeEngine.paused ? "⏸️ PAUSED · LOOK TO RESUME" : "👁️ REST / PAUSE";

  dom.gazeReticle.classList.toggle("visible", isEye);
  dom.accessStatusDot.classList.toggle("paused", isEye && eyeEngine.paused);

  if (mode === "touch") {
    const hold = state.board.settings.touchHoldMs;
    dom.accessStatusText.textContent = hold > 0 ? `Touch (${hold}ms hold)` : "Touch";
  } else if (mode === "1-switch") {
    dom.accessStatusText.textContent = `1-Switch Scan (${scanner.phase.toUpperCase()})`;
  } else if (mode === "2-switch") {
    dom.accessStatusText.textContent = `2-Switch (${scanner.phase.toUpperCase()})`;
  } else {
    dom.accessStatusText.textContent = eyeEngine.paused
      ? "Eye/Head PAUSED"
      : `Eye/Head Dwell (${state.board.settings.dwellMs}ms)`;
  }
}

// --- 1-Switch & 2-Switch Scanning ---
function syncSwitchTimer() {
  if (scanTimerId) {
    clearInterval(scanTimerId);
    scanTimerId = null;
  }
  if (state.board.settings.accessMode === "1-switch") {
    scanner.reset(performance.now());
    scanTimerId = setInterval(() => {
      if (state.caregiverOpen) return;
      const res = scanner.tick(performance.now());
      if (res.changed) {
        updateScanHighlights();
      }
    }, 100);
    updateScanHighlights();
  } else if (state.board.settings.accessMode === "2-switch") {
    scanner.reset(performance.now());
    updateScanHighlights();
  } else {
    clearScanHighlights();
  }
}

function clearScanHighlights() {
  dom.aacGrid.querySelectorAll(".aac-tile").forEach((el) => {
    el.classList.remove("scan-row", "scan-cell");
  });
}

function updateScanHighlights() {
  const st = scanner.getState();
  dom.aacGrid.querySelectorAll(".aac-tile").forEach((el) => {
    const r = Number(el.dataset.row);
    const c = Number(el.dataset.col);
    el.classList.toggle("scan-row", st.mode !== "off" && st.phase === "row" && r === st.activeRow);
    el.classList.toggle(
      "scan-cell",
      st.mode !== "off" && st.phase === "col" && r === st.activeRow && c === st.activeCol
    );
  });
  updateAccessVisuals();
}

function triggerSwitchSelect() {
  const res = scanner.pressSelect(performance.now());
  if (res.action === "select") {
    const grid = buildBoardGrid(state.board, {
      categoryId: state.activeCategory,
      gridSize: state.board.settings.gridSize,
      page: state.page,
    });
    const cell = grid.cells[res.index];
    if (cell?.tile && !cell.tile.masked) {
      const el = dom.aacGrid.querySelector(`[data-index="${res.index}"]`);
      activateTileObject(cell.tile, el);
    }
  }
  updateScanHighlights();
}

function triggerSwitchStep() {
  scanner.pressStep(performance.now());
  updateScanHighlights();
}

// --- Eye / Head / Mouth Dwell & Camera Feed ---
function resolveTargetAtPoint(normX, normY) {
  const px = clamp(normX, 0, 1) * window.innerWidth;
  const py = clamp(normY, 0, 1) * window.innerHeight;
  const el = document.elementFromPoint(px, py);
  const targetEl = el?.closest?.("[data-aac-target]");
  return targetEl?.dataset?.aacTarget || null;
}

function applyDwellRingVisuals() {
  const { x, y, dwellTargetId, dwellProgress } = state.lastFaceState;
  const isEye = state.board.settings.accessMode === "eye";

  document.querySelectorAll(".is-dwelling").forEach((el) => {
    if (el.dataset.aacTarget !== dwellTargetId || !isEye) {
      el.classList.remove("is-dwelling");
      const rect = el.querySelector(".dwell-progress");
      if (rect) rect.setAttribute("stroke-dashoffset", "100");
    }
  });

  if (!isEye) return;

  const px = clamp(x, 0, 1) * window.innerWidth;
  const py = clamp(y, 0, 1) * window.innerHeight;
  dom.gazeReticle.style.transform = `translate3d(${px.toFixed(1)}px, ${py.toFixed(1)}px, 0)`;
  dom.gazeReticleRing.setAttribute("stroke-dashoffset", String((1 - clamp(dwellProgress, 0, 1)) * 100));

  if (dwellTargetId) {
    const el = document.querySelector(`[data-aac-target="${CSS.escape(dwellTargetId)}"]`);
    if (el) {
      el.classList.add("is-dwelling");
      const rect = el.querySelector(".dwell-progress");
      if (rect) {
        rect.setAttribute("stroke-dashoffset", String((1 - clamp(dwellProgress, 0, 1)) * 100));
      }
    }
  }
}

function processFaceSample(sample) {
  if (state.board.settings.accessMode !== "eye") {
    state.board.settings.accessMode = "eye";
    applyThemeAndSettings();
  }
  const nowMs = Number.isFinite(sample?.nowMs) ? sample.nowMs : performance.now();
  const x = Number.isFinite(sample?.x) ? clamp(sample.x, 0, 1) : state.lastFaceState.x;
  const y = Number.isFinite(sample?.y) ? clamp(sample.y, 0, 1) : state.lastFaceState.y;
  const targetId = sample?.targetId !== undefined ? sample.targetId : resolveTargetAtPoint(x, y);

  const out = eyeEngine.step(
    {
      x,
      y,
      earL: sample?.earL,
      earR: sample?.earR,
      mar: sample?.mar,
      headPitch: sample?.headPitch,
      headYaw: sample?.headYaw,
      confidence: sample?.confidence,
      targetId,
    },
    nowMs
  );

  state.lastFaceState = {
    x: out.x,
    y: out.y,
    paused: out.paused,
    blinking: out.blinking,
    dwellTargetId: out.dwellTargetId,
    dwellProgress: out.dwellProgress,
  };

  for (const ev of out.events) {
    if (ev.type === "pause-toggle") {
      showSpeechToast(ev.paused ? "Eye Access Paused (Resting)" : "Eye Access Resumed");
    } else if (ev.type === "select" && ev.targetId) {
      activateTargetId(ev.targetId);
    }
  }

  updateAccessVisuals();
  applyDwellRingVisuals();
  return out;
}

// Built-in pure-JS offline front-camera head-centroid tracker (zero external CDN required)
async function startCameraTracker() {
  if (state.camera.active) return true;
  if (!navigator.mediaDevices?.getUserMedia) return false;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "user", width: { ideal: 320 }, height: { ideal: 240 } },
      audio: false,
    });
    state.camera.stream = stream;
    state.camera.active = true;
    dom.camPreview.srcObject = stream;
    dom.camPreview.classList.add("visible");

    const canvas = document.createElement("canvas");
    canvas.width = 64;
    canvas.height = 48;
    state.camera.canvas = canvas;
    state.camera.ctx = canvas.getContext("2d", { willReadFrequently: true });

    const loop = () => {
      if (!state.camera.active) {
        state.camera.rafId = 0;
        return;
      }
      if (document.visibilityState === "hidden") {
        state.camera.rafId = 0;
        return;
      }
      if (dom.camPreview.readyState >= 2 && state.board.settings.accessMode === "eye") {
        const ctx = state.camera.ctx;
        ctx.drawImage(dom.camPreview, 0, 0, 64, 48);
        const img = ctx.getImageData(0, 0, 64, 48).data;
        let sumX = 0;
        let sumY = 0;
        let weight = 0;
        for (let py = 8; py < 40; py++) {
          for (let px = 8; px < 56; px++) {
            const idx = (py * 64 + px) * 4;
            const r = img[idx];
            const g = img[idx + 1];
            const b = img[idx + 2];
            // Skin/face highlight centroid heuristic (works offline in pure JS)
            const luma = 0.299 * r + 0.587 * g + 0.114 * b;
            if (luma > 75 && r >= b * 0.95) {
              sumX += (64 - px) * luma; // mirrored front camera
              sumY += py * luma;
              weight += luma;
            }
          }
        }
        if (weight > 1000) {
          const cx = clamp((sumX / weight - 16) / 32, 0.04, 0.96);
          const cy = clamp((sumY / weight - 12) / 24, 0.04, 0.96);
          processFaceSample({ x: cx, y: cy, nowMs: performance.now() });
        }
      }
      state.camera.rafId = requestAnimationFrame(loop);
    };
    state.camera.loopFn = loop;
    if (!state.camera.visBound) {
      state.camera.visBound = true;
      document.addEventListener("visibilitychange", () => {
        if (!state.camera.active) return;
        if (document.visibilityState === "hidden") {
          if (state.camera.rafId) {
            cancelAnimationFrame(state.camera.rafId);
            state.camera.rafId = 0;
          }
        } else if (!state.camera.rafId && typeof state.camera.loopFn === "function") {
          state.camera.rafId = requestAnimationFrame(state.camera.loopFn);
        }
      });
    }
    if (document.visibilityState !== "hidden") {
      state.camera.rafId = requestAnimationFrame(loop);
    }
    return true;
  } catch {
    return false;
  }
}

function stopCameraTracker() {
  state.camera.active = false;
  if (state.camera.rafId) {
    cancelAnimationFrame(state.camera.rafId);
    state.camera.rafId = 0;
  }
  state.camera.loopFn = null;
  if (state.camera.stream) {
    state.camera.stream.getTracks().forEach((t) => t.stop());
    state.camera.stream = null;
  }
  dom.camPreview.srcObject = null;
  dom.camPreview.classList.remove("visible");
}

// --- Child-Safe Caregiver Lock (3-second hold OR 4-digit PIN) ---
function setupCaregiverLock() {
  const stopHold = () => {
    if (caregiverHoldTimer) {
      clearInterval(caregiverHoldTimer);
      caregiverHoldTimer = null;
    }
    dom.caregiverHoldFill.style.width = "0%";
  };

  dom.caregiverBtn.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    if (state.board.settings.caregiverPin) {
      openPinPrompt();
      return;
    }
    const holdMs = state.board.settings.caregiverHoldMs || 3000;
    caregiverHoldStart = performance.now();
    caregiverHoldTimer = setInterval(() => {
      const elapsed = performance.now() - caregiverHoldStart;
      const pct = clamp((elapsed / holdMs) * 100, 0, 100);
      dom.caregiverHoldFill.style.width = `${pct}%`;
      if (elapsed >= holdMs) {
        stopHold();
        openCaregiverModal();
      }
    }, 40);
  });

  ["pointerup", "pointercancel", "pointerleave"].forEach((ev) => {
    dom.caregiverBtn.addEventListener(ev, stopHold);
  });
}

function openPinPrompt() {
  dom.pinInput.value = "";
  dom.pinError.textContent = "";
  dom.pinModal.classList.add("open");
  setTimeout(() => dom.pinInput.focus(), 50);
}

function closePinPrompt() {
  dom.pinModal.classList.remove("open");
}

function openCaregiverModal() {
  state.caregiverOpen = true;
  if (!state.selectedEditTileId && state.board.coreTiles.length) {
    state.selectedEditTileId = state.board.coreTiles[0].id;
  }
  dom.caregiverModal.classList.add("open");
  renderCaregiverBody();
}

function closeCaregiverModal() {
  state.caregiverOpen = false;
  dom.caregiverModal.classList.remove("open");
  saveBoardStorage(state.board);
  applyThemeAndSettings();
  renderUrgentStrip();
  renderBoard();
  renderSentenceStrip();
}

function renderCaregiverBody() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === state.caregiverTab);
  });

  const body = dom.caregiverBody;
  body.innerHTML = "";

  if (state.caregiverTab === "tiles") {
    renderCaregiverTilesTab(body);
  } else if (state.caregiverTab === "access") {
    renderCaregiverAccessTab(body);
  } else if (state.caregiverTab === "appearance") {
    renderCaregiverAppearanceTab(body);
  } else {
    renderCaregiverBackupTab(body);
  }
}

function renderCaregiverTilesTab(body) {
  const allTiles = [
    ...state.board.coreTiles.map((t) => ({ ...t, group: "Core (Fixed)" })),
    ...state.board.fringeTiles.map((t) => ({ ...t, group: `Cat: ${t.categoryId}` })),
    ...state.board.urgentStrip.map((t) => ({ ...t, group: "Urgent Strip" })),
  ];
  const current = allTiles.find((t) => t.id === state.selectedEditTileId) || allTiles[0];
  if (current) state.selectedEditTileId = current.id;

  const listWrap = document.createElement("div");
  listWrap.className = "tile-manager-list";
  for (const t of allTiles) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = `tile-manager-item${t.id === state.selectedEditTileId ? " selected" : ""}${
      t.hidden ? " is-hidden" : ""
    }`;
    item.innerHTML = `<span>${escapeHtml(t.emoji || "💬")}</span><span>${escapeHtml(t.label)}</span>`;
    item.onclick = () => {
      state.selectedEditTileId = t.id;
      renderCaregiverBody();
    };
    listWrap.appendChild(item);
  }

  const headerRow = document.createElement("div");
  headerRow.className = "btn-row";
  headerRow.innerHTML = `
    <button type="button" class="btn-primary" id="cg-new-tile">+ Add Word Tile</button>
    <button type="button" class="btn-secondary" id="cg-new-cat">+ Add Category</button>
    <span class="hint-text">Core words keep fixed positions for motor-planning stability.</span>
  `;
  body.appendChild(headerRow);
  body.appendChild(listWrap);

  if (current) {
    const form = document.createElement("div");
    form.className = "field-grid";
    const roleOptions = Object.values(FITZGERALD_ROLES)
      .filter((r) => r.id !== "category")
      .map(
        (r) =>
          `<option value="${r.id}" ${current.role === r.id ? "selected" : ""}>${r.label} (${r.colorName})</option>`
      )
      .join("");
    const catOptions = state.board.categories
      .map(
        (c) => `<option value="${c.id}" ${current.categoryId === c.id ? "selected" : ""}>${c.emoji} ${escapeHtml(c.label)}</option>`
      )
      .join("");

    form.innerHTML = `
      <div class="field">
        <label for="cg-label">Tile Label</label>
        <input type="text" id="cg-label" value="${escapeAttr(current.label)}" />
      </div>
      <div class="field">
        <label for="cg-speak">Spoken Phrase</label>
        <input type="text" id="cg-speak" value="${escapeAttr(current.speakText || current.label)}" />
      </div>
      <div class="field">
        <label for="cg-emoji">Symbol / Emoji</label>
        <input type="text" id="cg-emoji" value="${escapeAttr(current.emoji || "")}" />
      </div>
      <div class="field">
        <label for="cg-role">Fitzgerald Key Color</label>
        <select id="cg-role">${roleOptions}</select>
      </div>
      ${
        !current.core && !current.urgent
          ? `<div class="field"><label for="cg-cat">Category</label><select id="cg-cat">${catOptions}</select></div>`
          : ""
      }
      <div class="field">
        <label for="cg-photo">Real Photo (On-Device Only)</label>
        <input type="file" id="cg-photo" accept="image/*" />
      </div>
    `;
    body.appendChild(form);

    const mediaRow = document.createElement("div");
    mediaRow.className = "btn-row";
    mediaRow.innerHTML = `
      <button type="button" class="btn-primary" id="cg-save-tile">Save Tile</button>
      <button type="button" class="btn-secondary" id="cg-record-voice">${
        state.recording.active ? "⏹️ Stop Recording" : "🎙️ Record Parent Voice"
      }</button>
      ${current.audioUrl ? `<button type="button" class="btn-secondary" id="cg-play-clip">▶️ Play Clip</button>` : ""}
      ${current.photoUrl ? `<button type="button" class="btn-secondary" id="cg-clear-photo">Remove Photo</button>` : ""}
      <button type="button" class="btn-secondary" id="cg-move-left">⬅️ Move</button>
      <button type="button" class="btn-secondary" id="cg-move-right">➡️ Move</button>
      <button type="button" class="btn-secondary" id="cg-toggle-hide">${current.hidden ? "👁️ Show" : "🙈 Hide"}</button>
      ${!current.core && !current.urgent ? `<button type="button" class="btn-danger" id="cg-delete-tile">Delete</button>` : ""}
    `;
    body.appendChild(mediaRow);

    body.querySelector("#cg-save-tile").onclick = () => {
      const updated = {
        ...current,
        label: body.querySelector("#cg-label").value,
        speakText: body.querySelector("#cg-speak").value,
        emoji: body.querySelector("#cg-emoji").value,
        role: body.querySelector("#cg-role").value,
      };
      const catEl = body.querySelector("#cg-cat");
      if (catEl) updated.categoryId = catEl.value;
      state.board = upsertTile(state.board, updated);
      saveBoardStorage(state.board);
      renderUrgentStrip();
      renderBoard();
      renderCaregiverBody();
      showSpeechToast(`Saved "${updated.label}"`);
    };

    body.querySelector("#cg-photo").onchange = async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const dataUrl = await resizePhotoFile(file, 256);
        state.board = upsertTile(state.board, { ...current, photoUrl: dataUrl });
        saveBoardStorage(state.board);
        renderBoard();
        renderCaregiverBody();
        showSpeechToast("Photo attached on-device");
      } catch (err) {
        showSpeechToast(err.message || "Photo upload failed");
      }
    };

    const clearPhotoBtn = body.querySelector("#cg-clear-photo");
    if (clearPhotoBtn) {
      clearPhotoBtn.onclick = () => {
        state.board = upsertTile(state.board, { ...current, photoUrl: "" });
        saveBoardStorage(state.board);
        renderBoard();
        renderCaregiverBody();
      };
    }

    const playBtn = body.querySelector("#cg-play-clip");
    if (playBtn) {
      playBtn.onclick = () => speakText(current.speakText, { audioUrl: current.audioUrl });
    }

    body.querySelector("#cg-record-voice").onclick = () => toggleVoiceClipRecording(current);
    body.querySelector("#cg-move-left").onclick = () => {
      state.board = reorderTile(state.board, current.id, -1);
      saveBoardStorage(state.board);
      renderBoard();
      renderCaregiverBody();
    };
    body.querySelector("#cg-move-right").onclick = () => {
      state.board = reorderTile(state.board, current.id, 1);
      saveBoardStorage(state.board);
      renderBoard();
      renderCaregiverBody();
    };
    body.querySelector("#cg-toggle-hide").onclick = () => {
      state.board = toggleHideTile(state.board, current.id);
      saveBoardStorage(state.board);
      renderUrgentStrip();
      renderBoard();
      renderCaregiverBody();
    };
    const delBtn = body.querySelector("#cg-delete-tile");
    if (delBtn) {
      delBtn.onclick = () => {
        state.board = deleteTile(state.board, current.id);
        state.selectedEditTileId = state.board.coreTiles[0]?.id || null;
        saveBoardStorage(state.board);
        renderBoard();
        renderCaregiverBody();
      };
    }
  }

  body.querySelector("#cg-new-tile").onclick = () => {
    const newId = `custom-${Date.now().toString(36)}`;
    const catId =
      state.activeCategory !== HOME_CATEGORY_ID
        ? state.activeCategory
        : state.board.categories[0]?.id || "food";
    state.board = upsertTile(state.board, {
      id: newId,
      categoryId: catId,
      label: "new word",
      speakText: "new word",
      emoji: "⭐",
      role: "noun",
    });
    state.selectedEditTileId = newId;
    saveBoardStorage(state.board);
    renderBoard();
    renderCaregiverBody();
  };

  body.querySelector("#cg-new-cat").onclick = () => {
    const name = window.prompt("New category name (e.g., School, Pets, Favorites):");
    if (!name) return;
    state.board = addCategory(state.board, { label: name, emoji: "🌟" });
    saveBoardStorage(state.board);
    renderBoard();
    renderCaregiverBody();
  };
}

async function toggleVoiceClipRecording(tile) {
  if (state.recording.active && state.recording.recorder) {
    state.recording.recorder.stop();
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    showSpeechToast("Microphone recording unavailable — Web Speech TTS active");
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const recorder = new MediaRecorder(stream);
    state.recording.active = true;
    state.recording.recorder = recorder;
    state.recording.chunks = [];
    recorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) state.recording.chunks.push(e.data);
    };
    recorder.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(state.recording.chunks, { type: recorder.mimeType || "audio/webm" });
      const reader = new FileReader();
      reader.onload = () => {
        state.board = upsertTile(state.board, { ...tile, audioUrl: reader.result });
        saveBoardStorage(state.board);
        state.recording.active = false;
        state.recording.recorder = null;
        renderBoard();
        renderCaregiverBody();
        showSpeechToast(`Saved parent voice clip for "${tile.label}"`);
      };
      reader.readAsDataURL(blob);
    };
    recorder.start();
    renderCaregiverBody();
  } catch {
    state.recording.active = false;
    showSpeechToast("Mic permission declined — using offline TTS");
  }
}

function renderCaregiverAccessTab(body) {
  const s = state.board.settings;
  const voiceOpts = [
    `<option value="">System Default Voice</option>`,
    ...state.voices.map(
      (v) =>
        `<option value="${escapeAttr(v.name)}" ${s.voiceName === v.name ? "selected" : ""}>${escapeHtml(
          `${v.name} (${v.lang})`
        )}</option>`
    ),
  ].join("");

  body.innerHTML = `
    <div class="field-grid">
      <div class="field">
        <label for="cg-access-mode">Access Method</label>
        <select id="cg-access-mode">
          <option value="touch" ${s.accessMode === "touch" ? "selected" : ""}>Touch (with Tremor Hold)</option>
          <option value="1-switch" ${s.accessMode === "1-switch" ? "selected" : ""}>1-Switch Auto-Scan (Space/Tap)</option>
          <option value="2-switch" ${s.accessMode === "2-switch" ? "selected" : ""}>2-Switch Step + Select (Space / Enter)</option>
          <option value="eye" ${s.accessMode === "eye" ? "selected" : ""}>Eyes / Head / Mouth Dwell</option>
        </select>
      </div>
      <div class="field">
        <label for="cg-touch-hold">Touch Hold-to-Select (Tremor Filter): <span id="lbl-hold">${s.touchHoldMs} ms</span></label>
        <input type="range" id="cg-touch-hold" min="0" max="600" step="50" value="${s.touchHoldMs}" />
      </div>
      <div class="field">
        <label for="cg-scan-ms">Switch Scan Interval: <span id="lbl-scan">${s.scanIntervalMs} ms</span></label>
        <input type="range" id="cg-scan-ms" min="500" max="3500" step="100" value="${s.scanIntervalMs}" />
      </div>
      <div class="field">
        <label for="cg-dwell-ms">Eye/Head Dwell Time: <span id="lbl-dwell">${s.dwellMs} ms</span></label>
        <input type="range" id="cg-dwell-ms" min="400" max="2000" step="100" value="${s.dwellMs}" />
      </div>
    </div>

    <div class="btn-row">
      <label><input type="checkbox" id="cg-wink" ${s.winkSelectEnabled ? "checked" : ""} /> Deliberate Wink Select</label>
      <label><input type="checkbox" id="cg-mouth" ${s.mouthSelectEnabled ? "checked" : ""} /> Mouth-Open Select</label>
      <label><input type="checkbox" id="cg-nod" ${s.nodSelectEnabled ? "checked" : ""} /> Head-Nod Select</label>
      <button type="button" class="btn-secondary" id="cg-cam-toggle">${
        state.camera.active ? "📷 Stop Front Camera" : "📷 Start Front Camera"
      }</button>
    </div>

    <hr style="border-color: var(--border); width: 100%;" />

    <div class="field-grid">
      <div class="field">
        <label for="cg-voice">Offline Speech Voice</label>
        <select id="cg-voice">${voiceOpts}</select>
      </div>
      <div class="field">
        <label for="cg-rate">Speech Rate: <span id="lbl-rate">${s.speechRate}</span></label>
        <input type="range" id="cg-rate" min="0.5" max="1.5" step="0.05" value="${s.speechRate}" />
      </div>
      <div class="field">
        <label for="cg-pitch">Speech Pitch: <span id="lbl-pitch">${s.speechPitch}</span></label>
        <input type="range" id="cg-pitch" min="0.7" max="1.4" step="0.05" value="${s.speechPitch}" />
      </div>
      <div class="field">
        <label for="cg-aithervoice">Optional Local AitherVoice URL (LAN/Localhost only)</label>
        <input type="url" id="cg-aithervoice" placeholder="http://127.0.0.1:8122/tts" value="${escapeAttr(
          s.aitherVoiceUrl || ""
        )}" />
      </div>
    </div>
    <div class="btn-row">
      <button type="button" class="btn-primary" id="cg-test-voice">🔊 Test Voice</button>
    </div>
  `;

  const bind = (id, fn) => body.querySelector(id).addEventListener("input", fn);
  body.querySelector("#cg-access-mode").onchange = (e) => {
    state.board.settings.accessMode = e.target.value;
    applyThemeAndSettings();
    renderBoard();
  };
  bind("#cg-touch-hold", (e) => {
    state.board.settings.touchHoldMs = Number(e.target.value);
    body.querySelector("#lbl-hold").textContent = `${e.target.value} ms`;
    applyThemeAndSettings();
  });
  bind("#cg-scan-ms", (e) => {
    state.board.settings.scanIntervalMs = Number(e.target.value);
    body.querySelector("#lbl-scan").textContent = `${e.target.value} ms`;
    applyThemeAndSettings();
  });
  bind("#cg-dwell-ms", (e) => {
    state.board.settings.dwellMs = Number(e.target.value);
    body.querySelector("#lbl-dwell").textContent = `${e.target.value} ms`;
    applyThemeAndSettings();
  });
  body.querySelector("#cg-wink").onchange = (e) => {
    state.board.settings.winkSelectEnabled = e.target.checked;
    applyThemeAndSettings();
  };
  body.querySelector("#cg-mouth").onchange = (e) => {
    state.board.settings.mouthSelectEnabled = e.target.checked;
    applyThemeAndSettings();
  };
  body.querySelector("#cg-nod").onchange = (e) => {
    state.board.settings.nodSelectEnabled = e.target.checked;
    applyThemeAndSettings();
  };
  body.querySelector("#cg-cam-toggle").onclick = async () => {
    if (state.camera.active) {
      stopCameraTracker();
    } else {
      state.board.settings.accessMode = "eye";
      applyThemeAndSettings();
      const ok = await startCameraTracker();
      if (!ok) showSpeechToast("Camera unavailable — use touch or external gaze feed");
    }
    renderCaregiverBody();
  };
  body.querySelector("#cg-voice").onchange = (e) => {
    state.board.settings.voiceName = e.target.value;
  };
  bind("#cg-rate", (e) => {
    state.board.settings.speechRate = Number(e.target.value);
    body.querySelector("#lbl-rate").textContent = e.target.value;
  });
  bind("#cg-pitch", (e) => {
    state.board.settings.speechPitch = Number(e.target.value);
    body.querySelector("#lbl-pitch").textContent = e.target.value;
  });
  body.querySelector("#cg-aithervoice").onchange = (e) => {
    state.board.settings.aitherVoiceUrl = e.target.value.trim();
    state.board = sanitizeBoard(state.board);
  };
  body.querySelector("#cg-test-voice").onclick = () => {
    speakText("Hi! I can say what I want and need.");
  };
}

function renderCaregiverAppearanceTab(body) {
  const s = state.board.settings;
  body.innerHTML = `
    <div class="field-grid">
      <div class="field">
        <label for="cg-theme">Sensory / Vision Theme</label>
        <select id="cg-theme">
          <option value="calm-dark" ${s.theme === "calm-dark" ? "selected" : ""}>Calm Dark (Low Glare)</option>
          <option value="soft-pastel" ${s.theme === "soft-pastel" ? "selected" : ""}>Soft Pastel (Bright Rooms)</option>
          <option value="cvi-high-contrast" ${s.theme === "cvi-high-contrast" ? "selected" : ""}>High-Contrast CVI (Yellow on Black)</option>
        </select>
      </div>
      <div class="field">
        <label for="cg-grid">Grid Density</label>
        <select id="cg-grid">
          <option value="2x2" ${s.gridSize === "2x2" ? "selected" : ""}>2×2 (Early Learner / Severe Motor)</option>
          <option value="3x3" ${s.gridSize === "3x3" ? "selected" : ""}>3×3 (Starter)</option>
          <option value="4x4" ${s.gridSize === "4x4" ? "selected" : ""}>4×4 (Standard Core + Fringe)</option>
          <option value="6x4" ${s.gridSize === "6x4" ? "selected" : ""}>6×4 (Rich Sentence Building)</option>
        </select>
      </div>
      <div class="field">
        <label for="cg-speak-mode">Speaking Mode</label>
        <select id="cg-speak-mode">
          <option value="sentence" ${s.speakMode === "sentence" ? "selected" : ""}>Sentence-Strip Builder</option>
          <option value="quick" ${s.speakMode === "quick" ? "selected" : ""}>Quick-Speak (Immediate)</option>
        </select>
      </div>
      <div class="field">
        <label for="cg-pin">Optional 4-Digit Caregiver PIN (leave blank for 3-second hold)</label>
        <input type="password" id="cg-pin" maxlength="4" inputmode="numeric" placeholder="None (3s hold)" value="${escapeAttr(
          s.caregiverPin || ""
        )}" />
      </div>
    </div>
    <label style="font-size:13px;font-weight:700;">
      <input type="checkbox" id="cg-echo" ${s.speakWordOnTap ? "checked" : ""} />
      Speak each word aloud when added to the sentence strip
    </label>
    <p class="hint-text">
      Fitzgerald Key colors: Yellow = People/Pronouns · Green = Verbs · Blue = Feelings/Descriptors ·
      Orange = Nouns/Categories · Pink = Social/Polite · Red = Always-on Urgent Safety Strip.
    </p>
  `;

  body.querySelector("#cg-theme").onchange = (e) => {
    state.board.settings.theme = e.target.value;
    applyThemeAndSettings();
  };
  body.querySelector("#cg-grid").onchange = (e) => {
    state.board.settings.gridSize = e.target.value;
    applyThemeAndSettings();
    renderBoard();
  };
  body.querySelector("#cg-speak-mode").onchange = (e) => {
    state.board.settings.speakMode = e.target.value;
    applyThemeAndSettings();
    renderSentenceStrip();
  };
  body.querySelector("#cg-echo").onchange = (e) => {
    state.board.settings.speakWordOnTap = e.target.checked;
  };
  body.querySelector("#cg-pin").onchange = (e) => {
    const val = e.target.value.replace(/\D/g, "").slice(0, 4);
    e.target.value = val;
    state.board.settings.caregiverPin = val.length === 4 ? val : "";
  };
}

function renderCaregiverBackupTab(body) {
  body.innerHTML = `
    <p class="hint-text">
      <strong>100% On-Device Privacy · Zero Subscriptions:</strong> Your child's words, real family photos,
      and parent voice clips stay strictly on this device. Export JSON anytime to share across phones,
      tablets, or Chromebooks.
    </p>
    <div class="btn-row">
      <button type="button" class="btn-primary" id="cg-export-json">⬇️ Export Board JSON</button>
      <label class="btn-secondary" style="cursor:pointer;">
        ⬆️ Import Board JSON
        <input type="file" id="cg-import-json" accept="application/json,.json" style="display:none;" />
      </label>
      <button type="button" class="btn-danger" id="cg-reset-board">Reset Default Board</button>
    </div>
    <div class="qr-box" id="cg-qr-box">
      <p class="hint-text">Checking local Wi-Fi QR pairing server…</p>
    </div>
  `;

  body.querySelector("#cg-export-json").onclick = () => {
    const json = exportBoardJson(state.board);
    const blob = new Blob([json], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `aither-aac-board-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    showSpeechToast("Exported board JSON");
  };

  body.querySelector("#cg-import-json").onchange = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    const res = importBoardJson(text);
    if (!res.ok) {
      showSpeechToast(res.error || "Import failed");
      return;
    }
    state.board = res.board;
    await saveBoardStorage(state.board);
    applyThemeAndSettings();
    renderUrgentStrip();
    renderBoard();
    renderSentenceStrip();
    showSpeechToast("Board imported successfully");
  };

  body.querySelector("#cg-reset-board").onclick = async () => {
    if (!window.confirm("Reset board to default Fitzgerald Key vocabulary?")) return;
    state.board = createDefaultBoard();
    state.activeCategory = HOME_CATEGORY_ID;
    state.page = 0;
    await saveBoardStorage(state.board);
    applyThemeAndSettings();
    renderUrgentStrip();
    renderBoard();
    renderSentenceStrip();
    showSpeechToast("Default board restored");
  };

  // Load LAN QR code if served by awnix-aac
  fetch("./api/pairing")
    .then((r) => (r.ok ? r.json() : null))
    .then((info) => {
      const box = body.querySelector("#cg-qr-box");
      if (!box) return;
      if (!info?.ok) {
        box.innerHTML = `<p class="hint-text">Running standalone offline PWA. Start <code>awnix-aac</code> on a PC to pair home Wi-Fi phones via QR code.</p>`;
        return;
      }
      box.innerHTML = `
        <img src="./api/qr.svg" alt="Scan QR code to open AitherAAC on phone or tablet" />
        <div>
          <div style="font-weight:800;margin-bottom:4px;">📱 Pair Any Phone or Tablet on Home Wi-Fi</div>
          <p class="hint-text">Scan this QR code with your phone camera, then tap <strong>Add to Home Screen</strong>. Once installed, it works 100% offline with zero internet.</p>
          <p style="font-family:monospace;font-size:13px;margin:6px 0 0;">${escapeHtml(info.lan_url)}</p>
        </div>
      `;
    })
    .catch(() => {
      const box = body.querySelector("#cg-qr-box");
      if (box) {
        box.innerHTML = `<p class="hint-text">Offline mode active — board runs locally without a server.</p>`;
      }
    });
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function escapeAttr(str) {
  return escapeHtml(str).replace(/'/g, "&#39;");
}

// --- Global Controls & Keyboard / Switch Bindings ---
function bindGlobalControls() {
  dom.btnSpeak.onclick = () => speakCurrentSentence();
  dom.btnUndo.onclick = () => {
    sentence.undo();
    renderSentenceStrip();
  };
  dom.btnClear.onclick = () => {
    sentence.clear();
    renderSentenceStrip();
  };
  dom.pauseRestBtn.onclick = () => activateTargetId(PAUSE_TARGET_ID);

  document.querySelectorAll("[data-quick-grid]").forEach((btn) => {
    btn.onclick = () => {
      state.board.settings.gridSize = btn.dataset.quickGrid;
      state.page = 0;
      saveBoardStorage(state.board);
      applyThemeAndSettings();
      renderBoard();
    };
  });

  dom.btnSpeakMode.onclick = () => {
    state.board.settings.speakMode = state.board.settings.speakMode === "sentence" ? "quick" : "sentence";
    saveBoardStorage(state.board);
    applyThemeAndSettings();
    renderSentenceStrip();
  };

  dom.btnAccessCycle.onclick = () => {
    const order = ["touch", "1-switch", "2-switch", "eye"];
    const idx = order.indexOf(state.board.settings.accessMode);
    state.board.settings.accessMode = order[(idx + 1) % order.length];
    if (state.board.settings.accessMode !== "eye") stopCameraTracker();
    saveBoardStorage(state.board);
    applyThemeAndSettings();
    renderBoard();
  };

  dom.btnThemeCycle.onclick = () => {
    const order = ["calm-dark", "soft-pastel", "cvi-high-contrast"];
    const idx = order.indexOf(state.board.settings.theme);
    state.board.settings.theme = order[(idx + 1) % order.length];
    saveBoardStorage(state.board);
    applyThemeAndSettings();
  };

  // Caregiver modal controls
  setupCaregiverLock();
  dom.caregiverCloseBtn.onclick = closeCaregiverModal;
  dom.caregiverModal.addEventListener("click", (e) => {
    if (e.target === dom.caregiverModal) closeCaregiverModal();
  });
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.onclick = () => {
      state.caregiverTab = btn.dataset.tab;
      renderCaregiverBody();
    };
  });

  // PIN modal controls
  const verifyPin = () => {
    if (dom.pinInput.value === state.board.settings.caregiverPin) {
      closePinPrompt();
      openCaregiverModal();
    } else {
      dom.pinError.textContent = "Incorrect PIN. Try again.";
      dom.pinInput.value = "";
    }
  };
  dom.pinSubmitBtn.onclick = verifyPin;
  dom.pinCancelBtn.onclick = closePinPrompt;
  dom.pinCloseBtn.onclick = closePinPrompt;
  dom.pinModal.addEventListener("click", (e) => {
    if (e.target === dom.pinModal) closePinPrompt();
  });
  dom.pinInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") verifyPin();
    if (e.key === "Escape") {
      e.preventDefault();
      closePinPrompt();
    }
  });

  // Hardware Bluetooth switch / keyboard scanning support & modal Escape dismiss
  window.addEventListener("keydown", (e) => {
    if (dom.pinModal.classList.contains("open")) {
      if (e.key === "Escape") {
        e.preventDefault();
        closePinPrompt();
      }
      return;
    }
    if (state.caregiverOpen) {
      if (e.key === "Escape") {
        e.preventDefault();
        closeCaregiverModal();
      }
      return;
    }
    const mode = state.board.settings.accessMode;
    if (mode === "1-switch" && (e.key === " " || e.key === "Enter")) {
      e.preventDefault();
      triggerSwitchSelect();
    } else if (mode === "2-switch") {
      if (e.key === " " || e.key === "ArrowRight" || e.key === "Tab") {
        e.preventDefault();
        triggerSwitchStep();
      } else if (e.key === "Enter") {
        e.preventDefault();
        triggerSwitchSelect();
      } else if (e.key === "Escape" || e.key === "Backspace") {
        e.preventDefault();
        scanner.pressBack(performance.now());
        updateScanHighlights();
      }
    }
  });

  // Whole-screen tap acts as single switch in 1-switch mode (outside top controls)
  document.getElementById("aac-shell").addEventListener("pointerdown", (e) => {
    if (state.caregiverOpen || state.board.settings.accessMode !== "1-switch") return;
    if (e.target.closest(".caregiver-btn, .ribbon, .sentence-actions")) return;
    e.preventDefault();
    triggerSwitchSelect();
  });
}

// --- Deterministic Automation & External Feed Bridge (awxr / cam-node / tests) ---
window.__aac = {
  injectFace: (sample) => processFaceSample(sample),
  getState: () => ({
    boardName: state.board.name,
    theme: state.board.settings.theme,
    gridSize: state.board.settings.gridSize,
    speakMode: state.board.settings.speakMode,
    accessMode: state.board.settings.accessMode,
    activeCategory: state.activeCategory,
    sentenceText: sentence.getText(),
    sentenceTokens: sentence.getTokens(),
    lastSpoken: state.lastSpoken,
    caregiverOpen: state.caregiverOpen,
    eye: { ...state.lastFaceState },
    scanner: scanner.getState(),
  }),
  setTheme: (theme) => {
    if (THEMES[theme]) {
      state.board.settings.theme = theme;
      applyThemeAndSettings();
      saveBoardStorage(state.board);
    }
  },
  setGridSize: (gridSize) => {
    if (GRID_PRESETS[gridSize]) {
      state.board.settings.gridSize = gridSize;
      state.page = 0;
      applyThemeAndSettings();
      renderBoard();
      saveBoardStorage(state.board);
    }
  },
  setAccessMode: (mode) => {
    if (["touch", "1-switch", "2-switch", "eye"].includes(mode)) {
      state.board.settings.accessMode = mode;
      applyThemeAndSettings();
      renderBoard();
      saveBoardStorage(state.board);
    }
  },
  selectTile: (tileId) => activateTargetId(tileId),
  speakSentence: () => speakCurrentSentence(),
  clearSentence: () => {
    sentence.clear();
    renderSentenceStrip();
  },
  openCaregiver: (tab = "tiles") => {
    state.caregiverTab = tab;
    openCaregiverModal();
  },
  closeCaregiver: () => closeCaregiverModal(),
  exportBoard: () => exportBoardJson(state.board),
  importBoard: async (json) => {
    const res = importBoardJson(json);
    if (res.ok) {
      state.board = res.board;
      await saveBoardStorage(state.board);
      applyThemeAndSettings();
      renderUrgentStrip();
      renderBoard();
      renderSentenceStrip();
    }
    return res;
  },
};

// --- Bootstrap ---
async function init() {
  state.board = await loadBoardStorage();
  loadSpeechVoices();
  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    window.speechSynthesis.onvoiceschanged = loadSpeechVoices;
  }

  bindGlobalControls();
  applyThemeAndSettings();
  renderUrgentStrip();
  renderBoard();
  renderSentenceStrip();

  // Register offline-first Service Worker when served over HTTP/HTTPS
  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.protocol === "http:")) {
    navigator.serviceWorker.register("./sw.js").catch(() => {
      // Ignore SW registration error in restricted preview environments
    });
  }
}

init();
