"use strict";

/**
 * unified-main.cjs -- Single-Window Unified AitherBrowser Entry Point.
 *
 * Architectural contract:
 *   - EXACTLY ONE BaseWindow for the entire app (Avatar / Workbench / Living Desktop).
 *   - ZERO popup BrowserWindows, ZERO layered transparent DWM click-through loops,
 *     ZERO gl.readPixels stalls.
 *   - Default home page: https://aithr.net.
 *   - Bridge server mounted on :47931 (DESK_BRIDGE_PORT) for awsh / awconnect / agents.
 *   - Sovereign local voice via awvoice (:8768) + persistent Stages, Bookmarks/History,
 *     Downloads, Widevine CDM, keyboard shortcuts, and --smoke CI verification.
 *   - Pass `--legacy` (or AWDESK_LEGACY=1) to fall back to electron/main.cjs if needed.
 */

const USE_LEGACY = process.argv.includes("--legacy") || process.env.AWDESK_LEGACY === "1";

const path = require("node:path");
const {
  app,
  BaseWindow,
  WebContentsView,
  ipcMain,
  screen,
  session,
  shell,
  globalShortcut,
  Tray,
  Menu,
  nativeImage,
} = require("electron");

const morphState = require("./morph-state.cjs");
const workbenchLayout = require("./workbench-layout.cjs");
const { createTabManager } = require("./tab-manager.cjs");
const { createAgentBridge } = require("./agent-bridge.cjs");
const { createBrowserStores } = require("./stage-store.cjs");
const { createVoiceBridge } = require("./voice-bridge.cjs");
const { resolveUnifiedTenant } = require("./tenant-context.cjs");
const { createAdblock } = require("../browser-adblock.cjs");
const { createBridgeServer, DEFAULT_PORT: DEFAULT_BRIDGE_PORT } = require("../bridge-server.cjs");
const { getWidevine } = require("../browser-widevine.cjs");
const decisionCards = require("../decision-cards.cjs");
const orbWindow = require("../orb-window.cjs");
const fairyQueueWindow = require("../fairy-queue-window.cjs");
const livingDesktopWindow = require("../living-desktop-window.cjs");
const harnessRelay = require("../harness-relay.cjs");
const browserPolicy = require("../browser-policy.cjs");
const { createLocalNode } = require("../local-node.cjs");

const ROOT_DIR = path.resolve(__dirname, "..", "..");
const IS_SMOKE = process.argv.includes("--smoke");

let mainWindow = null;
let shellView = null;
let tray = null;
let state = null;
let tenantCtx = null;
let tabManager = null;
let agentBridge = null;
let voiceBridge = null;
let stores = null;
let bridgeServer = null;
let bridgePort = null;
let localNode = null;
let fairiesStarted = false;
let lastAwshSessions = [];
let lastSwarmsSnapshot = { ok: false, offline: true, swarms: [], fairies: [] };
let widevinePhase = "idle";
let activeDrag = null;
let activeResize = null;
let decisionPollTimer = null;
let deskHeartbeatStop = null;

function activeDisplayWorkArea() {
  try {
    if (mainWindow && !mainWindow.isDestroyed()) {
      const b = mainWindow.getBounds();
      return screen.getDisplayMatching(b).workArea;
    }
    return screen.getPrimaryDisplay().workArea;
  } catch {
    return { x: 0, y: 0, width: 1920, height: 1080 };
  }
}

function appMemoryStats() {
  try {
    const metrics = app.getAppMetrics();
    let totalKb = 0;
    let mainKb = 0;
    for (const m of metrics) {
      const kb = Number(m?.memory?.workingSetSize || 0);
      totalKb += kb;
      if (m.type === "Browser") mainKb += kb;
    }
    return {
      mainMb: Math.round(mainKb / 1024),
      totalMb: Math.round(totalKb / 1024),
      processes: metrics.length,
    };
  } catch {
    return { mainMb: 0, totalMb: 0, processes: 0 };
  }
}

function broadcastState() {
  if (!mainWindow || mainWindow.isDestroyed()) return null;
  const content = mainWindow.getContentBounds();
  const customerSingleApp = Boolean(tenantCtx?.singleApp);
  const layout = workbenchLayout.computeLayout({
    mode: state.mode,
    width: content.width,
    height: content.height,
    layout: state.layout,
    splitCount: state.layout.browserSplit ? 2 : 1,
    customerSingleApp,
  });
  if (shellView && !customerSingleApp) shellView.setBounds(layout.shell);
  if (tabManager) tabManager.syncLayout(layout);

  const mem = appMemoryStats();
  const livingDesktopUrl = tenantCtx?.customer
    ? tenantCtx.homeUrl
    : morphState.livingDesktopUrlForShell(state.livingDesktopShell);
  const fairiesVisible = fairiesStarted
    ? (() => {
        try { return Boolean(orbWindow.orbVisible()); } catch { return false; }
      })()
    : false;
  const livingDesktopOverlayOpen = (() => {
    try { return Boolean(livingDesktopWindow.isOpen()); } catch { return false; }
  })();
  const payload = {
    mode: state.mode,
    previousMode: state.previousMode,
    homeUrl: state.homeUrl,
    livingDesktopUrl,
    livingDesktopShell: state.livingDesktopShell || "default",
    livingDesktopShells: morphState.LIVING_DESKTOP_SHELLS,
    livingDesktopOverlayOpen,
    fairiesEnabled: state.fairiesEnabled !== false,
    fairiesVisible,
    avatarRenderer: state.avatarRenderer,
    selectedVrm: state.selectedVrm,
    layout: state.layout,
    computed: layout,
    windowCount: BaseWindow.getAllWindows().length,
    bridgePort,
    widevinePhase,
    memoryMb: mem.totalMb,
    customer: Boolean(tenantCtx?.customer),
    brandName: tenantCtx?.brandName || "AitherBrowser",
    accent: tenantCtx?.accent || "#7c8cff",
    workspaceSlug: tenantCtx?.workspaceSlug || "",
    quickWorkspaces: tenantCtx?.quickWorkspaces || [],
  };
  if (shellView && !customerSingleApp) {
    try {
      shellView.webContents.send("unified:state", payload);
    } catch { /* renderer not ready yet */ }
  }
  return payload;
}

