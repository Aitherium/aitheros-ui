"use strict";

const { contextBridge, ipcRenderer, webUtils } = require("electron");

contextBridge.exposeInMainWorld("deskBridge", {
  getSnapshot: () => ipcRenderer.invoke("desk:get-snapshot"),
  hide: () => ipcRenderer.send("desk:hide"),
  minimize: () => ipcRenderer.send("desk:window-minimize"),
  close: () => ipcRenderer.send("desk:window-close"),
  // Per-avatar context menu (2026-08-25): the renderer raycasts the click itself and
  // names the slot it hit; main builds the native Menu. The window-level deck trigger
  // below is suppressed for avatar hits via a dataset flag the renderer sets on the
  // canvas at pointerdown — the deck opening behind the avatar menu reads as a bug.
  avatarContextMenu: (slotId) => ipcRenderer.send("desk:avatar-context-menu", slotId),
  openRadialMenu: () => ipcRenderer.send("desk:avatar-radial-menu"),
  startWindowDrag: (mode = "move") => ipcRenderer.send("desk:drag-start", { mode: mode === "resize" ? "resize" : "move" }),
  moveWindowDrag: () => ipcRenderer.send("desk:drag-move"),
  endWindowDrag: () => ipcRenderer.send("desk:drag-end"),
  zoomAvatarWindow: (opts) => ipcRenderer.send("desk:avatar-zoom", opts && typeof opts === "object" ? opts : {}),
  reportAvatarBoxes: (boxes) => ipcRenderer.send("desk:avatar-boxes", Array.isArray(boxes) ? boxes : []),
  drawerAttach: () => ipcRenderer.invoke("desk:deck-action", "avatar.drawer.attach"),
  drawerDetach: (pos) => ipcRenderer.invoke("desk:deck-action", "avatar.drawer.detach", pos && typeof pos === "object" ? pos : undefined),
  drawerToggle: () => ipcRenderer.invoke("desk:deck-action", "avatar.drawer.toggle"),
  // Stages by direct manipulation (src/stage/stage-direct.ts): drop a body on another to join it,
  // drag a stage's handle to move the group. Main applies both through the swarm host.
  stageDrop: (slotId, targetSlotId) => ipcRenderer.send("desk:stage-drop", String(slotId || ""), String(targetSlotId || "")),
  // A body that cannot be animated at all (no humanoid arms): main hands it back to its fairy.
  bodyBroken: (slotId) => ipcRenderer.send("desk:body-broken", String(slotId || "")),
  stageSync: (positions) => ipcRenderer.send("desk:stage-sync", positions && typeof positions === "object" ? positions : {}),
  // Click-through (src/hooks/clickThrough.ts): false = nothing drawn under the cursor,
  // let the click reach the app below. main applies it to the SENDING window only.
  // Which body is hovered / selected (src/hooks/avatarPick.ts): main keeps it for GET /swarm and the tests.
  reportPick: (state) => ipcRenderer.send("desk:avatar-pick", { hover: state && state.hover ? String(state.hover) : null, selected: state && state.selected ? String(state.selected) : null }),
  setInteractive: (interactive) => ipcRenderer.send("desk:set-interactive", interactive === true),
  // The renderer's own frame rate (src/perf/frameGap.ts, Scene.tsx RenderStatsReporter):
  // {fps, p95GapMs} once a second. main keeps the last sample for GET /health `stage.render`
  // — the number "the avatar is lagging" could not be measured by before 2026-11-18.
  reportFrame: (stats) => ipcRenderer.send("desk:frame-stats", {
    fps: Math.max(0, Number(stats && stats.fps) || 0),
    p95GapMs: Math.max(0, Number(stats && stats.p95GapMs) || 0),
  }),
  reportWebglLost: () => ipcRenderer.send("desk:webgl-context-lost"),
  subscribe: (listener) => {
    const handler = (_event, payload) => listener(payload);
    ipcRenderer.on("desk:event", handler);
    return () => ipcRenderer.off("desk:event", handler);
  },
  // The Desk panel (bead deck): state pull + push subscription + actions. The
  // deck is a VIEW over main's state — every write goes back through main's own
  // functions, so the panel can never drift from the tray.
  deck: {
    getState: () => ipcRenderer.invoke("desk:deck-get-state"),
    open: () => ipcRenderer.send("desk:deck-open"),
    close: () => ipcRenderer.send("desk:deck-close"),
    answer: (id, choice) => ipcRenderer.invoke("desk:deck-answer", { id, choice }),
    // A credential typed into a card row. The value is sent EXACTLY once, to
    // main, which pipes it into the vault write and keeps only the receipt —
    // it is never broadcast on the deck feed and never stored by the renderer.
    credential: (id, value) => ipcRenderer.invoke("desk:card-credential", { id, value }),
    // "None of these — do this instead": the card plane's steer verb, so a card
    // whose right answer is not one of its options no longer needs a terminal.
    steer: (id, text) => ipcRenderer.invoke("desk:deck-steer", { id, text }),
    // The session behind a card (session-context.cjs): what it is doing, whether it
    // is still open, and the three ways to reach it. Main resolves the session from
    // ITS copy of the card; the page names only the card.
    session: (id) => ipcRenderer.invoke("desk:deck-session", String(id || "")),
    sessionAct: (id, action, text) => ipcRenderer.invoke("desk:deck-session-act",
      { id: String(id || ""), action: String(action || ""), text: text == null ? "" : String(text) }),
    openUrl: (url) => ipcRenderer.invoke("desk:deck-open-url", String(url || "")),
    // Show a file the session edited in Explorer. Main accepts ONLY a path from
    // that card's own session context, never an arbitrary path from the page.
    openFile: (id, file) => ipcRenderer.invoke("desk:deck-open-file", String(id || ""), String(file || "")),
    action: (name, arg) => ipcRenderer.invoke("desk:deck-action", name, arg),
    // The rows of a non-menu surface ("beads"), from command-registry.cjs: id,
    // resolved label, icon name. A bead sends its id back through `action`.
    commands: (surface) => ipcRenderer.invoke("desk:command-rows", surface ?? "beads"),
    // The Aitherium marketplace, one-stop-shop data layer
    // (market-client.cjs speaks MCP to the local gateway with the session
    // bearer; same credential story as the relay feed).
    marketBrowse: (query) => ipcRenderer.invoke("desk:market-browse", query ?? ""),
    // Install one listing: main confirms in a native dialog, then runs
    // `adk pack install <id>` (the same resolver every surface uses).
    marketInstall: (id) => ipcRenderer.invoke("desk:market-install", String(id ?? "")),
    // The avatar store (W4-04): your own library and VRoid Hub search through the
    // broker; install names an id only (main looks up everything else).
    avatarLibrary: () => ipcRenderer.invoke("desk:avatar-library"),
    vroidBrowse: (source, keyword, cursor) =>
      ipcRenderer.invoke("desk:vroid-browse", { source: source ?? "search", keyword: keyword ?? "", cursor: cursor ?? "" }),
    avatarInstall: (kind, id) => ipcRenderer.invoke("desk:avatar-install", { kind, id }),
    // Per-avatar direct chat: the thread under an agent's message.
    relayThread: (messageId) => ipcRenderer.invoke("desk:relay-thread", messageId ?? ""),
    // Avatar previews: read a character's cached thumbnail (data URL or null),
    // and store one the deck just rendered offscreen. Names are validated as
    // slugs on the main side.
    characterThumb: (name) => ipcRenderer.invoke("desk:character-thumb", name ?? ""),
    saveCharacterThumb: (name, dataUrl) =>
      ipcRenderer.invoke("desk:save-character-thumb", name ?? "", dataUrl ?? ""),
    // The full-body capture the rater's vision pass reads (characters/<slug>/
    // fullbody.jpg). Requested by main (capture-roster event), never on its own.
    saveCharacterFullBody: (name, dataUrl) =>
      ipcRenderer.invoke("desk:save-character-fullbody", name ?? "", dataUrl ?? ""),
    // One turntable shot (characters/<slug>/turntable/<NN>.jpg) -- the dataset
    // a per-character LoRA trains on.
    saveCharacterTurntable: (name, shot, dataUrl) =>
      ipcRenderer.invoke("desk:save-character-turntable", name ?? "", Number(shot) || 0, dataUrl ?? ""),
  },
  // The rogues gallery (gallery-host.cjs): one verb channel. Every verb that changes a body is
  // the owner's click on this page; agents only reach `propose_avatar` (MCP), never this.
  gallery: {
    call: (verb, arg) => ipcRenderer.invoke("desk:gallery", String(verb || ""), arg && typeof arg === "object" ? arg : {}),
  },
  // The space pane (aither://space/, space-window.cjs). The page names a node and a
  // verb or an explore index; main re-reads the node from its own snapshot and decides
  // what runs. Card answers stay on deck.answer / deck.credential.
  space: {
    get: () => ipcRenderer.invoke("desk:space-get"),
    // The desk's own work as bodies (universe-client.cjs): apps, windows, agent ships.
    universe: () => ipcRenderer.invoke("desk:universe-get"),
    verb: (nodeId, verbId, confirmed) => ipcRenderer.invoke("desk:space-verb", { nodeId, verbId, confirmed: !!confirmed }),
    explore: (nodeId, exploreIndex, question) =>
      ipcRenderer.invoke("desk:space-explore", { nodeId, exploreIndex, question }),
  },
  // Full system awareness (#9): the five snapshot sources the System section
  // renders. Read-only; every one fails soft to ok:true + ERROR notes.
  system: {
    snapshot: () => ipcRenderer.invoke("desk:system-snapshot"),
    voice: () => ipcRenderer.invoke("desk:voice-snapshot"),
    vision: () => ipcRenderer.invoke("desk:vision-snapshot"),
    desktop: () => ipcRenderer.invoke("desk:desktop-snapshot"),
    connect: () => ipcRenderer.invoke("desk:connect-snapshot"),
  },
  // The Atlas program-manager board. board() is the snapshot the Atlas
  // section renders; digest() sends the owner digest now. Both answer
  // {ok:true, ...} or {ok:false, error} -- never a throw into the page.
  atlas: {
    board: () => ipcRenderer.invoke("desk:atlas-board"),
    digest: () => ipcRenderer.invoke("desk:atlas-digest"),
  },
  // Local XR & Hand-Cam daemon (xr-client.cjs -> http://127.0.0.1:9455).
  // Every verb answers {ok:true, ...} or {ok:false, error} -- never a throw.
  xr: {
    snapshot: () => ipcRenderer.invoke("desk:xr-snapshot"),
    camToggle: (args) => ipcRenderer.invoke("desk:xr-cam-toggle", args && typeof args === "object" ? args : {}),
    camConfig: (args) => ipcRenderer.invoke("desk:xr-cam-config", args && typeof args === "object" ? args : {}),
    displayMode: (mode) => ipcRenderer.invoke("desk:xr-display-mode", String(mode || "apply")),
    gesture: (action, extra) =>
      ipcRenderer.invoke("desk:xr-gesture", String(action || ""), extra && typeof extra === "object" ? extra : {}),
    macro: (id) => ipcRenderer.invoke("desk:xr-macro", String(id || "")),
    whisper: (text, extra) =>
      ipcRenderer.invoke("desk:xr-whisper", String(text || ""), extra && typeof extra === "object" ? extra : {}),
    glance: (prompt) => ipcRenderer.invoke("desk:xr-glance", String(prompt || "")),
    pairInfo: () => ipcRenderer.invoke("desk:xr-pair-info"),
    adbBridge: (serial) => ipcRenderer.invoke("desk:xr-adb-bridge", String(serial || "")),
  },
  // Push-to-talk (2026-08-29): renderer captures the mic, main writes the wav
  // to a temp file and runs it through the gateway's transcribe_audio tool.
  // Returns the transcript text, or an error string starting with "ERROR:".
  voiceTranscribe: (audioB64, format) =>
    ipcRenderer.invoke("desk:voice-transcribe", audioB64, format ?? "wav"),
  // Slice C: a finished transcript. Main posts it to the company room as the
  // OWNER and runs it as a command, so the answer comes back through the same
  // mouth the agents speak with. `provenance.mode` says how the capture was
  // triggered (push-to-talk / one-shot / open-mic) so the voice gate can tell
  // the owner's gesture from a noisy room.
  voiceHeard: (text, provenance) => ipcRenderer.invoke(
    "desk:voice-heard",
    String(text || ""),
    provenance && typeof provenance === "object" ? { mode: String(provenance.mode || "") } : null,
  ),
  // A live multi-agent discussion on the stage (discuss.cjs through main's swarmApi):
  // { topic, agents?, rounds? } starts one and answers at once; { op: "stop" | "pause"
  // | "resume" | "state" } controls a running one. Lines speak from the agents' own
  // bodies and are posted to the AitherRelay companion channel.
  discuss: (req) => ipcRenderer.invoke("desk:discuss", req && typeof req === "object" ? req : {}),
  /** listening / transcribing / idle / error: … — for the tray's mic line. */
  voiceListenState: (state) => ipcRenderer.send("desk:voice-listen-state", String(state || "")),
  // Plan: click/hold-to-talk on the avatar body (owner 2026-09-22). Routes
  // through the SAME dispatch as the hotkey/tray/palette, so mute-gating,
  // the spoken "on it"/"muted" feedback and every future command work here
  // for free -- never a second, renderer-local copy of what a command does.
  runCommand: (id) => ipcRenderer.invoke("desk:run-command", String(id || "")),
  // Plan: device selection (Settings pane) takes effect on the NEXT capture,
  // not just at app start -- read fresh each time, never cached in the module.
  getMicDeviceId: () => ipcRenderer.invoke("desk:settings-get")
    .then((r) => (r && r.ok && r.input ? r.input.micDeviceId : "")),

  // Drop-to-avatar (2026-08-29): the renderer hands the File object over;
  // the sandboxed renderer cannot see paths, so webUtils resolves it here.
  // Main MIME-routes it (image/audio/video/doc) and resolves with the
  // verdict: {ok, kind, name, summary} or {ok:false, reason}.
  fileDropped: (file) => {
    try {
      const filePath = webUtils.getPathForFile(file);
      if (!filePath) {
        return Promise.resolve({ ok: false, reason: "could not resolve the dropped file's path" });
      }
      return ipcRenderer.invoke("desk:file-dropped", filePath, file.type || "");
    } catch {
      return Promise.resolve({ ok: false, reason: "could not resolve the dropped file's path" });
    }
  },
  // "Share this" on a dropped file: main PROPOSES a share of the original path
  // (drop-router routeShare -> Veil /api/storage/share). Resolves a DropVerdict
  // with kind "share"; nothing is published without the server's say-so.
  fileShare: (file, opts) => {
    try {
      const filePath = webUtils.getPathForFile(file);
      if (!filePath) {
        return Promise.resolve({ ok: false, reason: "could not resolve the dropped file's path" });
      }
      return ipcRenderer.invoke("desk:file-share", filePath, { seal: Boolean(opts && opts.seal === true) });
    } catch {
      return Promise.resolve({ ok: false, reason: "could not resolve the dropped file's path" });
    }
  },
});

