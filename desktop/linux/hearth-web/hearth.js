/* Aither Hearth — Theme-Adaptive Living Seed Canvas (Home <-> Pro <-> Spatial) */
(() => {
  "use strict";

  const PALETTE = {
    amber: "#f4a261",
    terracotta: "#e07a5f",
    gold: "#ffcf5c",
    clay: "#c9956b",
    slate: "#7da7c7",
    cream: "#fffaf5",
  };

  const STAGE_THEMES = {
    hearth: {
      stage: "hearth",
      bgCenter: "#13151A",
      bgMid: "#0C0E14",
      bgOuter: "#07080B",
      bgVoid: "#07080B",
      pri: [245, 166, 66],
      sec: [232, 122, 69],
      hi: [255, 207, 92],
      coreWhite: [255, 253, 244],
      dot: [245, 166, 66],
      hexPri: "#f5a642",
      hexSec: "#e87a45",
      hexHi: "#ffcf5c",
      bottomPad: 0,
    },
    aitheros: {
      stage: "aitheros",
      bgCenter: "#13151A",
      bgMid: "#0C0E14",
      bgOuter: "#07080B",
      bgVoid: "#07080B",
      pri: [56, 189, 248],
      sec: [96, 165, 250],
      hi: [228, 232, 240],
      coreWhite: [244, 246, 250],
      dot: [56, 189, 248],
      hexPri: "#38bdf8",
      hexSec: "#60a5fa",
      hexHi: "#e4e8f0",
      bottomPad: 64,
    },
    uprizeos: {
      stage: "uprizeos",
      bgCenter: "#061a16",
      bgMid: "#040c0d",
      bgOuter: "#030609",
      bgVoid: "#030508",
      pri: [52, 211, 153],
      sec: [56, 189, 248],
      hi: [110, 231, 183],
      coreWhite: [238, 255, 248],
      dot: [74, 222, 168],
      hexPri: "#34d399",
      hexSec: "#38bdf8",
      hexHi: "#6ee7b7",
      bottomPad: 64,
    },
    fairies: {
      stage: "fairies",
      bgCenter: "#0d1228",
      bgMid: "#060917",
      bgOuter: "#040610",
      bgVoid: "#03040a",
      pri: [232, 176, 74],
      sec: [56, 189, 248],
      hi: [255, 212, 121],
      coreWhite: [248, 250, 255],
      dot: [56, 189, 248],
      hexPri: "#e8b04a",
      hexSec: "#38bdf8",
      hexHi: "#ffd479",
      bottomPad: 0,
    },
  };

  function hexToRgbTuple(hex, fallback) {
    const s = String(hex || "").trim().replace(/^#/, "");
    if (/^[0-9a-fA-F]{6}$/.test(s)) {
      return [parseInt(s.slice(0, 2), 16), parseInt(s.slice(2, 4), 16), parseInt(s.slice(4, 6), 16)];
    }
    return fallback;
  }

  function rgbaStr(rgb, alpha) {
    return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${Number(alpha).toFixed(3)})`;
  }

  const STUDY_COLORS = {
    0: "rgba(255, 255, 255, 0.045)",
    1: "rgba(244, 162, 97, 0.88)",
    2: "rgba(224, 122, 95, 0.88)",
    3: "rgba(255, 207, 92, 0.88)",
    4: "rgba(125, 167, 199, 0.84)",
  };

  const state = {
    scene: "seed",
    cards: [],
    spaces: {},
    telemetry: null,
    activeTheme: "hearth",
    shellProfile: null,
    composerMode: "grow", // "grow" | "drive" | "guide"
    driveTarget: "awdive", // "awdive" | "skydive"
    driveOptimistic: null, // { state, label, expiresAt }
    voiceSession: {
      phase: "idle", // "idle" | "listening" | "thinking" | "speaking"
      sessionId: "homeos-voice",
      transcript: "",
      reply: "",
      intent: "",
      level: 0,
      turnGen: 0,
    },
    focusedCardId: null,
    expandedCardId: null,
    busyGrowing: false,
    headlineOverride: null,
    headlineTimer: null,
    swarmBoostUntil: 0,
    extTab: "packs",
    extQuery: "",
    selectedSpecialist: (() => {
      try {
        return (window.localStorage && window.localStorage.getItem("hearth.selectedSpecialist")) || "aithercore/auto";
      } catch (_err) {
        return "aithercore/auto";
      }
    })(),
    brainTab: "memory", // "memory" | "search" | "research" | "graph"
    brainScope: "both",
    researchDepth: "standard",
    activeResearchJob: null,
    researchPollTimer: 0,
    pendingPromote: null,
    toastTimer: 0,
    quotaData: null,
    edgeStatus: null,
    lastEdgeTriage: null,
    urlShellPin: "",
    localServerOffline: false,
  };

  const URL_PARAMS = new URLSearchParams(window.location.search || "");
  function normalizeShellParam(raw) {
    const s = String(raw || "").trim().toLowerCase();
    if (s === "home" || s === "homeos" || s === "hearth") return "hearth";
    if (s === "dev" || s === "aither" || s === "aitheros") return "aitheros";
    if (s === "uprize" || s === "uprizeos" || s === "business") return "uprizeos";
    if (s === "fairies" || s === "hpc" || s === "spatial") return "fairies";
    return "";
  }
  const INITIAL_SHELL = normalizeShellParam(URL_PARAMS.get("shell") || URL_PARAMS.get("tier"));
  const INITIAL_THEME = String(URL_PARAMS.get("theme") || URL_PARAMS.get("appearance") || "").trim().toLowerCase();
  const IS_EMBEDDED = (() => {
    const emb = String(URL_PARAMS.get("embed") || "").trim().toLowerCase();
    if (emb === "1" || emb === "true") return true;
    try { return window.self !== window.top; } catch (_) { return true; }
  })();
  const HAS_NATIVE_TOPBAR = (() => {
    const nt = String(URL_PARAMS.get("native_topbar") || "").trim().toLowerCase();
    return nt === "1" || nt === "true" || nt === "yes";
  })();
  const IS_LOCALHOST = /^(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)$/i.test(window.location.hostname || "");
  const OPENAW_WEB_ORIGIN = "https://www.openaw.org";
  const _pendingParentAi = new Map();
  const _pendingWorkspaceFetches = new Map();

  const COMPOSER_MODES = {
    grow: {
      placeholder: "What do you want this to be? (or say 'search ...' / '! open ...')",
      homePlaceholder: "What would you like to create today?",
      sendTitle: "Grow from your seed, search locally, or ask for help (Enter)",
    },
    search: {
      placeholder: "Search your spaces, notes, or the web...",
      homePlaceholder: "Search your spaces or look something up locally...",
      sendTitle: "Search locally on this PC (Enter)",
    },
    drive: {
      placeholder: "Tell Drive what to do on your screen...",
      homePlaceholder: "Tell Guide what you need help with...",
      sendTitle: "Run hands-free with Drive (Enter)",
    },
    guide: {
      placeholder: "Ask Guide to walk you through anything...",
      homePlaceholder: "Ask Guide to walk you through anything step by step...",
      sendTitle: "Start step-by-step Guide (Enter)",
    },
  };

  const dom = {
    body: document.body,
    canvas: document.getElementById("hearth-canvas"),
    macosMenubar: document.getElementById("macos-menubar"),
    macosOsMark: document.getElementById("macos-os-mark"),
    macosOsName: document.getElementById("macos-os-name"),
    macosActiveApp: document.getElementById("macos-active-app"),
    macosClock: document.getElementById("macos-clock"),
    btnSpotlightTrigger: document.getElementById("btn-spotlight-trigger"),
    btnDockSpotlight: document.getElementById("btn-dock-spotlight"),
    btnAitherosDockSpotlight: document.getElementById("btn-aitheros-dock-spotlight"),
    btnControlCenter: document.getElementById("btn-control-center"),
    macosControlPopover: document.getElementById("macos-control-popover"),
    btnCcSound: document.getElementById("btn-cc-sound"),
    btnCcCalm: document.getElementById("btn-cc-calm"),
    btnCcSettings: document.getElementById("btn-cc-settings"),
    ccEditionPill: document.getElementById("cc-edition-pill"),
    btnCcUpgradeEdition: document.getElementById("btn-cc-upgrade-edition"),
    ccSoundState: document.getElementById("cc-sound-state"),
    ccCalmState: document.getElementById("cc-calm-state"),
    ccVolumeSlider: document.getElementById("cc-volume-slider"),
    ccPrivacyPill: document.getElementById("cc-privacy-pill"),
    ccLocalNote: document.getElementById("cc-local-note"),
    homeosGlassDock: document.getElementById("homeos-starter-bar"),
    homeosDockWindows: document.getElementById("homeos-dock-windows"),
    aitherosGlassDock: document.getElementById("aitheros-glass-dock"),
    aitherosDockWindows: document.getElementById("aitheros-dock-windows"),
    spotlightOverlay: document.getElementById("spotlight-overlay"),
    spotlightInput: document.getElementById("spotlight-input"),
    spotlightResults: document.getElementById("spotlight-results"),
    spotlightStatus: document.getElementById("spotlight-status"),
    btnSpotlightClose: document.getElementById("btn-spotlight-close"),
    headline: document.getElementById("hearth-headline"),
    subhead: document.getElementById("hearth-subhead"),
    hpcTierBar: document.getElementById("hpc-tier-bar"),
    fairiesClusterHud: document.getElementById("fairies-cluster-hud"),
    leftRail: document.getElementById("left-rail"),
    rightRail: document.getElementById("right-rail"),
    leafList: document.getElementById("leaf-list"),
    devicesList: document.getElementById("devices-list"),
    focusBackdrop: document.getElementById("focus-backdrop"),
    cardsStage: document.getElementById("cards-stage"),
    inOsWm: document.getElementById("in-os-wm"),
    inOsTopbar: document.getElementById("in-os-topbar"),
    inOsWmWindows: document.getElementById("in-os-wm-windows"),
    inOsDock: document.getElementById("in-os-dock"),
    adaptivePopover: document.getElementById("adaptive-bar-popover"),
    adaptiveOffChip: document.getElementById("adaptive-off-chip"),
    hearthModalHost: document.getElementById("hearth-modal-host"),
    homeosPanel: document.getElementById("homeos-openaw-panel"),
    btnHomeosClose: document.getElementById("btn-homeos-openaw-close"),
    homeosForm: document.getElementById("homeos-openaw-form"),
    homeosInput: document.getElementById("homeos-openaw-input"),
    btnHomeosGo: document.getElementById("btn-homeos-openaw-go"),
    homeosBody: document.getElementById("homeos-openaw-body"),
    meshStage: document.getElementById("mesh-stage"),
    meshSeedSummary: document.getElementById("mesh-seed-summary"),
    meshStatusText: document.getElementById("mesh-status-text"),
    meshQuotaPill: document.getElementById("mesh-quota-pill"),
    modelFamilyGrid: document.getElementById("model-family-grid"),
    meshNodeBadges: document.getElementById("mesh-node-badges"),
    meshConstellationSpacer: document.getElementById("mesh-constellation-spacer"),
    servicePills: document.getElementById("service-pills"),
    btnBackSeed: document.getElementById("btn-back-seed"),
    btnMeshControl: document.getElementById("btn-mesh-control"),
    btnLocalMenu: document.getElementById("btn-local-menu"),
    localPopover: document.getElementById("local-popover"),
    localBadgeText: document.getElementById("local-badge-text"),
    popBackendBadge: document.getElementById("pop-backend-badge"),
    popQuotaSummary: document.getElementById("pop-quota-summary"),
    popEdgeBadge: document.getElementById("pop-edge-badge"),
    popDriveBadge: document.getElementById("pop-drive-badge"),
    popDriveStop: document.getElementById("pop-drive-stop"),
    stageToggle: document.getElementById("stage-toggle"),
    composerModes: document.getElementById("composer-modes"),
    driveTargetToggle: document.getElementById("drive-target-toggle"),
    driveReadyDot: document.getElementById("drive-ready-dot"),
    driveWhisper: document.getElementById("drive-whisper"),
    driveWhisperText: document.getElementById("drive-whisper-text"),
    skydivePlanCard: document.getElementById("skydive-plan-card"),
    btnDriveStop: document.getElementById("btn-drive-stop"),
    btnDriveVoice: document.getElementById("btn-drive-voice"),
    promptForm: document.getElementById("prompt-form"),
    promptInput: document.getElementById("prompt-input"),
    promptSend: document.getElementById("prompt-send"),
    privacyCaption: document.getElementById("privacy-caption"),
    extDrawer: document.getElementById("ext-drawer"),
    btnExtClose: document.getElementById("btn-ext-close"),
    extTabs: document.getElementById("ext-tabs"),
    extSearchRow: document.getElementById("ext-search-row"),
    extSearch: document.getElementById("ext-search"),
    btnExtRefresh: document.getElementById("btn-ext-refresh"),
    extList: document.getElementById("ext-list"),
    extPosturePane: document.getElementById("ext-posture-pane"),
    extBackendsPane: document.getElementById("ext-backends-pane"),
    extEdgePane: document.getElementById("ext-edge-pane"),
    extProtonPane: document.getElementById("ext-proton-pane"),
    extCatalogPane: document.getElementById("ext-catalog-pane"),
    postureHwTitle: document.getElementById("posture-hw-title"),
    postureActiveBadge: document.getElementById("posture-active-badge"),
    postureHwMeta: document.getElementById("posture-hw-meta"),
    postureLadderChips: document.getElementById("posture-ladder-chips"),
    postureSpecialistChips: document.getElementById("posture-specialist-chips"),
    btnPostureAutoTune: document.getElementById("btn-posture-autotune"),
    btnPostureDryRun: document.getElementById("btn-posture-dryrun"),
    postureModelsList: document.getElementById("posture-models-list"),
    brainDrawer: document.getElementById("brain-drawer"),
    btnBrainClose: document.getElementById("btn-brain-close"),
    brainStatusPill: document.getElementById("brain-status-pill"),
    brainTabs: document.getElementById("brain-tabs"),
    brainScopeBar: document.getElementById("brain-scope-bar"),
    researchDepthBar: document.getElementById("research-depth-bar"),
    brainSearchForm: document.getElementById("brain-search-form"),
    brainSearchInput: document.getElementById("brain-search-input"),
    btnBrainGo: document.getElementById("btn-brain-go"),
    a2aChipBar: document.getElementById("a2a-chip-bar"),
    brainConfirmBar: document.getElementById("brain-confirm-bar"),
    brainConfirmDesc: document.getElementById("brain-confirm-desc"),
    btnBrainConfirmYes: document.getElementById("btn-brain-confirm-yes"),
    btnBrainConfirmNo: document.getElementById("btn-brain-confirm-no"),
    brainResults: document.getElementById("brain-results"),
    hearthToast: document.getElementById("hearth-toast"),
  };

  // Animation & canvas state
  const anim = {
    w: window.innerWidth,
    h: window.innerHeight,
    dpr: Math.min(window.devicePixelRatio || 1, 1.25),
    bottomPad: 0,
    theme: { ...STAGE_THEMES.hearth },
    themeSig: "hearth:0:#f4a261",
    t: 0,
    lastTs: performance.now(),
    lastInteractionAt: performance.now(),
    occluded: false,
    rafId: 0,
    idleTimer: 0,
    supernova: null,
    dotCache: null,
    stemGrow: 0,
    stemTarget: 0,
    firefly: {
      x: window.innerWidth * 0.62,
      y: window.innerHeight * 0.42,
      trail: [],
      mode: "drift", // "drift" | "planting" | "departing"
      startX: 0,
      startY: 0,
      prog: 0,
    },
    shockwaves: [],
    constructions: [], // { cardId, startedAt, duration, motes: [...] }
    swarmMotes: [],
    cardRects: new Map(), // cardId -> {x, y, w, h} in viewport coords
  };

  const ctx = dom.canvas.getContext("2d", { alpha: false });

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function easeOutCubic(t) {
    return 1 - Math.pow(1 - clamp(t, 0, 1), 3);
  }

  function easeInOutQuad(t) {
    t = clamp(t, 0, 1);
    return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function isRemoteWebRuntime() {
    return !IS_LOCALHOST || Boolean(state.localServerOffline);
  }

  function loadWebCardsFromStorage(shellName) {
    try {
      const k = `hearth.webCards.${String(shellName || state.activeTheme || "hearth").toLowerCase()}`;
      const raw = window.localStorage && window.localStorage.getItem(k);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      return (parsed && typeof parsed === "object") ? parsed : null;
    } catch (_) {
      return null;
    }
  }

  function saveWebCardsToStorage() {
    try {
      const k = `hearth.webCards.${String(state.activeTheme || "hearth").toLowerCase()}`;
      if (window.localStorage) {
        window.localStorage.setItem(k, JSON.stringify({
          cards: state.cards || [],
          spaces: state.spaces || {},
          scene: state.scene || "seed",
        }));
      }
    } catch (_) {}
  }

  function emitTierChangedToParent(stageName) {
    if (window.parent && window.parent !== window.self) {
      try {
        const s = String(stageName || "hearth").toLowerCase();
        const emitted = s === "hearth" ? "homeos" : s;
        window.parent.postMessage({ type: "uprize:tier_changed", tier: emitted }, "*");
      } catch (_) {}
    }
  }

  function requestParentAi(promptText, opts = {}) {
    if (!window.parent || window.parent === window.self) {
      return Promise.resolve({ ok: false, reason: "no-parent" });
    }
    const requestId = `hearth-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const timeoutMs = Number(opts.timeoutMs) || 14000;
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        _pendingParentAi.delete(requestId);
        resolve({ ok: false, reason: "timeout" });
      }, timeoutMs);
      _pendingParentAi.set(requestId, (msg) => {
        clearTimeout(timer);
        _pendingParentAi.delete(requestId);
        resolve(msg || { ok: false });
      });
      try {
        window.parent.postMessage({
          type: "openaw:ai_generate",
          requestId,
          prompt: String(promptText || ""),
          needWebSearch: opts.needWebSearch !== false,
          mode: String(opts.mode || "grow"),
          shell: String(state.activeTheme || "hearth"),
        }, "*");
      } catch (_) {
        clearTimeout(timer);
        _pendingParentAi.delete(requestId);
        resolve({ ok: false, reason: "postMessage-error" });
      }
    });
  }

  async function queryOpenAwWebCors(promptText, opts = {}) {
    const q = String(promptText || "").trim();
    const searchUrl = `${OPENAW_WEB_ORIGIN}/` + "api/search";
    const askUrl = `${OPENAW_WEB_ORIGIN}/` + "api/ask";
    const [searchRes, askRes] = await Promise.all([
      fetch(searchUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ query: q, q, limit: 6 }),
      }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch(askUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ query: q, prompt: q, message: q, needWebSearch: opts.needWebSearch !== false }),
      }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
    ]);
    const answer = String(
      (askRes && (askRes.answer || askRes.reply || askRes.text || askRes.content || askRes.summary))
      || (searchRes && (searchRes.answer || searchRes.summary))
      || ""
    ).trim();
    const results = Array.isArray(searchRes && searchRes.results)
      ? searchRes.results
      : (Array.isArray(askRes && askRes.results) ? askRes.results : []);
    if (answer || results.length) {
      return { ok: true, source: "openaw.org", engine: "openaw.org", answer, results };
    }
    return { ok: false, source: "offline", error: "OpenAW web search unavailable right now." };
  }

  async function askRemoteOrParentAi(promptText, opts = {}) {
    const parentRes = await requestParentAi(promptText, opts);
    if (parentRes && parentRes.ok !== false) {
      const pAns = String(parentRes.answer || parentRes.reply || parentRes.text || parentRes.content || "").trim();
      const pRes = Array.isArray(parentRes.results) ? parentRes.results : [];
      if (pAns || pRes.length) {
        return {
          ok: true,
          source: "openaw-parent",
          engine: parentRes.model || "OpenAW",
          title: parentRes.title || "",
          answer: pAns,
          results: pRes,
        };
      }
    }
    return queryOpenAwWebCors(promptText, opts);
  }

  let _cachedWsSlug = null;

  async function workspaceFetch(path, opts = {}) {
    const cleanPath = String(path || "").trim();
    if (!cleanPath) return { ok: false, status: 400, error: "Empty path" };
    if (IS_LOCALHOST && !state.localServerOffline) {
      const localRes = await api(cleanPath, opts);
      if (localRes && !localRes.offline) {
        return { ok: localRes.ok !== false, status: localRes.status || 200, data: localRes };
      }
    }
    if (window.parent && window.parent !== window.self) {
      const requestId = `wsf-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      const timeoutMs = Number(opts.timeoutMs) || 10000;
      return new Promise((resolve) => {
        const timer = setTimeout(() => {
          _pendingWorkspaceFetches.delete(requestId);
          resolve({ ok: false, status: 408, error: "workspace_fetch timeout" });
        }, timeoutMs);
        _pendingWorkspaceFetches.set(requestId, (msg) => {
          clearTimeout(timer);
          _pendingWorkspaceFetches.delete(requestId);
          resolve(msg || { ok: false, status: 0 });
        });
        try {
          let bodyVal = opts.body;
          if (typeof bodyVal === "string") {
            try { bodyVal = JSON.parse(bodyVal); } catch (_) {}
          }
          window.parent.postMessage({
            type: "openaw:workspace_fetch",
            requestId,
            path: cleanPath,
            method: String(opts.method || "GET").toUpperCase(),
            headers: opts.headers || {},
            body: bodyVal !== undefined ? bodyVal : null,
          }, "*");
        } catch (err) {
          clearTimeout(timer);
          _pendingWorkspaceFetches.delete(requestId);
          resolve({ ok: false, status: 0, error: String((err && err.message) || err) });
        }
      });
    }
    return { ok: false, status: 0, offline: true, error: "No local or parent workspace bridge" };
  }

  async function resolveActiveWorkspaceSlug(forceRefresh = false) {
    if (_cachedWsSlug !== null && !forceRefresh) return _cachedWsSlug;
    const res = await workspaceFetch("/api/projects", { method: "GET" });
    const d = (res && res.data) || res || {};
    const ws = d.active_workspace || (Array.isArray(d.workspaces) && d.workspaces[0]) || null;
    _cachedWsSlug = (ws && ws.slug) ? String(ws.slug) : "";
    return _cachedWsSlug;
  }

  function lsGetJson(key, fallback) {
    try {
      const raw = window.localStorage && window.localStorage.getItem(key);
      if (!raw) return fallback;
      const parsed = JSON.parse(raw);
      return parsed !== undefined && parsed !== null ? parsed : fallback;
    } catch (_) {
      return fallback;
    }
  }

  function lsSetJson(key, val) {
    try {
      if (window.localStorage) window.localStorage.setItem(key, JSON.stringify(val));
    } catch (_) {}
  }

  async function api(path, opts = {}) {
    if (!IS_LOCALHOST && String(path || "").startsWith("/api/")) {
      state.localServerOffline = true;
      return { ok: false, offline: true, status: 0 };
    }
    try {
      const res = await fetch(path, {
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
        ...opts,
      });
      const data = await res.json().catch(() => ({ ok: false }));
      if (!res.ok) {
        return { ...data, ok: false, status: res.status };
      }
      return data;
    } catch (_err) {
      state.localServerOffline = true;
      return { ok: false, offline: true, status: 0 };
    }
  }

  async function invokeNativeAction(action, payload = {}) {
    if (window.hearthNative && typeof window.hearthNative.invoke === "function") {
      if (window.hearthNative.invoke(action, payload)) {
        return Promise.resolve({ ok: true, launched: true });
      }
    }
    if (isRemoteWebRuntime() || IS_EMBEDDED) {
      if (action === "shell.switch" && payload && payload.target) {
        emitTierChangedToParent(payload.target);
        return Promise.resolve({ ok: true, launched: true, remote: true });
      }
      if (action === "theme.scheme") {
        return Promise.resolve({ ok: true, remote: true });
      }
      if (action === "app.open" && payload && payload.app === "openaw-deployed" && payload.url) {
        window.open(payload.url, "_blank", "noopener,noreferrer");
        return Promise.resolve({ ok: true, launched: true });
      }
      if (window.parent && window.parent !== window.self) {
        try {
          window.parent.postMessage({ type: "openaw:action", action, payload }, "*");
          return Promise.resolve({ ok: true, delegated: true });
        } catch (_) {}
      }
    }
    return api("/api/action", {
      method: "POST",
      body: JSON.stringify({ action, payload }),
    }).then((res) => {
      if ((!res || res.ok === false || res.launched === false) && !res?.offline) {
        showHearthToast((res && res.error) || `Could not launch ${(payload && payload.app) || action}`);
      }
      return res;
    }).catch(() => {
      if (!isRemoteWebRuntime()) {
        showHearthToast(`Action unavailable: ${(payload && payload.app) || action}`);
      }
      return { ok: false };
    });
  }

  function setTemporaryHeadline(text, durationMs = 3600) {
    state.headlineOverride = text;
    if (state.headlineTimer) {
      clearTimeout(state.headlineTimer);
      state.headlineTimer = null;
    }
    updateHeadline();
    if (durationMs > 0) {
      state.headlineTimer = setTimeout(() => {
        state.headlineOverride = null;
        state.headlineTimer = null;
        updateHeadline();
      }, durationMs);
    }
  }

  function effectiveScene() {
    if (state.scene === "mesh") return "mesh";
    // Tier 4 FAIRIES is the sovereign Server & HPC supercomputer cluster cockpit: always
    // present the Dual-Plane Control + Compute Rack HUD rather than HomeOS seed cards.
    if (String(state.activeTheme || "").toLowerCase() === "fairies") return "seed";
    // Tier 2 AitherOS opens on its Calm-Obsidian Operator Launchpad unless personal spaces were toggled open.
    if (String(state.activeTheme || "").toLowerCase() === "aitheros" && !state.aitherosShowSpaces) return "seed";
    if (state.cards.length > 0) return "cards";
    return "seed";
  }

  // Exact openaw.org Theme Engine palettes (verbatim from cloudflare/openaw-app/public/openaw-themes.css)
  const OPENAW_CANVAS_PALETTES = {
    aither:   { bg_void: "#07080B", bg_mid: "#0C0E14", bg_center: "#11141B", primary: "#38BDF8", secondary: "#60A5FA", highlight: "#E4E8F0" },
    graphite: { bg_void: "#13151A", bg_mid: "#181B22", bg_center: "#1E222B", primary: "#38BDF8", secondary: "#60A5FA", highlight: "#E4E8F0" },
    platinum: { bg_void: "#07080B", bg_mid: "#0C0E14", bg_center: "#13151A", primary: "#E4E8F0", secondary: "#9AA3B2", highlight: "#FFFFFF" },
    nixmas:   { bg_void: "#060C0E", bg_mid: "#0B1518", bg_center: "#112025", primary: "#F0C65A", secondary: "#34D399", highlight: "#E84855" },
    frost:    { bg_void: "#070B13", bg_mid: "#0D1522", bg_center: "#142033", primary: "#68C7FF", secondary: "#93C5FD", highlight: "#6EE7B7" },
    hearth:   { bg_void: "#07080B", bg_mid: "#0B0D12", bg_center: "#12151E", primary: "#F5A642", secondary: "#E87A45", highlight: "#FFCF5C" },
    obsidian: { bg_void: "#0D0C0A", bg_mid: "#16140F", bg_center: "#1F1C15", primary: "#E8B04A", secondary: "#8FD19E", highlight: "#F5D080" },
    daylight: { bg_void: "#F5F2EB", bg_mid: "#F7F3EA", bg_center: "#FFFDF8", primary: "#9A6300", secondary: "#137A55", highlight: "#8A5700" },
  };

  function normalizeOpenAwTheme(raw, isLightFallback) {
    const s = String(raw || "").trim().toLowerCase();
    if (s === "daylight" || s === "light" || s === "stone" || s === "paper" || s === "warm-stone") return "daylight";
    if (s === "graphite" || s === "grey") return "graphite";
    if (s === "platinum") return "platinum";
    if (s === "aither" || s === "contrast" || s === "high-contrast" || s === "electric-blue") return "aither";
    if (s === "nixmas" || s === "holiday" || s === "forest" || s === "ember") return "nixmas";
    if (s === "frost" || s === "arctic" || s === "glacier" || s === "nordic" || s === "slate") return "frost";
    if (s === "hearth" || s === "fireside" || s === "warm") return "hearth";
    if (s === "obsidian" || s === "dark") return "obsidian";
    return isLightFallback ? "daylight" : "obsidian";
  }

  // --- Theme-Adaptive Shell Profile (Hearth Home <-> AitherOS Spatial <-> UprizeOS Hydra <-> FAIRIES HPC) ---
  function applyShellProfile(profile) {
    if (!profile || typeof profile !== "object") return;
    const rawStage = String(profile.stage || "hearth").toLowerCase();
    const base = STAGE_THEMES[rawStage] || STAGE_THEMES.hearth;
    const themeMode = normalizeOpenAwTheme(profile.color_scheme, Boolean(profile.is_light));
    const curatedPal = OPENAW_CANVAS_PALETTES[themeMode] || OPENAW_CANVAS_PALETTES.obsidian;
    const pal = (profile.palette && !profile._useCuratedPalette) ? profile.palette : curatedPal;
    const bottomPad = Number.isFinite(Number(profile.bottom_pad)) ? Number(profile.bottom_pad) : base.bottomPad;

    const hexPri = pal.primary || curatedPal.primary || base.hexPri;
    const hexSec = pal.secondary || curatedPal.secondary || base.hexSec;
    const hexHi = pal.highlight || curatedPal.highlight || base.hexHi;
    const pri = hexToRgbTuple(hexPri, base.pri);
    const sec = hexToRgbTuple(hexSec, base.sec);
    const hi = hexToRgbTuple(hexHi, base.hi);

    const isLight = (themeMode === "daylight");
    const nextSig = `${rawStage}:${bottomPad}:${themeMode}:${hexPri}:${hexSec}`;
    state.shellProfile = profile;
    state.activeTheme = rawStage;
    state.isLight = isLight;
    state.themeMode = themeMode;

    const shellAttr = ["aitheros", "uprizeos", "fairies"].includes(rawStage) ? rawStage : "hearth";
    dom.body.dataset.shell = shellAttr;
    dom.body.dataset.appearance = themeMode;
    document.documentElement.dataset.appearance = themeMode;
    document.documentElement.setAttribute("data-theme", themeMode === "daylight" ? "light" : (themeMode === "obsidian" ? "dark" : themeMode));
    document.documentElement.style.setProperty("--shell-bottom-pad", `${bottomPad}px`);
    const THEME_META = {
      aither:   { label: "Aither",   bg: "#07080B", ring: "#38BDF8" },
      graphite: { label: "Graphite", bg: "#13151A", ring: "#38BDF8" },
      platinum: { label: "Platinum", bg: "#07080B", ring: "#E4E8F0" },
      nixmas:   { label: "Nixmas",   bg: "#060C0E", ring: "#F0C65A" },
      frost:    { label: "Frost",    bg: "#070B13", ring: "#7DD3FC" },
      hearth:   { label: "Hearth",   bg: "#07080B", ring: "#F5A642" },
      obsidian: { label: "Obsidian", bg: "#0D0C0A", ring: "#E8B04A" },
      daylight: { label: "Daylight", bg: "#F5F2EB", ring: "#9A6300" },
    };
    const tMeta = THEME_META[themeMode] || THEME_META.obsidian;
    const appLbl = document.getElementById("appearance-label");
    const appDot = document.getElementById("appearance-dot");
    if (appLbl) appLbl.textContent = tMeta.label;
    if (appDot) {
      appDot.style.background = tMeta.bg;
      appDot.style.borderColor = tMeta.ring;
    }
    document.querySelectorAll(".theme-opt-btn[data-theme-mode]").forEach((opt) => {
      const sel = opt.dataset.themeMode === themeMode;
      opt.classList.toggle("active", sel);
      opt.setAttribute("aria-checked", String(sel));
    });

    const isFairiesShell = rawStage === "fairies";
    if (dom.hpcTierBar) {
      dom.hpcTierBar.hidden = !isFairiesShell;
      dom.hpcTierBar.setAttribute("aria-hidden", String(!isFairiesShell));
    }
    if (dom.fairiesClusterHud) {
      const showHud = isFairiesShell && effectiveScene() === "seed";
      dom.fairiesClusterHud.hidden = !showHud;
      dom.fairiesClusterHud.setAttribute("aria-hidden", String(!showHud));
    }

    if (rawStage === "aitheros" && pal.primary) {
      document.documentElement.style.setProperty("--amber", hexPri);
      document.documentElement.style.setProperty("--accent-rgb", pri.join(", "));
      document.documentElement.style.setProperty("--terracotta", hexSec);
      document.documentElement.style.setProperty("--sec-rgb", sec.join(", "));
    } else {
      document.documentElement.style.removeProperty("--amber");
      document.documentElement.style.removeProperty("--accent-rgb");
      document.documentElement.style.removeProperty("--terracotta");
      document.documentElement.style.removeProperty("--sec-rgb");
    }

    anim.bottomPad = bottomPad;
    anim.theme = {
      ...base,
      bgCenter: pal.bg_center || (isLight ? "#ffffff" : base.bgCenter),
      bgMid: pal.bg_mid || (isLight ? "#f5efe6" : base.bgMid),
      bgOuter: pal.bg_void || (isLight ? "#fbf7f2" : base.bgOuter),
      bgVoid: pal.bg_void || (isLight ? "#fbf7f2" : base.bgVoid),
      pri,
      sec,
      hi,
      hexPri,
      hexSec,
      hexHi,
      isLight,
      bottomPad,
    };

    updateStageControls();
    updateHeadline();
    if (typeof syncMacOsMenuBar === "function") syncMacOsMenuBar();
    if (typeof syncInOsWmVisibility === "function") syncInOsWmVisibility();
    else if (typeof renderInOsDock === "function") renderInOsDock();

    if (nextSig !== anim.themeSig) {
      anim.themeSig = nextSig;
      rebuildDotCache();
      if (dom.body && dom.cardsStage) {
        renderScene([]);
      }
      if (rawStage === "fairies") {
        scheduleFairiesClusterHydrate(true);
      }
      if (rawStage !== "aitheros") {
        state.aitherosShowSpaces = false;
        delete dom.body.dataset.aitherosSpaces;
      }
      if (rawStage === "hearth" && state.composerMode === "drive") {
        setComposerMode("grow");
      } else {
        setComposerMode(state.composerMode);
      }
      requestAnimationFrame(() => layoutCardsInStage());
    }
  }

  function updateStageControls() {
    const active = state.activeTheme || "hearth";
    document.querySelectorAll(".stage-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.stage === active);
    });
    document.querySelectorAll(".pop-mode-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.shell === active);
    });
  }

  let _stageSwitchLockUntil = 0;

  function switchWorkspaceMode(target) {
    const t = String(target || "").toLowerCase();
    if (!["hearth", "aitheros", "uprizeos", "fairies", "zen"].includes(t)) return;
    if (t === state.activeTheme && t !== "zen") return;
    const nowMs = Date.now();
    if (nowMs < _stageSwitchLockUntil) return;
    _stageSwitchLockUntil = nowMs + 1400;

    const sc = effectiveScene();
    const origin = sc === "seed"
      ? { x: anim.w * 0.5, y: seedCenterY() }
      : seedSoilPos();

    if (t === "fairies") {
      // FAIRIES (THE Spatial OS) runs on awnix-uprize-desktop (?tier=fairies: 1M WebGL2 particles + Planet Earth + Spatial Rings).
      // Never morph Hearth's own DOM into the legacy HTML #fairies-cluster-hud ghost surface!
      spawnShockwave(origin.x, origin.y, 340, STAGE_THEMES.fairies.pri);
      spawnShockwave(origin.x, origin.y, 240, STAGE_THEMES.fairies.sec);
      spawnShockwave(origin.x, origin.y, 160, STAGE_THEMES.fairies.hi);
      setTemporaryHeadline("Switching to ✦ FAIRIES (Spatial OS · 1M Particles · Planet Earth · GPU Cluster)…", 2600);
    } else if (t === "aitheros") {
      // AitherOS is the clean fast Dev & Platform OS (Obsidian + Electric Blue, no particles / Earth).
      spawnShockwave(origin.x, origin.y, 260, STAGE_THEMES.aitheros.pri);
      spawnShockwave(origin.x, origin.y, 170, STAGE_THEMES.aitheros.sec);
      if (IS_EMBEDDED || isRemoteWebRuntime()) {
        show("aitheros");
      }
      setTemporaryHeadline("Switching to ◈ AitherOS (Dev & Platform OS · Electric Blue)…", 2200);
    } else if (t === "uprizeos") {
      // UprizeOS runs on awnix-uprize-desktop (Business & Enterprise · 10-Headed Hydra · Autonomous Ops, no particles/Earth).
      // Do NOT morph Hearth's own DOM into a fake ghost surface.
      spawnSupernova(origin.x, origin.y);
      spawnShockwave(origin.x, origin.y, 340, STAGE_THEMES.uprizeos.pri);
      spawnShockwave(origin.x, origin.y, 240, [110, 168, 254]);
      setTemporaryHeadline("Switching to ▲ UprizeOS (Business & Enterprise · Hydra Desk)…", 2200);
    } else if (t === "hearth") {
      spawnShockwave(origin.x, origin.y, 220, STAGE_THEMES.hearth.hi);
      spawnShockwave(origin.x, origin.y, 140, STAGE_THEMES.hearth.pri);
      applyShellProfile({
        stage: "hearth",
        bottom_pad: 0,
        palette: {
          bg_void: "#07080B",
          bg_mid: "#0C0E14",
          bg_center: "#13151A",
          primary: "#F5A642",
          secondary: "#E87A45",
          highlight: "#FFCF5C",
        },
      });
      setTemporaryHeadline("Returning to HomeOS · Hearth Seed…", 2200);
    } else if (t === "zen") {
      spawnShockwave(origin.x, origin.y, 210, anim.theme.hi);
      setTemporaryHeadline("Entering Zen Mode (OpenAW)…", 2200);
    }

    emitTierChangedToParent(t);
    invokeNativeAction("shell.switch", { target: t });
  }

  function show(stageName, opts = {}) {
    const t = normalizeShellParam(stageName) || "hearth";
    state.urlShellPin = t;
    const defaultScheme = t === "hearth" ? "hearth" : (t === "aitheros" ? "aither" : "obsidian");
    const explicitScheme = String(opts.color_scheme || "").trim().toLowerCase();
    const carriedMode = (t !== "hearth" && state.themeMode === "hearth")
      ? ""
      : String(state.themeMode || "").trim().toLowerCase();
    const scheme = t === "hearth"
      ? (explicitScheme || INITIAL_THEME || "hearth")
      : (explicitScheme || INITIAL_THEME || carriedMode || defaultScheme);
    applyShellProfile({
      stage: t,
      color_scheme: scheme,
      is_light: scheme === "daylight",
      bottom_pad: (IS_EMBEDDED || !IS_LOCALHOST) ? 0 : ((STAGE_THEMES[t] && STAGE_THEMES[t].bottomPad) ?? 0),
      _useCuratedPalette: Boolean(opts.color_scheme || INITIAL_THEME || IS_EMBEDDED || !IS_LOCALHOST),
    });
    if (isRemoteWebRuntime()) {
      const saved = loadWebCardsFromStorage(t);
      if (saved && Array.isArray(saved.cards)) {
        state.cards = saved.cards;
        state.spaces = saved.spaces || {};
        state.scene = saved.scene || (saved.cards.length ? "cards" : "seed");
        renderScene([]);
      }
    }
  }

  function restorePrivacyCaption() {
    if (!dom.privacyCaption) return;
    const mode = String(state.activeTheme || "hearth").toLowerCase();
    if (mode === "fairies") {
      dom.privacyCaption.textContent = "FAIRIES Tier 4 · Sovereign HPC Cluster · $0 Local Silicon";
      return;
    }
    if (mode === "uprizeos") {
      dom.privacyCaption.textContent = "UprizeOS Tier 3 · Spatial 3D Workspace · Sovereign Privacy";
      return;
    }
    const q = state.quotaData || (state.telemetry && state.telemetry.quota) || null;
    const rm = String((q && q.routing_mode) || "").toLowerCase();
    if (rm === "cloud_primary") {
      dom.privacyCaption.textContent = "Cloud / BYOK routing active · Local spaces yours";
    } else if (rm === "hybrid_fusion") {
      dom.privacyCaption.textContent = "Local-first · Hybrid mesh active · Yours";
    } else {
      dom.privacyCaption.textContent = "100% local · No account · Yours";
    }
  }

  function updateHeadline() {
    const sc = effectiveScene();
    const mode = String(state.activeTheme || "hearth").toLowerCase();
    const isPro = mode === "aitheros";
    const isUprize = mode === "uprizeos";
    const isFairies = mode === "fairies";
    // Law #0 OS cleanliness: HomeOS and AitherOS carry zero webpage hero taglines at the top.
    let title = isUprize ? "UprizeOS · Business & Enterprise." : "";
    let sub = "";

    if (state.headlineOverride) {
      title = state.headlineOverride;
    } else if (sc === "mesh") {
      title = isFairies
        ? "FAIRIES Spatial Cluster · Bare Metal to Supernodes."
        : (isUprize
          ? "UprizeOS Business Fabric · Enterprise Mesh & Nodes."
          : "");
      sub = isFairies
        ? "4× RTX PRO 6000 NVLink (384 GiB) · 2× H100 (68.9 tok/s) · DGX Spark (1.04M ctx) · awzeal-3fs KV"
        : "";
    } else if (sc === "cards") {
      if (isUprize) {
        title = "UprizeOS. Spatial 3D Workspace.";
      } else {
        title = "";
      }
    }

    const hpcTelEl = document.getElementById("hpc-telemetry-text");
    if (hpcTelEl && state.telemetry) {
      const host = String(state.telemetry.hostname || "local").trim();
      const meshObj = state.telemetry.mesh || {};
      const peers = Number(meshObj.online_peers ?? state.telemetry.online_peers ?? 0);
      const localAi = state.telemetry.services && state.telemetry.services.awzeal && state.telemetry.services.awzeal.up ? "awzeal-d LIVE" : "awzeal-core ready";
      hpcTelEl.textContent = `FAIRIES CLUSTER · ${host} · ${peers} mesh peer${peers === 1 ? "" : "s"} · ${localAi} · awzeal-3fs KV · /hpc Estimator`;
    }
    if (dom.promptInput && (!state.composerMode || state.composerMode === "grow")) {
      const ph = isFairies
        ? "Dispatch to FAIRIES cluster (e.g. 'benchmark 284B', 'probe mesh', 'control plane status', 'open /hpc')…"
        : (mode === "hearth" ? "What would you like to create today?" : "What do you want this to be?");
      if (dom.promptInput.placeholder !== ph) {
        dom.promptInput.placeholder = ph;
        dom.promptInput.setAttribute("aria-label", ph);
      }
    }
    if (dom.privacyCaption) {
      restorePrivacyCaption();
    }
    if (isFairies) {
      scheduleFairiesClusterHydrate();
    }

    if (!title) {
      dom.headline.classList.remove("fading");
      dom.headline.textContent = "";
      dom.headline.hidden = true;
    } else {
      dom.headline.hidden = false;
      if (dom.headline.textContent !== title) {
        dom.headline.classList.add("fading");
        setTimeout(() => {
          dom.headline.textContent = title;
          dom.headline.classList.remove("fading");
        }, 110);
      }
    }
    if (sub) {
      dom.subhead.textContent = sub;
      dom.subhead.hidden = false;
    } else {
      dom.subhead.textContent = "";
      dom.subhead.hidden = true;
    }
  }

  function seedCenterY() {
    return (anim.h - anim.bottomPad) * 0.48;
  }

  function seedSoilPos() {
    return { x: 52, y: anim.h - 116 - anim.bottomPad };
  }

  // --- Offscreen OLED Radial Background + Fading Dot Grid Cache ---
  function rebuildDotCache() {
    const off = document.createElement("canvas");
    off.width = Math.max(1, Math.round(anim.w * anim.dpr));
    off.height = Math.max(1, Math.round(anim.h * anim.dpr));
    const octx = off.getContext("2d", { alpha: false });
    octx.scale(anim.dpr, anim.dpr);

    const w = anim.w;
    const h = anim.h;
    const cx = w * 0.5;
    const cy = seedCenterY();
    const rad = Math.max(w, h) * 0.66;
    const th = anim.theme;

    const bg = octx.createRadialGradient(cx, cy, 16, cx, cy, rad);
    bg.addColorStop(0.0, th.bgCenter);
    bg.addColorStop(0.30, th.bgMid);
    bg.addColorStop(0.68, th.bgOuter);
    bg.addColorStop(1.0, th.bgVoid);
    octx.fillStyle = bg;
    octx.fillRect(0, 0, w, h);

    // Subtle radial-fading micro dot grid
    const step = 34;
    const maxD = Math.max(1, Math.hypot(cx, cy));
    for (let gx = 17; gx < w; gx += step) {
      const dx = gx - cx;
      for (let gy = 17; gy < h; gy += step) {
        const dist = Math.hypot(dx, gy - cy) / maxD;
        const alpha = Math.max(0.012, 0.095 * Math.pow(1 - Math.min(1, dist), 1.65));
        octx.fillStyle = `rgba(${th.dot[0]}, ${th.dot[1]}, ${th.dot[2]}, ${alpha.toFixed(4)})`;
        octx.beginPath();
        octx.arc(gx, gy, 0.95, 0, Math.PI * 2);
        octx.fill();
      }
    }
    anim.dotCache = off;
  }

  function resizeCanvas() {
    anim.w = window.innerWidth;
    anim.h = window.innerHeight;
    anim.dpr = Math.min(window.devicePixelRatio || 1, 1.25);
    dom.canvas.width = Math.max(1, Math.round(anim.w * anim.dpr));
    dom.canvas.height = Math.max(1, Math.round(anim.h * anim.dpr));
    rebuildDotCache();
    layoutCardsInStage();
  }

  // --- Ambient Swarm Motes Initialization ---
  function initSwarmMotes(count = 48) {
    anim.swarmMotes = [];
    for (let i = 0; i < count; i++) {
      anim.swarmMotes.push({
        x: Math.random() * anim.w,
        y: Math.random() * anim.h,
        vx: (Math.random() - 0.5) * 0.55,
        vy: (Math.random() - 0.5) * 0.45,
        r: 1.5 + Math.random() * 1.9,
        phase: Math.random() * Math.PI * 2,
        targetIdx: i % 6,
      });
    }
  }

  // --- Firefly Planting Trigger ---
  function triggerFireflyPlanting() {
    const ff = anim.firefly;
    ff.mode = "planting";
    ff.startX = ff.x;
    ff.startY = ff.y;
    ff.prog = 0;
    bumpActivity();
  }

  function spawnShockwave(x, y, maxR = 128, rgb = null) {
    anim.shockwaves.push({
      x,
      y,
      r: 6,
      maxR,
      rgb: Array.isArray(rgb) ? rgb : anim.theme.hi,
      alpha: 0.92,
    });
    bumpActivity();
  }

  function triggerSwarmBuildForCard(cardId, delayMs = 0) {
    const soil = seedSoilPos();
    const startAt = performance.now() + delayMs;
    const motes = [];
    for (let i = 0; i < 12; i++) {
      motes.push({
        sx: soil.x + (Math.random() - 0.5) * 24,
        sy: soil.y - Math.random() * 48,
        angle: (i / 12) * Math.PI * 2,
        size: 2.0 + (i % 3) * 0.8,
      });
    }
    anim.constructions.push({
      cardId,
      startedAt: startAt,
      duration: 860,
      motes,
      revealed: false,
    });
    bumpActivity();
  }

  function triggerSwarmPulse() {
    anim.swarmBoostUntil = performance.now() + 4500;
    setTemporaryHeadline("48 agents. One swarm.", 4500);
    const soil = seedSoilPos();
    spawnShockwave(soil.x, soil.y, 150, anim.theme.pri);
  }

  function replaySeedIntro() {
    collapseExpandedCard();
    const sc = effectiveScene();
    const ff = anim.firefly;
    ff.trail = [];
    ff.x = anim.w * 0.72;
    ff.y = Math.max(96, anim.h * 0.24);
    triggerFireflyPlanting();

    if (sc === "mesh") {
      setScene(state.cards.length ? "cards" : "seed");
    }

    if (state.cards.length > 0) {
      anim.stemGrow = 0.04;
      anim.constructions = [];
      setTemporaryHeadline("It starts with a seed.", 1600);
      setTimeout(() => {
        if (state.cards.length > 0 && effectiveScene() === "cards") {
          setTemporaryHeadline("Agents build what you ask for.", 2600);
        }
      }, 1500);
      dom.cardsStage.querySelectorAll(".hearth-card").forEach((el) => {
        el.classList.remove("materialized");
        el.classList.add("constructing");
      });
      state.cards.forEach((card, idx) => {
        triggerSwarmBuildForCard(card.id, 620 + idx * 140);
      });
    } else {
      setTemporaryHeadline("It starts with a seed.", 2800);
    }
  }

  function applyExpandedCardState() {
    const expId = state.expandedCardId;
    const sc = effectiveScene();
    const hasExpanded = Boolean(expId && sc === "cards" && state.cards.some((c) => c.id === expId));
    if (!hasExpanded) {
      state.expandedCardId = null;
    }
    if (dom.focusBackdrop) {
      dom.focusBackdrop.hidden = !hasExpanded;
    }
    dom.cardsStage.querySelectorAll(".hearth-card").forEach((el) => {
      const cid = el.dataset.cardId;
      const isExp = hasExpanded && cid === state.expandedCardId;
      el.classList.toggle("expanded", isExp);
      el.classList.toggle("dimmed", hasExpanded && !isExp);
      const expBtn = el.querySelector('[data-act="expand"]');
      if (expBtn) {
        expBtn.textContent = isExp ? "⤡" : "⤢";
        expBtn.title = isExp ? "Collapse back to grid (Esc)" : "Focus & expand space (double-click header)";
      }
    });
    layoutCardsInStage();
  }

  function expandCard(cardId) {
    const cid = cardId || (state.cards[0] && state.cards[0].id);
    if (!cid || !state.cards.some((c) => c.id === cid)) return;
    if (effectiveScene() !== "cards") {
      setScene("cards");
    }
    state.expandedCardId = state.expandedCardId === cid ? null : cid;
    state.focusedCardId = state.expandedCardId;
    applyExpandedCardState();
    renderLeftRail();
  }

  function collapseExpandedCard() {
    if (!state.expandedCardId) return;
    state.expandedCardId = null;
    applyExpandedCardState();
    renderLeftRail();
  }

  // --- Auto-Layout & Drag Coordinates for Interactive Cards ---
  function computeAutoRect(index, total, stageW, stageH) {
    const count = Math.max(1, Math.min(9, total));
    const cols = count === 1 ? 1 : count === 2 ? 2 : count === 4 ? 2 : 3;
    const rows = Math.ceil(count / cols);
    const gapX = 20;
    const gapY = 18;

    const maxCardW = count === 1 ? 720 : cols === 2 ? 440 : 376;
    const maxCardH = count === 1 ? 500 : rows === 1 ? 360 : rows === 2 ? 290 : 240;

    const availW = Math.max(260, stageW - gapX * (cols - 1) - 16);
    const availH = Math.max(190, stageH - gapY * (rows - 1) - 16);

    const cw = Math.min(maxCardW, Math.floor(availW / cols));
    const ch = Math.min(maxCardH, Math.floor(availH / rows));

    const row = Math.floor(index / cols);
    const col = index % cols;
    const itemsInRow = row === rows - 1 ? count - row * cols : cols;

    const rowW = itemsInRow * cw + (itemsInRow - 1) * gapX;
    const totalH = rows * ch + (rows - 1) * gapY;

    const startX = Math.max(8, Math.round((stageW - rowW) / 2));
    const startY = Math.max(6, Math.round((stageH - totalH) / 2));

    return {
      x: startX + col * (cw + gapX),
      y: startY + row * (ch + gapY),
      w: cw,
      h: ch,
    };
  }

  function layoutCardsInStage() {
    const stageRect = dom.cardsStage.getBoundingClientRect();
    if (stageRect.width < 40 || stageRect.height < 40) return;

    const cards = state.cards;
    anim.cardRects.clear();

    cards.forEach((card, idx) => {
      const el = dom.cardsStage.querySelector(`.hearth-card[data-card-id="${CSS.escape(card.id)}"]`);
      if (!el) return;
      if (state.expandedCardId === card.id) {
        const ew = Math.round(Math.min(1040, Math.max(460, stageRect.width * 0.88)));
        const eh = Math.round(Math.min(740, Math.max(380, stageRect.height * 0.84)));
        const eleft = Math.round(Math.max(8, (stageRect.width - ew) / 2));
        const etop = Math.round(Math.max(6, (stageRect.height - eh) / 2));
        el.style.left = `${eleft}px`;
        el.style.top = `${etop}px`;
        el.style.width = `${ew}px`;
        el.style.height = `${eh}px`;
        anim.cardRects.set(card.id, {
          x: stageRect.left + eleft,
          y: stageRect.top + etop,
          w: ew,
          h: eh,
        });
        return;
      }
      const auto = computeAutoRect(idx, cards.length, stageRect.width, stageRect.height);
      let left = auto.x;
      let top = auto.y;
      if (card.pos && typeof card.pos.nx === "number" && typeof card.pos.ny === "number") {
        left = Math.round(clamp(card.pos.nx * stageRect.width, 4, Math.max(4, stageRect.width - auto.w - 4)));
        top = Math.round(clamp(card.pos.ny * stageRect.height, 4, Math.max(4, stageRect.height - auto.h - 4)));
      }
      el.style.left = `${left}px`;
      el.style.top = `${top}px`;
      el.style.width = `${auto.w}px`;
      el.style.height = `${auto.h}px`;

      anim.cardRects.set(card.id, {
        x: stageRect.left + left,
        y: stageRect.top + top,
        w: auto.w,
        h: auto.h,
      });
    });
  }

  function updateSingleCardViewportRect(cardId, el) {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) {
      anim.cardRects.set(cardId, { x: r.left, y: r.top, w: r.width, h: r.height });
    }
  }

  // --- Persistence Helpers for Space Widgets ---
  const saveTimers = new Map();
  function persistSpaceData(cardId, extraPatch = {}) {
    const data = state.spaces[cardId] || {};
    if (saveTimers.has(cardId)) {
      clearTimeout(saveTimers.get(cardId));
    }
    const timer = setTimeout(() => {
      saveTimers.delete(cardId);
      api(`/api/spaces/${encodeURIComponent(cardId)}`, {
        method: "PATCH",
        body: JSON.stringify({ data, ...extraPatch }),
      }).catch(() => {});
    }, 120);
    saveTimers.set(cardId, timer);
  }

  function persistCardPosition(cardId, nx, ny) {
    const card = state.cards.find((c) => c.id === cardId);
    if (card) {
      card.pos = { nx: Number(nx.toFixed(4)), ny: Number(ny.toFixed(4)) };
    }
    api(`/api/spaces/${encodeURIComponent(cardId)}`, {
      method: "PATCH",
      body: JSON.stringify({ pos: { nx: Number(nx.toFixed(4)), ny: Number(ny.toFixed(4)) } }),
    }).catch(() => {});
  }

  // --- Interactive Card Widget Renderers ---
  const WEBAPP_SANDBOX_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:; font-src data:; form-action 'none';";
  const activeTimerIntervals = new Map();
  const activeWebAppFrames = new Map();

  window.addEventListener("message", (ev) => {
    const msg = ev && ev.data;
    if (!msg || msg.type !== "hearth:webapp:save") return;
    const cid = String(msg.cardId || "").trim();
    if (!cid) return;
    const frame = activeWebAppFrames.get(cid);
    if (!frame || ev.source !== frame.contentWindow) return;
    const data = state.spaces[cid] || {};
    data.app_state = msg.state && typeof msg.state === "object" ? msg.state : {};
    state.spaces[cid] = data;
    persistSpaceData(cid);
  });

  function buildSandboxedWebAppSrcdoc(rawHtml, appState, cardId) {
    let doc = String(rawHtml || "").trim() || "<!DOCTYPE html><html><head></head><body></body></html>";
    doc = doc.replace(/<meta[^>]+http-equiv\s*=\s*['"]?refresh['"]?[^>]*>/gi, "");
    const safeState = JSON.stringify(appState && typeof appState === "object" ? appState : {}).replace(/<\//g, "<\\/");
    const safeCid = JSON.stringify(String(cardId || "")).replace(/<\//g, "<\\/");
    const injected =
      `<meta http-equiv="Content-Security-Policy" content="${WEBAPP_SANDBOX_CSP}" />` +
      `<script>(function(){var _s=${safeState};var _cid=${safeCid};` +
      "window.hearthState={load:function(){try{return JSON.parse(JSON.stringify(_s));}catch(_){return {};}}," +
      "save:function(o){try{_s=(o&&typeof o==='object')?JSON.parse(JSON.stringify(o)):{};}catch(_){_s={};}" +
      "try{window.parent.postMessage({type:'hearth:webapp:save',cardId:_cid,state:_s},'*');}catch(_){}return _s;}};" +
      "})();<" + "/script>";
    if (/<head[^>]*>/i.test(doc)) return doc.replace(/<head[^>]*>/i, (m) => `${m}\n${injected}\n`);
    if (/<html[^>]*>/i.test(doc)) return doc.replace(/<html[^>]*>/i, (m) => `${m}<head>${injected}</head>`);
    return `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8" />${injected}</head><body>${doc}</body></html>`;
  }

  function renderSafeMarkdownHtml(md) {
    const lines = String(md || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let inList = false;
    const inline = (txt) => escapeHtml(txt)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");
    for (const line of lines) {
      const task = line.match(/^\s*-\s*\[([ xX])\]\s+(.*)$/);
      const bullet = line.match(/^\s*[-*]\s+(.*)$/);
      const hdr = line.match(/^(#{1,3})\s+(.*)$/);
      if (task) {
        if (!inList) { out.push('<ul class="md-list">'); inList = true; }
        const checked = task[1].toLowerCase() === "x";
        out.push(`<li class="md-task${checked ? " done" : ""}"><span>${checked ? "☑" : "☐"}</span> ${inline(task[2])}</li>`);
      } else if (bullet) {
        if (!inList) { out.push('<ul class="md-list">'); inList = true; }
        out.push(`<li>${inline(bullet[1])}</li>`);
      } else {
        if (inList) { out.push("</ul>"); inList = false; }
        if (hdr) {
          const lvl = Math.min(4, hdr[1].length + 1);
          out.push(`<h${lvl} class="md-h">${inline(hdr[2])}</h${lvl}>`);
        } else if (line.trim()) {
          out.push(`<p class="md-p">${inline(line)}</p>`);
        }
      }
    }
    if (inList) out.push("</ul>");
    return out.join("") || '<p class="md-p md-empty">Start writing Markdown…</p>';
  }

  function triggerLocalDownload(filename, content, mimeType) {
    try {
      const a = document.createElement("a");
      a.href = String(content || "").startsWith("data:")
        ? content
        : URL.createObjectURL(new Blob([content], { type: mimeType || "text/plain" }));
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
    } catch (_) {}
  }

  function popoutSpaceApp(card) {
    if (!card || !card.id) return;
    const port = Number(window.location.port || 47942) || 47942;
    if (isRemoteWebRuntime()) {
      window.open(`/app/${encodeURIComponent(card.id)}`, "_blank", "noopener");
      return;
    }
    invokeNativeAction("hearth.popout_app", { card_id: card.id, port });
  }

  async function refineCardApp(card, instruction, cardEl) {
    const inst = String(instruction || "").trim();
    if (!card || !card.id || !inst) return;
    const inp = cardEl && cardEl.querySelector(".card-refine-input");
    const btn = cardEl && cardEl.querySelector(".card-refine-submit");
    if (btn) { btn.disabled = true; btn.textContent = "Refining…"; }
    if (dom.privacyCaption) {
      dom.privacyCaption.textContent = `✦ Refining ${card.title} locally…`;
    }
    try {
      const res = await api(`/api/spaces/${encodeURIComponent(card.id)}/refine`, {
        method: "POST",
        body: JSON.stringify({ instruction: inst, use_llm: true }),
      });
      if (res && res.ok && res.data) {
        if (res.state && Array.isArray(res.state.cards)) {
          state.cards = res.state.cards;
        } else {
          card.kind = res.data.kind || "webapp";
        }
        state.spaces[card.id] = res.data;
        state.expandedCardId = card.id;
        if (inp) inp.value = "";
        renderCardsStage();
        if (dom.privacyCaption) {
          dom.privacyCaption.textContent = `✦ Refined ${card.title} · ${res.engine || "$0 local"}`;
          setTimeout(restorePrivacyCaption, 3800);
        }
      }
    } catch (_) {
      if (dom.privacyCaption) {
        dom.privacyCaption.textContent = "Refinement paused — local server unavailable";
        setTimeout(restorePrivacyCaption, 3200);
      }
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "✦ Refine"; }
    }
  }

  async function revertCardApp(card) {
    if (!card || !card.id) return;
    try {
      const res = await api(`/api/spaces/${encodeURIComponent(card.id)}/revert`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      if (res && res.ok && res.data) {
        if (res.state && Array.isArray(res.state.cards)) {
          state.cards = res.state.cards;
        } else {
          card.kind = res.data.kind || card.kind;
        }
        state.spaces[card.id] = res.data;
        renderCardsStage();
        if (dom.privacyCaption) {
          dom.privacyCaption.textContent = `↶ Reverted ${card.title} to previous version`;
          setTimeout(restorePrivacyCaption, 3200);
        }
      }
    } catch (_) {}
  }

  function renderCardBody(card, bodyEl, badgeEl) {
    if (activeTimerIntervals.has(card.id)) {
      clearInterval(activeTimerIntervals.get(card.id));
      activeTimerIntervals.delete(card.id);
    }
    activeWebAppFrames.delete(card.id);
    const data = state.spaces[card.id] || {};
    const kind = String(data.kind || card.kind || "lines").toLowerCase();
    bodyEl.innerHTML = "";

    if (kind === "webapp") {
      renderWebAppWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "notes") {
      renderNotesWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "kanban") {
      renderKanbanWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "timer") {
      renderTimerWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "table") {
      renderTableWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "canvas") {
      renderCanvasWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "flashcards") {
      renderFlashcardsWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "tiles" || card.id === "recipes") {
      renderRecipesWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "bars" || card.id === "invoices") {
      renderInvoicesWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "calendar" || card.id === "study-planner") {
      renderStudyPlannerWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "progress" || card.id === "budget") {
      renderBudgetWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "heatmap" || card.id === "workouts") {
      renderWorkoutsWidget(card, data, bodyEl, badgeEl);
    } else if (kind === "journal" || card.id === "journal" || (Array.isArray(data.entries) && !Array.isArray(data.items))) {
      renderJournalWidget(card, data, bodyEl, badgeEl);
    } else {
      renderCustomChecklistWidget(card, data, bodyEl, badgeEl);
    }
  }

  function renderWebAppWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    const vCnt = Array.isArray(data.versions) ? data.versions.length : 0;
    badgeEl.textContent = vCnt > 0 ? `Interactive App · v${vCnt + 1}` : "Interactive App · $0 Local";
    badgeEl.hidden = false;
    const iframe = document.createElement("iframe");
    iframe.className = "hearth-webapp-frame";
    iframe.setAttribute("sandbox", "allow-scripts allow-forms allow-downloads");
    iframe.setAttribute("title", card.title || "Interactive App");
    iframe.srcdoc = buildSandboxedWebAppSrcdoc(data.html || "", data.app_state || {}, card.id);
    activeWebAppFrames.set(card.id, iframe);
    bodyEl.appendChild(iframe);
  }

  function renderNotesWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    if (!Array.isArray(data.notes) || !data.notes.length) {
      data.notes = [{
        id: "n1",
        title: card.title || "Note",
        body: `# ${card.title || "Notes"}\n\nStart writing in **Markdown** — toggle Preview anytime.\n`,
        tags: ["local"],
        pinned: true,
        updated_at: "Now",
      }];
    }
    let query = "";
    let previewMode = false;

    const wrap = document.createElement("div");
    wrap.className = "hearth-notes-app";
    wrap.innerHTML = `
      <aside class="notes-sidebar">
        <div class="notes-sb-top">
          <input class="inline-input notes-search" type="text" placeholder="Search…" aria-label="Search notes" />
          <button type="button" class="inline-add-btn notes-new" title="Create new note">+ New</button>
        </div>
        <div class="notes-list"></div>
      </aside>
      <section class="notes-editor">
        <div class="notes-ed-head">
          <input class="notes-title-inp" type="text" placeholder="Note title…" aria-label="Note title" />
          <button type="button" class="notes-tool-btn notes-pin" title="Pin note">Pin</button>
          <button type="button" class="notes-tool-btn notes-mode" title="Toggle Markdown preview">Preview</button>
          <button type="button" class="notes-tool-btn notes-export" title="Export Markdown (.md)">.md</button>
          <button type="button" class="notes-tool-btn notes-del" title="Delete note">×</button>
        </div>
        <div class="notes-tags-row"></div>
        <textarea class="notes-textarea" placeholder="Write in Markdown (# Heading, **bold**, - [ ] task)…"></textarea>
        <div class="notes-preview" hidden></div>
        <div class="notes-ed-foot">
          <span class="notes-stats">0 words · 0 chars</span>
          <span class="notes-updated">Local</span>
        </div>
      </section>
    `;
    bodyEl.appendChild(wrap);

    const listEl = wrap.querySelector(".notes-list");
    const titleInp = wrap.querySelector(".notes-title-inp");
    const ta = wrap.querySelector(".notes-textarea");
    const prevEl = wrap.querySelector(".notes-preview");
    const tagsRow = wrap.querySelector(".notes-tags-row");
    const statsEl = wrap.querySelector(".notes-stats");
    const updEl = wrap.querySelector(".notes-updated");
    const pinBtn = wrap.querySelector(".notes-pin");
    const modeBtn = wrap.querySelector(".notes-mode");

    const activeNote = () => data.notes.find((n) => n.id === data.active_id) || data.notes[0];

    const syncStats = (txt) => {
      const s = String(txt || "");
      const words = s.trim() ? s.trim().split(/\s+/).length : 0;
      statsEl.textContent = `${words} word${words === 1 ? "" : "s"} · ${s.length} chars`;
    };

    const draw = () => {
      const cur = activeNote();
      data.active_id = cur.id;
      badgeEl.textContent = `${data.notes.length} note${data.notes.length === 1 ? "" : "s"}`;
      badgeEl.hidden = false;

      const sorted = [...data.notes].sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)));
      const filtered = sorted.filter((n) => {
        if (!query) return true;
        return `${n.title || ""} ${n.body || ""} ${(n.tags || []).join(" ")}`.toLowerCase().includes(query);
      });
      listEl.innerHTML = "";
      filtered.forEach((n) => {
        const item = document.createElement("button");
        item.type = "button";
        item.className = `notes-sb-item${n.id === cur.id ? " active" : ""}`;
        const snippet = String(n.body || "").replace(/[#*_`[\]]/g, "").trim().slice(0, 44);
        item.innerHTML = `
          <div class="notes-sb-title">${n.pinned ? "📌 " : ""}${escapeHtml(n.title || "Untitled")}</div>
          <div class="notes-sb-sub">${escapeHtml(snippet || "Empty note")}</div>
        `;
        item.addEventListener("click", () => {
          data.active_id = n.id;
          state.spaces[card.id] = data;
          draw();
        });
        listEl.appendChild(item);
      });

      if (document.activeElement !== titleInp) titleInp.value = cur.title || "";
      if (document.activeElement !== ta) ta.value = cur.body || "";
      ta.hidden = previewMode;
      prevEl.hidden = !previewMode;
      if (previewMode) prevEl.innerHTML = renderSafeMarkdownHtml(cur.body || "");
      modeBtn.textContent = previewMode ? "Edit" : "Preview";
      pinBtn.textContent = cur.pinned ? "Unpin" : "Pin";
      syncStats(cur.body || "");
      updEl.textContent = cur.updated_at || "Local";

      tagsRow.innerHTML = "";
      (Array.isArray(cur.tags) ? cur.tags : []).forEach((tg, ti) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "notes-tag-chip";
        chip.textContent = `#${tg} ×`;
        chip.addEventListener("click", () => {
          cur.tags.splice(ti, 1);
          state.spaces[card.id] = data;
          persistSpaceData(card.id);
          draw();
        });
        tagsRow.appendChild(chip);
      });
      const tagInp = document.createElement("input");
      tagInp.type = "text";
      tagInp.className = "notes-tag-inp";
      tagInp.placeholder = "+ tag";
      tagInp.maxLength = 18;
      tagInp.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && tagInp.value.trim()) {
          ev.preventDefault();
          cur.tags = Array.isArray(cur.tags) ? cur.tags : [];
          const clean = tagInp.value.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
          if (clean && !cur.tags.includes(clean)) cur.tags.push(clean);
          state.spaces[card.id] = data;
          persistSpaceData(card.id);
          draw();
        }
      });
      tagsRow.appendChild(tagInp);
    };

    wrap.querySelector(".notes-search").addEventListener("input", (e) => {
      query = e.target.value.trim().toLowerCase();
      draw();
    });
    wrap.querySelector(".notes-new").addEventListener("click", () => {
      const nowStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      const nn = { id: `n_${Date.now()}`, title: "Untitled Note", body: "", tags: [], pinned: false, updated_at: `Today · ${nowStr}` };
      data.notes.unshift(nn);
      data.active_id = nn.id;
      previewMode = false;
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
      draw();
      titleInp.focus();
      titleInp.select();
    });
    titleInp.addEventListener("input", () => {
      const cur = activeNote();
      cur.title = titleInp.value;
      cur.updated_at = `Today · ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
      const sbActive = listEl.querySelector(".notes-sb-item.active .notes-sb-title");
      if (sbActive) sbActive.textContent = `${cur.pinned ? "📌 " : ""}${cur.title || "Untitled"}`;
    });
    ta.addEventListener("input", () => {
      const cur = activeNote();
      cur.body = ta.value;
      cur.updated_at = `Today · ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
      state.spaces[card.id] = data;
      syncStats(ta.value);
      updEl.textContent = cur.updated_at;
      persistSpaceData(card.id);
    });
    pinBtn.addEventListener("click", () => {
      const cur = activeNote();
      cur.pinned = !cur.pinned;
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
      draw();
    });
    modeBtn.addEventListener("click", () => {
      previewMode = !previewMode;
      draw();
    });
    wrap.querySelector(".notes-export").addEventListener("click", () => {
      const cur = activeNote();
      const slug = (cur.title || card.id || "note").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "note";
      triggerLocalDownload(`${slug}.md`, `# ${cur.title || "Note"}\n\n${cur.body || ""}\n`, "text/markdown");
    });
    wrap.querySelector(".notes-del").addEventListener("click", () => {
      if (data.notes.length <= 1) return;
      const idx = data.notes.findIndex((n) => n.id === data.active_id);
      if (idx >= 0) data.notes.splice(idx, 1);
      data.active_id = data.notes[0].id;
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
      draw();
    });
    draw();
  }

  function renderKanbanWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    const cols = Array.isArray(data.columns) && data.columns.length
      ? data.columns
      : [{ id: "todo", title: "To Do" }, { id: "doing", title: "In Progress" }, { id: "done", title: "Done" }];
    if (!Array.isArray(data.cards)) data.cards = [];
    const doneCnt = data.cards.filter((c) => c.col === "done").length;
    const pct = data.cards.length ? Math.round((doneCnt / data.cards.length) * 100) : 0;
    badgeEl.textContent = `${doneCnt}/${data.cards.length} done (${pct}%)`;
    badgeEl.hidden = false;

    const prog = document.createElement("div");
    prog.className = "kanban-prog-bar";
    prog.innerHTML = `<div class="kanban-prog-fill" style="width:${pct}%"></div>`;
    bodyEl.appendChild(prog);

    const grid = document.createElement("div");
    grid.className = "kanban-grid";
    cols.forEach((col, cIdx) => {
      const colEl = document.createElement("div");
      colEl.className = "kanban-col";
      const colCards = data.cards.filter((c) => c.col === col.id);
      colEl.innerHTML = `
        <div class="kanban-col-head"><span>${escapeHtml(col.title)}</span><span class="kanban-col-cnt">${colCards.length}</span></div>
        <div class="kanban-col-body"></div>
      `;
      const cBody = colEl.querySelector(".kanban-col-body");
      colCards.forEach((kc) => {
        const el = document.createElement("div");
        el.className = "kanban-card";
        const pri = String(kc.priority || "Med");
        el.innerHTML = `
          <div class="kanban-card-top">
            <span class="kanban-pri pri-${escapeHtml(pri.toLowerCase())}">${escapeHtml(pri)}</span>
            <button type="button" class="recipe-del" title="Remove card">×</button>
          </div>
          <div class="kanban-card-title">${escapeHtml(kc.title || "Task")}</div>
          <div class="kanban-card-moves">
            ${cIdx > 0 ? '<button type="button" class="kb-mv" data-d="-1" title="Move left">←</button>' : ""}
            ${cIdx < cols.length - 1 ? '<button type="button" class="kb-mv" data-d="1" title="Move right">→</button>' : ""}
          </div>
        `;
        el.querySelector(".recipe-del").addEventListener("click", () => {
          data.cards = data.cards.filter((x) => x.id !== kc.id);
          state.spaces[card.id] = data;
          renderKanbanWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        });
        el.querySelectorAll(".kb-mv").forEach((mv) => {
          mv.addEventListener("click", () => {
            const targetCol = cols[cIdx + Number(mv.dataset.d || 0)];
            if (targetCol) {
              kc.col = targetCol.id;
              state.spaces[card.id] = data;
              renderKanbanWidget(card, data, bodyEl, badgeEl);
              persistSpaceData(card.id);
            }
          });
        });
        cBody.appendChild(el);
      });
      grid.appendChild(colEl);
    });
    bodyEl.appendChild(grid);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" data-f="title" type="text" placeholder="Add task to ${escapeHtml(cols[0].title)}…" maxlength="90" />
      <select class="inline-select" data-f="pri" aria-label="Priority">
        <option value="High">High</option>
        <option value="Med" selected>Med</option>
        <option value="Low">Low</option>
      </select>
      <button type="submit" class="inline-add-btn">+ Card</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = form.querySelector('[data-f="title"]');
      const pri = form.querySelector('[data-f="pri"]').value || "Med";
      const val = inp.value.trim();
      if (!val) return;
      data.cards.unshift({ id: `k_${Date.now()}`, col: cols[0].id, title: val, priority: pri });
      state.spaces[card.id] = data;
      renderKanbanWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  function renderTimerWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    const presets = Array.isArray(data.presets) && data.presets.length
      ? data.presets
      : [{ label: "Focus 25m", minutes: 25 }, { label: "Short 5m", minutes: 5 }, { label: "Long 15m", minutes: 15 }];
    if (!Array.isArray(data.sessions)) data.sessions = [];
    let totalSecs = Math.max(60, Number(data.selected_minutes || 25) * 60);
    let remSecs = totalSecs;
    let running = false;

    const wrap = document.createElement("div");
    wrap.className = "hearth-timer-app";
    wrap.innerHTML = `
      <div class="timer-ring-wrap">
        <svg class="timer-svg" viewBox="0 0 120 120" aria-hidden="true">
          <circle class="timer-track" cx="60" cy="60" r="52" />
          <circle class="timer-arc" cx="60" cy="60" r="52" stroke-dasharray="326.73" stroke-dashoffset="0" />
        </svg>
        <div class="timer-readout">25:00</div>
      </div>
      <div class="timer-presets"></div>
      <div class="timer-controls">
        <button type="button" class="inline-add-btn timer-start">Start</button>
        <button type="button" class="notes-tool-btn timer-reset">Reset</button>
        <label class="timer-custom-lbl">Min <input class="inline-input timer-custom" type="number" min="1" max="180" value="${Math.round(totalSecs / 60)}" /></label>
      </div>
      <div class="timer-log"></div>
    `;
    bodyEl.appendChild(wrap);

    const arc = wrap.querySelector(".timer-arc");
    const readout = wrap.querySelector(".timer-readout");
    const startBtn = wrap.querySelector(".timer-start");
    const logEl = wrap.querySelector(".timer-log");
    const customInp = wrap.querySelector(".timer-custom");

    const playChime = () => {
      try {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return;
        const ctx = new AC();
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(660, ctx.currentTime);
        gain.gain.setValueAtTime(0.14, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.65);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start();
        osc.stop(ctx.currentTime + 0.65);
      } catch (_) {}
    };

    const draw = () => {
      const m = Math.floor(remSecs / 60);
      const s = remSecs % 60;
      readout.textContent = `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
      const frac = totalSecs > 0 ? (1 - remSecs / totalSecs) : 0;
      arc.setAttribute("stroke-dashoffset", String((326.73 * frac).toFixed(2)));
      badgeEl.textContent = `${data.sessions.length} session${data.sessions.length === 1 ? "" : "s"}`;
      badgeEl.hidden = false;
      logEl.innerHTML = data.sessions.slice(0, 5).map((ses) =>
        `<div class="timer-log-row"><span>✓ ${escapeHtml(ses.label || "Focus")}</span><span>${escapeHtml(ses.ts || "")}</span></div>`
      ).join("") || '<div class="timer-log-empty">Completed sessions are logged locally.</div>';
    };

    const stopInterval = () => {
      if (activeTimerIntervals.has(card.id)) {
        clearInterval(activeTimerIntervals.get(card.id));
        activeTimerIntervals.delete(card.id);
      }
      running = false;
    };

    presets.forEach((p) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "notes-tool-btn";
      btn.textContent = p.label;
      btn.addEventListener("click", () => {
        stopInterval();
        startBtn.textContent = "Start";
        data.selected_minutes = p.minutes;
        totalSecs = Math.max(60, Number(p.minutes || 25) * 60);
        remSecs = totalSecs;
        customInp.value = String(p.minutes);
        state.spaces[card.id] = data;
        persistSpaceData(card.id);
        draw();
      });
      wrap.querySelector(".timer-presets").appendChild(btn);
    });

    customInp.addEventListener("change", () => {
      const mins = Math.max(1, Math.min(180, parseInt(customInp.value, 10) || 25));
      stopInterval();
      startBtn.textContent = "Start";
      data.selected_minutes = mins;
      totalSecs = mins * 60;
      remSecs = totalSecs;
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
      draw();
    });

    startBtn.addEventListener("click", () => {
      if (running) {
        stopInterval();
        startBtn.textContent = "Resume";
        return;
      }
      running = true;
      startBtn.textContent = "Pause";
      const handle = setInterval(() => {
        if (!document.body.contains(wrap)) { stopInterval(); return; }
        if (remSecs > 0) {
          remSecs -= 1;
          draw();
        } else {
          stopInterval();
          startBtn.textContent = "Start";
          playChime();
          const ts = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
          data.sessions.unshift({ label: `${Math.round(totalSecs / 60)}m Focus`, ts });
          data.sessions = data.sessions.slice(0, 30);
          remSecs = totalSecs;
          state.spaces[card.id] = data;
          persistSpaceData(card.id);
          draw();
        }
      }, 1000);
      activeTimerIntervals.set(card.id, handle);
    });

    wrap.querySelector(".timer-reset").addEventListener("click", () => {
      stopInterval();
      startBtn.textContent = "Start";
      remSecs = totalSecs;
      draw();
    });
    draw();
  }

  function renderTableWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    if (!Array.isArray(data.columns) || !data.columns.length) data.columns = ["Item", "Category", "Value", "Notes"];
    if (!Array.isArray(data.rows)) data.rows = [];
    let filterQ = "";

    const bar = document.createElement("div");
    bar.className = "table-toolbar";
    bar.innerHTML = `
      <input class="inline-input table-filter" type="text" placeholder="Filter rows…" aria-label="Filter table" />
      <button type="button" class="notes-tool-btn tbl-row">+ Row</button>
      <button type="button" class="notes-tool-btn tbl-col">+ Col</button>
      <button type="button" class="notes-tool-btn tbl-csv">CSV</button>
    `;
    bodyEl.appendChild(bar);

    const sc = document.createElement("div");
    sc.className = "table-scroll";
    bodyEl.appendChild(sc);

    const sumBar = document.createElement("div");
    sumBar.className = "table-summary";
    bodyEl.appendChild(sumBar);

    const updateSummary = () => {
      const parts = [`COUNT: ${data.rows.length}`];
      data.columns.forEach((col, ci) => {
        const nums = data.rows
          .map((r) => parseFloat(String(r[ci] == null ? "" : r[ci]).replace(/[$,]/g, "")))
          .filter((n) => Number.isFinite(n));
        if (nums.length > 0 && nums.length >= Math.ceil(data.rows.length * 0.5)) {
          const sum = nums.reduce((a, b) => a + b, 0);
          parts.push(`${col}: SUM ${Number(sum.toFixed(2))} · AVG ${Number((sum / nums.length).toFixed(2))}`);
        }
      });
      sumBar.textContent = parts.join("   |   ");
    };

    const draw = () => {
      badgeEl.textContent = `${data.rows.length}×${data.columns.length} sheet`;
      badgeEl.hidden = false;
      const rows = data.rows
        .map((r, i) => ({ r, i }))
        .filter((x) => !filterQ || x.r.join(" ").toLowerCase().includes(filterQ));

      const tbl = document.createElement("table");
      tbl.className = "hearth-sheet";
      const thead = document.createElement("thead");
      const htr = document.createElement("tr");
      data.columns.forEach((col, ci) => {
        const th = document.createElement("th");
        const inp = document.createElement("input");
        inp.className = "sheet-hdr-inp";
        inp.value = col;
        inp.addEventListener("change", () => {
          data.columns[ci] = inp.value.trim() || `Col ${ci + 1}`;
          state.spaces[card.id] = data;
          persistSpaceData(card.id);
          updateSummary();
        });
        th.appendChild(inp);
        htr.appendChild(th);
      });
      htr.appendChild(document.createElement("th"));
      thead.appendChild(htr);
      tbl.appendChild(thead);

      const tbody = document.createElement("tbody");
      rows.forEach(({ r, i }) => {
        const tr = document.createElement("tr");
        data.columns.forEach((_, ci) => {
          const td = document.createElement("td");
          const inp = document.createElement("input");
          inp.className = "sheet-cell-inp";
          inp.value = r[ci] != null ? String(r[ci]) : "";
          inp.addEventListener("input", () => {
            r[ci] = inp.value;
            state.spaces[card.id] = data;
            persistSpaceData(card.id);
            updateSummary();
          });
          td.appendChild(inp);
          tr.appendChild(td);
        });
        const dtd = document.createElement("td");
        const dbtn = document.createElement("button");
        dbtn.type = "button";
        dbtn.className = "recipe-del";
        dbtn.textContent = "×";
        dbtn.addEventListener("click", () => {
          data.rows.splice(i, 1);
          state.spaces[card.id] = data;
          persistSpaceData(card.id);
          draw();
        });
        dtd.appendChild(dbtn);
        tr.appendChild(dtd);
        tbody.appendChild(tr);
      });
      tbl.appendChild(tbody);
      sc.innerHTML = "";
      sc.appendChild(tbl);
      updateSummary();
    };

    bar.querySelector(".table-filter").addEventListener("input", (e) => {
      filterQ = e.target.value.trim().toLowerCase();
      draw();
    });
    bar.querySelector(".tbl-row").addEventListener("click", () => {
      data.rows.push(data.columns.map(() => ""));
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
      draw();
    });
    bar.querySelector(".tbl-col").addEventListener("click", () => {
      data.columns.push(`Col ${data.columns.length + 1}`);
      data.rows.forEach((r) => r.push(""));
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
      draw();
    });
    bar.querySelector(".tbl-csv").addEventListener("click", () => {
      const csvLine = (arr) => arr.map((v) => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`).join(",");
      const csv = [csvLine(data.columns), ...data.rows.map(csvLine)].join("\n") + "\n";
      triggerLocalDownload(`${card.id || "sheet"}.csv`, csv, "text/csv");
    });
    draw();
  }

  function renderCanvasWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    const colors = ["#f4a261", "#ffcf5c", "#38bdf8", "#34d399", "#a78bfa", "#f8fafc"];
    const sizes = [2, 5, 10];
    let curColor = data.brush_color || colors[0];
    let curSize = Number(data.brush_size || 5);
    let erasing = false;
    const undoStack = [];
    badgeEl.textContent = "Sketch Canvas";
    badgeEl.hidden = false;

    const tb = document.createElement("div");
    tb.className = "canvas-toolbar";
    colors.forEach((c) => {
      const sw = document.createElement("button");
      sw.type = "button";
      sw.className = `canvas-swatch${c === curColor ? " active" : ""}`;
      sw.style.background = c;
      sw.title = c;
      sw.addEventListener("click", () => {
        erasing = false;
        curColor = c;
        data.brush_color = c;
        tb.querySelectorAll(".canvas-swatch").forEach((x) => x.classList.remove("active"));
        sw.classList.add("active");
        erBtn.classList.remove("active");
      });
      tb.appendChild(sw);
    });
    sizes.forEach((sz) => {
      const sb = document.createElement("button");
      sb.type = "button";
      sb.className = `notes-tool-btn canvas-sz${sz === curSize ? " active" : ""}`;
      sb.textContent = `${sz}px`;
      sb.addEventListener("click", () => {
        curSize = sz;
        data.brush_size = sz;
        tb.querySelectorAll(".canvas-sz").forEach((x) => x.classList.remove("active"));
        sb.classList.add("active");
      });
      tb.appendChild(sb);
    });
    const erBtn = document.createElement("button");
    erBtn.type = "button"; erBtn.className = "notes-tool-btn"; erBtn.textContent = "Eraser";
    erBtn.addEventListener("click", () => {
      erasing = !erasing;
      erBtn.classList.toggle("active", erasing);
    });
    const unBtn = document.createElement("button");
    unBtn.type = "button"; unBtn.className = "notes-tool-btn"; unBtn.textContent = "Undo";
    const clBtn = document.createElement("button");
    clBtn.type = "button"; clBtn.className = "notes-tool-btn"; clBtn.textContent = "Clear";
    const pngBtn = document.createElement("button");
    pngBtn.type = "button"; pngBtn.className = "notes-tool-btn"; pngBtn.textContent = "PNG";
    tb.append(erBtn, unBtn, clBtn, pngBtn);
    bodyEl.appendChild(tb);

    const cv = document.createElement("canvas");
    cv.className = "hearth-draw-canvas";
    cv.width = 860;
    cv.height = 460;
    bodyEl.appendChild(cv);

    const ctx = cv.getContext("2d");
    const bg = data.bg || "#0b0d13";
    if (ctx) {
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, cv.width, cv.height);
      if (data.data_url) {
        const im = new Image();
        im.onload = () => ctx.drawImage(im, 0, 0, cv.width, cv.height);
        im.src = data.data_url;
      }
    }
    let drawing = false;
    const toCanvasPt = (e) => {
      const r = cv.getBoundingClientRect();
      return [
        (e.clientX - r.left) * (cv.width / Math.max(1, r.width)),
        (e.clientY - r.top) * (cv.height / Math.max(1, r.height)),
      ];
    };
    cv.addEventListener("pointerdown", (e) => {
      if (!ctx) return;
      e.stopPropagation();
      undoStack.push(cv.toDataURL("image/png"));
      if (undoStack.length > 18) undoStack.shift();
      drawing = true;
      const [x, y] = toCanvasPt(e);
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = erasing ? bg : curColor;
      ctx.lineWidth = erasing ? curSize * 3 : curSize;
      try { cv.setPointerCapture(e.pointerId); } catch (_) {}
    });
    cv.addEventListener("pointermove", (e) => {
      if (!drawing || !ctx) return;
      const [x, y] = toCanvasPt(e);
      ctx.lineTo(x, y);
      ctx.stroke();
    });
    const finishStroke = () => {
      if (!drawing) return;
      drawing = false;
      data.data_url = cv.toDataURL("image/png");
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
    };
    cv.addEventListener("pointerup", finishStroke);
    cv.addEventListener("pointercancel", finishStroke);

    unBtn.addEventListener("click", () => {
      const prev = undoStack.pop();
      if (!prev || !ctx) return;
      const im = new Image();
      im.onload = () => {
        ctx.clearRect(0, 0, cv.width, cv.height);
        ctx.drawImage(im, 0, 0);
        data.data_url = prev;
        state.spaces[card.id] = data;
        persistSpaceData(card.id);
      };
      im.src = prev;
    });
    clBtn.addEventListener("click", () => {
      if (!ctx) return;
      undoStack.push(cv.toDataURL("image/png"));
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, cv.width, cv.height);
      data.data_url = "";
      state.spaces[card.id] = data;
      persistSpaceData(card.id);
    });
    pngBtn.addEventListener("click", () => {
      triggerLocalDownload(`${card.id || "sketch"}.png`, cv.toDataURL("image/png"), "image/png");
    });
  }

  function renderFlashcardsWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    if (!Array.isArray(data.cards) || !data.cards.length) {
      data.cards = [{ id: "f1", front: "Front", back: "Back", level: 0 }];
    }
    let flipped = false;
    const wrap = document.createElement("div");
    wrap.className = "hearth-flash-app";
    bodyEl.appendChild(wrap);

    const draw = () => {
      const idx = Math.max(0, Math.min(data.cards.length - 1, Number(data.current_index || 0)));
      data.current_index = idx;
      const fc = data.cards[idx];
      const mastered = data.cards.filter((c) => Number(c.level || 0) >= 2).length;
      badgeEl.textContent = `${mastered}/${data.cards.length} mastered`;
      badgeEl.hidden = false;
      wrap.innerHTML = `
        <div class="fc-meta">
          <span>Card ${idx + 1} / ${data.cards.length}</span>
          <button type="button" class="notes-tool-btn fc-shuf">Shuffle</button>
        </div>
        <button type="button" class="fc-stage${flipped ? " flipped" : ""}">
          <span class="fc-side-lbl">${flipped ? "BACK" : "FRONT"}</span>
          <span class="fc-text">${escapeHtml(flipped ? (fc.back || "") : (fc.front || ""))}</span>
          <span class="fc-hint">Click to flip</span>
        </button>
        <div class="fc-rate-row">
          <button type="button" class="notes-tool-btn fc-rate" data-lvl="0">Again</button>
          <button type="button" class="notes-tool-btn fc-rate" data-lvl="1">Good</button>
          <button type="button" class="inline-add-btn fc-rate" data-lvl="2">Easy</button>
        </div>
        <form class="inline-add-form fc-add">
          <input class="inline-input" data-f="front" type="text" placeholder="Front…" maxlength="120" />
          <input class="inline-input" data-f="back" type="text" placeholder="Back…" maxlength="120" />
          <button type="submit" class="inline-add-btn">+ Card</button>
        </form>
      `;
      wrap.querySelector(".fc-stage").addEventListener("click", () => {
        flipped = !flipped;
        draw();
      });
      wrap.querySelector(".fc-shuf").addEventListener("click", () => {
        data.cards.sort(() => Math.random() - 0.5);
        data.current_index = 0;
        flipped = false;
        state.spaces[card.id] = data;
        persistSpaceData(card.id);
        draw();
      });
      wrap.querySelectorAll(".fc-rate").forEach((b) => {
        b.addEventListener("click", () => {
          fc.level = Number(b.dataset.lvl || 0);
          data.current_index = (idx + 1) % data.cards.length;
          flipped = false;
          state.spaces[card.id] = data;
          persistSpaceData(card.id);
          draw();
        });
      });
      wrap.querySelector(".fc-add").addEventListener("submit", (e) => {
        e.preventDefault();
        const f = wrap.querySelector('[data-f="front"]').value.trim();
        const bk = wrap.querySelector('[data-f="back"]').value.trim();
        if (!f || !bk) return;
        data.cards.push({ id: `f_${Date.now()}`, front: f, back: bk, level: 0 });
        state.spaces[card.id] = data;
        persistSpaceData(card.id);
        draw();
      });
    };
    draw();
  }

  function renderRecipesWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    if (!Array.isArray(data.items)) data.items = [];
    const remaining = data.items.filter((i) => !i.done).length;
    badgeEl.textContent = `${data.items.length} saved`;
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";
    const swatches = [PALETTE.terracotta, PALETTE.amber, PALETTE.gold, PALETTE.clay];

    data.items.forEach((item, idx) => {
      const row = document.createElement("div");
      row.className = `recipe-row${item.done ? " done" : ""}`;
      const swColor = item.color || swatches[idx % swatches.length];
      const ingrText = Array.isArray(item.ingredients) && item.ingredients.length
        ? item.ingredients.slice(0, 3).join(" · ")
        : (item.meta || "Family favorite");
      row.innerHTML = `
        <div class="recipe-swatch" style="background:${escapeHtml(swColor)}">${item.done ? "✓" : ""}</div>
        <div class="recipe-info">
          <div class="recipe-name">${escapeHtml(item.title || item.text || "Recipe")}</div>
          <div class="recipe-sub">${escapeHtml(ingrText)}</div>
        </div>
        <button type="button" class="recipe-del" title="Remove">×</button>
      `;
      row.addEventListener("click", (e) => {
        if (e.target.closest(".recipe-del")) return;
        item.done = !item.done;
        state.spaces[card.id] = data;
        renderRecipesWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      row.querySelector(".recipe-del").addEventListener("click", (e) => {
        e.stopPropagation();
        data.items.splice(idx, 1);
        state.spaces[card.id] = data;
        renderRecipesWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" type="text" placeholder="Add recipe or ingredient…" maxlength="80" />
      <button type="submit" class="inline-add-btn">+ Add</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = form.querySelector("input");
      const val = inp.value.trim();
      if (!val) return;
      data.items.unshift({
        id: `r_${Date.now()}`,
        title: val,
        meta: "Added locally",
        color: swatches[data.items.length % swatches.length],
        done: false,
        ingredients: ["Fresh local note"],
      });
      inp.value = "";
      state.spaces[card.id] = data;
      renderRecipesWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
    if (remaining === 0 && data.items.length > 0) {
      badgeEl.textContent = "All prepped";
    }
  }

  function renderInvoicesWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    if (!Array.isArray(data.bills)) data.bills = [];
    const total = data.bills.reduce((acc, b) => acc + Number(b.amount || 0), 0);
    const unpaid = data.bills.filter((b) => !b.paid).reduce((acc, b) => acc + Number(b.amount || 0), 0);
    badgeEl.textContent = unpaid > 0 ? `$${unpaid.toFixed(0)} due` : "All paid";
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";
    data.bills.forEach((bill) => {
      const row = document.createElement("div");
      row.className = `invoice-row${bill.paid ? " paid" : ""}`;
      row.innerHTML = `
        <span class="invoice-dot ${bill.paid ? "paid" : "unpaid"}"></span>
        <span class="invoice-label">${escapeHtml(bill.label)}</span>
        <span class="invoice-amt">$${Number(bill.amount || 0).toFixed(0)}</span>
      `;
      row.title = bill.paid ? "Click to mark unpaid" : "Click to mark paid";
      row.addEventListener("click", () => {
        bill.paid = !bill.paid;
        state.spaces[card.id] = data;
        renderInvoicesWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const series = [...(Array.isArray(data.history) ? data.history.slice(-5) : [240, 310, 280, 360, 330]), Math.max(40, total)];
    const maxV = Math.max(100, ...series);
    const barW = 14;
    const gap = 8;
    const svgW = series.length * (barW + gap);
    const th = anim.theme;
    const barsSvg = series
      .map((val, i) => {
        const bh = Math.max(6, Math.round((val / maxV) * 38));
        const x = i * (barW + gap);
        const y = 42 - bh;
        const fill = i === series.length - 1 ? th.hexHi : th.hexPri;
        const op = i === series.length - 1 ? "0.98" : "0.68";
        return `<rect x="${x}" y="${y}" width="${barW}" height="${bh}" rx="3" fill="${fill}" fill-opacity="${op}" />`;
      })
      .join("");

    const chartWrap = document.createElement("div");
    chartWrap.className = "invoice-chart-wrap";
    chartWrap.innerHTML = `
      <svg class="invoice-svg" viewBox="0 0 ${svgW} 44" preserveAspectRatio="xMinYMax meet">${barsSvg}</svg>
      <div class="invoice-totals">
        <div class="invoice-total-val">$${total.toFixed(0)}</div>
        <div class="invoice-total-sub">${data.bills.filter((b) => b.paid).length}/${data.bills.length} paid</div>
      </div>
    `;
    bodyEl.appendChild(chartWrap);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" data-f="label" type="text" placeholder="Add bill…" maxlength="42" />
      <input class="inline-input inline-input-num" data-f="amt" type="text" inputmode="decimal" placeholder="$" maxlength="8" />
      <button type="submit" class="inline-add-btn">+</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const lbl = form.querySelector('[data-f="label"]').value.trim();
      const amt = parseFloat(String(form.querySelector('[data-f="amt"]').value || "").replace(/[^0-9.]/g, "") || "0");
      if (!lbl) return;
      data.bills.unshift({
        id: `b_${Date.now()}`,
        label: lbl,
        amount: Number.isFinite(amt) && amt > 0 ? amt : 45,
        due: "This month",
        paid: false,
      });
      state.spaces[card.id] = data;
      renderInvoicesWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  function openStudyRenameModal(currentLabel) {
    if (typeof window.showInputModal === "function") {
      return window.showInputModal({
        title: "Rename Study Block",
        message: "Enter a short subject label:",
        defaultValue: String(currentLabel || ""),
        placeholder: "Subject label",
        confirmLabel: "Rename",
      });
    }
    return new Promise((resolve) => {
      const backdrop = document.createElement("div");
      backdrop.className = "hearth-fallback-modal-backdrop";
      backdrop.setAttribute("role", "dialog");
      backdrop.setAttribute("aria-modal", "true");

      const card = document.createElement("div");
      card.className = "hearth-fallback-modal-card";

      const titleEl = document.createElement("div");
      titleEl.className = "hearth-fallback-modal-title";
      titleEl.textContent = "Rename Study Block";

      const inp = document.createElement("input");
      inp.type = "text";
      inp.className = "hearth-fallback-modal-input";
      inp.value = String(currentLabel || "");
      inp.placeholder = "Subject label";

      const actions = document.createElement("div");
      actions.className = "hearth-fallback-modal-actions";

      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "hearth-fallback-modal-btn";
      cancelBtn.textContent = "Cancel";

      const okBtn = document.createElement("button");
      okBtn.type = "button";
      okBtn.className = "hearth-fallback-modal-btn primary";
      okBtn.textContent = "Rename";

      let settled = false;
      const finish = (val) => {
        if (settled) return;
        settled = true;
        backdrop.remove();
        resolve(val);
      };

      cancelBtn.addEventListener("click", () => finish(null));
      okBtn.addEventListener("click", () => finish(inp.value.trim()));
      backdrop.addEventListener("click", (ev) => {
        if (ev.target === backdrop) finish(null);
      });
      inp.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          ev.stopPropagation();
          finish(inp.value.trim());
        } else if (ev.key === "Escape") {
          ev.preventDefault();
          ev.stopPropagation();
          finish(null);
        }
      });

      actions.appendChild(cancelBtn);
      actions.appendChild(okBtn);
      card.appendChild(titleEl);
      card.appendChild(inp);
      card.appendChild(actions);
      backdrop.appendChild(card);
      document.body.appendChild(backdrop);
      setTimeout(() => { inp.focus(); inp.select(); }, 0);
    });
  }

  function renderStudyPlannerWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    const days = Array.isArray(data.days) && data.days.length === 7 ? data.days : ["M", "T", "W", "T", "F", "S", "S"];
    const slots = Array.isArray(data.slots) && data.slots.length === 3 ? data.slots : ["AM", "PM", "Eve"];
    if (!Array.isArray(data.grid) || data.grid.length !== 3) {
      data.grid = [
        [1, 0, 2, 1, 0, 3, 0],
        [0, 3, 1, 0, 2, 0, 4],
        [2, 1, 0, 4, 3, 2, 1],
      ];
    }
    if (!Array.isArray(data.legend) || !data.legend.length) {
      data.legend = [
        { code: 1, label: "Math", color: PALETTE.amber },
        { code: 2, label: "Reading", color: PALETTE.terracotta },
        { code: 3, label: "Science", color: PALETTE.gold },
        { code: 4, label: "Music", color: PALETTE.slate },
      ];
    }

    const activeCount = data.grid.flat().filter((v) => v > 0).length;
    badgeEl.textContent = `${activeCount} blocks`;
    badgeEl.hidden = false;

    const dayRow = document.createElement("div");
    dayRow.className = "study-days";
    dayRow.innerHTML = `<span></span>` + days.map((d) => `<span class="study-day-lbl">${escapeHtml(d.slice(0, 3))}</span>`).join("");
    bodyEl.appendChild(dayRow);

    const gridEl = document.createElement("div");
    gridEl.className = "study-grid";

    data.grid.forEach((rowArr, rIdx) => {
      const rEl = document.createElement("div");
      rEl.className = "study-row";
      const sLbl = document.createElement("span");
      sLbl.className = "study-slot-lbl";
      sLbl.textContent = slots[rIdx] || `S${rIdx + 1}`;
      rEl.appendChild(sLbl);

      rowArr.forEach((val, cIdx) => {
        const cell = document.createElement("button");
        cell.type = "button";
        cell.className = "study-cell";
        const leg = data.legend.find((l) => l.code === val);
        cell.style.background = leg ? leg.color : STUDY_COLORS[val] || STUDY_COLORS[0];
        cell.title = `${days[cIdx]} ${slots[rIdx]}: ${leg ? leg.label : "Open"} (click to cycle)`;
        cell.addEventListener("click", () => {
          const nextVal = (Number(val || 0) + 1) % (data.legend.length + 1);
          data.grid[rIdx][cIdx] = nextVal;
          state.spaces[card.id] = data;
          renderStudyPlannerWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        });
        rEl.appendChild(cell);
      });
      gridEl.appendChild(rEl);
    });
    bodyEl.appendChild(gridEl);

    const legendEl = document.createElement("div");
    legendEl.className = "study-legend";
    data.legend.forEach((item) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "study-leg-chip";
      chip.title = "Click to rename subject";
      chip.innerHTML = `<span class="study-leg-dot" style="background:${escapeHtml(item.color)}"></span><span>${escapeHtml(item.label)}</span>`;
      chip.addEventListener("click", async () => {
        const renamed = await openStudyRenameModal(item.label);
        if (renamed && renamed.trim()) {
          item.label = renamed.trim().slice(0, 18);
          state.spaces[card.id] = data;
          renderStudyPlannerWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        }
      });
      legendEl.appendChild(chip);
    });
    bodyEl.appendChild(legendEl);
  }

  function renderBudgetWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    if (!Array.isArray(data.categories)) data.categories = [];
    const totalSpent = data.categories.reduce((a, c) => a + Number(c.spent || 0), 0);
    const totalLimit = data.categories.reduce((a, c) => a + Math.max(1, Number(c.limit || 100)), 0);
    const pct = totalLimit > 0 ? Math.round((totalSpent / totalLimit) * 100) : 0;
    badgeEl.textContent = `$${totalSpent} / $${totalLimit} (${pct}%)`;
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";
    const colors = [PALETTE.amber, PALETTE.gold, PALETTE.terracotta, PALETTE.clay];

    data.categories.forEach((cat, idx) => {
      const lim = Math.max(1, Number(cat.limit || 100));
      const sp = Math.max(0, Number(cat.spent || 0));
      const wPct = Math.min(100, Math.round((sp / lim) * 100));
      const col = cat.color || colors[idx % colors.length];

      const row = document.createElement("div");
      row.className = "budget-row";
      row.innerHTML = `
        <div class="budget-top">
          <span class="budget-name">${escapeHtml(cat.name)}</span>
          <div class="budget-nums">
            <button type="button" class="budget-step" data-d="-25" title="-$25">−</button>
            <span>$${sp}/$${lim}</span>
            <button type="button" class="budget-step" data-d="25" title="+$25">+</button>
          </div>
        </div>
        <div class="budget-track">
          <div class="budget-fill" style="width:${wPct}%;background:${escapeHtml(sp > lim ? PALETTE.terracotta : col)}"></div>
        </div>
      `;
      row.querySelectorAll(".budget-step").forEach((btn) => {
        btn.addEventListener("click", () => {
          const delta = Number(btn.dataset.d || 0);
          cat.spent = Math.max(0, sp + delta);
          state.spaces[card.id] = data;
          renderBudgetWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        });
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" data-f="name" type="text" placeholder="Category…" maxlength="32" />
      <input class="inline-input inline-input-num" data-f="limit" type="text" inputmode="numeric" placeholder="Limit" maxlength="7" />
      <button type="submit" class="inline-add-btn">+</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const nm = form.querySelector('[data-f="name"]').value.trim();
      const lim = parseInt(String(form.querySelector('[data-f="limit"]').value || "").replace(/[^0-9]/g, "") || "200", 10);
      if (!nm) return;
      data.categories.push({
        id: `c_${Date.now()}`,
        name: nm,
        spent: 0,
        limit: Number.isFinite(lim) && lim > 0 ? lim : 200,
        color: colors[data.categories.length % colors.length],
      });
      state.spaces[card.id] = data;
      renderBudgetWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  function renderJournalWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    if (!Array.isArray(data.entries)) data.entries = [];
    badgeEl.textContent = `${data.entries.length} notes`;
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";
    const dots = [anim.theme.hexHi, anim.theme.hexPri, anim.theme.hexSec];

    data.entries.forEach((entry, idx) => {
      const row = document.createElement("div");
      row.className = "journal-row";
      row.innerHTML = `
        <span class="journal-dot" style="background:${escapeHtml(entry.accent || dots[idx % dots.length])}"></span>
        <div class="journal-body">
          <div class="journal-text">${escapeHtml(entry.text)}</div>
          <div class="journal-ts">${escapeHtml(entry.ts || "Saved locally")}</div>
        </div>
        <button type="button" class="recipe-del" title="Delete note">×</button>
      `;
      row.querySelector(".recipe-del").addEventListener("click", () => {
        data.entries.splice(idx, 1);
        state.spaces[card.id] = data;
        renderJournalWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" type="text" placeholder="Write a moment…" maxlength="140" />
      <button type="submit" class="inline-add-btn">Save</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = form.querySelector("input");
      const txt = inp.value.trim();
      if (!txt) return;
      const now = new Date();
      const ts = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      data.entries.unshift({
        id: `j_${Date.now()}`,
        ts: `Today · ${ts}`,
        text: txt,
        accent: dots[data.entries.length % dots.length],
      });
      inp.value = "";
      state.spaces[card.id] = data;
      renderJournalWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  function computeWorkoutStreak(cells) {
    const flat = cells.flat();
    let streak = 0;
    for (let i = flat.length - 1; i >= 0; i--) {
      if (flat[i] > 0) streak += 1;
      else if (streak > 0) break;
    }
    return streak;
  }

  function renderWorkoutsWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    const days = Array.isArray(data.days) && data.days.length === 7 ? data.days : ["M", "T", "W", "T", "F", "S", "S"];
    if (!Array.isArray(data.cells) || data.cells.length !== 3) {
      data.cells = [
        [2, 3, 1, 2, 0, 3, 2],
        [1, 2, 3, 2, 2, 1, 0],
        [3, 2, 2, 3, 3, 0, 0],
      ];
    }
    const streak = computeWorkoutStreak(data.cells);
    const activeDays = data.cells.flat().filter((v) => v > 0).length;
    badgeEl.textContent = `${streak}d streak`;
    badgeEl.hidden = false;

    const topBar = document.createElement("div");
    topBar.className = "workout-head-bar";
    topBar.innerHTML = `<span>${escapeHtml(data.goal || "Movement streak")}</span><span class="workout-streak">${activeDays}/21 days</span>`;
    bodyEl.appendChild(topBar);

    const grid = document.createElement("div");
    grid.className = "workout-grid";
    days.forEach((d) => {
      const h = document.createElement("div");
      h.className = "workout-day-hdr";
      h.textContent = d;
      grid.appendChild(h);
    });

    data.cells.forEach((rowArr, rIdx) => {
      rowArr.forEach((lvl, cIdx) => {
        const tile = document.createElement("button");
        tile.type = "button";
        tile.className = `workout-tile lvl-${clamp(Number(lvl || 0), 0, 3)}`;
        tile.title = "Click to cycle workout intensity";
        tile.addEventListener("click", () => {
          data.cells[rIdx][cIdx] = (Number(lvl || 0) + 1) % 4;
          state.spaces[card.id] = data;
          renderWorkoutsWidget(card, data, bodyEl, badgeEl);
          persistSpaceData(card.id);
        });
        grid.appendChild(tile);
      });
    });
    bodyEl.appendChild(grid);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "workout-checkin-btn";
    btn.textContent = "✦ Check in today";
    btn.addEventListener("click", () => {
      const lastRow = data.cells[data.cells.length - 1];
      let targetIdx = lastRow.findIndex((v) => v === 0);
      if (targetIdx < 0) targetIdx = lastRow.length - 1;
      lastRow[targetIdx] = Math.min(3, (lastRow[targetIdx] || 0) + 1 || 3);
      state.spaces[card.id] = data;
      renderWorkoutsWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(btn);
  }

  function renderCustomChecklistWidget(card, data, bodyEl, badgeEl) {
    bodyEl.innerHTML = "";
    if (!Array.isArray(data.items)) {
      data.items = [
        { id: "i1", text: card.summary || `Start ${card.title}`, tag: "LOCAL", done: false },
        { id: "i2", text: "Add items or pop out full AI app with ↗", tag: "TIP", done: false },
      ];
    }
    const openCnt = data.items.filter((x) => !x.done).length;
    badgeEl.textContent = Array.isArray(data.metrics) && data.metrics[0]
      ? `${data.metrics[0].label}: ${data.metrics[0].value}`
      : `${openCnt} open`;
    badgeEl.hidden = false;

    const list = document.createElement("div");
    list.className = "card-scroll";

    data.items.forEach((it, idx) => {
      const row = document.createElement("div");
      row.className = `custom-check-row${it.done ? " done" : ""}`;
      row.innerHTML = `
        <span class="custom-box">${it.done ? "✓" : ""}</span>
        <span class="custom-text">${escapeHtml(it.text || it.title || "Item")}</span>
        ${it.tag ? `<span class="custom-tag">${escapeHtml(it.tag)}</span>` : ""}
        <button type="button" class="recipe-del" title="Remove">×</button>
      `;
      row.addEventListener("click", (e) => {
        if (e.target.closest(".recipe-del")) return;
        it.done = !it.done;
        state.spaces[card.id] = data;
        renderCustomChecklistWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      row.querySelector(".recipe-del").addEventListener("click", (e) => {
        e.stopPropagation();
        data.items.splice(idx, 1);
        state.spaces[card.id] = data;
        renderCustomChecklistWidget(card, data, bodyEl, badgeEl);
        persistSpaceData(card.id);
      });
      list.appendChild(row);
    });
    bodyEl.appendChild(list);

    const form = document.createElement("form");
    form.className = "inline-add-form";
    form.innerHTML = `
      <input class="inline-input" type="text" placeholder="Add to ${escapeHtml(card.title)}…" maxlength="100" />
      <button type="submit" class="inline-add-btn">+ Add</button>
    `;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const inp = form.querySelector("input");
      const val = inp.value.trim();
      if (!val) return;
      data.items.unshift({ id: `it_${Date.now()}`, text: val, tag: "NEW", done: false });
      inp.value = "";
      state.spaces[card.id] = data;
      renderCustomChecklistWidget(card, data, bodyEl, badgeEl);
      persistSpaceData(card.id);
    });
    bodyEl.appendChild(form);
  }

  // --- Card Dragging ---
  function attachCardDrag(card, cardEl, handleEl) {
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let origLeft = 0;
    let origTop = 0;

    handleEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || (e.pointerType === "touch" && !e.isPrimary) || e.target.closest("button") || state.expandedCardId === card.id) return;
      dragging = true;
      startX = e.clientX;
      startY = e.clientY;
      origLeft = parseFloat(cardEl.style.left || "0");
      origTop = parseFloat(cardEl.style.top || "0");
      cardEl.classList.add("dragging");
      handleEl.setPointerCapture(e.pointerId);
    });

    handleEl.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const stageRect = dom.cardsStage.getBoundingClientRect();
      const cw = cardEl.offsetWidth;
      const ch = cardEl.offsetHeight;
      const nl = clamp(origLeft + (e.clientX - startX), 4, Math.max(4, stageRect.width - cw - 4));
      const nt = clamp(origTop + (e.clientY - startY), 4, Math.max(4, stageRect.height - ch - 4));
      cardEl.style.left = `${Math.round(nl)}px`;
      cardEl.style.top = `${Math.round(nt)}px`;
      updateSingleCardViewportRect(card.id, cardEl);
    });

    const endDrag = (e) => {
      if (!dragging) return;
      dragging = false;
      cardEl.classList.remove("dragging");
      try {
        handleEl.releasePointerCapture(e.pointerId);
      } catch (_) {}
      if (Math.hypot(e.clientX - startX, e.clientY - startY) < 4) {
        return;
      }
      const stageRect = dom.cardsStage.getBoundingClientRect();
      const left = parseFloat(cardEl.style.left || "0");
      const top = parseFloat(cardEl.style.top || "0");
      if (stageRect.width > 0 && stageRect.height > 0) {
        persistCardPosition(card.id, left / stageRect.width, top / stageRect.height);
      }
      updateSingleCardViewportRect(card.id, cardEl);
    };

    handleEl.addEventListener("pointerup", endDrag);
    handleEl.addEventListener("pointercancel", endDrag);
  }

  // --- Full Scene DOM Render ---
  function renderScene(newlyAddedIds = []) {
    const sc = effectiveScene();
    dom.body.dataset.scene = sc;
    updateHeadline();

    const showCards = sc === "cards";
    const showMesh = sc === "mesh";

    dom.leftRail.hidden = !showCards;
    dom.cardsStage.hidden = !showCards;
    dom.meshStage.hidden = !showMesh;
    dom.rightRail.hidden = !(showCards || showMesh);
    if (dom.fairiesClusterHud) {
      const showHud = String(state.activeTheme || "").toLowerCase() === "fairies" && sc === "seed";
      dom.fairiesClusterHud.hidden = !showHud;
      dom.fairiesClusterHud.setAttribute("aria-hidden", String(!showHud));
    }

    anim.stemTarget = state.cards.length > 0 ? clamp(state.cards.length / 6, 0.28, 1.0) : 0;

    renderLeftRail();
    renderCardsStage(newlyAddedIds);
    renderDevicesRail();
    if (showMesh) {
      renderMeshStage();
    }
  }

  function renderLeftRail() {
    dom.leafList.innerHTML = "";
    const ordered = [...state.cards].reverse();
    ordered.forEach((card) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `leaf-item${state.focusedCardId === card.id ? " active" : ""}`;
      btn.dataset.cardId = card.id;
      const dotColor = state.activeTheme === "aitheros" ? anim.theme.hexHi : (card.accent || anim.theme.hexHi);
      btn.innerHTML = `
        <span class="leaf-dot" style="background:${escapeHtml(dotColor)}"></span>
        <span class="leaf-name">${escapeHtml(card.title)}</span>
      `;
      btn.title = `Focus ${card.title} (double-click to open full app window)`;
      btn.addEventListener("click", () => {
        state.focusedCardId = card.id;
        renderLeftRail();
        const el = dom.cardsStage.querySelector(`.hearth-card[data-card-id="${CSS.escape(card.id)}"]`);
        if (el) {
          dom.cardsStage.querySelectorAll(".hearth-card.focused").forEach((x) => x.classList.remove("focused"));
          el.classList.add("focused");
          const r = el.getBoundingClientRect();
          spawnShockwave(r.left + r.width / 2, r.top + r.height / 2, 95, anim.theme.hi);
        }
      });
      btn.addEventListener("dblclick", () => {
        popoutSpaceApp(card);
      });
      dom.leafList.appendChild(btn);
    });
  }

  function renderCardsStage(newlyAddedIds = []) {
    const newSet = new Set(newlyAddedIds);
    dom.cardsStage.innerHTML = "";

    state.cards.forEach((card) => {
      const cardEl = document.createElement("article");
      cardEl.className = "hearth-card";
      cardEl.dataset.cardId = card.id;
      if (newSet.has(card.id)) {
        cardEl.classList.add("constructing");
      }

      const pipColor = state.activeTheme === "aitheros" ? anim.theme.hexPri : (card.accent || anim.theme.hexPri);
      const isExp = state.expandedCardId === card.id;
      const spaceData = state.spaces[card.id] || {};
      const verCount = Array.isArray(spaceData.versions) ? spaceData.versions.length : 0;
      const head = document.createElement("div");
      head.className = "card-head";
      head.innerHTML = `
        <div class="card-head-top">
          <span class="card-accent-pip" style="background:${escapeHtml(pipColor)}"></span>
          <span class="card-title" title="${escapeHtml(card.title)}">${escapeHtml(card.title)}</span>
          <div class="card-actions">
            <button type="button" class="card-act-btn" data-act="refine" title="Refine &amp; evolve this app with local AI">✦</button>
            <button type="button" class="card-act-btn" data-act="expand" title="${isExp ? "Collapse back to grid (Esc)" : "Focus & expand space (double-click header)"}">${isExp ? "⤡" : "⤢"}</button>
            <button type="button" class="card-act-btn" data-act="share-brain" title="Share to Company Brain (requires confirmation)">🏢</button>
            <button type="button" class="card-act-btn card-drive-btn" data-act="drive" title="Ask Drive / Guide to help with ${escapeHtml(card.title)}">◎</button>
            <button type="button" class="card-act-btn" data-act="popout" title="Open standalone app window">↗</button>
            <button type="button" class="card-act-btn" data-act="prune" title="Remove ${escapeHtml(card.title)}">×</button>
          </div>
        </div>
        <div class="card-head-meta">
          <span class="card-metric-badge" hidden></span>
        </div>
      `;

      const badgeEl = head.querySelector(".card-metric-badge");
      head.addEventListener("dblclick", (e) => {
        if (e.target.closest("button")) return;
        expandCard(card.id);
      });
      head.querySelector('[data-act="refine"]').addEventListener("click", (e) => {
        e.stopPropagation();
        if (state.expandedCardId !== card.id) {
          expandCard(card.id);
        }
        setTimeout(() => {
          const rInp = cardEl.querySelector(".card-refine-input");
          if (rInp) rInp.focus();
        }, 40);
      });
      head.querySelector('[data-act="expand"]').addEventListener("click", (e) => {
        e.stopPropagation();
        expandCard(card.id);
      });
      head.querySelector('[data-act="share-brain"]').addEventListener("click", (e) => {
        e.stopPropagation();
        const sp = state.spaces[card.id] || {};
        const snippet = card.summary || JSON.stringify(sp).slice(0, 260);
        requestPromoteToCompany({
          spaceId: card.id,
          title: card.title || card.id,
          content: snippet,
        });
      });
      head.querySelector('[data-act="drive"]').addEventListener("click", (e) => {
        e.stopPropagation();
        const mode = e.shiftKey ? "drive" : "guide";
        setComposerMode(mode);
        const r = cardEl.getBoundingClientRect();
        spawnShockwave(r.left + r.width / 2, r.top + r.height / 2, 110, anim.theme.hi);
        dom.promptInput.value = `Help me with ${card.title}`;
        dom.promptInput.focus();
        dom.promptInput.select();
        dom.privacyCaption.textContent = `◎ Press Enter for ${mode === "drive" ? "Drive" : "Guide"} on ${card.title}`;
        setTimeout(restorePrivacyCaption, 3600);
      });
      head.querySelector('[data-act="popout"]').addEventListener("click", (e) => {
        e.stopPropagation();
        popoutSpaceApp(card);
      });
      head.querySelector('[data-act="prune"]').addEventListener("click", (e) => {
        e.stopPropagation();
        pruneCard(card.id, cardEl);
      });

      const bodyEl = document.createElement("div");
      bodyEl.className = "card-body";

      const refineBar = document.createElement("form");
      refineBar.className = "card-refine-bar";
      refineBar.autocomplete = "off";
      refineBar.innerHTML = `
        <input class="card-refine-input" type="text" placeholder="✦ Refine this app… (e.g. 'add dark chart' or 'add export button')" maxlength="300" aria-label="Refine ${escapeHtml(card.title)}" />
        <button type="submit" class="card-refine-submit">✦ Refine</button>
        ${verCount > 0 ? `<button type="button" class="card-refine-undo" title="Undo last refinement">↶ Undo</button>` : ""}
      `;
      refineBar.addEventListener("submit", (e) => {
        e.preventDefault();
        const rInp = refineBar.querySelector(".card-refine-input");
        const val = rInp ? rInp.value.trim() : "";
        if (val) refineCardApp(card, val, cardEl);
      });
      const undoBtn = refineBar.querySelector(".card-refine-undo");
      if (undoBtn) {
        undoBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          revertCardApp(card);
        });
      }

      cardEl.appendChild(head);
      cardEl.appendChild(bodyEl);
      cardEl.appendChild(refineBar);
      dom.cardsStage.appendChild(cardEl);

      renderCardBody(card, bodyEl, badgeEl);
      attachCardDrag(card, cardEl, head);
    });

    applyExpandedCardState();

    newlyAddedIds.forEach((cid, i) => {
      triggerSwarmBuildForCard(cid, i * 160);
    });
  }

  function deviceIconSvg(kind) {
    switch (String(kind || "pc").toLowerCase()) {
      case "phone":
        return '<svg viewBox="0 0 24 24"><rect x="7" y="2.5" width="10" height="19" rx="2.5"/><line x1="11" y1="18" x2="13" y2="18"/></svg>';
      case "tablet":
        return '<svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="2.5"/><line x1="11" y1="17.5" x2="13" y2="17.5"/></svg>';
      case "laptop":
        return '<svg viewBox="0 0 24 24"><rect x="4" y="4.5" width="16" height="11" rx="2"/><path d="M2 18.5h20"/></svg>';
      case "dgx":
        return '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="6" rx="1.5"/><rect x="3" y="14" width="18" height="6" rx="1.5"/><circle cx="7" cy="7" r="0.8"/><circle cx="7" cy="17" r="0.8"/></svg>';
      default:
        return '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>';
    }
  }

  function renderDevicesRail() {
    dom.devicesList.innerHTML = "";
    const tel = state.telemetry || {};
    const devices = Array.isArray(tel.devices) && tel.devices.length
      ? tel.devices
      : [{ id: "self", name: "This PC", kind: "pc", online: true, self: true, ip: "127.0.0.1" }];

    devices.slice(0, 6).forEach((dev) => {
      const online = Boolean(dev.online);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "device-card";
      const subTxt = online
        ? (dev.latency_ms ? `connected · ${Math.round(dev.latency_ms)}ms` : "connected")
        : "offline";
      btn.title = `${dev.name}${dev.ip ? " (" + dev.ip + ")" : ""}${dev.os ? " · " + dev.os : ""}`;
      btn.innerHTML = `
        <div class="device-ico">${deviceIconSvg(dev.kind)}</div>
        <div class="device-meta">
          <div class="device-name">${escapeHtml(dev.name || "Device")}</div>
          <div class="device-state ${online ? "online" : "offline"}">
            <span class="device-dot"></span>
            <span>${escapeHtml(subTxt)}</span>
          </div>
        </div>
      `;
      btn.addEventListener("click", () => {
        if (effectiveScene() !== "mesh") {
          setScene("mesh");
        } else {
          invokeNativeAction("control-center", {});
        }
      });
      dom.devicesList.appendChild(btn);
    });

    if (devices.length <= 1) {
      const hint = document.createElement("button");
      hint.type = "button";
      hint.className = "device-card device-hint";
      hint.style.cssText = "opacity:0.74;border-style:dashed;padding:8px 10px;font-size:11px;line-height:1.35;color:var(--text-muted);";
      hint.title = "Connect another PC, laptop, or phone over AitherMesh";
      hint.textContent = "On this PC · Connect another device via AitherMesh";
      hint.addEventListener("click", () => {
        if (effectiveScene() !== "mesh") {
          setScene("mesh");
        } else {
          invokeNativeAction("control-center", {});
        }
      });
      dom.devicesList.appendChild(hint);
    }
  }

  function renderMeshStage() {
    const tel = state.telemetry || {};
    const mesh = tel.mesh || {};
    const connected = Boolean(mesh.connected);
    const onlinePeers = Number(mesh.online_peers ?? tel.online_peers ?? 0);
    const totalPeers = Number(mesh.total_peers ?? 0);
    const nSpaces = state.cards.length;

    dom.meshSeedSummary.textContent = nSpaces > 0
      ? `Your seed · ${nSpaces} space${nSpaces === 1 ? "" : "s"} · On this PC`
      : "Your seed · On this PC — no account";

    if (connected) {
      dom.meshStatusText.textContent = `AitherMesh connected · ${onlinePeers}/${Math.max(onlinePeers, totalPeers)} peers`;
    } else {
      const bState = mesh.backend_state ? ` (${mesh.backend_state})` : "";
      dom.meshStatusText.textContent = `100% local · Mesh not connected${bState}`;
    }
    updateQuotaSummaryViews((state.telemetry && state.telemetry.quota) || state.quotaData);
    if (mesh.health_note) {
      dom.meshStatusText.title = String(mesh.health_note);
    }
    const activeAgents = Number(tel.active_agents || 0);
    const decisionsOpen = Number(tel.decisions_open || 0);
    if (activeAgents > 0 || decisionsOpen > 0) {
      const bits = [];
      if (activeAgents > 0) bits.push(`${activeAgents} active agent${activeAgents === 1 ? "" : "s"}`);
      if (decisionsOpen > 0) bits.push(`${decisionsOpen} decision${decisionsOpen === 1 ? "" : "s"}`);
      dom.meshSeedSummary.textContent += ` · ${bits.join(" · ")}`;
    }

    const models = Array.isArray(tel.models) && tel.models.length
      ? tel.models
      : [
          { id: "aitherbits", name: "AitherBits", params: "4B", tier: "phone · laptop", ready: false, status: "Local / Mesh" },
          { id: "aitherzeal", name: "AitherZeal", params: "35B", tier: "your own GPU", ready: false, status: "Local / Mesh" },
          { id: "aithergale", name: "AitherGale", params: "95B", tier: "on the mesh", ready: false, status: "On AitherMesh" },
          { id: "aitherapex", name: "AitherApex", params: "552B", tier: "on the mesh", ready: false, status: "On AitherMesh" },
        ];

    dom.modelFamilyGrid.innerHTML = "";
    models.forEach((m, idx) => {
      const ready = Boolean(m.ready || m.available);
      const card = document.createElement("div");
      card.className = `model-tier-card${ready ? " ready" : ""}`;
      card.dataset.modelId = m.id || `m_${idx}`;
      const litBars = ready ? Math.min(4, idx + 2) : 1;
      const barHeights = [6, 9, 12, 15];
      const barsHtml = barHeights
        .map((bh, bi) => `<span class="model-bar${bi < litBars ? " lit" : ""}" style="height:${bh}px"></span>`)
        .join("");

      const statusLabel = m.active_model
        ? `Live: ${m.active_model}`
        : (m.status || (ready ? "Ready" : "Not ready"));

      card.innerHTML = `
        <div class="model-tier-head">
          <span class="model-tier-name">${escapeHtml(m.name || "Aither")}</span>
          <span class="model-bars">${barsHtml}</span>
        </div>
        <div class="model-tier-size">${escapeHtml(m.params || "")}</div>
        <div class="model-tier-place">${escapeHtml(m.tier || "")}</div>
        <div class="model-tier-status">${escapeHtml(statusLabel)}</div>
      `;
      dom.modelFamilyGrid.appendChild(card);
    });

    const nodes = Array.isArray(mesh.nodes) && mesh.nodes.length
      ? mesh.nodes
      : [
          { id: "compute", label: "compute", role: "compute", online: true },
          { id: "storage", label: "storage", role: "storage", online: true },
          { id: "models", label: "models", role: "models", online: true },
        ];
    dom.meshNodeBadges.innerHTML = "";
    nodes.slice(0, 6).forEach((nd) => {
      const pill = document.createElement("div");
      pill.className = `mesh-role-pill${nd.online ? " online" : ""}`;
      pill.innerHTML = `<span class="mesh-role-dot"></span><span>${escapeHtml(nd.label || nd.role || "node")}</span>`;
      if (nd.ip) pill.title = `${nd.label} (${nd.ip})`;
      dom.meshNodeBadges.appendChild(pill);
    });

    const svcs = tel.services || {};
    const serviceSpecs = [
      ["router", "fusion", "Router :8150"],
      ["awzeal", "awzeal", "awzeal :10000"],
      ["a2ui", "a2ui", "A2UI :9454"],
      ["awsh", "awsh", "awsh :10001"],
      ["awdesk", "awdesk", "awdesk :47931"],
      ["gateway", "gateway", "Gateway :8182"],
      ["awdive", "awdive", "awdive :9452"],
    ];
    dom.servicePills.innerHTML = "";
    serviceSpecs.forEach(([k1, k2, label]) => {
      const raw = svcs[k1] !== undefined ? svcs[k1] : svcs[k2];
      const isObj = typeof raw === "object" && raw !== null;
      const up = isObj ? Boolean(raw.online ?? raw.up) : Boolean(raw);
      const pill = document.createElement("span");
      pill.className = `svc-pill${up ? " up" : ""}`;
      pill.textContent = `${up ? "●" : "○"} ${label}`;
      if (isObj) {
        const det = [raw.detail, raw.latency_ms ? `${Math.round(raw.latency_ms)}ms` : ""].filter(Boolean).join(" · ");
        if (det) pill.title = det;
      }
      dom.servicePills.appendChild(pill);
    });
  }

  // --- Actions & State Transitions ---
  async function growFromPrompt(promptText) {
    const clean = String(promptText || "").trim();
    if (!clean || state.busyGrowing) return;
    state.busyGrowing = true;
    dom.promptSend.classList.add("busy");

    const wasEmpty = state.cards.length === 0;
    if (wasEmpty) {
      triggerFireflyPlanting();
    }
    setTemporaryHeadline("Agents build what you ask for.", 2800);

    try {
      let res = null;
      if (!isRemoteWebRuntime()) {
        res = await api("/api/grow", {
          method: "POST",
          body: JSON.stringify({ prompt: clean, specialist: state.selectedSpecialist || "aithercore/auto" }),
        });
      }
      if (res && res.ok && res.state) {
        state.cards = res.state.cards || [];
        state.scene = res.state.scene || "cards";
        if (res.card && res.space) {
          state.spaces[res.card.id] = res.space;
          state.expandedCardId = res.card.id;
          state.focusedCardId = res.card.id;
        }
        renderScene(res.card ? [res.card.id] : []);
        dom.privacyCaption.textContent = `✿ Grew ${res.card?.title || "space"} · $0 local`;
        setTimeout(restorePrivacyCaption, 3800);
        setTimeout(refreshTelemetry, 500);
      } else if (isRemoteWebRuntime() || (res && res.offline)) {
        const aiRes = await askRemoteOrParentAi(clean, { mode: "grow", needWebSearch: true });
        if (aiRes && aiRes.ok) {
          const cid = `web-${Date.now()}`;
          const cardTitle = aiRes.title || clean.slice(0, 48);
          const snippet = String(aiRes.answer || "").trim()
            || (aiRes.results && aiRes.results[0] ? String(aiRes.results[0].snippet || aiRes.results[0].title || "") : "")
            || `Built for "${clean}"`;
          const items = [];
          if (aiRes.answer) {
            items.push({
              id: `${cid}-ans`,
              text: String(aiRes.answer).trim().slice(0, 320),
              tag: String(aiRes.engine || aiRes.source || "OPENAW").toUpperCase(),
              done: false,
            });
          }
          (Array.isArray(aiRes.results) ? aiRes.results : []).slice(0, 6).forEach((r, idx) => {
            const line = [r.title || "", r.snippet || "", r.url || ""].filter(Boolean).join(" — ");
            if (line) {
              items.push({
                id: `${cid}-r${idx}`,
                text: line.slice(0, 320),
                tag: String(r.provider || r.source || "WEB").toUpperCase(),
                done: false,
              });
            }
          });
          if (!items.length) {
            items.push({ id: `${cid}-i1`, text: snippet, tag: "OPENAW", done: false });
          }
          const newCard = {
            id: cid,
            title: cardTitle,
            prompt: clean,
            summary: snippet,
            kind: "note",
            created_at: Date.now() / 1000,
          };
          state.cards = [newCard, ...(state.cards || [])];
          state.spaces[cid] = {
            id: cid,
            title: cardTitle,
            body: snippet,
            items,
            results: aiRes.results || [],
            source: aiRes.source || "openaw.org",
          };
          state.scene = "cards";
          saveWebCardsToStorage();
          renderScene([cid]);
          dom.privacyCaption.textContent = `✦ Built ${cardTitle} · ${aiRes.source || "OpenAW"}`;
          setTimeout(restorePrivacyCaption, 3800);
        } else {
          showHearthToast((aiRes && aiRes.error) || "OpenAW AI/Search unavailable");
          restorePrivacyCaption();
        }
      } else {
        showHearthToast((res && res.error) || "Could not create space");
        restorePrivacyCaption();
      }
    } catch (_err) {
      showHearthToast("Could not reach Hearth AI");
      restorePrivacyCaption();
    } finally {
      state.busyGrowing = false;
      dom.promptSend.classList.remove("busy");
    }
  }

  async function pruneCard(cardId, cardEl) {
    if (cardEl) {
      const r = cardEl.getBoundingClientRect();
      spawnShockwave(r.left + r.width / 2, r.top + r.height / 2, 72, anim.theme.sec);
      cardEl.style.opacity = "0";
      cardEl.style.transform = "scale(0.92)";
    }
    const res = await api(`/api/spaces/${encodeURIComponent(cardId)}`, { method: "DELETE" });
    if (res && res.ok && res.state) {
      delete state.spaces[cardId];
      if (state.expandedCardId === cardId) {
        state.expandedCardId = null;
      }
      state.cards = res.state.cards || [];
      state.scene = res.state.scene || (state.cards.length ? "cards" : "seed");
      renderScene([]);
    }
  }

  async function setScene(nextScene) {
    const sc = nextScene === "cards" && state.cards.length === 0 ? "seed" : nextScene;
    state.scene = sc;
    renderScene([]);
    await api("/api/scene", {
      method: "POST",
      body: JSON.stringify({ scene: sc }),
    }).catch(() => {});
  }

  async function plantStarters() {
    const wasEmpty = state.cards.length === 0;
    if (wasEmpty) triggerFireflyPlanting();
    setTemporaryHeadline("Agents build what you ask for.", 3200);
    try {
      const res = await api("/api/plant-starters", { method: "POST", body: "{}" });
      if (res && res.ok && res.state) {
        const prevIds = new Set(state.cards.map((c) => c.id));
        state.cards = res.state.cards || [];
        state.scene = "cards";
        state.spaces = res.spaces || state.spaces;
        const added = state.cards.map((c) => c.id).filter((id) => !prevIds.has(id));
        renderScene(added.length ? added : state.cards.map((c) => c.id));
      } else {
        showHearthToast((res && res.error) || "Could not plant starter spaces");
      }
    } catch (_err) {
      showHearthToast("Could not reach local Hearth server");
    }
  }

  async function resetToEmptySeed() {
    const soil = seedSoilPos();
    spawnShockwave(soil.x, soil.y, 130, anim.theme.pri);
    const res = await api("/api/reset", { method: "POST", body: "{}" });
    if (res && res.ok && res.state) {
      state.cards = [];
      state.scene = "seed";
      state.focusedCardId = null;
      anim.firefly.mode = "drift";
      anim.constructions = [];
      renderScene([]);
    }
  }

  async function tidyLayout() {
    for (const card of state.cards) {
      if (card.pos) {
        delete card.pos;
        api(`/api/spaces/${encodeURIComponent(card.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ pos: null }),
        }).catch(() => {});
      }
    }
    layoutCardsInStage();
  }

  async function hydrateFromServer(animateNew = false) {
    if (!IS_LOCALHOST) {
      const saved = loadWebCardsFromStorage(state.urlShellPin || state.activeTheme);
      if (saved && Array.isArray(saved.cards)) {
        state.cards = saved.cards;
        state.spaces = saved.spaces || {};
        state.scene = saved.scene || (saved.cards.length ? "cards" : "seed");
      }
      renderScene([]);
      updateLocalBadge();
      return;
    }
    const res = await api("/api/state");
    if (!res || !res.ok) {
      updateLocalBadge();
      return;
    }
    const prevIds = new Set(state.cards.map((c) => c.id));
    state.cards = Array.isArray(res.cards) ? res.cards : [];
    state.scene = res.scene || (state.cards.length ? "cards" : "seed");
    state.spaces = res.spaces || {};
    if (res.telemetry) {
      state.telemetry = res.telemetry;
      if (res.telemetry.quota) state.quotaData = res.telemetry.quota;
    }
    if (state.urlShellPin) {
      show(state.urlShellPin);
    } else if (res.shell_profile) {
      applyShellProfile(res.shell_profile);
    } else if (res.active_theme) {
      applyShellProfile({ stage: res.active_theme });
    }
    const newlyAdded = animateNew
      ? state.cards.map((c) => c.id).filter((id) => !prevIds.has(id))
      : [];
    renderScene(newlyAdded);
    updateLocalBadge();
    renderDriveState();
    updateQuotaSummaryViews(state.quotaData);
  }

  async function refreshTelemetry() {
    if (isRemoteWebRuntime()) return;
    const res = await api("/api/telemetry");
    if (!res || !res.ok) return;
    state.telemetry = res.telemetry || res;
    if (state.telemetry && state.telemetry.quota) {
      state.quotaData = state.telemetry.quota;
    }
    if (res.shell_profile && !state.urlShellPin) {
      applyShellProfile(res.shell_profile);
    }
    renderDevicesRail();
    if (effectiveScene() === "mesh") {
      renderMeshStage();
    }
    updateLocalBadge();
    renderDriveState();
    updateQuotaSummaryViews(state.quotaData);
  }

  // --- Drive (awdive) Native Hearth Integration ---
  function setComposerMode(mode) {
    const isHome = String(state.activeTheme || "hearth").toLowerCase() === "hearth";
    const m = COMPOSER_MODES[mode] ? (isHome && mode === "drive" ? "guide" : mode) : "grow";
    state.composerMode = m;
    if (dom.promptForm) {
      dom.promptForm.dataset.mode = m;
    }
    const spec = COMPOSER_MODES[m];
    const ph = isHome && spec.homePlaceholder ? spec.homePlaceholder : spec.placeholder;
    if (dom.promptInput) {
      dom.promptInput.placeholder = ph;
      dom.promptInput.setAttribute("aria-label", ph);
    }
    if (dom.promptSend) {
      dom.promptSend.title = spec.sendTitle;
    }
    document.querySelectorAll(".cmode-btn").forEach((btn) => {
      const isAct = btn.dataset.cmode === m;
      btn.classList.toggle("active", isAct);
      btn.setAttribute("aria-selected", String(isAct));
    });
    const isDriveLike = !isHome && (m === "drive" || m === "guide");
    if (dom.driveTargetToggle) {
      dom.driveTargetToggle.hidden = !isDriveLike;
    }
    if (isDriveLike && state.driveTarget === "skydive" && dom.promptInput) {
      dom.promptInput.placeholder = m === "guide"
        ? "Ask AitherSkyDive (4B-Omni/Obscura) to guide a web or app flow..."
        : "Tell AitherSkyDive (4B-Omni/Obscura) what to automate...";
    }
  }

  function setDriveTarget(target) {
    const t = target === "skydive" ? "skydive" : "awdive";
    state.driveTarget = t;
    document.querySelectorAll("[data-drive-target]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.driveTarget === t);
    });
    if (state.composerMode !== "grow") {
      setComposerMode(state.composerMode);
    }
    showHearthToast(t === "skydive" ? "Computer-Use target: AitherSkyDive (4B-Omni · Obscura)" : "Computer-Use target: awdive (Local OS)");
  }

  function resolveDriveSnapshot() {
    const tel = state.telemetry || {};
    const rawDrive = tel.drive && typeof tel.drive === "object" ? tel.drive : null;
    const svcDive = tel.services && tel.services.awdive;
    const svcUp = typeof svcDive === "object" && svcDive !== null ? Boolean(svcDive.up) : Boolean(svcDive);

    let dState = String((rawDrive && rawDrive.state) || (svcUp ? "ready" : "offline")).toLowerCase();
    let up = rawDrive ? Boolean(rawDrive.up) : svcUp;
    const stepNum = rawDrive && Number.isFinite(Number(rawDrive.step)) ? Number(rawDrive.step) : 0;
    const statusText = String((rawDrive && rawDrive.status_text) || "").trim();
    const goal = String((rawDrive && rawDrive.goal) || "").trim();
    const mode = String((rawDrive && rawDrive.mode) || "").toLowerCase();
    let detail = statusText || (stepNum > 0 ? `Step ${stepNum}${goal ? " · " + goal : ""}` : goal);

    if (state.driveOptimistic && Date.now() < state.driveOptimistic.expiresAt) {
      if (dState === "ready" || dState === "idle" || dState === "offline") {
        dState = state.driveOptimistic.state;
        detail = state.driveOptimistic.label || detail;
      } else {
        state.driveOptimistic = null;
      }
    }

    return { up, state: dState, mode, step: detail, goal };
  }

  function renderDriveState() {
    const d = resolveDriveSnapshot();
    const vs = state.voiceSession || { phase: "idle" };
    const vPhase = String(vs.phase || "idle").toLowerCase();
    const voiceActive = vPhase === "listening" || vPhase === "thinking" || vPhase === "speaking";
    const activeStates = new Set(["driving", "guiding", "listening", "paused", "running", "acting", "thinking"]);
    const isActive = voiceActive || activeStates.has(d.state);

    if (dom.driveReadyDot) {
      dom.driveReadyDot.classList.toggle("up", d.up || isActive);
    }
    if (dom.btnDriveVoice) {
      const isListening = vPhase === "listening" || (!voiceActive && d.state === "listening");
      const isThinking = vPhase === "thinking";
      const isSpeaking = vPhase === "speaking";
      dom.btnDriveVoice.classList.toggle("listening", isListening);
      dom.btnDriveVoice.classList.toggle("thinking", isThinking);
      dom.btnDriveVoice.classList.toggle("speaking", isSpeaking);
      dom.btnDriveVoice.setAttribute("aria-pressed", String(voiceActive || isListening));
      dom.btnDriveVoice.title = isListening
        ? "Listening… click to send now"
        : isThinking
          ? "Thinking… click to cancel"
          : isSpeaking
            ? "Speaking… click to interrupt and reply"
            : "Talk to Aither (HomeOS Voice · Ctrl+Alt+Space)";
    }
    if (dom.popDriveStop) {
      dom.popDriveStop.hidden = !isActive;
    }
    if (dom.popDriveBadge) {
      const labelMap = {
        driving: "Driving",
        acting: "Driving",
        running: "Driving",
        thinking: "Thinking",
        guiding: "Guiding",
        listening: "Listening",
        speaking: "Speaking",
        paused: "Paused",
        ready: "Ready",
        idle: "Ready",
        offline: "Offline",
      };
      const effState = voiceActive ? vPhase : d.state;
      dom.popDriveBadge.textContent = labelMap[effState] || (d.up ? "Ready" : "Offline");
      dom.popDriveBadge.classList.toggle("ready", d.up && !isActive);
      dom.popDriveBadge.classList.toggle("active", isActive);
    }

    if (dom.driveWhisper && dom.driveWhisperText) {
      const dotEl = document.getElementById("drive-whisper-dot");
      if (dotEl) {
        dotEl.classList.toggle("thinking", vPhase === "thinking");
        dotEl.classList.toggle("speaking", vPhase === "speaking");
      }
      if (!isActive) {
        dom.driveWhisper.hidden = true;
      } else if (voiceActive) {
        const prefix =
          vPhase === "listening"
            ? "◎ Listening"
            : vPhase === "thinking"
              ? "◎ Thinking"
              : "◎ Speaking";
        const detail =
          vPhase === "listening"
            ? "Speak naturally · click mic to send"
            : vPhase === "thinking"
              ? (vs.transcript ? `“${vs.transcript.slice(0, 72)}”` : "Asking Aither…")
              : (vs.reply ? vs.reply.slice(0, 84) : "Aither replying…");
        dom.driveWhisperText.textContent = `${prefix} · ${detail}`;
        dom.driveWhisper.hidden = false;
      } else {
        const prefix =
          d.state === "guiding" || d.mode === "guide"
            ? "◎ Guiding"
            : d.state === "listening"
              ? "◎ Listening"
              : d.state === "paused"
                ? "◎ Drive paused"
                : "◎ Driving";
        const detail = d.step || d.goal || (d.state === "listening" ? "Speak your command…" : "Working on your screen…");
        dom.driveWhisperText.textContent = `${prefix} · ${detail}`;
        dom.driveWhisper.hidden = false;
      }
    }
  }

  // --- HomeOS Unified Bidirectional Voice (/api/voice/hear -> /api/voice/command -> /api/voice/synthesize) ---
  const _homeVoiceRt = {
    stream: null,
    audioCtx: null,
    sourceNode: null,
    processorNode: null,
    mediaRecorder: null,
    pcmChunks: [],
    sampleRate: 16000,
    recorderBlobs: [],
    recorderMime: "audio/webm",
    speechSeen: false,
    speechFrames: 0,
    lastVoiceTs: 0,
    captureStartTs: 0,
    maxTimer: null,
    abortCtrl: null,
    playCtx: null,
    playSource: null,
    playAudioEl: null,
    playResolve: null,
  };

  function _uint8ToBase64(bytes) {
    let bin = "";
    const step = 0x8000;
    for (let i = 0; i < bytes.length; i += step) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, Math.min(i + step, bytes.length)));
    }
    return btoa(bin);
  }

  function _base64ToArrayBuffer(b64) {
    const clean = String(b64 || "").replace(/^data:[^;]+;base64,/i, "").trim();
    const bin = atob(clean);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out.buffer;
  }

  function _encodePcm16WavBase64(chunks, inputRate) {
    const targetRate = 16000;
    let totalLen = 0;
    for (let i = 0; i < chunks.length; i++) totalLen += chunks[i].length;
    if (totalLen <= 0) return "";
    const merged = new Float32Array(totalLen);
    let off = 0;
    for (let i = 0; i < chunks.length; i++) {
      merged.set(chunks[i], off);
      off += chunks[i].length;
    }
    const srcRate = Number(inputRate) > 0 ? Number(inputRate) : targetRate;
    let samples = merged;
    if (Math.abs(srcRate - targetRate) > 100) {
      const ratio = srcRate / targetRate;
      const outLen = Math.max(1, Math.round(merged.length / ratio));
      const resampled = new Float32Array(outLen);
      for (let i = 0; i < outLen; i++) {
        const pos = i * ratio;
        const idx = Math.floor(pos);
        const frac = pos - idx;
        const a = merged[idx] || 0;
        const b = merged[Math.min(idx + 1, merged.length - 1)] || a;
        resampled[i] = a + (b - a) * frac;
      }
      samples = resampled;
    }
    const dataBytes = samples.length * 2;
    const buf = new ArrayBuffer(44 + dataBytes);
    const view = new DataView(buf);
    const writeStr = (p, s) => {
      for (let i = 0; i < s.length; i++) view.setUint8(p + i, s.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + dataBytes, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, targetRate, true);
    view.setUint32(28, targetRate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, dataBytes, true);
    let pos = 44;
    for (let i = 0; i < samples.length; i++, pos += 2) {
      const cl = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(pos, cl < 0 ? cl * 0x8000 : cl * 0x7fff, true);
    }
    return _uint8ToBase64(new Uint8Array(buf));
  }

  function _resolveHomeVoiceId() {
    const sh = String(state.activeTheme || "hearth").toLowerCase();
    if (sh === "uprizeos") return "chatterbox:vera";
    if (sh === "fairies") return "chatterbox:lyra";
    if (sh === "aitheros") return "chatterbox:aither";
    return "chatterbox:hearth";
  }

  function stopHomeVoicePlayback() {
    if (_homeVoiceRt.playSource) {
      try { _homeVoiceRt.playSource.onended = null; _homeVoiceRt.playSource.stop(); } catch (_) {}
      _homeVoiceRt.playSource = null;
    }
    if (_homeVoiceRt.playAudioEl) {
      try { _homeVoiceRt.playAudioEl.pause(); _homeVoiceRt.playAudioEl.src = ""; } catch (_) {}
      _homeVoiceRt.playAudioEl = null;
    }
    if (typeof _homeVoiceRt.playResolve === "function") {
      const done = _homeVoiceRt.playResolve;
      _homeVoiceRt.playResolve = null;
      done();
    }
  }

  function _releaseHomeVoiceMic() {
    if (_homeVoiceRt.maxTimer) {
      clearTimeout(_homeVoiceRt.maxTimer);
      _homeVoiceRt.maxTimer = null;
    }
    if (_homeVoiceRt.processorNode) {
      try { _homeVoiceRt.processorNode.onaudioprocess = null; _homeVoiceRt.processorNode.disconnect(); } catch (_) {}
      _homeVoiceRt.processorNode = null;
    }
    if (_homeVoiceRt.sourceNode) {
      try { _homeVoiceRt.sourceNode.disconnect(); } catch (_) {}
      _homeVoiceRt.sourceNode = null;
    }
    if (_homeVoiceRt.audioCtx) {
      try { _homeVoiceRt.audioCtx.close(); } catch (_) {}
      _homeVoiceRt.audioCtx = null;
    }
    if (_homeVoiceRt.mediaRecorder) {
      try {
        if (_homeVoiceRt.mediaRecorder.state !== "inactive") {
          _homeVoiceRt.mediaRecorder.stop();
        }
      } catch (_) {}
      _homeVoiceRt.mediaRecorder = null;
    }
    if (_homeVoiceRt.stream) {
      try { _homeVoiceRt.stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
      _homeVoiceRt.stream = null;
    }
  }

  function renderVoiceTurnCard() {
    if (!dom.skydivePlanCard) return;
    const vs = state.voiceSession || {};
    const phase = String(vs.phase || "idle").toLowerCase();
    const transcript = String(vs.transcript || "").trim();
    const reply = String(vs.reply || "").trim();
    const intent = String(vs.intent || "").trim();
    if (phase === "idle" && !transcript && !reply) {
      dom.skydivePlanCard.hidden = true;
      dom.skydivePlanCard.innerHTML = "";
      return;
    }
    const phaseLabel =
      phase === "listening"
        ? "Listening"
        : phase === "thinking"
          ? "Thinking"
          : phase === "speaking"
            ? "Speaking"
            : "Ready";
    const intentTag =
      intent === "os_control"
        ? "OS Control"
        : intent === "awdive_guide"
          ? "Guide"
          : intent === "awdive_drive"
            ? "Drive"
            : "";
    const parts = [];
    if (transcript) {
      parts.push(`<div class="voice-turn-you"><strong>You:</strong> ${escapeHtml(transcript)}</div>`);
    }
    if (phase === "listening" && !transcript) {
      parts.push(`<div class="voice-turn-aither">Listening… speak naturally and pause when done, or tap the mic to send.</div>`);
    } else if (phase === "thinking") {
      parts.push(`<div class="voice-turn-aither">Aither is thinking…</div>`);
    } else if (reply) {
      parts.push(`<div class="voice-turn-aither"><strong>Aither:</strong> ${escapeHtml(reply)}</div>`);
    }
    dom.skydivePlanCard.innerHTML = `
      <div class="skydive-plan-head voice-turn-head">
        <span>✦ Aither Voice <em class="voice-turn-badge is-${escapeHtml(phase)}">${escapeHtml(phaseLabel)}</em>${intentTag ? ` <em class="voice-turn-intent">${escapeHtml(intentTag)}</em>` : ""}</span>
        <div class="voice-turn-actions">
          <button type="button" class="voice-turn-reply-btn" data-voice-reply="1">${phase === "speaking" ? "Interrupt" : phase === "listening" ? "Send" : "Reply"}</button>
          <button type="button" class="skydive-plan-close" aria-label="Dismiss voice card">×</button>
        </div>
      </div>
      <div class="skydive-plan-body voice-turn-body">${parts.join("")}</div>
    `;
    const replyBtn = dom.skydivePlanCard.querySelector("[data-voice-reply]");
    if (replyBtn) {
      replyBtn.addEventListener("click", () => {
        toggleHomeVoice();
      });
    }
    const closeBtn = dom.skydivePlanCard.querySelector(".skydive-plan-close");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => {
        stopHomeVoiceSession({ clearCard: true });
      });
    }
    dom.skydivePlanCard.hidden = false;
  }

  function setHomeVoicePhase(phase, extra = {}) {
    state.voiceSession = {
      ...state.voiceSession,
      ...extra,
      phase,
    };
    renderDriveState();
    renderVoiceTurnCard();
    if (dom.privacyCaption) {
      if (phase === "listening") {
        dom.privacyCaption.textContent = "◎ Listening · 100% local voice";
      } else if (phase === "thinking") {
        dom.privacyCaption.textContent = "◎ Thinking · Local Aither";
      } else if (phase === "speaking") {
        dom.privacyCaption.textContent = "◎ Speaking · Local voice";
      } else {
        setTimeout(restorePrivacyCaption, 1800);
      }
    }
  }

  function stopHomeVoiceSession(opts = {}) {
    state.voiceSession.turnGen = (state.voiceSession.turnGen || 0) + 1;
    if (_homeVoiceRt.abortCtrl) {
      try { _homeVoiceRt.abortCtrl.abort(); } catch (_) {}
      _homeVoiceRt.abortCtrl = null;
    }
    _releaseHomeVoiceMic();
    stopHomeVoicePlayback();
    if (opts.clearCard) {
      state.voiceSession.transcript = "";
      state.voiceSession.reply = "";
      state.voiceSession.intent = "";
    }
    setHomeVoicePhase("idle");
  }

  async function playHomeVoiceAudioBase64(b64, gen) {
    if (!b64 || gen !== state.voiceSession.turnGen) return false;
    stopHomeVoicePlayback();
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (AudioCtor) {
      try {
        if (!_homeVoiceRt.playCtx || _homeVoiceRt.playCtx.state === "closed") {
          _homeVoiceRt.playCtx = new AudioCtor();
        }
        const ctx = _homeVoiceRt.playCtx;
        if (ctx.state === "suspended") {
          await ctx.resume();
        }
        const ab = _base64ToArrayBuffer(b64);
        const decoded = await ctx.decodeAudioData(ab.slice(0));
        if (gen !== state.voiceSession.turnGen) return false;
        await new Promise((resolve) => {
          const src = ctx.createBufferSource();
          src.buffer = decoded;
          src.connect(ctx.destination);
          _homeVoiceRt.playSource = src;
          _homeVoiceRt.playResolve = resolve;
          src.onended = () => {
            if (_homeVoiceRt.playSource === src) _homeVoiceRt.playSource = null;
            if (_homeVoiceRt.playResolve === resolve) _homeVoiceRt.playResolve = null;
            resolve();
          };
          src.start(0);
        });
        return true;
      } catch (_) {
        // Fall through to HTMLAudioElement playback
      }
    }
    if (gen !== state.voiceSession.turnGen) return false;
    try {
      await new Promise((resolve) => {
        const el = new Audio(`data:audio/wav;base64,${String(b64).replace(/^data:[^;]+;base64,/i, "")}`);
        _homeVoiceRt.playAudioEl = el;
        _homeVoiceRt.playResolve = resolve;
        const finish = () => {
          if (_homeVoiceRt.playAudioEl === el) _homeVoiceRt.playAudioEl = null;
          if (_homeVoiceRt.playResolve === resolve) _homeVoiceRt.playResolve = null;
          resolve();
        };
        el.onended = finish;
        el.onerror = finish;
        const p = el.play();
        if (p && typeof p.catch === "function") p.catch(finish);
      });
      return true;
    } catch (_) {
      return false;
    }
  }

  async function sendHomeVoiceTranscript(transcript, gen) {
    const clean = String(transcript || "").trim();
    if (!clean || gen !== state.voiceSession.turnGen) {
      if (gen === state.voiceSession.turnGen) setHomeVoicePhase("idle");
      return { ok: false, empty: true };
    }
    setHomeVoicePhase("thinking", { transcript: clean, reply: "", intent: "" });
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    _homeVoiceRt.abortCtrl = ctrl;
    try {
      const res = await api("/api/voice/command", {
        method: "POST",
        signal: ctrl ? ctrl.signal : undefined,
        body: JSON.stringify({
          text: clean,
          session_id: state.voiceSession.sessionId || "homeos-voice",
          composer_mode: state.composerMode || "grow",
        }),
      });
      if (gen !== state.voiceSession.turnGen) return { ok: false, aborted: true };
      const reply = String((res && (res.reply || res.response || res.message)) || "").trim();
      const intent = String((res && res.intent) || "agent_chat");
      if (!res || !res.ok) {
        const errText = String((res && (res.detail || res.error)) || "Voice command unavailable");
        showHearthToast(errText);
        setHomeVoicePhase("idle", { transcript: clean, reply: errText, intent });
        return res || { ok: false };
      }
      if (intent === "awdive_drive" || intent === "awdive_guide") {
        setTimeout(refreshTelemetry, 500);
      }
      if (!reply) {
        setHomeVoicePhase("idle", { transcript: clean, reply: "Done.", intent });
        return res;
      }
      setHomeVoicePhase("speaking", { transcript: clean, reply, intent });
      const synth = await api("/api/voice/synthesize", {
        method: "POST",
        signal: ctrl ? ctrl.signal : undefined,
        body: JSON.stringify({
          text: reply.slice(0, 720),
          voice: _resolveHomeVoiceId(),
          household: String(state.activeTheme || "hearth").toLowerCase() === "hearth",
        }),
      });
      if (gen !== state.voiceSession.turnGen) return { ok: false, aborted: true };
      if (synth && synth.ok && synth.audio_base64) {
        await playHomeVoiceAudioBase64(synth.audio_base64, gen);
      }
      if (gen === state.voiceSession.turnGen) {
        setHomeVoicePhase("idle", { transcript: clean, reply, intent });
      }
      return res;
    } catch (err) {
      if (gen === state.voiceSession.turnGen && (!err || err.name !== "AbortError")) {
        showHearthToast("Could not reach local Aither Voice");
        setHomeVoicePhase("idle");
      }
      return { ok: false };
    } finally {
      if (_homeVoiceRt.abortCtrl === ctrl) _homeVoiceRt.abortCtrl = null;
    }
  }

  async function _submitHomeVoiceAudio(audioBase64, format, gen) {
    if (gen !== state.voiceSession.turnGen) return;
    if (!audioBase64) {
      showHearthToast("Didn't catch that — tap mic to try again");
      setHomeVoicePhase("idle");
      return;
    }
    setHomeVoicePhase("thinking", { transcript: "", reply: "", intent: "" });
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    _homeVoiceRt.abortCtrl = ctrl;
    try {
      const hear = await api("/api/voice/hear", {
        method: "POST",
        signal: ctrl ? ctrl.signal : undefined,
        body: JSON.stringify({ audio_base64: audioBase64, format: format || "wav" }),
      });
      if (gen !== state.voiceSession.turnGen) return;
      const text = String((hear && hear.text) || "").trim();
      if (!hear || !hear.ok) {
        showHearthToast("Local voice transcription unavailable — switching to desktop voice");
        setHomeVoicePhase("idle");
        dispatchDriveAction("voice");
        return;
      }
      if (!text) {
        showHearthToast("Didn't catch that — tap mic to try again");
        setHomeVoicePhase("idle");
        return;
      }
      await sendHomeVoiceTranscript(text, gen);
    } catch (err) {
      if (gen === state.voiceSession.turnGen && (!err || err.name !== "AbortError")) {
        showHearthToast("Local voice transcription failed");
        setHomeVoicePhase("idle");
      }
    } finally {
      if (_homeVoiceRt.abortCtrl === ctrl) _homeVoiceRt.abortCtrl = null;
    }
  }

  function _finishHomeVoiceCapture(commit) {
    const gen = state.voiceSession.turnGen;
    const chunks = _homeVoiceRt.pcmChunks.slice();
    const rate = _homeVoiceRt.sampleRate;
    const mr = _homeVoiceRt.mediaRecorder;
    _homeVoiceRt.pcmChunks = [];
    if (mr) {
      if (!commit) {
        mr.onstop = null;
        _releaseHomeVoiceMic();
        setHomeVoicePhase("idle");
        return;
      }
      try {
        if (mr.state !== "inactive") {
          mr.stop();
          return;
        }
      } catch (_) {}
      _releaseHomeVoiceMic();
      return;
    }
    _releaseHomeVoiceMic();
    if (!commit) {
      setHomeVoicePhase("idle");
      return;
    }
    const wavB64 = _encodePcm16WavBase64(chunks, rate);
    _submitHomeVoiceAudio(wavB64, "wav", gen);
  }

  async function startHomeVoiceTurn() {
    if (isRemoteWebRuntime()) {
      dispatchDriveAction("voice");
      return;
    }
    stopHomeVoicePlayback();
    _releaseHomeVoiceMic();
    const gen = (state.voiceSession.turnGen || 0) + 1;
    state.voiceSession.turnGen = gen;

    const origin = effectiveScene() === "seed"
      ? { x: anim.w * 0.5, y: seedCenterY() }
      : seedSoilPos();
    spawnShockwave(origin.x, origin.y, 145, anim.theme.hi);

    // Pre-unlock WebAudio playback inside the user gesture before async awaits
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (AudioCtor) {
      try {
        if (!_homeVoiceRt.playCtx || _homeVoiceRt.playCtx.state === "closed") {
          _homeVoiceRt.playCtx = new AudioCtor();
        }
        if (_homeVoiceRt.playCtx.state === "suspended") {
          _homeVoiceRt.playCtx.resume().catch(() => {});
        }
      } catch (_) {}
    }

    const canCapture = Boolean(navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function");
    if (!canCapture) {
      dispatchDriveAction("voice");
      return;
    }

    const vStatus = await api("/api/voice/status").catch(() => null);
    if (gen !== state.voiceSession.turnGen) return;
    if (vStatus && vStatus.ok && vStatus.stt_up === false) {
      dispatchDriveAction("voice");
      return;
    }

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (_) {
      if (gen === state.voiceSession.turnGen) {
        setHomeVoicePhase("idle");
        dispatchDriveAction("voice");
      }
      return;
    }
    if (gen !== state.voiceSession.turnGen) {
      try { stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
      return;
    }

    _homeVoiceRt.stream = stream;
    _homeVoiceRt.pcmChunks = [];
    _homeVoiceRt.speechSeen = false;
    _homeVoiceRt.speechFrames = 0;
    _homeVoiceRt.captureStartTs = Date.now();
    _homeVoiceRt.lastVoiceTs = Date.now();
    setHomeVoicePhase("listening", { transcript: "", reply: "", intent: "" });

    // Primary path: WebAudio 16kHz PCM WAV capture + RMS VAD (works cleanly in WebKitGTK & Chromium)
    if (AudioCtor) {
      try {
        const capCtx = new AudioCtor();
        if (capCtx.state === "suspended") await capCtx.resume();
        const src = capCtx.createMediaStreamSource(stream);
        const proc = capCtx.createScriptProcessor(4096, 1, 1);
        _homeVoiceRt.audioCtx = capCtx;
        _homeVoiceRt.sourceNode = src;
        _homeVoiceRt.processorNode = proc;
        _homeVoiceRt.sampleRate = capCtx.sampleRate || 16000;

        proc.onaudioprocess = (ev) => {
          if (gen !== state.voiceSession.turnGen || state.voiceSession.phase !== "listening") return;
          const ch = ev.inputBuffer.getChannelData(0);
          if (!ch || !ch.length) return;
          const copy = new Float32Array(ch.length);
          copy.set(ch);
          _homeVoiceRt.pcmChunks.push(copy);

          let sumSq = 0;
          for (let i = 0; i < copy.length; i++) sumSq += copy[i] * copy[i];
          const rms = Math.sqrt(sumSq / copy.length);
          const now = Date.now();
          if (rms > 0.014) {
            _homeVoiceRt.speechFrames += 1;
            if (_homeVoiceRt.speechFrames >= 2) _homeVoiceRt.speechSeen = true;
            _homeVoiceRt.lastVoiceTs = now;
          } else if (_homeVoiceRt.speechSeen && now - _homeVoiceRt.lastVoiceTs >= 1150) {
            _finishHomeVoiceCapture(true);
            return;
          } else if (!_homeVoiceRt.speechSeen && now - _homeVoiceRt.captureStartTs >= 7000) {
            _finishHomeVoiceCapture(false);
            showHearthToast("No speech detected — tap mic to try again");
          }
        };
        const sinkGain = capCtx.createGain();
        sinkGain.gain.value = 0;
        src.connect(proc);
        proc.connect(sinkGain);
        sinkGain.connect(capCtx.destination);
        _homeVoiceRt.maxTimer = setTimeout(() => {
          if (gen === state.voiceSession.turnGen && state.voiceSession.phase === "listening") {
            _finishHomeVoiceCapture(true);
          }
        }, 12000);
        return;
      } catch (_) {
        _releaseHomeVoiceMic();
        _homeVoiceRt.stream = stream;
      }
    }

    // Secondary fallback: MediaRecorder -> base64 audio -> /api/voice/hear
    if (typeof window.MediaRecorder !== "undefined") {
      try {
        const mime = MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported("audio/webm;codecs=opus")
          ? "audio/webm;codecs=opus"
          : (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "");
        const mr = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
        _homeVoiceRt.mediaRecorder = mr;
        _homeVoiceRt.recorderBlobs = [];
        _homeVoiceRt.recorderMime = mime || "audio/webm";
        mr.ondataavailable = (ev) => {
          if (ev.data && ev.data.size > 0) _homeVoiceRt.recorderBlobs.push(ev.data);
        };
        mr.onstop = () => {
          const blobs = _homeVoiceRt.recorderBlobs.slice();
          const fmt = _homeVoiceRt.recorderMime.includes("ogg") ? "ogg" : "webm";
          _homeVoiceRt.recorderBlobs = [];
          _releaseHomeVoiceMic();
          if (gen !== state.voiceSession.turnGen) return;
          const blob = new Blob(blobs, { type: _homeVoiceRt.recorderMime });
          blob.arrayBuffer().then((ab) => {
            _submitHomeVoiceAudio(_uint8ToBase64(new Uint8Array(ab)), fmt, gen);
          }).catch(() => {
            setHomeVoicePhase("idle");
          });
        };
        mr.start(250);
        _homeVoiceRt.maxTimer = setTimeout(() => {
          if (gen === state.voiceSession.turnGen && state.voiceSession.phase === "listening") {
            _finishHomeVoiceCapture(true);
          }
        }, 8000);
        return;
      } catch (_) {
        _releaseHomeVoiceMic();
      }
    }

    setHomeVoicePhase("idle");
    dispatchDriveAction("voice");
  }

  function toggleHomeVoice() {
    const phase = String((state.voiceSession && state.voiceSession.phase) || "idle").toLowerCase();
    if (phase === "listening") {
      _finishHomeVoiceCapture(true);
      return;
    }
    if (phase === "thinking") {
      stopHomeVoiceSession();
      return;
    }
    // Both "idle" and "speaking" (barge-in!) immediately start a new voice turn
    startHomeVoiceTurn();
  }

  window.hearthVoice = {
    toggle: toggleHomeVoice,
    start: startHomeVoiceTurn,
    stop: stopHomeVoiceSession,
    sendText: (text) => {
      const gen = (state.voiceSession.turnGen || 0) + 1;
      state.voiceSession.turnGen = gen;
      return sendHomeVoiceTranscript(text, gen);
    },
    getState: () => ({ ...state.voiceSession }),
  };

  function renderSkydivePlanCard(resSd) {
    if (!dom.skydivePlanCard) return;
    if (!resSd || !resSd.ok) {
      dom.skydivePlanCard.hidden = true;
      dom.skydivePlanCard.innerHTML = "";
      return;
    }
    const inner = (resSd.result && typeof resSd.result === "object") ? resSd.result : resSd;
    const plan = inner.grounding_plan !== undefined ? inner.grounding_plan : resSd.grounding_plan;
    const preview = String(inner.text_preview || resSd.text_preview || inner.status_text || "").trim();
    const lines = [];
    if (preview) lines.push(preview);
    if (Array.isArray(plan) && plan.length) {
      plan.slice(0, 6).forEach((step, idx) => {
        const s = typeof step === "string" ? step : (step && (step.action || step.goal || step.text || JSON.stringify(step)));
        if (s) lines.push(`${idx + 1}. ${s}`);
      });
    } else if (plan && typeof plan === "object") {
      lines.push(JSON.stringify(plan, null, 2).slice(0, 420));
    } else if (typeof plan === "string" && plan.trim()) {
      lines.push(plan.trim());
    }
    if (!lines.length && resSd.fallback_used) {
      lines.push(`Local screen helper active (${resSd.engine || "awdive"}) — ${resSd.fallback_reason || "Obscura offline"}`);
    }
    if (!lines.length) {
      dom.skydivePlanCard.hidden = true;
      dom.skydivePlanCard.innerHTML = "";
      return;
    }
    const title = resSd.fallback_used
      ? "◎ Local Screen Helper Fallback"
      : `◎ SkyDive Plan (${resSd.engine || "4B-Omni"})`;
    dom.skydivePlanCard.innerHTML = `
      <div class="skydive-plan-head">
        <span>${escapeHtml(title)}</span>
        <button type="button" class="skydive-plan-close" aria-label="Dismiss SkyDive plan">×</button>
      </div>
      <div class="skydive-plan-body">${escapeHtml(lines.join("\n").slice(0, 640))}</div>
    `;
    const closeBtn = dom.skydivePlanCard.querySelector(".skydive-plan-close");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => {
        if (dom.skydivePlanCard) {
          dom.skydivePlanCard.hidden = true;
          dom.skydivePlanCard.innerHTML = "";
        }
      });
    }
    dom.skydivePlanCard.hidden = false;
  }

  async function dispatchDriveAction(action, promptText = "") {
    const act = String(action || "toggle").toLowerCase();
    const cleanPrompt = String(promptText || "").trim();
    const origin = effectiveScene() === "seed"
      ? { x: anim.w * 0.5, y: seedCenterY() }
      : seedSoilPos();
    spawnShockwave(origin.x, origin.y, 165, act === "guide" ? anim.theme.sec : anim.theme.hi);

    if (act === "stop") {
      state.driveOptimistic = null;
      if (dom.skydivePlanCard) dom.skydivePlanCard.hidden = true;
    } else if (act === "drive" || act === "guide" || act === "voice" || (act === "toggle" && state.driveTarget === "skydive")) {
      const isGuide = act === "guide" || (act === "toggle" && state.composerMode === "guide");
      const optState = isGuide ? "guiding" : act === "voice" ? "listening" : "driving";
      state.driveOptimistic = {
        state: optState,
        label: cleanPrompt || (act === "voice" ? "Speak your command…" : "Starting…"),
        expiresAt: Date.now() + 7000,
      };
    }
    renderDriveState();

    try {
      if (state.driveTarget === "skydive" && (act === "drive" || act === "guide" || act === "toggle")) {
        const sdMode = (act === "guide" || (act === "toggle" && state.composerMode === "guide")) ? "guide" : "drive";
        const resSd = await api("/api/skydive/run", {
          method: "POST",
          body: JSON.stringify({ target: "skydive", task: cleanPrompt, mode: sdMode }),
        });
        const isReadyProbe = !cleanPrompt && resSd && resSd.ok && !resSd.dispatched
          && (resSd.status === "ready" || resSd.status === "awdive_fallback_ready");
        if (isReadyProbe) {
          state.driveOptimistic = null;
          renderDriveState();
          if (dom.skydivePlanCard) dom.skydivePlanCard.hidden = true;
          const readyMsg = resSd.status === "awdive_fallback_ready"
            ? "Local screen helper ready (awdive)"
            : "SkyDive ready";
          showHearthToast(readyMsg);
          if (dom.privacyCaption) {
            dom.privacyCaption.textContent = resSd.status === "awdive_fallback_ready"
              ? "◎ Local screen helper ready (awdive) · 100% local"
              : "◎ SkyDive ready · 100% local";
            setTimeout(restorePrivacyCaption, 3600);
          }
        } else if (!resSd || !resSd.ok || !resSd.dispatched) {
          state.driveOptimistic = null;
          renderDriveState();
          if (dom.skydivePlanCard) dom.skydivePlanCard.hidden = true;
          const errMsg = (resSd && (resSd.detail || resSd.error)) || "Screen helper unavailable — start awdive or Obscura";
          showHearthToast(errMsg);
          if (dom.privacyCaption) {
            dom.privacyCaption.textContent = "◎ Screen helper unavailable";
            setTimeout(restorePrivacyCaption, 3600);
          }
        } else {
          const eng = resSd.engine || "skydive-4b-omni";
          if (resSd.fallback_used) {
            showHearthToast("SkyDive web helper offline — switched to local screen helper");
            if (dom.privacyCaption) {
              dom.privacyCaption.textContent = "◎ Local screen helper fallback active · 100% local";
            }
          } else if (dom.privacyCaption) {
            dom.privacyCaption.textContent = `◎ SkyDive (${eng}) active · 100% local`;
          }
          renderSkydivePlanCard(resSd);
          setTimeout(restorePrivacyCaption, 4200);
        }
        setTimeout(refreshTelemetry, 700);
        return;
      }
      const res = await api("/api/drive", {
        method: "POST",
        body: JSON.stringify({ action: act, prompt: cleanPrompt }),
      });
      if (res && res.ok) {
        if (act === "stop") {
          dom.privacyCaption.textContent = "◎ Drive stopped · 100% local";
        } else if (act === "drive" || act === "guide") {
          dom.privacyCaption.textContent = `◎ ${act === "guide" ? "Guide" : "Drive"} active · 100% local`;
        } else if (act === "voice") {
          dom.privacyCaption.textContent = "◎ Drive listening for voice…";
        }
        setTimeout(restorePrivacyCaption, 3800);
      } else {
        state.driveOptimistic = null;
        renderDriveState();
        dom.privacyCaption.textContent = (res && res.error) ? `◎ ${res.error}` : "◎ Drive offline";
        setTimeout(restorePrivacyCaption, 3600);
      }
    } catch (_) {
      state.driveOptimistic = null;
      renderDriveState();
    }
    setTimeout(refreshTelemetry, 700);
  }

  function updateLocalBadge() {
    if (!dom.localBadgeText) return;
    if (isRemoteWebRuntime()) {
      dom.localBadgeText.textContent = "Aitherium Cloud";
      return;
    }
    const tel = state.telemetry || {};
    const mesh = tel.mesh || {};
    const peers = Number(mesh.online_peers ?? 0);
    if (mesh.connected && peers > 0) {
      dom.localBadgeText.textContent = `On this PC · ${peers} mesh`;
    } else {
      dom.localBadgeText.textContent = "On this PC";
    }
  }

  // --- Theme-Adaptive Canvas Drawing Routines ---
  function drawAnimatedFlame(cx, cy, t, mode) {
    // Organic multi-layered flame: warm amber/gold for HomeOS (hearth),
    // electric blue + luminous plasma for AitherOS.
    const isAither = mode === "aitheros";
    const sway1 = Math.sin(t * 3.1) * 4.2 + Math.sin(t * 5.7) * 1.8;
    const sway2 = Math.cos(t * 3.9 + 0.8) * 3.0 + Math.sin(t * 6.9) * 1.2;
    const stretch = 1.0 + Math.sin(t * 4.4) * 0.08 + Math.cos(t * 7.2) * 0.04;
    const baseY = cy + 20;

    // Helper for a sculpted organic flame teardrop tongue
    const flamePath = (w, h, tipDx, bulge) => {
      ctx.beginPath();
      ctx.moveTo(cx, baseY);
      ctx.bezierCurveTo(
        cx - w * bulge, baseY - h * 0.14,
        cx - w * 0.92, baseY - h * 0.62,
        cx + tipDx, baseY - h
      );
      ctx.bezierCurveTo(
        cx + w * 0.92, baseY - h * 0.62,
        cx + w * bulge, baseY - h * 0.14,
        cx, baseY
      );
      ctx.closePath();
    };

    ctx.save();
    // 1. Soft hearth/plasma corona behind the flame
    const haloR = isAither ? 92 : 84;
    const halo = ctx.createRadialGradient(cx, cy - 4, 2, cx, cy - 4, haloR);
    if (isAither) {
      halo.addColorStop(0.0, "rgba(156, 194, 254, 0.30)");
      halo.addColorStop(0.42, "rgba(110, 168, 254, 0.22)");
      halo.addColorStop(0.75, "rgba(144, 150, 162, 0.08)");
      halo.addColorStop(1.0, "rgba(17, 18, 20, 0)");
    } else {
      halo.addColorStop(0.0, "rgba(255, 214, 122, 0.42)");
      halo.addColorStop(0.42, "rgba(244, 162, 97, 0.22)");
      halo.addColorStop(0.75, "rgba(232, 122, 69, 0.08)");
      halo.addColorStop(1.0, "rgba(7, 8, 11, 0)");
    }
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, cy - 4, haloR, 0, Math.PI * 2);
    ctx.fill();

    // 2. Outer flame mantle
    const outerH = 62 * stretch;
    const gOuter = ctx.createLinearGradient(cx, baseY, cx + sway1, baseY - outerH);
    if (isAither) {
      gOuter.addColorStop(0.0, "rgba(84, 134, 214, 0.90)");
      gOuter.addColorStop(0.45, "rgba(110, 168, 254, 0.84)");
      gOuter.addColorStop(0.82, "rgba(144, 150, 162, 0.54)");
      gOuter.addColorStop(1.0, "rgba(156, 194, 254, 0.0)");
    } else {
      gOuter.addColorStop(0.0, "rgba(224, 98, 62, 0.92)");
      gOuter.addColorStop(0.48, "rgba(244, 162, 97, 0.88)");
      gOuter.addColorStop(0.84, "rgba(255, 209, 102, 0.52)");
      gOuter.addColorStop(1.0, "rgba(255, 232, 163, 0.0)");
    }
    ctx.fillStyle = gOuter;
    flamePath(26, outerH, sway1, 1.18);
    ctx.fill();

    // 3. Secondary side flicker lick (gives lively organic motion)
    const lickH = 44 * (0.94 + 0.1 * Math.sin(t * 5.2 + 1.4));
    const lickDx = -sway2 * 1.15 + Math.sin(t * 4.8) * 5.5;
    const gLick = ctx.createLinearGradient(cx, baseY - 2, cx + lickDx, baseY - lickH);
    if (isAither) {
      gLick.addColorStop(0.0, "rgba(144, 150, 162, 0.78)");
      gLick.addColorStop(0.6, "rgba(156, 194, 254, 0.58)");
      gLick.addColorStop(1.0, "rgba(110, 168, 254, 0.0)");
    } else {
      gLick.addColorStop(0.0, "rgba(244, 140, 72, 0.78)");
      gLick.addColorStop(0.6, "rgba(255, 196, 92, 0.56)");
      gLick.addColorStop(1.0, "rgba(255, 235, 170, 0.0)");
    }
    ctx.fillStyle = gLick;
    flamePath(18, lickH, lickDx, 1.08);
    ctx.fill();

    // 4. Mid vibrant flame body (calm slate-blue in AitherOS, warm gold in HomeOS)
    const midH = 46 * (0.96 + 0.08 * Math.cos(t * 5.1));
    const gMid = ctx.createLinearGradient(cx, baseY - 2, cx + sway2 * 0.7, baseY - midH);
    if (isAither) {
      gMid.addColorStop(0.0, "rgba(110, 168, 254, 0.94)");
      gMid.addColorStop(0.45, "rgba(156, 194, 254, 0.92)");
      gMid.addColorStop(0.85, "rgba(200, 212, 232, 0.65)");
      gMid.addColorStop(1.0, "rgba(230, 232, 236, 0.0)");
    } else {
      gMid.addColorStop(0.0, "rgba(255, 179, 87, 0.96)");
      gMid.addColorStop(0.55, "rgba(255, 218, 128, 0.94)");
      gMid.addColorStop(1.0, "rgba(255, 248, 224, 0.0)");
    }
    ctx.fillStyle = gMid;
    flamePath(16.5, midH, sway2 * 0.7, 1.05);
    ctx.fill();

    // 5. White-hot inner heart
    const coreH = 26 * (0.95 + 0.07 * Math.sin(t * 6.4));
    const gCore = ctx.createLinearGradient(cx, baseY - 4, cx + sway2 * 0.3, baseY - coreH);
    gCore.addColorStop(0.0, isAither ? "rgba(230, 232, 236, 0.98)" : "rgba(255, 253, 245, 0.98)");
    gCore.addColorStop(0.65, isAither ? "rgba(196, 216, 248, 0.86)" : "rgba(255, 238, 188, 0.86)");
    gCore.addColorStop(1.0, "rgba(255, 255, 255, 0.0)");
    ctx.fillStyle = gCore;
    flamePath(8.5, coreH, sway2 * 0.3, 0.96);
    ctx.fill();

    // 6. Rising ember / plasma sparks
    const sparkCount = isAither ? 14 : 11;
    for (let i = 0; i < sparkCount; i++) {
      const phase = ((t * (0.42 + (i % 4) * 0.09) + i * 0.173) % 1);
      const lift = phase * (isAither ? 108 : 92);
      const driftX = Math.sin(t * 2.2 + i * 1.9 + phase * 4.5) * (8 + phase * 18);
      const sx = cx + driftX + ((i % 3) - 1) * 5;
      const sy = baseY - 22 - lift;
      const alpha = Math.sin(phase * Math.PI) * 0.85;
      const r = (1 - phase * 0.6) * (isAither ? 2.1 : 1.9);
      const col = isAither
        ? (i % 2 === 0 ? [110, 168, 254] : [144, 150, 162])
        : (i % 2 === 0 ? [255, 214, 122] : [244, 162, 97]);
      ctx.fillStyle = rgbaStr(col, alpha);
      ctx.beginPath();
      ctx.arc(sx, sy, Math.max(0.5, r), 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  function spawnSupernova(cx, cy) {
    const particles = [];
    const palette = [
      [52, 211, 153],  // Uprize emerald
      [110, 168, 254], // Aither calm blue
      [156, 194, 254], // Aither highlight
      [230, 232, 236], // soft starlight
      [144, 150, 162], // muted slate
    ];
    for (let i = 0; i < 120; i++) {
      const arm = i % 3;
      const baseAng = (arm * Math.PI * 2) / 3 + (i / 120) * Math.PI * 2.6 + (Math.random() - 0.5) * 0.55;
      const speed = 130 + Math.random() * 480;
      particles.push({
        ang: baseAng,
        swirl: (Math.random() > 0.2 ? 1 : -1) * (0.45 + Math.random() * 0.9),
        dist: 4 + Math.random() * 14,
        speed,
        size: 1.0 + Math.random() * 2.6,
        col: palette[i % palette.length],
      });
    }
    anim.supernova = { cx, cy, age: 0, dur: 2.2, particles };
  }

  function drawSupernova(dt) {
    const sn = anim.supernova;
    if (!sn) return;
    sn.age += dt;
    const p = sn.age / sn.dur;
    if (p >= 1) {
      anim.supernova = null;
      return;
    }
    const flashAlpha = Math.max(0, 1 - p * 2.6);
    if (flashAlpha > 0.01) {
      const fg = ctx.createRadialGradient(sn.cx, sn.cy, 2, sn.cx, sn.cy, 60 + p * 460);
      fg.addColorStop(0.0, `rgba(255, 255, 255, ${flashAlpha * 0.9})`);
      fg.addColorStop(0.3, `rgba(52, 211, 153, ${flashAlpha * 0.55})`);
      fg.addColorStop(0.65, `rgba(110, 168, 254, ${flashAlpha * 0.28})`);
      fg.addColorStop(1.0, "rgba(17, 18, 20, 0)");
      ctx.fillStyle = fg;
      ctx.beginPath();
      ctx.arc(sn.cx, sn.cy, 60 + p * 460, 0, Math.PI * 2);
      ctx.fill();
    }
    const fade = Math.max(0, 1 - Math.pow(p, 1.4));
    for (const pt of sn.particles) {
      pt.dist += pt.speed * dt * (1.15 - p * 0.65);
      pt.ang += pt.swirl * dt * (1.2 - p * 0.5);
      const px = sn.cx + Math.cos(pt.ang) * pt.dist;
      const py = sn.cy + Math.sin(pt.ang) * pt.dist * 0.78;
      ctx.fillStyle = rgbaStr(pt.col, fade * 0.92);
      ctx.beginPath();
      ctx.arc(px, py, Math.max(0.6, pt.size * (1 - p * 0.35)), 0, Math.PI * 2);
      ctx.fill();
    }
  }

  let _fairiesClusterData = null;
  let _fairiesClusterFetchedAt = 0;

  function scheduleFairiesClusterHydrate(force = false) {
    const now = Date.now();
    if (!force && _fairiesClusterData && (now - _fairiesClusterFetchedAt) < 7500) return;
    _fairiesClusterFetchedAt = now;
    Promise.all([
      fetch("/api/cluster", { headers: { Accept: "application/json" } }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch("/api/certifications", { headers: { Accept: "application/json" } }).then((r) => (r.ok ? r.json() : null)).catch(() => null),
    ]).then(([cluster, certs]) => {
      if (cluster && cluster.ok) {
        _fairiesClusterData = cluster;
        renderFairiesClusterHud(cluster, certs);
      }
    }).catch(() => {});
  }

  function renderFairiesClusterHud(cluster, certs) {
    const ln = (cluster && cluster.local_node) || {};
    const gen = (cluster && cluster.genesis) || {};
    const veil = (cluster && cluster.veil) || {};
    const gf = (gen.gpu_fleet && gen.gpu_fleet.fleet) || null;
    const fab = gen.fabric || null;
    const hw = ln.hardware || {};
    const gpus = Array.isArray(hw.gpus) ? hw.gpus : [];
    const peers = Array.isArray(ln.peers) ? ln.peers : [];
    const host = String(ln.hostname || "local").trim();
    const onlinePeers = Number(ln.online_peers || peers.filter((p) => p.online).length || 0);
    const svcs = ln.services || {};
    const gpu0 = gpus[0] || null;

    const hpcTelText = document.getElementById("hpc-telemetry-text");
    if (hpcTelText) {
      const genTag = gen.reachable
        ? `Genesis LIVE${gf ? ` · ${gf.total_vram_gb || 0} GiB` : ""}`
        : "Genesis offline";
      const regTag = fab && fab.registry && fab.registry.total_services
        ? ` · Registry ${fab.registry.total_services} svcs`
        : "";
      const cometTag = fab && fab.comet && fab.comet.healthy
        ? ` · Comet ${(fab.comet.targets || []).length}t`
        : "";
      const flowTag = fab && fab.flow && fab.flow.healthy ? " · Flow LIVE" : "";
      const azTag = fab && fab.aitherzero && fab.aitherzero.playbook_count
        ? ` · AitherZero ${fab.aitherzero.playbook_count}pb`
        : "";
      hpcTelText.textContent = `FAIRIES · ${genTag}${regTag}${cometTag}${flowTag}${azTag} · ${onlinePeers} mesh`;
    }

    const cp = (cluster && cluster.control_plane) || null;
    const plCtrl = document.getElementById("fairies-plane-control");
    const plCtrlMeta = document.getElementById("fairies-plane-control-meta");
    if (plCtrl && cp) {
      plCtrl.textContent = cp.fairies_reachable ? "IDENTITY LIVE" : "SOVEREIGN";
      if (plCtrlMeta && cp.workos_summary) {
        plCtrlMeta.textContent = String(cp.workos_summary);
      }
    }

    const plComet = document.getElementById("fairies-plane-comet");
    const plCometMeta = document.getElementById("fairies-plane-comet-meta");
    if (plComet && fab && fab.comet) {
      plComet.textContent = fab.comet.healthy ? "COMET LIVE" : "ARMED";
      if (plCometMeta) {
        const tCnt = Array.isArray(fab.comet.targets) ? fab.comet.targets.length : 0;
        const pbCnt = fab.aitherzero && fab.aitherzero.playbook_count ? fab.aitherzero.playbook_count : 0;
        plCometMeta.textContent = `${tCnt} Comet targets · ${pbCnt} AitherZero playbooks · PXE/Quadlet`;
      }
    }
    const plRegMeta = document.getElementById("fairies-plane-reg-meta");
    if (plRegMeta && fab && fab.registry && fab.registry.total_services) {
      plRegMeta.textContent = `${fab.registry.total_services} services · ${fab.registry.total_groups || 0} groups · NeuralNet LIVE`;
    }
    const plFlowMeta = document.getElementById("fairies-plane-flow-meta");
    if (plFlowMeta && fab && fab.flow && fab.flow.healthy) {
      plFlowMeta.textContent = "WorkflowHub + PlaybookEngine LIVE · FAIRIES-T4 MoLoRA";
    }

    const kpiFab = document.getElementById("fairies-kpi-fabric");
    const kpiFabS = document.getElementById("fairies-kpi-fabric-s");
    if (kpiFab) {
      if (gen.reachable && gf) {
        kpiFab.textContent = `${gf.total_vram_gb || 0} GiB · ${Math.max(1, onlinePeers)} mesh`;
      } else {
        kpiFab.textContent = `${Math.max(1, onlinePeers)} node${onlinePeers === 1 ? "" : "s"} · ${host}`;
      }
    }
    if (kpiFabS) {
      kpiFabS.textContent = gen.reachable && gf
        ? `Genesis LIVE · ${gf.healthy_pools || 0}/${gf.total_pools || 0} pools · ${gf.active_backends || 0} active`
        : (ln.mesh_connected
          ? "AitherMesh WireGuard ONLINE · 10.77/16"
          : "Local Sovereign Node · Ready for Mesh");
    }

    const kpiGpu = document.getElementById("fairies-kpi-gpu");
    const kpiGpuS = document.getElementById("fairies-kpi-gpu-s");
    if (kpiGpu && kpiGpuS) {
      if (gpu0) {
        const shortName = String(gpu0.name || "GPU").replace(/^NVIDIA\s+GeForce\s+/i, "").replace(/^NVIDIA\s+/i, "");
        const usedG = (Number(gpu0.vram_used_mib || 0) / 1024).toFixed(1);
        const totG = (Number(gpu0.vram_total_mib || 0) / 1024).toFixed(1);
        kpiGpu.textContent = `${shortName} (${usedG}/${totG} GiB)`;
        kpiGpuS.textContent = `Util ${gpu0.util_pct}% · ${gpu0.temp_c}°C · ${hw.cpu_cores || "?"}c / ${hw.ram_total_gib || "?"} GiB RAM`;
      } else {
        kpiGpu.textContent = `${hw.cpu_cores || "?"} CPU · ${hw.ram_total_gib || "?"} GiB RAM`;
        kpiGpuS.textContent = `Avail ${hw.ram_avail_gib || "?"} GiB · awzeal-core CPU/Vulkan`;
      }
    }

    const plAw = document.getElementById("fairies-plane-awzeal");
    if (plAw) {
      plAw.textContent = (gf && Number(gf.active_backends || 0) > 0) || (svcs.awzeal && svcs.awzeal.up) || (svcs.router && svcs.router.up) ? "LIVE" : "ZERO-LIBC";
    }
    const plMesh = document.getElementById("fairies-plane-mesh");
    if (plMesh) {
      plMesh.textContent = gen.reachable ? "GENESIS LIVE" : (ln.mesh_connected ? `${onlinePeers} PEERS` : "LOCAL");
    }
    const plMol = document.getElementById("fairies-plane-molora");
    const kpiCertS = document.getElementById("fairies-kpi-certs-s");
    if (certs && certs.ok) {
      const present = Boolean(certs.local_fairies_cartridge_present);
      if (plMol) plMol.textContent = present ? "SEALED LIVE" : "CERTIFIED";
      if (kpiCertS) {
        const cnt = Array.isArray(certs.cartridges) ? certs.cartridges.length : 5;
        kpiCertS.textContent = `${cnt} MoLoRA cartridges · ${present ? "FAIRIES-T4 on disk" : "awseal verified"}`;
      }
    }

    const rackEl = document.getElementById("fairies-rack-list");
    if (rackEl) {
      const cards = [];
      const vramPct = gpu0 && gpu0.vram_total_mib > 0
        ? Math.min(100, Math.round((gpu0.vram_used_mib / gpu0.vram_total_mib) * 100))
        : (hw.ram_total_gib > 0 ? Math.min(100, Math.round((hw.ram_used_gib / hw.ram_total_gib) * 100)) : 18);
      const localSub = gpu0
        ? `${gpu0.name.replace(/^NVIDIA\s+/i, "")} · ${(gpu0.vram_used_mib / 1024).toFixed(1)}/${(gpu0.vram_total_mib / 1024).toFixed(1)} GiB · ${gpu0.temp_c}°C`
        : `${hw.cpu_cores || "?"} cores · ${hw.ram_used_gib || 0}/${hw.ram_total_gib || "?"} GiB RAM`;
      cards.push(
        `<button type="button" class="fairies-node-card is-self" data-fairies-op="cluster_scan" title="Click to rescan local silicon &amp; VRAM">` +
        `<div class="fairies-node-top"><span class="fairies-node-name">⬡ ${escapeHtml(host)}</span><span class="fairies-node-badge live">HEAD NODE</span></div>` +
        `<div class="fairies-node-sub">${escapeHtml(localSub)}</div>` +
        `<div class="fairies-meter"><div class="fairies-meter-fill" style="width:${vramPct}%"></div></div>` +
        `</button>`
      );
      const genNodes = gen.reachable && Array.isArray(gen.cluster_nodes)
        ? gen.cluster_nodes.filter((n) => n && n.online).slice(0, 2)
        : [];
      for (const gn of genNodes) {
        const gLabel = gn.name || gn.id || "Genesis Pool";
        const gSub = [
          gn.gpu || gn.role || "Genesis pool",
          gn.vram_gb ? `${gn.vram_gb} GiB` : null,
          typeof gn.active_backends === "number" ? `${gn.active_backends} active` : null,
        ].filter(Boolean).join(" · ");
        cards.push(
          `<button type="button" class="fairies-node-card" data-plane-action="fairies-veil" title="Inspect ${escapeHtml(gLabel)} in Production Veil + Genesis">` +
          `<div class="fairies-node-top"><span class="fairies-node-name">◈ ${escapeHtml(gLabel)}</span><span class="fairies-node-badge live">GENESIS</span></div>` +
          `<div class="fairies-node-sub">${escapeHtml(gSub)}</div>` +
          `</button>`
        );
      }
      const nonSelf = peers.filter((p) => !p.self && String(p.name || "").toLowerCase() !== host.toLowerCase()).slice(0, genNodes.length ? 2 : 3);
      for (const p of nonSelf) {
        const badgeCls = p.online ? "fairies-node-badge live" : "fairies-node-badge";
        const rtt = typeof p.latency_ms === "number" ? ` · ${p.latency_ms.toFixed(1)} ms` : "";
        cards.push(
          `<button type="button" class="fairies-node-card" data-fairies-op="mesh_discover" title="Probe AitherMesh peer ${escapeHtml(p.name)}">` +
          `<div class="fairies-node-top"><span class="fairies-node-name">⬡ ${escapeHtml(p.name)}</span><span class="${badgeCls}">${p.online ? "ONLINE" : "IDLE"}</span></div>` +
          `<div class="fairies-node-sub">${escapeHtml(p.ip || "10.77.x.x")} · ${escapeHtml(p.role || "AitherMesh peer")}${escapeHtml(rtt)}</div>` +
          `</button>`
        );
      }
      const receipts = Array.isArray(cluster.silicon_receipts) ? cluster.silicon_receipts.slice(0, Math.max(1, 4 - genNodes.length - nonSelf.length)) : [];
      for (const r of receipts) {
        cards.push(
          `<button type="button" class="fairies-node-card" data-fairies-cmd="open-hpc" title="Inspect ${escapeHtml(r.label)} in /hpc Cluster Estimator">` +
          `<div class="fairies-node-top"><span class="fairies-node-name">${escapeHtml(r.label)}</span><span class="fairies-node-badge gold">${escapeHtml(String(r.memory_gib))} GiB</span></div>` +
          `<div class="fairies-node-sub">${escapeHtml(r.batch1_range)} · ${escapeHtml(r.interconnect)}</div>` +
          `</button>`
        );
      }
      rackEl.innerHTML = cards.join("");
    }
  }

  function drawHexagon(x, y, r, rot = Math.PI / 6) {
    ctx.beginPath();
    for (let i = 0; i < 6; i++) {
      const a = rot + (i * Math.PI) / 3;
      const px = x + Math.cos(a) * r;
      const py = y + Math.sin(a) * r;
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.closePath();
  }

  function drawFairiesClusterCore(cx, cy, t) {
    const outerR = Math.min(238, Math.max(150, Math.min(anim.w * 0.22, anim.h * 0.26)));
    const ringR = outerR * 0.72;

    // 1. Calibrated azimuthal telemetry ring + 72 precision ticks + dual radar sweeps
    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, outerR, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(232, 176, 74, 0.22)";
    ctx.lineWidth = 1.2;
    ctx.stroke();

    for (let i = 0; i < 72; i++) {
      const a = (i * Math.PI * 2) / 72;
      const major = i % 6 === 0;
      const len = major ? 9 : 4;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * (outerR - len), cy + Math.sin(a) * (outerR - len));
      ctx.lineTo(cx + Math.cos(a) * outerR, cy + Math.sin(a) * outerR);
      ctx.strokeStyle = major ? "rgba(232, 176, 74, 0.50)" : "rgba(56, 189, 248, 0.22)";
      ctx.lineWidth = major ? 1.4 : 0.8;
      ctx.stroke();
    }

    // Counter-rotating fabric sweep arcs
    ctx.beginPath();
    ctx.arc(cx, cy, outerR + 7, t * 0.36, t * 0.36 + 1.05);
    ctx.strokeStyle = "rgba(232, 176, 74, 0.62)";
    ctx.lineWidth = 2.0;
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(cx, cy, outerR + 7, -t * 0.28 + Math.PI, -t * 0.28 + Math.PI + 0.9);
    ctx.strokeStyle = "rgba(56, 189, 248, 0.58)";
    ctx.lineWidth = 1.8;
    ctx.stroke();

    // Inner dashed all-reduce interconnect ring
    ctx.setLineDash([5, 7]);
    ctx.beginPath();
    ctx.arc(cx, cy, ringR, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(56, 189, 248, 0.30)";
    ctx.lineWidth = 1.2;
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();

    // 2. Live Compute Node Topology Ring (6 hexagonal GPU/rack nodes + animated all-reduce & MoE packets)
    const livePeers = (_fairiesClusterData && _fairiesClusterData.local_node && Array.isArray(_fairiesClusterData.local_node.peers))
      ? _fairiesClusterData.local_node.peers
      : [];
    const localHost = (_fairiesClusterData && _fairiesClusterData.local_node && _fairiesClusterData.local_node.hostname)
      ? String(_fairiesClusterData.local_node.hostname).toUpperCase()
      : "LOCAL-NODE";
    const defaultNodes = [
      { tag: localHost, sub: "HEAD", col: [232, 176, 74], online: true },
      { tag: "UNIFIED-128G", sub: "128G", col: [56, 189, 248], online: true },
      { tag: "GPU-NODE", sub: "174t/s", col: [52, 211, 153], online: true },
      { tag: "PRO6000×4", sub: "384G", col: [232, 176, 74], online: true },
      { tag: "H100×2", sub: "552B", col: [167, 139, 250], online: true },
      { tag: "3FS-KV", sub: "7.76×", col: [56, 189, 248], online: true },
    ];
    const nodes = defaultNodes.map((dn, idx) => {
      if (idx > 0 && idx <= 2 && livePeers[idx - 1] && livePeers[idx - 1].name) {
        return {
          ...dn,
          tag: String(livePeers[idx - 1].name).toUpperCase().slice(0, 12),
          online: Boolean(livePeers[idx - 1].online),
        };
      }
      return dn;
    });

    const nodePts = nodes.map((nd, i) => {
      const a = -Math.PI / 2 + (i * Math.PI * 2) / nodes.length + Math.sin(t * 0.22 + i) * 0.03;
      return { ...nd, x: cx + Math.cos(a) * ringR, y: cy + Math.sin(a) * ringR, ang: a };
    });

    // Draw all-reduce ring edges & radial MoE expert-routing spokes with animated tensor packets
    for (let i = 0; i < nodePts.length; i++) {
      const n1 = nodePts[i];
      const n2 = nodePts[(i + 1) % nodePts.length];

      // All-reduce ring segment
      ctx.beginPath();
      ctx.moveTo(n1.x, n1.y);
      ctx.lineTo(n2.x, n2.y);
      ctx.strokeStyle = "rgba(56, 189, 248, 0.22)";
      ctx.lineWidth = 1.1;
      ctx.stroke();

      // Animated all-reduce packet pulsing along ring edge
      const pRing = (t * 0.55 + i * 0.17) % 1;
      const rxp = n1.x + (n2.x - n1.x) * pRing;
      const ryp = n1.y + (n2.y - n1.y) * pRing;
      ctx.fillStyle = "rgba(255, 212, 121, 0.90)";
      ctx.beginPath();
      ctx.arc(rxp, ryp, 2.3, 0, Math.PI * 2);
      ctx.fill();

      // Radial MoE spoke from central tensor core to node
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(n1.x, n1.y);
      ctx.strokeStyle = rgbaStr(n1.col, 0.20);
      ctx.lineWidth = 1.0;
      ctx.stroke();

      // Animated KV / expert routing packet moving outward/inward
      const dirOut = i % 2 === 0;
      const pSpoke = (t * 0.72 + i * 0.29) % 1;
      const frac = dirOut ? pSpoke : (1 - pSpoke);
      const sxp = cx + (n1.x - cx) * frac;
      const syp = cy + (n1.y - cy) * frac;
      ctx.fillStyle = rgbaStr(n1.col, 0.92);
      ctx.beginPath();
      ctx.arc(sxp, syp, 2.5, 0, Math.PI * 2);
      ctx.fill();
    }

    // Draw hexagonal compute nodes & crisp labels
    ctx.save();
    ctx.font = '600 9.5px "JetBrains Mono", ui-monospace, monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const nd of nodePts) {
      const glow = ctx.createRadialGradient(nd.x, nd.y, 2, nd.x, nd.y, 28);
      glow.addColorStop(0, rgbaStr(nd.col, state.isLight ? 0.22 : 0.34));
      glow.addColorStop(1, state.isLight ? "rgba(228, 224, 216, 0)" : "rgba(4, 6, 16, 0)");
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(nd.x, nd.y, 28, 0, Math.PI * 2);
      ctx.fill();

      drawHexagon(nd.x, nd.y, 17);
      ctx.fillStyle = state.isLight ? "rgba(244, 239, 231, 0.96)" : "rgba(9, 14, 30, 0.92)";
      ctx.fill();
      ctx.strokeStyle = state.isLight ? "rgba(23, 26, 38, 0.58)" : rgbaStr(nd.col, nd.online ? 0.85 : 0.38);
      ctx.lineWidth = 1.5;
      ctx.stroke();

      drawHexagon(nd.x, nd.y, 9);
      ctx.fillStyle = rgbaStr(nd.col, state.isLight ? 0.20 : 0.25);
      ctx.fill();

      ctx.fillStyle = state.isLight ? "#171a26" : "#eef2ff";
      ctx.fillText(nd.tag, nd.x, nd.y + 27);
      ctx.fillStyle = state.isLight ? "#78350f" : rgbaStr(nd.col, 0.85);
      ctx.fillText(nd.sub, nd.x, nd.y);
    }
    ctx.restore();

    // 3. Central 3D Rotating Tensor Hypercube + Inner Octahedron Core
    const rotY = t * 0.55;
    const rotX = 0.42 + Math.sin(t * 0.35) * 0.18;
    const cosY = Math.cos(rotY);
    const sinY = Math.sin(rotY);
    const cosX = Math.cos(rotX);
    const sinX = Math.sin(rotX);
    const proj = (x, y, z, scale) => {
      const x1 = x * cosY - z * sinY;
      const z1 = x * sinY + z * cosY;
      const y2 = y * cosX - z1 * sinX;
      const z2 = y * sinX + z1 * cosX;
      const k = 260 / (260 + z2 * scale);
      return { x: cx + x1 * scale * k, y: cy + y2 * scale * k, z: z2 };
    };

    const cubeVerts = [
      [-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
      [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1],
    ].map(([vx, vy, vz]) => proj(vx, vy, vz, 34));
    const cubeEdges = [
      [0, 1], [1, 2], [2, 3], [3, 0],
      [4, 5], [5, 6], [6, 7], [7, 4],
      [0, 4], [1, 5], [2, 6], [3, 7],
    ];
    for (const [a, b] of cubeEdges) {
      ctx.beginPath();
      ctx.moveTo(cubeVerts[a].x, cubeVerts[a].y);
      ctx.lineTo(cubeVerts[b].x, cubeVerts[b].y);
      ctx.strokeStyle = "rgba(232, 176, 74, 0.62)";
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }
    for (const v of cubeVerts) {
      ctx.fillStyle = "rgba(255, 212, 121, 0.92)";
      ctx.beginPath();
      ctx.arc(v.x, v.y, 2.4, 0, Math.PI * 2);
      ctx.fill();
    }

    const octVerts = [
      [0, -1.25, 0], [0, 1.25, 0], [-1.15, 0, 0], [1.15, 0, 0], [0, 0, -1.15], [0, 0, 1.15],
    ].map(([vx, vy, vz]) => proj(vx, vy, vz, 22));
    const octEdges = [
      [0, 2], [0, 3], [0, 4], [0, 5],
      [1, 2], [1, 3], [1, 4], [1, 5],
      [2, 4], [4, 3], [3, 5], [5, 2],
    ];
    for (const [a, b] of octEdges) {
      ctx.beginPath();
      ctx.moveTo(octVerts[a].x, octVerts[a].y);
      ctx.lineTo(octVerts[b].x, octVerts[b].y);
      ctx.strokeStyle = "rgba(56, 189, 248, 0.78)";
      ctx.lineWidth = 1.3;
      ctx.stroke();
    }

    // Core nuclear compute pulse
    const corePulse = 14 + Math.sin(t * 2.8) * 2.5;
    const cg = ctx.createRadialGradient(cx, cy, 1, cx, cy, corePulse * 2.6);
    cg.addColorStop(0.0, "rgba(255, 250, 232, 0.96)");
    cg.addColorStop(0.32, "rgba(232, 176, 74, 0.72)");
    cg.addColorStop(0.68, "rgba(56, 189, 248, 0.30)");
    cg.addColorStop(1.0, "rgba(4, 6, 16, 0)");
    ctx.fillStyle = cg;
    ctx.beginPath();
    ctx.arc(cx, cy, corePulse * 2.6, 0, Math.PI * 2);
    ctx.fill();
  }

  function drawSeedCore(cx, cy, t) {
    const th = anim.theme;
    const stage = String(state.activeTheme || "hearth").toLowerCase();
    const isAither = stage === "aitheros";
    const isUprize = stage === "uprizeos";
    const isFairies = stage === "fairies";

    // Subtle deep-space starfield nod for AitherOS, UprizeOS & FAIRIES
    if (isAither || isUprize || isFairies) {
      const starCount = isFairies ? 58 : 42;
      for (let i = 0; i < starCount; i++) {
        const ang = i * 2.399963229728653;
        const rad = 95 + ((i * 73) % 340);
        const sx = cx + Math.cos(ang + t * 0.015) * rad;
        const sy = cy + Math.sin(ang + t * 0.015) * rad * 0.68;
        const tw = 0.22 + 0.55 * (0.5 + 0.5 * Math.sin(t * (1.4 + (i % 5) * 0.4) + i));
        const col = isFairies
          ? (i % 3 === 0 ? [232, 176, 74] : (i % 3 === 1 ? [56, 189, 248] : [167, 139, 250]))
          : (isAither
            ? (i % 3 === 0 ? [144, 150, 162] : [156, 194, 254])
            : (i % 2 === 0 ? [110, 231, 183] : [156, 194, 254]));
        ctx.fillStyle = rgbaStr(col, tw);
        ctx.beginPath();
        ctx.arc(sx, sy, (i % 4 === 0) ? 1.5 : 0.95, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    const rings = [
      [368, 0.048],
      [236, 0.078],
      [126, 0.130],
    ];
    for (const [rr, alpha] of rings) {
      ctx.beginPath();
      ctx.arc(cx, cy, rr + Math.sin(t * 0.6 + rr * 0.01) * 1.6, 0, Math.PI * 2);
      ctx.strokeStyle = isAither
        ? rgbaStr(rr === 236 ? [144, 150, 162] : [110, 168, 254], alpha * 1.15)
        : rgbaStr(th.pri, alpha);
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    const pulse = 0.06 * Math.sin(t * 1.4);
    const outer = ctx.createRadialGradient(cx, cy, 4, cx, cy, 195);
    if (isAither) {
      outer.addColorStop(0.0, `rgba(156, 194, 254, ${0.22 + pulse})`);
      outer.addColorStop(0.32, "rgba(110, 168, 254, 0.16)");
      outer.addColorStop(0.66, "rgba(144, 150, 162, 0.08)");
      outer.addColorStop(1.0, "rgba(17, 18, 20, 0)");
    } else {
      outer.addColorStop(0.0, rgbaStr(th.hi, 0.38 + pulse));
      outer.addColorStop(0.28, rgbaStr(th.pri, 0.19));
      outer.addColorStop(0.64, rgbaStr(th.sec, 0.07));
      outer.addColorStop(1.0, "rgba(4, 3, 5, 0)");
    }
    ctx.fillStyle = outer;
    ctx.beginPath();
    ctx.arc(cx, cy, 195, 0, Math.PI * 2);
    ctx.fill();

    // Tier 4 FAIRIES: Supercomputer Cluster Compute Fabric (3D tensor core + hexagonal GPU nodes + all-reduce KV packets)
    if (isFairies) {
      drawFairiesClusterCore(cx, cy, t);
      return;
    }

    // Tier 3 UprizeOS: Spatial 3D 3-arm spiral galaxy + orbital BeadSpace constellation
    if (isUprize) {
      const gCore = ctx.createRadialGradient(cx, cy, 2, cx, cy, 175);
      gCore.addColorStop(0.0, "rgba(238, 255, 248, 0.72)");
      gCore.addColorStop(0.28, "rgba(52, 211, 153, 0.34)");
      gCore.addColorStop(0.64, "rgba(56, 189, 248, 0.14)");
      gCore.addColorStop(1.0, "rgba(3, 5, 8, 0)");
      ctx.fillStyle = gCore;
      ctx.beginPath();
      ctx.arc(cx, cy, 175, 0, Math.PI * 2);
      ctx.fill();

      for (let arm = 0; arm < 3; arm++) {
        const baseA = arm * ((Math.PI * 2) / 3) + t * 0.24;
        const armCol = arm === 0 ? [52, 211, 153] : (arm === 1 ? [56, 189, 248] : [110, 231, 183]);
        for (let pt = 0; pt < 26; pt++) {
          const frac = pt / 26;
          const rArm = 12 + frac * 155;
          const aArm = baseA + frac * 3.05;
          const px = cx + Math.cos(aArm) * rArm;
          const py = cy + Math.sin(aArm) * rArm * 0.62;
          ctx.fillStyle = rgbaStr(armCol, (1 - frac) * 0.84);
          ctx.beginPath();
          ctx.arc(px, py, 1.3 + (1 - frac) * 2.5, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      for (let oIdx = 0; oIdx < 2; oIdx++) {
        const rxU = 84 + oIdx * 34;
        const ryU = 30 + oIdx * 12;
        const tiltU = oIdx === 0 ? -0.34 : 0.28;
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(tiltU);
        ctx.beginPath();
        ctx.ellipse(0, 0, rxU, ryU, 0, 0, Math.PI * 2);
        ctx.strokeStyle = oIdx === 0 ? "rgba(52, 211, 153, 0.42)" : "rgba(56, 189, 248, 0.34)";
        ctx.lineWidth = 1.25;
        ctx.stroke();
        const orbA = t * (oIdx === 0 ? 0.65 : -0.48) + oIdx * 1.9;
        const ox = Math.cos(orbA) * rxU;
        const oy = Math.sin(orbA) * ryU;
        ctx.fillStyle = oIdx === 0 ? "rgba(110, 231, 183, 0.96)" : "rgba(56, 189, 248, 0.96)";
        ctx.beginPath();
        ctx.arc(ox, oy, 3.6, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      return;
    }

    // AitherOS nod to Planet / Space: subtle obsidian crescent planet + calm slate-blue rings behind the plasma flame
    if (isAither) {
      const orbAng = t * 0.72;
      const rx = 86;
      const ry = 30;
      const tilt = -0.32;
      const moonX = Math.cos(orbAng) * rx;
      const moonY = Math.sin(orbAng) * ry;
      const moonFront = Math.sin(orbAng) >= 0;

      const drawMoon = () => {
        ctx.save();
        ctx.translate(cx, cy + 6);
        ctx.rotate(tilt);
        const mg = ctx.createRadialGradient(moonX, moonY, 0.5, moonX, moonY, 14);
        mg.addColorStop(0, "rgba(230, 232, 236, 0.98)");
        mg.addColorStop(0.4, "rgba(156, 194, 254, 0.68)");
        mg.addColorStop(1, "rgba(110, 168, 254, 0)");
        ctx.fillStyle = mg;
        ctx.beginPath();
        ctx.arc(moonX, moonY, 14, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "rgba(230, 232, 236, 0.98)";
        ctx.beginPath();
        ctx.arc(moonX, moonY, 3.8, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      };

      if (!moonFront) drawMoon();

      // Back half of planetary rings
      ctx.save();
      ctx.translate(cx, cy + 6);
      ctx.rotate(tilt);
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, Math.PI, Math.PI * 2);
      ctx.strokeStyle = "rgba(110, 168, 254, 0.52)";
      ctx.lineWidth = 1.6;
      ctx.stroke();
      ctx.beginPath();
      ctx.ellipse(0, 0, rx - 11, ry - 4.5, 0, Math.PI, Math.PI * 2);
      ctx.strokeStyle = "rgba(144, 150, 162, 0.42)";
      ctx.lineWidth = 1.1;
      ctx.stroke();
      ctx.restore();

      // Planet silhouette with calm slate-blue rim-light
      const pR = 38;
      const pGrad = ctx.createRadialGradient(cx - 14, cy - 8, 4, cx, cy + 6, pR);
      pGrad.addColorStop(0.0, "rgba(31, 34, 40, 0.85)");
      pGrad.addColorStop(0.65, "rgba(22, 24, 28, 0.94)");
      pGrad.addColorStop(1.0, "rgba(110, 168, 254, 0.28)");
      ctx.fillStyle = pGrad;
      ctx.beginPath();
      ctx.arc(cx, cy + 6, pR, 0, Math.PI * 2);
      ctx.fill();

      // Subtle slate-blue crescent highlight on planet rim
      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy + 6, pR, Math.PI * 0.92, Math.PI * 1.68);
      ctx.strokeStyle = "rgba(156, 194, 254, 0.72)";
      ctx.lineWidth = 1.8;
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(cx, cy + 6, pR, -Math.PI * 0.18, Math.PI * 0.42);
      ctx.strokeStyle = "rgba(144, 150, 162, 0.48)";
      ctx.lineWidth = 1.4;
      ctx.stroke();
      ctx.restore();

      // Calm slate-blue flame burning at the planet's heart
      drawAnimatedFlame(cx, cy - 4, t, "aitheros");

      // Front half of planetary rings
      ctx.save();
      ctx.translate(cx, cy + 6);
      ctx.rotate(tilt);
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI);
      ctx.strokeStyle = "rgba(110, 168, 254, 0.64)";
      ctx.lineWidth = 1.7;
      ctx.stroke();
      ctx.beginPath();
      ctx.ellipse(0, 0, rx - 11, ry - 4.5, 0, 0, Math.PI);
      ctx.strokeStyle = "rgba(144, 150, 162, 0.50)";
      ctx.lineWidth = 1.15;
      ctx.stroke();
      ctx.restore();

      if (moonFront) drawMoon();
      return;
    }

    // HomeOS (Hearth): warm subtle orbit ring + animated hearth flame + ember sparks
    const orbAng = t * 0.82;
    const rx = 68;
    const ry = 24;
    const tilt = -0.26;
    const pearlLocalX = Math.cos(orbAng) * rx;
    const pearlLocalY = Math.sin(orbAng) * ry;
    const pearlFront = Math.sin(orbAng) >= 0;

    const drawPearl = () => {
      ctx.save();
      ctx.translate(cx, cy + 12);
      ctx.rotate(tilt);
      const pg = ctx.createRadialGradient(pearlLocalX, pearlLocalY, 0.5, pearlLocalX, pearlLocalY, 13);
      pg.addColorStop(0, rgbaStr(th.coreWhite, 0.98));
      pg.addColorStop(0.4, rgbaStr(th.hi, 0.68));
      pg.addColorStop(1, rgbaStr(th.pri, 0));
      ctx.fillStyle = pg;
      ctx.beginPath();
      ctx.arc(pearlLocalX, pearlLocalY, 13, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = rgbaStr(th.coreWhite, 1);
      ctx.beginPath();
      ctx.arc(pearlLocalX, pearlLocalY, 3.6, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    };

    if (!pearlFront) drawPearl();

    ctx.save();
    ctx.translate(cx, cy + 12);
    ctx.rotate(tilt);
    ctx.beginPath();
    ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
    ctx.strokeStyle = rgbaStr(th.hi, 0.44);
    ctx.lineWidth = 1.3;
    ctx.stroke();
    ctx.restore();

    drawAnimatedFlame(cx, cy, t, "hearth");

    if (pearlFront) drawPearl();
  }

  function updateAndDrawFirefly(t, dt, showInSeed) {
    const ff = anim.firefly;
    const th = anim.theme;
    const cx = anim.w * 0.5;
    const cy = seedCenterY();
    const soil = seedSoilPos();

    if (ff.mode === "planting") {
      ff.prog = Math.min(1, ff.prog + dt * 1.25);
      const p = easeInOutQuad(ff.prog);
      const ctrlX = lerp(ff.startX, soil.x, 0.45);
      const ctrlY = Math.min(ff.startY, soil.y) - 90;
      const inv = 1 - p;
      ff.x = inv * inv * ff.startX + 2 * inv * p * ctrlX + p * p * soil.x;
      ff.y = inv * inv * ff.startY + 2 * inv * p * ctrlY + p * p * (soil.y - 26);
      if (ff.prog >= 1) {
        spawnShockwave(soil.x, soil.y, 138, th.hi);
        spawnShockwave(soil.x, soil.y, 82, th.pri);
        ff.mode = "departing";
        ff.startX = ff.x;
        ff.startY = ff.y;
        ff.prog = 0;
      }
    } else if (ff.mode === "departing") {
      ff.prog = Math.min(1, ff.prog + dt * 0.9);
      const p = easeOutCubic(ff.prog);
      ff.x = lerp(ff.startX, anim.w * 0.28, p);
      ff.y = lerp(ff.startY, -40, p);
      if (ff.prog >= 1) {
        ff.mode = "idle";
        ff.trail = [];
      }
    } else if (showInSeed) {
      ff.mode = "drift";
      ff.x = cx + Math.cos(t * 0.52) * 195 + Math.sin(t * 1.08) * 26;
      ff.y = cy + Math.sin(t * 0.68) * 90 - 24;
    } else {
      return;
    }

    ff.trail.push({ x: ff.x, y: ff.y });
    if (ff.trail.length > 22) ff.trail.shift();

    for (let i = 0; i < ff.trail.length; i += 2) {
      const pt = ff.trail[i];
      const frac = i / ff.trail.length;
      ctx.fillStyle = rgbaStr(th.hi, frac * 0.46);
      ctx.beginPath();
      ctx.arc(pt.x, pt.y, 1.35, 0, Math.PI * 2);
      ctx.fill();
    }

    const glow = ctx.createRadialGradient(ff.x, ff.y, 1, ff.x, ff.y, 26);
    glow.addColorStop(0, rgbaStr(th.coreWhite, 0.96));
    glow.addColorStop(0.4, rgbaStr(th.hi, 0.44));
    glow.addColorStop(1, rgbaStr(th.pri, 0));
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(ff.x, ff.y, 26, 0, Math.PI * 2);
    ctx.fill();

    const flutter = Math.sin(t * 28) * 0.25;
    ctx.save();
    ctx.translate(ff.x, ff.y);
    ctx.fillStyle = rgbaStr(th.coreWhite, 0.85);
    ctx.save();
    ctx.rotate(-0.45 + flutter);
    ctx.beginPath();
    ctx.ellipse(-6, -2, 7.5, 3.2, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.save();
    ctx.rotate(0.45 - flutter);
    ctx.beginPath();
    ctx.ellipse(6, -2, 7.5, 3.2, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.fillStyle = rgbaStr(th.coreWhite, 1.0);
    ctx.beginPath();
    ctx.arc(0, 1.5, 3.4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function drawOrganicStem(t, nCards, isMesh) {
    const th = anim.theme;
    const soil = seedSoilPos();
    const seedX = soil.x;
    const seedY = soil.y;
    const count = Math.max(1, Math.min(9, nCards || 1));
    const maxH = Math.min((anim.h - anim.bottomPad) * 0.56, 108 + count * 56);
    const curH = maxH * clamp(anim.stemGrow, 0.08, 1);
    const topY = Math.max(106, seedY - curH);
    const sway = Math.sin(t * 0.65) * 4.5;

    const aura = ctx.createRadialGradient(seedX, seedY, 2, seedX, seedY, 96);
    aura.addColorStop(0, rgbaStr(th.hi, 0.44 + 0.07 * Math.sin(t * 1.6)));
    aura.addColorStop(0.42, rgbaStr(th.pri, 0.16));
    aura.addColorStop(1, "rgba(4, 3, 5, 0)");
    ctx.fillStyle = aura;
    ctx.beginPath();
    ctx.arc(seedX, seedY, 96, 0, Math.PI * 2);
    ctx.fill();

    if (!isMesh) {
      ctx.save();
      ctx.strokeStyle = rgbaStr(th.pri, 0.24);
      ctx.lineWidth = 1.3;
      const rootEnds = [
        [seedX - 24, seedY + 24],
        [seedX + 46, seedY + 30],
        [seedX + 110, seedY + 36],
      ];
      for (const [rx, ry] of rootEnds) {
        ctx.beginPath();
        ctx.moveTo(seedX, seedY + 4);
        ctx.quadraticCurveTo(seedX + (rx - seedX) * 0.4, seedY + 22, rx, ry);
        ctx.stroke();
      }
      ctx.restore();
    }

    const passes = [
      [7.0, rgbaStr(th.pri, 0.16)],
      [2.6, rgbaStr(th.pri, 0.92)],
      [1.1, rgbaStr(th.coreWhite, 0.92)],
    ];
    for (const [lw, col] of passes) {
      ctx.beginPath();
      ctx.moveTo(seedX, seedY);
      ctx.bezierCurveTo(
        seedX - 9 + sway,
        seedY - curH * 0.34,
        seedX + 10 - sway,
        seedY - curH * 0.70,
        seedX + sway * 0.3,
        topY
      );
      ctx.strokeStyle = col;
      ctx.lineWidth = lw;
      ctx.lineCap = "round";
      ctx.stroke();
    }

    const leafCount = nCards > 0 ? Math.min(9, nCards) : 2;
    const leafColors = [th.hexPri, th.hexHi, th.hexSec, th.hexPri];
    for (let i = 0; i < leafCount; i++) {
      const frac = (i + 1) / (leafCount + 1);
      if (frac > anim.stemGrow + 0.05) continue;
      const ly = seedY - curH * frac;
      const lx = seedX + Math.sin(frac * Math.PI * 1.4) * 5 + sway * frac * 0.35;
      const side = i % 2 === 0 ? 1 : -1;
      const leafScale = easeOutCubic((anim.stemGrow - frac * 0.5) * 2.2);

      ctx.save();
      ctx.translate(lx, ly);
      ctx.rotate(side * (0.52 + Math.sin(t * 0.9 + i) * 0.06));
      ctx.scale(leafScale, leafScale * 0.48);
      ctx.fillStyle = leafColors[i % leafColors.length];
      ctx.globalAlpha = 0.88;
      ctx.beginPath();
      ctx.arc(side * 14, 0, 13, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    if (nCards >= 5 && anim.stemGrow > 0.78) {
      const bloomX = seedX + sway * 0.3;
      const bloomY = topY;
      for (let p = 0; p < 5; p++) {
        const ang = (p * Math.PI * 2) / 5 + t * 0.14;
        const px = bloomX + Math.cos(ang) * 10;
        const py = bloomY + Math.sin(ang) * 10;
        ctx.fillStyle = rgbaStr(th.hi, 0.94);
        ctx.beginPath();
        ctx.arc(px, py, 5.4, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.fillStyle = rgbaStr(th.coreWhite, 1.0);
      ctx.beginPath();
      ctx.arc(bloomX, bloomY, 4.4, 0, Math.PI * 2);
      ctx.fill();
    }

    ctx.fillStyle = th.hexHi;
    ctx.beginPath();
    ctx.arc(seedX, seedY, 8.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = rgbaStr(th.coreWhite, 1.0);
    ctx.beginPath();
    ctx.arc(seedX - 1.6, seedY - 1.6, 3.5, 0, Math.PI * 2);
    ctx.fill();
  }

  function drawCardTethers(t) {
    const th = anim.theme;
    const soil = seedSoilPos();
    let idx = 0;
    for (const [cardId, rect] of anim.cardRects.entries()) {
      const anchorX = rect.x + 8;
      const anchorY = rect.y + rect.h * 0.5;
      const startY = soil.y - Math.min(260, 42 + idx * 38);
      const ctrl1X = soil.x + 110;
      const ctrl1Y = startY;
      const ctrl2X = anchorX - 95;
      const ctrl2Y = anchorY;

      ctx.save();
      ctx.setLineDash([3, 6]);
      ctx.strokeStyle = cardId === state.focusedCardId
        ? rgbaStr(th.hi, 0.44)
        : rgbaStr(th.pri, 0.17);
      ctx.lineWidth = cardId === state.focusedCardId ? 1.4 : 1.0;
      ctx.beginPath();
      ctx.moveTo(soil.x + 4, startY);
      ctx.bezierCurveTo(ctrl1X, ctrl1Y, ctrl2X, ctrl2Y, anchorX, anchorY);
      ctx.stroke();
      ctx.restore();

      const u = (t * 0.24 + idx * 0.27) % 1;
      const inv = 1 - u;
      const px =
        inv * inv * inv * (soil.x + 4) +
        3 * inv * inv * u * ctrl1X +
        3 * inv * u * u * ctrl2X +
        u * u * u * anchorX;
      const py =
        inv * inv * inv * startY +
        3 * inv * inv * u * ctrl1Y +
        3 * inv * u * u * ctrl2Y +
        u * u * u * anchorY;

      ctx.fillStyle = rgbaStr(th.hi, 0.72);
      ctx.beginPath();
      ctx.arc(px, py, 2.0, 0, Math.PI * 2);
      ctx.fill();

      idx++;
    }
  }

  function drawConstructions(now) {
    const th = anim.theme;
    for (let i = anim.constructions.length - 1; i >= 0; i--) {
      const c = anim.constructions[i];
      if (now < c.startedAt) continue;
      const elapsed = now - c.startedAt;
      const p = clamp(elapsed / c.duration, 0, 1);
      const rect = anim.cardRects.get(c.cardId);
      if (!rect) {
        if (p >= 1) anim.constructions.splice(i, 1);
        continue;
      }

      const { x, y, w, h } = rect;
      const anchors = [
        [x, y],
        [x + w * 0.5, y],
        [x + w, y],
        [x + w, y + h * 0.5],
        [x + w, y + h],
        [x + w * 0.5, y + h],
        [x, y + h],
        [x, y + h * 0.5],
      ];

      if (p > 0.18) {
        const boxAlpha = p < 0.82 ? easeOutCubic((p - 0.18) / 0.45) : (1 - (p - 0.82) / 0.18);
        ctx.save();
        ctx.strokeStyle = rgbaStr(th.hi, boxAlpha * 0.78);
        ctx.lineWidth = 1.4;
        ctx.setLineDash([6, 4]);
        ctx.strokeRect(x, y, w, h);
        ctx.restore();

        for (const [ax, ay] of anchors) {
          const ng = ctx.createRadialGradient(ax, ay, 0.5, ax, ay, 11);
          ng.addColorStop(0, rgbaStr(th.coreWhite, boxAlpha * 0.96));
          ng.addColorStop(0.45, rgbaStr(th.pri, boxAlpha * 0.55));
          ng.addColorStop(1, rgbaStr(th.pri, 0));
          ctx.fillStyle = ng;
          ctx.beginPath();
          ctx.arc(ax, ay, 11, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      const flightP = easeOutCubic(Math.min(1, p / 0.78));
      for (let mIdx = 0; mIdx < c.motes.length; mIdx++) {
        const m = c.motes[mIdx];
        const anchor = anchors[mIdx % anchors.length];
        const mx = lerp(m.sx, anchor[0], flightP) + Math.cos(m.angle + p * 8) * (1 - flightP) * 28;
        const my = lerp(m.sy, anchor[1], flightP) + Math.sin(m.angle + p * 8) * (1 - flightP) * 22;
        const mAlpha = p < 0.85 ? 0.95 : (1 - (p - 0.85) / 0.15);

        const mg = ctx.createRadialGradient(mx, my, 0.5, mx, my, m.size * 4.5);
        mg.addColorStop(0, rgbaStr(th.coreWhite, mAlpha));
        mg.addColorStop(0.5, rgbaStr(th.pri, mAlpha * 0.45));
        mg.addColorStop(1, rgbaStr(th.pri, 0));
        ctx.fillStyle = mg;
        ctx.beginPath();
        ctx.arc(mx, my, m.size * 4.5, 0, Math.PI * 2);
        ctx.fill();
      }

      if (p >= 0.76 && !c.revealed) {
        c.revealed = true;
        const cardEl = dom.cardsStage.querySelector(`.hearth-card[data-card-id="${CSS.escape(c.cardId)}"]`);
        if (cardEl) {
          cardEl.classList.remove("constructing");
          cardEl.classList.add("materialized");
        }
      }

      if (p >= 1) {
        anim.constructions.splice(i, 1);
      }
    }
  }

  function drawAmbientSwarm(t, now) {
    const th = anim.theme;
    const boosted = now < anim.swarmBoostUntil;
    const count = boosted ? anim.swarmMotes.length : 16;
    const rects = Array.from(anim.cardRects.values());
    const minX = 240;
    const maxX = Math.max(400, anim.w - 200);
    const minY = 96;
    const maxY = Math.max(260, anim.h - 108 - anim.bottomPad);

    for (let i = 0; i < count; i++) {
      const m = anim.swarmMotes[i];
      const speed = boosted ? 2.6 : 0.7;
      if (rects.length > 0 && boosted) {
        const target = rects[m.targetIdx % rects.length];
        const tx = target.x + target.w * 0.5 + Math.cos(t * 1.4 + m.phase) * (target.w * 0.46);
        const ty = target.y + target.h * 0.5 + Math.sin(t * 1.2 + m.phase) * (target.h * 0.44);
        m.x = lerp(m.x, tx, 0.035);
        m.y = lerp(m.y, ty, 0.035);
      } else {
        m.x += m.vx * speed + Math.cos(t * 0.5 + m.phase) * 0.25;
        m.y += m.vy * speed + Math.sin(t * 0.6 + m.phase) * 0.22;
        if (m.x < minX) m.x = maxX;
        if (m.x > maxX) m.x = minX;
        if (m.y < minY) m.y = maxY;
        if (m.y > maxY) m.y = minY;
      }

      const bright = (boosted ? 0.58 : 0.30) + 0.26 * Math.sin(t * 1.9 + m.phase);
      const glowR = m.r * (boosted ? 5.2 : 3.8);
      const g = ctx.createRadialGradient(m.x, m.y, 0.4, m.x, m.y, glowR);
      g.addColorStop(0, rgbaStr(th.coreWhite, Math.min(1, bright + 0.35)));
      g.addColorStop(0.42, rgbaStr(th.pri, bright * 0.52));
      g.addColorStop(1, rgbaStr(th.sec, 0));
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(m.x, m.y, glowR, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function drawMeshRootsAndConstellation(t) {
    const th = anim.theme;
    const soil = seedSoilPos();
    const seedX = soil.x;
    const seedY = soil.y;

    const spacerRect = dom.meshConstellationSpacer.getBoundingClientRect();
    const bandTop = spacerRect.height > 40 ? spacerRect.top + 20 : anim.h * 0.58;
    const bandBot = spacerRect.height > 40 ? spacerRect.bottom - 26 : anim.h * 0.78;
    const bandLeft = Math.max(180, anim.w * 0.16);
    const bandRight = Math.min(anim.w - 230, anim.w * 0.80);

    const pts = [];
    const cols = 7;
    for (let i = 0; i < cols; i++) {
      const frac = i / (cols - 1);
      const x = lerp(bandLeft, bandRight, frac);
      const y = lerp(bandTop, bandBot, i % 2 === 0 ? 0.35 : 0.72) + Math.sin(t * 0.7 + i * 1.1) * 4;
      pts.push({ x, y, major: i === 1 || i === 3 || i === 5 });
    }

    ctx.save();
    ctx.strokeStyle = rgbaStr(th.pri, 0.18);
    ctx.lineWidth = 1;
    for (let i = 0; i < pts.length; i++) {
      for (let j = i + 1; j < pts.length; j++) {
        if (j - i <= 2) {
          ctx.beginPath();
          ctx.moveTo(pts[i].x, pts[i].y);
          ctx.lineTo(pts[j].x, pts[j].y);
          ctx.stroke();
        }
      }
    }
    ctx.restore();

    const modelEls = dom.modelFamilyGrid.querySelectorAll(".model-tier-card");
    const rootTargets = [];
    modelEls.forEach((el) => {
      const r = el.getBoundingClientRect();
      if (r.width > 0) rootTargets.push({ x: r.left + r.width * 0.5, y: r.bottom - 2, kind: "model" });
    });
    pts.filter((p) => p.major).forEach((p) => rootTargets.push({ x: p.x, y: p.y, kind: "mesh" }));

    rootTargets.forEach((tgt, idx) => {
      const c1x = seedX + 60;
      const c1y = seedY + (tgt.kind === "mesh" ? 54 : -18);
      const c2x = tgt.x - 70;
      const c2y = tgt.y + (tgt.kind === "mesh" ? -28 : 34);

      ctx.beginPath();
      ctx.moveTo(seedX, seedY + 2);
      ctx.bezierCurveTo(c1x, c1y, c2x, c2y, tgt.x, tgt.y);
      ctx.strokeStyle = tgt.kind === "mesh"
        ? rgbaStr(th.hi, 0.44)
        : rgbaStr(th.pri, 0.28);
      ctx.lineWidth = tgt.kind === "mesh" ? 1.8 : 1.3;
      ctx.stroke();

      const u = (t * 0.34 + idx * 0.19) % 1;
      const inv = 1 - u;
      const px = inv * inv * inv * seedX + 3 * inv * inv * u * c1x + 3 * inv * u * u * c2x + u * u * u * tgt.x;
      const py = inv * inv * inv * (seedY + 2) + 3 * inv * inv * u * c1y + 3 * inv * u * u * c2y + u * u * u * tgt.y;

      const pg = ctx.createRadialGradient(px, py, 0.4, px, py, 8);
      pg.addColorStop(0, rgbaStr(th.coreWhite, 0.96));
      pg.addColorStop(0.5, rgbaStr(th.hi, 0.55));
      pg.addColorStop(1, rgbaStr(th.pri, 0));
      ctx.fillStyle = pg;
      ctx.beginPath();
      ctx.arc(px, py, 8, 0, Math.PI * 2);
      ctx.fill();
    });

    pts.forEach((p, idx) => {
      const pulse = 0.5 + 0.28 * Math.sin(t * 1.4 + idx);
      if (p.major) {
        const g = ctx.createRadialGradient(p.x, p.y, 1, p.x, p.y, 26);
        g.addColorStop(0, rgbaStr(th.hi, 0.58 * pulse));
        g.addColorStop(1, rgbaStr(th.pri, 0));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(p.x, p.y, 26, 0, Math.PI * 2);
        ctx.fill();

        ctx.strokeStyle = rgbaStr(th.hi, 0.90);
        ctx.fillStyle = th.bgMid;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.roundRect(p.x - 8, p.y - 8, 16, 16, 4);
        ctx.fill();
        ctx.stroke();
      } else {
        ctx.fillStyle = rgbaStr(th.pri, 0.45 + 0.25 * pulse);
        ctx.beginPath();
        ctx.arc(p.x, p.y, 3.2, 0, Math.PI * 2);
        ctx.fill();
      }
    });
  }

  function drawShockwaves(dt) {
    for (let i = anim.shockwaves.length - 1; i >= 0; i--) {
      const sw = anim.shockwaves[i];
      sw.r += (sw.maxR - sw.r) * Math.min(1, dt * 4.5) + dt * 28;
      sw.alpha = Math.max(0, 1 - sw.r / sw.maxR);
      if (sw.alpha <= 0.02) {
        anim.shockwaves.splice(i, 1);
        continue;
      }
      ctx.beginPath();
      ctx.arc(sw.x, sw.y, sw.r, 0, Math.PI * 2);
      ctx.strokeStyle = rgbaStr(sw.rgb || anim.theme.hi, sw.alpha * 0.72);
      ctx.lineWidth = 1.8;
      ctx.stroke();
    }
  }

  // --- Power-Aware Main Animation Loop (pauses when hidden/occluded/reduced-motion; <=12fps calm idle, 60fps active) ---
  const _reduceMotionMq = (typeof window !== "undefined" && typeof window.matchMedia === "function")
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : null;

  function isReducedMotion() {
    if (typeof document !== "undefined" && document.documentElement && document.documentElement.dataset.reduceMotion === "true") {
      return true;
    }
    return Boolean(_reduceMotionMq && _reduceMotionMq.matches);
  }

  function isAnimationPaused() {
    return Boolean(document.hidden || anim.occluded || isReducedMotion());
  }

  function isHighActivity(now) {
    return (
      now - anim.lastInteractionAt < 4000 ||
      anim.constructions.length > 0 ||
      anim.shockwaves.length > 0 ||
      now < anim.swarmBoostUntil ||
      anim.firefly.mode === "planting" ||
      anim.firefly.mode === "departing"
    );
  }

  function stopAnimLoop() {
    if (anim.rafId) {
      cancelAnimationFrame(anim.rafId);
      anim.rafId = 0;
    }
    if (anim.idleTimer) {
      clearTimeout(anim.idleTimer);
      anim.idleTimer = 0;
    }
  }

  function scheduleNextFrame(now) {
    stopAnimLoop();
    if (isAnimationPaused()) return;
    if (isHighActivity(now)) {
      anim.rafId = requestAnimationFrame(tick);
    } else {
      anim.idleTimer = setTimeout(() => {
        anim.idleTimer = 0;
        if (!isAnimationPaused()) {
          anim.rafId = requestAnimationFrame(tick);
        }
      }, 85);
    }
  }

  function bumpActivity() {
    const now = performance.now();
    anim.lastInteractionAt = now;
    if (isReducedMotion()) {
      anim.shockwaves = [];
      if (!document.hidden && !anim.occluded && !anim.rafId) {
        anim.lastTs = now;
        anim.rafId = requestAnimationFrame(tick);
      }
      return;
    }
    if (!isAnimationPaused() && !anim.rafId) {
      if (anim.idleTimer) {
        clearTimeout(anim.idleTimer);
        anim.idleTimer = 0;
      }
      anim.lastTs = now;
      anim.rafId = requestAnimationFrame(tick);
    }
  }

  if (_reduceMotionMq && typeof _reduceMotionMq.addEventListener === "function") {
    _reduceMotionMq.addEventListener("change", () => {
      if (isReducedMotion()) {
        stopAnimLoop();
        anim.shockwaves = [];
      } else {
        bumpActivity();
      }
    });
  }

  function tick(now) {
    anim.rafId = 0;
    const dt = Math.min(0.12, Math.max(0.001, (now - anim.lastTs) / 1000));
    anim.lastTs = now;
    anim.t += dt;

    anim.stemGrow = lerp(anim.stemGrow, anim.stemTarget, Math.min(1, dt * 3.8));

    ctx.save();
    ctx.setTransform(anim.dpr, 0, 0, anim.dpr, 0, 0);

    if (anim.dotCache) {
      ctx.drawImage(anim.dotCache, 0, 0, anim.w, anim.h);
    } else {
      ctx.fillStyle = anim.theme.bgVoid;
      ctx.fillRect(0, 0, anim.w, anim.h);
    }

    const sc = effectiveScene();
    if (sc === "seed") {
      drawSeedCore(anim.w * 0.5, seedCenterY(), anim.t);
      updateAndDrawFirefly(anim.t, dt, true);
    } else if (sc === "cards") {
      drawOrganicStem(anim.t, state.cards.length, false);
      drawCardTethers(anim.t);
      drawAmbientSwarm(anim.t, now);
      drawConstructions(now);
      if (anim.firefly.mode === "planting" || anim.firefly.mode === "departing") {
        updateAndDrawFirefly(anim.t, dt, false);
      }
    } else if (sc === "mesh") {
      anim.stemGrow = Math.max(anim.stemGrow, 0.55);
      drawOrganicStem(anim.t, Math.max(3, state.cards.length), true);
      drawMeshRootsAndConstellation(anim.t);
    }

    drawShockwaves(dt);
    drawSupernova(dt);
    ctx.restore();
    scheduleNextFrame(now);
  }

  // --- Extensions & AitherShop Drawer + Hardware Posture + Two-Tier Brain Drawer ---
  function showHearthToast(msg, durationMs = 3200) {
    if (!dom.hearthToast) return;
    dom.hearthToast.textContent = String(msg || "");
    dom.hearthToast.hidden = false;
    if (state.toastTimer) clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => {
      if (dom.hearthToast) dom.hearthToast.hidden = true;
    }, durationMs);
  }

  function buildSkeletonHtml(label = "Loading…", lines = 3) {
    const widths = ["dg-skeleton-med", "dg-skeleton-full", "dg-skeleton-short"];
    const bars = Array.from({ length: Math.max(1, Math.min(4, lines)) }, (_, i) => `<div class="dg-skeleton-line ${widths[i % widths.length]}"></div>`).join("");
    return `<div class="dg-skeleton-card" role="status" aria-live="polite" aria-busy="true"><span class="dg-skeleton-label">${escapeHtml(label)}</span>${bars}</div>`;
  }

  function buildErrorRecoveryHtml(title, detail, retryAttr = "") {
    const btn = retryAttr ? `<button type="button" class="dg-retry-btn" ${retryAttr}>↻ Retry</button>` : "";
    return `<div class="dg-error-card" role="alert"><div class="dg-error-main"><span class="dg-error-title">${escapeHtml(title)}</span><span class="dg-error-desc">${escapeHtml(detail)}</span></div>${btn}</div>`;
  }

  function closeAllDrawers() {
    if (dom.extDrawer) dom.extDrawer.hidden = true;
    if (dom.brainDrawer) dom.brainDrawer.hidden = true;
    if (dom.brainConfirmBar) dom.brainConfirmBar.hidden = true;
    state.pendingPromote = null;
  }

  function setExtTab(tab) {
    const t = ["packs", "skills", "agents", "shop", "catalog", "models", "backends", "edge", "proton"].includes(tab) ? tab : "packs";
    state.extTab = t;
    if (dom.extTabs) {
      dom.extTabs.querySelectorAll(".drawer-tab").forEach((btn) => {
        const isAct = btn.dataset.extTab === t;
        btn.classList.toggle("active", isAct);
        btn.setAttribute("aria-selected", String(isAct));
      });
    }
    const isModels = t === "models";
    const isBackends = t === "backends";
    const isEdge = t === "edge";
    const isProton = t === "proton";
    const isCatalog = t === "catalog";
    if (dom.extSearchRow) dom.extSearchRow.hidden = isModels || isBackends || isEdge || isProton || isCatalog;
    if (dom.extList) dom.extList.hidden = isModels || isBackends || isEdge || isProton || isCatalog;
    if (dom.extPosturePane) dom.extPosturePane.hidden = !isModels;
    if (dom.extBackendsPane) dom.extBackendsPane.hidden = !isBackends;
    if (dom.extEdgePane) dom.extEdgePane.hidden = !isEdge;
    if (dom.extProtonPane) dom.extProtonPane.hidden = !isProton;
    if (dom.extCatalogPane) dom.extCatalogPane.hidden = !isCatalog;
    if (isModels) {
      loadPosturePlan();
    } else if (isBackends) {
      loadBackendsPane(false);
    } else if (isEdge) {
      loadEdgePane(false);
    } else if (isProton) {
      loadProtonSuitePane();
    } else if (isCatalog) {
      loadCatalogPane();
    } else {
      loadExtensions(t, state.extQuery);
    }
  }


  async function loadCatalogPane() {
    if (!dom.extCatalogPane) return;
    dom.extCatalogPane.innerHTML = `<div class="ext-item-card"><div class="ext-item-desc">Syncing Projects, Completed Apps &amp; Completed Solutions…</div></div>`;
    const res = await api("/api/apps/catalog");
    const tax = (res && res.taxonomy) || {};
    const projects = Array.isArray(tax.projects) ? tax.projects : [];
    const apps = Array.isArray(tax.completed_apps) ? tax.completed_apps : [];
    const solutions = Array.isArray(tax.completed_solutions) ? tax.completed_solutions : [];

    dom.extCatalogPane.innerHTML = "";
    const addBox = document.createElement("form");
    addBox.className = "ext-item-card";
    addBox.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">✦ Deploy OpenAW App to Desktop Anywhere</span>
        <button type="button" id="btn-catalog-sync" class="drawer-ghost-btn">↻ Sync</button>
      </div>
      <div class="ext-item-desc">Register or sync OpenAW Build App deployments into your local OS launcher.</div>
      <div class="inline-add-form">
        <input class="inline-input cat-app-name" type="text" placeholder="App name" maxlength="64" />
        <input class="inline-input cat-app-url" type="url" placeholder="https://app.openaw.org/..." required />
        <button type="submit" class="inline-add-btn">+ Pin</button>
      </div>
    `;
    addBox.querySelector("#btn-catalog-sync").addEventListener("click", () => loadCatalogPane());
    addBox.addEventListener("submit", async (e) => {
      e.preventDefault();
      const nm = addBox.querySelector(".cat-app-name").value.trim() || "OpenAW App";
      const ur = addBox.querySelector(".cat-app-url").value.trim();
      if (!ur) return;
      const r = await api("/api/openaw/deployed-apps", { method: "POST", body: JSON.stringify({ name: nm, url: ur }) });
      if (r && r.ok) {
        showHearthToast(`Pinned ${nm} to desktop`);
        loadCatalogPane();
      } else {
        showHearthToast((r && r.error) || "Could not pin deployed app");
      }
    });
    dom.extCatalogPane.appendChild(addBox);

    const renderGroup = (title, items, kindTag) => {
      const hdr = document.createElement("div");
      hdr.className = "pop-section-label";
      hdr.textContent = `${title} (${items.length})`;
      dom.extCatalogPane.appendChild(hdr);
      if (items.length === 0) {
        const empty = document.createElement("div");
        empty.className = "ext-item-card";
        empty.innerHTML = `<div class="ext-item-desc">No ${escapeHtml(title.toLowerCase())} synced yet — deploy via OpenAW Build App or pin above.</div>`;
        dom.extCatalogPane.appendChild(empty);
        return;
      }
      items.forEach((it) => {
        const card = document.createElement("div");
        card.className = "ext-item-card";
        card.innerHTML = `
          <div class="ext-item-top">
            <span class="ext-item-name">${escapeHtml(it.name || it.id)}</span>
            <span class="ext-badge">${escapeHtml(kindTag)}</span>
          </div>
          <div class="ext-item-desc">${escapeHtml(it.description || "")}</div>
          <div class="ext-item-foot">
            <span class="ext-item-meta">${escapeHtml(it.source || it.category || kindTag)}</span>
            <button type="button" class="drawer-primary-btn cat-launch-btn">Launch</button>
          </div>
        `;
        card.querySelector(".cat-launch-btn").addEventListener("click", () => {
          if (it.url) {
            invokeNativeAction("app.open", { app: "openaw-deployed", url: it.url, slug: it.slug || it.id, name: it.name });
            showHearthToast(`Launching ${it.name || "OpenAW app"} on desktop…`);
          } else if (it.app_id) {
            invokeNativeAction("app.open", { app: it.app_id });
            showHearthToast(`Launching ${it.name || it.app_id}…`);
          }
        });
        dom.extCatalogPane.appendChild(card);
      });
    };

    renderGroup("Projects", projects, "Project");
    renderGroup("Completed Apps", apps, "App");
    renderGroup("Completed Solutions", solutions, "Solution");
  }

  function openExtensionsDrawer(tab = "") {
    if (dom.brainDrawer) dom.brainDrawer.hidden = true;
    if (dom.extDrawer) dom.extDrawer.hidden = false;
    bumpActivity();
    // Pinned Hardware-Adaptive Inference card is always above the fold -> refresh live posture immediately
    loadPosturePlan();
    setExtTab(tab || state.extTab || "packs");
  }

  function closeExtensionsDrawer() {
    if (dom.extDrawer) dom.extDrawer.hidden = true;
  }

  function extractExtensionItems(res, tab) {
    if (!res || typeof res !== "object") return [];
    if (Array.isArray(res.items)) return res.items;
    if (Array.isArray(res[tab])) return res[tab];
    const groups = res.categories || res.catalog || {};
    if (Array.isArray(groups[tab])) return groups[tab];
    return [];
  }

  async function loadExtensions(tab = state.extTab, query = state.extQuery) {
    if (!dom.extList) return;
    dom.extList.innerHTML = '<div class="ext-item-card"><div class="ext-item-desc">Loading extensions…</div></div>';
    const qs = new URLSearchParams({ kind: tab, q: query || "" });
    const res = await api(`/api/extensions?${qs.toString()}`);
    const items = extractExtensionItems(res, tab);
    dom.extList.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "ext-item-card";
      empty.innerHTML = `<div class="ext-item-name">No ${escapeHtml(tab)} matched</div><div class="ext-item-desc">Everything stays 100% local until you install packs, skills, or apps.</div>`;
      dom.extList.appendChild(empty);
      return;
    }
    const EXT_PAST_VERBS = {
      enable: "Enabled",
      disable: "Disabled",
      install: "Installed",
      update: "Updated",
      remove: "Removed",
      info: "Info",
    };
    items.forEach((item) => {
      const card = document.createElement("div");
      card.className = "ext-item-card";
      const id = String(item.id || item.slug || item.name || "");
      const name = String(item.name || item.title || id);
      const desc = String(item.description || item.summary || "AitherOS extension");
      const installed = Boolean(item.installed);
      const enabled = item.enabled !== undefined
        ? Boolean(item.enabled)
        : (installed && String(item.status || "").toLowerCase() !== "disabled");
      const itemKind = String(item.kind || tab);
      const badgeTxt = installed ? (enabled ? "Installed" : "Disabled") : (item.badge || item.category || "Catalog");
      const metaBits = [item.version ? `v${item.version}` : "", item.source || item.tier || ""].filter(Boolean).join(" · ");
      const hasActionsField = Array.isArray(item.actions);
      const actList = hasActionsField
        ? item.actions.map((a) => String(a || "").trim().toLowerCase()).filter(Boolean)
        : [];
      let actName = "";
      if (hasActionsField) {
        if (actList.length > 0) {
          if (installed) {
            if (enabled && actList.includes("disable")) actName = "disable";
            else if (!enabled && actList.includes("enable")) actName = "enable";
            else if (actList.includes("update")) actName = "update";
            else if (actList.includes("remove")) actName = "remove";
            else if (actList.includes("info")) actName = "info";
            else actName = actList[0];
          } else {
            if (actList.includes("install")) actName = "install";
            else if (actList.includes("info")) actName = "info";
            else actName = actList[0];
          }
        }
      } else {
        actName = installed
          ? (enabled ? "disable" : "enable")
          : (itemKind === "agent" || itemKind === "agents" ? "info" : "install");
      }
      const actLabel = actName ? (actName.charAt(0).toUpperCase() + actName.slice(1)) : "";
      const isLocalSkill = !actName && (itemKind === "skills" || itemKind === "skill" || String(item.source || "").includes("skills"));
      const actionHtml = actName
        ? `<button type="button" class="${installed ? "drawer-ghost-btn" : "drawer-primary-btn"} ext-act-btn">${escapeHtml(actLabel)}</button>`
        : `<span class="ext-item-meta">${isLocalSkill ? "Local skill" : "Local item"}</span>`;

      card.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name" title="${escapeHtml(name)}">${escapeHtml(name)}</span>
          <span class="ext-badge">${escapeHtml(badgeTxt)}</span>
        </div>
        <div class="ext-item-desc">${escapeHtml(desc)}</div>
        <div class="ext-item-foot">
          <span class="ext-item-meta">${escapeHtml(metaBits || itemKind)}</span>
          <div class="brain-hit-actions">
            ${(itemKind === "packs" || itemKind === "pack") && installed ? '<button type="button" class="drawer-ghost-btn ext-project-btn" title="Project Dynamic MCP-to-UI surface &amp; F1-F10 hotbar">✦ UI</button>' : ""}
            ${actionHtml}
          </div>
        </div>
      `;
      const projBtn = card.querySelector(".ext-project-btn");
      if (projBtn) {
        projBtn.addEventListener("click", async () => {
          projBtn.disabled = true;
          const pr = await api("/api/mcp-ui/project", {
            method: "POST",
            body: JSON.stringify({ pack: id, title: `${name} — MCP Surface`, project_hotbar: true }),
          });
          projBtn.disabled = false;
          if (pr && pr.ok && pr.spec) {
            const cnt = Array.isArray(pr.spec.tools) ? pr.spec.tools.length : 1;
            showHearthToast(`Projected ${name} (${cnt} MCP tools -> F1-F${Math.min(10, cnt)} hotbar)`);
          } else {
            showHearthToast((pr && pr.error) || `Could not project MCP UI for ${name}`);
          }
        });
      }
      const btn = card.querySelector(".ext-act-btn");
      if (btn && actName) {
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          btn.textContent = "Working…";
          const r = await api("/api/extensions/action", {
            method: "POST",
            body: JSON.stringify({ kind: itemKind, item_id: id, action: actName }),
          });
          if (r && r.ok) {
            if (actName === "info") {
              const tail = String(r.stdout_tail || r.detail || "").trim();
              showHearthToast(tail ? `${name}: ${tail.slice(0, 180)}` : `${name}: info ready`);
              btn.disabled = false;
              btn.textContent = actLabel;
            } else {
              const verb = EXT_PAST_VERBS[actName] || `${actLabel}d`;
              showHearthToast(`${verb} ${name}`);
              loadExtensions(state.extTab, state.extQuery);
            }
          } else {
            showHearthToast((r && r.error) || `Could not ${actName} ${name}`);
            btn.disabled = false;
            btn.textContent = actLabel;
          }
        });
      }
      dom.extList.appendChild(card);
    });
  }

  function selectMoLoRASpecialist(sid, notify = true) {
    const chosen = String(sid || "aithercore/auto").trim() || "aithercore/auto";
    state.selectedSpecialist = chosen;
    try {
      if (window.localStorage) window.localStorage.setItem("hearth.selectedSpecialist", chosen);
    } catch (_err) {}
    if (dom.postureSpecialistChips) {
      dom.postureSpecialistChips.querySelectorAll(".spec-chip").forEach((c) => {
        c.classList.toggle("active", c.dataset.specialist === chosen);
      });
    }
    if (notify) {
      showHearthToast(`MoLoRA specialist active: ${chosen}`);
    }
  }

  async function loadPosturePlan() {
    selectMoLoRASpecialist(state.selectedSpecialist, false);
    const res = await api("/api/posture");
    if (!res || !res.ok) return;
    const hw = res.hardware || {};
    const gpuName = hw.gpu_name || hw.gpu || res.gpu_name || "Local Hardware";
    const vramGb = hw.vram_total_mb ? (Number(hw.vram_total_mb) / 1024) : Number(hw.vram_gb ?? res.vram_gb ?? 0);
    const ramGb = Number(hw.ram_total_gb ?? hw.ram_gb ?? res.ram_gb ?? 0);
    const rec = res.recommended || res.recommended_posture || "auto";
    const active = res.current || res.active_posture || res.active || rec;

    if (dom.postureHwTitle) {
      dom.postureHwTitle.textContent = `${gpuName}${vramGb > 0 ? ` · ${vramGb.toFixed(1)} GB VRAM` : ""}`;
    }
    if (dom.postureActiveBadge) {
      dom.postureActiveBadge.textContent = String(active);
    }
    if (dom.postureHwMeta) {
      const reason = res.reason || res.summary || `Recommended posture: ${rec}`;
      dom.postureHwMeta.textContent = `${ramGb > 0 ? `${ramGb.toFixed(0)} GB RAM · ` : ""}${reason}`;
    }

    // Populate pinned Aither Model Family Ladder chips above the fold
    const familyList = Array.isArray(res.aither_family) && res.aither_family.length ? res.aither_family : null;
    if (dom.postureLadderChips) {
      if (familyList) {
        const keyTiers = [
          { label: "AitherCore-3B/8B/14B MoLoRA", match: (x) => String(x.family || "").toLowerCase() === "aithercore" },
          { label: "AitherBits-4B-v3 SkyDive", match: (x) => String(x.family || "").toLowerCase() === "aitherbits" || String(x.posture || "").includes("skydive") },
          { label: "AitherZeal-35B", match: (x) => String(x.family || "").toLowerCase() === "aitherzeal" },
          { label: "AitherApex-552B", match: (x) => String(x.family || "").toLowerCase() === "aitherapex" },
        ];
        dom.postureLadderChips.innerHTML = "";
        keyTiers.forEach((tier) => {
          const hits = familyList.filter(tier.match);
          const isSel = hits.some((h) => h.selected || h.posture === active);
          const isPres = hits.some((h) => h.gguf_present);
          const sp = document.createElement("span");
          sp.className = `ladder-chip${isSel ? " selected" : (isPres ? " present" : "")}`;
          sp.textContent = isSel ? `● ${tier.label}` : tier.label;
          sp.title = hits.map((h) => `${h.tier_label || h.posture}: ${h.gguf_present ? "On disk" : (h.fits ? "Fits HW" : "Mesh")}`).join("\n") || tier.label;
          dom.postureLadderChips.appendChild(sp);
        });
      }
    }

    // Populate live MoLoRA specialist chips (scout / ignis / aither / auto)
    if (dom.postureSpecialistChips) {
      const specs = Array.isArray(res.specialists) && res.specialists.length
        ? res.specialists
        : [
            { id: "aithercore/scout", label: "scout", role: "Fast triage & search", available: true },
            { id: "aithercore/ignis", label: "ignis", role: "Code & engineering", available: true },
            { id: "aithercore/aither", label: "aither", role: "Deep synthesis", available: true },
            { id: "aithercore/auto", label: "auto", role: "Adaptive MoLoRA router", available: true },
          ];
      dom.postureSpecialistChips.innerHTML = "";
      specs.forEach((sp) => {
        const sid = String(sp.id || sp.label || "aithercore/auto");
        const shortName = String(sp.label || sid.split("/").pop() || sid);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `spec-chip${state.selectedSpecialist === sid ? " active" : ""}`;
        btn.dataset.specialist = sid;
        btn.textContent = sp.verifier_lora_present ? `${shortName} ✓` : shortName;
        btn.title = `${sid} — ${sp.role || "MoLoRA specialist"}${sp.available === false ? " (offline)" : ""}`;
        dom.postureSpecialistChips.appendChild(btn);
      });
    }

    if (dom.postureModelsList) {
      dom.postureModelsList.innerHTML = "";
      const cands = familyList || (Array.isArray(res.candidates) ? res.candidates : (Array.isArray(res.models) ? res.models : []));
      if (!cands.length) {
        dom.postureModelsList.innerHTML = '<div class="ext-item-card"><div class="ext-item-name">Hardware Auto-Selector Ready</div><div class="ext-item-desc">Click Auto-Tune to configure Aither model weights and VRAM posture for this PC.</div></div>';
      } else {
        cands.slice(0, 12).forEach((m) => {
          const isObj = typeof m === "object" && m !== null;
          const mPosture = isObj ? String(m.posture || m.id || "") : String(m);
          const mName = isObj ? (m.tier_label || m.label || m.name || mPosture || "Model") : String(m);
          const needBits = isObj ? [
            m.family ? String(m.family) : "",
            m.needs_vram_mb ? `${(m.needs_vram_mb / 1024).toFixed(1)} GB VRAM` : "",
            m.needs_ram_gb ? `${m.needs_ram_gb} GB RAM` : "",
            m.gguf ? m.gguf : "",
          ].filter(Boolean).join(" · ") : "";
          const mNote = isObj && m.headroom_note ? ` — ${m.headroom_note}` : "";
          const mDesc = isObj ? ((needBits || m.detail || m.tier || "Local GGUF posture") + mNote) : "Local GGUF posture";
          const mBadge = isObj ? (m.selected ? "Recommended" : (m.gguf_present ? "On disk" : (m.fits ? "Fits HW" : "Mesh / Burst"))) : "On disk";
          const row = document.createElement("div");
          row.className = "ext-item-card";
          row.innerHTML = `
            <div class="ext-item-top">
              <span class="ext-item-name">${escapeHtml(mName)}</span>
              <span class="ext-badge">${escapeHtml(mBadge)}</span>
            </div>
            <div class="ext-item-desc">${escapeHtml(mDesc)}</div>
            ${mPosture ? `<div class="ext-item-foot"><span class="ext-item-meta">${escapeHtml(mPosture)}${m.license ? " · " + escapeHtml(m.license) : ""}</span><button type="button" class="drawer-ghost-btn posture-apply-btn">Activate</button></div>` : ""}
          `;
          const actBtn = row.querySelector(".posture-apply-btn");
          if (actBtn && mPosture) {
            actBtn.addEventListener("click", async () => {
              actBtn.disabled = true;
              const r = await api("/api/posture", { method: "POST", body: JSON.stringify({ posture: mPosture, dry_run: false }) });
              actBtn.disabled = false;
              showHearthToast(r && r.ok ? `Activated posture -> ${mPosture}` : ((r && r.error) || `Could not activate ${mPosture}`));
              if (r && r.ok) loadPosturePlan();
            });
          }
          dom.postureModelsList.appendChild(row);
        });
      }
    }
  }

  async function autoTunePosture(dryRun = false) {
    if (dom.btnPostureAutoTune) dom.btnPostureAutoTune.disabled = true;
    try {
      const res = await api("/api/posture", {
        method: "POST",
        body: JSON.stringify({ posture: "auto", dry_run: dryRun }),
      });
      if (res && res.ok) {
        const chosen = res.posture || res.recommended_posture || "auto";
        showHearthToast(dryRun ? `Recommended posture: ${chosen}` : `Auto-tuned inference posture -> ${chosen}`);
        loadPosturePlan();
      } else {
        showHearthToast((res && res.error) || "Hardware posture check failed");
      }
    } finally {
      if (dom.btnPostureAutoTune) dom.btnPostureAutoTune.disabled = false;
    }
  }

  async function toggleProtonSetting(key, nextValue) {
    const res = await api("/api/proton/settings", {
      method: "POST",
      body: JSON.stringify({ key, value: nextValue }),
    });
    if (res && res.ok) {
      showHearthToast(`Proton ${key} -> ${String(nextValue)}`);
      loadProtonSuitePane();
    } else {
      showHearthToast((res && res.error) || `Could not update ${key}`);
    }
  }

  async function loadProtonSuitePane() {
    if (!dom.extProtonPane) return;
    dom.extProtonPane.innerHTML = '<div class="ext-item-card"><div class="ext-item-desc">Checking sovereign Proton Suite posture…</div></div>';
    const [st, vaultsRes, driveRes, mailRes] = await Promise.all([
      api("/api/proton/status"),
      api("/api/proton/pass/vaults"),
      api("/api/proton/drive/list"),
      api("/api/proton/mail/inbox?limit=5"),
    ]);
    if (!st) {
      dom.extProtonPane.innerHTML = '<div class="ext-item-card"><div class="ext-item-name">Proton Suite Offline</div><div class="ext-item-desc">Unable to reach local Proton status endpoint.</div></div>';
      return;
    }

    const settings = st.settings || {};
    const sod = st.vault_separation || {};
    const passCli = st.pass_cli || {};
    const drive = st.proton_drive || {};
    const mail = st.mail || {};
    const vpn = st.vpn || {};
    const cal = st.calendar || {};
    const lumo = st.lumo || {};
    const doc = st.doctor || {};

    const lumoOn = Boolean(lumo.enabled ?? settings.lumo_enabled);
    const lumoModel = String(lumo.default_model || settings.lumo_default_model || "lumo-max");
    const rkeOn = Boolean(settings.rke004_enabled);
    const skOn = Boolean(settings.sk004_enabled);
    const sodOk = Boolean(sod.ok !== false);
    const vaults = Array.isArray(vaultsRes && vaultsRes.vaults) ? vaultsRes.vaults : [];
    const entries = Array.isArray(driveRes && driveRes.entries) ? driveRes.entries : [];
    const msgs = Array.isArray(mailRes && mailRes.messages) ? mailRes.messages : [];

    dom.extProtonPane.innerHTML = "";

    // 1. Sovereign Overview, Doctor & Launchers
    const cnt = (v) => (Array.isArray(v) ? v.length : (Number(v) || 0));
    const ov = document.createElement("div");
    ov.className = "ext-item-card";
    ov.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">🛡 Proton Suite · Sovereign Privacy</span>
        <span class="ext-badge">${sodOk ? "SoD Verified" : "SoD Check"}</span>
      </div>
      <div class="ext-item-desc">${escapeHtml(sod.detail || "AitherSecrets-Mirror != Aither-Breakglass")} · Doctor: ${escapeHtml(doc.status || "ready")} (${cnt(doc.warnings)}w / ${cnt(doc.errors)}e)</div>
      <div class="ext-item-foot">
        <div class="brain-hit-actions">
          <button type="button" class="drawer-primary-btn proton-open-mail">✉ Proton Mail</button>
          <button type="button" class="drawer-ghost-btn proton-open-aithermail">◈ AitherMail</button>
          <button type="button" class="drawer-ghost-btn proton-run-doctor">↻ Doctor</button>
        </div>
      </div>
    `;
    ov.querySelector(".proton-open-mail").addEventListener("click", () => invokeNativeAction("app.open", { app: "proton-mail" }));
    ov.querySelector(".proton-open-aithermail").addEventListener("click", () => invokeNativeAction("app.open", { app: "mail" }));
    ov.querySelector(".proton-run-doctor").addEventListener("click", async (ev) => {
      const b = ev.currentTarget;
      b.disabled = true;
      b.textContent = "Checking…";
      const dr = await api("/api/proton/doctor", { method: "POST", body: JSON.stringify({}) });
      b.disabled = false;
      b.textContent = "↻ Doctor";
      showHearthToast(dr && dr.ok ? `Proton Doctor: ${dr.status || "ok"} (${cnt(dr.warnings)}w, ${cnt(dr.errors)}e)` : "Proton Doctor failed");
      loadProtonSuitePane();
    });
    dom.extProtonPane.appendChild(ov);

    // 2. Mail & Bridge
    const mc = document.createElement("div");
    mc.className = "ext-item-card";
    const mailBadge = mailRes && mailRes.online ? `${msgs.length} msgs` : (mail.bridge_imap_up ? "Bridge Up" : "Offline");
    mc.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">✉ Mail &amp; Proton Bridge</span>
        <span class="ext-badge">${escapeHtml(mailBadge)}</span>
      </div>
      <div class="ext-item-desc">AitherMail :8205 ${mail.aithermail_up ? "Online" : "Offline"} · IMAP :1143 ${mail.bridge_imap_up ? "Up" : "Offline"} · SMTP :1025 ${mail.bridge_smtp_up ? "Up" : "Offline"}</div>
    `;
    dom.extProtonPane.appendChild(mc);

    // 3. Pass & Separation-of-Duties (metadata-only, Aither-Breakglass excluded)
    const pc = document.createElement("div");
    pc.className = "ext-item-card";
    const vaultPills = vaults.length
      ? vaults.slice(0, 6).map((v) => `<span class="ladder-chip present">${escapeHtml(v.name || v.id || "Vault")}</span>`).join("")
      : `<span class="ext-item-meta">${passCli.authenticated ? "No mirror vaults" : "Sign in via pass-cli to list mirror vaults"} · Aither-Breakglass hard-excluded</span>`;
    pc.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">🔑 Proton Pass · SoD</span>
        <span class="ext-badge">${escapeHtml(passCli.version ? `v${passCli.version}` : (passCli.installed ? "Installed" : "Missing"))}</span>
      </div>
      <div class="ext-item-desc">Mirror: ${escapeHtml(settings.mirror_vault || "AitherSecrets-Mirror")} · Breakglass excluded · Zero secrets exposed</div>
      <div class="proton-vault-pills">${vaultPills}</div>
    `;
    dom.extProtonPane.appendChild(pc);

    // 4. Drive & RKE004 / SK004 Encrypted Escrow
    const dc = document.createElement("div");
    dc.className = "ext-item-card";
    dc.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">☁ Proton Drive · Escrow</span>
        <span class="ext-badge">${escapeHtml(drive.version ? `v${drive.version}` : (drive.installed ? "Installed" : "Missing"))}</span>
      </div>
      <div class="ext-item-desc">Escrow dir: ${escapeHtml(settings.escrow_dir || "/my-files/AitherEscrow")} · ${entries.length ? `${entries.length} entries` : (driveRes && driveRes.auth_required ? "Auth required" : "Ready")}</div>
      <div class="proton-toggle-row">
        <span class="proton-toggle-label">RKE004 Recovery Escrow</span>
        <button type="button" class="proton-toggle-btn${rkeOn ? " on" : ""}" data-pkey="rke004_enabled">${rkeOn ? "ON" : "OFF"}</button>
      </div>
      <div class="proton-toggle-row">
        <span class="proton-toggle-label">SK004 Secret-Key Escrow</span>
        <button type="button" class="proton-toggle-btn${skOn ? " on" : ""}" data-pkey="sk004_enabled">${skOn ? "ON" : "OFF"}</button>
      </div>
    `;
    dc.querySelector('[data-pkey="rke004_enabled"]').addEventListener("click", () => toggleProtonSetting("rke004_enabled", !rkeOn));
    dc.querySelector('[data-pkey="sk004_enabled"]').addEventListener("click", () => toggleProtonSetting("sk004_enabled", !skOn));
    dom.extProtonPane.appendChild(dc);

    // 5. Calendar, VPN & Lumo AI
    const lc = document.createElement("div");
    lc.className = "ext-item-card";
    lc.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">✦ Calendar · VPN · Lumo AI</span>
        <span class="ext-badge">${vpn.connected ? `VPN ${escapeHtml(vpn.interface || "Up")}` : "VPN Off"}</span>
      </div>
      <div class="ext-item-desc">Calendar: ${cal.bridge_available ? "Bridge Ready" : "Web Ready"} · VPN CLI: ${vpn.cli_installed ? "Installed" : "Not installed"} · Model: ${escapeHtml(lumoModel)}</div>
      <div class="proton-toggle-row">
        <span class="proton-toggle-label">Proton Lumo AI</span>
        <div class="brain-hit-actions">
          <button type="button" class="proton-toggle-btn proton-lumo-model" title="Cycle Lumo default model">${escapeHtml(lumoModel)}</button>
          <button type="button" class="proton-toggle-btn${lumoOn ? " on" : ""}" data-pkey="lumo_enabled">${lumoOn ? "ON" : "OFF"}</button>
        </div>
      </div>
    `;
    lc.querySelector('[data-pkey="lumo_enabled"]').addEventListener("click", () => toggleProtonSetting("lumo_enabled", !lumoOn));
    lc.querySelector(".proton-lumo-model").addEventListener("click", () => {
      const nextModel = lumoModel === "lumo-max" ? "lumo-fast" : "lumo-max";
      toggleProtonSetting("lumo_default_model", nextModel);
    });
    dom.extProtonPane.appendChild(lc);
  }

  function formatTokensCompact(n) {
    const v = Number(n || 0);
    if (!Number.isFinite(v) || v <= 0) return "0";
    if (v >= 1000000) return `${(v / 1000000).toFixed(2)}M`;
    if (v >= 1000) return `${(v / 1000).toFixed(1)}k`;
    return String(Math.round(v));
  }

  function updateQuotaSummaryViews(quotaDoc) {
    if (!quotaDoc || typeof quotaDoc !== "object") return;
    state.quotaData = quotaDoc;
    const loc = quotaDoc.local && typeof quotaDoc.local === "object" ? quotaDoc.local : {};
    const cld = quotaDoc.cloud && typeof quotaDoc.cloud === "object" ? quotaDoc.cloud : {};
    const locTok = formatTokensCompact(loc.tokens_total || 0);
    const locReqs = Number(loc.requests_24h || 0);
    const cloudLive = Boolean(cld.available && cld.spend_usd !== null && cld.spend_usd !== undefined && Number.isFinite(Number(cld.spend_usd)));
    const cloudLabel = cloudLive
      ? `$${Number(cld.spend_usd).toFixed(2)}`
      : (cld.status === "disabled_local_only" ? "Off (Local Only)" : "Offline");

    if (dom.popQuotaSummary) {
      dom.popQuotaSummary.textContent = `Local: $0.00 (${locTok} tok · ${locReqs} req) · Cloud: ${cloudLabel}`;
    }
    if (dom.meshQuotaPill) {
      dom.meshQuotaPill.textContent = cloudLive
        ? `$0 on this PC (${locTok} tok) · Cloud $${Number(cld.spend_usd).toFixed(2)}`
        : `$0 on this PC (${locTok} tok) · Cloud ${cloudLabel}`;
    }
    restorePrivacyCaption();
  }

  function buildQuotaTelemetryCard(quotaDoc) {
    const q = quotaDoc && typeof quotaDoc === "object" ? quotaDoc : {};
    const loc = q.local && typeof q.local === "object" ? q.local : {};
    const cld = q.cloud && typeof q.cloud === "object" ? q.cloud : {};
    const tq = q.tenant_quota && typeof q.tenant_quota === "object" ? q.tenant_quota : {};

    const locTokens = formatTokensCompact(loc.tokens_total || 0);
    const locReqs = Number(loc.requests_24h || 0);
    const tpsStr = Number.isFinite(Number(loc.tokens_per_sec)) && Number(loc.tokens_per_sec) > 0
      ? `${Number(loc.tokens_per_sec).toFixed(1)} tok/s`
      : "—";
    const locModel = String(loc.active_model || "").trim() || "Local model";
    const locShare = Number.isFinite(Number(loc.local_share_pct)) ? ` · ${Number(loc.local_share_pct).toFixed(0)}% local` : "";

    const cloudLive = Boolean(cld.available && cld.spend_usd !== null && cld.spend_usd !== undefined && Number.isFinite(Number(cld.spend_usd)));
    const cloudBadgeText = cloudLive
      ? `$${Number(cld.spend_usd).toFixed(2)} / ${Number(cld.window_hours || 24)}h`
      : (cld.status === "disabled_local_only" ? "Not active" : "Reporting offline");
    const cloudValText = cloudLive ? `$${Number(cld.spend_usd).toFixed(2)}` : (cld.status === "disabled_local_only" ? "Local Only" : "Offline");

    const limitUsd = Number.isFinite(Number(cld.limit_usd)) && Number(cld.limit_usd) > 0 ? Number(cld.limit_usd) : 0;
    const pct = limitUsd > 0 && cloudLive ? Math.min(100, Math.max(0, (Number(cld.spend_usd) / limitUsd) * 100)) : 0;
    const providers = Array.isArray(cld.providers) ? cld.providers : [];
    const provSummary = providers.length
      ? providers.slice(0, 3).map((p) => `${p.provider}: $${Number(p.usd || 0).toFixed(2)}`).join(" · ")
      : (cloudLive
        ? `${Number(cld.requests_24h || 0)} reqs · ${formatTokensCompact(cld.tokens_total || 0)} tok`
        : (cld.status === "disabled_local_only"
          ? "Cloud egress disabled (local_only posture)"
          : "Spend reporter unreachable (cloud USD not reported)"));

    const resEntries = tq.available && tq.resources && typeof tq.resources === "object"
      ? Object.entries(tq.resources).slice(0, 2).map(([k, rv]) => `${k}: ${rv.used ?? 0}/${rv.limit ?? "∞"}`).join(" · ")
      : "";

    const card = document.createElement("div");
    card.id = "quota-telemetry-card";
    card.className = "ext-item-card quota-card";
    card.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">◎ Usage &amp; Quotas</span>
        <span class="ext-badge">${escapeHtml(q.routing_mode || "local_first")}</span>
      </div>
      <div class="quota-split-grid">
        <div id="quota-local-col" class="quota-col local">
          <div class="quota-col-head">
            <span>Sovereign Local</span>
            <span class="ext-badge quota-free">$0.00</span>
          </div>
          <div class="quota-val">$0.00</div>
          <div id="quota-local-tokens" class="quota-sub">${escapeHtml(locTokens)} tok · ${locReqs} req/24h${escapeHtml(locShare)}</div>
          <div id="quota-local-rate" class="quota-sub">${escapeHtml(tpsStr)} · ${escapeHtml(locModel)}</div>
        </div>
        <div id="quota-cloud-col" class="quota-col cloud">
          <div class="quota-col-head">
            <span>Cloud / BYOK</span>
            <span id="quota-cloud-badge" class="ext-badge${cloudLive ? "" : " quota-off"}">${escapeHtml(cloudBadgeText)}</span>
          </div>
          <div class="quota-val">${escapeHtml(cloudValText)}</div>
          ${limitUsd > 0 && cloudLive ? `<div class="quota-meter"><div class="quota-meter-fill" style="width:${pct.toFixed(1)}%"></div></div>` : ""}
          <div id="quota-cloud-detail" class="quota-sub">${escapeHtml(provSummary)}${resEntries ? ` · ${escapeHtml(resEntries)}` : ""}</div>
        </div>
      </div>
    `;
    return card;
  }

  function updatePopoverBackendBadge(data) {
    if (!dom.popBackendBadge || !data) return;
    const dock = String(data.dock_badge || "").trim();
    const rm = String(data.routing_mode || "local_first");
    const fallbackLbl = rm === "local_only" ? "⚡ Local $0" : (rm === "cloud_primary" ? "☁ Cloud" : (rm === "hybrid_fusion" ? "⇄ Hybrid" : "⚡ Local"));
    dom.popBackendBadge.textContent = dock || fallbackLbl;
    dom.popBackendBadge.title = `${data.active_backend_label || data.active_backend_id || "local"} · ${data.billing_badge || ""}`;
  }

  async function refreshBackendBadgeQuiet() {
    try {
      const [data, qRes] = await Promise.all([
        api("/api/backends"),
        api("/api/quota").catch(() => null),
      ]);
      if (data && data.ok) updatePopoverBackendBadge(data);
      if (qRes && qRes.ok) updateQuotaSummaryViews(qRes);
    } catch (_) {
      /* fail-soft */
    }
  }

  function updateEdgeBadge(edgeData) {
    if (!edgeData) return;
    state.edgeStatus = edgeData;
    if (!dom.popEdgeBadge) return;
    const st = String(edgeData.status || "unreachable").toLowerCase();
    const live = Number(edgeData.live_count || 0);
    const tot = Number(edgeData.total_count || 0);
    if (st === "live") {
      dom.popEdgeBadge.textContent = `Live (${live}/${tot})`;
      dom.popEdgeBadge.classList.add("ready");
    } else if (st === "degraded") {
      dom.popEdgeBadge.textContent = `Degraded (${live}/${tot})`;
      dom.popEdgeBadge.classList.remove("ready");
    } else if (st === "blocked_local_only") {
      dom.popEdgeBadge.textContent = "Local Only";
      dom.popEdgeBadge.classList.remove("ready");
    } else {
      dom.popEdgeBadge.textContent = "Offline";
      dom.popEdgeBadge.classList.remove("ready");
    }
  }

  async function refreshEdgeBadgeQuiet() {
    try {
      const data = await api("/api/edge/status?probe=0");
      if (data && data.ok) updateEdgeBadge(data);
    } catch (_) {
      /* fail-soft */
    }
  }

  function renderEdgePane(edgeData, triageRes = null) {
    if (!dom.extEdgePane) return;
    if (!edgeData || !edgeData.ok) {
      dom.extEdgePane.innerHTML = '<div class="ext-item-card"><div class="ext-item-name">Edge Workers Unavailable</div><div class="ext-item-desc">Could not query local edge worker status.</div></div>';
      return;
    }
    updateEdgeBadge(edgeData);
    const st = String(edgeData.status || "unreachable").toLowerCase();
    const dotCls = st === "live" ? "live" : (st === "degraded" ? "degraded" : "unreachable");
    const workers = Array.isArray(edgeData.workers) ? edgeData.workers : [];

    dom.extEdgePane.innerHTML = "";

    const sumCard = document.createElement("div");
    sumCard.id = "edge-summary-card";
    sumCard.className = "ext-item-card";
    sumCard.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name"><span class="edge-dot ${escapeHtml(dotCls)}"></span>Cloudflare Edge &amp; Swarm Workers</span>
        <span class="ext-badge">${escapeHtml(st)}</span>
      </div>
      <div class="ext-item-desc">${escapeHtml(edgeData.summary || "Probing edge workers...")}${edgeData.local_only_enforced ? " · Local-only posture active" : ""}</div>
      <div class="ext-item-foot">
        <div class="brain-hit-actions">
          <button type="button" id="btn-edge-probe" class="drawer-primary-btn">↻ Probe</button>
          <button type="button" id="btn-edge-triage" class="drawer-ghost-btn">✦ Run Triage</button>
          <button type="button" id="btn-edge-open-hpc" class="drawer-ghost-btn">⚡ Open Cluster View (/hpc)</button>
        </div>
      </div>
    `;
    sumCard.querySelector("#btn-edge-probe").addEventListener("click", () => loadEdgePane(true));
    sumCard.querySelector("#btn-edge-triage").addEventListener("click", () => runEdgeTriage("awzeal-swarm10k"));
    sumCard.querySelector("#btn-edge-open-hpc").addEventListener("click", () => {
      window.location.href = "./hpc";
    });
    dom.extEdgePane.appendChild(sumCard);

    const triageBox = document.createElement("div");
    triageBox.id = "edge-triage-result";
    triageBox.className = "ext-item-card";
    triageBox.setAttribute("aria-live", "polite");
    const activeTriage = triageRes || state.lastEdgeTriage;
    if (activeTriage) {
      const trOk = Boolean(activeTriage.ok);
      const trText = trOk
        ? JSON.stringify(activeTriage.result || activeTriage, null, 2).slice(0, 720)
        : `${activeTriage.status || "error"}: ${activeTriage.error || "Edge triage failed"}`;
      triageBox.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name">✦ Edge Triage (${escapeHtml(activeTriage.worker || "swarm10k")})</span>
          <span class="ext-badge">${escapeHtml(trOk ? `HTTP ${activeTriage.http_status || 200} · ${Math.round(Number(activeTriage.latency_ms || 0))}ms` : (activeTriage.status || "failed"))}</span>
        </div>
        <div class="edge-triage-box">${escapeHtml(trText)}</div>
      `;
    } else {
      triageBox.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name">✦ Edge Triage</span>
          <span class="ext-badge">Ready</span>
        </div>
        <div class="ext-item-desc">Run live WASM Swarm10K/100K triage or probe cluster workers without leaving Hearth.</div>
      `;
    }
    dom.extEdgePane.appendChild(triageBox);

    const listEl = document.createElement("div");
    listEl.id = "edge-workers-list";
    listEl.className = "posture-models-list";
    workers.forEach((w) => {
      const wst = String(w.status || "unreachable").toLowerCase();
      const wDot = wst === "live" ? "live" : (wst === "degraded" ? "degraded" : "unreachable");
      const latTxt = Number.isFinite(Number(w.latency_ms)) && Number(w.latency_ms) > 0
        ? `${Math.round(Number(w.latency_ms))}ms`
        : "";
      const badgeTxt = wst === "live"
        ? `Live${latTxt ? ` · ${latTxt}` : ""}`
        : (wst === "blocked_local_only" ? "Local Only" : (wst === "offline_mode" ? "Offline Mode" : (wst === "degraded" ? "Degraded" : "Unreachable")));
      const metaBits = [w.detail || "", w.colo ? `colo:${w.colo}` : "", w.error ? `err:${w.error}` : ""].filter(Boolean).join(" · ");

      const wCard = document.createElement("div");
      wCard.className = "ext-item-card edge-worker-card";
      wCard.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name"><span class="edge-dot ${escapeHtml(wDot)}"></span>${escapeHtml(w.label || w.id)}</span>
          <span class="ext-badge">${escapeHtml(badgeTxt)}</span>
        </div>
        <div class="ext-item-desc">${escapeHtml(w.url || "")}${metaBits ? ` · ${escapeHtml(metaBits)}` : ""}</div>
        <div class="ext-item-foot">
          <span class="ext-item-meta">${escapeHtml(w.id)}</span>
          <button type="button" class="drawer-ghost-btn edge-worker-triage-btn">${w.id === "fairies-space" ? "Health Check" : "Run Triage"}</button>
        </div>
      `;
      wCard.querySelector(".edge-worker-triage-btn").addEventListener("click", () => runEdgeTriage(w.id));
      listEl.appendChild(wCard);
    });
    dom.extEdgePane.appendChild(listEl);
  }

  async function loadEdgePane(probe = true) {
    if (!dom.extEdgePane) return;
    dom.extEdgePane.innerHTML = `<div class="ext-item-card"><div class="ext-item-desc">${probe ? "Probing Cloudflare edge workers…" : "Loading edge worker posture…"}</div></div>`;
    const data = await api(probe ? "/api/edge/status?probe=1" : "/api/edge/status?probe=0");
    renderEdgePane(data);
  }

  async function runEdgeTriage(workerId = "awzeal-swarm10k") {
    const mode = workerId === "fairies-space" ? "health" : "triage";
    showHearthToast(`Running edge triage (${workerId})…`);
    const res = await api("/api/edge/triage", {
      method: "POST",
      body: JSON.stringify({ worker: workerId, mode, query: "hearth showcase triage" }),
    });
    state.lastEdgeTriage = res;
    if (res && res.ok) {
      showHearthToast(`Edge triage live: ${workerId}`);
    } else {
      showHearthToast((res && (res.error || res.status)) || `Edge triage unavailable (${workerId})`);
    }
    const statusData = state.edgeStatus || await api("/api/edge/status?probe=1");
    renderEdgePane(statusData, res);
  }

  async function loadBackendsPane(probeAll = false) {
    if (!dom.extBackendsPane) return;
    dom.extBackendsPane.innerHTML = `<div class="ext-item-card"><div class="ext-item-desc">${probeAll ? "Probing local & cloud model runtimes…" : "Loading model backends & quota…"}</div></div>`;
    const [data, quotaRes] = await Promise.all([
      api(probeAll ? "/api/backends?probe=1" : "/api/backends"),
      api(`/api/quota${probeAll ? "?force=1" : ""}`).catch(() => null),
    ]);
    if (quotaRes && quotaRes.ok) {
      updateQuotaSummaryViews(quotaRes);
    }
    if (!data || !data.ok) {
      dom.extBackendsPane.innerHTML = '<div class="ext-item-card"><div class="ext-item-name">Backends Unavailable</div><div class="ext-item-desc">Could not load local/cloud backend roster.</div></div>';
      if (quotaRes && quotaRes.ok) dom.extBackendsPane.prepend(buildQuotaTelemetryCard(quotaRes));
      return;
    }
    updatePopoverBackendBadge(data);
    const backends = Array.isArray(data.backends) ? data.backends : [];
    const activeId = String(data.active_backend_id || "");
    const fallbackId = String(data.fallback_backend_id || "");
    const routingMode = String(data.routing_mode || "local_first");
    const billingBadge = String(data.billing_badge || "$0 Sovereign Local");
    const modes = Array.isArray(data.routing_modes) && data.routing_modes.length
      ? data.routing_modes
      : [
          { id: "local_only", label: "Local Only ($0)" },
          { id: "local_first", label: "Local First" },
          { id: "hybrid_fusion", label: "Hybrid Fusion" },
          { id: "cloud_primary", label: "Cloud Primary" },
        ];

    dom.extBackendsPane.innerHTML = "";
    dom.extBackendsPane.appendChild(buildQuotaTelemetryCard(quotaRes || state.quotaData || (state.telemetry && state.telemetry.quota)));

    // 1. Routing Mode + Fallback Control Card
    const ctrl = document.createElement("div");
    ctrl.className = "ext-item-card";
    const modeBtns = modes.map((m) => (
      `<button type="button" class="bk-mode-btn${m.id === routingMode ? " active" : ""}" data-bk-mode="${escapeHtml(m.id)}">${escapeHtml(m.label || m.id)}</button>`
    )).join("");
    const fbOpts = ['<option value="">None (No Fallback)</option>']
      .concat(backends.map((b) => `<option value="${escapeHtml(b.id)}"${b.id === fallbackId ? " selected" : ""}>${escapeHtml(b.label || b.id)} (${escapeHtml(b.cost_label || b.kind || "")})</option>`))
      .join("");
    ctrl.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">⚡ ${escapeHtml(data.active_backend_label || activeId || "Local Runtime")}</span>
        <span class="ext-badge">${escapeHtml(billingBadge)}</span>
      </div>
      <div class="ext-item-desc">Active model: ${escapeHtml(data.active_model || "auto")}${data.local_only_enforced ? " · AITHER_OFFLINE=1 enforced" : ""}</div>
      <div class="backends-mode-grid" role="group" aria-label="Routing mode">${modeBtns}</div>
      <div class="bk-inline-row">
        <span class="a2a-kicker">Fallback:</span>
        <select class="bk-select bk-fallback-sel" aria-label="Fallback backend">${fbOpts}</select>
        <button type="button" class="drawer-ghost-btn bk-probe-all-btn" title="Probe all backends">↻ Probe</button>
      </div>
    `;
    ctrl.querySelectorAll("[data-bk-mode]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const nm = btn.dataset.bkMode;
        const r = await api("/api/backends/switch", { method: "POST", body: JSON.stringify({ routing_mode: nm }) });
        if (r && r.ok) {
          showHearthToast(`Routing mode -> ${nm}`);
          loadBackendsPane(false);
        } else {
          showHearthToast((r && r.error) || "Could not switch routing mode");
        }
      });
    });
    ctrl.querySelector(".bk-fallback-sel").addEventListener("change", async (ev) => {
      const fb = ev.currentTarget.value;
      const r = await api("/api/backends/switch", { method: "POST", body: JSON.stringify({ fallback_backend_id: fb }) });
      if (r && r.ok) {
        showHearthToast(`Fallback backend -> ${fb || "none"}`);
        loadBackendsPane(false);
      } else {
        showHearthToast((r && r.error) || "Could not update fallback");
      }
    });
    ctrl.querySelector(".bk-probe-all-btn").addEventListener("click", () => loadBackendsPane(true));
    dom.extBackendsPane.appendChild(ctrl);

    const renderGroup = (titleText, list) => {
      if (!list.length) return;
      const hdr = document.createElement("div");
      hdr.className = "bk-group-title";
      hdr.textContent = titleText;
      dom.extBackendsPane.appendChild(hdr);

      list.forEach((b) => {
        const isAct = Boolean(b.active || b.id === activeId);
        const isOnline = Boolean(b.reachable || b.status === "online");
        const models = Array.from(new Set([b.model, ...(b.models || []), ...(b.discovered_models || [])].filter(Boolean)));
        const latStr = Number.isFinite(Number(b.latency_ms)) && Number(b.latency_ms) > 0 ? `${Math.round(Number(b.latency_ms))}ms` : "";
        const keyBadge = b.requires_key ? (b.key_configured ? "🔑 Keyring OK" : "🔑 Key Needed") : (b.cost_label || "$0 Local");

        const card = document.createElement("div");
        card.className = `ext-item-card${isAct ? " bk-card-active" : ""}`;
        const modelOpts = models.map((m) => `<option value="${escapeHtml(m)}"${m === b.model ? " selected" : ""}>${escapeHtml(m)}</option>`).join("");
        card.innerHTML = `
          <div class="ext-item-top">
            <span class="ext-item-name"><span class="bk-status-dot${isOnline ? " online" : ""}"></span>${escapeHtml(b.label || b.id)}</span>
            <span class="ext-badge">${escapeHtml(isAct ? "Active" : (latStr || keyBadge))}</span>
          </div>
          <div class="ext-item-desc">${escapeHtml(b.base_url || "")}${latStr ? ` · ${latStr}` : ""}${b.requires_key ? ` · ${keyBadge}` : ""}</div>
          ${models.length ? `<select class="bk-select bk-model-sel" aria-label="Model for ${escapeHtml(b.label || b.id)}">${modelOpts}</select>` : ""}
          <div class="ext-item-foot">
            <div class="brain-hit-actions">
              <button type="button" class="${isAct ? "drawer-ghost-btn" : "drawer-primary-btn"} bk-activate-btn">${isAct ? "Active" : "Activate"}</button>
              <button type="button" class="drawer-ghost-btn bk-probe-btn">Probe</button>
              ${b.requires_key || !b.builtin ? '<button type="button" class="drawer-ghost-btn bk-key-toggle">🔑 Key</button>' : ""}
              ${!b.builtin ? '<button type="button" class="drawer-ghost-btn bk-del-btn" title="Delete custom endpoint">×</button>' : ""}
            </div>
          </div>
          <div class="bk-key-form" hidden>
            <div class="ext-item-meta">Write-only API key -> stored strictly in adk keyring (${escapeHtml(b.secret_key_name || "API_KEY")}), never saved to JSON or localStorage.</div>
            <div class="bk-inline-row">
              <input type="password" class="bk-input bk-key-input" placeholder="Paste API key (write-only)…" autocomplete="off" />
              <button type="button" class="drawer-primary-btn bk-key-save">Save</button>
            </div>
          </div>
        `;
        const modelSel = card.querySelector(".bk-model-sel");
        card.querySelector(".bk-activate-btn").addEventListener("click", async () => {
          const chosenModel = modelSel ? modelSel.value : (b.model || "");
          const r = await api("/api/backends/switch", {
            method: "POST",
            body: JSON.stringify({ backend_id: b.id, model: chosenModel || undefined }),
          });
          if (r && r.ok) {
            showHearthToast(`Switched backend -> ${b.label || b.id}`);
            loadBackendsPane(false);
          } else {
            showHearthToast((r && r.error) || `Could not activate ${b.id}`);
          }
        });
        card.querySelector(".bk-probe-btn").addEventListener("click", async (ev) => {
          const pb = ev.currentTarget;
          pb.disabled = true;
          pb.textContent = "…";
          const r = await api("/api/backends/probe", { method: "POST", body: JSON.stringify({ backend_id: b.id }) });
          pb.disabled = false;
          pb.textContent = "Probe";
          if (r && r.reachable) {
            const cnt = Array.isArray(r.discovered_models) ? r.discovered_models.length : 0;
            showHearthToast(`${b.label || b.id}: online (${Math.round(Number(r.latency_ms || 0))}ms, ${cnt} models)`);
            loadBackendsPane(false);
          } else {
            showHearthToast(`${b.label || b.id}: ${(r && r.error) || "unreachable"}`);
          }
        });
        const keyBtn = card.querySelector(".bk-key-toggle");
        const keyForm = card.querySelector(".bk-key-form");
        if (keyBtn && keyForm) {
          keyBtn.addEventListener("click", () => {
            keyForm.hidden = !keyForm.hidden;
          });
          card.querySelector(".bk-key-save").addEventListener("click", async () => {
            const inp = card.querySelector(".bk-key-input");
            const secretVal = inp ? inp.value.trim() : "";
            if (!secretVal) {
              showHearthToast("Enter an API key first");
              return;
            }
            const r = await api("/api/backends/configure", {
              method: "POST",
              body: JSON.stringify({ backend_id: b.id, api_key: secretVal }),
            });
            if (inp) inp.value = "";
            keyForm.hidden = true;
            if (r && r.ok) {
              showHearthToast(`Saved keyring secret for ${b.label || b.id}`);
              loadBackendsPane(false);
            } else {
              showHearthToast((r && r.error) || "Could not save API key");
            }
          });
        }
        const delBtn = card.querySelector(".bk-del-btn");
        if (delBtn) {
          delBtn.addEventListener("click", async () => {
            const r = await api("/api/backends/delete", { method: "POST", body: JSON.stringify({ backend_id: b.id }) });
            if (r && r.ok) {
              showHearthToast(`Removed custom backend ${b.id}`);
              loadBackendsPane(false);
            } else {
              showHearthToast((r && r.error) || "Could not delete backend");
            }
          });
        }
        dom.extBackendsPane.appendChild(card);
      });
    };

    const localMesh = backends.filter((b) => b.group === "local_mesh" || b.kind === "local" || b.kind === "mesh");
    const cloudByok = backends.filter((b) => !(b.group === "local_mesh" || b.kind === "local" || b.kind === "mesh"));
    renderGroup("Local & Mesh ($0)", localMesh);
    renderGroup("Cloud / BYOK & Custom", cloudByok);

    // 3. + Add Custom OpenAI-Compatible Endpoint Form
    const addCard = document.createElement("div");
    addCard.className = "ext-item-card";
    addCard.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">+ Add Custom OpenAI-Compatible Endpoint</span>
        <span class="ext-badge">BYOK / LAN</span>
      </div>
      <form class="bk-key-form" style="margin-top:2px;">
        <div class="bk-inline-row">
          <input type="text" class="bk-input bk-c-id" placeholder="id (e.g. my-vllm)" required />
          <input type="text" class="bk-input bk-c-label" placeholder="Label" />
        </div>
        <input type="url" class="bk-input bk-c-url" placeholder="https://host/v1 or http://100.64.x.x:8000/v1" required />
        <div class="bk-inline-row">
          <input type="text" class="bk-input bk-c-model" placeholder="Default model id" />
          <input type="password" class="bk-input bk-c-key" placeholder="API key (keyring, optional)" autocomplete="off" />
        </div>
        <button type="submit" class="drawer-primary-btn">Save Endpoint</button>
      </form>
    `;
    addCard.querySelector("form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const idEl = addCard.querySelector(".bk-c-id");
      const lblEl = addCard.querySelector(".bk-c-label");
      const urlEl = addCard.querySelector(".bk-c-url");
      const modEl = addCard.querySelector(".bk-c-model");
      const keyEl = addCard.querySelector(".bk-c-key");
      const payload = {
        backend_id: idEl.value.trim(),
        label: lblEl.value.trim() || idEl.value.trim(),
        base_url: urlEl.value.trim(),
        model: modEl.value.trim() || "default",
        kind: "custom",
      };
      if (keyEl.value.trim()) payload.api_key = keyEl.value.trim();
      const r = await api("/api/backends/configure", { method: "POST", body: JSON.stringify(payload) });
      keyEl.value = "";
      if (r && r.ok) {
        showHearthToast(`Added custom endpoint ${payload.backend_id}`);
        loadBackendsPane(false);
      } else {
        showHearthToast((r && r.error) || "Could not add custom endpoint");
      }
    });
    dom.extBackendsPane.appendChild(addCard);
  }

  function setBrainScope(scope) {
    const s = ["personal", "company", "both"].includes(scope) ? scope : "both";
    state.brainScope = s;
    document.querySelectorAll("[data-brain-scope]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.brainScope === s);
    });
    if (dom.brainDrawer && !dom.brainDrawer.hidden && state.brainTab === "memory") {
      runBrainSearch(dom.brainSearchInput ? dom.brainSearchInput.value : "");
    }
  }

  function setBrainTab(tab) {
    const raw = String(tab || "").toLowerCase();
    const norm = raw === "web" ? "search" : raw;
    const t = ["memory", "search", "research", "graph"].includes(norm) ? norm : "memory";
    state.brainTab = t;
    if (dom.brainTabs) {
      dom.brainTabs.querySelectorAll("[data-brain-tab]").forEach((btn) => {
        const isAct = btn.dataset.brainTab === t;
        btn.classList.toggle("active", isAct);
        btn.setAttribute("aria-selected", String(isAct));
      });
    }
    if (dom.brainScopeBar) dom.brainScopeBar.hidden = (t !== "memory");
    if (dom.researchDepthBar) dom.researchDepthBar.hidden = (t !== "research");
    const placeholders = {
      memory: "Search Personal spaces, awm & Company Brain…",
      search: "Search the live web locally via AitherSearch…",
      research: "Ask a deep research question (citations + report)…",
      graph: "Query local code graph symbols & files (awgraph)…",
    };
    const btnLabels = { memory: "Search", search: "Web", research: "Research", graph: "Graph" };
    if (dom.brainSearchInput) dom.brainSearchInput.placeholder = placeholders[t];
    if (dom.btnBrainGo) dom.btnBrainGo.textContent = btnLabels[t];

    const q = dom.brainSearchInput ? dom.brainSearchInput.value.trim() : "";
    if (t === "memory") {
      runBrainSearch(q);
    } else if (t === "graph") {
      if (q) runCodeGraphQuery(q);
      else loadCodeGraphStats();
    } else if (t === "research" && state.activeResearchJob) {
      renderResearchJob(state.activeResearchJob);
    } else if (t === "search" && q) {
      runWebSearch(q, false);
    } else if (dom.brainResults) {
      const hint = t === "search"
        ? "Enter a query to search the web locally with 1-click browse & Save to Brain."
        : "Enter a research question to run autonomous multi-source synthesis and save findings directly to Personal or Company Brain.";
      dom.brainResults.innerHTML = `<div class="brain-hit-card"><div class="ext-item-name">${t === "search" ? "Local Web Search Ready" : "Deep Research Engine Ready"}</div><div class="ext-item-desc">${escapeHtml(hint)}</div></div>`;
    }
  }

  async function openBrainDrawer(tab = "") {
    if (dom.extDrawer) dom.extDrawer.hidden = true;
    if (dom.brainDrawer) dom.brainDrawer.hidden = false;
    bumpActivity();
    const st = await api("/api/brain/status");
    if (dom.brainStatusPill) {
      dom.brainStatusPill.textContent = st && st.nexus_up ? "Nexus :8225 live" : "Local Personal";
    }
    setBrainTab(tab || state.brainTab || "memory");
  }

  function closeBrainDrawer() {
    if (dom.brainDrawer) dom.brainDrawer.hidden = true;
    if (dom.brainConfirmBar) dom.brainConfirmBar.hidden = true;
    if (state.researchPollTimer) {
      clearTimeout(state.researchPollTimer);
      state.researchPollTimer = 0;
    }
    state.pendingPromote = null;
  }

  async function requestPromoteToCompany(item) {
    const isResearch = Boolean(item.isResearch);
    state.pendingPromote = { ...item, isResearch, promoteToken: "", resolvedMemoryId: item.memoryId || "" };
    if (dom.brainConfirmDesc) {
      dom.brainConfirmDesc.textContent = `${item.title || "Space"} — ${String(item.content || "").slice(0, 140)}`;
    }
    if (dom.brainConfirmBar) dom.brainConfirmBar.hidden = false;
    await openBrainDrawer("memory");
    // Step 1 of two-step fail-closed promotion: acquire bound single-use promote_token (HTTP 428)
    const endpoint = isResearch ? "/api/research/save-to-brain" : "/api/brain/promote";
    const step1Body = isResearch
      ? {
          job_id: item.jobId || "",
          title: item.title || "",
          report_md: item.content || "",
          citations: item.citations || [],
          scope: "company",
        }
      : {
          memory_id: item.memoryId || "",
          space_id: item.spaceId || "",
          title: item.title || "",
          content: item.content || "",
          visibility: "team",
        };
    const step1 = await api(endpoint, { method: "POST", body: JSON.stringify(step1Body) });
    if (step1 && step1.promote_token && state.pendingPromote) {
      state.pendingPromote.promoteToken = String(step1.promote_token);
      if (step1.preview && step1.preview.id) {
        state.pendingPromote.resolvedMemoryId = String(step1.preview.id);
      }
    }
  }

  async function confirmPromoteToCompany() {
    const item = state.pendingPromote;
    if (!item) return;
    if (dom.btnBrainConfirmYes) dom.btnBrainConfirmYes.disabled = true;
    try {
      const endpoint = item.isResearch ? "/api/research/save-to-brain" : "/api/brain/promote";
      let tok = item.promoteToken || "";
      let mid = item.resolvedMemoryId || item.memoryId || "";
      if (!tok) {
        const s1Body = item.isResearch
          ? { job_id: item.jobId || "", title: item.title || "", report_md: item.content || "", citations: item.citations || [], scope: "company" }
          : { memory_id: mid, space_id: item.spaceId || "", title: item.title || "", content: item.content || "", visibility: "team" };
        const s1 = await api(endpoint, { method: "POST", body: JSON.stringify(s1Body) });
        tok = (s1 && s1.promote_token) || "";
        if (s1 && s1.preview && s1.preview.id) mid = String(s1.preview.id);
      }
      const step2Body = item.isResearch
        ? {
            job_id: item.jobId || "",
            title: item.title || "",
            report_md: item.content || "",
            citations: item.citations || [],
            scope: "company",
            promote_token: tok,
            confirm: true,
          }
        : {
            memory_id: mid,
            space_id: item.spaceId || "",
            title: item.title || "",
            content: item.content || "",
            visibility: "team",
            promote_token: tok,
            confirm: true,
          };
      const res = await api(endpoint, { method: "POST", body: JSON.stringify(step2Body) });
      if (res && res.ok) {
        showHearthToast(`Shared "${item.title || "memory"}" to Company Brain`);
        if (dom.brainConfirmBar) dom.brainConfirmBar.hidden = true;
        state.pendingPromote = null;
        if (state.brainTab === "memory") {
          runBrainSearch(dom.brainSearchInput ? dom.brainSearchInput.value : "");
        }
      } else {
        showHearthToast((res && res.error) || "Could not promote to Company Brain");
      }
    } finally {
      if (dom.btnBrainConfirmYes) dom.btnBrainConfirmYes.disabled = false;
    }
  }

  async function runBrainSearch(query = "") {
    if (!dom.brainResults) return;
    const scopes = state.brainScope === "both" ? ["personal", "company"] : [state.brainScope];
    const qStr = String(query || "").trim();
    // Use unified Nexus + awm search when query present, else fall back cleanly to /api/brain/search
    let res = qStr
      ? await api("/api/search/unified", {
          method: "POST",
          body: JSON.stringify({ query: qStr, scopes, include: ["nexus", "awm"], limit: 20 }),
        })
      : null;
    if (!res || !Array.isArray(res.results)) {
      res = await api("/api/brain/search", {
        method: "POST",
        body: JSON.stringify({ query: qStr, scopes, limit: 20 }),
      });
    }
    const hits = res && Array.isArray(res.results) ? res.results : [];
    dom.brainResults.innerHTML = "";
    if (!hits.length) {
      dom.brainResults.innerHTML = `<div class="brain-hit-card"><div class="ext-item-name">No memories in ${escapeHtml(state.brainScope)} scope</div><div class="ext-item-desc">Grow spaces on your Hearth seed or search Company knowledge once connected to AitherNexus (:8225).</div></div>`;
      return;
    }
    hits.forEach((hit) => {
      const sc = String(hit.scope || "personal").toLowerCase();
      const isCompany = sc === "company";
      const title = String(hit.title || hit.key || hit.id || "Memory");
      const snippet = String(hit.snippet || hit.content || hit.value || hit.text || "").slice(0, 220);
      const src = String(hit.provenance || hit.source_kind || hit.source_app || hit.source || "hearth");
      const card = document.createElement("div");
      card.className = "brain-hit-card";
      card.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name">${escapeHtml(title)}</span>
          <span class="ext-badge${isCompany ? " company" : ""}">${isCompany ? "🏢 Company" : "🔒 Personal"}</span>
        </div>
        <div class="ext-item-desc">${escapeHtml(snippet)}</div>
        <div class="ext-item-foot">
          <span class="ext-item-meta">${escapeHtml(src)}${hit.visibility ? " · " + escapeHtml(hit.visibility) : ""}</span>
          ${isCompany ? "" : '<button type="button" class="drawer-ghost-btn brain-promote-btn">🏢 Share to Company</button>'}
        </div>
      `;
      const pBtn = card.querySelector(".brain-promote-btn");
      if (pBtn) {
        pBtn.addEventListener("click", () => {
          requestPromoteToCompany({
            memoryId: hit.id || "",
            title,
            content: snippet,
          });
        });
      }
      dom.brainResults.appendChild(card);
    });
  }

  async function runWebSearch(query, deep = false) {
    if (!dom.brainResults) return;
    const q = String(query || "").trim();
    if (!q) {
      showHearthToast("Enter a query to search the web");
      return;
    }
    dom.brainResults.innerHTML = buildSkeletonHtml(deep ? "Running deep web synthesis…" : "Searching locally via AitherSearch…", 3);
    let res = isRemoteWebRuntime()
      ? { ok: false, offline: true }
      : await api(deep ? "/api/search/deep" : "/api/search/web", {
          method: "POST",
          body: JSON.stringify({ query: q, limit: 8 }),
        });
    if (!res || res.offline || res.source === "offline") {
      res = await askRemoteOrParentAi(q, { mode: "search", needWebSearch: true });
    }
    dom.brainResults.innerHTML = "";
    const results = (res && Array.isArray(res.results)) ? res.results : [];
    if (res && res.answer) {
      const ansCard = document.createElement("div");
      ansCard.className = "brain-hit-card";
      ansCard.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name">✦ Deep Synthesis</span>
          <span class="ext-badge">${escapeHtml(res.source || "aithersearch")}</span>
        </div>
        <div class="ext-item-desc">${escapeHtml(String(res.answer).slice(0, 480))}</div>
        <div class="ext-item-foot">
          <span class="ext-item-meta">${results.length} source(s)</span>
          <button type="button" class="drawer-primary-btn save-ans-btn">🧠 Save → Brain</button>
        </div>
      `;
      ansCard.querySelector(".save-ans-btn").addEventListener("click", () => {
        saveResearchPayloadToBrain({ title: q, report_md: String(res.answer), citations: results, scope: "personal" });
      });
      dom.brainResults.appendChild(ansCard);
    }
    if (!results.length) {
      const isOff = Boolean(!res || res.offline || res.source === "offline");
      if (isOff) {
        dom.brainResults.innerHTML = buildErrorRecoveryHtml(
          "Local Search Offline",
          (res && res.error) || "Start local search or Nexus service for live web search.",
          'data-retry-web-search="1"'
        );
        const rBtn = dom.brainResults.querySelector("[data-retry-web-search]");
        if (rBtn) rBtn.addEventListener("click", () => runWebSearch(q, deep));
      } else {
        const empty = document.createElement("div");
        empty.className = "brain-hit-card";
        empty.innerHTML = `<div class="ext-item-name">No web results</div><div class="ext-item-desc">${escapeHtml((res && res.error) || "Try broadening your search terms.")}</div>`;
        dom.brainResults.appendChild(empty);
      }
      return;
    }
    results.forEach((hit) => {
      const url = String(hit.url || "");
      const title = String(hit.title || url || "Web Result");
      const snippet = String(hit.snippet || "").slice(0, 220);
      const card = document.createElement("div");
      card.className = "brain-hit-card";
      card.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name" title="${escapeHtml(title)}">${escapeHtml(title)}</span>
          <span class="ext-badge">${escapeHtml(hit.provider || hit.source || "web")}</span>
        </div>
        <div class="ext-item-desc">${escapeHtml(snippet)}</div>
        <div class="ext-item-foot">
          <span class="ext-item-meta" title="${escapeHtml(url)}">${escapeHtml(url.replace(/^https?:\/\//, "").slice(0, 34))}</span>
          <div class="brain-hit-actions">
            ${url ? '<button type="button" class="drawer-ghost-btn web-browse-btn">🌐 Browse</button>' : ""}
            <button type="button" class="drawer-ghost-btn web-save-btn">🧠 Save</button>
          </div>
        </div>
      `;
      const bBtn = card.querySelector(".web-browse-btn");
      if (bBtn && url) {
        bBtn.addEventListener("click", async () => {
          bBtn.disabled = true;
          bBtn.textContent = "Reading…";
          const br = await api("/api/browse", { method: "POST", body: JSON.stringify({ url }) });
          bBtn.disabled = false;
          bBtn.textContent = "🌐 Browse";
          if (br && br.ok) {
            showHearthToast(`Fetched via ${br.engine || "obscura"} (${String(br.text || "").length} chars)`);
            const pre = document.createElement("div");
            pre.className = "research-report-pre";
            pre.textContent = String(br.text || br.title || "").slice(0, 1200);
            card.appendChild(pre);
          } else {
            showHearthToast((br && br.error) || "Browse unavailable");
          }
        });
      }
      card.querySelector(".web-save-btn").addEventListener("click", () => {
        saveResearchPayloadToBrain({
          title,
          report_md: `${title}\n${url}\n\n${snippet}`,
          citations: url ? [{ title, url, snippet }] : [],
          scope: "personal",
        });
      });
      dom.brainResults.appendChild(card);
    });
  }

  async function saveResearchPayloadToBrain({ jobId = "", title = "", report_md = "", citations = [], scope = "personal" }) {
    if (scope === "company") {
      requestPromoteToCompany({
        isResearch: true,
        jobId,
        title: title || "Deep Research Report",
        content: report_md,
        citations,
      });
      return;
    }
    const res = await api("/api/research/save-to-brain", {
      method: "POST",
      body: JSON.stringify({ job_id: jobId, title, report_md, citations, scope: "personal" }),
    });
    if (res && res.ok) {
      showHearthToast(`Saved "${title || "Research"}" -> Personal Brain`);
    } else {
      showHearthToast((res && res.error) || "Could not save research to Brain");
    }
  }

  function renderResearchJob(job) {
    if (!dom.brainResults || !job) return;
    dom.brainResults.innerHTML = "";
    const card = document.createElement("div");
    card.className = "brain-hit-card";
    const status = String(job.status || "running");
    const cites = Array.isArray(job.citations) ? job.citations : [];
    const reportText = String(job.report_md || job.summary || (status === "running" ? "Synthesizing sources locally…" : "No report body"));
    card.innerHTML = `
      <div class="ext-item-top">
        <span class="ext-item-name">${escapeHtml(job.question || "Deep Research")}</span>
        <span class="ext-badge">${escapeHtml(status)}</span>
      </div>
      <div class="research-report-pre">${escapeHtml(reportText.slice(0, 3000))}</div>
      <div class="ext-item-foot">
        <span class="ext-item-meta">${escapeHtml(job.depth || state.researchDepth)} · ${cites.length} citation(s)</span>
        <div class="brain-hit-actions">
          <button type="button" class="drawer-primary-btn res-save-personal"${status === "running" ? " disabled" : ""}>🧠 Save → Brain</button>
          <button type="button" class="drawer-ghost-btn res-save-company"${status === "running" ? " disabled" : ""}>🏢 Share</button>
        </div>
      </div>
    `;
    card.querySelector(".res-save-personal").addEventListener("click", () => {
      saveResearchPayloadToBrain({
        jobId: job.job_id || "",
        title: job.question || "Deep Research",
        report_md: reportText,
        citations: cites,
        scope: "personal",
      });
    });
    card.querySelector(".res-save-company").addEventListener("click", () => {
      saveResearchPayloadToBrain({
        jobId: job.job_id || "",
        title: job.question || "Deep Research",
        report_md: reportText,
        citations: cites,
        scope: "company",
      });
    });
    dom.brainResults.appendChild(card);

    cites.slice(0, 6).forEach((c) => {
      const cCard = document.createElement("div");
      cCard.className = "brain-hit-card";
      cCard.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name">${escapeHtml(c.title || c.url || "Citation")}</span>
          <span class="ext-badge">cite</span>
        </div>
        <div class="ext-item-desc">${escapeHtml(String(c.snippet || c.url || "").slice(0, 180))}</div>
      `;
      dom.brainResults.appendChild(cCard);
    });
  }

  async function startDeepResearch(question) {
    const q = String(question || "").trim();
    if (!q) {
      showHearthToast("Enter a research question first");
      return;
    }
    if (state.researchPollTimer) {
      clearTimeout(state.researchPollTimer);
      state.researchPollTimer = 0;
    }
    if (dom.brainResults) {
      dom.brainResults.innerHTML = buildSkeletonHtml("Starting local Deep Research synthesis…", 3);
    }
    const res = await api("/api/research/start", {
      method: "POST",
      body: JSON.stringify({ question: q, depth: state.researchDepth }),
    });
    if (!res || !res.ok || !res.job_id) {
      if (dom.brainResults) {
        dom.brainResults.innerHTML = buildErrorRecoveryHtml(
          "Deep Research Unavailable",
          (res && res.error) || "Start aither-nexus.service (:8225) to run Deep Research.",
          'data-retry-deep-research="1"'
        );
        const rBtn = dom.brainResults.querySelector("[data-retry-deep-research]");
        if (rBtn) rBtn.addEventListener("click", () => startDeepResearch(q));
      }
      return;
    }
    state.activeResearchJob = res;
    renderResearchJob(res);
    const stInit = String(res.status || "").toLowerCase();
    if (stInit === "running" || stInit === "queued" || stInit === "pending" || !stInit) {
      const poll = async () => {
        if (!state.activeResearchJob || state.activeResearchJob.job_id !== res.job_id) return;
        const st = await api(`/api/research/status/${encodeURIComponent(res.job_id)}`);
        if (st && st.ok) {
          state.activeResearchJob = {
            ...state.activeResearchJob,
            ...st,
            question: st.question || state.activeResearchJob.question,
            report_md: st.report_md || state.activeResearchJob.report_md,
            citations: (Array.isArray(st.citations) && st.citations.length) ? st.citations : state.activeResearchJob.citations,
          };
          if (state.brainTab === "research") renderResearchJob(state.activeResearchJob);
          const nextSt = String(st.status || "").toLowerCase();
          if (nextSt === "running" || nextSt === "queued" || nextSt === "pending") {
            state.researchPollTimer = setTimeout(poll, 1600);
          }
        }
      };
      state.researchPollTimer = setTimeout(poll, 1200);
    }
  }

  async function loadCodeGraphStats() {
    if (!dom.brainResults) return;
    dom.brainResults.innerHTML = buildSkeletonHtml("Checking local awgraph code index…", 2);
    const res = await api("/api/graph/stats");
    const stats = (res && res.stats && typeof res.stats === "object") ? res.stats : {};
    const keys = Object.keys(stats);
    const summary = keys.length
      ? keys.slice(0, 6).map((k) => `${k}: ${stats[k]}`).join(" · ")
      : ((res && res.error) ? `Offline (${res.error})` : "Enter a symbol, function, or file query above to search your local code graph.");
    dom.brainResults.innerHTML = `
      <div class="brain-hit-card">
        <div class="ext-item-top">
          <span class="ext-item-name">◈ Local Code Graph (awgraph)</span>
          <span class="ext-badge">${res && res.ok ? "Indexed" : "Offline"}</span>
        </div>
        <div class="ext-item-desc">${escapeHtml(summary)}</div>
      </div>
    `;
  }

  async function runCodeGraphQuery(query) {
    if (!dom.brainResults) return;
    const q = String(query || "").trim();
    if (!q) {
      loadCodeGraphStats();
      return;
    }
    dom.brainResults.innerHTML = buildSkeletonHtml("Querying local awgraph…", 3);
    const res = await api("/api/graph/query", {
      method: "POST",
      body: JSON.stringify({ query: q, k: 12 }),
    });
    const hits = (res && Array.isArray(res.results)) ? res.results : [];
    dom.brainResults.innerHTML = "";
    if (!hits.length) {
      dom.brainResults.innerHTML = buildErrorRecoveryHtml(
        "No code graph matches",
        (res && res.error) || "Run awgraph index in your workspace or try a different symbol name.",
        'data-retry-graph-query="1"'
      );
      const rBtn = dom.brainResults.querySelector("[data-retry-graph-query]");
      if (rBtn) rBtn.addEventListener("click", () => runCodeGraphQuery(q));
      return;
    }
    hits.forEach((h) => {
      const title = String(h.name || h.symbol || h.title || h.path || "Symbol");
      const pathMeta = String(h.path || h.file || h.location || "");
      const snippet = String(h.snippet || h.summary || h.signature || h.kind || pathMeta).slice(0, 220);
      const card = document.createElement("div");
      card.className = "brain-hit-card";
      card.innerHTML = `
        <div class="ext-item-top">
          <span class="ext-item-name">${escapeHtml(title)}</span>
          <span class="ext-badge">${escapeHtml(h.kind || "code")}</span>
        </div>
        <div class="ext-item-desc">${escapeHtml(snippet)}</div>
        ${pathMeta ? `<div class="ext-item-foot"><span class="ext-item-meta">${escapeHtml(pathMeta)}</span></div>` : ""}
      `;
      dom.brainResults.appendChild(card);
    });
  }

  async function delegateToA2A(agent) {
    const q = (dom.brainSearchInput && dom.brainSearchInput.value.trim())
      || (dom.promptInput && dom.promptInput.value.trim())
      || `Status brief from ${agent} for current Hearth workspace`;
    triggerSwarmPulse();
    showHearthToast(`Delegating to ${agent}…`);
    const res = await api("/api/a2a/delegate", {
      method: "POST",
      body: JSON.stringify({ agent, prompt: q, workspace: "hearth" }),
    });
    if (res && res.ok) {
      showHearthToast(`${res.agent || agent}: ${res.status || "dispatched"} (${res.task_id || "ok"})`);
      if (dom.brainResults) {
        const card = document.createElement("div");
        card.className = "brain-hit-card";
        card.innerHTML = `
          <div class="ext-item-top">
            <span class="ext-item-name">✦ A2A · ${escapeHtml(res.agent || agent)}</span>
            <span class="ext-badge">${escapeHtml(res.status || "dispatched")}</span>
          </div>
          <div class="ext-item-desc">${escapeHtml(res.reply || q)}</div>
          <div class="ext-item-foot"><span class="ext-item-meta">task ${escapeHtml(res.task_id || "")}</span></div>
        `;
        dom.brainResults.prepend(card);
      }
    } else {
      showHearthToast((res && res.error) || `Could not delegate to ${agent}`);
    }
  }

  function runActiveBrainTabQuery() {
    const q = dom.brainSearchInput ? dom.brainSearchInput.value : "";
    if (state.brainTab === "search") runWebSearch(q, false);
    else if (state.brainTab === "research") startDeepResearch(q);
    else if (state.brainTab === "graph") runCodeGraphQuery(q);
    else runBrainSearch(q);
  }

  if (dom.btnExtClose) dom.btnExtClose.addEventListener("click", closeExtensionsDrawer);
  if (dom.btnBrainClose) dom.btnBrainClose.addEventListener("click", closeBrainDrawer);
  if (dom.extTabs) {
    dom.extTabs.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-ext-tab]");
      if (btn) setExtTab(btn.dataset.extTab);
    });
  }
  if (dom.extSearch) {
    let extDebounce = 0;
    dom.extSearch.addEventListener("input", () => {
      state.extQuery = dom.extSearch.value;
      clearTimeout(extDebounce);
      extDebounce = setTimeout(() => loadExtensions(state.extTab, state.extQuery), 180);
    });
  }
  if (dom.btnExtRefresh) dom.btnExtRefresh.addEventListener("click", () => loadExtensions(state.extTab, state.extQuery));
  if (dom.btnPostureAutoTune) dom.btnPostureAutoTune.addEventListener("click", () => autoTunePosture(false));
  if (dom.btnPostureDryRun) dom.btnPostureDryRun.addEventListener("click", () => autoTunePosture(true));
  if (dom.postureSpecialistChips) {
    selectMoLoRASpecialist(state.selectedSpecialist, false);
    dom.postureSpecialistChips.addEventListener("click", (e) => {
      const btn = e.target && e.target.closest ? e.target.closest(".spec-chip[data-specialist]") : null;
      if (btn) selectMoLoRASpecialist(btn.dataset.specialist, true);
    });
  }
  if (window.hearthNative) {
    if (document.documentElement && document.documentElement.dataset) {
      document.documentElement.dataset.hearthNative = "1";
    }
    const wcEl = document.querySelector(".hearth-win-controls");
    if (wcEl) {
      wcEl.hidden = true;
      if (wcEl.style) wcEl.style.display = "none";
    }
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && String(e.key || "").toLowerCase() === "w") {
        e.preventDefault();
        if (typeof e.stopImmediatePropagation === "function") e.stopImmediatePropagation();
      }
    }, true);
  }
  if (dom.brainTabs) {
    dom.brainTabs.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-brain-tab]");
      if (btn) setBrainTab(btn.dataset.brainTab);
    });
  }
  if (dom.researchDepthBar) {
    dom.researchDepthBar.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-research-depth]");
      if (!btn) return;
      state.researchDepth = btn.dataset.researchDepth || "standard";
      dom.researchDepthBar.querySelectorAll("[data-research-depth]").forEach((b) => {
        b.classList.toggle("active", b.dataset.researchDepth === state.researchDepth);
      });
    });
  }
  if (dom.a2aChipBar) {
    dom.a2aChipBar.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-a2a-agent]");
      if (btn) delegateToA2A(btn.dataset.a2aAgent);
    });
  }
  if (dom.driveTargetToggle) {
    dom.driveTargetToggle.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-drive-target]");
      if (btn) setDriveTarget(btn.dataset.driveTarget);
    });
  }
  if (dom.brainScopeBar) {
    dom.brainScopeBar.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-brain-scope]");
      if (btn) setBrainScope(btn.dataset.brainScope);
    });
  }
  if (dom.brainSearchForm) {
    dom.brainSearchForm.addEventListener("submit", (e) => {
      e.preventDefault();
      runActiveBrainTabQuery();
    });
  }
  if (dom.btnBrainConfirmYes) dom.btnBrainConfirmYes.addEventListener("click", confirmPromoteToCompany);
  if (dom.btnBrainConfirmNo) {
    dom.btnBrainConfirmNo.addEventListener("click", () => {
      if (dom.brainConfirmBar) dom.brainConfirmBar.hidden = true;
      state.pendingPromote = null;
    });
  }

  // --- Popover, Progression Toggle & Event Wiring ---
  function togglePopover(forceOpen) {
    const open = forceOpen !== undefined ? forceOpen : dom.localPopover.hidden;
    dom.localPopover.hidden = !open;
    dom.btnLocalMenu.setAttribute("aria-expanded", String(open));
  }

  dom.btnLocalMenu.addEventListener("click", (e) => {
    e.stopPropagation();
    togglePopover();
  });

  document.addEventListener("click", (e) => {
    if (!dom.localPopover.hidden && !e.target.closest(".local-menu-anchor")) {
      togglePopover(false);
    }
  });

  if (dom.stageToggle) {
    dom.stageToggle.addEventListener("click", (e) => {
      const themeOpt = e.target.closest(".theme-opt-btn[data-theme-mode]");
      if (themeOpt) {
        const nextScheme = themeOpt.dataset.themeMode || "obsidian";
        const pop = document.getElementById("theme-picker-pop");
        if (pop) pop.hidden = true;
        const btnA = document.getElementById("btn-appearance");
        if (btnA) btnA.setAttribute("aria-expanded", "false");
        applyShellProfile({ ...(state.shellProfile || {}), color_scheme: nextScheme, is_light: nextScheme === "daylight", _useCuratedPalette: true });
        invokeNativeAction("theme.scheme", { scheme: nextScheme });
        return;
      }
      const appToggle = e.target.closest("#btn-appearance");
      if (appToggle) {
        e.stopPropagation();
        const pop = document.getElementById("theme-picker-pop");
        if (pop) {
          pop.hidden = !pop.hidden;
          appToggle.setAttribute("aria-expanded", String(!pop.hidden));
        }
        return;
      }
      const btn = e.target.closest("[data-stage]");
      if (!btn) return;
      switchWorkspaceMode(btn.dataset.stage);
    });
  }
  document.addEventListener("click", (e) => {
    const pop = document.getElementById("theme-picker-pop");
    if (pop && !pop.hidden && !e.target.closest(".theme-picker-anchor")) {
      pop.hidden = true;
      const btnA = document.getElementById("btn-appearance");
      if (btnA) btnA.setAttribute("aria-expanded", "false");
    }
  });

  dom.localPopover.addEventListener("click", (e) => {
    const item = e.target.closest("[data-cmd]");
    if (item) {
      togglePopover(false);
      const cmd = item.dataset.cmd;
      if (cmd === "plant-starters") plantStarters();
      else if (cmd === "auto-arrange") tidyLayout();
      else if (cmd === "swarm-pulse") triggerSwarmPulse();
      else if (cmd === "replay-intro") replaySeedIntro();
      else if (cmd === "reset-seed") resetToEmptySeed();
      else if (cmd === "open-extensions") openExtensionsDrawer();
      else if (cmd === "open-backends") openExtensionsDrawer("backends");
      else if (cmd === "open-edge") openExtensionsDrawer("edge");
      else if (cmd === "open-proton") openExtensionsDrawer("proton");
      else if (cmd === "open-brain") openBrainDrawer();
      else if (cmd === "toggle-mesh") setScene(effectiveScene() === "mesh" ? (state.cards.length ? "cards" : "seed") : "mesh");
      return;
    }

    const scopeBtn = e.target.closest("[data-brain-scope]");
    if (scopeBtn) {
      setBrainScope(scopeBtn.dataset.brainScope);
      togglePopover(false);
      openBrainDrawer();
      return;
    }

    const targetBtn = e.target.closest("[data-drive-target]");
    if (targetBtn) {
      setDriveTarget(targetBtn.dataset.driveTarget);
      return;
    }

    const driveBtn = e.target.closest("[data-drive]");
    if (driveBtn) {
      togglePopover(false);
      const dAct = driveBtn.dataset.drive;
      if (dAct === "drive") {
        setComposerMode("drive");
        dispatchDriveAction("toggle");
        dom.promptInput.focus();
      } else if (dAct === "guide") {
        setComposerMode("guide");
        dispatchDriveAction("guide");
        dom.promptInput.focus();
      } else if (dAct === "voice") {
        toggleHomeVoice();
      } else if (dAct === "stop") {
        stopHomeVoiceSession();
        dispatchDriveAction("stop");
      }
      return;
    }

    const modeBtn = e.target.closest("[data-shell]");
    if (modeBtn) {
      togglePopover(false);
      switchWorkspaceMode(modeBtn.dataset.shell);
    }
  });

  if (dom.composerModes) {
    dom.composerModes.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-cmode]");
      if (!btn) return;
      setComposerMode(btn.dataset.cmode);
      dom.promptInput.focus();
    });
  }

  if (dom.btnDriveVoice) {
    dom.btnDriveVoice.addEventListener("click", () => {
      toggleHomeVoice();
    });
  }

  if (dom.btnDriveStop) {
    dom.btnDriveStop.addEventListener("click", () => {
      const vActive = state.voiceSession && state.voiceSession.phase !== "idle";
      if (vActive) {
        stopHomeVoiceSession();
      }
      const d = resolveDriveSnapshot();
      if (["driving", "guiding", "listening", "paused", "running", "acting", "thinking"].includes(d.state)) {
        dispatchDriveAction("stop");
      }
    });
  }

  dom.btnBackSeed.addEventListener("click", () => {
    setScene(state.cards.length ? "cards" : "seed");
  });

  dom.btnMeshControl.addEventListener("click", () => {
    invokeNativeAction("control-center", {});
  });

  const APP_TOAST_LABELS = {
    gobbonet: "Opening GobboNet Family Chat…",
    browser: "Opening Web Browser…",
    photos: "Opening Photos & Media…",
    media: "Opening Photos & Media…",
    calendar: "Opening Calendar…",
    artcraft: "Opening ArtCraft Studio…",
    aitherone: "Opening AitherOne Workspace…",
    calm: "Toggling Calm Mode…",
    terminal: "Opening AitherShell & awnix…",
    opencopilot: "Opening OpenCopilot & ForgeIDE…",
    "forge-ide": "Opening OpenCopilot & ForgeIDE…",
    "mcp-portal": "Opening MCP Portal & awpack…",
    router: "Opening Aither Router & awzeal…",
    microsec: "Opening AitherMicroSec & awseal…",
    "build-app": "Opening Build App · Workspaces…",
    repos: "Opening Repos & PRs…",
    aitherbench: "Opening AitherBench Silicon…",
    "dev-docs": "Opening AitherOS Dev Docs…",
    "mission-control": "Opening Mission Control…",
    expeditions: "Opening Expeditions…",
    files: "Opening Strata Files…",
    decisions: "Opening Decisions…",
    vault: "Opening AitherSecrets Vault…",
    "workos-fleet": "Opening UprizeOS Control Plane…",
    "fairies-veil": "Opening Production Veil + Genesis…",
    "fairies-fabric": "Opening AitherComet · Flow · AitherZero…",
    "veil-neuralnet": "Opening AitherNeuralNet Canvas…",
    "veil-registry": "Opening AitherRegistry…",
    "veil-flow": "Opening AitherFlow…",
    "veil-os": "Opening Full AitherVeil OS…",
    "veil-model-forge": "Opening Model Forge…",
    "fairies-hpc": "Opening FAIRIES HPC Cluster Console…",
    "veil-fleet": "Opening Fleet Operations…",
    "swarm-board": "Opening Swarm Board…",
  };

  let _fairiesOpToastTimer = 0;
  function showFairiesOpStatus(text, tone = "info") {
    const el = document.getElementById("fairies-op-toast");
    if (el) {
      el.hidden = false;
      el.className = `fairies-op-toast ${tone}`;
      el.textContent = String(text || "");
      if (_fairiesOpToastTimer) clearTimeout(_fairiesOpToastTimer);
      _fairiesOpToastTimer = setTimeout(() => { el.hidden = true; }, 7500);
    }
    showHearthToast(text);
  }

  async function dispatchFairiesLocalAction(action, extraPayload = {}) {
    showFairiesOpStatus(`Running ${action}…`, "info");
    try {
      const res = await api("/api/fairies/action", {
        method: "POST",
        body: JSON.stringify({ action, ...extraPayload }),
      });
      if (res && res.ok) {
        showFairiesOpStatus(`✓ ${res.summary || action}`, "ok");
        if (res.cluster && res.cluster.ok) {
          _fairiesClusterData = res.cluster;
          renderFairiesClusterHud(res.cluster, null);
        } else {
          scheduleFairiesClusterHydrate(true);
        }
        return res;
      }
      showFairiesOpStatus((res && res.error) || `FAIRIES action ${action} failed`, "err");
      return res;
    } catch (_) {
      showFairiesOpStatus(`Network error running ${action}`, "err");
      return { ok: false };
    }
  }

  const btnHpcWorkos = document.getElementById("btn-hpc-workos");
  if (btnHpcWorkos) {
    btnHpcWorkos.addEventListener("click", () => {
      invokeNativeAction("app.open", { app: "workos-fleet" });
      showHearthToast(APP_TOAST_LABELS["workos-fleet"]);
    });
  }
  const IN_OS_POPOUT_TABS = {
    opencopilot: { tab: "ws:__dev__", title: "OpenCopilot", prompt: "OpenCopilot IDE" },
    terminal:    { tab: "Linux OS",   title: "awnix Linux", prompt: "Open awnix terminal" },
    "mcp-portal":{ tab: "ws:__agents__", title: "Agents & MCP", prompt: "Open MCP Portal" },
    router:      { tab: "ws:__swarms__", title: "Swarms & Models", prompt: "Open Router" },
    microsec:    { tab: "ws:__docs__", title: "Docs & Security", prompt: "Open MicroSec" },
    "build-app": { tab: "Build",      title: "Build",       prompt: "Open Build App" },
  };

  document.addEventListener("click", (e) => {
    const winBackBtn = e.target.closest("[data-win-back]");
    if (winBackBtn) {
      backInOsWindow(winBackBtn.dataset.winBack);
      return;
    }
    const winMinBtn = e.target.closest("[data-win-min]");
    if (winMinBtn) {
      minimizeInOsWindow(winMinBtn.dataset.winMin);
      return;
    }
    const winMaxBtn = e.target.closest("[data-win-max]");
    if (winMaxBtn) {
      toggleMaximizeInOsWindow(winMaxBtn.dataset.winMax);
      return;
    }
    const winCloseBtn = e.target.closest("[data-win-close]");
    if (winCloseBtn) {
      closeInOsWindow(winCloseBtn.dataset.winClose);
      return;
    }
    const winDockCloseBtn = e.target.closest("[data-win-dock-close]");
    if (winDockCloseBtn) {
      e.stopPropagation();
      closeInOsWindow(winDockCloseBtn.dataset.winDockClose);
      return;
    }
    const winRestoreBtn = e.target.closest("[data-win-restore]");
    if (winRestoreBtn) {
      const targetWid = winRestoreBtn.dataset.winRestore;
      if (targetWid && targetWid === inOsWmState.activeId && !inOsWmState.minimized[targetWid]) {
        minimizeInOsWindow(targetWid);
      } else {
        openInOsWindow(targetWid, { restore: true });
      }
      return;
    }
    const spawnChildBtn = e.target.closest("[data-spawn-child]");
    if (spawnChildBtn) {
      const targetChild = spawnChildBtn.dataset.spawnChild;
      if (targetChild) openDevAppInOs(targetChild);
      return;
    }
    const adaptiveItemBtn = e.target.closest("[data-adaptive-item]");
    if (adaptiveItemBtn) {
      launchAdaptiveItem(adaptiveItemBtn.dataset.adaptiveItem);
      return;
    }
    const adaptiveToggleBtn = e.target.closest("[data-adaptive-toggle]");
    if (adaptiveToggleBtn) {
      e.stopPropagation();
      toggleAdaptivePopover();
      return;
    }
    const adaptiveReenableBtn = e.target.closest("[data-adaptive-reenable]");
    if (adaptiveReenableBtn) {
      setAdaptiveBarEnabled(true);
      return;
    }
    if (dom.adaptivePopover && !dom.adaptivePopover.hidden && !e.target.closest("#adaptive-bar-popover")) {
      dom.adaptivePopover.hidden = true;
    }
    const winPopoutBtn = e.target.closest("[data-win-popout]");
    if (winPopoutBtn) {
      const wid = winPopoutBtn.dataset.winPopout;
      if ((IS_EMBEDDED || isRemoteWebRuntime()) && window.parent && window.parent !== window.self) {
        const spec = IN_OS_POPOUT_TABS[wid];
        if (spec) {
          try {
            window.parent.postMessage({
              type: "openaw:open_workspace_tab",
              tab: spec.tab,
              title: spec.title,
              prompt: spec.prompt,
              app: wid,
            }, "*");
          } catch (_) {}
        }
      } else {
        invokeNativeAction("app.open", { app: wid });
      }
      return;
    }
    const homeVerbBtn = e.target.closest("[data-home-verb]");
    if (homeVerbBtn) {
      togglePopover(false);
      activateHomeVerb(homeVerbBtn.dataset.homeVerb || "home");
      return;
    }
    const dockAppBtn = e.target.closest("[data-dock-app]");
    if (dockAppBtn) {
      togglePopover(false);
      handleHomeOsDockClick(dockAppBtn, { forceInOs: Boolean(e.shiftKey) });
      return;
    }
    const homeosViewBtn = e.target.closest("[data-homeos-view]");
    if (homeosViewBtn) {
      togglePopover(false);
      openHomeOsView(homeosViewBtn.dataset.homeosView || "family-hearth");
      return;
    }
    const launchDepBtn = e.target.closest(".homeos-launch-deployed");
    if (launchDepBtn) {
      const u = launchDepBtn.dataset.depUrl || "";
      const sl = launchDepBtn.dataset.depSlug || "openaw-app";
      const nm = launchDepBtn.dataset.depName || sl;
      if (u) {
        if (IS_LOCALHOST && !state.localServerOffline) {
          invokeNativeAction("app.open", { app: "openaw-deployed", url: u, slug: sl, name: nm });
          showHearthToast(`Launching ${nm} on desktop…`);
        } else {
          openInOsWindow("build-app", { subtab: "build", previewUrl: u, title: nm });
        }
      }
      return;
    }
    const homeosTabBtn = e.target.closest("[data-homeos-tab]");
    if (homeosTabBtn) {
      openHomeOsView(homeosTabBtn.dataset.homeosTab || "ask");
      return;
    }
    const famApp = e.target.closest("[data-family-app]");
    if (famApp) {
      const appName = famApp.dataset.familyApp;
      togglePopover(false);
      openFamilyAppInOs(appName);
      return;
    }
    const famGuide = e.target.closest("[data-family-guide]");
    if (famGuide) {
      togglePopover(false);
      openInOsWindow("family-hearth", { subtab: "guide" });
      return;
    }
    const aitherDockBtn = e.target.closest("[data-aither-dock]");
    if (aitherDockBtn) {
      togglePopover(false);
      const kind = aitherDockBtn.dataset.aitherDock;
      if (kind === "settings") {
        openSettingsModalOrNative();
      } else if (kind === "files") {
        if (!e.shiftKey && !isRemoteWebRuntime()) {
          launchNativeApp("awnix-strata-files", "aitheros").then((r) => {
            if (r && r.ok && (r.launched || r.focused)) {
              showHearthToast(r.focused ? "Focused Strata Files" : "Launched Strata Files");
            } else {
              openDevAppInOs("dev-docs");
            }
          });
        } else {
          openDevAppInOs("dev-docs");
        }
      }
      return;
    }
    const opApp = e.target.closest("[data-op-app]");
    if (opApp) {
      const appName = opApp.dataset.opApp;
      togglePopover(false);
      if (appName === "vault" && String(state.activeTheme || "").toLowerCase() === "fairies") {
        invokeNativeAction("app.open", { app: appName });
        showHearthToast(APP_TOAST_LABELS[appName] || `Opening ${appName}…`);
        return;
      }
      openDevAppInOs(appName);
      return;
    }
    const fCmd = e.target.closest("[data-fairies-cmd]");
    if (fCmd) {
      togglePopover(false);
      if (fCmd.dataset.fairiesCmd === "open-hpc") {
        window.location.href = "./hpc";
      } else if (fCmd.dataset.fairiesCmd === "workos-fleet") {
        invokeNativeAction("app.open", { app: "workos-fleet" });
        showHearthToast(APP_TOAST_LABELS["workos-fleet"]);
      }
      return;
    }
    const planeAct = e.target.closest("[data-plane-action]");
    if (planeAct) {
      const pa = planeAct.dataset.planeAction;
      if (pa === "open-models") {
        openExtensionsDrawer("models");
      } else if (pa) {
        invokeNativeAction("app.open", { app: pa });
        showHearthToast(APP_TOAST_LABELS[pa] || `Opening ${pa}…`);
      }
      return;
    }
    const fOp = e.target.closest("[data-fairies-op]");
    if (fOp) {
      const op = fOp.dataset.fairiesOp;
      if (op) dispatchFairiesLocalAction(op);
    }
  });

  const btnHpcVeil = document.getElementById("btn-hpc-veil");
  if (btnHpcVeil) {
    btnHpcVeil.addEventListener("click", () => {
      invokeNativeAction("app.open", { app: "fairies-veil" });
      showHearthToast(APP_TOAST_LABELS["fairies-veil"]);
    });
  }
  const btnHpcFabric = document.getElementById("btn-hpc-fabric");
  if (btnHpcFabric) {
    btnHpcFabric.addEventListener("click", () => {
      invokeNativeAction("app.open", { app: "fairies-fabric" });
      showHearthToast(APP_TOAST_LABELS["fairies-fabric"]);
    });
  }
  const btnHpcNeuralNet = document.getElementById("btn-hpc-neuralnet");
  if (btnHpcNeuralNet) {
    btnHpcNeuralNet.addEventListener("click", () => {
      invokeNativeAction("app.open", { app: "veil-neuralnet" });
      showHearthToast(APP_TOAST_LABELS["veil-neuralnet"]);
    });
  }
  const btnHpcRegistry = document.getElementById("btn-hpc-registry");
  if (btnHpcRegistry) {
    btnHpcRegistry.addEventListener("click", () => {
      invokeNativeAction("app.open", { app: "veil-registry" });
      showHearthToast(APP_TOAST_LABELS["veil-registry"]);
    });
  }
  const btnHpcFlow = document.getElementById("btn-hpc-flow");
  if (btnHpcFlow) {
    btnHpcFlow.addEventListener("click", () => {
      invokeNativeAction("app.open", { app: "veil-flow" });
      showHearthToast(APP_TOAST_LABELS["veil-flow"]);
    });
  }
  const btnHpcVeilOs = document.getElementById("btn-hpc-veil-os");
  if (btnHpcVeilOs) {
    btnHpcVeilOs.addEventListener("click", () => {
      invokeNativeAction("app.open", { app: "veil-os" });
      showHearthToast(APP_TOAST_LABELS["veil-os"]);
    });
  }
  const btnHpcForge = document.getElementById("btn-hpc-forge");
  if (btnHpcForge) {
    btnHpcForge.addEventListener("click", () => {
      invokeNativeAction("app.open", { app: "veil-model-forge" });
      showHearthToast(APP_TOAST_LABELS["veil-model-forge"]);
    });
  }
  const btnHpcEdge = document.getElementById("btn-hpc-edge");
  if (btnHpcEdge) {
    btnHpcEdge.addEventListener("click", () => {
      openExtensionsDrawer("edge");
    });
  }
  setInterval(() => {
    if (!document.hidden && String(state.activeTheme || "").toLowerCase() === "fairies") {
      scheduleFairiesClusterHydrate(true);
    }
  }, 8500);

  async function dispatchComposerSearch(rawQuery) {
    const raw = String(rawQuery || "").trim();
    const isDeep = /^(deep\s+research|research:|r:)\s*/i.test(raw);
    const cleaned = raw
      .replace(/^(deep\s+research|research:|r:|search\s+the\s+web\s+for|search\s+for|search|web:|w:|s:|look\s+up|find\s+online)\s*/i, "")
      .trim() || raw;
    await openBrainDrawer(isDeep ? "research" : "search");
    if (dom.brainSearchInput) {
      dom.brainSearchInput.value = cleaned;
    }
    if (isDeep) {
      startDeepResearch(cleaned);
    } else {
      runWebSearch(cleaned, false);
    }
  }


  // --- Unified In-OS Window Manager (HomeOS Personal + AitherOS Dev & Platform) ---
  const inOsWmState = {
    openOrder: [],
    minimizedOrder: [],
    minimized: {},
    maximized: {},
    snapped: {},
    bounds: {},
    zOrder: {},
    ownerShell: {},
    zCounter: 10,
    activeId: "",
    subtabs: {},
    historyStack: [],
    chatHistory: [],
    consoleLogs: [
      "AitherShell Interactive Console ready. Type `help`, `status`, `projects`, `mcp`, `models`, or `ask <prompt>`.",
    ],
    cmdHistory: [],
    cmdCursor: -1,
    activeAudio: null,
    calmBreathTimer: 0,
  };

  const IN_OS_WINDOW_META = {
    // HomeOS Personal Windows
    "family-hearth":   { title: "Family Hearth",               shell: "hearth",   badge: "HOMEOS · HEARTH",  nativeApp: "gobbonet" },
    "personal-mail":   { title: "Personal Mail & Messages",    shell: "hearth",   badge: "HOMEOS · MAIL",    nativeApp: "mail" },
    "notes-calendar":  { title: "Notes & Calendar",            shell: "hearth",   badge: "HOMEOS · PLAN",    nativeApp: "calendar" },
    "files-homestead": { title: "Files & Homestead Vault",     shell: "hearth",   badge: "HOMEOS · VAULT",   nativeApp: "files" },
    "media-sound":     { title: "Media, Photos & Sound",       shell: "hearth",   badge: "HOMEOS · MEDIA",   nativeApp: "photos" },
    "browser":         { title: "HomeOS Web Reader",           shell: "hearth",   badge: "HOMEOS · WEB",     nativeApp: "browser" },
    "verb-shop":       { title: "HomeOS · Shop & Compare",     shell: "hearth",   badge: "LIFE · SHOP",      nativeApp: "browser" },
    "verb-create":     { title: "HomeOS · Create Studio",      shell: "hearth",   badge: "LIFE · CREATE",    nativeApp: "artcraft" },
    "verb-research":   { title: "HomeOS · Deep Research",      shell: "hearth",   badge: "LIFE · RESEARCH",  nativeApp: "browser" },
    "verb-news":       { title: "HomeOS · News Briefing",      shell: "hearth",   badge: "LIFE · NEWS",      nativeApp: "browser" },
    "verb-watch":      { title: "HomeOS · Watch & Guides",     shell: "hearth",   badge: "LIFE · WATCH",     nativeApp: "photos" },
    "verb-read":       { title: "HomeOS · Reading Room",       shell: "hearth",   badge: "LIFE · READ",      nativeApp: "browser" },
    "verb-fix":        { title: "HomeOS · Fix & Troubleshoot", shell: "hearth",   badge: "LIFE · FIX",       nativeApp: "gobbonet" },
    "verb-locate":     { title: "HomeOS · Locate & Weather",   shell: "hearth",   badge: "LIFE · LOCATE",    nativeApp: "browser" },
    "verb-finance":    { title: "HomeOS · Finance & Budget",   shell: "hearth",   badge: "LIFE · FINANCE",   nativeApp: "aitherone" },
    // AitherOS Dev & Platform Windows
    "opencopilot":     { title: "OpenCopilot & ForgeIDE",      shell: "aitheros", badge: "IDE · FUSION",     nativeApp: "opencopilot" },
    "terminal":        { title: "AitherShell & awnix",         shell: "aitheros", badge: "SHELL · AWSH",     nativeApp: "terminal" },
    "mcp-portal":      { title: "MCP Portal & awpack",         shell: "aitheros", badge: "GATEWAY · :8182",  nativeApp: "mcp-portal" },
    "router":          { title: "Aither Router & awzeal",      shell: "aitheros", badge: "MODELS · :8150",   nativeApp: "router" },
    "microsec":          { title: "AitherMicroSec & awseal",     shell: "aitheros", badge: "SECURITY · :8240", nativeApp: "microsec" },
    "build-app":         { title: "Build App · Repos & Strata",  shell: "aitheros", badge: "DEPLOY · WFP",     nativeApp: "build-app" },
    "connect-workspace": { title: "Connect · Agents & MCP",      shell: "any",      badge: "CONNECT · --ROUTED", nativeApp: "" },
    "edition-upgrade":   { title: "Hearth Settings · Upgrade Edition", shell: "any", badge: "EDITION · UPGRADE", nativeApp: "" },
  };

  function openFamilyAppInOs(appName) {
    const a = String(appName || "").toLowerCase();
    if (a === "browser") return openInOsWindow("browser");
    if (a === "photos" || a === "artcraft") return openInOsWindow("media-sound", { subtab: "photos" });
    if (a === "calm") {
      invokeNativeAction("app.open", { app: "calm" });
      return openInOsWindow("media-sound", { subtab: "sound" });
    }
    if (a === "calendar") return openInOsWindow("notes-calendar", { subtab: "calendar" });
    if (a === "gobbonet") return openInOsWindow("family-hearth", { subtab: "chat" });
    if (a === "aitherone") return openInOsWindow("files-homestead");
    if (a === "files") return openInOsWindow("files-homestead");
    if (a === "mail" || a === "proton-mail") return openInOsWindow("personal-mail");
    return openInOsWindow("family-hearth");
  }

  function openDevAppInOs(appName) {
    const a = String(appName || "").toLowerCase();
    if (a === "opencopilot" || a === "forge-ide") return openInOsWindow("opencopilot");
    if (a === "terminal") return openInOsWindow("terminal");
    if (a === "mcp-portal" || a === "extensions") return openInOsWindow("mcp-portal");
    if (a === "router") { recordAdaptiveUsage("router"); return openInOsWindow("router", { subtab: "playground" }); }
    if (a === "aitherbench") { recordAdaptiveUsage("aitherbench"); return openInOsWindow("router", { subtab: "bench" }); }
    if (a === "microsec" || a === "vault") return openInOsWindow("microsec");
    if (a === "build-app") return openInOsWindow("build-app", { subtab: "build" });
    if (a === "repos") { recordAdaptiveUsage("repos"); return openInOsWindow("build-app", { subtab: "repos" }); }
    if (a === "files" || a === "dev-docs") { recordAdaptiveUsage("dev-docs"); return openInOsWindow("build-app", { subtab: "docs" }); }
    if (a === "mission-control") return openInOsWindow("router", { subtab: "fleet" });
    if (a === "connect-workspace" || a === "connect") return openInOsWindow("connect-workspace");
    if (a === "expeditions" || a === "decisions") return openInOsWindow("opencopilot");
    return openInOsWindow("opencopilot");
  }

  const HOME_VERB_META = {
    home:     { label: "Home",     placeholder: "What would you like to do at home today?" },
    shop:     { label: "Shop",     placeholder: "Compare products, specs, prices, or gift ideas…" },
    create:   { label: "Create",   placeholder: "Describe a story, flyer, checklist, or page to create…" },
    research: { label: "Research", placeholder: "Ask a deep research question with sources…" },
    news:     { label: "News",     placeholder: "News topic or press Go for today's briefing…" },
    watch:    { label: "Watch",    placeholder: "Find talks, tutorials, documentaries, or films…" },
    listen:   { label: "Listen",   placeholder: "Play ambient sound or find podcasts & music…" },
    read:     { label: "Read",     placeholder: "Topic, book summary, or article to read calmly…" },
    fix:      { label: "Fix",      placeholder: "Describe a household, tech, or device issue to fix…" },
    locate:   { label: "Locate",   placeholder: "Search weather, places, directions, or local services…" },
    social:   { label: "Social",   placeholder: "Explore OpenAW Spaces & community chat…" },
    finance:  { label: "Finance",  placeholder: "Track budget items or ask a finance question…" },
  };

  function detectHomeVerbFromText(raw) {
    const t = String(raw || "").trim();
    if (!t) return "";
    if (/\b(shop|buy|price|deal|deals|compare\s+products?|gift|cart|purchase)\b/i.test(t)) return "shop";
    if (/\b(create|draw|design|write|draft|sketch|compose|make\s+a)\b/i.test(t)) return "create";
    if (/\b(research|study|compare|analyze|deep\s+dive|citations?)\b/i.test(t)) return "research";
    if (/\b(news|headline|headlines|today|briefing|breaking|world\s+update)\b/i.test(t)) return "news";
    if (/\b(watch|movie|movies|video|videos|stream|tv|film|trailer)\b/i.test(t)) return "watch";
    if (/\b(listen|music|audio|podcast|podcasts|rain|soundscape|song|playlist)\b/i.test(t)) return "listen";
    if (/\b(read|article|articles|book|books|digest|essay|paper)\b/i.test(t)) return "read";
    if (/\b(fix|repair|debug|troubleshoot|broken|solve|won'?t\s+start|isn'?t\s+working)\b/i.test(t)) return "fix";
    if (/\b(locate|map|maps|place|places|near\s+me|weather|directions|forecast)\b/i.test(t)) return "locate";
    if (/\b(social|friends|community|feed|spaces|hangout)\b/i.test(t)) return "social";
    if (/\b(finance|budget|money|stock|stocks|tax|taxes|savings|mortgage|expense)\b/i.test(t)) return "finance";
    return "";
  }

  function setActiveHomeVerbPill(verb) {
    const v = HOME_VERB_META[verb] ? verb : "home";
    document.querySelectorAll(".home-verb-btn[data-home-verb]").forEach((btn) => {
      const active = btn.dataset.homeVerb === v;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  async function activateHomeVerb(verbName, initialQuery = "") {
    const v = HOME_VERB_META[String(verbName || "").toLowerCase()] ? String(verbName).toLowerCase() : "home";
    setActiveHomeVerbPill(v);
    if (v === "home") {
      if (inOsWmState.activeId) minimizeInOsWindow(inOsWmState.activeId);
      setScene(state.cards && state.cards.length ? "cards" : "seed");
      if (dom.promptInput) dom.promptInput.placeholder = COMPOSER_MODES.grow.homePlaceholder;
      return;
    }
    if (v === "listen") {
      recordAdaptiveUsage("media-sound");
      return openInOsWindow("media-sound", { subtab: "sound", initialQuery });
    }
    if (v === "social") {
      recordAdaptiveUsage("family-hearth");
      return openInOsWindow("family-hearth", { subtab: initialQuery ? "spaces" : "feed", initialQuery });
    }
    recordAdaptiveUsage(`verb-${v}`);
    return openInOsWindow(`verb-${v}`, { verb: v, initialQuery });
  }

  async function openHomeOsView(viewName, initialQuery = "") {
    const v = String(viewName || "family-hearth").toLowerCase();
    if (v === "family-hearth" || v === "ask" || v === "chat" || v === "feed" || v === "spaces" || v === "guide") {
      return openInOsWindow("family-hearth", { subtab: v === "family-hearth" ? "ask" : v, initialQuery });
    }
    if (v === "personal-mail" || v === "messages" || v === "mail") {
      return openInOsWindow("personal-mail", { subtab: v === "messages" ? "messages" : "mail" });
    }
    if (v === "notes-calendar" || v === "notes" || v === "calendar") {
      return openInOsWindow("notes-calendar", { subtab: v === "calendar" ? "calendar" : "notes" });
    }
    if (v === "files-homestead" || v === "files") {
      return openInOsWindow("files-homestead");
    }
    if (v === "media-sound" || v === "media" || v === "sound" || v === "photos") {
      return openInOsWindow("media-sound", { subtab: v === "photos" ? "photos" : "sound" });
    }
    return openInOsWindow("family-hearth", { subtab: "ask", initialQuery });
  }

  function closeHomeOsPanel() {
    if (dom.homeosPanel) dom.homeosPanel.hidden = true;
    if (inOsWmState.activeId) minimizeInOsWindow(inOsWmState.activeId);
  }

  function closeHearthModal() {
    if (!dom.hearthModalHost) return;
    dom.hearthModalHost.hidden = true;
    dom.hearthModalHost.innerHTML = "";
  }

  function openHearthModal(cfg = {}) {
    if (!dom.hearthModalHost) return;
    const fields = Array.isArray(cfg.fields) ? cfg.fields : [];
    const vals = cfg.initialValues || {};
    const extraBtns = Array.isArray(cfg.actions) ? cfg.actions : [];
    dom.hearthModalHost.hidden = false;
    dom.hearthModalHost.innerHTML = `
      <div class="hearth-modal-card" data-hearth-modal="true" role="dialog" aria-modal="true" aria-label="${escapeHtml(cfg.title || "Details")}">
        <div class="win-row" style="justify-content:space-between">
          <strong>${escapeHtml(cfg.title || "Details")}</strong>
          <button type="button" class="win-ctl-btn win-ctl-close" data-modal-close aria-label="Close modal">✕</button>
        </div>
        ${cfg.subtitle ? `<small style="opacity:0.78">${escapeHtml(cfg.subtitle)}</small>` : ""}
        ${cfg.detailHtml ? `<div class="win-list">${cfg.detailHtml}</div>` : ""}
        ${fields.length ? `
          <form class="win-list" data-modal-form autocomplete="off">
            ${fields.map((f) => {
              const v = vals[f.name] !== undefined ? String(vals[f.name]) : "";
              if (f.type === "textarea") {
                return `<label style="display:flex;flex-direction:column;gap:4px"><small>${escapeHtml(f.label || f.name)}</small><textarea class="win-textarea" rows="4" name="${escapeHtml(f.name)}" placeholder="${escapeHtml(f.placeholder || "")}">${escapeHtml(v)}</textarea></label>`;
              }
              return `<label style="display:flex;flex-direction:column;gap:4px"><small>${escapeHtml(f.label || f.name)}</small><input class="win-input" type="${escapeHtml(f.type || "text")}" name="${escapeHtml(f.name)}" value="${escapeHtml(v)}" placeholder="${escapeHtml(f.placeholder || "")}" /></label>`;
            }).join("")}
            <div class="win-row" style="justify-content:flex-end;margin-top:4px">
              <button type="button" class="win-btn win-btn-ghost" data-modal-close>Cancel</button>
              <button type="submit" class="win-btn">${escapeHtml(cfg.submitLabel || "Save")}</button>
            </div>
          </form>
        ` : `<div class="win-row" style="justify-content:flex-end">${extraBtns.map((a, idx) => `<button type="button" class="win-btn" data-modal-act="${idx}">${escapeHtml(a.label)}</button>`).join("")}<button type="button" class="win-btn win-btn-ghost" data-modal-close>Close</button></div>`}
      </div>
    `;
    dom.hearthModalHost.querySelectorAll("[data-modal-close]").forEach((b) => b.addEventListener("click", closeHearthModal));
    dom.hearthModalHost.addEventListener("click", (ev) => {
      if (ev.target === dom.hearthModalHost) closeHearthModal();
    }, { once: true });
    dom.hearthModalHost.querySelectorAll("[data-modal-act]").forEach((b) => b.addEventListener("click", () => {
      const act = extraBtns[Number(b.dataset.modalAct)];
      closeHearthModal();
      if (act && typeof act.onClick === "function") act.onClick();
    }));
    const mForm = dom.hearthModalHost.querySelector("[data-modal-form]");
    if (mForm && typeof cfg.onSubmit === "function") {
      mForm.addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const out = {};
        fields.forEach((f) => {
          const inp = mForm.elements[f.name];
          if (inp) out[f.name] = inp.value;
        });
        await cfg.onSubmit(out);
        closeHearthModal();
      });
    }
  }

  function activeWmShell() {
    return String(state.activeTheme || "hearth").toLowerCase() === "aitheros" ? "aitheros" : "hearth";
  }

  function isWinInCurrentShell(winId) {
    const meta = IN_OS_WINDOW_META[winId];
    if (!meta) return false;
    if (meta.shell === "any") {
      const owner = inOsWmState.ownerShell[winId];
      return !owner || owner === activeWmShell();
    }
    return meta.shell === activeWmShell();
  }

  function applyWindowBounds(winEl, winId) {
    if (!winEl || !dom.inOsWmWindows) return;
    const isMax = Boolean(inOsWmState.maximized[winId]);
    winEl.classList.toggle("is-maximized", isMax);
    if (isMax) {
      winEl.removeAttribute("data-win-snap");
    } else if (inOsWmState.snapped[winId]) {
      winEl.setAttribute("data-win-snap", inOsWmState.snapped[winId]);
    } else {
      winEl.removeAttribute("data-win-snap");
    }
    const maxBtn = winEl.querySelector("[data-win-max]");
    if (maxBtn) {
      maxBtn.textContent = isMax ? "❐" : "□";
      maxBtn.title = isMax ? "Restore floating window" : "Maximize window";
    }
    if (isMax) return;
    const stageRect = dom.inOsWmWindows.getBoundingClientRect();
    const stageW = Math.max(320, Math.round(stageRect.width || window.innerWidth - 32));
    const stageH = Math.max(240, Math.round(stageRect.height || window.innerHeight - 180));
    let b = inOsWmState.bounds[winId];
    if (!b) {
      if (stageW <= 820) {
        inOsWmState.maximized[winId] = true;
        winEl.classList.add("is-maximized");
        if (maxBtn) {
          maxBtn.textContent = "❐";
          maxBtn.title = "Restore floating window";
        }
        return;
      }
      const tierIdx = Math.max(0, inOsWmState.openOrder.filter((id) => isWinInCurrentShell(id)).indexOf(winId));
      const w = Math.min(960, Math.max(540, Math.round(stageW * 0.82)));
      const h = Math.min(640, Math.max(380, Math.round(stageH * 0.88)));
      const baseLeft = Math.max(0, Math.round((stageW - w) * 0.5));
      const baseTop = Math.max(0, Math.round((stageH - h) * 0.35));
      const off = (tierIdx % 5) * 26;
      b = {
        left: Math.min(Math.max(0, stageW - w), baseLeft + off),
        top: Math.min(Math.max(0, stageH - h), baseTop + off),
        width: w,
        height: h,
      };
      inOsWmState.bounds[winId] = b;
    } else {
      b.width = Math.min(stageW, Math.max(320, b.width));
      b.height = Math.min(stageH, Math.max(220, b.height));
      b.left = Math.min(Math.max(0, stageW - b.width), Math.max(0, b.left));
      b.top = Math.min(Math.max(0, stageH - b.height), Math.max(0, b.top));
    }
    winEl.style.left = `${b.left}px`;
    winEl.style.top = `${b.top}px`;
    winEl.style.width = `${b.width}px`;
    winEl.style.height = `${b.height}px`;
  }

  function focusInOsWindow(winId) {
    if (!winId || !inOsWmState.openOrder.includes(winId)) return;
    inOsWmState.zCounter += 1;
    inOsWmState.zOrder[winId] = inOsWmState.zCounter;
    inOsWmState.minimized[winId] = false;
    inOsWmState.minimizedOrder = inOsWmState.minimizedOrder.filter((id) => id !== winId);
    inOsWmState.activeId = winId;
    syncInOsWmVisibility();
  }

  function toggleMaximizeInOsWindow(winId) {
    if (!winId || !inOsWmState.openOrder.includes(winId)) return;
    inOsWmState.maximized[winId] = !inOsWmState.maximized[winId];
    delete inOsWmState.snapped[winId];
    if (!inOsWmState.maximized[winId] && !inOsWmState.bounds[winId] && dom.inOsWmWindows) {
      const r = dom.inOsWmWindows.getBoundingClientRect();
      const stageW = Math.max(360, Math.round(r.width || window.innerWidth - 32));
      const stageH = Math.max(260, Math.round(r.height || window.innerHeight - 180));
      const w = Math.min(860, Math.max(340, Math.round(stageW * 0.88)));
      const h = Math.min(580, Math.max(280, Math.round(stageH * 0.84)));
      inOsWmState.bounds[winId] = {
        left: Math.max(0, Math.round((stageW - w) * 0.5)),
        top: Math.max(0, Math.round((stageH - h) * 0.5)),
        width: w,
        height: h,
      };
    }
    focusInOsWindow(winId);
  }

  function wireFloatingWindowChrome(winEl, winId) {
    winEl.addEventListener("pointerdown", () => {
      if (inOsWmState.activeId !== winId) focusInOsWindow(winId);
    });
    const head = winEl.querySelector(".in-os-win-head");
    if (head) {
      head.addEventListener("dblclick", (ev) => {
        if (ev.target.closest("button")) return;
        toggleMaximizeInOsWindow(winId);
      });
      head.addEventListener("pointerdown", (ev) => {
        if (ev.button !== 0 || (ev.pointerType === "touch" && !ev.isPrimary) || ev.target.closest("button")) return;
        if (inOsWmState.maximized[winId]) return;
        if (!dom.inOsWmWindows) return;
        focusInOsWindow(winId);
        delete inOsWmState.snapped[winId];
        winEl.removeAttribute("data-win-snap");
        const stageRect = dom.inOsWmWindows.getBoundingClientRect();
        const cur = inOsWmState.bounds[winId] || {
          left: winEl.offsetLeft,
          top: winEl.offsetTop,
          width: winEl.offsetWidth,
          height: winEl.offsetHeight,
        };
        inOsWmState.bounds[winId] = { ...cur };
        const startX = ev.clientX;
        const startY = ev.clientY;
        const origL = cur.left;
        const origT = cur.top;
        winEl.classList.add("is-dragging");
        try { head.setPointerCapture(ev.pointerId); } catch (_) {}
        const onMove = (mv) => {
          const maxL = Math.max(0, Math.round(stageRect.width - cur.width));
          const maxT = Math.max(0, Math.round(stageRect.height - cur.height));
          const nl = Math.min(maxL, Math.max(0, Math.round(origL + (mv.clientX - startX))));
          const nt = Math.min(maxT, Math.max(0, Math.round(origT + (mv.clientY - startY))));
          inOsWmState.bounds[winId].left = nl;
          inOsWmState.bounds[winId].top = nt;
          winEl.style.left = `${nl}px`;
          winEl.style.top = `${nt}px`;
        };
        const onUp = () => {
          winEl.classList.remove("is-dragging");
          head.removeEventListener("pointermove", onMove);
          head.removeEventListener("pointerup", onUp);
          head.removeEventListener("pointercancel", onUp);
        };
        head.addEventListener("pointermove", onMove);
        head.addEventListener("pointerup", onUp);
        head.addEventListener("pointercancel", onUp);
      });
    }
    const grip = winEl.querySelector("[data-win-resize]");
    if (grip) {
      grip.addEventListener("pointerdown", (ev) => {
        if (ev.button !== 0 || (ev.pointerType === "touch" && !ev.isPrimary) || inOsWmState.maximized[winId] || !dom.inOsWmWindows) return;
        ev.stopPropagation();
        focusInOsWindow(winId);
        delete inOsWmState.snapped[winId];
        winEl.removeAttribute("data-win-snap");
        const stageRect = dom.inOsWmWindows.getBoundingClientRect();
        const cur = inOsWmState.bounds[winId] || {
          left: winEl.offsetLeft,
          top: winEl.offsetTop,
          width: winEl.offsetWidth,
          height: winEl.offsetHeight,
        };
        inOsWmState.bounds[winId] = { ...cur };
        const startX = ev.clientX;
        const startY = ev.clientY;
        const origW = cur.width;
        const origH = cur.height;
        winEl.classList.add("is-resizing");
        try { grip.setPointerCapture(ev.pointerId); } catch (_) {}
        const onMove = (mv) => {
          const maxW = Math.max(320, Math.round(stageRect.width - cur.left));
          const maxH = Math.max(220, Math.round(stageRect.height - cur.top));
          const nw = Math.min(maxW, Math.max(320, Math.round(origW + (mv.clientX - startX))));
          const nh = Math.min(maxH, Math.max(220, Math.round(origH + (mv.clientY - startY))));
          inOsWmState.bounds[winId].width = nw;
          inOsWmState.bounds[winId].height = nh;
          winEl.style.width = `${nw}px`;
          winEl.style.height = `${nh}px`;
        };
        const onUp = () => {
          winEl.classList.remove("is-resizing");
          grip.removeEventListener("pointermove", onMove);
          grip.removeEventListener("pointerup", onUp);
          grip.removeEventListener("pointercancel", onUp);
        };
        grip.addEventListener("pointermove", onMove);
        grip.addEventListener("pointerup", onUp);
        grip.addEventListener("pointercancel", onUp);
      });
    }
  }

  function syncInOsWmBounds() {
    if (!dom.inOsWm) return;
    try {
      const vh = window.innerHeight || 900;
      let topPx = IS_EMBEDDED ? 8 : 42;
      if (dom.macosMenubar && !IS_EMBEDDED) {
        const mr = dom.macosMenubar.getBoundingClientRect();
        if (mr.height > 0 && mr.bottom > 0 && mr.bottom < 120) {
          topPx = Math.max(topPx, Math.ceil(mr.bottom) + 8);
        }
      } else if (IS_EMBEDDED && dom.macosMenubar) {
        const mr = dom.macosMenubar.getBoundingClientRect();
        if (mr.height > 0 && mr.bottom > 0 && mr.bottom < 100) {
          topPx = Math.max(topPx, Math.ceil(mr.bottom) + 6);
        }
      }
      dom.inOsWm.style.setProperty("--wm-top", `${topPx}px`);

      let minBottomTop = vh;
      const footer = document.querySelector(".hearth-footer");
      if (footer) {
        const fr = footer.getBoundingClientRect();
        if (fr.height > 0 && fr.top > 120 && fr.top < minBottomTop) minBottomTop = fr.top;
      }
      if (dom.homeosGlassDock && activeWmShell() === "hearth") {
        const hr = dom.homeosGlassDock.getBoundingClientRect();
        if (hr.height > 0 && hr.top > 120 && hr.top < minBottomTop) minBottomTop = hr.top;
      }
      if (dom.aitherosGlassDock && activeWmShell() === "aitheros") {
        const ar = dom.aitherosGlassDock.getBoundingClientRect();
        if (ar.height > 0 && ar.top > 120 && ar.top < minBottomTop) minBottomTop = ar.top;
      }
      if (dom.inOsDock && !dom.inOsDock.hidden) {
        const dr = dom.inOsDock.getBoundingClientRect();
        if (dr.height > 0 && dr.top > 120 && dr.top < minBottomTop) minBottomTop = dr.top;
      }
      if (minBottomTop < vh) {
        const bottomPx = Math.min(Math.round(vh * 0.45), Math.max(76, Math.ceil(vh - minBottomTop) + 10));
        dom.inOsWm.style.setProperty("--wm-bottom", `${bottomPx}px`);
      }
    } catch (_) {}
  }

  window.addEventListener("resize", () => {
    if (dom.inOsWm && !dom.inOsWm.hidden) syncInOsWmBounds();
  });

  function syncInOsWmVisibility() {
    const tierOpen = inOsWmState.openOrder.filter((id) => isWinInCurrentShell(id));
    const visibleWins = tierOpen.filter((id) => !inOsWmState.minimized[id]);
    const active = visibleWins.includes(inOsWmState.activeId)
      ? inOsWmState.activeId
      : (visibleWins.sort((a, b) => (inOsWmState.zOrder[a] || 0) - (inOsWmState.zOrder[b] || 0))[visibleWins.length - 1] || "");
    inOsWmState.activeId = active;
    const hasVisible = Boolean(active);
    if (dom.inOsWm) dom.inOsWm.hidden = !hasVisible;
    if (hasVisible) {
      dom.body.dataset.inOsWin = "1";
      syncInOsWmBounds();
      requestAnimationFrame(syncInOsWmBounds);
    } else {
      delete dom.body.dataset.inOsWin;
    }
    if (dom.inOsTopbar && hasVisible) {
      const meta = IN_OS_WINDOW_META[active] || { title: active };
      const wsText = _cachedWsSlug ? `s/${_cachedWsSlug}` : (isRemoteWebRuntime() ? "OpenAW Workspace" : "Local Workspace");
      const tierLbl = activeWmShell() === "aitheros" ? "AitherOS Dev" : "HomeOS";
      const adStore = loadAdaptiveStore();
      const offChip = adStore.enabled === false ? `<button type="button" class="win-ctl-btn" data-adaptive-reenable="true">✦ Adaptive (Off)</button>` : "";
      dom.inOsTopbar.innerHTML = `
        <span>◈ operator · ${escapeHtml(wsText)} · ${escapeHtml(tierLbl)}</span>
        <span class="win-row">${offChip}<span>Active App: <strong>${escapeHtml(meta.title)}</strong> (${tierOpen.length} open)</span></span>
      `;
    }
    if (dom.inOsWmWindows) {
      Array.from(dom.inOsWmWindows.children).forEach((el) => {
        const wid = el.getAttribute("data-hearth-window");
        const showEl = isWinInCurrentShell(wid) && !inOsWmState.minimized[wid];
        el.hidden = !showEl;
        if (showEl) {
          el.style.zIndex = String(inOsWmState.zOrder[wid] || 10);
          el.classList.toggle("is-focused", wid === active);
          applyWindowBounds(el, wid);
        }
      });
    }
    renderInOsDock();
    if (typeof syncMacOsMenuBar === "function") syncMacOsMenuBar();
    if (typeof syncHomeOsDockIndicators === "function") syncHomeOsDockIndicators();
  }

  const ADAPTIVE_CATALOG = {
    hearth: [
      { id: "family-hearth",   label: "Family Hearth" },
      { id: "personal-mail",   label: "Mail" },
      { id: "notes-calendar",  label: "Notes & Cal" },
      { id: "files-homestead", label: "Files" },
      { id: "media-sound",     label: "Media" },
      { id: "verb-shop",       label: "Shop" },
      { id: "verb-create",     label: "Create" },
      { id: "verb-research",   label: "Research" },
      { id: "verb-news",       label: "News" },
      { id: "verb-watch",      label: "Watch" },
      { id: "verb-read",       label: "Read" },
      { id: "verb-fix",        label: "Fix" },
      { id: "verb-locate",     label: "Locate" },
      { id: "verb-finance",    label: "Finance" },
    ],
    aitheros: [
      { id: "opencopilot", label: "◈ OpenCopilot" },
      { id: "terminal",    label: "▸_ AitherShell" },
      { id: "mcp-portal",  label: "⬡ MCP Portal" },
      { id: "router",      label: "◈ Router" },
      { id: "microsec",    label: "◇ MicroSec" },
      { id: "build-app",   label: "✦ Build App" },
      { id: "repos",       label: "⎇ Repos & PRs" },
      { id: "aitherbench", label: "◎ AitherBench" },
      { id: "dev-docs",    label: "▤ Dev Docs" },
    ],
  };

  function getAdaptiveScopeKey() {
    const sh = String(state.activeTheme || "hearth").toLowerCase() === "aitheros" ? "aitheros" : "hearth";
    const ws = _cachedWsSlug || "local";
    return `${sh}:${ws}`;
  }

  function loadAdaptiveStore() {
    const raw = lsGetJson("aither_adaptive_bar_v1", null);
    if (raw && typeof raw === "object") {
      if (typeof raw.enabled !== "boolean") raw.enabled = true;
      if (!raw.scopes || typeof raw.scopes !== "object") raw.scopes = {};
      return raw;
    }
    return { enabled: true, scopes: {} };
  }

  function getAdaptiveScopeEntry(store, scopeKey) {
    const sh = scopeKey.startsWith("aitheros:") ? "aitheros" : "hearth";
    const defaultPins = sh === "aitheros"
      ? ["opencopilot", "terminal", "mcp-portal", "router"]
      : ["family-hearth", "personal-mail", "notes-calendar", "media-sound"];
    if (!store.scopes[scopeKey] || typeof store.scopes[scopeKey] !== "object") {
      store.scopes[scopeKey] = { pinned: [...defaultPins], counts: {} };
    }
    const ent = store.scopes[scopeKey];
    if (!Array.isArray(ent.pinned)) ent.pinned = [...defaultPins];
    if (!ent.counts || typeof ent.counts !== "object") ent.counts = {};
    return ent;
  }

  function saveAdaptiveStore(store) {
    lsSetJson("aither_adaptive_bar_v1", store);
  }

  function recordAdaptiveUsage(itemId) {
    const sh = String(state.activeTheme || "hearth").toLowerCase();
    if (sh !== "hearth" && sh !== "aitheros") return;
    const id = String(itemId || "").trim();
    if (!id) return;
    const store = loadAdaptiveStore();
    const key = getAdaptiveScopeKey();
    const ent = getAdaptiveScopeEntry(store, key);
    const prev = ent.counts[id] || { count: 0, lastTs: 0 };
    ent.counts[id] = { count: Number(prev.count || 0) + 1, lastTs: Date.now() };
    saveAdaptiveStore(store);
    renderInOsDock();
    if (typeof syncMacOsMenuBar === "function") syncMacOsMenuBar();
    if (typeof syncHomeOsDockIndicators === "function") syncHomeOsDockIndicators();
  }

  function getRankedAdaptiveItems(store, scopeKey) {
    const sh = scopeKey.startsWith("aitheros:") ? "aitheros" : "hearth";
    const cat = ADAPTIVE_CATALOG[sh] || ADAPTIVE_CATALOG.hearth;
    const ent = getAdaptiveScopeEntry(store, scopeKey);
    const pinSet = new Set(ent.pinned);
    return cat
      .map((item) => {
        const stat = ent.counts[item.id] || { count: 0, lastTs: 0 };
        const pinned = pinSet.has(item.id);
        return { ...item, pinned, count: Number(stat.count || 0), lastTs: Number(stat.lastTs || 0) };
      })
      .sort((a, b) => {
        if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
        if (b.count !== a.count) return b.count - a.count;
        return b.lastTs - a.lastTs;
      });
  }

  function launchAdaptiveItem(itemId) {
    const id = String(itemId || "").trim();
    if (!id) return;
    if (id.startsWith("verb-")) {
      return activateHomeVerb(id.slice(5));
    }
    const sh = String(state.activeTheme || "hearth").toLowerCase();
    if (sh === "aitheros" || ADAPTIVE_CATALOG.aitheros.some((x) => x.id === id)) {
      return openDevAppInOs(id);
    }
    return openInOsWindow(id);
  }

  function setAdaptiveBarEnabled(enabled) {
    const store = loadAdaptiveStore();
    store.enabled = Boolean(enabled);
    saveAdaptiveStore(store);
    if (!store.enabled && dom.adaptivePopover) dom.adaptivePopover.hidden = true;
    renderInOsDock();
    syncInOsWmVisibility();
  }

  function toggleAdaptivePopover() {
    if (!dom.adaptivePopover) return;
    if (!dom.adaptivePopover.hidden) {
      dom.adaptivePopover.hidden = true;
      return;
    }
    renderAdaptivePopover();
    dom.adaptivePopover.hidden = false;
  }

  function renderAdaptivePopover() {
    if (!dom.adaptivePopover) return;
    const store = loadAdaptiveStore();
    const scopeKey = getAdaptiveScopeKey();
    const ranked = getRankedAdaptiveItems(store, scopeKey);
    dom.adaptivePopover.innerHTML = `
      <div class="win-row" style="justify-content:space-between">
        <strong>✦ Adaptive Action Bar</strong>
        <div class="win-row">
          <button type="button" class="win-btn" data-adaptive-power>${store.enabled ? "Adaptive Bar: ON" : "Adaptive Bar: OFF"}</button>
          <button type="button" class="win-ctl-btn" data-adaptive-reset>Reset Learned</button>
        </div>
      </div>
      <div class="win-list">
        ${ranked.map((it) => `
          <div class="win-list-item">
            <div class="win-row" style="justify-content:space-between">
              <span><strong>${escapeHtml(it.label)}</strong> · <small>${it.pinned ? "Pinned" : `Frequent · ${it.count}×`}</small></span>
              <button type="button" class="win-ctl-btn" data-adaptive-pin="${escapeHtml(it.id)}">${it.pinned ? "Unpin" : "Pin"}</button>
            </div>
          </div>
        `).join("")}
      </div>
    `;
    dom.adaptivePopover.querySelector("[data-adaptive-power]").addEventListener("click", () => {
      setAdaptiveBarEnabled(!store.enabled);
    });
    dom.adaptivePopover.querySelector("[data-adaptive-reset]").addEventListener("click", () => {
      const s = loadAdaptiveStore();
      const ent = getAdaptiveScopeEntry(s, scopeKey);
      ent.counts = {};
      saveAdaptiveStore(s);
      renderAdaptivePopover();
      renderInOsDock();
      showHearthToast("Adaptive learned usage reset");
    });
    dom.adaptivePopover.querySelectorAll("[data-adaptive-pin]").forEach((btn) => btn.addEventListener("click", () => {
      const pid = btn.dataset.adaptivePin;
      const s = loadAdaptiveStore();
      const ent = getAdaptiveScopeEntry(s, scopeKey);
      if (ent.pinned.includes(pid)) {
        ent.pinned = ent.pinned.filter((x) => x !== pid);
      } else {
        ent.pinned = [...ent.pinned, pid].slice(0, 6);
      }
      saveAdaptiveStore(s);
      renderAdaptivePopover();
      renderInOsDock();
    }));
  }

  function renderInOsDock() {
    if (!dom.inOsDock) return;
    const sh = String(state.activeTheme || "hearth").toLowerCase();
    const tierWins = inOsWmState.openOrder.filter((id) => isWinInCurrentShell(id));
    // Tier 1 HomeOS & Tier 2 AitherOS both use their centered Floating Glass App Dock
    // (#homeos-starter-bar / #aitheros-glass-dock) with integrated running dots + minimized windows strip — zero stacked bars!
    if (sh === "hearth" || sh === "aitheros") {
      dom.inOsDock.hidden = true;
      dom.inOsDock.innerHTML = "";
      if (dom.adaptiveOffChip) dom.adaptiveOffChip.hidden = true;
      const winStrip = sh === "aitheros" ? dom.aitherosDockWindows : dom.homeosDockWindows;
      const otherStrip = sh === "aitheros" ? dom.homeosDockWindows : dom.aitherosDockWindows;
      if (otherStrip) {
        otherStrip.hidden = true;
        otherStrip.innerHTML = "";
      }
      if (winStrip) {
        if (tierWins.length === 0) {
          winStrip.hidden = true;
          winStrip.innerHTML = "";
        } else {
          winStrip.hidden = false;
          winStrip.innerHTML = tierWins.map((wid) => {
            const meta = IN_OS_WINDOW_META[wid] || { title: wid };
            const isMin = Boolean(inOsWmState.minimized[wid]);
            const isAct = wid === inOsWmState.activeId && !isMin;
            return `<button type="button" class="in-os-dock-pill${isAct ? " active" : ""}${isMin ? " minimized" : ""}" data-win-restore="${escapeHtml(wid)}">
              <span>${isMin ? "▁" : "●"}</span>
              <span>${escapeHtml(meta.title)}</span>
              <span class="in-os-dock-x" data-win-dock-close="${escapeHtml(wid)}" title="Close window">×</span>
            </button>`;
          }).join("");
        }
      }
      if (typeof syncHomeOsDockIndicators === "function") syncHomeOsDockIndicators();
      if (dom.inOsWm && !dom.inOsWm.hidden) requestAnimationFrame(syncInOsWmBounds);
      return;
    }
    const isNativeLinuxDesktop = !IS_EMBEDDED && !isRemoteWebRuntime();
    const supportsAdaptive = (sh === "aitheros") && !isNativeLinuxDesktop;
    const store = loadAdaptiveStore();
    const showAdaptive = supportsAdaptive && store.enabled !== false;
    if (dom.adaptiveOffChip) {
      dom.adaptiveOffChip.hidden = !(supportsAdaptive && store.enabled === false);
    }
    if (!showAdaptive && tierWins.length === 0) {
      dom.inOsDock.hidden = true;
      dom.inOsDock.innerHTML = "";
      return;
    }
    dom.inOsDock.hidden = false;
    const scopeKey = getAdaptiveScopeKey();
    const shortcuts = showAdaptive ? getRankedAdaptiveItems(store, scopeKey).slice(0, 5) : [];
    const shortcutHtml = shortcuts.map((it) =>
      `<button type="button" class="in-os-dock-pill" data-adaptive-item="${escapeHtml(it.id)}" title="${it.pinned ? "Pinned" : `Frequent · ${it.count}×`}">${escapeHtml(it.label)}</button>`
    ).join("");
    const winsHtml = tierWins.map((wid) => {
      const meta = IN_OS_WINDOW_META[wid] || { title: wid };
      const isMin = Boolean(inOsWmState.minimized[wid]);
      const isAct = wid === inOsWmState.activeId && !isMin;
      return `<button type="button" class="in-os-dock-pill${isAct ? " active" : ""}${isMin ? " minimized" : ""}" data-win-restore="${escapeHtml(wid)}">
        <span>${isMin ? "▁" : "●"}</span>
        <span>${escapeHtml(meta.title)}</span>
        <span class="in-os-dock-x" data-win-dock-close="${escapeHtml(wid)}" title="Close window">×</span>
      </button>`;
    }).join("");
    const dividerHtml = (shortcutHtml && winsHtml) ? `<span class="in-os-dock-divider" aria-hidden="true"></span>` : "";
    const rightHtml = supportsAdaptive
      ? `<button type="button" class="in-os-dock-pill adaptive-toggle-pill" data-adaptive-toggle="true" aria-haspopup="dialog">✦ Adaptive</button>`
      : "";
    dom.inOsDock.innerHTML = `<div class="in-os-dock-items">${shortcutHtml}${dividerHtml}${winsHtml}</div>${rightHtml}`;
    if (dom.inOsWm && !dom.inOsWm.hidden) {
      requestAnimationFrame(syncInOsWmBounds);
    }
  }

  function minimizeInOsWindow(winId) {
    if (!winId || !inOsWmState.openOrder.includes(winId)) return;
    inOsWmState.minimized[winId] = true;
    inOsWmState.minimizedOrder = inOsWmState.minimizedOrder.filter((id) => id !== winId);
    inOsWmState.minimizedOrder.push(winId);
    const remaining = inOsWmState.openOrder
      .filter((id) => isWinInCurrentShell(id) && !inOsWmState.minimized[id])
      .sort((a, b) => (inOsWmState.zOrder[a] || 0) - (inOsWmState.zOrder[b] || 0));
    inOsWmState.activeId = remaining[remaining.length - 1] || "";
    syncInOsWmVisibility();
  }

  function closeInOsWindow(winId) {
    if (!winId) return;
    if (winId === "media-sound" && inOsWmState.activeAudio) {
      try { inOsWmState.activeAudio.stop(); } catch (_) {}
      inOsWmState.activeAudio = null;
    }
    inOsWmState.openOrder = inOsWmState.openOrder.filter((id) => id !== winId);
    inOsWmState.minimizedOrder = inOsWmState.minimizedOrder.filter((id) => id !== winId);
    delete inOsWmState.minimized[winId];
    delete inOsWmState.maximized[winId];
    delete inOsWmState.snapped[winId];
    delete inOsWmState.bounds[winId];
    delete inOsWmState.zOrder[winId];
    inOsWmState.historyStack = inOsWmState.historyStack.filter((id) => id !== winId);
    if (dom.inOsWmWindows) {
      const el = dom.inOsWmWindows.querySelector(`[data-hearth-window="${CSS.escape(winId)}"]`);
      if (el) el.remove();
    }
    const remaining = inOsWmState.openOrder
      .filter((id) => isWinInCurrentShell(id) && !inOsWmState.minimized[id])
      .sort((a, b) => (inOsWmState.zOrder[a] || 0) - (inOsWmState.zOrder[b] || 0));
    inOsWmState.activeId = remaining[remaining.length - 1] || "";
    syncInOsWmVisibility();
  }

  function backInOsWindow(winId) {
    if (inOsWmState.historyStack.length > 1) {
      inOsWmState.historyStack.pop();
      const prev = inOsWmState.historyStack[inOsWmState.historyStack.length - 1];
      if (prev && inOsWmState.openOrder.includes(prev)) {
        inOsWmState.minimized[prev] = false;
        inOsWmState.activeId = prev;
        syncInOsWmVisibility();
        return;
      }
    }
    minimizeInOsWindow(winId);
  }

  async function openInOsWindow(winId, opts = {}) {
    const meta = IN_OS_WINDOW_META[winId];
    if (!meta || !dom.inOsWmWindows) return;
    if (dom.homeosPanel) dom.homeosPanel.hidden = true;
    if (!opts.restore && !winId.startsWith("verb-")) {
      recordAdaptiveUsage(winId);
    }
    if (!inOsWmState.openOrder.includes(winId)) {
      inOsWmState.openOrder.push(winId);
    }
    if (meta.shell === "any") {
      inOsWmState.ownerShell[winId] = activeWmShell();
    }
    inOsWmState.minimized[winId] = false;
    inOsWmState.minimizedOrder = inOsWmState.minimizedOrder.filter((id) => id !== winId);
    inOsWmState.zCounter += 1;
    inOsWmState.zOrder[winId] = inOsWmState.zCounter;
    inOsWmState.activeId = winId;
    if (opts.subtab) inOsWmState.subtabs[winId] = opts.subtab;
    if (inOsWmState.historyStack[inOsWmState.historyStack.length - 1] !== winId) {
      inOsWmState.historyStack.push(winId);
    }

    let winEl = dom.inOsWmWindows.querySelector(`[data-hearth-window="${CSS.escape(winId)}"]`);
    if (!winEl) {
      winEl = document.createElement("section");
      winEl.className = "in-os-win";
      winEl.setAttribute("data-hearth-window", winId);
      winEl.setAttribute("data-win-shell", meta.shell);
      const showPopout = (!IS_EMBEDDED && !isRemoteWebRuntime()) && Boolean(meta.nativeApp);
      winEl.innerHTML = `
        <header class="in-os-win-head">
          <div class="in-os-win-head-left">
            <button type="button" class="win-ctl-btn" data-win-back="${escapeHtml(winId)}" title="Back">←</button>
            <strong class="win-title">${escapeHtml(opts.title || meta.title)}</strong>
            <span class="win-badge" data-win-badge>${escapeHtml(meta.badge)}</span>
          </div>
          <div class="in-os-win-head-right">
            ${showPopout ? `<button type="button" class="win-ctl-btn win-ctl-popout" data-win-popout="${escapeHtml(winId)}">Native ↗</button>` : ""}
            <button type="button" class="win-ctl-btn" data-win-min="${escapeHtml(winId)}" title="Minimize window">—</button>
            <button type="button" class="win-ctl-btn" data-win-max="${escapeHtml(winId)}" title="Maximize window">□</button>
            <button type="button" class="win-ctl-btn win-ctl-close" data-win-close="${escapeHtml(winId)}" title="Close window">×</button>
          </div>
        </header>
        <div class="in-os-win-body" data-win-body></div>
        <div class="in-os-win-resize" data-win-resize="${escapeHtml(winId)}" title="Drag to resize" aria-hidden="true"></div>
      `;
      dom.inOsWmWindows.appendChild(winEl);
      wireFloatingWindowChrome(winEl, winId);
    }
    syncInOsWmVisibility();
    const bodyEl = winEl.querySelector("[data-win-body]");
    const badgeEl = winEl.querySelector("[data-win-badge]");
    await mountInOsWindowContent(winId, bodyEl, badgeEl, opts);
  }

  async function mountInOsWindowContent(winId, bodyEl, badgeEl, opts = {}) {
    if (!bodyEl) return;

    // ─── HomeOS: Family Hearth (Ask & Search, Chat, Feed, Spaces, Guide — Zero Empty Voids) ───
    if (winId === "family-hearth") {
      const sub = inOsWmState.subtabs[winId] || opts.subtab || "ask";
      inOsWmState.subtabs[winId] = sub;
      const fhStarters = sub === "guide"
        ? [
            "Back up family photos safely to local storage",
            "Organize monthly bills and recurring subscriptions",
            "Set up a calm evening routine without phone notifications",
            "Plan a weekend family day trip with packing list",
          ]
        : [
            "Plan three quick healthy weeknight dinners",
            "Summarize today's key science & world news",
            "Compare best local-first home Wi-Fi mesh routers",
            "Draft a kind thank-you note to a neighbor",
          ];
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip">
          <div class="dg-telemetry-metrics">
            <span>HOMEOS · <strong>FAMILY HEARTH</strong></span>
            <span>·</span>
            <span>GOBBONET PRIVATE COMPANION</span>
          </div>
          <span class="dg-status-inline"><span class="dg-dot ok"></span>${isRemoteWebRuntime() ? "openaw web" : "100% local · $0"}</span>
        </div>
        <div class="win-tabs">
          <button type="button" class="win-tab-btn${sub === "ask" ? " active" : ""}" data-fh-tab="ask">Ask &amp; Search</button>
          <button type="button" class="win-tab-btn${sub === "chat" ? " active" : ""}" data-fh-tab="chat">Chat</button>
          <button type="button" class="win-tab-btn${sub === "feed" ? " active" : ""}" data-fh-tab="feed">Feed</button>
          <button type="button" class="win-tab-btn${sub === "spaces" ? " active" : ""}" data-fh-tab="spaces">Spaces</button>
          <button type="button" class="win-tab-btn${sub === "guide" ? " active" : ""}" data-fh-tab="guide">Guide</button>
        </div>
        ${(sub === "ask" || sub === "guide") ? `
          <div class="homeos-split">
            <div class="homeos-panel">
              <span class="homeos-eyebrow">${sub === "guide" ? "Guided Walkthroughs" : "Quick Starters"}</span>
              <div class="homeos-suggest-list">
                ${fhStarters.map((s) => `<button type="button" class="homeos-suggest-btn" data-fh-pick="${escapeHtml(s)}"><span>${escapeHtml(s)}</span><span class="homeos-suggest-arrow">↵</span></button>`).join("")}
              </div>
            </div>
            <div class="homeos-panel">
              <span class="homeos-eyebrow">${sub === "guide" ? "Step-by-Step Safe Guide" : "Ask &amp; Local Search"}</span>
              <form class="win-row" data-fh-form autocomplete="off">
                <input class="win-input" style="flex:1 1 auto" data-fh-input type="text" value="${escapeHtml(opts.initialQuery || "")}" placeholder="${escapeHtml(
                  sub === "guide" ? "What would you like help doing step by step?" : "Ask anything or search OpenAW & local spaces…"
                )}" />
                <button type="submit" class="win-btn">Go</button>
              </form>
              <div class="dg-table" data-fh-results></div>
            </div>
          </div>
        ` : `
          <form class="win-row" data-fh-form autocomplete="off">
            <input class="win-input" style="flex:1 1 auto" data-fh-input type="text" value="${escapeHtml(opts.initialQuery || "")}" placeholder="${escapeHtml(
              sub === "chat" ? "Chat with Family Hearth…" : sub === "spaces" ? "Describe a new space to grow…" : "Filter or refresh your HomeOS feed…"
            )}" />
            <button type="submit" class="win-btn">${sub === "chat" ? "Send" : sub === "spaces" ? "+ Grow" : "Refresh"}</button>
          </form>
          <div class="dg-table" data-fh-results></div>
        `}
      `;
      bodyEl.querySelectorAll("[data-fh-tab]").forEach((btn) => {
        btn.addEventListener("click", () => {
          inOsWmState.subtabs[winId] = btn.dataset.fhTab;
          mountInOsWindowContent(winId, bodyEl, badgeEl, {});
        });
      });
      const resEl = bodyEl.querySelector("[data-fh-results]");
      const inpEl = bodyEl.querySelector("[data-fh-input]");
      const renderFh = async (qText = "") => {
        if (sub === "ask" || sub === "guide") {
          if (!qText) {
            resEl.innerHTML = `<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${sub === "guide" ? "Step-by-Step Safe Guide" : "HomeOS Ask &amp; Search"}</span><span class="dg-row-desc">Choose a quick starter on the left or ask any question above — stays private on your device.</span></div></div>`;
            return;
          }
          resEl.innerHTML = buildSkeletonHtml(sub === "guide" ? "Preparing step-by-step guidance…" : "Thinking & searching locally…", 3);
          let res = isRemoteWebRuntime() ? { ok: false, offline: true } : await api("/api/openaw/ask", { method: "POST", body: JSON.stringify({ query: qText }) });
          if (!res || res.offline || res.ok === false) {
            res = await askRemoteOrParentAi(sub === "guide" ? `Give clear beginner-friendly step-by-step guidance for: ${qText}` : qText, { mode: sub, needWebSearch: true });
          }
          const blocks = [];
          if (res && res.answer) blocks.push(`<div class="dg-row dg-row-answer" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(res.engine || "HomeOS")}</span><span style="white-space:pre-wrap;font-size:12.5px;line-height:1.5;color:var(--dg-fg-dim)">${escapeHtml(res.answer)}</span></div></div>`);
          (res && Array.isArray(res.results) ? res.results : []).forEach((r) => {
            blocks.push(`<div class="dg-row dg-row-answer" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(r.title || "Source")}</span><span class="dg-row-desc">${escapeHtml(r.snippet || r.url || "")}</span></div></div>`);
          });
          if (blocks.length) {
            resEl.innerHTML = blocks.join("");
          } else {
            resEl.innerHTML = buildErrorRecoveryHtml(
              "No answer returned right now",
              "Local AI or network search may be temporarily unavailable.",
              'data-fh-retry="1"'
            );
            const rBtn = resEl.querySelector("[data-fh-retry]");
            if (rBtn) rBtn.addEventListener("click", () => renderFh(qText));
          }
        } else if (sub === "chat") {
          if (inOsWmState.chatHistory.length === 0) {
            inOsWmState.chatHistory = lsGetJson("hearth.homeos.chat", []);
          }
          if (qText) {
            inOsWmState.chatHistory.push({ role: "user", content: qText });
            lsSetJson("hearth.homeos.chat", inOsWmState.chatHistory.slice(-24));
            resEl.innerHTML = inOsWmState.chatHistory.map((m) => `<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(m.role === "user" ? "You" : (m.model || "HomeOS"))}</span><span style="white-space:pre-wrap;font-size:12.5px;color:var(--dg-fg-dim)">${escapeHtml(m.content)}</span></div></div>`).join("") + buildSkeletonHtml("Replying locally…", 2);
            let res = isRemoteWebRuntime() ? { ok: false, offline: true } : await api("/api/openaw/chat", { method: "POST", body: JSON.stringify({ message: qText, history: inOsWmState.chatHistory.slice(-6) }) });
            if (!res || res.offline || res.ok === false) {
              const aiRes = await askRemoteOrParentAi(qText, { mode: "chat", needWebSearch: true });
              res = { ok: Boolean(aiRes && aiRes.ok), reply: (aiRes && aiRes.answer) || "Saved locally. Connect OpenAW AI for live reply.", model: (aiRes && aiRes.engine) || "OpenAW" };
            }
            inOsWmState.chatHistory.push({ role: "assistant", content: res.reply || res.answer || "Ready.", model: res.model || "HomeOS" });
            lsSetJson("hearth.homeos.chat", inOsWmState.chatHistory.slice(-24));
          }
          resEl.innerHTML = inOsWmState.chatHistory.map((m) => `<div class="dg-row dg-row-answer" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(m.role === "user" ? "You" : (m.model || "HomeOS"))}</span><span style="white-space:pre-wrap;font-size:12.5px;color:var(--dg-fg-dim)">${escapeHtml(m.content)}</span></div></div>`).join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Start a conversation in HomeOS Chat — messages persist locally and route through $0 local or OpenAW.</span></div>`;
        } else if (sub === "feed") {
          resEl.innerHTML = buildSkeletonHtml("Loading household feed…", 3);
          let items = [];
          if (!isRemoteWebRuntime()) {
            const res = await api("/api/openaw/feed");
            if (res && Array.isArray(res.items)) items = res.items;
          } else {
            const slug = await resolveActiveWorkspaceSlug();
            if (slug) {
              const wr = await workspaceFetch(`/api/projects/${encodeURIComponent(slug)}/tasks`, { method: "GET" });
              const tasks = (wr && wr.data && Array.isArray(wr.data.tasks)) ? wr.data.tasks : [];
              items = tasks.map((t) => ({ title: t.title || t.name || "Activity", author: slug, kind: t.status || "task", body: t.description || "" }));
            }
            if (!items.length) {
              const pub = await fetch(`${OPENAW_WEB_ORIGIN}/api/spaces?limit=8`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
              if (pub && Array.isArray(pub.spaces)) {
                items = pub.spaces.map((s) => ({ title: s.display_name || s.handle || "Space", author: `@${s.handle || "openaw"}`, kind: s.entity_type || "space", body: (s.mood && s.mood.text) || "Live OpenAW community space" }));
              }
            }
          }
          resEl.innerHTML = items.map((it) => `<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(it.title || "Feed")}</span><span class="dg-row-desc">${escapeHtml(it.body || "")}</span></div><span class="dg-row-meta">${escapeHtml(it.author || "openaw")} · ${escapeHtml(it.kind || "item")}</span></div>`).join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No feed items yet — try creating a Space or asking a question.</span></div>`;
        } else if (sub === "spaces") {
          if (qText) await growFromPrompt(qText);
          let localCards = [...(state.cards || [])];
          let remoteSpaces = [];
          if (!isRemoteWebRuntime()) {
            const [res, depRes] = await Promise.all([
              api("/api/openaw/spaces"),
              api("/api/openaw/deployed-apps").catch(() => ({ apps: [] })),
            ]);
            if (res && Array.isArray(res.personal_spaces)) localCards = res.personal_spaces;
            if (res && Array.isArray(res.openaw_spaces)) remoteSpaces = res.openaw_spaces;
            const depApps = (depRes && Array.isArray(depRes.apps)) ? depRes.apps : [];
            depApps.forEach((da) => remoteSpaces.unshift({ display_name: `Project · ${da.name || da.slug}`, handle: da.source || "openaw", mood: da.description || da.url || "" }));
          } else {
            const pub = await fetch(`${OPENAW_WEB_ORIGIN}/api/spaces?limit=12`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
            if (pub && Array.isArray(pub.spaces)) remoteSpaces = pub.spaces;
          }
          const blocks = localCards.map((sp) => `<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(sp.title || "Space")}</span><span class="dg-row-desc">${escapeHtml(sp.summary || sp.prompt || "")}</span></div><span class="dg-row-meta">local space</span></div>`);
          remoteSpaces.forEach((sp) => blocks.push(`<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(sp.display_name || sp.handle || "Space")}</span></div><span class="dg-row-meta">@${escapeHtml(sp.handle || "")}</span></div>`));
          resEl.innerHTML = blocks.join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Describe a new space above to grow it right inside HomeOS.</span></div>`;
        }
      };
      bodyEl.querySelectorAll("[data-fh-pick]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const picked = btn.dataset.fhPick || "";
          if (inpEl) inpEl.value = picked;
          renderFh(picked);
        });
      });
      bodyEl.querySelector("[data-fh-form]").addEventListener("submit", (ev) => {
        ev.preventDefault();
        const val = (inpEl && inpEl.value.trim()) || "";
        if (sub === "chat" || sub === "spaces") inpEl.value = "";
        renderFh(val);
      });
      await renderFh(opts.initialQuery || "");
      return;
    }

    // ─── HomeOS: Personal Mail & Messages ───
    if (winId === "personal-mail") {
      const sub = inOsWmState.subtabs[winId] || opts.subtab || "mail";
      inOsWmState.subtabs[winId] = sub;
      bodyEl.innerHTML = `
        <div class="win-tabs">
          <button type="button" class="win-tab-btn${sub === "mail" ? " active" : ""}" data-pm-tab="mail">Mail Inbox &amp; Compose</button>
          <button type="button" class="win-tab-btn${sub === "messages" ? " active" : ""}" data-pm-tab="messages">Personal Messages</button>
        </div>
        <div data-pm-pane></div>
      `;
      bodyEl.querySelectorAll("[data-pm-tab]").forEach((b) => b.addEventListener("click", () => {
        inOsWmState.subtabs[winId] = b.dataset.pmTab;
        mountInOsWindowContent(winId, bodyEl, badgeEl, {});
      }));
      const pane = bodyEl.querySelector("[data-pm-pane]");
      if (sub === "mail") {
        pane.innerHTML = `
          <div class="win-split">
            <div class="win-pane">
              <strong>Compose Mail</strong>
              <input class="win-input" data-mail-to placeholder="To (e.g. family@example.com)" />
              <input class="win-input" data-mail-subj placeholder="Subject" />
              <textarea class="win-textarea" rows="5" data-mail-body placeholder="Write your message…"></textarea>
              <button type="button" class="win-btn" data-mail-send>Send Mail</button>
            </div>
            <div class="win-pane">
              <strong>Inbox &amp; Sent</strong>
              <div class="win-list" data-mail-list></div>
            </div>
          </div>
        `;
        const renderMailList = async () => {
          const listEl = pane.querySelector("[data-mail-list]");
          let inbox = [];
          let sent = lsGetJson("hearth.homeos.sentMail", []);
          if (!isRemoteWebRuntime()) {
            const r = await api("/api/openaw/mail");
            if (r && r.ok) {
              inbox = r.inbox || [];
              sent = (r.sent || []).concat(sent);
            }
          }
          const rows = [
            ...sent.slice(-10).reverse().map((m) => `<div class="win-list-item"><strong>↗ To: ${escapeHtml(m.to || "")} · ${escapeHtml(m.subject || "")}</strong><span>${escapeHtml(m.body || "")}</span></div>`),
            ...inbox.slice(0, 10).map((m) => `<div class="win-list-item"><strong>↙ ${escapeHtml(m.subject || "(No Subject)")}</strong><small>${escapeHtml(m.from || "Inbox")}</small><span>${escapeHtml(m.snippet || m.body || "")}</span></div>`),
          ];
          listEl.innerHTML = rows.join("") || `<div class="win-list-item"><span>No messages yet — compose a note on the left.</span></div>`;
        };
        pane.querySelector("[data-mail-send]").addEventListener("click", async () => {
          const to = pane.querySelector("[data-mail-to]").value.trim();
          const subject = pane.querySelector("[data-mail-subj]").value.trim() || "(No Subject)";
          const body = pane.querySelector("[data-mail-body]").value.trim();
          if (!to || !body) { showHearthToast("Enter recipient and message body"); return; }
          if (!isRemoteWebRuntime()) {
            await api("/api/openaw/mail", { method: "POST", body: JSON.stringify({ to, subject, body }) });
          } else {
            const sent = lsGetJson("hearth.homeos.sentMail", []);
            sent.push({ id: `m_${Date.now()}`, to, subject, body, ts: Date.now() });
            lsSetJson("hearth.homeos.sentMail", sent.slice(-30));
          }
          pane.querySelector("[data-mail-subj]").value = "";
          pane.querySelector("[data-mail-body]").value = "";
          showHearthToast(`Mail saved/sent to ${to}`);
          await renderMailList();
        });
        await renderMailList();
      } else {
        pane.innerHTML = `
          <form class="win-row" data-msg-form autocomplete="off">
            <input class="win-input" style="flex:1 1 auto" data-msg-input placeholder="Send a personal or household message…" />
            <button type="submit" class="win-btn">Send</button>
          </form>
          <div class="win-list" data-msg-list></div>
        `;
        const renderMsgs = async () => {
          const listEl = pane.querySelector("[data-msg-list]");
          let msgs = lsGetJson("hearth.homeos.messages", []);
          if (!isRemoteWebRuntime()) {
            const r = await api("/api/openaw/messages");
            if (r && Array.isArray(r.messages)) msgs = r.messages;
          } else {
            const rm = await workspaceFetch("/api/my/rooms", { method: "GET" });
            const rooms = (rm && rm.data && Array.isArray(rm.data.rooms)) ? rm.data.rooms : [];
            if (rooms.length && !msgs.length) {
              msgs = rooms.slice(0, 6).map((x) => ({ sender: x.name || "Room", channel: "openaw", text: x.description || "Joined OpenAW room" }));
            }
          }
          listEl.innerHTML = msgs.slice(-20).reverse().map((m) => `<div class="win-list-item"><strong>${escapeHtml(m.sender || "You")} · #${escapeHtml(m.channel || "personal")}</strong><span>${escapeHtml(m.text || "")}</span></div>`).join("") || `<div class="win-list-item"><span>No personal messages yet.</span></div>`;
        };
        pane.querySelector("[data-msg-form]").addEventListener("submit", async (ev) => {
          ev.preventDefault();
          const inp = pane.querySelector("[data-msg-input]");
          const txt = inp.value.trim();
          if (!txt) return;
          inp.value = "";
          if (!isRemoteWebRuntime()) {
            await api("/api/openaw/messages", { method: "POST", body: JSON.stringify({ text: txt, channel: "personal" }) });
          } else {
            const msgs = lsGetJson("hearth.homeos.messages", []);
            msgs.push({ id: `msg_${Date.now()}`, sender: "You", channel: "personal", text: txt });
            lsSetJson("hearth.homeos.messages", msgs.slice(-40));
          }
          await renderMsgs();
        });
        await renderMsgs();
      }
      return;
    }

    // ─── HomeOS: Notes & Calendar ───
    if (winId === "notes-calendar") {
      const todayIso = new Date().toISOString().slice(0, 10);
      bodyEl.innerHTML = `
        <div class="win-split">
          <div class="win-pane">
            <div class="win-row" style="justify-content:space-between">
              <strong class="homeos-eyebrow">Personal Notes</strong>
              <button type="button" class="win-btn" data-nc-nmodal>+ New Note</button>
            </div>
            <div class="win-list" data-nc-nlist></div>
          </div>
          <div class="win-pane">
            <div class="win-row" style="justify-content:space-between">
              <strong class="homeos-eyebrow">Family Calendar</strong>
              <button type="button" class="win-btn" data-nc-cmodal>+ New Event</button>
            </div>
            <div class="win-list" data-nc-clist></div>
          </div>
        </div>
      `;
      const loadNotesCal = async () => {
        let notes = lsGetJson("hearth.homeos.notes", []);
        let events = lsGetJson("hearth.homeos.calendar", []);
        if (!isRemoteWebRuntime()) {
          const [rn, rc] = await Promise.all([api("/api/openaw/notes"), api("/api/openaw/calendar")]);
          if (rn && Array.isArray(rn.notes)) notes = rn.notes;
          if (rc && Array.isArray(rc.events)) events = rc.events;
        } else {
          const slug = await resolveActiveWorkspaceSlug();
          if (slug) {
            const [rd, rt] = await Promise.all([
              workspaceFetch(`/api/projects/${encodeURIComponent(slug)}/docs`, { method: "GET" }),
              workspaceFetch(`/api/projects/${encodeURIComponent(slug)}/tasks`, { method: "GET" }),
            ]);
            if (rd && rd.data && Array.isArray(rd.data.docs) && !notes.length) {
              notes = rd.data.docs.slice(0, 8).map((d) => ({ id: d.slug || d.id, title: d.title || d.slug, content: d.summary || "" }));
            }
            if (rt && rt.data && Array.isArray(rt.data.tasks) && !events.length) {
              events = rt.data.tasks.slice(0, 8).map((t) => ({ id: t.id, title: t.title || t.name, date: (t.due_at || todayIso).slice(0, 10), time: "09:00", done: t.status === "done" }));
            }
          }
        }
        const nList = bodyEl.querySelector("[data-nc-nlist]");
        nList.innerHTML = notes.map((n, idx) => `
          <div class="win-list-item" style="cursor:pointer" data-nc-ndrill="${idx}">
            <div class="win-row" style="justify-content:space-between">
              <strong>${escapeHtml(n.title || "Note")}</strong>
              <button type="button" class="win-ctl-btn" data-nc-ndel="${escapeHtml(n.id || "")}">✕</button>
            </div>
            <small style="opacity:0.78">${escapeHtml(String(n.content || "").slice(0, 90))}</small>
          </div>
        `).join("") || `<div class="win-list-item"><span>No notes saved yet — click + New Note.</span></div>`;
        nList.querySelectorAll("[data-nc-ndel]").forEach((btn) => btn.addEventListener("click", async (ev) => {
          ev.stopPropagation();
          const nid = btn.dataset.ncNdel;
          if (!isRemoteWebRuntime()) {
            await api("/api/openaw/notes", { method: "POST", body: JSON.stringify({ action: "delete", id: nid }) });
          } else {
            lsSetJson("hearth.homeos.notes", lsGetJson("hearth.homeos.notes", []).filter((x) => String(x.id) !== nid));
          }
          await loadNotesCal();
        }));
        nList.querySelectorAll("[data-nc-ndrill]").forEach((el) => el.addEventListener("click", () => {
          const n = notes[Number(el.dataset.ncNdrill)];
          if (!n) return;
          openHearthModal({
            title: `Note · ${n.title || "Untitled"}`,
            subtitle: "Deep drill-down & edit",
            fields: [
              { name: "title", label: "Title", placeholder: "Note title" },
              { name: "content", label: "Content", type: "textarea", placeholder: "Note content…" },
            ],
            initialValues: { title: n.title || "", content: n.content || "" },
            submitLabel: "Save Changes",
            onSubmit: async (vals) => {
              if (!isRemoteWebRuntime()) {
                await api("/api/openaw/notes", { method: "POST", body: JSON.stringify({ title: vals.title, content: vals.content }) });
              } else {
                const cur = lsGetJson("hearth.homeos.notes", []).map((x) => String(x.id) === String(n.id) ? { ...x, title: vals.title, content: vals.content } : x);
                lsSetJson("hearth.homeos.notes", cur);
              }
              await loadNotesCal();
            },
          });
        }));

        const cList = bodyEl.querySelector("[data-nc-clist]");
        cList.innerHTML = events.map((ev, idx) => `
          <div class="win-list-item" style="cursor:pointer" data-nc-cdrill="${idx}">
            <div class="win-row" style="justify-content:space-between">
              <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
                <input type="checkbox" ${ev.done ? "checked" : ""} data-nc-ctog="${escapeHtml(ev.id || "")}" />
                <span style="${ev.done ? "text-decoration:line-through;opacity:0.6" : ""}">${escapeHtml(ev.date || "")} ${escapeHtml(ev.time || "")} · <strong>${escapeHtml(ev.title || "")}</strong></span>
              </label>
              <button type="button" class="win-ctl-btn" data-nc-cdel="${escapeHtml(ev.id || "")}">✕</button>
            </div>
          </div>
        `).join("") || `<div class="win-list-item"><span>No calendar events scheduled — click + New Event.</span></div>`;
        cList.querySelectorAll("[data-nc-ctog]").forEach((cb) => cb.addEventListener("click", (e) => e.stopPropagation()));
        cList.querySelectorAll("[data-nc-ctog]").forEach((cb) => cb.addEventListener("change", async () => {
          const eid = cb.dataset.ncCtog;
          if (!isRemoteWebRuntime()) {
            await api("/api/openaw/calendar", { method: "POST", body: JSON.stringify({ action: "toggle", id: eid }) });
          } else {
            const list = lsGetJson("hearth.homeos.calendar", []).map((x) => String(x.id) === eid ? { ...x, done: !x.done } : x);
            lsSetJson("hearth.homeos.calendar", list);
          }
          await loadNotesCal();
        }));
        cList.querySelectorAll("[data-nc-cdel]").forEach((btn) => btn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const eid = btn.dataset.ncCdel;
          if (!isRemoteWebRuntime()) {
            await api("/api/openaw/calendar", { method: "POST", body: JSON.stringify({ action: "delete", id: eid }) });
          } else {
            lsSetJson("hearth.homeos.calendar", lsGetJson("hearth.homeos.calendar", []).filter((x) => String(x.id) !== eid));
          }
          await loadNotesCal();
        }));
        cList.querySelectorAll("[data-nc-cdrill]").forEach((el) => el.addEventListener("click", () => {
          const ev = events[Number(el.dataset.ncCdrill)];
          if (!ev) return;
          openHearthModal({
            title: `Event · ${ev.title || "Schedule"}`,
            subtitle: `${ev.date || todayIso} at ${ev.time || "09:00"} · ${ev.done ? "Completed" : "Upcoming"}`,
            detailHtml: `<div class="win-list-item"><strong>${escapeHtml(ev.title || "")}</strong><span>Date: ${escapeHtml(ev.date || "")} · Time: ${escapeHtml(ev.time || "")}</span></div>`,
            actions: [{
              label: ev.done ? "Mark Upcoming" : "Mark Done",
              onClick: async () => {
                if (!isRemoteWebRuntime()) {
                  await api("/api/openaw/calendar", { method: "POST", body: JSON.stringify({ action: "toggle", id: ev.id }) });
                } else {
                  lsSetJson("hearth.homeos.calendar", lsGetJson("hearth.homeos.calendar", []).map((x) => String(x.id) === String(ev.id) ? { ...x, done: !x.done } : x));
                }
                await loadNotesCal();
              },
            }],
          });
        }));
      };
      bodyEl.querySelector("[data-nc-nmodal]").addEventListener("click", () => {
        openHearthModal({
          title: "New Personal Note",
          fields: [
            { name: "title", label: "Title", placeholder: "Note title" },
            { name: "content", label: "Content", type: "textarea", placeholder: "Write your note…" },
          ],
          submitLabel: "Save Note",
          onSubmit: async (vals) => {
            if (!vals.title && !vals.content) return;
            if (!isRemoteWebRuntime()) {
              await api("/api/openaw/notes", { method: "POST", body: JSON.stringify({ title: vals.title, content: vals.content }) });
            } else {
              const cur = lsGetJson("hearth.homeos.notes", []);
              cur.unshift({ id: `n_${Date.now()}`, title: vals.title || vals.content.slice(0, 32), content: vals.content });
              lsSetJson("hearth.homeos.notes", cur.slice(0, 40));
            }
            await loadNotesCal();
          },
        });
      });
      bodyEl.querySelector("[data-nc-cmodal]").addEventListener("click", () => {
        openHearthModal({
          title: "New Calendar Event",
          fields: [
            { name: "title", label: "Event Title", placeholder: "e.g. Dentist 3pm" },
            { name: "date", label: "Date", type: "date" },
            { name: "time", label: "Time", type: "time" },
          ],
          initialValues: { date: todayIso, time: "09:00" },
          submitLabel: "+ Add Event",
          onSubmit: async (vals) => {
            if (!vals.title) return;
            if (!isRemoteWebRuntime()) {
              await api("/api/openaw/calendar", { method: "POST", body: JSON.stringify({ title: vals.title, date: vals.date || todayIso, time: vals.time || "09:00" }) });
            } else {
              const cur = lsGetJson("hearth.homeos.calendar", []);
              cur.push({ id: `ev_${Date.now()}`, title: vals.title, date: vals.date || todayIso, time: vals.time || "09:00", done: false });
              lsSetJson("hearth.homeos.calendar", cur);
            }
            await loadNotesCal();
          },
        });
      });
      await loadNotesCal();
      return;
    }

    // ─── HomeOS: Files & Homestead ───
    if (winId === "files-homestead") {
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip">
          <div class="dg-telemetry-metrics">
            <span>HOMEOS · <strong>HOMESTEAD VAULT</strong></span>
            <span>·</span>
            <span>LOCAL ENCRYPTED STORAGE</span>
          </div>
          <span class="dg-status-inline"><span class="dg-dot ok"></span>${isRemoteWebRuntime() ? "browser vault" : "on-device"}</span>
        </div>
        <div class="homeos-split">
          <div class="homeos-panel">
            <span class="homeos-eyebrow">Homestead Files</span>
            <div class="dg-table" data-fh-filelist></div>
          </div>
          <div class="homeos-panel">
            <span class="homeos-eyebrow">Create &amp; Edit Document</span>
            <input class="win-input" data-fh-fname placeholder="filename.md (e.g. home-checklist.md)" />
            <textarea class="win-code-editor" data-fh-fcontent placeholder="File contents…"></textarea>
            <div class="win-row">
              <button type="button" class="win-btn" data-fh-fsave>Save File</button>
              <button type="button" class="win-btn win-btn-ghost" data-fh-fnew>New File</button>
            </div>
          </div>
        </div>
      `;
      const loadFiles = async () => {
        let files = lsGetJson("hearth.homeos.files", [
          { name: "homestead-welcome.md", content: "# Homestead Vault\n\nKeep household checklists, recipes, and personal docs private on your device.", size_bytes: 94 },
        ]);
        if (!isRemoteWebRuntime()) {
          const rf = await api("/api/openaw/files");
          if (rf && Array.isArray(rf.files)) files = rf.files;
        }
        const fList = bodyEl.querySelector("[data-fh-filelist]");
        fList.innerHTML = files.map((f) => `
          <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto;cursor:pointer" data-fh-openfile="${escapeHtml(f.name)}">
            <div class="dg-row-main">
              <span class="dg-row-name">${escapeHtml(f.name)}</span>
              <span class="dg-row-desc">${Number(f.size_bytes || (f.content || "").length).toLocaleString()} B · ${escapeHtml(f.location || "Homestead")}</span>
            </div>
            <span class="dg-row-act">Open ↵</span>
          </div>
        `).join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No files yet — save a document on the right.</span></div>`;
        fList.querySelectorAll("[data-fh-openfile]").forEach((b) => b.addEventListener("click", async () => {
          const name = b.dataset.fhOpenfile;
          bodyEl.querySelector("[data-fh-fname]").value = name;
          if (!isRemoteWebRuntime()) {
            const rd = await api(`/api/openaw/files?name=${encodeURIComponent(name)}`);
            bodyEl.querySelector("[data-fh-fcontent]").value = (rd && rd.file && rd.file.content) || "";
          } else {
            const match = files.find((x) => x.name === name);
            bodyEl.querySelector("[data-fh-fcontent]").value = (match && match.content) || "";
          }
        }));
      };
      bodyEl.querySelector("[data-fh-fnew]").addEventListener("click", () => {
        bodyEl.querySelector("[data-fh-fname]").value = "";
        bodyEl.querySelector("[data-fh-fcontent]").value = "";
      });
      bodyEl.querySelector("[data-fh-fsave]").addEventListener("click", async () => {
        const name = bodyEl.querySelector("[data-fh-fname]").value.trim() || `note-${Date.now()}.md`;
        const content = bodyEl.querySelector("[data-fh-fcontent]").value;
        if (!isRemoteWebRuntime()) {
          await api("/api/openaw/files", { method: "POST", body: JSON.stringify({ name, content }) });
        } else {
          const files = lsGetJson("hearth.homeos.files", []).filter((x) => x.name !== name);
          files.unshift({ name, content, size_bytes: content.length, location: "Homestead" });
          lsSetJson("hearth.homeos.files", files.slice(0, 40));
        }
        showHearthToast(`Saved ${name}`);
        await loadFiles();
      });
      await loadFiles();
      return;
    }

    // ─── HomeOS: Media & Sound (WebAudio Ambient Hearth + Photo Preview) ───
    if (winId === "media-sound") {
      const sub = inOsWmState.subtabs[winId] || opts.subtab || "sound";
      inOsWmState.subtabs[winId] = sub;
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip">
          <div class="dg-telemetry-metrics">
            <span>HOMEOS · <strong>MEDIA &amp; AMBIENT AUDIO</strong></span>
            <span>·</span>
            <span>LOCAL WEBAUDIO SYNTH</span>
          </div>
          <span class="dg-status-inline"><span class="dg-dot ok"></span>zero telemetry</span>
        </div>
        <div class="win-tabs">
          <button type="button" class="win-tab-btn${sub === "sound" ? " active" : ""}" data-ms-tab="sound">Ambient Sound &amp; Calm</button>
          <button type="button" class="win-tab-btn${sub === "photos" ? " active" : ""}" data-ms-tab="photos">Photos &amp; Media Preview</button>
        </div>
        <div data-ms-pane style="display:flex;flex-direction:column;flex:1 1 auto;min-height:0"></div>
      `;
      bodyEl.querySelectorAll("[data-ms-tab]").forEach((b) => b.addEventListener("click", () => {
        inOsWmState.subtabs[winId] = b.dataset.msTab;
        mountInOsWindowContent(winId, bodyEl, badgeEl, {});
      }));
      const pane = bodyEl.querySelector("[data-ms-pane]");
      if (sub === "sound") {
        const audioStarters = [
          "Deep work lo-fi & ambient acoustic albums",
          "Science & engineering weekly podcasts",
          "Calm classical piano for evening reading",
          "History & craft long-form documentaries",
        ];
        pane.innerHTML = `
          <div class="homeos-split">
            <div class="homeos-panel">
              <span class="homeos-eyebrow">Local Soundscape Generator</span>
              <div class="win-row">
                <button type="button" class="win-btn" data-sound-play="hearth">Warm Hearth</button>
                <button type="button" class="win-btn win-btn-ghost" data-sound-play="rain">Soft Rain</button>
                <button type="button" class="win-btn win-btn-ghost" data-sound-stop>Stop</button>
              </div>
              <label class="win-row" style="font-family:var(--font-mono);font-size:11px;color:var(--dg-muted)">
                <span>GAIN</span>
                <input type="range" min="1" max="100" value="30" style="flex:1 1 auto" data-sound-vol />
              </label>
              <div class="dg-telemetry-strip" data-sound-status>Idle · Select a local WebAudio soundscape above.</div>
              <span class="homeos-eyebrow" style="margin-top:4px">Curated Listening Prompts</span>
              <div class="homeos-suggest-list">
                ${audioStarters.map((s) => `<button type="button" class="homeos-suggest-btn" data-listen-pick="${escapeHtml(s)}"><span>${escapeHtml(s)}</span><span class="homeos-suggest-arrow">↵</span></button>`).join("")}
              </div>
            </div>
            <div class="homeos-panel">
              <span class="homeos-eyebrow">Discover Podcasts &amp; Albums</span>
              <form class="win-row" data-listen-form autocomplete="off">
                <input class="win-input" style="flex:1 1 auto" data-listen-q value="${escapeHtml(opts.initialQuery || "")}" placeholder="Search podcasts, albums, or calm audio topics…" />
                <button type="submit" class="win-btn">Find Audio</button>
              </form>
              <div class="dg-table" data-listen-results>
                <div class="dg-row" style="grid-template-columns:1fr">
                  <div class="dg-row-main">
                    <span class="dg-row-name" style="font-family:var(--font-sans)">Ready to discover audio</span>
                    <span class="dg-row-desc">Choose a listening prompt on the left or search any mood, genre, or podcast topic.</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        `;
        const stopSound = () => {
          if (inOsWmState.activeAudio) {
            try { inOsWmState.activeAudio.stop(); } catch (_) {}
            inOsWmState.activeAudio = null;
          }
          const st = pane.querySelector("[data-sound-status]");
          if (st) st.textContent = "Audio stopped.";
        };
        pane.querySelector("[data-sound-stop]").addEventListener("click", stopSound);
        pane.querySelectorAll("[data-sound-play]").forEach((btn) => btn.addEventListener("click", () => {
          stopSound();
          const kind = btn.dataset.soundPlay;
          const AudioCtor = window.AudioContext || window.webkitAudioContext;
          if (!AudioCtor) { pane.querySelector("[data-sound-status]").textContent = "WebAudio unavailable in this browser."; return; }
          const ac = new AudioCtor();
          const gain = ac.createGain();
          const vol = Number(pane.querySelector("[data-sound-vol]").value || 30) / 400;
          gain.gain.value = vol;
          gain.connect(ac.destination);
          if (kind === "hearth") {
            const osc1 = ac.createOscillator();
            const osc2 = ac.createOscillator();
            osc1.type = "sine"; osc1.frequency.value = 110;
            osc2.type = "triangle"; osc2.frequency.value = 165;
            osc1.connect(gain); osc2.connect(gain);
            osc1.start(); osc2.start();
            inOsWmState.activeAudio = { stop: () => { osc1.stop(); osc2.stop(); ac.close(); }, gain };
          } else {
            const buf = ac.createBuffer(1, ac.sampleRate * 2, ac.sampleRate);
            const data = buf.getChannelData(0);
            let last = 0;
            for (let i = 0; i < data.length; i++) { last = (last + 0.03 * (Math.random() * 2 - 1)) / 1.03; data[i] = last * 2.5; }
            const src = ac.createBufferSource();
            src.buffer = buf; src.loop = true; src.connect(gain); src.start();
            inOsWmState.activeAudio = { stop: () => { src.stop(); ac.close(); }, gain };
          }
          pane.querySelector("[data-sound-status]").textContent = `Playing ${kind === "hearth" ? "Warm Hearth Drone" : "Soft Rain"} locally…`;
        }));
        pane.querySelector("[data-sound-vol]").addEventListener("input", (ev) => {
          if (inOsWmState.activeAudio && inOsWmState.activeAudio.gain) {
            inOsWmState.activeAudio.gain.gain.value = Number(ev.target.value) / 400;
          }
        });
        const runAudioFind = async (qTxt) => {
          const q = String(qTxt || "").trim();
          const rEl = pane.querySelector("[data-listen-results]");
          if (!q || !rEl) return;
          rEl.innerHTML = `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Finding audio for "${escapeHtml(q)}"…</span></div>`;
          let res = isRemoteWebRuntime() ? { ok: false, offline: true } : await api("/api/openaw/ask", { method: "POST", body: JSON.stringify({ query: `Recommend music, podcasts, or audio for: ${q}` }) });
          if (!res || res.offline || res.ok === false) res = await askRemoteOrParentAi(`Recommend music, podcasts, or audio for: ${q}`, { mode: "listen", needWebSearch: true });
          const rows = [];
          if (res && res.answer) rows.push(`<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">Audio Picks</span><span style="white-space:pre-wrap;font-size:12.5px;line-height:1.5;color:var(--dg-fg-dim)">${escapeHtml(res.answer)}</span></div></div>`);
          (res && Array.isArray(res.results) ? res.results : []).forEach((it) => rows.push(`<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(it.title || it.url || "Audio")}</span><span class="dg-row-desc">${escapeHtml(it.snippet || "")}</span></div></div>`));
          rEl.innerHTML = rows.join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No matches found.</span></div>`;
        };
        pane.querySelectorAll("[data-listen-pick]").forEach((btn) => btn.addEventListener("click", () => {
          const picked = btn.dataset.listenPick || "";
          const qInp = pane.querySelector("[data-listen-q]");
          if (qInp) qInp.value = picked;
          runAudioFind(picked);
        }));
        pane.querySelector("[data-listen-form]").addEventListener("submit", (ev) => {
          ev.preventDefault();
          runAudioFind(pane.querySelector("[data-listen-q]").value);
        });
        if (opts.initialQuery) runAudioFind(opts.initialQuery);
      } else {
        pane.innerHTML = `
          <div class="homeos-panel">
            <span class="homeos-eyebrow">Local Photo, Audio &amp; Video Preview</span>
            <input type="file" accept="image/*,audio/*,video/*" class="win-input" data-media-pick />
            <div class="dg-table" data-media-preview>
              <div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Choose a local file above to preview without uploading anything off-device.</span></div>
            </div>
          </div>
        `;
        pane.querySelector("[data-media-pick]").addEventListener("change", (ev) => {
          const f = ev.target.files && ev.target.files[0];
          const prev = pane.querySelector("[data-media-preview]");
          if (!f || !prev) return;
          const url = URL.createObjectURL(f);
          if (f.type.startsWith("image/")) {
            prev.innerHTML = `<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name">${escapeHtml(f.name)}</span><img src="${url}" alt="${escapeHtml(f.name)}" style="max-width:100%;max-height:240px;border-radius:8px;object-fit:contain;margin-top:6px" /></div></div>`;
          } else if (f.type.startsWith("audio/")) {
            prev.innerHTML = `<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name">${escapeHtml(f.name)}</span><audio controls src="${url}" style="width:100%;margin-top:6px"></audio></div></div>`;
          } else {
            prev.innerHTML = `<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name">${escapeHtml(f.name)}</span><video controls src="${url}" style="max-width:100%;max-height:240px;border-radius:8px;margin-top:6px"></video></div></div>`;
          }
        });
      }
      return;
    }

    // ─── HomeOS: Life Verb Workspaces (Refined 2-Column Hairline Layout — Zero Empty Dark Voids) ───
    if (winId.startsWith("verb-")) {
      const verb = winId.slice(5);
      const vMeta = HOME_VERB_META[verb] || HOME_VERB_META.research;
      const defaultQueries = {
        news: "Today's top world, science, and technology headlines",
        watch: "Top recommended talks, science explainers, and documentaries",
        locate: "Check local weather forecast or search a place",
      };
      const VERB_SUGGESTIONS = {
        shop: [
          "Compare noise-cancelling headphones under $250",
          "Best quiet mechanical keyboards for home office",
          "Compare 32-inch 4K OLED monitors specs & value",
          "Reliable robot vacuum comparison without cloud lock-in",
        ],
        create: [
          "Weekly family dinner menu & grocery list",
          "Weekend cabin trip packing checklist",
          "Birthday invitation note with schedule",
          "Home maintenance seasonal checklist",
        ],
        research: [
          "Solar + home battery payback analysis 2026",
          "Compare open-source home router firmware options",
          "Evidence-backed sleep hygiene checklist",
          "Local-first backup strategy (3-2-1 rule)",
        ],
        news: [
          "Today's top world, science, and technology headlines",
          "Open-source AI and local hardware developments",
          "Energy, grid, and climate breakthroughs this week",
          "Personal privacy and digital security digest",
        ],
        watch: [
          "Best science & engineering documentaries",
          "Short practical home cooking technique guides",
          "Calm architectural & nature films",
          "Keynote talks on local-first computing",
        ],
        read: [
          "Curated essays on calm technology & craft",
          "Classic non-fiction reading list for the month",
          "Clear explainer on how modern GPUs work",
          "Long-form digest on personal finance basics",
        ],
        fix: [
          "Wi-Fi drops intermittently in one room",
          "Laptop fan loud while idle — step-by-step check",
          "Dishwasher leaving cloudy glassware",
          "Kitchen sink slow drain safe fix",
        ],
        locate: [
          "Local 5-day weather & rain outlook",
          "Quiet coffee shops or libraries nearby",
          "Nearest parks and walking trails",
          "Hardware store hours & essentials",
        ],
        finance: [
          "Monthly household budget 50/30/20 breakdown",
          "Emergency fund target calculator guide",
          "Compare high-yield savings vs T-bills",
          "Subscription audit checklist to cut waste",
        ],
      };
      const suggestions = VERB_SUGGESTIONS[verb] || VERB_SUGGESTIONS.research;
      const isCreate = verb === "create";
      const isFinance = verb === "finance";
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip">
          <div class="dg-telemetry-metrics">
            <span>HOMEOS · <strong>${escapeHtml(vMeta.label.toUpperCase())}</strong></span>
            <span>·</span>
            <span>PRIVATE LOCAL WORKSPACE</span>
          </div>
          <span class="dg-status-inline"><span class="dg-dot ok"></span>${isRemoteWebRuntime() ? "openaw web" : "100% local · $0"}</span>
        </div>
        <div class="homeos-split">
          <div class="homeos-panel">
            ${isFinance ? `
              <span class="homeos-eyebrow">Monthly Budget Tracker</span>
              <div class="win-row">
                <input class="win-input" style="flex:2 1 110px" data-fin-label placeholder="Item (e.g. Groceries)" />
                <input class="win-input" style="flex:1 1 70px" type="number" step="0.01" data-fin-amt placeholder="$" />
                <button type="button" class="win-btn" data-fin-add>+ Add</button>
              </div>
              <div class="win-list" data-fin-list></div>
            ` : isCreate ? `
              <span class="homeos-eyebrow">Draft &amp; Homestead Vault</span>
              <input class="win-input" data-cr-name placeholder="creation.md" />
              <textarea class="win-textarea" rows="6" data-cr-body placeholder="Generated draft appears here — edit freely and save…"></textarea>
              <div class="win-row"><button type="button" class="win-btn" data-cr-save>Save to Homestead</button></div>
            ` : `
              <span class="homeos-eyebrow">Quick Starters</span>
              <div class="homeos-suggest-list" data-hv-suggests>
                ${suggestions.map((s) => `<button type="button" class="homeos-suggest-btn" data-hv-pick="${escapeHtml(s)}"><span>${escapeHtml(s)}</span><span class="homeos-suggest-arrow">↵</span></button>`).join("")}
              </div>
              <span class="homeos-eyebrow" style="margin-top:4px">Saved Shortlist</span>
              <div class="win-list" data-hv-shortlist></div>
            `}
          </div>
          <div class="homeos-panel">
            <span class="homeos-eyebrow">${escapeHtml(vMeta.label)} Workspace</span>
            <form class="win-row" data-hv-form autocomplete="off">
              <input class="win-input" style="flex:1 1 auto" data-hv-input value="${escapeHtml(opts.initialQuery || "")}" placeholder="${escapeHtml(vMeta.placeholder)}" />
              <button type="submit" class="win-btn">${isCreate ? "Create" : isFinance ? "Analyze" : "Search"}</button>
            </form>
            <div class="dg-table" data-hv-results></div>
          </div>
        </div>
      `;
      const resEl = bodyEl.querySelector("[data-hv-results]");
      const inpEl = bodyEl.querySelector("[data-hv-input]");
      const shortlistEl = bodyEl.querySelector("[data-hv-shortlist]");
      const shortlistKey = `hearth.homeos.shortlist.${verb}`;

      const renderShortlist = () => {
        if (!shortlistEl) return;
        const saved = lsGetJson(shortlistKey, []);
        shortlistEl.innerHTML = saved.length
          ? saved.slice(0, 6).map((item, idx) => `
              <div class="win-list-item">
                <div class="win-row" style="justify-content:space-between">
                  <span style="font-size:12px">${escapeHtml(item)}</span>
                  <button type="button" class="win-ctl-btn" data-hv-sdel="${idx}" title="Remove">×</button>
                </div>
              </div>
            `).join("")
          : `<div class="win-list-item"><small style="color:var(--dg-muted)">Run a query or save picks here — stored locally on this device.</small></div>`;
        shortlistEl.querySelectorAll("[data-hv-sdel]").forEach((b) => b.addEventListener("click", () => {
          const cur = lsGetJson(shortlistKey, []);
          cur.splice(Number(b.dataset.hvSdel), 1);
          lsSetJson(shortlistKey, cur);
          renderShortlist();
        }));
      };
      renderShortlist();

      if (isFinance) {
        const renderBudget = () => {
          const rows = lsGetJson("hearth.homeos.budget", []);
          const total = rows.reduce((acc, r) => acc + Number(r.amount || 0), 0);
          const listEl = bodyEl.querySelector("[data-fin-list]");
          listEl.innerHTML = `<div class="win-list-item"><strong>Total Tracked: $${total.toFixed(2)}</strong></div>` + rows.map((r, idx) => `
            <div class="win-list-item">
              <div class="win-row" style="justify-content:space-between">
                <span>${escapeHtml(r.label)} — <strong>$${Number(r.amount || 0).toFixed(2)}</strong></span>
                <button type="button" class="win-ctl-btn" data-fin-del="${idx}">×</button>
              </div>
            </div>
          `).join("");
          listEl.querySelectorAll("[data-fin-del]").forEach((b) => b.addEventListener("click", () => {
            const cur = lsGetJson("hearth.homeos.budget", []);
            cur.splice(Number(b.dataset.finDel), 1);
            lsSetJson("hearth.homeos.budget", cur);
            renderBudget();
          }));
        };
        bodyEl.querySelector("[data-fin-add]").addEventListener("click", () => {
          const lbl = bodyEl.querySelector("[data-fin-label]").value.trim();
          const amt = parseFloat(bodyEl.querySelector("[data-fin-amt]").value);
          if (!lbl || Number.isNaN(amt)) return;
          const cur = lsGetJson("hearth.homeos.budget", []);
          cur.unshift({ label: lbl, amount: amt });
          lsSetJson("hearth.homeos.budget", cur.slice(0, 50));
          bodyEl.querySelector("[data-fin-label]").value = "";
          bodyEl.querySelector("[data-fin-amt]").value = "";
          renderBudget();
        });
        renderBudget();
      }

      if (isCreate) {
        bodyEl.querySelector("[data-cr-save]").addEventListener("click", async () => {
          const name = bodyEl.querySelector("[data-cr-name]").value.trim() || `creation-${Date.now()}.md`;
          const content = bodyEl.querySelector("[data-cr-body]").value;
          if (!isRemoteWebRuntime()) {
            await api("/api/openaw/files", { method: "POST", body: JSON.stringify({ name, content }) });
          } else {
            const files = lsGetJson("hearth.homeos.files", []).filter((x) => x.name !== name);
            files.unshift({ name, content, size_bytes: content.length, location: "Homestead" });
            lsSetJson("hearth.homeos.files", files.slice(0, 40));
          }
          showHearthToast(`Saved ${name} to Homestead Vault`);
        });
      }

      const runVerbQuery = async (rawQ) => {
        const q = String(rawQ || "").trim() || defaultQueries[verb] || "";
        if (!q) {
          resEl.innerHTML = `
            <div class="dg-row" style="grid-template-columns:1fr">
              <div class="dg-row-main">
                <span class="dg-row-name" style="font-family:var(--font-sans)">Ready for ${escapeHtml(vMeta.label)}</span>
                <span class="dg-row-desc">${escapeHtml(vMeta.placeholder)} Choose a quick starter on the left or enter a query above.</span>
              </div>
            </div>
          `;
          return;
        }
        resEl.innerHTML = `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Searching ${escapeHtml(vMeta.label.toLowerCase())} for "${escapeHtml(q)}"…</span></div>`;
        const verbPromptMap = {
          shop: `Compare top options, pros/cons, and typical prices for: ${q}`,
          create: `Create a clean, well-structured draft for: ${q}`,
          research: `Provide a thorough research synthesis with key facts for: ${q}`,
          news: `Summarize key verified developments and headlines for: ${q}`,
          watch: `Recommend specific high-quality talks, guides, or films with summaries for: ${q}`,
          read: `Provide a clear, engaging long-form summary and reading picks for: ${q}`,
          fix: `Give clear, safe step-by-step troubleshooting steps to fix: ${q}`,
          locate: `Provide clear location, weather, or place information for: ${q}`,
          finance: `Answer clearly with practical financial breakdown for: ${q}`,
        };
        const promptToSend = verbPromptMap[verb] || q;
        let res = isRemoteWebRuntime() ? { ok: false, offline: true } : await api("/api/openaw/ask", { method: "POST", body: JSON.stringify({ query: promptToSend }) });
        if (!res || res.offline || res.ok === false) {
          res = await askRemoteOrParentAi(promptToSend, { mode: verb, needWebSearch: verb !== "create" });
        }
        if (isCreate && res && res.answer) {
          const crBody = bodyEl.querySelector("[data-cr-body]");
          const crName = bodyEl.querySelector("[data-cr-name]");
          if (crBody) crBody.value = res.answer;
          if (crName && !crName.value) crName.value = `${q.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 36) || "draft"}.md`;
        }
        const blocks = [];
        if (res && res.answer) {
          blocks.push(`
            <div class="dg-row" style="grid-template-columns:1fr auto;align-items:start">
              <div class="dg-row-main">
                <span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(vMeta.label)} Synthesis</span>
                <span style="white-space:pre-wrap;font-size:12.5px;line-height:1.5;color:var(--dg-fg-dim)">${escapeHtml(res.answer)}</span>
              </div>
              ${shortlistEl ? `<button type="button" class="dg-row-act" data-hv-save-q="${escapeHtml(q)}">Save +</button>` : ""}
            </div>
          `);
        }
        (res && Array.isArray(res.results) ? res.results : []).forEach((r) => {
          blocks.push(`
            <div class="dg-row" style="grid-template-columns:1fr">
              <div class="dg-row-main">
                <span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(r.title || r.url || "Source")}</span>
                <span class="dg-row-desc">${escapeHtml(r.snippet || r.url || "")}</span>
              </div>
            </div>
          `);
        });
        resEl.innerHTML = blocks.join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No results returned right now — refine your query above.</span></div>`;
        const saveBtn = resEl.querySelector("[data-hv-save-q]");
        if (saveBtn) {
          saveBtn.addEventListener("click", () => {
            const cur = lsGetJson(shortlistKey, []);
            if (!cur.includes(q)) {
              cur.unshift(q);
              lsSetJson(shortlistKey, cur.slice(0, 12));
              renderShortlist();
              showHearthToast("Saved to shortlist");
            }
          });
        }
      };

      bodyEl.querySelectorAll("[data-hv-pick]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const picked = btn.dataset.hvPick || "";
          if (inpEl) inpEl.value = picked;
          runVerbQuery(picked);
        });
      });
      bodyEl.querySelector("[data-hv-form]").addEventListener("submit", (ev) => {
        ev.preventDefault();
        runVerbQuery(inpEl ? inpEl.value : "");
      });
      await runVerbQuery(opts.initialQuery || "");
      return;
    }

    // ─── HomeOS: Web Reader (2-Column Calm Reader — Zero Empty Void) ───
    if (winId === "browser") {
      const readerStarters = [
        "Today's science, engineering, and world briefing",
        "How local-first AI runs privately on home hardware",
        "Practical guide to home network privacy & DNS",
        "Seasonal weeknight meal ideas under 30 minutes",
      ];
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip">
          <div class="dg-telemetry-metrics">
            <span>HOMEOS · <strong>CALM WEB READER</strong></span>
            <span>·</span>
            <span>ZERO ADS · ZERO TRACKERS</span>
          </div>
          <span class="dg-status-inline"><span class="dg-dot ok"></span>clean synthesis</span>
        </div>
        <div class="homeos-split">
          <div class="homeos-panel">
            <span class="homeos-eyebrow">Quick Topics</span>
            <div class="homeos-suggest-list">
              ${readerStarters.map((s) => `<button type="button" class="homeos-suggest-btn" data-br-pick="${escapeHtml(s)}"><span>${escapeHtml(s)}</span><span class="homeos-suggest-arrow">↵</span></button>`).join("")}
            </div>
            <span class="homeos-eyebrow" style="margin-top:4px">Reading List</span>
            <div class="win-list" data-br-saved></div>
          </div>
          <div class="homeos-panel">
            <span class="homeos-eyebrow">Ad-Free Reader</span>
            <form class="win-row" data-br-form autocomplete="off">
              <input class="win-input" style="flex:1 1 auto" data-br-q placeholder="Enter a topic or question to read calmly without tabs…" />
              <button type="submit" class="win-btn">Read</button>
            </form>
            <div class="dg-table" data-br-out>
              <div class="dg-row" style="grid-template-columns:1fr">
                <div class="dg-row-main">
                  <span class="dg-row-name" style="font-family:var(--font-sans)">Distraction-Free Reader</span>
                  <span class="dg-row-desc">Pick a topic on the left or ask above to read a concise, ad-free synthesis with sources.</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      `;
      const savedEl = bodyEl.querySelector("[data-br-saved]");
      const renderSaved = () => {
        const items = lsGetJson("hearth.homeos.readingList", []);
        savedEl.innerHTML = items.length
          ? items.slice(0, 6).map((t, idx) => `
              <div class="win-list-item">
                <div class="win-row" style="justify-content:space-between">
                  <span style="font-size:12px;cursor:pointer" data-br-reopen="${escapeHtml(t)}">${escapeHtml(t)}</span>
                  <button type="button" class="win-ctl-btn" data-br-sdel="${idx}" title="Remove">×</button>
                </div>
              </div>
            `).join("")
          : `<div class="win-list-item"><small style="color:var(--dg-muted)">Saved articles &amp; topics appear here privately.</small></div>`;
        savedEl.querySelectorAll("[data-br-sdel]").forEach((b) => b.addEventListener("click", () => {
          const cur = lsGetJson("hearth.homeos.readingList", []);
          cur.splice(Number(b.dataset.brSdel), 1);
          lsSetJson("hearth.homeos.readingList", cur);
          renderSaved();
        }));
        savedEl.querySelectorAll("[data-br-reopen]").forEach((s) => s.addEventListener("click", () => runRead(s.dataset.brReopen)));
      };
      const runRead = async (rawQ) => {
        const q = String(rawQ || "").trim();
        if (!q) return;
        const qInp = bodyEl.querySelector("[data-br-q]");
        if (qInp) qInp.value = q;
        const out = bodyEl.querySelector("[data-br-out]");
        out.innerHTML = `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Reading "${escapeHtml(q)}"…</span></div>`;
        let res = isRemoteWebRuntime() ? { ok: false, offline: true } : await api("/api/openaw/ask", { method: "POST", body: JSON.stringify({ query: q }) });
        if (!res || res.offline || res.ok === false) res = await askRemoteOrParentAi(q, { mode: "search", needWebSearch: true });
        const cards = [];
        if (res && res.answer) {
          cards.push(`
            <div class="dg-row" style="grid-template-columns:1fr auto;align-items:start">
              <div class="dg-row-main">
                <span class="dg-row-name" style="font-family:var(--font-sans)">Summary</span>
                <span style="white-space:pre-wrap;font-size:12.5px;line-height:1.5;color:var(--dg-fg-dim)">${escapeHtml(res.answer)}</span>
              </div>
              <button type="button" class="dg-row-act" data-br-save-q="${escapeHtml(q)}">Save +</button>
            </div>
          `);
        }
        (res && Array.isArray(res.results) ? res.results : []).forEach((r) => {
          cards.push(`<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name" style="font-family:var(--font-sans)">${escapeHtml(r.title || r.url || "Link")}</span><span class="dg-row-desc">${escapeHtml(r.snippet || "")}</span></div></div>`);
        });
        out.innerHTML = cards.join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No summary returned.</span></div>`;
        const svBtn = out.querySelector("[data-br-save-q]");
        if (svBtn) {
          svBtn.addEventListener("click", () => {
            const cur = lsGetJson("hearth.homeos.readingList", []);
            if (!cur.includes(q)) {
              cur.unshift(q);
              lsSetJson("hearth.homeos.readingList", cur.slice(0, 12));
              renderSaved();
              showHearthToast("Saved to Reading List");
            }
          });
        }
      };
      renderSaved();
      bodyEl.querySelectorAll("[data-br-pick]").forEach((btn) => btn.addEventListener("click", () => runRead(btn.dataset.brPick)));
      bodyEl.querySelector("[data-br-form]").addEventListener("submit", (ev) => {
        ev.preventDefault();
        runRead(bodyEl.querySelector("[data-br-q]").value);
      });
      return;
    }

    // ─── AitherOS: OpenCopilot & ForgeIDE (Engineering Dark Glass) ───
    if (winId === "opencopilot") {
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip" data-ide-live>
          <div class="dg-telemetry-metrics">
            <span class="dg-dot"></span>
            <span>PROBING AWSH :8362 · $0 Fusion</span>
          </div>
          <div class="dg-telemetry-actions">
            <button type="button" class="dg-ghost-link" data-ide-launch="awcode">awcode ↗</button>
            <button type="button" class="dg-ghost-link" data-ide-launch="forge-ide">ForgeIDE ↗</button>
          </div>
        </div>
        <div class="win-row">
          <select class="win-select" style="max-width:200px" data-ide-ws><option value="">Loading projects…</option></select>
          <input class="win-input" style="flex:1 1 140px" data-ide-fname value="scratch.ts" placeholder="file / doc name" />
          <button type="button" class="win-btn" data-ide-save>Save Doc</button>
          <button type="button" class="dg-ghost-link" data-ide-refresh>↻ Sync</button>
          <button type="button" class="dg-ghost-link" data-spawn-child="terminal">&gt;_ Shell</button>
          <button type="button" class="dg-ghost-link" data-spawn-child="mcp-portal">MCP</button>
        </div>
        <div class="win-split">
          <div class="homeos-panel">
            <span class="homeos-eyebrow">Workspace Files &amp; Docs</span>
            <div class="dg-table" data-ide-files><div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Loading workspace…</span></div></div>
          </div>
          <div class="homeos-panel">
            <span class="homeos-eyebrow">Code &amp; Spec Editor</span>
            <textarea class="win-code-editor" data-ide-editor placeholder="// Write or inspect code, specs, or patches here…"></textarea>
            <div class="win-row">
              <input class="win-input" style="flex:1 1 auto" data-ide-ai-q placeholder="Ask OpenCopilot to generate code, review, or create a diff…" />
              <button type="button" class="win-btn" data-ide-ai-go>Generate</button>
              <button type="button" class="win-btn win-btn-ghost" data-ide-ai-apply>Apply</button>
            </div>
            <div class="win-console-out" style="min-height:90px" data-ide-ai-out>OpenCopilot ready — select a workspace doc or run an AI code task.</div>
          </div>
        </div>
      `;
      let lastAiCode = "";
      const liveEl = bodyEl.querySelector("[data-ide-live]");
      const wsSel = bodyEl.querySelector("[data-ide-ws]");
      const filesEl = bodyEl.querySelector("[data-ide-files]");
      const editorEl = bodyEl.querySelector("[data-ide-editor]");
      const fnameEl = bodyEl.querySelector("[data-ide-fname]");
      const aiOutEl = bodyEl.querySelector("[data-ide-ai-out]");

      const wireIdeLaunchers = () => {
        bodyEl.querySelectorAll("[data-ide-launch]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const targetId = btn.dataset.ideLaunch;
            const alt = targetId === "awcode" ? "forge-ide" : "awcode";
            const r = await launchNativeApp(targetId, "aitheros", alt);
            if (r && r.ok && (r.launched || r.focused)) {
              showHearthToast(r.focused ? `Focused ${targetId}` : `Launched ${targetId} (${r.method || "native"})`);
            } else {
              showHearthToast(isRemoteWebRuntime() ? `Static Preview · Connect local awnix to launch native ${targetId}` : `${targetId} not installed locally — using in-OS ForgeIDE`);
            }
          });
        });
      };

      const renderIdeLiveStrip = async (force = false) => {
        const sum = await fetchPlatformSummary(force);
        const awsh = (sum && sum.awsh) || {};
        const sil = (sum && sum.silicon) || {};
        const rtxUp = Boolean(sil.rtx5090 && sil.rtx5090.ok);
        const sparkUp = Boolean((sil.dgx_spark_35b && sil.dgx_spark_35b.ok) || (sil.dgx_spark_284b && sil.dgx_spark_284b.ok));
        const harnesses = Array.isArray(awsh.harnesses_installed) && awsh.harnesses_installed.length
          ? awsh.harnesses_installed.slice(0, 4).join(" · ")
          : "claude · codex · awdk";
        const isPrev = Boolean(sum && sum.preview);
        const fusionLabel = (rtxUp || sparkUp) ? "$0 Fusion LIVE" : (isPrev ? "$0 Fusion · Static Preview" : "$0 Fusion Ready");
        liveEl.innerHTML = `
          <div class="dg-telemetry-metrics">
            <span class="dg-dot ${awsh.ok ? "ok" : ""}"></span>
            <span><strong>AWSH :8362</strong> ${awsh.ok ? `${Number(awsh.active_sessions || 0)} LIVE` : (isPrev ? "PREVIEW" : "IDLE")}</span>
            <span>·</span>
            <span class="dg-dot ${(rtxUp || sparkUp) ? "ok" : "warn"}"></span>
            <span><strong>${escapeHtml(fusionLabel)}</strong></span>
            <span>·</span>
            <span>${escapeHtml(harnesses)}</span>
          </div>
          <div class="dg-telemetry-actions">
            <button type="button" class="dg-ghost-link" data-ide-launch="awcode">awcode ↗</button>
            <button type="button" class="dg-ghost-link" data-ide-launch="forge-ide">ForgeIDE ↗</button>
          </div>
        `;
        wireIdeLaunchers();
      };

      const loadIde = async () => {
        const prRes = await workspaceFetch("/api/projects", { method: "GET" });
        const prData = (prRes && prRes.data) || {};
        const wsList = Array.isArray(prData.workspaces) ? prData.workspaces : [];
        const activeSlug = wsSel.value || (prData.active_workspace && prData.active_workspace.slug) || (wsList[0] && wsList[0].slug) || "";
        if (badgeEl && activeSlug) badgeEl.textContent = `s/${activeSlug}`;
        wsSel.innerHTML = wsList.length
          ? wsList.map((w) => `<option value="${escapeHtml(w.slug)}" ${w.slug === activeSlug ? "selected" : ""}>${escapeHtml(w.name || w.slug)}</option>`).join("")
          : `<option value="">Local Scratch Workspace</option>`;
        if (activeSlug) {
          const [devR, docsR] = await Promise.all([
            workspaceFetch(`/api/projects/${encodeURIComponent(activeSlug)}/dev/overview`, { method: "GET" }),
            workspaceFetch(`/api/projects/${encodeURIComponent(activeSlug)}/docs`, { method: "GET" }),
          ]);
          const docs = (docsR && docsR.data && Array.isArray(docsR.data.docs)) ? docsR.data.docs : [];
          const repos = (devR && devR.data && Array.isArray(devR.data.repos)) ? devR.data.repos : ((prData.repos) || []);
          const items = [
            ...docs.map((d) => `<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto;cursor:pointer" data-ide-doc="${escapeHtml(d.slug || d.id || "")}"><div class="dg-row-main"><span class="dg-row-name">${escapeHtml(d.title || d.slug || "Doc")}</span><span class="dg-row-desc">${escapeHtml(d.status || "doc")}</span></div><span class="dg-row-act">Open ↵</span></div>`),
            ...repos.map((r) => `<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name">⎇ ${escapeHtml(r.name || r.slug || "repo")}</span><span class="dg-row-desc">${escapeHtml(r.path || r.default_branch || "git")}</span></div><span class="dg-row-meta">git</span></div>`),
          ];
          filesEl.innerHTML = items.join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No docs yet in ${escapeHtml(activeSlug)} — save one from the editor.</span></div>`;
          filesEl.querySelectorAll("[data-ide-doc]").forEach((b) => b.addEventListener("click", async () => {
            const ds = b.dataset.ideDoc;
            fnameEl.value = ds;
            const dRes = await workspaceFetch(`/api/projects/${encodeURIComponent(activeSlug)}/docs/${encodeURIComponent(ds)}`, { method: "GET" });
            const docObj = (dRes && dRes.data && (dRes.data.doc || dRes.data)) || {};
            editorEl.value = String(docObj.content || docObj.body || docObj.summary || "");
          }));
        } else {
          const localDocs = lsGetJson("hearth.aitheros.ideFiles", { "scratch.ts": "// AitherOS ForgeIDE Scratchpad\nexport const status = 'sovereign';\n" });
          filesEl.innerHTML = Object.keys(localDocs).map((fn) => `<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto;cursor:pointer" data-ide-local="${escapeHtml(fn)}"><span class="dg-row-name">${escapeHtml(fn)}</span><span class="dg-row-act">Edit ↵</span></div>`).join("");
          filesEl.querySelectorAll("[data-ide-local]").forEach((b) => b.addEventListener("click", () => {
            fnameEl.value = b.dataset.ideLocal;
            editorEl.value = localDocs[b.dataset.ideLocal] || "";
          }));
          if (!editorEl.value) editorEl.value = localDocs[fnameEl.value] || "";
        }
      };
      wsSel.addEventListener("change", () => loadIde());
      bodyEl.querySelector("[data-ide-refresh]").addEventListener("click", () => { renderIdeLiveStrip(true); loadIde(); });
      bodyEl.querySelector("[data-ide-save]").addEventListener("click", async () => {
        const slug = wsSel.value;
        const name = fnameEl.value.trim() || "scratch.ts";
        const content = editorEl.value;
        if (slug && (IS_EMBEDDED || isRemoteWebRuntime())) {
          await workspaceFetch(`/api/projects/${encodeURIComponent(slug)}/docs`, { method: "POST", body: JSON.stringify({ title: name, slug: name, content }) });
        } else if (!isRemoteWebRuntime()) {
          await api("/api/openaw/files", { method: "POST", body: JSON.stringify({ name, content }) });
        } else {
          const localDocs = lsGetJson("hearth.aitheros.ideFiles", {});
          localDocs[name] = content;
          lsSetJson("hearth.aitheros.ideFiles", localDocs);
        }
        showHearthToast(`Saved ${name}`);
        await loadIde();
      });
      bodyEl.querySelector("[data-ide-ai-go]").addEventListener("click", async () => {
        const q = bodyEl.querySelector("[data-ide-ai-q]").value.trim();
        if (!q) return;
        aiOutEl.textContent = "OpenCopilot thinking…";
        const fullPrompt = `${q}\n\nFile: ${fnameEl.value}\nCurrent code:\n${editorEl.value.slice(0, 2000)}`;
        let res = !isRemoteWebRuntime() ? await api("/api/openaw/chat", { method: "POST", body: JSON.stringify({ message: fullPrompt }) }) : null;
        if (!res || res.offline || res.ok === false) res = await askRemoteOrParentAi(fullPrompt, { mode: "code", needWebSearch: false });
        lastAiCode = String((res && (res.reply || res.answer)) || "No response.");
        aiOutEl.textContent = lastAiCode;
      });
      bodyEl.querySelector("[data-ide-ai-apply]").addEventListener("click", () => {
        if (lastAiCode) { editorEl.value = lastAiCode; showHearthToast("Applied AI output to editor"); }
      });
      await Promise.all([renderIdeLiveStrip(false), loadIde()]);
      return;
    }

    // ─── AitherOS: AitherShell & awnix (Engineering Dark Glass) ───
    if (winId === "terminal") {
      const sub = inOsWmState.subtabs[winId] || opts.subtab || "console";
      inOsWmState.subtabs[winId] = sub;
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip" data-sh-native-bar>
          <div class="dg-telemetry-metrics" data-sh-status>
            <span class="dg-dot"></span>
            <span>AWSH :8362 · PROBING…</span>
          </div>
          <div class="dg-telemetry-actions">
            <button type="button" class="dg-ghost-link" data-sh-launch="awnix-awsh">awnix-awsh ↗</button>
            <button type="button" class="dg-ghost-link" data-sh-launch="aither-tui">aither-tui ↗</button>
            <button type="button" class="dg-ghost-link" data-sh-launch="awnix-awdk">awnix-awdk ↗</button>
          </div>
        </div>
        <div class="win-tabs">
          <button type="button" class="win-tab-btn${sub === "console" ? " active" : ""}" data-sh-tab="console">Interactive Console &amp; aw* Bricks</button>
          <button type="button" class="win-tab-btn${sub === "kernel" ? " active" : ""}" data-sh-tab="kernel">Live Linux Kernel (awnix)</button>
        </div>
        <div data-sh-pane></div>
      `;
      bodyEl.querySelectorAll("[data-sh-launch]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const appId = btn.dataset.shLaunch;
          const r = await launchNativeApp(appId, "aitheros");
          if (r && r.ok && (r.launched || r.focused)) {
            showHearthToast(r.focused ? `Focused ${appId}` : `Launched ${appId}`);
          } else {
            showHearthToast(isRemoteWebRuntime() ? `Static Preview · Connect local awnix to launch native ${appId}` : `Could not launch ${appId} natively — console ready below`);
          }
        });
      });
      fetchPlatformSummary(false).then((sum) => {
        const stEl = bodyEl.querySelector("[data-sh-status]");
        if (!stEl || !sum) return;
        const awsh = sum.awsh || {};
        stEl.innerHTML = awsh.ok
          ? `<span class="dg-dot ok"></span><span><strong>AWSH :8362 LIVE</strong> · ${Number(awsh.active_sessions || 0)} SESSIONS</span>`
          : (sum.preview
            ? `<span class="dg-dot"></span><span>STATIC PREVIEW · CONNECT LOCAL AWNIX FOR LIVE PTY</span>`
            : `<span class="dg-dot ok"></span><span>AWSH :8362 READY</span>`);
      });
      bodyEl.querySelectorAll("[data-sh-tab]").forEach((b) => b.addEventListener("click", () => {
        inOsWmState.subtabs[winId] = b.dataset.shTab;
        mountInOsWindowContent(winId, bodyEl, badgeEl, {});
      }));
      const pane = bodyEl.querySelector("[data-sh-pane]");
      if (sub === "kernel") {
        pane.innerHTML = `
          <div class="win-row" style="justify-content:space-between">
            <small style="font-family:var(--font-mono);font-size:11px;color:var(--dg-muted)">Embedded awnix Linux runtime (openaw.org/linux?embed=1)</small>
            <button type="button" class="dg-ghost-link" data-sh-back-console>Switch to Interactive Console</button>
          </div>
          <iframe class="win-preview-frame" style="height:290px" src="https://www.openaw.org/linux?embed=1" title="awnix Linux Shell"></iframe>
        `;
        pane.querySelector("[data-sh-back-console]").addEventListener("click", () => {
          inOsWmState.subtabs[winId] = "console";
          mountInOsWindowContent(winId, bodyEl, badgeEl, {});
        });
      } else {
        const quickBricks = ["awkno", "awfind", "awgraph", "awm", "awgit", "awrise"];
        pane.innerHTML = `
          <div class="dg-brick-strip" role="group" aria-label="aw* brick quick-runner">
            <span class="homeos-eyebrow">aw* Bricks</span>
            ${quickBricks.map((bk) => `<button type="button" class="dg-brick-btn" data-brick-run="${escapeHtml(bk)}">${escapeHtml(bk)}</button>`).join("")}
          </div>
          <div class="win-console-out" data-sh-out>${escapeHtml(inOsWmState.consoleLogs.join("\n"))}</div>
          <form class="win-row" data-sh-form autocomplete="off">
            <span style="font-family:var(--font-mono);color:var(--dg-accent)">$</span>
            <input class="win-input" style="flex:1 1 auto;font-family:var(--font-mono)" data-sh-in placeholder="awkno · awfind · awgraph · awm · awgit · awrise · status · projects · fleet · mcp · clear" />
            <button type="submit" class="win-btn">Run</button>
          </form>
        `;
        const outEl = pane.querySelector("[data-sh-out]");
        const inEl = pane.querySelector("[data-sh-in]");
        const appendLog = (line) => {
          inOsWmState.consoleLogs.push(line);
          inOsWmState.consoleLogs = inOsWmState.consoleLogs.slice(-80);
          outEl.textContent = inOsWmState.consoleLogs.join("\n");
          outEl.scrollTop = outEl.scrollHeight;
        };
        pane.querySelectorAll("[data-brick-run]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const bk = btn.dataset.brickRun;
            appendLog(`$ ${bk} --info`);
            const res = await runPacksSkillsAction({ kind: "bricks", id: bk, action: "info" });
            appendLog((res && (res.detail || res.error)) || `${bk}: ready`);
          });
        });
        inEl.addEventListener("keydown", (ev) => {
          if (ev.key === "ArrowUp" && inOsWmState.cmdHistory.length) {
            inOsWmState.cmdCursor = Math.min(inOsWmState.cmdHistory.length - 1, inOsWmState.cmdCursor + 1);
            inEl.value = inOsWmState.cmdHistory[inOsWmState.cmdHistory.length - 1 - inOsWmState.cmdCursor] || "";
            ev.preventDefault();
          } else if (ev.key === "ArrowDown") {
            inOsWmState.cmdCursor = Math.max(-1, inOsWmState.cmdCursor - 1);
            inEl.value = inOsWmState.cmdCursor >= 0 ? (inOsWmState.cmdHistory[inOsWmState.cmdHistory.length - 1 - inOsWmState.cmdCursor] || "") : "";
            ev.preventDefault();
          }
        });
        pane.querySelector("[data-sh-form]").addEventListener("submit", async (ev) => {
          ev.preventDefault();
          const cmd = inEl.value.trim();
          if (!cmd) return;
          inEl.value = "";
          inOsWmState.cmdHistory.push(cmd);
          inOsWmState.cmdCursor = -1;
          appendLog(`$ ${cmd}`);
          if (cmd === "clear") {
            inOsWmState.consoleLogs = [];
            outEl.textContent = "";
            return;
          }
          const head = cmd.split(/\s+/)[0].toLowerCase();
          if (quickBricks.includes(head)) {
            const r = await runPacksSkillsAction({ kind: "bricks", id: head, action: "info" });
            appendLog((r && (r.detail || r.error)) || `${head}: ok`);
            return;
          }
          if (!isRemoteWebRuntime()) {
            const r = await api("/api/aitheros/terminal", { method: "POST", body: JSON.stringify({ command: cmd }) });
            appendLog((r && r.output) || JSON.stringify(r));
            return;
          }
          if (head === "help") {
            appendLog("Commands: awkno, awfind, awgraph, awm, awgit, awrise, help, status, projects, fleet, mcp, models, apps, tasks, docs, ask <prompt>, clear");
          } else if (head === "projects") {
            const r = await workspaceFetch("/api/projects");
            appendLog(JSON.stringify((r && r.data) || r, null, 2).slice(0, 1200));
          } else if (head === "fleet" || head === "status") {
            const r = await workspaceFetch("/api/my/fleet");
            appendLog(JSON.stringify((r && r.data) || r, null, 2).slice(0, 1200));
          } else if (head === "apps") {
            const r = await workspaceFetch("/api/store/apps");
            appendLog(JSON.stringify((r && r.data) || r, null, 2).slice(0, 1200));
          } else if (head === "mcp" || head === "tasks" || head === "docs") {
            const slug = await resolveActiveWorkspaceSlug();
            if (!slug) { appendLog("No active OpenAW workspace selected (sign in to openaw.org or run locally)."); return; }
            const ep = head === "mcp" ? `/api/workspaces/${encodeURIComponent(slug)}/mcp-servers` : `/api/projects/${encodeURIComponent(slug)}/${head}`;
            const r = await workspaceFetch(ep);
            appendLog(JSON.stringify((r && r.data) || r, null, 2).slice(0, 1200));
          } else {
            const q = head === "ask" ? cmd.slice(3).trim() : cmd;
            const r = await askRemoteOrParentAi(q, { mode: "shell", needWebSearch: false });
            appendLog((r && r.answer) || "Unable to evaluate command.");
          }
        });
      }
      return;
    }

    // ─── AitherOS: MCP Portal & awpack (Linear/Raycast Hairline Table — 6-Layer 2,568-Tool Routed Architecture) ───
    if (winId === "mcp-portal") {
      const sub = inOsWmState.subtabs[winId] || opts.subtab || "routed";
      inOsWmState.subtabs[winId] = sub;
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip" data-mp-metrics>
          <div class="dg-telemetry-metrics">
            <span><strong>336</strong> MODULES</span>
            <span>·</span>
            <span><strong>2,568</strong> TOOLS</span>
            <span>·</span>
            <span data-mp-hygiene>tool_reach 96.8% · 14 decoy_tools QUARANTINED</span>
          </div>
          <span class="dg-status-inline" data-mp-source><span class="dg-dot"></span>Probing :8182…</span>
        </div>
        <div class="win-tabs">
          <button type="button" class="win-tab-btn${sub === "routed" ? " active" : ""}" data-mp-tab="routed">Routed MCP (2,568)</button>
          <button type="button" class="win-tab-btn${sub === "packs" ? " active" : ""}" data-mp-tab="packs">awpack (37)</button>
          <button type="button" class="win-tab-btn${sub === "skills" ? " active" : ""}" data-mp-tab="skills">awskills (112)</button>
          <button type="button" class="win-tab-btn${sub === "bricks" ? " active" : ""}" data-mp-tab="bricks">aw* Bricks (102)</button>
          <button type="button" class="win-tab-btn${sub === "store" ? " active" : ""}" data-mp-tab="store">Store &amp; Agents</button>
        </div>
        <div class="win-list" data-mp-list><div class="dg-table"><div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Loading MCP Portal…</span></div></div></div>
      `;
      bodyEl.querySelectorAll("[data-mp-tab]").forEach((b) => b.addEventListener("click", () => {
        inOsWmState.subtabs[winId] = b.dataset.mpTab;
        mountInOsWindowContent(winId, bodyEl, badgeEl, {});
      }));
      const listEl = bodyEl.querySelector("[data-mp-list]");
      const hygieneEl = bodyEl.querySelector("[data-mp-hygiene]");
      const srcEl = bodyEl.querySelector("[data-mp-source]");
      const slug = await resolveActiveWorkspaceSlug();

      if (sub === "routed") {
        listEl.innerHTML = `
          <div style="display:flex;flex-direction:column;gap:10px">
            <div class="dg-envelope-strip" role="group" aria-label="Agent capability envelope filter" data-mp-envelopes>
              ${AGENT_CAPABILITY_ENVELOPES.map((env) => `<button type="button" class="dg-env-btn${bridgeCache.mcpLastAgent === env.id ? " active" : ""}" data-mp-agent="${escapeHtml(env.id)}" title="Namespaces: ${escapeHtml(env.namespaces.join(", "))}">${escapeHtml(env.label)}</button>`).join("")}
            </div>
            <form class="win-row" data-mp-search-form autocomplete="off">
              <input class="win-input" style="flex:1 1 200px" data-mp-q placeholder="2-hop search (aither_find_tools · aither_call · aither_status) across 336 modules…" />
              <select class="win-select" style="width:88px" data-mp-limit aria-label="Max returned tools (top 5-8 cap)">
                <option value="5"${bridgeCache.mcpLastLimit === 5 ? " selected" : ""}>Top 5</option>
                <option value="6"${bridgeCache.mcpLastLimit === 6 ? " selected" : ""}>Top 6</option>
                <option value="8"${bridgeCache.mcpLastLimit === 8 ? " selected" : ""}>Top 8</option>
              </select>
              <button type="submit" class="win-btn">Find Tools</button>
            </form>
            <div data-mp-delegate></div>
            <div class="dg-table" data-mp-tools></div>
            <div data-mp-exec-panel></div>
          </div>
        `;
        const toolsEl = listEl.querySelector("[data-mp-tools]");
        const delEl = listEl.querySelector("[data-mp-delegate]");
        const execEl = listEl.querySelector("[data-mp-exec-panel]");
        const qInp = listEl.querySelector("[data-mp-q]");
        const limSel = listEl.querySelector("[data-mp-limit]");

        const renderCallResult = (res, toolObj, argsObj) => {
          const trace = Array.isArray(res && res.lora_trace) ? res.lora_trace : [
            { step: 1, adapter: ":intent-slot-router", status: "ok", detail: `routed -> @${(res && res.owner_agent) || toolObj.owner_agent || "agent"}` },
            { step: 2, adapter: ":tool-reach", status: res && res.status === "validation_failed" ? "fail" : "ok", detail: res && res.repaired ? "self-repaired JSON-Schema (1 retry)" : "schema-valid aither_call" },
            { step: 3, adapter: ":ignis", status: res && res.ok ? "ok" : (res && res.status === "pending_approval" ? "pending" : "fail"), detail: res && res.ok ? "post-condition verified" : (res && res.status === "pending_approval" ? "awaiting Decision Card approval" : (res && res.error) || "post-condition failed") },
          ];
          const toll = (res && res.awtoll) || null;
          const isPending = Boolean(res && res.status === "pending_approval" && res.decision_card_id);
          const traceHtml = `<div class="dg-lora-grid">${trace.map((st) => `
            <div class="dg-lora-cell ${st.status === "ok" ? "ok" : (st.status === "pending" ? "pending" : "fail")}">
              <strong>Step ${escapeHtml(String(st.step || ""))} · ${escapeHtml(st.adapter || "")}</strong>
              <span>${escapeHtml(st.detail || st.status || "")}</span>
            </div>
          `).join("")}</div>`;
          const cardHtml = isPending ? `
            <div class="dg-decision-card" data-mcp-decision-card>
              <div class="win-row" style="justify-content:space-between">
                <strong style="font-size:12.5px;font-weight:500">Write-Gated Decision Card · <code>${escapeHtml(res.decision_card_id)}</code></strong>
                <span class="dg-access"><span class="dg-dot warn"></span>PENDING APPROVAL</span>
              </div>
              <small style="color:var(--dg-muted)">${escapeHtml((res.decision_card && res.decision_card.summary) || `Approve to replay exact validated call to ${res.tool}.`)}</small>
              <pre class="win-console-out" style="min-height:48px;max-height:120px">${escapeHtml(JSON.stringify({ tool: res.tool, arguments: argsObj }, null, 2))}</pre>
              <div class="win-row">
                <button type="button" class="win-btn" data-dc-approve>Approve &amp; Replay Exact Call</button>
                <button type="button" class="win-btn win-btn-ghost" data-dc-reject>Reject</button>
              </div>
            </div>
          ` : "";
          execEl.innerHTML = `
            <div class="homeos-panel">
              <div class="win-row" style="justify-content:space-between">
                <span class="homeos-eyebrow">3-Step LoRA Pipeline · ${escapeHtml((res && res.tool) || toolObj.name)}</span>
                <span class="dg-status-inline"><span class="dg-dot ${res && res.ok ? "ok" : (isPending ? "warn" : "fail")}"></span>${escapeHtml((res && res.status) || "done")}${toll ? ` · ${Number(toll.latency_ms || 0)}ms · ~${Number(toll.est_tokens || 0)} tok` : ""}</span>
              </div>
              ${traceHtml}
              ${cardHtml}
              <div class="win-console-out" style="min-height:80px;max-height:180px">${escapeHtml(JSON.stringify(res && (res.result || res.error || res), null, 2).slice(0, 1400))}</div>
            </div>
          `;
          if (isPending) {
            const appBtn = execEl.querySelector("[data-dc-approve]");
            const rejBtn = execEl.querySelector("[data-dc-reject]");
            if (appBtn) {
              appBtn.addEventListener("click", async () => {
                appBtn.disabled = true;
                appBtn.textContent = "Replaying…";
                const replayed = await invokeMcpTool({
                  tool: toolObj.name,
                  arguments: argsObj,
                  agent: bridgeCache.mcpLastAgent || toolObj.owner_agent || "",
                  approved: true,
                  confirm: true,
                  decision_card_id: res.decision_card_id,
                });
                renderCallResult(replayed, toolObj, argsObj);
                showHearthToast(replayed && replayed.ok ? `Replayed ${toolObj.name}` : "Replay failed");
              });
            }
            if (rejBtn) {
              rejBtn.addEventListener("click", () => {
                execEl.innerHTML = `<div class="dg-telemetry-strip">Decision Card ${escapeHtml(res.decision_card_id)} rejected — tool was NOT executed.</div>`;
                showHearthToast("Decision Card rejected");
              });
            }
          }
        };

        const openToolInvoke = (toolObj) => {
          const sampleArgs = {};
          const props = (toolObj.input_schema && toolObj.input_schema.properties) || {};
          Object.keys(props).slice(0, 3).forEach((k) => { sampleArgs[k] = ""; });
          execEl.innerHTML = `
            <div class="homeos-panel">
              <div class="win-row" style="justify-content:space-between">
                <span class="dg-row-name">Invoke ${escapeHtml(toolObj.name)}</span>
                <span class="dg-access"><span class="dg-dot ${toolObj.access === "write" ? "warn" : "ok"}"></span>${toolObj.access === "write" ? "GATE · DECISION CARD" : "READ · AUTO"}</span>
              </div>
              <textarea class="win-code-editor" style="min-height:66px" data-mp-args>${escapeHtml(JSON.stringify(sampleArgs, null, 2))}</textarea>
              <div class="win-row">
                <button type="button" class="win-btn" data-mp-call-go>${toolObj.access === "write" ? "Stage Dry-Run Decision Card" : "Execute via aither_call"}</button>
                <button type="button" class="win-btn win-btn-ghost" data-mp-call-cancel>Cancel</button>
              </div>
            </div>
          `;
          execEl.querySelector("[data-mp-call-cancel]").addEventListener("click", () => { execEl.innerHTML = ""; });
          execEl.querySelector("[data-mp-call-go]").addEventListener("click", async () => {
            let parsed = {};
            try { parsed = JSON.parse(execEl.querySelector("[data-mp-args]").value || "{}"); } catch (_) {
              showHearthToast("Invalid JSON arguments");
              return;
            }
            const callRes = await invokeMcpTool({
              tool: toolObj.name,
              arguments: parsed,
              agent: bridgeCache.mcpLastAgent || toolObj.owner_agent || "",
              hop: 1,
            });
            renderCallResult(callRes, toolObj, parsed);
          });
        };

        const runSearch = async () => {
          const lim = Math.min(8, Math.max(1, Number(limSel.value) || 6));
          bridgeCache.mcpLastLimit = lim;
          const res = await searchMcpTools({ q: qInp.value.trim(), agent: bridgeCache.mcpLastAgent, tier: "aitheros", limit: lim });
          if (badgeEl) badgeEl.textContent = `${Number(res.total_modules || 336)} mod · ${Number(res.total_tools || 2568)} tools`;
          if (srcEl) {
            const isLiveGw = res.source === "gateway_live";
            const isLocalFallback = !isLiveGw && !isRemoteWebRuntime() && !res.preview;
            const dotCls = (isLiveGw || isLocalFallback) ? "ok" : "";
            const labelTxt = isLiveGw
              ? "Gateway :8182 LIVE"
              : (isLocalFallback
                ? `Local awnix Catalog (${Number(res.total_tools || 2568).toLocaleString()} tools)`
                : "Static Preview · Connect local awnix");
            srcEl.innerHTML = `<span class="dg-dot ${dotCls}"></span>${escapeHtml(labelTxt)}`;
          }
          if (hygieneEl && res.hygiene) {
            const score = formatToolReachPct(res.hygiene.tool_reach_score);
            const decoys = Number(res.hygiene.decoy_quarantined_count || 0);
            hygieneEl.textContent = `tool_reach ${score} · ${decoys} decoy_tools QUARANTINED`;
          }
          if (res.delegate_to) {
            delEl.innerHTML = `
              <div class="dg-delegate-strip">
                <span><strong>A2A Envelope Handoff:</strong> ${escapeHtml(res.delegation_reason || `Delegate to @${res.delegate_to}`)}</span>
                <button type="button" class="dg-ghost-link" data-mp-switch-agent="${escapeHtml(res.delegate_to)}">Switch to @${escapeHtml(res.delegate_to)} ↵</button>
              </div>
            `;
            const sw = delEl.querySelector("[data-mp-switch-agent]");
            if (sw) sw.addEventListener("click", () => {
              bridgeCache.mcpLastAgent = sw.dataset.mpSwitchAgent;
              listEl.querySelectorAll("[data-mp-agent]").forEach((c) => c.classList.toggle("active", c.dataset.mpAgent === bridgeCache.mcpLastAgent));
              runSearch();
            });
          } else {
            delEl.innerHTML = "";
          }
          const tools = Array.isArray(res.tools) ? res.tools.slice(0, 8) : [];
          toolsEl.innerHTML = tools.map((t, idx) => `
            <div class="dg-row">
              <div class="dg-row-main">
                <span class="dg-row-name">${escapeHtml(t.name)}</span>
                <span class="dg-row-desc">${escapeHtml(t.description || "")}</span>
              </div>
              <span class="dg-row-meta">${escapeHtml(t.module || "mcp")}${t.owner_agent ? ` · @${escapeHtml(t.owner_agent)}` : ""}</span>
              <span class="dg-access"><span class="dg-dot ${t.access === "write" ? "warn" : "ok"}"></span>${t.access === "write" ? "GATE" : "READ"}</span>
              <button type="button" class="dg-row-act" data-mp-invoke="${idx}">${t.access === "write" ? "Stage ↵" : "Run ↵"}</button>
            </div>
          `).join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No tools matched inside this envelope — clear filter or switch agent envelope above.</span></div>`;
          toolsEl.querySelectorAll("[data-mp-invoke]").forEach((btn) => {
            btn.addEventListener("click", () => openToolInvoke(tools[Number(btn.dataset.mpInvoke)]));
          });
        };

        listEl.querySelectorAll("[data-mp-agent]").forEach((btn) => {
          btn.addEventListener("click", () => {
            bridgeCache.mcpLastAgent = btn.dataset.mpAgent || "";
            listEl.querySelectorAll("[data-mp-agent]").forEach((c) => c.classList.toggle("active", c.dataset.mpAgent === bridgeCache.mcpLastAgent));
            runSearch();
          });
        });
        listEl.querySelector("[data-mp-search-form]").addEventListener("submit", (ev) => { ev.preventDefault(); runSearch(); });
        limSel.addEventListener("change", () => runSearch());
        await runSearch();
      } else if (sub === "packs" || sub === "skills" || sub === "bricks") {
        listEl.innerHTML = `
          <form class="win-row" data-ps-form autocomplete="off">
            <input class="win-input" style="flex:1 1 auto" data-ps-q placeholder="Filter ${escapeHtml(sub)}…" />
            <button type="submit" class="win-btn">Filter</button>
          </form>
          <div class="dg-table" data-ps-items></div>
        `;
        const itemsEl = listEl.querySelector("[data-ps-items]");
        const psQ = listEl.querySelector("[data-ps-q]");
        const renderPs = async () => {
          const r = await fetchPacksSkills({ kind: sub, q: psQ.value.trim(), tier: "aitheros" });
          const arr = Array.isArray(r && r[sub]) ? r[sub] : [];
          itemsEl.innerHTML = arr.slice(0, 40).map((it) => {
            const id = it.id || it.name || "";
            const isPack = sub === "packs";
            const enabled = Boolean(it.enabled);
            const metaParts = [
              it.version ? `v${it.version}` : "",
              it.layer || "",
              it.tool_count ? `${Number(it.tool_count)} tools` : "",
            ].filter(Boolean).join(" · ");
            return `
              <div class="dg-row">
                <div class="dg-row-main">
                  <span class="dg-row-name">${escapeHtml(it.name || id)}</span>
                  <span class="dg-row-desc">${escapeHtml(it.summary || it.description || "")}</span>
                </div>
                <span class="dg-row-meta">${escapeHtml(metaParts)}</span>
                <span class="dg-access">${isPack ? `<span class="dg-dot ${enabled ? "ok" : ""}"></span>${enabled ? "ON" : "OFF"}` : ""}</span>
                <div class="win-row" style="gap:4px">
                  ${isPack ? `<button type="button" class="dg-row-act" data-ps-act="${enabled ? "disable" : "enable"}" data-ps-id="${escapeHtml(id)}">${enabled ? "Disable" : "Enable"}</button>` : ""}
                  <button type="button" class="dg-row-act" data-ps-act="info" data-ps-id="${escapeHtml(id)}">Info ↵</button>
                </div>
              </div>
            `;
          }).join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No ${escapeHtml(sub)} matched.</span></div>`;
          itemsEl.querySelectorAll("[data-ps-act]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              const res = await runPacksSkillsAction({ kind: sub, id: btn.dataset.psId, action: btn.dataset.psAct });
              showHearthToast((res && (res.detail || res.error)) || `${btn.dataset.psId}: ${btn.dataset.psAct}`);
              if (btn.dataset.psAct === "enable" || btn.dataset.psAct === "disable") renderPs();
            });
          });
        };
        listEl.querySelector("[data-ps-form]").addEventListener("submit", (ev) => { ev.preventDefault(); renderPs(); });
        await renderPs();
      } else {
        const [sr, tr] = await Promise.all([
          workspaceFetch("/api/store/apps"),
          workspaceFetch("/api/agent-portal/templates"),
        ]);
        const apps = (sr && sr.data && Array.isArray(sr.data.apps)) ? sr.data.apps : [];
        const tpl = (tr && tr.data && (tr.data.templates || tr.data.apps)) || [];
        const combined = [...apps, ...tpl];
        listEl.innerHTML = `<div class="dg-table">${combined.slice(0, 24).map((a) => `
          <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto">
            <div class="dg-row-main">
              <span class="dg-row-name">${escapeHtml(a.name || a.slug || "Item")}</span>
              <span class="dg-row-desc">${escapeHtml(a.description || a.role || "")}</span>
            </div>
            ${a.id || a.slug ? `<button type="button" class="dg-row-act" data-mp-install="${escapeHtml(a.id || a.slug || "")}">${a.installed ? "Installed" : "Install ↵"}</button>` : ""}
          </div>
        `).join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Connect OpenAW or local awnix to browse store &amp; agent templates.</span></div>`}</div>`;
        listEl.querySelectorAll("[data-mp-install]").forEach((b) => b.addEventListener("click", async () => {
          const aid = b.dataset.mpInstall;
          await workspaceFetch("/api/store/install", { method: "POST", body: JSON.stringify({ app_id: aid, workspace_id: slug || "local" }) });
          b.textContent = "Installed";
          showHearthToast(`Installed ${aid}`);
        }));
      }
      return;
    }

    // ─── AitherOS: Aither Router & awzeal (Hairline 4-Column Silicon Strip + Sovereign $0 Routing) ───
    if (winId === "router") {
      const sub = inOsWmState.subtabs[winId] || opts.subtab || "playground";
      inOsWmState.subtabs[winId] = sub;
      bodyEl.innerHTML = `
        <div class="dg-silicon-strip" data-rt-silicon>
          <div class="dg-silicon-cell"><span class="dg-silicon-label">Probing silicon…</span><span class="dg-silicon-sub">RTX 5090 (:8126) · DGX Spark (:8124/:8131)</span></div>
        </div>
        <div class="dg-telemetry-strip" data-rt-routing>
          <div class="dg-telemetry-metrics">
            <span>SOVEREIGN $0 ROUTING</span>
            <div class="dg-envelope-strip" style="border-bottom:none">
              <button type="button" class="dg-env-btn" data-rt-mode="local_only">Local Only ($0)</button>
              <button type="button" class="dg-env-btn active" data-rt-mode="local_first">Local First</button>
              <button type="button" class="dg-env-btn" data-rt-mode="hybrid_fusion">Hybrid Fusion</button>
            </div>
          </div>
          <button type="button" class="dg-ghost-link" data-rt-refresh>↻ Refresh Silicon</button>
        </div>
        <div class="win-tabs">
          <button type="button" class="win-tab-btn${sub === "playground" ? " active" : ""}" data-rt-tab="playground">Inference Playground</button>
          <button type="button" class="win-tab-btn${sub === "fleet" ? " active" : ""}" data-rt-tab="fleet">Model Fleet &amp; Swarms</button>
          <button type="button" class="win-tab-btn${sub === "bench" ? " active" : ""}" data-rt-tab="bench">AitherBench Silicon</button>
        </div>
        <div data-rt-pane></div>
      `;
      const silEl = bodyEl.querySelector("[data-rt-silicon]");
      const renderSilicon = async (force = false) => {
        const sum = await fetchPlatformSummary(force);
        const sil = (sum && sum.silicon) || {};
        const lanes = [
          { key: "rtx5090", label: "RTX 5090 (:8126)", d: sil.rtx5090 || {} },
          { key: "dgx_spark_35b", label: "DGX Spark 35B (:8124)", d: sil.dgx_spark_35b || {} },
          { key: "dgx_spark_284b", label: "DGX Spark 284B (:8131)", d: sil.dgx_spark_284b || {} },
          { key: "onyx_zero_local", label: "Onyx Zero Local", d: sil.onyx_zero_local || {} },
        ];
        silEl.innerHTML = lanes.map(({ label, d }) => `
          <div class="dg-silicon-cell">
            <div class="dg-silicon-label">
              <span>${escapeHtml(label)}</span>
              <span class="dg-dot ${d.ok ? "ok" : ""}" title="${d.ok ? "LIVE · $0" : (sum.preview ? "Preview" : "Idle")}"></span>
            </div>
            <span class="dg-silicon-sub">${d.ok ? "LIVE $0 · " : (sum.preview ? "PREVIEW · " : "IDLE · ")}${escapeHtml(d.model || d.gpu_name || "AitherZeal")}${d.active_slots ? ` · ${Number(d.active_slots)} slots` : ""}</span>
          </div>
        `).join("");
      };
      bodyEl.querySelector("[data-rt-refresh]").addEventListener("click", () => renderSilicon(true));
      bodyEl.querySelectorAll("[data-rt-mode]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const mode = btn.dataset.rtMode;
          bodyEl.querySelectorAll("[data-rt-mode]").forEach((b) => b.classList.toggle("active", b.dataset.rtMode === mode));
          if (!isRemoteWebRuntime()) {
            const r = await api("/api/backends/switch", { method: "POST", body: JSON.stringify({ routing_mode: mode }) });
            showHearthToast(r && r.ok ? `Routing posture -> ${mode}` : ((r && r.error) || `Switched to ${mode}`));
          } else {
            showHearthToast(`Routing mode: ${mode} (Static Preview)`);
          }
        });
      });
      bodyEl.querySelectorAll("[data-rt-tab]").forEach((b) => b.addEventListener("click", () => {
        inOsWmState.subtabs[winId] = b.dataset.rtTab;
        mountInOsWindowContent(winId, bodyEl, badgeEl, {});
      }));
      renderSilicon(false);
      const pane = bodyEl.querySelector("[data-rt-pane]");
      if (sub === "playground") {
        pane.innerHTML = `
          <div class="win-row" style="justify-content:space-between">
            <select class="win-select" style="max-width:240px" data-rt-model>
              <option value="aitherzeal-35b">AitherZeal-35B ($0 Local)</option>
              <option value="aitherapex-284b">AitherApex-284B (Spark)</option>
              <option value="openaw-auto">OpenAW Sovereign Router</option>
            </select>
            <span class="dg-status-inline" data-rt-lat><span class="dg-dot ok"></span>Ready · $0.00</span>
          </div>
          <textarea class="win-textarea" rows="3" data-rt-prompt placeholder="Run a live prompt against Aither Router / awzeal / OpenAW…"></textarea>
          <div class="win-row"><button type="button" class="win-btn" data-rt-run>Run Inference</button></div>
          <div class="win-console-out" data-rt-out>Model output will appear here with latency metrics.</div>
        `;
        pane.querySelector("[data-rt-run]").addEventListener("click", async () => {
          const pTxt = pane.querySelector("[data-rt-prompt]").value.trim();
          const mod = pane.querySelector("[data-rt-model]").value;
          if (!pTxt) return;
          const out = pane.querySelector("[data-rt-out]");
          const lat = pane.querySelector("[data-rt-lat]");
          out.textContent = `Running ${mod}…`;
          const t0 = performance.now();
          let res = !isRemoteWebRuntime() ? await api("/api/openaw/chat", { method: "POST", body: JSON.stringify({ message: pTxt, model: mod }) }) : null;
          if (!res || res.offline || res.ok === false) res = await askRemoteOrParentAi(pTxt, { mode: "infer", needWebSearch: false });
          const ms = Math.round(performance.now() - t0);
          lat.innerHTML = `<span class="dg-dot ok"></span>${ms} ms · $0.00`;
          out.textContent = String((res && (res.reply || res.answer)) || "No response.");
        });
      } else if (sub === "fleet") {
        const [fl, bk] = await Promise.all([
          workspaceFetch("/api/my/fleet"),
          !isRemoteWebRuntime() ? api("/api/backends") : Promise.resolve(null),
        ]);
        const nodes = (fl && fl.data && (fl.data.nodes || fl.data.servers)) || [];
        const bks = (bk && bk.backends) || [];
        pane.innerHTML = `<div class="dg-table">${
          [...bks.map((b) => `<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name">${escapeHtml(b.id || b.name)}</span><span class="dg-row-desc">${escapeHtml(b.model || "")}</span></div><span class="dg-access"><span class="dg-dot ok"></span>${escapeHtml(b.status || "ready")}</span></div>`),
           ...nodes.map((n) => `<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name">${escapeHtml(n.hostname || n.name || "Node")}</span></div><span class="dg-access"><span class="dg-dot ok"></span>${escapeHtml(n.status || "online")}</span></div>`)].join("")
          || `<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name">RTX 5090 · DGX Spark · OpenAW Router</span><span class="dg-row-desc">$0 Sovereign local-first pool ready.</span></div></div>`
        }</div>`;
      } else {
        pane.innerHTML = `<div class="dg-table">
          <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name">RTX 5090 (awzeal CUDA · batch=1)</span><span class="dg-row-desc">AitherZeal-35B QAT</span></div><span class="dg-row-meta">174.4 tok/s</span></div>
          <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name">DGX Spark (Cluster Mesh · batch=1)</span><span class="dg-row-desc">AitherZeal-35B-Engineer / AitherApex-284B</span></div><span class="dg-row-meta">121.1 tok/s</span></div>
          <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><div class="dg-row-main"><span class="dg-row-name">2× H100 Fleet Node (batch=1)</span><span class="dg-row-desc">1.04M ctx 3FS Tiered KV (7.76×)</span></div><span class="dg-row-meta">68.9 tok/s</span></div>
        </div>`;
      }
      return;
    }

    // ─── AitherOS: AitherMicroSec & awseal (Live :8240 Status + Native Launchers) ───
    if (winId === "microsec") {
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip" data-ms-live>
          <div class="dg-telemetry-metrics" data-ms-status>
            <span class="dg-dot"></span>
            <span>MICROSEC :8240 · PROBING…</span>
          </div>
          <div class="dg-telemetry-actions">
            <button type="button" class="dg-ghost-link" data-ms-launch="aither-microsec">aither-microsec ↗</button>
            <button type="button" class="dg-ghost-link" data-ms-launch="aither-decisions">aither-decisions ↗</button>
          </div>
        </div>
        <div class="homeos-panel">
          <span class="homeos-eyebrow">AitherMicroSec Payload &amp; URL Triage · awseal Receipt</span>
          <textarea class="win-code-editor" style="min-height:110px" data-ms-in placeholder="Paste a URL, JSON config, HTTP header, or code snippet to audit for SSRF, secret leaks, and injection sinks…"></textarea>
          <div class="win-row">
            <button type="button" class="win-btn" data-ms-scan>Run MicroSec Scan</button>
            <button type="button" class="win-btn win-btn-ghost" data-ms-ai>AI Security Review</button>
          </div>
          <div class="win-console-out" data-ms-out>MicroSec scanner ready (zero-libc deterministic rules + awseal SHA-256 verification).</div>
        </div>
      `;
      bodyEl.querySelectorAll("[data-ms-launch]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const appId = btn.dataset.msLaunch;
          const r = await launchNativeApp(appId, "aitheros");
          if (r && r.ok && (r.launched || r.focused)) {
            showHearthToast(r.focused ? `Focused ${appId}` : `Launched ${appId}`);
          } else {
            showHearthToast(isRemoteWebRuntime() ? `Static Preview · Connect local awnix to launch native ${appId}` : `${appId} unavailable natively — triage active below`);
          }
        });
      });
      fetchPlatformSummary(false).then((sum) => {
        const stEl = bodyEl.querySelector("[data-ms-status]");
        if (!stEl || !sum) return;
        const ms = sum.microsec || {};
        const adv = Number(ms.advisory_count || 0);
        stEl.innerHTML = ms.ok
          ? `<span class="dg-dot ok"></span><span><strong>MICROSEC :8240 LIVE</strong> · ${adv} ADVISORIES · ZERO-LIBC ELF/WASM</span>`
          : (sum.preview
            ? `<span class="dg-dot"></span><span>MICROSEC :8240 · STATIC PREVIEW (${adv} ADVISORIES)</span>`
            : `<span class="dg-dot ok"></span><span>MICROSEC :8240 READY</span>`);
      });
      const outEl = bodyEl.querySelector("[data-ms-out]");
      bodyEl.querySelector("[data-ms-scan]").addEventListener("click", async () => {
        const payload = bodyEl.querySelector("[data-ms-in]").value.trim();
        if (!payload) return;
        if (!isRemoteWebRuntime()) {
          const r = await api("/api/aitheros/microsec", { method: "POST", body: JSON.stringify({ payload }) });
          outEl.textContent = JSON.stringify(r, null, 2);
          return;
        }
        const findings = [];
        if (/(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._-]{20,})/.test(payload)) findings.push("HIGH: Potential secret/API token exposure");
        if (/(?:169\.254\.169\.254|http:\/\/100\.64\.[a-zA-Z]|file:\/\/|gopher:\/\/)/i.test(payload)) findings.push("HIGH: SSRF / unsafe URL / CIDR host bypass");
        if (/(?:innerHTML\s*=|eval\(|dangerouslySetInnerHTML|<script\b)/i.test(payload)) findings.push("MEDIUM: Dynamic XSS / code evaluation sink");
        outEl.textContent = JSON.stringify({ ok: true, engine: "AitherMicroSec + awseal", risk: findings.length ? "FINDINGS" : "CLEAN", findings }, null, 2);
      });
      bodyEl.querySelector("[data-ms-ai]").addEventListener("click", async () => {
        const payload = bodyEl.querySelector("[data-ms-in]").value.trim();
        if (!payload) return;
        outEl.textContent = "Running AI security triage…";
        const r = await askRemoteOrParentAi(`Perform a concise security audit on this payload/code:\n${payload.slice(0, 2500)}`, { mode: "security", needWebSearch: false });
        outEl.textContent = (r && r.answer) || "Audit complete.";
      });
      return;
    }

    // ─── AitherOS: Build App · Repos & Strata (Single-column <820px split + Native Launchers) ───
    if (winId === "build-app") {
      const sub = inOsWmState.subtabs[winId] || opts.subtab || "build";
      inOsWmState.subtabs[winId] = sub;
      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip">
          <div class="dg-telemetry-metrics">
            <span>NATIVE WORKSPACES &amp; STRATA MESH</span>
          </div>
          <div class="dg-telemetry-actions">
            <button type="button" class="dg-ghost-link" data-ba-launch="awnix-strata-files">awnix-strata-files ↗</button>
            <button type="button" class="dg-ghost-link" data-ba-launch="awbeam">awbeam ↗</button>
            <button type="button" class="dg-ghost-link" data-ba-launch="awdive">awdive ↗</button>
          </div>
        </div>
        <div class="win-row" style="justify-content:space-between">
          <div class="win-tabs" style="flex:1 1 auto">
            <button type="button" class="win-tab-btn${sub === "build" ? " active" : ""}" data-ba-tab="build">Build App (WFP)</button>
            <button type="button" class="win-tab-btn${sub === "repos" ? " active" : ""}" data-ba-tab="repos">Repos &amp; PRs</button>
            <button type="button" class="win-tab-btn${sub === "docs" ? " active" : ""}" data-ba-tab="docs">Docs &amp; Strata</button>
          </div>
          <div class="win-row">
            <button type="button" class="dg-ghost-link" data-spawn-child="terminal">&gt;_ Shell</button>
            <button type="button" class="dg-ghost-link" data-spawn-child="mcp-portal">MCP</button>
          </div>
        </div>
        <div data-ba-pane></div>
      `;
      bodyEl.querySelectorAll("[data-ba-launch]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const appId = btn.dataset.baLaunch;
          const r = await launchNativeApp(appId, "aitheros");
          if (r && r.ok && (r.launched || r.focused)) {
            showHearthToast(r.focused ? `Focused ${appId}` : `Launched ${appId}`);
          } else {
            showHearthToast(isRemoteWebRuntime() ? `Static Preview · Connect local awnix to launch native ${appId}` : `Could not launch ${appId} natively`);
          }
        });
      });
      bodyEl.querySelectorAll("[data-ba-tab]").forEach((b) => b.addEventListener("click", () => {
        inOsWmState.subtabs[winId] = b.dataset.baTab;
        mountInOsWindowContent(winId, bodyEl, badgeEl, {});
      }));
      const pane = bodyEl.querySelector("[data-ba-pane]");
      const slug = await resolveActiveWorkspaceSlug();
      if (sub === "build") {
        pane.innerHTML = `
          <div class="win-row">
            <input class="win-input" style="flex:1 1 auto" data-ba-prompt placeholder="Describe an interactive web app to generate &amp; preview inside AitherOS…" />
            <button type="button" class="win-btn" data-ba-gen>Generate App</button>
            <button type="button" class="win-btn win-btn-ghost" data-ba-deploy>Save / Deploy</button>
          </div>
          <div class="win-split">
            <div class="homeos-panel">
              <span class="homeos-eyebrow">App Source</span>
              <textarea class="win-code-editor" data-ba-src><!doctype html><html><body style="background:#07080b;color:#e4e8f0;font-family:sans-serif;padding:20px"><h2>AitherOS App Preview</h2><p>Edit code or generate an app above to live-preview right here.</p></body></html></textarea>
            </div>
            <div class="homeos-panel">
              <span class="homeos-eyebrow">Live Sandboxed Preview</span>
              <iframe class="win-preview-frame" sandbox="allow-scripts" data-ba-frame${opts.previewUrl ? ` src="${escapeHtml(opts.previewUrl)}"` : ""}></iframe>
            </div>
          </div>
        `;
        const srcEl = pane.querySelector("[data-ba-src]");
        const frameEl = pane.querySelector("[data-ba-frame]");
        const syncFrame = () => { if (!opts.previewUrl) frameEl.srcdoc = srcEl.value; };
        if (!opts.previewUrl) syncFrame();
        srcEl.addEventListener("input", () => { opts.previewUrl = ""; frameEl.srcdoc = srcEl.value; });
        pane.querySelector("[data-ba-gen]").addEventListener("click", async () => {
          const p = pane.querySelector("[data-ba-prompt]").value.trim();
          if (!p) return;
          showHearthToast("Generating interactive app…");
          const aiRes = await askRemoteOrParentAi(`Return a complete single-file HTML/CSS/JS interactive app in a \`\`\`html code block for: ${p}`, { mode: "build", needWebSearch: false });
          const raw = String((aiRes && aiRes.answer) || "");
          const m = raw.match(/```html\s*([\s\S]*?)```/i);
          srcEl.value = m ? m[1].trim() : `<!doctype html><html><body style="background:#07080b;color:#e4e8f0;font-family:sans-serif;padding:18px"><h2 style="color:#38bdf8">${escapeHtml(p)}</h2><pre style="white-space:pre-wrap">${escapeHtml(raw || "Interactive prototype ready.")}</pre></body></html>`;
          frameEl.srcdoc = srcEl.value;
        });
        pane.querySelector("[data-ba-deploy]").addEventListener("click", async () => {
          const title = pane.querySelector("[data-ba-prompt]").value.trim() || "aither-app";
          if (!isRemoteWebRuntime()) {
            await api("/api/openaw/files", { method: "POST", body: JSON.stringify({ name: `${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.html`, content: srcEl.value }) });
          } else {
            lsSetJson("hearth.aitheros.builtApp", { title, html: srcEl.value });
          }
          showHearthToast("App source saved in workspace");
        });
      } else if (sub === "repos") {
        let repoItems = [];
        if (slug) {
          const [gh, av, dv] = await Promise.all([
            workspaceFetch(`/api/projects/${encodeURIComponent(slug)}/github/overview`),
            workspaceFetch(`/api/projects/${encodeURIComponent(slug)}/github/available-repos`),
            workspaceFetch(`/api/projects/${encodeURIComponent(slug)}/dev/workspaces`),
          ]);
          const repos = (gh && gh.data && gh.data.repos) || (av && av.data && av.data.repos) || [];
          const wss = (dv && dv.data && dv.data.workspaces) || [];
          repoItems = [
            ...repos.map((r) => ({ kind: "repo", title: r.full_name || r.name || "Repo", meta: `branch: ${r.default_branch || "main"}`, detail: r.description || r.html_url || "GitHub repository" })),
            ...wss.map((w) => ({ kind: "workspace", title: w.name || w.id || "Dev Workspace", meta: w.status || "ready", detail: w.image || "Isolated workspace container" })),
          ];
        } else {
          const pr = await workspaceFetch("/api/projects");
          const repos = (pr && pr.data && pr.data.repos) || [];
          repoItems = repos.map((r) => ({ kind: "repo", title: r.name || r.slug, meta: "local git", detail: r.path || "Local repository" }));
        }
        pane.innerHTML = `<div class="dg-table">${repoItems.map((it, idx) => `<div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto auto;cursor:pointer" data-rp-drill="${idx}"><div class="dg-row-main"><span class="dg-row-name">${it.kind === "workspace" ? "▣" : "⎇"} ${escapeHtml(it.title)}</span><span class="dg-row-desc">${escapeHtml(it.detail)}</span></div><span class="dg-row-meta">${escapeHtml(it.meta)}</span><span class="dg-row-act">Inspect ↵</span></div>`).join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No connected repos found yet.</span></div>`}</div>`;
        pane.querySelectorAll("[data-rp-drill]").forEach((btn) => btn.addEventListener("click", () => {
          const it = repoItems[Number(btn.dataset.rpDrill)];
          if (!it) return;
          openHearthModal({
            title: it.title,
            subtitle: it.meta,
            detailHtml: `<div class="win-list-item"><span>${escapeHtml(it.detail)}</span></div>`,
            actions: [
              { label: "Open in ForgeIDE", onClick: () => openDevAppInOs("opencopilot") },
              { label: "Open >_ Shell", onClick: () => openDevAppInOs("terminal") },
            ],
          });
        }));
      } else {
        const docsR = slug ? await workspaceFetch(`/api/projects/${encodeURIComponent(slug)}/docs`) : await api("/api/openaw/notes");
        const docs = (docsR && docsR.data && docsR.data.docs) || (docsR && docsR.notes) || [];
        pane.innerHTML = `<div class="dg-table">${docs.map((d) => `<div class="dg-row" style="grid-template-columns:1fr"><div class="dg-row-main"><span class="dg-row-name">${escapeHtml(d.title || d.slug || "Doc")}</span><span class="dg-row-desc">${escapeHtml(d.summary || d.content || "")}</span></div></div>`).join("") || `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No workspace docs yet.</span></div>`}</div>`;
      }
      return;
    }

    // ─── Hearth Settings · Upgrade Edition / Unlock OS (HomeOS -> AitherOS -> UprizeOS -> FAIRIES) ───
    if (winId === "edition-upgrade") {
      const SHOP_BASE_URL = "https://aitherium.com/shop";
      const FALLBACK_LADDER = [
        {
          tier: "hearth",
          os_tier: "homeos",
          stage: 1,
          glyph: "✿",
          label: "HomeOS",
          short_headline: "Hearth, Family & Local AitherSearch",
          summary: "Calm, zero-clutter family desktop with Hearth spaces and 100% local $0 AitherSearch.",
          highlights: [
            "Warm Hearth desktop & everyday life spaces",
            "100% private local AitherSearch ($0 offline)",
            "Zero developer, business, or cluster clutter",
          ],
          accent: "#F5A642",
          needs_bootc_rebase: false,
          target_image: "ghcr.io/aitherium/awnix-homeos:stable",
          required_tier: "free",
          entitled: true,
          pricing: {
            tier: "hearth",
            os_tier: "homeos",
            label: "HomeOS",
            license_tier: "free",
            monthly_usd: 0,
            outright_usd: 0,
            renewal_yr_usd: 0,
            unit: "forever",
            free_forever: true,
            step_up_credit: true,
            zero_bricking: true,
            monthly_label: "$0 Free Forever",
            outright_label: "$0 Free Forever",
            outright_note: "Free forever · source-available · zero account required · always unlocked",
            monthly_sku: "",
            outright_sku: "",
            checkout_url: "https://aitherium.com/download",
            outright_checkout_url: "https://aitherium.com/download",
          },
        },
        {
          tier: "aitheros",
          os_tier: "aitheros",
          stage: 2,
          glyph: "◈",
          label: "AitherOS",
          short_headline: "Personal AI, OpenCopilot & awcode",
          summary: "Unlocks Sovereign AI Workstation with OpenCopilot, awcode, AitherShell & MCP Portal.",
          highlights: [
            "Personal AI Workstation with OpenCopilot & awcode",
            "AitherShell, MCP Portal, Router & local coding models",
            "Keeps all your HomeOS spaces, files & settings intact",
          ],
          accent: "#38BDF8",
          needs_bootc_rebase: false,
          target_image: "ghcr.io/aitherium/awnix-homeos:stable",
          required_tier: "standard",
          entitled: false,
          pricing: {
            tier: "aitheros",
            os_tier: "aitheros",
            label: "AitherOS",
            license_tier: "standard",
            monthly_usd: 29,
            outright_usd: 249,
            renewal_yr_usd: 79,
            unit: "per node",
            free_forever: false,
            step_up_credit: true,
            zero_bricking: true,
            monthly_label: "$29/mo",
            outright_label: "$249 outright",
            outright_note: "Perpetual + 1 yr signed updates · optional $79/yr renewal · 100% step-up credit",
            monthly_sku: "os_aitheros_monthly",
            outright_sku: "os_aitheros_outright",
            checkout_url: "https://aitherium.com/shop?sku=os_aitheros_monthly",
            outright_checkout_url: "https://aitherium.com/shop?sku=os_aitheros_outright",
          },
        },
        {
          tier: "uprizeos",
          os_tier: "uprizeos",
          stage: 3,
          glyph: "▲",
          label: "UprizeOS",
          short_headline: "Hydra Business Suite & A2A Ops",
          summary: "Unlocks Hydra Business Suite, a30.sh 5-specialist workforce & Unified Server Manager.",
          highlights: [
            "10-Headed OccupySaaS Hydra Business Suite & A2A Ops",
            "a30.sh 5-specialist workforce (Plutus, Themis, Lyra, Hera, Vera · Aitherium sign-in)",
            "ZeroAuthy Domain Controller, Caddy Ingress & Server Manager",
          ],
          accent: "#34D399",
          needs_bootc_rebase: false,
          target_image: "ghcr.io/aitherium/awnix-homeos:stable",
          required_tier: "professional",
          entitled: false,
          pricing: {
            tier: "uprizeos",
            os_tier: "uprizeos",
            label: "UprizeOS",
            license_tier: "professional",
            monthly_usd: 99,
            outright_usd: 999,
            renewal_yr_usd: 299,
            unit: "per node · unlimited seats",
            free_forever: false,
            step_up_credit: true,
            zero_bricking: true,
            monthly_label: "$99/mo",
            outright_label: "$999 outright",
            outright_note: "Per node, unlimited team seats · perpetual + 1 yr signed updates · optional $299/yr renewal",
            monthly_sku: "os_uprizeos_monthly",
            outright_sku: "os_uprizeos_outright",
            checkout_url: "https://aitherium.com/shop?sku=os_uprizeos_monthly",
            outright_checkout_url: "https://aitherium.com/shop?sku=os_uprizeos_outright",
          },
        },
        {
          tier: "fairies",
          os_tier: "fairies",
          stage: 4,
          glyph: "✦",
          label: "FAIRIES",
          short_headline: "Full Unlocked Neural & Spatial Suite",
          summary: "Unlocks Spatial OS, NeuralNet Universe, Beadspace, awzeal-3fs KV & /hpc GPU Cluster.",
          highlights: [
            "Full unlocked NeuralNet Universe, Beadspace & Spatial OS",
            "Multi-node GPU Cluster OS, awboot PXE & /hpc Topology",
            "awzeal-3fs tiered KV, MoLoRA training & Swarm100K",
          ],
          accent: "#E8B04A",
          needs_bootc_rebase: false,
          target_image: "ghcr.io/aitherium/awnix-homeos:stable",
          required_tier: "sovereign",
          entitled: false,
          pricing: {
            tier: "fairies",
            os_tier: "fairies",
            label: "FAIRIES",
            license_tier: "sovereign",
            monthly_usd: 499,
            fleet_monthly_usd: 799,
            outright_usd: 2999,
            renewal_yr_usd: 799,
            unit: "up to 4 GPU nodes · $2,999/node outright",
            free_forever: false,
            step_up_credit: true,
            zero_bricking: true,
            monthly_label: "$499/mo",
            fleet_monthly_label: "$799/mo fleet",
            outright_label: "$2,999 outright",
            outright_note: "Per node · Enterprise Multi-Node PO · optional $799/yr renewal · 100% step-up credit",
            monthly_sku: "os_fairies_monthly",
            outright_sku: "os_fairies_outright",
            checkout_url: "https://aitherium.com/shop?sku=os_fairies_monthly",
            outright_checkout_url: "https://aitherium.com/shop?sku=os_fairies_outright",
          },
        },
      ];

      let billingCycle = "monthly"; // "monthly" | "outright"
      let signInOpen = false;
      let signInFocusLabel = "";

      const pricingForTier = (item, payloadPricing) => {
        const fb = FALLBACK_LADDER.find((x) => x.tier === item.tier);
        return (
          (item && item.pricing)
          || (payloadPricing && payloadPricing[item.tier])
          || (fb && fb.pricing)
          || {}
        );
      };

      const checkoutUrlFor = (item, pricing) => {
        const p = pricing || {};
        if (billingCycle === "outright") {
          return item.outright_checkout_url || p.outright_checkout_url || item.checkout_url || p.checkout_url || SHOP_BASE_URL;
        }
        return item.checkout_url || p.checkout_url || SHOP_BASE_URL;
      };

      const openCheckoutUrl = (url) => {
        const safeUrl = /^https:\/\/(aitherium\.com|github\.com\/Aitherium)\//i.test(String(url || ""))
          ? String(url)
          : SHOP_BASE_URL;
        try {
          window.open(safeUrl, "_blank", "noopener,noreferrer");
        } catch (_) {}
      };

      const renderEditionUpgradeView = (payload, statusReceipt = null, busyTarget = "") => {
        const activeTier = String((payload && payload.active_tier) || activeWmShell() || "hearth").toLowerCase();
        const edition = (payload && payload.edition) || {};
        const upState = (payload && payload.upgrade_state) || {};
        const payloadPricing = (payload && payload.pricing) || {};
        const licenseInfo = (payload && payload.license) || {};
        const signinCmd = String((payload && payload.signin_cmd) || "adk login");
        const rawLadder = (payload && Array.isArray(payload.upgrade_ladder) && payload.upgrade_ladder.length)
          ? payload.upgrade_ladder
          : FALLBACK_LADDER.map((item, idx) => {
              const order = ["hearth", "aitheros", "uprizeos", "fairies"];
              const curIdx = Math.max(0, order.indexOf(activeTier));
              const rel = idx === curIdx ? "current" : (idx > curIdx ? "upgrade" : (item.tier === "hearth" ? "rollback" : "downgrade"));
              const isEntitled = item.tier === "hearth" || idx <= curIdx;
              return {
                ...item,
                current: idx === curIdx,
                unlocked: idx <= curIdx,
                entitled: isEntitled,
                entitlement_required: !isEntitled,
                relation: rel,
                cta: idx === curIdx
                  ? "Current Edition"
                  : (item.tier === "hearth"
                    ? "Return to HomeOS"
                    : (isEntitled ? `Unlock & Switch to ${item.label}` : `Upgrade on AitherShop`)),
              };
            });
        const activeEntry = rawLadder.find((x) => x.tier === activeTier) || rawLadder[0];
        const isPureHomeImage = Boolean(edition.is_pure_homeos);
        if (badgeEl) badgeEl.textContent = `${activeEntry.label.toUpperCase()} · TIER ${activeEntry.stage}`;
        if (dom.ccEditionPill) {
          dom.ccEditionPill.textContent = `${activeEntry.glyph} ${activeEntry.label}`;
        }

        const licState = String(licenseInfo.license_state || licenseInfo.state || "unlicensed").toLowerCase();
        const licTier = String(licenseInfo.active_license_tier || licenseInfo.active_tier || "free").toLowerCase();
        const graceDays = Number(licenseInfo.grace_days_remaining || 0);
        const graceUntil = String(licenseInfo.grace_until || "");
        let licBadgeText = "HomeOS $0 Free Floor";
        let licBadgeClass = "";
        if (licState === "valid" && licTier !== "free") {
          licBadgeText = `✓ Licensed · ${licTier.toUpperCase()}`;
          licBadgeClass = " is-licensed";
        } else if (licState === "grace") {
          licBadgeText = `⚠ Grace Period · ${graceDays > 0 ? `${graceDays}d left` : "Renew soon"}`;
          licBadgeClass = " is-grace";
        } else if (licState === "lapsed" || licState === "expired") {
          licBadgeText = "License Lapsed · HomeOS Floor Active";
          licBadgeClass = " is-warn";
        } else if (licState === "revoked") {
          licBadgeText = "License Revoked · HomeOS Floor Active";
          licBadgeClass = " is-warn";
        }

        const effectiveReboot = Boolean(
          (statusReceipt && statusReceipt.reboot_required)
          || upState.reboot_required
        );
        const effectiveStagedImage = String(
          (statusReceipt && statusReceipt.bootc_staged_image)
          || upState.bootc_staged_image
          || ""
        );
        const effectiveManualCmd = String(
          (statusReceipt && statusReceipt.manual_command)
          || upState.manual_command
          || ""
        );

        const cardsHtml = rawLadder.map((item) => {
          const isCur = Boolean(item.current || item.tier === activeTier);
          const isFree = item.tier === "hearth";
          const isEntitled = isFree || item.entitled === true;
          const isBusy = busyTarget === item.tier;
          const p = pricingForTier(item, payloadPricing);
          const checkoutUrl = checkoutUrlFor(item, p);

          let statusLabel = `Tier ${item.stage}`;
          let stageCls = "";
          if (isCur) {
            statusLabel = "Current Edition";
          } else if (isFree) {
            statusLabel = "$0 Free Forever";
            stageCls = " is-licensed";
          } else if (isEntitled && String(item.license_state || "").toLowerCase() === "grace") {
            statusLabel = "⚠ Grace Period";
            stageCls = " is-locked";
          } else if (isEntitled) {
            statusLabel = "✓ Licensed";
            stageCls = " is-licensed";
          } else {
            statusLabel = "License Required";
            stageCls = " is-locked";
          }

          let priceMain = "$0 Free Forever";
          let priceAlt = "Zero account required · always unlocked";
          if (!isFree) {
            if (billingCycle === "outright") {
              priceMain = p.outright_label || `$${p.outright_usd || 0} outright`;
              const renewPart = p.renewal_yr_usd ? ` · optional $${p.renewal_yr_usd}/yr renewal` : "";
              const seatPart = item.tier === "uprizeos"
                ? "Unlimited seats/node"
                : (item.tier === "fairies" ? "Per node · Enterprise PO" : "Perpetual + 1 yr updates");
              priceAlt = `${seatPart}${renewPart} · or ${p.monthly_label || ""}`;
            } else {
              priceMain = p.monthly_label || `$${p.monthly_usd || 0}/mo`;
              if (item.tier === "fairies" && p.fleet_monthly_label) {
                priceMain = `${priceMain} · ${p.fleet_monthly_label}`;
              }
              const unitNote = item.tier === "uprizeos"
                ? "Unlimited seats/node"
                : (item.tier === "fairies" ? "Up to 4 GPU nodes" : "Per node");
              priceAlt = `${unitNote} · or ${p.outright_label || ""}`;
            }
          }

          const rebaseHint = (!isCur && item.needs_bootc_rebase)
            ? `<span class="edition-rebase-tag">${isEntitled ? "Shell unlocks immediately · stages OS image" : "100% step-up credit · zero reinstall"}</span>`
            : `<span class="dg-row-desc">${isCur ? "All user files & spaces preserved" : (isFree ? "Instant lossless return anytime" : "Instant in-place switch")}</span>`;

          let actionButtonsHtml = "";
          if (isCur) {
            actionButtonsHtml = `<button type="button" class="win-btn" data-edition-activate="${escapeHtml(item.tier)}" disabled>✓ Active Edition</button>`;
          } else if (isEntitled) {
            const btnLabel = isBusy
              ? `Activating ${item.label}…`
              : (isFree ? "✿ Return to HomeOS" : "Unlock & Switch →");
            actionButtonsHtml = `
              <button type="button" class="dg-ghost-link" data-edition-plan="${escapeHtml(item.tier)}"${busyTarget ? " disabled" : ""}>Plan</button>
              <button type="button" class="drawer-primary-btn" data-edition-activate="${escapeHtml(item.tier)}"${busyTarget ? " disabled" : ""}>${escapeHtml(btnLabel)}</button>
            `;
          } else {
            actionButtonsHtml = `
              <button type="button" class="dg-ghost-link" data-edition-signin="${escapeHtml(item.label)}"${busyTarget ? " disabled" : ""}>Already licensed? Sign in with Aitherium</button>
              <button type="button" class="drawer-primary-btn edition-shop-link" data-edition-shop="${escapeHtml(checkoutUrl)}" data-edition-tier-shop="${escapeHtml(item.tier)}"${busyTarget ? " disabled" : ""}>Upgrade on AitherShop ↗</button>
            `;
          }

          return `
            <article class="edition-card${isCur ? " is-current" : ""}${!isEntitled && !isCur ? " is-locked" : ""}" data-edition-tier="${escapeHtml(item.tier)}" data-edition-entitled="${isEntitled ? "true" : "false"}" style="--ed-accent:${escapeHtml(item.accent || "#38BDF8")}">
              <div>
                <div class="edition-card-top">
                  <div class="edition-card-title">
                    <span aria-hidden="true">${escapeHtml(item.glyph || "◈")}</span>
                    <span>${escapeHtml(item.label)}</span>
                  </div>
                  <span class="edition-card-stage${stageCls}">${escapeHtml(statusLabel)}</span>
                </div>
                <div class="edition-price-row">
                  <span class="edition-price-main${isFree ? " is-free" : ""}">${escapeHtml(priceMain)}</span>
                  <span class="edition-price-alt">${escapeHtml(priceAlt)}</span>
                </div>
                <div class="edition-card-headline">${escapeHtml(item.short_headline || item.summary || "")}</div>
                <ul class="edition-card-list">
                  ${(item.highlights || []).map((h) => `<li>${escapeHtml(h)}</li>`).join("")}
                </ul>
              </div>
              <div class="edition-card-actions">
                ${rebaseHint}
                <div class="edition-card-btns">${actionButtonsHtml}</div>
              </div>
            </article>
          `;
        }).join("");

        const graceBannerHtml = licState === "grace" ? `
          <div class="edition-grace-banner" data-edition-grace-banner role="status" aria-live="polite">
            <div>
              <strong>30-Day Calendar Grace Period Active${graceDays > 0 ? ` · ${escapeHtml(String(graceDays))} day${graceDays === 1 ? "" : "s"} remaining` : ""}</strong>
              <div class="dg-row-desc" style="margin-top:3px">Your ${escapeHtml(licTier.toUpperCase())} edition stays unlocked${graceUntil ? ` through ${escapeHtml(graceUntil)}` : ""}. Renew anytime — zero bricking, your files stay safe, and HomeOS ($0 Free Forever) always remains unlocked.</div>
            </div>
            <div class="edition-card-btns">
              <button type="button" class="drawer-primary-btn edition-shop-link" data-edition-shop="${escapeHtml(SHOP_BASE_URL)}">Renew on AitherShop ↗</button>
              <button type="button" class="win-btn" data-edition-refresh="true"${busyTarget ? " disabled" : ""}>↻ Refresh License</button>
            </div>
          </div>
        ` : "";

        const signInPanelHtml = signInOpen ? `
          <div class="edition-signin-panel" data-edition-signin-panel>
            <div class="edition-signin-head">
              <strong>Sign in with Aitherium${signInFocusLabel ? ` · Unlock ${escapeHtml(signInFocusLabel)}` : ""}</strong>
              <button type="button" class="dg-ghost-link" data-edition-signin-close="true">Close</button>
            </div>
            <p class="dg-row-desc" style="margin:0">Already purchased a monthly or outright license? Sign in on this machine to sync your verified Ed25519 license key, then refresh.</p>
            <div class="edition-cmd-row">
              <span>${escapeHtml(signinCmd)}</span>
              <div style="display:flex;gap:6px;align-items:center">
                <button type="button" class="dg-ghost-link" data-edition-copy-cmd="${escapeHtml(signinCmd)}">Copy</button>
                <button type="button" class="win-btn" data-edition-refresh="true"${busyTarget ? " disabled" : ""}>↻ Refresh License</button>
              </div>
            </div>
          </div>
        ` : "";

        let statusHtml = "";
        if (statusReceipt) {
          const isPayment = Boolean(
            statusReceipt.entitlement_required
            || statusReceipt.error === "entitlement_required"
            || statusReceipt.status === 402
          );
          const isErr = statusReceipt.ok === false;
          const isPlan = Boolean(statusReceipt.dry_run && !statusReceipt.applied);
          const steps = statusReceipt.steps || {};
          const stepBadges = [];
          if (!isErr && !isPlan) {
            stepBadges.push("✓ Tier & profile updated");
            stepBadges.push("✓ All user data preserved");
            if (statusReceipt.shell_unlocked) stepBadges.push("✓ Desktop shell unlocked immediately");
            if (steps.pack_sync && steps.pack_sync.status && steps.pack_sync.status !== "skipped") {
              stepBadges.push(`✓ Packs: ${steps.pack_sync.status}`);
            }
          }
          const recPricing = statusReceipt.pricing || {};
          const recCheckout = billingCycle === "outright"
            ? (statusReceipt.outright_checkout_url || recPricing.outright_checkout_url || statusReceipt.checkout_url || SHOP_BASE_URL)
            : (statusReceipt.checkout_url || recPricing.checkout_url || SHOP_BASE_URL);
          const headingText = isPayment
            ? `License Required · ${statusReceipt.target_label || statusReceipt.target_tier || "Paid Edition"}`
            : (isErr ? "Upgrade Notice" : (isPlan ? `Upgrade Preview · ${statusReceipt.target_label || ""}` : `Edition Updated · ${statusReceipt.target_label || ""}`));
          statusHtml = `
            <div class="edition-status-box${isPayment ? " is-payment" : (isErr ? " is-error" : "")}" data-edition-status role="status" aria-live="polite">
              <div><strong>${escapeHtml(headingText)}</strong></div>
              <div>${escapeHtml(statusReceipt.message || statusReceipt.detail || statusReceipt.error || "")}</div>
              ${isPayment ? `
                <div class="edition-card-btns" style="margin-top:4px">
                  <button type="button" class="drawer-primary-btn edition-shop-link" data-edition-shop="${escapeHtml(recCheckout)}">Upgrade on AitherShop ↗</button>
                  <button type="button" class="dg-ghost-link" data-edition-copy-cmd="${escapeHtml(statusReceipt.signin_cmd || signinCmd)}">Copy ${escapeHtml(statusReceipt.signin_cmd || signinCmd)}</button>
                  <button type="button" class="win-btn" data-edition-refresh="true">↻ Refresh License</button>
                </div>
              ` : ""}
              ${stepBadges.length ? `<div class="dg-row-desc">${escapeHtml(stepBadges.join(" · "))}</div>` : ""}
              ${isPlan && Array.isArray(statusReceipt.newly_unlocked_engines) && statusReceipt.newly_unlocked_engines.length
                ? `<div class="dg-row-desc">Unlocks engines: ${escapeHtml(statusReceipt.newly_unlocked_engines.join(", "))}${statusReceipt.needs_bootc_rebase ? ` · Stages OS image ${escapeHtml(statusReceipt.target_image || "")}` : " · Zero reboot needed"}</div>`
                : ""}
            </div>
          `;
        }

        const rebootHtml = (effectiveReboot || effectiveManualCmd) ? `
          <div class="edition-reboot-banner" data-edition-reboot>
            ${effectiveReboot
              ? `<strong>OS-layer packages staged via bootc</strong>${effectiveStagedImage ? ` (<code>${escapeHtml(effectiveStagedImage)}</code>)` : ""}. Your new desktop shell is already unlocked right now — reboot whenever convenient to activate full OS-layer packages.`
              : `<strong>Desktop shell unlocked immediately.</strong> To also stage full OS-layer packages on this Pure HomeOS image, run:`}
            ${effectiveManualCmd ? `
              <div class="edition-cmd-row" style="margin-top:8px">
                <span>${escapeHtml(effectiveManualCmd)}</span>
                <button type="button" class="dg-ghost-link" data-edition-copy-cmd="${escapeHtml(effectiveManualCmd)}">Copy</button>
              </div>
            ` : ""}
          </div>
        ` : "";

        const rollbackHtml = activeTier !== "hearth" ? `
          <div class="edition-rollback-bar">
            <span>Prefer the calm, clutter-free family desktop? HomeOS is $0 Free Forever — return anytime with all files, spaces, and settings safe.</span>
            <button type="button" class="win-btn" data-edition-rollback="true"${busyTarget ? " disabled" : ""}>✿ Return to HomeOS</button>
          </div>
        ` : "";

        bodyEl.innerHTML = `
          <div class="edition-upgrade-wrap">
            <div class="dg-telemetry-strip">
              <div class="dg-telemetry-metrics">
                <span>ACTIVE EDITION · <strong>${escapeHtml(activeEntry.label.toUpperCase())}</strong></span>
                <span>·</span>
                <span>${isPureHomeImage ? "PURE HOMEOS IMAGE (awnix-homeos)" : "STANDARD AWNIX"}</span>
                <span>·</span>
                <span class="edition-license-pill${licBadgeClass}" data-edition-license-pill>${escapeHtml(licBadgeText)}</span>
              </div>
              <span class="dg-status-inline"><span class="dg-dot ok"></span>100% step-up credit · Zero bricking</span>
            </div>
            <div class="edition-hero-banner">
              <div>
                <h2 class="edition-hero-title">Upgrade Edition &amp; Unlock OS</h2>
                <p class="edition-hero-sub">HomeOS is $0 Free Forever (source-available). Unlock AitherOS, UprizeOS, or FAIRIES in-place with monthly (30-day calendar grace) or perpetual outright licensing — 100% step-up credit, zero bricking, and return to HomeOS anytime.</p>
              </div>
              <div class="edition-hero-controls">
                <div class="edition-billing-toggle" role="group" aria-label="Billing cycle">
                  <button type="button" class="edition-billing-btn${billingCycle === "monthly" ? " is-active" : ""}" data-edition-billing="monthly" aria-pressed="${billingCycle === "monthly"}">Monthly</button>
                  <button type="button" class="edition-billing-btn${billingCycle === "outright" ? " is-active" : ""}" data-edition-billing="outright" aria-pressed="${billingCycle === "outright"}">Outright (Perpetual)</button>
                </div>
                <button type="button" class="dg-ghost-link" data-edition-refresh="true"${busyTarget ? " disabled" : ""}>↻ Refresh License</button>
              </div>
            </div>
            ${graceBannerHtml}
            ${signInPanelHtml}
            <div class="edition-ladder-grid">${cardsHtml}</div>
            ${statusHtml}
            ${rebootHtml}
            ${rollbackHtml}
          </div>
        `;

        bodyEl.querySelectorAll("[data-edition-billing]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const nextCycle = String(btn.dataset.editionBilling || "monthly");
            if (nextCycle === "monthly" || nextCycle === "outright") {
              billingCycle = nextCycle;
              renderEditionUpgradeView(payload, statusReceipt, busyTarget);
            }
          });
        });

        bodyEl.querySelectorAll("[data-edition-shop]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const url = String(btn.dataset.editionShop || SHOP_BASE_URL);
            openCheckoutUrl(url);
            showHearthToast("Opening AitherShop checkout…");
          });
        });

        bodyEl.querySelectorAll("[data-edition-signin]").forEach((btn) => {
          btn.addEventListener("click", () => {
            signInOpen = true;
            signInFocusLabel = String(btn.dataset.editionSignin || "");
            renderEditionUpgradeView(payload, statusReceipt, busyTarget);
          });
        });

        const signInCloseBtn = bodyEl.querySelector("[data-edition-signin-close]");
        if (signInCloseBtn) {
          signInCloseBtn.addEventListener("click", () => {
            signInOpen = false;
            renderEditionUpgradeView(payload, statusReceipt, busyTarget);
          });
        }

        bodyEl.querySelectorAll("[data-edition-plan]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const tgt = String(btn.dataset.editionPlan || "").trim();
            if (!tgt) return;
            const res = await api(`/api/tier/upgrade?target=${encodeURIComponent(tgt)}`);
            if (res && res.ok && res.plan) {
              renderEditionUpgradeView(res, {
                ...res.plan,
                dry_run: true,
                applied: false,
                message: `In-place switch from ${res.plan.from_os_tier} to ${res.plan.target_label} preserves 100% of user data and is reversible back to HomeOS.`,
              });
            } else {
              const fallbackItem = rawLadder.find((x) => x.tier === tgt);
              renderEditionUpgradeView(payload, {
                ok: true,
                dry_run: true,
                applied: false,
                target_label: fallbackItem ? fallbackItem.label : tgt,
                needs_bootc_rebase: Boolean(fallbackItem && fallbackItem.needs_bootc_rebase),
                target_image: fallbackItem ? fallbackItem.target_image : "",
                message: `Preview ready for ${fallbackItem ? fallbackItem.label : tgt} — preserves all user data and can return to HomeOS anytime.`,
              });
            }
          });
        });

        bodyEl.querySelectorAll("[data-edition-activate]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const tgt = String(btn.dataset.editionActivate || "").trim();
            if (!tgt || tgt === activeTier) return;
            renderEditionUpgradeView(payload, null, tgt);
            if (tgt === "hearth") {
              const rbRes = await api("/api/tier/rollback", {
                method: "POST",
                body: JSON.stringify({ switch_shell: true, rebase_os: false }),
              });
              if (rbRes && rbRes.ok) {
                showHearthToast("Returned to HomeOS · Hearth");
                renderEditionUpgradeView({ ...payload, active_tier: "hearth", upgrade_ladder: rbRes.ladder, upgrade_state: rbRes.state, edition: rbRes.edition || edition }, rbRes);
              } else {
                switchWorkspaceMode("hearth");
                renderEditionUpgradeView({ ...payload, active_tier: "hearth" }, rbRes || { ok: true, target_label: "HomeOS", shell_unlocked: true, message: "Switched to HomeOS · Hearth preview." });
              }
              return;
            }
            const upRes = await api("/api/tier/upgrade", {
              method: "POST",
              body: JSON.stringify({ target: tgt, sync_packs: true, rebase_os: true, switch_shell: true }),
            });
            if (upRes && upRes.ok) {
              showHearthToast(`${upRes.target_label || tgt} unlocked!`);
              renderEditionUpgradeView(
                {
                  ...payload,
                  active_tier: upRes.active_tier || tgt,
                  upgrade_ladder: upRes.ladder || payload.upgrade_ladder,
                  upgrade_state: upRes.state || payload.upgrade_state,
                  edition: upRes.edition || edition,
                },
                upRes
              );
            } else if (upRes && (upRes.status === 402 || upRes.entitlement_required || upRes.error === "entitlement_required")) {
              signInOpen = true;
              signInFocusLabel = upRes.target_label || tgt;
              showHearthToast(`License required to unlock ${upRes.target_label || tgt}`);
              renderEditionUpgradeView(payload, upRes);
            } else if (isRemoteWebRuntime() && (!upRes || upRes.offline)) {
              renderEditionUpgradeView(payload, {
                ok: false,
                status: 402,
                entitlement_required: true,
                target_tier: tgt,
                target_label: tgt,
                signin_cmd: signinCmd,
                checkout_url: SHOP_BASE_URL,
                message: `Unlock ${tgt} with a verified license on your local awnix machine (run \`${signinCmd}\` or upgrade on AitherShop).`,
              });
            } else {
              renderEditionUpgradeView(payload, upRes || { ok: false, error: "Could not complete edition upgrade." });
            }
          });
        });

        const rbBtn = bodyEl.querySelector("[data-edition-rollback]");
        if (rbBtn) {
          rbBtn.addEventListener("click", async () => {
            renderEditionUpgradeView(payload, null, "hearth");
            const rbRes = await api("/api/tier/rollback", {
              method: "POST",
              body: JSON.stringify({ switch_shell: true, rebase_os: false }),
            });
            if (rbRes && rbRes.ok) {
              showHearthToast("Returned to HomeOS · Hearth");
              renderEditionUpgradeView({ ...payload, active_tier: "hearth", upgrade_ladder: rbRes.ladder, upgrade_state: rbRes.state, edition: rbRes.edition || edition }, rbRes);
            } else {
              switchWorkspaceMode("hearth");
              renderEditionUpgradeView({ ...payload, active_tier: "hearth" }, rbRes || { ok: true, target_label: "HomeOS", shell_unlocked: true, message: "Returned to HomeOS · Hearth." });
            }
          });
        }

        bodyEl.querySelectorAll("[data-edition-refresh]").forEach((refBtn) => {
          refBtn.addEventListener("click", async () => {
            const fresh = await api("/api/tier/upgrade");
            if (fresh && fresh.ok) {
              showHearthToast("Edition & license status refreshed");
              renderEditionUpgradeView(fresh, statusReceipt);
            } else {
              renderEditionUpgradeView(payload, statusReceipt);
            }
          });
        });

        bodyEl.querySelectorAll("[data-edition-copy-cmd]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const cmd = String(btn.dataset.editionCopyCmd || "");
            if (cmd && navigator.clipboard && navigator.clipboard.writeText) {
              try {
                await navigator.clipboard.writeText(cmd);
                showHearthToast(`Copied ${cmd}`);
              } catch (_) {}
            }
          });
        });
      };

      bodyEl.innerHTML = buildSkeletonHtml(3);
      const initial = await api("/api/tier/upgrade");
      renderEditionUpgradeView(initial && initial.ok ? initial : { ok: true, active_tier: activeWmShell() || "hearth", edition: {} });
      return;
    }

    // ─── Universal + Connect Workspace OS Window (Tab 1: Aither Stack · Coding Agents · Remote MCP · Local mcp.json · External A2A/ACP) ───
    if (winId === "connect-workspace") {
      const sub = inOsWmState.subtabs[winId] || opts.subtab || "stack";
      inOsWmState.subtabs[winId] = sub;
      const wsSlug = (opts.workspace || _cachedWsSlug || "openaw").replace(/[^a-zA-Z0-9._-]/g, "") || "openaw";
      const [status, stack] = await Promise.all([
        fetchConnectStatus(wsSlug, Boolean(opts.force)),
        fetchConnectStack(wsSlug, Boolean(opts.force)),
      ]);
      const mcpUrl = (stack && stack.mcp_url) || status.mcp_url || `https://mcp.aitherium.com/w/${wsSlug}/mcp`;
      const isLive = !isRemoteWebRuntime() && !status.preview && !(stack && stack.preview);
      const stackConnected = Number((stack && stack.connected_count) || 0);
      const stackTotal = Number((stack && stack.total) || 4);
      if (badgeEl) badgeEl.textContent = `w/${wsSlug} · --routed`;

      bodyEl.innerHTML = `
        <div class="dg-telemetry-strip">
          <div class="dg-telemetry-metrics">
            <span>WORKSPACE <strong>w/${escapeHtml(wsSlug)}</strong></span>
            <span>·</span>
            <code class="dg-connect-url-code" title="${escapeHtml(mcpUrl)}">${escapeHtml(mcpUrl)}</code>
            <button type="button" class="dg-ghost-link" data-conn-copy="${escapeHtml(mcpUrl)}" data-conn-copy-lbl="Scoped MCP URL">Copy URL</button>
          </div>
          <span class="dg-status-inline">
            <span class="dg-dot ${isLive ? "ok" : "accent"}"></span>
            ${isLive ? "live · local awnix" : "web · copy &amp; pair"}
          </span>
        </div>
        <div class="win-tabs">
          <button type="button" class="win-tab-btn${sub === "stack" ? " active" : ""}" data-conn-tab="stack">Aither Stack (${stackConnected}/${stackTotal})</button>
          <button type="button" class="win-tab-btn${sub === "harnesses" ? " active" : ""}" data-conn-tab="harnesses">Coding Agents (${Number((status.counts && status.counts.harnesses_connected) || 0)}/${(status.harnesses || []).length || 6})</button>
          <button type="button" class="win-tab-btn${sub === "remote-mcp" ? " active" : ""}" data-conn-tab="remote-mcp">Remote MCP (${(status.connected_mcps || []).length})</button>
          <button type="button" class="win-tab-btn${sub === "local-mcp" ? " active" : ""}" data-conn-tab="local-mcp">Local PC / mcp.json</button>
          <button type="button" class="win-tab-btn${sub === "agents" ? " active" : ""}" data-conn-tab="agents">External Agents (${(status.connected_agents || []).length})</button>
        </div>
        <div data-conn-pane style="display:flex;flex-direction:column;gap:10px"></div>
      `;

      bodyEl.querySelectorAll("[data-conn-copy]").forEach((btn) => {
        btn.addEventListener("click", () => copyTextToClipboard(btn.dataset.connCopy || "", btn.dataset.connCopyLbl || "Copied"));
      });
      bodyEl.querySelectorAll("[data-conn-tab]").forEach((btn) => {
        btn.addEventListener("click", () => {
          inOsWmState.subtabs[winId] = btn.dataset.connTab;
          mountInOsWindowContent(winId, bodyEl, badgeEl, { workspace: wsSlug });
        });
      });

      const pane = bodyEl.querySelector("[data-conn-pane]");
      const reloadConnect = (force = true) => mountInOsWindowContent(winId, bodyEl, badgeEl, { workspace: wsSlug, force });

      if (sub === "stack") {
        const STACK_GLYPHS = { awdk: "◈", awsh: ">_", awnode: "⬡", awdaemons: "◎" };
        const STACK_PORTS = { awdk: ":8099", awsh: ":8362", awnode: ":8150/:8126", awdaemons: ":8182/:47931" };
        const comps = Array.isArray(stack && stack.components) ? stack.components : buildStaticConnectStack(wsSlug).components;
        const daemons = Array.isArray(stack && stack.daemons) ? stack.daemons : buildStaticConnectStack(wsSlug).daemons;
        const stackCmd = (stack && stack.stack_command) || `adk connect w/${wsSlug} --stack`;
        const installCmd = "curl -fsSL https://a30.sh/install -o aither-install.sh && sh aither-install.sh";
        const storePath = (stack && stack.store_path) || "~/.aither/stack_bindings.json";
        const healthyCount = Number((stack && stack.healthy_count) || 0);

        pane.innerHTML = `
          <div class="win-row" style="justify-content:space-between">
            <span class="homeos-eyebrow">Sovereign Aither Stack · ${healthyCount}/${stackTotal} Healthy · ${escapeHtml(storePath)} (0600 · zero secrets)</span>
            <div class="win-row">
              <button type="button" class="win-btn" data-stack-connect="all">Connect Full Aither Stack</button>
              <button type="button" class="dg-ghost-link" data-stack-copy-all>Copy --stack Cmd</button>
              <button type="button" class="dg-ghost-link" data-stack-reprobe>Re-Probe</button>
            </div>
          </div>
          <div class="dg-table">
            ${comps.map((c) => {
              const cid = String(c.id || "");
              const st = String(c.status || (c.connected ? "connected" : (c.healthy ? "live" : "offline"))).toLowerCase();
              const dotCls = (st === "connected" || st === "live") ? "ok" : (st === "detected" ? "accent" : "");
              const stLabel = st.toUpperCase();
              const glyph = STACK_GLYPHS[cid] || "◈";
              const portText = STACK_PORTS[cid] || (c.port ? (String(c.port).startsWith(":") ? String(c.port) : `:${c.port}`) : "");
              const roleLine = [c.role, c.detail].filter(Boolean).join(" · ");
              const cmd = c.command || `adk connect w/${wsSlug} --${cid}`;
              return `
                <div class="dg-row">
                  <div class="dg-row-main">
                    <span class="dg-stack-title-row">
                      <span class="dg-stack-glyph" aria-hidden="true">${escapeHtml(glyph)}</span>
                      <span class="dg-row-name">${escapeHtml(c.name || cid)}</span>
                      ${portText ? `<span class="dg-port-chip">${escapeHtml(portText)}</span>` : ""}
                    </span>
                    <span class="dg-row-desc">${escapeHtml(roleLine)}</span>
                  </div>
                  <span class="dg-row-meta">${escapeHtml(cmd)}</span>
                  <span class="dg-access"><span class="dg-dot ${dotCls}"></span>${escapeHtml(stLabel)}</span>
                  <div class="win-row" style="gap:4px">
                    <button type="button" class="dg-row-act" data-stack-connect="${escapeHtml(cid)}">${c.connected ? "Re-Sync" : "Connect ↵"}</button>
                    <button type="button" class="dg-row-act" data-stack-copy="${escapeHtml(cid)}">Copy Cmd</button>
                  </div>
                </div>
              `;
            }).join("")}
          </div>
          <span class="homeos-eyebrow">Sovereign Daemons Health (${daemons.filter((d) => d && d.healthy).length}/${daemons.length} Live)</span>
          <div class="dg-daemon-strip" role="list" aria-label="Sovereign Daemons Health">
            ${daemons.map((d) => `
              <span class="dg-daemon-chip" role="listitem" title="${escapeHtml(d.role || d.name || d.id || "")}">
                <span class="dg-dot ${d.healthy ? "ok" : ""}"></span>
                <span>${escapeHtml(d.name || d.id || "")}</span>
                <span class="dg-daemon-port">:${escapeHtml(String(d.port || ""))}</span>
              </span>
            `).join("")}
          </div>
          ${!isLive ? `
            <div class="dg-connect-pair-box">
              <span class="homeos-eyebrow">Run Locally on Linux / macOS / Windows (Zero Cloud Lock-In)</span>
              <pre class="dg-connect-cmd">${escapeHtml(stackCmd)}</pre>
              <div class="win-row" style="justify-content:space-between">
                <span style="font-family:var(--font-mono);font-size:10.5px;color:var(--dg-muted)">Install Aither Stack CLI: <code>${escapeHtml(installCmd)}</code></span>
                <button type="button" class="dg-ghost-link" data-stack-copy-install>Copy Install</button>
              </div>
            </div>
          ` : ""}
        `;

        pane.querySelector("[data-stack-copy-all]").addEventListener("click", () => copyTextToClipboard(stackCmd, "adk connect --stack command"));
        const instBtn = pane.querySelector("[data-stack-copy-install]");
        if (instBtn) instBtn.addEventListener("click", () => copyTextToClipboard(installCmd, "Aither Stack install command"));
        pane.querySelector("[data-stack-reprobe]").addEventListener("click", async () => {
          if (isLive) {
            await connectAitherStack("all", wsSlug, "probe");
            showHearthToast("Re-probed local Aither Stack daemons");
          } else {
            showHearthToast("Cloud web mode — copy adk connect --stack to bind locally");
          }
          reloadConnect(true);
        });
        pane.querySelectorAll("[data-stack-copy]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const c = comps.find((x) => x.id === btn.dataset.stackCopy);
            copyTextToClipboard((c && c.command) || `adk connect w/${wsSlug} --${btn.dataset.stackCopy}`, `${btn.dataset.stackCopy} command`);
          });
        });
        pane.querySelectorAll("[data-stack-connect]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const comp = btn.dataset.stackConnect || "all";
            if (!isLive) {
              const targetCmd = comp === "all"
                ? stackCmd
                : ((comps.find((x) => x.id === comp) || {}).command || `adk connect w/${wsSlug} --${comp}`);
              copyTextToClipboard(targetCmd, comp === "all" ? "--stack command" : `${comp} command`);
              return;
            }
            btn.disabled = true;
            const res = await connectAitherStack(comp, wsSlug, "connect");
            btn.disabled = false;
            if (res && res.ok) {
              showHearthToast(comp === "all" ? `Connected Full Aither Stack to w/${wsSlug}` : `Connected ${comp} to w/${wsSlug}`);
              reloadConnect(true);
            } else {
              showHearthToast((res && res.error) || `Could not connect ${comp}`);
            }
          });
        });
      } else if (sub === "harnesses") {
        const harnesses = Array.isArray(status.harnesses) ? status.harnesses : [];
        const sessions = Array.isArray(status.sessions) ? status.sessions : [];
        const mcpSnippetStr = JSON.stringify(status.mcp_json_snippet || { mcpServers: { [`aitherium-w-${wsSlug}`]: { type: "http", url: mcpUrl } } }, null, 2);
        pane.innerHTML = `
          <div class="win-row" style="justify-content:space-between">
            <span class="homeos-eyebrow">Auto-Wire --routed Gateway (aither_find_tools · aither_call · aither_status)</span>
            <div class="win-row">
              ${isLive ? `<button type="button" class="win-btn" data-conn-wire="all">Connect All Installed</button>` : ""}
              <button type="button" class="dg-ghost-link" data-conn-dl-json>Download .mcp.json</button>
              <button type="button" class="dg-ghost-link" data-conn-copy-json>Copy .mcp.json</button>
            </div>
          </div>
          <div class="dg-table">
            ${harnesses.map((h) => {
              const dotCls = h.connected ? "ok" : (h.installed ? "accent" : "");
              const stLabel = h.connected ? "CONNECTED" : (h.installed ? "DETECTED" : "READY");
              return `
                <div class="dg-row">
                  <div class="dg-row-main">
                    <span class="dg-row-name">${escapeHtml(h.name || h.id)}</span>
                    <span class="dg-row-desc" style="font-family:var(--font-mono);font-size:10.5px">${escapeHtml(h.command || "")}</span>
                  </div>
                  <span class="dg-row-meta">${escapeHtml(h.config_path || "")}</span>
                  <span class="dg-access"><span class="dg-dot ${dotCls}"></span>${stLabel}</span>
                  <div class="win-row" style="gap:4px">
                    ${isLive ? `<button type="button" class="dg-row-act" data-conn-wire="${escapeHtml(h.id)}">${h.connected ? "Re-Wire" : "Connect ↵"}</button>` : ""}
                    <button type="button" class="dg-row-act" data-conn-copy-h="${escapeHtml(h.id)}">Copy Cmd</button>
                  </div>
                </div>
              `;
            }).join("")}
          </div>
          <div data-conn-wire-out></div>
          <span class="homeos-eyebrow">Live Two-Way Connected Sessions (${sessions.length})</span>
          <div class="dg-table">
            ${sessions.length ? sessions.slice(0, 8).map((s) => `
              <div class="dg-row" style="grid-template-columns:minmax(0,1.4fr) minmax(0,1fr) auto">
                <div class="dg-row-main">
                  <span class="dg-row-name">${escapeHtml(s.title || s.id || "Session")}</span>
                  <span class="dg-row-desc">${escapeHtml(s.cwd || s.model_name || s.source || "")}</span>
                </div>
                <span class="dg-row-meta">${escapeHtml(s.harness_label || s.harness || "")}</span>
                <span class="dg-access"><span class="dg-dot ${s.live ? "ok" : ""}"></span>${escapeHtml(String(s.status || (s.live ? "LIVE" : "IDLE")).toUpperCase())}</span>
              </div>
            `).join("") : `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No active external harness sessions detected yet — wire Google Antigravity, Claude Code, Codex, Cursor, Windsurf, or Hermes above.</span></div>`}
          </div>
        `;
        const wireOut = pane.querySelector("[data-conn-wire-out]");
        pane.querySelector("[data-conn-copy-json]").addEventListener("click", () => copyTextToClipboard(mcpSnippetStr, ".mcp.json snippet"));
        pane.querySelector("[data-conn-dl-json]").addEventListener("click", () => downloadMcpJsonFile(wsSlug, mcpSnippetStr));
        pane.querySelectorAll("[data-conn-copy-h]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const h = harnesses.find((x) => x.id === btn.dataset.connCopyH);
            if (h) copyTextToClipboard(h.command || mcpSnippetStr, `${h.name || h.id} setup command`);
          });
        });
        pane.querySelectorAll("[data-conn-wire]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const target = btn.dataset.connWire;
            btn.disabled = true;
            const res = await connectCodingHarness(target, wsSlug, false);
            btn.disabled = false;
            if (res && res.ok) {
              const first = (res.results && res.results[0]) || null;
              if (wireOut && first) {
                wireOut.innerHTML = `<div class="dg-connect-pair-box"><span class="homeos-eyebrow">Wired ${escapeHtml(target)} · Zero Raw Secrets Written</span><pre class="dg-connect-cmd">${escapeHtml(first.preview || first.command || "Config updated.")}</pre></div>`;
              }
              showHearthToast(`Connected ${target} to w/${wsSlug}`);
              if (isLive) reloadConnect(true);
            } else {
              showHearthToast((res && res.error) || `Could not wire ${target}`);
            }
          });
        });
      } else if (sub === "remote-mcp") {
        const presets = [
          { name: "Linear", url: "https://mcp.linear.app/mcp", env: "prospero" },
          { name: "Notion", url: "https://mcp.notion.com/mcp", env: "prospero" },
          { name: "Figma",  url: "https://mcp.figma.com/mcp",  env: "demiurge" },
          { name: "Stripe", url: "https://mcp.stripe.com",     env: "prospero" },
          { name: "Sentry", url: "https://mcp.sentry.dev/mcp", env: "atlas" },
          { name: "GitHub", url: "https://api.githubcopilot.com/mcp/", env: "demiurge" },
        ];
        const mcps = Array.isArray(status.connected_mcps) ? status.connected_mcps : [];
        pane.innerHTML = `
          <div class="dg-brick-strip" role="group" aria-label="Remote MCP quick presets">
            <span class="homeos-eyebrow">Quick Presets</span>
            ${presets.map((p, idx) => `<button type="button" class="dg-brick-btn" data-rmcp-preset="${idx}">${escapeHtml(p.name)}</button>`).join("")}
          </div>
          <form class="homeos-panel" data-rmcp-form autocomplete="off">
            <span class="homeos-eyebrow">Add Streamable-HTTP Remote MCP (Auto-Indexed into 2-Hop Routed Search)</span>
            <div class="dg-connect-form-grid">
              <label class="dg-field-label">Server Name<input class="win-input" name="name" placeholder="e.g. Linear" required /></label>
              <label class="dg-field-label">Streamable-HTTP URL (HTTPS)<input class="win-input" name="url" placeholder="https://mcp.linear.app/mcp" required /></label>
              <label class="dg-field-label">Auth Posture
                <select class="win-select" name="auth_mode">
                  <option value="oauth2_pkce">OAuth 2.1 PKCE (Recommended)</option>
                  <option value="aither_secrets">AitherSecrets Vault</option>
                  <option value="none">Public / No Auth</option>
                </select>
              </label>
              <label class="dg-field-label">Agent Capability Envelope
                <select class="win-select" name="agent_envelope">
                  <option value="">All Envelopes</option>
                  <option value="prospero">Prospero (CEO / Ops)</option>
                  <option value="demiurge">Demiurge (Engineering)</option>
                  <option value="atlas">Atlas (Infra / Fabric)</option>
                  <option value="athena">Athena / MicroSec</option>
                </select>
              </label>
            </div>
            <div class="win-row" style="justify-content:space-between">
              <span style="font-family:var(--font-mono);font-size:10.5px;color:var(--dg-muted)">Tools auto-classified: READ (&lt;= 4 hops) · WRITE (Decision Card Gated)</span>
              <button type="submit" class="win-btn">Connect Remote MCP</button>
            </div>
          </form>
          <span class="homeos-eyebrow">Connected MCP Servers (${mcps.length})</span>
          <div class="dg-table">
            ${mcps.length ? mcps.map((m) => `
              <div class="dg-row">
                <div class="dg-row-main">
                  <span class="dg-row-name">${escapeHtml(m.name || m.id)}</span>
                  <span class="dg-row-desc">${escapeHtml(m.url || `${m.command || "stdio"} ${(m.args || []).join(" ")}`)}</span>
                </div>
                <span class="dg-row-meta">${escapeHtml(String(m.transport || "http").toUpperCase())} · ${Number(m.read_tools_count || 0)}R / ${Number(m.write_tools_count || 0)}W${m.transport === "stdio" ? " · awrun+awwall" : ""}</span>
                <span class="dg-access"><span class="dg-dot ok"></span>CONNECTED</span>
                <button type="button" class="dg-row-act" data-conn-rm-kind="mcp" data-conn-rm-id="${escapeHtml(m.id)}">Remove</button>
              </div>
            `).join("") : `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No BYO MCP servers connected yet — pick a preset or paste any HTTPS Streamable-HTTP endpoint above.</span></div>`}
          </div>
        `;
        const form = pane.querySelector("[data-rmcp-form]");
        pane.querySelectorAll("[data-rmcp-preset]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const p = presets[Number(btn.dataset.rmcpPreset)];
            if (!p || !form) return;
            form.elements.name.value = p.name;
            form.elements.url.value = p.url;
            form.elements.agent_envelope.value = p.env;
          });
        });
        form.addEventListener("submit", async (ev) => {
          ev.preventDefault();
          const name = form.elements.name.value.trim();
          const url = form.elements.url.value.trim();
          const auth_mode = form.elements.auth_mode.value;
          const agent_envelope = form.elements.agent_envelope.value;
          const res = await registerConnectedMcp({ name, transport: "http", url, auth_mode, workspace: wsSlug, agent_envelope });
          if (res && res.ok) {
            showHearthToast(`Connected ${name} (indexed in 2-hop MCP search)`);
            reloadConnect(true);
          } else {
            showHearthToast((res && res.error) || "Failed to connect remote MCP");
          }
        });
        pane.querySelectorAll("[data-conn-rm-id]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const r = await removeConnectedResource(btn.dataset.connRmKind, btn.dataset.connRmId);
            if (r && r.ok) {
              showHearthToast("Removed MCP server");
              reloadConnect(true);
            }
          });
        });
      } else if (sub === "local-mcp") {
        const pairUrl = status.device_pair_url || `https://a30.link/pair?workspace=${wsSlug}`;
        const pairCmd = status.device_pair_command || `adk login && adk connect w/${wsSlug} --all`;
        pane.innerHTML = `
          <div class="homeos-split">
            <div class="homeos-panel">
              <span class="homeos-eyebrow">RFC 8628 Device Pairing · awnode + awrun + awwall</span>
              <div class="dg-connect-pair-box">
                <span style="font-size:12px;color:var(--dg-fg-dim)">Pair any laptop, workstation, or homelab box so local stdio MCP servers stay sandboxed inside <code>awrun</code> + <code>awwall</code> with zero raw keys stored.</span>
                <pre class="dg-connect-cmd">${escapeHtml(pairCmd)}</pre>
                <div class="win-row">
                  <button type="button" class="win-btn" data-pair-copy>Copy Pair Command</button>
                  <button type="button" class="dg-ghost-link" data-pair-url-copy>Copy a30.link URL</button>
                </div>
                <small style="font-family:var(--font-mono);font-size:10px;color:var(--dg-muted)">${escapeHtml(pairUrl)}</small>
              </div>
              <span class="homeos-eyebrow" style="margin-top:4px">Security Posture</span>
              <div class="dg-table">
                <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><span class="dg-row-desc">Zero arbitrary shell execution on mcp.json import</span><span class="dg-access"><span class="dg-dot ok"></span>ENFORCED</span></div>
                <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><span class="dg-row-desc">Secret env values stripped (env_keys metadata only)</span><span class="dg-access"><span class="dg-dot ok"></span>0600</span></div>
                <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto"><span class="dg-row-desc">Local stdio runner confinement</span><span class="dg-access"><span class="dg-dot accent"></span>awrun + awwall</span></div>
              </div>
            </div>
            <div class="homeos-panel">
              <span class="homeos-eyebrow">Paste mcp.json (npx / uvx Local Stdio Servers)</span>
              <textarea class="win-code-editor" style="min-height:132px" data-lmcp-json placeholder='{"mcpServers":{"filesystem":{"command":"npx","args":["-y","@modelcontextprotocol/server-filesystem","/workspace"]}}}'></textarea>
              <div class="win-row" style="justify-content:space-between">
                <button type="button" class="dg-ghost-link" data-lmcp-sample>Load Sample mcp.json</button>
                <div class="win-row">
                  <button type="button" class="win-btn win-btn-ghost" data-lmcp-validate>Validate</button>
                  <button type="button" class="win-btn" data-lmcp-import>Import mcp.json</button>
                </div>
              </div>
              <div class="dg-table" data-lmcp-preview>
                <div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">Paste any Claude/Cursor/Antigravity mcp.json above to preview parsed stdio servers and confinement posture.</span></div>
              </div>
            </div>
          </div>
        `;
        const jsonArea = pane.querySelector("[data-lmcp-json]");
        const prevEl = pane.querySelector("[data-lmcp-preview]");
        pane.querySelector("[data-pair-copy]").addEventListener("click", () => copyTextToClipboard(pairCmd, "Device pair command"));
        pane.querySelector("[data-pair-url-copy]").addEventListener("click", () => copyTextToClipboard(pairUrl, "a30.link pair URL"));
        const renderPreview = () => {
          const parsed = parseMcpJsonSnippet(jsonArea.value);
          if (!parsed.ok) {
            prevEl.innerHTML = `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc" style="color:var(--dg-urgent)">${escapeHtml(parsed.error)}</span></div>`;
            return parsed;
          }
          prevEl.innerHTML = parsed.servers.map((s) => `
            <div class="dg-row" style="grid-template-columns:minmax(0,1fr) auto auto">
              <div class="dg-row-main">
                <span class="dg-row-name">${escapeHtml(s.name)}</span>
                <span class="dg-row-desc" style="font-family:var(--font-mono);font-size:10.5px">${escapeHtml(s.url || `${s.command} ${(s.args || []).join(" ")}`)}${s.env_keys.length ? ` · keys:[${escapeHtml(s.env_keys.join(","))}]` : ""}</span>
              </div>
              <span class="dg-row-meta">${s.transport === "stdio" ? "awrun · awwall" : "https"}</span>
              <span class="dg-access"><span class="dg-dot ok"></span>VALID</span>
            </div>
          `).join("");
          return parsed;
        };
        pane.querySelector("[data-lmcp-sample]").addEventListener("click", () => {
          jsonArea.value = JSON.stringify({
            mcpServers: {
              filesystem: { command: "npx", args: ["-y", "@modelcontextprotocol/server-filesystem", "/workspace"] },
              sqlite_local: { command: "uvx", args: ["mcp-server-sqlite", "--db-path", "./local.db"] },
            },
          }, null, 2);
          renderPreview();
        });
        pane.querySelector("[data-lmcp-validate]").addEventListener("click", () => renderPreview());
        pane.querySelector("[data-lmcp-import]").addEventListener("click", async () => {
          const parsed = renderPreview();
          if (!parsed.ok) { showHearthToast(parsed.error); return; }
          const res = await registerConnectedMcp({ transport: "stdio", mcp_json: jsonArea.value, workspace: wsSlug });
          if (res && res.ok) {
            showHearthToast(`Imported ${Number(res.added_count || parsed.servers.length)} MCP server(s) with awrun+awwall confinement`);
            inOsWmState.subtabs[winId] = "remote-mcp";
            reloadConnect(true);
          } else {
            showHearthToast((res && res.error) || "Import failed");
          }
        });
      } else {
        const agents = Array.isArray(status.connected_agents) ? status.connected_agents : [];
        pane.innerHTML = `
          <form class="homeos-panel" data-ext-agent-form autocomplete="off">
            <span class="homeos-eyebrow">Register External Agent (A2A /.well-known/agent.json or Local ACP)</span>
            <div class="dg-connect-form-grid">
              <label class="dg-field-label">Agent Name<input class="win-input" name="name" placeholder="e.g. Security Auditor A2A" required /></label>
              <label class="dg-field-label">Protocol
                <select class="win-select" name="protocol">
                  <option value="a2a">A2A (/.well-known/agent.json)</option>
                  <option value="acp">ACP (Local Subprocess)</option>
                </select>
              </label>
              <label class="dg-field-label">Agent Card HTTPS URL / ACP Binary<input class="win-input" name="endpoint" placeholder="https://partner.example/.well-known/agent.json" required /></label>
              <label class="dg-field-label">Allowed Namespaces (CSV)<input class="win-input" name="namespaces" value="codegraph, git, docs" placeholder="codegraph, git, github" /></label>
            </div>
            <div class="win-row" style="justify-content:space-between">
              <label class="win-row" style="font-family:var(--font-mono);font-size:10.5px;color:var(--dg-muted)">
                <span>MAX READ-AUTO HOPS</span>
                <select class="win-select" style="width:68px" name="max_read_hops">
                  <option value="1">1</option>
                  <option value="2">2</option>
                  <option value="3">3</option>
                  <option value="4" selected>4</option>
                </select>
                <span>· WRITE GATED (DECISION CARD)</span>
              </label>
              <button type="submit" class="win-btn">Register External Agent</button>
            </div>
          </form>
          <span class="homeos-eyebrow">Connected External Agents (${agents.length})</span>
          <div class="dg-table">
            ${agents.length ? agents.map((a) => `
              <div class="dg-row">
                <div class="dg-row-main">
                  <span class="dg-row-name">${escapeHtml(a.name || a.id)}</span>
                  <span class="dg-row-desc">${escapeHtml(a.agent_card_url || a.command || "")}</span>
                </div>
                <span class="dg-row-meta">${escapeHtml(String(a.protocol || "a2a").toUpperCase())} · [${escapeHtml((a.allowed_namespaces || []).join(", "))}] · &lt;=${Number(a.max_read_hops || 4)} hops</span>
                <span class="dg-access"><span class="dg-dot warn"></span>WRITE GATE</span>
                <button type="button" class="dg-row-act" data-conn-rm-kind="agent" data-conn-rm-id="${escapeHtml(a.id)}">Remove</button>
              </div>
            `).join("") : `<div class="dg-row" style="grid-template-columns:1fr"><span class="dg-row-desc">No external A2A or ACP agents registered yet — bind one above with a strict namespace capability envelope.</span></div>`}
          </div>
        `;
        const aForm = pane.querySelector("[data-ext-agent-form]");
        aForm.addEventListener("submit", async (ev) => {
          ev.preventDefault();
          const name = aForm.elements.name.value.trim();
          const protocol = aForm.elements.protocol.value;
          const endpoint = aForm.elements.endpoint.value.trim();
          const allowed_namespaces = aForm.elements.namespaces.value.split(",").map((x) => x.trim()).filter(Boolean);
          const max_read_hops = Math.min(4, Math.max(1, Number(aForm.elements.max_read_hops.value) || 4));
          const payload = protocol === "a2a"
            ? { name, protocol, agent_card_url: endpoint, allowed_namespaces, max_read_hops }
            : { name, protocol, command: endpoint, allowed_namespaces, max_read_hops };
          const res = await registerConnectedAgent(payload);
          if (res && res.ok) {
            showHearthToast(`Registered ${protocol.toUpperCase()} agent ${name}`);
            reloadConnect(true);
          } else {
            showHearthToast((res && res.error) || "Failed to register external agent");
          }
        });
        pane.querySelectorAll("[data-conn-rm-id]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const r = await removeConnectedResource(btn.dataset.connRmKind, btn.dataset.connRmId);
            if (r && r.ok) {
              showHearthToast("Removed external agent");
              reloadConnect(true);
            }
          });
        });
      }
      return;
    }
  }

  if (dom.btnHomeosClose) {
    dom.btnHomeosClose.addEventListener("click", () => closeHomeOsPanel());
  }
  if (dom.homeosForm) {
    dom.homeosForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const q = (dom.homeosInput && dom.homeosInput.value.trim()) || "";
      await openHomeOsView("ask", q);
    });
  }
  dom.promptForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = dom.promptInput.value.trim();
    if (!val) {
      if (state.composerMode === "drive") {
        dispatchDriveAction("toggle");
      } else if (state.composerMode === "guide") {
        dispatchDriveAction("guide");
      } else if (state.composerMode === "search") {
        openBrainDrawer("search");
      }
      return;
    }
    dom.promptInput.value = "";
    if (state.composerMode === "drive") {
      dispatchDriveAction("drive", val);
    } else if (state.composerMode === "guide") {
      dispatchDriveAction("guide", val);
    } else if (state.composerMode === "search") {
      dispatchComposerSearch(val);
    } else if (/^(\/hpc|open\s+\/hpc|hpc\s+spec|cluster\s+estimator)$/i.test(val)) {
      window.location.href = "./hpc";
    } else if (/^(deep\s+research|research:|r:|search\s+the\s+web|search\s+for|search\s+|web:|w:|s:|look\s+up\s+|find\s+online\s+)/i.test(val)) {
      dispatchComposerSearch(val);
    } else if (/^(!\s*|drive:\s*|computer:\s*|click\s+|scroll\s+|go\s+to\s+https?:)/i.test(val)) {
      const nlGoal = val.replace(/^(!|drive:|computer:)\s*/i, "").trim() || val;
      dispatchDriveAction("drive", nlGoal);
    } else if (String(state.activeTheme || "").toLowerCase() === "fairies") {
      dispatchFairiesLocalAction("conductor_dispatch", { goal: val });
    } else {
      if (String(state.activeTheme || "").toLowerCase() === "hearth") {
        const matchedVerb = detectHomeVerbFromText(val);
        if (matchedVerb && matchedVerb !== "home") {
          activateHomeVerb(matchedVerb, val);
          return;
        }
      }
      growFromPrompt(val);
    }
  });

  if (dom.focusBackdrop) {
    dom.focusBackdrop.addEventListener("click", () => {
      collapseExpandedCard();
    });
  }

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && String(e.key || "").toLowerCase() === "k") {
      e.preventDefault();
      if (dom.spotlightOverlay && !dom.spotlightOverlay.hidden) {
        closeSpotlight();
      } else {
        openSpotlight();
      }
      return;
    }
    if (e.key === "Escape") {
      if (state.voiceSession && state.voiceSession.phase !== "idle") {
        stopHomeVoiceSession();
      } else if (dom.spotlightOverlay && !dom.spotlightOverlay.hidden) {
        closeSpotlight();
      } else if (dom.macosControlPopover && !dom.macosControlPopover.hidden) {
        toggleControlCenter(false);
      } else if (dom.adaptivePopover && !dom.adaptivePopover.hidden) {
        dom.adaptivePopover.hidden = true;
      } else if (dom.hearthModalHost && !dom.hearthModalHost.hidden) {
        closeHearthModal();
      } else if (inOsWmState.activeId && dom.inOsWm && !dom.inOsWm.hidden) {
        minimizeInOsWindow(inOsWmState.activeId);
      } else if (dom.homeosPanel && !dom.homeosPanel.hidden) {
        closeHomeOsPanel();
      } else if (dom.extDrawer && !dom.extDrawer.hidden) {
        closeExtensionsDrawer();
      } else if (dom.brainDrawer && !dom.brainDrawer.hidden) {
        closeBrainDrawer();
      } else if (state.expandedCardId) {
        collapseExpandedCard();
      } else if (!dom.localPopover.hidden) {
        togglePopover(false);
      }
    }
  });

  // ── Universal Touchpad & LayerShell Gesture Bridge (HomeOS / Hearth & AitherOS) ──
  // Handles all 8 canonical actions dispatched from awnix-gestures -> awnix-hearth-desktop
  // via CustomEvent('hearth:cmd', { detail: { cmd: 'gesture', arg: '', action, scale, dir } })
  // (plus direct 'uprize:gesture' / 'hearth:gesture' events).
  const HEARTH_GESTURE_ALIASES = {
    "3f_down": "3f_down",
    "3f-down": "3f_down",
    "minimize": "3f_down",
    "unmaximize": "3f_down",
    "3f_up": "3f_up",
    "3f-up": "3f_up",
    "maximize": "3f_up",
    "restore": "3f_up",
    "close": "close",
    "dismiss": "close",
    "snap_left": "snap_left",
    "snap-left": "snap_left",
    "snap_l": "snap_left",
    "snap_right": "snap_right",
    "snap-right": "snap_right",
    "snap_r": "snap_right",
    "cycle_next": "cycle_next",
    "cycle-next": "cycle_next",
    "next": "cycle_next",
    "cycle_prev": "cycle_prev",
    "cycle-prev": "cycle_prev",
    "prev": "cycle_prev",
    "previous": "cycle_prev",
    "pinch_scale": "pinch_scale",
    "pinch-scale": "pinch_scale",
    "pinch": "pinch_scale",
    "scale": "pinch_scale",
  };

  function getInOsStageSize() {
    const r = dom.inOsWmWindows && typeof dom.inOsWmWindows.getBoundingClientRect === "function"
      ? dom.inOsWmWindows.getBoundingClientRect()
      : null;
    const width = Math.max(360, Math.round((r && r.width) || (window.innerWidth || 1280) - 32));
    const height = Math.max(240, Math.round((r && r.height) || (window.innerHeight || 800) - 180));
    return { width, height };
  }

  function getOrderedVisibleInOsWindowIds() {
    return inOsWmState.openOrder
      .filter((id) => isWinInCurrentShell(id) && !inOsWmState.minimized[id])
      .sort((a, b) => (inOsWmState.zOrder[a] || 0) - (inOsWmState.zOrder[b] || 0));
  }

  function getTopmostVisibleInOsWindowId() {
    const visible = getOrderedVisibleInOsWindowIds();
    if (!visible.length) return "";
    if (inOsWmState.activeId && visible.includes(inOsWmState.activeId)) {
      return inOsWmState.activeId;
    }
    return visible[visible.length - 1] || "";
  }

  function getMostRecentlyMinimizedInOsWindowId() {
    for (let i = inOsWmState.minimizedOrder.length - 1; i >= 0; i -= 1) {
      const id = inOsWmState.minimizedOrder[i];
      if (inOsWmState.openOrder.includes(id) && isWinInCurrentShell(id) && inOsWmState.minimized[id]) {
        return id;
      }
    }
    for (let i = inOsWmState.openOrder.length - 1; i >= 0; i -= 1) {
      const id = inOsWmState.openOrder[i];
      if (isWinInCurrentShell(id) && inOsWmState.minimized[id]) {
        return id;
      }
    }
    return "";
  }

  function dismissTopOverlayOrDrawer() {
    if (ctxMenuEl && !ctxMenuEl.hidden) {
      closeDesktopContextMenu();
      return "context-menu";
    }
    if (dom.spotlightOverlay && !dom.spotlightOverlay.hidden) {
      closeSpotlight();
      return "spotlight";
    }
    if (dom.macosControlPopover && !dom.macosControlPopover.hidden) {
      toggleControlCenter(false);
      return "control-center";
    }
    if (dom.adaptivePopover && !dom.adaptivePopover.hidden) {
      dom.adaptivePopover.hidden = true;
      return "adaptive-popover";
    }
    const studyModal = document.querySelector(".hearth-fallback-modal-backdrop");
    if (studyModal) {
      const cancelBtn = studyModal.querySelector(".hearth-fallback-modal-btn:not(.primary)");
      if (cancelBtn && typeof cancelBtn.click === "function") cancelBtn.click();
      else studyModal.remove();
      return "study-modal";
    }
    const awnixModal = document.querySelector("#awnix-modal");
    if (awnixModal && awnixModal.style && awnixModal.style.display && awnixModal.style.display !== "none") {
      const cancelBtn = awnixModal.querySelector("#awnix-modal-cancel");
      if (cancelBtn && typeof cancelBtn.click === "function") cancelBtn.click();
      awnixModal.style.display = "none";
      return "awnix-modal";
    }
    if (dom.hearthModalHost && !dom.hearthModalHost.hidden) {
      closeHearthModal();
      return "hearth-modal";
    }
    if (dom.homeosPanel && !dom.homeosPanel.hidden) {
      dom.homeosPanel.hidden = true;
      return "homeos-panel";
    }
    if (dom.extDrawer && !dom.extDrawer.hidden) {
      closeExtensionsDrawer();
      return "extensions-drawer";
    }
    if (dom.brainDrawer && !dom.brainDrawer.hidden) {
      closeBrainDrawer();
      return "brain-drawer";
    }
    if (dom.localPopover && !dom.localPopover.hidden) {
      togglePopover(false);
      return "local-popover";
    }
    return "";
  }

  function ensureFloatingBoundsForWindow(winId) {
    const { width: stageW, height: stageH } = getInOsStageSize();
    const cur = inOsWmState.bounds[winId];
    if (cur && Number.isFinite(cur.width) && Number.isFinite(cur.height)) {
      return {
        left: clamp(Math.round(cur.left || 0), 0, Math.max(0, stageW - 320)),
        top: clamp(Math.round(cur.top || 0), 0, Math.max(0, stageH - 220)),
        width: clamp(Math.round(cur.width), 320, stageW),
        height: clamp(Math.round(cur.height), 220, stageH),
      };
    }
    const w = Math.min(920, Math.max(360, Math.round(stageW * 0.82)));
    const h = Math.min(620, Math.max(260, Math.round(stageH * 0.84)));
    return {
      left: Math.max(0, Math.round((stageW - w) * 0.5)),
      top: Math.max(0, Math.round((stageH - h) * 0.4)),
      width: w,
      height: h,
    };
  }

  function snapInOsWindow(winId, side) {
    if (!winId || !inOsWmState.openOrder.includes(winId)) return null;
    const { width: stageW, height: stageH } = getInOsStageSize();
    const gap = stageW > 720 ? 8 : 0;
    const halfW = Math.min(stageW, Math.max(320, Math.floor((stageW - gap) / 2)));
    const left = side === "right" ? Math.max(0, stageW - halfW) : 0;
    const bounds = { left, top: 0, width: halfW, height: stageH };
    inOsWmState.maximized[winId] = false;
    inOsWmState.snapped[winId] = side === "right" ? "right" : "left";
    inOsWmState.bounds[winId] = bounds;
    focusInOsWindow(winId);
    return bounds;
  }

  function pinchScaleInOsWindow(winId, rawScale, rawDir) {
    if (!winId || !inOsWmState.openOrder.includes(winId)) return null;
    const dir = String(rawDir || "").trim().toLowerCase();
    let factor = Number(rawScale);
    if (!Number.isFinite(factor) || factor <= 0) {
      if (dir === "out" || dir === "up" || dir === "expand") factor = 1.15;
      else if (dir === "in" || dir === "down" || dir === "shrink") factor = 0.85;
      else factor = 1.0;
    }
    factor = clamp(factor, 0.4, 2.5);
    const { width: stageW, height: stageH } = getInOsStageSize();

    let base;
    if (inOsWmState.maximized[winId]) {
      if (factor >= 0.98) {
        focusInOsWindow(winId);
        return { left: 0, top: 0, width: stageW, height: stageH, maximized: true };
      }
      inOsWmState.maximized[winId] = false;
      base = { left: 0, top: 0, width: stageW, height: stageH };
    } else {
      base = ensureFloatingBoundsForWindow(winId);
    }

    const cx = base.left + base.width * 0.5;
    const cy = base.top + base.height * 0.5;
    const nextW = clamp(Math.round(base.width * factor), Math.min(320, stageW), stageW);
    const nextH = clamp(Math.round(base.height * factor), Math.min(220, stageH), stageH);
    const nextL = clamp(Math.round(cx - nextW * 0.5), 0, Math.max(0, stageW - nextW));
    const nextT = clamp(Math.round(cy - nextH * 0.5), 0, Math.max(0, stageH - nextH));
    const bounds = { left: nextL, top: nextT, width: nextW, height: nextH };
    delete inOsWmState.snapped[winId];
    inOsWmState.bounds[winId] = bounds;
    focusInOsWindow(winId);
    return bounds;
  }

  function cycleInOsWindows(step) {
    const delta = step < 0 ? -1 : 1;
    const visibleStable = inOsWmState.openOrder.filter((id) => isWinInCurrentShell(id) && !inOsWmState.minimized[id]);
    const allShellOpen = inOsWmState.openOrder.filter((id) => isWinInCurrentShell(id));
    const pool = visibleStable.length >= 2 ? visibleStable : allShellOpen;
    if (pool.length > 0) {
      const cur = getTopmostVisibleInOsWindowId();
      const idx = cur ? pool.indexOf(cur) : -1;
      const nextIdx = idx < 0
        ? (delta > 0 ? 0 : pool.length - 1)
        : (idx + delta + pool.length) % pool.length;
      const nextId = pool[nextIdx];
      focusInOsWindow(nextId);
      return { target: "window", winId: nextId };
    }
    if (state.expandedCardId && Array.isArray(state.cards) && state.cards.length > 1) {
      const idx = state.cards.findIndex((c) => c.id === state.expandedCardId);
      if (idx >= 0) {
        const nextCard = state.cards[(idx + delta + state.cards.length) % state.cards.length];
        if (nextCard) {
          state.expandedCardId = nextCard.id;
          state.focusedCardId = nextCard.id;
          applyExpandedCardState();
          renderLeftRail();
          return { target: "card", cardId: nextCard.id };
        }
      }
    }
    return null;
  }

  function parseHearthGestureDetail(detail) {
    const d = (detail && typeof detail === "object") ? detail : {};
    let extra = {};
    if (d.payload && typeof d.payload === "object") {
      extra = d.payload;
    } else if (d.gesture && typeof d.gesture === "object") {
      extra = d.gesture;
    } else if (typeof d.arg === "string" && d.arg.trim()) {
      const rawArg = d.arg.trim();
      if (rawArg.startsWith("{")) {
        try {
          const parsed = JSON.parse(rawArg);
          if (parsed && typeof parsed === "object") extra = parsed;
        } catch (_) {}
      } else {
        extra = { action: rawArg };
      }
    }
    const rawAction = String(d.action || extra.action || "").trim().toLowerCase();
    const action = HEARTH_GESTURE_ALIASES[rawAction] || rawAction;
    const scale = d.scale !== undefined ? d.scale : extra.scale;
    const dir = d.dir !== undefined ? d.dir : extra.dir;
    return { action, scale, dir };
  }

  function handleHearthGesture(detail) {
    const { action, scale, dir } = parseHearthGestureDetail(detail);
    if (!action) return { handled: false, action: "" };

    if (action === "3f_down") {
      const dismissed = dismissTopOverlayOrDrawer();
      if (dismissed) return { handled: true, action, target: dismissed, state: "dismissed" };
      const topId = getTopmostVisibleInOsWindowId();
      if (topId) {
        if (inOsWmState.maximized[topId]) {
          inOsWmState.maximized[topId] = false;
          delete inOsWmState.snapped[topId];
          inOsWmState.bounds[topId] = ensureFloatingBoundsForWindow(topId);
          focusInOsWindow(topId);
          return { handled: true, action, target: "window", winId: topId, state: "unmaximized", bounds: { ...inOsWmState.bounds[topId] } };
        }
        minimizeInOsWindow(topId);
        return { handled: true, action, target: "window", winId: topId, state: "minimized" };
      }
      if (state.expandedCardId) {
        const cid = state.expandedCardId;
        collapseExpandedCard();
        return { handled: true, action, target: "card", cardId: cid, state: "collapsed" };
      }
      return { handled: false, action };
    }

    if (action === "3f_up") {
      const topId = getTopmostVisibleInOsWindowId();
      if (topId) {
        inOsWmState.maximized[topId] = true;
        delete inOsWmState.snapped[topId];
        focusInOsWindow(topId);
        return { handled: true, action, target: "window", winId: topId, state: "maximized" };
      }
      const minId = getMostRecentlyMinimizedInOsWindowId();
      if (minId) {
        focusInOsWindow(minId);
        return { handled: true, action, target: "window", winId: minId, state: "restored" };
      }
      if (effectiveScene() === "cards" && !state.expandedCardId && Array.isArray(state.cards) && state.cards.length > 0) {
        const targetCardId = (state.focusedCardId && state.cards.some((c) => c.id === state.focusedCardId))
          ? state.focusedCardId
          : state.cards[0].id;
        expandCard(targetCardId);
        return { handled: true, action, target: "card", cardId: targetCardId, state: "expanded" };
      }
      return { handled: false, action };
    }

    if (action === "close") {
      const dismissed = dismissTopOverlayOrDrawer();
      if (dismissed) return { handled: true, action, target: dismissed, state: "closed" };
      const topId = getTopmostVisibleInOsWindowId();
      if (topId) {
        closeInOsWindow(topId);
        return { handled: true, action, target: "window", winId: topId, state: "closed" };
      }
      if (state.expandedCardId) {
        const cid = state.expandedCardId;
        collapseExpandedCard();
        return { handled: true, action, target: "card", cardId: cid, state: "collapsed" };
      }
      return { handled: false, action };
    }

    if (action === "snap_left" || action === "snap_right") {
      const side = action === "snap_right" ? "right" : "left";
      const topId = getTopmostVisibleInOsWindowId();
      if (!topId) return { handled: false, action };
      const bounds = snapInOsWindow(topId, side);
      return { handled: Boolean(bounds), action, target: "window", winId: topId, state: `snapped_${side}`, bounds };
    }

    if (action === "cycle_next" || action === "cycle_prev") {
      const cycled = cycleInOsWindows(action === "cycle_prev" ? -1 : 1);
      if (!cycled) return { handled: false, action };
      return { handled: true, action, ...cycled, state: "focused" };
    }

    if (action === "pinch_scale") {
      const topId = getTopmostVisibleInOsWindowId();
      if (!topId) return { handled: false, action };
      const bounds = pinchScaleInOsWindow(topId, scale, dir);
      return { handled: Boolean(bounds), action, target: "window", winId: topId, state: "scaled", bounds };
    }

    return { handled: false, action };
  }

  window.__hearthHandleGesture = handleHearthGesture;
  window.__hearthGestureBridge = {
    handle: handleHearthGesture,
    listWindowIds: () => Object.keys(IN_OS_WINDOW_META),
    openWindow: (id, opts) => openInOsWindow(id, opts),
    openModal: (cfg) => openHearthModal(cfg),
    openExtensions: (tab) => openExtensionsDrawer(tab),
    openBrain: (tab) => openBrainDrawer(tab),
    openSpotlight: () => openSpotlight(),
    toggleControlCenter: (open) => toggleControlCenter(open),
    togglePopover: (open) => togglePopover(open),
    expandCard: (id) => {
      if (id && !state.cards.some((c) => c.id === id)) {
        state.cards.push({ id, title: id, kind: "custom", summary: "" });
      }
      state.scene = "cards";
      expandCard(id);
    },
    setShell: (sh) => {
      state.activeTheme = String(sh || "hearth").toLowerCase();
      syncInOsWmVisibility();
    },
    getState: () => ({
      activeShell: activeWmShell(),
      activeId: inOsWmState.activeId,
      openOrder: [...inOsWmState.openOrder],
      minimizedOrder: [...inOsWmState.minimizedOrder],
      minimized: { ...inOsWmState.minimized },
      maximized: { ...inOsWmState.maximized },
      snapped: { ...inOsWmState.snapped },
      bounds: JSON.parse(JSON.stringify(inOsWmState.bounds)),
      expandedCardId: state.expandedCardId,
    }),
  };
  window.addEventListener("uprize:gesture", (ev) => {
    handleHearthGesture((ev && ev.detail) || {});
  });
  window.addEventListener("hearth:gesture", (ev) => {
    handleHearthGesture((ev && ev.detail) || {});
  });

  // Control socket & live theme-watch bridge events from awnix-hearth-desktop
  window.addEventListener("hearth:cmd", (ev) => {
    const detail = (ev && ev.detail) || {};
    const cmd = String(detail.cmd || "").toLowerCase();
    if (detail.shell_profile) {
      applyShellProfile(detail.shell_profile);
    }
    if (cmd === "gesture") {
      handleHearthGesture(detail);
      return;
    }
    if (cmd === "scene" && detail.arg) {
      collapseExpandedCard();
      setScene(String(detail.arg).toLowerCase());
    } else if (cmd === "grow" && detail.arg) {
      collapseExpandedCard();
      hydrateFromServer(true);
      if (state.cards.length <= 1) triggerFireflyPlanting();
      setTemporaryHeadline("Agents build what you ask for.", 2600);
    } else if (cmd === "plant-starters") {
      collapseExpandedCard();
      hydrateFromServer(true);
      triggerFireflyPlanting();
    } else if (cmd === "reset") {
      collapseExpandedCard();
      state.cards = [];
      state.scene = "seed";
      renderScene([]);
    } else if (cmd === "expand" || cmd === "focus") {
      expandCard(String(detail.arg || "").trim());
    } else if (cmd === "collapse") {
      collapseExpandedCard();
    } else if (cmd === "replay-intro") {
      replaySeedIntro();
    } else if (cmd === "open-extensions") {
      openExtensionsDrawer(String(detail.arg || "").trim());
    } else if (cmd === "close-extensions") {
      closeExtensionsDrawer();
    } else if (cmd === "open-brain") {
      openBrainDrawer(String(detail.arg || "").trim().toLowerCase());
    } else if (cmd === "close-brain") {
      closeBrainDrawer();
    } else if (cmd === "brain-scope" && detail.arg) {
      setBrainScope(String(detail.arg).trim().toLowerCase());
    } else if (cmd === "focus-prompt") {
      dom.promptInput.focus();
    } else if (cmd === "reload") {
      hydrateFromServer(false);
    } else if (cmd === "shell") {
      const origin = effectiveScene() === "seed" ? { x: anim.w * 0.5, y: seedCenterY() } : seedSoilPos();
      spawnShockwave(origin.x, origin.y, 240, anim.theme.hi);
      renderScene([]);
    } else if (cmd === "visibility") {
      const nextOcc = Boolean(detail.occluded);
      if (nextOcc !== anim.occluded) {
        anim.occluded = nextOcc;
        if (nextOcc) {
          stopAnimLoop();
        } else {
          bumpActivity();
          refreshTelemetry();
        }
      }
    } else if (cmd === "telemetry" && detail.telemetry) {
      state.telemetry = detail.telemetry;
      renderDevicesRail();
      if (effectiveScene() === "mesh") renderMeshStage();
      updateLocalBadge();
      renderDriveState();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopAnimLoop();
    } else {
      bumpActivity();
      refreshTelemetry();
    }
  });
  window.addEventListener("pointerdown", bumpActivity, { passive: true });
  window.addEventListener("pointermove", bumpActivity, { passive: true });
  window.addEventListener("keydown", bumpActivity, { passive: true });
  window.addEventListener("resize", () => {
    resizeCanvas();
    bumpActivity();
  });

  // ── Full Desktop Right-Click Context Menu (Hearth + AitherOS) ──
  const ctxMenuEl = document.getElementById("hearth-ctx-menu");
  let ctxTargetInput = null;
  let ctxTargetCardId = "";

  function closeDesktopContextMenu() {
    if (ctxMenuEl) ctxMenuEl.hidden = true;
    ctxTargetInput = null;
    ctxTargetCardId = "";
  }

  function renderDesktopContextMenu(e) {
    if (!ctxMenuEl) return;
    if (e && typeof e.preventDefault === "function") e.preventDefault();
    if (e && typeof e.stopPropagation === "function") e.stopPropagation();

    const target = (e && e.target) || document.elementFromPoint((e && e.clientX) || 0, (e && e.clientY) || 0) || document.body;
    const editable = target && target.closest ? target.closest("input, textarea, [contenteditable='true']") : null;
    const cardEl = target && target.closest ? target.closest("[data-card-id], .space-card") : null;
    const selText = (window.getSelection ? String(window.getSelection() || "") : "").trim();
    const inputSel = editable && typeof editable.selectionStart === "number" && editable.selectionEnd > editable.selectionStart
      ? editable.value.slice(editable.selectionStart, editable.selectionEnd)
      : "";
    const hasSel = Boolean(selText || inputSel);
    ctxTargetInput = editable || null;
    ctxTargetCardId = cardEl ? String(cardEl.dataset.cardId || cardEl.getAttribute("data-id") || "") : "";

    const shellStage = String((state.shellProfile && state.shellProfile.stage) || "").toLowerCase();
    const curStage = shellStage === "zen" ? "zen" : String(state.activeTheme || shellStage || "hearth").toLowerCase();
    const isHome = curStage === "hearth";
    const parts = [];

    if (editable || hasSel) {
      parts.push(`<div class="hearth-ctx-sec">Edit &amp; Clipboard</div>`);
      if (editable && hasSel) {
        parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="cut"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">✂</span>Cut</span><span class="hearth-ctx-kbd">Ctrl+X</span></button>`);
      }
      if (hasSel) {
        parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="copy"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">⎘</span>Copy</span><span class="hearth-ctx-kbd">Ctrl+C</span></button>`);
      }
      if (editable) {
        parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="paste"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">📋</span>Paste</span><span class="hearth-ctx-kbd">Ctrl+V</span></button>`);
        parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="select-all"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">▣</span>Select All</span><span class="hearth-ctx-kbd">Ctrl+A</span></button>`);
      }
      parts.push(`<div class="hearth-ctx-sep"></div>`);
    }

    if (ctxTargetCardId) {
      parts.push(`<div class="hearth-ctx-sec">Space</div>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="card-open"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">↗</span>Open Space</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="card-popout"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">⧉</span>Pop Out App</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item danger" data-ctx="card-remove"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">✕</span>Remove Space</span></button>`);
      parts.push(`<div class="hearth-ctx-sep"></div>`);
    }

    if (isHome) {
      parts.push(`<div class="hearth-ctx-sec">Home Apps</div>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="gobbonet"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">💬</span>GobboNet Family Chat</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="browser"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">🌐</span>Web Browser</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="photos"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">🖼</span>Photos &amp; Media</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="calendar"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">📅</span>Calendar</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="files"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">▤</span>Open Files</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="new-seed"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">✿</span>Create New Space</span></button>`);
      parts.push(`<div class="hearth-ctx-sep"></div>`);

      parts.push(`<div class="hearth-ctx-sec">Capture &amp; Help</div>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="screenshot"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">▣</span>Screenshot</span><span class="hearth-ctx-kbd">Print</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="record"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">●</span>Screen Record</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="guide"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">◎</span>Guide Me Safely</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="calm"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">🌙</span>Toggle Calm Mode</span></button>`);
      parts.push(`<div class="hearth-ctx-sep"></div>`);
    } else {
      parts.push(`<div class="hearth-ctx-sec">Launch &amp; Create</div>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="terminal"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">&gt;_</span>New Terminal</span><span class="hearth-ctx-kbd">Super+↵</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="browser"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">◎</span>New Browser</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="files"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">▤</span>Open Files (Strata)</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="palette"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">✦</span>Ask Aither / Palette</span><span class="hearth-ctx-kbd">Super+␣</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="new-seed"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">✿</span>Grow New Space</span></button>`);
      parts.push(`<div class="hearth-ctx-sep"></div>`);

      parts.push(`<div class="hearth-ctx-sec">Capture &amp; Screen Agent</div>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="screenshot"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">▣</span>Screenshot</span><span class="hearth-ctx-kbd">Print</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="record"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">●</span>Screen Record</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="drive"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">◈</span>AitherDrive (Screen Agent)</span></button>`);
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="brain"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">✧</span>Aither Brain &amp; Search</span></button>`);
      parts.push(`<div class="hearth-ctx-sep"></div>`);
    }

    parts.push(`<div class="hearth-ctx-sec">Desktop Mode</div>`);
    parts.push(`<div class="hearth-ctx-modes">
      <button type="button" class="hearth-ctx-mode${curStage === "hearth" ? " active" : ""}" data-ctx-mode="hearth">HomeOS</button>
      <button type="button" class="hearth-ctx-mode${curStage === "aitheros" ? " active" : ""}" data-ctx-mode="aitheros">AitherOS</button>
      <button type="button" class="hearth-ctx-mode${curStage === "uprizeos" ? " active" : ""}" data-ctx-mode="uprizeos">UprizeOS</button>
      <button type="button" class="hearth-ctx-mode${curStage === "fairies" ? " active" : ""}" data-ctx-mode="fairies">FAIRIES</button>
      <button type="button" class="hearth-ctx-mode${curStage === "zen" ? " active" : ""}" data-ctx-mode="zen">Zen</button>
    </div>`);
    if (curStage === "fairies") {
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="fairies-hpc"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">⚡</span>FAIRIES HPC Spec &amp; Estimator (/hpc)</span></button>`);
    }
    parts.push(`<div class="hearth-ctx-sep"></div>`);

    parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="display"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">▣</span>Display &amp; Screen Size…</span></button>`);
    parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="theme"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">◐</span>Theme Studio &amp; Wallpaper</span></button>`);
    parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="edition-upgrade"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">✦</span>Upgrade Edition / Unlock OS</span></button>`);
    if (!isHome) {
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="stage-toggle"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">◧</span>Toggle Stage Manager</span></button>`);
    }
    parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="control-center"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">⚙</span>${isHome ? "Settings &amp; Display" : "Display &amp; Control Center"}</span></button>`);
    if (!isHome) {
      parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="system-care"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">♥</span>System Care &amp; Ops</span></button>`);
    }
    parts.push(`<button type="button" class="hearth-ctx-item" data-ctx="refresh"><span class="hearth-ctx-left"><span class="hearth-ctx-ico">↻</span>Refresh Desktop</span></button>`);

    ctxMenuEl.innerHTML = parts.join("");
    ctxMenuEl.hidden = false;

    const vw = window.innerWidth || 1920;
    const vh = window.innerHeight || 1200;
    const rect = ctxMenuEl.getBoundingClientRect();
    const mw = rect.width || 260;
    const mh = rect.height || 420;
    const left = Math.max(8, Math.min(e.clientX, vw - mw - 8));
    const top = Math.max(40, Math.min(e.clientY, vh - mh - 12));
    ctxMenuEl.style.left = `${Math.round(left)}px`;
    ctxMenuEl.style.top = `${Math.round(top)}px`;
  }

  window.__hearthOpenCtxMenu = function (x, y) {
    renderDesktopContextMenu({
      clientX: Number(x) || 200,
      clientY: Number(y) || 200,
      target: document.elementFromPoint(Number(x) || 200, Number(y) || 200) || document.body,
    });
  };
  document.addEventListener("contextmenu", renderDesktopContextMenu);
  document.addEventListener("pointerdown", (e) => {
    if (ctxMenuEl && !ctxMenuEl.hidden && !ctxMenuEl.contains(e.target)) {
      closeDesktopContextMenu();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && ctxMenuEl && !ctxMenuEl.hidden) {
      closeDesktopContextMenu();
    }
  });
  if (ctxMenuEl) {
    ctxMenuEl.addEventListener("click", async (e) => {
      const modeBtn = e.target.closest("[data-ctx-mode]");
      if (modeBtn) {
        const m = modeBtn.dataset.ctxMode;
        closeDesktopContextMenu();
        switchWorkspaceMode(m);
        return;
      }
      const btn = e.target.closest("[data-ctx]");
      if (!btn) return;
      const act = btn.dataset.ctx;
      const inp = ctxTargetInput;
      const cid = ctxTargetCardId;
      closeDesktopContextMenu();

      if (act === "copy") {
        const text = (inp && typeof inp.selectionStart === "number" && inp.selectionEnd > inp.selectionStart)
          ? inp.value.slice(inp.selectionStart, inp.selectionEnd)
          : String(window.getSelection ? window.getSelection() : "");
        if (text && navigator.clipboard && navigator.clipboard.writeText) {
          try { await navigator.clipboard.writeText(text); showHearthToast("Copied to clipboard"); } catch (_) {}
        }
      } else if (act === "cut" && inp) {
        const s = inp.selectionStart, en = inp.selectionEnd;
        const text = inp.value.slice(s, en);
        if (text && navigator.clipboard && navigator.clipboard.writeText) {
          try { await navigator.clipboard.writeText(text); } catch (_) {}
        }
        inp.setRangeText("", s, en, "start");
        inp.focus();
      } else if (act === "paste" && inp) {
        try {
          const clip = navigator.clipboard && navigator.clipboard.readText ? await navigator.clipboard.readText() : "";
          if (clip) {
            const s = inp.selectionStart || 0, en = inp.selectionEnd || s;
            inp.setRangeText(clip, s, en, "end");
          }
        } catch (_) {}
        inp.focus();
      } else if (act === "select-all" && inp) {
        inp.focus();
        if (typeof inp.select === "function") inp.select();
      } else if (act === "card-open" && cid) {
        expandCard(cid);
      } else if (act === "card-popout" && cid) {
        const card = (state.cards || []).find((c) => String(c.id) === cid);
        if (card) popoutSpaceApp(card);
      } else if (act === "card-remove" && cid) {
        const cardEl = dom.cardsStage && dom.cardsStage.querySelector(`.hearth-card[data-card-id="${CSS.escape(cid)}"]`);
        pruneCard(cid, cardEl);
      } else if (act === "gobbonet") {
        invokeNativeAction("app.open", { app: "gobbonet" });
        showHearthToast(APP_TOAST_LABELS.gobbonet);
      } else if (act === "photos") {
        invokeNativeAction("app.open", { app: "photos" });
        showHearthToast(APP_TOAST_LABELS.photos);
      } else if (act === "calendar") {
        invokeNativeAction("app.open", { app: "calendar" });
        showHearthToast(APP_TOAST_LABELS.calendar);
      } else if (act === "calm") {
        invokeNativeAction("app.open", { app: "calm" });
        showHearthToast(APP_TOAST_LABELS.calm);
      } else if (act === "guide") {
        setComposerMode("guide");
        dispatchDriveAction("guide");
        if (dom.promptInput) dom.promptInput.focus();
      } else if (act === "terminal") {
        invokeNativeAction("app.open", { app: "terminal" });
        showHearthToast(APP_TOAST_LABELS.terminal);
      } else if (act === "browser") {
        invokeNativeAction("app.open", { app: "browser" });
        showHearthToast(APP_TOAST_LABELS.browser);
      } else if (act === "files") {
        invokeNativeAction("app.open", { app: "files" });
        showHearthToast(APP_TOAST_LABELS.files);
      } else if (act === "palette") {
        invokeNativeAction("app.open", { app: "palette" });
      } else if (act === "new-seed") {
        if (dom.promptInput) {
          setComposerMode("grow");
          dom.promptInput.focus();
        }
      } else if (act === "screenshot") {
        invokeNativeAction("app.open", { app: "screenshot" });
      } else if (act === "record") {
        invokeNativeAction("app.open", { app: "record" });
      } else if (act === "drive") {
        setComposerMode("drive");
        dispatchDriveAction("toggle");
        if (dom.promptInput) dom.promptInput.focus();
      } else if (act === "brain") {
        openBrainDrawer();
      } else if (act === "fairies-hpc") {
        window.location.href = "./hpc";
      } else if (act === "display") {
        invokeNativeAction("app.open", { app: "display" });
      } else if (act === "theme") {
        invokeNativeAction("app.open", { app: "theme-studio" });
      } else if (act === "edition-upgrade") {
        openInOsWindow("edition-upgrade");
      } else if (act === "stage-toggle") {
        invokeNativeAction("app.open", { app: "stage-toggle" });
      } else if (act === "control-center") {
        invokeNativeAction("control-center", {});
      } else if (act === "system-care") {
        invokeNativeAction("app.open", { app: "system-care" });
      } else if (act === "refresh") {
        hydrateFromServer(true);
        refreshTelemetry();
        showHearthToast("Desktop refreshed");
      }
    });
  }

  // Parent <-> Embedded Iframe Bridge (openaw:tier & openaw:ai_result)
  window.addEventListener("message", (ev) => {
    const origin = String((ev && ev.origin) || "");
    const trustedOrigin = (origin && origin === window.location.origin)
      || /^(https:\/\/([a-z0-9-]+\.)?(openaw\.org|aitherium\.com)|https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?)$/i.test(origin);
    if (!trustedOrigin) return;
    const d = ev && ev.data;
    if (!d || typeof d !== "object") return;
    if (d.type === "openaw:ai_result" && d.requestId && _pendingParentAi.has(d.requestId)) {
      const cb = _pendingParentAi.get(d.requestId);
      if (cb) cb(d);
    } else if (d.type === "openaw:workspace_fetch_result" && d.requestId && _pendingWorkspaceFetches.has(d.requestId)) {
      const cb = _pendingWorkspaceFetches.get(d.requestId);
      if (cb) cb(d);
    } else if (d.type === "openaw:tier" && d.tier) {
      show(d.tier, d.theme ? { color_scheme: d.theme } : {});
    }
  });

  // ── Native awnix Platform Bridge Client + Static Preview Fallbacks (zero localhost probing on public web) ──
  const bridgeCache = {
    catalog: null,
    catalogAt: 0,
    summary: null,
    summaryAt: 0,
    packsSkills: {},
    mcpLastAgent: "",
    mcpLastLimit: 6,
    mcpPendingCard: null,
  };

  const AGENT_CAPABILITY_ENVELOPES = [
    { id: "",         label: "All Envelopes",    namespaces: ["*"] },
    { id: "prospero", label: "Prospero",         namespaces: ["salescompel.*", "signxline.*", "greetwell.*", "mail.*"] },
    { id: "demiurge", label: "Demiurge",         namespaces: ["gidora.*", "sophidora.*", "awgit.*", "awrun.*", "codegraph.*"] },
    { id: "atlas",    label: "Atlas",            namespaces: ["servidora.*", "gidora.*", "serenehr.*", "whisperwell.*", "fleet.*"] },
    { id: "athena",   label: "Athena / MicroSec",namespaces: ["zeroauthy.*", "signxline.*", "servidora.*", "threat.*", "microsec.*"] },
    { id: "lyra",     label: "Lyra",             namespaces: ["dr_*", "brain.*", "research.*", "search.*"] },
    { id: "iris",     label: "Iris",             namespaces: ["eusyra.*", "media.*", "artcraft.*", "vrm.*"] },
  ];

  const STATIC_PREVIEW_APPS = [
    { id: "awnix-strata-files", name: "Files (Strata)", subtitle: "Homestead & AitherStrata mesh files", category: "Files", tiers: ["hearth", "aitheros"], kind: "native", running: false },
    { id: "aither-browser", name: "AitherBrowser", subtitle: "Calm private local Chromium browser", category: "Internet", tiers: ["hearth", "aitheros"], kind: "native", running: false },
    { id: "aither-mail", name: "Mail", subtitle: "Personal & sovereign encrypted email", category: "Communication", tiers: ["hearth", "aitheros"], kind: "native", running: false },
    { id: "awnix-calendar", name: "Notes & Calendar", subtitle: "Family schedule & personal notes", category: "Productivity", tiers: ["hearth"], kind: "native", running: false },
    { id: "aitherone", name: "AitherOne", subtitle: "Local-first Docs, Sheets & Notes", category: "Productivity", tiers: ["hearth", "aitheros"], kind: "native", running: false },
    { id: "awnix-media-viewer", name: "Media & Photos", subtitle: "Photos, video & calm ambient audio", category: "Media", tiers: ["hearth"], kind: "native", running: false },
    { id: "artcraft", name: "ArtCraft Studio", subtitle: "Creative canvas & illustration studio", category: "Creative", tiers: ["hearth"], kind: "native", running: false },
    { id: "gobbonet", name: "Family Hearth (GobboNet)", subtitle: "Private family chat & shared rooms", category: "Family", tiers: ["hearth"], kind: "native", running: false },
    { id: "awnix-theme-studio", name: "Theme Studio & Settings", subtitle: "Appearance, wallpaper & privacy", category: "Settings", tiers: ["hearth", "aitheros"], kind: "native", running: false },
    { id: "edition-upgrade", name: "Upgrade Edition / Unlock OS", subtitle: "HomeOS → AitherOS → UprizeOS → FAIRIES in-place", category: "Settings", tiers: ["hearth", "aitheros"], kind: "in-os", running: false },
    { id: "awnix-system-care", name: "System Care", subtitle: "Health, updates & local diagnostics", category: "Settings", tiers: ["hearth", "aitheros"], kind: "native", running: false },
    { id: "awcode", name: "ForgeIDE / awcode", subtitle: "Multi-harness coding IDE & CodeGraph", category: "Dev", tiers: ["aitheros"], kind: "native", running: false },
    { id: "awnix-awsh", name: "AitherShell (awsh)", subtitle: "Persistent PTY agent harness (:8362)", category: "Dev", tiers: ["aitheros"], kind: "native", running: false },
    { id: "aither-tui", name: "Aither TUI", subtitle: "Terminal workstation cockpit", category: "Dev", tiers: ["aitheros"], kind: "native", running: false },
    { id: "awnix-awdk", name: "awdk SDK", subtitle: "Local-first Python agent runtime CLI", category: "Dev", tiers: ["aitheros"], kind: "native", running: false },
    { id: "aither-microsec", name: "AitherMicroSec", subtitle: "Zero-libc security triage (:8240)", category: "Security", tiers: ["aitheros"], kind: "native", running: false },
    { id: "aither-decisions", name: "Decision Cards", subtitle: "Human-in-the-loop approval inbox", category: "Security", tiers: ["aitheros"], kind: "native", running: false },
    { id: "awbeam", name: "awbeam Remote", subtitle: "Encrypted AitherMesh desktop streaming", category: "System", tiers: ["aitheros"], kind: "native", running: false },
    { id: "awdive", name: "awdive Screen Agent", subtitle: "Local desktop automation (:9452)", category: "System", tiers: ["aitheros"], kind: "native", running: false },
  ];

  const STATIC_PREVIEW_SUMMARY = {
    ok: true,
    preview: true,
    host: "static-preview",
    awsh: { ok: false, url: "http://127.0.0.1:8362", sessions: [], active_sessions: 0, harnesses_installed: ["claude", "codex", "awdk", "gemini"], spool_published: false },
    mcp_gateway: { ok: false, url: "http://127.0.0.1:8182", status: "preview", modules_count: 336, tools_count: 2568, routed_mode: true, top_cap: 8, decoy_quarantined_count: 14, tool_reach_score: 96.8 },
    silicon: {
      rtx5090: { ok: false, url: "http://127.0.0.1:8126", model: "AitherZeal-35B-PTQ1_0", active_slots: 0, gpu_name: "RTX 5090 (32 GiB)" },
      dgx_spark_35b: { ok: false, url: "http://127.0.0.1:8124", model: "aitherzeal-35b-engineer-mixed", active_slots: 0, gpu_name: "DGX Spark GB10 (128 GiB)" },
      dgx_spark_284b: { ok: false, url: "http://127.0.0.1:8131", model: "bonsai2.5-27b", active_slots: 0, gpu_name: "DGX Spark Bonsai Lane" },
      onyx_zero_local: { ok: false, url: "http://127.0.0.1:10000", model: "AitherZeal-35B-v3-MoTE", active_slots: 0, gpu_name: "Onyx Zero RTX 5070" },
    },
    microsec: { ok: false, url: "http://127.0.0.1:8240", service: "aither-microsec", advisory_count: 42, rulepack_engines: ["awzeal-microsec-elf (15KB)", "awzeal-microsec-wasm (13KB)"] },
    lyra_brain: { ok: false, url: "http://127.0.0.1:8270", service: "lyra-brain", agent_available: false },
    awrise: { ok: false, count: 6, enabled_count: 4, jobs: [] },
    occupysaas_units: [],
    windows: [],
    catalog_counts: { mcp_modules: 336, mcp_tools: 2568, packs: 37, skills: 112, bricks: 102, personas: 62, divisions: 11 },
  };

  const STATIC_PREVIEW_MCP_TOOLS = [
    { name: "salescompel_list_deals", module: "salescompel", description: "List open CRM deals & pipeline summary (Read-Auto)", tier: "uprizeos", access: "read", requires_approval: false, owner_agent: "prospero", input_schema: { type: "object", properties: { stage: { type: "string" } } } },
    { name: "salescompel_upsert_lead", module: "salescompel", description: "Create or update CRM lead (Write-Gated Decision Card)", tier: "uprizeos", access: "write", requires_approval: true, owner_agent: "prospero", input_schema: { type: "object", properties: { company: { type: "string" }, email: { type: "string" } }, required: ["company"] } },
    { name: "gidora_list_issues", module: "gidora", description: "List repository issues and PR status (Read-Auto)", tier: "aitheros", access: "read", requires_approval: false, owner_agent: "demiurge", input_schema: { type: "object", properties: { repo: { type: "string" } } } },
    { name: "codegraph_search_symbols", module: "codegraph", description: "Semantic symbol search over local awgraph AST (Read-Auto)", tier: "aitheros", access: "read", requires_approval: false, owner_agent: "demiurge", input_schema: { type: "object", properties: { query: { type: "string" } }, required: ["query"] } },
    { name: "awgit_create_worktree", module: "awgit", description: "Create isolated git worktree with lease lock (Write-Gated)", tier: "aitheros", access: "write", requires_approval: true, owner_agent: "demiurge", input_schema: { type: "object", properties: { branch: { type: "string" } }, required: ["branch"] } },
    { name: "fleet_status_summary", module: "fleet", description: "Read AitherMesh silicon & service health summary (Read-Auto)", tier: "aitheros", access: "read", requires_approval: false, owner_agent: "atlas", input_schema: { type: "object", properties: {} } },
    { name: "microsec_scan_payload", module: "microsec", description: "Zero-libc deterministic SSRF/secret/XSS payload scan (Read-Auto)", tier: "aitheros", access: "read", requires_approval: false, owner_agent: "athena", input_schema: { type: "object", properties: { payload: { type: "string" } }, required: ["payload"] } },
    { name: "zeroauthy_deploy_oidc_client", module: "zeroauthy", description: "Provision OIDC client binding (Write-Gated Decision Card)", tier: "aitheros", access: "write", requires_approval: true, owner_agent: "athena", input_schema: { type: "object", properties: { client_id: { type: "string" } }, required: ["client_id"] } },
    { name: "dr_search_sweep", module: "deep_research", description: "Multi-source semantic deep research sweep (Read-Auto)", tier: "aitheros", access: "read", requires_approval: false, owner_agent: "lyra", input_schema: { type: "object", properties: { question: { type: "string" } }, required: ["question"] } },
    { name: "mail_draft_send", module: "mail", description: "Stage and send outbound AitherMail message (Write-Gated)", tier: "hearth", access: "write", requires_approval: true, owner_agent: "prospero", input_schema: { type: "object", properties: { to: { type: "string" }, subject: { type: "string" } }, required: ["to"] } },
  ];

  const STATIC_PREVIEW_PACKS = [
    { id: "openaw", version: "0.3.1", license: "Apache-2.0", status: "preview", tool_count: 35, summary: "openAW collaboration, AitherOne Office Suite & Dual-Blog Studio", enabled: true },
    { id: "deep-research", version: "1.1.0", license: "proprietary", status: "preview", tool_count: 10, summary: "Multi-engine web research, knowledge graph & cited reports", enabled: true },
    { id: "opencopilot-dev", version: "0.1.0", license: "Apache-2.0", status: "preview", tool_count: 4, summary: "OpenCopilot Dev Env Pack: doctor checks, Fusion presets & .mcp.json", enabled: true },
    { id: "fusion-coding", version: "1.1.0", license: "proprietary", status: "preview", tool_count: 4, summary: "Multi-tier Fusion coding (Neurons + MCTS checkpoints + Ignis)", enabled: true },
    { id: "microsec_playbook", version: "0.2.1", license: "Apache-2.0", status: "published", tool_count: 5, summary: "Zero-libc 13KB WASM / 15KB ELF MicroSec Autonomous SOC", enabled: true },
    { id: "awpatch", version: "0.1.0", license: "Apache-2.0", status: "published", tool_count: 5, summary: "Signed security-patch operations with Ed25519 awseal receipts", enabled: true },
    { id: "awbeam", version: "0.1.0", license: "Apache-2.0", status: "published", tool_count: 6, summary: "AitherMesh encrypted remote desktop streaming & rescue viewer", enabled: false },
    { id: "aitherbrowser", version: "0.1.0", license: "proprietary", status: "preview", tool_count: 12, summary: "Untethered local Chromium driven by pilot_* MCP tools", enabled: true },
    { id: "gobbonet", version: "0.2.0", license: "proprietary", status: "preview", tool_count: 6, summary: "Private household chat & campaign memory rooms", enabled: true },
    { id: "secure-mcp", version: "0.1.0", license: "Apache-2.0", status: "preview", tool_count: 4, summary: "Fail-closed self-hosted MCP with awseal, awwall & OIDC", enabled: false },
    { id: "salescompel", version: "0.2.0", license: "Apache-2.0", status: "preview", tool_count: 3, summary: "OccupySaaS CRM with Decision-Card-gated pipeline tools", enabled: false },
    { id: "math-swarm", version: "0.1.0", license: "Apache-2.0", status: "preview", tool_count: 5, summary: "Kernel-verified evolutionary math swarm (Lean 4 / Z3 / SymPy)", enabled: false },
  ];

  const STATIC_PREVIEW_SKILLS = [
    { id: "opencopilot-dev-pack", name: "OpenCopilot Dev Pack", description: "Bootstrap local AitherZeal-35B (:8126 / Spark :8124) & awdk harness", installed: true },
    { id: "awnix-desktop-ops", name: "awnix Desktop Ops", description: "Deploy, debug & harden awnix Linux desktop surfaces", installed: true },
    { id: "awzeal-microsec-soc-ops", name: "Awzeal MicroSec SOC", description: "Operate zero-libc 13KB WASM / 15KB ELF security runtime", installed: true },
    { id: "demiurge-code-forge", name: "Demiurge Code Forge", description: "AST complexity audits, sandboxed pytest & diff verification", installed: true },
    { id: "lyra-research-studio", name: "Lyra Research Studio", description: "Evidence-grounded claim verification & live arXiv synthesis", installed: true },
    { id: "vera-spec-studio", name: "Vera Spec Studio", description: "Route extraction, endpoint contracts & architecture diagrams", installed: true },
    { id: "harbor-coding-agent-bench", name: "Harbor Coding Bench", description: "Containerized Terminal-Bench & SWE coding-agent evaluations", installed: true },
    { id: "aither-browser-ops", name: "AitherBrowser Ops", description: "Playwright :8132 session inspection & hardening", installed: true },
  ];

  const AW_BRICK_QUICK_DEFS = [
    { id: "awkno",   name: "awkno",   layer: "Knowledge",  summary: "Local knowledge & ecosystem brick/tool discovery CLI", installed: true },
    { id: "awfind",  name: "awfind",  layer: "Search",     summary: "Fast local semantic & ripgrep workspace file finder", installed: true },
    { id: "awgraph", name: "awgraph", layer: "CodeGraph",  summary: "AST symbol graph & dependency call-graph indexer", installed: true },
    { id: "awm",     name: "awm",     layer: "Memory",     summary: "Persistent local agent memory remember/recall store", installed: true },
    { id: "awgit",   name: "awgit",   layer: "VCS",        summary: "Multi-agent git worktree & lease-locked patch manager", installed: true },
    { id: "awrise",  name: "awrise",  layer: "Autonomy",   summary: "Scheduled sovereign wake & autonomous cron supervisor", installed: true },
    { id: "awseal",  name: "awseal",  layer: "Security",   summary: "Ed25519 receipt signing & artifact attestation verifier", installed: true },
    { id: "awrun",   name: "awrun",   layer: "Sandbox",    summary: "Isolated local command & container sandbox runner", installed: true },
    { id: "awbeam",  name: "awbeam",  layer: "Display",    summary: "Encrypted AitherMesh low-latency display streaming", installed: true },
    { id: "awdive",  name: "awdive",  layer: "Screen",     summary: "Local Wayland screen guide & visual automation (:9452)", installed: true },
  ];

  async function fetchAppsCatalog(opts = {}) {
    const now = Date.now();
    const force = Boolean(opts.force);
    const tier = String(opts.tier || "").trim().toLowerCase();
    const q = String(opts.q || "").trim().toLowerCase();
    if (isRemoteWebRuntime()) {
      let apps = STATIC_PREVIEW_APPS.slice();
      if (tier) apps = apps.filter((a) => !a.tiers || a.tiers.includes(tier));
      if (q) apps = apps.filter((a) => `${a.id} ${a.name} ${a.subtitle} ${a.category}`.toLowerCase().includes(q));
      return { ok: true, preview: true, apps, counts: { total: apps.length, native: apps.length, flagship: 10, service: 0, running: 0 } };
    }
    if (!force && !tier && !q && bridgeCache.catalog && (now - bridgeCache.catalogAt) < 12000) {
      return bridgeCache.catalog;
    }
    const qs = new URLSearchParams();
    if (tier) qs.set("tier", tier);
    if (q) qs.set("q", q);
    const path = qs.toString() ? `/api/apps/catalog?${qs.toString()}` : "/api/apps/catalog";
    const res = await api(path);
    if (res && res.ok && Array.isArray(res.apps)) {
      if (!tier && !q) {
        bridgeCache.catalog = res;
        bridgeCache.catalogAt = now;
      }
      return res;
    }
    let fallbackApps = STATIC_PREVIEW_APPS.slice();
    if (tier) fallbackApps = fallbackApps.filter((a) => !a.tiers || a.tiers.includes(tier));
    if (q) fallbackApps = fallbackApps.filter((a) => `${a.id} ${a.name} ${a.subtitle}`.toLowerCase().includes(q));
    return { ok: true, preview: true, apps: fallbackApps, counts: { total: fallbackApps.length, native: fallbackApps.length, flagship: 10, service: 0, running: 0 } };
  }

  async function launchNativeApp(appId, tier = "", altId = "") {
    const id = String(appId || "").trim();
    if (!id) return { ok: false, launched: false, error: "Empty app id" };
    if (isRemoteWebRuntime()) {
      return { ok: false, preview: true, launched: false, error: "Static web preview" };
    }
    const body = { id, tier: tier || activeWmShell() };
    let res = await api("/api/apps/launch", { method: "POST", body: JSON.stringify(body) });
    if ((!res || !res.ok || (!res.launched && !res.focused)) && altId) {
      res = await api("/api/apps/launch", { method: "POST", body: JSON.stringify({ id: altId, tier: body.tier }) });
    }
    if (res && res.ok && (res.launched || res.focused)) {
      setTimeout(() => refreshNativeDockState(true), 700);
    }
    return res || { ok: false, launched: false };
  }

  async function fetchPlatformSummary(force = false) {
    const now = Date.now();
    if (isRemoteWebRuntime()) return STATIC_PREVIEW_SUMMARY;
    if (!force && bridgeCache.summary && (now - bridgeCache.summaryAt) < 12000) {
      return bridgeCache.summary;
    }
    const res = await api(force ? "/api/platform/summary?force=1" : "/api/platform/summary?force=0");
    if (res && res.ok) {
      bridgeCache.summary = res;
      bridgeCache.summaryAt = now;
      return res;
    }
    return STATIC_PREVIEW_SUMMARY;
  }

  async function searchMcpTools(opts = {}) {
    const q = String(opts.q || "").trim();
    const agent = String(opts.agent || "").trim().toLowerCase();
    const tier = String(opts.tier || "aitheros").trim().toLowerCase();
    const limit = Math.min(8, Math.max(1, Number(opts.limit) || 6));
    if (!isRemoteWebRuntime()) {
      const qs = new URLSearchParams({ tier, limit: String(limit) });
      if (q) qs.set("q", q);
      if (agent) qs.set("agent", agent);
      const res = await api(`/api/mcp/tools?${qs.toString()}`);
      if (res && res.ok && Array.isArray(res.tools)) return res;
    }
    // Honest static preview simulation preserving 6-layer 2-hop top 5-8 cap + agent envelopes + A2A handoff
    const envObj = AGENT_CAPABILITY_ENVELOPES.find((e) => e.id === agent) || null;
    const ql = q.toLowerCase();
    let matched = STATIC_PREVIEW_MCP_TOOLS.filter((t) => {
      if (!ql) return true;
      return `${t.name} ${t.module} ${t.description} ${t.owner_agent}`.toLowerCase().includes(ql);
    });
    let delegateTo = null;
    let delegationReason = null;
    if (agent && envObj) {
      const inEnv = matched.filter((t) => t.owner_agent === agent);
      if (inEnv.length === 0 && matched.length > 0) {
        delegateTo = matched[0].owner_agent;
        delegationReason = `Out-of-domain for @${agent} (${envObj.namespaces.join(", ")}) -> delegate via A2A to @${delegateTo}`;
      }
      matched = inEnv;
    }
    return {
      ok: true,
      preview: true,
      source: "catalog_fallback",
      routed_mode: true,
      meta_tools: ["aither_find_tools", "aither_call", "aither_status"],
      query: q,
      agent,
      limit,
      max_schema_cap: 8,
      total_modules: 336,
      total_tools: 2568,
      matched_count: matched.length,
      envelope: agent && envObj ? { agent, allowed_namespaces: envObj.namespaces, max_tools: 30 } : null,
      delegate_to: delegateTo,
      delegation_reason: delegationReason,
      tools: matched.slice(0, limit),
      hygiene: { decoy_quarantined_count: 14, decoy_tools: ["legacy_raw_dump", "unscoped_eval_v0"], tool_reach_score: 96.8 },
    };
  }

  async function invokeMcpTool(payload = {}) {
    if (!isRemoteWebRuntime()) {
      const res = await api("/api/mcp/call", { method: "POST", body: JSON.stringify(payload) });
      if (res && !res.offline) return res;
    }
    // Honest static preview simulation of Read-Auto vs Write-Gated Decision Card + 3-Step LoRA pipeline
    const toolName = String(payload.tool || "").trim();
    const tMeta = STATIC_PREVIEW_MCP_TOOLS.find((t) => t.name === toolName) || {
      name: toolName,
      access: /(draft|upsert|send|deploy|transition|delete|create|update)/i.test(toolName) ? "write" : "read",
      owner_agent: payload.agent || "demiurge",
    };
    const isWrite = tMeta.access === "write";
    if (isWrite && !payload.approved) {
      const cardId = `dc_preview_${Date.now().toString(36)}`;
      return {
        ok: false,
        preview: true,
        status: "pending_approval",
        tool: toolName,
        access: "write",
        owner_agent: tMeta.owner_agent,
        decision_card_id: cardId,
        decision_card: { id: cardId, tool: toolName, arguments: payload.arguments || {}, owner_agent: tMeta.owner_agent, summary: `Dry-run staged for ${toolName} — approve to replay exact validated call.` },
        repaired: false,
        lora_trace: [
          { step: 1, adapter: ":intent-slot-router", status: "ok", detail: `routed -> @${tMeta.owner_agent} (${toolName})` },
          { step: 2, adapter: ":tool-reach", status: "ok", detail: "JSON-Schema pre-validated (0 repairs needed)" },
          { step: 3, adapter: ":ignis", status: "pending", detail: "held at Write-Gated Decision Card (not executed yet)" },
        ],
        awtoll: { tool: toolName, agent: tMeta.owner_agent, access: "write", latency_ms: 14, ok: false, est_tokens: 185 },
      };
    }
    return {
      ok: true,
      preview: true,
      status: "executed",
      tool: toolName,
      access: tMeta.access,
      owner_agent: tMeta.owner_agent,
      decision_card_id: payload.decision_card_id || null,
      repaired: false,
      lora_trace: [
        { step: 1, adapter: ":intent-slot-router", status: "ok", detail: `routed -> @${tMeta.owner_agent} (${toolName})` },
        { step: 2, adapter: ":tool-reach", status: "ok", detail: payload.approved ? `replayed exact Decision Card ${payload.decision_card_id}` : "schema-valid aither_call" },
        { step: 3, adapter: ":ignis", status: "ok", detail: "post-condition verified (static preview · connect local awnix for live execution)" },
      ],
      result: { preview: true, note: "Static Preview · Connect local awnix for live execution", tool: toolName, arguments: payload.arguments || {} },
      awtoll: { tool: toolName, agent: tMeta.owner_agent, access: tMeta.access, latency_ms: 19, ok: true, est_tokens: 210 },
    };
  }

  async function fetchPacksSkills(opts = {}) {
    const kind = String(opts.kind || "all").trim().toLowerCase();
    const q = String(opts.q || "").trim();
    const tier = String(opts.tier || "").trim().toLowerCase();
    if (!isRemoteWebRuntime()) {
      const qs = new URLSearchParams({ kind });
      if (q) qs.set("q", q);
      if (tier) qs.set("tier", tier);
      const res = await api(`/api/packs-skills?${qs.toString()}`);
      if (res && res.ok) return res;
    }
    const ql = q.toLowerCase();
    const filt = (arr, keys) => !ql ? arr : arr.filter((x) => keys.map((k) => String(x[k] || "")).join(" ").toLowerCase().includes(ql));
    return {
      ok: true,
      preview: true,
      kind,
      counts: { packs: 37, skills: 112, bricks: 102, personas: 62, divisions: 11 },
      packs: filt(STATIC_PREVIEW_PACKS, ["id", "summary", "license"]),
      skills: filt(STATIC_PREVIEW_SKILLS, ["id", "name", "description"]),
      bricks: filt(AW_BRICK_QUICK_DEFS, ["id", "name", "layer", "summary"]),
      personas: [],
    };
  }

  async function runPacksSkillsAction(payload = {}) {
    if (!isRemoteWebRuntime()) {
      const res = await api("/api/packs-skills/action", { method: "POST", body: JSON.stringify(payload) });
      if (res && !res.offline) return res;
    }
    const kind = String(payload.kind || "bricks");
    const id = String(payload.id || "");
    const action = String(payload.action || "info");
    if (kind === "packs") {
      const p = STATIC_PREVIEW_PACKS.find((x) => x.id === id);
      if (p && (action === "enable" || action === "disable")) {
        p.enabled = action === "enable";
      }
      return { ok: true, preview: true, kind, id, action, detail: p ? `${p.id} v${p.version} (${p.tool_count} tools) — ${p.summary} [Static Preview]` : `${id}: ${action} (Static Preview)` };
    }
    const b = AW_BRICK_QUICK_DEFS.find((x) => x.id === id) || STATIC_PREVIEW_SKILLS.find((x) => x.id === id);
    return { ok: true, preview: true, kind, id, action, detail: b ? `${b.name || b.id}: ${b.summary || b.description} [Static Preview · Connect local awnix for live execution]` : `${id}: Static Preview` };
  }

  // ── Universal + Connect Workspace Bridge (/api/connect/* with instant web preview & mcp.json validator) ──
  function copyTextToClipboard(text, label = "Copied") {
    const str = String(text || "");
    if (!str) return;
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard.writeText(str).then(
        () => showHearthToast(`Copied ${label}`),
        () => showHearthToast(`Ready: ${label}`)
      );
    } else {
      showHearthToast(`Ready: ${label}`);
    }
  }

  function downloadMcpJsonFile(wsSlug, jsonText) {
    try {
      const blob = new Blob([String(jsonText || "{}")], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `aitherium-w-${wsSlug || "openaw"}.mcp.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showHearthToast(`Downloaded aitherium-w-${wsSlug || "openaw"}.mcp.json`);
    } catch (_) {
      copyTextToClipboard(jsonText, ".mcp.json");
    }
  }

  function isSafeHttpsConnectUrl(rawUrl) {
    try {
      const u = new URL(String(rawUrl || "").trim());
      if (u.protocol !== "https:") return { ok: false, error: "URL must use https://" };
      if (u.username || u.password) return { ok: false, error: "Embedded credentials are not allowed in URL" };
      const host = (u.hostname || "").toLowerCase();
      if (!host || host === "localhost" || host.endsWith(".local") || host.endsWith(".internal")) {
        return { ok: false, error: "Loopback / private host rejected (SSRF protection)" };
      }
      if (/^(127\.|10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.|0\.|::1|fc|fd|fe80)/.test(host)) {
        return { ok: false, error: "Private or metadata IP rejected (SSRF protection)" };
      }
      return { ok: true, url: u.toString() };
    } catch (_) {
      return { ok: false, error: "Enter a valid https:// URL" };
    }
  }

  function parseMcpJsonSnippet(rawInput) {
    const txt = String(rawInput || "").trim();
    if (!txt) return { ok: false, error: "Paste a valid mcp.json object with mcpServers", servers: [] };
    let obj = null;
    try { obj = JSON.parse(txt); } catch (e) {
      return { ok: false, error: `Invalid JSON: ${e && e.message ? e.message : "syntax error"}`, servers: [] };
    }
    const map = (obj && typeof obj === "object" && obj.mcpServers && typeof obj.mcpServers === "object")
      ? obj.mcpServers
      : (obj && typeof obj === "object" ? obj : null);
    if (!map || !Object.keys(map).length) {
      return { ok: false, error: "No entries found under mcpServers", servers: [] };
    }
    const servers = [];
    for (const [name, cfg] of Object.entries(map)) {
      if (!cfg || typeof cfg !== "object") continue;
      const envObj = (cfg.env && typeof cfg.env === "object") ? cfg.env : {};
      const env_keys = Object.keys(envObj);
      if (cfg.url) {
        const chk = isSafeHttpsConnectUrl(cfg.url);
        if (!chk.ok) return { ok: false, error: `${name}: ${chk.error}`, servers: [] };
        servers.push({ name, transport: "http", url: chk.url, command: null, args: [], env_keys });
      } else if (cfg.command) {
        servers.push({
          name,
          transport: "stdio",
          url: null,
          command: String(cfg.command),
          args: Array.isArray(cfg.args) ? cfg.args.map(String) : [],
          env_keys,
        });
      }
    }
    if (!servers.length) return { ok: false, error: "Each mcpServers entry needs a `url` or `command`", servers: [] };
    return { ok: true, servers, error: null };
  }

  function buildStaticConnectStatus(workspace = "openaw") {
    const ws = String(workspace || "openaw").replace(/[^a-zA-Z0-9._-]/g, "") || "openaw";
    const mcpUrl = `https://mcp.aitherium.com/w/${ws}/mcp`;
    const snippetObj = { mcpServers: { [`aitherium-w-${ws}`]: { type: "http", url: mcpUrl } } };
    const harnesses = [
      { id: "antigravity", name: "Google Antigravity", installed: false, connected: false, config_path: "~/.gemini/antigravity/mcp_config.json", command: `adk connect w/${ws} --antigravity` },
      { id: "claude",      name: "Claude Code",        installed: false, connected: false, config_path: "~/.claude.json",            command: `claude mcp add --transport http aitherium-w-${ws} ${mcpUrl}` },
      { id: "codex",       name: "Codex CLI",          installed: false, connected: false, config_path: "~/.codex/config.toml",      command: `adk connect w/${ws} --codex` },
      { id: "cursor",      name: "Cursor",             installed: false, connected: false, config_path: "~/.cursor/mcp.json",        command: `adk connect w/${ws} --cursor` },
      { id: "windsurf",    name: "Windsurf",           installed: false, connected: false, config_path: "~/.codeium/windsurf/mcp_config.json", command: `adk connect w/${ws} --windsurf` },
      { id: "hermes",      name: "Hermes Agent",       installed: false, connected: false, config_path: "~/.hermes/config.yaml",     command: `adk connect w/${ws} --hermes` },
    ];
    const connected_mcps = lsGetJson("hearth.connect.mcps", []);
    const connected_agents = lsGetJson("hearth.connect.agents", []);
    return {
      ok: true,
      preview: true,
      workspace: ws,
      mcp_url: mcpUrl,
      routed_mode: true,
      meta_tools: ["aither_find_tools", "aither_call", "aither_status"],
      device_pair_url: `https://a30.link/pair?workspace=${encodeURIComponent(ws)}`,
      device_pair_command: `adk login && adk connect w/${ws} --all`,
      mcp_json_snippet: snippetObj,
      harnesses,
      sessions: [],
      connected_mcps,
      connected_agents,
      counts: {
        harnesses_installed: 0,
        harnesses_connected: 0,
        sessions: 0,
        connected_mcps: connected_mcps.length,
        connected_agents: connected_agents.length,
      },
    };
  }

  function buildStaticConnectStack(workspace = "openaw") {
    const ws = String(workspace || "openaw").replace(/[^a-zA-Z0-9._-]/g, "") || "openaw";
    const mcpUrl = `https://mcp.aitherium.com/w/${ws}/mcp`;
    return {
      ok: true,
      preview: true,
      workspace: ws,
      mcp_url: mcpUrl,
      stack_command: `adk connect w/${ws} --stack`,
      store_path: "~/.aither/stack_bindings.json",
      connected_count: 0,
      healthy_count: 0,
      total: 4,
      components: [
        {
          id: "awdk",
          name: "awdk",
          role: "SDK & Agent Runtime · 37 packs · 112 skills",
          port: ":8099",
          status: "offline",
          healthy: false,
          connected: false,
          endpoint: "http://127.0.0.1:8099/health",
          config_path: "~/.aither/stack_bindings.json",
          command: `adk connect w/${ws} --awdk`,
          detail: "Run locally to bind adk CLI & 0600 workspace profile",
          metrics: {},
        },
        {
          id: "awsh",
          name: "awsh",
          role: "Persistent PTY Agent Harness",
          port: ":8362",
          status: "offline",
          healthy: false,
          connected: false,
          endpoint: "http://127.0.0.1:8362/health",
          config_path: "~/.aither/stack_bindings.json",
          command: `adk connect w/${ws} --awsh`,
          detail: "Two-way live PTY sessions & multi-harness spool",
          metrics: {},
        },
        {
          id: "awnode",
          name: "awnode",
          role: "AitherMesh Node & Local Silicon ($0)",
          port: ":8150/:8126",
          status: "offline",
          healthy: false,
          connected: false,
          endpoint: "http://127.0.0.1:8150/v1/models",
          config_path: "~/.aither/stack_bindings.json",
          command: `adk connect w/${ws} --awnode`,
          detail: "AitherMesh private overlay · aitherzeal-35b / bonsai2.5-27b",
          metrics: {},
        },
        {
          id: "awdaemons",
          name: "awdaemons",
          role: "Sovereign Fleet Daemons & awrise",
          port: ":8182/:47931",
          status: "offline",
          healthy: false,
          connected: false,
          endpoint: "http://127.0.0.1:8182",
          config_path: "~/.aither/stack_bindings.json",
          command: `adk connect w/${ws} --awdaemons`,
          detail: "awdesk · aither-desktop · awnix-bridge · MCP · WorldModel · MicroSec",
          metrics: {},
        },
      ],
      daemons: [
        { id: "awdesk",         name: "awdesk",         port: 47931, healthy: false, role: "Desktop Companion Bridge" },
        { id: "aither-desktop", name: "aither-desktop", port: 47936, healthy: false, role: "Live DarkGlass Theme Daemon" },
        { id: "awnix-bridge",   name: "awnix-bridge",   port: 47942, healthy: false, role: "Hearth & Platform Bridge" },
        { id: "mcp-gateway",    name: "MCP Gateway",    port: 8182,  healthy: false, role: "2-Hop Routed MCP (2,568 tools)" },
        { id: "world-model",    name: "WorldModel",     port: 8197,  healthy: false, role: "AitherWorldModel Simulation" },
        { id: "microsec",       name: "MicroSec",       port: 8240,  healthy: false, role: "Zero-Libc Security Triage" },
      ],
    };
  }

  async function fetchConnectStack(workspace = "openaw", _force = false) {
    const ws = String(workspace || "openaw").replace(/[^a-zA-Z0-9._-]/g, "") || "openaw";
    if (!isRemoteWebRuntime()) {
      const res = await api(`/api/connect/stack?workspace=${encodeURIComponent(ws)}`);
      if (res && res.ok) return res;
    }
    return buildStaticConnectStack(ws);
  }

  async function connectAitherStack(component = "all", workspace = "openaw", action = "connect") {
    const ws = String(workspace || "openaw").replace(/[^a-zA-Z0-9._-]/g, "") || "openaw";
    if (!isRemoteWebRuntime()) {
      const res = await api("/api/connect/stack", {
        method: "POST",
        body: JSON.stringify({ workspace: ws, component, action }),
      });
      if (res && !res.offline) return res;
    }
    return { ok: true, preview: true, action, component, stack: buildStaticConnectStack(ws) };
  }

  async function fetchConnectStatus(workspace = "openaw", _force = false) {
    const ws = String(workspace || "openaw").replace(/[^a-zA-Z0-9._-]/g, "") || "openaw";
    if (!isRemoteWebRuntime()) {
      const res = await api(`/api/connect/status?workspace=${encodeURIComponent(ws)}`);
      if (res && res.ok) return res;
    }
    return buildStaticConnectStatus(ws);
  }

  async function connectCodingHarness(harness, workspace = "openaw", dryRun = false) {
    const ws = String(workspace || "openaw").replace(/[^a-zA-Z0-9._-]/g, "") || "openaw";
    if (!isRemoteWebRuntime()) {
      const res = await api("/api/connect/harness", { method: "POST", body: JSON.stringify({ harness, workspace: ws, dry_run: Boolean(dryRun) }) });
      if (res && !res.offline) return res;
    }
    const st = buildStaticConnectStatus(ws);
    const hit = st.harnesses.find((x) => x.id === harness) || st.harnesses[0];
    return {
      ok: true,
      preview: true,
      harness,
      workspace: ws,
      mcp_url: st.mcp_url,
      dry_run: true,
      results: [{ harness, config_path: hit.config_path, backup_path: null, command: hit.command, written: false, preview: JSON.stringify(st.mcp_json_snippet, null, 2) }],
    };
  }

  async function registerConnectedMcp(payload = {}) {
    if (!isRemoteWebRuntime()) {
      const res = await api("/api/connect/mcp", { method: "POST", body: JSON.stringify(payload) });
      if (res && !res.offline) return res;
    }
    const cur = lsGetJson("hearth.connect.mcps", []);
    const added = [];
    if (payload.mcp_json) {
      const parsed = parseMcpJsonSnippet(payload.mcp_json);
      if (!parsed.ok) return { ok: false, error: parsed.error };
      parsed.servers.forEach((s) => {
        const entry = {
          id: `mcp_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          name: s.name,
          transport: s.transport,
          url: s.url,
          command: s.command,
          args: s.args,
          env_keys: s.env_keys,
          auth_mode: "none",
          workspace: payload.workspace || "openaw",
          agent_envelope: payload.agent_envelope || "",
          confinement: { runner: "awrun", firewall: "awwall", confined: s.transport === "stdio" },
          read_tools_count: 3,
          write_tools_count: 1,
          status: "connected",
        };
        cur.unshift(entry);
        added.push(entry);
      });
    } else {
      const chk = isSafeHttpsConnectUrl(payload.url);
      if (!chk.ok) return { ok: false, error: chk.error };
      const entry = {
        id: `mcp_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        name: String(payload.name || "Remote MCP").trim(),
        transport: "http",
        url: chk.url,
        command: null,
        args: [],
        env_keys: [],
        auth_mode: payload.auth_mode || "oauth2_pkce",
        workspace: payload.workspace || "openaw",
        agent_envelope: payload.agent_envelope || "",
        confinement: { runner: "awrun", firewall: "awwall", confined: false },
        read_tools_count: 4,
        write_tools_count: 2,
        status: "connected",
      };
      cur.unshift(entry);
      added.push(entry);
    }
    lsSetJson("hearth.connect.mcps", cur.slice(0, 40));
    return { ok: true, preview: true, added_count: added.length, mcps: added, mcp: added[0] };
  }

  async function registerConnectedAgent(payload = {}) {
    if (!isRemoteWebRuntime()) {
      const res = await api("/api/connect/agent", { method: "POST", body: JSON.stringify(payload) });
      if (res && !res.offline) return res;
    }
    if (payload.protocol === "a2a") {
      const chk = isSafeHttpsConnectUrl(payload.agent_card_url);
      if (!chk.ok) return { ok: false, error: chk.error };
    }
    const cur = lsGetJson("hearth.connect.agents", []);
    const entry = {
      id: `agt_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      name: String(payload.name || "External Agent").trim(),
      protocol: payload.protocol === "acp" ? "acp" : "a2a",
      agent_card_url: payload.protocol === "a2a" ? payload.agent_card_url : null,
      command: payload.protocol === "acp" ? payload.command : null,
      allowed_namespaces: Array.isArray(payload.allowed_namespaces) ? payload.allowed_namespaces : [],
      max_read_hops: Math.min(4, Math.max(1, Number(payload.max_read_hops) || 4)),
      write_gated: true,
      status: "connected",
    };
    cur.unshift(entry);
    lsSetJson("hearth.connect.agents", cur.slice(0, 40));
    return { ok: true, preview: true, agent: entry };
  }

  async function removeConnectedResource(kind, id) {
    if (!isRemoteWebRuntime()) {
      const res = await api("/api/connect/remove", { method: "POST", body: JSON.stringify({ kind, id }) });
      if (res && !res.offline) return res;
    }
    const key = kind === "agent" ? "hearth.connect.agents" : "hearth.connect.mcps";
    const next = lsGetJson(key, []).filter((x) => x.id !== id);
    lsSetJson(key, next);
    return { ok: true, preview: true, kind, id, removed: true };
  }

  // ── Canonical Aitherium DarkGlass Live Theme Engine (--dg-* + /api/theme/darkglass.css + /api/theme) ──
  const DARKGLASS_PRESETS = {
    "aitherium-obsidian":   { bg_deep: "#07080b", bg_mid: "#090b10", bg_center: "#141824", accent: "#38bdf8", accent_alt: "#60a5fa", is_light: false, appearance: "aither" },
    "aitherium-dark-glass": { bg_deep: "#07080b", bg_mid: "#0a0c12", bg_center: "#161b26", accent: "#60a5fa", accent_alt: "#38bdf8", is_light: false, appearance: "aither" },
    "obsidian-blue":        { bg_deep: "#05070c", bg_mid: "#0a0e18", bg_center: "#1a243b", accent: "#38bdf8", accent_alt: "#60a5fa", is_light: false, appearance: "aither" },
    "fairies-frost":        { bg_deep: "#070b13", bg_mid: "#0d1522", bg_center: "#142033", accent: "#7dd3fc", accent_alt: "#93c5fd", is_light: false, appearance: "frost" },
    "midnight-violet":      { bg_deep: "#090612", bg_mid: "#110b21", bg_center: "#261b44", accent: "#a855f7", accent_alt: "#ec4899", is_light: false, appearance: "aither" },
    "emerald-noir":         { bg_deep: "#040d0a", bg_mid: "#081713", bg_center: "#17352c", accent: "#10b981", accent_alt: "#38bdf8", is_light: false, appearance: "aither" },
    "hearth":               { bg_deep: "#07080b", bg_mid: "#090b10", bg_center: "#13151a", accent: "#f5a642", accent_alt: "#e87a45", is_light: false, appearance: "hearth" },
    "daylight":             { bg_deep: "#f5f2eb", bg_mid: "#f7f3ea", bg_center: "#fffdf8", accent: "#0284c7", accent_alt: "#9a6300", is_light: true,  appearance: "daylight" },
  };

  let _userPinnedDgPreset = "";

  function attachDarkGlassStylesheet() {
    if (isRemoteWebRuntime()) return;
    if (document.querySelector('link[data-dg-theme="1"]')) return;
    try {
      const link = document.createElement("link");
      link.setAttribute("data-dg-theme", "1");
      link.rel = "stylesheet";
      link.href = "/api/theme/darkglass.css";
      document.head.appendChild(link);
    } catch (_) {}
  }

  function applyDarkGlassTheme(preset, opts = {}) {
    const raw = String(preset || "").trim().toLowerCase();
    const norm = DARKGLASS_PRESETS[raw] ? raw : (activeWmShell() === "aitheros" ? "aitherium-obsidian" : "hearth");
    const spec = DARKGLASS_PRESETS[norm];
    if (opts.userExplicit) {
      _userPinnedDgPreset = norm;
      try { if (window.localStorage) window.localStorage.setItem("aither.darkglassTheme", norm); } catch (_) {}
    }
    state.darkglassPreset = norm;
    document.documentElement.dataset.darkglassTheme = norm;
    if (spec.is_light) {
      dom.body.dataset.appearance = "daylight";
      document.documentElement.dataset.appearance = "daylight";
    } else if (dom.body.dataset.appearance === "daylight" || opts.userExplicit) {
      dom.body.dataset.appearance = spec.appearance;
      document.documentElement.dataset.appearance = spec.appearance;
    }
    const pri = hexToRgbTuple(spec.accent, anim.theme.pri);
    const sec = hexToRgbTuple(spec.accent_alt, anim.theme.sec);
    anim.theme = {
      ...anim.theme,
      bgVoid: spec.bg_deep,
      bgOuter: spec.bg_deep,
      bgMid: spec.bg_mid,
      bgCenter: spec.bg_center,
      pri,
      sec,
      hi: pri,
      dot: pri,
      hexPri: spec.accent,
      hexSec: spec.accent_alt,
      hexHi: spec.accent,
      isLight: spec.is_light,
    };
    rebuildDotCache();
    document.querySelectorAll(".cc-theme-chip[data-dg-preset]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.dgPreset === norm);
    });
    if (opts.syncRemote && !isRemoteWebRuntime()) {
      api("/api/theme", { method: "POST", body: JSON.stringify({ preset: norm }) }).catch(() => {});
    }
  }

  async function hydrateDarkGlassTheme() {
    attachDarkGlassStylesheet();
    const urlTheme = String(INITIAL_THEME || "").trim().toLowerCase();
    let saved = "";
    try { saved = (window.localStorage && window.localStorage.getItem("aither.darkglassTheme")) || ""; } catch (_) {}
    if (urlTheme && DARKGLASS_PRESETS[urlTheme]) {
      _userPinnedDgPreset = urlTheme;
      applyDarkGlassTheme(urlTheme, { syncRemote: false });
      return;
    }
    if (saved && DARKGLASS_PRESETS[saved]) {
      _userPinnedDgPreset = saved;
      applyDarkGlassTheme(saved, { syncRemote: false });
      return;
    }
    const defaultForShell = activeWmShell() === "aitheros" ? "aitherium-obsidian" : "hearth";
    applyDarkGlassTheme(defaultForShell, { syncRemote: false });
    if (!isRemoteWebRuntime() && !INITIAL_SHELL) {
      const res = await api("/api/theme");
      if (res && res.ok && res.preset && DARKGLASS_PRESETS[String(res.preset).toLowerCase()]) {
        applyDarkGlassTheme(String(res.preset).toLowerCase(), { syncRemote: false });
      }
    }
  }

  // ── Tier 1 HomeOS macOS Top Menu Bar, Quick Control Center, Glass Dock & Spotlight ──
  let _ccAmbientAudio = null;

  function formatToolReachPct(raw) {
    if (raw === undefined || raw === null || raw === "") return ">=95%";
    const n = Number(raw);
    if (!Number.isFinite(n)) return ">=95%";
    const pct = n <= 1 ? n * 100 : n;
    return `${pct.toFixed(1)}%`;
  }

  function formatMacClock(d = new Date()) {
    try {
      return d.toLocaleTimeString([], { weekday: "short", hour: "numeric", minute: "2-digit" });
    } catch (_) {
      const h = String(d.getHours()).padStart(2, "0");
      const m = String(d.getMinutes()).padStart(2, "0");
      return `${h}:${m}`;
    }
  }

  function syncMacOsClock() {
    if (dom.macosClock) dom.macosClock.textContent = formatMacClock();
  }

  function syncMacOsMenuBar() {
    const sh = String(state.activeTheme || "hearth").toLowerCase();
    const isAither = sh === "aitheros";
    const wcEl = document.querySelector(".hearth-win-controls");
    if (wcEl && (IS_EMBEDDED || sh === "hearth" || sh === "aitheros")) {
      wcEl.hidden = true;
      if (wcEl.style) wcEl.style.display = "none";
    }
    if (!_userPinnedDgPreset) {
      const tierDg = isAither ? "aitherium-obsidian" : "hearth";
      if (document.documentElement.dataset.darkglassTheme !== tierDg && state.themeMode !== "daylight") {
        document.documentElement.dataset.darkglassTheme = tierDg;
        state.darkglassPreset = tierDg;
      }
    }
    if (dom.macosOsMark) dom.macosOsMark.textContent = isAither ? "◈" : "✿";
    if (dom.macosOsName) dom.macosOsName.textContent = isAither ? "AitherOS" : "HomeOS";
    if (dom.macosActiveApp) {
      const actId = inOsWmState.activeId;
      const meta = (actId && !inOsWmState.minimized[actId] && isWinInCurrentShell(actId)) ? IN_OS_WINDOW_META[actId] : null;
      dom.macosActiveApp.textContent = meta ? meta.title : "Desktop";
    }
    const activeDg = state.darkglassPreset || document.documentElement.dataset.darkglassTheme || (isAither ? "aitherium-obsidian" : "hearth");
    document.querySelectorAll(".cc-theme-chip[data-dg-preset]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.dgPreset === activeDg);
    });
    if (dom.ccPrivacyPill) {
      const isRemote = isRemoteWebRuntime();
      dom.ccPrivacyPill.innerHTML = `<span class="cc-privacy-dot" aria-hidden="true"></span>${isRemote ? "Web Preview" : "Local-only · $0"}`;
    }
    if (dom.ccEditionPill) {
      const edLabels = { hearth: "✿ HomeOS", aitheros: "◈ AitherOS", uprizeos: "▲ UprizeOS", fairies: "✦ FAIRIES" };
      dom.ccEditionPill.textContent = edLabels[sh] || "✿ HomeOS";
    }
    if (dom.ccLocalNote) {
      dom.ccLocalNote.textContent = isRemoteWebRuntime() ? "Connect local awnix for native apps" : "100% private on this PC";
    }
  }

  function toggleControlCenter(forceOpen) {
    if (!dom.macosControlPopover || !dom.btnControlCenter) return;
    const open = forceOpen !== undefined ? forceOpen : dom.macosControlPopover.hidden;
    dom.macosControlPopover.hidden = !open;
    dom.btnControlCenter.setAttribute("aria-expanded", String(open));
    if (open) syncMacOsMenuBar();
  }

  function toggleControlCenterSound() {
    if (_ccAmbientAudio) {
      try { _ccAmbientAudio.stop(); } catch (_) {}
      _ccAmbientAudio = null;
      if (dom.btnCcSound) {
        dom.btnCcSound.classList.remove("active");
        dom.btnCcSound.setAttribute("aria-pressed", "false");
      }
      if (dom.ccSoundState) dom.ccSoundState.textContent = "Off";
      return;
    }
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtor) {
      showHearthToast("WebAudio unavailable in this browser");
      return;
    }
    const ac = new AudioCtor();
    const gain = ac.createGain();
    const vol = Number((dom.ccVolumeSlider && dom.ccVolumeSlider.value) || 30) / 420;
    gain.gain.value = vol;
    gain.connect(ac.destination);
    const osc1 = ac.createOscillator();
    const osc2 = ac.createOscillator();
    osc1.type = "sine"; osc1.frequency.value = 110;
    osc2.type = "triangle"; osc2.frequency.value = 165;
    osc1.connect(gain); osc2.connect(gain);
    osc1.start(); osc2.start();
    _ccAmbientAudio = { stop: () => { osc1.stop(); osc2.stop(); ac.close(); }, gain };
    if (dom.btnCcSound) {
      dom.btnCcSound.classList.add("active");
      dom.btnCcSound.setAttribute("aria-pressed", "true");
    }
    if (dom.ccSoundState) dom.ccSoundState.textContent = "Warm Hearth";
  }

  function toggleCalmFocus() {
    const next = !dom.body.classList.contains("is-calm-focus");
    dom.body.classList.toggle("is-calm-focus", next);
    if (dom.btnCcCalm) {
      dom.btnCcCalm.classList.toggle("active", next);
      dom.btnCcCalm.setAttribute("aria-pressed", String(next));
    }
    if (dom.ccCalmState) dom.ccCalmState.textContent = next ? "Calm On" : "Balanced";
    if (!isRemoteWebRuntime()) {
      invokeNativeAction("app.open", { app: "calm" });
    }
    showHearthToast(next ? "Calm Focus enabled" : "Calm Focus balanced");
  }

  function openSettingsModalOrNative() {
    if (!isRemoteWebRuntime()) {
      launchNativeApp("awnix-theme-studio", activeWmShell(), "awnix-system-care").then((res) => {
        if (res && res.ok && (res.launched || res.focused)) {
          showHearthToast("Opening Theme Studio & Settings…");
        } else {
          toggleControlCenter(true);
        }
      });
      return;
    }
    toggleControlCenter(true);
  }

  async function handleHomeOsDockClick(btnEl, opts = {}) {
    const dockApp = String(btnEl.dataset.dockApp || "").trim();
    const dockAlt = String(btnEl.dataset.dockAlt || "").trim();
    const homeView = String(btnEl.dataset.homeosView || "").trim();
    const fallbackWin = String(btnEl.dataset.dockFallback || "").trim();
    const label = btnEl.getAttribute("aria-label") || dockApp;

    if (!opts.forceInOs && !isRemoteWebRuntime() && dockApp) {
      const res = await launchNativeApp(dockApp, "hearth", dockAlt);
      if (res && res.ok && (res.launched || res.focused)) {
        showHearthToast(res.focused ? `Focused ${label}` : `Launched ${label}`);
        return;
      }
    }
    // Instant in-OS floating window fallback on web/offline or if native app is absent
    if (fallbackWin === "settings") {
      openSettingsModalOrNative();
      return;
    }
    if (homeView) {
      openHomeOsView(homeView);
      return;
    }
    if (fallbackWin) {
      openInOsWindow(fallbackWin);
      return;
    }
    openHomeOsView("family-hearth");
  }

  function syncHomeOsDockIndicators() {
    const nativeApps = (bridgeCache.catalog && Array.isArray(bridgeCache.catalog.apps)) ? bridgeCache.catalog.apps : [];
    const runningSet = new Set(nativeApps.filter((a) => a && a.running).map((a) => String(a.id || "").toLowerCase()));
    if (dom.homeosGlassDock) {
      dom.homeosGlassDock.querySelectorAll(".homeos-dock-item[data-dock-app]").forEach((btn) => {
        const id1 = String(btn.dataset.dockApp || "").toLowerCase();
        const id2 = String(btn.dataset.dockAlt || "").toLowerCase();
        const hv = String(btn.dataset.homeosView || "").toLowerCase();
        const fb = String(btn.dataset.dockFallback || "").toLowerCase();
        const winId = hv || (fb && fb !== "settings" ? fb : "");
        const inOsOpen = Boolean(winId && inOsWmState.openOrder.includes(winId));
        const inOsFocused = Boolean(winId && inOsWmState.activeId === winId && !inOsWmState.minimized[winId]);
        const nativeRunning = runningSet.has(id1) || (id2 && runningSet.has(id2));
        btn.classList.toggle("is-running", Boolean(nativeRunning || inOsOpen));
        btn.classList.toggle("is-active", inOsFocused);
      });
    }
    if (dom.aitherosGlassDock) {
      dom.aitherosGlassDock.querySelectorAll(".homeos-dock-item[data-op-app], .homeos-dock-item[data-aither-dock]").forEach((btn) => {
        const op = String(btn.dataset.opApp || "").toLowerCase();
        const nat = String(btn.dataset.aitherNative || "").toLowerCase();
        const winId = op || "";
        const inOsOpen = Boolean(winId && inOsWmState.openOrder.includes(winId));
        const inOsFocused = Boolean(winId && inOsWmState.activeId === winId && !inOsWmState.minimized[winId]);
        const nativeRunning = Boolean(nat && runningSet.has(nat));
        btn.classList.toggle("is-running", Boolean(nativeRunning || inOsOpen));
        btn.classList.toggle("is-active", inOsFocused);
      });
    }
  }

  async function refreshNativeDockState(force = false) {
    if (isRemoteWebRuntime()) {
      syncHomeOsDockIndicators();
      return;
    }
    await fetchAppsCatalog({ force });
    syncHomeOsDockIndicators();
  }

  // ── Pop!_OS Cosmic / macOS Spotlight Launcher (Ctrl/Cmd+K) ──
  const spotlightState = {
    items: [],
    selectedIndex: 0,
  };

  function closeSpotlight() {
    if (dom.spotlightOverlay) dom.spotlightOverlay.hidden = true;
    try {
      if (document.activeElement && typeof document.activeElement.blur === "function") {
        document.activeElement.blur();
      }
    } catch (_) {}
  }

  async function openSpotlight(initialQuery = "") {
    if (!dom.spotlightOverlay || !dom.spotlightInput) return;
    toggleControlCenter(false);
    togglePopover(false);
    dom.spotlightOverlay.hidden = false;
    dom.spotlightInput.value = String(initialQuery || "");
    spotlightState.selectedIndex = 0;
    await renderSpotlightResults(dom.spotlightInput.value);
    requestAnimationFrame(() => {
      dom.spotlightInput.focus();
      dom.spotlightInput.select();
    });
  }

  async function renderSpotlightResults(rawQuery = "") {
    if (!dom.spotlightResults) return;
    const q = String(rawQuery || "").trim();
    const ql = q.toLowerCase();
    const sh = activeWmShell();
    const cat = await fetchAppsCatalog({ q: q || "" });
    const catalogApps = Array.isArray(cat.apps) ? cat.apps : [];

    const groups = [];
    // 1. Native awnix Apps
    const appHits = catalogApps
      .filter((a) => !ql || `${a.id} ${a.name} ${a.subtitle} ${a.category}`.toLowerCase().includes(ql))
      .slice(0, 7)
      .map((a) => ({
        group: "Native Apps",
        ico: a.running ? "●" : "▣",
        title: a.name || a.id,
        sub: a.subtitle || a.category || "Native awnix application",
        badge: a.running ? "Running" : (cat.preview ? "In-OS" : "Native"),
        running: Boolean(a.running),
        run: async () => {
          closeSpotlight();
          if (!isRemoteWebRuntime()) {
            const r = await launchNativeApp(a.id, sh);
            if (r && r.ok && (r.launched || r.focused)) {
              showHearthToast(r.focused ? `Focused ${a.name}` : `Launched ${a.name}`);
              return;
            }
          }
          const fallbackMap = {
            "awnix-strata-files": "files-homestead",
            "aither-browser": "browser",
            "aither-mail": "personal-mail",
            "awnix-calendar": "notes-calendar",
            "aitherone": "notes-calendar",
            "awnix-media-viewer": "media-sound",
            "artcraft": "verb-create",
            "gobbonet": "family-hearth",
            "awcode": "opencopilot",
            "awnix-awsh": "terminal",
            "aither-tui": "terminal",
            "awnix-awdk": "terminal",
            "aither-microsec": "microsec",
            "aither-decisions": "microsec",
            "awbeam": "build-app",
            "awdive": "build-app",
          };
          const mapped = fallbackMap[a.id];
          if (a.id === "edition-upgrade") {
            openInOsWindow("edition-upgrade");
          } else if (a.id === "awnix-theme-studio" || a.id === "awnix-system-care") {
            toggleControlCenter(true);
          } else if (mapped && IN_OS_WINDOW_META[mapped]) {
            if (IN_OS_WINDOW_META[mapped].shell === "aitheros") openDevAppInOs(mapped);
            else openInOsWindow(mapped);
          } else {
            openHomeOsView("family-hearth", a.name);
          }
        },
      }));
    if (appHits.length) groups.push({ label: "Native awnix Apps", items: appHits });

    // 2. HomeOS Life Verbs (12)
    const verbHits = Object.entries(HOME_VERB_META)
      .filter(([k, v]) => !ql || `${k} ${v.label} ${v.placeholder}`.toLowerCase().includes(ql))
      .slice(0, q ? 6 : 5)
      .map(([k, v]) => ({
        group: "HomeOS Life Verbs",
        ico: "✿",
        title: v.label,
        sub: v.placeholder,
        badge: "Life Verb",
        run: () => {
          closeSpotlight();
          if (activeWmShell() !== "hearth") show("hearth");
          activateHomeVerb(k, q && !v.label.toLowerCase().includes(ql) ? q : "");
        },
      }));
    if (verbHits.length) groups.push({ label: "HomeOS Life Verbs", items: verbHits });

    // 3. Personal Spaces
    const spaceHits = (state.cards || [])
      .filter((c) => !ql || `${c.title || ""} ${c.prompt || ""}`.toLowerCase().includes(ql))
      .slice(0, 5)
      .map((c) => ({
        group: "Personal Spaces",
        ico: "⊞",
        title: c.title || "Space",
        sub: c.prompt || "Personal living space on this PC",
        badge: "Space",
        run: () => {
          closeSpotlight();
          expandCard(c.id);
        },
      }));
    if (spaceHits.length) groups.push({ label: "Personal Spaces", items: spaceHits });

    // 4. Plain-English GobboNet & Quick Actions (+ AitherOS Engineering Pillars when in AitherOS)
    const quickActions = [
      { ico: "✦", title: "Message family on GobboNet", sub: "Open Family Hearth household chat", badge: "GobboNet", run: () => { closeSpotlight(); openHomeOsView("family-hearth", q); } },
      { ico: "◎", title: "Guide me step by step", sub: "Calm plain-English walkthrough inside HomeOS", badge: "Guide", run: () => { closeSpotlight(); openInOsWindow("family-hearth", { subtab: "guide", initialQuery: q }); } },
      { ico: "◐", title: "Toggle Calm Focus", sub: "Dim background motion for quiet focus", badge: "Control", run: () => { closeSpotlight(); toggleCalmFocus(); } },
      { ico: "♪", title: "Toggle Ambient Hearth Sound", sub: "Play or pause gentle local WebAudio drone", badge: "Sound", run: () => { closeSpotlight(); toggleControlCenterSound(); } },
      { ico: "✿", title: "Plant starter family spaces", sub: "Recipes, Invoices, Study, Budget, Journal & Workouts", badge: "Spaces", run: () => { closeSpotlight(); plantStarters(); } },
      { ico: "⊕", title: "Connect Agents, MCP & Local PC", sub: "Antigravity, Claude Code, Codex, Cursor, Windsurf, Hermes, Remote MCP & mcp.json", badge: "Connect", run: () => { closeSpotlight(); openInOsWindow("connect-workspace"); } },
    ];
    if (sh === "aitheros" || /mcp|copilot|shell|router|microsec|build|awsh|awpack/i.test(q)) {
      quickActions.unshift(
        { ico: "◈", title: "OpenCopilot & ForgeIDE", sub: "Multi-harness coding IDE & $0 Sovereign Fusion", badge: "AitherOS", run: () => { closeSpotlight(); openDevAppInOs("opencopilot"); } },
        { ico: "▸", title: "AitherShell & awnix Bricks", sub: "Interactive console + awkno/awfind/awgraph/awm/awgit/awrise", badge: "AitherOS", run: () => { closeSpotlight(); openDevAppInOs("terminal"); } },
        { ico: "⬡", title: "MCP Portal (336 Modules · 2,568 Tools)", sub: "2-hop routed discovery, 37 awpack, 112 skills, 102 bricks", badge: "AitherOS", run: () => { closeSpotlight(); openDevAppInOs("mcp-portal"); } },
        { ico: "◎", title: "Aither Router & Silicon Health", sub: "RTX 5090 (:8126) + DGX Spark (:8124/:8131) $0 controls", badge: "AitherOS", run: () => { closeSpotlight(); openDevAppInOs("router"); } },
      );
    }
    const actionHits = quickActions.filter((a) => !ql || `${a.title} ${a.sub} ${a.badge}`.toLowerCase().includes(ql)).slice(0, 6);
    if (actionHits.length) groups.push({ label: "GobboNet & Quick Actions", items: actionHits });

    const flat = [];
    const htmlParts = [];
    groups.forEach((g) => {
      htmlParts.push(`<div class="spotlight-group-label">${escapeHtml(g.label)}</div>`);
      g.items.forEach((it) => {
        const idx = flat.length;
        flat.push(it);
        htmlParts.push(`
          <button type="button" class="spotlight-item${idx === 0 ? " is-selected" : ""}" data-spot-idx="${idx}" role="option" aria-selected="${idx === 0 ? "true" : "false"}">
            <span class="spotlight-item-left">
              <span class="spotlight-item-ico">${escapeHtml(it.ico)}</span>
              <span class="spotlight-item-text">
                <span class="spotlight-item-title">${escapeHtml(it.title)}</span>
                <span class="spotlight-item-sub">${escapeHtml(it.sub)}</span>
              </span>
            </span>
            <span class="spotlight-item-right">
              <span class="spotlight-badge${it.running ? " running" : ""}">${escapeHtml(it.badge)}</span>
            </span>
          </button>
        `);
      });
    });

    spotlightState.items = flat;
    spotlightState.selectedIndex = 0;
    dom.spotlightResults.innerHTML = htmlParts.join("") || `<div class="spotlight-group-label">No matches — press Enter to ask Family Hearth</div>`;
    if (dom.spotlightStatus) {
      dom.spotlightStatus.textContent = cat.preview
        ? `${flat.length} matches · Web Preview (instant in-OS fallback)`
        : `${flat.length} matches · Live awnix catalog`;
    }
  }

  function highlightSpotlightItem(nextIdx) {
    if (!dom.spotlightResults || !spotlightState.items.length) return;
    const clamped = (nextIdx + spotlightState.items.length) % spotlightState.items.length;
    spotlightState.selectedIndex = clamped;
    dom.spotlightResults.querySelectorAll(".spotlight-item").forEach((el) => {
      const sel = Number(el.dataset.spotIdx) === clamped;
      el.classList.toggle("is-selected", sel);
      el.setAttribute("aria-selected", String(sel));
      if (sel && typeof el.scrollIntoView === "function") el.scrollIntoView({ block: "nearest" });
    });
  }

  // Wire macOS Top Menu Bar, Control Center & Spotlight listeners
  if (dom.btnSpotlightTrigger) dom.btnSpotlightTrigger.addEventListener("click", () => openSpotlight());
  if (dom.btnDockSpotlight) dom.btnDockSpotlight.addEventListener("click", () => openSpotlight());
  if (dom.btnAitherosDockSpotlight) dom.btnAitherosDockSpotlight.addEventListener("click", () => openSpotlight());
  if (dom.btnSpotlightClose) dom.btnSpotlightClose.addEventListener("click", () => closeSpotlight());
  if (dom.btnControlCenter) {
    dom.btnControlCenter.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleControlCenter();
    });
  }
  if (dom.btnCcSound) dom.btnCcSound.addEventListener("click", () => toggleControlCenterSound());
  if (dom.btnCcCalm) dom.btnCcCalm.addEventListener("click", () => toggleCalmFocus());
  if (dom.btnCcSettings) {
    dom.btnCcSettings.addEventListener("click", () => {
      toggleControlCenter(false);
      openSettingsModalOrNative();
    });
  }
  if (dom.btnCcUpgradeEdition) {
    dom.btnCcUpgradeEdition.addEventListener("click", () => {
      toggleControlCenter(false);
      openInOsWindow("edition-upgrade");
    });
  }
  if (dom.ccVolumeSlider) {
    dom.ccVolumeSlider.addEventListener("input", () => {
      if (_ccAmbientAudio && _ccAmbientAudio.gain) {
        _ccAmbientAudio.gain.gain.value = Number(dom.ccVolumeSlider.value || 30) / 420;
      }
    });
  }
  if (dom.macosControlPopover) {
    dom.macosControlPopover.addEventListener("click", (e) => {
      const dgBtn = e.target.closest("[data-dg-preset]");
      if (dgBtn) {
        const nextPreset = dgBtn.dataset.dgPreset || "aitherium-obsidian";
        applyDarkGlassTheme(nextPreset, { userExplicit: true, syncRemote: true });
        if (nextPreset === "daylight") {
          applyShellProfile({ ...(state.shellProfile || {}), color_scheme: "daylight", is_light: true, _useCuratedPalette: true });
        }
        syncMacOsMenuBar();
        showHearthToast(`Theme · ${dgBtn.textContent.trim()}`);
        return;
      }
      const thBtn = e.target.closest("[data-cc-theme]");
      if (!thBtn) return;
      const nextScheme = thBtn.dataset.ccTheme || "hearth";
      applyShellProfile({ ...(state.shellProfile || {}), color_scheme: nextScheme, is_light: nextScheme === "daylight", _useCuratedPalette: true });
      invokeNativeAction("theme.scheme", { scheme: nextScheme });
      syncMacOsMenuBar();
    });
  }
  document.addEventListener("click", (e) => {
    if (dom.macosControlPopover && !dom.macosControlPopover.hidden && !e.target.closest(".macos-cc-anchor")) {
      toggleControlCenter(false);
    }
  });
  if (dom.spotlightOverlay) {
    dom.spotlightOverlay.addEventListener("click", (e) => {
      if (e.target === dom.spotlightOverlay) closeSpotlight();
    });
  }
  if (dom.spotlightInput) {
    dom.spotlightInput.addEventListener("input", () => renderSpotlightResults(dom.spotlightInput.value));
    dom.spotlightInput.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        highlightSpotlightItem(spotlightState.selectedIndex + 1);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        highlightSpotlightItem(spotlightState.selectedIndex - 1);
      } else if (e.key === "Enter") {
        e.preventDefault();
        const chosen = spotlightState.items[spotlightState.selectedIndex];
        if (chosen && typeof chosen.run === "function") {
          chosen.run();
        } else {
          const q = dom.spotlightInput.value.trim();
          closeSpotlight();
          if (q) openHomeOsView("family-hearth", q);
        }
      }
    });
  }
  if (dom.spotlightResults) {
    dom.spotlightResults.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-spot-idx]");
      if (!btn) return;
      const item = spotlightState.items[Number(btn.dataset.spotIdx)];
      if (item && typeof item.run === "function") item.run();
    });
  }

  // Boot
  if (IS_EMBEDDED && dom.body) {
    dom.body.classList.add("is-embedded");
  }
  if (HAS_NATIVE_TOPBAR && !IS_EMBEDDED && dom.body) {
    dom.body.classList.add("has-native-topbar");
  }
  if (INITIAL_SHELL) {
    show(INITIAL_SHELL);
  }
  syncMacOsClock();
  syncMacOsMenuBar();
  hydrateDarkGlassTheme();
  setInterval(syncMacOsClock, 15000);
  window.addEventListener("resize", () => {
    if (dom.inOsWm && !dom.inOsWm.hidden) syncInOsWmVisibility();
  });
  renderInOsDock();
  resizeCanvas();
  initSwarmMotes(48);
  hydrateFromServer(false);
  if (!isRemoteWebRuntime()) {
    refreshBackendBadgeQuiet();
    refreshEdgeBadgeQuiet();
    refreshNativeDockState(false);
  }
  setInterval(() => {
    if (!isAnimationPaused() && !isRemoteWebRuntime()) {
      refreshTelemetry();
      refreshNativeDockState(false);
    }
  }, 8000);
  anim.rafId = requestAnimationFrame(tick);
})();