function applyMode(nextMode) {
  if (!mainWindow || mainWindow.isDestroyed()) return null;
  const display = activeDisplayWorkArea();
  const currentBounds = mainWindow.getBounds();
  const { state: nextState, windowSpec } = morphState.transitionMode(state, nextMode, currentBounds, display);
  state = nextState;

  mainWindow.setAlwaysOnTop(windowSpec.alwaysOnTop, windowSpec.alwaysOnTop ? "floating" : "normal");
  mainWindow.setResizable(windowSpec.resizable);
  mainWindow.setMinimumSize(windowSpec.minWidth, windowSpec.minHeight);
  mainWindow.setBounds(windowSpec.bounds, false);

  morphState.saveState(app.getPath("userData"), state);
  return broadcastState();
}

function handleFocusedShortcut(input) {
  if (!input || !tabManager) return false;
  const mod = Boolean(input.control || input.meta);
  const key = String(input.key || "").toLowerCase();

  if (key === "f12") {
    tabManager.toggleDevTools();
    return true;
  }
  if (key === "f5") {
    tabManager.reload();
    return true;
  }
  if (!mod) return false;

  if (key === "t") {
    tabManager.openTab({ url: state.homeUrl, title: "AitherNet", activate: true });
    if (state.mode === "avatar") applyMode("workbench");
    else broadcastState();
    return true;
  }
  if (key === "w") {
    const active = tabManager.getActiveTab();
    if (active) {
      tabManager.closeTab(active.id);
      broadcastState();
    }
    return true;
  }
  if (key === "tab") {
    tabManager.cycleTab(input.shift ? -1 : 1);
    broadcastState();
    return true;
  }
  if (key === "r") {
    tabManager.reload();
    return true;
  }
  if (key === "l") {
    shellView?.webContents?.send("unified:shortcut-ui", { action: "focus-url" });
    return true;
  }
  if (key === "f") {
    shellView?.webContents?.send("unified:shortcut-ui", { action: "toggle-find" });
    return true;
  }
  if (key === "d") {
    const active = tabManager.getActiveTab();
    if (active && stores) {
      stores.toggleBookmark(active.url, active.title);
      shellView?.webContents?.send("unified:shortcut-ui", { action: "refresh-library" });
    }
    return true;
  }
  if (key === "=" || key === "+") {
    tabManager.zoomTab(null, "in");
    return true;
  }
  if (key === "-") {
    tabManager.zoomTab(null, "out");
    return true;
  }
  if (key === "0") {
    tabManager.zoomTab(null, "reset");
    return true;
  }
  return false;
}

function loadShellUrl() {
  const devUrl = process.env.VITE_DEV_SERVER_URL;
  if (devUrl) {
    shellView.webContents.loadURL(`${devUrl.replace(/\/$/, "")}/unified.html`);
  } else {
    shellView.webContents.loadFile(path.join(ROOT_DIR, "dist", "unified.html"));
  }
}

function buildTray() {
  try {
    const iconPath = path.join(ROOT_DIR, "build", "icon.png");
    const img = nativeImage.createFromPath(iconPath);
    tray = new Tray(img.isEmpty() ? nativeImage.createEmpty() : img);
    const label = tenantCtx?.brandName || "AitherBrowser";
    tray.setToolTip(label);
    const items = tenantCtx?.singleApp
      ? [
          { label: `Open ${label}`, click: () => { mainWindow?.show(); mainWindow?.focus(); } },
          { type: "separator" },
          { label: `Quit ${label}`, click: () => app.quit() },
        ]
      : [
          { label: "Avatar Mode (Alt+1)", click: () => { mainWindow?.show(); applyMode("avatar"); } },
          { label: "Workbench — AitherBrowser (Alt+2)", click: () => { mainWindow?.show(); applyMode("workbench"); } },
          { label: "AitherOS Living Desktop (Alt+3)", click: () => { mainWindow?.show(); applyMode("desktop"); } },
          {
            label: "Transparent Living Desktop Overlay (Ctrl+Shift+D)",
            click: () => toggleLivingDesktopOverlay(),
          },
          { type: "separator" },
          { label: "Toggle Floating Fairies", click: () => toggleFairies() },
          {
            label: "Open Fairy Radial Ring",
            click: () => {
              if (!fairiesStarted) startFairiesRuntime();
              try { orbWindow.showOrb(); orbWindow.openRing({ hold: false }); } catch { /* ignore */ }
            },
          },
          { type: "separator" },
          { label: "Quit AitherBrowser", click: () => app.quit() },
        ];
    tray.setContextMenu(Menu.buildFromTemplate(items));
    tray.on("click", () => {
      if (!mainWindow) return;
      if (mainWindow.isVisible()) mainWindow.focus();
      else mainWindow.show();
    });
  } catch { /* tray optional in headless CI */ }
}

