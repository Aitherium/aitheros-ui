(() => {
  "use strict";

  const RINGS = {
    aitheros: {
      id: "aitheros",
      ring: "DEV",
      slug: "aitherium",
      tenant_id: "tnt_aitherium",
      active: "Aitherium",
      activeBrand: "AitherOS · Dev",
      userLabel: "David",
      portal_url: "https://app.aitherium.com",
      defaultSurface: "mission-control",
      theme: {
        id: "obsidian",
        preset: "obsidian",
        name: "Aitherium Obsidian",
        bg_base: "#07080B",
        bg_surface: "#0C0E13",
        accent_primary: "#00E5FF",
        accent_secondary: "#8B5CF6",
      },
    },
    uprizeos: {
      id: "uprizeos",
      ring: "STAGING",
      slug: "uprizeos",
      tenant_id: "tnt_uprize",
      active: "UprizeOS",
      activeBrand: "UprizeOS · Staging",
      userLabel: "OccupySaaS",
      portal_url: "https://uprize.aitherium.com",
      defaultSurface: "beadspace",
      theme: {
        id: "uprizeos",
        preset: "uprizeos",
        name: "UprizeOS Emerald",
        bg_base: "#080A0C",
        bg_surface: "#141920",
        accent_primary: "#10B981",
        accent_secondary: "#F97316",
      },
    },
    gargbot: {
      id: "gargbot",
      ring: "PROD",
      slug: "gargbot",
      tenant_id: "tnt_garg",
      active: "GargBot",
      activeBrand: "GargBot · Prod",
      userLabel: "Garg Ops",
      portal_url: "https://garg.aitherium.com",
      defaultSurface: "gargbot",
      theme: {
        id: "gargbot",
        preset: "gargbot",
        name: "GargBot Slate+Gold",
        bg_base: "#0D1117",
        bg_surface: "#1C2230",
        accent_primary: "#F4B740",
        accent_secondary: "#3B82F6",
      },
    },
  };

  const SURFACES = {
    "mission-control": "./surfaces/encasing-shell-mission-control.html",
    beadspace: "./surfaces/aether-beadspace.html",
    gargbot: "./surfaces/gargbot-shell.html",
    mesh: "./surfaces/encasing-shell-mesh.html",
    bubble: "./surfaces/encasing-shell-bubble.html",
  };

  const AVATAR_SVG_DATA =
    "data:image/svg+xml;utf8," +
    encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 160">
        <defs>
          <radialGradient id="g" cx="50%" cy="42%" r="58%">
            <stop offset="0%" stop-color="#00E5FF" stop-opacity="0.38"/>
            <stop offset="55%" stop-color="#8B5CF6" stop-opacity="0.18"/>
            <stop offset="100%" stop-color="#07080B" stop-opacity="1"/>
          </radialGradient>
        </defs>
        <rect width="240" height="160" fill="url(#g)"/>
        <polygon points="120,24 176,126 64,126" fill="none" stroke="#00E5FF" stroke-width="4" stroke-linejoin="round"/>
        <circle cx="120" cy="92" r="20" fill="#00E5FF" fill-opacity="0.22" stroke="#00E5FF" stroke-width="2.5"/>
        <circle cx="120" cy="92" r="7" fill="#00E5FF"/>
        <text x="120" y="148" text-anchor="middle" fill="#94A3B8" font-family="monospace" font-size="10" letter-spacing="2">AITHER · SOVEREIGN</text>
      </svg>`,
    );

  const listeners = {
    theme: new Set(),
    workspace: new Set(),
    shellState: new Set(),
    vdesks: new Set(),
    windows: new Set(),
    telemetry: new Set(),
    tab: new Set(),
    hotbarLayer: new Set(),
    bubble: new Set(),
    bubbleResolved: new Set(),
    osd: new Set(),
    recording: new Set(),
    stratagem: new Set(),
    winfx: new Set(),
    radialState: new Set(),
  };

  function sub(bucket, cb) {
    if (typeof cb === "function") bucket.add(cb);
    return () => bucket.delete(cb);
  }
  function emit(bucket, payload) {
    for (const cb of bucket) {
      try {
        cb(payload);
      } catch {}
    }
  }

  let activeRingId = "aitheros";
  let activeSurfaceKey = "mission-control";
  let currentTheme = { ...RINGS.aitheros.theme };
  let ringSwitchGuardUntil = 0;
  let zenMode = false;
  let leftVisible = true;
  let rightVisible = true;
  let launcherOpen = false;
  let radialOpen = false;
  let activeDesktopIdx = 1; // 0-based (Desktop 2 active)
  let volumeLevel = 58;
  let muted = false;
  let notesText =
    "# AitherOS Encasing Shell\n\n• Rings: AitherOS (Dev) · UprizeOS (Staging) · GargBot (Prod)\n• Zero-rewrite real packages/awkit-shell/surfaces/*.html\n• PathScale Windows 11 MSVC stack: ekostd 0.2.19 · nagoya 0.1.30 · izumo 0.7.2 · chuzz 0.1.51\n";

  let desktops = [
    { index: 1, name: "Workspace 1 · Code" },
    { index: 2, name: "Workspace 2 · Ops" },
    { index: 3, name: "Workspace 3 · Media" },
    { index: 4, name: "Workspace 4 · Spatial" },
  ];

  let windowsList = [
    { hwnd: "0x1001", title: "Mission Control", process: "awnix-mission-control", active: true, minimized: false },
    { hwnd: "0x1002", title: "awcode", process: "awcode", active: false, minimized: false },
    { hwnd: "0x1003", title: "awsh", process: "foot", active: false, minimized: false },
    { hwnd: "0x1004", title: "Chuzz 0.1.51", process: "chuzz", active: false, minimized: false },
    { hwnd: "0x1005", title: "AitherStrata", process: "awnix-strata", active: false, minimized: false },
    { hwnd: "0x1006", title: "Iris Studio", process: "media-director", active: false, minimized: false },
    { hwnd: "0x1007", title: "BeadSpace", process: "uprizeos", active: false, minimized: false },
    { hwnd: "0x1008", title: "GargBot", process: "gargbot", active: false, minimized: false },
  ];

  let inboxCards = [
    {
      id: "d-sovereign-route",
      title: "Keep Fusion policy pinned to sovereign ($0 local)",
      summary: "Route builds across RTX 5090 (aitherzeal-35b) + DGX Spark (100.64.0.1:8124) with zero cloud egress.",
      agent: "aither-router",
      priority: "high",
      status: "open",
      options: [
        { key: "approve", label: "Pin sovereign ($0)" },
        { key: "defer", label: "Defer" },
      ],
    },
    {
      id: "d-ring-promote",
      title: "Promote UprizeOS staging ring to GargBot prod canary?",
      summary: "All 5 PathScale Windows MSVC ports landed upstream; awkit-shell parity 57/57 green.",
      agent: "atlas",
      priority: "normal",
      status: "open",
      options: [
        { key: "approve", label: "Stage Canary" },
        { key: "hold", label: "Hold" },
      ],
    },
  ];

  let rolodexItems = [
    { id: "mission-control", title: "Mission Control", subtitle: "Fleet Ops, GPUs & Ring Switcher (:9446)", deck: "Ops", cmd: "app.cmdctr", favorite: true },
    { id: "uprizeos-beadspace", title: "UprizeOS BeadSpace", subtitle: "Spatial Agent Swarm Canvas (Staging Ring)", deck: "Ops", cmd: "app.aether-beadspace", favorite: true },
    { id: "gargbot", title: "GargBot Prod Shell", subtitle: "Slate+Gold Enterprise Appliance (Prod Ring)", deck: "Ops", cmd: "app.gargbot", favorite: true },
    { id: "aithermesh", title: "AitherMesh & Network", subtitle: "Headscale WireGuard Fleet & Latency Probes", deck: "Ops", cmd: "app.mesh", favorite: true },
    { id: "awcode", title: "awcode IDE", subtitle: "Native GPUI Workbench (Brick #100)", deck: "Create", cmd: "terminal.open", favorite: true },
    { id: "chuzz", title: "Chuzz Native Browser", subtitle: "Blitz + Vello + WebGPU (v0.1.51 Win/Linux)", deck: "Ops", cmd: "app.cmdctr", favorite: true },
    { id: "aitherstrata", title: "AitherStrata Files", subtitle: "Mesh Storage & Sovereign Buckets (:9445)", deck: "Ops", cmd: "files.open", favorite: false },
    { id: "iris-studio", title: "Iris & Eusyra Studio", subtitle: "Chatterbox-Turbo Voice & Video Desk (:8786)", deck: "Create", cmd: "app.mediaforge", favorite: false },
  ];

  let cachedHotbarManifest = null;
  let cachedStratagems = null;

  async function loadJson(path) {
    try {
      const r = await fetch(path);
      if (r.ok) return await r.json();
    } catch {}
    return null;
  }

  function applyRootTheme(pal) {
    currentTheme = { ...currentTheme, ...(pal || {}) };
    const root = document.documentElement;
    if (currentTheme.bg_base) root.style.setProperty("--bg-base", currentTheme.bg_base);
    if (currentTheme.bg_surface) root.style.setProperty("--bg-surface", currentTheme.bg_surface);
    if (currentTheme.accent_primary) root.style.setProperty("--accent-primary", currentTheme.accent_primary);
    if (currentTheme.accent_secondary) root.style.setProperty("--accent-secondary", currentTheme.accent_secondary);
    emit(listeners.theme, currentTheme);
  }

  function getWorkspacePayload() {
    const r = RINGS[activeRingId] || RINGS.aitheros;
    return {
      active: r.active,
      activeBrand: r.activeBrand,
      slug: r.slug,
      tenant_id: r.tenant_id,
      userLabel: r.userLabel,
      detected: r.active,
      workspaces: Object.values(RINGS).map((x) => ({
        id: x.id,
        slug: x.slug,
        name: x.active,
        brand: x.activeBrand,
        tenant_id: x.tenant_id,
        ring: x.ring,
        accent: x.theme.accent_primary,
      })),
    };
  }

  function syncLayoutDom() {
    const body = document.body;
    if (!body) return;
    body.classList.toggle("zen-mode", zenMode);
    body.classList.toggle("hide-left", !leftVisible || zenMode);
    body.classList.toggle("hide-right", !rightVisible || zenMode);

    const launcherWrap = document.getElementById("launcherOverlay");
    const radialWrap = document.getElementById("radialOverlay");
    if (launcherWrap) launcherWrap.classList.toggle("open", launcherOpen);
    if (radialWrap) radialWrap.classList.toggle("open", radialOpen);

    document.querySelectorAll("[data-ring-btn]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-ring-btn") === activeRingId);
    });
    document.querySelectorAll("[data-surface-btn]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-surface-btn") === activeSurfaceKey);
    });
    const zenBtn = document.getElementById("hostZenBtn");
    if (zenBtn) zenBtn.classList.toggle("active", zenMode);
    const leftBtn = document.getElementById("hostLeftBtn");
    if (leftBtn) leftBtn.classList.toggle("active", leftVisible && !zenMode);
    const rightBtn = document.getElementById("hostRightBtn");
    if (rightBtn) rightBtn.classList.toggle("active", rightVisible && !zenMode);
  }

  function setCenterSurface(key) {
    if (!SURFACES[key]) return;
    activeSurfaceKey = key;
    const frame = document.getElementById("frameCenter");
    if (frame && frame.getAttribute("data-surface") !== key) {
      frame.setAttribute("data-surface", key);
      frame.src = SURFACES[key];
      frame.addEventListener(
        "load",
        () => {
          emit(listeners.theme, currentTheme);
          emit(listeners.workspace, getWorkspacePayload());
        },
        { once: true },
      );
    }
    syncLayoutDom();
  }

  function switchRing(ringId) {
    const key = String(ringId || "").toLowerCase();
    const resolved =
      key.includes("garg")
        ? "gargbot"
        : key.includes("uprize") || key.includes("occupy")
          ? "uprizeos"
          : "aitheros";
    activeRingId = resolved;
    ringSwitchGuardUntil = Date.now() + 900;
    const ring = RINGS[resolved];
    applyRootTheme(ring.theme);
    setCenterSurface(ring.defaultSurface);
    emit(listeners.workspace, getWorkspacePayload());
    syncLayoutDom();
    showToast(`Switched ring -> ${ring.activeBrand} (${ring.ring})`);
    return getWorkspacePayload();
  }

  function showToast(msg) {
    const el = document.getElementById("hostToast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.remove("show"), 2600);
  }

  function getShellStatePayload() {
    return {
      zen: zenMode,
      layoutMode: zenMode ? "zen" : "command",
      leftOverlay: leftVisible,
      rightOverlay: rightVisible,
      ring: activeRingId,
      surface: activeSurfaceKey,
    };
  }

  function handleRunCommand(cmd, arg) {
    const c = String(cmd || "").trim();
    if (!c) return;
    if (c === "launcher.open" || c === "rolodex.open") {
      radialOpen = false;
      launcherOpen = !launcherOpen;
      syncLayoutDom();
      return;
    }
    if (c === "radial.toggle" || c === "radial.open" || c.includes("radial")) {
      launcherOpen = false;
      radialOpen = !radialOpen;
      syncLayoutDom();
      return;
    }
    if (c === "gargbot.show" || c === "app.gargbot") {
      switchRing("gargbot");
      return;
    }
    if (c === "gargbot.hide") {
      if (Date.now() < ringSwitchGuardUntil || activeRingId !== "gargbot") return;
      switchRing("aitheros");
      return;
    }
    if (c === "app.aether-beadspace" || c.includes("uprize")) {
      switchRing("uprizeos");
      return;
    }
    if (c === "app.mesh" || c === "app.network-settings") {
      setCenterSurface("mesh");
      return;
    }
    if (c === "app.cmdctr" || c === "app.pulse" || c === "shell.system") {
      setCenterSurface("mission-control");
      return;
    }
    if (c === "chat.open" || c === "shell.sidecar" || c === "inbox.open" || c === "note.new") {
      rightVisible = true;
      zenMode = false;
      syncLayoutDom();
      const tab = c === "inbox.open" ? "inbox" : c === "note.new" ? "notes" : "chat";
      emit(listeners.tab, tab);
      return;
    }
    if (c === "shell.layout-toggle" || c === "shell.toggle") {
      zenMode = !zenMode;
      emit(listeners.shellState, getShellStatePayload());
      syncLayoutDom();
      return;
    }
    if (c === "shell.minimize-left" || c === "shell.autohide-left") {
      leftVisible = !leftVisible;
      emit(listeners.shellState, getShellStatePayload());
      syncLayoutDom();
      return;
    }
    if (c === "settings.open" || c === "shell.model-posture") {
      rightVisible = true;
      zenMode = false;
      syncLayoutDom();
      emit(listeners.tab, "system");
      return;
    }
    if (c.startsWith("fusion.preset:")) {
      showToast(`Fusion policy -> ${c.split(":")[1]} ($0 local)`);
      return;
    }
    showToast(`Executed: ${c}${arg ? ` (${String(arg)})` : ""}`);
  }

  const shellHost = {
    run: (cmd, arg) => handleRunCommand(cmd, arg),
    openUrl: (url) => {
      if (url && /^https?:\/\//i.test(String(url))) window.open(String(url), "_blank", "noopener,noreferrer");
    },
    openExternal: (url) => {
      if (url && /^https?:\/\//i.test(String(url))) window.open(String(url), "_blank", "noopener,noreferrer");
    },
    close: () => {
      launcherOpen = false;
      radialOpen = false;
      syncLayoutDom();
    },
    ask: async (prompt) => {
      const q = String(prompt || "").trim();
      const ring = RINGS[activeRingId];
      return {
        ok: true,
        model: "aitherzeal-35b (sovereign)",
        reply: `[${ring.activeBrand}] Local bridge preview — received "${q}". On awnix0 / Windows awdesk this routes directly to 127.0.0.1:10001/chat (RTX 5090 :8126 + DGX Spark 100.64.0.1:8124).`,
      };
    },
    getTheme: async () => currentTheme,
    setTheme: async (pal) => {
      if (Date.now() < ringSwitchGuardUntil && activeRingId === "uprizeos" && pal?.preset === "obsidian") {
        return currentTheme;
      }
      applyRootTheme(pal);
      return currentTheme;
    },
    onTheme: (cb) => sub(listeners.theme, cb),
    getWorkspaces: async () => getWorkspacePayload(),
    setWorkspace: async (nameOrId) => switchRing(nameOrId),
    openWorkspaceMenu: async () => {
      const order = ["aitheros", "uprizeos", "gargbot"];
      const next = order[(order.indexOf(activeRingId) + 1) % order.length];
      return switchRing(next);
    },
    onWorkspaceChanged: (cb) => sub(listeners.workspace, cb),
    getShellState: async () => getShellStatePayload(),
    setLayout: async (mode) => {
      zenMode = String(mode).toLowerCase() === "zen";
      const st = getShellStatePayload();
      emit(listeners.shellState, st);
      syncLayoutDom();
      return st;
    },
    toggleZen: async () => {
      zenMode = !zenMode;
      const st = getShellStatePayload();
      emit(listeners.shellState, st);
      syncLayoutDom();
      return st;
    },
    toggleLeftOverlay: async () => {
      leftVisible = !leftVisible;
      const st = getShellStatePayload();
      emit(listeners.shellState, st);
      syncLayoutDom();
      return st;
    },
    setLeftOverlay: async (enabled) => {
      leftVisible = Boolean(enabled);
      const st = getShellStatePayload();
      emit(listeners.shellState, st);
      syncLayoutDom();
      return st;
    },
    onShellState: (cb) => sub(listeners.shellState, cb),
    getVirtualDesktops: async () => ({ desktops, activeIndex: activeDesktopIdx }),
    switchDesktop: async (index) => {
      const idx = Math.max(0, Math.min(desktops.length - 1, (Number(index) || 1) - 1));
      activeDesktopIdx = idx;
      const payload = { desktops, activeIndex: activeDesktopIdx };
      emit(listeners.vdesks, payload);
      return payload;
    },
    newDesktop: async () => {
      const n = desktops.length + 1;
      desktops = [...desktops, { index: n, name: `Workspace ${n}` }];
      activeDesktopIdx = n - 1;
      const payload = { desktops, activeIndex: activeDesktopIdx };
      emit(listeners.vdesks, payload);
      return payload;
    },
    onVirtualDesktopsChanged: (cb) => sub(listeners.vdesks, cb),
    listWindows: async () => windowsList,
    focusWindow: async (hwnd) => {
      windowsList = windowsList.map((w) => ({ ...w, active: w.hwnd === hwnd, minimized: w.hwnd === hwnd ? false : w.minimized }));
      emit(listeners.windows, windowsList);
      return { ok: true };
    },
    minimizeWindow: async (hwnd) => {
      windowsList = windowsList.map((w) => (w.hwnd === hwnd ? { ...w, minimized: true, active: false } : w));
      emit(listeners.windows, windowsList);
      return { ok: true };
    },
    maximizeWindow: async () => ({ ok: true }),
    closeWindow: async (hwnd) => {
      windowsList = windowsList.filter((w) => w.hwnd !== hwnd);
      emit(listeners.windows, windowsList);
      return { ok: true };
    },
    controlActiveWindow: async () => ({ ok: true }),
    onWindowsChanged: (cb) => sub(listeners.windows, cb),
    getTelemetry: async () => ({
      hostname: "awnix0 · rtx5070",
      platform: "linux / win11",
      cpuPct: 18,
      ramPct: 25,
      memPct: 25,
      ramUsedGb: 16.2,
      ramTotalGb: 64.0,
      gpuName: "RTX 5090 + DGX Spark",
      gpuTemp: 53,
      gpuTempC: 53,
      vramUsed: 20.4,
      vramTotal: 32.0,
      vramUsedGb: 20.4,
      vramTotalGb: 32.0,
      batteryPct: 94,
      charging: true,
      online: true,
    }),
    onTelemetry: (cb) => sub(listeners.telemetry, cb),
    getVolume: async () => ({ ok: true, volume: volumeLevel, muted }),
    getRecordingState: async () => ({ recording: false }),
    stopRecording: async () => ({ recording: false }),
    onRecordingState: (cb) => sub(listeners.recording, cb),
    getInputState: async () => ({ mic: "ready", voice: "chatterbox:aither", vision: "ondemand" }),
    openUserHub: async () => {
      rightVisible = true;
      syncLayoutDom();
      emit(listeners.tab, "system");
      return { ok: true };
    },
    getPulse: async () => ({
      ok: true,
      healthy: 61,
      total: 62,
      label: "61/62",
      summary: "61/62",
      servicesUp: 61,
      servicesTotal: 62,
      fleet: [
        { name: "DESKTOP-EG38V5F (RTX 5090)", status: "online", model: "aitherzeal-35b" },
        { name: "dgx-spark (100.64.0.1)", status: "online", model: "qwen4-35b-q4-dgx" },
        { name: "awnix0 (100.64.0.3)", status: "online", model: "awnix shell v21" },
      ],
    }),
    getInbox: async () => inboxCards.filter((c) => c.status === "open"),
    answerCard: async (id, key) => {
      inboxCards = inboxCards.map((c) => (c.id === id ? { ...c, status: "answered", answer: key } : c));
      showToast(`Decision ${id} -> ${key}`);
      emit(listeners.bubbleResolved, { id, key });
      return { ok: true };
    },
    fixCard: async (card, directive) => {
      showToast(`Fix dispatched for ${card?.id || "card"}: ${directive}`);
      return { ok: true };
    },
    getExpeditions: async () => [
      { id: "exp-shell", title: "AitherOS Encasing Shell + PathScale Blitz", status: "running", progress: 96 },
      { id: "exp-chuzz", title: "Windows 11 MSVC Chuzz 0.1.51 Upstream", status: "completed", progress: 100 },
    ],
    getInstalledApps: async () => [
      { name: "awcode", sub: "Native GPUI IDE", cmd: "terminal.open" },
      { name: "Chuzz 0.1.51", sub: "PathScale Blitz Browser", cmd: "app.cmdctr" },
      { name: "AitherStrata", sub: "Mesh File Manager", cmd: "files.open" },
      { name: "GargBot Prod", sub: "Slate+Gold Enterprise Ring", cmd: "app.gargbot" },
      { name: "UprizeOS BeadSpace", sub: "Spatial Swarm Ring", cmd: "app.aether-beadspace" },
    ],
    getRolodex: async () => ({ version: 21, synced: true, items: rolodexItems }),
    saveRolodex: async (items) => {
      if (Array.isArray(items)) rolodexItems = items;
      return { ok: true, items: rolodexItems };
    },
    loadNotes: async () => notesText,
    saveNotes: async (t) => {
      notesText = String(t || "");
      return { ok: true };
    },
    getAvatarUrl: async () => AVATAR_SVG_DATA,
    getAvatarStageUrl: async () => "",
    getHotbarManifest: async () => {
      if (!cachedHotbarManifest) cachedHotbarManifest = await loadJson("./tokens/hotbar-manifest.json");
      return cachedHotbarManifest;
    },
    getStratagems: async () => {
      if (!cachedStratagems) cachedStratagems = await loadJson("./tokens/stratagems.json");
      return cachedStratagems || [];
    },
    deployStratagem: async (id) => {
      showToast(`Stratagem deployed: ${id}`);
      return { ok: true };
    },
    onStratagemState: (cb) => sub(listeners.stratagem, cb),
    onTab: (cb) => sub(listeners.tab, cb),
    onBubble: (cb) => sub(listeners.bubble, cb),
    onBubbleResolved: (cb) => sub(listeners.bubbleResolved, cb),
    onOsd: (cb) => sub(listeners.osd, cb),
    onHotbarLayer: (cb) => sub(listeners.hotbarLayer, cb),
    onWinFxEvent: (cb) => sub(listeners.winfx, cb),
    getMeshStatus: async () => {
      const r = RINGS[activeRingId];
      return {
        workspace: r.active,
        tenant_id: r.tenant_id,
        host: "awnix0 (100.64.0.3)",
        mesh: {
          connected: true,
          controlUrl: "https://hs.aitherium.com",
          selfIp: "100.64.0.3",
          peers: [
            { name: "dgx-spark", ip: "100.64.0.1", online: true, rttMs: 0.8, role: "GB10 121GB Inference" },
            { name: "desktop-eg38v5f", ip: "100.64.0.2", online: true, rttMs: 0.6, role: "RTX 5090 Fleet Host" },
            { name: "awnix0", ip: "100.64.0.3", online: true, rttMs: 0.1, role: "Onyx Zero Laptop" },
          ],
        },
        interfaces: [
          { name: "tailscale0", state: "UP", ip: "100.64.0.3/32", type: "WireGuard Mesh" },
          { name: "enp4s0", state: "UP", ip: "192.168.1.42/24", type: "2.5GbE Wired" },
        ],
      };
    },
    pingMeshPeer: async (target) => ({ ok: true, target, rttMs: 0.8 }),
    runMeshAction: async (action) => {
      showToast(`Mesh action: ${action}`);
      return { ok: true };
    },
    mcSnapshot: async () => {
      const r = RINGS[activeRingId];
      const openDecisions = inboxCards.filter((c) => c.status === "open");
      return {
        ring: r.ring,
        workspace: r.activeBrand,
        gpuName: "RTX 5090 + DGX Spark",
        gpuTemp: 53,
        vramUsed: 20.4,
        vramTotal: 32.0,
        posture: "sovereign ($0)",
        servicesUp: 61,
        servicesTotal: 62,
        pulseSummary: "61 / 62",
        alertsCount: 0,
        decisions: openDecisions,
        inboxCount: openDecisions.length,
        edgeUp: 3,
        edgeTotal: 3,
        expeditions: [
          { id: "exp-shell", title: "AitherOS / UprizeOS / GargBot Encasing Shell", status: "running" },
          { id: "exp-chuzz", title: "PathScale Windows 11 MSVC Stack", status: "running" },
        ],
        meshConnected: true,
        meshPeersOnline: 3,
        meshPeersTotal: 3,
        activeModel: "aitherzeal-35b",
        fusionPreset: "sovereign",
      };
    },
    mcExec: async (cmd) => {
      handleRunCommand(cmd);
      return { ok: true, output: `ok: ${cmd}` };
    },
    getHarnessHealth: async () => ({
      ok: true,
      sessions: 3,
      harnesses_installed: ["aither", "awdk", "claude", "codex", "antigravity"],
    }),
    listHarnessSessions: async () => ({
      sessions: [
        { id: "ses-aither", harness: "aither", title: "Aither Prime · Sovereign", status: "running", model: "aitherzeal-35b" },
        { id: "ses-awcode", harness: "awdk", title: "awcode GPUI Build", status: "idle", model: "qwen4-35b-q4-dgx" },
      ],
    }),
    listSwarms: async () => ({
      swarms: [{ id: "sw-ui", title: "AitherOS / UprizeOS / GargBot Shell", status: "active", workers: 4 }],
    }),
    spawnHarnessSession: async () => ({ ok: true }),
    steerHarnessSession: async () => ({ ok: true }),
    interruptHarnessSession: async () => ({ ok: true }),
    pollHarnessEvents: async () => ({ events: [] }),
    tailHarnessSession: async () => ({ lines: [] }),
    dispatchHarnessPrompt: async (text) => ({ ok: true, reply: `Dispatched: ${text}` }),
    probeAwStack: async () => ({
      ok: true,
      bricks: [
        { name: "awrouter :8150", ok: true, detail: "sovereign ($0)" },
        { name: "awsh :8362", ok: true, detail: "agy-swap-rs ready" },
        { name: "chuzz 0.1.51", ok: true, detail: "Win11 MSVC + Blitz" },
        { name: "izumo 0.7.2", ok: true, detail: "dual-runtime shell" },
      ],
    }),
    runAwVerb: async (verb) => ({ ok: true, output: `aw ${verb}: ok` }),
  };

  const radialHost = {
    run: (cmd) => {
      radialOpen = false;
      syncLayoutDom();
      handleRunCommand(cmd);
    },
    close: () => {
      radialOpen = false;
      syncLayoutDom();
    },
    onState: (cb) => sub(listeners.radialState, cb),
    getTheme: async () => currentTheme,
    onTheme: (cb) => sub(listeners.theme, cb),
  };

  window.__aitherShellHost = shellHost;
  window.__aitherRadialHost = radialHost;
  window.__aitherHostKey = (key) => {
    if (key === "Escape") {
      launcherOpen = false;
      radialOpen = false;
      syncLayoutDom();
    } else if (key === "F9") {
      launcherOpen = false;
      radialOpen = !radialOpen;
      syncLayoutDom();
    } else if (key === "F10") {
      radialOpen = false;
      launcherOpen = !launcherOpen;
      syncLayoutDom();
    }
  };

  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" || ev.key === "F9" || ev.key === "F10") {
      if (ev.key !== "Escape") ev.preventDefault();
      window.__aitherHostKey(ev.key);
    }
  });

  window.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-ring-btn]").forEach((btn) => {
      btn.addEventListener("click", () => switchRing(btn.getAttribute("data-ring-btn")));
    });
    document.querySelectorAll("[data-surface-btn]").forEach((btn) => {
      btn.addEventListener("click", () => setCenterSurface(btn.getAttribute("data-surface-btn")));
    });
    document.getElementById("hostLauncherBtn")?.addEventListener("click", () => {
      radialOpen = false;
      launcherOpen = !launcherOpen;
      syncLayoutDom();
    });
    document.getElementById("hostRadialBtn")?.addEventListener("click", () => {
      launcherOpen = false;
      radialOpen = !radialOpen;
      syncLayoutDom();
    });
    document.getElementById("hostZenBtn")?.addEventListener("click", () => {
      void shellHost.toggleZen();
    });
    document.getElementById("hostLeftBtn")?.addEventListener("click", () => {
      void shellHost.toggleLeftOverlay();
    });
    document.getElementById("hostRightBtn")?.addEventListener("click", () => {
      rightVisible = !rightVisible;
      syncLayoutDom();
    });
    document.getElementById("launcherOverlay")?.addEventListener("click", (ev) => {
      if (ev.target === ev.currentTarget) {
        launcherOpen = false;
        syncLayoutDom();
      }
    });
    document.getElementById("radialOverlay")?.addEventListener("click", (ev) => {
      if (ev.target === ev.currentTarget) {
        radialOpen = false;
        syncLayoutDom();
      }
    });

    // Honor ?ring=aitheros|uprizeos|gargbot
    const params = new URLSearchParams(window.location.search);
    const reqRing = params.get("ring");
    if (reqRing) {
      switchRing(reqRing);
    } else {
      applyRootTheme(RINGS.aitheros.theme);
      syncLayoutDom();
    }

    // Re-push active theme/workspace as each real surface iframe finishes loading
    ["frameTopbar", "frameLeft", "frameCenter", "frameRight", "frameHotbar", "frameLauncher", "frameRadial"].forEach(
      (id) => {
        document.getElementById(id)?.addEventListener("load", () => {
          emit(listeners.theme, currentTheme);
          emit(listeners.workspace, getWorkspacePayload());
          emit(listeners.shellState, getShellStatePayload());
        });
      },
    );
  });
})();