// The camera controls preventDefault() on contextmenu (right-drag pans), which suppresses
// Electron's webContents "context-menu" event — so surface the menu via IPC instead.
// Capture phase + a small drag threshold: a right-DRAG pans, a right-CLICK opens the menu.
let rightDownAt = null;
window.addEventListener(
  "mousedown",
  (event) => {
    if (event.button === 2) rightDownAt = { x: event.screenX, y: event.screenY };
  },
  true,
);
window.addEventListener(
  "mouseup",
  (event) => {
    if (event.button !== 2 || !rightDownAt) return;
    const moved =
      Math.abs(event.screenX - rightDownAt.x) + Math.abs(event.screenY - rightDownAt.y);
    // The renderer marks a right-click that hit an AVATAR by setting
    // dataset.rightOnAvatar on the canvas at pointerdown; main shows the per-avatar
    // menu for that click instead of the deck (both would otherwise open).
    const target = event.target;
    const onAvatar =
      target instanceof Element &&
      Boolean(target.dataset && target.dataset.rightOnAvatar);
    rightDownAt = null;
    // Always clear the flag — a right-DRAG pan starting on an avatar must not make
    // the NEXT empty-space right-click open nothing.
    if (target instanceof Element && target.dataset) delete target.dataset.rightOnAvatar;
    if (moved < 5 && !onAvatar) ipcRenderer.send("desk:context-menu");
  },
  true,
);