function currentFairyClusterSnapshot() {
  const decisions = agentBridge ? agentBridge.listDecisions() : { cards: [] };
  const cluster = agentBridge
    ? agentBridge.buildFairyCluster({
        decisions: decisions.cards || [],
        awshSessions: lastAwshSessions,
        swarms: lastSwarmsSnapshot.swarms || [],
      })
    : { total: 0, hidden: 0, label: "", entries: [] };
  const desktopVisible = fairiesStarted
    ? (() => {
        try { return Boolean(orbWindow.orbVisible()); } catch { return false; }
      })()
    : false;
  return { ...cluster, desktopVisible };
}

function syncFairiesRuntime() {
  if (!fairiesStarted || !agentBridge) return;
  try {
    const rawQueue = decisionCards.bridgeQueue();
    const rawCards = Array.isArray(rawQueue?.cards) ? rawQueue.cards : [];
    if (typeof orbWindow.setAttentionCards === "function") {
      orbWindow.setAttentionCards(rawCards, rawCards);
    }
    if (typeof orbWindow.setClusterSessions === "function") {
      orbWindow.setClusterSessions([lastAwshSessions], { ok: true });
    }
    if (typeof orbWindow.setPresence === "function" && Array.isArray(lastSwarmsSnapshot?.swarms)) {
      const presenceRows = lastSwarmsSnapshot.swarms.flatMap((s) =>
        Array.isArray(s?.members)
          ? s.members.map((m) => ({
              agent: String(m?.lead || m?.name || m?.role || "").toLowerCase(),
              label: m?.lead || m?.name || m?.role || "",
              state: s?.status === "running" ? "working" : "idle",
              work: [{ title: s?.title || "Swarm" }],
            }))
          : [],
      );
      if (presenceRows.length > 0) orbWindow.setPresence(presenceRows);
    }
  } catch { /* fairy sync is cosmetic */ }
}

function wireLivingDesktopOverlayHost() {
  try {
    livingDesktopWindow.setOverlayHost({
      browse: (url) => {
        const verdict = browserPolicy.sanitizeUrl(url);
        if (!verdict.ok) return { ok: false, error: verdict.reason };
        mainWindow?.show();
        const tab = tabManager?.openTab({ url: verdict.url, activate: true });
        if (state && state.mode !== "workbench") applyMode("workbench");
        else broadcastState();
        return { ok: true, url: tab?.url || verdict.url };
      },
      supervisor: (msg) => (localNode ? localNode.call(msg) : { ok: false, error: "local node supervisor unavailable" }),
      command: (id) => {
        if (id === "desk.hide") return void livingDesktopWindow.hideLivingDesktop();
        if (id === "desk.quit") return void app.quit();
        if (id === "browser.open") {
          mainWindow?.show();
          applyMode("workbench");
        }
      },
    });
  } catch { /* overlay host optional in headless */ }
}

function toggleLivingDesktopOverlay() {
  if (IS_SMOKE || tenantCtx?.singleApp) return { ok: false, open: false };
  wireLivingDesktopOverlayHost();
  try {
    if (livingDesktopWindow.isOpen()) {
      livingDesktopWindow.hideLivingDesktop();
      broadcastState();
      return { ok: true, open: false };
    }
    livingDesktopWindow.showLivingDesktop();
    broadcastState();
    return { ok: true, open: true };
  } catch (err) {
    return { ok: false, open: false, error: String(err?.message || err) };
  }
}

function startFairiesRuntime() {
  if (fairiesStarted || IS_SMOKE || tenantCtx?.singleApp) return { ok: false, visible: false };
  try {
    fairyQueueWindow.configure({
      cards: () => {
        try {
          const q = decisionCards.bridgeQueue();
          return Array.isArray(q?.cards) ? q.cards : [];
        } catch {
          return [];
        }
      },
      openCard: () => {
        mainWindow?.show();
        applyMode("workbench");
      },
    });
    orbWindow.startOrb({
      hideByDefault: false,
      speak: (text) => {
        if (!voiceBridge) return false;
        void voiceBridge.speak(text);
        return true;
      },
      openUrl: (url) => {
        if (!url || !tabManager) return false;
        mainWindow?.show();
        tabManager.openTab({ url, activate: true });
        if (state.mode !== "workbench") applyMode("workbench");
        else broadcastState();
        return true;
      },
      attention: {
        answer: (id, key) => agentBridge.answerDecision(id, key),
        cancel: (id, note) => agentBridge.cancelDecision(id, note),
        open: () => {
          mainWindow?.show();
          if (state.mode === "desktop") applyMode("workbench");
          return true;
        },
        openList: () => {
          try { fairyQueueWindow.openQueue(); } catch { /* ignore */ }
          return true;
        },
        door: (name) => {
          if (name === "desktop") {
            mainWindow?.show();
            applyMode("desktop");
            return true;
          }
          if (name === "chat" || name === "spaces" || name === "settings") {
            mainWindow?.show();
            applyMode("workbench");
            return true;
          }
          if (name === "quit") {
            app.quit();
            return true;
          }
          return false;
        },
        expand: () => {
          mainWindow?.show();
          state = morphState.normalizeState({ ...state, avatarRenderer: "vrm-ondemand" }, activeDisplayWorkArea());
          morphState.saveState(app.getPath("userData"), state);
          applyMode("avatar");
          return { ok: true };
        },
        collapse: () => {
          try { orbWindow.showOrb(); } catch { /* ignore */ }
          return { ok: true };
        },
        speak: (line) => {
          if (!voiceBridge) return false;
          void voiceBridge.speak(line);
          return true;
        },
        avatarBounds: () => (mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible() ? mainWindow.getBounds() : null),
      },
    });
    if (state?.fairiesEnabled !== false) {
      orbWindow.showOrb();
    } else {
      orbWindow.hideOrb();
    }
    fairiesStarted = true;
    syncFairiesRuntime();
    return { ok: true, visible: Boolean(orbWindow.orbVisible()) };
  } catch (err) {
    console.warn("[unified] fairies runtime unavailable:", err?.message || err);
    return { ok: false, visible: false };
  }
}

