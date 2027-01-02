"use strict";

const path = require("node:path");
const { fileURLToPath, pathToFileURL } = require("node:url");
const {
  app,
  BrowserWindow,
  dialog,
  globalShortcut,
  ipcMain,
  Menu,
  nativeImage,
  Notification,
  powerMonitor,
  screen,
  shell,
  Tray,
} = require("electron");

// Never let a stray async pipe error (e.g. EPIPE on a dead PowerShell helper) pop
// Electron's blocking Win32 dialog.showErrorBox and freeze the main thread until
// hang-watchdog SIGKILLs the app. Log cleanly instead.
process.on("uncaughtException", (error) => {
  console.error("[desk] uncaughtException:", (error && error.stack) || error);
});
process.on("unhandledRejection", (reason) => {
  console.error("[desk] unhandledRejection:", (reason && reason.stack) || reason);
});

// The "Lend memory" engine runs as its own process on Windows (kv-lend-electron.cjs,
// lendProcessSpawner): that process is this same file, and it must skip ALL of Desk below,
// the GPU pinning in present-policy.cjs first of all.
{
  const kvLendProcess = require("./kv-lend-electron.cjs");
  if (kvLendProcess.isLendProcess()) {
    kvLendProcess.runLendProcess({ app, BrowserWindow, ipcMain, powerMonitor });
    return;
  }
}

// `Desk.exe --quit` (the jump list's "Quit Aither", the Start menu): ask the running Desk to
// quit through the single-instance channel, and end it if it is still there after 3 s -- a
// main thread stuck in a loop never reads the request (Garg 2026-10-16, Task Manager).
// Decided HERE, before the rest of Desk loads: below this line the launch took 3.4-8.9 s
// just to reach the old branch (measured on 0.1.21, 2026-10-17). Never starts a Desk. A kid
// desk does not quit this way. The lock is the real profile's: same name and userData dir
// as the Desk below sets (app-identity.cjs), an explicit --user-data-dir keeping its own.
if (process.argv.includes("--quit")) {
  const kidQuit = require("./kid-desk.cjs").resolveKidDesk();
  if (!(process.argv.includes("--smoke") && !kidQuit.enabled)) {
    const { INTERNAL_APP_NAME, userDataDirFor } = require("./app-identity.cjs");
    app.setName(INTERNAL_APP_NAME);
    if (kidQuit.enabled || !app.commandLine.hasSwitch("user-data-dir")) {
      app.setPath("userData", userDataDirFor(app.getPath("appData")));
    }
    if (app.requestSingleInstanceLock() || kidQuit.enabled) {
      app.exit(0);
    } else {
      // own: this launch's GPU/network children are Desk.exe too; never wait for or end them.
      require("./quit-others.cjs").quitRunningDesk({ own: () => app.getAppMetrics().map((m) => m.pid) })
        .then((r) => console.log(`[desk] --quit: ${r.asked} running, ${r.forced} ended`))
        .catch((error) => console.warn("[desk] --quit:", error?.message || error))
        .finally(() => app.exit(0));
    }
    return;
  }
}

// Owner's PC or a customer's (desk-posture.cjs)? A workspace install runs light: normal
// priority, Chromium throttling ON for hidden/occluded windows, Lend memory off by default,
// no empty avatar stage. Garg 2026-10-16: the owner-box tuning cost a customer 31.6 % CPU.
const deskPostureState = require("./desk-posture.cjs").deskPosture({
  env: process.env,
  tenant: (() => { try { return require("./desk-tenant.cjs").currentTenant(); } catch { return null; } })(),
});
console.log(`[desk] posture: ${deskPostureState.customer ? "customer" : "owner"} (${deskPostureState.reason})`);

// A transparent always-on-top overlay must never be treated as "in the
// background". Measured 2026-09-18 over CDP with an IDLE renderer (0.7 s of work
// per 6 s): frame gaps of almost exactly 1000 ms, several per 10 s -- Chromium's
// 1 fps requestAnimationFrame throttle, applied whenever Windows' native
// occlusion tracker judged the overlay covered (it sits under/over other
// windows all day) or the renderer "backgrounded". On screen that is the avatar
// freezing for a second at a time. The window-level half is
// `backgroundThrottling: false` on the avatar BrowserWindow below.
// On a CUSTOMER desk Chromium's throttling stays on: a hidden tab, a covered window and the
// hidden avatar drop to 1 fps instead of burning a stranger's CPU (desk-posture.cjs).
if (!deskPostureState.throttle) app.commandLine.appendSwitch("disable-features", "CalculateNativeWinOcclusion");
// Allow floating focusable:false windows (voice dictation pill, live mic meter)
// to start WebAudio AnalyserNode / AudioContext immediately without a click inside the pill.
app.commandLine.appendSwitch("autoplay-policy", "no-user-gesture-required");
// How frames reach the screen (software present + the integrated adapter on
// Windows): the measurement and the knobs live in present-policy.cjs.
const presentState = require("./present-policy.cjs").applyPresentPolicy(app, {
  execFile: require("node:child_process").execFile,
  posture: deskPostureState,
});
const bgHibernation = require("./background-hibernation.cjs");
{
  const ozone = bgHibernation.resolveLinuxOzonePolicy({
    platform: process.platform,
    argv: process.argv,
    env: process.env,
    needsClickThrough: true,
  });
  for (const [sw, val] of ozone.switches) {
    if (val === undefined) app.commandLine.appendSwitch(sw);
    else app.commandLine.appendSwitch(sw, val);
  }
  const bgSwitches = bgHibernation.backgroundCommandLineSwitches({
    startInBackground: process.argv.includes("--background"),
    argv: process.argv,
    env: process.env,
  });
  for (const [sw, val] of bgSwitches) {
    if (val === undefined) app.commandLine.appendSwitch(sw);
    else app.commandLine.appendSwitch(sw, val);
  }
}
if (!deskPostureState.throttle) {
  app.commandLine.appendSwitch("disable-renderer-backgrounding");
  app.commandLine.appendSwitch("disable-backgrounding-occluded-windows");
}
// Chromium starts an unsandboxed DX12 info-collection GPU process two minutes after start.
// On a GPU-present test build it never exited and burned ~65 % of a core (measured
// 2026-10-16: `--type=gpu-process --use-gl=disabled`, 158 s of CPU in 4 min). The info only
// feeds Chromium's own stats; a customer desk does without it, whatever DESK_PRESENT says.
if (deskPostureState.customer) {
  app.commandLine.appendSwitch("disable-gpu-process-for-dx12-info-collection");
} else {
  app.commandLine.appendSwitch("disable-gpu-process-for-dx12-info-collection");
}

// Main-process event-loop lag, measured not guessed: adaptive ticker (250 ms while a
// window is visible, 2000 ms while hibernated in --background) keeps idle wakeups ~40x
// lower while still reporting `mainLag` {maxMs, over100, windowS} on /health.
const mainLag = { maxMs: 0, over100: 0, windowS: 10, worst: [] };
let mainLagTimer = null;
let mainLagStopped = false;
{
  let windowStart = Date.now();
  let cur = { maxMs: 0, over100: 0 };
  const scheduleLagTick = () => {
    if (mainLagStopped) return;
    const stepMs = bgHibernation.hasVisibleWindow(BrowserWindow) ? 250 : 2000;
    const expected = Date.now() + stepMs;
    mainLagTimer = setTimeout(() => {
      mainLagTimer = null;
      if (mainLagStopped) return;
      const now = Date.now();
      const late = Math.max(0, now - expected);
      if (late > cur.maxMs) cur.maxMs = late;
      if (late > 100) {
        cur.over100 += 1;
        mainLag.worst.push({ at: new Date(now).toISOString().slice(11, 19), ms: late });
        if (mainLag.worst.length > 8) mainLag.worst.shift();
      }
      if (now - windowStart >= mainLag.windowS * 1000) {
        mainLag.maxMs = cur.maxMs;
        mainLag.over100 = cur.over100;
        cur = { maxMs: 0, over100: 0 };
        windowStart = now;
      }
      scheduleLagTick();
    }, stepMs);
    mainLagTimer.unref?.();
  };
  scheduleLagTick();
}

// Kid desk (kid-desk.cjs): a guardian turns it on for a child's PC through MACHINE policy
// (HKLM / the HKLM-named ProgramData), never anything in the child's own scope. Resolved
// HERE, before any env-driven door below, so kid mode can close those doors too. Then the
// roster is EMPTY and no character can be switched to, installed or spawned -- every
// caller goes through listCharacters/installCharacter, so no path reaches an adult body.
const kidDesk = require("./kid-desk.cjs");
let kidDeskState = null;
function kidDeskMode() {
  if (!kidDeskState) {
    kidDeskState = kidDesk.resolveKidDesk();
  }
  return kidDeskState;
}
// Kid mode refuses to run at all when the launch opened a debug door (--inspect*,
// --remote-debugging-*, --js-flags, run-as-node, NODE_OPTIONS, a live inspector).
// The release binary's fuses already close the Node doors; this also holds on an unfused build.
require("./kid-launch-guard.cjs").refuseOpenDoors(kidDeskMode(), {
  argv: process.argv,
  vars: process.env,
  inspectorUrl: require("node:inspector").url() || "",
}, { inspector: require("node:inspector") });
// In kid mode no CDP door opens: not Chromium's --remote-debugging-* launch switches and
// not DESK_CDP_PORT (a child sets either from their own scope and could then drive the
// classroom window anywhere).
kidDesk.scrubDebugSwitches(kidDeskMode(), app.commandLine);
// Opt-in diagnostics door: DESK_CDP_PORT=9223 exposes the renderer over CDP so
// scripts/perf-gate.cjs (and cdp-probe / cdp-profile) can measure the running
// app from outside. Must be set before the app is ready; off by default; never in kid mode.
if (kidDesk.allowCdpPort(kidDeskMode()) && /^\d{2,5}$/.test(String(process.env.DESK_CDP_PORT || ""))) {
  app.commandLine.appendSwitch("remote-debugging-port", String(process.env.DESK_CDP_PORT));
}
const decisionCards = require("./decision-cards.cjs");
// A decision card as an ACTIONABLE Windows toast (Approve / Later / Open) that asks
// and never opens a window (A1, attention plan 2026-11-18).
const cardToast = require("./card-toast.cjs");
/** The tickets a shown card toast carries: a desk:// link alone cannot answer a card. */
const cardTickets = cardToast.createTicketStore();
const sessionContext = require("./session-context.cjs");
const tuiAnswer = require("./tui-answer.cjs");
const signedApproval = require("./signed-approval.cjs");
const {
  fetchChannels: fetchRelayChannels,
  fetchHistory: fetchRelayHistory,
  fetchThread: fetchRelayThread,
  post: postToRelay,
  postThreadReply: postRelayThreadReply,
  RELAY_CHANNEL,
  RELAY_NICK,
} = require("./relay-feed.cjs");
const marketClient = require("./market-client.cjs");
// The Deck's avatar store (W4-04): choosing a library or VRoid model installs it.
const avatarLibrarySync = require("./avatar-library-sync.cjs");
// The agent avatars follow the person (2026-10-16): the platform catalog says which avatar
// each agent wears on every device; this desk pulls it and pushes its own choices.
const avatarCatalogSync = require("./avatar-catalog-sync.cjs");
/** VRoid models the broker last returned, by id -- the install handler's source of truth. */
const vroidSeen = new Map();
/** Market listing ids the Deck was last shown -- the only ids desk:market-install accepts. */
const marketSeen = new Set();
// Full system awareness (#9): the five snapshot clients the deck's System
// section renders. Each fails soft (ok:true + per-source ERROR notes) — a
// down gateway is a rendered state, never a broken panel.
const { systemSnapshot } = require("./system-client.cjs");
// The Atlas program-manager board (Genesis /atlas/issues/board through the
// gateway MCP door). Both verbs answer {ok:false, error} on failure.
const { atlasBoard, atlasDigest, atlasPresence } = require("./atlas-client.cjs");
// Local awxr / awnix-xr Spatial XR & Hand-Cam daemon (127.0.0.1:9455).
const {
  resolveXrBase,
  xrSnapshot,
  xrCamToggle,
  xrCamConfig,
  xrDisplayMode,
  xrGesture,
  xrMacro,
  xrWhisper,
  xrGlance,
  xrPairInfo,
  xrAdbBridge,
} = require("./xr-client.cjs");
// The fairy's swarm: who posted (relay) and who is active (presence). Pure helpers.
const agentPresence = require("./agent-fairy.cjs");
const { voiceSnapshot } = require("./voice-client.cjs");
const { visionSnapshot } = require("./vision-client.cjs");
const { routeDrop, routeShare, synthesizeVerdict, stagePath, cleanupStage } = require("./drop-router.cjs");
// Snipping tool + clipboard mirror into AitherOS Online (snip-window.cjs owns its IPC).
const capture = require("./snip-window.cjs");
// Screen recorder (recorder-window.cjs owns its IPC; region overlay = snip.html).
const recorder = require("./recorder-window.cjs");
// The floating ask orb (owner, 2026-11-02): orb-window.cjs owns both windows
// and every desk:orb-* channel; main only starts it and routes its registry rows.
const orbWindow = require("./orb-window.cjs");
// How the companion is drawn (owner 2026-11-20): avatar, fairy, both or swarm.
const displayMode = require("./display-mode.cjs");
// The list behind the fairy's "N more waiting ›" (owner, 2026-11-10: 99+ cards,
// and the one a session was stopped on could not be found). fairy-queue.cjs is
// the pure view; this module owns the window and opens a card on openInbox.
const fairyQueueWindow = require("./fairy-queue-window.cjs");
// [audio] System speakers + microphone (Core Audio through one warm PowerShell);
// audio-control.cjs owns the OSD + the Audio flyout. Registry rows: group "audio".
const audio = require("./audio-control.cjs");
const { desktopSnapshot } = require("./browser-client.cjs");
const { connectSnapshot } = require("./connect-client.cjs");
const { createBridgeServer, DEFAULT_PORT } = require("./bridge-server.cjs");
// ONE inventory of what Desk can do and which menus carry it. Menus are rendered
// from it; nothing lists a capability by hand (docs/UX-REIMPLEMENTATION.md).
const commandRegistry = require("./command-registry.cjs");
// ── Quick menu, notes, whiteboards, right-click menu (owner 2026-11-02) ───────
// "just right click anywhere and start capturing/recording/drawing/writing/
// taking notes" + "spawn a virtual clipboard/whiteboard anywhere and put it away
// ... just like the rest of the taskbar". Each module owns its own IPC and
// windows; main only wires the command ids, the tray and the hotkeys.
const quickMenu = require("./quick-menu.cjs").createQuickMenu({
  electron: require("electron"),
  registry: commandRegistry,
  run: (id) => runCommand(id, undefined, { surface: "shortcut" }),
  // The ring's own ids (the fairy's dock answers, Windows' desktop menu).
  runExtra: (id) => orbWindow.runRingExtra(id),
});
// The ONE ring (owner 2026-11-23): the fairy flies to the centre and the ring opens
// around it; Alt+Space hold, Ctrl+Alt+Q and the empty-desktop right-click all use it.
try { orbWindow.setRingOpener(quickMenu); } catch { /* not up yet */ }

// ── Switchable Encasing OS Shell (Win32 AppBar / Wayland Layer-Shell) + Fairy Radial ──
// Encases the live desktop with Left Aither Rail + Right awconnect Sidecar (Ctrl+Alt+Shift+A)
// and launches the transparent Multi-Ring Tiered Fairy Radial Constellation (tray click / Ctrl+Alt+R).
async function dispatchCardWork(card, directive, { emit = () => {} } = {}) {
  const fairyAttention = require("./fairy-attention.cjs");
  const commandHarness = require("./command-harness.cjs");
  const prompt = fairyAttention.buildCardWorkPrompt(card, directive);
  const res = await commandHarness.runHarnessCommand(prompt, {
    harness: process.env.AWDESK_COMMAND_HARNESS || "awdk",
    modelProfile: process.env.AWDESK_FUSION_PROFILE || undefined,
    emit,
  });
  if (res && (res.ok || !res.unreachable)) {
    return { ...res, backend: "harness" };
  }
  emit({ text: "[backend] harness :8362 unavailable — falling back to CommandAgent", phase: "run" });
  try {
    const cmdRes = await getCommandAgent(getFleetControl()).run(prompt, { source: "decision-card" });
    return {
      ok: Boolean(cmdRes && cmdRes.ok !== false),
      reply: String((cmdRes && (cmdRes.reply || cmdRes.text)) || "Dispatched to CommandAgent."),
      session: (cmdRes && cmdRes.session) || null,
      backend: "command-agent",
    };
  } catch (err) {
    return {
      ok: false,
      error: String((err && err.message) || err || "autonomous dispatch failed"),
      backend: "command-agent",
    };
  }
}

const sharedModelRouter = require("./model-router.cjs").createModelRouter();
const sharedEdgeSwarmClient = require("./edge-swarm-client.cjs").createEdgeSwarmClient({
  getRoutingMode: () => sharedModelRouter.getSnapshot().routing_mode,
});
const sharedFairySre = require("./fairy-sre.cjs").createFairySre();
let sharedQuotaClient = null;
function getUnifiedQuotaClient() {
  if (!sharedQuotaClient) {
    sharedQuotaClient = require("./spend-client.cjs").createUnifiedQuotaClient({
      spendClient: spendClient(),
      modelRouter: sharedModelRouter,
    });
  }
  return sharedQuotaClient;
}
let sharedOsControlBridge = null;
function getOsControlBridge() {
  if (!sharedOsControlBridge) {
    sharedOsControlBridge = require("./os-control-bridge.cjs").createOsControlBridge({
      modelRouter: sharedModelRouter,
      shellBridge: encasingShell,
      audioControl: audio,
    });
  }
  return sharedOsControlBridge;
}

const encasingShell = require("./encasing-shell.cjs").createEncasingShell({
  electron: require("electron"),
  rootDir: path.join(__dirname, ".."),
  modelRouter: sharedModelRouter,
  osControlBridge: () => getOsControlBridge(),
  quotaClient: () => getUnifiedQuotaClient(),
  edgeSwarmClient: sharedEdgeSwarmClient,
  runCommand: (id) => runCommand(id, undefined, { surface: "shortcut" }),
  getNeedsYou: () => (Array.isArray(openDecisions) && openDecisions.length ? openDecisions : (Array.isArray(needsYou) ? needsYou : [])),
  answerCard: (id, key) => answerDeckCard(id, key, null),
  snoozeCard: (id) => { try { if (id) snoozeNeedsYou(String(id)); } catch { /* ignore */ } },
  dispatchCardWork: (card, directive, opts) => dispatchCardWork(card, directive, opts),
  getInputState: () => ensureDesktopRightHook().getInputBindings(),
  cycleMouseMode: () => { ensureDesktopRightHook().cycleHandMode(); if (tray) refreshTrayMenu(); },
  switchVirtualDesktop: (delta) => ensureDesktopRightHook().switchVirtualDesktop(delta),
  newVirtualDesktop: () => ensureDesktopRightHook().newVirtualDesktop(),
  onReadContext: (opts) => orbWindow.readActiveContext(opts),
  onBeforeShowBubble: () => { try { orbWindow.closeBubble?.(); } catch { /* ignore */ } },
  speakAloud: (text) => { try { speakAloud(String(text || "").slice(0, 320)); } catch { /* ignore */ } },
  getRecordingState: () => {
    try {
      if (recorder && typeof recorder.status === "function") return recorder.status();
      if (recorder && typeof recorder.isRecording === "function") {
        return { recording: Boolean(recorder.isRecording()), paused: false, elapsedMs: 0 };
      }
    } catch { /* ignore */ }
    return { recording: false, paused: false, elapsedMs: 0 };
  },
  stopRecording: () => (recorder && typeof recorder.stopRecording === "function" ? recorder.stopRecording() : Promise.resolve()),
  pauseRecording: () => (recorder && typeof recorder.togglePause === "function" ? recorder.togglePause() : Promise.resolve()),
  shouldAutoSpeak: () => (typeof voiceAllMuted === "function" ? !voiceAllMuted() : true),
  ensureDesktopSession: (opts) => (typeof ensureDesktopSession === "function" ? ensureDesktopSession(opts) : Promise.resolve(false)),
  openBrowser: (url) => {
    const cleanUrl = (typeof url === "string" && url.trim()) ? url.trim() : null;
    if (cleanUrl) {
      const verdict = browserPolicy.sanitizeUrl(cleanUrl);
      if (verdict.ok) {
        return Boolean(browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url }));
      }
    }
    return Boolean(browserWindow.createBrowserWindow({ askAgent: browserAskAgent }));
  },
  openUrl: (url) => {
    const raw = String(url || "").trim();
    if (!raw) return;
    if (/^https?:\/\//i.test(raw) && process.env.AITHER_DISABLE_ELECTRON_BROWSER !== "1") {
      const verdict = browserPolicy.sanitizeUrl(raw);
      if (verdict.ok) {
        const bw = browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
        if (bw) return;
      }
    }
    try { void shell.openExternal(raw); } catch { /* ignore */ }
  },
  onStateChange: (st) => {
    try { browserWindow.syncEncasingShell?.(Boolean(st && st.active)); } catch { /* ignore */ }
    try { if (tray) refreshTrayMenu(); } catch { /* ignore */ }
  },
});
try {
  orbWindow.setBeforeOpenBubble?.(() => {
    try { encasingShell.closeBubbleIfUnpinned?.(); } catch { /* ignore */ }
  });
  orbWindow.setOpenCopilot?.((prefill) => {
    try { encasingShell.dispatchAction?.("chat.open", { focusTab: "chat", prefill: String(prefill || "") }); } catch { /* ignore */ }
  });
} catch { /* ignore */ }

// The empty-desktop right-click arrives from the native WH_MOUSE_LL helper
// (desktop-right-hook.cjs + native/windows/DeskMouseHook.cs). Built lazily with the
// .NET Framework csc.exe; fail-soft, and OFF when the Settings switch is off.
let desktopRightHook = null;
function ensureDesktopRightHook() {
  if (desktopRightHook) return desktopRightHook;
  let lastNotifiedMouseMode = "";
  desktopRightHook = require("./desktop-right-hook.cjs").createDesktopRightHook({
    app,
    onRight: (point) => { void orbWindow.openRing({ at: point, hold: false }); },
    onHandGesture: (ev) => {
      const g = String(ev && ev.gesture || "");
      if (g === "mode") {
        const m = String(ev.mode || "browse");
        const prev = lastNotifiedMouseMode;
        lastNotifiedMouseMode = m;
        // Suppress the initial boot mode announcement so no top-right bubble pops up on startup.
        if (prev && prev !== m) {
          const txt = m === "touchpad"
            ? "Mouse Mode: TOUCHPAD"
            : (m === "browse"
              ? "Mouse Mode: BROWSE"
              : "Mouse Mode: OFF");
          const sub = m === "touchpad"
            ? "Mid-Click ↔/↕ · M4/M5 swipe"
            : (m === "browse" ? "Native clicks · M4/M5 swipe" : "M4+M5 to re-enable");
          encasingShell.showOsd(txt, 2000, { sub, source: "input-gesture" });
        }
        if (tray) refreshTrayMenu();
      } else if (g === "scroll_axis") {
        encasingShell.showOsd(
          ev.axis === "horizontal" ? "↔ Horizontal Scroll ON" : "↕ Vertical Scroll restored",
          1500,
          { sub: ev.axis === "horizontal" ? "Middle-click to return ↕" : "", source: "input-gesture" },
        );
      } else if (g === "3f_hold" || g === "super_3f_hold") {
        void encasingShell.openDictate("once");
      } else if (g === "super_3f_up") {
        runCommand("snip.region", undefined, { surface: "shortcut" });
      } else if (g === "3f_wheel" || g === "super_4f_left" || g === "super_4f_right") {
        const dir = g === "super_4f_left" ? -1 : (g === "super_4f_right" ? 1 : Number(ev.delta || 1));
        void encasingShell.openHotbarOnLayer(dir > 0 ? "__cat_next" : "__cat_prev");
      } else if (g === "4f_up") {
        void encasingShell.dispatchAction("app.cmdctr");
      } else if (g === "super_4f_up") {
        void encasingShell.toggleRadial();
      } else if (g === "4f_down") {
        void encasingShell.toggleHotbar();
      } else if (g === "super_4f_down") {
        void encasingShell.toggleShell().then(() => refreshTrayMenu());
      } else if (g === "4f_dl") {
        void encasingShell.toggleAutoHideLeft().then(() => refreshTrayMenu());
      } else if (g === "4f_dr") {
        void encasingShell.toggleRight("connect");
      } else if (g === "4f_ul" || g === "4f_ur") {
        const side = g === "4f_ul" ? "left" : "right";
        if (!ev || !ev.handled) {
          try { void ensureDesktopRightHook().snapWindow?.(side); } catch { /* ignore */ }
        }
        encasingShell.showOsd(side === "left" ? "◧ Window snapped Left" : "◨ Window snapped Right", 1400, {
          source: "input-gesture",
        });
      } else if (g === "4f_left" || g === "4f_right") {
        const delta = g === "4f_left" ? -1 : 1;
        if (!ev || !ev.handled) {
          try { void ensureDesktopRightHook().switchVirtualDesktop?.(delta); } catch { /* ignore */ }
        }
        try { encasingShell.notifyVirtualDesktopsChanged?.(); } catch { /* ignore */ }
        encasingShell.showOsd(delta < 0 ? "◂ Previous Desktop" : "▸ Next Desktop", 1300, {
          source: "input-gesture",
        });
      } else if (g === "desktop_switched") {
        try { encasingShell.notifyVirtualDesktopsChanged?.(); } catch { /* ignore */ }
      }
    },
    onKeyCombo: (ev) => {
      const action = String(ev && ev.action || "");
      if (action === "radial") {
        void encasingShell.toggleRadial();
      } else if (action === "palette") {
        try { encasingShell.toggleLauncher(); } catch { /* ignore */ }
      }
    },
    log: (line) => console.warn(`[desk] ${line}`),
  });
  return desktopRightHook;
}
// The intent bar (owner 2026-11-16, intent-bar.cjs): the registry's palette rows as
// tools with schemas and effects, `>` ranking with pinned + recent, and a sentence
// planned through MicroScheduler (the local Bonsai only when the platform is down).
// The SAME instance answers the launcher, the desk MCP server (desk_tools /
// desk_tool_run / desk_intent) and scripts/desk-tools.cjs, so agents and the owner
// use one command surface. Built on first use.
const intentBarMemory = require("./intent-bar.cjs").createBarMemory();
let intentBarInstance = null;
function intentBar() {
  if (!intentBarInstance) {
    const localChatFn = (messages) => require("./local-ai.cjs").createLocalAi().chat(messages);
    const llm = require("./assist-llm.cjs").createAssistLlm({
      gateway: require("./gateway-mcp.cjs"),
      router: sharedModelRouter,
      enableMultiEndpointFallback: true,
      localChat: localChatFn,
    });
    intentBarInstance = require("./intent-bar.cjs").createIntentBar({
      registry: commandRegistry,
      ctx: () => commandContext(),
      memory: intentBarMemory,
      chat: (opts) => llm.chat(opts),
      localChat: localChatFn,
      router: sharedModelRouter,
      osControlBridge: getOsControlBridge(),
      runTool: (id, args, { surface }) => runBarTool(id, args, surface),
    });
  }
  return intentBarInstance;
}
// `timer 10m tea` (desk-timers.cjs): a desktop notification when it ends.
let deskTimersInstance = null;
function deskTimers() {
  if (!deskTimersInstance) {
    deskTimersInstance = require("./desk-timers.cjs").createTimers({
      notify: ({ title, body }) => {
        if (Notification.isSupported()) new Notification({ title, body }).show();
        Promise.resolve().then(() => speakAloud(`${title.replace(/^\W+/, "")} — time is up`, undefined, undefined, undefined, "service:awdesk"))
          .catch(() => { /* voice is optional; the notification already showed */ });
      },
    });
  }
  return deskTimersInstance;
}
// The keyboard's Copilot key opens the bar (copilot-key.cjs). Started after app ready
// when the setting is on (default); stopped in before-quit.
let copilotKeyInstance = null;
function copilotKey() {
  if (!copilotKeyInstance) {
    copilotKeyInstance = require("./copilot-key.cjs").createCopilotKey({
      onPress: () => launcher.press(),
      onKeyCombo: (ev) => {
      const action = String(ev && ev.action || "");
      if (action === "radial") {
        void encasingShell.toggleRadial();
      } else if (action === "palette") {
        try { encasingShell.toggleLauncher(); } catch { /* ignore */ }
      }
    },
    log: (line) => console.warn(`[desk] ${line}`),
    });
  }
  return copilotKeyInstance;
}
// ONE Alt+Space key (owner 2026-11-02): tap = the Alfred launcher, hold = the radial
// above. The key stays the "search.universal" row; only the SHORTCUT surface routes
// here, so the tray/palette keep opening the search page's launcher.
const launcher = require("./launcher-window.cjs").createLauncher({
  electron: require("electron"),
  registry: commandRegistry,
  // Owner 2026-11-17: "integrate with alt+space for push to talk too". In talk mode
  // "hold" the HOLD gesture is push-to-talk (down = listen, keyup = send) and a TAP
  // still opens the launcher -- the tap/hold split already existed for the radial, so
  // nothing new is bound and every other talk mode is untouched. Idempotent on both
  // ends so a second keydown cannot start a second transcription.
  onHoldStart: () => { if (talkMode() === "hold" && !listeningNow()) toggleListening(); },
  onHoldEnd: () => { if (talkMode() === "hold" && listeningNow()) toggleListening(); },
  run: (id, arg) => runCommand(id, arg, { surface: "launcher" }),
  ask: (text) => commandAction(text, { source: "launcher" }),
  spirit: null, // @ sends through the spirit.go registry row (a plain sentence = a search trip)
  quickMenu,
  // Hold vs tap from the PHYSICAL keys (spirit-probe's resident PowerShell): a hold
  // never shows the launcher or samples the focused app, which is what made every
  // Alt+Space press stutter (owner 2026-11-23). Null-equivalent (probe mute) = old path.
  keyState: () => orbWindow.keyState(),
  // A HOLD is the ONE ring: the fairy flies to the screen centre, the ring opens
  // around it, and it flies back when the key is released (owner 2026-11-23).
  openRing: (opts) => orbWindow.openRing(opts),
  // Alt+Space opens on what the owner is LOOKING AT (launcher-context.cjs), sampled
  // on key-down, before the overlay takes focus.
  hostContext: () => require("./host-context.cjs").sampleHostContext(),
  // Alt+Space on a selection / in a text field leads with the writing actions (assist-window.cjs).
  assist: { capture: () => assistMain().window.launcher.capture(), group: (c, t) => assistMain().window.launcher.group(c, t), choose: (c, k, t) => assistMain().window.launcher.choose(c, k, t) },
  // ...and on the DECISION CARDS. The empty box leads with "Needs you (N)" so the
  // owner can answer without leaving the keyboard (owner, 2026-11-06).
  cards: () => decisionCards.listSnapshot(),
  // ...and while the fairy carries a card (a nudge is up), the empty box leads with
  // "Ask the fairy about: <card>" -- Enter opens the fairy bubble with that card as
  // context (owner, 2026-11-08). No nudge up: the box is exactly as before.
  fairy: () => orbWindow.nudgeCard(),
  askFairy: (id) => orbWindow.chatAboutCard(id),
  // The Aither Browser's verbs (browser-verbs.cjs): `history <words>`, `bookmark <words>`
  // and `tab <words>` list the OWNER's library and tabs -- never an agent's, never InPrivate.
  browser: {
    history: (words, limit) => browserWindow.ownerHistory(words, limit),
    bookmarks: (words, limit) => browserWindow.ownerBookmarks(words, limit),
    tabs: () => browserWindow.ownerTabs(),
  },
  intentBar: () => intentBar(),
});
// `!private` reveal (private-reveal.cjs): Windows Hello / Touch ID first; on a PC with
// neither, a fresh Aitherium sign-in as THIS desk's owner. Created here, once, with
// those deps -- search and the launcher then share the same 5-minute window.
require("./private-reveal.cjs").sharedReveal({
  systemPreferences: require("electron").systemPreferences,
  signIn: ({ prompt }) => require("./desk-oidc.cjs").signInLoopback({
    prompt, openExternal: (url) => require("electron").shell.openExternal(url),
  }),
  expectUser: (() => {
    try { return (require("./desk-session.cjs").readAuthStoreToken() || {}).username || ""; } catch { return ""; }
  })(),
});
// OWNER-CONSENTED, reversible (files-wine.cjs pattern): never enabled here; the
// registry rows call enable({consent:true}) / restore(). `shellMenuOn` is the ONE
// synced bit the tray ctx uses to show exactly one of the two rows.
const shellMenu = require("./shell-menu.cjs").createShellMenu({
  exe: process.execPath,
  appArgs: app.isPackaged ? [] : [app.getAppPath()],
  available: (id) => Boolean(commandRegistry.byId(id)),
});
let shellMenuOn = false;
// The Explorer FILE / FOLDER right-click (assist-files.cjs): the same consent, the same
// reversible HKCU mechanism, its own roots and marker. One tray row turns both on / off.
const sm = require("./shell-menu.cjs");
const fileShellMenu = sm.createShellMenu({
  exe: process.execPath,
  appArgs: app.isPackaged ? [] : [app.getAppPath()],
  roots: sm.FILE_ROOTS,
  entries: sm.FILE_ENTRIES,
  stateFile: path.join(require("node:os").homedir(), ".aither", "desk-shell-menu-files.json"),
  available: (id) => Boolean(commandRegistry.byId(id)),
});
// Aither at the caret (assist-main.cjs): created on first use so a desk that never opens the
// pop-up pays nothing; the Windows caret worker is warmed a few seconds after startup.
let assistMainInstance = null;
function assistMain() {
  if (!assistMainInstance) {
    assistMainInstance = require("./assist-main.cjs").createAssistMain({
      electron: require("electron"),
      userDataDir: app.getPath("userData"),
      gateway: require("./gateway-mcp.cjs"),
      notes: { createNote: (opts) => boardsWindow.createNote(opts) },
    });
  }
  return assistMainInstance;
}
const boardsWindow = require("./boards-window.cjs");
// The registry's `blog` records: gateway blog_* MCP tools via gateway-mcp.cjs.
// Machine paths create DRAFTS; `blog.publish` opens the Veil editor for a human
// (owner ruling 2026-09-19, .claude/rules/blog-voice.md).
const { runBlogCommand } = require("./blog-commands.cjs");
const { readInnerState } = require("./sense-commands.cjs");
// awrise wakes (scheduled jobs) — read and mutated ONLY through the awdk
// harness daemon's /wakes window, so the desk, Discord, AitherDesktop and the
// MCP tool share one reader and one semantics (see wakes-feed.cjs header).
const wakesFeedClient = require("./wakes-feed.cjs");
const {
  createDeskMcpHandler,
  getAnimationEventName,
  ANIMATION_EVENT_NAMES,
} = require("./mcp-server.cjs");
const {
  createFleetWindow,
  ensureFleetIpc,
  setCloseFallback: setFleetCloseFallback,
  setSpaceOpener: setFleetSpaceOpener,
  setUniverseSource: setFleetUniverseSource,
  closeFleetWindow,
  isFleetWindowOpen,
  getControl: getFleetControl,
  fleetSummaryCached,
} = require("./fleet-window.cjs");
// The compact always-on-top inference widget (owner, 2026-09-27): nodes + models
// with live load, acting through the Veil /api/ops/actions door.
const {
  createInferenceOpsWindow,
  setSignInHandler: setInferenceOpsSignInHandler,
} = require("./inference-window.cjs");
// "Set up Aither": first-time machine setup as one window (setup-window.cjs).
// Required lazily in runCommand so a desk without it still boots.
function setupWindow() {
  return require("./setup-window.cjs");
}
// The Disk Explorer (disk index contract, Surfaces lane): the caller's own indexed
// disks through the Veil /api/storage proxy on the signed-in session.
const {
  createDiskExplorerWindow,
  setDiskExplorerSignInHandler,
  getDiskExplorerClient,
} = require("./disk-explorer-window.cjs");
// Darkmatter Link: agents in the owner's games -- supervisor, health, consent.
const {
  createDarkmatterLinkWindow,
  stopDarkmatterSupervisor,
} = require("./darkmatter-link-window.cjs");
// Public URL panel: one local port -> a public awtunnel URL. Owns desk:tunnel-* IPC.
const { createTunnelWindow, registerTunnelIpc } = require("./tunnel-window.cjs");
// The System window (task manager + networking) and its read-only MCP half.
const { createSystemWindow, setSystemHandOff, sharedSystemMonitor } = require("./system-monitor-window.cjs");
// The Aither Browser: a browser window inside the desk an agent drives (MCP
// browser_* tools) while the owner watches and can take over.
const browserWindow = require("./browser-window.cjs");
const { createAvatarDock, DOCKED_CSS } = require("./avatar-dock.cjs");
// ONE companion surface (companion-surface.cjs): every avatar/fairy verb resolves
// through this plan, so the fairy and the body can never both be on screen.
const companionSurface = require("./companion-surface.cjs");
const { createBrowserInOnline } = require("./browser-in-online.cjs");
// The aither:// scheme: every console pane as a page of the Aither Browser (plan
// slices 8+9). Privileged schemes must be registered BEFORE app ready, exactly once.
const browserInternal = require("./browser-internal.cjs");
browserInternal.registerPrivilegedScheme(require("electron").protocol);
const agentsPanel = require("./agents-panel.cjs");
const overlayBrowserHost = require("./overlay-browser-host.cjs");
const browserPolicy = require("./browser-policy.cjs");
// Agents driving an owner-approved Chrome tab, through awconnect (chrome-bridge.cjs).
const chromeBridge = require("./chrome-bridge.cjs").createChromeBridge();
const {
  createCommandWindow,
  ensureCommandIpc,
  setCloseFallback: setCommandCloseFallback,
  closeCommandWindow,
  isCommandWindowOpen,
  getAgent: getCommandAgent,
} = require("./command-window.cjs");
const {
  ensureConsoleIpc,
  showConsole,
  focusPane: focusConsolePane,
  closeConsole,
  setInboxBadge: setConsoleInboxBadge,
  sendToPaneFrames: sendToConsolePaneFrames,
} = require("./console-window.cjs");
// The aither://space/ pane (BeadSpace universe): its IPC and the universe client.
const { ensureSpaceIpc, runStackProfiles, spaceVerbHandler } = require("./space-window.cjs");
const { createSpaceClient, defaultLocalFetcher } = require("./space-client.cjs");
const { badgeBitmap, badgeTooltip, drawBadge } = require("./badge.cjs");
const needsYouLib = require("./needs-you.cjs");
const { voiceTrayItems } = require("./voice-tray-line.cjs");
const awconnectSetup = require("./awconnect-setup.cjs");
const {
  ensureSessionsIpc,
  createSessionsWindow,
  closeSessionsWindow,
  isSessionsWindowOpen,
} = require("./sessions-window.cjs");
// Platform ops (backups) pane: IPC + detached twin, gateway-mcp as its only transport.
const {
  ensureOpsIpc,
  createOpsWindow,
  closeOpsWindow,
  isOpsWindowOpen,
} = require("./ops-window.cjs");
// Cloud LLM spend (owner 2026-10-04): the Spend pane, its detached twin, the IPC the
// Pulse card shares, and the tray's spend line -- all over ONE cached spend client.
const {
  ensureSpendIpc,
  createSpendWindow,
  closeSpendWindow,
  isSpendWindowOpen,
  spendClient,
  setSpendOpener,
} = require("./spend-window.cjs");
const { spendTrayItems } = require("./spend-client.cjs");
// The HOUSE posture (Shop open / After hours / Game on / Dark / On schedule) and the
// on-demand wake groups, owner 2026-10-24: "i should see this everywhere i interact".
const housePosture = require("./house-posture.cjs");
// Plane pages (plan slice 10): Files, Secrets, and one read-only status page per
// platform plane. Each owns its IPC and its detached twin, like ops-window.cjs.
const {
  ensureFilesIpc,
  createFilesWindow,
  closeFilesWindow,
  isFilesWindowOpen,
  setFilesHandOff,
  setFilesLaunchRouted,
} = require("./files-window.cjs");
const {
  ensureSecretsIpc,
  createSecretsWindow,
  closeSecretsWindow,
  isSecretsWindowOpen,
} = require("./secrets-window.cjs");
const {
  ensurePlaneIpc,
  createPlaneWindow,
  closePlaneWindow,
  isPlaneWindowOpen,
} = require("./plane-window.cjs");
// The company room, both halves: the awdk daemon room (local, fleet-independent)
// and the relay channels (#command / #agents) that the poller executes from.
// `steerEvent` is the pure envelope builder for an ADDRESSED steer (U18); the
// "room-steer" deck-action below is the ONLY thing in this file that uses it.
const { RoomPublisher, steerEvent } = require("./room-publisher.cjs");
const { RelayPoller } = require("./relay-poller.cjs");
// U28: main delegates the company room's BUILD to room-stage-host.cjs (U07)
// instead of constructing `new RoomStage(...)` inline -- see startRoomStage()
// below and CAST004 (check_desk_cast_config.py), the static assert that this
// delegation, and the resolver it carries, both stay wired.
const roomStageHost = require("./room-stage-host.cjs");
const vamAvatar = require("./vam-avatar.cjs");
// room-address (U19): "which of these parallel tabs am I talking to?" -- the
// text-address fallback the "room-steer" deck-action uses when the renderer
// hands over free text instead of an already-picked session id.
const { resolveAddress } = require("./room-address.cjs");
const {
  configureHyprlandWindow,
  getHyprlandAvatarClient,
  getHyprlandCursorPos,
  getHyprlandLeftRailRect,
  getHyprlandMonitors,
  getHyprlandWindowPlacement,
  isHyprlandSession,
  logicalMonitorRect,
  moveHyprlandWindow,
  setHyprlandWindowBounds,
} = require("./hyprland-window.cjs");
const { createAudioListener } = require("./audio-listener.cjs");
const { isAllowedRendererNavigation } = require("./navigation-policy.cjs");
const { parseProtocolUrl, voiceState } = require("./protocol-actions.cjs");
const sandboxDetonate = require("./sandbox-detonate.cjs");
const { lendProcessSpawner, startKvLend } = require("./kv-lend-electron.cjs");
const { createDeviceConnect } = require("./device-connect.cjs");
const { createNearbyDevices } = require("./nearby-devices.cjs");
const { createLocalStackWindow } = require("./local-stack-window.cjs");
const { resolveLocalInstallTarget } = require("./local-stack.cjs");
const { resolveSetupTarget } = require("./awnix-provision.cjs");
const { DeskUpdater, installKind, safeReleaseUrl, updateTrayItems } = require("./desk-update.cjs");
// Tenant mode (desk-tenant.cjs): the workspace host this Desk opens, from argv/env/the
// config file, or adopted from the signed-in account (desk-tenant-auto.cjs). Read per
// use (currentTenant()), so a host adopted mid-run reaches the tray and titles too.
const deskTenant = require("./desk-tenant.cjs");
const { PRODUCT_NAME, INTERNAL_APP_NAME, userDataDirFor } = require("./app-identity.cjs");
const deskTenantAuto = require("./desk-tenant-auto.cjs");
/** The running updater (null until the app is ready); its Windows installer runs on quit. */
let deskUpdater = null;
/** Crash/error reports + "Send feedback" to the company app (desk-support.cjs); tenant installs only. */
let deskSupport = null;
let updateNotice = null; // held, or a collected Notification loses its click handler
// Every toast with a click handler goes through this: a bare local click listener is
// garbage-collected and the click is lost (the dead "Phone connected" toast, 2026-11-16).
const toaster = require("./held-toast.cjs").createToaster({
  Notification, log: (line) => console.warn(`[desk] ${line}`),
});
/** Windows logging off / shutting down: a silent install now could be killed mid-way. */
let sessionEnding = false;
app.on("browser-window-created", (_event, win) => {
  win.on("query-session-end", () => { sessionEnding = true; });
  win.on("session-end", () => { sessionEnding = true; });
  // Enforce true background throttling on every hidden/minimized BrowserWindow so
  // off-screen renderers never burn CPU or WebGL frames while running in --background.
  bgHibernation.attachWindowHibernation(win, { allowUnthrottledVisible: false });
  // Global zero-white-box shield: no frameless/transparent overlay window may ever sit on
  // screen as an opaque white Chromium "Aw, Snap!" brick after a renderer crash.
  win.webContents.on("render-process-gone", (_e, details) => {
    if (!bgHibernation.shouldRecoverGoneProcess({ isQuitting, details })) return;
    if (win === avatarWindow) return; // avatarWindow runs its own destroy+recreate recovery
    if (win.isDestroyed()) return;
    let url = "";
    try { url = win.webContents.getURL() || ""; } catch { /* ignore */ }
    const isOverlaySurface = win.isAlwaysOnTop() || url.startsWith("file:");
    if (!isOverlaySurface) return;
    const wasVisible = win.isVisible();
    console.warn(`[desk] overlay render-process-gone (${details.reason}) — hiding to prevent white brick: ${url}`);
    try { win.hide(); } catch { /* ignore */ }
    if (url && (url.startsWith("file:") || url.startsWith("http://127.0.0.1:") || url.startsWith("http://localhost:"))) {
      setTimeout(() => {
        if (win.isDestroyed() || isQuitting) return;
        win.webContents.once("did-finish-load", () => {
          if (!win.isDestroyed() && wasVisible && !isQuitting) {
            setTimeout(() => {
              if (!win.isDestroyed() && !isQuitting) try { win.showInactive(); } catch { /* ignore */ }
            }, 120);
          }
        });
        win.loadURL(url).catch(() => {});
      }, 1200);
    }
  });
});

app.on("child-process-gone", (_event, details) => {
  if (!bgHibernation.shouldRecoverGoneProcess({ isQuitting, details })) return;
  console.warn(`[desk] child-process-gone: type=${details.type} reason=${details.reason} exitCode=${details.exitCode}`);
  if (details.type !== "GPU") return;
  const crashAt = Date.now();
  // Give WebGL 2.5s to auto-restore via webglcontextrestored; if frames stop arriving on a
  // visible avatar window, cleanly destroy & recreate it so no dead/white canvas lingers.
  const t = setTimeout(() => {
    if (isQuitting || !avatarWindow || avatarWindow.isDestroyed()) return;
    const stalled = !renderStats.at || renderStats.at < crashAt;
    if (stalled && (avatarWindow.isVisible() || avatarPendingShow)) {
      recoverAvatarWindow(`gpu-process-gone:${details.reason || "crashed"}`, { showWhenReady: true });
    }
  }, 2500);
  if (typeof t.unref === "function") t.unref();
});

/** One update notice. Windows and Mac: a click is "Restart to update". Mac builds are not
 *  signed by Apple, so the notice says why it asks instead of doing it quietly; a Mac whose
 *  Applications folder this user cannot write is shown the verified download. .deb: a
 *  click opens the release page -- the package manager installs it, not Desk. */
function showUpdateNotice(update) {
  // The tray carries "Restart to update" too: the toast is easy to miss, or denied, on a
  // dock-less Mac Desk, and a click is the only way a Mac update is ever applied.
  if (tray) refreshTrayMenu();
  if (!Notification.isSupported()) return;
  const version = String(update.tag || "").replace(/^(?:awdesk-)?v/, "");
  const notes = {
    restart: {
      title: `${PRODUCT_NAME} ${version} is ready`,
      body: update.kind === "mac"
        ? "Downloaded and checksum-verified. This build isn't signed by Apple, so it can't replace itself in the background -- click to restart into it."
        : "Downloaded and checksum-verified. Click to restart now, or it installs the next time Aither quits.",
      click: () => deskUpdater?.restartNow(),
    },
    reveal: {
      title: `${PRODUCT_NAME} ${version} is downloaded`,
      body: "Checksum-verified, but Aither can't write to its own folder. Click to show the download, then drag Aither into Applications.",
      click: () => shell.showItemInFolder(update.file),
    },
    open: {
      title: `${PRODUCT_NAME} ${version} is available`,
      body: "Installed from a .deb, so the package manager updates it. Click for the download.",
      click: () => void shell.openExternal(safeReleaseUrl(update.page || update.url)),
    },
    // A newer release was seen but the verified download did not finish: say so anyway.
    available: {
      title: `${PRODUCT_NAME} ${version} is available`,
      body: "An update is out. Click to install it (or use \"Update available\" in the tray).",
      click: () => void deskUpdater?.installNow(),
    },
  };
  const note = notes[update.action];
  if (!note) return;
  updateNotice = new Notification({ title: note.title, body: note.body });
  updateNotice.on("click", note.click);
  updateNotice.show();
}
/** Upload notices held until clicked or closed, or a collected one loses its click. */
const uploadNoticesHeld = new Set();
/** Poll the workspace's upload list; silent with no workspace, no session or no route. */
function startUploadNotices() {
  try {
    const { session: electronSession } = require("electron");
    const ses = electronSession.fromPartition(browserWindow.PARTITION);
    require("./upload-notices.cjs").createUploadNotices({
      origin: () => deskTenant.currentTenant()?.origin || "",
      appName: () => deskTenant.currentTenant()?.name || "",
      fetchImpl: (url, init) => ses.fetch(url, { ...init, credentials: "include" }),
      notify: (title, body, onClick) => {
        if (!Notification.isSupported()) return;
        const n = new Notification({ title, body });
        uploadNoticesHeld.add(n);
        const release = () => uploadNoticesHeld.delete(n);
        n.on("click", () => { release(); onClick(); });
        n.on("close", release);
        n.show();
      },
      open: (url) => void browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url }),
      store: require("./upload-notices.cjs").fileStore(path.join(app.getPath("userData"), "upload-notices.json")),
      log: (line) => console.log(`[desk] ${line}`),
    }).start();
  } catch (e) {
    console.warn(`[desk] upload notices unavailable: ${e && e.message}`);
  }
}
const { installLinuxIntegration } = require("./linux-integration.cjs");
const { installMacIntegration } = require("./macos-integration.cjs");
let deviceConnect = null;
let nearbyDevices = null;
let localStack = null;
// "Connect this device" + "Lend memory" (kv-lend-electron.cjs); enroll links that arrive
// before it starts are queued.
let kvLendRuntime = null;
const pendingEnroll = [];
const {
  ROSTER_DIR,
  getRecentCharacters,
  enrollNewestDownloadChecked,
  getActiveCharacter,
  installCharacter: rosterInstallCharacter,
  planSlotInstall,
  queueInstall,
  listCharacters: rosterListCharacters,
  defaultAitherCharacter,
} = require("./character-roster.cjs");
// Kid desk wrappers (kidDeskMode is resolved at the top of this file).
function listCharacters() {
  return kidDesk.gateRoster(kidDeskMode(), rosterListCharacters());
}
function installCharacter(name) {
  return kidDesk.allowCharacterChange(kidDeskMode()) && rosterInstallCharacter(name);
}
const { invalidateGate, isHidden } = require("./content-rating.cjs");
const fs = require("node:fs");
const {
  getAgentAvatar,
  listAgents,
  loadMap: loadAgentAvatars,
  setAgentAvatar,
} = require("./agent-avatars.cjs");
const { exportToAitherShell } = require("./aithershell-export.cjs");
const {
  desktopStatus,
  pushDeskState,
  pushHostAuth,
  pushHostThread,
  setDeskStateProvider,
  setOverlayHost,
  setExtraHosts,
  showDesktopApp,
  showLivingDesktop,
  closeDesktopApp,
  desktopAppUrl,
  isAppOpen,
  toggleLivingDesktop,
  setShell: setDesktopShell,
  setGhostMode,
  setSolidBackground,
  reloadLivingDesktop,
  hideLivingDesktop,
  beginSignIn: beginDesktopSignIn,
  signOut: signOutDesktop,
  accountStatus: desktopAccount,
  onAccountChange: onDesktopAccountChange,
  refreshAccount: refreshDesktopAccount,
  ensureDesktopSession,
  portalLoginUrl,
} = require("./living-desktop-window.cjs");
const { openDetachedAvatar, listDetachedWindows } = require("./detached-avatar-window.cjs");
const {
  ensureStageIpc,
  createStageWindow,
  closeStageWindow,
  isStageWindowOpen,
  withVoiceState,
} = require("./stage-window.cjs");
const {
  createSettingsWindow,
  closeSettingsWindow,
  isSettingsWindowOpen,
} = require("./settings-window.cjs");

// U28 lands LAST and this plan's units build concurrently -- these two are
// still in flight on this box as this unit lands. Guarded (not a top-level
// destructure) so a peer unit's module landing AFTER this file does not
// crash the whole desk at require() time; each is wired below ONLY when
// present, and starts working with no further edit here once its own module
// exists -- electron/*.cjs is read from disk at launch, so a restart is what
// picks it up either way.
let ensureCastIpc = null;
let createCastWindow = null;
let closeCastWindow = null;
let isCastWindowOpen = null;
try {
  // U03: the Cast pane's window/IPC module -- names follow every OTHER
  // *-window.cjs in this file (create<X>Window/close<X>Window/is<X>WindowOpen
  // beside ensure<X>Ipc: stage-window.cjs, command-window.cjs, sessions-
  // window.cjs, fleet-window.cjs all share this shape).
  ({ ensureCastIpc, createCastWindow, closeCastWindow, isCastWindowOpen } = require("./cast-window.cjs"));
} catch (error) {
  console.warn("[desk] cast-window.cjs not present yet (U03) -- Cast pane unavailable:", error?.message || error);
}
let resolveSpeech = null;
let effectiveVoiceFor = (requested, gate, fallback) => (gate && gate.voice) || requested || fallback;
let speechCtxFor = ({ text, slotId, origin, slotAgent }) => ({ origin, slotId, text, agent: slotAgent });
try {
  ({ resolveSpeech, effectiveVoice: effectiveVoiceFor, speechCtx: speechCtxFor } = require("./voice-resolve.cjs")); // U06: the per-origin audibility gate
} catch (error) {
  console.warn("[desk] voice-resolve.cjs not present yet (U06) -- speakAloud is ungated:", error?.message || error);
}
// The safety funnel. Guarded like the gate above: a missing module leaves speech
// UNFILTERED rather than mute, which is the same trade voice-resolve.cjs makes.
let safetyGate = null;
try {
  safetyGate = require("./safety-gate.cjs");
} catch (error) {
  console.warn("[desk] safety-gate.cjs not present -- output is unfiltered:", error?.message || error);
}

/** "Detach to own window" — pull one extra avatar out of the shared canvas into its own
 *  real, separately-draggable/resizable OS window. See detached-avatar-window.cjs. */
/** slotId -> the character a DETACHED window shows, so the audience can close it (review of #122). */
const detachedBodies = new Map();
function detachAvatarToOwnWindow(slotId) {
  const info = avatarSlots.get(slotId);
  if (!info) return false;
  removeAvatarSlot(slotId);
  detachedBodies.set(slotId, info.name);
  openDetachedAvatar(slotId, info.modelUrl, info.agent || info.name, {
    onMergeBack: () => spawnAvatarSlot(nextFreeSlotId(), info.name, info.agent),
  });
  return true;
}

// Measured: 430x680 on a 3840x2112 4K display reads as "trapped in a tiny box" —
// it's genuinely small on a real screen, independent of camera framing. Kept
// the same ~0.63 aspect ratio, just bigger. Still user-resizable (min 320x480).
const WINDOW_WIDTH = 600;
const WINDOW_HEIGHT = 950;

// D-2xxx: `resizable` defaults true, but the window is frameless + transparent
// and the three.js canvas covers the whole surface capturing every pointer
// event for camera controls (see the drag-window IPC below, which exists for
// the identical reason: there is no OS-visible edge left to grab). Native
// edge-resize is therefore unreachable in practice — "resizable: true" was
// true and useless. Fixed the same way window MOVE already is: menu items +
// shortcuts driving setBounds() directly, not relying on an edge nobody can
// click. Size is persisted so it survives a restart instead of resetting to
// the measured default every time.
// The presets themselves live in command-registry.cjs, as commands: the palette
// lists them one per row while the menus nest them, and a second copy of the
// numbers here is how one surface ends up offering a size another does not.
const SIZE_STATE_PATH = () => path.join(app.getPath("userData"), "window-size.json");

function loadSavedSize() {
  try {
    const raw = fs.readFileSync(SIZE_STATE_PATH(), "utf-8");
    const parsed = JSON.parse(raw);
    if (Number.isFinite(parsed?.width) && Number.isFinite(parsed?.height)) {
      return require("./window-size.cjs").effectiveSize(parsed, workAreaForSize());
    }
  } catch {
    /* no saved size yet, or file is corrupt — fall back to the default */
  }
  return require("./window-size.cjs").effectiveSize(null, workAreaForSize());
}

/** The work area the default window size is a share of (a screen the owner is on, else the primary). */
function workAreaForSize() {
  try { return screen.getPrimaryDisplay().workArea; } catch { return null; }
}

function saveSize(width, height) {
  try {
    fs.mkdirSync(path.dirname(SIZE_STATE_PATH()), { recursive: true });
    fs.writeFileSync(SIZE_STATE_PATH(), JSON.stringify({ width, height, chosen: true }), "utf-8");
  } catch {
    /* best-effort — a failed save just means the next launch uses the old size */
  }
}

/** Resize the overlay in place (top-left corner stays put), clamped to the
 *  display's work area so a saved size from a bigger monitor can't put the
 *  window partly off-screen on a smaller one. */
let avatarLiveHyprBounds = null;
let avatarBodyBoxes = [];
let avatarDrawerTransition = false;
let avatarZoomSaveTimer = null;
let linuxInteractiveTimer = null;
let linuxInteractiveLast = null;
let linuxInteractiveBusy = false;
let avatarDragActive = false;

function readAvatarDockObj() {
  try {
    const parsed = JSON.parse(readAvatarDockFile());
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

const AVATAR_DRAWER_SCHEMA = 2;

function isAvatarDrawerDocked() {
  const obj = readAvatarDockObj();
  if (Number(obj.drawerSchema || 0) >= AVATAR_DRAWER_SCHEMA && typeof obj.drawerDocked === "boolean") {
    return obj.drawerDocked;
  }
  // Default (schema 2): Aither starts ONLY attached inside the left-hand side drawer
  // on Linux (and whenever the encasing shell left rail is active), never duplicated
  // as a second floating body on the desktop until the owner explicitly detaches her.
  return process.platform === "linux" || Boolean(encasingShell && typeof encasingShell.isActive === "function" && encasingShell.isActive());
}

function ensureAvatarDrawerDefault() {
  try {
    const obj = readAvatarDockObj();
    if (Number(obj.drawerSchema || 0) >= AVATAR_DRAWER_SCHEMA && typeof obj.drawerDocked === "boolean") return;
    const defaultDocked = process.platform === "linux"
      || Boolean(encasingShell && typeof encasingShell.isActive === "function" && encasingShell.isActive());
    writeAvatarDockText(JSON.stringify({
      ...obj,
      drawerSchema: AVATAR_DRAWER_SCHEMA,
      drawerDocked: defaultDocked,
      updated_at: Date.now() / 1000,
    }));
  } catch { /* best-effort */ }
}

function writeAvatarDrawerState(drawerDocked, extra = {}) {
  const cur = readAvatarDockObj();
  writeAvatarDockText(JSON.stringify({
    ...cur,
    ...extra,
    drawerSchema: AVATAR_DRAWER_SCHEMA,
    drawerDocked: Boolean(drawerDocked),
    updated_at: Date.now() / 1000,
  }));
}

function notifyLinuxLeftRail(cmd = "expand") {
  if (process.platform !== "linux") return;
  try {
    const rtDir = process.env.XDG_RUNTIME_DIR || (typeof process.getuid === "function" ? `/run/user/${process.getuid()}` : "");
    const pidFile = rtDir ? path.join(rtDir, "awnix-shell-left.pid") : "";
    const cmdFile = path.join(require("node:os").homedir(), ".local", "state", "awnix", "left-rail-cmd");
    if (cmd) {
      fs.mkdirSync(path.dirname(cmdFile), { recursive: true });
      fs.writeFileSync(cmdFile, `${String(cmd).trim()}\n`, "utf-8");
    }
    if (pidFile && fs.existsSync(pidFile)) {
      const pid = Number(fs.readFileSync(pidFile, "utf-8").trim());
      if (Number.isInteger(pid) && pid > 1) {
        try { process.kill(pid, "SIGUSR2"); } catch { /* rail may not be running */ }
      }
    }
  } catch { /* best-effort */ }
}

function triggerDisplayFollow() {
  try {
    const s = orbWindow.displayModeState();
    if (s && (s.mode === "both" || s.mode === "swarm")) orbWindow.setDisplayModeState(s);
  } catch { /* orb not up */ }
}

function scheduleDebouncedSaveSize(width, height) {
  if (avatarZoomSaveTimer) clearTimeout(avatarZoomSaveTimer);
  avatarZoomSaveTimer = setTimeout(() => {
    avatarZoomSaveTimer = null;
    saveSize(Math.round(width), Math.round(height));
    triggerDisplayFollow();
  }, 180);
  if (avatarZoomSaveTimer.unref) avatarZoomSaveTimer.unref();
}

function stopLinuxAvatarInteractiveWatcher() {
  if (linuxInteractiveTimer) {
    clearInterval(linuxInteractiveTimer);
    linuxInteractiveTimer = null;
  }
  linuxInteractiveLast = null;
  linuxInteractiveBusy = false;
}

function startLinuxAvatarInteractiveWatcher() {
  if (process.platform !== "linux") return;
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  if (!isHyprlandSession()) {
    // Plain X11 without Hyprland socket: Electron's { forward: true } is unsupported on Linux X11,
    // so keep the avatar interactive rather than permanently deafening clicks/drags/wheel.
    try { avatarWindow.setIgnoreMouseEvents(false); } catch { /* ignore */ }
    return;
  }
  if (linuxInteractiveTimer) return;
  const { isCursorOverAvatarWindow } = require("./window-size.cjs");
  let lastBoundsRefresh = 0;
  linuxInteractiveTimer = setInterval(async () => {
    if (linuxInteractiveBusy) return;
    if (!avatarWindow || avatarWindow.isDestroyed() || !avatarWindow.isVisible() || (avatarDock && avatarDock.isDocked())) {
      return;
    }
    linuxInteractiveBusy = true;
    try {
      if (avatarDragActive || process.env.AITHER_DESK_CLICK_THROUGH === "0" || require("./toolkit.cjs").interactMode()) {
        if (linuxInteractiveLast !== true) {
          linuxInteractiveLast = true;
          avatarInteractiveState = { interactive: true, at: Date.now() };
          avatarWindow.setIgnoreMouseEvents(false);
        }
        return;
      }
      const now = Date.now();
      if (!avatarLiveHyprBounds || now - lastBoundsRefresh > 1200) {
        const live = await getHyprlandAvatarClient(process.pid);
        if (live) avatarLiveHyprBounds = live;
        lastBoundsRefresh = now;
      }
      const cur = await getHyprlandCursorPos();
      if (!cur || !avatarLiveHyprBounds) {
        if (linuxInteractiveLast !== true) {
          linuxInteractiveLast = true;
          avatarWindow.setIgnoreMouseEvents(false);
        }
        return;
      }
      const want = isCursorOverAvatarWindow(cur, avatarLiveHyprBounds, avatarBodyBoxes, { pad: 28 });
      if (want !== linuxInteractiveLast) {
        linuxInteractiveLast = want;
        avatarInteractiveState = { interactive: want, at: Date.now() };
        avatarWindow.setIgnoreMouseEvents(!want);
      }
    } catch { /* keep last state */ } finally {
      linuxInteractiveBusy = false;
    }
  }, 50);
  if (linuxInteractiveTimer.unref) linuxInteractiveTimer.unref();
}

async function resolveHyprWorkArea(pointOrBounds) {
  const monitors = await getHyprlandMonitors();
  if (!monitors.length) return null;
  const rects = monitors.map((m) => ({ raw: m, rect: logicalMonitorRect(m) }));
  let picked = rects[0];
  if (pointOrBounds && Number.isFinite(Number(pointOrBounds.x)) && Number.isFinite(Number(pointOrBounds.y))) {
    const px = Number(pointOrBounds.x) + (Number(pointOrBounds.width) || 0) / 2;
    const py = Number(pointOrBounds.y) + (Number(pointOrBounds.height) || 0) / 2;
    const hit = rects.find(({ rect: r }) => px >= r.x && px <= r.x + r.width && py >= r.y && py <= r.y + r.height);
    if (hit) picked = hit;
  }
  const r = picked.rect;
  return { x: r.workLeft, y: r.workTop, width: r.workWidth, height: r.workHeight };
}

async function applyAvatarZoomLive({ deltaY = 0, pinch = false, factor = null, reset = false } = {}) {
  if (!avatarWindow || avatarWindow.isDestroyed()) return { ok: false, error: "avatar window unavailable" };
  if (avatarDock && avatarDock.isDocked()) return { ok: false, error: "avatar is docked in browser" };
  const { applyAvatarZoom, defaultSize, zoomFactorFromWheel, ZOOM_MIN_W, ZOOM_MIN_H } = require("./window-size.cjs");
  try { avatarWindow.setMinimumSize(ZOOM_MIN_W, ZOOM_MIN_H); } catch { /* ignore */ }

  if (isHyprlandSession()) {
    const live = avatarLiveHyprBounds || (await getHyprlandAvatarClient(process.pid));
    if (!live || !live.address) return { ok: false, error: "hyprland avatar window not found" };
    avatarLiveHyprBounds = live;
    const area = (await resolveHyprWorkArea(live)) || { x: 0, y: 0, width: 1920, height: 1200 };
    let next;
    if (reset) {
      const def = defaultSize(area);
      const cx = live.x + live.width / 2;
      const cy = live.y + live.height / 2;
      next = {
        x: Math.max(area.x, Math.min(area.x + area.width - def.width, Math.round(cx - def.width / 2))),
        y: Math.max(area.y, Math.min(area.y + area.height - def.height, Math.round(cy - def.height / 2))),
        width: def.width,
        height: def.height,
      };
    } else {
      const f = Number.isFinite(Number(factor)) && Number(factor) > 0
        ? Number(factor)
        : zoomFactorFromWheel(deltaY, { pinch: Boolean(pinch) });
      next = applyAvatarZoom(live, f, area);
    }
    avatarLiveHyprBounds = { ...live, ...next };
    hyprlandLastPosition = { x: next.x, y: next.y };
    await setHyprlandWindowBounds(live.address, next.x, next.y, next.width, next.height);
    scheduleDebouncedSaveSize(next.width, next.height);
    return { ok: true, bounds: next };
  }

  const bounds = avatarWindow.getBounds();
  const area = screen.getDisplayMatching(bounds).workArea;
  let next;
  if (reset) {
    const def = defaultSize(area);
    next = applyAvatarZoom(bounds, def.height / Math.max(1, bounds.height), area);
  } else {
    const f = Number.isFinite(Number(factor)) && Number(factor) > 0
      ? Number(factor)
      : zoomFactorFromWheel(deltaY, { pinch: Boolean(pinch) });
    next = applyAvatarZoom(bounds, f, area);
  }
  avatarWindow.setBounds(next, false);
  scheduleDebouncedSaveSize(next.width, next.height);
  return { ok: true, bounds: next };
}

function syncAvatarBoundsFromCompositor(arg) {
  if (!arg || typeof arg !== "object") return { ok: false, error: "missing bounds" };
  const x = Math.round(Number(arg.x));
  const y = Math.round(Number(arg.y));
  const width = Math.round(Number(arg.width));
  const height = Math.round(Number(arg.height));
  if (![x, y, width, height].every(Number.isFinite) || width < 80 || height < 80) {
    return { ok: false, error: "invalid bounds" };
  }
  avatarLiveHyprBounds = {
    ...(avatarLiveHyprBounds || {}),
    x,
    y,
    width,
    height,
  };
  hyprlandLastPosition = { x, y };
  saveSize(width, height);
  triggerDisplayFollow();
  return { ok: true, bounds: { x, y, width, height } };
}

async function attachAvatarToDrawer() {
  const curMode = displaySettingsNow().mode;
  const preDrawerMode = curMode && curMode !== "fairy" ? curMode : (readAvatarDockObj().preDrawerMode || "avatar");
  if (isHyprlandSession()) {
    const live = await getHyprlandAvatarClient(process.pid);
    if (live) {
      avatarLiveHyprBounds = live;
      hyprlandLastPosition = { x: live.x, y: live.y };
    }
  }
  writeAvatarDrawerState(true, { preDrawerMode });
  avatarDrawerTransition = true;
  try {
    stopLinuxAvatarInteractiveWatcher();
    if (avatarWindow && !avatarWindow.isDestroyed()) {
      try { avatarWindow.webContents.send("desk:event", { type: "drawer-drop-hint", active: false }); } catch { /* ignore */ }
      if (avatarWindow.isVisible()) avatarWindow.hide();
    }
    try { getSwarmHost().showSwarm(false); } catch { /* optional */ }
    try {
      if (typeof orbWindow.hideAllForDrawer === "function") orbWindow.hideAllForDrawer();
      else orbWindow.standDownForAvatar();
    } catch { /* optional */ }
    notifyLinuxLeftRail("expand");
  } finally {
    avatarDrawerTransition = false;
  }
  if (tray) refreshTrayMenu();
  pushDeskState();
  return { ok: true, drawerDocked: true };
}

async function detachAvatarFromDrawer(arg = null) {
  const savedDock = readAvatarDockObj();
  const restoreMode = savedDock.preDrawerMode && savedDock.preDrawerMode !== "fairy"
    ? savedDock.preDrawerMode
    : (displaySettingsNow().mode === "fairy" ? "avatar" : displaySettingsNow().mode);
  writeAvatarDrawerState(false);
  setAvatarHiddenByOwner(false);

  const dropX = arg && Number.isFinite(Number(arg.x)) ? Math.round(Number(arg.x)) : null;
  const dropY = arg && Number.isFinite(Number(arg.y)) ? Math.round(Number(arg.y)) : null;
  const savedSz = avatarLiveHyprBounds
    ? { width: avatarLiveHyprBounds.width, height: avatarLiveHyprBounds.height }
    : loadSavedSize();

  if (dropX != null && dropY != null) {
    if (isHyprlandSession()) {
      const area = (await resolveHyprWorkArea({ x: dropX, y: dropY })) || { x: 0, y: 0, width: 1920, height: 1200 };
      const rail = await getHyprlandLeftRailRect();
      const minX = rail && rail.expanded ? Math.max(area.x, rail.x + rail.width + 16) : area.x + 12;
      const nx = Math.max(minX, Math.min(area.x + area.width - savedSz.width, Math.round(dropX - savedSz.width / 2)));
      const ny = Math.max(area.y, Math.min(area.y + area.height - savedSz.height, Math.round(dropY - savedSz.height / 2)));
      hyprlandLastPosition = { x: nx, y: ny };
    } else if (avatarWindow && !avatarWindow.isDestroyed()) {
      const b = avatarWindow.getBounds();
      const area = screen.getDisplayNearestPoint({ x: dropX, y: dropY }).workArea;
      const nx = Math.max(area.x, Math.min(area.x + area.width - b.width, Math.round(dropX - b.width / 2)));
      const ny = Math.max(area.y, Math.min(area.y + area.height - b.height, Math.round(dropY - b.height / 2)));
      avatarWindow.setBounds({ x: nx, y: ny, width: b.width, height: b.height }, false);
    }
  }

  if (restoreMode === "both" || restoreMode === "swarm") {
    try { orbWindow.returnFromAvatar(); } catch { /* optional */ }
    await applyDisplayMode(restoreMode);
  } else {
    showBodyDirect();
    if (tray) refreshTrayMenu();
    pushDeskState();
  }
  if (isHyprlandSession()) {
    setTimeout(async () => {
      const live = await getHyprlandAvatarClient(process.pid);
      if (live && live.address) {
        const area = (await resolveHyprWorkArea(hyprlandLastPosition || live)) || { x: 0, y: 32, width: 1920, height: 1112 };
        const w = Math.max(160, savedSz.width || live.width);
        const h = Math.max(240, savedSz.height || live.height);
        const tx = hyprlandLastPosition
          ? hyprlandLastPosition.x
          : Math.max(area.x, area.x + area.width - w - 24);
        const ty = hyprlandLastPosition
          ? hyprlandLastPosition.y
          : Math.max(area.y, area.y + area.height - h - 24);
        hyprlandLastPosition = { x: tx, y: ty };
        await setHyprlandWindowBounds(live.address, tx, ty, w, h);
        avatarLiveHyprBounds = { ...live, x: tx, y: ty, width: w, height: h };
        startLinuxAvatarInteractiveWatcher();
        triggerDisplayFollow();
      }
    }, 180).unref?.();
  }
  return { ok: true, drawerDocked: false, position: hyprlandLastPosition };
}

async function toggleAvatarDrawer(arg = null) {
  return isAvatarDrawerDocked() ? detachAvatarFromDrawer(arg) : attachAvatarToDrawer();
}

function setWindowSize(width, height) {
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  // Docked, the browser rail owns the avatar's bounds (avatar-dock.cjs).
  if (avatarDock && avatarDock.isDocked()) return;
  const { ZOOM_MIN_W, ZOOM_MIN_H } = require("./window-size.cjs");
  const bounds = avatarWindow.getBounds();
  const area = screen.getDisplayMatching(bounds).workAreaSize;
  const w = Math.max(ZOOM_MIN_W, Math.min(Math.round(width), area.width));
  const h = Math.max(ZOOM_MIN_H, Math.min(Math.round(height), area.height));
  try { avatarWindow.setMinimumSize(ZOOM_MIN_W, ZOOM_MIN_H); } catch { /* ignore */ }
  if (isHyprlandSession() && avatarLiveHyprBounds && avatarLiveHyprBounds.address) {
    avatarLiveHyprBounds = { ...avatarLiveHyprBounds, width: w, height: h };
    void setHyprlandWindowBounds(avatarLiveHyprBounds.address, avatarLiveHyprBounds.x, avatarLiveHyprBounds.y, w, h);
  } else {
    avatarWindow.setBounds({ x: bounds.x, y: bounds.y, width: w, height: h });
  }
  saveSize(w, h);
}

function growWindow(factor = 1.15) {
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  const { width, height } = avatarWindow.getBounds();
  setWindowSize(width * factor, height * factor);
}

function shrinkWindow(factor = 1.15) {
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  const { width, height } = avatarWindow.getBounds();
  setWindowSize(width / factor, height / factor);
}

const startInBackground = process.argv.includes("--background");

// First run with --tenant-host=<host> (the setup door's shortcut): keep it, so autostart
// and a plain shortcut open the same workspace. Never overwrites an existing config.
{
  const tenantArg = deskTenant.currentResolution().argHost;
  if (tenantArg) {
    try { deskTenant.persistFirstRunHost(tenantArg); } catch (err) { console.warn(`[desk] tenant host not saved: ${err && err.code ? err.code : err}`); }
  }
}

/** The Online tab's session (browserWindow.onlineToken) -> the account's workspace host. */
async function adoptWorkspaceFromOnline() {
  if (process.env.LIVING_DESKTOP_URL) return null;
  try {
    const result = await deskTenantAuto.adoptFromToken(await browserWindow.onlineToken());
    // Who signed in decides whether the owner's "Open a workspace…" row shows.
    if (tray) refreshTrayMenu();
    return result;
  } catch {
    return null;
  }
}

// ── The platform owner opens a customer workspace (desk-tenant-auto.cjs) ──────────
// Identity decides who may (every call re-asks /auth/me for `platform`); this is only
// the plumbing: the session's bearer in, a native picker out.
async function ownerBearer() {
  try {
    const online = await browserWindow.onlineToken();
    if (online) return online;
  } catch { /* fall back to auth.json */ }
  try {
    const stored = require("./desk-session.cjs").readAuthStoreToken();
    return (stored && stored.token) || "";
  } catch {
    return "";
  }
}
async function openOwnerWorkspace(tenantId) {
  const result = await deskTenantAuto.openOwnerWorkspace(await ownerBearer(), tenantId);
  if (!result.opened) console.warn(`[desk] workspace not opened: ${result.refused || result.reason}`);
  return result;
}
function backToAitherium() {
  return deskTenantAuto.backToApex();
}
/** "Open a workspace…": list what Identity lets the owner open, pop the picker. */
async function pickOwnerWorkspace() {
  const listing = await deskTenantAuto.listOwnerWorkspaces(await ownerBearer());
  const template = deskTenantAuto.ownerWorkspaceMenu(listing, deskTenant.currentTenant(), {
    open: (id) => void openOwnerWorkspace(id),
    back: () => backToAitherium(),
  });
  Menu.buildFromTemplate(template).popup();
  return { ok: listing.ok !== false, count: (listing.workspaces || []).length, error: listing.refused || listing.error };
}
/** `workspace.switch [word]`: the same switch by name (palette, awsh /desk, an agent).
 *  Resolves { ok, line, ... } where `line` says where the Desk is AFTER the action. */
async function switchWorkspaceCommand(arg, surface) {
  const result = await deskTenantAuto.switchWorkspace(await ownerBearer(), arg);
  // A click with no word gets the picker; another program gets the list in the answer.
  if (result.pick && surface !== "bridge") void pickOwnerWorkspace();
  console.log(`[desk] workspace.switch ${arg || "(status)"}: ${result.ok ? result.line : result.error}`);
  return result;
}
/** "Open the Desk panel at startup" — the owner's quick path into the panel, and a
 *  deterministic way to verify the deck live (restart with this flag, screenshot). */
const deckIsRequested = process.argv.includes("--open-deck");
const consoleIsRequested = process.argv.includes("--console");
/** "Boot the real window, prove the renderer loads, exit" — the Release workflow
 *  runs this against the INSTALLED app on every platform (job: package, step:
 *  "Smoke test the installed app"), so a package that cannot start fails the
 *  release, not the user's first launch. */
// Never in kid mode: --smoke skips the single-instance lock, so it would be a second desk.
const smokeIsRequested = process.argv.includes("--smoke") && !kidDeskMode().enabled;
// Restart = relaunch with --relaunched, which waits for the old process's lock (relaunch-lock.cjs).
const { RELAUNCH_FLAG, singleInstanceLock } = require("./relaunch-lock.cjs");
const protocolScheme = "desk";
const debugEnabled = process.env.DESK_DEBUG === "1";

let avatarWindow = null;
/** True only after avatarWindow's current renderer has finished loading cleanly (blocks showing an unpainted/crashed white HWND). */
let avatarRendererReady = false;
/** True when a caller asked to show avatarWindow while its renderer was loading or recovering. */
let avatarPendingShow = false;
let avatarPendingFocus = false;
/** True while recoverAvatarWindow is tearing down a crashed BrowserWindow (so hide doesn't collapse displayMode). */
let avatarRecovering = false;
/** Module-level crash history so destroy+recreate recovery still rate-limits crash loops cleanly. */
let avatarCrashTimes = [];
let avatarRecoverTimer = null;
let avatarLastBounds = null;
/** avatar-dock.cjs: the avatar docked in the browser rail (created once main is wired). */
let avatarDock = null;
let deckWindow = null;
let chatWindow = null;
let bridge = null;
let isQuitting = false;
let latestEvent = null;
let latestListenerStatus = null;
// Last `adk awconnect status` (awconnect-setup.cjs); null until the first probe.
let latestAwconnectStatus = null;
// Last cloud_spend answer (spend-client.cjs) for the tray line; null until the first read.
let latestSpend = null;
// Last house posture + wake groups read (house-posture.cjs); null until the first read.
let latestHouse = null;
let _houseClient = null;
let latestVoiceState = null;
let audioListener = null;
let tray = null;
// Decision-card plane (see decision-cards.cjs): the open queue drives the tray
// label/tooltip and the deck badge. Native notifications were REMOVED
// 2026-08-31 (owner decision) — the tray badge, deck and Discord fanout carry
// the push; DTOAST001 gates the notify.py twins against Windows toasts.
let openDecisions = [];
// True while the avatar-library seed runs (avatar-seed-runner.cjs, its own utility
// process). The memory guard must not read that pass's deliberate I/O as a leak.
let avatarSeedActive = false;
// The asks only the owner can unblock (credential / blocked / blocking), in rank
// order, snoozed ones removed -- the tray's row 0, the red key, the chip and the
// voice lead (needs-you.cjs). Recomputed with every watcher change.
let needsYou = [];
let needsYouChip = null; // needs-you.cjs createChip(), made on first use
// NOW mode (ADHD gap 3): while the Inbox shows one card at a time, the needs-you
// chip, the tray balloon and the auto-raise stay down. The renderer re-arms it on
// every card and it lapses on its own, so a crashed Inbox cannot leave it set.
let nowModeUntil = 0;
const NOW_MODE_TTL_MS = 30 * 60 * 1000;
function nowModeActive() { return Date.now() < nowModeUntil; }
let needsYouSpokenAt = 0;
let relayFeed = [];
let relayFeedTimer = null;
// The awrise wake snapshot the deck renders. `source` is "none" until the first
// poll answers, then "daemon" or "stale" — the panel says which, because a
// cached list presented as live is the failure this feed exists to prevent.
let wakesFeed = wakesFeedClient.emptyFeed({ source: "none" });
let wakesWatchStop = null;
// Names with a mutation in flight, so a double-click cannot fire a wake twice
// before the daemon's own 409 answers.
const wakesPending = new Set();
// The local room (awdk daemon :8362, works with the fleet down) and the relay
// poller that turns messages typed anywhere in the relay into work orders.
let roomFeed = [];
let roomFeedTimer = null;
let roomPublisher = null;
/** cast.json <-> the owner's other machines (settings-sync.cjs). Null until
 *  app.whenReady; OFF unless cast.json's own `sync` section turns it on. */
let settingsSync = null;
let relayPoller = null;
let decisionWatchStop = null;
// The liveness heartbeat's stop handle (decision-cards.cjs startHeartbeat).
let deskHeartbeatStop = null;
let hyprlandConfigured = false;
let hyprlandConfiguring = false;
let hyprlandConfigurationTimer = null;
let hyprlandLastPosition = null;
let rendererLoadHookAttached = false;
let mcpAnimationRequestId = 0;
const pendingRendererEvents = new Map();
const avatarSlots = new Map(); // Map<slotId, { name, modelUrl }> — tracks spawned slots (not slot 0)

// The INTERNAL name, not the product name (app-identity.cjs): it is the userData dir and
// the Linux WM_CLASS. Customers see PRODUCT_NAME ("Aither"); the dir stays %APPDATA%\Desk
// so an upgrade keeps tenant config, sessions and settings. Pinned explicitly too, so a
// future setName() cannot silently move every customer onto an empty profile.
app.setName(INTERNAL_APP_NAME);
// An explicit --user-data-dir (a support probe, an isolated measurement of a customer
// build) keeps its own profile and single-instance lock instead of being folded onto
// the real one -- where its second-instance event used to reach the user's running Desk.
// Never in kid mode: the child's Desk always uses the one profile.
if (kidDeskMode().enabled || !app.commandLine.hasSwitch("user-data-dir")) {
  app.setPath("userData", userDataDirFor(app.getPath("appData")));
}

// ── awdesk rename: migrate the legacy userData dir once ──────────────────────
// app.setName() decides the userData path, so renaming Persona -> Desk points
// Electron at %APPDATA%\Desk. The old %APPDATA%\Persona holds the character
// roster, ratings, settings and decision state. On first launch under the new
// name, copy it across; the legacy dir is LEFT IN PLACE so a rollback to the
// previous build keeps its data. Copy rather than move: userData can be large
// (VRM models), and a half-failed move orphans state under BOTH names.
try {
  const legacyDir = path.join(app.getPath("appData"), "Persona");
  const newDir = app.getPath("userData");
  if (fs.existsSync(legacyDir) && !fs.existsSync(newDir)) {
    fs.cpSync(legacyDir, newDir, { recursive: true });
    console.error("[desk] migrated userData Persona -> Desk");
  }
} catch (err) {
  // A failed migration must never block launch: start clean, and the legacy
  // dir is still there for the next attempt.
  console.error("[desk] userData migration failed (starting clean):", err?.message || err);
}

function debugLog(...values) {
  if (debugEnabled) console.error("[desk]", ...values);
}

function positionWindow(window) {
  const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  const bounds = window.getBounds();
  const margin = 24;
  window.setPosition(
    Math.round(display.workArea.x + display.workArea.width - bounds.width - margin),
    Math.round(display.workArea.y + display.workArea.height - bounds.height - margin),
    false,
  );
}

function scheduleHyprlandWindowConfiguration({
  attempt = 0,
  force = false,
  position = null,
  reposition = !hyprlandConfigured,
} = {}) {
  if (
    (avatarDock && avatarDock.isDocked()) ||
    (hyprlandConfigured && !force) ||
    hyprlandConfiguring ||
    !avatarWindow ||
    avatarWindow.isDestroyed()
  ) {
    return;
  }
  clearTimeout(hyprlandConfigurationTimer);
  const delays = [0, 80, 200, 500, 1000];
  hyprlandConfigurationTimer = setTimeout(async () => {
    hyprlandConfigurationTimer = null;
    if (!avatarWindow || avatarWindow.isDestroyed()) return;
    hyprlandConfiguring = true;
    const savedHyprSize = avatarLiveHyprBounds
      ? { width: avatarLiveHyprBounds.width, height: avatarLiveHyprBounds.height }
      : loadSavedSize();
    hyprlandConfigured = await configureHyprlandWindow({
      pid: process.pid,
      width: savedHyprSize.width || WINDOW_WIDTH,
      height: savedHyprSize.height || WINDOW_HEIGHT,
      onDebug: debugLog,
      position,
      reposition,
    });
    hyprlandConfiguring = false;
    if (hyprlandConfigured) {
      const live = await getHyprlandAvatarClient(process.pid);
      if (live) avatarLiveHyprBounds = live;
      startLinuxAvatarInteractiveWatcher();
    }
    if (!hyprlandConfigured && attempt + 1 < delays.length) {
      scheduleHyprlandWindowConfiguration({
        attempt: attempt + 1,
        force: true,
        position,
        reposition,
      });
    }
  }, delays[attempt] ?? delays.at(-1));
  hyprlandConfigurationTimer.unref?.();
}

/** Ensure a floating avatar window is actually visible on a real monitor at full opacity
 *  (never stranded off-screen, 0x0, or opacity=0 after a drag/grow/dock race). */
function ensureAvatarOnScreen(win) {
  if (!win || win.isDestroyed()) return;
  try { win.setOpacity(1); } catch { /* older electron */ }
  if (avatarDock && avatarDock.isDocked()) {
    avatarDock.sync();
    return;
  }
  try {
    const b = win.getBounds();
    const minVisible = 80;
    const displays = screen.getAllDisplays();
    const onAny = displays.some((d) => {
      const w = d.workArea;
      const ox = Math.min(b.x + b.width, w.x + w.width) - Math.max(b.x, w.x);
      const oy = Math.min(b.y + b.height, w.y + w.height) - Math.max(b.y, w.y);
      return ox >= minVisible && oy >= minVisible;
    });
    const { ZOOM_MIN_W, ZOOM_MIN_H } = require("./window-size.cjs");
    if (!onAny || b.width < ZOOM_MIN_W || b.height < ZOOM_MIN_H) {
      const saved = loadSavedSize();
      win.setMinimumSize(ZOOM_MIN_W, ZOOM_MIN_H);
      win.setSize(Math.max(ZOOM_MIN_W, saved.width), Math.max(ZOOM_MIN_H, saved.height), false);
      positionWindow(win);
    }
  } catch { /* screen unavailable in tests */ }
}

function isAvatarDisabledByEnv(env = process.env) {
  const disableOrb = ["1", "true", "yes", "on"].includes(String((env && env.AWDESK_DISABLE_ORB) || "").trim().toLowerCase());
  const disableAvatar = ["1", "true", "yes", "on"].includes(String((env && env.AWDESK_DISABLE_AVATAR) || "").trim().toLowerCase());
  return disableOrb || disableAvatar;
}

function showOverlay({ focus = false } = {}) {
  // Excised for customer tenant installs (awnix parity, 2026-12-03): the legacy
  // floating avatar menu window must never open or come back on customer desks.
  if (deskPostureState.customer || process.argv.includes("--tenant-shell")) return;
  // Unconditional headless bridge mode on native awnix Linux (Screenshot #7):
  // even explicit focus:true calls must never create/show the X11 Desk avatar window.
  if (isAvatarDisabledByEnv()) return;
  const window = createWindow();
  // Fairy mode (owner 2026-11-06: "awdesk keeps spawning these avatars when I am
  // intending to switch to FAIRIES"). ~20 AUTOMATIC callers -- the room stage, the
  // voice session, open mic, a slot spawn, a reload -- each called showOverlay(),
  // so the full bodies came back whenever an agent spoke. In fairy mode an
  // automatic call still CREATES the window (mic capture and the room stage live
  // in it) but never SHOWS it; only an explicit owner action (focus:true) does.
  if (!focus && companionMode() === "fairy") return;
  // [stays-hidden 2026-11-18] The owner hid the avatar: it stays hidden across a crash and
  // a restart (owner: "make sure they don't pop back up when the application crashes and
  // starts back up"). The hide is saved to desk-companion.json; only an explicit owner
  // action (focus:true) shows it again, and that clears the saved hide.
  if (!focus && avatarHiddenByOwner()) return;
  // Attached in the left-hand side drawer: stay tucked there until detached or explicitly focused.
  if (!focus && typeof isAvatarDrawerDocked === "function" && isAvatarDrawerDocked()) return;
  // Never flash-open an avatar window that refreshTrayMenu() -> enforceActiveCharacterRating()
  // will immediately hide 25 lines later (prevents a 6x/s openwindow/closewindow storm on Wayland).
  if (!focus && typeof getActiveCharacter === "function" && typeof isHidden === "function") {
    const activeChar = getActiveCharacter();
    if (activeChar && isHidden(activeChar)) return;
  }
  if (focus) {
    setAvatarHiddenByOwner(false);
    if (typeof isAvatarDrawerDocked === "function" && isAvatarDrawerDocked() && typeof writeAvatarDrawerState === "function") {
      writeAvatarDrawerState(false);
    }
  }
  if (!avatarRendererReady) {
    avatarPendingShow = true;
    if (focus) avatarPendingFocus = true;
    return;
  }
  if (window.isMinimized()) window.restore();
  ensureAvatarOnScreen(window);
  if (focus) {
    if (!window.isVisible()) window.show();
    window.focus();
  } else if (!window.isVisible()) {
    window.showInactive();
  }
  scheduleHyprlandWindowConfiguration();
  // The tray's "Hide avatar / Show avatar" line reads the window state when the
  // menu is BUILT, so a toggle left it saying the wrong thing until something
  // else rebuilt the menu (owner, 2026-09-18: "the hide avatar button doesn't
  // change to unhide"). Rebuild on every show/hide.
  // ONE companion surface (owner 2026-11-20: "WHY DOES CLICKING DESKTOP TRAY OPEN A
  // SEPARATE AVATAR WHEN THE FAIRY IS SUPPOSED TO TURN INTO THAT AVATAR"). The body
  // is up now, so the fairy stands down -- never both, whatever raised the body (a
  // voice session, a room stage, the tray's old Show avatar path). A grow
  // (expandToAvatar) already does this itself. Docking is NOT an exception: it is
  // where the body lives, and a docked desk that kept the fairy floating beside the
  // rail was the same bug wearing a different hat (owner's avatar-dock.json is
  // `docked:true`). The ONLY two-surface modes are the owner's `both`/`swarm`, and
  // those never come through here (showBodyDirect).
  if (!avatarGrowing) {
    try { orbWindow.standDownForAvatar(); } catch { /* the fairy is not up */ }
  }
  if (tray) refreshTrayMenu();
}

/** Raise the body as its own surface WITHOUT the one-surface stand-down. The display
 *  modes `both`/`swarm` (owner 2026-11-20) are the declared exception: the body and
 *  the ONE fairy cluster stand together, so showOverlay's stand-down must not run. */
function showBodyDirect() {
  if (deskPostureState.customer || process.argv.includes("--tenant-shell")) return;
  if (isAvatarDisabledByEnv()) return;
  const win = createWindow();
  if (!avatarRendererReady) {
    avatarPendingShow = true;
    return;
  }
  if (win.isMinimized()) win.restore();
  ensureAvatarOnScreen(win);
  if (!win.isVisible()) win.showInactive();
  scheduleHyprlandWindowConfiguration();
}

/** Destroy a crashed/wedged transparent avatarWindow immediately (obliterating any opaque white
 *  Chromium "Aw, Snap!" HWND so no showOverlay/showBodyDirect caller can ever re-show it),
 *  then recreate a fresh BrowserWindow after bounded backoff and show only once loaded. */
function recoverAvatarWindow(reason, { showWhenReady } = {}) {
  const existing = avatarWindow;
  const wasVisible = showWhenReady !== undefined
    ? Boolean(showWhenReady)
    : Boolean(existing && !existing.isDestroyed() && existing.isVisible());
  if (existing && !existing.isDestroyed()) {
    try { avatarLastBounds = existing.getBounds(); } catch { /* ignore */ }
  }
  avatarRendererReady = false;
  if (wasVisible) avatarPendingShow = true;
  if (existing && !existing.isDestroyed()) {
    avatarRecovering = true;
    try { existing.hide(); } catch { /* ignore */ }
    try { existing.destroy(); } catch { /* ignore */ }
    avatarRecovering = false;
  }
  avatarWindow = null;
  if (isQuitting) return;
  const now = Date.now();
  avatarCrashTimes = avatarCrashTimes.filter((t) => now - t < 120_000);
  avatarCrashTimes.push(now);
  const count = avatarCrashTimes.length;
  const delayMs = count <= 4 ? 1200 * count : 20_000;
  console.warn(`[desk] avatar recovery scheduled (${reason}, attempt ${count} in 120s, delay ${delayMs}ms, wasVisible=${wasVisible})`);
  if (avatarRecoverTimer) clearTimeout(avatarRecoverTimer);
  avatarRecoverTimer = setTimeout(() => {
    avatarRecoverTimer = null;
    if (isQuitting) return;
    debugLog("AVATAR RECREATE AFTER CRASH", reason, count);
    createWindow();
  }, delayMs);
  if (typeof avatarRecoverTimer.unref === "function") avatarRecoverTimer.unref();
}

async function hideOverlay({ byOwner = true } = {}) {
  debugLog("hide overlay");
  if (byOwner) setAvatarHiddenByOwner(true);
  const placement = await getHyprlandWindowPlacement(process.pid);
  if (placement) {
    hyprlandLastPosition = { x: placement.x, y: placement.y };
  }
  avatarWindow?.hide();
  // ONE surface: the body left, so the fairy comes back where she rests -- docked or
  // not (she stood down for a docked body exactly like a floating one).
  try { orbWindow.returnFromAvatar(); } catch { /* the fairy is not up */ }
  if (tray) refreshTrayMenu();
}

/** The facts the one-surface plan reads, from the ONE owner of each (no guessing). */
function companionSurfaceFacts() {
  let fairyVisible = false;
  let fairyWanted = false;
  let expanded = false;
  try { fairyVisible = orbWindow.orbVisible(); } catch { /* not started */ }
  try { fairyWanted = orbWindow.fairyWanted(); } catch { /* not started */ }
  try { expanded = orbWindow.expanded(); } catch { /* not started */ }
  return {
    fairyVisible,
    fairyWanted,
    expanded,
    avatarVisible: Boolean(avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()),
  };
}

/** A toggle/mode switch during the ~200 ms grow/shrink must not race it into zero
 *  surfaces: the body is already visible while `expanded` is still false, so a second
 *  toggle would "hide" it while the grow then hides the fairy (nothing on screen).
 *  Wait for the animation to settle, then plan against the real state. */
async function waitForAvatarGrow() {
  for (let i = 0; i < 160 && avatarGrowing; i += 1) await waitMs(25); // <= 4 s
}

/** The tray's Show avatar / Hide avatar line. Same decision as every other verb:
 *  the fairy GROWS into the body in place; hiding her body brings her back. */
async function toggleOverlay() {
  await waitForAvatarGrow();
  const facts = companionSurfaceFacts();
  // `both`/`swarm` are the owner's declared two-surface modes (2026-11-20): the
  // toggle is then the BODY's own show/hide and the fairy cluster keeps its place.
  // showOverlay would run the one-surface stand-down, so the body is raised directly.
  const dmode = displaySettingsNow().mode;
  if (dmode === "both" || dmode === "swarm") {
    if (facts.avatarVisible) {
      await hideOverlay({ byOwner: false });
      try { orbWindow.setDisplayModeState(orbWindow.displayModeState()); } catch { /* not started */ }
      return { ok: true, visible: false };
    }
    setAvatarHiddenByOwner(false);
    showBodyDirect();
    return { ok: true, visible: true };
  }
  const plan = companionSurface.plan({ want: "toggle", ...facts });
  if (plan.avatar === "hide") {
    if (plan.collapse) {
      try { await orbWindow.collapseToFairy(); return { ok: true, visible: false }; } catch { /* fall through */ }
    }
    await hideOverlay();
    return { ok: true, visible: false };
  }
  if (plan.avatar === "grow") {
    try {
      const grown = await orbWindow.expandToAvatar();
      if (grown && grown.ok) return { ok: true, visible: true, grown: true };
    } catch { /* the body can still stand alone below */ }
  }
  if (plan.avatar === "keep") {
    if (tray) refreshTrayMenu();
    return { ok: true, visible: true };
  }
  await showOverlay({ focus: true });
  return { ok: true, visible: true };
}

/** One bundle, three modes: the default avatar scene, `?solo=<model>` detached windows,
 *  and `?deck=1` the Desk panel (see createDeckWindow). */
function rendererUrl() {
  return (
    process.env.VITE_DEV_SERVER_URL ||
    pathToFileURL(path.join(__dirname, "..", "dist", "index.html")).href
  );
}

/** Resolve the resident VRM character's file:// URL directly from ROSTER_DIR so
 *  packaged read-only app.asar builds (which ship zero bundled VRM assets) render
 *  the active character cleanly instead of 404ing on ./assets/model.vrm. */
function residentAvatarModelUrl() {
  const active = getActiveCharacter();
  const candidates = [
    active,
    defaultAitherCharacter(),
    ...(listCharacters() || []),
  ].filter(Boolean);
  for (const name of candidates) {
    if (typeof isHidden === "function" && isHidden(name)) continue;
    const url = characterModelUrl(name);
    if (url) return url;
  }
  return null;
}

function avatarRendererUrl() {
  const base = rendererUrl();
  const modelUrl = residentAvatarModelUrl();
  if (!modelUrl) return base;
  try {
    const parsed = new URL(base);
    parsed.searchParams.set("model", modelUrl);
    return parsed.href;
  } catch {
    return base;
  }
}

function createWindow() {
  if (avatarWindow && !avatarWindow.isDestroyed()) return avatarWindow;

  const savedSize = loadSavedSize();
  const { ZOOM_MIN_W, ZOOM_MIN_H } = require("./window-size.cjs");
  avatarWindow = new BrowserWindow({
    width: savedSize.width,
    height: savedSize.height,
    minWidth: ZOOM_MIN_W,
    minHeight: ZOOM_MIN_H,
    show: false,
    frame: false,
    transparent: true,
    backgroundColor: "#00000000",
    hasShadow: false,
    roundedCorners: false,
    autoHideMenuBar: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    title: PRODUCT_NAME,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      // Start throttled while hidden (`show: false`); attachWindowHibernation lifts
      // throttling when visible if posture allows, and re-enables it immediately on hide.
      backgroundThrottling: true,
    },
  });

  bgHibernation.attachWindowHibernation(avatarWindow, {
    allowUnthrottledVisible: !deskPostureState.throttle,
  });

  avatarWindow.setAlwaysOnTop(true, "floating");
  avatarWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  avatarWindow.setOpacity(1);
  avatarWindow.once("ready-to-show", () => {
    positionWindow(avatarWindow);
    scheduleHyprlandWindowConfiguration();
  });
  avatarWindow.on("show", () => {
    // Docked in the browser it is an owned window: never always-on-top, never moved.
    if (avatarDock && avatarDock.isDocked()) return void avatarDock.sync();
    avatarWindow.setAlwaysOnTop(true, "floating");
    avatarWindow.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
    avatarWindow.setOpacity(1);
    scheduleHyprlandWindowConfiguration({
      force: true,
      position: hyprlandLastPosition,
      reposition: !hyprlandConfigured || hyprlandLastPosition != null,
    });
  });
  // both/swarm (owner 2026-11-20): the one cluster is parked BESIDE the avatar, so a
  // dragged or docked body must re-place it. Debounced: "move" fires per pixel.
  let displayFollowTimer = null;
  const followDisplayMode = () => {
    if (displayFollowTimer) clearTimeout(displayFollowTimer);
    displayFollowTimer = setTimeout(() => {
      displayFollowTimer = null;
      try {
        const s = orbWindow.displayModeState();
        if (s && (s.mode === "both" || s.mode === "swarm")) orbWindow.setDisplayModeState(s);
      } catch { /* the orb is not up yet */ }
    }, 60);
    if (displayFollowTimer.unref) displayFollowTimer.unref();
  };
  avatarWindow.on("move", followDisplayMode);
  avatarWindow.on("resize", followDisplayMode);
  avatarWindow.on("close", (event) => {
    if (isQuitting) return;
    event.preventDefault();
    void hideOverlay();
  });
  // Grown from the fairy and then hidden some other way (tray, close, hotkey): the
  // fairy comes back, so the desk is never left with neither.
  avatarWindow.on("hide", () => {
    stopLinuxAvatarInteractiveWatcher();
    if (avatarGrowing || avatarRecovering || avatarDrawerTransition || isAvatarDrawerDocked()) return;
    try {
      if (orbWindow.expanded()) {
        void orbWindow.collapseToFairy({ fromAvatar: true });
        startRoomStage();
      }
    } catch { /* cosmetic */ }
  });
  avatarWindow.on("closed", () => {
    stopLinuxAvatarInteractiveWatcher();
    clearTimeout(hyprlandConfigurationTimer);
    hyprlandConfigurationTimer = null;
    hyprlandConfigured = false;
    hyprlandConfiguring = false;
    rendererLoadHookAttached = false;
    avatarRendererReady = false;
    avatarWindow = null;
  });

  const homeUrl = rendererUrl();
  avatarWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  avatarWindow.webContents.on("will-navigate", (event, targetUrl) => {
    if (!isAllowedRendererNavigation(targetUrl, homeUrl)) event.preventDefault();
  });
  // Nothing previously listened for either of these. A renderer crash left the window
  // showing whatever was on screen at the moment it died (often just black/blank) with
  // `windowVisible: true` still reported correctly by get_status (that flag reflects the
  // WINDOW, not the page inside it) and no signal anywhere that anything had gone wrong.
  // A JS exception in React reads identically from every existing check: healthy process,
  // healthy MCP server, "visible" window, nothing on screen.
  // A reload drops inserted CSS: put the docked look back, mark renderer ready, and
  // flush any show that waited while a fresh/recovered window was loading.
  avatarRendererReady = false;
  avatarWindow.webContents.on("did-finish-load", () => {
    const win = avatarWindow;
    if (!win || win.isDestroyed()) return;
    avatarRendererReady = true;
    const liveModelUrl = residentAvatarModelUrl();
    if (liveModelUrl) {
      try { win.webContents.send("desk:event", { type: "resident-model", modelUrl: liveModelUrl }); } catch { /* ignore */ }
    }
    dockedCssKey = null;
    if (avatarDock) void applyDockedCss();
    if (avatarLastBounds) {
      try { win.setBounds(avatarLastBounds, false); } catch { /* ignore */ }
    }
    if (avatarPendingShow && !isQuitting && !avatarHiddenByOwner()) {
      const wantFocus = avatarPendingFocus;
      avatarPendingShow = false;
      avatarPendingFocus = false;
      setTimeout(() => {
        if (!avatarWindow || avatarWindow !== win || win.isDestroyed() || !avatarRendererReady || isQuitting) return;
        const dmode = displaySettingsNow().mode;
        if (!wantFocus && dmode === "fairy") return;
        if (win.isMinimized()) win.restore();
        ensureAvatarOnScreen(win);
        if (wantFocus) {
          if (!win.isVisible()) win.show();
          win.focus();
        } else if (!win.isVisible()) {
          win.showInactive();
        }
        scheduleHyprlandWindowConfiguration();
      }, 140);
    }
  });
  avatarWindow.webContents.on("did-fail-load", (_event, errorCode, errorDescription) => {
    debugLog("AVATAR DID-FAIL-LOAD", errorCode, errorDescription);
    avatarRendererReady = false;
    if (avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()) {
      try { avatarWindow.hide(); } catch { /* ignore */ }
    }
  });
  avatarWindow.webContents.on("render-process-gone", (_event, details) => {
    debugLog("RENDERER PROCESS GONE", details.reason, details.exitCode);
    if (!avatarWindow || avatarWindow.isDestroyed()) return;
    if (!bgHibernation.shouldRecoverGoneProcess({ isQuitting, details })) {
      avatarRendererReady = false;
      try { avatarWindow.hide(); } catch { /* ignore */ }
      return;
    }
    // Destroy the dead HWND immediately (never leave an opaque white Chromium "Aw, Snap!"
    // brick on screen or allow showOverlay/showBodyDirect to re-show it) and recreate cleanly.
    recoverAvatarWindow(`render-process-gone:${details.reason || "crashed"}:${details.exitCode ?? ""}`);
  });
  // Electron 39's console-message event passes ONE object, not five positional args —
  // the five-arg form still fires (nothing breaks) but logs a deprecation warning on
  // every single message, which would have buried the real signal this listener exists
  // to surface under noise about itself.
  avatarWindow.webContents.on("console-message", (event) => {
    // level 2 = error, 3 = warning in Electron's ConsoleMessageLevel; only surface those,
    // not every console.log — this is a crash/error signal, not a firehose.
    if (event.level >= 2) {
      debugLog(`[renderer console] ${event.sourceId}:${event.lineNumber} — ${event.message}`);
    }
  });
  // Right-click the avatar opens the unified Alt+Space radial (quick-menu.cjs via
  // orbWindow.openRing) on the Fairy/Avatar page — NEVER the retired overlapping
  // orb-radial-menu.cjs pill wheel (owner 2026-12-29).
  const openAvatarRing = () => {
    try {
      const at = screen.getCursorScreenPoint();
      void orbWindow.openRing({ at, hold: false, fly: false, page: 1 });
    } catch {
      try { quickMenu.openRadial({ at: screen.getCursorScreenPoint(), page: 1 }); } catch { createDeckWindow(); }
    }
  };
  avatarWindow.webContents.on("context-menu", openAvatarRing);
  ipcMain.removeAllListeners("desk:context-menu");
  ipcMain.on("desk:context-menu", openAvatarRing);
  ipcMain.removeAllListeners("desk:avatar-radial-menu");
  ipcMain.on("desk:avatar-radial-menu", openAvatarRing);

  // Measured: middle-mouse-drag moves the window, Shift+middle-drag resizes it
  // (preload.cjs sends these). Both start and move sample Electron's own DIP
  // cursor (`screen.getCursorScreenPoint()`) and apply full `setBounds(next, false)`
  // from the frozen start bounds rather than calling `setPosition()` — on
  // Windows fractional DPI (150%/160% on a 4K panel), `setPosition()` grows a
  // frameless resizable BrowserWindow on every mousemove, blowing the avatar up.
  let dragOrigin = null;
  let hyprDragTimer = null;
  let hyprDragBusy = false;
  let hyprDragState = null;
  const clearHyprDrag = () => {
    if (hyprDragTimer) {
      clearInterval(hyprDragTimer);
      hyprDragTimer = null;
    }
    hyprDragBusy = false;
    hyprDragState = null;
    avatarDragActive = false;
  };
  ipcMain.removeAllListeners("desk:drag-start");
  ipcMain.removeAllListeners("desk:drag-move");
  ipcMain.removeAllListeners("desk:drag-end");
  ipcMain.on("desk:drag-start", (event, payload) => {
    // The window that SENT the drag — the preload runs in the avatar,
    // deck AND chat windows, and moving the avatar from the chat window
    // was the measured "you can't even move it" bug (2026-08-25).
    const win = BrowserWindow.fromWebContents(event.sender);
    if (!win || win.isDestroyed()) return;
    if (win === avatarWindow && avatarDock && avatarDock.isDocked()) return;
    clearHyprDrag();
    const bounds = win.getBounds();
    const cursor = screen.getCursorScreenPoint();
    const mode = payload && payload.mode === "resize" ? "resize" : "move";
    dragOrigin = { cursor, bounds, mode, win, lastBounds: bounds, drawerDropActive: false };

    if (win === avatarWindow && isHyprlandSession()) {
      avatarDragActive = true;
      try { win.setIgnoreMouseEvents(false); } catch { /* ignore */ }
      void (async () => {
        const [live, hCursor, railRect, monitors] = await Promise.all([
          getHyprlandAvatarClient(process.pid),
          getHyprlandCursorPos(),
          getHyprlandLeftRailRect(),
          getHyprlandMonitors(),
        ]);
        if (!dragOrigin || dragOrigin.win !== win || !live || !hCursor) return;
        const monAreas = (monitors || []).map((m) => {
          const r = logicalMonitorRect(m);
          return { x: r.workLeft, y: r.workTop, width: r.workWidth, height: r.workHeight };
        });
        hyprDragState = {
          address: live.address,
          origin: {
            cursor: hCursor,
            bounds: { x: live.x, y: live.y, width: live.width, height: live.height },
            mode,
          },
          areas: monAreas.length ? monAreas : [{ x: 0, y: 0, width: 1920, height: 1200 }],
          railRect,
          lastBounds: { x: live.x, y: live.y, width: live.width, height: live.height },
          lastCursor: hCursor,
          drawerDropActive: false,
          nudgedRail: false,
        };
        const { applyWindowDrag, isInLeftDrawerDropZone, ZOOM_MIN_W, ZOOM_MIN_H } = require("./window-size.cjs");
        hyprDragTimer = setInterval(async () => {
          if (!hyprDragState || hyprDragBusy || !dragOrigin || dragOrigin.win !== win || win.isDestroyed()) return;
          hyprDragBusy = true;
          try {
            const cur = await getHyprlandCursorPos();
            if (!cur || !hyprDragState) return;
            hyprDragState.lastCursor = cur;
            const next = applyWindowDrag(hyprDragState.origin, cur, hyprDragState.areas, { minW: ZOOM_MIN_W, minH: ZOOM_MIN_H });
            const prev = hyprDragState.lastBounds;
            if (!prev || next.x !== prev.x || next.y !== prev.y || next.width !== prev.width || next.height !== prev.height) {
              hyprDragState.lastBounds = next;
              avatarLiveHyprBounds = { address: hyprDragState.address, ...next };
              hyprlandLastPosition = { x: next.x, y: next.y };
              if (mode === "resize") {
                await setHyprlandWindowBounds(hyprDragState.address, next.x, next.y, next.width, next.height);
              } else {
                await moveHyprlandWindow(hyprDragState.address, next.x, next.y);
              }
            }
            if (mode === "move") {
              const inZone = isInLeftDrawerDropZone(cur, hyprDragState.railRect, hyprDragState.areas[0]);
              if (inZone !== hyprDragState.drawerDropActive) {
                hyprDragState.drawerDropActive = inZone;
                try { win.webContents.send("desk:event", { type: "drawer-drop-hint", active: inZone }); } catch { /* ignore */ }
                if (inZone && !hyprDragState.nudgedRail) {
                  hyprDragState.nudgedRail = true;
                  notifyLinuxLeftRail("expand");
                  const refreshedRail = await getHyprlandLeftRailRect();
                  if (refreshedRail && hyprDragState) hyprDragState.railRect = refreshedRail;
                }
              }
            }
          } finally {
            hyprDragBusy = false;
          }
        }, 16);
        if (hyprDragTimer.unref) hyprDragTimer.unref();
      })();
    }
  });
  ipcMain.on("desk:drag-move", () => {
    if (!dragOrigin || dragOrigin.win.isDestroyed()) return;
    if (dragOrigin.win === avatarWindow && isHyprlandSession()) return;
    const { applyWindowDrag, isInLeftDrawerDropZone } = require("./window-size.cjs");
    const cursor = screen.getCursorScreenPoint();
    const areas = dragOrigin.mode === "resize"
      ? [screen.getDisplayMatching(dragOrigin.bounds).workArea]
      : screen.getAllDisplays().map((d) => d.workArea);
    const next = applyWindowDrag(dragOrigin, cursor, areas);
    dragOrigin.lastBounds = next;
    dragOrigin.win.setBounds(next, false);
    if (dragOrigin.win === avatarWindow && dragOrigin.mode === "move") {
      const inZone = isInLeftDrawerDropZone(cursor, null, areas[0]);
      if (inZone !== dragOrigin.drawerDropActive) {
        dragOrigin.drawerDropActive = inZone;
        try { dragOrigin.win.webContents.send("desk:event", { type: "drawer-drop-hint", active: inZone }); } catch { /* ignore */ }
      }
    }
  });
  ipcMain.on("desk:drag-end", () => {
    const endedDrag = dragOrigin;
    const endedHypr = hyprDragState;
    clearHyprDrag();
    dragOrigin = null;
    if (endedDrag && endedDrag.win === avatarWindow && !endedDrag.win.isDestroyed()) {
      try { endedDrag.win.webContents.send("desk:event", { type: "drawer-drop-hint", active: false }); } catch { /* ignore */ }
    }
    const finalBounds = (endedHypr && endedHypr.lastBounds) || (endedDrag && endedDrag.lastBounds);
    if (endedDrag && endedDrag.win === avatarWindow && !endedDrag.win.isDestroyed() && finalBounds) {
      if (endedDrag.mode === "resize") {
        saveSize(finalBounds.width, finalBounds.height);
      }
      if (endedHypr) {
        hyprlandLastPosition = { x: finalBounds.x, y: finalBounds.y };
        avatarLiveHyprBounds = { address: endedHypr.address, ...finalBounds };
      }
      const shouldAttach = Boolean(
        endedDrag.mode === "move" && ((endedHypr && endedHypr.drawerDropActive) || endedDrag.drawerDropActive),
      );
      if (shouldAttach) {
        void attachAvatarToDrawer();
      } else {
        triggerDisplayFollow();
      }
    }
  });

  ipcMain.removeAllListeners("desk:avatar-zoom");
  ipcMain.on("desk:avatar-zoom", (event, payload) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    if (!win || win !== avatarWindow || win.isDestroyed()) return;
    void applyAvatarZoomLive(payload && typeof payload === "object" ? payload : {});
  });
  ipcMain.removeAllListeners("desk:avatar-boxes");
  ipcMain.on("desk:avatar-boxes", (event, boxes) => {
    if (!avatarWindow || avatarWindow.isDestroyed() || event.sender !== avatarWindow.webContents) return;
    if (Array.isArray(boxes)) avatarBodyBoxes = boxes;
  });

  // Click-through (src/hooks/clickThrough.ts, customer report 2026-10-20): the transparent avatar
  // window caught every click in its 600x950 rect, painted or not. The renderer says
  // whether something is drawn under the cursor; forward:true keeps mouse moves flowing
  // while ignored so it can say "interactive" again. Sender-scoped like the drag above.
  // NOTE (Linux X11): Electron ignores { forward: true } on Linux X11, so calling
  // setIgnoreMouseEvents(true) permanently deafens the avatar window. On Linux the
  // Hyprland cursorpos watcher above owns avatarWindow click-through instead.
  ipcMain.removeAllListeners("desk:avatar-pick");
  ipcMain.on("desk:avatar-pick", (_event, pick) => {
    avatarPickState = { hover: (pick && pick.hover) || null, selected: (pick && pick.selected) || null, at: Date.now() };
  });
  ipcMain.removeAllListeners("desk:set-interactive");
  ipcMain.on("desk:set-interactive", (event, interactive) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    if (!win || win.isDestroyed()) return;
    if (process.platform === "linux" && win === avatarWindow) {
      startLinuxAvatarInteractiveWatcher();
      return;
    }
    if (process.env.AITHER_DESK_CLICK_THROUGH === "0") return win.setIgnoreMouseEvents(false);
    // Interact mode (toolkit.cjs): the desk holds the mouse until Esc / Ctrl+Alt+Y.
    if (require("./toolkit.cjs").interactMode()) return win.setIgnoreMouseEvents(false);
    avatarInteractiveState = { interactive: interactive === true, at: Date.now() };
    win.setIgnoreMouseEvents(interactive !== true, { forward: true });
  });
  // The renderer's own frame rate (S1, 2026-11-18). Sender-scoped like the two above: the
  // avatar window is the only one that renders the stage. Published on GET /health as
  // `stage.render {fps, p95GapMs}` — the acceptance number the desk never had.
  ipcMain.removeAllListeners("desk:frame-stats");
  ipcMain.on("desk:frame-stats", (event, stats) => {
    if (!avatarWindow || avatarWindow.isDestroyed() || event.sender !== avatarWindow.webContents) return;
    const fps = Math.max(0, Number(stats && stats.fps) || 0);
    const p95GapMs = Math.max(0, Number(stats && stats.p95GapMs) || 0);
    renderStats = { fps, p95GapMs, at: Date.now() };
  });
  ipcMain.removeAllListeners("desk:webgl-context-lost");
  ipcMain.on("desk:webgl-context-lost", (event) => {
    if (!avatarWindow || avatarWindow.isDestroyed() || event.sender !== avatarWindow.webContents) return;
    recoverAvatarWindow("webgl-context-lost", { showWhenReady: avatarWindow.isVisible() || avatarPendingShow });
  });

  // Sender-scoped window controls: any window (deck, chat) can minimize or
  // close ITSELF — the chat window shipped frameless with no way out,
  // which read as half-done (2026-08-25).
  ipcMain.on("desk:window-minimize", (event) => {
    const win = BrowserWindow.fromWebContents(event.sender);
    if (!win) return;
    const { minimizeHyprlandWindow } = require("./hyprland-minimize.cjs");
    const title = typeof win.getTitle === "function" ? String(win.getTitle() || "") : "";
    if (minimizeHyprlandWindow({ matchTitle: title, matchClass: "Desk" })) return;
    win.minimize();
  });
  ipcMain.on("desk:window-close", (event) => {
    // The Inbox/Chat page in an aither:// tab closes ITS TAB, never the whole browser.
    if (browserWindow.closeInternalTabOf(event.sender)) return;
    const win = BrowserWindow.fromWebContents(event.sender);
    if (win) win.close();
  });
  // NOTE: rendererUrl is a FUNCTION — call it. Passing the function itself to
  // loadURL throws "Error processing argument at index 0, conversion failure"
  // (a rename collision, caught 2026-08-25), which aborts the whenReady chain:
  // blank avatar, never shown, deck never created.
  void avatarWindow.loadURL(avatarRendererUrl());
  return avatarWindow;
}

function flushPendingRendererEvents() {
  rendererLoadHookAttached = false;
  if (!avatarWindow || avatarWindow.isDestroyed() || avatarWindow.webContents.isLoading()) return;
  for (const event of pendingRendererEvents.values()) {
    avatarWindow.webContents.send("desk:event", event);
  }
  pendingRendererEvents.clear();
}

function ensureRendererLoadHook() {
  if (
    rendererLoadHookAttached ||
    !avatarWindow ||
    avatarWindow.isDestroyed() ||
    !avatarWindow.webContents.isLoading()
  ) {
    return;
  }
  rendererLoadHookAttached = true;
  avatarWindow.webContents.once("did-finish-load", () => {
    flushPendingRendererEvents();
    // Re-apply the toggleable window boundary if it was left on (the overlay
    // div dies with every page load; the flag in localStorage survives it).
    void avatarWindow.webContents.executeJavaScript(
      "(() => {"
      + "if (localStorage.getItem('desk.window-outline') === '1'"
      + " && !document.getElementById('desk-window-outline')) {"
      + "const d = document.createElement('div');"
      + "d.id = 'desk-window-outline';"
      + "d.style.cssText = 'position:fixed;inset:0;border:2px dashed"
      + " rgba(120,160,255,.5);pointer-events:none;z-index:9999;"
      + "background:rgba(120,160,255,.06);box-sizing:border-box;"
      + "border-radius:10px;';"
      + "document.body.appendChild(d);"
      + "}"
      + "true;"
      + "})();").catch(() => {});
  });
}

function emitToRenderer(event) {
  forwardToVam(event);
  latestEvent = event;
  pendingRendererEvents.set(event.type, event);
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  if (avatarWindow.webContents.isLoading()) {
    ensureRendererLoadHook();
    return;
  }
  avatarWindow.webContents.send("desk:event", event);
  pendingRendererEvents.delete(event.type);
}

// ─── the `vam` avatar source (vam-avatar.cjs) ────────────────────────────────
// The resident's cast.json `avatar` picks its body: "vrm" (the model) or "vam"
// (a live picture of Virt-A-Mate from 127.0.0.1:9341, its face moved through
// 127.0.0.1:9342). When VaM is wanted but /health fails the renderer keeps the
// VRM and shows the reason; the probe repeats so VaM starting or closing flips
// the body without a reload.
let vamSource = vamAvatar.resolveSource("vrm", null);
let vamForwarder = null;
let vamProbeTimer = null;
let vamProbing = null;

function vamForwarderOrNull() {
  if (vamSource.requested !== "vam") return null;
  if (!vamForwarder) vamForwarder = vamAvatar.createVamForwarder({ log: (...a) => debugLog(...a) });
  return vamForwarder;
}

/** Every desk event the avatar window gets is ALSO offered to VaM while the
 *  persona wants it (speaking edges, Aeon's mood, react emotions). */
function forwardToVam(event) {
  const fwd = vamForwarderOrNull();
  if (!fwd) return;
  try {
    void fwd.fromDeskEvent(event);
  } catch (error) {
    debugLog("vam forward threw", error?.message || error);
  }
}

/** Re-resolve the persona's avatar source and, for vam, probe the frame
 *  server. Sends `avatar-source` to the renderer when the verdict changed
 *  (or always, with `force`, for a fresh renderer). Never throws. */
function refreshAvatarSource({ force = false } = {}) {
  if (vamProbing) return vamProbing;
  vamProbing = (async () => {
    const wanted = roomStageHost.residentAvatar(roomStageDeps());
    const probe = wanted.avatar === "vam" ? await vamAvatar.probeFrames() : null;
    const next = vamAvatar.resolveSource(wanted.avatar, probe, wanted.from);
    const changed = JSON.stringify(next) !== JSON.stringify(vamSource);
    vamSource = next;
    if (next.requested !== "vam" && vamForwarder) {
      void vamForwarder.speakingStop();
      vamForwarder.close();
      vamForwarder = null;
    }
    if (changed) debugLog("avatar source", next.source, next.reason || "", `(${next.from})`);
    if (changed || force) sendToAvatar("avatar-source", next);
    return next;
  })()
    .catch((error) => {
      debugLog("avatar source refresh failed", error?.message || error);
      return vamSource;
    })
    .finally(() => {
      vamProbing = null;
    });
  return vamProbing;
}

function startAvatarSourceWatch() {
  if (vamProbeTimer) return;
  void refreshAvatarSource({ force: true });
  vamProbeTimer = setInterval(() => void refreshAvatarSource(), vamAvatar.PROBE_INTERVAL_MS);
  if (typeof vamProbeTimer.unref === "function") vamProbeTimer.unref();
}

/** Fire-and-forget event at the avatar window (menus, stage arrangements).
 *  Module level, because a stage command can come from the tray or the palette
 *  as well as from a body's own menu -- as a local it was a ReferenceError the
 *  moment the arrangement was picked anywhere but the menu (caught by eslint,
 *  no-undef, before it ever ran). */
/** One body's injuries -> the avatar window (electron/injuries.cjs decides the viewer's tier from
 *  the adult-content mirror; the renderer only ever clamps lower). Sent on a change, or forced for
 *  a fresh body/renderer. Never throws. */
function sendInjuries(slotId, name, { force = false } = {}) {
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  try {
    const injuries = require("./injuries.cjs");
    const event = injuries.injuriesEvent(slotId, name || "");
    const fresh = injuries.changed(event);
    if (force || fresh) avatarWindow.webContents.send("desk:event", event);
  } catch (error) {
    debugLog("injuries failed", slotId, error?.message || error);
  }
}
/** The resident + every spawned slot (a renderer mount, or the gate moved). */
function replayInjuries({ force = false } = {}) {
  sendInjuries("slot0", getActiveCharacter() || "", { force });
  for (const [slotId, info] of avatarSlots) sendInjuries(slotId, info.name, { force });
}

function sendToAvatar(type, payload = {}) {
  if (avatarWindow && !avatarWindow.isDestroyed()) {
    avatarWindow.webContents.send("desk:event", { type, ...payload });
  }
}

function handleBridgeEvent(event) {
  if (event.type !== "audio-level" || event.level > 0.025) debugLog("event", event);
  if (event.type === "state") {
    latestVoiceState = event.state;
    if (event.state.phase === "starting" || event.state.phase === "active") {
      showOverlay();
    }
  } else if (event.type === "audio-level" && event.level > 0.025) {
    showOverlay();
  } else if (event.type === "animation") {
    showOverlay();
  } else if (event.type === "awconnect.page") {
    // "Send page to desk": the command agent gets it as context (page-context.cjs),
    // mirror to the unified :8362/context/browser bus so awsh/terminal agents see it too,
    // and the avatar says in a bubble what it now has.
    require("./page-context.cjs").setPage(event);
    try {
      void require("./browser-context-push.cjs").postHarnessContext({
        url: event.url,
        title: event.title || "",
        selection: event.selection || "",
        source: "awconnect.page",
      }).catch(() => {});
    } catch { /* non-fatal */ }
    showOverlay();
    sendBubble("slot0", `Got the page: ${event.title || event.url}`, { muted: true, durationMs: 4000 });
    return;
  }
  emitToRenderer(event);
}

/** The avatar says `text` through AitherVoice, lip-synced by the renderer.
 *  ONE path for every caller -- the drop lane, POST /speak, the MCP `speak`
 *  tool -- so the orchestrator, a routine, awvoice and a Claude Code session
 *  all sound the same. Owner, 2026-09-18: "we have AitherVoice + awvoice +
 *  aither-orchestrator -- integrate this." Fail-soft: {ok:false, reason}.
 *
 *  `origin` (U28) is the STAMPED caller identity -- "bridge:/speak",
 *  "mcp:speak", "desk:drop", or a room-stage row's own origin key -- never a
 *  value taken from a request body (see cast-config.cjs's ORIGIN KEY GRAMMAR:
 *  a payload-supplied origin/actor field is a grant list, not caller
 *  authorization). It is the ONE refusal funnel U06's voice-resolve.cjs
 *  consults: three speech doors exist (this function, POST /speak, the MCP
 *  `speak` tool) and a room-only gate would leave two of them open. Fails
 *  open (today's ungated behaviour) when voice-resolve.cjs has not landed
 *  yet on this box -- see the guarded require above. */
/** The words, over the speaker's head. Sent on EVERY outcome of speakAloud that
 *  the cast allows a caption for -- spoken, muted, or a voice service that is
 *  down -- because the case the owner asked for is exactly the one where there
 *  is no audio: "if I have them muted I can see it, read it". `muted` tells the
 *  renderer there is no audio to time against, so it paces by reading speed.
 *  Returns how many windows got it; never throws (a caption must not be able to
 *  fail a speak). */
/**
 * Match a spoken line from `/speak`, `mcp:speak`, or decision announcements against
 * currently open Decision Cards and pop Aither's fairy + interactive Decision Card
 * so the owner never gets a straight voice message with nothing to click or answer.
 */
function findMatchingOpenDecisionForSpeech(text) {
  const clean = String(text || "").trim();
  if (!clean || !Array.isArray(openDecisions) || !openDecisions.length) return null;
  const idMatch = clean.match(/\bd-[a-z0-9]{3,12}\b/i);
  if (idMatch) {
    const byId = openDecisions.find((c) => c && String(c.id || "").toLowerCase() === idMatch[0].toLowerCase());
    if (byId) return byId;
  }
  const lower = clean.toLowerCase();
  let best = null;
  let bestScore = 0;
  for (const card of openDecisions) {
    if (!card || !card.id) continue;
    const title = String(card.title || "").trim().toLowerCase();
    const summary = String(card.summary || "").trim().toLowerCase();
    const subject = String(card.subject || "").trim().toLowerCase();
    if (title.length >= 12 && lower.includes(title.slice(0, 48))) return card;
    if (subject.length >= 4 && lower.includes(subject)) return card;
    const hay = `${title} ${summary} ${String(card.detail || "").toLowerCase()}`;
    const tokens = lower.split(/[^a-z0-9_-]+/).filter((w) => w.length >= 4 && !["decision", "waiting", "needs", "still", "this", "that", "with", "from", "session", "command", "approve"].includes(w));
    let score = 0;
    for (const tok of new Set(tokens)) {
      if (hay.includes(tok)) score += 1;
    }
    if (score > bestScore) { bestScore = score; best = card; }
  }
  if (best && bestScore >= 2) return best;
  if (/\b(a decision (is waiting|needs you)|decisions? (are )?waiting|approve this|needs your (approval|input|decision))\b/i.test(clean)) {
    const actionable = openDecisions.filter((c) => c && c.id && String(c.kind || "").toLowerCase() !== "report");
    const pool = actionable.length ? actionable : openDecisions;
    return [...pool].sort((a, b) => (Number(b.createdAt) || 0) - (Number(a.createdAt) || 0))[0] || null;
  }
  return null;
}

function surfaceDecisionCardForSpeech(text, origin) {
  const src = String(origin || "");
  if (src !== "bridge:/speak" && src !== "service:awdesk-decisions" && src !== "mcp:speak") return false;
  try {
    if (orbWindow.nudgeCard && orbWindow.nudgeCard()) return false;
    const match = findMatchingOpenDecisionForSpeech(text);
    if (!match || !match.id) return false;
    orbWindow.peekCard(match.id, { explicit: true });
    return true;
  } catch {
    return false;
  }
}

function buildSpeechBubbleMeta(body, agent, muted, card) {
  const linkedCard = (card && card.id) ? card : findMatchingOpenDecisionForSpeech(body);
  const meta = {
    agent,
    source: muted ? "voice-muted" : "voice",
    category: "speech",
    persistent: Boolean(linkedCard && linkedCard.id),
    autoSpeak: false,
    sounds: false,
  };
  if (linkedCard && linkedCard.id) {
    meta.cardId = String(linkedCard.id);
    if (linkedCard.title) meta.title = String(linkedCard.title);
    if (linkedCard.summary) meta.summary = String(linkedCard.summary);
    if (Array.isArray(linkedCard.facts) && linkedCard.facts.length) meta.facts = linkedCard.facts;
    if (Array.isArray(linkedCard.options) && linkedCard.options.length) meta.options = linkedCard.options;
    meta.priority = String(linkedCard.urgency || "high").toLowerCase();
  }
  return meta;
}

function sendBubble(slotId, text, { muted = false, durationMs = 0, card = null } = {}) {
  const body = String(text == null ? "" : text).trim();
  if (!body) return 0;
  const targetSlot = slotId || "slot0";
  const agent = agentForSlot(targetSlot) || "aither";
  const ttl = Number.isFinite(durationMs) && durationMs > 0
    ? durationMs
    : Math.max(5000, Math.min(18000, Math.round(body.length * 65 + 2800)));

  // Route spoken lines through the unified Aither Fairy Card (encasing-shell-bubble.html,
  // 1:1 parity with awnix) instead of a disembodied SpeechBubbleView box floating in mid-air.
  if (encasingShell && typeof encasingShell.showBubble === "function") {
    try {
      encasingShell.showBubble(body, ttl, buildSpeechBubbleMeta(body, agent, muted, card));
      if (targetSlot === "slot0" && orbWindow.orbVisible && orbWindow.orbVisible()) {
        try { orbWindow.setSpeaker(agent, body); } catch { /* cosmetic */ }
      }
      return 1;
    } catch (error) {
      debugLog("fairy card bubble failed", error?.message || error);
    }
  }
  return 0;
}

/** The agent a body speaks for: the resident body is Aither, a spawned body
 *  carries the agent it was spawned for (else its character name). */
function agentForSlot(slotId) {
  if (!slotId || slotId === "slot0" || slotId === "default") return "aither";
  const info = avatarSlots.get(slotId);
  return info ? info.agent || info.name || null : null;
}

/**
 * `speaker` is IN-PROCESS only: room-stage-host hands the {author, agent, seat}
 * a stage row was resolved with, so the gate below resolves the same tiers
 * (authors.<x>, roster.<agent>) and does not swap the agent's voice for a
 * file-wide default. No HTTP/MCP door passes it -- a request body never names
 * its own author.
 */
/**
 * THE FRONT DOOR of every spoken line (owner, 2026-11-16: "they all talked over each other").
 * Two things happen here before anything is synthesized (speech-arbiter.cjs):
 *   1. a coding / terminal SESSION actor is silent unless the owner opted that session into voice
 *      from its menu: its words show as a (muted) bubble and nothing is said aloud;
 *   2. every other line takes its turn in ONE global lane by priority (the owner's own
 *      conversation > decision cards > Aither > the rest); a line that waits past ~20 s is dropped
 *      but still captioned. Nothing overlaps.
 */
let speechArbiterInstance = null;
let sessionVoicesInstance = null;
const sessionSlotKeys = new Map(); // slotId -> the opt-in key its session speaks under
function sessionVoices() {
  if (!sessionVoicesInstance) {
    sessionVoicesInstance = require("./speech-arbiter.cjs").createSessionVoices({
      file: path.join(app.getPath("userData"), "session-voices.json"),
    });
  }
  return sessionVoicesInstance;
}
function speechArbiter() {
  if (!speechArbiterInstance) {
    speechArbiterInstance = require("./speech-arbiter.cjs").createSpeechArbiter({
      // `job.cut` is set by the arbiter when a P0 preempts this line, so a clip still
      // being synthesized never reaches the speaker after the alarm started.
      run: (job) => speakAloudNow(job.text, job.voice, job.speed, job.slotId, job.origin, job.speaker, {
        isCut: () => job.cut === true,
      }),
      // A dropped line keeps its words on screen: the caption is the part that is never stale.
      onDrop: (job) => { try { sendBubble(job.slotId, job.text, { muted: true }); } catch { /* cosmetic */ } },
      // A cut must SILENCE the body that was playing it. The next `speak` only closes the
      // AudioContext of its OWN slot, and a room-stage agent speaks on its own slot, so
      // without this the cut line keeps talking underneath the alarm.
      onCut: (victim) => {
        const slot = (victim && victim.slotId) || "slot0";
        try {
          for (const win of BrowserWindow.getAllWindows()) {
            if (!win.isDestroyed()) win.webContents.send("desk:event", { type: "speak-stop", slotId: slot });
          }
        } catch (error) {
          debugLog("speech cut could not be delivered", error?.message || error);
        }
        // A cut before its clip ever played has no caption yet: keep its words on
        // screen (the same promise onDrop makes). Re-sending an already-shown caption
        // only restarts its reading timer.
        try { sendBubble(victim && victim.slotId, victim && victim.text, { muted: true }); } catch { /* cosmetic */ }
      },
    });
  }
  return speechArbiterInstance;
}
const AITHER_DEFAULT_VOICE = "chatterbox:aither";

async function speakAloud(
  text,
  voice = AITHER_DEFAULT_VOICE,
  speed = undefined,
  slotId = "slot0",
  origin = "service:awdesk",
  speaker = null,
  options = {},
) {
  const arb = require("./speech-arbiter.cjs");
  if (arb.isSessionSpeaker({ origin, speaker })) {
    const key = arb.sessionKey({ speaker, origin, slotId });
    sessionSlotKeys.set(slotId || "slot0", key);
    if (!sessionVoices().has(key)) {
      const shown = sendBubble(slotId, text, { muted: true });
      return { ok: false, refused: "policy", reason: "coding sessions are silent unless you turn their voice on from the body's menu", captioned: shown > 0 };
    }
  }
  return speechArbiter().enqueue({
    rank: arb.priorityOf({ origin, slotId, speaker }),
    // A5: only the P0 announcement passes this. It lets the arbiter cut the playing
    // line once and drop a just-queued lower-priority one (speech-arbiter.cjs).
    preempt: Boolean(options && options.preempt === true),
    text, voice, speed, slotId, origin, speaker,
  });
}

async function speakAloudNow(
  text,
  voice = AITHER_DEFAULT_VOICE,
  speed = undefined,
  slotId = "slot0",
  origin = "service:awdesk",
  speaker = null,
  options = {},
) {
  // The speech arbiter sets `job.cut` when a P0 preempts this line. Synthesis is slow
  // enough that the cut usually lands while we are waiting for it: handing the audio
  // over then would start the victim AFTER the alarm (or on top of it).
  const cutOff = () => Boolean(options && typeof options.isCut === "function" && options.isCut());
  const cutResult = () => ({ ok: false, refused: "arbiter", reason: "cut by a P0", captioned: false });
  let effectiveVoice = voice || AITHER_DEFAULT_VOICE;
  let effectiveSpeed = speed;
  let effectiveMaxChars = 2000;
  // cast.json's master x actor fader. It is NEVER a caller argument: a request
  // body that could set its own loudness is the same hole as one that could
  // set its own origin, so it comes from the gate or it is full volume.
  let effectiveVolume = 1;
  // Fails OPEN like the gate itself: with no verdict, the words are shown.
  let captioned = true;
  if (typeof resolveSpeech === "function") {
    let gate;
    try {
      gate = resolveSpeech(speechCtxFor({ text, slotId, origin, speaker, slotAgent: agentForSlot(slotId) }));
    } catch (error) {
      debugLog("voice-resolve gate threw; failing open", origin, error?.message || error);
      gate = null;
    }
    if (gate && gate.caption === false) captioned = false;
    if (gate && gate.allowed === false) {
      // Refused for SOUND, not for sight: a muted speaker still gets its caption.
      const shown = captioned ? sendBubble(slotId, text, { muted: true }) : 0;
      // `refused: "policy"` = the owner's cast said no (voice.muted, a muted
      // agent): the bridge answers 409, not 502, so a caller reads a decision
      // and not a broken voice service.
      return { ok: false, refused: "policy", reason: gate.reason || `${origin} is not audible`, captioned: shown > 0 };
    }
    if (gate) {
      // An authored voice beats the caller; a HASH-derived one does not (voice-resolve.effectiveVoice).
      effectiveVoice = effectiveVoiceFor(voice, gate, effectiveVoice);
      // Owner 2026-12-07: never let unconfigured desk/slot0 voice announcements hash to "fable"
      // (en-GB-RyanNeural British male) or stock "nova" — Aither always speaks with chatterbox:aither.
      const isAitherOrigin = (slotId || "slot0") === "slot0" || String(origin || "").startsWith("service:awdesk");
      const fromHash = gate.provenance && gate.provenance.voiceFrom === "hash";
      if (isAitherOrigin && (fromHash || effectiveVoice === "nova" || effectiveVoice === "fable")) {
        effectiveVoice = AITHER_DEFAULT_VOICE;
      }
      if (gate.speed != null) effectiveSpeed = gate.speed;
      if (gate.maxChars != null) effectiveMaxChars = gate.maxChars;
      if (typeof gate.volume === "number" && Number.isFinite(gate.volume)) effectiveVolume = gate.volume;
    }
  }
  // The fairy wears the colours of whoever is talking (agent-fairy.cjs, owner
  // 2026-11-09). A character that is not an agent with a fairy changes nothing.
  try {
    orbWindow.setSpeaker((speaker && speaker.agent) || agentForSlot(slotId), text);
  } catch { /* the fairy is cosmetic: never let it stop a line being spoken */ }
  // If this spoken line announces or references an open Decision Card and no card is
  // currently popped up, surface Aither's fairy + interactive Decision Card alongside it.
  surfaceDecisionCardForSpeech(text, origin);
  // THE SAFETY FUNNEL, speech half (`.AITHERIUM/CAPABILITY/AVATAR-FORGE-PIPELINE.md` stage
  // 6). The cast gate above decided WHETHER this origin may be heard; this decides WHAT is
  // said. AitherSafety filters rather than refusing, so a rewritten line is spoken in its
  // filtered form: muting here would be a gate that gets switched off, and an unreachable
  // safety plane must not silence the fleet (safety-gate.cjs fails open and records it).
  // First, what the line SOUNDS like: no "*waves*", emoji or markdown read out
  // (speakable.cjs, the same rule as the web, the voice plane and the Android app).
  let spoken = require("./speakable.cjs").speakable(text);
  if (!spoken) return { ok: false, reason: "nothing speakable in that line", captioned: false };
  if (safetyGate && typeof safetyGate.consultSpeech === "function") {
    try {
      const verdict = await safetyGate.consultSpeech(text);
      if (verdict && typeof verdict.content === "string" && verdict.content) spoken = verdict.content;
      if (verdict && verdict.changed) debugLog("safety filtered an utterance", origin, verdict.level);
      if (verdict && verdict.reachable === false) debugLog("safety plane unreachable", verdict.reason);
    } catch (error) {
      debugLog("safety gate threw; speaking unfiltered", error?.message || error);
    }
  }
  // A cut before synthesis means no clip is ever produced; a cut during it is caught
  // again below, before anything reaches the speaker.
  if (cutOff()) return cutResult();
  const tts = await synthesizeVerdict(spoken, effectiveVoice, { speed: effectiveSpeed, maxChars: effectiveMaxChars });
  if (cutOff()) return cutResult();
  if (!tts.ok) {
    // A dead voice service takes the audio, not the words.
    const shown = captioned ? sendBubble(slotId, spoken, { muted: true }) : 0;
    return { ok: false, reason: tts.reason || "voice service unavailable", captioned: shown > 0 };
  }
  // Sent WITH the audio, after synthesis, so the caption appears as the mouth
  // starts moving rather than seconds ahead of it.
  // The caption shows what was SAID, i.e. the filtered text -- a bubble carrying the
  // unfiltered line would put the words on screen that the funnel just took out of the audio.
  if (captioned) sendBubble(slotId, spoken, { durationMs: tts.durationMs || 0 });
  let delivered = 0;
  for (const win of BrowserWindow.getAllWindows()) {
    if (!win.isDestroyed()) {
      // `slotId` picks WHOSE mouth moves: slot0 is the resident avatar; a
      // room-stage slot is one of the agents on stage.
      win.webContents.send("desk:event", {
        type: "speak",
        audioBase64: tts.audioBase64,
        slotId: slotId || "slot0",
        volume: effectiveVolume,
      });
      delivered += 1;
    }
  }
  if (delivered === 0) return { ok: false, reason: "no avatar window to speak from" };
  // The voice gate's echo clock: audio was handed to the renderer NOW and plays
  // for durationMs. A capture inside that window (plus room tail) is the desk's
  // own voice, not the owner.
  deskSpeakingUntil = Math.max(deskSpeakingUntil, Date.now() + (Number(tts.durationMs) || 0) + 700);
  // The resident's words drive VaM's jaw for the clip's length when it is the body.
  if ((slotId || "slot0") === "slot0") {
    const fwd = vamForwarderOrNull();
    if (fwd) void fwd.speakingStart(spoken, tts.durationMs || 0);
  }
  return { ok: true, chars: text.length, windows: delivered, durationMs: tts.durationMs || 0, slotId: slotId || "slot0" };
}

/** Deps shared by room-stage-host's startRoomStage() and castPaneImpl() --
 *  see room-stage-host.cjs's own doc for the exact shape each reads (only
 *  startRoomStage needs roomPublisher/spawnAvatarSlot/removeAvatarSlot/
 *  speakAloud; castPaneImpl reads none of those, and an extra field is
 *  harmless). Built fresh per call, never cached: `roomPublisher` is null
 *  until app.whenReady's own sequence assigns it, and reading it here at
 *  CALL time (not at require time) is what makes that ordering safe. */
function roomStageDeps() {
  return {
    roomPublisher,
    spawnAvatarSlot,
    removeAvatarSlot,
    speakAloud,
    listCharacters,
    // SAFE roster only: the content-rating gate decides what may have a body.
    filterCharacters: require("./content-rating.cjs").filterCharacters,
    // UNFILTERED, for the Cast pane's "what is hidden and why" list ONLY.
    listAllCharacters: () => kidDesk.gateRoster(kidDeskMode(),
      require("./character-roster.cjs").listAllCharacters()),
    getActiveCharacter,
    sendToRenderer: emitToRenderer,
    log: (...args) => debugLog(...args),
    env: process.env,
    // Read at CALL time for the same reason roomPublisher is: null until ready.
    syncStatus: () => (settingsSync ? settingsSync.status() : null),
  };
}

/** The company room on stage: one avatar per agent, spoken in turn. Started
 *  beside the room publisher; DESK_ROOM_STAGE=0 leaves the room text-only.
 *
 *  U28: this used to build `new RoomStage(...)` inline, closing over half a
 *  dozen main-side functions with no resolver at all -- the room-stage's
 *  `voices` option was plumbed end to end and nothing ever supplied it, which
 *  is exactly the failure mode CAST004 (check_desk_cast_config.py) now
 *  asserts statically can never happen again. room-stage-host.cjs (U07) owns
 *  the build; this is a delegation only. */
function startRoomStage() {
  if (!roomPublisher) return;
  roomStageHost.startRoomStage(roomStageDeps());
}


function handleListenerStatus(status) {
  const availabilityChanged = latestListenerStatus?.available !== status?.available;
  latestListenerStatus = status;
  emitToRenderer({ type: "listener-status", status });
  // The tray carries a "Voice: listener missing" line; keep it honest.
  if (availabilityChanged && tray) refreshTrayMenu();
}

async function handleMcpWindowAction(action) {
  if (action === "show") showOverlay({ focus: true });
  else if (action === "hide") await hideOverlay();
  else if (avatarWindow?.isVisible()) await hideOverlay();
  else showOverlay({ focus: true });
  return avatarWindow?.isVisible() ?? false;
}

function getMcpStatus() {
  return {
    windowVisible: avatarWindow?.isVisible() ?? false,
    voiceState: latestVoiceState,
    listener: latestListenerStatus,
  };
}

function listAvailableAnimations() {
  const animationsDir = path.join(__dirname, "..", "dist", "assets", "animations");
  try {
    const files = fs.readdirSync(animationsDir);
    return files.filter((file) => file.endsWith(".vrma"));
  } catch {
    return [];
  }
}

function handleProtocolUrl(rawUrl) {
  const commands = parseProtocolUrl(rawUrl, protocolScheme);
  if (!commands) return false;
  for (const command of commands) {
    if (command.type === "show") showOverlay({ focus: true });
    else if (command.type === "hide") void hideOverlay();
    else if (command.type === "toggle") toggleOverlay();
    else if (command.type === "fleet") createFleetWindow();
    else if (command.type === "command") createCommandWindow(getFleetControl(), { createFleetWindow });
    else if (command.type === "console") openConsole();
    else if (command.type === "setup") runCommand("setup.open");
    else if (command.type === "overlay") showLivingDesktop();
    else if (command.type === "desktop") showDesktopApp();
    else if (command.type === "event") handleBridgeEvent(command.event);
    else if (command.type === "browse") {
      // The same act and URL policy as the bridge's POST /browser/open and the
      // overlay's desk-browse: a new OWNER tab, never an agent's.
      const open = () => {
        const verdict = browserPolicy.sanitizeUrl(command.url);
        if (!verdict.ok) {
          console.warn(`[desk] desk://browse refused: ${verdict.reason}`);
          return;
        }
        browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
      };
      if (app.isReady()) open();
      else void app.whenReady().then(open);
    }
    else if (command.type === "enroll") {
      if (kvLendRuntime) void kvLendRuntime.enrollFromUrl(command.url);
      else pendingEnroll.push(command.url);
    }
    // A desk:// link is a HAND-OFF, not a confirmation: it raises the same confirm
    // card the menu does (name, size, SHA-256, networking off) and calls nothing
    // until the owner clicks Detonate on it.
    else if (command.type === "sandbox") { void runSandboxDetonateFromLink(command.url); }
    else if (command.type === "card-answer") handleCardToastAnswer(command);
  }
  return true;
}

/** The open card `id`, from the watcher's last list or the store. Shaped card or null. */
function findOpenCard(id) {
  if (typeof id !== "string" || !id) return null;
  try {
    const cached = openDecisions.find((c) => c && c.id === id);
    if (cached) return cached;
  } catch { /* the watcher has not run yet */ }
  try {
    return decisionCards.listOpen().find((c) => c && c.id === id) || null;
  } catch {
    return null;
  }
}

/**
 * A decision card's TOAST button came back (desk://card/answer). The toast carries
 * only ids; the card is re-read here, and an approve goes through answerDeckCard --
 * the ONE answer path -- so a signed card still opens the Windows Hello window
 * instead of recording an unsigned answer that approves nothing (A1, critique #3).
 */
function handleCardToastAnswer(command) {
  const cardId = command && command.card;
  const ticket = command && command.ticket;
  const action = String((command && command.action) || "").trim().toLowerCase();
  // A desk:// link is reachable from any page that names it. Only the toast the DESK
  // showed carries a live ticket, so a guessed link cannot ANSWER a card at all.
  if (!cardTickets.verify(ticket, cardId)) {
    debugLog(`[card-toast] refused ${cardId} ${action}: no live toast ticket`);
    // Opening the card is not an ANSWER, and the toast outlives its ticket: a
    // toast sits in Action Center past the 10-minute TTL, and the store is in
    // memory so a desk restart clears every ticket. An owner clicking Open (or
    // the toast body) on that toast must still get the card, not silence.
    // Approve and Later stay refused -- they change state and need the proof.
    if (action === "open" && cardToast.isCardId(cardId)) {
      openInbox(cardId);
      return { ok: true, opened: true, via: "toast-expired" };
    }
    return { ok: false, reason: "unknown ticket" };
  }
  const result = cardToast.dispatchCardAction({
    cardId,
    action,
    choice: command && command.choice,
    card: findOpenCard(cardId),
    answer: (id, choice) => answerDeckCard(id, choice, null),
    open: (id) => openInbox(id),
    snooze: (id) => snoozeNeedsYou(id),
    log: debugLog,
  });
  if (result.ok && result.via === "answer") debugLog(`[card-toast] answered ${cardId} (${command.choice})`);
  else if (!result.ok) debugLog(`[card-toast] ${cardId} ${action}: ${result.reason || "not applied"}`);
  return result;
}

function handleProtocolArgv(argv) {
  const protocolUrl = argv.find((value) => value.startsWith(`${protocolScheme}://`));
  if (protocolUrl) handleProtocolUrl(protocolUrl);
}

/** Open the model browser — the deck panel's Models & Market section. */
function openModelBrowser() {
  // Owner-overruled 2026-08-25: the standalone python page (model-browser.py
  // on :47836) was "still fucking lame" and its marketplace tab never
  // existed — the deck panel's Models & Market section IS the browser now
  // (search + roster characters + the live Aitherium marketplace feed, and
  // since W4-04 your avatar library and VRoid Hub search; model-browser.py is
  // deleted).
  const win = createDeckWindow();
  // The deck opens at the TOP (quick actions first — the 2026-08-25 ordering
  // fix), but Models & market sits below notifications and system awareness,
  // so "Browse models" that only opens the deck read as a dead button
  // (owner, 2026-08-27: "still unable to open model/avatar browser").
  // Scroll the section into view; the renderer handles scroll-to-section.
  const scrollToModels = () => {
    if (win && !win.isDestroyed()) {
      win.webContents.send("desk:event", {
        type: "scroll-to-section",
        section: "models",
      });
    }
  };
  if (win.webContents.isLoading()) {
    win.webContents.once("did-finish-load", scrollToModels);
  } else {
    scrollToModels();
  }
  return win;
}


/** Open the talk surface. The deck panel IS the chat window: its relay section
 *  posts to #agents (the channel Aither and every connected session read and
 *  answer in) and shows the feed right there. The old behaviour — spawning a
 *  Windows Terminal tab running the `aither` CLI — was owner-overruled
 *  2026-08-25: "STILL just opens a terminal tab instead of a chat window right
 *  there". One chat surface, in the app, no terminal. */
function openTalkWindow() {
  if (encasingShell && typeof encasingShell.openRight === "function") {
    void encasingShell.openRight("connect", { focusTab: "chat" });
    return;
  }
  if (encasingShell && typeof encasingShell.openNativeAppWindow === "function") {
    encasingShell.openNativeAppWindow("https://app.aitherium.com/solo?app=aither", null, { width: 1120, height: 780, title: "Chat with Aither", key: "chat-aither" });
    return;
  }
  shell.openExternal("https://app.aitherium.com/os");
}

/** The ONE way to the inbox (decision cards + agent messages): the detached
 *  Inbox window if the owner pulled it out, else the console on its Inbox pane.
 *  Every bell, badge and menu item lands here, so there is exactly one place a
 *  notification can be found (owner, 2026-09-13: "no proper notification area").
 *  A card id focuses that card. */
// (The card auto-open ladder that stood here -- DESK_CARDS_AUTO_OPEN and the
// ~/.aither/decisions/.popup-off kill-file -- was removed with A1: a card no longer
// opens a window by itself, so there is no automatic window left to gate. awask
// still reads the kill-file for its own Tk card window.)

// ── When the desk may raise a surface BY ITSELF (overlay-policy.cjs) ────────────────
// Report, 2026-10-14: the AitherOS Online overlay "randomly pops up on the side of the
// monitor". Every door that shows the overlay (or the Inbox) without a click names its
// trigger here; cast.json `overlay` decides. Explicit actions never come through this.
const overlayPolicy = require("./overlay-policy.cjs");

/** The user's overlay settings, resolved (defaults: every automatic door off). */
function overlaySettings() {
  try {
    return overlayPolicy.normalize(require("./desk-settings.cjs").current().overlay);
  } catch {
    return overlayPolicy.normalize({}); // unreadable settings = the quiet defaults
  }
}

/** May `trigger` raise `what` now? A refusal is logged, never silent. */
function overlayMayRaise(trigger, what = "overlay") {
  const verdict = overlayPolicy.decide(overlaySettings(), trigger);
  if (!verdict.allow) debugLog(`[overlay-policy] ${what} not raised (${trigger}): ${verdict.reason}`);
  return verdict.allow;
}

/** A notice that does not take the screen: a tray balloon (Windows), else an OS notification. */
function notifyQuietly(title, body) {
  // Quiet mode from a companion menu or the tray (companion-menu.cjs): no popups.
  try {
    if (orbWindow.quietUntil() > Date.now()) {
      debugLog(`[quiet] notice held: ${String(title).slice(0, 63)}`);
      return;
    }
  } catch { /* the fairy module is not up: notices are not held */ }
  try {
    if (process.platform === "win32" && tray && !tray.isDestroyed?.()) {
      tray.displayBalloon({ title: String(title).slice(0, 63), content: String(body).slice(0, 255), iconType: "info" });
      return;
    }
    if (Notification.isSupported()) new Notification({ title: String(title), body: String(body), silent: true }).show();
  } catch (error) {
    debugLog("quiet notice failed", error?.message || error);
  }
}

/** Can a toast carry buttons? Windows only, and only when the desk:// handler is
 *  registered -- a packaged install (main registers the protocol at ready). An
 *  unpackaged run gets the plain toast, whose click still opens the card. Kid mode
 *  never gets buttons: its protocol handler sends every desk:// link to the
 *  classroom, so an Approve button would be swallowed (card-toast.canCarryActions). */
function toastActionsAvailable() {
  try {
    return cardToast.canCarryActions({
      platform: process.platform,
      packaged: app.isPackaged,
      kidMode: kidDeskMode().enabled,
    });
  } catch {
    return false;
  }
}

/** One decision card as an OS toast (A1). The buttons -- the card's own primary
 *  answer, Later, Open -- come back as desk://card/answer and land in
 *  answerDeckCard, so a signed card still opens the Windows Hello window. The
 *  click (Windows body click, or any non-Windows toast) opens the card. This is the
 *  only thing a card arrival does: it never calls openInbox by itself. */
function showCardToast(toast) {
  if (!toast || !toast.cardId) return null;
  if (cardToast.isCardToastDisabled()) {
    debugLog(`[card-toast] ${toast.cardId} suppressed (headless bridge mode)`);
    return null;
  }
  // One desk toast per card id (notify-policy.cjs ledger, shared with every sender):
  // the same words again show nothing, changed words REPLACE the toast already up.
  let verdict = "new";
  try {
    verdict = cardToastLedger.claim(toast.cardId, notifyPolicy.fingerprint(toast));
  } catch (error) {
    debugLog(`[card-toast] ledger unreadable, showing: ${error && error.message}`);
  }
  if (verdict === "dup") {
    debugLog(`[card-toast] ${toast.cardId} already shown once (notify-policy: one per card)`);
    return null;
  }
  const previous = shownCardToasts.get(toast.cardId);
  if (previous) {
    try { previous.close(); } catch { /* already gone from the screen */ }
    shownCardToasts.delete(toast.cardId);
  }
  const shown = showCardToastNow(toast);
  if (shown) {
    shownCardToasts.set(toast.cardId, shown);
    while (shownCardToasts.size > 50) shownCardToasts.delete(shownCardToasts.keys().next().value);
  }
  return shown;
}
const notifyPolicy = require("./notify-policy.cjs");
const cardToastLedger = notifyPolicy.createLedger();
/** cardId -> the Notification on screen, so an update closes it before replacing it. */
const shownCardToasts = new Map();
function showCardToastNow(toast) {
  return toaster.show({
    title: toast.title,
    body: toast.body,
    ...(toast.toastXml ? { toastXml: toast.toastXml } : {}),
    onClick: () => openInbox(toast.cardId),
  });
}

/** Persist an overlay settings patch (known keys only) and apply it. */
function setOverlaySettings(patch) {
  const clean = overlayPolicy.cleanPatch(patch);
  if (!Object.keys(clean).length) return { ok: false, error: "no valid overlay setting in the patch" };
  const { write } = require("./cast-config.cjs");
  const result = write((draft) => {
    draft.overlay = { ...(draft.overlay || {}), ...clean };
  });
  if (result.ok) {
    syncEdgeReveal();
    if (tray) refreshTrayMenu();
  }
  return result;
}

/** Flip one boolean overlay setting (the tray rows). */
function toggleOverlaySetting(key) {
  return setOverlaySettings({ [key]: !overlaySettings()[key] });
}

// ── BeadSpace as home (space-home.cjs) ──────────────────────────────────────────
// overlay.spaceHome (default false) sends the Inbox and Fleet doors into
// aither://space/. Off -- or a desk build with no Space pane, or the legacy console --
// every door goes exactly where it went before. The list Inbox stays either way.
const spaceHome = require("./space-home.cjs");

/** The Space pane record, or null when this build (or the legacy console) has none. */
function spacePane() {
  try {
    if (browserInternal.legacyConsole()) return null;
    return browserInternal.paneById(spaceHome.SPACE_PANE) || null;
  } catch {
    return null;
  }
}

/** Where `paneId`'s door leads now: a Space deep link, or null for "as before". */
function spaceHomeTarget(paneId, cardId = null) {
  return spaceHome.spaceTarget(paneId, {
    spaceHome: spaceHome.spaceHomeOn(overlaySettings()),
    spacePane: spacePane(),
    cardId,
  });
}

/** Open a Space deep link a surface asked for, re-built from its parts. */
function openSpaceLink(url) {
  const pane = spacePane();
  const target = pane ? spaceHome.canonicalSpaceLink(url, pane) : null;
  if (!target) {
    debugLog(`[space-home] not opened: ${pane ? "refused link" : "no Space pane in this desk build"}`);
    return false;
  }
  wireConsoleHost(false);
  return browserWindow.openInternalUrl(target, { askAgent: browserAskAgent });
}

// Edge reveal: a cursor poll that runs ONLY while overlay.edgeReveal is on (and do not
// disturb is off). The watcher re-reads the policy on every tick; the 30 s resync picks
// up an edit made outside the desk (the cast pane, awsettings, a sync pull).
let edgeRevealTimer = null;
let edgeRevealWatcher = null;
function syncEdgeReveal() {
  const s = overlaySettings();
  const want = s.edgeReveal && !s.doNotDisturb;
  if (want && !edgeRevealTimer) {
    edgeRevealWatcher = overlayPolicy.createEdgeWatcher({
      settings: overlaySettings,
      cursor: () => screen.getCursorScreenPoint(),
      bounds: () => screen.getPrimaryDisplay().bounds,
      visible: () => Boolean(desktopStatus().overlay.visible),
      reveal: () => {
        debugLog("[overlay-policy] edge reveal");
        showLivingDesktop();
      },
    });
    edgeRevealTimer = setInterval(() => edgeRevealWatcher.tick(), 100);
    edgeRevealTimer.unref?.();
  } else if (!want && edgeRevealTimer) {
    clearInterval(edgeRevealTimer);
    edgeRevealTimer = null;
    edgeRevealWatcher = null;
  }
}

/** Another program asked for the overlay (MCP desktop_open, POST /desktop/overlay). */
function requestLivingDesktop() {
  const verdict = requestLivingDesktop.check();
  if (verdict.ok) showLivingDesktop();
  return verdict;
}
/** The REQUEST verdict alone ({ok} or the refusal an agent can read). */
requestLivingDesktop.check = () => (overlayMayRaise(overlayPolicy.TRIGGERS.REQUEST)
  ? { ok: true }
  : { ok: false, suppressed: true, error: "Do not disturb is on in Aither; the overlay was not opened (open it from the tray or Ctrl+Shift+D)" });

/** On awnix Linux, hand decision inbox opens directly to the native Dark Glass
 *  Decision Center (`http://127.0.0.1:9446/decisions`) via `awnix-open-app`
 *  instead of resurrecting the retired Electron Aither Browser window. */
function openAwnixNativeDecisions(cardId = null, { nowMode = false } = {}) {
  if (process.platform !== "linux" || process.env.AITHER_USE_LEGACY_ELECTRON_BROWSER === "1") return false;
  const home = require("node:os").homedir();
  const candidates = [
    path.join(home, ".local", "bin", "awnix-open-app"),
    "/usr/bin/awnix-open-app",
  ];
  const opener = candidates.find((p) => {
    try { return fs.existsSync(p); } catch { return false; }
  });
  if (!opener) return false;
  const params = new URLSearchParams();
  if (typeof cardId === "string" && cardId) params.set("card", cardId);
  if (nowMode) params.set("mode", "now");
  const qs = params.toString();
  const url = `http://127.0.0.1:9446/decisions${qs ? `?${qs}` : ""}`;
  try {
    const child = require("node:child_process").spawn(opener, [url], {
      detached: true,
      stdio: "ignore",
    });
    child.on?.("error", () => {});
    child.unref?.();
    return true;
  } catch {
    return false;
  }
}

function openInbox(cardId = null) {
  const id = typeof cardId === "string" && cardId ? cardId : null;
  if (openAwnixNativeDecisions(id)) return true;
  if (encasingShell && typeof encasingShell.openNativeAppWindow === "function" && process.env.AITHER_USE_LEGACY_ELECTRON_BROWSER !== "1") {
    const url = id
      ? `https://app.aitherium.com/decisions?card=${encodeURIComponent(id)}`
      : "https://app.aitherium.com/decisions";
    try {
      encasingShell.openNativeAppWindow(url, /decisions|inbox/i, { width: 1180, height: 800, title: "AitherOS Decisions", key: "decisions" });
      return true;
    } catch { /* fall back */ }
  }
  const space = spaceHomeTarget("cards", id);
  if (space && openSpaceLink(space)) return true;
  // The card id must REACH the flipper (2026-10-14: a click on "Secret needed"
  // used to show/focus an existing deck on whatever card it last showed).
  const focus = id ? { type: "deck:focus-card", id } : null;
  if (deckWindow && !deckWindow.isDestroyed()) {
    deckWindow.show();
    deckWindow.focus();
    if (focus) deckWindow.webContents.send("desk:event", focus);
    return true;
  }
  const opened = openConsole("cards", id) !== false;
  // An Inbox tab that is already open on THIS card is not reloaded by
  // openInternal (same URL); the event refocuses it either way.
  if (focus) {
    try { browserWindow.sendToInternalTabs("desk:event", focus); } catch { /* no browser yet */ }
  }
  return opened;
}

/**
 * The Inbox in NOW mode (one card at a time, ADHD gap 3). Never the Space home:
 * the owner asked for the one-card stage by name. An open deck or Inbox tab hears
 * `deck:now-mode`; a new Inbox tab loads with `?mode=now`.
 */
function openInboxNow() {
  if (openAwnixNativeDecisions(null, { nowMode: true })) return true;
  if (encasingShell && typeof encasingShell.openNativeAppWindow === "function" && process.env.AITHER_USE_LEGACY_ELECTRON_BROWSER !== "1") {
    try {
      encasingShell.openNativeAppWindow("https://app.aitherium.com/decisions?mode=now", /decisions|inbox/i, { width: 1180, height: 800, title: "AitherOS Decisions", key: "decisions" });
      return true;
    } catch { /* fall back */ }
  }
  const event = { type: "deck:now-mode" };
  if (deckWindow && !deckWindow.isDestroyed()) {
    deckWindow.show();
    deckWindow.focus();
    deckWindow.webContents.send("desk:event", event);
    return true;
  }
  const legacy = browserInternal.legacyConsole();
  const opened = openConsole("cards", legacy ? null : { mode: "now" }) !== false;
  try { browserWindow.sendToInternalTabs("desk:event", event); } catch { /* no browser yet */ }
  return opened;
}

/** Where "Later" snoozes live: the desk's own userData, never the decision store. */
function needsYouSnoozeDir() {
  try { return app.getPath("userData"); } catch { return null; }
}

/** Recompute the needs-you list from the open queue (rank order, snoozes removed). */
function computeNeedsYou(cards = openDecisions) {
  try {
    const snoozed = needsYouLib.snoozedIds(needsYouSnoozeDir());
    return decisionCards.partitionCards(cards, { snoozed, ended: endedIdSet(cards) }).needsYou;
  } catch {
    return [];
  }
}

/**
 * The "Needs you" chip: a small always-on-top window, focusable:false and shown
 * INACTIVE, so it is visible under .popup-off without ever taking focus. A click
 * is a navigation main intercepts (needs-you.cjs chipTarget) -> openInbox(id).
 */
// ── companion: the fairy by default (owner 2026-11-02: "I thought we were replacing
// the full avatars with little fairy sprites ... get rid of the red banner").
// ~/.aither/desk-companion.json {"companion":"fairy"|"avatar"}; missing = fairy.
// Fairy: the avatar window is not opened at boot, the red Needs-you chip stays
// down and its count rides on the fairy's badge + its Notifications row instead.
const COMPANION_FILE = path.join(require("node:os").homedir(), ".aither", "desk-companion.json");
/** The owner's "Hide avatar", saved beside the companion mode so a crash cannot undo it. */
function readCompanionFile() {
  try {
    const raw = JSON.parse(fs.readFileSync(COMPANION_FILE, "utf8"));
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  } catch {
    return {};
  }
}
function avatarHiddenByOwner() {
  if (isAvatarDisabledByEnv()) return true;
  return readCompanionFile().avatarHidden === true;
}
function setAvatarHiddenByOwner(hidden) {
  const cur = readCompanionFile();
  if ((cur.avatarHidden === true) === Boolean(hidden)) return;
  const next = { ...cur, avatarHidden: Boolean(hidden) };
  try {
    fs.mkdirSync(path.dirname(COMPANION_FILE), { recursive: true });
    const tmp = `${COMPANION_FILE}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(next));
    fs.renameSync(tmp, COMPANION_FILE);
  } catch (error) {
    debugLog("[stays-hidden] could not save the avatar hide", String((error && error.message) || error));
  }
}
function companionMode() {
  try {
    const raw = JSON.parse(fs.readFileSync(COMPANION_FILE, "utf8"));
    return raw && raw.companion === "avatar" ? "avatar" : "fairy";
  } catch {
    return "fairy";
  }
}
async function setCompanionMode(mode) {
  await waitForAvatarGrow();
  const next = mode === "avatar" ? "avatar" : "fairy";
  try {
    fs.mkdirSync(path.dirname(COMPANION_FILE), { recursive: true });
    fs.writeFileSync(COMPANION_FILE, JSON.stringify({ ...readCompanionFile(), companion: next }));   // keeps avatarHidden
  } catch { /* the choice holds for this run */ }
  // The same one-surface plan the tray's toggle uses: growing in place when the
  // fairy is on screen, standing her down when the body shows alone (owner 2026-11-20).
  const facts = companionSurfaceFacts();
  const plan = companionSurface.plan({ want: next, ...facts });
  if (next === "avatar") {
    // Choosing a body IS an explicit owner ask: a sticky hide saved by an earlier
    // "Hide avatar" must not swallow it (this row used to be blocked that way).
    setAvatarHiddenByOwner(false);
    if (plan.avatar === "grow") {
      let grown;
      try { grown = await orbWindow.expandToAvatar(); } catch { grown = null; }
      if (!grown || grown.ok === false) await showOverlay({ focus: false });
    } else if (plan.avatar === "show") {
      await showOverlay({ focus: false });
    }
  } else if (plan.collapse) {
    try { await orbWindow.collapseToFairy(); } catch { /* the fairy comes back on the next call */ }
  } else if (avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()) {
    // A mode switch is not the owner hiding the body for good: do not write the
    // persistent avatarHidden that would keep "Companion: full avatar" from working.
    await hideOverlay({ byOwner: false });
  } else if (plan.fairy === "show") {
    try { orbWindow.returnFromAvatar(); } catch { /* the fairy is not up */ }
  }
  // Whatever path ran, the plan's fairy side still holds (e.g. a body already up
  // from a voice session while the mode changes to avatar).
  if (plan.fairy === "hide") {
    try { orbWindow.standDownForAvatar(); } catch { /* the fairy is not up */ }
  }
  syncNeedsYouChip();
  if (tray) refreshTrayMenu();
  return { ok: true, companion: next };
}

// ── the agent swarm (agent-swarm-host.cjs, owner 2026-11-16) ─────────────────────────
// "I can see, talk to and interact with EVERY agent I run, as a fairy swarm and as full
// avatars." One live roster (agent-roster-live.cjs reads the awdiscord bots, Genesis, the
// harness sessions and the remote endpoints), one cluster (the orb's own swarm window), one
// stage (this file's avatar window, a slot per grown agent) and the companion 2D goblin.
/** The body under the pointer / the selected one, as the avatar window's pixel pick reports it. */
let avatarPickState = { hover: null, selected: null, at: 0 };
/** The last click-through verdict the avatar window sent (true = it takes clicks right now). */
let avatarInteractiveState = { interactive: null, at: 0 };
/** The renderer's last frame-gap sample (src/perf/frameGap.ts via Scene.tsx), for GET /health
 *  `stage.render`. 0 until the avatar window has rendered for a second. */
let renderStats = { fps: 0, p95GapMs: 0, at: 0 };
let swarmHostInstance = null;
let goblinInstance = null;

function getGoblin() {
  if (goblinInstance) return goblinInstance;
  goblinInstance = require("./goblin-window.cjs").createGoblin({
    electron: { BrowserWindow, screen },
    onDismissRequest: () => { void getSwarmHost().setAgentForm("goblin", "fairy"); },
    onChange: (state) => {
      try { getSwarmHost().goblinChanged(state); } catch { /* the swarm is cosmetic */ }
      if (tray) refreshTrayMenu();
    },
    log: debugLog,
  });
  // Right-click on the goblin himself sends him back into the fairy.
  ipcMain.on("goblin:dismiss", (event) => {
    // Only the goblin's own window may send it back (review of #96).
    const win = getGoblin().window && getGoblin().window();
    if (!win || win.isDestroyed() || event.sender !== win.webContents) return; // fails closed (review of #96)
    void getSwarmHost().setAgentForm("goblin", "fairy");
  });
  return goblinInstance;
}

/**
 * ONE bar tool (intent-bar.cjs). `agent.ask` hands the words to the taskbar chat, or to a
 * named persona over the relay (its real answer comes back); every other id is a registry
 * row through runCommand. An agent's call (mcp) runs as a `bridge` surface, so Do not
 * disturb still refuses what would put the overlay on the owner's screen.
 */
async function runBarTool(id, args = {}, surface = "launcher") {
  const text = String((args && args.text) || "");
  if (id === "agent.ask") {
    if (args && args.persona) {
      const persona = String(args.persona).toLowerCase();
      const reply = await askAgentOverRelay(persona, text);
      return reply ? { ok: true, text: `${persona}: ${reply}` }
        : { ok: false, error: `${persona} did not answer within 75 s — the question is in #agents` };
    }
    return require("./search-window.cjs").sendChat((t) => commandAction(t, { source: `intent-bar:${surface}` }), text);
  }
  return runCommand(id, text || undefined, { surface: surface === "launcher" ? "launcher" : "bridge" });
}

/** The owner's words to an agent over the relay, and its real answer back (the agent's own
 *  Discord bot replies in #agents). Never the gateway's ask_agent: that call holds the
 *  shared MCP session for as long as the agent thinks and stalls every other desk plane. */
async function askAgentOverRelay(agent, text, { timeoutMs = 75000, pollMs = 3500 } = {}) {
  const since = Math.floor(Date.now() / 1000) - 1;
  const sent = await postToRelay(RELAY_CHANNEL, `@${agent} ${String(text).slice(0, 600)}`);
  if (!sent || sent.ok === false) throw new Error("the relay did not take the message");
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    await waitMs(pollMs);
    const rows = await fetchRelayHistory();
    const hit = (Array.isArray(rows) ? rows : []).find((r) => r && r.agent === true && Number(r.at) > since && r.text
      && String(r.author || "").split("+")[0].toLowerCase() === agent);
    if (hit) return String(hit.text);
  }
  return "";
}

function playAudioOnSlot({ slotId = "slot0", audioBase64, volume }) {
  let delivered = 0;
  for (const win of BrowserWindow.getAllWindows()) {
    if (win.isDestroyed()) continue;
    win.webContents.send("desk:event", { type: "speak", audioBase64, slotId: slotId || "slot0", volume: typeof volume === "number" ? volume : 1 });
    delivered += 1;
  }
  return delivered;
}

/**
 * The desk's own work, as bead-space bodies (universe-client.cjs). Every reader is
 * guarded: one failing source must not take the map down -- it is reported and its
 * bodies dim (universe.dim), which is the difference between "nothing is happening"
 * and "we could not look".
 */
async function getUniverseBodies() {
  const { buildUniverse } = require("./universe-client.cjs");
  const degraded = [];
  let tabs = [];
  try {
    const st = browserWindow.getState();
    tabs = Array.isArray(st && st.tabs) ? st.tabs : [];
  } catch (error) { degraded.push({ source: "tabs", error: String((error && error.message) || error).slice(0, 160) }); }
  let agents = [];
  try {
    const live = await require("./sessions-client.cjs").listSessions();
    agents = (live && Array.isArray(live.sessions) ? live.sessions : [])
      .map((s) => ({ id: s.id || s.session_id, label: s.label || s.name || s.title || "", kind: "session", state: s.state || s.status || "" }))
      .filter((s) => s.id);
    if (live && live.ok === false) degraded.push({ source: "sessions", error: live.note || "the harness daemon did not answer" });
  } catch (error) { degraded.push({ source: "sessions", error: String((error && error.message) || error).slice(0, 160) }); }
  let platform = null;
  try {
    const got = await spaceClient().get();
    platform = got && got.universe ? got.universe : null;
  } catch (error) { degraded.push({ source: "platform", error: String((error && error.message) || error).slice(0, 160) }); }
  // Routines are STATIONS on the map: the same ~/.aither/awrise/jobs.json the command
  // centre reads (shapeSchedules), so a starved wake is visible where it runs.
  let routines = [];
  try {
    const fs = require("node:fs");
    const path = require("node:path");
    const electronApp = require("electron").app;
    const home = (electronApp && electronApp.getPath ? electronApp.getPath("home") : "") || require("node:os").homedir();
    const doc = JSON.parse(fs.readFileSync(path.join(home, ".aither", "awrise", "jobs.json"), "utf8"));
    routines = require("./command-center.cjs").shapeSchedules(doc)
      .map((s) => ({ name: s.id, state: s.failing ? "starved" : s.enabled ? "idle" : "disabled", lastRun: null }));
  } catch (error) { degraded.push({ source: "routines", error: String((error && error.message) || error).slice(0, 160) }); }
  const built = buildUniverse({ tabs, agents, routines, platform });
  // The live planes as motion (signalsFromPlanes): Flux pings, Pulse/Watch dim. Read
  // through the desk's existing plane lane; a plane that will not answer is a note.
  const planes = {};
  try {
    const plane = require("./plane-client.cjs").createPlaneClient({ store: require("./last-good-cache.cjs").deskCache() });
    for (const id of ["flux", "pulse", "watch", "chronicle"]) {
      try { planes[id] = await plane.snapshot(id); } catch (error) { degraded.push({ source: id, error: String((error && error.message) || error).slice(0, 160) }); }
    }
  } catch (error) { degraded.push({ source: "planes", error: String((error && error.message) || error).slice(0, 160) }); }
  const uc = require("./universe-client.cjs");
  built.signals = uc.signalsFromPlanes(built.nodes, planes);
  // The TRAIL: what just happened, in order (Chronicle's /events through the same plane).
  const chron = planes.chronicle;
  const eventsRead = chron && Array.isArray(chron.reads) ? chron.reads.find((r) => r && r.id === "events") : null;
  if (eventsRead && eventsRead.ok) {
    const rows = Array.isArray(eventsRead.data) ? eventsRead.data
      : (eventsRead.data && Array.isArray(eventsRead.data.events) ? eventsRead.data.events : []);
    built.trail = uc.trailFromEvents(rows, built.nodes);
  }
  return degraded.length ? { ...built, degraded } : built;
}

function getSwarmHost() {
  if (swarmHostInstance) return swarmHostInstance;
  const live = require("./agent-roster-live.cjs");
  swarmHostInstance = require("./agent-swarm-host.cjs").createSwarmHost({
    reader: live.createRosterReader({
      podman: () => live.runArgv(require("./fleet-distro.cjs").fleetPodmanArgv(live.PODMAN_PS)),
      callTool: (name, args) => require("./gateway-mcp.cjs").callTool(name, args),
      listSessions: () => require("./sessions-client.cjs").listSessions(),
      readAuthors: () => {
        const loaded = require("./cast-config.cjs").load();
        return (loaded && loaded.snapshot && loaded.snapshot.authors) || {};
      },
      listCharacters: () => listCharacters(),
      aitherBody: () => aitherCharacterToShow(),
      cache: require("./last-good-cache.cjs").deskCache(),
    }),
    avatar: {
      window: () => createWindow(),
      savedSize: () => loadSavedSize(),
      workArea: (point) => screen.getDisplayNearestPoint(point).workArea,
      nextSlotId: () => nextFreeSlotId(),
      spawnSlot: (slotId, name, agent, place) => spawnAvatarSlot(slotId, name, agent, place),
      removeSlot: (slotId) => removeAvatarSlot(slotId),
      send: (event) => {
        if (avatarWindow && !avatarWindow.isDestroyed()) avatarWindow.webContents.send("desk:event", event);
      },
      pick: () => avatarPickState,
      hide: () => {
        if (avatarWindow && !avatarWindow.isDestroyed()) avatarWindow.hide();
        if (tray) refreshTrayMenu();
      },
    },
    orb: {
      setPresence: (list) => orbWindow.setPresence(list),
      setSwarmAnchor: (point) => orbWindow.setSwarmAnchor(point),
      setSwarmVisible: (on) => orbWindow.setSwarmVisible(on),
      swarmVisible: () => orbWindow.swarmVisible(),
      hideTenantCompanion: () => orbWindow.setTenantCompanion(false),
      fairyBounds: () => orbWindow.fairyBounds(),
      chat: (agent) => orbWindow.chatWithAgent(agent),
      expand: () => orbWindow.expandToAvatar(),
      collapse: () => orbWindow.collapseToFairy(),
    },
    goblin: getGoblin(),
    speakAloud: (text, voice, speed, slotId, origin, speaker) => speakAloud(text, voice, speed, slotId, origin, speaker),
    playAudio: (a) => playAudioOnSlot(a),
    askAgent: (agent, text) => askAgentOverRelay(agent, text),
    // act(tool): the gateway's own tools, for an agent standing on this desk (the host refuses credential,
    // money and destructive names; the gateway still decides who may call what).
    runTool: (agent, tool, args) => require("./gateway-mcp.cjs").callTool(tool, { ...args, agent }),
    log: debugLog,
  });
  return swarmHostInstance;
}

/** Speak one discussion line through the agent's OWN body (agent-swarm-host speak).
 *  If the live roster cannot see that agent (gateway/podman down), the words still
 *  go on screen from the resident body: a caption is the part that must never fail. */
function discussSpeak(agent, text) {
  const id = String(agent || "aither").toLowerCase();
  return Promise.resolve()
    .then(() => getSwarmHost().speak(id, text))
    .then((result) => {
      if (result && result.ok !== false) return result;
      if (result && result.error === "not an agent") {
        return speakAloud(text, undefined, undefined, "slot0", "service:awdesk-swarm", { agent: id });
      }
      return result;
    })
    .catch(() => speakAloud(text, undefined, undefined, "slot0", "service:awdesk-swarm", { agent: id })
      .catch((error) => ({ ok: false, error: String((error && error.message) || error) })));
}

/** The live discussion engine (discuss.cjs). Lazy: no state until a discussion starts. */
let discussEngineInstance = null;
function getDiscussEngine() {
  if (discussEngineInstance) return discussEngineInstance;
  const discuss = require("./discuss.cjs");
  discussEngineInstance = discuss.createDiscussEngine({
    stream: discuss.createSchedulerStream(),
    speak: discussSpeak,
    // AitherRelay companion channel: every line is posted so Discord, the web and the
    // phone follow the same discussion. Fire-and-forget; a dead relay costs nothing.
    postLine: (agent, text) => {
      const channel = process.env.AWDESK_DISCUSS_RELAY_CHANNEL || RELAY_CHANNEL;
      return postToRelay(channel, `${discuss.labelFor(agent)}: ${String(text).slice(0, 900)}`)
        .then((sent) => { if (sent && sent.ok) void refreshRelayFeed(); return sent; })
        .catch(() => null);
    },
    log: (...args) => debugLog("discuss", ...args),
    // Visual neurons (neurons-model.cjs): a turn opening is a "thinking" step
    // around that agent's fairy. A no-op unless the owner switched the overlay on.
    onEvent: (event) => orbWindow.noteNeuron(event),
  });
  return discussEngineInstance;
}

/** The ONE entry for the bridge (/swarm), MCP (swarm_*) and the tray: {action, ...}. */
async function swarmApi(req = {}) {
  const host = getSwarmHost();
  switch (String(req.action || "")) {
    case "state":
      await host.refresh({ force: req.refresh === true });
      return host.state();
    case "form":
      return host.setAgentForm(req.agent, req.form);
    case "forms":
      return host.setAllForms(req.form, { include: req.include });
    case "mode":
      return host.setMode(req.mode);
    case "show":
      return host.showSwarm(req.on !== false);
    case "talk":
      return host.talkTo(req.agent, { openChat: req.openChat === true });
    case "speak": {
      const input = req.audioStream
        ? { audioStream: req.audioStream, mime: req.mime, volume: req.volume }
        : req.audioBase64 ? { audioBase64: req.audioBase64, mime: req.mime, volume: req.volume }
          : { text: String(req.text || ""), voice: req.voice, speed: req.speed };
      return host.speak(req.agent, input);
    }
    case "discuss": {
      // A live multi-agent discussion (discuss.cjs): start returns at once -- the run
      // itself can last minutes -- while stop/pause/resume/state act on the current one.
      const engine = getDiscussEngine();
      const op = String(req.op || "start");
      if (op === "stop") return engine.abort("stopped from the desk");
      if (op === "pause") return engine.pause("paused from the desk");
      if (op === "resume") return engine.resume();
      if (op === "state") return engine.state();
      return engine.start({ topic: req.topic, agents: req.agents, rounds: req.rounds });
    }
    case "visemes":      return host.visemes(req.agent, req.weights === undefined ? null : req.weights, req.ttlMs);
    case "goblin":
      return host.setAgentForm("goblin", req.on === false ? "fairy" : "avatar");
    case "perceive":
      return host.perceive(req.agent, req.view);
    case "act": {
      // Visual neurons (neurons-model.cjs): the tool call and its result are steps the
      // owner can see. A no-op unless the overlay is switched on; never changes the run.
      try { orbWindow.noteNeuron({ agent: req.agent, kind: "tool", tool: req.tool, text: req.tool }); } catch { /* cosmetic */ }
      return Promise.resolve(host.act(req.agent, req.tool, req.args)).then((result) => {
        try {
          orbWindow.noteNeuron({
            agent: req.agent,
            kind: "result",
            tool: req.tool,
            text: result && result.ok === false ? String(result.error || "failed").slice(0, 120) : "done",
          });
        } catch { /* cosmetic */ }
        return result;
      });
    }
    case "walk":
      return host.walkTo(req.agent, req.rect);
    case "look":
      return host.lookAt(req.agent, req.point === undefined ? undefined : req.point);
    case "register":
      // The companion web overlay (or any page in the desk) names the goblin / agents it shows: they join
      // THIS roster, deduped by agent identity (one cluster). agents: [] forgets the source.
      return host.registerOverlay(req.source, req.agents);
    case "view":
      // Fine control over the fairies (fairy-control.cjs): mode, kind, radius, select, pin, hide.
      return orbWindow.swarmViewOp(req);
    case "follow":
      // "Fairies follow my window" (plan A4), default on: orb.json `follow`.
      return orbWindow.setFollow(req.on !== false);
    case "stage":
      return host.stageOp(String(req.op || "state"), req);
    case "probe": {
      // A test/diagnostic door (synthetic input into the avatar window, every window's title and pid,
      // executeJavaScript): off unless the desk was started with AWDESK_SWARM_PROBE=1 (review of #96).
      if (process.env.AWDESK_SWARM_PROBE !== "1") return { ok: false, error: "probe is a diagnostic door: start the desk with AWDESK_SWARM_PROBE=1" };
      // Test/diagnostic read of the avatar window's pixel pick (hooks/avatarPick.ts installProbe).
      if (!avatarWindow || avatarWindow.isDestroyed()) return { ok: false, error: "no avatar window" };
      if (req.what === "procs") {
        // Which window is burning CPU: every window's title, its renderer pid, and app metrics.
        const wins = BrowserWindow.getAllWindows().filter((w) => !w.isDestroyed()).map((w) => ({
          title: w.getTitle(), pid: w.webContents.getOSProcessId(), visible: w.isVisible(), url: String(w.webContents.getURL()).slice(-60),
        }));
        return { ok: true, windows: wins, metrics: app.getAppMetrics().map((m) => ({ pid: m.pid, type: m.type, cpu: m.cpu.percentCPUUsage })) };
      }
      if (req.what === "input") {
        // Drive the window's own input pipeline (Chromium-level, like a real pointer): a move, or a
        // full left click, at CLIENT coordinates. Used by the hit-test proof.
        const x = Math.round(Number(req.x) || 0);
        const y = Math.round(Number(req.y) || 0);
        const wc = avatarWindow.webContents;
        wc.sendInputEvent({ type: "mouseMove", x, y });
        await waitMs(350);
        if (req.click === true) {
          wc.sendInputEvent({ type: "mouseDown", x, y, button: "left", clickCount: 1 });
          await waitMs(60);
          wc.sendInputEvent({ type: "mouseUp", x, y, button: "left", clickCount: 1 });
          await waitMs(120);
        }
        return { ok: true, pick: avatarPickState, interactive: avatarInteractiveState };
      }
      const js = req.what === "grid"
        ? `window.__deskPick && window.__deskPick.grid(${Number(req.step) || 24})`
        : req.what === "bounds" ? "window.__deskPick && window.__deskPick.bounds()"
          : req.what === "info" ? "window.__deskPick && window.__deskPick.info()"
          : req.what === "at" ? `window.__deskPick && window.__deskPick.pickAt(${Number(req.x) || 0}, ${Number(req.y) || 0})`
            : "window.__deskPick && ({ state: window.__deskPick.state(), slots: window.__deskPick.slots(), size: window.__deskPick.size() })";
      const value = await avatarWindow.webContents.executeJavaScript(js);
      const wb = avatarWindow.getBounds();
      const sf = screen.getDisplayNearestPoint({ x: wb.x, y: wb.y }).scaleFactor;
      return { ok: true, value, window: wb, scaleFactor: sf, ignoring: null };
    }
    default:
      return { ok: false, error: `unknown swarm action "${req.action}"` };
  }
}

/** One tray submenu: the swarm as a whole, then each agent's form. Never nested deeper. */
/** Gather / scatter / one orb / dock, and the kind filter (fairy-control.cjs): the tray's copy of the fairy menu's rows. */
function swarmLayoutTrayRows(run) {
  let now = { mode: "gather", kind: "all" };
  try { now = orbWindow.swarmViewPayload(); } catch { /* the fairy is not up yet */ }
  const fc = require("./fairy-control.cjs");
  const label = { gather: "Gather around the fairy", scatter: "Scatter", orb: "Collapse into one orb", dock: "Dock to the screen edge" };
  const kinds = { all: "Every kind", agents: "Agents only", terminals: "Terminal sessions only", subagents: "Subagents only", remote: "Remote endpoints only" };
  return [
    ...fc.MODES.map((m) => ({ label: label[m], type: "radio", checked: now.mode === m, click: run({ action: "view", mode: m }) })),
    { type: "separator" },
    ...fc.KIND_FILTERS.map((k) => ({ label: kinds[k], type: "radio", checked: now.kind === k, click: run({ action: "view", kind: k }) })),
    { type: "separator" },
    { label: "Reset the size", click: run({ action: "view", radius: 1 }) },
    { label: "Show hidden fairies", click: run({ action: "view", showHidden: true }) },
    { label: "Unpin every fairy", click: run({ action: "view", unpinAll: true }) },
  ];
}

function swarmTrayRows() {
  let state;
  try { state = getSwarmHost().state(); } catch { return []; }
  const run = (req) => () => { void swarmApi(req).then(() => { if (tray) refreshTrayMenu(); }); };
  const rows = state.roster.slice(0, 24).map((r) => ({
    label: `${r.form === "avatar" ? "Shrink" : "Grow"} ${r.label}${r.kind === "goblin" ? " (goblin)" : r.light ? " (terminal)" : ""}`,
    click: run({ action: "form", agent: r.id, form: r.form === "avatar" ? "fairy" : "avatar" }),
  }));
  return [{
    label: `Agent swarm (${state.roster.length})`,
    submenu: [
      { label: state.swarmVisible ? "Hide the fairy swarm" : "Show the fairy swarm", click: run({ action: "show", on: !state.swarmVisible }) },
      { label: "Grow every agent", click: run({ action: "forms", form: "avatar" }) },
      { label: "Shrink them all back", click: run({ action: "forms", form: "fairy" }) },
      { label: state.mode === "light" ? "Light mode (terminals stay small)" : "Full mode (everyone grows)", click: run({ action: "mode", mode: state.mode === "light" ? "full" : "light" }) },
      // Plan A4: the cluster attaches to the window the owner switches to. On by default.
      {
        label: "Fairies follow my window",
        type: "checkbox",
        checked: (() => { try { return orbWindow.followState(); } catch { return true; } })(),
        click: (() => {
          let on = true;
          try { on = !orbWindow.followState(); } catch { /* the fairy is not up yet */ }
          return run({ action: "follow", on });
        })(),
      },
      { label: "Fairy layout", submenu: swarmLayoutTrayRows(run) },
      { type: "separator" },
      { label: "Stage: join every grown agent", click: () => {
        const bodies = state.bodies.map((b) => b.agent).filter((a) => a !== "goblin");
        for (let i = 1; i < bodies.length; i += 1) swarmApi({ action: "stage", op: "join", agent: bodies[i], target: bodies[0] }).catch(() => {});
      } },
      { label: "Stage: split them apart", click: () => { for (const b of state.bodies) swarmApi({ action: "stage", op: "leave", agent: b.agent }).catch(() => {}); } },
      { label: "Stage: arrange in a row", click: run({ action: "stage", op: "arrange", mode: "row" }) },
      { label: "Stage: arrange in a circle", click: run({ action: "stage", op: "arrange", mode: "circle" }) },
      { label: "Stage: lock / unlock", click: run({ action: "stage", op: "lock", locked: !(state.stages[0] && state.stages[0].locked) }) },
      { type: "separator" },
      { label: state.goblin.summoned ? "Send the goblin back" : "Summon the goblin", click: run({ action: "goblin", on: !state.goblin.summoned }) },
      { type: "separator" },
      ...rows,
    ],
  }];
}

// ── the fairy grows into Aither (owner 2026-11-15) ───────────────────────────
// "when I click the fairy or right-click and select an option I want it to expand into
// that avatar". orb-window.cjs asks through its `expand` / `collapse` hooks; the body
// is THIS file's one avatar window (no second renderer), wearing the default Aither
// (character-roster DEFAULT_AITHER: aither-v2, else the older aither). The geometry is
// avatar-grow.cjs. Transient: desk-companion.json is not touched, so the next boot is
// the fairy again.
const avatarGrow = require("./avatar-grow.cjs");
let avatarGrowing = false;

function waitMs(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function playFrames(win, frames) {
  for (const frame of frames) {
    if (!win || win.isDestroyed()) return;
    try {
      win.setBounds(frame.bounds);
      win.setOpacity(frame.opacity);
    } catch { /* mid-teardown */ }
    await waitMs(avatarGrow.FRAME_MS);
  }
}

/** ONE body while grown (owner 2026-11-15: "still have this other lil robot?"): the room
 *  stage's session bodies share this window, so it stops and its bodies leave; collapse
 *  starts it again. Returns the slots it sent away. */
function clearStageForAither() {
  const gone = [];
  try { roomStageHost.stopRoomStage(); } catch { /* not running */ }
  for (const slotId of [...avatarSlots.keys()]) {
    if (slotId === "slot0" || slotId === "default") continue;
    // The agent swarm's own bodies are not "the room's": growing Aither must not send them away.
    if (swarmHostInstance && swarmHostInstance.ownsSlot(slotId)) continue;
    try { removeAvatarSlot(slotId); gone.push(slotId); } catch { /* already gone */ }
  }
  return gone;
}

async function expandAvatarFromFairy({ from = null } = {}) {
  if (avatarGrowing) return { ok: false, error: "already growing" };
  // Other agents already stand on the stage: Aither joins the row instead of re-sizing the window.
  if (swarmHostInstance && swarmHostInstance.hasBodies()) {
    const joined = await swarmHostInstance.growResidentIntoStage();
    if (joined.ok) { swarmHostInstance.residentChanged("avatar"); return { ok: true, character: aitherCharacterToShow(), stage: true }; }
    return joined;
  }
  if (avatarDock && avatarDock.isDocked()) return { ok: false, error: "the avatar is docked in the browser" };
  const want = aitherCharacterToShow();
  if (!want) return { ok: false, error: "no Aither model in this desk's roster" };
  avatarGrowing = true;
  try {
    const win = createWindow();
    const cleared = clearStageForAither();
    if (cleared.length) debugLog("fairy grows: one body; sent away", cleared.join(","));
    if (getActiveCharacter() !== want) {
      if (!installCharacter(want)) return { ok: false, error: `could not put ${want} on stage` };
      debugLog("fairy grows into", want);
      win.webContents.reloadIgnoringCache();
    }
    const size = loadSavedSize();
    const point = from ? { x: Math.round(from.x + from.width / 2), y: Math.round(from.y + from.height / 2) } : screen.getCursorScreenPoint();
    const area = screen.getDisplayNearestPoint(point).workArea;
    const to = avatarGrow.targetBounds(from, size, area);
    const frames = avatarGrow.growFrames(from, to);
    try { win.setMinimumSize(1, 1); } catch { /* older electron */ }
    win.setOpacity(0);
    win.setBounds(frames[0].bounds);
    if (!win.isVisible()) win.showInactive();
    await playFrames(win, frames);
    try { win.setMinimumSize(320, 480); } catch { /* older electron */ }
    if (!win.isDestroyed()) {
      win.setBounds(to);
      win.setOpacity(1);
      win.webContents.send("desk:event", { type: "animation", animation: "GREETING", source: "fairy" });
    }
    if (tray) refreshTrayMenu();
    try { getSwarmHost().residentChanged("avatar"); } catch { /* the swarm is cosmetic */ }
    return { ok: true, character: want, bounds: to };
  } finally {
    avatarGrowing = false;
  }
}

async function collapseAvatarToFairy({ to = null } = {}) {
  if (swarmHostInstance && swarmHostInstance.hasBodies()) {
    const left = await swarmHostInstance.shrinkResidentFromStage();
    if (left.ok) swarmHostInstance.residentChanged("fairy");
    return left.ok ? { ok: true } : left;
  }
  const win = avatarWindow;
  if (!win || win.isDestroyed() || !win.isVisible()) return { ok: true };
  avatarGrowing = true;
  const body = win.getBounds();
  try {
    try { win.setMinimumSize(1, 1); } catch { /* older electron */ }
    await playFrames(win, avatarGrow.shrinkFrames(body, to));
    if (!win.isDestroyed()) {
      win.hide();
      win.setMinimumSize(320, 480);
      win.setBounds(body);   // the next grow / tray Show starts from the full size
      win.setOpacity(1);
    }
  } finally {
    avatarGrowing = false;
  }
  // The session bodies come back with the fairy (the stage re-seats whoever is talking).
  try { startRoomStage(); } catch { /* the room is optional */ }
  try { getSwarmHost().residentChanged("fairy"); } catch { /* the swarm is cosmetic */ }
  if (tray) refreshTrayMenu();
  return { ok: true };
}

// -- Aither's body: female or male (aither-body.cjs, owner 2026-11-16) -------------
// "can select male or female Aither and have it transform from fairy to full avatar".
// The choice is cast.json authors.aither.character (the row awsettings and the avatar
// catalog carry), so every desk follows it; the fairy grows into the chosen body.
const aitherBody = require("./aither-body.cjs");

function aitherBodyDir() {
  try { return app.getPath("userData"); } catch { return null; }
}

function characterRecord(name) {
  if (!name) return null;
  try {
    const parsed = JSON.parse(fs.readFileSync(path.join(ROSTER_DIR, String(name), "character.json"), "utf8"));
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

function aitherBodyFacts() {
  const assigned = getAgentAvatar(aitherBody.AGENT);
  const dir = aitherBodyDir();
  return {
    assigned,
    record: characterRecord(assigned),
    names: listCharacters(),
    pending: dir ? aitherBody.readState(dir).pending || null : null,
  };
}

/** The roster name the fairy grows into: the chosen body, else the older default. */
function aitherCharacterToShow() {
  const facts = aitherBodyFacts();
  return aitherBody.characterToShow({ ...facts, fallback: defaultAitherCharacter(facts.names) });
}

/** Tell the person's avatar catalog (every other desk, the web, the phone). `pending`
 *  is cleared only when the catalog took it, so a pull cannot undo the choice first. */
function pushAitherBody(id) {
  const body = aitherBody.bodyById(id);
  if (!body) return Promise.resolve({ ok: false, reason: "unknown body" });
  return avatarCatalogSync.pushAssignment(aitherBody.AGENT, body.character)
    .then((r) => {
      debugLog("Aither body pushed to your library", id, r.ok ? r.id : r.reason);
      if (!r.ok) return r;
      const dir = aitherBodyDir();
      const state = dir ? aitherBody.readState(dir) : {};
      // A newer choice was made while this one was on its way: leave that one alone.
      if (state.pending && state.pending !== id) return r;
      setAgentAvatar(aitherBody.AGENT, r.name || body.character);
      if (dir && state.pending) {
        delete state.pending;
        aitherBody.writeState(dir, state);
      }
      if (tray) refreshTrayMenu();
      return r;
    })
    .catch((error) => {
      debugLog("Aither body push failed", id, String((error && error.message) || error));
      return { ok: false, reason: String((error && error.message) || error) };
    });
}

/** Choose Aither's body. The body on screen changes with it when it IS Aither. */
function setAitherBody(id) {
  const body = aitherBody.bodyById(id);
  if (!body) return { ok: false, error: `unknown Aither body ${id}` };
  if (!kidDesk.allowCharacterChange(kidDeskMode())) return { ok: false, error: "this desk does not change characters" };
  if (!listCharacters().includes(body.character)) return { ok: false, error: `${body.label} is not on this desk` };
  if (!setAgentAvatar(aitherBody.AGENT, body.character)) return { ok: false, error: "the choice could not be saved" };
  const dir = aitherBodyDir();
  if (dir) aitherBody.writeState(dir, { ...aitherBody.readState(dir), pending: body.id });
  const active = getActiveCharacter();
  const grown = (() => { try { return orbWindow.expanded(); } catch { return false; } })();
  if (active !== body.character && (grown || aitherBody.bodyOfCharacter(active, characterRecord(active)))) {
    if (installCharacter(body.character) && avatarWindow && !avatarWindow.isDestroyed()) {
      avatarWindow.webContents.reloadIgnoringCache();
    }
  }
  debugLog("Aither body chosen", body.id, body.character);
  if (tray) refreshTrayMenu();
  void pushAitherBody(body.id);
  return { ok: true, body: body.id, character: body.character };
}

/** Boot: move an old Aither row to the default body ONCE, and re-send a choice the
 *  catalog never got (aither-body.cjs planMigration / pending). */
function startAitherBody() {
  const dir = aitherBodyDir();
  if (!dir) return;
  try {
    const state = aitherBody.readState(dir);
    const plan = aitherBody.planMigration({ ...aitherBodyFacts(), state });
    if (plan) {
      const next = { ...state, migratedAt: new Date().toISOString() };
      if (plan.to && setAgentAvatar(aitherBody.AGENT, plan.to)) {
        if (plan.from) next.from = plan.from;
        next.pending = plan.body;
        debugLog("Aither's avatar moved to the default body", plan.from || "(none)", "->", plan.to);
      }
      aitherBody.writeState(dir, next);
    }
    const pending = aitherBody.readState(dir).pending;
    if (pending) void pushAitherBody(pending);
  } catch (error) {
    debugLog("Aither body start failed", String((error && error.message) || error));
  }
}

/** Why the fairy must not interrupt right now, or "" (fairy-attention quiet). The
 *  full-screen check is the fairy's own (spirit-probe quiet op), run only when a
 *  nudge is actually due. */
function fairyQuietReason() {
  try {
    if (kidDeskMode().enabled) return "kid mode";
    // On native awnix Linux (AWDESK_DISABLE_CARD_TOASTS=1), aither-desktop sets
    // cast.json overlay.doNotDisturb=true solely to silence the legacy web overlay
    // while awnix-fairy-voice owns notifications — never mark the single fairy PAUSED.
    if (overlaySettings().doNotDisturb && !cardToast.isCardToastDisabled()) return "Do not disturb";
    if (nowModeActive()) return "NOW mode";
    if (require("./game-posture.cjs").hostIsGaming()) return "game on";
  } catch { /* an unreadable setting is not a reason to go silent */ }
  return "";
}

/** The fairy carries the decision queue (decisions only -- reports stay on the badge). */
function feedFairyCards() {
  try {
    orbWindow.setAttentionCards(decisionCards.partitionCards(openDecisions, { ended: endedIdSet(openDecisions) }).decisions, openDecisions);
  } catch { /* the fairy is not up yet; the next change feeds it */ }
}

function syncNeedsYouChip() {
  feedFairyCards();
  // When the Encasing Shell Top Bar is active, its built-in red inbox badge owns attention
  // counts — never float the duplicate red "Needs you" banner over the Top Bar or windows.
  const shellOwnsBadge = Boolean(encasingShell && typeof encasingShell.isActive === "function" && encasingShell.isActive());
  // The fairy cluster carries needs-you cards in either companion mode (2026-11-16);
  // the separate needs-you chip is only for a desk whose cluster is off.
  if (shellOwnsBadge || companionMode() === "fairy" || (() => { try { return orbWindow.carriesCards(); } catch { return false; } })()) {
    try {
      const first = needsYou[0];
      orbWindow.setAttention(needsYou.length, first && (first.title || first.why || null));
    } catch { /* the fairy is not up yet */ }
    if (needsYouChip) void needsYouChip.sync(needsYou, { hidden: true });
    return;
  }
  if (!needsYouChip) {
    needsYouChip = needsYouLib.createChip({
      BrowserWindow,
      screen,
      onOpen: (id) => openInbox(id),
      log: debugLog,
    });
  }
  // Do not disturb hides it; .popup-off does NOT (it never takes focus).
  void needsYouChip.sync(needsYou, { hidden: overlaySettings().doNotDisturb || nowModeActive() });
}

/** "Later" on a needs-you card: off the strip for 4 h, still open everywhere. */
function snoozeNeedsYou(id) {
  if (typeof id !== "string" || !openDecisions.some((c) => c.id === id)) return false;
  needsYouLib.snooze(needsYouSnoozeDir(), id);
  needsYou = computeNeedsYou();
  refreshTrayMenu();
  refreshNotificationBadges();
  syncNeedsYouChip();
  sendDeckState();
  return true;
}

/** Speak the needs-you lead. Honors the mic mute (a muted desk stays silent). */
function speakNeedsYou(actionable, isBacklog) {
  if (micMuted()) return false;
  const line = needsYouLib.voiceLine(needsYou, actionable, isBacklog);
  needsYouSpokenAt = Date.now();
  try { void speakAloud(line, "nova", undefined, "slot0", "service:awdesk-decisions"); } catch { /* best-effort */ }
  return true;
}

/** The P0 announcement ledger: once per card id, across restarts (desk userData). */
let p0ClaimsStore = null;
function p0ClaimStore() {
  if (!p0ClaimsStore) p0ClaimsStore = needsYouLib.createP0Claims({ dir: needsYouSnoozeDir() });
  return p0ClaimsStore;
}

/**
 * The actionable toast for a P0. `held-toast.cjs` (A1's toast plane, already on this
 * branch) exports `createToaster`, not a per-card `showCardToast`; main.cjs holds the
 * one `toaster` instance above, so the escalation raises THAT path with a click that
 * opens the card. Do-not-disturb and NOW mode still win -- a notice is not a reason to
 * break the owner's quiet switch (the same rule announceDecisions applies).
 */
function p0ToastAvailable() {
  try {
    if (cardToast.isCardToastDisabled()) return false;
    if (overlaySettings().doNotDisturb || nowModeActive()) return false;
  } catch { /* an unreadable setting is not a reason to go silent */ }
  return typeof toaster.show === "function";
}

function raiseP0Toast(card) {
  if (!p0ToastAvailable()) return false;
  try {
    toaster.show({
      title: "Aither needs you now",
      body: needsYouLib.p0Line(card, 120),
      onClick: () => openInbox(card.id),
    });
    return true;
  } catch (error) {
    debugLog("P0 toast failed", error?.message || error);
    return false;
  }
}

/**
 * A5 -- "Aither yells": the ONE announcement class that may interrupt.
 *
 *   - the caption always shows, muted or not (the ask is never hidden by a mute);
 *   - the line is spoken at most ONCE per card id (p0ClaimStore), preempting the
 *     playing line once (speech-arbiter.cjs `preempt`);
 *   - when the room is globally muted (cast.json `voice.muted`, or the mic mute) there
 *     is NO audio: the owner's mute stands, the caption and the A1 toast path carry it.
 *
 * Returns true when THIS call claimed the card (i.e. it announced).
 */
function announceP0(card) {
  if (!card || !card.id || !needsYouLib.isP0(card)) return false;
  if (!p0ClaimStore().claim(card.id)) return false;
  const muted = voiceAllMuted() || micMuted();
  const hasToast = p0ToastAvailable();
  const plan = needsYouLib.p0AnnouncementPlan({ card, muted, hasToast });
  if (!plan.caption) return false;
  if (!plan.speak) {
    // Silent desk: the words are the whole announcement. `muted` paces the caption by
    // reading speed because there is no audio to time against (sendBubble's own rule).
    try { sendBubble("slot0", needsYouLib.p0Line(card), { muted: true, card }); } catch { /* cosmetic */ }
  }
  if (plan.toast) raiseP0Toast(card);
  if (plan.speak) {
    // The caption for a spoken line is sent by speakAloudNow, after synthesis: sending
    // one here as well would show the same ask twice.
    try {
      void speakAloud(needsYouLib.p0Line(card), "nova", undefined, "slot0", "service:awdesk-decisions", null, { preempt: true });
    } catch { /* best-effort */ }
  }
  return true;
}

/**
 * AitherOS/scripts/secret_prompt.py — the ONE masked door that writes a
 * credential to the vault and closes the card. Same resolution convention the
 * desk's other scripts use (fleet-control.cjs): an env override first, then a
 * walk up from the app tree so a checkout that carries the script needs no env
 * var, then the absolute path that matches the rest of this file's defaults.
 * Copies without DESK_DOOR_PROTOCOL >= 2 are skipped (secret-prompt-path.cjs).
 */
function secretPromptScript() {
  return require("./secret-prompt-path.cjs").resolveSecretPromptScript({ startDir: __dirname });
}

/**
 * Store a credential the owner typed into a desk card row.
 *
 * The value's whole journey: renderer -> this handler -> the child's stdin ->
 * the vault. It is NEVER an argv element (the process table is world-readable),
 * never an env var, never a log line, never a deck-state field, and it is not
 * kept in this process after the write settles — `value` is one local that dies
 * with the call. Which key it lands under is resolved HERE from main's own view
 * of the open card, never from the renderer: a compromised page must not be
 * able to redirect a typed secret to a name of its choosing.
 */
function storeSecretViaAdk(secretName, value) {
  return new Promise((resolve) => {
    if (!secretName || !/^[A-Za-z0-9_.@:-]{3,120}$/.test(secretName)) {
      return resolve({ ok: false, error: "invalid secret name" });
    }
    const { spawn } = require("node:child_process");
    const bin = process.platform === "win32" ? "adk.exe" : "adk";
    let child;
    try {
      child = spawn(bin, ["secret", "set", secretName, "--stdin"], {
        stdio: ["pipe", "pipe", "pipe"],
        windowsHide: true,
      });
    } catch (err) {
      return resolve({ ok: false, error: err && err.message ? err.message : "adk not available" });
    }
    let stderr = "";
    const timer = setTimeout(() => {
      try { child.kill(); } catch { /* ignore */ }
      resolve({ ok: false, error: "adk secret set timed out" });
    }, 20_000);
    child.stderr.on("data", (d) => { stderr += String(d || ""); });
    child.on("error", (err) => {
      clearTimeout(timer);
      resolve({ ok: false, error: err && err.message ? err.message : "adk spawn failed" });
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      if (code === 0) return resolve({ ok: true });
      const clean = stderr.split(value).join("[redacted]").trim().slice(0, 180);
      resolve({ ok: false, error: clean || `adk secret set exited ${code}` });
    });
    try {
      child.stdin.write(String(value) + "\n");
      child.stdin.end();
    } catch { /* ignore */ }
  });
}

function resolveAitherSecretScript() {
  const override = String(
    process.env.AWDESK_AITHER_SECRET_SCRIPT || process.env.AITHER_SECRET_TOOL || "",
  ).trim();
  if (override && fs.existsSync(override)) return override;
  return "";
}

function storeSecretViaPlatformVault(secretName, value) {
  return new Promise((resolve) => {
    if (!secretName || !/^[A-Za-z0-9_.@:-]{3,120}$/.test(secretName)) {
      return resolve({ ok: false, error: "invalid secret name" });
    }
    const script = resolveAitherSecretScript();
    if (!script) {
      return resolve({ ok: false, error: "platform secret vault helper not configured (set AITHER_SECRET_TOOL)" });
    }
    const { spawn } = require("node:child_process");
    let python = "python";
    try {
      python = require("./command-agent.cjs").resolveBin("python", "AWDESK_PYTHON_BIN");
    } catch { /* default python */ }
    let child;
    try {
      child = spawn(python, [script, secretName, "--set-from-file", "-", "--description", "Stored via AitherDesktop card"], {
        stdio: ["pipe", "pipe", "pipe"],
        windowsHide: true,
      });
    } catch (err) {
      return resolve({ ok: false, error: err && err.message ? err.message : "python spawn failed" });
    }
    let out = "";
    let errText = "";
    const timer = setTimeout(() => {
      try { child.kill(); } catch { /* ignore */ }
      resolve({ ok: false, error: "AitherSecrets platform sync timed out" });
    }, 30_000);
    child.stdout.on("data", (d) => { out += String(d || ""); });
    child.stderr.on("data", (d) => { errText += String(d || ""); });
    child.stdin.on("error", () => { /* reported via close/error */ });
    child.on("error", (err) => {
      clearTimeout(timer);
      resolve({ ok: false, error: err && err.message ? err.message : "secret vault helper spawn failed" });
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      if (code === 0) return resolve({ ok: true, target: "aither-secrets" });
      const raw = (errText || out).split(value).join("[redacted]").trim().slice(0, 180);
      resolve({ ok: false, error: raw || `secret vault helper exited ${code}` });
    });
    try {
      child.stdin.write(String(value));
      child.stdin.end();
    } catch { /* ignore */ }
  });
}

async function storeSecretEverywhere(secretName, value) {
  const [adkRes, vaultRes] = await Promise.all([
    storeSecretViaAdk(secretName, value).catch((e) => ({ ok: false, error: String(e?.message || e) })),
    storeSecretViaPlatformVault(secretName, value).catch((e) => ({ ok: false, error: String(e?.message || e) })),
  ]);
  if (vaultRes && vaultRes.ok) {
    return { ok: true, syncedPlatform: true, syncedLocal: Boolean(adkRes && adkRes.ok) };
  }
  if (adkRes && adkRes.ok) {
    return {
      ok: true,
      syncedPlatform: false,
      syncedLocal: true,
      warning: (vaultRes && vaultRes.error) || "platform AitherSecrets sync unavailable",
    };
  }
  return {
    ok: false,
    error: (vaultRes && vaultRes.error) || (adkRes && adkRes.error) || "secret store failed",
  };
}

async function storeFairyCardCredential(id, value, secretName) {
  if (typeof value !== "string" || value.length === 0) return { ok: false, error: "nothing entered" };
  const card = (openDecisions || []).find((c) => c && c.id === id);
  if (card && String(card.kind || "").toLowerCase() === "credential") {
    const res = await storeCardCredential(id, value);
    if (res && res.ok) return res;
    if (secretName) {
      const fb = await storeSecretEverywhere(secretName, value);
      if (fb && fb.ok) {
        try { await decisionCards.cancelCard(id, `stored ${secretName} via AitherSecrets`); } catch { /* best-effort */ }
        return fb;
      }
    }
    return res || { ok: false, error: "credential store failed" };
  }
  if (!secretName) return { ok: false, error: "no vault secret name on this card" };
  const stored = await storeSecretEverywhere(secretName, value);
  if (!stored || !stored.ok) return stored;
  // Clear or retry the escalation card now that the secret is stored in AitherSecrets.
  if (card && Array.isArray(card.options)) {
    const retryOpt = card.options.find((o) => o && (o.key === "retry" || o.key === "mine"));
    if (retryOpt) {
      try { await answerDeckCard(id, retryOpt.key, `stored ${secretName} in AitherSecrets`); } catch { /* best-effort */ }
    }
  }
  return stored;
}

function storeCardCredential(id, value) {
  if (typeof id !== "string" || !/^d-[a-z0-9]{4,12}$/.test(id)) {
    return { ok: false, error: "not a card id" };
  }
  if (typeof value !== "string" || value.length === 0) {
    return { ok: false, error: "nothing entered" };
  }
  const card = (openDecisions || []).find((c) => c && c.id === id);
  if (!card) return { ok: false, error: "that card is not open any more — reopen the Inbox" };
  if (String(card.kind || "").toLowerCase() !== "credential") {
    return { ok: false, error: "not a credential card" };
  }
  // card-credential.cjs: spawn the door with the value on stdin, then re-read
  // the CARD — exit 0 alone is never success (2026-10-15: a stale door exited 0
  // with the card still open). One JSONL line per attempt, never the value.
  const { spawn } = require("node:child_process");
  return require("./card-credential.cjs").storeCredential({
    card,
    value,
    resolveScript: secretPromptScript,
    python: require("./command-agent.cjs").resolveBin("python", "AWDESK_PYTHON_BIN"),
    spawnFn: spawn,
  });
}


/** Toggleable "invisible glass" boundary: a dashed edge + faint tint so the
 *  avatar window's borders are visible while arranging it (owner 2026-08-25).
 *  Persisted per-window; restored on every renderer load by ensureRendererLoadHook. */
function toggleWindowOutline() {
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  void avatarWindow.webContents.executeJavaScript(
    "(() => {"
    + "const KEY = 'desk.window-outline';"
    + "const on = localStorage.getItem(KEY) !== '1';"
    + "localStorage.setItem(KEY, on ? '1' : '0');"
    + "document.getElementById('desk-window-outline')?.remove();"
    + "if (on) {"
    + "const d = document.createElement('div');"
    + "d.id = 'desk-window-outline';"
    + "d.style.cssText = 'position:fixed;inset:0;border:2px dashed"
    + " rgba(120,160,255,.5);pointer-events:none;z-index:9999;"
    + "background:rgba(120,160,255,.06);box-sizing:border-box;"
    + "border-radius:10px;';"
    + "document.body.appendChild(d);"
    + "}"
    + "return on;"
    + "})();")
    .catch(() => {});
}

/** Drop the persisted per-slot transforms (every invisible-avatar artifact of
 *  2026-08-25 lived in that key — and the 2026-09-13 floating hair was its
 *  SCALE, since fixed in applySpringScale) and reload the avatar window, which
 *  re-frames with the default placement. Owner: "need like a reset button". */
function resetAvatarLayout() {
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  void avatarWindow.webContents
    .executeJavaScript("localStorage.removeItem('desk.avatar-layout.v1'); true;")
    .finally(() => avatarWindow.reloadIgnoringCache());
}

/** Every place Windows reserves for a count, from ONE number: the tray icon
 *  (a drawn disc — the notification area), the console's taskbar button
 *  (overlay icon) and its Inbox tab, and the tooltip. Native toasts stay
 *  removed (owner decision 2026-08-31); a badge is a fact, a toast is noise. */
let trayBaseIcon = null;
function badgedImage(base, count, key = false) {
  const { width, height } = base.getSize();
  const bmp = Buffer.from(base.toBitmap());
  // The house posture dot, top-left (the count owns bottom-right); owner desk only.
  if (latestHouse && !deskPostureState.customer) housePosture.drawPostureDot(bmp, width, height, latestHouse.word);
  drawBadge(bmp, width, height, count, { diameter: Math.round(Math.min(width, height) * 0.6), key });
  return nativeImage.createFromBitmap(bmp, { width, height });
}
function refreshNotificationBadges(cards = openDecisions) {
  const waiting = inboxCounts(cards).waiting;
  // A red KEY instead of the numeral while a secret / blocked session waits.
  const key = needsYou.length > 0;
  const houseLine = deskPostureState.customer ? "" : housePosture.houseTooltipLine(latestHouse);
  const inkNow = require("./ink-window.cjs").status();
  const tooltip = deskTenant.decorateTitle(badgeTooltip(waiting, cards.length, needsYou), deskTenant.currentTenant())
    + (houseLine ? ` · ${houseLine}` : "")
    + (inkNow.active ? " · Drawing on screen (Esc to stop)" : "");
  if (tray) {
    tray.setToolTip(tooltip);
    // The macOS menu bar has room for the word itself.
    if (process.platform === "darwin" && houseLine) tray.setTitle(` ${latestHouse.label}`);
    if (trayBaseIcon) tray.setImage(badgedImage(trayBaseIcon, waiting, key));
  }
  const inboxBadge = {
    count: waiting,
    image: waiting > 0 || key
      ? nativeImage.createFromBitmap(badgeBitmap(waiting, 16, { key }), { width: 16, height: 16 })
      : null,
    tooltip,
  };
  // Both console hosts: the legacy window, and the browser's pinned Inbox tab.
  setConsoleInboxBadge(inboxBadge);
  browserWindow.setInboxBadge(inboxBadge);
  // The dock (macOS) and Unity launcher draw their own numeral; on Windows the
  // overlay above IS the taskbar badge, and setBadgeCount would fight it.
  if (process.platform !== "win32") app.setBadgeCount?.(waiting);
}

/** If the gate closed (or the AUDIENCE narrowed) while a hidden character was ON SCREEN, swap it off.
 *
 *  Filtering the menus is not enough: the avatar is a persistent always-on-top
 *  window, so a character installed while the gate was open keeps rendering
 *  after it closes. Runs at startup, whenever the tray menu is rebuilt, and on every
 *  audience change (profile, safe mode, a share starting or ending).
 *
 *  Owner 2026-11-17: the swap is to HIS stand-in (gallery.standIn, an everyone-rated body he
 *  chose), never "the first visible character" -- that was a pick. No stand-in: the body goes
 *  and the fairy stays. The body he had is remembered and comes back when the audience allows. */
const AUDIENCE_SWAP_FILE = () => path.join(app.getPath("userData"), "audience-swap.json");
function readAudienceSwap() {
  try { return JSON.parse(fs.readFileSync(AUDIENCE_SWAP_FILE(), "utf8")) || {}; } catch { return {}; }
}
function writeAudienceSwap(value) {
  try { fs.writeFileSync(AUDIENCE_SWAP_FILE(), JSON.stringify(value || {})); } catch { /* a lost note only costs a manual switch back */ }
}
/** cast.json for the gallery: the raw rows, or -- when the file cannot be read -- the last good
 *  config with SAFE MODE forced on (review of #122: an unreadable file never widens the audience). */
function galleryCastRaw() {
  const cast = require("./cast-config.cjs");
  const loaded = cast.load({});
  if (loaded.error) {
    const snap = loaded.snapshot || {};
    return { ...snap, gallery: { ...(snap.gallery || {}), safeMode: true } };
  }
  try {
    return JSON.parse(fs.readFileSync(cast.CAST_FILE(), "utf8")) || {};
  } catch {
    return {};
  }
}
function enforceActiveCharacterRating() {
  const active = getActiveCharacter();
  const swap = readAudienceSwap();
  if (active && isHidden(active)) {
    const g = require("./avatar-gallery.cjs").readGallery(galleryCastRaw());
    const standIn = g.standIn && listCharacters().includes(g.standIn) && !isHidden(g.standIn) ? g.standIn : null;
    if (!swap.from) writeAudienceSwap({ from: active, at: new Date().toISOString() });
    if (!standIn) {
      // Only act when the body is actually ON SCREEN. refreshTrayMenu() calls THIS
      // function and hideOverlay() calls refreshTrayMenu(), so an unconditional hide
      // was an infinite async loop: measured 2026-11-20, 17 "hiding the body" log lines
      // a second, main +60 MB/min, the desk gone within minutes with no crash report.
      if (avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()) {
        debugLog("audience: the resident body is not for this audience and no stand-in is chosen; hiding the body");
        void hideOverlay({ byOwner: false });   // automatic: never the owner's sticky hide
      }
      return true;
    }
    debugLog("audience: swapping the resident to the stand-in", standIn);
    installCharacter(standIn);
    if (avatarWindow && !avatarWindow.isDestroyed()) avatarWindow.webContents.reloadIgnoringCache();
    return true;
  }
  // The audience widened again: put back the body he had.
  if (swap.from && swap.from !== active && listCharacters().includes(swap.from) && !isHidden(swap.from)) {
    writeAudienceSwap({});
    debugLog("audience: restoring the resident body", swap.from);
    installCharacter(swap.from);
    if (avatarWindow && !avatarWindow.isDestroyed()) avatarWindow.webContents.reloadIgnoringCache();
    return true;
  }
  if (swap.from && swap.from === active) writeAudienceSwap({});
  return false;
}

// -- the rogues gallery (owner 2026-11-17) ----------------------------------------
// avatar-gallery.cjs owns the rules, gallery-host.cjs the page contract; this is the wiring:
// the audience is re-enforced on screen after every change, safe mode has a key, a screen
// share/stream turns safe mode on by itself, rotation follows HIS sets, and VRoid Studio exports
// land in the gallery unassigned and unrated.
let galleryWindow = null;
const galleryVroidSeen = new Map();
let gallerySharing = [];
let galleryShareWatch = null;
let galleryStudioWatch = null;

/** Every body on screen that the audience now hides goes: a swarm body back to its fairy, any
 *  other slot removed, the resident swapped to his stand-in (or hidden). */
function enforceAudience() {
  try { require("./content-rating.cjs").invalidateGate(); } catch { /* the next read is fresh anyway */ }
  enforceActiveCharacterRating();
  const swarmBodies = new Map();
  try {
    for (const b of (swarmHostInstance ? swarmHostInstance.state().bodies : []) || []) swarmBodies.set(b.slotId, b.agent);
  } catch { /* no swarm */ }
  for (const [slotId, info] of [...avatarSlots]) {
    if (!info || !info.name || !isHidden(info.name)) continue;
    const agent = swarmBodies.get(slotId);
    debugLog("audience: taking a body off screen", slotId, agent || "");
    if (agent && swarmHostInstance) void swarmHostInstance.setAgentForm(agent, "fairy");
    else removeAvatarSlot(slotId);
  }
  // A body pulled out into its own window is on screen too.
  for (const [slotId, name] of [...detachedBodies]) {
    const open = listDetachedWindows().some((w) => w.slotId === slotId);
    if (!open) { detachedBodies.delete(slotId); continue; }
    if (!isHidden(name)) continue;
    debugLog("audience: closing a detached body", slotId);
    require("./detached-avatar-window.cjs").closeDetachedAvatar(slotId);
    detachedBodies.delete(slotId);
  }
}

/** The desk-start re-derive pass over characters/ (rating-resolve.cjs). Never throws. */
function rederiveRatingsAtStart() {
  try {
    const changed = require("./rating-resolve.cjs").rederiveRoster(ROSTER_DIR);
    for (const row of changed) {
      debugLog("rating", `${row.name}: ${row.before} -> ${row.rating} (${row.rating_source}${row.signal ? `: ${row.signal}` : ""})`);
    }
    if (changed.length) require("./content-rating.cjs").invalidateGate();
  } catch (error) {
    debugLog("rating re-derive failed", error && error.message);
  }
}

function galleryBroadcast(extra = {}) {
  const event = { type: "gallery-changed", ...extra };
  for (const win of BrowserWindow.getAllWindows()) {
    if (!win.isDestroyed()) win.webContents.send("desk:event", event);
  }
}

/** After a gallery change. Rotation moves only when the AUDIENCE changed (a body on a row may no
 *  longer be allowed) -- never after his own assign (review of #122: it undid it at once). */
function galleryChanged(reason = "edit") {
  if (reason === "audience") galleryRotationTick();
  enforceAudience();
  galleryBroadcast();
  refreshTrayMenu();
}

function gallerySafeMode() {
  try { return require("./avatar-gallery.cjs").readGallery(galleryCastRaw()).safeMode; } catch { return true; }
}

/** The panic switch: ON is instant and unconditional; OFF is the same key again. */
function toggleGallerySafeMode(on = !gallerySafeMode()) {
  const r = require("./cast-config.cjs").write(require("./avatar-gallery.cjs").safeModeMutation(on));
  debugLog("safe mode", on ? "ON" : "off", r && r.ok ? "" : (r && r.error) || "");
  galleryChanged("audience");
  return on;
}

/** His rotation sets, applied: today's pick from each set (dated, never random), only among
 *  bodies installed and allowed for the audience now. */
function galleryRotationTick() {
  try {
    // A cast.json that cannot be read is never rewritten from a rotation plan (re-review of #122:
    // cast.write would start from an empty draft and replace the whole file).
    if (require("./cast-config.cjs").load({}).error) return;
    const gallery = require("./avatar-gallery.cjs");
    const cast = require("./cast-config.cjs");
    const names = new Set(listCharacters());
    const plan = gallery.planRotation(galleryCastRaw(), { allowed: (n) => names.has(n) && !isHidden(n) });
    if (!plan.length) return;
    cast.write((draft) => {
      for (const step of plan) gallery.rotationStepMutation(step)(draft);
      return draft;
    });
    debugLog("rotation", plan.filter((s) => s.changed).map((s) => `${s.persona}=${s.name}`).join(", ") || "(period recorded)");
  } catch (error) {
    debugLog("rotation failed", error && error.message);
  }
}

function galleryDeps() {
  const rating = require("./content-rating.cjs");
  const roster = require("./character-roster.cjs");
  const cast = require("./cast-config.cjs");
  const studio = require("./vroid-studio.cjs");
  return {
    rosterDir: ROSTER_DIR,
    proposalsDir: path.dirname(cast.CAST_FILE()),
    allNames: () => kidDesk.gateRoster(kidDeskMode(), roster.listAllCharacters()),
    ratingOf: (name) => rating.getRating(name),
    isHidden: (name) => isHidden(name),
    castRaw: () => galleryCastRaw(),
    rosterAgents: () => {
      try { return Object.keys(cast.loadRosterPresence()); } catch { return []; }
    },
    autoSafe: () => rating.getAutoSafe(),
    sharing: () => gallerySharing,
    shareStatus: () => (galleryShareWatch ? galleryShareWatch.status() : "off"),
    studio: () => studio.detect(),
    hasThumb: (name) => fs.existsSync(characterThumbPath(name)),
    writeCast: (mutation) => cast.write(mutation),
    setRating: (name, value) => rating.setRating(name, value, "owner"),
    onChanged: (reason) => galleryChanged(reason),
    modelUrl: (name) => characterModelUrl(name),
    vroidBrowse: (source, keyword, cursor) => marketClient.vroidBrowse(source, keyword, cursor),
    // The gallery's OWN seen-map, fed only the models the audience may see (review of #123:
    // the Deck's map installs with apply, and it must never learn a hidden model from here).
    rememberVroid: (models) => {
      for (const model of models) galleryVroidSeen.set(model.id, model);
      while (galleryVroidSeen.size > 500) galleryVroidSeen.delete(galleryVroidSeen.keys().next().value);
    },
    vroidRosterName: (id) => avatarLibrarySync.vroidRosterName(id) || "",
    vroidInstall: async (id) => {
      const model = galleryVroidSeen.get(id);
      if (!model) return { ok: false, error: "browse VRoid Hub again, then choose the model" };
      const tier = require("./vroid-link.cjs").tierOfModel(model);
      const g = require("./avatar-gallery.cjs");
      const cap = g.audienceCap(g.readGallery(galleryCastRaw()), { autoSafe: rating.getAutoSafe() });
      if (!g.tierAllowed(tier, cap)) return { ok: false, error: "not available on this profile" };
      // The same rule every installed body answers to (mirror gate + AitherSafety + ceiling).
      if (rating.ratingHiddenReason(require("./vroid-link.cjs").ratingOfModel(model))) {
        return { ok: false, error: "not available on this profile" };
      }
      // Downloaded, never worn: `apply` is a no-op, so it lands in My avatars UNASSIGNED.
      const r = await avatarLibrarySync.installVroidModel(model, { apply: () => false });
      if (r.ok) galleryBroadcast();
      return r.ok ? { ok: true, name: r.name, installed: r.installed } : { ok: false, error: r.reason || "not downloaded" };
    },
    vroidLink: async () => require("./vroid-link.cjs").startLink({
      storeRequest: marketClient.storeRequest,
      openExternal: (url) => void shell.openExternal(url),
      onLinked: (res) => { debugLog("VRoid Hub link", res.ok ? "linked" : res.reason); galleryBroadcast(); },
    }),
    vroidLinkPaste: async (url) => require("./vroid-link.cjs").finishPasted(url, { storeRequest: marketClient.storeRequest }),
    launchStudio: () => {
      const r = studio.launch();
      if (!r.ok && !r.installed) void shell.openExternal(r.downloadUrl);
      if (r.ok) startStudioExportWatch();
      return r;
    },
  };
}

/** Is this IPC from the gallery page? Its frame URL carries gallery=1 on the desk's own renderer
 *  (file:// dist, the loopback dev server, or the browser's aither://gallery tab), and it is
 *  not the avatar window. */
function isGallerySender(event) {
  // Re-review of #122: a frame URL alone can be forged (history.pushState adds gallery=1), so
  // the sender is identified by WHO it is: the gallery window itself, or the browser's
  // aither://gallery/ tab (a host no other page can push itself onto).
  try {
    if (galleryWindow && !galleryWindow.isDestroyed() && event.sender === galleryWindow.webContents) return true;
    const raw = (event.senderFrame && event.senderFrame.url) || event.sender.getURL();
    const u = new URL(raw);
    return u.protocol === "aither:" && u.hostname === "gallery";
  } catch {
    return false;
  }
}

function createGalleryWindow(param = null) {
  if (galleryWindow && !galleryWindow.isDestroyed()) {
    if (param) galleryWindow.webContents.send("desk:event", { type: "gallery-focus", param });
    galleryWindow.show();
    galleryWindow.focus();
    return galleryWindow;
  }
  const workArea = screen.getPrimaryDisplay().workArea;
  const width = Math.min(1240, workArea.width - 80);
  const height = Math.min(820, workArea.height - 80);
  galleryWindow = new BrowserWindow({
    x: workArea.x + Math.round((workArea.width - width) / 2),
    y: workArea.y + Math.round((workArea.height - height) / 2),
    width,
    height,
    minWidth: 760,
    minHeight: 520,
    show: false,
    backgroundColor: "#101218",
    autoHideMenuBar: true,
    title: `${PRODUCT_NAME} - Avatar gallery`,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  galleryWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  const url = rendererUrl() + (rendererUrl().includes("?") ? "&" : "?") + "gallery=1"
    + (param ? `&focus=${encodeURIComponent(String(param))}` : "");
  galleryWindow.webContents.on("will-navigate", (event, targetUrl) => {
    if (!isAllowedRendererNavigation(targetUrl, url)) event.preventDefault();
  });
  galleryWindow.once("ready-to-show", () => {
    galleryWindow.show();
    galleryWindow.focus();
  });
  galleryWindow.on("closed", () => { galleryWindow = null; });
  void galleryWindow.loadURL(url);
  return galleryWindow;
}

/** VRoid Studio exports, watched only for a while after "Create new" launched it (review of
 *  #122: an always-on watch imported every .vrm that landed in Downloads/Desktop/Documents). */
const STUDIO_WATCH_MS = 3 * 60 * 60 * 1000;
let galleryStudioTimer = null;
function startStudioExportWatch() {
  if (!galleryStudioWatch) {
    const studio = require("./vroid-studio.cjs");
    galleryStudioWatch = studio.watchExports({
      onFile: (file) => {
        const r = studio.importVrm(file, { rosterDir: ROSTER_DIR });
        debugLog("VRoid export imported", file, r.ok ? r.name : r.reason);
        if (!r.ok) return;
        // Unrated = mature: on a profile that may see it, the gallery opens on it to ask the
        // rating; on a narrower one nothing names it.
        const visible = !isHidden(r.name);
        galleryBroadcast(visible ? { imported: r.name } : {});
        if (visible) createGalleryWindow(`rate:${r.name}`);
      },
    });
  }
  if (galleryStudioTimer) clearTimeout(galleryStudioTimer);
  galleryStudioTimer = setTimeout(() => {
    if (galleryStudioWatch) galleryStudioWatch.stop();
    galleryStudioWatch = null;
    galleryStudioTimer = null;
  }, STUDIO_WATCH_MS);
  if (typeof galleryStudioTimer.unref === "function") galleryStudioTimer.unref();
}

/** A screen share or stream is safe mode, by itself, for as long as it runs. */
function startGalleryWatches() {
  if (kidDeskMode().enabled) return;
  const gallery = require("./avatar-gallery.cjs");
  const rating = require("./content-rating.cjs");
  // Always watched; `autoSafeOnShare: false` in cast.json is read on every change, not only at boot.
  if (!galleryShareWatch) {
    galleryShareWatch = require("./share-detect.cjs").createShareWatch({
      onChange: (labels) => {
        gallerySharing = labels;
        const wanted = gallery.readGallery(galleryCastRaw()).autoSafeOnShare;
        const was = rating.getAutoSafe();
        rating.setAutoSafe(wanted && labels.length > 0);
        if (was !== rating.getAutoSafe()) {
          debugLog("audience: auto safe mode", rating.getAutoSafe() ? `ON (${labels.join(", ")})` : "off");
          galleryChanged("audience");
        }
      },
      onStatus: (status) => {
        debugLog("share watch", status);
        galleryBroadcast();
      },
    });
    galleryShareWatch.start();
  }
  galleryRotationTick();
  const hourly = setInterval(galleryRotationTick, 60 * 60 * 1000);
  if (typeof hourly.unref === "function") hourly.unref();
}

/** May an agent tool (MCP set_character / spawn_avatar) put `name` on screen? Only when the owner
 *  already chose that body for someone (cast.json rows, or his Aither female/male choice). Any
 *  other body is refused: agents propose bodies, the owner applies them (owner P0 2026-11-17). */
function agentMayShow(name) {
  const wanted = String(name || "").trim();
  if (!wanted) return false;
  try {
    const cast = require("./cast-config.cjs");
    if (cast.ownerBodies(cast.load({}).snapshot).has(wanted)) return true;
  } catch {
    return false;
  }
  return wanted === aitherCharacterToShow();
}

/** Switch to a roster character and hot-reload the renderer (no app restart). */
function applyCharacter(name) {
  if (!installCharacter(name)) return false;
  debugLog("character switched", name);
  if (avatarWindow && !avatarWindow.isDestroyed()) {
    avatarWindow.webContents.reloadIgnoringCache();
  }
  refreshTrayMenu();
  showOverlay();
  return true;
}

/** Add a spawned avatar slot to the scene WITHOUT reloading. Slot "slot0" and
 *  variants of the default slot ID are reserved and refused. `agent`, when given,
 *  records which roster agent this slot represents (for the Remove Avatar label and
 *  future dialogue/arbitration routing) — it does not change which character renders.
 *  `place` (U28), when given, is cast.json's resolved {position,scale,yaw} for
 *  this actor (see stagePlacement.ts's authoredTransform, U09) — sent as ONE
 *  place-avatar event right after spawn, never a reload. `physics`, likewise,
 *  is the resolved cast.json physics block for this actor -- one tune-avatar
 *  event behind the spawn, so the body's first frame already has the owner's
 *  knobs (room-stage-host.replayPhysics covers a renderer that mounts later). */
function spawnAvatarSlot(slotId, name, agent, place, physics) {
  // Refuse slot IDs reserved for the default avatar
  if (slotId === "slot0" || slotId === "default" || slotId === "") return false;

  // The refusal is synchronous (hidden / no such model); the BYTES move off the
  // event loop, and the renderer hears about the body only once its file exists.
  const plan = planSlotInstall(name, slotId);
  if (!plan) return false;
  const modelUrl = plan.url;

  avatarSlots.set(slotId, { name, modelUrl, agent: agent || null });
  debugLog("avatar slot spawned", slotId, name, agent ? `(agent: ${agent})` : "");
  showOverlay();
  sendDeckState();
  queueInstall(plan.copies).then(
    () => {
      // Removed (or re-spawned as someone else) while the copy ran: say nothing.
      if (avatarSlots.get(slotId)?.modelUrl !== modelUrl || avatarSlots.get(slotId)?.name !== name) return;
      if (avatarWindow && !avatarWindow.isDestroyed()) {
        avatarWindow.webContents.send("desk:event", { type: "spawn-avatar", slotId, modelUrl });
        if (place && typeof place === "object") {
          avatarWindow.webContents.send("desk:event", {
            type: "place-avatar", slotId, position: place.position, scale: place.scale, yaw: place.yaw,
          });
        }
        // A spawn with no resolution of its own (tray, MCP spawn_avatar) still
        // gets the owner's knobs: `actors["desk:<slotId>"]` / `authors.<agent>`
        // / `defaults.physics`, resolved by the host.
        let knobs = physics && typeof physics === "object" ? physics : null;
        if (!knobs) {
          try {
            knobs = roomStageHost.physicsForBody(roomStageDeps(), { slotId, agent: agent || "" });
          } catch (error) {
            debugLog("physicsForBody failed", slotId, error?.message || error);
          }
        }
        if (knobs) avatarWindow.webContents.send("desk:event", { type: "tune-avatar", slotId, physics: knobs });
        // A FORKED character renders its base's mesh plus a recipe; send it with
        // the body so the first frame is already the variant, not the base.
        try {
          const customise = require("./character-roster.cjs").customiseOf(name);
          if (customise && Object.keys(customise).length) {
            avatarWindow.webContents.send("desk:event", { type: "customise-avatar", slotId, customise });
          }
        } catch (error) {
          debugLog("customiseOf failed", name, error?.message || error);
        }
        // Its injuries (character.json), at the tier this desk's viewer may see -- same timing.
        sendInjuries(slotId, name, { force: true });
      }
    },
    (error) => {
      debugLog("avatar slot install failed", slotId, name, error?.message || error);
      if (avatarSlots.get(slotId)?.name === name) avatarSlots.delete(slotId);
      sendDeckState();
    },
  );
  return true;
}

/** Remove a spawned avatar slot from the scene. Cannot remove slot0 (the default). */
function removeAvatarSlot(slotId) {
  // Refuse removal of slot0/default
  if (slotId === "slot0" || slotId === "default" || slotId === "") return false;

  if (!avatarSlots.has(slotId)) return false;

  avatarSlots.delete(slotId);
  // U07's own bookkeeping (slots/lastSeen/lastVoiced) for this slot, so a
  // hand-removed body does not linger as a ghost the idle sweep -- or a
  // later resolve()'s `taken` set -- still believes is on stage. False (not
  // a throw) when no room stage is running; a harmless no-op either way.
  roomStageHost.evictSlot(slotId);
  debugLog("avatar slot removed", slotId);
  if (avatarWindow && !avatarWindow.isDestroyed()) {
    avatarWindow.webContents.send("desk:event", {
      type: "remove-avatar",
      slotId,
    });
  }
  sendDeckState();
  return true;
}

/**
 * What the Stage pane needs, and nothing more (Plan 40 slice G).
 *
 * `bodies` is the SAME list the deck and the avatar menus read (`avatarSlots`
 * plus the resident), so the pane cannot show a stage that disagrees with the
 * one the owner is looking at. Everything else is a name forwarded to the
 * renderer, which owns the geometry.
 */
/**
 * Push-to-talk from ANYWHERE (Plan 40 slice C).
 *
 * The mic already existed, inside the deck's chat box: to talk to the agents the
 * owner had to find that pane first. The capture happens in the avatar window
 * (open whenever the overlay is), and main only says when to listen -- so the
 * tray item, the palette and the global hotkey all reach the same recorder.
 *
 * A transcript is not a note: it goes through commandAction, which the room
 * publisher is attached to, so the owner's words land in the company room as the
 * OWNER and the reply is spoken back by whichever agent answers.
 */
let listenState = "idle";

function listeningNow() {
  return listenState === "listening";
}

function micMuted() {
  try {
    const { load, resolveInput } = require("./cast-config.cjs");
    return !!resolveInput(load().snapshot).micMuted;
  } catch {
    return false; // unreadable settings must not silently disable the mic
  }
}

function talkMode() {
  try {
    const { load, resolveInput } = require("./cast-config.cjs");
    return resolveInput(load().snapshot).talkMode || "toggle";
  } catch {
    return "toggle";
  }
}

/**
 * Open mic (Settings -> Talk mode -> Open mic). The renderer does the speech
 * detection (src/voice/handsFree.ts); main only says on/off and remembers it,
 * so a renderer reload (a character switch) gets it back from get-snapshot.
 */
let openMicOn = false;

function syncOrbVoiceState() {
  try {
    orbWindow.setVoiceState({
      listening: listenState === "listening",
      transcribing: listenState === "transcribing",
      openMic: openMicOn,
      micMuted: micMuted(),
      voiceMuted: voiceAllMuted(),
      talkMode: talkMode(),
    });
  } catch { /* orb not ready yet */ }
}

function setOpenMic(on, { announce = false } = {}) {
  const next = Boolean(on);
  const changed = next !== openMicOn;
  openMicOn = next;
  if (next && (!avatarWindow || avatarWindow.isDestroyed())) showOverlay();
  sendToAvatar("open-mic", { on: next });
  if (changed && announce) {
    void speakAloud(next ? "Open mic is on. Say Aither to talk to me." : "Open mic is off.", AITHER_DEFAULT_VOICE, undefined, "slot0", "service:awdesk-voice");
  }
  syncOrbVoiceState();
  refreshTrayMenu();
}

/** Bring open mic in line with Settings: on exactly when mode=open and unmuted. */
function applyTalkMode({ announce = false } = {}) {
  setOpenMic(talkMode() === "open" && !micMuted(), { announce });
}

// ── the voice gate (voice-gate.cjs, owner 2026-11-23) ─────────────────────
// One decision in front of every microphone path: a transcript becomes a
// command, a card answer or a steer ONLY with an explicit trigger, owner
// attribution, a complete utterance and no PC audio playing at the same time.
// Rejections go to this reviewable log; nothing else sees them.
const voiceGate = require("./voice-gate.cjs");
const voiceRejections = voiceGate.createRejectionLog();
// Audible playback while a sentence was captured is the echo signal. Three
// sources, all best-effort: the desk's own voice (the common echo), another
// process's audio the native listener watches, and the speaker endpoint's peak
// meter polled below. No source is authoritative alone; any one rejects.
let deskSpeakingUntil = 0;
let pcAudioPeak = 0;
let pcAudioPeakAt = 0;
let pcAudioWatch = null;
function pcAudioAudible(now = Date.now()) {
  if (now < deskSpeakingUntil) return true;
  try { if (audioListener && audioListener.sessionActive) return true; } catch { /* no listener */ }
  return pcAudioPeak >= 0.02 && now - pcAudioPeakAt < 900;
}
function startPcAudioWatch() {
  if (pcAudioWatch || process.platform !== "win32") return;
  // Only poll the Windows audio peak while the mic is actually active (open-mic,
  // listening, or voice card ask), serialize requests, and back off on helper failure
  // so a wedged PowerShell helper never respawns in a 1 s loop.
  let inflight = false;
  let failStreak = 0;
  let retryAfter = 0;
  pcAudioWatch = setInterval(() => {
    const now = Date.now();
    if (inflight || now < retryAfter) return;
    if (!openMicOn && listenState === "idle" && !voiceAsk.waiting) return;
    inflight = true;
    void require("./system-audio.cjs").getPeak("render")
      .then((result) => {
        if (result && result.ok) {
          failStreak = 0;
          pcAudioPeak = Number(result.peak) || 0;
          pcAudioPeakAt = Date.now();
        } else {
          failStreak += 1;
          if (failStreak >= 2) retryAfter = Date.now() + 60_000;
        }
      })
      .catch(() => {
        failStreak += 1;
        if (failStreak >= 2) retryAfter = Date.now() + 60_000;
      })
      .finally(() => { inflight = false; });
  }, 1500);
  pcAudioWatch.unref?.();
}

/**
 * A transcript arrived from the renderer (push-to-talk, open mic, one-shot) or
 * from an ask the desk armed (a decision card). Returns what the surface needs
 * and NEVER dispatches a line the gate rejected.
 */
async function handleVoiceHeard(text, provenance) {
  const raw = String(text || "");
  let wakeWord = "";
  try { wakeWord = String(((require("./desk-settings.cjs").current() || {}).voice || {}).wakeWord || ""); } catch { /* none */ }
  // A transcript that arrives while a card ask waits is a CARD ANSWER, whatever
  // armed the microphone: the desk opened it, not the owner's own gesture.
  const provMode = provenance && typeof provenance === "object" ? String(provenance.mode || "") : "";
  const explicitGesture = provMode === "push-to-talk" || provMode === "one-shot";
  const cardActive = Boolean(
    voiceAsk.waiting || (lastCardAnnouncedAt && (Date.now() - lastCardAnnouncedAt) < 45000),
  );
  const kind = voiceGate.normalizeProvenance({
    mode: provMode,
    openMic: openMicOn,
    cardWaiting: Boolean(voiceAsk.waiting),
  });
  let cardOptionMatched = false;
  if (kind === "card-answer") {
    try {
      const nudgeCard = orbWindow.nudgeCard ? orbWindow.nudgeCard() : null;
      const activeId = voiceAskCardId || (nudgeCard && nudgeCard.id) || null;
      const activeCard = (activeId ? openDecisions.find((c) => c && c.id === activeId) : null) || nudgeCard || null;
      if (activeCard) {
        const mr = require("./voice-card.cjs").matchReply(activeCard, raw);
        cardOptionMatched = Boolean(mr && (mr.kind === "answer" || mr.kind === "later"));
      }
    } catch { /* best-effort */ }
  }
  const verdict = voiceGate.assessVoice({
    text: raw, provenance: kind, wakeWord, pcPlaying: pcAudioAudible(), explicitGesture, cardOptionMatched, cardActive,
  });
  listenState = "idle";
  syncOrbVoiceState();
  refreshTrayMenu();
  if (!verdict.pass) {
    if (raw.trim()) {
      voiceRejections.record({ text: raw, provenance: kind, reasons: verdict.reasons });
      debugLog("voice rejected", kind, verdict.reasons.join("; "), raw.slice(0, 120));
      if (voiceAsk.waiting || orbWindow.nudgeCard()) {
        try {
          orbWindow.flashNudge(`Heard "${raw.trim().slice(0, 60)}" (ignored: ${verdict.reasons[0]}) — try again or click`, { error: true });
        } catch { /* cosmetic */ }
      } else if (kind === "open-mic" && verdict.reasons.length === 1 && /wake word/i.test(verdict.reasons[0])) {
        try {
          sendBubble("slot0", `Heard "${raw.trim().slice(0, 56)}" — say "Aither, …"`, { muted: true, durationMs: 2400 });
        } catch { /* cosmetic */ }
      }
      return { ok: true, rejected: true, ignored: verdict.reasons[0], reasons: verdict.reasons };
    }
    return { ok: false, error: "nothing was heard" };
  }
  const said = verdict.text;
  if (!said) return { ok: false, error: "nothing was heard" };
  debugLog("voice heard", kind, said.slice(0, 120));
  if (voiceAsk.offer(said)) {
    try { orbWindow.flashNudge(`Heard: "${said.slice(0, 80)}" — applying…`, { keep: true }); } catch { /* cosmetic */ }
    void speakAloud("Got it.", undefined, undefined, "slot0", "service:awdesk-voice");
    return { ok: true, text: said, answered: true };
  }
  // Voice control (owner 2026-11-13: "record this", "draw", "send to Jason", "open
  // whiteboard"): a short command runs the desk command; everything else is speech.
  const spokenCommand = require("./toolkit.cjs").voiceCommand(said);
  if (spokenCommand) {
    const toolkit = require("./toolkit.cjs");
    const ran = await Promise.resolve(toolkit.handles(spokenCommand.id)
      ? toolkit.run(spokenCommand.id, spokenCommand.arg)
      : runCommand(spokenCommand.id, spokenCommand.arg, { surface: "voice" }));
    const failed = ran && ran.ok === false;
    void speakAloud(failed ? String(ran.error || ran.reason || "That did not work.").slice(0, 160) : "Done.",
      undefined, undefined, "slot0", "service:awdesk-voice");
    return { ok: !failed, text: said, command: spokenCommand.id, result: ran };
  }
  // Talking to an agent (its fairy was clicked, or it was just grown): the words go to
  // THAT agent and its answer comes back in its own voice from its own body.
  try {
    const routed = await getSwarmHost().handleVoice(said);
    if (routed) {
      try { orbWindow.deliverVoiceExchange({ q: said, a: routed.reply, agent: routed.agent }); } catch { /* cosmetic */ }
      return { ok: true, text: said, agent: routed.agent, reply: routed.reply };
    }
  } catch (error) {
    debugLog("swarm voice route failed", error?.message || error);
  }
  if (!browserWindow.hasVoiceFocus()) {
    try {
      const voiceSessionRouter = require("./voice-session-router.cjs").createVoiceSessionRouter({
        osControlBridge: getOsControlBridge(),
        intentBar: intentBar(),
        allowIntentFallback: true,
      });
      let hostCtx = {};
      try {
        const sampled = await require("./host-context.cjs").sampleHostContext();
        if (sampled && sampled.ok) {
          hostCtx = { active_window: sampled.title || "", active_app: sampled.app || "" };
        }
      } catch { /* host context is best-effort */ }
      const routedSession = await voiceSessionRouter.routeUtterance(said, {
        surface: "awdesk",
        capture: explicitGesture ? "push-to-talk" : (openMicOn ? "open-mic" : "push-to-talk"),
        speakerVerified: Boolean(provenance && typeof provenance === "object" && provenance.speakerVerified),
        context: hostCtx,
      });
      if (routedSession.handled) {
        if (routedSession.spokenReply) {
          void speakAloud(routedSession.spokenReply.slice(0, 800), undefined, undefined, "slot0", "service:awdesk-voice-answer");
          try { orbWindow.deliverVoiceExchange({ q: said, a: routedSession.spokenReply }); } catch { /* cosmetic */ }
        }
        return { ok: routedSession.ok, text: said, routed: routedSession, reply: routedSession.spokenReply || routedSession.displayReply };
      }
    } catch (error) {
      debugLog("voice session router failed", error?.message || error);
    }
  }
  try {
    void speakAloud("On it, asking now.", undefined, undefined, "slot0", "service:awdesk-voice");
    // Attach currently visible card context (if any) so follow-ups like "what ticket?"
    // or "why did that fail?" after a spoken bubble carry full context into the real chat loop.
    let contextualSaid = said;
    try {
      const activeCard = orbWindow.nudgeCard();
      if (activeCard && activeCard.id) {
        const { cardChatContext } = require("./voice-card.cjs");
        contextualSaid = `${cardChatContext(activeCard)}\nOwner replied aloud: ${said}`;
      }
    } catch { /* no active card */ }
    // The Aither Browser has focus: the words are about the page on screen, so the
    // browser's agent answers with the page as context (shown in its panel too).
    const result = browserWindow.hasVoiceFocus()
      ? await browserWindow.voiceAsk(contextualSaid)
      : await commandAction(contextualSaid, { source: "voice" });
    const spoken = String((result && (result.reply || (result.result && result.result.reply) || result.text || result.summary)) || "").trim();
    if (spoken) {
      void speakAloud(spoken.slice(0, 800), undefined, undefined, "slot0", "service:awdesk-voice-answer");
      try { orbWindow.deliverVoiceExchange({ q: said, a: spoken }); } catch { /* cosmetic */ }
    }
    return { ok: true, text: said, result };
  } catch (error) {
    return { ok: false, text: said, error: String((error && error.message) || error) };
  }
}

// A click on the avatar (or the hotkey) with the mic muted used to SPEAK "Microphone is
// muted..." on slot0 -- the avatar's own voice slot -- which cut off whatever the avatar
// was saying, every single click (owner, 2026-10-04: "that's annoying"). The hint is now
// SILENT and on screen, and at most once every 30 s.
let lastMutedHintAt = 0;
function hintMicMuted() {
  const now = Date.now();
  if (now - lastMutedHintAt < 30_000) return;
  lastMutedHintAt = now;
  try {
    const { Notification } = require("electron");
    if (Notification.isSupported()) {
      new Notification({
        title: "Microphone is muted",
        body: "Unmute it from the tray or Settings to talk to the avatar.",
        silent: true,
      }).show();
    }
  } catch { /* no notification surface: stay quiet rather than talk over the avatar */ }
}

function toggleListening() {
  if (micMuted()) {
    hintMicMuted();
    return;
  }
  const mode = talkMode();
  // Open mic: the hotkey is the on/off switch -- there is nothing to press
  // per sentence.
  if (mode === "open") {
    setOpenMic(!openMicOn, { announce: true });
    return;
  }
  if (!avatarWindow || avatarWindow.isDestroyed()) {
    // Nothing to capture with: show the avatar rather than failing silently,
    // which is what "the hotkey does nothing" looked like.
    showOverlay();
  }
  const want = !listeningNow();
  listenState = want ? "listening" : "transcribing";
  // Hold: a global shortcut reports the key going down, never coming up, so
  // the hotkey records until the owner goes quiet (oneShot) instead. A second
  // press still stops it at once.
  sendToAvatar("listen", { listening: want, oneShot: want && mode === "hold" });
  syncOrbVoiceState();
  refreshTrayMenu();
}

// A session asks the owner aloud and gets the spoken answer back (voice-ask.cjs).
// While it waits, the next transcript is the ANSWER, not a new command.
const voiceAsk = require("./voice-ask.cjs").createVoiceAsk({
  speak: (question) => speakAloud(question, undefined, undefined, "slot0", "mcp:speak"),
  listen: () => {
    if (micMuted()) return { ok: false, error: "microphone is muted" };
    // Open mic already hears the next sentence; otherwise record until quiet.
    if (openMicOn) return { ok: true };
    if (!avatarWindow || avatarWindow.isDestroyed()) showOverlay();
    listenState = "listening";
    sendToAvatar("listen", { listening: true, oneShot: true });
    refreshTrayMenu();
    return { ok: true };
  },
});

// Track which decision card voiceAsk is currently waiting on so if the owner
// answers that card on another device (Windows PC <-> awnix), the remote Desk
// immediately cancels the 90s voice wait and dismisses the whisper card instead
// of timing out with "I did not get that (no answer within 90s)".
let voiceAskCardId = null;
let lastCardAnnouncedAt = 0;

/**
 * Ask a decision card aloud and apply the spoken reply: a number or an
 * option's words answers it, anything else steers the raising session. A card
 * answered by click while the question was out is left alone.
 */
async function answerCardByVoice(card, { promptOverride = null, history = [] } = {}) {
  const { cardPrompt, cardChatContext, matchReply } = require("./voice-card.cjs");
  voiceAskCardId = card && card.id ? card.id : null;
  lastCardAnnouncedAt = Date.now();
  let res;
  try {
    res = await voiceAsk.ask(promptOverride || cardPrompt(card), { timeoutMs: 90000 });
  } catch (error) {
    debugLog("voice card ask failed", error && error.message);
    return { ok: false, error: String((error && error.message) || error) };
  } finally {
    if (voiceAskCardId === (card && card.id)) voiceAskCardId = null;
  }
  // If the card disappeared from openDecisions while we were waiting (answered on
  // another machine or via UI click), exit silently — never show a 90s timeout error.
  if (!openDecisions.some((c) => c && c.id === card.id)) {
    if (res && res.ok) {
      void speakAloud("That one was already answered.", undefined, undefined, "slot0", "service:awdesk-voice");
    }
    return { ok: true, kind: "answered_elsewhere" };
  }
  // unanswered: give explicit visual feedback on the card instead of vanishing silently
  if (!res || !res.ok) {
    const errText = (res && res.error) || "no voice reply caught";
    if (orbWindow.nudgeCard && orbWindow.nudgeCard()?.id === card.id) {
      try { orbWindow.flashNudge(`Didn't catch a voice reply (${errText}) — click an option or tap Answer by voice`, { error: true }); } catch { /* cosmetic */ }
    }
    return { ok: false, kind: "none", error: errText };
  }
  const heard = String(res.answer || "").trim();
  const reply = matchReply(card, heard);
  if (reply.kind === "answer") {
    // The ONE desk answer path: a destructive card still goes to the signed window.
    let verdict = await answerDeckCard(card.id, reply.key, null, "answered by voice");
    if (verdict && typeof verdict === "object" && verdict.ok === false) verdict = false;
    const pending = Boolean(verdict && typeof verdict === "object" && verdict.pending);
    const line = pending ? "Finish it in the approval window." : verdict ? `Got it: ${reply.label}. Tracking in your left rail.` : "I could not record that answer.";
    void speakAloud(line, undefined, undefined, "slot0", "service:awdesk-voice");
    try {
      encasingShell.showBubble(line, 5000, {
        agent: String(card.agent || "aither"),
        source: String((card.source && (card.source.service || card.source.app || card.source.name)) || card.source || "decision-card"),
        host: String((card.source && (card.source.host || card.source.node)) || card.host || ""),
        cardId: String(card.id || ""),
        title: String(card.title || ""),
        summary: String(card.summary || ""),
        facts: Array.isArray(card.facts) ? card.facts : [],
        options: Array.isArray(card.options) ? card.options : [],
        persistent: !verdict,
      });
    } catch { /* cosmetic */ }
    return verdict
      ? { ok: true, kind: "answer", key: reply.key, label: reply.label, pending, heard }
      : { ok: false, kind: "answer", error: "the answer did not go through", heard };
  }
  if (reply.kind === "later") {
    // "Later" said to the fairy: nothing is recorded on the card; the fairy puts it off.
    void speakAloud("Okay, later.", undefined, undefined, "slot0", "service:awdesk-voice");
    return { ok: true, kind: "later", heard };
  }
  if (reply.kind === "steer") {
    // Instead of hardcoding phrase lists or dead-ending into a silent steer file,
    // hand the card context + conversation history to the real live agent chat loop
    // (commandAction -> room thread) so the owner can have a genuine multi-turn
    // back-and-forth, seamlessly continue in full Chat, and still pick an option at any turn.
    try { orbWindow.flashNudge(`Heard: "${heard.slice(0, 60)}" — thinking…`, { keep: true }); } catch { /* cosmetic */ }
    const prior = history.slice(-6).map((h) => `Owner: ${h.q}\nAither: ${h.a}`).join("\n");
    const chatPrompt = [
      cardChatContext(card),
      prior ? `Recent voice exchange:\n${prior}` : "",
      `Owner said: ${heard}`,
      `Reply concisely for voice (1–3 sentences) directly answering the owner with exact ticket/card details, and invite their next reply or option pick.`,
    ].filter(Boolean).join("\n\n");
    try {
      const result = await commandAction(chatPrompt, { source: "voice" });
      const spoken = String((result && (result.reply || (result.result && result.result.reply) || result.text || result.summary)) || "").trim();
      if (spoken) {
        const nextHistory = [...history, { q: heard, a: spoken }].slice(-8);
        try { orbWindow.deliverVoiceExchange({ q: heard, a: spoken }); } catch { /* cosmetic */ }
        // Keep the live back-and-forth open (up to 8 conversational turns) — the spoken
        // answer goes straight into voiceAsk so the owner can keep conversing or pick an option,
        // and the full exchange is already persisted in the Chat room thread.
        if (nextHistory.length < 8 && openDecisions.some((c) => c && c.id === card.id)) {
          return answerCardByVoice(card, { promptOverride: spoken.slice(0, 800), history: nextHistory });
        }
        void speakAloud(spoken.slice(0, 800), undefined, undefined, "slot0", "service:awdesk-voice-answer");
        return { ok: true, kind: "chat", reply: spoken, heard };
      }
    } catch (error) {
      debugLog("voice card chat fallback failed", error && error.message);
    }
    // Fallback if agent chat is unreachable: still deliver as a session steer.
    const ok = decisionCards.steerCard(card.id, reply.text);
    void speakAloud(ok ? "Sent that to the session." : "I could not send that.", undefined, undefined, "slot0", "service:awdesk-voice");
    return ok ? { ok: true, kind: "steer", heard } : { ok: false, kind: "steer", error: "the steer did not go through", heard };
  }
  return { ok: false, kind: "none", error: "nothing heard", heard };
}

/**
 * The fairy whisper's "Talk" (owner 2026-11-08): the same voice card flow, started
 * by the owner. A muted mic or an ask already waiting is said in the whisper, never
 * a silent no-op. If an older card held the listen slot, supersede it cleanly so
 * the currently visible card actually listens for the owner's verbal reply.
 */
async function talkAboutCard(card) {
  if (!card || !card.id) return { ok: false, error: "no card" };
  if (micMuted()) return { ok: false, muted: true, error: "microphone is muted" };
  if (voiceAsk.waiting) voiceAsk.cancel("superseded by newer card");
  return answerCardByVoice(card);
}

function toggleMicMute() {
  try {
    const { load, write, resolveInput } = require("./cast-config.cjs");
    const nowMuted = resolveInput(load().snapshot).micMuted;
    const next = !nowMuted;
    write((draft) => { draft.input = { ...(draft.input || {}), micMuted: next }; });
    void speakAloud(next ? "Muted." : "Unmuted.", undefined, undefined, "slot0", "service:awdesk-voice");
    applyTalkMode();
    syncOrbVoiceState();
    refreshTrayMenu();
  } catch (error) {
    debugLog("toggleMicMute failed", error && error.message);
  }
}

/** The room's master switch. Holds the in-flight target while "Voices off." is
 *  spoken, so the tray, the Stage pane and a quick off-then-on agree (voice-master.cjs). */
let voiceMasterInstance = null;
function voiceMaster() {
  if (!voiceMasterInstance) {
    voiceMasterInstance = require("./voice-master.cjs").createVoiceMaster({
      cast: require("./cast-config.cjs"),
      speak: (text) => speakAloud(text, undefined, undefined, "slot0", "service:awdesk-voice"),
      onChange: () => refreshTrayMenu(),
      log: (...args) => debugLog("voice master", ...args),
    });
  }
  return voiceMasterInstance;
}

/** The state the room is heading to: a mute still being announced counts as muted. */
function voiceAllMuted() {
  try { return voiceMaster().target(); } catch { return false; }
}

/** One read of voice.mutedAgents for a whole body list (the Stage pane polls). */
function voiceMutedAgents() {
  try { return require("./cast-config.cjs").mutedAgents(); } catch { return []; }
}

function agentVoiceMuted(agent) {
  try { return Boolean(agent) && require("./cast-config.cjs").isAgentMuted(agent); } catch { return false; }
}

/** Every voice on/off. Captions stay either way, so a muted room is still readable. */
function toggleAllVoices() {
  try {
    setAllVoicesMuted(!voiceAllMuted());
    syncOrbVoiceState();
  } catch (error) {
    debugLog("toggleAllVoices failed", error && error.message);
  }
}

/** The master switch, set to a STATE rather than flipped: the Stage pane's
 *  "All voices" button names the state it wants, so a double click cannot undo
 *  itself. Returns the state the room is heading to; a mute lands after its spoken
 *  confirmation, and an unmute inside that sentence cancels it (voice-master.cjs). */
function setAllVoicesMuted(muted) {
  return voiceMaster().set(muted);
}

/** ONE agent's voice on/off, from that body's right-click. */
function toggleAgentVoice(slotId) {
  const agent = agentForSlot(slotId);
  if (!agent) return;
  try {
    setAgentVoiceMuted(slotId, !require("./cast-config.cjs").isAgentMuted(agent));
  } catch (error) {
    debugLog("toggleAgentVoice failed", error && error.message);
  }
}

/** A coding session's voice, opt-in from ITS menu: silent until the owner says otherwise. */
function sessionVoiceOn(slotId) {
  try { return sessionVoices().has(sessionSlotKeys.get(slotId) || slotId); } catch { return false; }
}
function toggleSessionVoice(slotId) {
  const key = sessionSlotKeys.get(slotId) || slotId;
  const next = !sessionVoices().has(key);
  sessionVoices().set(key, next);
  sendBubble(slotId || "slot0", next ? "My voice is on." : "My voice is off.", { muted: true });
  try { refreshTrayMenu(); } catch { /* tray not up */ }
  return next;
}

/** ONE body's voice set to a state (the Stage pane's per-row speaker). Throws when
 *  the slot names no agent, so the pane says so instead of showing a dead toggle. */
function setAgentVoiceMuted(slotId, muted) {
  const agent = agentForSlot(slotId);
  if (!agent) throw new Error(`${slotId || "?"} is not a body on the stage`);
  const cast = require("./cast-config.cjs");
  const next = Boolean(muted);
  if (next === cast.isAgentMuted(agent)) return next;
  cast.setAgentMuted(agent, next);
  sendBubble(slotId || "slot0", next ? `${agent}'s voice is off` : `${agent}'s voice is on`, { muted: next });
  if (!next) void speakAloud("I'm back.", undefined, undefined, slotId || "slot0", "service:awdesk-voice");
  refreshTrayMenu();
  return next;
}

function stagePaneImpl() {
  return {
    // voiceMuted rides on every body (stage-window.cjs withVoiceState): the pane's
    // per-row speaker was a right-click-only switch before.
    bodies: () => withVoiceState([
      { slotId: "slot0", name: getActiveCharacter() || "Aither", agent: "aither", resident: true },
      ...[...avatarSlots.entries()].map(([slotId, info]) => ({
        slotId,
        name: info.name,
        agent: info.agent || "",
        resident: false,
      })),
    ], { agentFor: agentForSlot, mutedAgents: voiceMutedAgents() }),
    allVoicesMuted: () => voiceAllMuted(),
    setVoiceMuted: (slotId, muted) => setAgentVoiceMuted(slotId, muted),
    setAllVoicesMuted: (muted) => setAllVoicesMuted(muted),
    arrange: (arrangement, options = {}) => {
      sendToAvatar("stage-arrange", {
        arrangement,
        slotId: options.slotId || null,
        pair: Array.isArray(options.pair) ? options.pair : [],
      });
    },
    safety: () => {
      const { isAdultContentVisible, noteGateState } = require("./content-rating.cjs");
      noteGateState();
      return { mature: isAdultContentVisible() ? "allowed" : "hidden" };
    },
    focus: (slotId) => sendToAvatar("focus-avatar", { slotId: slotId || null }),
    run: (id) => runCommand(id, undefined, { surface: "palette" }),
    remove: (slotId) => {
      if (!removeAvatarSlot(slotId)) throw new Error(`${slotId} is not a removable body`);
    },
  };
}

/** Per-avatar context menu (2026-08-25). The renderer raycasts the right-click itself
 *  (the deck trigger cannot — it is window-level, and OrbitControls owns right-drag pan)
 *  and names the slot; this builds the native menu for THAT avatar. Actions are scoped
 *  to what the slot actually is: talk goes to AitherShell (the platform chat, which
 *  already drives this avatar's speaking state and emotion animations over the same
 *  bridge — that IS the A2A integration), agent tools open the Desk panel whose agents
 *  section lists the same roster, and only a spawned slot offers removal. */
/** Which room actor (if any) is behind a stage slot, for the avatar menu's
 *  "Message this session…" item. Derived from room-stage-host's own status()
 *  (U02's onStage rows carry actorId/actorKind) rather than a second piece of
 *  bookkeeping -- room-stage-host.cjs is not this unit's file, so this reads
 *  its PUBLIC status() the same way the deck and the bridge already do. null
 *  when the slot is not a room actor (or no room stage is running). */
function addressForSlot(slotId) {
  const st = roomStageHost.status();
  const row = st && Array.isArray(st.onStage) ? st.onStage.find((r) => r.slotId === slotId) : null;
  return row && row.actorId ? { actorId: row.actorId, actorKind: row.actorKind || "" } : null;
}

function popupAvatarMenu(slotId) {
  const isDefault = slotId === "slot0" || slotId === "default";
  const info = isDefault ? null : avatarSlots.get(slotId);
  if (!isDefault && !info) return;
  const displayName = isDefault ? getActiveCharacter() || "Aither" : info.name;
  const agent = isDefault ? "aither" : info.agent || null;
  const sessionAddress = addressForSlot(slotId); // U28: this body already knows its slot

  // 🚩 RENDERED from command-registry.cjs, like the tray. This was the last
  // hand-written menu, and it had drifted exactly the way the registry's header
  // predicts (measured 2026-09-20): cast.open declared for this surface and absent
  // from it, the microphone row replaced by a chat row under a near-identical
  // label, the size group under a different parent name than the tray's, and the
  // AitherOS Online overlay on neither. What a right-click adds is the BODY: the
  // slot rides in ctx, so slot-scoped rows appear here and nowhere else.
  const template = [
    // WHO first, body second (the VRM's own title led this header until 2026-09-21).
    { label: agent ? `${agent} — body ${displayName}` : displayName, enabled: false },
    { type: "separator" },
    ...commandRegistry.buildMenu(
      "avatar-menu",
      (id) => runCommand(id, undefined, { surface: "avatar-menu", slotId }),
      {
        ctx: { ...commandContext(), slotId, agent: agentForSlot(slotId) || agent, agentMuted: agentVoiceMuted(agentForSlot(slotId)), removable: !isDefault, sessionAddress, sessionBody: Boolean(sessionAddress), sessionVoice: sessionVoiceOn(slotId), inStage: Boolean(swarmHostInstance && swarmHostInstance.stageOfSlot(slotId)) },
        submenus: { "characters.pick": buildCharacterMenu() },
      },
    ),
  ];
  // The local toolkit is ONE grouped submenu here too (owner 2026-11-13: "menus are
  // already crowded"): the registry's quick.open row carries the Create/Capture/Send list.
  const toolsRow = template.find((row) => typeof row.label === "string" && row.label.startsWith("Tools — "));
  if (toolsRow) {
    toolsRow.submenu = quickMenu.submenuItems((id) => runCommand(id, undefined, { surface: "avatar-menu", slotId }));
    delete toolsRow.click;
  }
  if (avatarWindow && !avatarWindow.isDestroyed()) {
    Menu.buildFromTemplate(template).popup({ window: avatarWindow });
  }
}

ipcMain.on("desk:avatar-context-menu", (_event, slotId) => {
  popupAvatarMenu(String(slotId || ""));
});

// Stages by direct manipulation: a body dropped on another joins its stage; a stage moved by its
// handle tells main where its members stand. Only the avatar window may send either.
ipcMain.on("desk:stage-drop", (event, slotId, targetSlotId) => {
  if (!avatarWindow || avatarWindow.isDestroyed() || event.sender !== avatarWindow.webContents) return;
  void getSwarmHost().joinSlots(String(slotId || ""), String(targetSlotId || ""));
});
// A body whose model cannot be animated at all (no humanoid arms to pose) shrinks back to its fairy:
// never a bind-posed T-pose on screen (owner P0 2026-11-16). Only the avatar window may send it.
ipcMain.on("desk:body-broken", (event, slotId) => {
  if (!avatarWindow || avatarWindow.isDestroyed() || event.sender !== avatarWindow.webContents) return;
  const host = getSwarmHost();
  const agent = host.agentOfSlot(String(slotId || ""));
  if (agent) void host.setAgentForm(agent, "fairy");
});
ipcMain.on("desk:stage-sync", (event, positions) => {
  if (!avatarWindow || avatarWindow.isDestroyed() || event.sender !== avatarWindow.webContents) return;
  getSwarmHost().syncPositions(positions);
});

/** First "slotN" not already in avatarSlots — spawn_avatar/remove_avatar were MCP-only
 *  (an agent had to name a slot id itself); the menu needs to pick one for the owner. */
function nextFreeSlotId() {
  for (let n = 1; n < 1000; n += 1) {
    const candidate = `slot${n}`;
    if (!avatarSlots.has(candidate)) return candidate;
  }
  return `slot${Date.now()}`; // pathological case, still a valid unique id
}

/** "Add Avatar" — spawn an AGENT's avatar into the next free slot, not a bare VRM
 *  filename. D-2xxx: this used to list raw roster characters (`aiko-droid-base-model`,
 *  `celisia-arcroid`, ...) with no agent identity attached at all — meaningless to pick
 *  from if the point is "spawn Aither" or "spawn Hydra", and the whole reason multi-avatar
 *  exists is agent personas on screen, not a second copy of a random model. Reuses
 *  listAgents() (the SAME live union agent-avatars.cjs's other menu uses — sovereign
 *  roster + Library pack scan, no separate hardcoded list), chunked the same way
 *  buildCharacterMenu()/the old version of this menu did. Each entry uses the agent's
 *  ASSIGNED character (Characters ▸ Agents ▸ Assign current) when one exists, or a
 *  deterministic fallback so an unassigned agent is still spawnable rather than a dead
 *  menu entry — assign one later and future spawns of that agent pick it up. */
/** Recents on top for one-click switching, then every VISIBLE character in
 *  alphabetical groups — a flat list of 70+ filled the whole screen, so the roster
 *  lives in chunked sub-submenus instead.
 *
 *  Age-restricted characters are absent ENTIRELY while the adult-content gate
 *  is closed: listCharacters() drops them, so they are missing from Recent,
 *  from the "All characters" groups, and from the count in that label.
 *  The rating names themselves live in content-rating.cjs (ADULT_RATINGS) and
 *  are deliberately not repeated here — this file ships, and a comment that
 *  names the category announces it to anyone reading the bundle. */
function buildCharacterMenu() {
  const active = getActiveCharacter();
  const all = listCharacters();
  const item = (name) => ({
    label: name,
    type: "radio",
    checked: name === active,
    click: () => applyCharacter(name),
  });

  const CHUNK = 14;
  const groups = [];
  for (let start = 0; start < all.length; start += CHUNK) {
    const slice = all.slice(start, start + CHUNK);
    groups.push({
      // Paged, not "first … last": two 30-character slugs as a submenu LABEL
      // wrapped the menu and read as noise. A page number is scannable.
      label: `${start + 1}–${start + slice.length} of ${all.length}`,
      submenu: slice.map(item),
    });
  }

  const recents = getRecentCharacters().map(item);
  const rosterEntries = groups.length
    ? groups
    : [
        { label: "(no characters yet)", enabled: false },
        { type: "separator" },
        { label: "Get a model from VRoid Hub…", click: openVroidHub },
      ];
  return [
    { label: "Recent", enabled: false },
    ...(recents.length ? recents : [{ label: "(none yet — pick one below)", enabled: false }]),
    { type: "separator" },
    {
      label: `All characters (${all.length})`,
      submenu: rosterEntries,
    },
    { label: "Browse with pictures…", click: openModelBrowser },
    {
      label: "Send this character to AitherShell",
      click: () => {
        const name = getActiveCharacter() || "desk";
        showOverlay();
        exportToAitherShell(avatarWindow, name, handleBridgeEvent)
          .then((result) => debugLog("aithershell portrait written", result))
          .catch((error) => debugLog("aithershell export failed", error));
      },
    },
    { type: "separator" },
    { label: "Agents", submenu: buildAgentMenu() },
    { label: "Get a model from VRoid Hub…", click: openVroidHub },
    {
      label: "Enroll newest Downloads .vrm",
      click: async () => {
        // Through the safety funnel: a downloaded VRM is an outside artifact, and its
        // name becomes the roster folder, the cast binding and the guide key.
        const result = await enrollNewestDownloadChecked();
        if (result.ok) applyCharacter(result.name);
        else debugLog("enrollment refused or unavailable:", result.reason);
      },
    },
    {
      label: "Open characters folder",
      click: () => {
        fsMkdirSafe(ROSTER_DIR);
        void shell.openPath(ROSTER_DIR);
      },
    },
  ];
}

/** Where characters come from (owner decision, 2026-09-10: Desk ships none).
 *  One function so the tray, the About box, the first-run prompt and the
 *  deck's "+ Add" all point at the SAME front door. */
function openVroidHub() {
  void shell.openExternal("https://hub.vroid.com/en/");
}

/** Renderer-supplied character names address files under the roster, so they
 *  are validated as SLUGS here: no separators, no traversal, no NUL. Every
 *  caller treats a rejected name as "no such character". */
function isValidCharacterName(name) {
  return (
    typeof name === "string" &&
    name.length > 0 &&
    name.length <= 128 &&
    !name.includes("/") &&
    !name.includes("\\") &&
    !name.includes("\0") &&
    name !== "." &&
    name !== ".."
  );
}

/** Where a visible character's model file lives (the roster dir -- the mature
 *  content pack that used to be a second candidate is gone from the product,
 *  2026-09-19), as a file:// URL — the deck's preview renderer loads it.
 *  Only main knows the real roster root, so the deck never builds these. */
/** Full-body captures for the rater (POST /roster/capture on the bridge).
 *  The avatar window renders each model offscreen (src/thumbnails.ts) and
 *  hands the JPEG back through desk:save-character-fullbody. Every installed
 *  character is offered, gate or no gate: this is the step that DECIDES the
 *  rating, so it must see the ones the gate hides. `done` is what the rater
 *  polls for; a renderer that never answers leaves a name pending. */
const rosterCapture = { requested: new Set(), done: new Set(), startedAt: 0 };
function listAllCharacters() {
  return kidDesk.gateRoster(kidDeskMode(), require("./character-roster.cjs").listAllCharacters());
}

function captureRoster({ names = null, force = false, angles = 1 } = {}) {
  const installed = listAllCharacters();
  const wanted = Array.isArray(names) && names.length
    ? names.filter((n) => isValidCharacterName(n) && installed.includes(n))
    : installed;
  const shots = Number.isFinite(Number(angles)) ? Math.max(1, Math.min(24, Number(angles))) : 1;
  // A turntable run is judged on the turntable dir, not on fullbody.jpg -- a
  // character that already has a front shot still needs its ring.
  const todo = wanted.filter((n) => force || !fs.existsSync(
    shots > 1 ? path.join(ROSTER_DIR, n, "turntable") : path.join(ROSTER_DIR, n, "fullbody.jpg"),
  ));
  if (!avatarWindow || avatarWindow.isDestroyed()) {
    return { ok: false, error: "no avatar window to render in", requested: 0, pending: todo };
  }
  rosterCapture.requested = new Set(todo);
  rosterCapture.done = new Set();
  rosterCapture.startedAt = Date.now();
  sendToAvatar("capture-roster", {
    angles: shots,
    // `customise` rides along: a FORK renders its base's mesh, so without the
    // recipe the capture would show the BASE's body and the rater would judge
    // the wrong thing -- and a fork exists precisely to look different.
    characters: todo.map((name) => ({
      name,
      modelUrl: characterModelUrl(name),
      customise: safeCustomise(name),
    })),
  });
  return { ok: true, requested: todo.length, pending: todo, skipped: wanted.length - todo.length, angles: shots };
}

function safeCustomise(name) {
  try {
    const recipe = require("./character-roster.cjs").customiseOf(name);
    return recipe && Object.keys(recipe).length ? recipe : null;
  } catch {
    return null;
  }
}

function captureRosterStatus() {
  const pending = [...rosterCapture.requested].filter((n) => !rosterCapture.done.has(n));
  return { ok: true, requested: rosterCapture.requested.size, done: rosterCapture.done.size, pending, startedAt: rosterCapture.startedAt };
}

function characterModelUrl(name) {
  if (!isValidCharacterName(name)) return null;
  // A fork resolves through its `base` (character-roster.resolveModelFile); an
  // ordinary character answers with its own file on the first candidate.
  let resolved;
  try {
    resolved = require("./character-roster.cjs").resolveModelFile(name);
  } catch {
    // The roster module is not loadable here; fall through to the plain path.
    resolved = null;
  }
  const candidates = [resolved, path.join(ROSTER_DIR, name, "model.vrm")].filter(Boolean);
  for (const candidate of candidates) {
    try {
      if (fs.existsSync(candidate)) return pathToFileURL(candidate).href;
    } catch {
      /* an unreadable candidate is simply not this one */
    }
  }
  return null;
}

/** Cached preview for a character (written by the deck after it renders one). */
function characterThumbPath(name) {
  return path.join(ROSTER_DIR, name, "thumbnail.jpg");
}

/** First run with an empty roster: Desk has nothing to render and — until now —
 *  said so nowhere. Asked ONCE per install (a marker file), never on every
 *  boot, and never blocking: the dialog is fire-and-forget. "Later" is a real
 *  answer; the tray keeps the same entries forever. */
function maybePromptForFirstCharacter() {
  try {
    if (listCharacters().length > 0) return;
    const marker = path.join(app.getPath("userData"), ".first-character-prompted");
    if (fs.existsSync(marker)) return;
    fs.writeFileSync(marker, new Date().toISOString());
    void dialog
      .showMessageBox({
        type: "info",
        title: `${PRODUCT_NAME} has no character yet`,
        message: `${PRODUCT_NAME} ships no character models — add your own`,
        detail: [
          "Get a VRM from VRoid Hub (free, and the models state their own",
          "license), then drop it in or use the tray:",
          "",
          "    tray ▸ Characters ▸ Enroll newest Downloads .vrm",
          "",
          "Any VRM 1.0 file you have the rights to works. Your models stay",
          "on this machine and are never redistributed.",
        ].join("\n"),
        buttons: ["Browse VRoid Hub…", "Open characters folder", "Later"],
        defaultId: 0,
        cancelId: 2,
      })
      .then(({ response }) => {
        if (response === 0) openVroidHub();
        else if (response === 1) {
          fsMkdirSafe(ROSTER_DIR);
          void shell.openPath(ROSTER_DIR);
        }
      });
  } catch (error) {
    debugLog("first-character prompt failed", error);
  }
}

/** Agents ▸ <agent> ▸ [Switch to its avatar | Assign current character]. Lets you keep
 *  one character per agent (Aither, Atlas, Demiurge, Lyra…) and flip between them. */
function buildAgentMenu() {
  const active = getActiveCharacter();
  return listAgents().map((agent) => {
    const assigned = getAgentAvatar(agent);
    return {
      label: assigned ? `${agent} — ${assigned}` : `${agent} — (unassigned)`,
      submenu: [
        {
          label: assigned ? `Switch to ${assigned}` : "Switch (assign one first)",
          enabled: Boolean(assigned),
          click: () => assigned && applyCharacter(assigned),
        },
        {
          label: active ? `Assign current: ${active}` : "Assign current character",
          enabled: Boolean(active),
          click: () => {
            if (!active) return;
            setAgentAvatar(agent, active);
            refreshTrayMenu();
            debugLog("agent avatar assigned", agent, active);
            // Every other device learns it too (uploads a desk-only model once).
            void avatarCatalogSync.pushAssignment(agent, active)
              .then((r) => debugLog("agent avatar pushed to your library", agent, r.ok ? r.id : r.reason))
              .catch((error) => debugLog("agent avatar push failed", agent, String(error)));
          },
        },
      ],
    };
  });
}

/** Switch the window to whichever character an agent owns. Returns the character or null.
 *
 * OPT-IN as of 2026-08-25 (DESK_AGENT_AVATAR_SWITCH=1 enables). Every agent
 * surface (awsh turns, the decision-card fanout, Aitheros Online, Awconnect) calls
 * set_agent as ambient telemetry, and each call re-installed that agent's
 * mapped character and RELOADED the window — so with several shells running,
 * the owner's manually chosen avatar was overwritten within seconds, over and
 * over ("keeps defaulting and changing to an avatar I don't want", measured
 * live: the unwanted character was exactly gobbonet's vrm-1-0 mapping while a
 * gobbonet companion shell was open). A window reload per agent turn is also a
 * visible seconds-long blank under GPU load, so the flips read as "the avatar
 * keeps breaking". The owner's explicit pick must never lose to telemetry;
 * per the AC001 rule the gate ships WITH its control (the env var), and the
 * refusal is logged so a silent no-op cannot be misread as a broken mapping.
 */
function applyAgentAvatar(agent) {
  if (process.env.DESK_AGENT_AVATAR_SWITCH !== "1") {
    debugLog("agent avatar switch suppressed (opt-in; DESK_AGENT_AVATAR_SWITCH!=1)", agent);
    return null;
  }
  const character = getAgentAvatar(agent);
  if (!character) return null;
  return applyCharacter(character) ? character : null;
}

function fsMkdirSafe(dir) {
  try {
    require("node:fs").mkdirSync(dir, { recursive: true });
  } catch {
    /* the open below will surface any real problem */
  }
}

/** Ask the LIVE safety plane whether explicit content is permitted and hand
 *  the verdict to content-rating (its limit 2 -- tightening only; see that
 *  file's three-limits note). Fire-and-forget on the tray refresh and every
 *  SAFETY_POLL_MS: a slow or dead fleet must never hold up a menu. A plane that
 *  does not answer is not written (the last answer ages out after
 *  content-rating's SAFETY_TRUST_MS, and then mature is CLOSED). When the
 *  effective verdict moves, the audience is re-enforced on screen at once. */
const SAFETY_POLL_MS = 2 * 60 * 1000;
function refreshSafetyPosture() {
  try {
    const { explicitAllowed } = require("./safety-gate.cjs");
    const rating = require("./content-rating.cjs");
    const before = rating.getSafetyExplicitAllowed();
    void explicitAllowed()
      .then((verdict) => {
        if (verdict !== null) rating.setSafetyExplicitAllowed(verdict);
        if (rating.getSafetyExplicitAllowed() !== before) {
          debugLog("safety plane", `explicit ${String(before)} -> ${String(rating.getSafetyExplicitAllowed())}`);
          galleryChanged("audience");
        }
      })
      .catch(() => {});
  } catch (error) {
    debugLog("safety posture refresh failed", error?.message || error);
  }
}

/**
 * The live facts a command's label, checkmark or greyed state reads. ONE producer:
 * the tray, a body's menu, the palette, the beads and the jump list all resolve
 * their rows against this, so "20 waiting" on one and "22" on another is not
 * possible by construction.
 */
/** Shortcuts another app holds: a menu must not advertise them. */
const deadAccels = new Set();
/** id -> the FALLBACK key main holds when the default was taken (command-registry accelFallback). */
const liveAccels = {};

function commandContext() {
  const desktop = desktopStatus().overlay;
  return {
    interactMode: require("./toolkit.cjs").interactMode(),
    avatarShown: Boolean(avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()),
    grownFromFairy: (() => { try { return orbWindow.expanded(); } catch { return false; } })(),
    // "fairy" = the fairy can grow into Aither now; "expanded" = she is grown; null =
    // no body (or the body is already up as its own surface: "Show Aither" would be a
    // second way to show what is already on screen).
    fairyAvatar: (() => {
      try {
        if (orbWindow.expanded()) return "expanded";
        if (avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()) return null;
        return orbWindow.avatarMode();
      } catch { return null; }
    })(),
    // Aither's bodies on this desk and the one in force (aither-body.cjs rows).
    aitherBodies: (() => { try { return aitherBody.rows(aitherBodyFacts()); } catch { return []; } })(),
    safeMode: gallerySafeMode(),
    decisionsWaiting: inboxCounts().waiting,
    decisionsTotal: inboxCounts().total,
    listening: listeningNow(),
    micMuted: micMuted(),
    voiceMuted: voiceAllMuted(),
    talkMode: talkMode(),
    openMic: openMicOn,
    overlayOpen: desktop.open,
    overlayVisible: desktop.visible,
    overlayShell: desktop.shell,
    overlayGhost: desktop.ghost,
    overlaySolid: !desktop.transparent,
    // When the desk may raise the overlay by itself (the four Settings switches).
    overlayPolicy: overlaySettings(),
    // Visual neurons (neurons-model.cjs): does the registry row read checked?
    neurons: (() => { try { return orbWindow.neuronsOn(); } catch { return false; } })(),
    avatarDocked: Boolean(avatarDock && avatarDock.isDocked()),
    avatarDrawerDocked: isAvatarDrawerDocked(),
    kvLend: Boolean(kvLendRuntime && kvLendRuntime.lend.settings().enabled),
    copilotKey: intentBarMemory.copilotKey(),
    deadAccels: [...deadAccels],
    liveAccels: { ...liveAccels },
    platform: process.platform,
    shellMenu: shellMenuOn,
    companion: companionMode(),
    // The display-mode radio rows read the mode IN FORCE -- the same function the orb
    // menu ticks with (owner 2026-11-20: the tick said "avatar only" over a fairy).
    // The store only answers before the renderer exists.
    displayMode: (() => {
      try { return orbWindow.displayModeInForce(); } catch { return displaySettingsNow().mode; }
    })(),
    clipboardSync: capture.clipboardSyncOn(),
    // Screen ink's mode (ink-mode.cjs): the tray row says "Drawing" while it draws.
    inkMode: require("./ink-window.cjs").status().mode,
    printScreenOwner: capture.printScreenOwner(),
    recording: recorder.isRecording(),
    // [audio] Windows endpoint mute flags, cached by audio-control (30 s poll +
    // every read/write), so the two Audio rows say Mute/Unmute truthfully.
    speakerMuted: audio.speakerMuted(),
    systemMicMuted: audio.micMuted(),
    awconnect: latestAwconnectStatus,
    // Who the AitherDesktop window + overlay are signed in as (never a token).
    account: desktopAccount(),
    // The browser.* rows' labels: which way sync and ad blocking go, the site on screen.
    browser: browserWindow.commandFacts(),
    // Which workspace the Desk is in, and whether this account may switch (a hint:
    // every switch re-asks Identity). The workspace.switch row's label is this.
    workspace: (() => {
      const tenant = deskTenant.currentTenant();
      return { owner: deskTenantAuto.signedInTenantId() === deskTenantAuto.PLATFORM_TENANT,
        name: (tenant && (tenant.name || tenant.host)) || "", host: (tenant && tenant.host) || "" };
    })(),
  };
}

/** Re-ask adk where Awconnect is; the tray row and the command label read it. */
async function refreshAwconnectStatus() {
  try {
    latestAwconnectStatus = await awconnectSetup.probeAwconnect({
      execFile: require("node:child_process").execFile,
    });
  } catch {
    latestAwconnectStatus = { state: "unknown", line: "Awconnect: status unavailable", hits: [] };
  }
  if (tray) refreshTrayMenu();
  return latestAwconnectStatus;
}

/** Re-read cloud spend (24 h) for the tray line; the client caches 60 s. */
async function refreshSpendStatus() {
  try {
    latestSpend = await spendClient().report(24);
  } catch (error) {
    latestSpend = { ok: false, notDeployed: false, reason: String((error && error.message) || error) };
  }
  if (tray) refreshTrayMenu();
  return latestSpend;
}

/** The house posture is the OWNER's (the gateway tools refuse anyone else): a customer
 *  desk never asks, so its tray carries no row that could only ever say "owner only". */
function houseClient() {
  if (!_houseClient) {
    _houseClient = housePosture.createHousePostureClient({
      call: (name, args) => require("./gateway-mcp.cjs").callTool(name, args),
    });
  }
  return _houseClient;
}

/** Re-read the house posture + groups for the tray (the client caches 30 s). */
async function refreshHouseStatus({ fresh = false } = {}) {
  if (deskPostureState.customer) return null;
  try {
    latestHouse = await houseClient().read({ fresh });
  } catch (error) {
    latestHouse = { ok: false, word: "unknown", label: "unknown", problem: String((error && error.message) || error), groups: [] };
  }
  if (tray) {
    refreshTrayMenu();
    refreshNotificationBadges();
  }
  return latestHouse;
}

/** One tray action on the house: say the answer quietly, then re-read (twice: a wake or a
 *  flip takes a while to show). */
async function houseAct(run, title) {
  let res;
  try {
    res = await run();
  } catch (error) {
    res = { ok: false, message: String((error && error.message) || error) };
  }
  notifyQuietly(title, res.message);
  void refreshHouseStatus({ fresh: true });
  setTimeout(() => void refreshHouseStatus({ fresh: true }), 20_000).unref?.();
  return res;
}

function houseTrayRows() {
  if (deskPostureState.customer) return [];
  return housePosture.housePostureTrayItems(latestHouse, {
    setPosture: (word) => void houseAct(() => houseClient().setPosture(word), "House posture"),
    wake: (name) => void houseAct(() => houseClient().wake(name), `Wake ${name}`),
    sleep: (name) => void houseAct(() => houseClient().sleep(name), `Sleep ${name}`),
    open: () => void refreshHouseStatus({ fresh: true }),
  });
}

// The Pulse card's "Open spend report" and the tray row land on the same page.
setSpendOpener(() => openConsole("spend"));
// The awsh layer: aither://terminal's IPC (terminal tabs over the harness daemon).
require("./terminal-window.cjs").ensureTerminalIpc();
// Search, deep research, Media Forge: aither://search's IPC; Media Forge opens as a web tab.
require("./search-window.cjs").ensureSearchIpc();
// Your repositories: aither://projects's IPC (awgit state, gh PR + CI).
require("./projects-window.cjs").ensureProjectsIpc();
// Agent notebooks: aither://notebooks's IPC; View opens AitherOne in the Aither browser.
require("./notebooks-window.cjs").ensureNotebooksIpc({
  openUrl: (url) => void browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url }),
  // One identity: Genesis is called as the desk's signed-in Online session (the bearer
  // awconnect also gets), falling back to the `adk login` profile when signed out.
  token: () => browserWindow.onlineToken(),
});
// Explore: aither://explore's IPC (knowledge graphs, the wiki, agent / LLM context). A
// wiki page's external link opens as an ordinary tab of the owner's.
require("./explore-window.cjs").ensureExploreIpc({
  openUrl: (url) => void browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url }),
});
// The browser's extensions page (aither://extensions).
require("./extensions-window.cjs").ensureExtensionsIpc();
// The aw* stack page (aither://bricks): the awkno catalog and man pages.
require("./bricks-window.cjs").ensureBricksIpc();
// Local AI (aither://local-ai): a Bonsai model on this computer via adk bonsai-local, and
// the chat that keeps working when the workspace or its model cannot be reached.
require("./local-ai-window.cjs").ensureLocalAiIpc();
// Aither Business Desk (aither://business): non-technical onboarding, local AitherCore
// sizing, .WORKFORCE Managed Agent Twin planner, and local Claude/Anthropic migration.
require("./business-window.cjs").ensureBusinessIpc();
// Windows: every desk window on any monitor, saved arrangements (aither://windows). Named
// windows here; any other desk window is listed by its title. The avatar is listed only
// while it floats -- docked, the browser places it.
require("./windows-window.cjs").setRegistered(() => ({
  browser: () => browserWindow.getWindow(),
  avatar: () => (avatarDock && avatarDock.isDocked() ? null : avatarWindow),
  ...browserWindow.poppedWindows(),
}));
require("./windows-window.cjs").ensureWindowsIpc();
require("./search-window.cjs").setForgeOpener((url) => browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url }));
// A web result from the Alt+Space launcher opens as an Aither browser tab (the same
// door Media Forge uses); a URL never opens anything else.
require("./search-window.cjs").setWebOpener((url) => browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url }));
// Alt+Space universal search: a desk-action row runs through the palette's door, and
// Tab (or an agent/tool row) hands the query to the ONE CommandAgent.
require("./search-window.cjs").setActionRunner((id) => runCommand(id, undefined, { surface: "palette" }));
require("./search-window.cjs").setChatSender((text) => commandAction(text, { source: "search" }));

/** "Set up Awconnect" -- adk stages it, opens the extensions page, copies the path. */
async function runAwconnectSetupCommand({ surface = "menu" } = {}) {
  const verdict = await awconnectSetup.runAwconnectSetup({
    execFile: require("node:child_process").execFile,
    status: latestAwconnectStatus && latestAwconnectStatus.state !== "unknown"
      ? latestAwconnectStatus : undefined,
  });
  console.log(`[desk] awconnect.setup: ${verdict.message}`);
  if (surface !== "palette") {
    void dialog.showMessageBox({
      type: verdict.ok ? "info" : "warning",
      title: "Awconnect",
      message: verdict.message || (verdict.ok ? "Done" : "Failed"),
    });
  }
  // The owner's two clicks land in the browser's profile files a few seconds
  // later; re-probe then so the tray line catches up without a restart.
  setTimeout(() => { void refreshAwconnectStatus(); }, 45_000).unref?.();
  void refreshAwconnectStatus();
  return verdict;
}

/**
 * The Windows JUMP LIST -- right-click the desk on the taskbar. Rendered from the
 * registry's `jumplist` surface, so the OS's own menu offers the same verbs under
 * the same names as the tray, a body's menu and Ctrl+K. Each task relaunches the
 * desk with `--run=<id>`; the single-instance lock hands that to the running app.
 */
function refreshJumpList() {
  if (process.platform !== "win32" || typeof app.setUserTasks !== "function") return;
  // In a dev run the executable is electron.exe and the app is its first argument.
  const prefix = app.isPackaged ? "" : `"${app.getAppPath()}" `;
  try {
    const isCustomerTenant = Boolean(deskPostureState.customer || (deskTenant.currentTenant() && !deskTenant.currentTenant().ownerSwitch));
    app.setUserTasks(commandRegistry.rowsFor("jumplist", {
      deadAccels: [...deadAccels],
      liveAccels: { ...liveAccels },
      isCustomerTenant,
    }).map((row) => ({
      program: process.execPath,
      // Quit launches `--quit`, which also ends a Desk whose main thread is not answering
      // (quit-others.cjs); every other row is a command the running Desk performs.
      arguments: `${prefix}${row.id === "quit" ? "--quit" : `--run=${row.id}`}`,
      iconPath: process.execPath,
      iconIndex: 0,
      title: row.label.replace(/\s+\(Ctrl[^)]*\)$/, ""),
      description: row.label,
    })));
  } catch (error) {
    console.warn("[desk] jump list not set:", error?.message || error);
  }
}

/** THE menu: the tray's, also popped by the browser rail's Aither button. */
function trayTemplateNow() {
  const trayTemplate = commandRegistry.buildMenu("tray", runCommand, {
    ctx: commandContext(),
    submenus: { "characters.pick": buildCharacterMenu() },
  });
  // Two capture rows are doors to a LIVE list, not one-shot verbs: the quick grid
  // (the same cells the Ctrl+Alt+Q pop-up shows) and the open Boards list, where
  // a put-away note/whiteboard comes back with one click (owner 2026-11-02).
  const quickRow = trayTemplate.find((row) => typeof row.label === "string" && row.label.startsWith("Tools — "));
  if (quickRow) { quickRow.submenu = quickMenu.submenuItems(); delete quickRow.click; }
  const boardsRow = trayTemplate.find((row) => typeof row.label === "string" && row.label.startsWith("Boards…"));
  if (boardsRow) { boardsRow.submenu = boardsWindow.traySubmenu(); delete boardsRow.click; }
  const pinsRow = trayTemplate.find((row) => typeof row.label === "string" && row.label.startsWith("Pins…"));
  if (pinsRow) { pinsRow.submenu = require("./pins-window.cjs").traySubmenu(); delete pinsRow.click; }
  // A dead voice listener is otherwise INVISIBLE (see voice-tray-line.cjs). It is
  // a STATUS line rather than a command, so it is spliced in after the avatar
  // group rather than declared in the registry.
  const voiceRows = voiceTrayItems(latestListenerStatus, app.isPackaged);
  const appGroupAt = trayTemplate.findIndex(
    (row) => row.label === `About ${PRODUCT_NAME}` || row.label === `Quit ${PRODUCT_NAME}`,
  );
  // Where the browser extension is (or that it is nowhere) -- same splice as voice.
  // Cloud LLM spend today + the DeepSeek balance; a click opens aither://spend. An
  // absent cloud_spend tool reads "not deployed yet", never "$0.00".
  const statusRows = [...voiceRows,
    // "Open workspace — <name>": only in tenant mode; opens the host in the Aither Browser.
    ...deskTenant.tenantTrayItems(deskTenant.currentTenant(),
      (url) => void browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url })),
    // The platform owner only: "Open a workspace…" and, while one is open, "Back to Aitherium".
    ...deskTenantAuto.ownerTrayItems(deskTenantAuto.signedInTenantId(), deskTenant.currentTenant(),
      { pick: () => void pickOwnerWorkspace(), back: () => backToAitherium() }),
    ...awconnectSetup.awconnectTrayItems(latestAwconnectStatus),
    ...spendTrayItems(latestSpend, () => openConsole("spend")),
    ...updateTrayItems(deskUpdater?.staged, deskUpdater?.kind, () => deskUpdater?.restartNow(),
      deskUpdater?.available, () => deskUpdater?.installNow()),
    ...require("./desk-support.cjs").trayItems(deskSupport && (() => void deskSupport.openFeedback())),
    ...phoneTrayRows()];
  if (statusRows.length && appGroupAt > 0) trayTemplate.splice(appGroupAt - 1, 0, ...statusRows);
  else trayTemplate.push(...statusRows);
  // Row 0: what only the owner can unblock ("Secret needed: <name> (from ...)").
  // A click opens the Inbox ON that card; nothing here opens by itself.
  // Then the house: "● House: Dark", the Posture switcher and a Wake/Sleep row per group.
  // Then the companions (owner 2026-11-13: hidden by default, one click back): Show/Hide
  // all, the AitherOS desktop, Spaces and quiet mode. Chat, Settings and Quit are the
  // tray's own rows further down (companion-menu items doors:"tray").
  let companionRows = [];
  try {
    companionRows = require("./companion-menu.cjs").menuRows(orbWindow.companionTrayItems(),
      (id) => orbWindow.companionAction(id, { target: null }));
  } catch { /* the fairy module is not up yet: the next repaint has them */ }
  if (companionRows.length) companionRows.push({ type: "separator" });
  // The agent swarm's own submenu (agent-swarm-host.cjs): grow / shrink, stages, the goblin.
  try { trayTemplate.push(...swarmTrayRows()); } catch { /* the swarm is cosmetic */ }
  trayTemplate.unshift(...needsYouLib.trayRows(needsYou, (id) => openInbox(id)), ...companionRows, ...houseTrayRows());
  // True calm doorbell tray menu (owner 2026-12-29): zero "All Tools & Settings"
  // nested submenu wall, zero 39-row Agent Swarm cascade, zero TOOL_UNAVAILABLE /
  // HTTP 401 status dumps, and zero stale "awcopilot" labels. Everything deeper
  // lives in the Alt+Space radial or Mission Control / Settings UI.
  const waitingCount = Array.isArray(needsYou) ? needsYou.length : 0;
  const quitRow = trayTemplate.find((r) => typeof r.label === "string" && r.label.startsWith("Quit "));
  const { isLinuxZenLayout, findLinuxBinary } = require("./encasing-shell.cjs");
  const { spawn } = require("node:child_process");
  const linuxLayoutRow = (() => {
    if (process.platform !== "linux") return null;
    const cfgPath = path.join(require("node:os").homedir(), ".config", "awnix", "desktop.json");
    let isZen = false;
    try {
      if (fs.existsSync(cfgPath)) {
        const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf8")) || {};
        isZen = (cfg.layout_mode === "minimal" || cfg.layout_mode === "zen") ? true : isLinuxZenLayout(cfg);
      }
    } catch { /* ignore */ }
    return {
      label: isZen
        ? "⇄ Exit Zen Mode → Command Desktop (Super+Shift+A)"
        : "⇄ Switch to Zen Mode (Super+Shift+A)",
      click: () => {
        const bin = findLinuxBinary("aither-desktop") || "aither-desktop";
        try {
          const child = spawn(bin, ["toggle-layout"], { detached: true, stdio: "ignore" });
          child.on("error", (err) => debugLog("aither-desktop toggle-layout error", err && err.message));
          child.unref();
          setTimeout(() => refreshTrayMenu(), 1200);
        } catch (err) {
          debugLog("aither-desktop toggle-layout failed", err && err.message);
        }
      },
    };
  })();
  const linuxQuickRows = (() => {
    if (process.platform !== "linux") return [];
    const rows = [];
    const ccBin = findLinuxBinary("awnix-control-center");
    if (ccBin) {
      rows.push({
        label: "⚙ Control Center",
        click: () => {
          try {
            const child = spawn(ccBin, [], { detached: true, stdio: "ignore" });
            child.on("error", (err) => debugLog("awnix-control-center error", err && err.message));
            child.unref();
          } catch (err) {
            debugLog("awnix-control-center failed", err && err.message);
          }
        },
      });
    }
    const tsBin = findLinuxBinary("awnix-theme-studio");
    if (tsBin) {
      rows.push({
        label: "🎨 Theme Studio",
        click: () => {
          try {
            const child = spawn(tsBin, [], { detached: true, stdio: "ignore" });
            child.on("error", (err) => debugLog("awnix-theme-studio error", err && err.message));
            child.unref();
          } catch (err) {
            debugLog("awnix-theme-studio failed", err && err.message);
          }
        },
      });
    }
    return rows;
  })();
  const layoutModeRow = (() => {
    if (process.platform === "linux") return linuxLayoutRow;
    const st = encasingShell.getState();
    const isZen = Boolean(st && (st.zen || st.layoutMode === "zen"));
    return {
      label: isZen
        ? "⇄ Exit Zen Mode → Command Cockpit (Super+Shift+A)"
        : "⇄ Switch to Zen Mode (Super+Shift+A)",
      click: () => void encasingShell.toggleZen().then(() => refreshTrayMenu()),
    };
  })();
  const osTierMenuRow = (() => {
    const st = typeof encasingShell.getState === "function" ? encasingShell.getState() : null;
    const curTier = String((st && st.uiShell) || "aitheros").toLowerCase();
    const tiers = [
      { id: "hearth", label: "✿ HomeOS (Hearth)" },
      { id: "aitheros", label: "◈ AitherOS (Workstation)" },
      { id: "uprizeos", label: "▲ UprizeOS (Enterprise)" },
      { id: "fairies", label: "✦ FAIRIES (HPC)" },
    ];
    return {
      label: "◈ OS Shell Tier",
      submenu: tiers.map((t) => ({
        label: t.label,
        type: "radio",
        checked: curTier === t.id,
        click: () => {
          try {
            if (typeof encasingShell.setUiShell === "function") encasingShell.setUiShell(t.id);
          } catch (err) {
            debugLog("setUiShell failed", err && err.message);
          }
          refreshTrayMenu();
        },
      })),
    };
  })();
  const layoutSubmenu = [
    ...(layoutModeRow ? [layoutModeRow] : []),
    ...linuxQuickRows,
    {
      label: encasingShell.isActive()
        ? "◫ Switch to Standard Desktop (Ctrl+Alt+Shift+A)"
        : "◫ Encase Desktop in Aither Shell (Ctrl+Alt+Shift+A)",
      click: () => void encasingShell.toggleShell().then(() => refreshTrayMenu()),
    },
    {
      label: "◨ Toggle awconnect Sidecar (Ctrl+Alt+Shift+C)",
      click: () => void encasingShell.toggleRight("connect"),
    },
    ...(process.platform === "win32" ? [
      { type: "separator" },
      {
        label: encasingShell.getState().autoHideLeft
          ? "📌 Left Rail: Auto-Hide ON (click to Pin)"
          : "📌 Left Rail: Pinned (click for Auto-Hide)",
        click: () => void encasingShell.toggleAutoHideLeft().then(() => refreshTrayMenu()),
      },
      {
        label: encasingShell.getState().autoHideRight
          ? "📌 awconnect Sidecar: Auto-Hide ON (click to Pin)"
          : "📌 awconnect Sidecar: Pinned (click for Auto-Hide)",
        click: () => void encasingShell.toggleAutoHideRight().then(() => refreshTrayMenu()),
      },
      {
        label: `✋ Mouse Mode: ${(desktopRightHook?.handMode?.() || "browse").toUpperCase()} (M4+M5 cycles)`,
        click: () => {
          const h = ensureDesktopRightHook();
          h.cycleHandMode();
          refreshTrayMenu();
        },
      },
    ] : []),
  ];
  const compact = [
    {
      label: "✦ Quick Radial (Alt+Space)",
      click: () => void orbWindow.openRing({ hold: false }),
    },
    osTierMenuRow,
    {
      label: "◫ Shell && Layout",
      submenu: layoutSubmenu,
    },
    { type: "separator" },
    {
      label: "◉ Talk to Aither",
      click: () => runCommand("voice.talk", undefined, { surface: "tray" }),
    },
    {
      label: "✂ Freeze-Frame Snip",
      click: () => runCommand("snip.region", undefined, { surface: "tray" }),
    },
    {
      label: "◈ Open AitherBrowser",
      click: () => runCommand("browser.open", undefined, { surface: "tray" }),
    },
    {
      label: waitingCount > 0 ? `Inbox — ${waitingCount} waiting` : "Inbox && Decisions",
      click: () => openInbox(),
    },
    { type: "separator" },
    {
      label: "⚙ Mission Control && Settings",
      click: () => runCommand("console.open", undefined, { surface: "tray" }),
    },
    quitRow || { label: `Quit ${PRODUCT_NAME}`, click: () => app.quit() },
  ];
  return compact;
}

function refreshTrayMenu() {
  invalidateGate();
  refreshSafetyPosture();
  // Slice F: append a line the first time the gate MOVES. The desk cannot
  // authenticate the flip (the platform writes the mirror), so what it attests
  // is what it observed and when -- which is the part a desk can honestly claim.
  require("./content-rating.cjs").noteGateState();
  enforceActiveCharacterRating();
  // The gate may have moved: re-tell every body its injury tier (sent only when it changed).
  replayInjuries();
  // SLIMMED 2026-08-25 (owner redesign: "move away from nested menus"). The
  // deck panel (right-click the avatar, or "Open the Desk panel") carries the
  // decision cards, models, talk, Aitheros Online, avatar slots and size
  // controls — each is now ONE click from the deck instead of a three-deep
  // submenu. Characters stays as the single deliberate exception: a 70+
  // character roster needs a picker with more than a row of chips, and that
  // picker moves into the deck next.
  // CONSOLIDATED 2026-09-13 (owner: "where is the unified command center …
  // all 3 of these menus so full of duplication"). The tray is the DOORBELL:
  // it opens the console (every surface lives there as a pane), shows the
  // inbox count, toggles the avatar and picks a character. Nothing that is a
  // console pane is listed here a second time.
  // 🚩 RENDERED from command-registry.cjs, never hand-written. Three menus used
  // to list capabilities by hand and drifted apart between consolidations; the
  // avatar window's size ended up reachable through exactly one gesture. The
  // registry owns the inventory, which surfaces carry each entry, and the ONE
  // label each nested group goes by. Slice 1 of docs/UX-REIMPLEMENTATION.md.
  tray?.setContextMenu(Menu.buildFromTemplate(trayTemplateNow()));
}

/**
 * Perform a registry command.
 *
 * The registry holds WHAT and WHERE; this holds HOW, in one switch, so every
 * surface that renders a command runs the identical action. An id with no case
 * here is a menu row that does nothing -- the conformance test in
 * command-registry.test.cjs and the arm below refuse to let that ship.
 *
 * `arg` is the palette's typed argument for a record with `prompt` (a title, a
 * slug); menus pass none. `surface` names who is asking so an async verdict can
 * be RETURNED to a palette (which shows it) rather than dialogued at a tray
 * click, which has nowhere else to put it.
 */
// ── desktop pins + GIFs (2026-11-07) ─────────────────────────────────────────
// pins-window.cjs owns the windows; these three turn a command's typed argument
// (palette, phone link, POST /commands/run from awconnect) into a pin.

/** pins.add: an address, or a pin-item JSON card {kind, src, title?}. */
function pinFromArg(arg) {
  const text = String(arg == null ? "" : arg).trim();
  if (!text) return { ok: false, error: "pins.add needs an address — a web page, a YouTube or GIF link, or aither://page" };
  let input = text;
  if (text.startsWith("{")) {
    try { input = JSON.parse(text); } catch { return { ok: false, error: "pins.add: that JSON did not parse" }; }
  }
  const verdict = require("./pins-window.cjs").addPin(input);
  return verdict.ok ? verdict : { ok: false, error: verdict.reason };
}

/** pins.tab: the Aither browser's active tab, or the tab whose id is `arg`. */
function pinBrowserTab(arg) {
  const tabs = (browserWindow.getState && browserWindow.getState().tabs) || [];
  const want = String(arg == null ? "" : arg).trim();
  const tab = (want && tabs.find((t) => String(t.id) === want)) || tabs.find((t) => t.active) || null;
  if (!tab || !/^https?:/i.test(String(tab.url || ""))) {
    return { ok: false, error: "0 web tabs to pin — open a page in the Aither browser first" };
  }
  const verdict = require("./pins-window.cjs").pinTab(tab);
  return verdict.ok ? verdict : { ok: false, error: verdict.reason };
}

/** gif.pin: search the words, pin the top GIF (the phone's "send a GIF to my desk"). */
async function pinTopGif(arg) {
  const words = String(arg == null ? "" : arg).trim();
  if (!words) return { ok: false, error: "gif.pin needs words to search" };
  const picker = require("./gif-picker-window.cjs");
  const found = await picker.gifSearch().search(words, { limit: 1 });
  if (!found.ok) return { ok: false, error: found.reason, needsKey: Boolean(found.needsKey) };
  if (!found.results.length) return { ok: false, error: `0 GIFs for "${words}"` };
  const verdict = picker.pinGif(found.results[0].id);
  return verdict.ok ? verdict : { ok: false, error: verdict.reason };
}

/** An app pin's click: an aither:// page in the browser, a Store app, a shortcut. */
async function launchPinnedApp(src) {
  const target = String(src || "");
  if (/^aither:\/\//i.test(target)) {
    return browserWindow.openInternalUrl(target, { askAgent: browserAskAgent }) === false
      ? { ok: false, reason: `no page called ${target}` } : { ok: true };
  }
  const sw = require("./search-window.cjs");
  if (target.startsWith("shell:AppsFolder\\")) {
    const err = await sw.openAppsFolderEntry(target);
    return err ? { ok: false, reason: String(err) } : { ok: true };
  }
  const err = await shell.openPath(target);
  return err ? { ok: false, reason: String(err) } : { ok: true };
}

// ── Windows Sandbox detonation (sandbox-detonate.cjs) ───────────────────────
// Two doors, ONE flow: the registry row "sandbox.detonate" (a native single-file
// picker) and a desk://sandbox/detonate?path= link (Explorer "Send to", another
// app). Both only PREPARE a confirm card; the daemon is untouched until the owner
// clicks Detonate on that card. Windows allows one sandbox at a time, so a second
// request while one runs gets a busy card rather than a second call.
let sandboxDetonatorInstance = null;
function sandboxDetonator() {
  if (!sandboxDetonatorInstance) {
    sandboxDetonatorInstance = sandboxDetonate.createSandboxDetonator({
      // The desk's OWN app-data folder: the bytes detonated are a copy the desk
      // wrote and hashed, never the file the owner picked in place.
      staging: path.join(app.getPath("userData"), "sandbox-staging"),
      openPath: (target) => shell.openPath(target),
      log: (line) => console.log(`[desk] ${line}`),
    });
  }
  return sandboxDetonatorInstance;
}

/**
 * Render one card from sandbox-detonate.cjs with the desk's native dialog.
 * Guest text is already plain (the module's `plainText`), and `detail` is TEXT:
 * no markup is parsed, so nothing the guest produced can become a control.
 */
async function presentSandboxCard(card) {
  if (!card || typeof card !== "object") return;
  const lines = Array.isArray(card.lines) ? card.lines.filter(Boolean).join("\n") : "";
  if (card.kind === "confirm") {
    const { response } = await dialog.showMessageBox({
      type: "warning",
      title: card.title,
      message: card.title,
      detail: lines,
      buttons: [card.confirmLabel || "Detonate", card.cancelLabel || "Cancel"],
      // Cancel is the default: a stray Enter must never run a file.
      defaultId: 1,
      cancelId: 1,
      noLink: true,
    });
    if (response === 0) {
      const outcome = await sandboxDetonator().confirm(card.token);
      await presentSandboxCard(outcome.card);
    } else {
      sandboxDetonator().cancel(card.token);
    }
    return;
  }
  if (card.kind === "report") {
    const detail = [
      lines,
      card.guestText ? `\nSandbox output (untrusted, shown as text):\n${card.guestText}` : "",
      card.error ? `\nError: ${card.error}` : "",
    ].filter(Boolean).join("\n");
    const buttons = card.openFolder ? ["Open folder", "Close"] : ["Close"];
    const { response } = await dialog.showMessageBox({
      type: "info",
      title: card.title,
      message: card.title,
      detail,
      buttons,
      defaultId: buttons.length - 1,
      cancelId: buttons.length - 1,
      noLink: true,
    });
    if (card.openFolder && response === 0) {
      const opened = await sandboxDetonator().openFolder(card);
      if (!opened.ok) {
        await dialog.showMessageBox({
          type: "warning",
          title: "Could not open the run folder",
          message: "Could not open the run folder",
          detail: opened.error || opened.reason,
          buttons: ["OK"],
          noLink: true,
        });
      }
    }
    return;
  }
  // doctor (not ready: its EXACT fix text, nothing runs), busy, and problem cards.
  await dialog.showMessageBox({
    type: card.kind === "busy" ? "info" : "warning",
    title: card.title,
    message: card.title,
    detail: card.text || lines,
    buttons: ["OK"],
    noLink: true,
  });
}

async function runSandboxDetonate(target) {
  const outcome = await sandboxDetonator().request(target);
  await presentSandboxCard(outcome.card);
}

async function runSandboxDetonateFromLink(rawUrl) {
  const outcome = await sandboxDetonator().requestFromLink(rawUrl);
  await presentSandboxCard(outcome.card);
}

async function sandboxDetonateCommand() {
  const picked = await dialog.showOpenDialog({
    title: "Detonate a file in Windows Sandbox",
    buttonLabel: "Inspect",
    properties: ["openFile"],
  });
  if (picked.canceled || !Array.isArray(picked.filePaths) || picked.filePaths.length === 0) return;
  await runSandboxDetonate(picked.filePaths[0]);
}

let trayRefreshTimer = null;
function scheduleTrayRefresh() {
  if (!tray || trayRefreshTimer) return;
  trayRefreshTimer = setTimeout(() => {
    trayRefreshTimer = null;
    refreshTrayMenu();
  }, 250);
  if (trayRefreshTimer.unref) trayRefreshTimer.unref();
}

function runCommand(id, arg, { surface = "menu", slotId = null } = {}) {
  // Hot-path: Alt+Space fires at OS key-repeat rate (~30 Hz while held). Never
  // rebuild the Win32 tray menu or run sync gate/file reads on every repeat.
  if (id === "search.universal" && surface === "shortcut") {
    return void launcher.press();
  }
  // A command can flip a fact a label reads (overlay open, ghost mode, mic on).
  // Coalesce tray rebuilds so rapid clicks/hotkeys never saturate the main thread.
  if (tray) scheduleTrayRefresh();
  // POST /commands/run is another PROGRAM running the registry (awsh /desk, an agent):
  // a command that would put the overlay on screen is a REQUEST there, so Do not
  // disturb refuses it. Every other surface is the user's own click or key.
  if (surface === "bridge" && overlayPolicy.wouldShowOverlay(id, commandRegistry.byId(id), desktopStatus().overlay)) {
    const verdict = requestLivingDesktop.check();
    if (!verdict.ok) return verdict;
  }
  switch (id) {
    case "console.open": return void openConsole();
    case "app.cmdctr": return void (encasingShell && typeof encasingShell.dispatchAction === "function" ? encasingShell.dispatchAction("app.cmdctr") : openConsole("cmdctr"));
    case "dreams.open":
    case "app.dreams": return void (encasingShell && typeof encasingShell.dispatchAction === "function" ? encasingShell.dispatchAction(id, arg) : openConsole("dreams"));
    case "app.strata":
      return void (encasingShell && typeof encasingShell.dispatchAction === "function" ? encasingShell.dispatchAction(id, arg) : openConsole("strata"));
    case "strata.open":
      return void (encasingShell && typeof encasingShell.dispatchAction === "function" ? encasingShell.dispatchAction("app.strata", arg) : openConsole("strata"));
    case "app.pillars":
    case "app.flamegraph":
    case "app.neurons":
    case "app.tasks":
    case "app.calendar.web":
    case "app.skills":
    case "app.fusion":
    case "app.ops":
    case "app.studio":
    case "app.swarm":
    case "app.aither-beadspace":
    case "app.aitherone":
    case "app.shop":
    case "a2ui.prompt":
    case "app.hearth":
    case "homeos.open":
    case "homeos.show":
    case "homeos.hide":
    case "uprizeos.open":
    case "uprizeos.show":
    case "uprizeos.hide":
    case "shell.copilot":
    case "app.nexus":
    case "app.relay":
    case "app.mediaforge":
    case "app.iris":
    case "app.eusyra":
    case "app.artcraft":
    case "app.draw":
    case "fusion.preset:sovereign":
    case "fusion.preset:balanced":
    case "fusion.preset:max":
    case "aw.recover.list":
    case "aw.share.status":
    case "aw.repl":
    case "aw.predict":
    case "aw.relay":
    case "aw.quiet.status":
    case "aw.quiet.scream":
    case "aw.quiet.sleep":
    case "aw.quiet.wake":
    case "brain.warm_kv":
    case "brain.compact":
    case "brain.prune_stale":
    case "shell.user-hub":
    case "terminal.pwsh":
      return void (encasingShell && typeof encasingShell.dispatchAction === "function" && encasingShell.dispatchAction(id, arg));
    case "secrets.open":
    case "app.secrets":
    case "app.lockbox":
      return void createSecretsWindow();
    case "device.connect": return void (deviceConnect && deviceConnect.open());
    case "device.nearby": return void (nearbyDevices && nearbyDevices.open());
    case "local.install":
      if (resolveLocalInstallTarget(process.platform) === "setup.open") {
        return void runCommand("setup.open", arg, { surface, slotId });
      }
      return void (localStack && localStack.open());
    case "kvlend.toggle": {
      if (!kvLendRuntime) return;
      const on = !kvLendRuntime.lend.settings().enabled;
      kvLendRuntime.lend.setSettings({ enabled: on });
      return;
    }
    case "inbox.open": return void openInbox();
    case "inbox.now": return void openInboxNow();
    // Answer ONE card by name: the launcher's 1-9 keys and typed answers, and
    // the palette's "<card id> <option key|number>". The write is awask's
    // (decision-cards resolves the number/text to the card's own option key).
    case "card-answer": {
      let spec = arg;
      if (typeof spec === "string") {
        const [id, ...rest] = spec.trim().split(/\s+/);
        spec = { id, text: rest.join(" ") };
      }
      if (!spec || typeof spec.id !== "string" || spec.id.length === 0) {
        return { ok: false, error: "1 answer needs a card id — nothing was answered" };
      }
      // A card whose answer must be SIGNED (a grant, an awstorage proposal/plan) is
      // NOT answered here: decision-cards opens the approval window and the passkey
      // ceremony records the answer. Report that as pending, never "answered" for a
      // card that is still open -- the owner would think it was done.
      const before = decisionCards.lastSignedHandoff();
      const done = (did) => {
        const handoff = decisionCards.lastSignedHandoff();
        return handoff && handoff !== before && handoff.id === spec.id
          ? { ok: true, pending: true, did: `opened the signed approval for ${spec.id} — finish it with Windows Hello` }
          : { ok: true, did };
      };
      const index = Number(spec.index);
      if (Number.isInteger(index) && index > 0) {
        return decisionCards.answerCardIndex(spec.id, index)
          ? done(`answered ${spec.id} (option ${index})`)
          : { ok: false, error: `1 card ${spec.id} has no option ${index} — nothing was answered` };
      }
      const text = String(spec.text || spec.key || "").trim();
      if (!text) return { ok: false, error: "1 answer needs an option key or number" };
      return decisionCards.answerCardText(spec.id, text)
        ? done(`answered ${spec.id}: ${text}`)
        : { ok: false, error: `1 option "${text}" is not on ${spec.id} — nothing was answered` };
    }
    case "avatar.toggle": return void toggleOverlay();
    case "avatar.drawer.attach": return attachAvatarToDrawer();
    case "avatar.drawer.detach": {
      let parsed = arg && typeof arg === "object" ? arg : null;
      if (!parsed && typeof arg === "string" && arg.trim().startsWith("{")) {
        try { parsed = JSON.parse(arg); } catch { parsed = null; }
      }
      return detachAvatarFromDrawer(parsed);
    }
    case "avatar.drawer.toggle": {
      let parsed = arg && typeof arg === "object" ? arg : null;
      if (!parsed && typeof arg === "string" && arg.trim().startsWith("{")) {
        try { parsed = JSON.parse(arg); } catch { parsed = null; }
      }
      return toggleAvatarDrawer(parsed);
    }
    case "avatar.zoom": {
      let parsed = arg && typeof arg === "object" ? arg : {};
      if (typeof arg === "string" && arg.trim()) {
        const s = arg.trim();
        if (s === "reset") parsed = { reset: true };
        else if (s.startsWith("{")) { try { parsed = JSON.parse(s); } catch { parsed = {}; } }
        else if (Number.isFinite(Number(s)) && Number(s) > 0) parsed = { factor: Number(s) };
      }
      return applyAvatarZoomLive(parsed);
    }
    case "avatar.bounds.sync": {
      let parsed = arg && typeof arg === "object" ? arg : null;
      if (!parsed && typeof arg === "string" && arg.trim().startsWith("{")) {
        try { parsed = JSON.parse(arg); } catch { parsed = null; }
      }
      return syncAvatarBoundsFromCompositor(parsed);
    }
    case "companion.fairy": return void setCompanionMode("fairy");
    case "companion.avatar": return void setCompanionMode("avatar");
    case "display.mode.avatar": return void applyDisplayMode("avatar");
    case "display.mode.fairy": return void applyDisplayMode("fairy");
    case "display.mode.both": return void applyDisplayMode("both");
    case "display.mode.swarm": return void applyDisplayMode("swarm");
    case "display.mode.cycle": return void applyDisplayMode(displayMode.cycle(displaySettingsNow().mode));
    case "avatar.dock": {
      // Docking opens the browser it docks into; floating leaves the browser alone.
      // Either way this is an explicit owner ask to SEE the avatar: clear any sticky
      // hide and step out of fairy-only mode so "Dock the avatar here" actually shows
      // the full body instead of silently docking a hidden window.
      const ensureCompanionUp = () => {
        setAvatarHiddenByOwner(false);
        const curMode = displaySettingsNow().mode;
        if (curMode === "fairy") {
          try {
            fs.mkdirSync(path.dirname(COMPANION_FILE), { recursive: true });
            fs.writeFileSync(COMPANION_FILE, JSON.stringify({ ...readCompanionFile(), companion: "avatar", avatarHidden: false }));
          } catch { /* holds for this run */ }
          saveDisplaySettings({ ...displaySettingsNow(), mode: "avatar" });
          try { orbWindow.setDisplayModeState(displaySettingsNow()); } catch { /* not started */ }
        }
      };
      const finishDockMove = () => {
        const dmode = displaySettingsNow().mode;
        if (avatarWindow && !avatarWindow.isDestroyed()) {
          ensureAvatarOnScreen(avatarWindow);
          if (!avatarRendererReady) {
            avatarPendingShow = true;
          } else if (!avatarWindow.isVisible()) {
            avatarWindow.showInactive();
          }
        }
        if (dmode === "both" || dmode === "swarm") {
          if (tray) refreshTrayMenu();
          pushDeskState();
          return;
        }
        // Only when the body really is on screen: docking into a browser whose rail
        // slot is not ready yet must not stand the fairy down with nothing to show.
        if (!avatarWindow || avatarWindow.isDestroyed() || !avatarWindow.isVisible()) return;
        try { if (!orbWindow.expanded()) orbWindow.standDownForAvatar(); } catch { /* not up */ }
        if (tray) refreshTrayMenu();
        pushDeskState();
      };
      ensureCompanionUp();
      if (avatarDock.isDocked()) { void avatarDock.undock(); finishDockMove(); return; }
      createWindow();
      browserWindow.createBrowserWindow({ askAgent: browserAskAgent });
      void avatarDock.dock();
      // If the browser window was just created (show:false until ready-to-show), its
      // avatarSlotRect() is null on the synchronous call above; complete the dock as
      // soon as the browser window becomes visible.
      const bwin = browserWindow.getWindow();
      if (!avatarDock.isDocked() && bwin && !bwin.isDestroyed()) {
        bwin.once("show", () => {
          setImmediate(() => {
            void avatarDock.dock();
            finishDockMove();
          });
        });
      }
      finishDockMove();
      return;
    }
    case "talk.toggle":
    case "voice.talk": return void toggleListening();
    case "window.size.bigger": return void growWindow();
    case "window.size.smaller": return void shrinkWindow();
    // U27's cast.open record -- the one door onto cast.json from tray/avatar-
    // menu/palette (see console-window.cjs's `cast` pane).
    case "system.open": return void createSystemWindow();
    case "disk.open": {
      // Same sign-in story as the inference widget: the cookie must land in the
      // living-desktop partition, which opening the overlay does.
      setDiskExplorerSignInHandler(() => showLivingDesktop());
      createDiskExplorerWindow();
      return;
    }
    case "darkmatter.open": return void createDarkmatterLinkWindow();
    case "localai.open": return void browserWindow.openInternal("local-ai", null, { askAgent: browserAskAgent });
    case "notebooks.open": return void browserWindow.openInternal("notebooks", null, { askAgent: browserAskAgent });
    // arg: {tab, q, node, page, source, session} from Alt+Space; exploreUrl keeps only those.
    case "explore.open": return void browserWindow.openInternalUrl(
      require("./explore-verbs.cjs").exploreUrl(arg && typeof arg === "object" ? arg : {}), { askAgent: browserAskAgent });
    case "explorer.open": return void createFilesWindow();
    case "files.open":
      return void (encasingShell && typeof encasingShell.dispatchAction === "function" ? encasingShell.dispatchAction("files.open", arg) : createFilesWindow());
    // The fairy's Search / Research / Media Forge doors: aither://search in that mode.
    case "search.web.open": return void browserWindow.openInternalUrl("aither://search/?mode=q", { askAgent: browserAskAgent });
    case "research.open": return void browserWindow.openInternalUrl("aither://search/?mode=research", { askAgent: browserAskAgent });
    case "forge.open": return void browserWindow.openInternalUrl("aither://search/?mode=forge", { askAgent: browserAskAgent });
    // Rooms docked left of the page, and AitherOne (Pages) in the pinned Workspace tab.
    case "rooms.toggle": return void browserWindow.setRoomsOpen(undefined);
    case "rooms.relay": return void browserWindow.setRoomsSource("relay");
    case "rooms.world": return void browserWindow.setRoomsSource("world");
    case "rooms.net": return void browserWindow.setRoomsSource("net");
    case "pages.open": return void browserWindow.openPages();
    case "tunnel.open": return void createTunnelWindow();
    // Alt+Space is ONE key (owner 2026-11-02): the global SHORTCUT gets the tap/hold
    // launcher; a tray/palette click keeps the search page's launcher.
    case "search.universal":
      return void encasingShell.toggleLauncher();
    case "browser.open": {
      const opened = Boolean(browserWindow.createBrowserWindow({ askAgent: browserAskAgent }));
      return { opened };
    }
    case "inference.open": {
      // Sign-in must land the cookie in the living-desktop PARTITION, which
      // opening the overlay does (it syncs the portal session on open).
      setInferenceOpsSignInHandler(() => showLivingDesktop());
      createInferenceOpsWindow();
      return;
    }
    case "cast.open": {
      openConsole("cast");
      return;
    }
    case "gallery.open": return void createGalleryWindow();
    case "gallery.safe-mode":
    case "gallery.safe-mode-chord": return void toggleGallerySafeMode();
    // ONE door to everything about bodies: who is on stage, their looks, voices,
    // and the avatar window's size (the Stage pane and its tabs).
    case "stage.open": {
      openConsole("stage");
      return;
    }
    // Plan: the settings page the owner asked for by name. kind:"file" pane,
    // no vite build (see console-window.cjs PANES).
    case "settings.open": {
      openConsole("settings");
      return;
    }
    case "voice.mute": return void toggleMicMute();
    case "voice.mute-all": return void toggleAllVoices();
    case "voice.mute-agent": return void toggleAgentVoice(slotId);
    case "voice.session": return void toggleSessionVoice(slotId);
    // U27's room.steer record (palette surface only -- no slot in hand here;
    // the avatar menu's OWN "Message this session…" item, added in
    // popupAvatarMenu below, already knows its slot and does not reach this
    // case). The chat pane's "Bodies on stage" picker (U20/U21) is where the
    // session actually gets chosen.
    case "room.steer": return void createChatWindow();
    case "chat.open":
      return void (encasingShell && typeof encasingShell.dispatchAction === "function"
        ? encasingShell.dispatchAction("chat.open", arg)
        : openConsole("chat"));
    // AitherOS Online. `desktop.shell.*` is data on the record (default branch).
    case "desktop.overlay.toggle": return void toggleLivingDesktop();
    case "desktop.app.open": return void showDesktopApp();
    case "hearth.open":
      return void (encasingShell && typeof encasingShell.openHomeOsShell === "function"
        ? encasingShell.openHomeOsShell()
        : showDesktopApp({ app: "hearth" }));
    case "desktop.overlay.ghost": return void setGhostMode(!desktopStatus().overlay.ghost);
    case "desktop.overlay.solid": return void setSolidBackground(desktopStatus().overlay.transparent);
    case "desktop.overlay.reload": return void reloadLivingDesktop();
    case "desktop.signin": return void beginDesktopSignIn();
    case "desktop.signout": return void signOutDesktop();
    case "workspace.switch": return switchWorkspaceCommand(arg, surface);
    // When the desk may raise the overlay by itself (overlay-policy.cjs, cast.json overlay).
    case "desktop.overlay.auto-start": return void toggleOverlaySetting("autoOpenOnStart");
    case "desktop.overlay.edge-reveal": return void toggleOverlaySetting("edgeReveal");
    case "desktop.overlay.dnd": return void toggleOverlaySetting("doNotDisturb");
    case "desktop.space-home": return void toggleOverlaySetting("spaceHome");
    case "window.outline": return void toggleWindowOutline();
    case "layout.reset-all": return void resetAvatarLayout();
    // The body verbs: `slotId` is the body that was right-clicked.
    case "avatar.focus": return void sendToAvatar("focus-avatar", { slotId });
    case "avatar.frame-all": return void sendToAvatar("focus-avatar", { slotId: null });
    case "avatar.reset": return void sendToAvatar("reset-avatar-layout", { slotId });
    case "avatar.remove": return void (slotId && removeAvatarSlot(slotId));
    // Right-click a body in a stage > Leave stage (stages by direct manipulation, 2026-11-16).
    case "stage.leave": return void (slotId && getSwarmHost().leaveSlot(slotId));
    // Grown from the fairy (owner 2026-11-15): the orb is down, the way back is on the body.
    case "avatar.to-fairy": return void orbWindow.collapseToFairy();
    case "avatar.from-fairy": return void orbWindow.expandToAvatar();
    case "aither.body.female": return void setAitherBody("female");
    case "aither.body.male": return void setAitherBody("male");
    case "setup.open": {
      if (resolveSetupTarget({ platform: process.platform }) === "local-stack") {
        const enrolled = Boolean(kvLendRuntime && kvLendRuntime.identity && kvLendRuntime.identity.enrolled());
        if (!enrolled && deviceConnect) deviceConnect.open();
        if (localStack) localStack.open();
        return;
      }
      return void setupWindow().createSetupWindow({ openAwsh: () => openConsole() });
    }
    case "about": return void showAboutDesk();
    case "aeon.state": return runAeonStateCommand({ surface });
    case "awconnect.setup": return runAwconnectSetupCommand({ surface });
    case "quit":
      isQuitting = true;
      return void app.quit();
    case "desk.restart": return void restartDesk();
    case "capture.open":
    case "snip.region": return void capture.startSnip({ mode: "region" });
    case "snip.screen": return void capture.startSnip({ mode: "screen" });
    case "clipboard.sync.toggle": return void capture.toggleClipboardSync();
    case "snip.printscreen.claim":
      return void capture.setPrintScreenOwner("aither").then(() => tray && refreshTrayMenu());
    case "snip.printscreen.restore":
      return void capture.setPrintScreenOwner("snipping").then(() => tray && refreshTrayMenu());
    case "record.region":
      return void (recorder.isRecording() ? recorder.stopRecording() : recorder.startRecording({ mode: "region", format: "mp4" }));
    case "record.screen": return void recorder.startRecording({ mode: "screen", format: "mp4" });
    case "record.region.audio":
      return void recorder.startRecording({ mode: "region", format: "mp4", systemAudio: true, mic: true });
    case "record.region.gif": return void recorder.startRecording({ mode: "region", format: "gif" });
    case "record.pause": return void recorder.togglePause();
    case "record.stop":
      return void (encasingShell && typeof encasingShell.dispatchAction === "function"
        ? encasingShell.dispatchAction("record.stop")
        : (recorder.isRecording() && recorder.stopRecording()));
    case "desk.overlays.clear":
      return void require("./overlay-guardian.cjs").clearStuckOverlays({ BrowserWindow, probeDom: true }).catch(() => {});
    case "xr.cam-toggle":
      return xrCamToggle();
    case "xr.glass-toggle":
      return xrSnapshot().then((snap) => xrDisplayMode(snap && snap.glasses_mode ? "restore" : "apply"));
    case "xr.hud-open":
      void shell.openExternal(`${resolveXrBase()}/`);
      return { ok: true, did: `opened ${resolveXrBase()}/` };
    case "xr.uprize-open":
      void shell.openExternal("https://uprize.aitherium.com/?xr=1");
      return { ok: true, did: "opened UprizeOS XR" };
    // Radial menu at the cursor: Ctrl+Alt+Q and the HOLD half of Alt+Space (the
    // launcher opens this same ring). Notes/whiteboards and the reversible right-
    // click menu live in their own modules; nothing here invents a second list.
    // The ONE ring at the cursor (Ctrl+Alt+Q, the palette): the fairy flies there and
    // the ring opens around it, the same ring Alt+Space and the desktop right-click use.
    case "quick.open": return void orbWindow.openRing({ hold: false });
    case "terminal.open": return void require("./terminal-window.cjs").openTerminalWindow();
    // The local toolkit (toolkit.cjs, owner 2026-11-13): windows, region flow, send,
    // interact mode. Each case returns the module's verdict.
    case "sketch.new":
    case "piano.open":
    case "scratch.new":
    case "sticky.new":
    case "graphics.open":
    case "region.box":
    case "present.start":
    case "send.last":
    case "interact.toggle":
      return require("./toolkit.cjs").run(id, arg);
    case "timer.start": return deskTimers().start(String(arg || ""));
    case "copilot-key.toggle": {
      const on = intentBarMemory.setCopilotKey(!intentBarMemory.copilotKey());
      const st = copilotKey().set(on);
      if (!on) return { ok: true, did: "the Copilot key is Windows' again" };
      return st.reason && st.reason !== "starting"
        ? { ok: false, error: `Copilot key: ${st.reason}. ${require("./copilot-key.cjs").FALLBACK}` }
        : { ok: true, did: "the Copilot key opens the Aither bar" };
    }
    case "note.new": return void boardsWindow.createNote();
    case "board.new": return void boardsWindow.createBoard();
    case "boards.open": return void boardsWindow.openList();
    case "shellmenu.add": {
      void fileShellMenu.enable({ consent: true }).then((verdict) => {
        if (!verdict || !verdict.ok) console.warn("[desk] file right-click menu not added:", (verdict && verdict.reason) || "unknown");
      });
      void shellMenu.enable({ consent: true }).then((verdict) => {
        shellMenuOn = Boolean(verdict && verdict.ok);
        if (!shellMenuOn) {
          void dialog.showMessageBox({
            type: "warning", message: "Could not add Aither to the right-click menu",
            detail: String((verdict && verdict.reason) || "the registry refused the write"),
          });
        }
        if (tray) refreshTrayMenu();
      });
      return;
    }
    case "shellmenu.remove": {
      void fileShellMenu.restore().then((verdict) => {
        if (!verdict || !verdict.ok) console.warn("[desk] file right-click menu not removed:", (verdict && verdict.reason) || "unknown");
      });
      void shellMenu.restore().then((verdict) => {
        shellMenuOn = !(verdict && verdict.ok);
        if (!verdict || !verdict.ok) {
          void dialog.showMessageBox({
            type: "warning", message: "Could not remove Aither from the right-click menu",
            detail: String((verdict && verdict.reason) || "the registry refused the change"),
          });
        }
        if (tray) refreshTrayMenu();
      });
      return;
    }
    // [audio] System speakers + microphone (group "audio"). Every handler lives in
    // audio-control.cjs; a hotkey press also raises the 1.2 s OSD there.
    case "audio.volume.up": return void audio.volumeUp();
    case "audio.volume.down": return void audio.volumeDown();
    case "audio.mute": return void audio.toggleSpeakerMute();
    case "audio.mic.mute": return void audio.toggleMicMute();
    case "audio.settings": return void audio.openSettings();
    // Screen ink (ink-window.cjs): per-display overlays a recorder can see.
    // One lazy require per press; the module wires its own IPC on first use.
    case "ink.toggle": return void require("./ink-window.cjs").toggleDraw();
    case "ink.laser": return void require("./ink-window.cjs").toggleTool("laser");
    case "ink.spotlight": return void require("./ink-window.cjs").toggleTool("spotlight");
    case "ink.clear": return void require("./ink-window.cjs").clearDrawings();
    // Ink, pins, GIFs (2026-11-07): ink-window / pins-window / gif-picker-window own
    // the work; these return verdicts so the phone link and POST /commands/run see them.
    case "ink.passthrough": return require("./ink-window.cjs").setPassThrough(null);
    case "ink.board": return require("./ink-window.cjs").saveToBoard();
    case "ink.snip": return require("./ink-window.cjs").snipWithInk();
    case "gif.open": return require("./gif-picker-window.cjs").openGifPicker(typeof arg === "string" ? arg : "");
    // With no words (the Ctrl+Alt+F key) gif.pin opens the picker; with no address
    // (Ctrl+Alt+U) pins.add pins what is on the clipboard.
    case "gif.pin": return String(arg || "").trim() ? pinTopGif(arg) : require("./gif-picker-window.cjs").openGifPicker("");
    case "pins.add": return pinFromArg(String(arg || "").trim() ? arg : require("electron").clipboard.readText().trim().slice(0, 4096));
    case "shortcuts.open": {
      const text = commandRegistry.shortcutSheetText(commandContext());
      void dialog.showMessageBox({ type: "info", title: "Keyboard shortcuts", message: "Keyboard shortcuts",
        detail: `${text}\n\nHold Ctrl+Alt to draw on the screen; release to use your desktop.\n`
          + "Middle-drag moves a mark or a pin (Shift resizes, Ctrl duplicates).", buttons: ["OK"] });
      return { ok: true };
    }
    case "pins.tab": return pinBrowserTab(arg);
    case "pins.open": {
      // The tray carries the Pins submenu; from the palette this brings every pin
      // forward, or opens the GIF picker when the desk has none yet.
      const pinsWindow = require("./pins-window.cjs");
      const all = pinsWindow.listPins();
      if (!all.length) return require("./gif-picker-window.cjs").openGifPicker("");
      // Every pin showing -> hide them all; otherwise bring every one back.
      return pinsWindow.setAllHidden(all.every((p) => !p.hidden));
    }
    case "missioncontrol.open":
      // The page host, plain: mission control is a page, not an OS window.
      return void browserWindow.createBrowserWindow({
        askAgent: browserAskAgent, url: "https://app.aitherium.com/mission-control" });
    case "sandbox.detonate": return void sandboxDetonateCommand();
    default: {
      // The size presets and the stage arrangements are DATA on their registry
      // records, so a new one is a line there and needs no case here.
      const command = commandRegistry.byId(id);
      if (command && command.size) {
        return void setWindowSize(command.size.width, command.size.height);
      }
      if (command && command.arrangement) {
        // The renderer holds the geometry (src/stage/arrangements.ts) because the
        // stage bounds live there; main names the shape and nothing else.
        // `focus` is the one shape with a subject: on a body's menu it is THAT
        // body, anywhere else the renderer picks the selected one.
        return void sendToAvatar("stage-arrange", {
          arrangement: command.arrangement,
          slotId: command.arrangement === "focus" ? slotId : null,
        });
      }
      if (command && "shell" in command) return void setDesktopShell(command.shell);
      // An Aither OS app (Family, Learn, Sprite, Academy, Spaces, Avatar, Control).
      if (command && command.osApp) {
        // Family opens as a plain page in an Aither Browser tab -- the full
        // Aitheros Online overlay was the wrong door for a family console
        // (owner, 2026-10-05). Map + resolver: command-registry.osAppTabUrl.
        const tabUrl = commandRegistry.osAppTabUrl(command.osApp);
        if (tabUrl) {
          return void browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: tabUrl });
        }
        // Every other osApp opens in its per-app launch mode (launch-modes.cjs): a tab
        // by default, its own window, or the full Living Desktop. showDesktopApp's
        // `?app=` handed off to the Living Desktop at `/`, so Sprite/Academy/Spaces
        // always booted the FULL desktop (owner, 2026-10-13).
        browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: null, home: false });
        return void browserWindow.openOnlineApp(command.osApp);
      }
      if (command && command.fleet) {
        // Fleet and ARC verbs: the same runner the Fleet window, the bridge and
        // MCP fleet_control use, so a tray click is not a second implementation.
        return void runFleetCommand(command);
      }
      if (command && command.blog) {
        // Blog verbs: gateway blog_* tools through the desk's ONE MCP transport.
        // Returned (not void) so the palette can await and show the verdict.
        return runBlogMenuCommand(command, arg, { surface });
      }
      if (command && command.layout) {
        // The browser's layout and the pin canvas (desk-layout.cjs, browser-canvas.cjs):
        // the verb is data on the record, browser-window.layoutCommand runs it, and the
        // verdict is RETURNED so the palette can show why a typed name was refused.
        return browserWindow.layoutCommand(command.layout, arg);
      }
      if (command && command.browser) {
        // The Aither Browser's own capabilities (tabs, library pages, passwords, import,
        // sync, ad blocking, the page tools): the verb is data on the record and
        // browser-window.browserCommand runs it for the OWNER -- it opens the browser when
        // it is closed and never acts on an agent's tab. The verdict is RETURNED so the
        // palette and Alt+Space can say why not.
        return browserWindow.browserCommand(command.browser, arg, { askAgent: browserAskAgent, surface });
      }
      if (command && command.orb) {
        // The floating ask orb / spirit: orb-window.cjs owns the windows, the
        // queue, the trips and the vision ladder; a row is data (`orb: "toggle" |
        // "ask-screen" | "find" | "web" | "attach" | "go"`). The verdict is
        // RETURNED so the bridge's POST /commands/run can report the trip.
        return orbWindow.run(command.orb, { surface, arg, slotId });
      }
      if (command && command.assist) {
        // Aither at the caret (assist-main.cjs): "open" = the pop-up at the focused app's
        // caret; a verb id = the pop-up with that verb on the selection.
        return assistMain().run(command.assist, { surface, arg });
      }
      if (encasingShell && typeof encasingShell.dispatchAction === "function" && (
        id.startsWith("app.")
        || id.startsWith("spirit.")
        || id.startsWith("brain.")
        || id.startsWith("shell.")
        || id.startsWith("bubble.")
        || id.startsWith("window.active.")
        || id === "winstrip.compact"
        || id === "voice.speak"
        || id === "open.url"
        || id === "avatar.both"
      )) {
        const res = encasingShell.dispatchAction(id, arg);
        if (res && res.unhandled) {
          console.warn(`[desk] command ${id} has no handler`);
          return res;
        }
        return res;
      }
      console.warn(`[desk] command ${id} has no handler`);
      return { ok: false, unhandled: true, cmd: id };
    }
  }
}

/** Relaunch the whole Desk (owner, 2026-10-05: closing it left no way back but a
 *  terminal -- this is the tray/palette door). app.relaunch replaces the process;
 *  isQuitting suppresses the close interceptors, exactly like Quit. */
function restartDesk() {
  isQuitting = true;
  // --relaunched: the new process starts while THIS one still holds the single-
  // instance lock; without the marker it saw the lock, took itself for a second
  // copy and quit, leaving no desk at all (measured twice 2026-11-01).
  app.relaunch({ args: [...process.argv.slice(1).filter((a) => a !== RELAUNCH_FLAG), RELAUNCH_FLAG] });
  app.exit(0);
}

function showAboutDesk() {
  // No bundled character since 2026-09-10 (owner decision): the About surface
  // says where a model comes from instead of crediting one, and points at a real
  // window rather than restating a license.
  void dialog
    .showMessageBox({
      type: "info",
      title: `About ${PRODUCT_NAME}`,
      message: `${PRODUCT_NAME} ${app.getVersion()}`,
      detail: [
        "The AitherOS desktop hub — avatar presence, decision cards, model & agent browsing, relay.",
        "",
        "Aither ships no character models. Add your own — VRoid Hub is the guided path;",
        "any VRM 1.0 file you have the rights to works. Your models stay on this machine.",
        "Full asset policy: ASSET_LICENSES.md.",
      ].join("\n"),
      buttons: ["Browse VRoid Hub…", "Close"],
      defaultId: 1,
      cancelId: 1,
    })
    .then(({ response }) => {
      if (response === 0) {
        void shell.openExternal("https://hub.vroid.com/en/");
      }
    });
}

/** Everything the deck panel renders, in one object — the panel is a VIEW over
 *  main's state, so the tray and the deck can never disagree about what is
 *  waiting or which avatars exist (the one-source-of-truth class). */
/**
 * ONE answer to "how many are waiting".
 *
 * Measured on the owner's screen 2026-09-20: the tray said 20, the console rail
 * said 20, the Inbox pane's pill said "22 waiting" and the bell said 22 -- four
 * readings of one inbox, two values. `waiting` is what needs a decision
 * (decision-cards triage); `total` also counts the FYI cards. The tray and rail
 * used `waiting`, the pane and the bell used `total` under the word "waiting".
 * Every surface reads THIS now, so "waiting" means one thing.
 */
function inboxCounts(cards = openDecisions) {
  // decisionCards.waitingCount is THE number (the fairy, the bridge and the bell read it too).
  const ended = endedIdSet(cards);
  return { waiting: decisionCards.waitingCount(cards, undefined, ended), total: cards.length, ended: ended.size };
}

// -- the session behind a card (session-context.cjs) --------------------------
// Owner, 2026-11-08: the Inbox had "not enough info and no easy way to interact or
// dive deeper or engage with those sessions". Liveness comes from the running
// processes' own state files (5 s cache: the deck re-renders often); the context
// and every action resolve the session from MAIN's copy of the card.
let liveSessionCache = { at: 0, map: new Map(), judged: false };
function liveSessionRead({ fresh = false } = {}) {
  const now = Date.now();
  if (fresh || now - liveSessionCache.at > 5000) {
    try {
      const { live, judged } = sessionContext.liveSessionsChecked();
      liveSessionCache = { at: now, map: live, judged };
    } catch { liveSessionCache = { at: now, map: new Map(), judged: false }; }
  }
  return liveSessionCache;
}
function liveSessionMap(opts) {
  return liveSessionRead(opts).map;
}

/**
 * Ids of the cards whose asking session has ENDED on this machine (ended-cards.endedIds):
 * the one set every "waiting" number, the fairy and the needs-you strip leave out, so a
 * card nobody can answer for is never counted. Unknown sessions (WSL, containers) and
 * key requests are never in it.
 */
let endedIdCache = { at: 0, key: "", set: new Set() };
function endedIdSet(cards = openDecisions) {
  try {
    const { map, judged } = liveSessionRead();
    const list = Array.isArray(cards) ? cards : [];
    const now = Date.now();
    const key = `${list.length}|${list[0]?.id || ""}|${list[list.length - 1]?.id || ""}|${map.size}|${judged ? 1 : 0}`;
    if (key === endedIdCache.key && now - endedIdCache.at < 10_000) return endedIdCache.set;
    const set = endedCards.endedIds(list, map, {
      host: require("node:os").hostname(),
      known: (sessionId) => sessionContext.sessionKnownHere(sessionId),
      judged,
    });
    endedIdCache = { at: now, key, set };
    return set;
  } catch {
    return new Set(); // cannot tell: count everything
  }
}

/** The deck's cards, each session card carrying {live, status, name} for its row. */
// -- cards from sessions that have ENDED close themselves (ended-cards.cjs) ----
// Owner, 2026-11-16: 40 waiting, 22 real. The rest were "Allow Claude to use ..." grants
// and Approve cards under an "ended" badge, asked by sessions nobody can answer for.
// A sweep runs after every card change (at most once a minute) and on the 5-minute
// timer; the two-look rule, the grace period and the audit line are in the module.
const endedCards = require("./ended-cards.cjs");
const ENDED_SWEEP_MIN_MS = 60_000;
const endedSeen = new Map();
let endedSweepAt = 0;
function sweepEndedSessionCards(cards = openDecisions) {
  const now = Date.now();
  if (now - endedSweepAt < ENDED_SWEEP_MIN_MS) return null;
  endedSweepAt = now;
  try {
    const { live, judged } = sessionContext.liveSessionsChecked();
    const result = endedCards.sweep(cards, live, {
      cancel: (id, note) => decisionCards.cancelCard(id, note),
      seen: endedSeen,
      known: (sessionId) => sessionContext.sessionKnownHere(sessionId),
      host: require("node:os").hostname(),
      judged,
    });
    if (result.closed.length || result.failed.length || result.error) {
      debugLog(`ended-sessions sweep: closed ${result.closed.length}, failed ${result.failed.length}${result.error ? `, ${result.error}` : ""}`);
    }
    return result;
  } catch (error) {
    debugLog(`ended-sessions sweep failed: ${String((error && error.message) || error)}`);
    return null; // a sweep that cannot run leaves every card where it was
  }
}

// -- a card for a Claude Code question closes once it was answered (ask-answered.cjs) --
// 2026-11-17 (d-yjmc): answered in the terminal at 12:39:17, still up 26 s later.
const askAnswered = require("./ask-answered.cjs");
const ASK_SWEEP_MIN_MS = 25_000;
let askSweepAt = 0;
let askSweepBusy = false;
function sweepAnsweredAsks(cards = openDecisions) {
  const now = Date.now();
  if (askSweepBusy || now - askSweepAt < ASK_SWEEP_MIN_MS) return null;
  askSweepAt = now;
  askSweepBusy = true;
  const snapshot = Array.isArray(cards) ? cards.slice() : [];
  return askAnswered.sweepAsync(snapshot, {
    transcript: (card) => sessionContext.transcriptPath(card.sessionId, card.cwd),
    cancel: (id, note) => decisionCards.cancelCard(id, note),
  }).then((result) => {
    if (result.closed.length || result.failed.length) {
      debugLog(`answered-asks sweep: closed ${result.closed.join(",") || "none"}, failed ${result.failed.join(",") || "none"}`);
    }
    return result;
  }).catch((error) => {
    debugLog(`answered-asks sweep failed: ${String((error && error.message) || error)}`);
    return null;
  }).finally(() => {
    askSweepBusy = false;
  });
}

function decisionsWithSessions(cards = openDecisions) {
  const live = liveSessionMap();
  const endedIds = endedIdSet(cards);
  return cards.map((card) => {
    if (!card || !card.sessionId) return card;
    const row = live.get(card.sessionId);
    // `ended` is only true when this machine holds a trace of the session: a session that
    // ran in WSL or a container is "not running HERE", which says nothing about it.
    return { ...card, session: { live: Boolean(row), status: row ? row.status : "", name: row ? row.name : "", ended: !row && endedIds.has(card.id) } };
  });
}

function openCardById(id) {
  return typeof id === "string" && id ? openDecisions.find((c) => c && c.id === id) || null : null;
}

function deckSession(cardId) {
  const card = openCardById(cardId);
  if (!card) return { ok: false, error: "That card is no longer open." };
  if (!card.sessionId) return { ok: false, error: "This card did not come from a session." };
  const live = liveSessionMap().get(card.sessionId) || null;
  return sessionContext.readContext(card.sessionId, card.cwd, { live });
}

async function deckSessionAct(payload) {
  const { id, action, text } = payload || {};
  const card = openCardById(id);
  if (!card || !card.sessionId) return { ok: false, note: "That card is no longer open." };
  const live = liveSessionMap({ fresh: true }).get(card.sessionId) || null;
  let name = live && live.name ? live.name : "";
  if (!name) {
    const ctx = sessionContext.readContext(card.sessionId, card.cwd, { live, repo: "" });
    name = (ctx && ctx.ok && ctx.name) || "";
  }
  const what = String(action || "");
  if (what === "focus") {
    if (!live) return { ok: false, note: "It has ended. Resume it instead." };
    const r = await sessionContext.focusSessionTab(name);
    return r.ok
      ? { ok: true, via: "tab", note: `Brought "${r.tab || name}" to the front.` }
      : { ok: false, note: `Could not find its terminal tab (${r.error}).` };
  }
  if (what === "resume") {
    if (live) return { ok: false, note: "It is still open. Use Go to it." };
    const r = sessionContext.resumeSession({ sessionId: card.sessionId, cwd: card.cwd, title: name });
    return r.ok
      ? { ok: true, via: "resumed", note: "Reopened in a new terminal tab." }
      : { ok: false, note: `Could not reopen it (${r.error}).` };
  }
  if (what === "reply") {
    const body = String(text || "").trim().slice(0, 4000);
    if (!body) return { ok: false, note: "Nothing to send." };
    if (live) {
      // The mailbox is drained at the session's NEXT prompt (adk steerback) -- said
      // as exactly that, never "delivered".
      const ok = decisionCards.steerCard(card.id, body);
      if (ok) {
        void postToRelay(RELAY_CHANNEL, `steered ${card.id}: ${body.slice(0, 300)} (via desk session panel)`)
          .then(() => void refreshRelayFeed());
      }
      const f = await sessionContext.focusSessionTab(name);
      if (!ok) return { ok: false, via: f.ok ? "tab" : undefined, note: "awask did not start, so nothing was queued." };
      return f.ok
        ? { ok: true, via: "mailbox+tab", note: "Queued, and its tab is in front: it reads this at its next prompt." }
        : { ok: true, via: "mailbox", note: "Queued: it reads this at its next prompt." };
    }
    const r = sessionContext.resumeSession({ sessionId: card.sessionId, cwd: card.cwd, title: name, prompt: body });
    return r.ok
      ? { ok: true, via: "resumed", note: "Resumed in a new terminal tab with your message." }
      : { ok: false, note: `Could not reopen it (${r.error}).` };
  }
  return { ok: false, note: `unknown action ${what}` };
}

function deckState() {
  const counts = inboxCounts();
  return {
    // The fleet HOST (the WSL distro) as last judged by fleet_host.py -- a cache
    // read, never a wsl.exe spawn; null when nothing judged it in the last 15 min.
    fleetHost: require("./fleet-host-cache.cjs").readFleetHostSummary(),
    decisions: decisionsWithSessions(openDecisions),
    openCount: counts.waiting,
    totalCount: counts.total,
    // Cards whose asking session ended: listed in the Inbox under their own line, never in `openCount`.
    endedCount: counts.ended,
    // The split the flipper renders: needs-you ids pinned first, FYI ids
    // collapsed below it (decision-cards partitionCards).
    needsYouIds: needsYou.map((c) => c.id),
    fyiIds: (() => {
      // Cards from ended sessions ride in the collapsed list: never in the flipper's "N of M".
      try {
        const part = decisionCards.partitionCards(openDecisions, { ended: endedIdSet(openDecisions) });
        return [...part.fyi, ...part.ended].map((c) => c.id);
      } catch { return []; }
    })(),
    deskVisible: Boolean(
      avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible(),
    ),
    slots: [...avatarSlots.entries()].map(([slotId, info]) => ({
      slotId,
      name: info.name,
      agent: info.agent || "",
    })),
    agents: listAgents(),
    // The fleet-at-a-glance data the owner asked for (2026-08-25): roster
    // agents WITH their assigned avatars, and the installed character roster
    // count — one stop for fleet/roster/avatars/settings, not a launch button.
    characters: listCharacters(),
    // Where each character's model file actually LIVES, as a file:// URL the
    // renderer can load. Only main knows the real roster root (it moves with
    // DESK_ROSTER_DIR and differs in a packaged app), so the deck never
    // constructs these paths itself — the thumbnail renderer consumes them.
    characterModels: Object.fromEntries(
      listCharacters()
        .map((name) => [name, characterModelUrl(name)])
        .filter(([, url]) => Boolean(url)),
    ),
    activeCharacter: getActiveCharacter() || "",
    agentCharacters: Object.fromEntries(
      listAgents().map((agent) => [agent, getAgentAvatar(agent) || ""]),
    ),
    // The relay channel the sessions coordinate on — the desk is the cockpit,
    // and a cockpit that cannot see #agents is a window onto half the fleet
    // (owner: "why would awask + awdesk not be integrated into awrelay").
    relay: relayFeed,
    relayChannel: RELAY_CHANNEL,
    // awrise's scheduled jobs + whether its clock is still ticking. A green job
    // list with no ticks is the failure that hides itself, so the liveness
    // fields ride on the same object the rows do.
    wakes: wakesFeed,
    // The local room (awdk daemon): command requests/replies beside every
    // session's tool calls — the half of the company room that outlives the fleet.
    room: roomFeed,
    roomStatus: roomPublisher ? (roomPublisher.lastError || "ok") : "not started",
    roomStage: roomStageHost.status(),
    relayPoller: relayPoller ? relayPoller.status() : null,
    // The Inbox's "See in Space" links render only when this build has the pane.
    spaceAvailable: Boolean(spacePane()),
  };
}

/**
 * The names a card's session's terminal tab may carry, most trusted first: the live
 * session file (what Windows Terminal shows), then the journal's latest title (a rename
 * can reach one before the other). [] when unknown.
 */
function cardSessionName(card) {
  // The id lives in `source.session_id` on every card awask/awdk writes today (measured
  // 2026-11-17: all open cards had `sessionId: null`), so reading the top-level field
  // alone made "Open the session" flash "no name" for every terminal card, every click.
  const sid = tuiAnswer.sessionIdOf(card);
  if (!sid) return [];
  const live = liveSessionMap({ fresh: true }).get(sid) || null;
  const names = [];
  if (live && live.name) names.push(live.name);
  const cwd = card.cwd || (card.source && card.source.cwd) || "";
  const ctx = sessionContext.readContext(sid, cwd, { live, repo: "" });
  if (ctx && ctx.ok && ctx.name && !names.includes(ctx.name)) names.push(ctx.name);
  return names;
}

/**
 * Answer an open card from a desk surface -- the ONE answer path. The deck, the
 * console Inbox (desk:deck-answer) and the browser side panel's Agents tab
 * (browser-window setAgentsHost) all land here, so a destructive card is routed
 * to the signed approval window from every surface, never to awask unsigned.
 * `parent` is the window the approval dialog belongs to.
 */
function answerDeckCard(id, choice, parent, note = "") {
  // A destructive card (awstorage proposal/plan) is approved only by a SIGNED
  // answer, which needs a fresh passkey session: open Veil's /approve page
  // (Windows Hello) instead of the unsigned `awask answer`. The route is
  // decided from the card FILE, never from the renderer's payload. Reject and
  // ordinary cards keep using awask. {pending:true} = the answer lands when
  // the owner finishes in that window; the watcher then drops the card.
  if (typeof id === "string" && typeof choice === "string" && choice) {
    // Off the fleet PC there is no card file: the raw card the gateway returned
    // (decision-cards rawCard) decides the route instead, so a destructive card
    // still goes to the signed window rather than an unsigned answer.
    const raw = decisionCards.rawCard(id) || signedApproval.readCardRaw(id, decisionCards.storeDir());
    if (signedApproval.answerRoute(raw, choice) === "window") {
      try {
        signedApproval.openApproveWindow({
          BrowserWindow,
          parent: parent && !parent.isDestroyed() ? parent : null,
          url: signedApproval.approveUrl(id, choice),
          card: raw,
          log: debugLog,
        });
        return { pending: true, via: "approve-window" };
      } catch (err) {
        debugLog(`[approve] window failed for ${id}: ${err && err.message}`);
        return false;
      }
    }
  }
  // After the signed route: a Claude Code terminal ask (`tui:<n>` / `tui:type`).
  // Nothing can type into the terminal (measured 2026-11-08), so this brings the
  // session's tab to the front and NEVER records a number answer as delivered
  // (tui-answer.cjs). Resolves true for "open it", else {ok:false, flash}.
  const tuiCard = openCardById(id);
  if (tuiCard && tuiAnswer.tuiAction(tuiCard, choice)) {
    return tuiAnswer.answerInTerminal(tuiCard, choice, {
      sessionName: cardSessionName,
      type: (name, keys) => tuiAnswer.typeIntoSession(name, keys),
      record: (cardId, key, why) => decisionCards.answerCard(cardId, key, note || why),
    }).then((r) => {
      if (!r.ok) {
        debugLog(`[tui-answer] ${id} ${choice}: ${r.error}`);
        return { ok: false, flash: r.flash, error: r.error };
      }
      void postToRelay(RELAY_CHANNEL, `opened the session for ${id} (via desk)`)
        .then(() => void refreshRelayFeed());
      return true;
    });
  }
  const ok = note ? decisionCards.answerCard(id, choice, note) : decisionCards.answerCard(id, choice);
  if (ok) {
    // Phone notifications -> Fairies -> Decisions (2026-11-27): forward reply/action/dismiss
    // back to the phone or open the app inside awdesk's Virtual Phone.
    if (phoneNotifications) {
      try { phoneNotifications.onCardAnswered(id, choice, note); } catch { /* best-effort */ }
    }
    // The loop closes only if the SESSIONS see the answer: post it to the
    // coordination channel the fleet already reads. Best-effort — a quiet
    // relay must never make the answer look undone.
    void postToRelay(RELAY_CHANNEL, `answered ${id}: ${choice} (via desk)`).then(() => {
      void refreshRelayFeed();
    });
  }
  return ok;
}

/** Push fresh state to every window rendering the deck feed. */
function sendDeckState() {
  const event = { type: "deck-state", ...deckState() };
  if (deckWindow && !deckWindow.isDestroyed()) {
    deckWindow.webContents.send("desk:event", event);
  }
  // The chat window renders the SAME feed; without this push a sent
  // message never appears in the list the sender is looking at.
  if (chatWindow && !chatWindow.isDestroyed()) {
    chatWindow.webContents.send("desk:event", event);
  }
  // The Inbox / Chat / Characters / Space pages as aither:// tabs render the same feed.
  browserWindow.sendToInternalTabs("desk:event", deckStateForInternal(event));
  // The legacy console's Space frame (the same per-frame send as broadcastAppearance):
  // its asks glow from this feed.
  sendToConsolePaneFrames("space=1", "desk:event", event);
}

/** The universe client for the space pane, one per desk (main-side TTL 15 s). */
let spaceClientInstance = null;
function spaceClient() {
  if (!spaceClientInstance) {
    spaceClientInstance = createSpaceClient({
      store: require("./last-good-cache.cjs").deskCache(),
      // Veil down or signed out: read the same universe straight from Genesis on the fleet.
      fetchLocal: defaultLocalFetcher(),
      // The cached verdict only, WITH its time: a pane poll must never spawn a fleet
      // probe, and space-client lets it win only while fresh (deskFleetVerdict).
      fleetStatus: () => {
        const control = getFleetControl();
        return { verdict: control.lastStatus, at: control.lastStatusAt, changedAt: control.lastChangeAt };
      },
    });
  }
  return spaceClientInstance;
}

/**
 * deck-state for a page on an aither:// origin: the character models it cannot
 * load as file:// URLs are re-addressed to its own /_models/ route
 * (browser-internal internalModelUrls; main's modelFile resolves them back).
 */
function deckStateForInternal(state) {
  return { ...state, characterModels: browserInternal.internalModelUrls(state.characterModels) };
}

/** deckState() for whoever asked: an aither:// sender gets its re-addressed copy. */
function deckStateFor(sender) {
  const state = deckState();
  let url;
  try {
    url = sender && typeof sender.getURL === "function" ? sender.getURL() : "";
  } catch {
    url = "";
  }
  return browserInternal.isInternalUrl(url) ? deckStateForInternal(state) : state;
}

// Feed the Aitheros Online overlay the same snapshot the deck panel consumes, so the
// shell can render decision cards / slots / agents — the Veil side listens for
// { __aither: 'desk-state' } postMessages (relayed by living-desktop-preload.cjs).
// Polled lightly: deckState() is cheap and the overlay is a separate renderer, so
// nothing here can lag the avatar window.
// Slice 23: while the overlay is up, the Aither Browser is a window OF AitherOS Online
// (browser-in-online.cjs): the OS draws its frame, the browser is laid over the body.
const browserInOnline = createBrowserInOnline({ browser: () => browserWindow.getWindow() });
setDeskStateProvider(() => ({ ...deckState(), browser: overlayBrowserHost.browserSummary(browserWindow.getState()),
  // Which desk-command ids this desk answers: Veil's dock draws Hide / Quit only when listed
  // (desk-window-controls.tsx), so an older desk that would refuse them shows no dead button.
  commands: overlayBrowserHost.DESK_COMMANDS }));
// This computer's local node, started and supervised on the user's click (local-node.cjs).
// Its :8362 harness daemon (awsh) also auto-boots transparently at launch when installed.
const localNode = require("./local-node.cjs").createLocalNode({ log: (line) => console.log(`[desk] ${line}`) });
// AitherOS Online on the desk drives and reads the Aither Browser through the SAME
// agent dispatcher every MCP browser_* tool uses (gate + tab ownership), and its
// card runs only overlay-browser-host's allowlisted commands.
setOverlayHost({
  page: (msg) => overlayBrowserHost.hostPageAction(browserWindow.browserAgent({ askAgent: browserAskAgent }), msg),
  context: async () => {
    const { page, by } = await browserWindow.screenPage();
    return overlayBrowserHost.hostContext(page, by);
  },
  // One identity: the Online session's platform bearer (browser-overlay.cjs token()).
  token: () => browserWindow.onlineToken(),
  // One thread: the conversation every surface shares (desk-thread.cjs).
  thread: () => browserWindow.getDeskThread(),
  // Local-node calls from a desk-hosted OS page: the awconnect overlay's own allowlist.
  local: (msg) => browserWindow.overlayAnswer(msg),
  // "Start on this PC": the desk starts and supervises the node itself (local-node.cjs).
  supervisor: (msg) => localNode.call(msg),
  // The browser as an OS window of the overlay (aither-host/1 desk-window).
  window: (msg, overlay) => browserInOnline.apply(msg, overlay),
  // aither-host/1 desk-browse: the OS's Browser app opens a URL HERE, in a new OWNER
  // tab -- the same act (and the same URL policy) as the bridge's POST /browser/open,
  // so no remote AitherBrowser session is needed inside the desk.
  browse: (url) => {
    const verdict = browserPolicy.sanitizeUrl(url);
    if (!verdict.ok) return { ok: false, error: verdict.reason };
    browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
    pushDeskState();
    return { ok: true, url: verdict.url };
  },
  // window.aitherDeskVerbs from a desk-hosted Veil page (living-desktop-preload.cjs).
  deskVerb: (verb, msg) => {
    if (verb === "pin") {
      const item = msg && msg.item && typeof msg.item === "object" ? msg.item : null;
      if (!item) return { ok: false, error: "pin needs a card {kind, src, title}" };
      // A url/youtube/gif/image card is re-derived from its address (a Veil page sends
      // the watch URL for YouTube); app/note/widget cards go through normalizePinItem.
      const fromUrl = ["url", "youtube", "gif", "image"].includes(item.kind)
        ? require("./pin-item.cjs").pinItemFromUrl(String(item.src || ""), { title: item.title || "" }) : null;
      const verdict = require("./pins-window.cjs").addPin(fromUrl || item);
      return verdict.ok ? { ok: true, id: verdict.pin.id } : { ok: false, error: verdict.reason };
    }
    if (verb === "ink") { require("./ink-window.cjs").toggleDraw(); return { ok: true }; }
    if (verb === "gif") return require("./gif-picker-window.cjs").openGifPicker(String((msg && msg.query) || ""));
    if (verb === "canvas") {
      if (commandRegistry.byId("canvas.open")) return runCommand("canvas.open", undefined, { surface: "online" }) || { ok: true };
      return boardsWindow.createBoard();
    }
    return { ok: false, error: "unknown desk verb" };
  },
  command: (id) => {
    if (!overlayBrowserHost.allowedCommand(id)) return;
    if (id === "desk.hide") return void hideLivingDesktop();
    if (id === "desk.quit") {
      isQuitting = true;
      return void app.quit();
    }
    if (id === "terminal-dock.toggle") {
      // The dock lives in the browser window: raise it first, then flip the dock.
      if (!browserWindow.isBrowserWindowOpen()) browserWindow.createBrowserWindow({ askAgent: browserAskAgent });
      browserWindow.dockAction("toggle");
    } else if (id === "browser.open") browserWindow.createBrowserWindow({ askAgent: browserAskAgent });
    else if (id === "browser.takeover") browserWindow.getGate().takeOver();
    else if (id === "browser.handback") browserWindow.getGate().handBack();
    pushDeskState();
  },
});
// The browser's pinned Online tab hosts the same planes (full context in the browser too).
setExtraHosts(() => browserWindow.deskHostContents());
// One thread: whoever moved it (an OS page, the overlay over a web tab, the connect panel's
// first persisted answer), every desk-hosted OS page follows.
browserWindow.getDeskThread().onChange((threadId) => pushHostThread(threadId));
const deskStateTimer = setInterval(() => {
  if (isQuitting || !bgHibernation.hasVisibleWindow(BrowserWindow)) return;
  pushDeskState();
}, 5000);
deskStateTimer.unref?.();
// The browser side panel's Agents tab (connect-panel.html): the same session
// directory, open cards and room feed the desk already holds, and the same answer
// path as the Inbox. agents-panel.cjs shapes it; awconnect-next renders that shape.
browserWindow.setAgentsHost(agentsPanel.createAgentsSource({
  listSessions: () => require("./sessions-client.cjs").listSessions(),
  getCards: () => openDecisions,
  getRoom: () => roomFeed,
  getRoomStatus: () => (roomPublisher ? (roomPublisher.lastError || "ok") : "not started"),
  // Wrapped by createAgentsSource: an answered id stays unanswerable until the
  // decision watcher drops the card (awask's success is "spawned", not "took it").
  answer: (id, choice, parent) => Promise.resolve(answerDeckCard(id, choice, parent)).then((result) => {
    if (result && typeof result === "object" && result.pending) return { ok: true, pending: true, via: result.via };
    if (result && typeof result === "object" && result.ok === false) return { ok: false, error: result.flash || result.error };
    return result ? { ok: true } : { ok: false, error: "awask did not take the answer" };
  }),
}));

// The layers (owner, 2026-10-04: "awsh -> awdesk/avatar -> browser -> AitherOS Online
// overlay"). The avatar docks into the browser rail and follows it; the rail pops
// THE menu (the tray's) and runs its allowlisted commands through runCommand.
const AVATAR_DOCK_PATH = () => path.join(app.getPath("userData"), "avatar-dock.json");
/** The one store the dock and the display mode share: read as TEXT, merged on write,
 *  so `{docked}` and `{displayMode, displaySwarm}` never overwrite each other. */
function readAvatarDockFile() {
  try { return fs.readFileSync(AVATAR_DOCK_PATH(), "utf-8"); } catch { return ""; }
}
function writeAvatarDockText(text) {
  try {
    fs.mkdirSync(path.dirname(AVATAR_DOCK_PATH()), { recursive: true });
    const tmp = `${AVATAR_DOCK_PATH()}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, text, "utf-8");
    fs.renameSync(tmp, AVATAR_DOCK_PATH());
  } catch { /* best-effort: the next launch docks and draws as defaults */ }
}
/** The companion store (~/.aither/desk-companion.json) as TEXT: the second half of
 *  the display-mode question (display-mode.cjs resolveStore). */
function readCompanionStore() {
  try { return fs.readFileSync(COMPANION_FILE, "utf-8"); } catch { return ""; }
}
/** The display mode actually in force, resolved from BOTH stores by ONE rule.
 *
 *  A store written BEFORE this feature has no displayMode. The old answer guessed
 *  "avatar" whenever the companion switch said avatar -- which disagreed with a
 *  screen showing the fairy because the sticky `avatarHidden` was set. The resolver
 *  reads what is drawn instead, and `legacy` says the answer came from an older
 *  shape: the mode is then written back ONCE, so the menu never has to guess again. */
let displayMigrated = false;
function displaySettingsNow() {
  const dockText = readAvatarDockFile();
  let parsedDock = null;
  try {
    const raw = JSON.parse(String(dockText || ""));
    if (raw && typeof raw === "object" && !Array.isArray(raw)) parsedDock = raw;
  } catch { /* ignore */ }
  // One-time migration: retire legacy pre-single-fairy "swarm" cluster configs onto the
  // singular "fairy" companion while preserving any later explicit user choice.
  if (parsedDock && parsedDock.singleFairyMigrated !== true) {
    const staleSwarm = String(parsedDock.displayMode || "").toLowerCase() === "swarm"
      || String(parsedDock.preDrawerMode || "").toLowerCase() === "swarm";
    if (staleSwarm) {
      const migrated = {
        ...parsedDock,
        displayMode: String(parsedDock.displayMode || "").toLowerCase() === "swarm" ? "fairy" : parsedDock.displayMode,
        ...(String(parsedDock.preDrawerMode || "").toLowerCase() === "swarm" ? { preDrawerMode: "fairy" } : {}),
        singleFairyMigrated: true,
      };
      writeAvatarDockText(JSON.stringify(migrated));
      displayMigrated = true;
      return displayMode.resolveStore({ dockText: JSON.stringify(migrated), companionText: readCompanionStore() }).settings;
    }
  }
  const resolved = displayMode.resolveStore({ dockText, companionText: readCompanionStore() });
  if (resolved.legacy && !displayMigrated) {
    displayMigrated = true;
    // Best effort: a failed write leaves the resolver answering the same way.
    writeAvatarDockText(displayMode.writeStore(dockText, resolved.settings));
  }
  return resolved.settings;
}
function saveDisplaySettings(settings) {
  let merged = displayMode.writeStore(readAvatarDockFile(), settings);
  try {
    const obj = JSON.parse(merged);
    if (obj && typeof obj === "object" && !Array.isArray(obj)) {
      obj.singleFairyMigrated = true;
      merged = JSON.stringify(obj);
    }
  } catch { /* keep merged */ }
  writeAvatarDockText(merged);
  return displaySettingsNow();
}
/**
 * Apply + persist one display mode (owner 2026-11-20).
 *
 * The desk's ONE-surface rule (companion-surface.cjs, same day) has a declared
 * exception now: the owner's own display mode. `avatar` and `fairy` keep that plan;
 * `both`/`swarm` deliberately keep the body AND the ONE fairy cluster -- the mode IS
 * the exception, so they never go through setCompanionMode's stand-down.
 */
async function applyDisplayMode(mode) {
  await waitForAvatarGrow();
  const next = displayMode.normalize({ ...displaySettingsNow(), mode });
  const swarmWanted = displayMode.isSwarmMode(next.mode);
  const singular = displayMode.singularDefaults(next.mode);
  const bodyVisible = () => Boolean(avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible());
  if (next.mode === "fairy") {
    if (companionMode() !== "fairy") await setCompanionMode("fairy");
  } else if (next.mode === "avatar") {
    // An explicit `avatar` mode outranks the legacy sticky hide: `avatarHidden` was
    // set by an older "Hide avatar" click, and leaving it in force is what made the
    // menu tick "avatar only" over a fairy (owner's screenshot, 2026-11-20).
    setAvatarHiddenByOwner(false);
    if (companionMode() !== "avatar") await setCompanionMode("avatar");
    else if (!bodyVisible()) await showOverlay({ focus: false });
    else ensureAvatarOnScreen(avatarWindow);
  } else {
    // both/swarm: the body is its own surface. Singular `both` keeps one fairy;
    // only `swarm` enables multi-fairy swarm mode. Do NOT go through showOverlay/setCompanionMode --
    // both run the one-surface stand-down, which is exactly what this declared mode suspends.
    if (!isAvatarDisabledByEnv()) {
      try {
        fs.mkdirSync(path.dirname(COMPANION_FILE), { recursive: true });
        fs.writeFileSync(COMPANION_FILE, JSON.stringify({ ...readCompanionFile(), companion: "avatar" }));
      } catch { /* the mode still holds for this run */ }
      // A body that grew out of the fairy has no cluster to park: shrink her back first.
      try { if (orbWindow.expanded()) await orbWindow.collapseToFairy(); } catch { /* cosmetic */ }
      setAvatarHiddenByOwner(false);
      showBodyDirect();
    }
  }
  // The tick is ALWAYS the mode in force (owner 2026-11-20). A body that could not
  // be raised is not "avatar" -- the screen shows the fairy, so the applied state says
  // fairy. On hosts with AWDESK_DISABLE_AVATAR=1 (native awnix Linux), persist the
  // singular applied mode instead of writing back an unreachable swarm/body mode.
  const applied = next.mode !== "fairy" && !bodyVisible() ? { ...next, mode: "fairy" } : next;
  const effectiveSwarm = Boolean(swarmWanted && displayMode.isSwarmMode(applied.mode));
  const appliedSingular = effectiveSwarm ? singular : displayMode.singularDefaults(applied.mode);
  saveDisplaySettings(isAvatarDisabledByEnv() ? applied : next);
  try { orbWindow.setDisplayModeState(applied); } catch { /* orb not started yet (boot path) */ }
  // Gate showSwarm on effectiveSwarm AFTER resolving `applied` so an async showSwarm(true)
  // refresh can never race past a bodyless downgrade to "fairy" and resurrect Aither swarm.
  if (applied.mode !== "avatar") {
    try { void getSwarmHost().showSwarm(effectiveSwarm); } catch { /* swarm optional */ }
  }
  if (applied.mode === "fairy" || applied.mode === "both" || applied.mode === "swarm") {
    try { orbWindow.summonFairies({ at: screen.getCursorScreenPoint(), ...appliedSingular, swarm: effectiveSwarm }); } catch { /* not started */ }
  }
  if (tray) refreshTrayMenu();
  pushDeskState();
  return { ok: true, ...applied };
}
avatarDock = createAvatarDock({
  avatar: () => (avatarWindow && !avatarWindow.isDestroyed() ? avatarWindow : null),
  browser: () => browserWindow.getWindow(),
  slotRect: () => browserWindow.avatarSlotRect(),
  load: () => {
    try {
      return JSON.parse(fs.readFileSync(AVATAR_DOCK_PATH(), "utf-8")).docked !== false;
    } catch {
      return true; // the owner's ask: the avatar lives in the browser unless floated
    }
  },
  save: (docked) => {
    // Merge: the display mode lives in this same file (display-mode.cjs).
    let src;
    try { src = JSON.parse(readAvatarDockFile()); } catch { /* first run */ }
    writeAvatarDockText(JSON.stringify({ ...(src && typeof src === "object" ? src : {}), docked }));
  },
  onChange: () => {
    applyDockedCss();
    browserWindow.refreshShell();
    // Dedocking/docking re-parents a visible body: the fairy must still be the only
    // other thing on the desk for that instant (owner's one-surface rule).
    if (!avatarGrowing && avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()) {
      const dmode = displaySettingsNow().mode;
      if (dmode !== "both" && dmode !== "swarm" && !orbWindow.expanded()) {
        try { orbWindow.standDownForAvatar(); } catch { /* the fairy is not up */ }
      }
    }
    if (tray) refreshTrayMenu();
  },
});
/** The docked look (avatar-dock DOCKED_CSS): on while docked, off when floating, re-applied on a reload. */
let dockedCssKey = null;
let dockedCssFor = null;
async function applyDockedCss() {
  const win = avatarWindow && !avatarWindow.isDestroyed() ? avatarWindow : null;
  if (!win) return;
  const wc = win.webContents;
  const want = avatarDock.isDocked();
  if (dockedCssFor !== wc) { dockedCssKey = null; dockedCssFor = wc; }
  try {
    if (want && !dockedCssKey) dockedCssKey = await wc.insertCSS(DOCKED_CSS);
    else if (!want && dockedCssKey) {
      const key = dockedCssKey;
      dockedCssKey = null;
      await wc.removeInsertedCSS(key);
    }
  } catch { /* a page mid-load: did-finish-load applies it */ }
}
browserWindow.onGeometry((reason) => {
  if (reason === "closed") browserInOnline.browserClosed();
  if (reason === "closed") avatarDock.browserClosed();
  else avatarDock.sync();
});
// The desk's role from `adk link` (owner / member): owner-only rail rows read it. Cached,
// refreshed every 10 minutes; unknown is "not owner".
let linkedRole = null;
async function refreshLinkedRole() {
  try {
    const r = await require("./link-client.cjs").linkStatus();
    linkedRole = r && r.ok && r.data && r.data.linked ? String(r.data.role || "") : null;
  } catch {
    linkedRole = null;
  }
  browserWindow.refreshShell();
}
void refreshLinkedRole();
setInterval(() => void refreshLinkedRole(), 10 * 60 * 1000).unref?.();
// One taskbar owner: the browser's strip hides while the desktop overlay (and its dock) is up.
require("./living-desktop-window.cjs").onVisibilityChange(() => {
  browserWindow.refreshShell();
  // Online went away: the browser is its own window again, where it was before.
  if (!require("./living-desktop-window.cjs").isOverlayVisible()) browserInOnline.detach();
  pushDeskState();
  // The bead rail steps aside while the overlay's dock is up (command-registry rowsFor).
  if (avatarWindow && !avatarWindow.isDestroyed()) avatarWindow.webContents.send("desk:event", { type: "beads-changed" });
});
browserWindow.setShellHost({
  isOwner: () => linkedRole === "owner",
  signedIn: () => Boolean(desktopAccount() && desktopAccount().signedIn),
  docked: () => avatarDock.isDocked(),
  overlayVisible: () => Boolean(desktopStatus().overlay.visible),
  popupMenu: (win) => Menu.buildFromTemplate(trayTemplateNow()).popup({ window: win }),
  // The tab menu hands an argument too (pins.tab: the tab id); rail rows send none.
  run: (id, arg) => runCommand(id, arg, { surface: "browser-rail" }),
  // Read aloud from the browser: AitherVoice through the desk's one speech path (the
  // master/actor faders, mutes and pronunciation apply), in the docked body's voice.
  speak: (text) => speakAloud(String(text || "").slice(0, 2000)),
});

/** Poll #agents for the deck's relay section. [] on refusal — the section
 *  renders "relay unavailable" rather than pretending the channel is empty. */
async function refreshRelayFeed() {
  const rows = await fetchRelayHistory();
  // An agent that posted since the last read: its companion fairy flashes
  // (agent-fairy.cjs presence, owner 2026-11-09). The first read only sets the mark.
  for (const agent of agentPresence.newPosters(rows, relaySeenAt)) {
    try { orbWindow.noteAgentPosted(agent); } catch { /* cosmetic */ }
  }
  relaySeenAt = agentPresence.latestAt(rows, relaySeenAt);
  relayFeed = rows;
  sendDeckState();
}

/** The newest relay message time already seen (0 = never read). */
let relaySeenAt = 0;

/**
 * Who is active on the platform, for the fairy's swarm: ONE read of Atlas'
 * presence (GET /atlas/presence through the gateway's atlas_presence tool), which is
 * itself built from the company board in Pulse + the Discord bot roster -- no
 * per-source poller here. A failed read keeps the last list. The live Claude Code
 * sessions on THIS machine join it, one companion each (owner 2026-11-10: "what about
 * discord fairies vs local fairy vs claude/terminal fairies") -- read from the same
 * ~/.claude/sessions list the Inbox session panel uses, so they show even when the
 * platform read fails.
 */
let platformPresence = [];
async function refreshAgentPresence() {
  const snap = await atlasPresence();
  if (snap && snap.ok && snap.presence && Array.isArray(snap.presence.agents)) {
    platformPresence = snap.presence.agents;
  }
  let sessions = [];
  try { sessions = agentPresence.sessionPresence(sessionContext.liveSessions()); } catch { /* none */ }
  try {
    // The swarm reads its own sources (the bots, sessions, remotes) and publishes the merge.
    const host = getSwarmHost();
    host.withBase([...platformPresence, ...sessions]);
    await host.refresh();
  } catch {
    try { orbWindow.setPresence([...platformPresence, ...sessions]); } catch { /* the fairy is cosmetic */ }
  }
  return snap;
}

/**
 * A link a desk door opens (owner 2026-11-16: "no option for aitherbrowser?"):
 * link-opener.cjs decides -- an Aitherium URL goes to AitherBrowser, anything else to
 * the system browser; `prefer` ("aither" | "system") is an explicit pick.
 */
function openLinkFromDesk(url, prefer = "") {
  return require("./link-opener.cjs").openLink(url, {
    prefer,
    openAither: (u) => {
      const verdict = browserPolicy.sanitizeUrl(u);
      if (!verdict.ok) return { ok: false, error: verdict.reason };
      browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
      return { ok: true };
    },
    openSystem: (u) => { void shell.openExternal(u); return { ok: true }; },
  });
}

/**
 * AitherBrowser in Windows' "open with" list. The HKCU registration was written only
 * by "Make Aither your default browser...", so the chooser never offered it (measured
 * 2026-11-16: no AitherBrowserURL key). Registering does NOT make it the default --
 * only the person picks that in Settings -- so the desk registers itself quietly at
 * start when it is not registered (or points at another build). Skipped for smoke and
 * scratch runs (AWDESK_NO_BROWSER_REGISTER=1), which must not repoint the owner's.
 */
async function ensureAitherBrowserListed() {
  if (process.platform !== "win32" || process.env.AWDESK_NO_BROWSER_REGISTER === "1") return { ok: false, skipped: true };
  try {
    const reg = require("./browser-default.cjs").createDefaultBrowser({
      exe: process.execPath, appArgs: app.isPackaged ? [] : [app.getAppPath()],
    });
    if (await reg.registered()) return { ok: true, already: true };
    const r = await reg.register({ openSettings: false });
    debugLog(`[browser] AitherBrowser ${r.ok ? "listed in Windows' open-with" : `not listed: ${r.error}`}`);
    return r;
  } catch (error) {
    return { ok: false, error: String((error && error.message) || error) };
  }
}

/**
 * The fairy cluster's session fairies (fairy-cluster.cjs): one per live agent session,
 * read every 15 s so an ended session's fairy leaves inside ~30 s. Two sources merged
 * by session id: this machine's Claude Code tabs (pid-checked) and the awsh harness
 * daemon's unified list (its own sessions + discovered tabs; "exited" rows drop). A
 * daemon that does not answer keeps its last rows for 30 s, then they are reaped.
 */
let clusterDaemonRows = [];
let clusterDaemonAt = 0;
let clusterSessionsBusy = false;
let clusterIdleSkip = 0;
async function refreshClusterSessions() {
  if (clusterSessionsBusy || isQuitting) return;
  if (!bgHibernation.hasVisibleWindow(BrowserWindow)) {
    clusterIdleSkip = (clusterIdleSkip + 1) % 5; // 6s active -> 30s while hibernated
    if (clusterIdleSkip !== 0) return;
  } else {
    clusterIdleSkip = 0;
  }
  clusterSessionsBusy = true;
  try {
    const checked = sessionContext.liveSessionsChecked();
    let daemon = null;
    try { daemon = await require("./sessions-client.cjs").listSessions({ timeoutMs: 4000 }); } catch { daemon = null; }
    const now = Date.now();
    if (daemon && daemon.ok) {
      clusterDaemonRows = daemon.sessions;
      clusterDaemonAt = now;
    } else if (now - clusterDaemonAt > 30_000) {
      clusterDaemonRows = [];
    }
    orbWindow.setClusterSessions([checked.live, clusterDaemonRows], { ok: checked.judged || Boolean(daemon && daemon.ok) });
  } catch { /* the cluster is cosmetic; the next tick tries again */ } finally {
    clusterSessionsBusy = false;
  }
}

/**
 * The chat with one agent: the deck's per-agent chat (the relay thread under its
 * newest #agents message, the same persona its Discord bot speaks as). The deck
 * also offers the thread the board names (a Discord or GitHub thread) and its
 * Discord DM. Returns true when a surface took it.
 */
function openAgentChat(agent, links = {}) {
  const event = {
    type: "deck:open-chat",
    agent: String(agent || ""),
    threadUrl: String((links && links.threadUrl) || ""),
    dmUrl: String((links && links.dmUrl) || ""),
  };
  if (!event.agent) return false;
  if (deckWindow && !deckWindow.isDestroyed()) {
    deckWindow.show();
    deckWindow.focus();
    deckWindow.webContents.send("desk:event", event);
    return true;
  }
  const opened = openConsole("cards", null) !== false;
  try { browserWindow.sendToInternalTabs("desk:event", event); } catch { /* no browser yet */ }
  // A tab that is still loading misses the first send: say it again once it is up.
  setTimeout(() => {
    try { browserWindow.sendToInternalTabs("desk:event", event); } catch { /* no browser */ }
  }, 1500).unref?.();
  return opened;
}

/** Pull the wake list from the harness daemon. Keeps the previous snapshot so
 *  an unreachable daemon renders as "stale, showing X from N ago" instead of an
 *  empty list that reads as "no jobs configured". */
async function refreshWakesFeed() {
  const before = wakesFeedClient.feedSignature(wakesFeed);
  wakesFeed = await wakesFeedClient.fetchWakes({ previous: wakesFeed, nowMs: Date.now() });
  if (wakesFeedClient.feedSignature(wakesFeed) !== before) sendDeckState();
}

/** The local room's chat-like rows (command requests/replies, agent messages)
 *  from the awdk daemon — the half of the company room that does not need the
 *  fleet. [] when the daemon is down; the chat window says so. */
async function refreshRoomFeed() {
  if (!roomPublisher) return;
  const rows = await roomPublisher.recentChat({ limit: 60 });
  const changed = rows.length !== roomFeed.length || (rows.length && rows[rows.length - 1].id !== roomFeed[roomFeed.length - 1]?.id);
  roomFeed = rows;
  if (changed) sendDeckState();
}

/** Push the open-count badge to the avatar window's floating beads. */
function sendDecisionBadge() {
  if (!avatarWindow || avatarWindow.isDestroyed()) return;
  avatarWindow.webContents.send("desk:event", {
    type: "decisions-changed",
    openCount: inboxCounts().waiting,
    totalCount: inboxCounts().total,
  });
}

/** The Desk panel — a frameless always-on-top window that opens beside the avatar
 *  on right-click. Same bundle as the avatar scene (`?deck=1`), same preload, so
 *  it shares the bridge and every future awdesk rename moves it along for free. */
function createDeckWindow() {
  if (deckWindow && !deckWindow.isDestroyed()) {
    deckWindow.show();
    deckWindow.focus();
    return deckWindow;
  }
  const workArea = screen.getPrimaryDisplay().workArea;
  const base =
    avatarWindow && !avatarWindow.isDestroyed() ? avatarWindow.getBounds() : null;
  const width = 460;
  const height = 700;
  let x = base ? base.x + base.width + 10 : workArea.x + workArea.width - width - 40;
  let y = base ? base.y : workArea.y + 80;
  // If the avatar sits against the right edge, open to its LEFT instead of off-screen.
  if (x + width > workArea.x + workArea.width) {
    x = Math.max(workArea.x + 8, base ? base.x - width - 10 : x);
  }
  y = Math.max(workArea.y + 8, Math.min(y, workArea.y + workArea.height - height - 8));

  deckWindow = new BrowserWindow({
    x,
    y,
    width,
    height,
    minWidth: 360,
    minHeight: 480,
    show: false,
    frame: false,
    transparent: true,
    backgroundColor: "#00000000",
    hasShadow: true,
    autoHideMenuBar: true,
    alwaysOnTop: true,
    // In the taskbar on purpose: an always-on-top frameless panel the owner
    // cannot find again once it loses focus is a trap, not a feature.
    skipTaskbar: false,
    title: PRODUCT_NAME,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  deckWindow.setAlwaysOnTop(true, "floating");
  deckWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  const deckUrl = rendererUrl() + (rendererUrl().includes("?") ? "&" : "?") + "deck=1";
  deckWindow.webContents.on("will-navigate", (event, targetUrl) => {
    if (!isAllowedRendererNavigation(targetUrl, deckUrl)) event.preventDefault();
  });
  deckWindow.webContents.on("console-message", (event) => {
    if (event.level >= 2) {
      debugLog(`[deck console] ${event.sourceId}:${event.lineNumber} — ${event.message}`);
    }
  });
  deckWindow.webContents.on("render-process-gone", (_event, details) => {
    debugLog("DECK RENDERER PROCESS GONE", details.reason, details.exitCode);
  });
  deckWindow.once("ready-to-show", () => {
    deckWindow.show();
    deckWindow.focus();
  });
  deckWindow.on("closed", () => {
    deckWindow = null;
  });
  void deckWindow.loadURL(deckUrl);
  return deckWindow;
}

function createChatWindow() {
  // The chat bead window (2026-08-25): the company-room relay + direct
  // threads in a DEDICATED chat surface — not the deck, not a terminal.
  if (chatWindow && !chatWindow.isDestroyed()) {
    chatWindow.show();
    chatWindow.focus();
    return chatWindow;
  }
  const workArea = screen.getPrimaryDisplay().workArea;
  const base =
    avatarWindow && !avatarWindow.isDestroyed() ? avatarWindow.getBounds() : null;
  const width = 420;
  const height = 640;
  let x = base ? base.x - width - 10 : workArea.x + 60;
  let y = base ? base.y : workArea.y + 80;
  if (x < workArea.x) {
    x = Math.min(workArea.x + workArea.width - width - 8,
      base ? base.x + base.width + 10 : x);
  }
  y = Math.max(workArea.y + 8, Math.min(y, workArea.y + workArea.height - height - 8));
  chatWindow = new BrowserWindow({
    x, y, width, height, minWidth: 340, minHeight: 420,
    show: false, frame: false, transparent: true, alwaysOnTop: true,
    skipTaskbar: false, title: `${PRODUCT_NAME} chat`,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true, nodeIntegration: false, sandbox: true,
    },
  });
  chatWindow.setAlwaysOnTop(true, "floating");
  chatWindow.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  const chatUrl =
    rendererUrl() + (rendererUrl().includes("?") ? "&" : "?") + "chat=1";
  chatWindow.webContents.on("will-navigate", (event, targetUrl) => {
    if (!isAllowedRendererNavigation(targetUrl, chatUrl)) event.preventDefault();
  });
  chatWindow.once("ready-to-show", () => {
    chatWindow.show();
    chatWindow.focus();
  });
  chatWindow.on("closed", () => {
    chatWindow = null;
  });
  void chatWindow.loadURL(chatUrl);
  return chatWindow;
}

/** ONE entry point for every fleet surface (window buttons, tray, bridge
 *  /fleet/*, MCP fleet_control, `game`): the verb lands on the single
 *  FleetControl so nothing can race a second mask/unmask pass. */
/** A menu row that changes the fleet: destructive verbs confirm first (a tray
 *  menu has no second click to arm), every verb raises the Fleet window so the
 *  outcome is SEEN, and the verdict lands in the tray tooltip. */
async function runFleetCommand(command) {
  const verb = command.fleet;
  if (command.destructive) {
    const { response } = await dialog.showMessageBox({
      type: "warning",
      buttons: ["Cancel", commandRegistry.labelOf(command)],
      defaultId: 0,
      cancelId: 0,
      message: commandRegistry.labelOf(command),
      detail: verb === "arc-stop"
        ? "Stops the ARC solver. The world model stays up; training pauses until ARC is started again."
        : "Stops the GPU models and routine runners. The rest of the fleet stays up.",
    });
    if (response !== 1) return;
  }
  const verdict = await fleetAction(verb, { fresh: verb === "arc-status" });
  if (verb.startsWith("arc-")) {
    const wm = verdict.world_model || {};
    const unitState = verdict.units && verdict.units["aither-arcsolver"];
    const summary = verdict.cannotJudge
      ? `ARC: could not look (${verdict.error || "no answer"})`
      : `ARC: ${verdict.verdict || (verdict.ok ? "OK" : "DEGRADED")}`
        + (unitState ? ` · solver ${typeof unitState === "string" ? unitState : (unitState.active || unitState.state || "?")}` : "")
        + (wm.train_steps != null ? ` · steps ${wm.train_steps}` : "")
        + ((verdict.problems || []).length ? ` · ${verdict.problems.join("; ")}` : "");
    console.log(`[desk] ${verb}: ${summary}`);
    tray?.setToolTip(summary);
    if (verb === "arc-status" && !command.destructive) {
      void dialog.showMessageBox({ type: verdict.ok ? "info" : "warning", message: summary,
        detail: (verdict.problems || []).join("\n") || undefined });
    }
  }
  return verdict;
}

/** A blog record from a menu or the palette. The verdict goes back to the
 *  caller; a tray click (nothing awaits it) gets a dialog instead. Nothing here
 *  publishes -- see blog-commands.cjs. */
/** Aeon's inner state from the gateway's sense_inner_state tool. Returned for the
 *  palette; a tray click (nothing awaits it) gets a dialog. */
async function runAeonStateCommand({ surface = "menu" } = {}) {
  const verdict = await readInnerState();
  console.log(`[desk] aeon.state: ${verdict.message}`);
  if (surface !== "palette") {
    void dialog.showMessageBox({
      type: verdict.ok ? "info" : "warning",
      title: "Aeon",
      message: verdict.message,
    });
  }
  return verdict;
}

/** Aeon's mood on the avatar's face (owner, 2026-10-03: integrate Aeon with the
 *  desk). One gateway read a minute; the word goes to every body as `aeon-mood`
 *  (src/hooks/aeonMood.ts eases the VRM expressions). A failed read keeps the
 *  last face rather than snapping to neutral. */
let aeonMoodTimer = null;
function startAeonMoodFeed(intervalMs = 60_000) {
  if (aeonMoodTimer) return;
  const tick = async () => {
    try {
      const verdict = await readInnerState();
      if (verdict.ok && verdict.state && verdict.state.mood) {
        sendToAvatar("aeon-mood", { mood: String(verdict.state.mood) });
        forwardToVam({ type: "aeon-mood", mood: String(verdict.state.mood) });
      }
    } catch (err) {
      debugLog("aeon-mood", String(err && err.message ? err.message : err));
    }
  };
  setTimeout(tick, 10_000);
  aeonMoodTimer = setInterval(tick, intervalMs);
}

async function runBlogMenuCommand(command, arg, { surface = "menu" } = {}) {
  const verdict = await runBlogCommand(command, arg, {
    openExternal: (url) => shell.openExternal(url),
  });
  console.log(`[desk] ${command.id}: ${verdict.message}`);
  if (surface !== "palette") {
    void dialog.showMessageBox({
      type: verdict.ok ? "info" : "warning",
      title: commandRegistry.labelOf(command),
      message: verdict.message || (verdict.ok ? "Done" : "Failed"),
    });
  }
  return verdict;
}

async function fleetAction(action, { fresh = false } = {}) {
  const control = getFleetControl();
  if (action === "open_panel" || action === "open") {
    createFleetWindow();
    return { ok: true, opened: true, summary: fleetSummaryCached() };
  }
  if (action === "status") {
    const verdict = await control.status(fresh ? { maxAgeMs: 0 } : {});
    return { ...verdict, summary: fleetSummaryCached() };
  }
  if (!Object.prototype.hasOwnProperty.call(require("./fleet-control.cjs").ACTIONS, action)) {
    return { ok: false, unknown: true, error: `unknown fleet action "${action}"` };
  }
  // Raise the window so the owner SEES a fleet-changing action an agent started.
  if (action !== "status") createFleetWindow();
  return control.run(action);
}

/** The Aither Browser's "Ask about this page": the SAME CommandAgent every other
 *  surface uses, forced onto the agent lane because the prompt carries untrusted
 *  page text (a page saying "gpu wake" must never run a fleet verb). */
function browserAskAgent(prompt) {
  return getCommandAgent(getFleetControl()).run(prompt, { source: "browser", lane: "agent" });
}

/** ONE entry point for every command surface (window, bridge, MCP): the request
 *  lands on the single CommandAgent so history and queue are consistent. */
async function commandAction(text, { source = "unknown" } = {}) {
  // Run through the shared CommandAgent WITHOUT spawning the legacy monochrome Electron Command popup
  const agentInstance = getCommandAgent(getFleetControl());
  return agentInstance.run(text, { source });
}

/**
 * The unified console: Command | Fleet | Cards | Chat in ONE window.
 *
 * Owner, 2026-09-08: "i would like a unified window with option to detach these
 * including the decision cards -- cant seem to get a wrangle on all of these pop
 * ups". Every creator below already existed; what did not exist was a host for
 * them. The console does not replace them -- it hands each pane BACK to its own
 * window on demand, and takes it back on reattach, which is why every entry
 * carries all three of open/close/isOpen. A detach with no way back would leave
 * the owner exactly where this started.
 *
 * Owner, 2026-10-04: "make the browser the console" (plan slice 9). openConsole is
 * now a SHIM: it raises the Aither Browser on aither://<pane>, with the Inbox,
 * AitherOS Online and Workspace pinned, and no second window. DESK_LEGACY_CONSOLE=1
 * brings the old console window back for rollback.
 *
 * @param pane   a console pane id (PANES in console-window.cjs); the Inbox when null
 * @param param  a focus parameter for the pane (a decision card id)
 * @returns truthy when a surface is showing that pane
 */
function openConsole(pane = null, param = null) {
  const legacy = browserInternal.legacyConsole();
  wireConsoleHost(legacy);
  if (legacy) return pane ? focusConsolePane(pane, param) : true;
  if (pane === "files" || pane === "strata") {
    createFilesWindow();
    return true;
  }
  if (pane === "chat") {
    if (encasingShell && typeof encasingShell.openRight === "function") {
      void encasingShell.openRight("connect", { focusTab: "chat" });
      return true;
    }
  }
  if (pane === "dreams" || pane === "sense" || pane === "daydream" || pane === "slumber") {
    if (encasingShell && typeof encasingShell.run === "function") {
      encasingShell.run("app.dreams");
      return true;
    }
  }
  if (pane === "fleet" || pane === "pulse" || pane === "command" || pane === "cmdctr") {
    if (encasingShell && typeof encasingShell.toggleMissionControl === "function") {
      encasingShell.toggleMissionControl(pane === "fleet" || pane === "pulse" ? "pulse" : "");
      return true;
    }
  }
  if (!pane) {
    // Owner 2026-12-07: "Open Aither" must open AitherOne / Living Workspace — NEVER the public marketing landing page.
    if (encasingShell && typeof encasingShell.run === "function") {
      encasingShell.run("app.aitherone");
      return true;
    }
  }
  const map = {
    cards: { url: "https://app.aitherium.com/decisions", title: "AitherOS Decisions", key: "decisions" },
    settings: { url: "https://app.aitherium.com/workspace/settings", title: "AitherOS Settings", key: "settings" },
    fleet: { url: "https://pulse.aitherium.com/", title: "Fleet Pulse", key: "pulse-web" },
    spend: { url: "https://app.aitherium.com/workspace/spend", title: "AitherOS Spend", key: "spend" },
    sessions: { url: "https://app.aitherium.com/solo?app=demi", title: "AitherOS Agents", key: "agents" },
    dreams: { url: "http://127.0.0.1:9446/dreams", title: "Dreams · Daydream · Slumber · AitherSense", key: "dreams" },
  };
  const entry = map[pane];
  if (entry && encasingShell && typeof encasingShell.openNativeAppWindow === "function") {
    encasingShell.openNativeAppWindow(entry.url, null, { width: 1320, height: 860, title: entry.title, key: entry.key });
    return true;
  }
  return browserWindow.openInternal(pane || "cards", param, { askAgent: browserAskAgent });
}

function wireConsoleHost(legacy) {
  // 🚩 Wire the pane handlers FIRST. Both pages talk to main the moment they load
  // -- fleet-control.html probes on load, command.html sends on the first Enter --
  // and their handlers used to be installed only as a side effect of creating the
  // standalone window. Opening the console without ever having opened those
  // windows produced a Fleet pane of em-dashes (identical to a fleet that is down)
  // and a Command pane that failed with "No handler registered for
  // 'desk:command-send'". Both surfaces LOOK finished while answering nothing.
  ensureFleetIpc();
  ensureCommandIpc(getFleetControl(), { createFleetWindow });
  ensureSessionsIpc();
  ensureOpsIpc();
  ensureSpendIpc();
  ensureFilesIpc();
  ensureSecretsIpc();
  ensurePlaneIpc();
  // The space pane: verbs run through the SAME FleetControl as the tray, the Fleet pane
  // and MCP; explore runs on the agent lane (a node's text can never become a fleet verb).
  ensureSpaceIpc({
    getControl: getFleetControl,
    client: spaceClient(),
    askAgent: (prompt) => getCommandAgent(getFleetControl()).run(prompt, { source: "space", lane: "agent" }),
    openInternal: (pane) => openConsole(pane),
    // Main's own open cards: a virtual moon (a card's subject with no node) is rebuilt from these.
    cards: () => openDecisions,
    // profile-add|remove / reclassify-edge: stack_profiles.py opens the PR; argv is built
    // in space-window.cjs from main's node, never from the page.
    runProfile: (argv) => runStackProfiles(argv),
    // unit-start / unit-park (the audit lens): fleet-inventory-distro.py on the fleet host.
    runUnit: (verb, unit) => require("./fleet-control.cjs").runUnitVerb(verb, unit),
    // The desk's OWN work as bodies (universe-client.cjs, slice 8 of the one-app plan): his
    // open tabs and windows, the agents working in them as ships, and the platform galaxies
    // the space pane already reads. A source that fails is reported in `degraded` and its
    // bodies DIM -- a map that empties itself when one reader breaks is a lie.
    universe: () => getUniverseBodies(),
  });
  ensureStageIpc(stagePaneImpl());
  // The Cast pane (U03/U07): who appears, and how they sound. Guarded --
  // cast-window.cjs may not exist on this box yet (see the guarded require
  // up top); the console still opens with every OTHER pane when it is absent.
  if (ensureCastIpc) {
    const castImpl = roomStageHost.castPaneImpl(roomStageDeps());
    // An `avatar` change (VRM <-> VaM) shows NOW, not at the next 15 s probe.
    const setActor = castImpl.setActor;
    castImpl.setActor = (args) => {
      const result = setActor(args);
      if (args && args.patch && Object.prototype.hasOwnProperty.call(args.patch, "avatar")) {
        void refreshAvatarSource();
      }
      return result;
    };
    ensureCastIpc(castImpl);
  }
  // And "close" inside a pane now closes the console (legacy) or that pane's
  // aither:// tab, rather than looking for a standalone window that does not exist
  // and silently doing nothing.
  const closePane = legacy ? closeConsole : (event) => browserWindow.closeInternalTabOf(event && event.sender);
  setFleetCloseFallback(closePane);
  setCommandCloseFallback(closePane);
  if (!legacy) {
    browserWindow.configureInternal({
      rendererUrl,
      // aither://desktop -- AitherOS Online at app.aitherium.com (the one page host;
      // DESK_ONLINE_URL overrides), signed in BEFORE it loads, in its partition. The
      // session cookie is the .aitherium.com domain cookie, so the app host sees it.
      hostedUrl: () => browserInternal.onlineUrl(),
      hostedPrepare: ensureDesktopSession,
      // aither://<view>/_models/<name>.vrm -- the deck's character thumbnails.
      modelFile: (name) => {
        const url = characterModelUrl(name);
        return url ? fileURLToPath(url) : null;
      },
    });
  }
  // Legacy: open the console window. Shim: its IPC only (appearance, palette), so
  // the aither:// pages get the same answers the console's frames did.
  return (legacy ? showConsole : ensureConsoleIpc)({
    rendererUrl,
    // A theme set from the Settings page repaints the browser's aither:// tabs too.
    onAppearance: (appearance) => browserWindow.sendToInternalTabs("desk:appearance-changed", appearance),
    // The palette reads the SAME registry the tray and the avatar menu render
    // from, with labels resolved against live counts, so it can never offer a
    // stale set -- and no capability is gesture-only again.
    commands: {
      // commandContext() -- the same facts the tray and a body's menu resolve
      // against. The palette used to build its own four-field copy, so it never
      // knew whether the overlay was open or which shortcuts were really bound.
      list: () => commandRegistry.paletteRows(commandContext()),
      // The palette awaits: a `prompt` record's typed argument rides along and
      // an async verdict (blog verbs) comes back as {ok, message} to show.
      run: (id, arg) => runCommand(id, arg, { surface: "palette" }),
    },
    windows: {
      command: {
        open: () => createCommandWindow(getFleetControl(), { createFleetWindow }),
        close: closeCommandWindow,
        isOpen: isCommandWindowOpen,
      },
      fleet: {
        open: () => createFleetWindow(),
        close: closeFleetWindow,
        isOpen: isFleetWindowOpen,
      },
      sessions: {
        open: () => createSessionsWindow(),
        close: closeSessionsWindow,
        isOpen: isSessionsWindowOpen,
      },
      ops: {
        open: () => createOpsWindow(),
        close: closeOpsWindow,
        isOpen: isOpsWindowOpen,
      },
      // The awsh layer has no detached twin: "detach" opens it in the browser.
      windows: {
        open: () => browserWindow.openInternal("windows", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      bricks: {
        open: () => browserWindow.openInternal("bricks", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      "local-ai": {
        open: () => browserWindow.openInternal("local-ai", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      business: {
        open: () => browserWindow.openInternal("business", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      extensions: {
        open: () => browserWindow.openInternal("extensions", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      // The browser's library pages live in the browser (browser-library-pages.cjs).
      history: {
        open: () => browserWindow.openInternal("history", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      bookmarks: {
        open: () => browserWindow.openInternal("bookmarks", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      downloads: {
        open: () => browserWindow.openInternal("downloads", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      permissions: {
        open: () => browserWindow.openInternal("permissions", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      "clear-data": {
        open: () => browserWindow.openInternal("clear-data", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      projects: {
        open: () => browserWindow.openInternal("projects", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      notebooks: {
        open: () => browserWindow.openInternal("notebooks", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      explore: {
        open: () => browserWindow.openInternal("explore", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      // The pin canvas lives in the browser (its app cards are live page views there).
      canvas: {
        open: () => browserWindow.openInternal("canvas", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      search: {
        open: () => browserWindow.openInternal("search", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      terminal: {
        open: () => require("./terminal-window.cjs").openTerminalWindow(),
        close: () => {},
        isOpen: () => false,
      },
      spend: {
        open: () => createSpendWindow(),
        close: closeSpendWindow,
        isOpen: isSpendWindowOpen,
      },
      files: {
        open: () => createFilesWindow(),
        close: closeFilesWindow,
        isOpen: isFilesWindowOpen,
      },
      secrets: {
        open: () => createSecretsWindow(),
        close: closeSecretsWindow,
        isOpen: isSecretsWindowOpen,
      },
      strata: {
        open: () => createPlaneWindow("strata"),
        close: () => closePlaneWindow("strata"),
        isOpen: () => isPlaneWindowOpen("strata"),
      },
      pulse: {
        open: () => createPlaneWindow("pulse"),
        close: () => closePlaneWindow("pulse"),
        isOpen: () => isPlaneWindowOpen("pulse"),
      },
      watch: {
        open: () => createPlaneWindow("watch"),
        close: () => closePlaneWindow("watch"),
        isOpen: () => isPlaneWindowOpen("watch"),
      },
      flux: {
        open: () => createPlaneWindow("flux"),
        close: () => closePlaneWindow("flux"),
        isOpen: () => isPlaneWindowOpen("flux"),
      },
      chronicle: {
        open: () => createPlaneWindow("chronicle"),
        close: () => closePlaneWindow("chronicle"),
        isOpen: () => isPlaneWindowOpen("chronicle"),
      },
      mesh: {
        open: () => createPlaneWindow("mesh"),
        close: () => closePlaneWindow("mesh"),
        isOpen: () => isPlaneWindowOpen("mesh"),
      },
      nexus: {
        open: () => createPlaneWindow("nexus"),
        close: () => closePlaneWindow("nexus"),
        isOpen: () => isPlaneWindowOpen("nexus"),
      },
      // The space pane has no standalone twin: "detach" opens it in the browser.
      space: {
        open: () => browserWindow.openInternal("space", null, { askAgent: browserAskAgent }),
        close: () => {},
        isOpen: () => false,
      },
      cards: {
        open: () => createDeckWindow(),
        close: () => {
          if (deckWindow && !deckWindow.isDestroyed()) deckWindow.close();
        },
        isOpen: () => Boolean(deckWindow && !deckWindow.isDestroyed()),
      },
      stage: {
        open: () => createStageWindow(),
        close: closeStageWindow,
        isOpen: isStageWindowOpen,
      },
      // U03 guarded (see the require up top): no detach target exists on a
      // box where cast-window.cjs has not landed yet -- open/close are then
      // no-ops and isOpen stays false, matching sessions' own "no detach
      // wiring yet" shape rather than throwing.
      cast: {
        open: () => (createCastWindow ? createCastWindow() : null),
        close: () => { if (closeCastWindow) closeCastWindow(); },
        isOpen: () => (isCastWindowOpen ? isCastWindowOpen() : false),
      },
      settings: {
        open: () => createSettingsWindow(),
        close: () => closeSettingsWindow(),
        isOpen: () => isSettingsWindowOpen(),
      },
      chat: {
        open: () => createChatWindow(),
        close: () => {
          if (chatWindow && !chatWindow.isDestroyed()) chatWindow.close();
        },
        isOpen: () => Boolean(chatWindow && !chatWindow.isDestroyed()),
      },
      // The Characters pane (owner, 2026-09-20): the inbox stopped carrying bodies, so the
      // spawn chips and the Models & Market grid live here. It is the SAME renderer and the
      // same deck window as the inbox -- one component with a view prop -- so detaching it
      // reuses createDeckWindow rather than opening a second subscription to the same bridge.
      gallery: {
        open: () => createGalleryWindow(),
        close: () => {
          if (galleryWindow && !galleryWindow.isDestroyed()) galleryWindow.close();
        },
        isOpen: () => Boolean(galleryWindow && !galleryWindow.isDestroyed()),
      },
      characters: {
        open: () => createDeckWindow(),
        close: () => {
          if (deckWindow && !deckWindow.isDestroyed()) deckWindow.close();
        },
        isOpen: () => Boolean(deckWindow && !deckWindow.isDestroyed()),
      },
      // The AitherDesktop shell -- the SAME aitherium.com desktop the standalone
      // app window shows, hosted here on its own session partition so the two are
      // one login rather than two. The OVERLAY is deliberately not a pane: it is a
      // transparent, click-through surface over the whole Windows desktop, and a
      // rectangle inside a window is not that. It stays a tray/protocol launcher.
      desktop: {
        open: () => showDesktopApp(),
        close: () => closeDesktopApp(),
        isOpen: () => isAppOpen(),
      },
    },
    urls: { desktop: desktopAppUrl },
    // The pane shares the overlay's partition; sign it in the way the overlay does
    // BEFORE it loads, or it renders the apex signed-out -- the landing page.
    prepare: { desktop: ensureDesktopSession },
    signIn: { desktop: portalLoginUrl },
    // The desk's own sign-in wins over the password page: one sign-in for auth.json,
    // the partition and the system browser.
    begin: { desktop: beginDesktopSignIn },
  });
}

// An aither:// page opened from the ADDRESS BAR or a link (not through openConsole)
// still gets its pane handlers and the renderer/hosted URLs: the browser asks first.
browserWindow.configureInternal({
  beforeInternal: () => {
    if (!browserInternal.legacyConsole()) wireConsoleHost(false);
  },
  // An aitherium.com tab opened before any aither:// page (Family from the rail) is
  // signed in before it loads too -- not only once the console host is wired.
  hostedPrepare: ensureDesktopSession,
  // The rail's Inbox and Fleet rows (space-home.cjs): null = the pane, as before.
  homeFor: (paneId) => spaceHomeTarget(paneId),
  isEncasingShellActive: () => encasingShell.isActive(),
});

// The Fleet page's "Open in Space" (fleet-window.cjs hands the raw link; we re-build it).
// The page shows the link only when this build has a Space pane (Boolean(spacePane())).
setFleetSpaceOpener((url) => openSpaceLink(url), () => Boolean(spacePane()));
// The Fleet window's network reads the SAME universe client as the Space pane.
setFleetUniverseSource((opts) => spaceClient().get(opts));

// The LAST independent popup source folds in (owner, 2026-09-08: "I WANT TO
// CONSOLIDATE AND DEDUPE"). A decision card had three unrelated homes -- awask's
// own Tk window, the deck panel, and now the console's Cards pane -- and none of
// them knew the others existed, so answering a card in one left it sitting open
// in another. The ladder is now explicit and every rung is a surface that already
// exists: the deck window if the Cards pane is DETACHED into it, otherwise the
// console, and awask's popup only when neither is there to take it.
decisionCards.setWindowRouter((_kind, id) => openInbox(id));
// The signed approval is the SAME surface on every desk path. A click already goes
// through answerDeckCard -> signedApproval.openApproveWindow; the launcher/palette
// answer (card-answer -> decisionCards.answerCard*) fell back to that module's
// shell.openExternal default, so one card opened the system browser and another an
// in-app window. Give decision-cards the same window (the browser it lands in has no
// persisted approve partition and no navigation guard).
decisionCards.setSignedAnswerOpener((url) => {
  try {
    signedApproval.openApproveWindow({ BrowserWindow, url, log: debugLog, readCard: (id) =>
      decisionCards.rawCard(id) || signedApproval.readCardRaw(id, decisionCards.storeDir()) });
  } catch (err) {
    debugLog(`[approve] window failed: ${err && err.message}`);
    try { require("electron").shell.openExternal(url); } catch { /* no browser either */ }
  }
});

/** Kid desk: one classroom window (the child's own Learn page and sprite) and a tray with
 *  "My classroom" and "My Space" only. See kid-desk.cjs. */
let kidDeskWindow = null;
/** Open or bring forward the one classroom window (the only window kid mode ever shows).
 *  `door` is a kid-desk door NAME ("classroom" | "space"); none = only bring it forward. */
function openKidClassroom(door = "") {
  if (!app.isReady()) return;
  kidDeskWindow = kidDesk.openClassroomWindow({ BrowserWindow }, { state: kidDeskMode(), existing: kidDeskWindow, door });
}
function startKidDesk() {
  const open = () => openKidClassroom();
  open();
  try {
    const iconPath = path.join(__dirname, "..", "build", "icon.png");
    tray = new Tray(nativeImage.createFromPath(iconPath).resize({ width: 20, height: 20 }));
    tray.setToolTip("My classroom");
    tray.setContextMenu(Menu.buildFromTemplate(kidDesk.kidTrayTemplate({
      openClassroom: () => openKidClassroom("classroom"),
      openSpace: () => openKidClassroom("space"),
    })));
    tray.on("click", open);
  } catch (error) {
    debugLog("kid desk tray unavailable", error?.message || error);
  }
  debugLog("kid desk mode on", kidDeskMode().source);
}

// ── Phone on the USB cable (owner, 2026-10-29) ──────────────────────────────
// phone-usb.cjs sees the phone through adb; phone-link.cjs serves it one 127.0.0.1
// server per cable, reversed onto the phone's 47937, behind the phone's own signed
// device hello and the owner's one-time approval here. Every action below calls a
// surface the desk already has; the allowlist is phone-link.cjs ACTIONS.
let phoneUsb = null;
let phoneLink = null;
let phoneMirror = null;
let phoneStream = null;
let phoneNotifications = null;
let phoneQr = null;
let phonePairQr = null;
let syncPhoneMeshRef = null;
let ensurePhoneMeshRef = null;

function phoneTrayRows() {
  if (!phoneUsb || !phoneLink) return [];
  const rows = require("./phone-link.cjs").trayItems(phoneUsb.phones(), phoneLink.links(), {
    use: (serial) => void openThisPhone(serial),
    unlink: (serial) => void unlinkPhone(serial),
    forget: (deviceId, serial) => { phoneLink.forget(deviceId); void unlinkPhone(serial); },
  });
  const firstSerial = (phoneUsb.phones()[0] && phoneUsb.phones()[0].serial) || "";
  const activeNotifs = phoneNotifications ? phoneNotifications.listActive().length : 0;
  const virtualRow = {
    label: activeNotifs > 0 ? `Virtual Phone (${activeNotifs} alert${activeNotifs === 1 ? "" : "s"})…` : "Virtual Phone…",
    click: () => void openThisPhone(firstSerial),
  };
  return [virtualRow, ...rows];
}

/** Link one cable: serve it, reverse the phone's port onto it, open Aither there. {ok, error?} */
async function usePhone(serial) {
  const phone = phoneUsb.phones().find((p) => p.serial === serial && p.state === "device");
  if (!phone) return { ok: false, error: "That phone is no longer connected over USB." };
  let result = { ok: true };
  try {
    const port = await phoneLink.openFor(serial, phone.model);
    const rev = await phoneUsb.reverse(serial, port);
    if (!rev.ok) throw new Error(`adb reverse failed: ${(rev.stderr || rev.error?.message || "").slice(0, 200)}`);
    const launched = await phoneUsb.launch(serial);
    if (!launched.ok) {
      console.warn(`[desk] phone link: could not open Aither on the phone: ${launched.stderr.slice(0, 200)}`);
      result = { ok: false, error: "Linked, but Aither would not open on the phone. Is the Aither app installed?" };
    }
  } catch (e) {
    phoneLink.closeFor(serial);
    result = { ok: false, error: String(e?.message || e) };
  }
  if (tray) refreshTrayMenu();
  return result;
}

async function unlinkPhone(serial) {
  phoneLink.closeFor(serial);
  await phoneUsb.unreverse(serial).catch(() => {});
  if (tray) refreshTrayMenu();
}

function buildAitherPhoneQr({ refresh = false } = {}) {
  if (!phoneLink) return null;
  const { lanAddressesOf, meshAddressOf, MESH_PORT } = require("./phone-link.cjs");
  const { makeAitherPairQr } = require("./phone-qr.cjs");
  const { defaultDeviceId } = require("./device-identity.cjs");
  const ifaces = require("node:os").networkInterfaces();
  const lanAddrs = lanAddressesOf(ifaces);
  const meshAddr = meshAddressOf(ifaces) || "";
  const active = !refresh && phoneLink.pairCodeStatus();
  const issued = active || phoneLink.issuePairCode({ ttlMs: 5 * 60_000 });
  if (typeof syncPhoneMeshRef === "function") syncPhoneMeshRef();
  const deskId = kvLendRuntime?.identity?.enrolled()?.deviceId || defaultDeviceId();
  const port = (phoneLink.meshAddress() && phoneLink.meshAddress().port) || MESH_PORT;
  const qr = makeAitherPairQr({
    deskId,
    deskName: require("node:os").hostname(),
    addrs: lanAddrs,
    meshAddr,
    port,
    code: issued.code,
  });
  phonePairQr = {
    ...qr,
    expiresAt: issued.expiresAt,
    message: "Open Aither on your phone → Scan QR. Works over Wi-Fi, Mesh, or Tunnel — no USB, no Developer Options.",
  };
  return phonePairQr;
}

/** The "Phone connected" toast, the tray row and the app all land here: ALWAYS a visible outcome. */
async function openThisPhone(serial) {
  const panel = require("./phone-panel.cjs");
  if (typeof ensurePhoneMeshRef === "function") {
    await ensurePhoneMeshRef().catch(() => null);
  }
  panel.openPhonePanel(serial);
  const phones = phoneUsb ? phoneUsb.phones() : [];
  const phone = (serial && phones.find((p) => p.serial === serial)) || phones[0] || null;
  const linked = phone && phoneLink && phoneLink.links().some((l) => l.serial === phone.serial);
  const wirelessConnected = Boolean(phoneStream && phoneStream.status().connected);
  if (!phone && !wirelessConnected) {
    buildAitherPhoneQr({ refresh: !phonePairQr });
  } else if (phone && phone.state === "device" && !linked) {
    await phoneAct(phone.serial, "link");
  }
  void panel.refreshPhonePanel();
}

function phoneSnapshot(serial, ctx = {}) {
  const { lanAddressesOf, meshAddressOf, MESH_PORT } = require("./phone-link.cjs");
  const allPhones = phoneUsb ? phoneUsb.phones() : [];
  const picked = (serial && allPhones.find((p) => p.serial === serial)) || allPhones[0] || null;
  const activeSerial = (picked && picked.serial) || serial || "";
  const wireless = phoneStream ? phoneStream.status() : null;
  const pinnedMap = phoneLink ? phoneLink.pinned() : {};
  const pinnedPhones = Object.entries(pinnedMap).map(([deviceId, row]) => ({
    deviceId,
    model: (row && row.model) || "Phone",
    approvedAt: (row && row.approvedAt) || "",
    trustMode: (row && row.trustMode) || "enrolled",
  }));
  const ifaces = require("node:os").networkInterfaces();
  const meshInfo = phoneLink ? phoneLink.meshAddress() : null;
  const network = {
    listening: Boolean(meshInfo),
    port: (meshInfo && meshInfo.port) || MESH_PORT,
    lanAddrs: lanAddressesOf(ifaces),
    meshAddr: meshAddressOf(ifaces) || "",
  };
  if (!picked && !(wireless && wireless.connected) && phoneLink && (!phonePairQr || !phoneLink.pairCodeStatus())) {
    buildAitherPhoneQr({ refresh: true });
  }
  const cachedApps = phoneStream ? phoneStream.listApps((wireless && wireless.deviceId) || activeSerial || "") : { apps: [] };
  return require("./phone-panel.cjs").describePhone({
    phone: picked,
    phones: allPhones,
    wireless,
    pinnedPhones,
    network,
    link: phoneLink ? phoneLink.links().find((l) => l.serial === activeSerial) : undefined,
    mirror: phoneMirror ? phoneMirror.status() : null,
    notifications: phoneNotifications ? phoneNotifications.listActive() : [],
    apps: cachedApps.apps || [],
    qr: !picked && !(wireless && wireless.connected) ? phonePairQr : null,
    adbQr: phoneQr ? phoneQr.snapshot() : null,
    busy: ctx.busy, error: ctx.error, lastCapture: ctx.lastCapture, lastPinned: ctx.lastPinned,
  });
}

async function openVirtualPhoneApp({ serial = "", pkg = "", openPanel = true } = {}) {
  const panel = require("./phone-panel.cjs");
  if (typeof ensurePhoneMeshRef === "function") {
    await ensurePhoneMeshRef().catch(() => null);
  }
  if (phoneStream && phoneStream.status().connected) {
    if (openPanel) panel.openPhonePanel("");
    if (pkg) phoneStream.sendInput({ kind: "open-app", pkg });
    if (phoneStream.status().state !== "live") phoneStream.startScreen();
    return { ok: true, wireless: true, pkg };
  }
  const phones = phoneUsb ? phoneUsb.phones().filter((p) => p.state === "device") : [];
  const target = (serial && phones.find((p) => p.serial === serial)) || phones[0] || null;
  if (openPanel) panel.openPhonePanel(target ? target.serial : serial);
  if (!target || !phoneMirror) return { ok: false, error: "Open Aither on your phone (or scan the QR) to connect Virtual Phone." };
  const st = phoneMirror.status();
  if (st.state === "live" && st.serial === target.serial) {
    if (pkg) phoneMirror.input({ kind: "start-app", pkg });
    return { ok: true, serial: target.serial, pkg };
  }
  const r = await phoneMirror.start(target.serial, { mode: "virtual", startApp: pkg });
  if (!r.ok && pkg) await phoneUsb.openPackage(target.serial, pkg).catch(() => {});
  return r;
}

async function refreshPhoneApps(serial = "") {
  const panel = require("./phone-panel.cjs");
  const wireless = phoneStream ? phoneStream.status() : null;
  if (wireless && wireless.connected && phoneStream) {
    phoneStream.requestApps(wireless.deviceId);
    // Give the connected phone a brief window to reply with apps.sync
    const before = phoneStream.listApps(wireless.deviceId).updatedAt;
    const deadline = Date.now() + 350;
    while (Date.now() < deadline) {
      if (phoneStream.listApps(wireless.deviceId).updatedAt > before) break;
      await new Promise((r) => setTimeout(r, 35));
    }
    return { ...phoneStream.listApps(wireless.deviceId), requested: true };
  }
  const phones = phoneUsb ? phoneUsb.phones().filter((p) => p.state === "device") : [];
  const target = (serial && phones.find((p) => p.serial === serial)) || phones[0] || null;
  if (target && phoneUsb) {
    const r = await panel.listAdbApps(phoneUsb.adbBin(), target.serial);
    if (r.ok && phoneStream) {
      const synced = phoneStream.syncApps(target.serial, r.apps, { model: target.model, source: "adb" });
      return { ...synced, requested: true };
    }
    if (r.ok) return { deviceId: target.serial, model: target.model, source: "adb", updatedAt: Date.now(), apps: r.apps, requested: true };
  }
  return phoneStream ? { ...phoneStream.listApps(""), requested: false } : { deviceId: "", model: "", source: "none", updatedAt: 0, apps: [], requested: false };
}

function sendPhoneInputEvent(ev) {
  if (!ev || typeof ev !== "object") return false;
  if (phoneStream && phoneStream.status().connected && phoneStream.status().state === "live") {
    return phoneStream.sendInput(ev);
  }
  if (phoneMirror && phoneMirror.status().state === "live") {
    return phoneMirror.input(ev);
  }
  if (phoneStream && phoneStream.status().connected) {
    return phoneStream.sendInput(ev);
  }
  return false;
}

async function phoneAct(serial, verb, arg = {}) {
  const panel = require("./phone-panel.cjs");
  const allPhones = phoneUsb ? phoneUsb.phones() : [];
  const picked = (serial && allPhones.find((p) => p.serial === serial)) || allPhones[0] || null;
  const activeSerial = (picked && picked.serial) || serial || "";
  const link = phoneLink ? phoneLink.links().find((l) => l.serial === activeSerial) : null;
  const wireless = phoneStream ? phoneStream.status() : null;
  switch (verb) {
    case "link": return usePhone(activeSerial);
    case "unlink": await unlinkPhone(activeSerial); return { ok: true };
    case "forget":
      if (wireless && wireless.connected && wireless.deviceId) {
        phoneLink.forget(wireless.deviceId);
        phoneStream.closeAll();
      }
      if (link && link.deviceId) phoneLink.forget(link.deviceId);
      if (arg && arg.deviceId && phoneLink) phoneLink.forget(String(arg.deviceId));
      if (activeSerial) await unlinkPhone(activeSerial);
      return { ok: true };
    case "open-app": {
      if (arg && arg.pkg) {
        return openVirtualPhoneApp({ serial: activeSerial, pkg: String(arg.pkg).trim(), openPanel: arg.openPanel !== false });
      }
      if (!activeSerial) return { ok: false, error: "No USB/ADB phone attached" };
      const r = await phoneUsb.launch(activeSerial);
      return r.ok ? { ok: true } : { ok: false, error: "Aither would not open on the phone. Is the app installed?" };
    }
    case "app-open": {
      const pkg = String((arg && arg.pkg) || "").trim();
      if (!pkg) return { ok: false, error: "package name required" };
      return openVirtualPhoneApp({ serial: activeSerial, pkg, openPanel: arg.openPanel !== false });
    }
    case "apps-refresh": {
      const r = await refreshPhoneApps(activeSerial);
      return { ok: true, count: (r.apps || []).length, source: r.source, requested: Boolean(r.requested) };
    }
    case "app-pin": {
      const pkg = String((arg && arg.pkg) || "").trim();
      if (!pkg) return { ok: false, error: "package name required" };
      let label = String((arg && arg.label) || "").trim();
      let iconB64 = typeof (arg && arg.iconB64) === "string" ? arg.iconB64 : "";
      if ((!label || !iconB64) && phoneStream) {
        const match = (phoneStream.listApps().apps || []).find((a) => a.pkg === pkg);
        if (match) {
          if (!label) label = match.label || "";
          if (!iconB64) iconB64 = match.iconB64 || "";
        }
      }
      return panel.pinPhoneAppDesktop({ pkg, label, iconB64 });
    }
    case "clipboard-push": {
      const text = String((arg && arg.text) ?? "").slice(0, 65536);
      if (!text) return { ok: false, error: "empty clipboard text" };
      const sent = sendPhoneInputEvent({ kind: "clipboard", text, paste: arg.paste !== false });
      return sent ? { ok: true, pushed: true } : { ok: false, error: "No connected phone to receive clipboard" };
    }
    case "mirror-start":
      if (wireless && wireless.connected) {
        return phoneStream.startScreen() ? { ok: true } : { ok: false, error: "Could not start Virtual Phone stream" };
      }
      if (!activeSerial) return { ok: false, error: "Open Aither on your phone (or scan the QR) first." };
      return phoneMirror ? phoneMirror.start(activeSerial, { mode: "mirror" }) : { ok: false, error: "mirror unavailable" };
    case "virtual-start":
      if (!activeSerial) return { ok: false, error: "Virtual Display requires a USB or Wireless ADB connection." };
      return phoneMirror ? phoneMirror.start(activeSerial, { mode: "virtual" }) : { ok: false, error: "mirror unavailable" };
    case "mirror-stop":
      if (wireless && wireless.connected) phoneStream.stopScreen();
      return phoneMirror ? phoneMirror.stop() : { ok: true };
    case "wifi-connect": {
      const hostPort = String((arg && arg.hostPort) || "").trim();
      const r = await phoneUsb.connect(hostPort);
      await phoneUsb.pollOnce();
      if (!r.ok || /failed|cannot|unable|refused/i.test(`${r.stdout} ${r.stderr}`)) {
        return { ok: false, error: (`${r.stdout} ${r.stderr}`).trim().slice(0, 200) || "adb connect failed" };
      }
      return { ok: true, serial: hostPort };
    }
    case "wifi-pair": {
      const hostPort = String((arg && arg.hostPort) || "").trim();
      const code = String((arg && arg.code) || "").trim();
      const r = await phoneUsb.pair(hostPort, code);
      if (!r.ok || /failed/i.test(`${r.stdout} ${r.stderr}`)) {
        return { ok: false, error: (`${r.stdout} ${r.stderr}`).trim().slice(0, 200) || "adb pair failed" };
      }
      return { ok: true };
    }
    case "qr-refresh":
      if (typeof ensurePhoneMeshRef === "function") await ensurePhoneMeshRef().catch(() => null);
      buildAitherPhoneQr({ refresh: true });
      return { ok: true };
    case "adb-qr-start":
      if (phoneQr) phoneQr.start();
      return { ok: true };
    case "notif-dismiss": {
      if (phoneNotifications && arg && arg.cardId) {
        await answerDeckCard(String(arg.cardId), "dismiss", null, "");
      } else if (phoneNotifications && arg && arg.key) {
        await phoneNotifications.removed(String(arg.key));
      }
      return { ok: true };
    }
    case "notif-reply": {
      const text = String((arg && arg.text) || "").trim();
      if (!text) return { ok: false, error: "empty reply" };
      if (phoneNotifications && arg && arg.cardId) {
        await answerDeckCard(String(arg.cardId), "reply", null, text);
      } else if (phoneStream && arg && arg.key) {
        phoneStream.pushNotifyCommand("", { key: String(arg.key), kind: "reply", text });
      }
      return { ok: true };
    }
    case "notif-open": {
      const pkg = String((arg && arg.pkg) || "").trim();
      return openVirtualPhoneApp({ serial: activeSerial, pkg });
    }
    case "capture": {
      const r = await phoneUsb.screencap(activeSerial);
      if (!r.ok) return { ok: false, error: `Could not capture the screen: ${r.error}` };
      if (phoneStream) phoneStream.setSnapshotImage({ data: r.png, mime: "image/png", deviceId: activeSerial });
      const dir = path.join(app.getPath("downloads"), "From phone");
      fs.mkdirSync(dir, { recursive: true });
      const file = path.join(dir, `phone-screen-${new Date().toISOString().replace(/[:.]/g, "-")}.png`);
      fs.writeFileSync(file, r.png);
      try { shell.showItemInFolder(file); } catch { /* the path is shown in the panel */ }
      return { ok: true, file };
    }
    default: return { ok: false, error: "unknown action" };
  }
}

function phoneLinkActions() {
  const { clipboard } = require("electron");
  const downloads = app.getPath("downloads");
  const shelf = require("./phone-link.cjs").createFileShelf({
    inbox: path.join(downloads, "From phone"), outbox: path.join(downloads, "To phone"),
  });
  const term = require("./terminal-client.cjs").createTerminalClient();
  const agent = () => getCommandAgent(getFleetControl());
  const tabs = () => (browserWindow.getState().tabs || []).map((t) => ({
    id: t.id, by: t.by, kind: t.kind, label: t.label, title: t.title, url: t.url, active: Boolean(t.active),
  }));
  const ensureBrowser = () => {
    if (!browserWindow.isBrowserWindowOpen()) browserWindow.createBrowserWindow({ askAgent: browserAskAgent });
  };
  return {
    state: async () => {
      const sessions = await term.list();
      return { ok: true, desktop: desktopStatus(), tabs: tabs(), terminals: sessions.ok ? sessions.sessions : [],
        agent: agent().history(10) };
    },
    "desktop.show": async ({ surface = "overlay" }) => {
      if (surface === "app") showDesktopApp();
      else if (surface === "browser") ensureBrowser();
      else {
        const v = requestLivingDesktop();
        if (!v.ok) return { ...v, ...desktopStatus() };
      }
      return { ok: true, ...desktopStatus() };
    },
    "desktop.hide": async () => { await hideOverlay(); return { ok: true, ...desktopStatus() }; },
    "console.open": async ({ pane = null }) => ({ ok: openConsole(typeof pane === "string" ? pane : null) !== false }),
    "tab.list": async () => ({ ok: true, tabs: tabs() }),
    "tab.show": async ({ id }) => { ensureBrowser(); return browserWindow.showTab(id); },
    "tab.open": async ({ url }) => {
      const verdict = browserPolicy.sanitizeUrl(String(url || ""));
      if (!verdict.ok) return { ok: false, error: verdict.reason };
      browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
      return { ok: true, url: verdict.url };
    },
    "terminal.list": () => term.list(),
    "terminal.input": ({ id, text }) => term.input(String(id || ""), String(text ?? "")),
    "terminal.show": async ({ id }) => { ensureBrowser(); return browserWindow.dockAction("popout", String(id || "")); },
    // A window of recent output: the stream from `since`, for at most 1.5 s.
    "terminal.read": async ({ id, since = 0 }) => {
      const ctl = new AbortController();
      const events = [];
      const timer = setTimeout(() => ctl.abort(), 1500);
      const r = await term.stream(String(id || ""), Number(since) || 0,
        (e) => { if (events.length < 2000) events.push(e); }, ctl.signal);
      clearTimeout(timer);
      if (r && r.ok === false && !ctl.signal.aborted) return r;
      return { ok: true, events };
    },
    "agent.send": async ({ text }) => {
      const t = String(text || "").trim().slice(0, 8000);
      if (!t) return { ok: false, error: "empty task" };
      // started, not awaited: the phone watches with agent.history
      void commandAction(t, { source: "phone" }).catch(() => {});
      return { ok: true, started: true };
    },
    "agent.history": async ({ limit = 20 }) => agent().history(Math.min(Number(limit) || 20, 100)),
    "command.list": async () => ({ ok: true, commands: commandRegistry.paletteRows(commandContext()) }),
    "command.run": async ({ id, arg }) => {
      const command = commandRegistry.byId(String(id || ""));
      if (!command || !command.surfaces.includes("palette") || command.dynamic) return { ok: false, error: "unknown command" };
      const verdict = await runCommand(command.id, arg, { surface: "phone" });
      return { ok: true, id: command.id, ...(verdict && typeof verdict === "object" ? { verdict } : {}) };
    },
    // Desktop pins + ink from a paired phone (2026-11-07): "push a URL or a GIF to
    // the desktop". The same pairing auth as every verb here; nothing new is opened.
    "pin.add": async ({ url, card }) => pinFromArg(card && typeof card === "object" ? JSON.stringify(card) : url),
    "pin.list": async () => ({ ok: true, pins: require("./pins-window.cjs").listPins() }),
    "pin.close": async ({ id }) => require("./pins-window.cjs").closePin(String(id || "")),
    "gif.pin": async ({ query }) => pinTopGif(query),
    "ink.toggle": async ({ through = false }) => (through
      ? require("./ink-window.cjs").setPassThrough(null)
      : require("./ink-window.cjs").toggleDraw()),
    "clipboard.get": async () => ({ ok: true, text: clipboard.readText().slice(0, 64 * 1024) }),
    "clipboard.set": async ({ text }) => { clipboard.writeText(String(text ?? "").slice(0, 64 * 1024)); return { ok: true }; },
    "file.send": async (a) => {
      const r = shelf.send(a);
      if (r.ok && Notification.isSupported()) new Notification({ title: "From your phone", body: r.saved }).show();
      return r;
    },
    "file.list": async () => shelf.list(),
    "file.get": async (a) => shelf.get(a),
    // Phone notifications -> Fairies -> Decision Cards (2026-11-27)
    "phone.notify.push": async (a, meta) => (phoneNotifications ? phoneNotifications.push(a, meta) : { ok: false, error: "notifications unavailable" }),
    "phone.notify.removed": async (a) => (phoneNotifications ? phoneNotifications.removed(a && a.key) : { ok: true }),
    "phone.notify.sync": async (a, meta) => (phoneNotifications ? phoneNotifications.syncSnapshot(a && a.notifications, meta) : { ok: true }),
    "phone.commands.poll": async (_a, meta) => (phoneNotifications ? phoneNotifications.pollCommands(meta && meta.deviceId) : { ok: true, commands: [] }),
    "phone.apps.sync": async (a, meta) => {
      if (!phoneStream) return { ok: false, error: "phone stream unavailable" };
      const synced = phoneStream.syncApps((meta && meta.deviceId) || "", (a && a.apps) || [], {
        model: (meta && meta.model) || "Phone",
        source: (meta && meta.transport) || "http",
      });
      return { ok: true, count: synced.apps.length };
    },
    // Core 6 desktop suite bridge (AitherOne, Strata, Nexus, Lockbox metadata-only, Relay, ArtCraft)
    ...require("./phone-suite-handlers.cjs").createSuiteHandlers(),
  };
}

function startPhoneLink() {
  if (process.env.AWDESK_NO_PHONE_LINK === "1" || kidDeskMode().enabled) return;
  const { createPhoneUsb } = require("./phone-usb.cjs");
  const { createPhoneLink, adkEnrollment, MESH_PORT } = require("./phone-link.cjs");
  const { createPhoneMirror } = require("./phone-mirror.cjs");
  const { createPhoneStreamHub } = require("./phone-stream.cjs");
  const { createPhoneNotifications } = require("./phone-notifications.cjs");
  const { createQrPairManager } = require("./phone-qr.cjs");
  const { runAdk } = require("./link-client.cjs");
  const { defaultDeviceId } = require("./device-identity.cjs");
  const panel = require("./phone-panel.cjs");

  const readHarnessToken = () => {
    try {
      return fs.readFileSync(path.join(require("node:os").homedir(), ".aither", "harness_token"), "utf8").trim();
    } catch { return ""; }
  };

  const resolveFairyMeshPeers = () => {
    const rawEnv = String(process.env.AWDESK_FAIRY_SYNC_PEERS || "").trim();
    if (rawEnv) {
      if (/^(off|none|0|false)$/i.test(rawEnv)) return [];
      return rawEnv.split(",").map((s) => s.trim()).filter(Boolean);
    }
    const selfIps = new Set();
    try {
      const ifaces = require("node:os").networkInterfaces();
      for (const rows of Object.values(ifaces || {})) {
        for (const r of rows || []) {
          if (r && r.family === "IPv4" && r.address) selfIps.add(r.address);
        }
      }
    } catch { /* ignore */ }
    // Mirror Phone Fairy cards to live sibling AitherMesh harness nodes configured via env or ~/.aither/mesh.json (excluding self)
    const knownMeshPeers = [];
    const envPeers = String(process.env.AITHER_MESH_PEERS || "").trim();
    if (/^(off|none|0|false)$/i.test(envPeers)) {
      return [];
    }
    if (envPeers) {
      for (const p of envPeers.split(",").map((s) => s.trim()).filter(Boolean)) knownMeshPeers.push(p);
    } else {
      try {
        const meshCfg = JSON.parse(fs.readFileSync(path.join(require("node:os").homedir(), ".aither", "mesh.json"), "utf8"));
        const cfgPeers = [
          ...(Array.isArray(meshCfg?.primary_peers) ? meshCfg.primary_peers : []),
          ...(Array.isArray(meshCfg?.peers) ? meshCfg.peers.map((p) => (typeof p === "string" ? p : (p?.url || p?.host || p?.ip || ""))) : []),
          ...(Array.isArray(meshCfg?.nodes) ? meshCfg.nodes.map((n) => (typeof n === "string" ? n : (n?.url || n?.host || n?.ip || ""))) : []),
        ].filter(Boolean);
        for (const p of cfgPeers) knownMeshPeers.push(String(p).trim());
      } catch { /* no mesh.json configured */ }
    }
    return [...new Set(knownMeshPeers)]
      .filter((host) => host && !selfIps.has(host))
      .map((host) => (/^https?:\/\//i.test(host) ? host : `http://${host}:8362`));
  };

  phoneNotifications = createPhoneNotifications({
    daemonBase: () => decisionCards.daemonBase(),
    tokenProvider: readHarnessToken,
    meshPeersProvider: resolveFairyMeshPeers,
    onOpenPhone: (info) => void openVirtualPhoneApp(info),
    pushCommand: (deviceId, cmd) => (phoneStream ? phoneStream.pushNotifyCommand(deviceId, cmd) : false),
    onChanged: () => {
      if (tray) refreshTrayMenu();
      void panel.refreshPhonePanel();
    },
  });

  phoneStream = createPhoneStreamHub({
    dataDir: app.getPath("userData"),
    onEvent: (ev) => {
      if (ev.type === "clipboard" && ev.text) {
        try { require("electron").clipboard.writeText(String(ev.text).slice(0, 64 * 1024)); } catch { /* ignore */ }
        return;
      }
      panel.sendPhoneVideo(ev);
      if (ev.type === "status") void panel.refreshPhonePanel();
    },
    onNotifyPush: (notif, meta) => (phoneNotifications ? phoneNotifications.push(notif, meta) : null),
    onNotifyRemoved: (key) => (phoneNotifications ? phoneNotifications.removed(key) : null),
    onNotifySync: (list, meta) => (phoneNotifications ? phoneNotifications.syncSnapshot(list, meta) : null),
    onAppsSync: () => { void panel.refreshPhonePanel(); },
    onChange: () => {
      if (tray) refreshTrayMenu();
      void panel.refreshPhonePanel();
    },
  });

  phoneLink = createPhoneLink({
    dataDir: app.getPath("userData"),
    deskId: () => kvLendRuntime?.identity?.enrolled()?.deviceId || defaultDeviceId(),
    deskName: require("node:os").hostname(),
    enrollment: (deviceId) => adkEnrollment(runAdk, deviceId),
    approve: async ({ deviceId, model }) => {
      const { response } = await dialog.showMessageBox({
        type: "question",
        buttons: ["Allow", "Not now"],
        defaultId: 1,
        cancelId: 1,
        title: "Use this phone with Aither?",
        message: `Let ${model} control this PC over the USB cable?`,
        detail: `Device ${deviceId} is enrolled in your workspace. It can mirror phone notifications to your fairies, share the Virtual Phone display, swap files and clipboard, and drive your desk over USB or your mesh. Forget it from the tray or the phone at any time.`,
      });
      return response === 0;
    },
    actions: phoneLinkActions(),
    onUpgrade: (req, socket, head, ctx) => phoneStream.handleUpgrade(req, socket, head, ctx),
    onChange: () => { syncPhoneMesh(); if (tray) refreshTrayMenu(); void panel.refreshPhonePanel(); },
  });
  // Direct LAN + Tailscale + Tunnel listener on 0.0.0.0:47938 whenever Phone Link is active
  // (or a QR pair code is issued, or phones are pinned). Strictly authenticated by Ed25519
  // X-Aither-Device-Hello (or one-time QR pair code + Ed25519). Zero mDNS.
  const { meshAddressOf, lanAddressesOf } = require("./phone-link.cjs");
  let meshBusy = false;
  async function ensurePhoneMesh() {
    if (process.env.AWDESK_PHONE_MESH === "0" || !phoneLink) {
      return { listening: false, port: MESH_PORT, lanAddrs: [], meshAddr: "" };
    }
    try {
      const info = await phoneLink.ensureMesh({ host: "0.0.0.0", port: MESH_PORT });
      void panel.refreshPhonePanel();
      return info;
    } catch (e) {
      console.warn(`[desk] phone link: no LAN/mesh listener on 0.0.0.0:${MESH_PORT}: ${e?.message || e}`);
      const ifaces = require("node:os").networkInterfaces();
      return {
        listening: Boolean(phoneLink.meshAddress()),
        port: (phoneLink.meshAddress() && phoneLink.meshAddress().port) || MESH_PORT,
        lanAddrs: lanAddressesOf(ifaces),
        meshAddr: meshAddressOf(ifaces) || "",
      };
    }
  }
  function syncPhoneMesh() {
    if (meshBusy) return;
    const disabled = process.env.AWDESK_PHONE_MESH === "0";
    if (disabled) {
      if (phoneLink.meshAddress()) phoneLink.closeMesh();
      return;
    }
    meshBusy = true;
    void ensurePhoneMesh().finally(() => { meshBusy = false; });
  }
  syncPhoneMeshRef = syncPhoneMesh;
  ensurePhoneMeshRef = ensurePhoneMesh;
  syncPhoneMesh();
  setInterval(syncPhoneMesh, 60_000).unref?.();
  phoneUsb = createPhoneUsb({
    allowWireless: true,
    onChange: ({ added, removed }) => {
      // the cable/wireless transport dropped: close that phone's server & mirror
      for (const p of removed) {
        phoneLink.closeFor(p.serial);
        if (phoneMirror && phoneMirror.status().serial === p.serial) void phoneMirror.stop();
      }
      for (const p of added) {
        if (p.state === "device") {
          // The click links the cable AND opens the Virtual Phone panel, so it always shows something.
          toaster.show({
            title: `Phone connected: ${p.model}`, body: "Click to open Virtual Phone & sync notifications",
            onClick: () => openThisPhone(p.serial),
          });
        }
      }
      if (tray) refreshTrayMenu();
      void panel.refreshPhonePanel();
    },
  });
  phoneMirror = createPhoneMirror({
    dataDir: app.getPath("userData"),
    adbBin: phoneUsb.adbBin(),
    onEvent: (ev) => {
      if (ev.type === "clipboard" && ev.text) {
        try { require("electron").clipboard.writeText(String(ev.text).slice(0, 64 * 1024)); } catch { /* ignore */ }
        return;
      }
      if (phoneStream) phoneStream.ingestExternalEvent(ev);
      panel.sendPhoneVideo(ev);
      if (ev.type === "status") void panel.refreshPhonePanel();
    },
  });
  phoneQr = createQrPairManager({
    adbBin: phoneUsb.adbBin(),
    onChange: () => void panel.refreshPhonePanel(),
    onConnected: async ({ serial }) => {
      await phoneUsb.pollOnce();
      void panel.refreshPhonePanel();
      if (phoneMirror && phoneMirror.status().state === "stopped") {
        void phoneMirror.start(serial, { mode: "mirror" });
      }
    },
  });
  panel.configurePhonePanel({
    snapshot: phoneSnapshot,
    act: phoneAct,
    input: sendPhoneInputEvent,
    onSnapshotFrame: (frame) => {
      if (phoneStream && frame && frame.dataUrl) {
        phoneStream.setSnapshotImage({
          data: frame.dataUrl,
          mime: "image/jpeg",
          width: Number(frame.width) || 0,
          height: Number(frame.height) || 0,
        });
      }
    },
    onClosed: () => {
      if (phoneMirror) void phoneMirror.stop();
      if (phoneStream && phoneStream.status().state === "live" && phoneStream.viewerCount() === 0) {
        phoneStream.stopScreen();
      }
      if (phoneQr) phoneQr.stop();
    },
  });
  phoneUsb.start();
  app.on("before-quit", () => {
    phoneUsb.stop();
    if (phoneMirror) void phoneMirror.stop();
    if (phoneStream) phoneStream.closeAll();
    if (phoneQr) phoneQr.stop();
    for (const l of phoneLink.links()) void phoneUsb.unreverse(l.serial).catch(() => {});
    phoneLink.closeAll();
  });
}

function createTray() {
  if (process.env.AWDESK_DISABLE_TRAY === "1") {
    return;
  }
  const iconPath = path.join(__dirname, "..", "build", "icon.png");
  const icon = nativeImage.createFromPath(iconPath).resize({ width: 20, height: 20 });
  trayBaseIcon = icon;
  tray = new Tray(icon);
  refreshTrayMenu();
  void refreshAwconnectStatus();
  void refreshSpendStatus();
  setInterval(() => void refreshSpendStatus(), 5 * 60_000).unref?.();
  void refreshHouseStatus();
  if (!deskPostureState.customer) setInterval(() => void refreshHouseStatus(), 60_000).unref?.();
  // The sign-in row names the account: learn it at boot (cookie + auth.json, no
  // window), and re-render the tray whenever it changes.
  onDesktopAccountChange(() => { if (tray) refreshTrayMenu(); });
  void refreshDesktopAccount().catch(() => {});
  refreshNotificationBadges();
  tray.on("click", () => void encasingShell.toggleRadial());
  // Double-click toggles the Switchable Encasing OS Shell frame around the live desktop.
  tray.on("double-click", () => void encasingShell.toggleShell().then(() => refreshTrayMenu()));
}

/** `--smoke`: boot the REAL overlay window against the built renderer, then exit.
 *  Prints one SMOKE-OK / SMOKE-FAIL line; exits 1 on createWindow throw, load
 *  failure, renderer crash, or a 30 s timeout. The single-instance lock is
 *  skipped in smoke so an already-running Desk cannot turn this into a FALSE
 *  PASS — a second instance normally quits 0 without ever booting a window. */
function runSmokeTest() {
  const fail = (reason) => {
    console.error(`SMOKE-FAIL desk: ${reason}`);
    app.exit(1);
  };
  const timer = setTimeout(() => fail("timed out after 30s"), 30000);
  let window;
  try {
    window = createWindow();
  } catch (error) {
    clearTimeout(timer);
    fail(`createWindow threw: ${error?.message || error}`);
    return;
  }
  const contents = window.webContents;
  contents.once("did-fail-load", (_event, code, description, url) =>
    fail(`did-fail-load ${code} ${description} ${url}`));
  contents.once("render-process-gone", (_event, details) =>
    fail(`render-process-gone ${details?.reason || "unknown"}`));
  contents.once("did-finish-load", () => {
    clearTimeout(timer);
    console.log(`SMOKE-OK desk ${app.getVersion()}`);
    app.exit(0);
  });
}

/** The Win11 shell-menu flyout launches the desk with `--run=<id>` and appends
 *  one `--arg=<path>` per selected item (desktop/folder/file). Null for an
 *  ordinary launch. One path stays a string; a multi-selection becomes an array. */
function parseRunRequest(argv) {
  const list = Array.isArray(argv) ? argv : [];
  const asked = list.find((part) => part.startsWith("--run="));
  if (!asked) return null;
  const args = list
    .filter((part) => part.startsWith("--arg="))
    .map((part) => part.slice("--arg=".length))
    .filter(Boolean);
  return {
    id: asked.slice("--run=".length),
    arg: args.length === 0 ? undefined : args.length === 1 ? args[0] : args,
  };
}

/**
 * The Win11 shell-menu DLL resolves the desk at CLICK time (a packaged
 * Desk.exe, or an unpackaged `"<electron.exe>" "<app dir>"`), so record the
 * exact command line under HKCU on every start. It is the same string
 * files-wine.cjs builds for Win+E, without its --files flag. reg.exe runs
 * hidden and only writes when the value differs (no console flash, no churn).
 */
function rememberLaunchCommand() {
  if (process.platform !== "win32" || smokeIsRequested) return;
  let command;
  try {
    command = require("./files-wine.cjs").baseCommand({
      exe: process.execPath,
      appArgs: app.isPackaged ? [] : [app.getAppPath()],
    });
  } catch (error) {
    console.warn("[desk] shell-menu launch command not recorded:", error?.message || error);
    return;
  }
  const key = "HKCU\\Software\\Aither\\Desk";
  const reg = path.join(process.env.SystemRoot || "C:\\Windows", "System32", "reg.exe");
  const { execFile } = require("node:child_process");
  execFile(reg, ["query", key, "/v", "LaunchCommand"], { windowsHide: true }, (queryError, stdout) => {
    const current = /^\s+LaunchCommand\s+REG_(?:EXPAND_)?SZ\s+(.*)$/m.exec(String(stdout || ""));
    if (!queryError && current && current[1].trim() === command) return;
    execFile(reg, ["add", key, "/v", "LaunchCommand", "/t", "REG_SZ", "/d", command, "/f"],
      { windowsHide: true }, (addError) => {
        if (addError) console.warn("[desk] shell-menu launch command not recorded:", addError.message);
      });
  });
}

// Cold start is routed once. If another lane also routes --run= here, merge the
// two into this one parser/one call so a click can never run its command twice.
let coldRunRequestRouted = false;
function routeColdRunRequest() {
  if (coldRunRequestRouted) return;
  coldRunRequestRouted = true;
  const requested = parseRunRequest(process.argv);
  if (requested && commandRegistry.byId(requested.id)) {
    runCommand(requested.id, requested.arg, { surface: "shell-menu" });
  }
}

// (`Desk.exe --quit` is decided at the top of this file, before any of this loads.)
if (!smokeIsRequested && !singleInstanceLock(app, process.argv)) {
  app.quit();
} else {
  // Tenant installs only (desk-tenant.json carries `api`); a failure here never stops Desk.
  try {
    const support = require("./desk-support.cjs");
    if (!smokeIsRequested && support.tenantApi()) {
      const { crashReporter, desktopCapturer } = require("electron");
      deskSupport = support.startDeskSupport({ app, crashReporter, BrowserWindow, ipcMain, desktopCapturer });
    }
  } catch (err) {
    console.warn("[desk] support reports not started:", err?.message || err);
  }
  app.on("second-instance", (_event, argv) => {
    // A keepalive knock (logon shim, desk alive but stalled) is no request: never show a thing.
    if (argv.includes("--keepalive")) return;
    // Kid mode: whatever the second launch asked for (--open-deck, --fleet, --console,
    // --run=, a desk:// link), the child gets their classroom and nothing else.
    if (kidDeskMode().enabled) {
      openKidClassroom();
      return;
    }
    const handled = argv.some((value) => value.startsWith(`${protocolScheme}://`));
    handleProtocolArgv(argv);
    // A link from another app once Aither is the default browser (browser-default.cjs
    // registers `--browser-url "%1"`), or the Start menu's Aither Browser (`--browser`).
    const browserUrl = require("./browser-default.cjs").urlFromArgv(argv);
    if (browserUrl || argv.includes("--browser")) {
      browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: browserUrl });
      return;
    }
    // `Desk.exe --quit` (the jump list's "Quit Aither"): quit now. The launcher ends this
    // process itself if this line never runs (quit-others.cjs).
    if (argv.includes("--quit")) {
      isQuitting = true;
      app.quit();
      return;
    }
    if (argv.includes("--open-deck")) {
      createDeckWindow();
      return;
    }
    if (argv.includes("--fleet")) {
      createFleetWindow();
      return;
    }
    if (argv.includes("--tenant-shell")) {
      encasingShell.openTenantShell();
      return;
    }
    if (argv.includes("--hotbar")) {
      void encasingShell.toggleHotbar();
      return;
    }
    if (argv.includes("--inference")) {
      runCommand("inference.open");
      return;
    }
    if (argv.includes("--setup")) {
      runCommand("setup.open");
      return;
    }
    if (argv.includes("--console")) {
      openConsole();
      return;
    }
    // Win+E (files-wine.cjs registers `"<exe>" [<app dir>] --files`) and the
    // jump list land here when the desk is already running.
    if (argv.includes("--files")) {
      createFilesWindow();
      return;
    }
    // A Windows jump-list task or the Win11 shell-menu flyout:
    // `--run=<command id>` plus optional repeated `--arg=<selected path>`.
    const requested = parseRunRequest(argv);
    if (requested) {
      if (commandRegistry.byId(requested.id)) {
        runCommand(requested.id, requested.arg, { surface: "shell-menu" });
      }
      return;
    }
    if (argv.includes("--command")) {
      createCommandWindow(getFleetControl(), { createFleetWindow });
      return;
    }
    if (argv.includes("--overlay")) {
      showLivingDesktop();
      return;
    }
    if (argv.includes("--desktop")) {
      showDesktopApp();
      return;
    }
    // Launched again from the Start menu or taskbar: a customer desk brings up its
    // workspace in a full opaque framed application window (no transparent overlay
    // collisions with Windows desktop icons), not an avatar stage they never asked for.
    if (!handled && !argv.includes("--background")) {
      if (deskPostureState.customer) showDesktopApp();
      else showOverlay({ focus: true });
    }
  });

  app.on("open-url", (event, url) => {
    event.preventDefault();
    if (kidDeskMode().enabled) {
      openKidClassroom();
      return;
    }
    handleProtocolUrl(url);
  });

  // Plan: configurable hotkeys (owner 2026-09-22). Overrides live in cast.json's
  // hotkeys{} (id -> accel string); reading it here, not at import time, means a
  // Settings change takes effect on the NEXT applyHotkeys() call, no restart.
  function loadHotkeyOverrides() {
    try {
      const { load, resolveHotkeys } = require("./cast-config.cjs");
      return resolveHotkeys(load().snapshot);
    } catch {
      return {}; // unreadable cast.json -> every command keeps its DEFAULT accel
    }
  }

  // Re-registers every global shortcut from the registry + current overrides.
  // NEVER call this while listenState === "listening": unregisterAll() drops
  // every key for a few ms, including the one the owner is mid-press on, and a
  // conflict probe could steal a key another app is legitimately holding
  // (design risk, verified 2026-09-22).
  function applyHotkeys() {
    if (listenState === "listening") return { ok: false, reason: "listening" };
    globalShortcut.unregisterAll();
    deadAccels.clear();
    for (const k of Object.keys(liveAccels)) delete liveAccels[k];
    for (const { id, accel, electron: key, fallback } of commandRegistry.shortcuts(loadHotkeyOverrides())) {
      // On Windows, native DeskMouseHook owns Alt+Space -> Radial (awnix parity) when enabled,
      // so skip Electron's globalShortcut for Alt+Space to avoid stealing it from the hook.
      if (process.platform === "win32" && String(key || "").toLowerCase() === "alt+space") {
        const b = ensureDesktopRightHook().getInputBindings();
        if (b && b.alt_space && b.alt_space !== "off") continue;
      }
      // A desk hotkey while Ctrl+Alt is held is a CHORD, not hold-to-draw (ink-hold.cjs).
      const onPress = () => {
        try { require("./ink-window.cjs").noteHotkey(); } catch { /* ink not loaded */ }
        if (id === "avatar.toggle" && encasingShell && (encasingShell.isActive?.() || deskPostureState.customer || process.argv.includes("--tenant-shell"))) {
          void encasingShell.toggleZen().then(() => refreshTrayMenu());
          return;
        }
        return runCommand(id, undefined, { surface: "shortcut" });
      };
      if (!globalShortcut.register(key, onPress)) {
        deadAccels.add(accel);
        // The default key is taken (PowerToys Run holds Alt+Space): try the fallback.
        if (fallback && globalShortcut.register(fallback.electron, onPress)) {
          liveAccels[id] = fallback.accel;
          console.warn(`[desk] shortcut ${key} is held by another app -- using ${fallback.electron}`);
        } else {
          console.warn(`[desk] shortcut ${key} is held by another app -- use the tray menu`);
        }
      }
    }
    // Switchable Encasing OS Shell (Win32 AppBar / Wayland Layer-Shell), awconnect Sidecar, Multi-Ring Fairy Radial & MMO Hotbar
    const encasingShortcuts = [
      ["CommandOrControl+Alt+Shift+A", () => { void encasingShell.toggleShell().then(() => refreshTrayMenu()); }],
      ["Super+Shift+A", () => { void encasingShell.toggleZen().then(() => refreshTrayMenu()); }],
      ["CommandOrControl+Alt+Shift+C", () => { void encasingShell.toggleRight("connect"); }],
      ["CommandOrControl+Alt+Shift+O", () => { void encasingShell.toggleRight("ops"); }],
      ["CommandOrControl+Alt+R", () => { void encasingShell.toggleRadial(); }],
      ["CommandOrControl+Alt+A", () => { encasingShell.dispatchAction?.("agent.do"); }],
      ["CommandOrControl+Alt+Shift+D", () => { encasingShell.dispatchAction?.("input.dictate"); }],
      ["CommandOrControl+Alt+Shift+R", () => { encasingShell.dispatchAction?.("read.aloud"); }],
      ["CommandOrControl+Alt+V", () => { encasingShell.dispatchAction?.("read.aloud"); }],
      ["CommandOrControl+Alt+Shift+1", () => { encasingShell.dispatchAction?.("spirit.demiurge"); }],
      ["CommandOrControl+Alt+Shift+2", () => { encasingShell.dispatchAction?.("app.pillars"); }],
      ["CommandOrControl+Alt+Shift+3", () => { encasingShell.dispatchAction?.("spirit.lyra"); }],
      ["CommandOrControl+Alt+Shift+4", () => { encasingShell.dispatchAction?.("app.cmdctr"); }],
      ["CommandOrControl+Alt+Shift+5", () => { encasingShell.dispatchAction?.("inbox.open"); }],
      ["CommandOrControl+Alt+Shift+6", () => { encasingShell.dispatchAction?.("spirit.iris"); }],
      ["CommandOrControl+Alt+Shift+7", () => { encasingShell.dispatchAction?.("app.pulse"); }],
    ];
    for (const [chord, handler] of encasingShortcuts) {
      globalShortcut.register(chord, handler);
    }
    if (deadAccels.size) refreshTrayMenu();
    return { ok: true, dead: [...deadAccels] };
  }

  app.whenReady().then(async () => {
    try {
      const overlayGuardian = require("./overlay-guardian.cjs");
      overlayGuardian.installMouseIgnoreTracker(BrowserWindow);
      if (!smokeIsRequested) {
        overlayGuardian.startOverlayWatchdog({ BrowserWindow, intervalMs: 10000, log: debugLog });
      }
    } catch { /* ignore */ }
    // Protected video and music: start the Widevine CDM install (castLabs build) before
    // any browser window exists, so a DRM page finds it. Not awaited: it settles in about
    // a second, never rejects, and on stock Electron (no `components`) it does nothing.
    try { void require("./browser-widevine.cjs").getWidevine().ensure(); } catch { /* the browser falls back to Edge */ }
    // Lazy-create launcher & quickMenu on first hotkey/right-click instead of burning
    // 2 extra Electron renderer processes from boot.
    // And the resident window probe the hold/tap check reads: warm it in the
    // background so the first Alt+Space does not pay PowerShell's Add-Type.
    try { orbWindow.warmProbe(); } catch { /* the fairy is not up yet: it warms later */ }
    // Pre-warm the lightweight radial tool wheel shortly after boot so the VERY FIRST
    // Alt+Space hold opens in <1 frame instead of paying BrowserWindow + HTML cold start.
    if (!smokeIsRequested) setTimeout(() => { try { quickMenu.warm(); } catch { /* lazy fallback */ } }, 2500).unref?.();
    // The empty-desktop right-click (owner 2026-11-23): the NATIVE hook. It only
    // reports a plain right-press on the desktop background with no icon under the
    // cursor; apps/files/icons and Shift+right-click pass straight through.
    if (orbWindow.desktopRingOn()) {
      const hooked = ensureDesktopRightHook().start();
      if (!hooked.ok) console.warn(`[desk] desktop ring hook: ${hooked.error}`);
    }
    // Room Ear Arbitration (UDP :47942): coordinates active mic/voice ownership across
    // desktop workstation and laptop peers so only one machine in the room answers.
    try {
      const roomEar = require("./room-ear.cjs").createRoomEar({
        getIdleSeconds: () => { try { return powerMonitor.getSystemIdleTime(); } catch { return 0; } },
        log: (m) => console.warn(m),
      });
      roomEar.start();
      global.__aitherRoomEar = roomEar;
    } catch (err) {
      console.warn(`[desk] room-ear failed: ${err && err.message}`);
    }
    // The Copilot key -> this bar (copilot-key.cjs), when the setting is on (default).
    if (intentBarMemory.copilotKey()) {
      const st = copilotKey().start();
      if (st.reason && st.reason !== "starting") console.warn(`[desk] Copilot key: ${st.reason}`);
    }
    // Microphone permission: Electron DENIES getUserMedia by default, so the
    // push-to-talk renderer captured nothing and Ctrl+Shift+Space "had no effect"
    // (owner 2026-09-22). Grant audio/media to the desk's own windows.
    try {
      const { session } = require("electron");
      const grantMic = (p) => p === "media" || p === "audioCapture" || p === "microphone";
      session.defaultSession.setPermissionRequestHandler((_wc, permission, cb) => cb(grantMic(permission)));
      session.defaultSession.setPermissionCheckHandler((_wc, permission) => grantMic(permission));
    } catch { /* permission API absent: capture would fail, not silently pass */ }
    // Ahead of batch work on a saturated host (process-priority.cjs). The first
    // sweep runs once the GPU process and the windows exist; the timer catches later ones.
    setTimeout(() => require("./process-priority.cjs").keepDeskResponsive(app, { posture: deskPostureState }), 5000);
    // "Game on" (host posture / gaming.lock): Desk stands down -- every window throttled,
    // the overlay hidden, every Desk process BELOW_NORMAL -- and comes back after the
    // game (game-posture.cjs; 2026-10-16 the owner's game lagged in its start menu).
    if (!smokeIsRequested) {
      setTimeout(() => {
        const { wantedPriority } = require("./process-priority.cjs");
        require("./game-posture.cjs").startGamePosture({
          app,
          BrowserWindow,
          overlayVisible: () => Boolean(avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()),
          hideOverlay,
          showOverlay: () => showOverlay(),
          restorePriority: wantedPriority(process.env, deskPostureState) ?? require("node:os").constants.priority.PRIORITY_NORMAL,
          log: debugLog,
        });
      }, 6000);
    }
    // Desk bounds its own weight and never needs Task Manager (resource-watchdog.cjs):
    // reclaim under memory pressure, restart past a hard budget, and a utility process
    // ends a main process that has stopped answering (Garg 2026-10-16).
    let resourceWatchdogHandle = null;
    let hangWatchdogHandle = null;
    let safetyPoll = null;
    let edgeSyncTimer = null;
    let clusterSessionsTimer = null;
    let needsYouTimer = null;
    let endedSweepTimer = null;
    let askSweepTimer = null;
    const stopBackgroundWatchdogs = () => {
      isQuitting = true;
      mainLagStopped = true;
      if (mainLagTimer) { clearTimeout(mainLagTimer); mainLagTimer = null; }
      if (deskStateTimer) clearInterval(deskStateTimer);
      if (edgeRevealTimer) { clearInterval(edgeRevealTimer); edgeRevealTimer = null; }
      if (edgeSyncTimer) { clearInterval(edgeSyncTimer); edgeSyncTimer = null; }
      if (clusterSessionsTimer) { clearInterval(clusterSessionsTimer); clusterSessionsTimer = null; }
      if (roomFeedTimer) { clearInterval(roomFeedTimer); roomFeedTimer = null; }
      if (needsYouTimer) { clearInterval(needsYouTimer); needsYouTimer = null; }
      if (endedSweepTimer) { clearInterval(endedSweepTimer); endedSweepTimer = null; }
      if (askSweepTimer) { clearInterval(askSweepTimer); askSweepTimer = null; }
      if (safetyPoll) { clearInterval(safetyPoll); safetyPoll = null; }
      if (pcAudioWatch) { clearInterval(pcAudioWatch); pcAudioWatch = null; }
      try { resourceWatchdogHandle?.stop(); } catch { /* ignore */ }
      resourceWatchdogHandle = null;
      try { hangWatchdogHandle?.stop(); } catch { /* ignore */ }
      hangWatchdogHandle = null;
      try { avatarDock?.dispose?.(); } catch { /* ignore */ }
    };
    const signalShutdownHandle = bgHibernation.installGracefulSignalShutdown({
      app,
      onBeforeShutdown: () => stopBackgroundWatchdogs(),
      log: (line) => console.log(`[desk] ${line}`),
    });
    app.once("before-quit", () => {
      signalShutdownHandle.dispose();
      stopBackgroundWatchdogs();
    });

    // Clean up stale app.asar.bak / app.asar.pre-* artifacts in user-writable overlay dirs.
    if (app.isPackaged && process.resourcesPath) {
      setTimeout(() => {
        if (isQuitting) return;
        const parentDir = path.dirname(path.dirname(process.resourcesPath));
        bgHibernation.pruneStaleAsarBackups(
          [process.resourcesPath, path.join(parentDir, "previous", "resources")],
          { log: (line) => console.log(`[desk] ${line}`) },
        );
      }, 10_000).unref?.();
    }

    if (!smokeIsRequested) {
      const { session: electronSession, utilityProcess } = require("electron");
      resourceWatchdogHandle = require("./resource-watchdog.cjs").startResourceWatchdog({
        app,
        posture: deskPostureState,
        // Deliberate bulk work (the avatar library seed, in its own utility process) is
        // not a leak: while it runs the guard reclaims but never restarts the desk.
        hold: () => (avatarSeedActive ? "avatar library seed" : false),
        onBeforeExit: () => stopBackgroundWatchdogs(),
        reclaim: ({ pressure }) => {
          try { browserWindow.discardHiddenTabs({ pressure }); } catch { /* no browser */ }
          // Under pressure every page session gives up its cache, the agent's own too
          // (BROWSER-M3: it is a second session with its own cache).
          for (const ses of [electronSession.defaultSession,
            electronSession.fromPartition(browserWindow.PARTITION),
            electronSession.fromPartition(browserWindow.AGENT_PARTITION)]) {
            try { void ses.clearCache(); } catch { /* best effort */ }
          }
        },
        // CPU runaway: a renderer hot for a minute with none of its tabs on screen
        // (tab-discard.cjs pickCpuActions) -- hidden tabs discarded, protected ones frozen.
        cpuReclaim: (hot) => {
          try { return browserWindow.relieveBusyRenderers(hot.map((h) => h.pid)); } catch { return null; }
        },
        notify: (body) => {
          try { if (Notification.isSupported()) new Notification({ title: PRODUCT_NAME, body }).show(); } catch { /* no toast */ }
        },
      });
      hangWatchdogHandle = require("./resource-watchdog.cjs").startHangWatchdog({ utilityProcess });
    }
    if (smokeIsRequested) {
      runSmokeTest();
      return;
    }
    // Kid desk: the child's classroom and nothing else -- no avatar overlay, roster, agent
    // apps, palette, shortcuts, bridge or MCP. Everything adult below is never started.
    // Ratings from what each model and VRoid Hub SAY about it (rating-resolve.cjs): raise, never
    // lower, before any door reads a rating. Then keep asking AitherSafety: a plane that stops
    // answering closes mature once its last answer is too old.
    rederiveRatingsAtStart();
    refreshSafetyPosture();
    safetyPoll = setInterval(refreshSafetyPosture, SAFETY_POLL_MS);
    if (typeof safetyPoll.unref === "function") safetyPoll.unref();
    if (kidDeskMode().enabled) {
      startKidDesk();
      return;
    }
    // Transparent :8362 (awsh harness daemon) auto-boot: non-blocking, skipped when
    // already healthy, opted out (AITHER_DESK_NO_AUTOSTART=1 / AWDESK_NO_AUTOSTART=1),
    // or adk is not installed yet. Owned child stops cleanly in before-quit.
    void localNode.autoBootHarness();
    // Aeon's mood on every body's face (src/hooks/aeonMood.ts).
    startAeonMoodFeed();
    // The resident's body: VRM, or VaM when its persona asks (vam-avatar.cjs).
    startAvatarSourceWatch();
    // Which avatar each agent wears, from the person's catalog (after the kid-desk return
    // above: a child's desk never pulls an adult library).
    startAitherBody();
    avatarCatalogSync.startCatalogSync({
      log: debugLog,
      // The whole pass (catalog pull downloads + library seed) does bulk I/O with big
      // Buffers: the desk is doing DELIBERATE work, so the memory guard must not read
      // it as a leak (it reclaims, never restarts).
      onWork: (active) => { avatarSeedActive = Boolean(active); },
      // The library seed walks the whole roster, so it runs in a utility process: its
      // 2 GB of model reads never become the desk's own heap (2026-11-20: main
      // 150 -> 655 MB in one pass, then the desk vanished).
      seedRunner: (() => {
        const runner = require("./avatar-seed-runner.cjs").createSeedRunner({
          fork: (script, args, options) => require("electron").utilityProcess.fork(script, args, options),
          scriptPath: path.join(__dirname, "avatar-library-seed-worker.cjs"),
          log: debugLog,
        });
        return () => runner.run();
      })(),
    });
    // The rogues gallery: share/stream = safe mode, VRoid Studio exports, his rotation sets.
    startGalleryWatches();
    // Unpackaged runs (npx electron .) have no Start Menu shortcut registering
    // the AUMID, so Windows shows the RAW id as every toast's header — the
    // owner's decision-card notification read "com.xikhar.persona" instead of
    // the app's name (screenshot, 2026-08-25). Dev uses the display name;
    // packaged installs carry the awdesk id. Changing the AUMID resets toast
    // grouping and per-app notification settings once — the deliberate cost
    // of the rename, not a regression to chase.
    const appIdentity = require("./app-identity.cjs");
    app.setAppUserModelId(
      appIdentity.resolveAppUserModelId({
        isPackaged: app.isPackaged,
        internalAppName: INTERNAL_APP_NAME,
      }),
    );
    app.dock?.hide();
    if (app.isPackaged) app.setAsDefaultProtocolClient(protocolScheme);

    // chrome.identity for the extensions the Aither Browser loads (awconnect's own
    // Sign in). awconnect-webauth.cjs owns the auth window + callback interception;
    // this only wires its channel, and MUST happen before the browser window opens,
    // because the extension's MV3 worker can ask at any moment after it loads.
    const webauth = require("./awconnect-webauth.cjs").install({
      ipcMain,
      session: require("electron").session.fromPartition(browserWindow.PARTITION),
      // ONE identity: the built-in awconnect takes the desk's Online session instead of
      // its own OIDC flow (only the staged awconnect build; any other extension gets {}).
      deskSession: (id, ses) => browserWindow.awconnectDeskSession(id, ses),
    });
    // One identity: a sign-in/out of the Online session reaches every desk-hosted OS page
    // at once (the overlay frames over web pages already follow it, browser-overlay.cjs).
    // Here, after ready: the Online partition's session does not exist before it.
    browserWindow.watchOnlineAuth((signedIn) => {
      pushHostAuth(signedIn);
      // Signed in on the Online tab itself (no auth.json, no terminal): that session is
      // the door that knows the account, so the workspace host is looked up from it too.
      if (signedIn) void adoptWorkspaceFromOnline();
    });
    // The account's workspace host was adopted or forgotten: every surface follows.
    deskTenantAuto.onWorkspaceChange((result) => {
      console.log(`[desk] workspace host ${result.cleared ? "forgotten" : `adopted: ${result.host}`}`);
      browserWindow.followTenant();
      refreshNotificationBadges();
      if (tray) refreshTrayMenu();
    });
    // Already signed in when the Desk starts: the Online session's own bearer.
    void adoptWorkspaceFromOnline();
    // "Message everyone -> My devices" (Hearth broadcast): this person's own messages to
    // themselves, as a desktop notification, spoken when they asked (desk-inbox.cjs).
    require("./desk-inbox.cjs").createDeskInbox({
      token: () => browserWindow.onlineToken(),
      notify: (title, body, urgent) => {
        const { Notification } = require("electron");
        if (Notification.isSupported()) new Notification({ title, body, urgency: urgent ? "critical" : "normal" }).show();
      },
      speak: (text) => speakAloud(text, undefined, undefined, "slot0", "service:awdesk"),
    }).start();
    if (webauth && webauth.ok === false) {
      // A mis-wired session would silently degrade to the inert stub: say so.
      console.error("[awconnect] chrome.identity bridge did not install:", webauth.error || webauth);
    }

    ipcMain.handle("desk:get-snapshot", () => {
      // The renderer pulls this once per mount — including after the window
      // reload applyCharacter() does. Spawned avatar slots live only in main's
      // memory, and until 2026-08-24 nothing re-sent them after a reload, so
      // switching characters silently cleared every extra avatar while the
      // tray still listed them. Replay them here: the renderer registers its
      // event listener synchronously right after calling getSnapshot(), so by
      // the time this handler runs the listener exists — a push from here
      // cannot race the subscription (a push from did-finish-load can).
      // The renderer de-dupes by slotId, so a second pull cannot double-spawn.
      if (avatarWindow && !avatarWindow.isDestroyed()) {
        for (const [slotId, info] of avatarSlots) {
          avatarWindow.webContents.send("desk:event", {
            type: "spawn-avatar",
            slotId,
            modelUrl: info.modelUrl,
          });
        }
        if (avatarSlots.size > 0) debugLog("replayed avatar slots", avatarSlots.size);
        // A fresh renderer has no mic open; open mic survives a reload.
        if (openMicOn) avatarWindow.webContents.send("desk:event", { type: "open-mic", on: true });
      }
      // The snapshot the renderer asked for is the LAST STATE event; capture it
      // before the physics replay below, which goes through emitToRenderer and
      // would otherwise overwrite it with a tune-avatar the renderer's
      // `type === "state"` check ignores -- leaving the voice state unset.
      const snapshot = latestEvent;
      if (avatarWindow && !avatarWindow.isDestroyed()) {
        // The physics knobs live only in cast.json + this process (never in
        // the renderer's storage), so a fresh renderer is told them here, for
        // the resident and every slot just replayed. Same no-race argument.
        try {
          roomStageHost.replayPhysics(roomStageDeps(), stagePaneImpl().bodies());
        } catch (error) {
          debugLog("replayPhysics failed", error?.message || error);
        }
        // A fresh renderer has no body choice either: tell it (VRM or VaM + why).
        void refreshAvatarSource({ force: true });
        // ...nor any injuries: the resident's and every replayed slot's, at the current gate.
        replayInjuries({ force: true });
      }
      return snapshot;
    });
    ipcMain.on("desk:hide", () => void hideOverlay());

    // ---- Desk panel IPC (the bead deck) -------------------------------------
    // The deck is a VIEW over main's state: it pulls deckState() once on mount,
    // subscribes to desk:event pushes for updates, and routes every action
    // back through the same functions the old menus used — no second path to
    // drift from.
    ipcMain.handle("desk:deck-get-state", (event) => deckStateFor(event && event.sender));
    ipcMain.on("desk:deck-open", () => createDeckWindow());
    ipcMain.on("desk:deck-close", () => {
      if (deckWindow && !deckWindow.isDestroyed()) deckWindow.close();
    });
    ipcMain.handle("desk:deck-answer", (_event, payload) => {
      const { id, choice } = payload || {};
      return answerDeckCard(id, choice, deckWindow);
    });
    // STEER a card: "none of these options — do this instead". The card plane's
    // write verb the deck never had (integration-map gap 3): without it, a card
    // whose right answer was not one of its options had to be retyped in a
    // terminal. Mirrored to the coordination channel like an answer, so the
    // sessions see the order and not just its effect.
    ipcMain.handle("desk:deck-session", (_event, cardId) => deckSession(cardId));
    ipcMain.handle("desk:deck-session-act", (_event, payload) => deckSessionAct(payload));
    ipcMain.handle("desk:deck-open-file", (_event, cardId, file) => {
      const ctx = deckSession(cardId);
      const wanted = String(file || "");
      if (!ctx || !ctx.ok || !Array.isArray(ctx.files) || !ctx.files.includes(wanted)) {
        return { ok: false, error: "not a file this session edited" };
      }
      try {
        if (!fs.existsSync(wanted)) return { ok: false, error: "that file is gone" };
        shell.showItemInFolder(wanted);
        return { ok: true };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // A link in a card (a PR, a URL in a session's answer): http(s) only, through
    // the browser policy, into an Aither Browser window -- never shell.openExternal.
    ipcMain.handle("desk:deck-open-url", (_event, url) => {
      const verdict = browserPolicy.sanitizeUrl(String(url || ""));
      if (!verdict.ok || !/^https?:/i.test(verdict.url)) return { ok: false, error: verdict.reason || "not a web link" };
      try {
        browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
        return { ok: true };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    ipcMain.handle("desk:deck-steer", (_event, payload) => {
      const { id, text } = payload || {};
      const ok = decisionCards.steerCard(id, text);
      if (ok) {
        void postToRelay(RELAY_CHANNEL, `steered ${id}: ${String(text).slice(0, 300)} (via desk)`)
          .then(() => void refreshRelayFeed());
      }
      return ok;
    });
    // A credential typed into a desk card row. The row's masked field hands the
    // value straight here; main pipes it into secret_prompt.py's stdin door and
    // learns only "stored, N chars" — the value is never logged, never kept in
    // a deck-state field, and never an argv element (see storeCardCredential).
    // Until this existed the desk's only door to a credential card was the
    // standalone Tk dialog — the separate dialogue the owner vetoed.
    ipcMain.handle("desk:card-credential", (_event, payload) => {
      const { id, value } = payload || {};
      return storeCardCredential(id, value);
    });
    // One-stop-shop data: the Aitherium marketplace via market-client.cjs
    // (MCP to the local gateway, session bearer — same story as relay).
    ipcMain.handle("desk:market-browse", async (_event, query) => {
      const result = await marketClient.browse(typeof query === "string" ? query : "", "", 24);
      // Only a listing THIS process was shown can be installed (same rule as vroidSeen):
      // the renderer names an id, never a path or a flag.
      for (const listing of result.listings || []) {
        if (listing && typeof listing.id === "string") marketSeen.add(listing.id);
      }
      return result;
    });
    // Install = `adk pack install <id>` (awdk's one resolver: awpack, Library, awnode
    // ext; one lock record with source + sha256). Main asks first, in a native dialog
    // the page cannot answer for it, and asks AGAIN before any third-party add-on.
    ipcMain.handle("desk:market-install", async (_event, listingId) => {
      const id = typeof listingId === "string" ? listingId : "";
      if (!marketSeen.has(id)) return { ok: false, id, detail: "not a listing the market showed this desk" };
      const parent = deckWindow && !deckWindow.isDestroyed() ? deckWindow : undefined;
      const confirm = async (step, info) => {
        const third = step === "community";
        const options = {
          type: third ? "warning" : "question",
          buttons: [third ? "Install anyway" : "Install", "Cancel"],
          defaultId: third ? 1 : 0,
          cancelId: 1,
          title: third ? "Third-party add-on" : "Install add-on",
          message: third
            ? `${info.id} is a third-party add-on nobody at Aitherium reviewed.`
            : `Install ${info.id}?`,
          detail: third
            ? "It runs with your permissions. Read it first. Install it anyway?"
            : `Runs: adk pack install ${info.id} (verified, recorded with its source and hash).`,
        };
        const { response } = parent
          ? await dialog.showMessageBox(parent, options)
          : await dialog.showMessageBox(options);
        return response === 0;
      };
      return marketClient.installWithConsent(id, { confirm });
    });
    // The avatar store (W4-04): the person's own library and VRoid Hub search,
    // both through the broker (market-client.cjs -> portal /api/avatars). The
    // renderer names a library id or a VRoid model id, never a path, a rating or
    // a "downloadable" flag: a VRoid install is looked up in the results THIS
    // process last received from the broker, so the age flags that gate it are
    // the broker's, not the renderer's.
    ipcMain.handle("desk:avatar-library", () => avatarLibrarySync.libraryView());
    ipcMain.handle("desk:vroid-browse", async (_event, payload) => {
      const { source, keyword, cursor } = payload || {};
      const result = await marketClient.vroidBrowse(
        typeof source === "string" ? source : "search",
        typeof keyword === "string" ? keyword : "",
        typeof cursor === "string" ? cursor : "",
      );
      // While the adult-content gate is closed no R15/R18 row reaches the Deck
      // (ACG004, carried over from model-browser.py); only listed models enter
      // vroidSeen, so an unlisted one cannot be installed either.
      // ...and the AUDIENCE (owner 2026-11-17): Hearth/Work/safe mode list nothing above them.
      const g = require("./avatar-gallery.cjs");
      const cap = g.audienceCap(g.readGallery(galleryCastRaw()), { autoSafe: require("./content-rating.cjs").getAutoSafe() });
      const models = avatarLibrarySync.visibleVroidModels(result.models, avatarLibrarySync.gateOpen())
        .filter((m) => g.tierAllowed(require("./vroid-link.cjs").tierOfModel(m), cap));
      for (const model of models) {
        if (model && typeof model.id === "string") vroidSeen.set(model.id, model);
      }
      while (vroidSeen.size > 500) vroidSeen.delete(vroidSeen.keys().next().value);
      return { ...result, models };
    });
    ipcMain.handle("desk:avatar-install", async (_event, payload) => {
      const { kind, id } = payload || {};
      if (typeof id !== "string" || !id) return { ok: false, reason: "no avatar named" };
      const deps = { apply: applyCharacter };
      let result;
      if (kind === "library") {
        result = await avatarLibrarySync.installLibraryAvatar(id, deps);
      } else if (kind === "vroid") {
        const model = vroidSeen.get(id);
        if (!model) return { ok: false, reason: "search VRoid Hub again, then choose the model" };
        {
          const g = require("./avatar-gallery.cjs");
          const cap = g.audienceCap(g.readGallery(galleryCastRaw()), { autoSafe: require("./content-rating.cjs").getAutoSafe() });
          if (!g.tierAllowed(require("./vroid-link.cjs").tierOfModel(model), cap)) return { ok: false, reason: "not available for who may see this desk right now" };
        }
        result = await avatarLibrarySync.installVroidModel(model, deps);
      } else {
        return { ok: false, reason: "unknown avatar source" };
      }
      if (result.ok) sendDeckState();
      else debugLog("avatar install refused:", result.reason);
      return result;
    });
    // Avatar previews (owner, 2026-09-10: "let it give real previews"): the
    // deck asks for a character's cached preview and hands back one it just
    // rendered offscreen. Names are slug-validated — the renderer never names
    // a path. A thumb read/write failure is never fatal: the card falls back
    // to its monogram tile.
    // The rogues gallery's page contract (gallery-host.cjs): verb + one argument object.
    {
      const handlers = require("./gallery-host.cjs").galleryHandlers(() => galleryDeps());
      ipcMain.handle("desk:gallery", (event, verb, arg) => {
        // Only the gallery page itself (its window, or its aither://gallery tab) -- never the
        // avatar window or another preload.cjs window (review of #122).
        if (!isGallerySender(event)) return { ok: false, error: "only the gallery page may do that" };
        const fn = Object.prototype.hasOwnProperty.call(handlers, verb) ? handlers[verb] : null;
        if (!fn) return { ok: false, error: `unknown gallery verb ${String(verb)}` };
        try {
          return fn(arg && typeof arg === "object" ? arg : {});
        } catch (error) {
          return { ok: false, error: error && error.message ? error.message : String(error) };
        }
      });
    }
    ipcMain.handle("desk:character-thumb", (_event, name) => {
      // A body the audience hides has no picture either (owner 2026-11-17).
      if (!isValidCharacterName(name) || isHidden(name)) return null;
      try {
        const file = characterThumbPath(name);
        if (!fs.existsSync(file)) return null;
        return `data:image/jpeg;base64,${fs.readFileSync(file).toString("base64")}`;
      } catch {
        return null;
      }
    });
    // The rater's full-body frame (rate-characters.py --vision reads
    // fullbody.jpg before thumbnail.jpg). Same validation as the thumbnail.
    ipcMain.handle("desk:save-character-turntable", (_event, name, shot, dataUrl) => {
      if (!isValidCharacterName(name)) return false;
      const index = Number(shot);
      if (!Number.isInteger(index) || index < 0 || index > 23) return false;
      const prefix = "data:image/jpeg;base64,";
      if (typeof dataUrl !== "string" || !dataUrl.startsWith(prefix)) return false;
      const base64 = dataUrl.slice(prefix.length);
      if (base64.length === 0 || base64.length > 2 * 1024 * 1024) return false;
      try {
        const dir = path.join(ROSTER_DIR, name, "turntable");
        fs.mkdirSync(dir, { recursive: true });
        fs.writeFileSync(path.join(dir, `${String(index).padStart(2, "0")}.jpg`), Buffer.from(base64, "base64"));
        return true;
      } catch (error) {
        debugLog("turntable write failed", name, index, error);
        return false;
      }
    });
    ipcMain.handle("desk:save-character-fullbody", (_event, name, dataUrl) => {
      if (!isValidCharacterName(name)) return false;
      const prefix = "data:image/jpeg;base64,";
      if (typeof dataUrl !== "string" || !dataUrl.startsWith(prefix)) return false;
      const base64 = dataUrl.slice(prefix.length);
      if (base64.length === 0 || base64.length > 2 * 1024 * 1024) return false;
      try {
        fs.writeFileSync(path.join(ROSTER_DIR, name, "fullbody.jpg"), Buffer.from(base64, "base64"));
        rosterCapture.done.add(name);
        return true;
      } catch (error) {
        debugLog("fullbody write failed", name, error);
        return false;
      }
    });
    ipcMain.handle("desk:save-character-thumb", (_event, name, dataUrl) => {
      if (!isValidCharacterName(name)) return false;
      const prefix = "data:image/jpeg;base64,";
      if (typeof dataUrl !== "string" || !dataUrl.startsWith(prefix)) return false;
      const base64 = dataUrl.slice(prefix.length);
      // A 256x256 JPEG of a face is ~10-30 KB; 2 MB is a generous ceiling that
      // still refuses a renderer bug trying to write a model file here.
      if (base64.length === 0 || base64.length > 2 * 1024 * 1024) return false;
      try {
        fs.writeFileSync(characterThumbPath(name), Buffer.from(base64, "base64"));
        return true;
      } catch (error) {
        debugLog("thumbnail write failed", name, error);
        return false;
      }
    });
    // The per-avatar direct chat READ side: every reply under one message
    // (the thread = the conversation with that agent). [] on any failure.
    ipcMain.handle("desk:relay-thread", (_event, messageId) =>
      fetchRelayThread(RELAY_CHANNEL, typeof messageId === "string" ? messageId : ""));
    // System awareness snapshots (#9) — read-only, fail-soft by contract.
    ipcMain.handle("desk:system-snapshot", () => systemSnapshot());
    // The Atlas board + digest, through atlas-client.cjs (gateway MCP). The
    // digest is a write, so main never accepts an argument for it: the tool
    // targets the owner the gateway already knows.
    ipcMain.handle("desk:atlas-board", () => atlasBoard());
    ipcMain.handle("desk:atlas-digest", () => atlasDigest());
    // Local Spatial XR & Hand-Cam daemon (xr-client.cjs -> 127.0.0.1:9455).
    ipcMain.handle("desk:xr-snapshot", () => xrSnapshot());
    ipcMain.handle("desk:xr-cam-toggle", (_event, args) =>
      xrCamToggle(args && typeof args === "object" ? args : {}));
    ipcMain.handle("desk:xr-cam-config", (_event, args) =>
      xrCamConfig(args && typeof args === "object" ? args : {}));
    ipcMain.handle("desk:xr-display-mode", (_event, mode) =>
      xrDisplayMode(typeof mode === "string" ? mode : "apply"));
    ipcMain.handle("desk:xr-gesture", (_event, action, extra) =>
      xrGesture(action, extra && typeof extra === "object" ? extra : {}));
    ipcMain.handle("desk:xr-macro", (_event, id) => xrMacro(id));
    ipcMain.handle("desk:xr-whisper", (_event, text, extra) =>
      xrWhisper(text, extra && typeof extra === "object" ? extra : {}));
    ipcMain.handle("desk:xr-glance", (_event, prompt) => xrGlance(prompt));
    ipcMain.handle("desk:xr-pair-info", () => xrPairInfo());
    ipcMain.handle("desk:xr-adb-bridge", (_event, serial) =>
      xrAdbBridge(typeof serial === "string" ? serial : ""));
    ipcMain.handle("desk:run-command", (_event, id) => {
      try {
        runCommand(String(id || ""), undefined, { surface: "avatar" });
        return { ok: true };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // A live discussion (discuss.cjs). Starting answers at once -- the run itself can
    // last minutes -- and the engine speaks through the swarm's own bodies.
    ipcMain.handle("desk:discuss", (_event, req) =>
      swarmApi({ ...(req && typeof req === "object" ? req : {}), action: "discuss" }));
    ipcMain.handle("desk:voice-snapshot", () => voiceSnapshot());
    // Plan: configurable voice input + hotkeys, ONE settings surface.
    ipcMain.handle("desk:settings-get", () => {
      try {
        const cc = require("./cast-config.cjs");
        const { snapshot } = cc.load();
        const voice = cc.resolveVoice ? cc.resolveVoice(snapshot) : null;
        const input = cc.resolveInput(snapshot);
        const overrides = cc.resolveHotkeys(snapshot);
        const ctx = { listening: listeningNow(), micMuted: input.micMuted };
        const hotkeys = commandRegistry.shortcuts(overrides).map((k) => {
          const command = commandRegistry.byId(k.id);
          const label = command ? commandRegistry.labelOf(command, ctx) : k.id;
          return { ...k, label, dead: deadAccels.has(k.accel) };
        });
        return { ok: true, voice, input, hotkeys, deadAccels: [...deadAccels], overlay: overlaySettings(), neurons: orbWindow.neuronsOn(), display: displaySettingsNow(), fairy: orbWindow.dropSettings(), desktopRing: orbWindow.desktopRingOn(), ringAt: orbWindow.ringAtMode() };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // The overlay switches (overlay-policy.cjs): known keys only, validated twice
    // (cleanPatch here, cast-config's OVERLAY_FIELDS on write).
    ipcMain.handle("desk:settings-set-overlay", (_event, patch) => {
      try {
        const result = setOverlaySettings(patch);
        return result.ok ? { ok: true, overlay: overlaySettings() } : { ok: false, error: result.error };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // Visual neurons (neurons-model.cjs): a per-viewer switch in orb.json, off by
    // default. orb-window owns the state, the graph and the batched send.
    ipcMain.handle("desk:settings-set-neurons", (_event, on) => {
      try {
        const result = orbWindow.setNeurons(on === true);
        refreshTrayMenu();
        return { ok: true, neurons: result.neurons };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // Companion display (display-mode.cjs, owner 2026-11-20): the same four modes the
    // fairy/avatar menus and the palette carry; this is the Settings switch.
    ipcMain.handle("desk:settings-set-display", async (_event, mode) => {
      try {
        if (!displayMode.MODES.includes(String(mode || ""))) {
          return { ok: false, error: `mode is one of ${displayMode.MODES.join(", ")}` };
        }
        const result = await applyDisplayMode(String(mode));
        return { ok: true, display: { mode: result.mode, swarm: result.swarm } };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // A dropped fairy's behaviour (fairy-drop.cjs, owner 2026-11-23): the global
    // default the Settings page edits. A per-fairy answer comes from its own menu.
    ipcMain.handle("desk:settings-set-fairy", (_event, patch) => {
      try {
        const result = orbWindow.setDropDefault(patch && typeof patch === "object" ? patch : {});
        return { ok: true, fairy: orbWindow.dropSettings(), drop: result.drop };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // The desktop right-click ring switch (owner 2026-11-23): start/stop the native
    // hook with it. Off = the hook is not running at all (no listener, no work).
    ipcMain.handle("desk:settings-set-desktop-ring", (_event, on) => {
      try {
        const result = orbWindow.setDesktopRing(on === true);
        if (result.desktopRing) {
          const hooked = ensureDesktopRightHook().start();
          if (!hooked.ok) return { ok: false, error: hooked.error, desktopRing: result.desktopRing };
        } else if (desktopRightHook) {
          desktopRightHook.stop();
        }
        return { ok: true, desktopRing: result.desktopRing };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // "Ring opens at": screen centre (default) or where I click.
    ipcMain.handle("desk:settings-set-ring-at", (_event, mode) => {
      try {
        const result = orbWindow.setRingAt(String(mode || ""));
        return { ok: true, ringAt: result.ringAt };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // How long the fairy's asking card stays open (card-stay.cjs, owner 2026-11-22):
    // the same Settings family as Fairy drops. The idle timeout is OFF by default.
    ipcMain.handle("desk:settings-set-card", (_event, patch) => {
      try {
        const result = orbWindow.setCardSettings(patch && typeof patch === "object" ? patch : {});
        return { ok: true, fairy: orbWindow.dropSettings(), card: result.card };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    ipcMain.handle("desk:settings-set-input", (_event, patch) => {
      try {
        const { write } = require("./cast-config.cjs");
        const clean = patch && typeof patch === "object" ? patch : {};
        const result = write((draft) => {
          draft.input = { ...(draft.input || {}), ...clean };
        });
        if (result.ok) {
          // Only a talk-mode or mute change moves the open mic: picking a new
          // device must not re-open a mic the owner just switched off.
          if ("talkMode" in clean || "micMuted" in clean) applyTalkMode({ announce: true });
          refreshTrayMenu();
        }
        return result;
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // Probe: is this accel free? Never commits. Collision against OUR OWN
    // registry is checked first (pure data, zero risk); an OS-level probe only
    // runs for a key nothing in the registry already claims.
    ipcMain.handle("desk:settings-probe-accel", (_event, accel, excludeId) => {
      try {
        const candidate = String(accel || "").trim();
        if (!candidate) return { ok: false, reason: "empty" };
        const overrides = loadHotkeyOverrides();
        const holder = commandRegistry.shortcuts(overrides).find(
          (k) => k.accel === candidate && k.id !== excludeId,
        );
        if (holder) return { ok: false, reason: `used by "${holder.id}" in this app` };
        if (listenState === "listening") return { ok: false, reason: "cannot probe while listening" };
        const key = commandRegistry.electronAccel(candidate);
        const got = globalShortcut.register(key, () => {});
        if (got) globalShortcut.unregister(key);
        return got ? { ok: true } : { ok: false, reason: "held by another application" };
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    ipcMain.handle("desk:settings-set-hotkey", (_event, id, accel) => {
      try {
        const clean = String(accel || "").trim();
        const { write } = require("./cast-config.cjs");
        const result = write((draft) => {
          draft.hotkeys = { ...(draft.hotkeys || {}) };
          if (clean) draft.hotkeys[id] = clean;
          else delete draft.hotkeys[id];
        });
        if (result.ok) {
          const applied = applyHotkeys();
          return { ...result, applied };
        }
        return result;
      } catch (error) {
        return { ok: false, error: String((error && error.message) || error) };
      }
    });
    // Plan: Aither World bricks -- the Updates section of Settings. adk bricks
    // (awdk) owns every decision; the desk only runs it (bricks-client.cjs).
    // Account: link this machine to aitherium.com through `adk link` (awdk owns
    // the device grant, the shared sign-in and the role-aware bundle).
    ipcMain.handle("desk:link-status", async () => require("./link-client.cjs").linkStatus());
    // Connections: is every piece (account, gateway, adk, awsh, awconnect) joined up?
    ipcMain.handle("desk:connections", async () => require("./connections.cjs").connections({
      linkStatus: () => require("./link-client.cjs").linkStatus(),
      awconnect: latestAwconnectStatus,
      workspace: { tenantId: deskTenantAuto.signedInTenantId(), tenant: deskTenant.currentTenant() },
    }));
    ipcMain.handle("desk:connections-run", async (_event, id) => {
      const name = String(id || "");
      if (!require("./connections.cjs").RUNNABLE.includes(name) || name === "link") {
        return { ok: false, error: `${name} cannot run from Connections` };
      }
      if (name === "console.open") { openConsole("sessions"); return { ok: true }; }
      if (name === "workspace.pick") return pickOwnerWorkspace();
      return (await runCommand(name, undefined, { surface: "palette" })) || { ok: true };
    });
    ipcMain.handle("desk:link-start", async () => {
      const res = await require("./link-client.cjs").linkStart();
      const url = res.ok && res.data && res.data.approve_url;
      // Only an https link from Identity is opened; anything else is shown, not followed.
      if (typeof url === "string" && /^https:\/\//.test(url)) openLinkFromDesk(url);
      return res;
    });
    ipcMain.handle("desk:link-poll", async (_event, deviceCode) => {
      const res = await require("./link-client.cjs").linkPoll(String(deviceCode || ""));
      const d = res.data || {};
      if (d.status === "complete") {
        const who = d.username || "you";
        const said = d.role === "owner" ? `Linked. Welcome back, ${who}.` : `Linked as ${who}.`;
        try { void speakAloud(said, undefined, undefined, "slot0", "service:awdesk-voice"); } catch { /* best-effort */ }
      }
      return res;
    });
    ipcMain.handle("desk:bricks-list", async () => {
      const { listBricks } = require("./bricks-client.cjs");
      return listBricks();
    });
    ipcMain.handle("desk:bricks-act", async (_event, verb, name) => {
      const { actOnBrick } = require("./bricks-client.cjs");
      const res = await actOnBrick(String(verb || ""), String(name || ""));
      if (verb === "upgrade" || verb === "rollback") {
        const d = res.data || {};
        const said = res.ok
          ? `${d.id || name} is now ${d.to || "updated"}.`
          : (d.rolled_back ? `${d.id || name} failed its test and was rolled back.` : `${name}: ${res.error}`);
        try { void speakAloud(said, undefined, undefined, "slot0", "service:awdesk-voice"); } catch { /* best-effort */ }
      }
      return res;
    });
    ipcMain.handle("desk:settings-list-mic-devices", async () => {
      // Devices are enumerated in the RENDERER (Web API, needs a getUserMedia
      // grant for labels) -- this handler exists only so a non-React pane
      // (settings.html, no App.tsx) can request the SAME permission grant this
      // process already hands out via setPermissionRequestHandler.
      return { ok: true, note: "enumerate via navigator.mediaDevices in the renderer" };
    });
    // Push-to-talk (2026-08-29): base64 wav from the renderer's MediaRecorder
    // -> temp file -> gateway transcribe_audio -> transcript. Errors return
    // "ERROR: ..." strings so the renderer can show them without a throw.
    // Slice C. The transcript is a COMMAND: commandAction is what the room
    // publisher is attached to, so the owner's words appear in the room and the
    // answer comes back through the avatar's voice.
    ipcMain.handle("desk:voice-heard", (_event, text, provenance) => handleVoiceHeard(text, provenance));
    function stopSpeaking() {
      for (const win of BrowserWindow.getAllWindows()) {
        if (!win.isDestroyed()) {
          try { win.webContents.send("desk:event", { type: "stop-speech" }); } catch { /* ignore */ }
        }
      }
    }
    ipcMain.on("desk:voice-listen-state", (_event, state) => {
      const next = String(state || "idle");
      const prev = listenState;
      // Barge-in: the moment capture starts, cut any playing TTS so the avatar never talks over the owner.
      if (next === "listening" && prev !== "listening") stopSpeaking();
      // OWNER BARGE-IN: a live discussion pauses the moment the owner starts talking
      // and comes back when the mic is idle again. Guarded: a discussion is a
      // convenience and must never be able to break the voice path.
      try {
        const engine = getDiscussEngine();
        if (engine.state().running) {
          if (next === "listening") engine.pause("the owner started talking");
          else if (next === "idle" || next.startsWith("error:")) engine.resume();
        }
      } catch { /* no discussion engine: nothing to pause */ }
      // A failed capture ends a waiting ask with the reason. Under open mic a
      // cough is not an answer: keep waiting until the ask's own timeout.
      if (next.startsWith("error:") && !openMicOn) voiceAsk.fail(next.slice(6).trim());
      listenState = next;
      refreshTrayMenu();
      // The toggle was INVISIBLE (state only reached the tray label) -- so a
      // press looked like "nothing happened" (owner, 2026-09-22). Speak the
      // transitions and every error through the avatar so the owner always knows.
      try {
        // Open mic hears every sentence: announcing each one would talk over
        // the owner, and "nothing was heard" is just a cough the detector let through.
        if (openMicOn && (next === "listening" || next === "transcribing" || /nothing was (heard|recorded)/.test(next))) {
          return;
        }
        if (next === "listening" && prev !== "listening") {
          void speakAloud("Listening.", undefined, undefined, "slot0", "service:awdesk-voice");
        } else if (next === "transcribing") {
          void speakAloud("Got it.", undefined, undefined, "slot0", "service:awdesk-voice");
        } else if (next.startsWith("error:")) {
          void speakAloud("Voice error: " + next.slice(6).trim().slice(0, 200), undefined, undefined, "slot0", "service:awdesk-voice");
        }
      } catch { /* speech is best-effort */ }
    });
    ipcMain.handle("desk:voice-transcribe", async (_event, audioB64, format) => {
      try {
        if (typeof audioB64 !== "string" || audioB64.length === 0) {
          return "ERROR: no audio received";
        }
        const { transcribe } = require("./voice-client.cjs");
        const os = require("os");
        const path = require("path");
        const fs = require("fs");
        const isWebm = format === "webm";
        const tmp = path.join(os.tmpdir(), `desk-ptt-${Date.now()}.${isWebm ? "webm" : "wav"}`);
        fs.writeFileSync(tmp, Buffer.from(audioB64, "base64"));
        // Chromium's MediaRecorder emits webm/opus; whisper (PyAV) decodes
        // it, but 16k mono wav is the proven lane — convert when webm.
        let wav = tmp;
        if (isWebm) {
          wav = path.join(os.tmpdir(), `desk-ptt-${Date.now()}.wav`);
          // Off the event loop: execFileSync here held the main process -- IPC,
          // every window's input, the room stage -- for the whole conversion
          // (up to its 30 s timeout) on every push-to-talk.
          const { execFile } = require("child_process");
          await new Promise((resolve, reject) => {
            execFile("ffmpeg", ["-y", "-i", tmp, "-ar", "16000", "-ac", "1", wav],
              { windowsHide: true, timeout: 30000 }, (error) => (error ? reject(error) : resolve()));
          });
          fs.unlink(tmp, () => {});
        }
        // THE BRIDGE (drop-router doctrine, measured 2026-08-29): a HOST
        // temp path does not exist in the gateway — transcribe_audio reads
        // the file in ITS filesystem. Stage into the shared Library bind and
        // hand over the container path, exactly like the drop lane does.
        // Empty-capture guard (measured 2026-09-22): the recorder produced 110-byte
        // webm containers with ZERO audio frames, and whisper hallucinated "That's it."
        // from them into phantom commands. Refuse tiny audio and say WHY.
        try {
          const bytes = fs.statSync(wav).size;
          if (bytes < 2048) {
            fs.unlink(wav, () => {});
            return "ERROR: no audio captured - the microphone produced no sound. Check your input device in Windows Sound settings.";
          }
        } catch { /* stat failed: let the lanes below report */ }
        // Host STT shim first: reads the HOST wav directly (no Library-bind hop)
        // and answers the perception /voice/transcribe/base64 contract even when
        // the gateway/perception voice service is down.
        // Note: "" is a valid "nobody spoke" answer from :8084/:10004/:8195 —
        // only null means the local lane failed and should fall through.
        let hostSttFailed = false;
        try {
          const { transcribeHostFile } = require("./voice-client.cjs");
          const shimText = await transcribeHostFile(wav);
          if (shimText !== null) { fs.unlink(wav, () => {}); return shimText.trim(); }
          hostSttFailed = true;
        } catch { hostSttFailed = true; /* fall through to the cloud lane */ }
        // Aither's recognizer in the cloud (POST /api/voice/hear with the user's own
        // login): the lane a desk has when no fleet runs beside it. "" is an honest
        // "nobody spoke"; null means try the gateway lane.
        try {
          const { transcribeCloud } = require("./voice-client.cjs");
          const cloudText = await transcribeCloud(wav);
          if (cloudText !== null) { fs.unlink(wav, () => {}); return cloudText.trim(); }
        } catch { /* fall through to the gateway lane */ }
        // One quick base64 retry against local AitherVoice (:8084) before touching
        // the gateway container-path lane (aitheros-mcpgateway does not mount
        // /app/AitherOS/Library, so container-path transcribe_audio throws Errno 2).
        if (hostSttFailed) {
          try {
            const { transcribeHostFile } = require("./voice-client.cjs");
            const retryText = await transcribeHostFile(wav);
            if (retryText !== null) { fs.unlink(wav, () => {}); return retryText.trim(); }
          } catch { /* fall through */ }
        }
        const staged = stagePath(wav);
        let out;
        try {
          out = await transcribe(staged.container);
        } finally {
          cleanupStage(staged.host);
          fs.unlink(wav, () => {});
        }
        const text = typeof out === "string" ? out : JSON.stringify(out);
        if (/(\[Errno 2\]|No such file or directory|File not found)/i.test(text) && /\/app\/AitherOS\/Library/i.test(text)) {
          return "ERROR: local speech recognizer timed out (https://127.0.0.1:8084)";
        }
        return text;
      } catch (error) {
        return `ERROR: ${error && error.message ? error.message : String(error)}`;
      }
    });
    // Drop-to-avatar (2026-08-29): the renderer hands a File over, main
    // MIME-routes it through drop-router.cjs (image -> gemma4 vision,
    // audio -> whisper, video -> first frame, doc -> rag_ingest) and returns
    // the verdict the deck renders. Success ALSO speaks it through the
    // avatar (TTS -> speak event) and posts a one-line notice to #agents so
    // aitherone/writer and every agent see the new knowledge.
    // A drop's verdict, spoken and posted -- also how a snip's [Ask Aither] answers.
    const announceDrop = (verdict) => {
      const line = verdict.kind === "doc"
        ? `📥 ${verdict.kind}: ${verdict.name} — ${verdict.summary}`
        : `📥 ${verdict.kind}: ${verdict.name} — ${String(verdict.summary).slice(0, 160)}`;
      const speakText = verdict.kind === "doc" ? verdict.summary : String(verdict.summary).slice(0, 220);
      // The avatar SPEAKS the verdict (fail-soft: a dead voice service must
      // never fail the drop itself). U28: origin STAMPED "desk:drop" -- same
      // funnel as bridge:/speak and mcp:speak, so a channel/actor grant in
      // cast.json can mute this lane without a code change.
      void speakAloud(speakText, undefined, undefined, undefined, "desk:drop");
      // GAP-4 agent pass: post the notice to the cockpit channel; the deck's
      // own relay feed picks it up via refreshRelayFeed. Fire-and-forget —
      // a refused post must not fail the drop.
      void postToRelay(RELAY_CHANNEL, line).then((sent) => {
        if (sent && sent.ok) void refreshRelayFeed();
      });
    };
    ipcMain.handle("desk:file-dropped", async (_event, filePath, mime) => {
      const verdict = await routeDrop({ filePath, mime: typeof mime === "string" ? mime : "" });
      if (verdict.ok) announceDrop(verdict);
      return verdict;
    });
    // PrintScreen snips: the image lane is drop-router's, the answer is a drop's.
    capture.startCapture({
      askImage: (filePath) => routeDrop({ filePath, mime: "image/png" }),
      onAnswer: announceDrop,
    });
    // The local toolkit (toolkit.cjs): every transport injected here, none invented there.
    require("./toolkit.cjs").configureToolkit({
      runCommand: (cmd, cmdArg) => runCommand(cmd, cmdArg, { surface: "toolkit" }),
      askImage: ({ filePath, prompt }) => routeDrop({ filePath, mime: "image/png", prompt }),
      askText: (text) => commandAction(text, { source: "toolkit" }),
      onAnswer: announceDrop,
      postRelay: (text) => postToRelay(RELAY_CHANNEL, text),
      token: () => browserWindow.onlineToken(),
      currentTenant: () => deskTenant.currentTenant(),
      lastCapture: () => {
        const fsx = require("node:fs");
        const mtime = (f) => { try { return f ? fsx.statSync(f).mtimeMs : 0; } catch { return 0; } };
        const snip = capture.lastScreenshot();
        const rec = recorder.lastRecordingPath();
        return mtime(rec) > mtime(snip) ? rec : snip;
      },
      nativeFrame: (display) => capture.nativeFrame(display),
      isRecording: () => recorder.isRecording(),
      setForceInteractive: (on) => {
        try { require("./living-desktop-window.cjs").setForceInteractive(on); } catch { /* no overlay */ }
        if (avatarWindow && !avatarWindow.isDestroyed()) {
          avatarWindow.setIgnoreMouseEvents(!on, { forward: true });
          sendToAvatar("interact-mode", { on });
        }
        if (tray) refreshTrayMenu();
      },
    });
    // Warm the GDI grabber so Print Screen on a screen Chromium cannot see (the 4K on
    // the RTX 5090) opens in ~0.2 s instead of ~2.5 s. Late, so boot is not slowed.
    setTimeout(() => { try { capture.warmNativeGrabber(); } catch { /* the snip falls back to one-shot */ } }, 15_000);
    // Recordings: [Ask Aither] is drop-router's VIDEO lane (first frame -> vision),
    // run through the recorder's resolved ffmpeg with a hidden console.
    recorder.configureRecorder({
      askVideo: (filePath) => routeDrop(
        { filePath, mime: filePath.endsWith(".gif") ? "image/gif" : "video/mp4" },
        { ffmpeg: recorder.firstFrameRunner() }),
      onAnswer: announceDrop,
      // The bar's pause hint names the key main really holds (null when another
      // app owns it) -- the registry's "a dead key is not advertised" rule.
      pauseHotkey: () => commandRegistry.accelFor("record.pause", commandContext()),
    });
    recorder.ensureRecorderIpc();
    // The floating ask orb, grown into the SPIRIT (orb-window.cjs): loads its
    // remembered spot and comes back only if it was left visible. Hotkeys arrive
    // from the registry rows (orb.* / spirit.*), so there is no second key list
    // here. The spirit gets the desk's own voice, command runner, browser and
    // avatar rects -- it never invents a second TTS, runner or body list.
    // The waiting list (fairy-queue-window.cjs) reads main's ONE ranked queue and
    // opens a card on the same Inbox door every other surface uses. Nothing there
    // answers a card; the Inbox stays the only answer surface.
    fairyQueueWindow.configure({
      cards: () => openDecisions,
      openCard: (id) => openInbox(id),
    });
    // Hidden by default (owner 2026-11-13): an installed build moves an older orb.json
    // to hidden once; a fresh one is hidden anyway. The tray repaints on every change.
    orbWindow.onCompanionsChange(() => { if (tray) refreshTrayMenu(); });
    orbWindow.startOrb({
      hideByDefault: app.isPackaged,
      deferWindow: startInBackground,
      speak: (text, { slotId = null, origin = "desk:spirit", agent = null } = {}) =>
        speakAloud(text, undefined, undefined, slotId || "slot0", origin, agent ? { agent } : null),
      // The cards live in the fairy (owner 2026-11-08, fairy-attention.cjs): it answers
      // through the ONE desk answer path (signed approvals still go to their window),
      // opens the Inbox on the card, and holds while quiet. A repeat is spoken unless
      // the mic is muted; "Read it to me" (force) is the owner asking, so it speaks.
      attention: {
        answer: (id, key) => answerDeckCard(id, key, null),
        storeCredential: (id, value, secretName) => storeFairyCardCredential(id, value, secretName),
        dispatchCardWork: (card, directive, opts) => dispatchCardWork(card, directive, opts),
        open: (id) => openInbox(id || null),
        // "N more waiting ›" (owner, 2026-11-10): the whole queue as ONE searchable
        // list, not the Inbox on whatever card it last showed. Read-only; a row
        // opens that card on `open` above.
        openList: () => {
          fairyQueueWindow.openQueue();
          return true;
        },
        openTerminal: () => {
          browserWindow.openInternal("terminal", null, { askAgent: browserAskAgent });
          return true;
        },
        quiet: () => fairyQuietReason(),
        idleMs: () => {
          try { return powerMonitor.getSystemIdleTime() * 1000; } catch { return 0; }
        },
        // The nudge chime is silent while every voice is muted (the tray's Voices off).
        soundMuted: () => voiceAllMuted(),
        // "Talk": the voice card flow about THIS card, answered through answerDeckCard.
        talk: (card) => talkAboutCard(card),
        // An arrival ASKS when the mic is on and SAYS when it is off (deliverArrival).
        micMuted: () => micMuted() || Boolean(voiceAsk.waiting),
        // The fairy's right-click menu (owner 2026-11-12): "Dismiss" withdraws the
        // card through awask (the raising session is told), "Go to session" brings
        // its terminal tab forward, or reopens a session that has ended.
        cancel: (id, note) => decisionCards.cancelCard(id, note),
        // The doors on every companion menu and the tray's companion rows
        // (companion-menu.cjs, owner 2026-11-13). Each opens; none toggles shut.
        door: (name) => {
          if (name === "desktop") { showLivingDesktop(); return true; }
          const id = { spaces: "osapp.spaces", chat: "chat.open", settings: "settings.open", quit: "quit" }[name];
          if (!id) return false;
          runCommand(id, undefined, { surface: "fairy" });
          return true;
        },
        // The fairy grows into Aither and back (avatar-grow.cjs, owner 2026-11-15).
        expand: (opts) => expandAvatarFromFairy(opts),
        collapse: (opts) => collapseAvatarToFairy(opts),
        // Aither (female) / Aither (male) on the fairy's menu (aither-body.cjs).
        aitherBodies: () => aitherBody.rows(aitherBodyFacts()),
        pickAitherBody: (id) => setAitherBody(id),
        avatarDrawerDocked: () => isAvatarDrawerDocked(),
        avatarDrawerToggle: () => toggleAvatarDrawer(),
        focusSession: async (id) => {
          const r = await deckSessionAct({ id, action: "focus" });
          if (r && !r.ok && /ended/i.test(String(r.note || ""))) return deckSessionAct({ id, action: "resume" });
          return r;
        },
        // Fine control over the fairies (fairy-control.cjs): a click selects one (push-to-talk
        // goes to it), the menu grows it into its avatar or brings its terminal to the front.
        select: (agent) => { try { getSwarmHost().talkTo(agent); } catch { /* the swarm is cosmetic */ } },
        askAgent: (agent, text) => askAgentOverRelay(agent, text),
        voiceTalk: () => {
          if (micMuted()) {
            hintMicMuted();
            syncOrbVoiceState();
            return { ok: false, muted: true, error: "Microphone is muted" };
          }
          toggleListening();
          return { ok: true, listening: listeningNow(), openMic: openMicOn };
        },
        openLauncher: () => {
          try { launcher.press(); return { ok: true }; } catch (e) { return { ok: false, error: String(e && e.message || e) }; }
        },
        growAgent: (agent) => getSwarmHost().setAgentForm(agent, "avatar"),
        focusAgentSession: async (agent, card) => {
          if (card && card.sessionId) {
            const r = await deckSessionAct({ id: card.id, action: "focus" });
            if (r && !r.ok && /ended/i.test(String(r.note || ""))) return deckSessionAct({ id: card.id, action: "resume" });
            return r;
          }
          const agentFairyLib = require("./agent-fairy.cjs");
          for (const [id, live] of liveSessionMap({ fresh: true })) {
            if (agentFairyLib.sessionKey(id) !== agent) continue;
            const name = live && live.name ? live.name : "";
            if (!name) return { ok: false, note: "That session has no terminal tab name." };
            const r = await sessionContext.focusSessionTab(name);
            return r.ok ? { ok: true, note: `Brought "${r.tab || name}" to the front.` } : { ok: false, note: `Could not find its terminal tab (${r.error}).` };
          }
          return { ok: false, note: "That session is not open." };
        },
        // Click a companion fairy: the chat with THAT agent (same persona as its
        // Discord bot), continuing its thread when the board names one.
        chat: (agent, links) => {
          // Clicking an agent is also choosing who the next push-to-talk goes to.
          try { getSwarmHost().talkTo(agent); } catch { /* the swarm is cosmetic */ }
          return openAgentChat(agent, links);
        },
        // The fairy panel's session line (fairy-panel.cjs): the same live directory the
        // browser's Agents tab reads, polled only while the panel is on screen.
        sessions: () => require("./sessions-client.cjs").listSessions(),
        // "Chat": a session card brings what the session last asked and said.
        session: (card) => {
          try { return card && card.sessionId ? deckSession(card.id) : null; } catch { return null; }
        },
        speak: (line, { force = false } = {}) => {
          if (!force && micMuted()) return false;
          try { void speakAloud(line, "nova", undefined, "slot0", "service:awdesk-decisions"); } catch { return false; }
          return true;
        },
        // Display mode (owner 2026-11-20): the pure layout hangs `both`/`swarm` on the
        // avatar window's real rect, and a fairy-menu pick persists through main (the
        // same store the dock uses) so the next boot restores it.
        avatarBounds: () => {
          try {
            return avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()
              ? avatarWindow.getBounds() : null;
          } catch { return null; }
        },
        setDisplayMode: (settings) => applyDisplayMode((settings && settings.mode) || "fairy"),
      },
      runCommand: (id, arg) => runCommand(id, arg, { surface: "spirit" }),
      // The fairy wears the owner's AitherSprite: the ONE desk sign-in (the bearer
      // awconnect and notebooks also get); signed out -> the `adk login` profile ->
      // the plain fairy. sprite-core.cjs.
      spriteToken: () => browserWindow.onlineToken(),
      openUrl: (url) => {
        const verdict = browserPolicy.sanitizeUrl(url);
        if (!verdict.ok) return { ok: false, error: verdict.reason };
        browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
        return { ok: true, url: verdict.url };
      },
      avatarTargets: () => {
        const out = [];
        try {
          if (avatarWindow && !avatarWindow.isDestroyed() && avatarWindow.isVisible()) {
            out.push({ kind: "avatar", slotId: "slot0", title: "Aither", bounds: avatarWindow.getBounds() });
          }
        } catch { /* the body is mid-teardown */ }
        for (const entry of listDetachedWindows()) {
          try {
            if (!entry.window.isVisible()) continue;
            out.push({
              kind: "avatar",
              slotId: entry.slotId,
              title: entry.title || entry.slotId,
              bounds: entry.window.getBounds(),
            });
          } catch { /* it vanished between the listing and the read */ }
        }
        return out;
      },
      display: displaySettingsNow(),
    });
    syncOrbVoiceState();
    // Display mode restored from the TWO stores through ONE resolver (owner 2026-11-20):
    // the renderer and the menu read the same value, so the tick cannot disagree with
    // the screen. The renderer is told the resolved mode at once; a body mode then
    // raises the window, and applyDisplayMode reports back what the screen really got.
    {
      ensureAvatarDrawerDefault();
      const boot = displaySettingsNow();
      if (isAvatarDrawerDocked()) {
        orbWindow.setDisplayModeState(boot);
        try { getSwarmHost().showSwarm(false); } catch { /* optional */ }
        try {
      if (typeof orbWindow.hideAllForDrawer === "function") orbWindow.hideAllForDrawer();
      else orbWindow.standDownForAvatar();
    } catch { /* optional */ }
      } else if (boot.mode === "fairy") orbWindow.setDisplayModeState(boot);
      else {
        // applyDisplayMode reports what the screen really got and sets the renderer's
        // state itself; a failure leaves the fairy up rather than a blank desk.
        applyDisplayMode(boot.mode).catch((error) => {
          debugLog("[display-mode] the boot restore failed", String((error && error.message) || error));
        });
      }
    }
    // [audio] System speakers + microphone. onChange re-renders the tray so its
    // Mute/Unmute rows match Windows; the warm helper is late so boot is not
    // slowed (the first hotkey pays the one Add-Type compile otherwise).
    audio.configureAudio({ onChange: () => { if (tray) refreshTrayMenu(); } });
    audio.ensureAudioIpc();
    setTimeout(() => { void audio.warm(); }, 12_000);
    registerTunnelIpc();
    // "Share this" (disk index contract): the other thing a drop can mean. It
    // PROPOSES a share of the original path from this node -- nothing is staged
    // or published here; Genesis answers with a proposal (card-gated on a
    // platform disk) and a human answers the card.
    // Files page "Hand to agent": the path lands in the same #agents line a drop
    // makes, so the chat shows it and every agent sees it. The line itself says
    // whether the place is shared with agents (files-window.cjs handOffLine);
    // posting grants nothing. No focus change: the owner stays where he clicked.
    setFilesHandOff(async (text) => {
      const sent = await postToRelay(RELAY_CHANNEL, text);
      if (sent && sent.ok) void refreshRelayFeed();
      return sent;
    });
    // System window "Ask Aither about this": the same #agents line, redacted by the monitor.
    setSystemHandOff(async (text) => {
      const sent = await postToRelay(RELAY_CHANNEL, text);
      if (sent && sent.ok) void refreshRelayFeed();
      return sent;
    });
    ipcMain.handle("desk:file-share", async (_event, filePath, opts) => routeShare(
      { filePath, seal: Boolean(opts && opts.seal === true) },
      { share: (body) => getDiskExplorerClient().share(body) },
    ));
    ipcMain.handle("desk:vision-snapshot", () => visionSnapshot());
    ipcMain.handle("desk:desktop-snapshot", () => desktopSnapshot());
    ipcMain.handle("desk:connect-snapshot", () => connectSnapshot());
    // The bead rail's rows, resolved against the same context as every menu.
    ipcMain.handle("desk:command-rows", (_event, surface) =>
      commandRegistry.rowsFor(String(surface || "beads"), commandContext()));
    ipcMain.handle("desk:deck-action", async (_event, name, arg) => {
      // 🚩 A registry id is a command, whoever sends it. This switch grew 31 verbs
      // of its own beside the registry -- "talk", "console", "inbox", "overlay" --
      // each a second spelling of a command with its own label on its own button.
      // New callers send the id; the verbs below stay for the deck's own data
      // calls (relay-*, wake-*, market-*) and for older renderers.
      if (commandRegistry.byId(name)) {
        runCommand(name, arg, { surface: "deck" });
        return true;
      }
      switch (name) {
        // "Read it to me" on a card's fairy summary: the deck names the exact
        // sentence it shows; main speaks it through the same voice every line uses.
        case "speak": {
          const line = typeof arg === "string" ? arg.trim().slice(0, 1200) : "";
          if (!line) return false;
          void speakAloud(line, undefined, undefined, "slot0", "desk:card-read");
          return true;
        }
        // The Inbox's "See in Space" and a card row's "in space": arg is the deep link
        // the deck built (src/deck/space-links.ts); openSpaceLink re-builds it or refuses.
        case "space":
          return typeof arg === "string" && openSpaceLink(arg);
        // Right-click on a bead: the SAME menu the tray shows, at the cursor. It
        // used to open the inbox, which made the avatar's corner the one place
        // with no way to reach anything else.
        case "menu":
          Menu.buildFromTemplate(commandRegistry.buildMenu("tray", runCommand, {
            ctx: commandContext(),
            submenus: { "characters.pick": buildCharacterMenu() },
          }).filter((row, i, all) => !(row.label === "Quit Aither" || (row.type === "separator" && i === all.length - 1))))
            .popup(avatarWindow && !avatarWindow.isDestroyed() ? { window: avatarWindow } : {});
          return true;
        case "models":
          openModelBrowser();
          return true;
        case "marketplace":
          // The aitherium agent-pack + avatar marketplace. Portal is the
          // platform surface; the deep marketplace route gets pinned when the
          // Living-Desktop app phase lands.
          // The old `portal.` host is RETIRED: it 301s to the apex (measured
          // 2026-09-19). Open the apex directly so the app does not depend on a
          // redirect that exists only for old links.
          openLinkFromDesk("https://aitherium.com");
          return true;
        case "switch-character": {
          // One-stop-shop switching: same path set_character over MCP uses,
          // so the panel, the tray, the MCP and the model browser can never
          // disagree about who is active. Pushes fresh state so the panel's
          // active badge moves in the same breath.
          if (typeof arg !== "string" || arg.length === 0) return false;
          const ok = applyCharacter(arg);
          if (ok) sendDeckState();
          return ok;
        }
        case "market-open": {
          // Open one marketplace listing (aither:// or https://) externally.
          if (typeof arg !== "string" || arg.length === 0) return false;
          if (!/^(aither|https?):\/\//.test(arg)) return false;
          if (/^https?:/.test(arg)) openLinkFromDesk(arg);
          else void shell.openExternal(arg);
          return true;
        }
        case "add-character": {
          // One place that answers "how do I get another avatar?" (owner,
          // 2026-09-10). Desk ships no models, so this IS the first-run path
          // too: the empty-roster card and the tray menu both land here.
          const win = BrowserWindow.fromWebContents(_event.sender);
          const addMenu = Menu.buildFromTemplate([
            {
              label: "Enroll newest Downloads .vrm",
              click: async () => {
                // Same funnel as the tray path: the verdict comes before the copy.
                const result = await enrollNewestDownloadChecked();
                if (result.ok) applyCharacter(result.name);
                else debugLog("enrollment refused or unavailable:", result.reason);
              },
            },
            { label: "Get a model from VRoid Hub…", click: openVroidHub },
            {
              label: "Open characters folder",
              click: () => {
                fsMkdirSafe(ROSTER_DIR);
                void shell.openPath(ROSTER_DIR);
              },
            },
          ]);
          if (win && !win.isDestroyed()) addMenu.popup({ window: win });
          return true;
        }
        // awrise wakes. Every verb goes to the harness daemon's /wakes window:
        // it holds the bearer check, the name gate, the argv control and the
        // per-name in-flight slot. The desk spawns no awrise and writes no
        // scheduler state — one implementation, every surface.
        case "wake-enable":
        case "wake-disable":
        case "wake-run": {
          if (typeof arg !== "string" || !wakesFeedClient.WAKE_NAME_RE.test(arg)) {
            return { ok: false, detail: "invalid wake name" };
          }
          const verb = name.slice("wake-".length);
          const key = `${verb}:${arg}`;
          // Client-side single-flight: the daemon's 409 is the backstop, not
          // the first line — a double-click should not need a round trip to be
          // refused, and `run` holds its request open for 15 s.
          if (wakesPending.has(key)) return { ok: false, detail: "already in flight" };
          wakesPending.add(key);
          try {
            const result = await wakesFeedClient.mutate({ name: arg, verb });
            await refreshWakesFeed();
            return result;
          } finally {
            wakesPending.delete(key);
          }
        }
        // Investigate: ONE agent session on the harness daemon, briefed with
        // the wake's why + output tail. Fire-and-forget: the session lives on
        // in the daemon (Agents panel); the row shows its id or the error.
        case "wake-investigate": {
          if (typeof arg !== "string" || !wakesFeedClient.WAKE_NAME_RE.test(arg)) {
            return { ok: false, error: "invalid wake name" };
          }
          const key = `investigate:${arg}`;
          if (wakesPending.has(key)) return { ok: false, error: "already in flight" };
          wakesPending.add(key);
          try {
            return await wakesFeedClient.investigateWake(arg);
          } finally {
            wakesPending.delete(key);
          }
        }
        case "chat":
          createChatWindow();
          return true;
        // The unified console -- Command | Fleet | Cards | Chat in one window,
        // each pane detachable (owner, 2026-09-08).
        case "console":
          openConsole();
          return true;
        // The two control-plane windows, one click from the deck (owner,
        // 2026-09-08: "no way for me to easily launch aither command").
        case "command":
          if (encasingShell && typeof encasingShell.toggleLauncher === "function") {
            encasingShell.toggleLauncher();
          } else {
            openTalkWindow();
          }
          return true;
        case "fleet":
          createFleetWindow();
          return true;
        case "talk":
          openTalkWindow();
          return true;
        case "popup":
          decisionCards.openQueueWindow();
          return true;
        case "popout-card": {
          if (typeof arg !== "string" || arg.length === 0) return false;
          return decisionCards.openCardWindow(arg);
        }
        // The two desktop surfaces (owner, 2026-09-08): the OVERLAY — the
        // aitherium.com Living Desktop taskbar over the Windows desktop, the same
        // one AitherConnect puts over any web page — and the APP — the full
        // aitherium.com desktop (Desktop Anywhere shell) in its own window.
        case "living-desktop":
        case "overlay":
          showLivingDesktop();
          return true;
        case "aither-desktop":
        case "desktop":
          showDesktopApp();
          return true;
        case "toggle-desk":
          toggleOverlay();
          return true;
        case "hide-desk":
          void hideOverlay();
          return true;
        case "grow":
          growWindow();
          return true;
        case "shrink":
          shrinkWindow();
          return true;
        case "toggle-window-outline":
          toggleWindowOutline();
          return true;
        case "reset-layout":
          resetAvatarLayout();
          return true;
        // The bell, the badge and every "N waiting" label land HERE.
        case "inbox":
          openInbox(typeof arg === "string" && arg ? arg : null);
          return true;
        // The credential row's "Later": off the needs-you strip for 4 h.
        case "card-later":
          return snoozeNeedsYou(arg);
        // Now mode on/off: the chip and the balloons stay down while it runs.
        case "now-mode":
          nowModeUntil = arg === "on" ? Date.now() + NOW_MODE_TTL_MS : 0;
          syncNeedsYouChip();
          return true;
        // The credential row's "Not needed": withdraw the card through awask
        // (which tells the raising session). Only a card main itself sees open.
        case "card-not-needed": {
          if (typeof arg !== "string" || !openDecisions.some((c) => c.id === arg)) return false;
          return decisionCards.cancelCard(arg, "owner: not needed");
        }
        case "quit":
          isQuitting = true;
          app.quit();
          return true;
        case "relay-post": {
          if (typeof arg !== "string" || arg.length === 0) return false;
          // Two payload shapes: the legacy bare string posts to the company
          // room; a JSON {channel, text} posts to ONE live session channel
          // (`#session-*` only -- the multiplayer attach lane, 2026-09-19).
          // Anything else as a channel is refused here, not forwarded: the
          // renderer must never be able to aim the owner's identity at an
          // arbitrary channel through this verb.
          let channel = RELAY_CHANNEL;
          let text = arg;
          if (arg.startsWith("{")) {
            let parsed;
            try { parsed = JSON.parse(arg); } catch { return "malformed relay-post payload"; }
            if (!parsed || typeof parsed.text !== "string" || !parsed.text.trim()) return false;
            if (typeof parsed.channel === "string" && parsed.channel) {
              if (!/^#session-[a-f0-9]{8}$/.test(parsed.channel)) return "refused: not a live session channel";
              channel = parsed.channel;
            }
            text = parsed.text;
          }
          // AWAIT and report the real result: the fire-and-forget version
          // returned true while the relay 403'd the post (agent-only channel,
          // unjoined identity) -- the chat window then believed the message
          // sent. False must reach the renderer. A failure returns the
          // relay's OWN refusal reason (a string) so the chat window shows
          // WHY, not just "refused".
          const sent = await postToRelay(channel, text);
          if (sent && sent.ok && channel === RELAY_CHANNEL) void refreshRelayFeed();
          return sent && sent.ok ? true : (sent && sent.detail) || "the relay refused";
        }
        // Multiplayer attach (PRD REQ-1/9, 2026-09-19): the live session
        // channels the relay lists, and one channel's history. Both are
        // READS of the relay through the same CLI + bearer as the feed.
        case "relay-channels": {
          const names = await fetchRelayChannels();
          return names.filter((n) => /^#session-[a-f0-9]{8}$/.test(n));
        }
        case "relay-history": {
          if (typeof arg !== "string" || !arg.startsWith("{")) return [];
          let parsed;
          try { parsed = JSON.parse(arg); } catch { return []; }
          if (!parsed || typeof parsed.channel !== "string") return [];
          if (!/^#session-[a-f0-9]{8}$/.test(parsed.channel)) return [];
          const limit = Math.max(1, Math.min(200, Number(parsed.limit) || 80));
          return fetchRelayHistory(parsed.channel, limit);
        }
        // The per-avatar DIRECT chat send path: the conversation with a
        // spawned agent is the THREAD under its message (the relay's
        // thread-reply primitive — no per-agent channels exist, and the
        // group chat is #agents itself). The thread READ side is the
        // desk:relay-thread handle (data must reach the renderer).
        case "relay-thread-reply": {
          if (typeof arg !== "string" || arg.length === 0) return false;
          let parsed;
          try {
            parsed = JSON.parse(arg); // {channel, messageId, text}
          } catch {
            return false;
          }
          if (!parsed || typeof parsed.messageId !== "string") return false;
          if (typeof parsed.text !== "string" || !parsed.text.trim()) return false;
          const replied = await postRelayThreadReply(
            parsed.channel || RELAY_CHANNEL,
            parsed.messageId,
            parsed.text,
          );
          if (replied && replied.ok) void refreshRelayFeed();
          return replied && replied.ok ? true : (replied && replied.detail) || "the relay refused";
        }
        // The chat window's LOCAL executor: the sentence runs through the one
        // CommandAgent (fleet verbs -> FleetControl, else a headless agent);
        // the request and reply land in the room (RoomPublisher) and the
        // Command window's history. Returns the reply text, or "ERROR: …".
        case "command-send": {
          if (typeof arg !== "string" || !arg.trim()) return false;
          try {
            const result = await getCommandAgent(getFleetControl()).run(arg.trim(), { source: "chat-window" });
            void refreshRoomFeed();
            return result && result.ok !== false ? String(result.reply || "done") : `ERROR: ${result?.reply || "failed"}`;
          } catch (error) {
            return `ERROR: ${error instanceof Error ? error.message : String(error)}`;
          }
        }
        // room-steer (U28 item 7): an ADDRESSED message to ONE live session,
        // through the room spine's `to` field (U10/U18) and steer_dispatch.py's
        // mailbox (U11/U13) -- explicitly NOT through CommandAgent, which would
        // spawn a fresh `claude -p` at a hardcoded cwd and answer from an EMPTY
        // context (room-address.cjs's own header names this trap). ChatView.tsx
        // calls `.action('room-steer', JSON.stringify({ to, text, label }))`
        // with an already-picked session id; the avatar menu's "Message this
        // session…" item (popupAvatarMenu) currently just opens the pane for
        // the owner to pick from there (a pre-targeted send is a possible
        // follow-up, not wired here — see this unit's own report).
        case "room-steer": {
          if (typeof arg !== "string" || !arg.trim()) return false;
          let parsed;
          try {
            parsed = JSON.parse(arg);
          } catch {
            return { ok: false, channel: "none", detail: "malformed room-steer payload" };
          }
          if (!parsed || typeof parsed !== "object") {
            return { ok: false, channel: "none", detail: "malformed room-steer payload" };
          }
          const text = typeof parsed.text === "string" ? parsed.text.trim() : "";
          if (!text) return { ok: false, channel: "none", detail: "nothing to send" };
          let to = typeof parsed.to === "string" && parsed.to ? parsed.to : null;
          let label = typeof parsed.label === "string" ? parsed.label : "";
          // The avatar-menu path knows the SLOT, not the session id.
          if (!to && typeof parsed.slotId === "string" && parsed.slotId) {
            const addr = addressForSlot(parsed.slotId);
            if (addr && addr.actorId) to = addr.actorId;
          }
          // No explicit target at all: fall back to room-address's text
          // resolver over the live stage -- it REFUSES rather than guesses
          // when a phrase matches more than one body (room-address.cjs's own
          // header). `to` is a routing hint only either way; authority never
          // travels through it (see steerEvent's doc in room-publisher.cjs).
          if (!to) {
            const st = roomStageHost.status();
            const onStage = st && Array.isArray(st.onStage) ? st.onStage : [];
            const titles = roomPublisher ? await roomPublisher.sessionTitles() : {};
            const bodies = onStage.map((b) => ({
              slotId: b.slotId, agent: b.agent, actorId: b.actorId, actorKind: b.actorKind,
              title: titles[b.actorId] || null,
            }));
            const resolved = resolveAddress(text, bodies);
            if (!resolved.to) {
              return { ok: false, channel: "none", detail: resolved.reason || "could not address that session" };
            }
            to = resolved.to;
            label = resolved.label || label;
          }
          if (!roomPublisher) return { ok: false, channel: "none", detail: "room publisher not started" };
          const id = require("node:crypto").randomUUID();
          const event = steerEvent({
            id, text, to: [to], label, source: "desk:chat",
            actor: { kind: "human", id: "owner", name: "owner" },
          });
          const published = await roomPublisher.publishSteer(event);
          if (!published.ok) {
            return { ok: false, channel: "none", detail: published.error || "the room refused the steer" };
          }
          // The publish only proves the SPINE took it -- steer_dispatch.py's
          // OWN steering_receipt (U11) says what actually happened. Poll
          // briefly rather than claim delivery from the publish alone
          // (ChatView.tsx's own receiptFor() risk note names this exactly:
          // "claiming delivery for something that is only queued").
          const deadline = Date.now() + 4000;
          const sinceSeq = Number(published.seq) || 0;
          while (Date.now() < deadline) {
            const receipts = await roomPublisher.recentReceipts({ sinceSeq });
            const mine = receipts.find((r) => r.correlationId === id);
            if (mine) return { ok: true, channel: mine.channel, landed_now: mine.channel === "pty", detail: mine.detail, queued: mine.queued };
            await new Promise((resolve) => setTimeout(resolve, 400));
          }
          // No receipt within the budget: still ok (the spine took it), but
          // NO channel fact yet -- ChatView.tsx's receiptFor() reads this as
          // "still queued", never as delivered.
          return { ok: true, channel: null, detail: "queued" };
        }
        case "spawn-agent": {
          if (typeof arg !== "string" || arg.length === 0) return false;
          // Owner 2026-11-17: only the body the owner assigned (cast.json authors), and only
          // when the content rating lets it show. No assignment = no body: the agent stays a
          // fairy until he picks one in the gallery. There is no automatic pick to fall to.
          const { filterCharacters } = require("./content-rating.cjs");
          const roster = filterCharacters(listCharacters());
          const assigned = getAgentAvatar(arg);
          const character = assigned && roster.includes(assigned) ? assigned : null;
          if (!character) return false;
          return spawnAvatarSlot(nextFreeSlotId(), character, arg);
        }
        case "remove-slot": {
          if (typeof arg !== "string" || arg.length === 0) return false;
          return removeAvatarSlot(arg);
        }
        case "detach-slot": {
          if (typeof arg !== "string" || arg.length === 0) return false;
          return detachAvatarToOwnWindow(arg);
        }
        default:
          return false;
      }
    });

    // Files page grants: agents read ONLY the folders the owner switched on.
    // The same grant half backs files_ask, whose text goes to TokenGate
    // (TOKENGATE_URL overrides the default http://127.0.0.1:8172).
    const filesAgent = require("./files-access.cjs").createFilesAccess().agent;
    const obscuraBridge = require("./obscura-bridge.cjs").createObscuraBridge();
    const chuzzBridge = require("./chuzz-bridge.cjs").createChuzzBridge();
    const protonBridge = require("./proton-bridge.cjs").createProtonBridge();
    browserWindow.setEngineBridges({ obscura: obscuraBridge, chuzz: chuzzBridge, proton: protonBridge });
    const browserStack = {
      async engines() {
        const [obscura, chuzz, proton, decisions] = await Promise.all([
          obscuraBridge.status().catch((err) => ({ ok: false, error: String(err && err.message || err) })),
          Promise.resolve().then(() => chuzzBridge.status()).catch((err) => ({ ok: false, error: String(err && err.message || err) })),
          protonBridge.status().catch((err) => ({ ok: false, error: String(err && err.message || err) })),
          Promise.resolve().then(() => decisionCards.bridgeQueue({ endedOf: endedIdSet })).catch(() => ({ cards: [] })),
        ]);
        const tab = browserWindow.getActiveTabInfo();
        const searchClient = require("./search-client.cjs");
        return {
          ok: true,
          aitherbrowser: {
            ok: true,
            open: Boolean(browserWindow.isBrowserWindowOpen()),
            activeUrl: tab.url,
            activeTitle: tab.title,
            panelMode: tab.panelMode || "connect",
            avatarHiddenByOs: browserWindow.isAvatarHiddenByOs(),
          },
          obscura,
          chuzz,
          proton,
          awfind: {
            ok: true,
            url: typeof searchClient.resolveSearchUrl === "function"
              ? searchClient.resolveSearchUrl()
              : (searchClient.DEFAULT_SEARCH_URL || "http://127.0.0.1:8114"),
          },
          awdecide: {
            ok: true,
            openCards: Array.isArray(decisions && decisions.cards) ? decisions.cards.length : 0,
          },
          awavatar: {
            ok: true,
            docked: Boolean(avatarDock && avatarDock.isDocked()),
            drawerDocked: isAvatarDrawerDocked(),
            wantsDock: Boolean(avatarDock && avatarDock.wantsDock()),
            hiddenByOs: browserWindow.isAvatarHiddenByOs(),
          },
        };
      },
      tabs() {
        const tab = browserWindow.getActiveTabInfo();
        const tabs = typeof browserWindow.ownerTabs === "function" ? browserWindow.ownerTabs() : [];
        return {
          ok: true,
          open: Boolean(browserWindow.isBrowserWindowOpen()),
          activeUrl: tab.url,
          activeTitle: tab.title,
          panelMode: tab.panelMode || "connect",
          tabs,
        };
      },
      async browse({ url = "", engine = "auto", mode = "markdown", openGui = false } = {}) {
        const target = String(url || "").trim();
        const eng = String(engine || "auto").trim().toLowerCase();
        if (!/^https?:\/\//i.test(target)) return { ok: false, error: "browse requires an http(s) URL" };
        if (eng === "chuzz") {
          return openGui ? chuzzBridge.openUrl(target) : chuzzBridge.renderUrl(target, { mode });
        }
        if (eng === "aitherbrowser" || eng === "desk") {
          const bw = browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: target });
          return bw ? { ok: true, engine: "aitherbrowser", opened: true, url: target } : { ok: false, engine: "aitherbrowser", error: "window unavailable" };
        }
        // auto or obscura: prefer stealth Obscura MCP (:3000) for programmatic browse, falling back to Chuzz headless -> AitherBrowser
        const nav = await obscuraBridge.call("browser_navigate", { url: target }).catch((err) => ({ ok: false, error: err.message }));
        if (nav && nav.ok !== false) {
          const readTool = mode === "snapshot" ? "browser_snapshot" : "browser_markdown";
          const content = await obscuraBridge.call(readTool, {}).catch(() => null);
          return { ok: true, engine: "obscura", url: target, nav, content };
        }
        if (eng === "obscura") return nav || { ok: false, engine: "obscura", error: "obscura unavailable" };
        const viaChuzz = await chuzzBridge.renderUrl(target, { mode });
        if (viaChuzz && viaChuzz.ok) return viaChuzz;
        const bw = browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: target });
        return bw ? { ok: true, engine: "aitherbrowser", opened: true, url: target } : { ok: false, error: "no browser engine answered" };
      },
      async find({ query = "", mode = "q", limit = 10 } = {}) {
        const q = String(query || "").trim();
        if (!q) return { ok: false, error: "query is required" };
        const client = require("./search-client.cjs").createSearchClient();
        return client.search(q, { mode: String(mode || "q"), limit: Number(limit) || 10 });
      },
      async decide({ title = "", summary = "", urgency = "normal", url = "" } = {}) {
        const q = decisionCards.bridgeQueue({ endedOf: endedIdSet });
        if (!title) return { ok: true, openCards: (q && q.cards) || [] };
        // Surface via desk notification / decision event when an explicit ask is raised
        handleBridgeEvent({
          type: "speech",
          text: `${String(title).slice(0, 140)}${summary ? ` — ${String(summary).slice(0, 180)}` : ""}`,
          source: "browser:decide",
        });
        return { ok: true, queued: true, title, urgency, url, openCardsCount: Array.isArray(q && q.cards) ? q.cards.length : 0 };
      },
      rails(opts = {}) {
        return browserWindow.setRailsState(opts || {});
      },
      importChromium(opts = {}) {
        return browserWindow.importFromChromiumProfile(opts || {});
      },
      syncProtonPass() {
        return protonBridge.syncPassToVault({ vault: browserWindow.getVault() });
      },
    };
    const socialAutomation = require("./social-automation.cjs").createSocialAutomation();
    const mcpHandler = createDeskMcpHandler({
      filesAccess: filesAgent,
      systemInfo: sharedSystemMonitor().agent, // off Windows every system_* answers {ok:false, reason}
      fileAsk: require("./file-ask.cjs").createFileAsk({ files: filesAgent }),
      onAnimation: (animation) => {
        let animationEvent;
        if (animation.startsWith("FILE:")) {
          animationEvent = animation;
        } else {
          const eventName = getAnimationEventName(animation);
          // Report the miss instead of dropping it. Returning undefined here made
          // play_animation answer "Desk is playing the X animation" for a clip that
          // was never played, so a caller could not tell a typo from a working request —
          // the worst outcome, because it teaches them the feature works.
          if (eventName == null) return false;
          animationEvent = eventName;
        }
        mcpAnimationRequestId += 1;
        handleBridgeEvent({
          type: "animation",
          animation: animationEvent,
          source: "mcp",
          requestId: mcpAnimationRequestId,
        });
        return true;
      },
      onWindowAction: handleMcpWindowAction,
      getStatus: getMcpStatus,
      listCharacters: () => ({
        active: getActiveCharacter(),
        characters: listCharacters(),
      }),
      // Owner P0 2026-11-17: an agent may SHOW a body the owner already chose, never pick one.
      onCharacter: (name) => agentMayShow(name) && applyCharacter(name),
      onAgent: (agent) => applyAgentAvatar(agent),
      listAgentAvatars: () => loadAgentAvatars(),
      onExportPortrait: async () => {
        const name = getActiveCharacter() || "desk";
        showOverlay();
        return exportToAitherShell(avatarWindow, name, handleBridgeEvent);
      },
      listAnimations: () => {
        const builtIn = Object.keys(ANIMATION_EVENT_NAMES);
        const custom = listAvailableAnimations().map((file) => `FILE:${file}`);
        return [...builtIn, ...custom];
      },
      onSpawnAvatar: (slotId, name) => agentMayShow(name) && spawnAvatarSlot(slotId, name),
      // Agents PROPOSE a body; the owner applies it in the gallery with one click.
      onProposeAvatar: ({ persona, character, why, by }) => {
        if (!require("./character-roster.cjs").listAllCharacters().includes(String(character || ""))) return null;
        const p = require("./avatar-gallery.cjs").propose(path.dirname(require("./cast-config.cjs").CAST_FILE()), { persona, character, why, by });
        if (p) galleryBroadcast();
        return p;
      },
      onRemoveAvatar: (slotId) => removeAvatarSlot(slotId),
      onFleet: (action, opts) => fleetAction(action, opts),
      onCommand: (text, opts) => commandAction(text, opts),
      // desk_tools / desk_tool_run / desk_intent: the intent bar's ONE command surface.
      intentBar: () => intentBar(),
      onUniversalSearch: (q) => require("./search-window.cjs").universal().run(q, { phase: "all" }),
      tunnels: require("./tunnel-window.cjs").getTunnelClient(),
      // U28: the MCP `speak` tool door -- origin STAMPED here, same reason as
      // the bridge's speakHandler above.
      onSpeak: ({ text, voice, speed }) => speakAloud(text, voice, speed, undefined, "mcp:speak"),
      swarm: (req) => swarmApi(req),
      onAsk: ({ question, timeoutMs }) => voiceAsk.ask(question, { timeoutMs }),
      // The Aither Browser's agent tools: route to local Obscura stealth browser by default
      // (owner 2026-12-04: retire Electron AitherBrowser), with graceful fallback to the
      // legacy Electron browser window when explicitly enabled or when Obscura is offline.
      onBrowser: async (action, args) => {
        if (process.env.AITHER_USE_LEGACY_ELECTRON_BROWSER === "1" || action === "handoff") {
          return browserWindow.browserAgent({ askAgent: browserAskAgent })(action, args);
        }
        const viaObscura = await obscuraBridge.browserFallback(action, args);
        if (viaObscura && viaObscura.ok === false && /ECONNREFUSED|timeout/i.test(String(viaObscura.error || ""))) {
          return browserWindow.browserAgent({ askAgent: browserAskAgent })(action, args);
        }
        return viaObscura;
      },
      onChrome: (action, args) => chromeBridge.call(action, args),
      onObscura: obscuraBridge,
      onSocial: socialAutomation,
      // An agent asked (MCP desktop_open): a REQUEST trigger -- Do not disturb refuses it.
      // `app` (mcp-server.cjs validated it and refused the consent windows): the
      // desktop opens on that one window -- an agent brings the window to the owner.
      onDesktop: (surface, opts) => {
        if (surface === "overlay") {
          const verdict = requestLivingDesktop();
          if (!verdict.ok) return { ...verdict, opened: null, ...desktopStatus() };
        } else if (surface === "app") showDesktopApp({ app: opts?.app || "" });
        return { ok: true, opened: surface === "status" ? null : surface, app: opts?.app || null, ...desktopStatus() };
      },
    });
    bridge = createBridgeServer({
      port: Number(process.env.DESK_BRIDGE_PORT || DEFAULT_PORT),
      onEvent: handleBridgeEvent,
      mcpHandler,
      // The Aitheros Online overlay renders the STATIC site, whose
      // /api/decisions is a build stub — this loopback read is how its bell
      // sees the queue at all. Read-only; answering stays in the queue window.
      // The daemon's list (it expires due cards; the file read does not), the
      // local read only when the daemon is down -- labelled stale.
      decisionsProvider: () => decisionCards.bridgeQueue({ endedOf: endedIdSet }),
      needsYouProvider: () => decisionCards.bridgeNeedsYou({
        snoozed: needsYouLib.snoozedIds(needsYouSnoozeDir()),
        endedOf: endedIdSet,
      }),
      // Read-only: the hosted web surfaces see the same wake snapshot the deck
      // does. Mutations are NOT offered here — they go to the daemon window.
      wakesProvider: () => wakesFeed,
      fleetHandler: (verb, { fresh = false } = {}) => fleetAction(verb === "open" ? "open_panel" : verb, { fresh }),
      // Genesis POST /beadspace/verbs (aitherium.com) relays here: the SAME desk:space-verb
      // the space pane runs, re-checked against main's own universe snapshot.
      spaceVerbHandler,
      // awsh /desktop, adk desk desktop, awconnect's popup and `desk://` all land here.
      // U28: this is the POST /speak door -- origin STAMPED here, never read
      // off the request body (see speakAloud's own doc).
      speakHandler: ({ text, voice, speed, slot }) => speakAloud(text, voice, speed, slot, "bridge:/speak"),
      swarmHandler: (req) => swarmApi(req),
      modelRouteHandler: (op, opts) => {
        if (op === "set") {
          const snap = sharedModelRouter.setPreference(opts || {});
          return { ok: true, ...snap, route: sharedModelRouter.selectRoute({}) };
        }
        const snap = sharedModelRouter.getSnapshot();
        return { ok: true, ...snap, route: sharedModelRouter.selectRoute(opts || {}) };
      },
      osControlHandler: async (op, opts = {}) => {
        const bridgeOsc = getOsControlBridge();
        if (op === "state") {
          const snap = bridgeOsc.getStateSnapshot() || {};
          const sh = encasingShell.getState();
          const th = encasingShell.getTheme();
          return {
            ok: true,
            schema: "aither.os_control.v1",
            os_tier: sh.uiShell === "hearth" ? "homeos" : sh.uiShell,
            layout_mode: sh.layoutMode,
            theme: th?.preset || th?.id || "aither",
            model_route: sharedModelRouter.getSnapshot(),
            latest_receipt: bridgeOsc.latestReceipt(),
            ...snap,
          };
        }
        if (opts && typeof opts.utterance === "string" && opts.utterance.trim()) {
          return bridgeOsc.execute(opts.utterance, {
            capture: "push-to-talk",
            confirmed: true,
            speakerVerified: true,
          });
        }
        return bridgeOsc.executeIntent(opts || {}, {
          capture: "push-to-talk",
          confirmed: true,
          speakerVerified: true,
        });
      },
      quotaHandler: (opts) => getUnifiedQuotaClient().getStatus(opts || {}),
      edgeHandler: (op, opts) => (op === "triage" ? sharedEdgeSwarmClient.runEdgeTriage(opts || {}) : sharedEdgeSwarmClient.getEdgeStatus()),
      microSwarmHandler: (op, opts) => (op === "dispatch" ? sharedEdgeSwarmClient.dispatchSwarm(opts || {}) : sharedEdgeSwarmClient.getSwarmTelemetry()),
      sreHandler: (op, opts) => (op === "self-heal" ? sharedFairySre.runSelfHeal(opts || {}) : sharedFairySre.getStatus(opts || {})),
      // The registry over loopback: what `awsh /desk` and `adk desk` list and run.
      // The browser overlay (AitherConnect) -> the same engine as the desk pop-up.
      assistHandler: (req) => assistMain().bridge(req),
      assistAuth: (header) => assistMain().pairing.verify(header),
      commandsHandler: {
        list: () => commandRegistry.paletteRows(commandContext()),
        run: async (id, arg) => {
          const command = commandRegistry.byId(id);
          if (!command || !command.surfaces.includes("palette") || command.dynamic) {
            return { ok: false, error: `unknown command "${id}" -- GET /commands lists them` };
          }
          const verdict = await runCommand(id, arg, { surface: "bridge" });
          return { ok: true, id, label: commandRegistry.labelOf(command, commandContext()), ...(verdict && typeof verdict === "object" ? { verdict } : {}) };
        },
      },
      // POST /voice/heard replays a captured line through the SAME gate the
      // microphone paths use; GET /voice/rejections reads what the gate refused.
      voiceHandler: ({ text, mode }) => handleVoiceHeard(text, { mode }),
      voiceRejectionsProvider: (limit) => voiceRejections.recent(limit),
      // awconnect's "Open in Aither Browser": a new tab of the OWNER's, never an
      // agent's -- sending a page here does not hand it to any agent.
      chromeBridge,
      obscuraBridge,
      chuzzBridge,
      protonBridge,
      browserStack,
      copilotSessionProvider: async () => {
        const tok = await browserWindow.onlineToken().catch(() => "");
        const { harnessToken } = require("./sessions-client.cjs");
        const acct = typeof desktopAccount === "function" ? desktopAccount() : null;
        return {
          authenticated: Boolean(tok),
          token: tok || "",
          harness_token: typeof harnessToken === "function" ? (harnessToken() || "") : "",
          user: acct && acct.user ? acct.user : null,
        };
      },
      socialAutomation,
      browserHandler: (url) => {
        const verdict = browserPolicy.sanitizeUrl(url);
        if (!verdict.ok) return { ok: false, error: verdict.reason };
        const bw = browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
        if (!bw) return { ok: false, opened: false, error: "AitherBrowser window unavailable" };
        return { ok: true, opened: true, url: verdict.url };
      },
      terminalHandler: (opts) => require("./terminal-window.cjs").openTerminalWindow(opts || {}),
      cmdHandler: (() => {
        const handleFilesCmd = require("./cmd-files-guard.cjs").createFilesCmdHandler({
          openPathFn: (target) => { void shell.openPath(target); },
          logger: (msg, rec) => { console.warn("[desk]", msg, JSON.stringify(rec)); },
        });
        return (req, meta) => {
          const act = String((req && (req.action || req.cmd)) || "").trim().toLowerCase();
          const cwd = String((req && req.cwd) || "").trim();
          const rawUrl = String((req && req.url) || "").trim();
          if (act === "terminal" || act === "shell") {
            return require("./terminal-window.cjs").openTerminalWindow({ harness: "terminal", cwd });
          }
          if (act === "awsh") {
            return require("./terminal-window.cjs").openTerminalWindow({ harness: "awsh", cwd });
          }
          if (act === "browser") {
            browserWindow.createBrowserWindow({ askAgent: browserAskAgent });
            return { ok: true, action: "browser" };
          }
          if (act === "open-url" && rawUrl) {
            const verdict = browserPolicy.sanitizeUrl(rawUrl);
            if (!verdict.ok) return { ok: false, error: verdict.reason };
            browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url });
            return { ok: true, action: "open-url", url: verdict.url };
          }
          if (act === "files") {
            return handleFilesCmd(req, meta);
          }
          if (act === "settings" || act === "console" || act === "user-hub") {
            return { ok: openConsole(act === "settings" ? "settings" : "inbox") !== false, action: act };
          }
          return { ok: false, error: `unsupported action: ${act || "(empty)"}` };
        };
      })(),
      // card: the credential card a remote "Open secure prompt" tap named (phone, /decide,
      // awconnect via the harness daemon). Without it the Inbox opened on whatever card it
      // showed last and the masked field the owner asked for was not in front (2026-11-01).
      consoleHandler: (pane, card = null) => {
        const id = typeof card === "string" && /^[A-Za-z0-9_.:-]{1,80}$/.test(card) ? card : null;
        if (pane === "inbox" || pane === "cards") return { ok: openInbox(id) !== false, pane: "inbox", card: id };
        return { ok: openConsole(pane) !== false, pane };
      },
      stageStatusProvider: () => ({
        ...(roomStageHost.status() || { room: false }),
        mainLag,
        present: { mode: presentState.present, gpu: presentState.gpu },
        // The RENDERER's frame rate (S1): what the stage actually drew, not what main saw.
        render: { fps: renderStats.fps, p95GapMs: renderStats.p95GapMs, at: renderStats.at || null },
        drawerDocked: isAvatarDrawerDocked(),
        // Global shortcut health: loud visibility if Windows/another app refused any core hotkey.
        shortcuts: { refused: [...deadAccels], fallbacks: { ...liveAccels } },
      }),
      // The resource watchdog's own numbers, for soak/perf scripts (`npm run soak:memory`).
      memoryProvider: () => {
        const list = app.getAppMetrics();
        const mb = (m) => Math.round(((m && m.memory && (Number(m.memory.privateBytes) > 0
          ? Number(m.memory.privateBytes) : Number(m.memory.workingSetSize))) || 0) / 1024);
        const main = list.find((m) => m && m.type === "Browser");
        return {
          mainMb: main ? mb(main) : 0,
          totalMb: list.reduce((sum, m) => sum + mb(m), 0),
          processes: list.length,
          // Per-process detail: the watchdog's numbers, by pid and type. A utility
          // process (the avatar-library seed) is visible here as its own row.
          // Which tab a renderer paints, and its cumulative CPU seconds: "which tab is burning
          // CPU" is answerable from /health without CDP (2026-12-22 awnix hidden-tab runaway).
          list: (() => {
            let byPid = new Map();
            try { for (const r of browserWindow.tabRenderers()) if (!byPid.has(r.pid)) byPid.set(r.pid, r); } catch { byPid = new Map(); }
            return list.map((m) => {
              const row = { pid: m.pid, type: m.type, mb: mb(m) };
              const cpuS = m.cpu && Number(m.cpu.cumulativeCPUUsage);
              if (Number.isFinite(cpuS)) row.cpuS = Math.round(cpuS);
              const tab = byPid.get(m.pid);
              if (tab) Object.assign(row, { tab: tab.id, url: tab.url, active: tab.active, frozen: tab.frozen });
              return row;
            });
          })(),
          at: Date.now(),
        };
      },
      // POST /roster/capture (bearer): full-body frames for the rater. GET: progress.
      rosterCaptureHandler: (req) => (req.method === "GET" ? captureRosterStatus() : captureRoster(req)),
      avatarBoundsProvider: () => {
        if (!avatarWindow || avatarWindow.isDestroyed() || !avatarWindow.isVisible()) return null;
        if (isHyprlandSession() && avatarLiveHyprBounds) {
          return {
            x: avatarLiveHyprBounds.x,
            y: avatarLiveHyprBounds.y,
            width: avatarLiveHyprBounds.width,
            height: avatarLiveHyprBounds.height,
          };
        }
        return avatarWindow.getBounds();
      },
      panelModeProvider: () => {
        try { return browserWindow.getPanelMode(); } catch { return "desk"; }
      },
      // POST /desktop/overlay from another program (the browser extension, the harness
      // daemon): a REQUEST trigger -- Do not disturb refuses it (overlay-policy.cjs).
      desktopHandler: (mode) => {
        if (mode === "overlay") {
          const verdict = requestLivingDesktop();
          if (!verdict.ok) return { ...verdict, opened: null, ...desktopStatus() };
        } else if (mode === "app") {
          // Owner 2026-12-22: `awdesk open` / POST /desktop/app MUST raise the real native
          // AitherDesk outer shell / AitherBrowser workspace (left rail, tabs, awcopilot panel,
          // Decisions & Avatar), NEVER living-desktop-window's hosted aitherium.com/os/ page
          // (which could restore GobboNet instead of AitherDesk).
          const bw = browserWindow.createBrowserWindow({ askAgent: browserAskAgent });
          const tab = browserWindow.getActiveTabInfo();
          return {
            ok: Boolean(bw),
            opened: bw ? "app" : null,
            surface: "aitherdesk",
            browser: {
              open: Boolean(browserWindow.isBrowserWindowOpen()),
              activeUrl: tab.url,
              activeTitle: tab.title,
            },
            ...desktopStatus(),
          };
        }
        return { ok: true, opened: mode === "status" ? null : mode, ...desktopStatus() };
      },
      orbContextHandler: async (action, body) => {
        if (action === "read") {
          return orbWindow.readActiveContext({
            fly: body?.fly !== false,
            reason: String(body?.reason || "bridge"),
            onlyEditable: Boolean(body?.onlyEditable),
          });
        }
        return orbWindow.getActiveContext();
      },
      shellHandler: async (action, body) => {
        if (action === "overlays-list") {
          return require("./overlay-guardian.cjs").inspectOverlays({ BrowserWindow, probeDom: true });
        }
        if (action === "overlays-clear-stuck") {
          return require("./overlay-guardian.cjs").clearStuckOverlays({ BrowserWindow, probeDom: true });
        }
        if (action === "power-status") {
          const fleetPower = require("./fleet-power.cjs");
          return fleetPower.getPowerStatus();
        }
        if (action === "wol-wake") {
          const fleetPower = require("./fleet-power.cjs");
          const target = body?.target || body?.name || body?.mac || "";
          return fleetPower.wakeHost(target, { broadcast: body?.broadcast, port: body?.port });
        }
        if (action === "input-get") return { ok: true, ...ensureDesktopRightHook().getInputBindings() };
        if (action === "input-set") {
          const res = ensureDesktopRightHook().setInputBindings(body || {});
          applyHotkeys();
          if (tray) refreshTrayMenu();
          return res;
        }
        if (action === "on") return { ok: true, ...(await encasingShell.openShell()) };
        if (action === "off") return { ok: true, ...(await encasingShell.closeShell()) };
        if (action === "toggle") return { ok: true, ...(await encasingShell.toggleShell()) };
        return { ok: true, ...encasingShell.getState() };
      },
      commandHandler: (req) => {
        if (req.action === "history") {
          return getCommandAgent(getFleetControl()).history(req.limit);
        } else if (req.action === "send") {
          return commandAction(req.text, { source: "bridge" });
        } else if (req.action === "open") {
          // `game command` / `adk desk command --open` raise the window for the owner.
          createCommandWindow(getFleetControl(), { createFleetWindow });
          return { ok: true, opened: true };
        }
      },
      phoneHandler: require("./phone-panel.cjs").createPhoneBridgeHandler({
        snapshot: () => phoneSnapshot(""),
        ensureMesh: () => (typeof ensurePhoneMeshRef === "function" ? ensurePhoneMeshRef() : Promise.resolve({ listening: false, port: 47938, lanAddrs: [], meshAddr: "" })),
        openPanel: (serial) => openThisPhone(serial),
        buildQr: ({ refresh }) => buildAitherPhoneQr({ refresh }),
        getApps: ({ refresh }) => (refresh ? refreshPhoneApps("") : Promise.resolve(phoneStream ? phoneStream.listApps("") : { apps: [], deviceId: "", model: "", source: "none", updatedAt: 0 })),
        openApp: (opts) => openVirtualPhoneApp(opts),
        getNotifications: () => (phoneNotifications ? phoneNotifications.listActive() : []),
        act: (verb, arg) => phoneAct("", verb, arg),
        sendInput: sendPhoneInputEvent,
        pinDesktop: (opts) => require("./phone-panel.cjs").pinPhoneAppDesktop(opts),
        getSnapshot: () => (phoneStream ? phoneStream.latestSnapshot() : { ok: true, available: false }),
        getSnapshotBuffer: () => (phoneStream ? phoneStream.latestSnapshotBuffer() : null),
        getDeskId: () => kvLendRuntime?.identity?.enrolled()?.deviceId || require("./device-identity.cjs").defaultDeviceId(),
        getDeskName: () => require("node:os").hostname(),
        getStreamStatus: () => (phoneStream ? phoneStream.status() : null),
      }),
      phoneStreamUpgrade: (req, socket, head) => {
        if (!phoneStream) {
          try { socket.write("HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n"); socket.destroy(); } catch { /* gone */ }
          return false;
        }
        return phoneStream.handleViewerUpgrade(req, socket, head, {
          onInput: sendPhoneInputEvent,
          onControl: (msg) => {
            if (msg.kind === "screen.start") void phoneAct("", "mirror-start");
            else if (msg.kind === "screen.stop") void phoneAct("", "mirror-stop");
          },
        });
      },
    });
    try {
      await bridge.listen();
    } catch (error) {
      console.error(
        "[desk] local integration server unavailable:",
        error instanceof Error ? error.message : String(error),
      );
      bridge = null;
    }

    createTray();
    // ── notes + whiteboards + right-click menu (owner 2026-11-02) ─────────────
    // Boards reopen where they were left; every change re-renders the tray so its
    // Boards submenu and put-away rows stay true. The right-click state is only
    // READ here (no write), so the tray shows the correct one of its two rows.
    boardsWindow.ensureIpc();
    boardsWindow.setChangeHook(() => { if (tray) refreshTrayMenu(); });
    void boardsWindow.restoreOpenBoards();
    // ── desktop pins + GIF picker (2026-11-07) ────────────────────────────────
    // Pins come back where they were; embedded pages open as Aither browser tabs
    // when they try to leave their origin. The GIF filter is the strict one on a
    // kid desk whatever the adult gate says.
    try {
      require("./pins-window.cjs").configurePins({
        openInBrowser: (url) => {
          const raw = String(url || "").trim();
          if (/^https?:\/\//i.test(raw) && process.env.AITHER_DISABLE_ELECTRON_BROWSER !== "1") {
            const verdict = browserPolicy.sanitizeUrl(raw);
            if (verdict.ok && browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: verdict.url })) {
              return { ok: true, url: verdict.url, native: true };
            }
          }
          shell.openExternal(raw);
          return { ok: true, url: raw };
        },
        launchApp: (src) => launchPinnedApp(src),
        onChange: () => { if (tray) refreshTrayMenu(); },
      });
      const gifSearch = require("./gif-search.cjs");
      require("./gif-picker-window.cjs").configureGifPicker({
        gifs: gifSearch.createGifSearch({ strict: () => kidDeskMode().enabled || gifSearch.defaultStrict() }),
      });
      if (!kidDeskMode().enabled) require("./pins-window.cjs").restorePins();
      // Screen ink: a mode change repaints the tray row + tooltip; hold-to-draw
      // (Ctrl+Alt held, AWDESK_INK_HOLD to change or turn off) starts its key-state
      // poller here and stops on quit.
      const inkWindow = require("./ink-window.cjs");
      inkWindow.configureInk({ onChange: () => { if (tray) { refreshTrayMenu(); refreshNotificationBadges(); } } });
      if (!kidDeskMode().enabled) inkWindow.startHoldToDraw();
      app.once("before-quit", () => { try { inkWindow.stopHoldToDraw(); } catch { /* gone */ } });
    } catch (error) {
      console.warn(`[desk] pins restore failed: ${error && error.message}`);
    }
    void shellMenu.status().then((state) => {
      shellMenuOn = Boolean(state && state.enabled);
      if (tray) refreshTrayMenu();
    }).catch(() => { /* status is a read; a failure just leaves the add row up */ });
    // Workspace offline + a local model answering: one toast that opens Local AI.
    require("./local-ai-window.cjs").startOfflineWatch(
      () => browserWindow.openInternal("local-ai", null, { askAgent: browserAskAgent }));
    // A big workspace upload paused, finished or failed: one notice per upload per state
    // (upload-notices.cjs), read with the Aither Browser's own signed-in cookie jar.
    if (!smokeIsRequested) startUploadNotices();
    // A customer desk opens nothing on its own at start but what its shortcut asked for
    // (Garg 2026-10-16: three extra windows on first run -- the character prompt, Set up
    // Aither, Connect this computer). Each stays one click away on the tray.
    if (!deskPostureState.customer) maybePromptForFirstCharacter();
    if (process.argv.includes("--fleet")) createFleetWindow();
    if (process.argv.includes("--tenant-shell")) encasingShell.openTenantShell();
    if (process.argv.includes("--hotbar")) void encasingShell.toggleHotbar();
    if (process.argv.includes("--encase")) void encasingShell.openShell();
    else if ((process.platform === "win32" || (process.platform === "linux" && encasingShell.isUnifiedLinuxShellEnabled())) && !smokeIsRequested && !deskPostureState.customer) {
      void encasingShell.restoreSavedState();
    }
    if (process.argv.includes("--inference")) runCommand("inference.open");
    // `--setup` is dispatched after deviceConnect and localStack are initialized below
    // so macOS and non-awnix Linux route cleanly to local-stack instead of seeing null.
    if (!process.argv.includes("--setup") && !deskPostureState.customer) setTimeout(() => {
      setupWindow().maybeAutoOpen({ openAwsh: () => openConsole() })
        .catch((error) => console.warn("[desk] setup auto-open check failed:", error?.message || error));
    }, 15_000);
    if (process.argv.includes("--command")) createCommandWindow(getFleetControl(), { createFleetWindow });
    // `--overlay` is the user's own shortcut asking for it. Without it the overlay
    // opens at start ONLY when the user turned that on (overlay.autoOpenOnStart, off
    // by default; Do not disturb wins) -- overlay-policy.cjs.
    if (process.argv.includes("--overlay")) showLivingDesktop();
    // A customer desk opens its workspace in a full opaque framed application window
    // (customer report 2026-11-25: full app view avoids colliding with Windows desktop
    // icons/processes while keeping all tenant content; `--overlay` / Ctrl+Shift+D still
    // opens the transparent overlay on demand).
    else if (deskPostureState.customer && !startInBackground) showDesktopApp();
    else if (overlayMayRaise(overlayPolicy.TRIGGERS.START)) showLivingDesktop();
    syncEdgeReveal();
    edgeSyncTimer = setInterval(syncEdgeReveal, 30_000);
    edgeSyncTimer.unref?.();
    if (process.argv.includes("--desktop")) showDesktopApp();
    if (process.argv.includes("--files")) createFilesWindow();
    // --files is routed here (cold start) AND in second-instance: the Win+E switch may open.
    setFilesLaunchRouted(true);
    // The DLL reads this at click time; it must exist before the first click.
    rememberLaunchCommand();
    if (process.platform === "win32" && !smokeIsRequested) setTimeout(() => { try { void assistMain().caret.prewarm(); } catch { /* pop-up warms on first use */ } }, 8000).unref?.();
    // The shell-menu flyout cold-starts Desk on first use after login; route
    // its --run/--arg pair exactly like a second launch does.
    routeColdRunRequest();
    // A web link opened while the desk was not running (Aither as the default browser).
    {
      const coldUrl = require("./browser-default.cjs").urlFromArgv(process.argv);
      if (coldUrl || process.argv.includes("--browser")) browserWindow.createBrowserWindow({ askAgent: browserAskAgent, url: coldUrl });
    }
    // Keep the tray's Fleet line honest: re-render the menu after every verdict.
    getFleetControl().on("progress", (p) => {
      if (p?.phase === "end") refreshTrayMenu();
    });

    // Watch the decision-card store: tray label + tooltip and the deck badge
    // track the open queue. Native notifications are REMOVED (2026-08-31,
    // owner decision) — a toast presented under the PowerShell app id with a
    // click that led nowhere is worse than no toast; the tray, deck and
    // Discord fanout are the bells. Relay feed for the deck: first pull
    // immediately, then every 60s. A cockpit feed lags the channel by design
    // — it is a summary, not a client.
    void refreshRelayFeed();
    void refreshAgentPresence();
    // One tick for both: the relay feed and the platform presence (no extra poller).
    relayFeedTimer = setInterval(() => { void refreshRelayFeed(); void refreshAgentPresence(); }, 60_000);
    void refreshClusterSessions();
    if (!smokeIsRequested) setTimeout(() => { void ensureAitherBrowserListed(); }, 20_000).unref?.();
    // 6 s, not 15: this feed is also what makes a fairy visibly fly to the window an
    // agent's tool call belongs to (tool-surface.cjs -> fairy-flight.cjs), and the
    // daemon serves a snapshot its background refresher rebuilds every 2 s, so a
    // 15 s poll simply missed most tool calls. One small request per tick; the
    // cluster itself only redraws when its fairies change.
    clusterSessionsTimer = setInterval(() => { void refreshClusterSessions(); }, 6_000);
    clusterSessionsTimer.unref?.();
    relayFeedTimer.unref?.();

    // awrise wakes: poll the daemon every 30 s and push only when something
    // moved (the feed signature excludes fetched_at, so a stable list does not
    // re-render every tick; it INCLUDES source/stale_since so the chip flips
    // the moment the daemon goes away).
    wakesWatchStop = wakesFeedClient.watch({
      onChange: (feed) => {
        wakesFeed = feed;
        sendDeckState();
      },
    }).stop;

    // The company room, wired both ways (owner, 2026-09-08: "full integration
    // into aitherrelay + aitherroom ... so I can just chat in there and have
    // things get done"). One CommandAgent executes; this makes every surface
    // reach it and every outcome land where it was asked:
    //  - RoomPublisher: each request/reply becomes an event in the awdk daemon
    //    room "main" (host process — works while the fleet is DOWN), beside the
    //    tool calls of every Claude Code tab; awsh /room and adk read it.
    //  - RelayPoller: a message in #command, or "@desk …" in #agents, runs
    //    through the same agent and is acked in-thread on the relay.
    const commandAgent = getCommandAgent(getFleetControl());
    roomPublisher = new RoomPublisher();
    startRoomStage();
    // Never awaited and never able to throw into launch: offline is the normal
    // state of a laptop, and a sync that can delay the desk coming up is worse
    // than no sync. The Cast pane shows whatever it ended with.
    try {
      const { createSettingsSync } = require("./settings-sync.cjs");
      settingsSync = createSettingsSync({
        castFile: () => require("./cast-config.cjs").CAST_FILE(),
        settings: () => require("./desk-settings.cjs").current(),
        log: (...args) => debugLog(...args),
      });
      void settingsSync.start().catch((error) => debugLog("settings sync start failed", error?.message || error));
    } catch (error) {
      debugLog("settings sync unavailable", error?.message || error);
    }
    roomPublisher.attach(commandAgent, {
      actorFor: (p) => (/^relay:/.test(String(p.source || ""))
        ? { kind: "human", id: RELAY_NICK, name: RELAY_NICK }
        : { kind: "human", id: "owner", name: "owner" }),
    });
    relayPoller = new RelayPoller({
      agent: commandAgent,
      fetchHistory: (channel, limit) => fetchRelayHistory(channel, limit),
      postThreadReply: (channel, id, text) => postRelayThreadReply(channel, id, text),
    });
    relayPoller.on("executed", (r) => {
      console.log(`[desk] relay order ${r.channel} ${r.id} -> ${r.result?.ok === false ? "FAILED" : "ok"}${r.posted ? "" : ` (ack not posted: ${r.postDetail || "refused"})`}`);
      void refreshRelayFeed();
    });
    relayPoller.start();
    void refreshRoomFeed();
    let roomIdleSkip = 0;
    roomFeedTimer = setInterval(() => {
      if (isQuitting) return;
      if (!bgHibernation.hasVisibleWindow(BrowserWindow)) {
        roomIdleSkip = (roomIdleSkip + 1) % 4; // 15s active -> 60s while hibernated
        if (roomIdleSkip !== 0) return;
      } else {
        roomIdleSkip = 0;
      }
      void refreshRoomFeed();
    }, 15_000);
    roomFeedTimer.unref?.();
    commandAgent.on("complete", () => void refreshRoomFeed());

        // Bridge the decision plane into the voice + proactive surface the desk
    // already has. A passive badge is why cards piled up unseen (owner,
    // 2026-09-21: "it doesnt prompt me, ask permission, give me anything to
    // click or respond to"). speakAloud + openInbox exist; wire them here.
    // `silent`: a P0 escalation is saying the line instead (A5). The window ladder below
    // still runs -- one surface, one voice -- but nothing here speaks over the alarm.
    const announceDecisions = (list, isBacklog, { silent = false } = {}) => {
      try {
        // The FAIRY delivers cards (owner 2026-11-15, furious: the Inbox window this
        // used to raise is "ugly ass clunky cards ... and the fucking fairy isn't
        // talking to me"). While the fairy is on screen and its loop runs, a new card
        // is ITS arrival (fairy-attention isArrival): it flies to the pointer, speaks
        // the question and shows one whisper with the card's own answers. Nothing here
        // may speak over it or open the Inbox window; the old window stays behind the
        // whisper's "Show details" and the list.
        if (orbWindow.carriesCards()) {
          debugLog(`[cards] ${list.length} ${isBacklog ? "backlog" : "new"} card(s) handed to the fairy`);
          return;
        }
        // A needs-you card LEADS the spoken line, backlog or not (needs-you.cjs):
        // a credential cannot be answered by voice, so it is said, not asked.
        // Speaking is not raising: the toast below is all a card arrival does.
        // Only on the backlog line or when a needs-you card is among the NEW ones:
        // an unrelated CI notice must not re-say the credential every time
        // (the hourly reminder below carries the repeat).
        const spokeNeedsYou = needsYou.length > 0
          && (isBacklog || list.some((c) => decisionCards.isNeedsYou(c)));
        const lead = (list[isBacklog ? 0 : list.length - 1]) || {};
        const title = String(lead.title || "a decision").slice(0, 120);
        const n = list.length;
        const phrase = isBacklog
          ? (n === 1
              ? `You have one decision waiting: ${title}.`
              : `You have ${n} decisions waiting. The oldest is: ${title}.`)
          : (n === 1
              ? `A decision needs you: ${title}.`
              : `${n} decisions need you. The latest is: ${title}.`);
        // A NEW card is a spoken question the owner can answer out loud
        // (voice-card.cjs); a backlog, a muted mic or an ask already waiting
        // keeps the plain announcement. The toast below carries the answers.
        // `silent` (A5): a P0 escalation is saying the line instead; nothing here
        // speaks over the alarm.
        if (!silent) {
          if (spokeNeedsYou) {
            speakNeedsYou(list, isBacklog); // silent while the mic is muted
          } else if (!isBacklog && lead.id && !micMuted() && !voiceAsk.waiting) {
            void answerCardByVoice(lead);
          } else {
            try { void speakAloud(phrase, "nova", undefined, "slot0", "service:awdesk-decisions"); } catch { /* best-effort */ }
          }
        }
        // WHICH card leads decides how loud the desk may be (owner, 2026-10-05:
        // a card "needs to actually come up in awdesk … not a separate thing").
        //
        // A1 (attention plan, 2026-11-18): the card lands as an ACTIONABLE Windows
        // toast -- the card's own primary answer / Later / Open -- and NOTHING opens
        // a window by itself. The high|critical auto-open ladder that stood here is
        // GONE (it called openInbox on arrival): an always-on-top window taking
        // focus mid-keystroke was the owner's complaint, not the fix. The button
        // comes back through the desk:// protocol into answerDeckCard; Open (or the
        // bell, the tray, the chip) is the owner's own tap. Do not disturb still
        // silences it, and so does the companion's quiet mode (the fairy's "be quiet"
        // from its menu or the tray) -- a card toast is an unsolicited popup like any
        // other, so it waits the same way; the badge and the tray still carry the card.
        try {
          let quietUntil = 0;
          try { quietUntil = orbWindow.quietUntil(); } catch { quietUntil = 0; }
          const verdict = cardToast.cardToastAllowed({
            quietUntil,
            nowMode: nowModeActive(),
            doNotDisturb: overlaySettings().doNotDisturb,
            disabled: cardToast.isCardToastDisabled(),
          });
          if (!verdict.allow) {
            debugLog(`[card-toast] ${list.length} card(s) held: ${verdict.reason}`);
          } else {
            // A backlog announces its best card once; the rest are the badge's.
            cardToast.announceCards(list, {
              max: isBacklog ? 1 : cardToast.MAX_CARD_TOASTS,
              actionable: toastActionsAvailable(),
              mintTicket: (card) => cardTickets.mint(card && card.id),
              notify: showCardToast,
              log: debugLog,
            });
          }
        } catch { /* best-effort */ }
      } catch { /* a prompt must never crash the poll */ }
    };
    let decisionsAnnounced = null; // null until the first poll seeds the backlog
    decisionWatchStop = decisionCards.watch({
      onChange: (cards) => {
        openDecisions = cards;
        // If a card currently holding the voice listener or fairy whisper was answered
        // on another machine (Windows PC <-> awnix), cancel the 90s voice wait now so
        // this device dismisses cleanly instead of timing out with "no answer within 90s".
        if (voiceAsk.waiting && voiceAskCardId && !cards.some((c) => c && c.id === voiceAskCardId)) {
          const goneId = voiceAskCardId;
          voiceAskCardId = null;
          voiceAsk.cancel("answered elsewhere");
          try {
            if (orbWindow.nudgeCard && orbWindow.nudgeCard()?.id === goneId) {
              orbWindow.endNudge("answered");
            }
          } catch { /* best-effort */ }
        }
        sweepEndedSessionCards(cards);
        sweepAnsweredAsks(cards);
        needsYou = computeNeedsYou(cards);
        syncNeedsYouChip();
        refreshTrayMenu();
        refreshNotificationBadges(cards);
        sendDeckState();
        sendDecisionBadge();

        // Only cards actually WAITING on the owner (the badge predicate) are
        // spoken -- never info digests (the noise class of the removed toasts).
        let actionable;
        try {
          actionable = cards.filter((c) => decisionCards.triageCard(c) === "decision");
        } catch {
          return; // triage threw: keep the badge, never crash the poll
        }
        const ids = new Set(actionable.map((c) => c && c.id).filter(Boolean));
        const p0Ids = actionable.filter((c) => needsYouLib.isP0(c)).map((c) => c && c.id).filter(Boolean);
        if (decisionsAnnounced === null) {
          decisionsAnnounced = ids;                 // first poll: surface backlog ONCE
          // A backlog is not "new": the one needs-you line below carries it. Claim its P0s
          // anyway so a restart cannot shout a card the owner already saw.
          for (const id of p0Ids) p0ClaimStore().claim(id);
          if (actionable.length > 0) announceDecisions(actionable, true);
          return;
        }
        const fresh = actionable.filter((c) => c && !decisionsAnnounced.has(c.id));
        decisionsAnnounced = ids;
        // A new P0 is its own escalation; the generic announcement still runs for the
        // window ladder but stays silent only when a P0 ACTUALLY said the line (one
        // voice, one batch). A card already in the ledger announces nothing, so it must
        // not suppress the generic line too.
        const freshP0 = fresh.filter((c) => needsYouLib.isP0(c));
        const announcedP0 = freshP0.filter((c) => announceP0(c));
        if (fresh.length > 0) announceDecisions(fresh, false, { silent: announcedP0.length > 0 });
      },
    });
    // The liveness heartbeat awask reads before opening its own Tk window
    // (adk.decisions.notify.desk_alive): while the desk is up, the card is the
    // DESK's to surface — this watch just proved it is watching. Beat every
    // 20 s; stopped (and removed) on quit in before-quit.
    // The fairy's claim rides the beat (2026-11-08): while it is on screen and its
    // nudge loop runs, awask leaves its frameless Tk card window down -- the card is
    // the fairy's to carry. Hidden fairy / avatar companion / dead desk = no claim.
    deskHeartbeatStop = decisionCards.startHeartbeat({
      // 2026-11-16 (owner: "still getting these bullshit decision cards instead of
      // fairies"): the claim no longer needs the fairy ON SCREEN or the fairy companion
      // mode -- the cluster surfaces a hidden orb for a card itself (orb-window
      // surfaceForCards), so while the desk carries cards awask's Tk window stays down.
      claim: () => (orbWindow.carriesCards() ? { attention: "fairy" } : null),
    });
    feedFairyCards();
    // Unanswered needs-you cards are re-spoken hourly (micMuted wins; a snooze
    // drops the card from the list). Also notices snoozes running out.
    needsYouTimer = setInterval(() => {
      sweepEndedSessionCards(openDecisions);
      const before = needsYouLib.needsYouSignature(needsYou);
      needsYou = computeNeedsYou();
      if (needsYouLib.needsYouSignature(needsYou) !== before) {
        refreshTrayMenu();
        refreshNotificationBadges();
        syncNeedsYouChip();
        sendDeckState();
      }
      if (needsYouLib.respeakDue({ needsYou, lastSpokenAt: needsYouSpokenAt, muted: micMuted() })) {
        speakNeedsYou(openDecisions.filter((c) => decisionCards.triageCard(c) === "decision"), false);
      }
    }, 5 * 60_000);
    needsYouTimer.unref?.();
    // The second look of the ended-session sweep: a change event may never come, so the
    // close would wait for the next card. Two and a half minutes clears the two-look rule.
    endedSweepTimer = setInterval(() => sweepEndedSessionCards(openDecisions), 150_000);
    endedSweepTimer.unref?.();
    // A question answered in the terminal changes no card file, so no change event
    // comes: look at the open question cards' journals on a short clock.
    askSweepTimer = setInterval(() => sweepAnsweredAsks(openDecisions), 30_000);
    askSweepTimer.unref?.();

    // 🚩 register() RETURNS whether it got the accelerator, and the answer was
    // thrown away. Another app holding Ctrl+Shift+= takes the only keyboard path
    // to window size with no error anywhere -- the keys simply stop working,
    // which is exactly what "i cant control the size anymore" looks like. Say it
    // out loud; the tray menu is the path that does not depend on this.
    // The keys are DATA on their registry records (`accel`), so the shortcut a
    // menu advertises and the one that is registered cannot be two lists. A key
    // we could not get lands in deadAccels and its label stops promising it.
    // (CommandOrControl+Shift+= / - / A / Space / D at the time of writing.)
    applyHotkeys();
    // Open mic from Settings comes back on at boot; the renderer picks it up
    // from get-snapshot when it mounts (a push now would beat its listener).
    openMicOn = talkMode() === "open" && !micMuted();
    refreshJumpList();
    try {
      // Desk itself is pinned to the integrated GPU on Windows; lend from the fast one in a
      // separate process unless the owner chose the integrated GPU for lending
      const external = process.platform === "win32" && presentState.gpu === "integrated"
        ? lendProcessSpawner({ app, dataDir: app.getPath("userData"), log: (l) => console.log(`[desk] ${l}`) })
        : null;
      kvLendRuntime = startKvLend({
        app, BrowserWindow, ipcMain, powerMonitor, external,
        // Off until the user turns it on, on a customer desk (desk-posture.cjs).
        defaults: deskPostureState.lendByDefault ? null : { enabled: false },
        notify: (title, body) => { if (Notification.isSupported()) new Notification({ title, body }).show(); },
        log: (line) => console.log(`[desk] ${line}`),
        // "Connect this computer" done: install the full local stack once, nothing typed.
        onEnrolled: () => { if (localStack) localStack.maybeAutoStart(); },
      });
      for (const url of pendingEnroll.splice(0)) void kvLendRuntime.enrollFromUrl(url);
      // a downloaded AppImage: a launcher (so desk:// links reach it) and autostart, this user only
      if (process.platform === "linux") {
        const li = installLinuxIntegration();
        if (li.installed && li.changed) console.log("[desk] installed the launcher, desk:// handler and autostart");
      }
      // an installed Mac app: a login agent that starts it in the background, this user only
      if (process.platform === "darwin" && app.isPackaged) {
        const mi = installMacIntegration({ exe: app.getPath("exe") });
        if (mi.installed && mi.changed) console.log("[desk] installed the login agent");
        else if (!mi.installed) console.log(`[desk] no login agent: ${mi.reason}`);
      }
      deviceConnect = createDeviceConnect({ BrowserWindow, ipcMain, shell, runtime: kvLendRuntime, dataDir: app.getPath("userData") });
      if (!deskPostureState.customer && !process.argv.some((a) => a.startsWith("desk://enroll"))) deviceConnect.maybeOpenFirstRun();
      nearbyDevices = createNearbyDevices({ BrowserWindow, ipcMain, shell });
      localStack = createLocalStackWindow({ BrowserWindow, ipcMain, shell, dataDir: app.getPath("userData"),
        openSetup: () => runCommand("setup.open"),
        log: (line) => console.log(`[desk] ${line}`) });
      // Connected before this version existed (the Steam Deck on 0.1.9): the first launch
      // after the update is the "first launch after Connect".
      if (kvLendRuntime.identity.enrolled()) localStack.maybeAutoStart();
    } catch (e) {
      console.warn(`[desk] lend memory unavailable: ${e && e.message}`);
    }
    if (!localStack) {
      localStack = createLocalStackWindow({ BrowserWindow, ipcMain, shell, dataDir: app.getPath("userData"),
        openSetup: () => runCommand("setup.open"),
        log: (line) => console.log(`[desk] ${line}`) });
    }
    if (process.argv.includes("--setup")) runCommand("setup.open");
    handleProtocolArgv(process.argv);
    try {
      startPhoneLink();
    } catch (e) {
      console.warn(`[desk] phone link unavailable: ${e && e.message}`);
    }

    // Self-update: the latest Aitherium/awdesk release, SHA-256 checked. An AppImage is
    // swapped in and relaunched (never in the middle of a local-stack install); Windows
    // installs silently on quit; a Mac offers "Restart to update"; a .deb is told where
    // the download is. Off with the cast pane's "Updates" box or AWDESK_NO_UPDATE=1.
    {
      const kind = installKind({ isPackaged: app.isPackaged, exe: app.getPath("exe") });
      deskUpdater = new DeskUpdater({
        kind,
        // The Windows installer is per-machine: run it through UAC (desk-update.cjs installerLaunch).
        elevate: kind === "nsis",
        exe: app.getPath("exe"),
        version: app.getVersion(),
        downloadDir: path.join(app.getPath("temp"), "desk-update"),
        allowed: () => require("./desk-settings.cjs").current().updates?.enabled !== false,
        canRestart: () => !(localStack && localStack.stack.state === "running"),
        relaunch: (target) => {
          app.relaunch({ execPath: target, args: process.argv.slice(1).filter((a) => !a.startsWith("desk://")) });
          app.exit(0);
        },
        quit: () => app.quit(),
        notify: (update) => showUpdateNotice(update),
        openUrl: (url) => void shell.openExternal(url),
        onChange: () => { if (tray) refreshTrayMenu(); },
        log: (line) => console.log(`[desk] ${line}`),
      });
      deskUpdater.start();
      powerMonitor.on("shutdown", () => { sessionEnding = true; });
    }

    // The local agent and the other installed bricks: a fix shipped to PyPI reached
    // nobody until they opened Settings > Bricks (owner, 2026-10-25). Same opt-out as the
    // desk's own updates; the click runs `adk bricks upgrade`, which tests and rolls back.
    try {
      const { listBricks, actOnBrick } = require("./bricks-client.cjs");
      require("./agent-update.cjs").createAgentUpdateNotices({
        listBricks,
        actOnBrick,
        allowed: () => require("./desk-settings.cjs").current().updates?.enabled !== false
          && process.env.AWDESK_NO_UPDATE !== "1",
        notify: ({ title, body, click }) => { toaster.show({ title, body, onClick: click }); },
        log: (line) => console.log(`[desk] ${line}`),
      }).start();
    } catch (e) {
      console.warn(`[desk] agent update notices unavailable: ${e && e.message}`);
    }

    audioListener = createAudioListener({
      isPackaged: app.isPackaged,
      resourcesPath: process.resourcesPath,
      onActivity: (activity) => {
        debugLog("listener activity", activity);
        handleBridgeEvent(voiceState(activity));
      },
      onDebug: debugEnabled ? (nodes) => debugLog("listener output nodes", nodes) : null,
      onLevel: (level) => handleBridgeEvent({ type: "audio-level", level }),
      onSession: (active) => {
        debugLog("listener session", active);
        handleBridgeEvent(voiceState(active ? "listening" : "idle", active ? "active" : "inactive"));
      },
      onStatus: (status) => {
        debugLog("listener status", status);
        handleListenerStatus(status);
      },
    });
    if (audioListener) void audioListener.start();
    startPcAudioWatch();
    if (!audioListener) {
      handleListenerStatus({
        available: false,
        capturing: false,
        monitoring: false,
        source: null,
      });
    }

    if (!startInBackground && !deskPostureState.customer && !process.argv.includes("--tenant-shell") && companionMode() === "avatar") {
      createWindow();
      // INACTIVE at launch. Nobody is waiting to type into the avatar when it
      // comes up: it is started by the logon shim, by restart_persona.py, or by
      // a peer session rebuilding it -- measured 2026-09-20, the fresh Desk
      // window took the foreground on every relaunch, in the middle of the
      // owner's typing ("stealing context"). The window is alwaysOnTop, so it
      // is seen either way; the owner's own gestures (tray "Show avatar", a
      // second launch, macOS activate) still pass { focus: true } below.
      if (!isAvatarDrawerDocked()) showOverlay();
    }
    if (deckIsRequested) createDeckWindow();
    if (consoleIsRequested) openConsole();
  });
}

app.on("activate", () => {
  if (kidDeskMode().enabled) { openKidClassroom(); return; }
  if (deskPostureState.customer || process.argv.includes("--tenant-shell")) {
    encasingShell.openTenantShell();
    return;
  }
  showOverlay({ focus: true });
});

app.on("before-quit", () => {
  isQuitting = true;
  // Unregister Windows AppBars & close Encasing Shell rails cleanly before exit!
  try { void encasingShell.shutdown(); } catch { /* not started */ }
  // The Copilot key hook leaves with the desk (it also exits when its stdin closes).
  try { if (copilotKeyInstance) copilotKeyInstance.stop(); } catch { /* not started */ }
  // The orb is always-on-top glass; it leaves with the desk (its timers stop too).
  try { orbWindow.stopOrb(); } catch { /* not started */ }
  // The native desktop right-click hook leaves too (its stdin close also ends it).
  try { if (desktopRightHook) desktopRightHook.stop(); } catch { /* not started */ }
  try { if (global.__aitherRoomEar) global.__aitherRoomEar.stop(); } catch { /* ignore */ }
  try { if (assistMainInstance) { assistMainInstance.caret.stop(); assistMainInstance.utils.stop(); } } catch { /* no caret worker */ }
  // Windows: a verified installer waiting for this quit runs now, silently, no relaunch.
  deskUpdater?.installOnQuit({ sessionEnding });
  clearTimeout(hyprlandConfigurationTimer);
  if (relayFeedTimer) clearInterval(relayFeedTimer);
  if (vamProbeTimer) clearInterval(vamProbeTimer);
  if (vamForwarder) {
    void vamForwarder.speakingStop();
    vamForwarder.close();
  }
  // The Darkmatter Link pawn supervisor is the desk's child; it leaves with the desk.
  stopDarkmatterSupervisor();
  wakesWatchStop?.();
  decisionWatchStop?.();
  // Removed (best-effort) before the app is gone, so awask goes back to its own
  // Tk window immediately instead of waiting out the 90 s staleness window.
  deskHeartbeatStop?.();
  // Only the node processes the desk itself started (local-node.cjs); never anyone else's.
  localNode.stopOwned();
  settingsSync?.stop();
  audioListener?.stop();
  audio.teardown();
  globalShortcut.unregisterAll();
  void bridge?.close().catch((error) => debugLog("integration server close failed", error));
});

app.on("window-all-closed", () => {
  // The tray, protocol handler, and adapter server keep Desk available.
});
