"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("aitherShell", {
  run: (cmd, arg) => ipcRenderer.send("aither-shell:run", { cmd: String(cmd || ""), arg }),
  openExternal: (url) => {
    const clean = String(url || "").trim();
    if (/^https?:\/\//i.test(clean)) {
      ipcRenderer.send("aither-shell:run", { cmd: "open.url", arg: clean });
      return true;
    }
    return false;
  },
  openUrl: (url) => {
    const clean = String(url || "").trim();
    if (/^https?:\/\//i.test(clean)) {
      ipcRenderer.send("aither-shell:run", { cmd: "open.url", arg: clean });
      return true;
    }
    return false;
  },
  ask: (prompt, speak, opts) => ipcRenderer.invoke("aither-shell:ask", {
    prompt: String(prompt || ""),
    speak: Boolean(speak),
    ...(opts && typeof opts === "object" ? opts : {}),
  }),
  speak: (text) => ipcRenderer.invoke("aither-shell:speak", String(text || "")),
  getPageContext: () => ipcRenderer.invoke("aither-shell:page-context"),
  dictateSubmit: (wavB64, aiPolish = true, format = "wav") => ipcRenderer.invoke("aither-shell:dictate-submit", { wavB64: String(wavB64 || ""), aiPolish: Boolean(aiPolish), format: String(format || "wav") }),
  getTelemetry: () => ipcRenderer.invoke("aither-shell:telemetry"),
  onTelemetry: (cb) => {
    const fn = (_e, data) => cb(data);
    ipcRenderer.on("aither-shell:telemetry-update", fn);
    return () => ipcRenderer.removeListener("aither-shell:telemetry-update", fn);
  },
  getVolume: (force = false) => ipcRenderer.invoke("aither-shell:volume", Boolean(force)),
  getPowerStatus: () => ipcRenderer.invoke("aither-shell:power-status"),
  wakeHost: (target) => ipcRenderer.invoke("aither-shell:wol-wake", target),
  getRecordingState: () => ipcRenderer.invoke("aither-shell:recording-state"),
  stopRecording: () => ipcRenderer.invoke("aither-shell:recording-stop"),
  onRecordingState: (cb) => {
    const fn = (_e, st) => cb(st);
    ipcRenderer.on("aither-shell:recording-state", fn);
    return () => ipcRenderer.removeListener("aither-shell:recording-state", fn);
  },
  openUserHub: () => ipcRenderer.invoke("aither-shell:user-hub"),
  toggleVisionWatch: () => ipcRenderer.invoke("aither-shell:vision-watch"),
  getShellState: () => ipcRenderer.invoke("aither-shell:get-state"),
  setLayout: (mode) => ipcRenderer.invoke("aither-shell:set-layout", String(mode || "")),
  setUiShell: (shellId) => ipcRenderer.invoke("aither-shell:set-ui-shell", String(shellId || "")),
  syncCloudShellPrefs: (patch = null) => ipcRenderer.invoke("aither-shell:sync-shell-prefs", patch),
  toggleZen: () => ipcRenderer.invoke("aither-shell:toggle-zen"),
  toggleLeftOverlay: () => ipcRenderer.invoke("aither-shell:toggle-left-overlay"),
  setLeftOverlay: (enabled) => ipcRenderer.invoke("aither-shell:set-left-overlay", Boolean(enabled)),
  onShellState: (cb) => {
    const fn = (_e, st) => cb(st);
    ipcRenderer.on("aither-shell:shell-state", fn);
    return () => ipcRenderer.removeListener("aither-shell:shell-state", fn);
  },
  getVirtualDesktops: (force = false) => ipcRenderer.invoke("aither-shell:virtual-desktops", Boolean(force)),
  switchDesktop: (index) => ipcRenderer.invoke("aither-shell:switch-desktop", Number(index) || 1),
  newDesktop: () => ipcRenderer.invoke("aither-shell:new-desktop"),
  onVirtualDesktopsChanged: (cb) => {
    const fn = (_e, data) => cb(data);
    ipcRenderer.on("aither-shell:virtual-desktops-changed", fn);
    return () => ipcRenderer.removeListener("aither-shell:virtual-desktops-changed", fn);
  },
  getWorkspaces: () => ipcRenderer.invoke("aither-shell:workspaces"),
  setWorkspace: (nameOrId) => ipcRenderer.invoke("aither-shell:set-workspace", String(nameOrId || "")),
  openWorkspaceMenu: () => ipcRenderer.invoke("aither-shell:workspace-menu"),
  closeWorkspaceMenu: () => ipcRenderer.send("aither-shell:workspace-menu-close"),
  openWorkspacePortal: (url) => ipcRenderer.send("aither-shell:workspace-open-portal", String(url || "")),
  onWorkspaceChanged: (cb) => ipcRenderer.on("aither-shell:workspace-changed", (_e, ws) => cb(ws)),
  getPulse: () => ipcRenderer.invoke("aither-shell:pulse"),
  getInbox: () => ipcRenderer.invoke("aither-shell:inbox"),
  answerCard: (id, key) => ipcRenderer.invoke("aither-shell:answer-card", { id: String(id || ""), key: String(key || "") }),
  getExpeditions: () => ipcRenderer.invoke("aither-shell:expeditions"),
  getExpeditionDetail: (id) => ipcRenderer.invoke("aither-shell:expedition-detail", String(id || "")),
  expeditionGateRespond: (gateId, approved, note = "") => ipcRenderer.invoke("aither-shell:expedition-gate", { gateId: String(gateId || ""), approved: Boolean(approved), note: String(note || "") }),
  expeditionSteer: (id, instruction) => ipcRenderer.invoke("aither-shell:expedition-steer", { id: String(id || ""), instruction: String(instruction || "") }),
  expeditionAction: (id, action) => ipcRenderer.invoke("aither-shell:expedition-action", { id: String(id || ""), action: String(action || "") }),
  getInstalledApps: () => ipcRenderer.invoke("aither-shell:installed-apps"),
  getInputState: () => ipcRenderer.invoke("aither-shell:input-state"),
  listWindows: () => ipcRenderer.invoke("aither-shell:list-windows"),
  focusWindow: (hwnd) => ipcRenderer.invoke("aither-shell:focus-window", String(hwnd || "")),
  closeWindow: (hwnd) => ipcRenderer.invoke("aither-shell:close-window", String(hwnd || "")),
  minimizeWindow: (hwnd) => ipcRenderer.invoke("aither-shell:minimize-window", String(hwnd || "")),
  maximizeWindow: (hwnd) => ipcRenderer.invoke("aither-shell:maximize-window", String(hwnd || "")),
  controlActiveWindow: (action, hwnd = "") => ipcRenderer.invoke("aither-shell:control-active-window", { action: String(action || ""), hwnd: String(hwnd || "") }),
  onWindowsChanged: (cb) => {
    const fn = (_e, wins) => cb(wins);
    ipcRenderer.on("aither-shell:windows-changed", fn);
    return () => ipcRenderer.removeListener("aither-shell:windows-changed", fn);
  },
  loadNotes: () => ipcRenderer.invoke("aither-shell:notes-load"),
  saveNotes: (text) => ipcRenderer.invoke("aither-shell:notes-save", String(text || "")),
  getRolodex: () => ipcRenderer.invoke("aither-shell:rolodex-get"),
  saveRolodex: (items) => ipcRenderer.invoke("aither-shell:rolodex-save", Array.isArray(items) ? items : []),
  getAvatarUrl: () => ipcRenderer.invoke("aither-shell:avatar-url"),
  getAvatarStageUrl: () => ipcRenderer.invoke("aither-shell:avatar-stage-url"),
  getHotbarManifest: () => ipcRenderer.invoke("aither-shell:hotbar-manifest"),
  getStratagems: () => ipcRenderer.invoke("aither-shell:stratagems"),
  deployStratagem: (id) => ipcRenderer.invoke("encasing:stratagem-deploy", String(id || "")),
  fixCard: (card, directive) => ipcRenderer.invoke("encasing:card-fix", { card: card || {}, directive: String(directive || "") }),
  onStratagemState: (cb) => ipcRenderer.on("aither-shell:stratagem-state", (_e, st) => cb(st)),
  getTheme: () => ipcRenderer.invoke("aither-shell:theme-get"),
  setTheme: (palette) => ipcRenderer.invoke("aither-shell:theme-set", palette || {}),
  onTheme: (cb) => ipcRenderer.on("aither-shell:theme", (_e, palette) => cb(palette)),
  onTab: (cb) => ipcRenderer.on("aither-shell:tab", (_e, tab) => cb(tab)),
  onDictateMode: (cb) => ipcRenderer.on("aither-shell:dictate-mode", (_e, mode) => cb(mode)),
  onBubble: (cb) => ipcRenderer.on("aither-shell:bubble", (_e, payload) => cb(payload)),
  onBubbleResolved: (cb) => ipcRenderer.on("aither-shell:bubble-resolved", (_e, info) => cb(info)),
  onOsd: (cb) => ipcRenderer.on("aither-shell:osd", (_e, payload) => cb(payload)),
  onHotbarLayer: (cb) => ipcRenderer.on("aither-shell:hotbar-layer", (_e, layer) => cb(layer)),
  getMeshStatus: () => ipcRenderer.invoke("aither-shell:mesh-status"),
  pingMeshPeer: (target) => ipcRenderer.invoke("aither-shell:mesh-ping", String(target || "")),
  runMeshAction: (action) => ipcRenderer.invoke("aither-shell:mesh-action", String(action || "")),
  onWinFxEvent: (cb) => ipcRenderer.on("aither-shell:winfx-event", (_e, ev) => cb(ev)),
  appWindowControl: (key, action) => ipcRenderer.invoke("aither-shell:app-window-ctl", { key: String(key || ""), action: String(action || "") }),
  mcSnapshot: () => ipcRenderer.invoke("aither-shell:mc-snapshot"),
  mcExec: (cmd) => ipcRenderer.invoke("aither-shell:mc-exec", String(cmd || "")),
  setMeshTarget: (target, posture = "") => ipcRenderer.invoke(
    "aither-shell:mc-exec",
    posture ? `mesh.target ${String(target || "")} ${String(posture)}` : `mesh.target ${String(target || "")}`,
  ),
  setWorkerLending: (opts = {}) => ipcRenderer.invoke(
    "aither-shell:mc-exec",
    `worker.set ${JSON.stringify(opts && typeof opts === "object" ? opts : {})}`,
  ),
  submitPairCode: (codeOrUrl = "") => ipcRenderer.invoke("aither-shell:mc-exec", `pair.code ${String(codeOrUrl || "")}`),
  setHearthConsent: (opts = {}) => ipcRenderer.invoke(
    "aither-shell:mc-exec",
    `hearth.consent ${JSON.stringify(opts && typeof opts === "object" ? opts : {})}`,
  ),
  getHarnessHealth: () => ipcRenderer.invoke("aither-shell:harness-health"),
  listHarnessSessions: () => ipcRenderer.invoke("aither-shell:harness-sessions"),
  listSwarms: () => ipcRenderer.invoke("aither-shell:harness-swarms"),
  spawnHarnessSession: (opts) => ipcRenderer.invoke("aither-shell:harness-spawn", opts || {}),
  steerHarnessSession: (sessionId, text, daemon = "") => ipcRenderer.invoke("aither-shell:harness-steer", { sessionId: String(sessionId || ""), text: String(text || ""), ...(daemon ? { daemon: String(daemon) } : {}) }),
  interruptHarnessSession: (sessionId, daemon = "") => ipcRenderer.invoke("aither-shell:harness-interrupt", { sessionId: String(sessionId || ""), ...(daemon ? { daemon: String(daemon) } : {}) }),
  pollHarnessEvents: (sessionId, since = 0, daemon = "") => ipcRenderer.invoke("aither-shell:harness-events", { sessionId: String(sessionId || ""), since: Number(since) || 0, ...(daemon ? { daemon: String(daemon) } : {}) }),
  tailHarnessSession: (transcriptPath, maxLines = 60) => ipcRenderer.invoke("aither-shell:harness-tail", { transcriptPath: String(transcriptPath || ""), maxLines: Number(maxLines) || 60 }),
  dispatchHarnessPrompt: (text, opts = {}) => ipcRenderer.invoke("aither-shell:harness-dispatch", { text: String(text || ""), ...(opts && typeof opts === "object" ? opts : {}) }),
  probeAwStack: () => ipcRenderer.invoke("aither-shell:aw-stack-probe"),
  runAwVerb: (verb, arg = "") => ipcRenderer.invoke("aither-shell:aw-verb", { verb: String(verb || ""), arg: String(arg || "") }),
  relayRequest: (route, opts = {}) => ipcRenderer.invoke("aither-shell:relay", {
    route: String(route || ""),
    method: String((opts && opts.method) || "GET").toUpperCase(),
    body: opts && opts.body !== undefined ? opts.body : undefined,
  }),
  getModelRoute: (opts = {}) => ipcRenderer.invoke("aither-shell:model-route-get", opts && typeof opts === "object" ? opts : {}),
  setModelRoute: (patch = {}) => ipcRenderer.invoke("aither-shell:model-route-set", patch && typeof patch === "object" ? patch : {}),
  getQuotaStatus: (opts = {}) => ipcRenderer.invoke("aither-shell:quota-status", opts && typeof opts === "object" ? opts : {}),
  getEdgeStatus: () => ipcRenderer.invoke("aither-shell:edge-status"),
  runEdgeTriage: (opts = {}) => ipcRenderer.invoke("aither-shell:edge-triage", opts && typeof opts === "object" ? opts : {}),
  getSwarmTelemetry: () => ipcRenderer.invoke("aither-shell:swarm-telemetry"),
  dispatchSwarm: (opts = {}) => ipcRenderer.invoke("aither-shell:swarm-dispatch", opts && typeof opts === "object" ? opts : {}),
  getWidgets: () => ipcRenderer.invoke("aither-shell:widgets-get"),
  undoWidget: () => ipcRenderer.invoke("aither-shell:widgets-undo"),
  onWidgetsChanged: (cb) => {
    const fn = (_e, items) => cb(items);
    ipcRenderer.on("aither-shell:widgets-changed", fn);
    return () => ipcRenderer.removeListener("aither-shell:widgets-changed", fn);
  },
});