function toggleFairies(forceVisible) {
  if (IS_SMOKE || tenantCtx?.singleApp) return { ok: false, visible: false };
  if (!fairiesStarted) startFairiesRuntime();
  try {
    const currentlyVisible = Boolean(orbWindow.orbVisible());
    const nextVisible = typeof forceVisible === "boolean" ? forceVisible : !currentlyVisible;
    if (nextVisible) orbWindow.showOrb();
    else orbWindow.hideOrb();
    state = morphState.normalizeState({ ...state, fairiesEnabled: nextVisible }, activeDisplayWorkArea());
    morphState.saveState(app.getPath("userData"), state);
    broadcastState();
    try {
      shellView?.webContents?.send("unified:fairies", {
        visible: nextVisible,
        cluster: currentFairyClusterSnapshot(),
      });
    } catch { /* ignore */ }
    return { ok: true, visible: nextVisible };
  } catch {
    return { ok: false, visible: false };
  }
}

function startBridge() {
  const port = Number(process.env.DESK_BRIDGE_PORT) || DEFAULT_BRIDGE_PORT;
  bridgeServer = createBridgeServer({
    port,
    onEvent: () => {
      if (shellView && !shellView.webContents.isDestroyed()) {
        try {
          shellView.webContents.send("unified:decisions", agentBridge.listDecisions());
        } catch { /* ignore */ }
      }
    },
    decisionsProvider: () => decisionCards.bridgeQueue(),
    needsYouProvider: () => decisionCards.bridgeNeedsYou(),
    wakesProvider: () => ({ ok: true, wakes: agentBridge.listAutomations() }),
    avatarBoundsProvider: () => (mainWindow && !mainWindow.isDestroyed() ? mainWindow.getBounds() : null),
    memoryProvider: () => appMemoryStats(),
    browserHandler: ({ url } = {}) => {
      if (!url) return { ok: false, error: "missing url" };
      mainWindow?.show();
      const tab = tabManager.openTab({ url, activate: true });
      if (state.mode === "avatar") applyMode("workbench");
      else {
        state.layout.showBrowser = true;
        broadcastState();
      }
      return { ok: true, tabId: tab.id, url: tab.url };
    },
    desktopHandler: (action) => {
      mainWindow?.show();
      if (action === "overlay" || action?.action === "overlay") {
        const next = state.mode === "desktop" ? "workbench" : "desktop";
        applyMode(next);
        return { ok: true, mode: next };
      }
      return { ok: true, mode: state.mode };
    },
    consoleHandler: () => {
      mainWindow?.show();
      if (state.mode !== "workbench") applyMode("workbench");
      return { ok: true, mode: state.mode };
    },
    speakHandler: async ({ text, voice } = {}) => {
      if (!voiceBridge) return { ok: false, offline: true };
      return voiceBridge.speak(text, voice);
    },
  });

  bridgeServer
    .listen()
    .then((addr) => {
      bridgePort = typeof addr === "object" && addr ? addr.port : port;
      broadcastState();
    })
    .catch(() => {
      // Side-by-side launch when legacy awdesk already holds :47931 -- stay alive cleanly.
      bridgePort = null;
    });
}