// Measured: LEFT-drag rotates the model (OrbitControls) and RIGHT-drag pans it,
// so neither button is free to move the WINDOW without breaking something
// that already works. MIDDLE-mouse-drag moves the window from ANYWHERE on the
// avatar, and Shift+MIDDLE-drag resizes it (owner's middle-drag rule).
// Capture BOTH pointer* and mouse* events and stopImmediatePropagation so
// Three.js OrbitControls (which listens to pointerdown and defaults MIDDLE to
// MOUSE.DOLLY) never zooms the camera into the avatar during a window drag,
// and suppress accidental scroll-wheel-click ticks while the middle button is
// held or just released.
let middleDragActive = false;
let middleDragPointerId = null;
let middleDragTarget = null;
let middleDragEndedAt = 0;
const MIDDLE_WHEEL_COOLDOWN_MS = 140;

function beginMiddleDrag(event) {
  event.preventDefault();
  event.stopImmediatePropagation();
  if (middleDragActive) return;
  middleDragActive = true;
  if (typeof event.pointerId === "number" && event.target && typeof event.target.setPointerCapture === "function") {
    try {
      event.target.setPointerCapture(event.pointerId);
      middleDragPointerId = event.pointerId;
      middleDragTarget = event.target;
    } catch {
      middleDragPointerId = null;
      middleDragTarget = null;
    }
  }
  ipcRenderer.send("desk:drag-start", {
    x: event.screenX,
    y: event.screenY,
    mode: event.shiftKey ? "resize" : "move",
  });
}