function registerIpc() {
  ipcMain.handle("unified:get-state", () => {
    const activeUrl = tabManager.getActiveTab()?.url || state.homeUrl;
    return {
      state: broadcastState(),
      tabs: tabManager.snapshot(),
      stages: stores.listStages(),
      library: stores.getLibrarySnapshot(activeUrl),
      downloads: stores.listDownloads(),
      decisions: agentBridge.listDecisions(),
      conversations: agentBridge.listConversations(),
      automations: agentBridge.listAutomations(),
    };
  });

  ipcMain.handle("unified:set-mode", (_ev, mode) => applyMode(mode));

  ipcMain.handle("unified:update-layout", (_ev, patch) => {
    state = morphState.normalizeState(
      { ...state, layout: { ...state.layout, ...(patch || {}) } },
      activeDisplayWorkArea(),
    );
    morphState.saveState(app.getPath("userData"), state);
    return broadcastState();
  });

  ipcMain.handle("unified:set-avatar-renderer", (_ev, renderer) => {
    state = morphState.normalizeState({ ...state, avatarRenderer: renderer }, activeDisplayWorkArea());
    morphState.saveState(app.getPath("userData"), state);
    return broadcastState();
  });

  ipcMain.handle("unified:set-selected-vrm", (_ev, vrmId) => {
    state = morphState.normalizeState({ ...state, selectedVrm: vrmId }, activeDisplayWorkArea());
    morphState.saveState(app.getPath("userData"), state);
    return broadcastState();
  });

  ipcMain.handle("unified:vrm-list", () =>
    agentBridge.listVrmModels(ROOT_DIR).map(({ id, label, sizeBytes }) => ({ id, label, sizeBytes })),
  );
  ipcMain.handle("unified:vrm-load", (_ev, vrmId) => agentBridge.readVrmBytes(vrmId, ROOT_DIR));
  ipcMain.handle("unified:vrm-animations-list", () =>
    agentBridge.listVrmAnimations(ROOT_DIR).map(({ id, label, sizeBytes }) => ({ id, label, sizeBytes })),
  );
  ipcMain.handle("unified:vrm-animation-load", (_ev, animId) => agentBridge.readVrmAnimationBytes(animId, ROOT_DIR));
  ipcMain.handle("unified:swarms-list", async () => {
    const snap = await agentBridge.listSwarms();
    lastSwarmsSnapshot = snap;
    syncFairiesRuntime();
    return snap;
  });
  ipcMain.handle("unified:fairies-status", () => {
    const cluster = currentFairyClusterSnapshot();
    return {
      ok: true,
      supported: !IS_SMOKE && !tenantCtx?.singleApp,
      visible: cluster.desktopVisible,
      count: cluster.total,
      label: cluster.label,
    };
  });
  ipcMain.handle("unified:fairies-toggle", (_ev, visible) => toggleFairies(visible));
  ipcMain.handle("unified:fairies-ring", () => {
    if (IS_SMOKE || tenantCtx?.singleApp) return { ok: false };
    if (!fairiesStarted) startFairiesRuntime();
    try {
      orbWindow.showOrb();
      orbWindow.openRing({ hold: false });
      return { ok: true };
    } catch {
      return { ok: false };
    }
  });
  ipcMain.handle("unified:fairies-cluster", () => currentFairyClusterSnapshot());
  ipcMain.handle("unified:desktop-set-shell", (_ev, shellId) => {
    if (tenantCtx?.customer) return broadcastState();
    state = morphState.normalizeState({ ...state, livingDesktopShell: shellId }, activeDisplayWorkArea());
    morphState.saveState(app.getPath("userData"), state);
    const nextUrl = morphState.livingDesktopUrlForShell(state.livingDesktopShell);
    tabManager?.setLivingDesktopUrl(nextUrl);
    return broadcastState();
  });
  ipcMain.handle("unified:desktop-reload", () => Boolean(tabManager?.reloadDesktop()));
  ipcMain.handle("unified:desktop-toggle-overlay", () => toggleLivingDesktopOverlay());

  // Deterministic middle-mouse / titlebar drag
  ipcMain.on("unified:drag-start", (_ev, pt) => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    activeDrag = morphState.beginDrag(state.mode, mainWindow.getBounds(), pt);
  });
  ipcMain.on("unified:drag-move", (_ev, pt) => {
    if (!activeDrag || !mainWindow || mainWindow.isDestroyed()) return;
    const next = morphState.stepDrag(activeDrag, pt, activeDisplayWorkArea());
    if (next) mainWindow.setBounds(next, false);
  });
  ipcMain.on("unified:drag-end", () => {
    if (activeDrag && mainWindow && !mainWindow.isDestroyed()) {
      if (state.mode === "avatar" || state.mode === "workbench") {
        state.boundsByMode[state.mode] = mainWindow.getBounds();
        morphState.saveState(app.getPath("userData"), state);
      }
    }
    activeDrag = null;
  });

  // Frameless edge/corner resize handles
  ipcMain.on("unified:resize-start", (_ev, { edge, x, y }) => {
    if (!mainWindow || mainWindow.isDestroyed() || state.mode === "desktop") return;
    activeResize = {
      edge: String(edge || "se"),
      startX: Number(x) || 0,
      startY: Number(y) || 0,
      startBounds: mainWindow.getBounds(),
    };
  });
  ipcMain.on("unified:resize-move", (_ev, { x, y }) => {
    if (!activeResize || !mainWindow || mainWindow.isDestroyed()) return;
    const next = morphState.applyResize(
      state.mode,
      activeResize.startBounds,
      activeResize.edge,
      (Number(x) || 0) - activeResize.startX,
      (Number(y) || 0) - activeResize.startY,
      activeDisplayWorkArea(),
    );
    if (next) mainWindow.setBounds(next, false);
  });
  ipcMain.on("unified:resize-end", () => {
    if (activeResize && mainWindow && !mainWindow.isDestroyed()) {
      if (state.mode === "avatar" || state.mode === "workbench") {
        state.boundsByMode[state.mode] = mainWindow.getBounds();
        morphState.saveState(app.getPath("userData"), state);
      }
    }
    activeResize = null;
  });

  ipcMain.on("unified:window-action", (_ev, action) => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (action === "minimize") mainWindow.minimize();
    else if (action === "maximize") {
      if (mainWindow.isMaximized()) mainWindow.unmaximize();
      else mainWindow.maximize();
    } else if (action === "close") mainWindow.close();
  });

  // Browser tab controls + find + devtools + zoom
  ipcMain.handle("unified:tab-open", (_ev, opts) => {
    const tab = tabManager.openTab(opts || {});
    if (state.mode === "avatar") applyMode("workbench");
    else if (state.mode === "workbench" && !state.layout.showBrowser) {
      state.layout.showBrowser = true;
      broadcastState();
    } else broadcastState();
    return { id: tab.id, snapshot: tabManager.snapshot() };
  });
  ipcMain.handle("unified:tab-close", (_ev, id) => {
    tabManager.closeTab(id);
    broadcastState();
    return tabManager.snapshot();
  });
  ipcMain.handle("unified:tab-activate", (_ev, id) => {
    tabManager.activateTab(id);
    broadcastState();
    return tabManager.snapshot();
  });
  ipcMain.handle("unified:tab-secondary", (_ev, id) => {
    tabManager.setSecondaryTab(id);
    broadcastState();
    return tabManager.snapshot();
  });
  ipcMain.handle("unified:tab-navigate", (_ev, { id, url }) => {
    tabManager.navigate(id, url);
    return tabManager.snapshot();
  });
  ipcMain.handle("unified:tab-nav", (_ev, { id, action }) => {
    if (action === "back") tabManager.goBack(id);
    else if (action === "forward") tabManager.goForward(id);
    else if (action === "reload") tabManager.reload(id);
    else if (action === "home") tabManager.navigate(id, state.homeUrl);
    return tabManager.snapshot();
  });
  ipcMain.handle("unified:tab-find", (_ev, { id, text, opts }) => tabManager.findInPage(id, text, opts));
  ipcMain.handle("unified:tab-find-stop", (_ev, id) => { tabManager.stopFindInPage(id); return true; });
  ipcMain.handle("unified:tab-devtools", (_ev, id) => tabManager.toggleDevTools(id));
  ipcMain.handle("unified:tab-zoom", (_ev, { id, action }) => tabManager.zoomTab(id, action));

  // Stages, Bookmarks/History, Downloads
  ipcMain.handle("unified:stages-list", () => stores.listStages());
  ipcMain.handle("unified:stages-create", (_ev, opts) => {
    const created = stores.createStage(opts || {});
    const snap = tabManager.replaceAllTabs(created.tabs);
    broadcastState();
    return { stages: created.list, tabs: snap };
  });
  ipcMain.handle("unified:stages-switch", (_ev, id) => {
    const switched = stores.switchStage(id);
    if (!switched) return null;
    const snap = tabManager.replaceAllTabs(switched.tabs);
    broadcastState();
    return { stages: switched.list, tabs: snap };
  });
  ipcMain.handle("unified:stages-delete", (_ev, id) => {
    const res = stores.deleteStage(id);
    const snap = tabManager.replaceAllTabs(res.tabs);
    broadcastState();
    return { stages: res.list, tabs: snap };
  });
  ipcMain.handle("unified:library-get", (_ev, activeUrl) =>
    stores.getLibrarySnapshot(activeUrl || tabManager.getActiveTab()?.url || ""),
  );
  ipcMain.handle("unified:library-bookmark-toggle", (_ev, { url, title }) =>
    stores.toggleBookmark(url, title),
  );
  ipcMain.handle("unified:library-suggest", (_ev, query) => stores.suggestUrls(query, 8));
  ipcMain.handle("unified:downloads-list", () => stores.listDownloads());
  ipcMain.handle("unified:downloads-clear", () => stores.clearFinishedDownloads());
  ipcMain.handle("unified:downloads-open", (_ev, { filePath, mode }) => {
    if (!filePath) return false;
    if (mode === "folder") shell.showItemInFolder(filePath);
    else shell.openPath(filePath);
    return true;
  });

  // Conversations, decisions, credentials, automations, awsh sessions
  ipcMain.handle("unified:conversations-list", () => agentBridge.listConversations());
  ipcMain.handle("unified:conversations-create", (_ev, opts) => agentBridge.createConversation(opts));
  ipcMain.handle("unified:conversations-delete", (_ev, id) => agentBridge.deleteConversation(id));
  ipcMain.handle("unified:chat-send", (_ev, opts) =>
    agentBridge.sendChatMessage({
      ...opts,
      onChunk: (conversationId, messageId, delta) => {
        try {
          shellView?.webContents?.send("unified:chat-chunk", { conversationId, messageId, delta });
        } catch { /* ignore */ }
      },
    }),
  );
  ipcMain.handle("unified:decisions-list", () => agentBridge.listDecisions());
  ipcMain.handle("unified:decisions-answer", async (_ev, { id, optionKey, note }) => {
    const res = await agentBridge.answerDecision(id, optionKey, note);
    try { shellView?.webContents?.send("unified:decisions", agentBridge.listDecisions()); } catch { /* ignore */ }
    return res;
  });
  ipcMain.handle("unified:decisions-cancel", async (_ev, id) => {
    const res = await agentBridge.cancelDecision(id);
    try { shellView?.webContents?.send("unified:decisions", agentBridge.listDecisions()); } catch { /* ignore */ }
    return res;
  });
  ipcMain.handle("unified:decisions-credential", async (_ev, { id, secretValue }) => {
    const res = await agentBridge.submitCredential(id, secretValue, { appRootDir: ROOT_DIR });
    try { shellView?.webContents?.send("unified:decisions", agentBridge.listDecisions()); } catch { /* ignore */ }
    return res;
  });
  ipcMain.handle("unified:automations-list", () => agentBridge.listAutomations());
  ipcMain.handle("unified:awsh-sessions", async () => {
    const res = await agentBridge.listAwshSessions();
    if (res && Array.isArray(res.sessions)) {
      lastAwshSessions = res.sessions;
      syncFairiesRuntime();
    }
    return res;
  });
  ipcMain.handle("unified:models-list", () => agentBridge.listModels());
  ipcMain.handle("unified:voice-status", () => voiceBridge.status());
  ipcMain.handle("unified:voice-speak", (_ev, { text, voice }) => voiceBridge.speak(text, voice));
  ipcMain.handle("unified:voice-transcribe", (_ev, { audioBase64, format }) =>
    voiceBridge.transcribeBase64(audioBase64, format),
  );

  // Living Desktop (https://aitherium.com/ & aither-host/1) host-protocol verbs
  ipcMain.handle("unified:desktop-host-action", async (_ev, payload) => {
    const action = payload && payload.action;
    if (action === "status") {
      return { ok: true, mode: state.mode, windowCount: BaseWindow.getAllWindows().length, bridgePort };
    }
    if (action === "morph" && morphState.MODES.includes(payload.mode)) {
      applyMode(payload.mode);
      return { ok: true, mode: state.mode };
    }
    if (action === "toggle-overlay") {
      return toggleLivingDesktopOverlay();
    }
    if (action === "open-tab" && typeof payload.url === "string" && /^https?:\/\//i.test(payload.url)) {
      const verdict = browserPolicy.sanitizeUrl(payload.url);
      if (!verdict.ok) return { ok: false, error: verdict.reason };
      const tab = tabManager.openTab({ url: verdict.url, activate: true });
      applyMode("workbench");
      return { ok: true, tabId: tab.id, url: tab.url };
    }
    if (action === "daemon-call") {
      if (payload.target === "harness") return harnessRelay.relayHarness(payload);
      if (payload.target === "supervisor") {
        return localNode ? localNode.call(payload) : { ok: false, error: "local node supervisor unavailable" };
      }
      return { ok: false, error: "unsupported daemon target" };
    }
    if (action === "desk-command") {
      const id = String(payload.id || "");
      if (id === "browser.open") {
        applyMode("workbench");
        return { ok: true };
      }
      if (id === "desk.hide") {
        applyMode("avatar");
        return { ok: true };
      }
      return { ok: true };
    }
    if (action === "desk-verb") {
      if (payload.verb === "canvas") {
        applyMode("workbench");
        return { ok: true };
      }
      return { ok: true };
    }
    return { ok: false, error: "unsupported desktop host action" };
  });
}