function endMiddleDrag(event) {
  if (!middleDragActive) return;
  if (event) {
    event.preventDefault();
    event.stopImmediatePropagation();
  }
  middleDragActive = false;
  middleDragEndedAt = Date.now();
  if (middleDragTarget && middleDragPointerId != null && typeof middleDragTarget.releasePointerCapture === "function") {
    try { middleDragTarget.releasePointerCapture(middleDragPointerId); } catch { /* already released */ }
  }
  middleDragPointerId = null;
  middleDragTarget = null;
  ipcRenderer.send("desk:drag-end");
}

for (const downEvt of ["pointerdown", "mousedown"]) {
  window.addEventListener(
    downEvt,
    (event) => {
      if (event.button === 1) beginMiddleDrag(event);
    },
    true,
  );
}
for (const moveEvt of ["pointermove", "mousemove"]) {
  window.addEventListener(
    moveEvt,
    (event) => {
      if (!middleDragActive) return;
      if (typeof event.buttons === "number" && (event.buttons & 4) === 0) {
        endMiddleDrag(event);
        return;
      }
      event.preventDefault();
      event.stopImmediatePropagation();
      ipcRenderer.send("desk:drag-move", { x: event.screenX, y: event.screenY });
    },
    true,
  );
}
for (const upEvt of ["pointerup", "mouseup"]) {
  window.addEventListener(
    upEvt,
    (event) => {
      if (event.button === 1 && middleDragActive) endMiddleDrag(event);
    },
    true,
  );
}
window.addEventListener(
  "auxclick",
  (event) => {
    if (event.button === 1) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  },
  true,
);
window.addEventListener(
  "wheel",
  (event) => {
    if (middleDragActive || Date.now() - middleDragEndedAt < MIDDLE_WHEEL_COOLDOWN_MS) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    // Prevent Chromium page-zoom on trackpad 2-finger pinch (ctrlKey+wheel) so the
    // avatar zoom handler can scale Aither cleanly without distorting the transparent DOM.
    if (event.ctrlKey) {
      event.preventDefault();
    }
  },
  { capture: true, passive: false },
);
window.addEventListener("pointercancel", () => endMiddleDrag(null), true);
window.addEventListener("blur", () => endMiddleDrag(null));