function createUnifiedWindow() {
  const userData = app.getPath("userData");
  const display = activeDisplayWorkArea();
  tenantCtx = resolveUnifiedTenant();
  state = morphState.loadState(userData, display);
  state.homeUrl = tenantCtx.homeUrl;

  const isSingleApp = Boolean(tenantCtx.singleApp);
  if (isSingleApp) {
    state.mode = "desktop";
  }

  const initialBounds = isSingleApp
    ? morphState.clampBounds("workbench", state.boundsByMode.workbench, display)
    : state.mode === "desktop"
      ? morphState.defaultBoundsFor("desktop", display)
      : morphState.clampBounds(state.mode, state.boundsByMode[state.mode], display);
  const lim = isSingleApp ? morphState.MODE_LIMITS.workbench : morphState.MODE_LIMITS[state.mode];

  // Customer single-app mode (e.g. GargBot): native OS framed resizable window,
  // zero Aither morph/avatar/workbench chrome. Owner mode: frameless 3-morph BaseWindow.
  mainWindow = new BaseWindow({
    x: initialBounds.x,
    y: initialBounds.y,
    width: initialBounds.width,
    height: initialBounds.height,
    minWidth: lim.minW,
    minHeight: lim.minH,
    frame: isSingleApp,
    autoHideMenuBar: isSingleApp,
    transparent: false,
    backgroundColor: "#0a0b0f",
    roundedCorners: true,
    alwaysOnTop: isSingleApp ? false : lim.alwaysOnTop,
    resizable: isSingleApp ? true : lim.resizable,
    title: tenantCtx.windowTitle,
  });

  if (!isSingleApp) {
    shellView = new WebContentsView({
      webPreferences: {
        preload: path.join(__dirname, "unified-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
      },
    });
    mainWindow.contentView.addChildView(shellView);
    shellView.webContents.on("before-input-event", (event, input) => {
      if (input?.type !== "keyDown") return;
      if (handleFocusedShortcut(input)) event.preventDefault();
    });
  }

  const adblock = createAdblock({ dir: path.join(userData, "adblock") });
  agentBridge = createAgentBridge({ userDataDir: userData });
  voiceBridge = createVoiceBridge();
  stores = createBrowserStores({
    userDataDir: userData,
    homeUrl: state.homeUrl,
    onDownloadsChange: (rows) => {
      try { shellView?.webContents?.send("unified:downloads", rows); } catch { /* ignore */ }
    },
  });

  const initialLivingDesktopUrl = tenantCtx.customer
    ? tenantCtx.homeUrl
    : morphState.livingDesktopUrlForShell(state.livingDesktopShell);
  const initialLivingDesktopPartition = tenantCtx.customer
    ? undefined
    : "persist:living-desktop";

  tabManager = createTabManager({
    baseWindow: mainWindow,
    WebContentsViewCtor: WebContentsView,
    sessionApi: session,
    adblock,
    stores,
    desktopPreloadPath: path.join(__dirname, "desktop-preload.cjs"),
    defaultWorkspace: tenantCtx.workspaceSlug,
    homeUrl: state.homeUrl,
    livingDesktopUrl: initialLivingDesktopUrl,
    livingDesktopPartition: initialLivingDesktopPartition,
    onShortcut: handleFocusedShortcut,
    onChange: (snap) => {
      try { shellView?.webContents?.send("unified:tabs", snap); } catch { /* ignore */ }
    },
  });

  // Restore active stage's persisted tabs (in --smoke, stay offline with about:blank)
  if (IS_SMOKE) {
    tabManager.replaceAllTabs([{ url: "about:blank", title: "Smoke", workspace: "", pinned: true }]);
  } else if (tenantCtx.customer) {
    tabManager.replaceAllTabs([
      { url: tenantCtx.homeUrl, title: tenantCtx.brandName, workspace: tenantCtx.workspaceSlug, pinned: true },
    ]);
  } else {
    tabManager.replaceAllTabs(stores.activeStageTabs());
  }

  mainWindow.on("resize", () => broadcastState());
  mainWindow.on("moved", () => {
    const key = tenantCtx?.singleApp ? "workbench" : state.mode;
    if (key === "avatar" || key === "workbench") {
      state.boundsByMode[key] = mainWindow.getBounds();
      morphState.saveState(userData, state);
    }
  });
  mainWindow.on("closed", () => {
    if (decisionPollTimer) clearInterval(decisionPollTimer);
    if (deskHeartbeatStop) {
      try { deskHeartbeatStop(); } catch { /* ignore */ }
      deskHeartbeatStop = null;
    }
    bridgeServer?.close?.().catch?.(() => {});
    tabManager?.dispose();
    mainWindow = null;
  });

  if (isSingleApp) {
    // Pure single-app customer window: attach the full-bleed tenant WebContentsView immediately.
    broadcastState();
    if (IS_SMOKE) {
      const ok = BaseWindow.getAllWindows().length === 1;
      setTimeout(() => app.exit(ok ? 0 : 1), 250);
    }
  } else {
    shellView.webContents.on("did-finish-load", () => {
      broadcastState();
      shellView.webContents.send("unified:tabs", tabManager.snapshot());
      shellView.webContents.send("unified:decisions", agentBridge.listDecisions());
      shellView.webContents.send("unified:downloads", stores.listDownloads());
      if (IS_SMOKE) {
        const ok = BaseWindow.getAllWindows().length === 1;
        setTimeout(() => app.exit(ok ? 0 : 1), 200);
      }
    });

    if (IS_SMOKE) {
      shellView.webContents.on("did-fail-load", (_ev, code, desc) => {
        console.error(`[unified-smoke] shell failed to load (${code}): ${desc}`);
        app.exit(1);
      });
      const smokeGuard = setTimeout(() => {
        console.error("[unified-smoke] timed out waiting for shell did-finish-load");
        app.exit(1);
      }, 15000);
      if (typeof smokeGuard.unref === "function") smokeGuard.unref();
    }

    loadShellUrl();
  }

  if (!IS_SMOKE) {
    buildTray();
    if (!isSingleApp || process.env.AWDESK_BRIDGE_ENABLE === "1") {
      startBridge();
    }
    // Non-blocking Widevine CDM init for Castlabs Electron
    try {
      getWidevine()
        .ensure()
        .then((snap) => {
          widevinePhase = snap?.phase || "ready";
          broadcastState();
        })
        .catch(() => {});
    } catch { /* non-Castlabs fallback */ }

    if (!isSingleApp) {
      try {
        localNode = createLocalNode({ log: (line) => console.log(`[unified-node] ${line}`) });
        localNode.autoBootHarness?.();
      } catch { /* local-node optional */ }

      wireLivingDesktopOverlayHost();
      startFairiesRuntime();

      // Write ~/.aither/decisions/.desk-alive every 20s with attention="fairy" so
      // adk.decisions.notify routes decision cards into the unified AitherBrowser
      // instead of falling back to the legacy Tk popup.py window.
      deskHeartbeatStop = decisionCards.startHeartbeat({
        claim: () => (mainWindow && !mainWindow.isDestroyed() ? { attention: "fairy" } : null),
      });
      decisionPollTimer = setInterval(() => {
        if (!shellView || shellView.webContents.isDestroyed()) return;
        try {
          shellView.webContents.send("unified:decisions", agentBridge.listDecisions());
          syncFairiesRuntime();
          shellView.webContents.send("unified:fairies", {
            visible: fairiesStarted ? Boolean(orbWindow.orbVisible()) : false,
            cluster: currentFairyClusterSnapshot(),
          });
        } catch { /* ignore */ }
      }, 5000);
    }
  }
}

if (USE_LEGACY) {
  require("../main.cjs");
} else {
  if (!IS_SMOKE) {
    const gotLock = app.requestSingleInstanceLock();
    if (!gotLock) {
      app.quit();
    } else {
      app.on("second-instance", (_ev, argv) => {
        if (Array.isArray(argv) && argv.includes("--keepalive")) return;
        if (!mainWindow || mainWindow.isDestroyed()) return;
        if (mainWindow.isMinimized()) mainWindow.restore();
        mainWindow.show();
        mainWindow.focus();
      });
    }
  }

  app.whenReady().then(() => {
    registerIpc();
    createUnifiedWindow();
    if (!IS_SMOKE && !tenantCtx?.singleApp) {
      try {
        globalShortcut.register("Alt+1", () => { mainWindow?.show(); applyMode("avatar"); });
        globalShortcut.register("Alt+2", () => { mainWindow?.show(); applyMode("workbench"); });
        globalShortcut.register("Alt+3", () => { mainWindow?.show(); applyMode("desktop"); });
        globalShortcut.register("CommandOrControl+Shift+D", () => { toggleLivingDesktopOverlay(); });
      } catch { /* headless fallback */ }
    }
  });

  app.on("will-quit", () => {
    globalShortcut.unregisterAll();
    if (fairiesStarted) {
      try { orbWindow.stopOrb(); } catch { /* ignore */ }
      fairiesStarted = false;
    }
    try {
      if (livingDesktopWindow.isOpen()) livingDesktopWindow.hideLivingDesktop();
    } catch { /* ignore */ }
    if (deskHeartbeatStop) {
      try { deskHeartbeatStop(); } catch { /* ignore */ }
      deskHeartbeatStop = null;
    }
    bridgeServer?.close?.().catch?.(() => {});
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") app.quit();
  });
}
