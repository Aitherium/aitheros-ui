/* AitherOS Flagship First-Boot OOBE — Safe DOM WebKitGTK Frontend */
"use strict";

(() => {
  const STAGES = [
    { id: 0, short: "Welcome", title: "Welcome" },
    { id: 1, short: "OS Tier", title: "Choose Your OS" },
    { id: 2, short: "Account", title: "Local Account" },
    { id: 3, short: "Cloud", title: "Aitherium Account" },
    { id: 4, short: "AI & Voice", title: "AI, Voice & Privacy" },
    { id: 5, short: "Tour", title: "Interactive Tour" },
    { id: 6, short: "Launch", title: "Welcome Home" },
  ];

  const AVATAR_SWATCHES = [
    { id: "amber", label: "Hearth Amber", bg: "linear-gradient(135deg, #f5a642, #ffcf5c)" },
    { id: "blue", label: "Obsidian Blue", bg: "linear-gradient(135deg, #38bdf8, #60a5fa)" },
    { id: "emerald", label: "Sovereign Emerald", bg: "linear-gradient(135deg, #34d399, #38bdf8)" },
    { id: "gold", label: "Cluster Gold", bg: "linear-gradient(135deg, #e8b04a, #ffd479)" },
    { id: "coral", label: "Warm Coral", bg: "linear-gradient(135deg, #fb7185, #f5a642)" },
    { id: "violet", label: "Soft Indigo", bg: "linear-gradient(135deg, #a78bfa, #38bdf8)" },
  ];

  const ROLE_CARDS = [
    { id: "personal", title: "Personal & Everyday", desc: "Calm daily notes, browsing, family tools, and simple local assistance." },
    { id: "engineering", title: "Engineering & Code", desc: "Local coding models, terminal shortcuts, and developer workflows." },
    { id: "operations", title: "Operations & Business", desc: "Planning, CRM, briefings, and structured team productivity." },
    { id: "creative", title: "Creative & Media", desc: "Design, audio/video creation, 3D rendering, and inspiration." },
  ];

  const VOICE_STYLES = [
    { id: "proactive", title: "Proactive Hands-Free", desc: "Wake word ready with smart context and spoken decision cards." },
    { id: "ondemand", title: "On-Demand", desc: "Quiet until you press Super+A, click the orb, or ask aloud." },
    { id: "quiet", title: "Quiet", desc: "Voice alerts muted — use typing, launcher, and Mission Control." },
  ];

  const VISION_LEVELS = [
    { id: "off", title: "Off", desc: "Camera and screen context completely disabled." },
    { id: "ondemand", title: "On-Demand", desc: "Only looks when you explicitly ask." },
    { id: "screen", title: "Screen Only", desc: "Helpful screen awareness; camera always stays off." },
    { id: "full", title: "Full", desc: "Both screen and camera context enabled." },
  ];

  const TOUR_CARDS = [
    {
      id: "action_bar",
      title: "Universal Action Bar",
      kbd: "Super + Space",
      desc: "Find apps, jump between workspaces, search files, and run instant AI actions from one bar.",
      cta: "Try Action Bar",
    },
    {
      id: "voice_ask",
      title: "Talk to Your OS",
      kbd: "Super + A",
      desc: "Ask your local AI aloud or open Mission Control with full tools, memory, and local models.",
      cta: "Try Voice & Agent",
    },
    {
      id: "omni_menus",
      title: "Top Bar Omni Menus",
      kbd: "Top Bar",
      desc: "Audio & Senses, System & Fleet, and Device & Power organized cleanly in three top-bar menus.",
      cta: "Try Omni Menus",
    },
    {
      id: "key_guide",
      title: "Keyboard & Touchpad Guide",
      kbd: "Super + ?",
      desc: "Explore every shortcut and multi-touch touchpad gesture (3-finger swipe, pinch, and more).",
      cta: "Open Key Guide",
    },
  ];

  const STARTER_PROMPTS = [
    "Introduce yourself in 2 friendly sentences",
    "What can you help me do 100% offline?",
    "Give me 2 quick tips for getting started",
  ];

  const tokenMeta = document.querySelector('meta[name="oobe-token"]');
  const startStepMeta = document.querySelector('meta[name="oobe-start-step"]');
  const OOBE_TOKEN = tokenMeta ? String(tokenMeta.getAttribute("content") || "") : "";
  const INITIAL_STEP = clampStep(Number(startStepMeta ? startStepMeta.getAttribute("content") : 0));

  const STAGE_IDS = ["welcome", "os_tier", "account", "cloud", "ai_voice", "tour", "launch"];

  const state = {
    step: INITIAL_STEP,
    navDir: "forward",
    visited: new Set([INITIAL_STEP]),
    completedSteps: new Set(),
    onboardingState: null,
    lastFocusedBeforeModal: null,
    brand: {
      brand: "AitherOS",
      agent_name: "Aither",
      tagline: "Local-First AI Operating System",
      is_garg: false,
      is_pure_homeos: false,
      standalone: true,
    },
    edition: {
      present: false,
      is_pure_homeos: false,
      edition: "",
      os_tier: "",
      ui_shell: "",
      label: "",
      upgradable: true,
      upgrade_targets: ["aitheros", "uprizeos", "fairies"],
    },
    isPureHomeOS: false,
    homeosOtherTiersOpen: false,
    system: {
      username: "user",
      hostname: "workstation",
      timezone: "UTC",
      timezones: ["UTC"],
    },
    tiers: [],
    bootProfiles: [],
    stack: {
      model_up: false,
      model_name: "Local Model",
      agent_up: false,
      net_connected: false,
      net_name: "Offline",
      mesh_ip: "",
      signed_in: false,
      email: "",
      username: "",
      voice_enrolled: false,
      voice_samples: 0,
      mic_muted: false,
      mic_vol_pct: null,
      has_sample_wav: false,
      inference: {
        recommended: "local_cpu",
        hardware: { ram_gb: 0, gpu_vendor: "none", gpu_name: "CPU Only", vram_mb: 0 },
        options: [],
        byok_providers: [],
      },
    },
    // User selections
    startingMode: "hearth",
    modeTouched: false,
    layoutMode: "command",
    layoutTouched: false,
    bootProfile: "desktop",
    drawerOpen: false,
    displayName: "User",
    avatarAccent: "amber",
    role: "personal",
    timezone: "UTC",
    accountPath: "local", // "local" | "create" | "link" | "join-org"
    orgEnrollment: null, // { enrolled, org, org_name, internal_domain, server_url, zeroauthy_oidc_url, ca_cert_path, gpo_path, gpo }
    orgJoinCode: "",
    orgServerUrl: "http://127.0.0.1:47940",
    orgBusy: false,
    orgFeedback: { kind: "", text: "" },
    inferenceMode: "local_cpu",
    byokProvider: "neon",
    agentMode: "ondemand",
    visionLevel: "ondemand",
    // Transient UI states (passwords are never persisted in JS beyond active form inputs)
    introSpeaking: false,
    introCaption: "",
    pwStatus: { kind: "", text: "" },
    pwBusy: false,
    deviceFlow: null, // { flow_id, user_code, verification_uri, verification_uri_complete, expires_at_ms, interval, status, error }
    devicePollTimer: null,
    deviceCountdownTimer: null,
    deviceBusy: false,
    aiPrompt: STARTER_PROMPTS[0],
    aiReply: "",
    aiReplyKind: "",
    aiBusy: false,
    byokFeedback: { kind: "", text: "" },
    voiceBusy: false,
    voiceMode: "",
    voicePct: 0,
    voiceCountdownText: "",
    voiceFeedback: { kind: "", text: "" },
    voiceTickTimer: null,
    triedTours: new Set(),
    tourMessages: {},
    finishing: false,
  };

  function clampStep(n) {
    const num = Number.isFinite(n) ? Math.trunc(n) : 0;
    return Math.max(0, Math.min(STAGES.length - 1, num));
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [key, val] of Object.entries(props)) {
        if (val === undefined || val === null || val === false) continue;
        if (key === "className") {
          node.className = String(val);
        } else if (key === "text") {
          node.textContent = String(val);
        } else if (key === "style" && typeof val === "object") {
          for (const [sk, sv] of Object.entries(val)) {
            if (sk.startsWith("--")) {
              node.style.setProperty(sk, String(sv));
            } else {
              node.style[sk] = String(sv);
            }
          }
        } else if (key === "dataset" && typeof val === "object") {
          for (const [dk, dv] of Object.entries(val)) {
            node.dataset[dk] = String(dv);
          }
        } else if (key.startsWith("on") && typeof val === "function") {
          node.addEventListener(key.slice(2).toLowerCase(), val);
        } else if (key === "disabled" || key === "checked" || key === "selected") {
          node[key] = Boolean(val);
        } else if (key === "value") {
          node.value = String(val);
        } else {
          node.setAttribute(key, String(val));
        }
      }
    }
    for (const child of children.flat()) {
      if (child === undefined || child === null || child === false) continue;
      if (typeof child === "string" || typeof child === "number") {
        node.appendChild(document.createTextNode(String(child)));
      } else {
        node.appendChild(child);
      }
    }
    return node;
  }

  async function api(path, opts = {}) {
    const method = opts.method || "GET";
    const headers = {
      "X-Oobe-Token": OOBE_TOKEN,
      Accept: "application/json",
    };
    let body;
    if (opts.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, { method, headers, body, cache: "no-store" });
    let data = {};
    try {
      data = await resp.json();
    } catch (_e) {
      data = { ok: false, error: `HTTP ${resp.status}` };
    }
    if (!resp.ok && data.ok === undefined) {
      data.ok = false;
    }
    return data;
  }

  let toastTimer = null;
  function showToast(text, isErr = false) {
    const t = document.getElementById("dock-toast");
    if (!t) return;
    t.textContent = text;
    t.classList.toggle("err", Boolean(isErr));
    if (toastTimer) clearTimeout(toastTimer);
    if (text) {
      toastTimer = setTimeout(() => {
        t.textContent = "";
        t.classList.remove("err");
      }, 4200);
    }
  }

  function getActiveTierObj() {
    return (
      state.tiers.find((t) => t.id === state.startingMode) ||
      state.tiers[0] || {
        id: "hearth",
        os_tier: "homeos",
        name: "HomeOS",
        badge: "Tier 1 · Default",
        glyph: "✿",
        accent: "#f5a642",
        accent_rgb: "245, 166, 66",
        cta: "Enter HomeOS →",
        tagline: "Calm, warm, zero-jargon family & personal desktop",
        highlights: [],
      }
    );
  }

  function applyThemeFromTier(tierId) {
    const id = tierId || state.startingMode || "hearth";
    document.body.dataset.tier = id;
    document.body.dataset.tenant = state.brand.is_garg ? "partner" : "aitheros";
    document.body.dataset.edition = state.isPureHomeOS ? "homeos" : "standard";
    const tier = state.tiers.find((t) => t.id === id) || getActiveTierObj();
    const glyphEl = document.getElementById("topbar-glyph");
    const brandEl = document.getElementById("topbar-brand");
    const subEl = document.getElementById("topbar-tier-pill");
    if (glyphEl) glyphEl.textContent = tier.glyph || "◈";
    if (brandEl) {
      brandEl.textContent = state.isPureHomeOS && id === "hearth" ? "HomeOS" : (state.brand.brand || "AitherOS");
    }
    if (subEl) {
      subEl.textContent = state.isPureHomeOS && id === "hearth"
        ? "Hearth · Family Setup"
        : `${tier.name} · First-Boot Setup`;
    }
  }

  function initialsForName(name) {
    const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "A";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  function evaluatePasswordStrength(pw) {
    const s = String(pw || "");
    if (!s) return { score: 0, label: "Optional" };
    let pts = 0;
    if (s.length >= 6) pts += 1;
    if (s.length >= 10) pts += 1;
    if (/[a-z]/.test(s) && /[A-Z]/.test(s)) pts += 1;
    if (/\d/.test(s)) pts += 1;
    if (/[^A-Za-z0-9]/.test(s)) pts += 1;
    if (s.length < 6 || pts <= 1) return { score: 1, label: "Weak" };
    if (pts === 2) return { score: 2, label: "Fair" };
    if (pts === 3 || pts === 4) return { score: 3, label: "Strong" };
    return { score: 4, label: "Great" };
  }

  function formatHardwareBadge(compact = false) {
    const hw = (state.stack.inference && state.stack.inference.hardware) || {};
    const ram = Number(hw.ram_gb || 0);
    let gpuName = String(hw.gpu_name || "CPU Only");
    const vramMb = Number(hw.vram_mb || 0);
    const ramStr = ram > 0 ? `${Math.round(ram)} GB RAM` : "";
    if (hw.gpu_vendor && hw.gpu_vendor !== "none") {
      if (compact) {
        gpuName = gpuName
          .replace(/^NVIDIA\s+GeForce\s+/i, "")
          .replace(/^AMD\s+Radeon\s+/i, "Radeon ")
          .replace(/\s+Laptop\s+GPU$/i, "")
          .trim();
      }
      const vramStr = vramMb >= 1024 ? ` · ${(vramMb / 1024).toFixed(0)} GB VRAM` : "";
      return [gpuName + vramStr, ramStr].filter(Boolean).join(" · ");
    }
    return ["CPU Ready (Bonsai-2 4B)", ramStr].filter(Boolean).join(" · ");
  }

  function stopDeviceTimers() {
    if (state.devicePollTimer) {
      clearInterval(state.devicePollTimer);
      state.devicePollTimer = null;
    }
    if (state.deviceCountdownTimer) {
      clearInterval(state.deviceCountdownTimer);
      state.deviceCountdownTimer = null;
    }
  }

  function renderStepper() {
    const nav = document.getElementById("oobe-stepper");
    if (nav) {
      clearNode(nav);
      for (const st of STAGES) {
        const isActive = st.id === state.step;
        const isDone = st.id < state.step;
        const btn = el(
          "button",
          {
            type: "button",
            className: `step-item${isActive ? " is-active" : ""}${isDone ? " is-done" : ""}`,
            title: `${st.id + 1}. ${st.title}`,
            "aria-current": isActive ? "step" : null,
            onClick: () => goToStep(st.id),
          },
          el("span", { className: "step-dot", text: isDone ? "✓" : String(st.id + 1) }),
          el("span", { className: "step-label", text: st.short })
        );
        nav.appendChild(btn);
      }
    }
    const progFill = document.getElementById("oobe-progress-fill");
    if (progFill) {
      const pct = Math.round(((state.step + 1) / STAGES.length) * 100);
      progFill.style.width = `${pct}%`;
    }
  }

  function renderDock() {
    const backBtn = document.getElementById("btn-back");
    const nextBtn = document.getElementById("btn-next");
    if (backBtn) {
      backBtn.classList.toggle("hidden", state.step === 0);
      backBtn.disabled = state.finishing;
    }
    if (nextBtn) {
      const isFinal = state.step === STAGES.length - 1;
      nextBtn.classList.toggle("hidden", isFinal);
      if (!isFinal) {
        nextBtn.textContent = state.step === 0 ? "Get Started →" : "Continue →";
        nextBtn.className = "btn btn-primary";
      }
      nextBtn.disabled = state.finishing;
    }
  }

  function syncOnboardingProgress(extra = {}) {
    try {
      void api("/api/onboarding-state", {
        method: "POST",
        body: {
          completed_steps: Array.from(state.completedSteps),
          preferred_tier: state.startingMode || "hearth",
          server_configured: Boolean(state.orgEnrollment && state.orgEnrollment.enrolled),
          source: "awnix-oobe",
          ...extra,
        },
      });
    } catch (_e) {
      // non-blocking best-effort sync
    }
  }

  function goToStep(nextIdx) {
    const target = clampStep(nextIdx);
    const prev = state.step;
    if (target > prev && STAGE_IDS[prev]) {
      state.completedSteps.add(STAGE_IDS[prev]);
      syncOnboardingProgress();
    }
    state.navDir = target < prev ? "backward" : "forward";
    state.step = target;
    state.visited.add(target);
    applyThemeFromTier(state.startingMode);
    render();
    if (target === 0 || target === 3 || target === 4) {
      refreshLiveStatus(true);
    }
  }

  async function refreshLiveStatus(rerender = true) {
    try {
      const res = await api("/api/status");
      if (res && res.ok && res.stack) {
        state.stack = res.stack;
        if (res.org_enrollment && res.org_enrollment.enrolled) {
          state.orgEnrollment = res.org_enrollment;
        }
        if (state.stack.signed_in && state.accountPath === "local") {
          state.accountPath = "link";
        }
        const activeTag = document.activeElement ? document.activeElement.tagName : "";
        const editingField = activeTag === "INPUT" || activeTag === "TEXTAREA" || activeTag === "SELECT";
        if (rerender && !editingField && !state.voiceBusy) render();
      }
    } catch (_e) {
      // Offline / transient ignore
    }
  }

  // ===== STAGE 0: ARRIVAL & OS INTRODUCTION =====
  function renderStage0() {
    const tier = getActiveTierObj();
    const agent = state.brand.agent_name || "Aither";
    const pureHome = Boolean(state.isPureHomeOS);
    const headline = pureHome ? "Welcome to HomeOS" : `Welcome to ${state.brand.brand || "AitherOS"}`;

    const orb = el(
      "div",
      { className: `orb-wrap${state.introSpeaking ? " is-speaking" : ""}` },
      el("div", { className: "orb-halo" }),
      el("div", { className: "orb-ring" }),
      el("div", { className: "orb-ring orb-ring-inner" }),
      el("div", { className: "orb-core", text: pureHome ? "✿" : (tier.glyph || "◈") })
    );

    const eq = el(
      "span",
      { className: "eq-bars", "aria-hidden": "true" },
      el("span", { className: "eq-bar" }),
      el("span", { className: "eq-bar" }),
      el("span", { className: "eq-bar" }),
      el("span", { className: "eq-bar" }),
      el("span", { className: "eq-bar" })
    );

    const speakBtn = el(
      "button",
      {
        type: "button",
        className: `btn btn-speak-intro${state.introSpeaking ? " is-speaking" : ""}`,
        onClick: handleSpeakIntro,
      },
      eq,
      el("span", { text: state.introSpeaking ? `${agent} is speaking…` : `Hear ${agent} Introduce Itself` })
    );

    const voiceBlock = el("div", { className: "intro-voice-row" }, speakBtn);
    if (state.introCaption) {
      voiceBlock.appendChild(el("div", { className: "intro-caption", text: state.introCaption }));
    }

    const pillars = pureHome
      ? el(
          "div",
          { className: "pillars-grid" },
          el(
            "div",
            { className: "pillar-card" },
            el("div", { className: "pillar-icon", text: "✿" }),
            el("div", { className: "pillar-title", text: "Hearth Family Desktop" }),
            el("div", {
              className: "pillar-body",
              text: "Warm, uncluttered everyday spaces for family notes, recipes, reading, mail, and home life.",
            })
          ),
          el(
            "div",
            { className: "pillar-card" },
            el("div", { className: "pillar-icon", text: "✦" }),
            el("div", { className: "pillar-title", text: "Local AitherSearch · $0 Private" }),
            el("div", {
              className: "pillar-body",
              text: "Search your files, notes, and helpful answers right on this PC with zero subscriptions or tracking.",
            })
          ),
          el(
            "div",
            { className: "pillar-card" },
            el("div", { className: "pillar-icon", text: "◈" }),
            el("div", { className: "pillar-title", text: "Grows With You Anytime" }),
            el("div", {
              className: "pillar-body",
              text: "Enjoy pure HomeOS today — unlock AitherOS, UprizeOS, or FAIRIES in-place from Settings anytime.",
            })
          )
        )
      : el(
          "div",
          { className: "pillars-grid" },
          el(
            "div",
            { className: "pillar-card" },
            el("div", { className: "pillar-icon", text: "✦" }),
            el("div", { className: "pillar-title", text: "Private On-Device AI · $0 Offline" }),
            el("div", {
              className: "pillar-body",
              text: "Runs directly on your computer with zero cloud dependency, zero subscriptions, and complete privacy.",
            })
          ),
          el(
            "div",
            { className: "pillar-card" },
            el("div", { className: "pillar-icon", text: "◎" }),
            el("div", { className: "pillar-title", text: "Voice & Context Control" }),
            el("div", {
              className: "pillar-body",
              text: "Speak naturally, launch apps, and automate tasks with privacy-first voice and screen permissions.",
            })
          ),
          el(
            "div",
            { className: "pillar-card" },
            el("div", { className: "pillar-icon", text: "◈" }),
            el("div", { className: "pillar-title", text: "4 Seamless OS Tiers" }),
            el("div", {
              className: "pillar-body",
              text: "Start calm in HomeOS or grow seamlessly into AitherOS, UprizeOS, or FAIRIES Cluster OS anytime.",
            })
          )
        );

    const netOk = Boolean(state.stack.net_connected);
    const wifiPill = el(
      "button",
      {
        type: "button",
        className: `status-pill ${netOk ? "ok" : "warn"} essential-chip-btn`,
        onClick: openWifiModal,
      },
      el("span", { className: "dot" }),
      el("span", { text: netOk ? `Wi-Fi · ${state.stack.net_name}` : "Offline · Connect Wi-Fi" })
    );

    const essentials = el(
      "div",
      { className: "essentials-bar" },
      el(
        "div",
        { className: "essentials-pills" },
        el("span", {
          className: "essential-chip",
          title: formatHardwareBadge(false),
          text: `⚙ ${formatHardwareBadge(true)}`,
        }),
        el(
          "button",
          {
            type: "button",
            className: "essential-chip essential-chip-btn",
            title: "Change timezone in Local Account",
            onClick: () => goToStep(2),
          },
          `◷ ${state.timezone}`
        )
      ),
      el(
        "div",
        { className: "essentials-pills" },
        wifiPill,
        el("button", { type: "button", className: "btn btn-secondary btn-sm", text: "Wi-Fi Networks…", onClick: openWifiModal })
      )
    );

    return el(
      "section",
      { className: "stage-panel hero-stage" },
      orb,
      el("h1", { className: "hero-title", text: headline }),
      el("p", {
        className: "hero-subtitle",
        text: pureHome
          ? "Your calm, private family desktop with Hearth and local AitherSearch. Take two minutes to make this PC feel right at home."
          : "Your calm, private, AI-native operating system. Take two minutes to make this computer truly yours.",
      }),
      voiceBlock,
      pillars,
      essentials
    );
  }

  async function handleSpeakIntro() {
    if (state.introSpeaking) return;
    state.introSpeaking = true;
    state.introCaption = `Introducing ${state.brand.brand || "AitherOS"}…`;
    render();
    try {
      const res = await api("/api/speak-intro", { method: "POST", body: {} });
      state.introCaption = res.text || `Welcome to ${state.brand.brand || "AitherOS"}.`;
      if (!res.spoken) {
        showToast("Spoken intro ready in captions (local voice engine standby)");
      }
    } catch (_e) {
      state.introCaption = `Welcome to ${state.brand.brand || "AitherOS"} — private on-device AI built for your computer.`;
    }
    setTimeout(() => {
      state.introSpeaking = false;
      if (state.step === 0) render();
    }, 3600);
  }

  // ===== STAGE 1: CHOOSE YOUR OS EXPERIENCE (4 CANONICAL TIERS OR PURE HOMEOS EDITION) =====
  function renderStage1() {
    const grid = el("div", { className: "tier-grid" });
    for (const tier of state.tiers) {
      const selected = state.startingMode === tier.id;
      const pricing = tier.pricing || {};
      const isFree = tier.id === "hearth" || Boolean(pricing.free_forever);
      const priceLabel = isFree
        ? "$0 Free Forever"
        : (pricing.summary || `${pricing.monthly_label || ""} · ${pricing.outright_label || ""}`.replace(/^ · | · $/g, ""));
      const bullets = el("ul", { className: "tier-bullets" });
      for (const h of tier.highlights || []) {
        bullets.appendChild(el("li", null, el("span", { className: "tier-bullet-dot" }), el("span", { text: h })));
      }
      const card = el(
        "button",
        {
          type: "button",
          className: `tier-card${selected ? " is-selected" : ""}`,
          dataset: { tierId: tier.id },
          style: {
            "--card-accent": tier.accent,
            "--card-accent-rgb": tier.accent_rgb,
          },
          onMouseenter: () => applyThemeFromTier(tier.id),
          onMouseleave: () => applyThemeFromTier(state.startingMode),
          onClick: () => {
            state.startingMode = tier.id;
            state.modeTouched = true;
            applyThemeFromTier(tier.id);
            render();
          },
        },
        el(
          "div",
          { className: "tier-card-top" },
          el(
            "div",
            { className: "tier-title-wrap" },
            el("span", { className: "tier-icon", text: tier.glyph }),
            el("span", { className: "tier-name", text: tier.name })
          ),
          el("span", { className: "tier-badge", text: selected ? `✓ ${tier.badge}` : tier.badge })
        ),
        priceLabel
          ? el("div", {
              className: `tier-price-pill${isFree ? " is-free" : ""}`,
              text: priceLabel,
            })
          : null,
        el("p", { className: "tier-desc", text: tier.tagline }),
        bullets
      );
      grid.appendChild(card);
    }

    if (state.isPureHomeOS) {
      const homeCard = el(
        "div",
        { className: "homeos-edition-card", id: "homeos-pure-edition-card" },
        el(
          "div",
          { className: "homeos-edition-head" },
          el(
            "div",
            { className: "homeos-edition-title" },
            el("span", { text: "✿" }),
            el("span", { text: "HomeOS · Hearth" })
          ),
          el(
            "div",
            { className: "homeos-head-pills" },
            el("span", { className: "homeos-free-pill", text: "$0 Free Forever" }),
            el("span", { className: "status-pill ok", text: "✓ Ready for Family & Home" })
          )
        ),
        el("p", {
          className: "stage-subtitle",
          text: "Everything is set up for calm everyday living: Hearth desktop, private local AitherSearch ($0), and family-safe defaults — with zero developer or enterprise clutter.",
        }),
        el(
          "div",
          { className: "homeos-edition-pills" },
          el(
            "div",
            { className: "homeos-edition-pill" },
            el("div", { className: "homeos-edition-pill-title", text: "Hearth Spaces" }),
            el("div", { className: "homeos-edition-pill-desc", text: "Notes, mail, recipes, calendar, reading & media in one calm place." })
          ),
          el(
            "div",
            { className: "homeos-edition-pill" },
            el("div", { className: "homeos-edition-pill-title", text: "Local AitherSearch" }),
            el("div", { className: "homeos-edition-pill-desc", text: "Fast on-device answers & file search with 100% privacy." })
          ),
          el(
            "div",
            { className: "homeos-edition-pill" },
            el("div", { className: "homeos-edition-pill-title", text: "Family Profile" }),
            el("div", { className: "homeos-edition-pill-desc", text: "Gentle plain-English helper and clean automatic updates." })
          )
        )
      );

      const upgradeNote = el(
        "div",
        { className: "homeos-upgrade-note", id: "homeos-upgrade-note" },
        el(
          "div",
          { className: "homeos-upgrade-copy" },
          el("span", {
            text: "Want coding tools, business suites, or GPU clusters later? You can seamlessly unlock AitherOS, UprizeOS, or FAIRIES anytime from Hearth Settings — with zero reinstall.",
          }),
          el("span", {
            className: "homeos-pricing-meta",
            text: "Source-available HomeOS is $0 Free Forever. Monthly (30-day grace) or Outright: AitherOS $29/mo · $249 outright · UprizeOS $99/mo · $999 outright (unlimited seats/node) · FAIRIES $499/mo · $2,999 outright · 100% step-up credit · Zero bricking.",
          })
        ),
        el("button", {
          type: "button",
          className: "btn btn-ghost btn-sm",
          text: state.homeosOtherTiersOpen ? "Hide other editions" : "Preview other editions",
          onClick: () => {
            state.homeosOtherTiersOpen = !state.homeosOtherTiersOpen;
            render();
          },
        })
      );

      return el(
        "section",
        { className: "stage-panel" },
        el(
          "div",
          { className: "stage-header" },
          el("span", { className: "stage-eyebrow", text: "STEP 2 OF 7 · HOMEOS EDITION · $0 FREE FOREVER" }),
          el("h1", { className: "stage-title", text: "Your HomeOS Desktop" }),
          el("p", {
            className: "stage-subtitle",
            text: "This PC is running Pure HomeOS — serene, private, $0 Free Forever, and ready out of the box.",
          })
        ),
        homeCard,
        upgradeNote,
        state.homeosOtherTiersOpen ? grid : null
      );
    }

    const drawer = el("div", { className: "drawer" });
    drawer.appendChild(
      el(
        "button",
        {
          type: "button",
          className: "drawer-toggle",
          "aria-expanded": String(state.drawerOpen),
          onClick: () => {
            state.drawerOpen = !state.drawerOpen;
            render();
          },
        },
        el("span", { text: "Customize layout & services (Desktop Layout · Boot Profile)" }),
        el("span", { text: state.drawerOpen ? "▴ Hide" : "▾ Expand" })
      )
    );

    if (state.drawerOpen) {
      const layoutRow = el("div", { className: "grid-2" });
      for (const lm of [
        { id: "command", title: "Command Cockpit", desc: "Left rail + quick hotbar for rapid multitasking." },
        { id: "zen", title: "Zen Mode", desc: "Clean fullscreen canvas with top bar only." },
      ]) {
        layoutRow.appendChild(
          el(
            "button",
            {
              type: "button",
              className: `select-card${state.layoutMode === lm.id ? " is-selected" : ""}`,
              onClick: () => {
                state.layoutMode = lm.id;
                state.layoutTouched = true;
                render();
              },
            },
            el("div", { className: "select-card-title", text: lm.title }),
            el("div", { className: "select-card-desc", text: lm.desc })
          )
        );
      }

      const bootRow = el("div", { className: "grid-3" });
      for (const bp of state.bootProfiles) {
        bootRow.appendChild(
          el(
            "button",
            {
              type: "button",
              className: `select-card${state.bootProfile === bp.id ? " is-selected" : ""}`,
              onClick: () => {
                state.bootProfile = bp.id;
                state.modeTouched = true;
                render();
              },
            },
            el("div", { className: "select-card-title", text: bp.label }),
            el("div", { className: "select-card-desc", text: bp.desc })
          )
        );
      }

      drawer.appendChild(
        el(
          "div",
          { className: "drawer-body" },
          el("div", { className: "card-kicker", text: "DESKTOP LAYOUT" }),
          layoutRow,
          el("div", { className: "card-kicker", text: "BOOT PROFILE (LEAN DESKTOP DEFAULT · OPT-IN SERVICES)" }),
          bootRow
        )
      );
    }

    return el(
      "section",
      { className: "stage-panel" },
      el(
        "div",
        { className: "stage-header" },
        el("span", { className: "stage-eyebrow", text: "STEP 2 OF 7 · OS EXPERIENCE" }),
        el("h1", { className: "stage-title", text: "Choose Your OS Experience" }),
        el("p", {
          className: "stage-subtitle",
          text: "Hover or click a tier to preview its atmosphere. You can switch between all four tiers anytime from the top bar.",
        })
      ),
      grid,
      drawer
    );
  }

  // ===== STAGE 2: YOUR LOCAL COMPUTER ACCOUNT =====
  function renderStage2() {
    const activeSwatch = AVATAR_SWATCHES.find((s) => s.id === state.avatarAccent) || AVATAR_SWATCHES[0];
    const avatarBadge = el("div", {
      className: "avatar-badge",
      id: "live-avatar-badge",
      style: { background: activeSwatch.bg },
      text: initialsForName(state.displayName),
    });

    const swatchRow = el("div", { className: "swatch-row", role: "radiogroup", "aria-label": "Avatar accent tint" });
    for (const sw of AVATAR_SWATCHES) {
      swatchRow.appendChild(
        el("button", {
          type: "button",
          className: `swatch-btn${state.avatarAccent === sw.id ? " is-selected" : ""}`,
          title: sw.label,
          "aria-label": sw.label,
          style: { background: sw.bg },
          onClick: () => {
            state.avatarAccent = sw.id;
            render();
          },
        })
      );
    }

    const nameInput = el("input", {
      type: "text",
      className: "field-input",
      id: "input-display-name",
      value: state.displayName,
      placeholder: "Your name",
      onInput: (e) => {
        state.displayName = e.target.value;
        const badge = document.getElementById("live-avatar-badge");
        if (badge) badge.textContent = initialsForName(state.displayName);
      },
    });

    const tzSelect = el("select", {
      className: "field-select",
      id: "select-timezone",
      onChange: async (e) => {
        state.timezone = e.target.value;
        const res = await api("/api/timezone", { method: "POST", body: { timezone: state.timezone } });
        if (res.ok) {
          showToast(res.message || `Timezone set to ${state.timezone}`);
        }
      },
    });
    const tzList = Array.from(new Set([state.timezone, ...(state.system.timezones || [])])).filter(Boolean);
    for (const tz of tzList) {
      tzSelect.appendChild(el("option", { value: tz, text: tz, selected: tz === state.timezone }));
    }

    const identityCard = el(
      "div",
      { className: "glass-card" },
      el(
        "div",
        { className: "identity-top" },
        el("div", { className: "avatar-column" }, avatarBadge, swatchRow),
        el(
          "div",
          { className: "fields-grid" },
          el("div", { className: "field-group" }, el("label", { className: "field-label", for: "input-display-name", text: "Display Name" }), nameInput),
          el("div", { className: "field-group" }, el("label", { className: "field-label", for: "select-timezone", text: "Timezone" }), tzSelect),
          el(
            "div",
            { className: "host-pills", style: { gridColumn: "1 / -1" } },
            el("span", { className: "mono-pill", text: `Local user: @${state.system.username}` }),
            el("span", { className: "mono-pill", text: `Computer: ${state.system.hostname}` })
          )
        )
      )
    );

    const roleGrid = el("div", { className: "grid-2" });
    for (const rc of ROLE_CARDS) {
      roleGrid.appendChild(
        el(
          "button",
          {
            type: "button",
            className: `select-card${state.role === rc.id ? " is-selected" : ""}`,
            onClick: () => {
              state.role = rc.id;
              render();
            },
          },
          el("div", { className: "select-card-title", text: rc.title }),
          el("div", { className: "select-card-desc", text: rc.desc })
        )
      );
    }

    // Inline Set/Update Login Password card (PAM, zero terminal popup)
    const pwCurInput = el("input", {
      type: "password",
      className: "field-input",
      id: "pw-current",
      autocomplete: "current-password",
      placeholder: "Current password",
    });
    const pwNewInput = el("input", {
      type: "password",
      className: "field-input",
      id: "pw-new",
      autocomplete: "new-password",
      placeholder: "New password (min 6 chars)",
    });
    const pwCfmInput = el("input", {
      type: "password",
      className: "field-input",
      id: "pw-confirm",
      autocomplete: "new-password",
      placeholder: "Confirm new password",
    });

    const segs = [0, 1, 2, 3].map(() => el("span", { className: "strength-seg" }));
    const strengthLbl = el("span", { className: "strength-label", text: "Optional" });
    const matchLbl = el("span", { className: "match-label" });
    const pwFeedback = el("div", {
      className: `inline-feedback ${state.pwStatus.kind || ""}`,
      text: state.pwStatus.text || "",
    });

    function updatePwMeters() {
      const nv = pwNewInput.value;
      const cv = pwCfmInput.value;
      const st = evaluatePasswordStrength(nv);
      segs.forEach((seg, idx) => {
        seg.className = "strength-seg" + (idx < st.score ? ` lvl-${st.score}` : "");
      });
      strengthLbl.textContent = nv ? `Strength: ${st.label}` : "Optional";
      if (!cv) {
        matchLbl.textContent = "";
        matchLbl.className = "match-label";
      } else if (nv === cv) {
        matchLbl.textContent = "Passwords match ✓";
        matchLbl.className = "match-label ok";
      } else {
        matchLbl.textContent = "Passwords do not match";
        matchLbl.className = "match-label bad";
      }
    }
    pwNewInput.addEventListener("input", updatePwMeters);
    pwCfmInput.addEventListener("input", updatePwMeters);

    function wrapPw(inputEl) {
      const toggleBtn = el("button", {
        type: "button",
        className: "pw-toggle",
        text: "Show",
        onClick: () => {
          const showing = inputEl.type === "text";
          inputEl.type = showing ? "password" : "text";
          toggleBtn.textContent = showing ? "Show" : "Hide";
        },
      });
      return el("div", { className: "pw-input-wrap" }, inputEl, toggleBtn);
    }

    const pwBtn = el("button", {
      type: "button",
      className: "btn btn-secondary btn-sm",
      disabled: state.pwBusy,
      text: state.pwBusy ? "Updating…" : "Update Login Password",
      onClick: async () => {
        const curV = pwCurInput.value;
        const newV = pwNewInput.value;
        const cfmV = pwCfmInput.value;
        if (!curV) {
          pwFeedback.className = "inline-feedback err";
          pwFeedback.textContent = "Enter your current login password first.";
          return;
        }
        if (newV.length < 6) {
          pwFeedback.className = "inline-feedback err";
          pwFeedback.textContent = "New password must be at least 6 characters.";
          return;
        }
        if (newV !== cfmV) {
          pwFeedback.className = "inline-feedback err";
          pwFeedback.textContent = "New passwords do not match.";
          return;
        }
        pwBtn.disabled = true;
        pwBtn.textContent = "Updating via PAM…";
        pwFeedback.className = "inline-feedback";
        pwFeedback.textContent = "Verifying and hashing locally with Linux PAM…";
        try {
          const res = await api("/api/password", {
            method: "POST",
            body: { current_password: curV, new_password: newV },
          });
          pwCurInput.value = "";
          pwNewInput.value = "";
          pwCfmInput.value = "";
          updatePwMeters();
          state.pwStatus = { kind: res.ok ? "ok" : "err", text: res.message || (res.ok ? "Login password updated." : "Password update failed.") };
          pwFeedback.className = `inline-feedback ${state.pwStatus.kind}`;
          pwFeedback.textContent = state.pwStatus.text;
          if (res.ok) showToast("Login password updated");
        } catch (_e) {
          pwFeedback.className = "inline-feedback err";
          pwFeedback.textContent = "Could not reach local password helper.";
        } finally {
          pwBtn.disabled = false;
          pwBtn.textContent = "Update Login Password";
        }
      },
    });

    const pwCard = el(
      "div",
      { className: "glass-card" },
      el(
        "div",
        { className: "card-head-row" },
        el("span", { className: "card-kicker", text: "SET / UPDATE LOGIN PASSWORD (OPTIONAL)" }),
        pwBtn
      ),
      el("div", { className: "pw-grid" }, wrapPw(pwCurInput), wrapPw(pwNewInput), wrapPw(pwCfmInput)),
      el(
        "div",
        { className: "pw-meter-row" },
        el("div", { className: "strength-wrap" }, el("div", { className: "strength-bars" }, ...segs), strengthLbl),
        matchLbl
      ),
      pwFeedback,
      el("div", {
        className: "reassure-note",
        text: "🔒 Your password is hashed locally by Linux PAM and never leaves this computer.",
      })
    );

    return el(
      "section",
      { className: "stage-panel" },
      el(
        "div",
        { className: "stage-header" },
        el("span", { className: "stage-eyebrow", text: "STEP 3 OF 7 · LOCAL COMPUTER ACCOUNT" }),
        el("h1", { className: "stage-title", text: "Your Local Computer Account" }),
        el("p", {
          className: "stage-subtitle",
          text: "Personalize your profile, choose how you use this computer, and optionally update your local Linux login password.",
        })
      ),
      identityCard,
      el("div", { className: "card-kicker", text: "PRIMARY FOCUS" }),
      roleGrid,
      pwCard
    );
  }

  // ===== STAGE 3: OPTIONAL AITHERIUM ACCOUNT (3 CLEAR PATHS, NATIVE RFC 8628) =====
  function renderStage3() {
    const panel = el(
      "section",
      { className: "stage-panel" },
      el(
        "div",
        { className: "stage-header" },
        el("span", { className: "stage-eyebrow", text: "STEP 4 OF 7 · OPTIONAL CLOUD LINK" }),
        el("h1", { className: "stage-title", text: "Optional Aitherium Account" }),
        el("p", {
          className: "stage-subtitle",
          text: "No account is required. Stay 100% local and offline, create a free account, or link this computer right here.",
        })
      )
    );

    if (state.stack.signed_in) {
      const who = state.stack.email || state.stack.username || "Active Aitherium account";
      panel.appendChild(
        el(
          "div",
          { className: "linked-banner" },
          el(
            "div",
            null,
            el("span", { className: "status-pill ok" }, el("span", { className: "dot" }), "Linked to Aitherium"),
            el("div", { style: { marginTop: "6px", fontWeight: "700", fontSize: "14.5px" }, text: who }),
            el("div", {
              style: { fontSize: "12px", color: "var(--muted)" },
              text: "Credentials are stored securely in ~/.aither/auth.json (0600).",
            })
          ),
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            text: "Sign Out / Switch Account",
            onClick: handleSignOut,
          })
        )
      );
    }

    const pathStack = el("div", { className: "path-stack", role: "radiogroup", "aria-label": "Account setup options" });
    const isOffline = !state.stack.net_connected;

    function buildOfflineHint() {
      return el(
        "div",
        { className: "offline-banner", style: { marginLeft: "26px", width: "auto" } },
        el("span", { text: "You're currently offline — connect Wi-Fi to continue online, or stay 100% Local anytime." }),
        el(
          "div",
          { className: "btn-row" },
          el("button", { type: "button", className: "btn btn-secondary btn-sm", text: "Connect Wi-Fi…", onClick: openWifiModal }),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            text: "Stay 100% Local",
            onClick: () => {
              cancelDeviceFlow(false);
              state.accountPath = "local";
              render();
            },
          })
        )
      );
    }

    function pathHeadKeyHandler(action) {
      return (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          action();
        }
      };
    }

    // Path 1: 100% Local Default
    const p1Sel = state.accountPath === "local" && !state.stack.signed_in;
    const selectLocalPath = () => {
      cancelDeviceFlow(false);
      state.accountPath = "local";
      render();
    };
    pathStack.appendChild(
      el(
        "div",
        { className: `path-card${p1Sel ? " is-selected" : ""}` },
        el(
          "div",
          {
            className: "path-head",
            role: "radio",
            tabindex: "0",
            "aria-checked": String(p1Sel),
            onClick: selectLocalPath,
            onKeydown: pathHeadKeyHandler(selectLocalPath),
          },
          el(
            "div",
            null,
            el(
              "div",
              { className: "path-title-row" },
              el("span", { className: "path-radio" }, el("span", { className: "path-radio-dot" })),
              el("span", { className: "path-title", text: "Stay 100% Local — No Account Needed" })
            ),
            el("p", {
              className: "path-desc",
              text: "Zero login, zero telemetry, works completely offline. Everything stays privately on this computer — link anytime later.",
            })
          ),
          el("span", { className: "status-pill ok", text: "Sovereign Default" })
        )
      )
    );

    // Path 2: Create a Free Aitherium Account
    const p2Sel = state.accountPath === "create";
    const selectCreatePath = () => {
      state.accountPath = "create";
      render();
    };
    const p2Card = el(
      "div",
      { className: `path-card${p2Sel ? " is-selected" : ""}` },
      el(
        "div",
        {
          className: "path-head",
          role: "radio",
          tabindex: "0",
          "aria-checked": String(p2Sel),
          onClick: selectCreatePath,
          onKeydown: pathHeadKeyHandler(selectCreatePath),
        },
        el(
          "div",
          null,
          el(
            "div",
            { className: "path-title-row" },
            el("span", { className: "path-radio" }, el("span", { className: "path-radio-dot" })),
            el("span", { className: "path-title", text: "Create a Free Aitherium Account" })
          ),
          el("p", {
            className: "path-desc",
            text: "Optional free account that unlocks sync, encrypted mesh, and verified packs when you want them.",
          })
        ),
        el("span", { className: "status-pill", text: "Free · Optional" })
      )
    );

    if (p2Sel) {
      if (isOffline) p2Card.appendChild(buildOfflineHint());
      p2Card.appendChild(
        el(
          "div",
          { className: "unlock-grid" },
          el("div", { className: "unlock-item", text: "↻ Cross-Device Settings Sync — Keep workspaces aligned" }),
          el("div", { className: "unlock-item", text: "⬡ Private AitherMesh — Encrypted peer-to-peer devices" }),
          el("div", { className: "unlock-item", text: "✓ Verified Packs & Store — Signed themes & skills" }),
          el("div", { className: "unlock-item", text: "⚡ Optional Cloud Burst — Extra GPU capacity on demand" })
        )
      );
      p2Card.appendChild(
        el(
          "div",
          { className: "btn-row", style: { marginLeft: "26px" } },
          el("button", {
            type: "button",
            className: "btn btn-accent-soft btn-sm",
            text: "Create Free Account in Browser →",
            onClick: async () => {
              const res = await api("/api/auth/open-register", { method: "POST", body: {} });
              showToast(res.ok ? "Opened registration page in your browser" : res.error || "Could not open browser", !res.ok);
            },
          })
        )
      );
      p2Card.appendChild(
        el(
          "div",
          { className: "step2-callout" },
          el("span", { text: "Step 2: Once verified in your browser, link this computer with a one-time pairing code." }),
          el("button", {
            type: "button",
            className: "btn btn-secondary btn-sm",
            text: "Link This Computer →",
            onClick: () => {
              state.accountPath = "link";
              startDeviceFlow();
            },
          })
        )
      );
    }
    pathStack.appendChild(p2Card);

    // Path 3: Sign In & Link This Computer (Native RFC 8628 Device Flow)
    const p3Sel = state.accountPath === "link" || state.stack.signed_in;
    const selectLinkPath = () => {
      state.accountPath = "link";
      render();
    };
    const p3Card = el(
      "div",
      { className: `path-card${p3Sel ? " is-selected" : ""}` },
      el(
        "div",
        {
          className: "path-head",
          role: "radio",
          tabindex: "0",
          "aria-checked": String(p3Sel),
          onClick: selectLinkPath,
          onKeydown: pathHeadKeyHandler(selectLinkPath),
        },
        el(
          "div",
          null,
          el(
            "div",
            { className: "path-title-row" },
            el("span", { className: "path-radio" }, el("span", { className: "path-radio-dot" })),
            el("span", { className: "path-title", text: "Sign In & Link This Computer" })
          ),
          el("p", {
            className: "path-desc",
            text: "Approve securely from your browser or phone with a one-time pairing code — no terminal required.",
          })
        ),
        el("span", {
          className: `status-pill ${state.stack.signed_in ? "ok" : "accent"}`,
          text: state.stack.signed_in ? "Linked ✓" : "One-Time Pairing",
        })
      )
    );

    if (p3Sel && !state.stack.signed_in) {
      if (isOffline) p3Card.appendChild(buildOfflineHint());
      const df = state.deviceFlow;
      if (!df) {
        p3Card.appendChild(
          el(
            "div",
            { className: "btn-row", style: { marginLeft: "26px" } },
            el("button", {
              type: "button",
              className: "btn btn-accent-soft btn-sm",
              disabled: state.deviceBusy,
              text: state.deviceBusy ? "Requesting pairing code…" : "Link This Computer",
              onClick: startDeviceFlow,
            })
          )
        );
      } else if (df.error && !df.user_code) {
        p3Card.appendChild(
          el(
            "div",
            { className: "device-flow-box" },
            el("div", { className: "inline-feedback err", text: df.error }),
            el(
              "div",
              { className: "btn-row" },
              el("button", { type: "button", className: "btn btn-accent-soft btn-sm", text: "Try Again", onClick: startDeviceFlow }),
              el("button", {
                type: "button",
                className: "btn btn-secondary btn-sm",
                text: "Stay 100% Local Instead",
                onClick: () => {
                  state.deviceFlow = null;
                  state.accountPath = "local";
                  render();
                },
              })
            )
          )
        );
      } else {
        const remSec = Math.max(0, Math.ceil((df.expires_at_ms - Date.now()) / 1000));
        const mins = Math.floor(remSec / 60);
        const secs = String(remSec % 60).padStart(2, "0");
        const isTerminalErr = df.status === "error" || df.status === "expired" || df.status === "denied";

        const statusLine = el("span", { id: "device-poll-status" });
        if (isTerminalErr) {
          statusLine.textContent = df.error || "Pairing expired — generate a fresh code.";
        } else {
          statusLine.appendChild(el("span", { className: "pulse-dot" }));
          statusLine.appendChild(document.createTextNode("Waiting for approval in browser…"));
        }

        const copyBtn = el("button", {
          type: "button",
          className: "btn btn-secondary btn-sm",
          text: "Copy Code",
          onClick: async () => {
            try {
              if (navigator.clipboard && navigator.clipboard.writeText) {
                await navigator.clipboard.writeText(df.user_code);
              }
              copyBtn.textContent = "Copied ✓";
              showToast(`Copied code ${df.user_code}`);
              setTimeout(() => {
                copyBtn.textContent = "Copy Code";
              }, 2000);
            } catch (_e) {
              showToast(`Code: ${df.user_code}`);
            }
          },
        });

        p3Card.appendChild(
          el(
            "div",
            { className: "device-flow-box" },
            el(
              "div",
              { className: "pairing-code-row" },
              el("div", { className: "pairing-code-value selectable", text: df.user_code }),
              el(
                "div",
                { className: "pairing-actions" },
                el("button", {
                  type: "button",
                  className: "btn btn-accent-soft btn-sm",
                  text: "Open Approval Page →",
                  onClick: async () => {
                    const res = await api("/api/auth/open-verify", {
                      method: "POST",
                      body: { flow_id: df.flow_id },
                    });
                    showToast(res.ok ? "Opened approval page in browser" : res.error || "Could not open browser", !res.ok);
                  },
                }),
                copyBtn,
                el("button", {
                  type: "button",
                  className: "btn btn-ghost btn-sm",
                  text: isTerminalErr ? "New Code" : "Cancel",
                  onClick: () => (isTerminalErr ? startDeviceFlow() : cancelDeviceFlow(true)),
                })
              )
            ),
            el(
              "div",
              { className: "pairing-meta-row" },
              statusLine,
              el("span", { id: "device-countdown", text: isTerminalErr ? "" : `Expires in ${mins}:${secs}` })
            )
          )
        );
      }
    }
    pathStack.appendChild(p3Card);

    // Path 4: Join an Organization (UprizeOS Server 1-Code Domain Join)
    const orgJoined = Boolean(state.orgEnrollment && state.orgEnrollment.enrolled);
    const p4Sel = state.accountPath === "join-org" || orgJoined;
    const selectOrgPath = () => {
      state.accountPath = "join-org";
      render();
    };
    const p4Card = el(
      "div",
      { className: `path-card${p4Sel ? " is-selected" : ""}`, id: "card-join-org" },
      el(
        "div",
        {
          className: "path-head",
          role: "radio",
          tabindex: "0",
          "aria-checked": String(p4Sel),
          onClick: selectOrgPath,
          onKeydown: pathHeadKeyHandler(selectOrgPath),
        },
        el(
          "div",
          null,
          el(
            "div",
            { className: "path-title-row" },
            el("span", { className: "path-radio" }, el("span", { className: "path-radio-dot" })),
            el("span", { className: "path-title", text: "Join an Organization (UprizeOS Server)" })
          ),
          el("p", {
            className: "path-desc",
            text: "Enter a 1-time Join Code from your IT admin to trust your org CA, wire ZeroAuthy SSO, and apply awsettings Group Policy — zero terminal required.",
          })
        ),
        el("span", {
          className: `status-pill ${orgJoined ? "ok" : "accent"}`,
          text: orgJoined ? `Joined · ${state.orgEnrollment.org_name || state.orgEnrollment.org}` : "1-Code Domain Join",
        })
      )
    );

    if (p4Sel) {
      if (orgJoined) {
        const oe = state.orgEnrollment;
        const gpo = oe.gpo || {};
        const pinnedCount = Array.isArray(gpo.pinned_apps) ? gpo.pinned_apps.length : 0;
        const gpoBadges = el(
          "div",
          { className: "org-gpo-chips" },
          el("span", { className: "mono-pill", text: `Domain: ${oe.internal_domain || oe.org + ".internal"}` }),
          el("span", { className: "mono-pill", text: `AI Routing: ${gpo.ai_routing_mode || "local_first"}` }),
          el("span", { className: "mono-pill", text: `Org CA: ${gpo.trust_org_ca !== false ? "Trusted ✓" : "Manual"}` }),
          el("span", { className: "mono-pill", text: `awdit Audit: ${gpo.require_awdit !== false ? "Enforced ✓" : "Optional"}` }),
          el("span", { className: "mono-pill", text: `Pinned Apps: ${pinnedCount}` })
        );
        p4Card.appendChild(
          el(
            "div",
            { className: "org-joined-box", id: "org-joined-confirm" },
            el(
              "div",
              { className: "card-head-row" },
              el("span", { className: "status-pill ok" }, el("span", { className: "dot" }), `Enrolled in ${oe.org_name || oe.org}`),
              el("button", {
                type: "button",
                className: "btn btn-ghost btn-sm",
                text: "Leave Organization",
                onClick: handleLeaveOrg,
              })
            ),
            el("div", { className: "org-detail-line", text: `ZeroAuthy SSO: ${oe.zeroauthy_oidc_url || "https://auth." + oe.internal_domain}` }),
            oe.ca_cert_path ? el("div", { className: "org-detail-line", text: `Org Internal CA installed: ${oe.ca_cert_path}` }) : null,
            gpoBadges
          )
        );
      } else {
        const codeInput = el("input", {
          type: "text",
          className: "field-input",
          id: "input-org-join-code",
          autocomplete: "off",
          spellcheck: "false",
          value: state.orgJoinCode,
          placeholder: "UPRIZE-ACME-XXXX-XXXX",
          onInput: (e) => {
            state.orgJoinCode = e.target.value;
          },
          onKeydown: (e) => {
            if (e.key === "Enter") handleJoinOrg();
          },
        });
        const srvInput = el("input", {
          type: "url",
          className: "field-input",
          id: "input-org-server-url",
          autocomplete: "off",
          spellcheck: "false",
          value: state.orgServerUrl,
          placeholder: "http://127.0.0.1:47940 or https://server.acme.internal",
          onInput: (e) => {
            state.orgServerUrl = e.target.value;
          },
          onKeydown: (e) => {
            if (e.key === "Enter") handleJoinOrg();
          },
        });
        const joinBtn = el("button", {
          type: "button",
          className: "btn btn-accent-soft btn-sm",
          id: "btn-join-org",
          disabled: state.orgBusy,
          text: state.orgBusy ? "Verifying Join Code…" : "Join Organization →",
          onClick: handleJoinOrg,
        });
        p4Card.appendChild(
          el(
            "div",
            { className: "org-join-form" },
            el(
              "div",
              { className: "org-join-fields" },
              el("div", { className: "field-group" }, el("label", { className: "field-label", for: "input-org-join-code", text: "Join Code" }), codeInput),
              el("div", { className: "field-group" }, el("label", { className: "field-label", for: "input-org-server-url", text: "UprizeOS Server URL" }), srvInput)
            ),
            el("div", { className: "btn-row" }, joinBtn),
            state.orgFeedback.text
              ? el("div", { className: `inline-feedback ${state.orgFeedback.kind}`, text: state.orgFeedback.text })
              : null
          )
        );
      }
    }
    pathStack.appendChild(p4Card);
    panel.appendChild(pathStack);
    return panel;
  }

  async function handleJoinOrg() {
    if (state.orgBusy) return;
    const code = String(state.orgJoinCode || "").trim().toUpperCase();
    const serverUrl = String(state.orgServerUrl || "").trim() || "http://127.0.0.1:47940";
    if (!code) {
      state.orgFeedback = { kind: "err", text: "Enter the Join Code provided by your organization admin (e.g. UPRIZE-ACME-XXXX-XXXX)." };
      render();
      return;
    }
    state.orgBusy = true;
    state.orgFeedback = { kind: "", text: "Verifying signed Join Bundle, installing Org CA & applying awsettings GPO…" };
    render();
    try {
      const res = await api("/api/org/join", {
        method: "POST",
        body: { code, server_url: serverUrl },
      });
      if (!res.ok) {
        state.orgFeedback = { kind: "err", text: res.error || "Could not verify organization Join Code." };
      } else {
        state.orgEnrollment = res;
        state.orgJoinCode = "";
        state.orgFeedback = { kind: "ok", text: `Joined ${res.org_name || res.org} — Org CA trusted & awsettings GPO applied.` };
        showToast(`Joined ${res.org_name || res.org} (${res.internal_domain})`);
      }
    } catch (_e) {
      state.orgFeedback = { kind: "err", text: "Could not reach local OOBE bridge." };
    } finally {
      state.orgBusy = false;
      render();
    }
  }

  async function handleLeaveOrg() {
    const res = await api("/api/org/leave", { method: "POST", body: {} });
    if (res.ok) {
      state.orgEnrollment = null;
      state.orgFeedback = { kind: "", text: "" };
      state.accountPath = "local";
      showToast("Left organization locally");
      render();
    } else {
      showToast(res.error || "Could not leave organization", true);
    }
  }

  async function startDeviceFlow() {
    stopDeviceTimers();
    state.deviceBusy = true;
    state.deviceFlow = null;
    render();
    try {
      const res = await api("/api/auth/device/start", { method: "POST", body: {} });
      state.deviceBusy = false;
      if (!res.ok) {
        state.deviceFlow = {
          error: res.error || "Unable to reach Aitherium Identity. Check Wi-Fi or stay 100% Local.",
          status: "error",
        };
        render();
        return;
      }
      state.deviceFlow = {
        flow_id: res.flow_id,
        user_code: res.user_code,
        verification_uri: res.verification_uri,
        verification_uri_complete: res.verification_uri_complete,
        expires_at_ms: Date.now() + Number(res.expires_in || 600) * 1000,
        interval: Math.max(2, Number(res.interval || 5)),
        status: "pending",
        error: "",
      };
      render();

      state.deviceCountdownTimer = setInterval(() => {
        if (!state.deviceFlow) return;
        const elCd = document.getElementById("device-countdown");
        const rem = Math.max(0, Math.ceil((state.deviceFlow.expires_at_ms - Date.now()) / 1000));
        if (elCd) {
          const m = Math.floor(rem / 60);
          const s = String(rem % 60).padStart(2, "0");
          elCd.textContent = rem > 0 ? `Expires in ${m}:${s}` : "Expired";
        }
      }, 1000);

      state.devicePollTimer = setInterval(async () => {
        if (!state.deviceFlow || !state.deviceFlow.flow_id) return;
        try {
          const p = await api(`/api/auth/device/poll?flow_id=${encodeURIComponent(state.deviceFlow.flow_id)}`);
          if (!p.ok && p.status === "unknown") {
            stopDeviceTimers();
            return;
          }
          if (p.signed_in) {
            stopDeviceTimers();
            state.deviceFlow = null;
            state.stack.signed_in = true;
            state.stack.email = p.email || p.username || "Linked account";
            state.stack.username = p.username || "";
            showToast(`Linked ${state.stack.email}`);
            render();
            return;
          }
          if (p.status === "expired" || p.status === "denied" || p.status === "error") {
            stopDeviceTimers();
            state.deviceFlow.status = p.status;
            state.deviceFlow.error = p.error || "Pairing did not complete.";
            render();
          }
        } catch (_e) {
          // Transient local poll failure; retry next tick
        }
      }, state.deviceFlow.interval * 1000);
    } catch (_e) {
      state.deviceBusy = false;
      state.deviceFlow = { error: "Could not start device pairing — you can stay 100% Local.", status: "error" };
      render();
    }
  }

  async function cancelDeviceFlow(rerender = true) {
    stopDeviceTimers();
    const fid = state.deviceFlow && state.deviceFlow.flow_id;
    state.deviceFlow = null;
    if (fid) {
      try {
        await api("/api/auth/device/cancel", { method: "POST", body: { flow_id: fid } });
      } catch (_e) {
        // ignore
      }
    }
    if (rerender) render();
  }

  async function handleSignOut() {
    const res = await api("/api/auth/signout", { method: "POST", body: {} });
    if (res.ok) {
      state.stack.signed_in = false;
      state.stack.email = "";
      state.stack.username = "";
      state.accountPath = "local";
      showToast("Signed out — switched to 100% Local mode");
      render();
    } else {
      showToast(res.error || "Sign out failed", true);
    }
  }

  // ===== STAGE 4: ON-DEVICE AI BRAIN, VOICE & PRIVACY =====
  function renderStage4() {
    const inf = state.stack.inference || {};
    const options = inf.options || [];
    const byId = Object.fromEntries(options.map((o) => [o.id, o]));
    const agent = state.brand.agent_name || "Aither";

    // Hardware & AI Engine Card (plain English, zero port jargon in headlines!)
    const aiHeadRight = el("div", { className: "btn-row" });
    aiHeadRight.appendChild(
      el(
        "span",
        { className: `status-pill ${state.stack.model_up ? "ok" : "warn"}` },
        el("span", { className: "dot" }),
        state.stack.model_up ? `On-Device Ready · ${state.stack.model_name}` : "On-Device AI Standby"
      )
    );
    if (!state.stack.model_up) {
      const wakeBtn = el("button", {
        type: "button",
        className: "btn btn-accent-soft btn-sm",
        text: "Wake Local AI",
        onClick: async () => {
          wakeBtn.disabled = true;
          wakeBtn.textContent = "Starting…";
          const res = await api("/api/ai/start-model", { method: "POST", body: {} });
          showToast(res.message || (res.ok ? "Local AI starting" : "Unable to start"), !res.ok);
          setTimeout(() => refreshLiveStatus(true), 1500);
        },
      });
      aiHeadRight.appendChild(wakeBtn);
    }

    const engGrid = el("div", { className: "grid-3" });
    for (const eng of [
      { id: "local_gpu", title: "Local GPU", fallbackDesc: "Private on-device GPU acceleration." },
      { id: "local_cpu", title: "Local CPU · Bonsai-2 4B", fallbackDesc: "Fast CPU model — works on any laptop." },
      { id: "byok", title: "BYOK API Key", fallbackDesc: "Use your own cloud provider key (0600 local)." },
    ]) {
      const opt = byId[eng.id] || {};
      const isRec = inf.recommended === eng.id;
      engGrid.appendChild(
        el(
          "button",
          {
            type: "button",
            className: `select-card${state.inferenceMode === eng.id ? " is-selected" : ""}`,
            onClick: () => {
              state.inferenceMode = eng.id;
              render();
            },
          },
          el(
            "div",
            { className: "select-card-title" },
            el("span", { text: eng.title }),
            isRec ? el("span", { className: "tier-badge", text: "Recommended" }) : null
          ),
          el("div", { className: "select-card-desc", text: opt.detail || eng.fallbackDesc })
        )
      );
    }

    const aiCard = el(
      "div",
      { className: "glass-card" },
      el(
        "div",
        { className: "card-head-row" },
        el(
          "div",
          null,
          el("div", { className: "card-kicker", text: "PRIVATE ON-DEVICE AI BRAIN" }),
          el("div", { style: { fontSize: "12.5px", color: "var(--text-soft)", marginTop: "2px" }, text: `Hardware: ${formatHardwareBadge()}` })
        ),
        aiHeadRight
      ),
      engGrid
    );

    if (state.inferenceMode === "byok") {
      const providers = inf.byok_providers || [];
      const pills = el("div", { className: "provider-pills" });
      for (const p of providers) {
        pills.appendChild(
          el("button", {
            type: "button",
            className: `provider-pill${state.byokProvider === p.id ? " is-selected" : ""}`,
            text: p.configured ? `${p.label} ✓` : p.label,
            onClick: () => {
              state.byokProvider = p.id;
              render();
            },
          })
        );
      }
      const keyInput = el("input", {
        type: "password",
        className: "field-input",
        autocomplete: "off",
        placeholder: "Paste API key (saved locally with 0600 permissions)",
      });
      const saveKeyBtn = el("button", {
        type: "button",
        className: "btn btn-accent-soft btn-sm",
        text: "Save Key",
        onClick: async () => {
          const k = keyInput.value.trim();
          const res = await api("/api/ai/byok", {
            method: "POST",
            body: { provider: state.byokProvider, api_key: k },
          });
          keyInput.value = "";
          state.byokFeedback = { kind: res.ok ? "ok" : "err", text: res.message || "" };
          if (res.ok) await refreshLiveStatus(false);
          render();
        },
      });
      aiCard.appendChild(
        el(
          "div",
          { className: "byok-panel" },
          pills,
          el("div", { className: "input-row" }, keyInput, saveKeyBtn),
          state.byokFeedback.text
            ? el("div", { className: `inline-feedback ${state.byokFeedback.kind}`, text: state.byokFeedback.text })
            : null
        )
      );
    }

    // Live "Say Hello to Aither" test prompt
    const chips = el("div", { className: "chip-row" });
    for (const sp of STARTER_PROMPTS) {
      chips.appendChild(
        el("button", {
          type: "button",
          className: "chip-btn",
          text: sp,
          onClick: () => {
            state.aiPrompt = sp;
            const inp = document.getElementById("ai-hello-input");
            if (inp) inp.value = sp;
          },
        })
      );
    }

    const askInput = el("input", {
      type: "text",
      className: "field-input",
      id: "ai-hello-input",
      value: state.aiPrompt,
      placeholder: `Say hello to ${agent}…`,
      onInput: (e) => {
        state.aiPrompt = e.target.value;
      },
      onKeydown: (e) => {
        if (e.key === "Enter") handleAskLive();
      },
    });
    const askBtn = el("button", {
      type: "button",
      className: "btn btn-accent-soft btn-sm",
      disabled: state.aiBusy,
      text: state.aiBusy ? "Thinking…" : `Say Hello to ${agent}`,
      onClick: handleAskLive,
    });
    aiCard.appendChild(chips);
    aiCard.appendChild(el("div", { className: "input-row" }, askInput, askBtn));
    if (state.aiReply) {
      aiCard.appendChild(
        el("div", {
          className: `ai-reply-box ${state.aiReplyKind || ""}`,
          text: state.aiReply,
        })
      );
    }

    // Voice Enrollment & Test Card
    const micMuted = Boolean(state.stack.mic_muted);
    const micVol = state.stack.mic_vol_pct;
    const micControls = el("div", { className: "btn-row" });
    micControls.appendChild(
      el(
        "span",
        { className: `status-pill ${micMuted ? "danger" : "ok"}` },
        el("span", { className: "dot" }),
        micMuted ? "Mic Muted" : micVol !== null && micVol !== undefined ? `Mic Live · ${micVol}%` : "Mic Live"
      )
    );
    if (micMuted) {
      micControls.appendChild(
        el("button", {
          type: "button",
          className: "btn btn-accent-soft btn-sm",
          text: "Unmute Mic",
          onClick: async () => {
            const res = await api("/api/voice/unmute", { method: "POST", body: {} });
            if (res.stack) state.stack = res.stack;
            state.voiceFeedback = { kind: "ok", text: "Microphone unmuted — ready to record." };
            render();
          },
        })
      );
    }

    const vpStatusText = state.stack.voice_enrolled
      ? `Voice enrolled (${state.stack.voice_samples} sample${state.stack.voice_samples === 1 ? "" : "s"}) — ${agent} recognizes you.`
      : `Optional: record a 6-second sample so ${agent} recognizes your voice and ignores background chatter.`;

    const voiceCard = el(
      "div",
      { className: "glass-card" },
      el(
        "div",
        { className: "card-head-row" },
        el("span", { className: "card-kicker", text: `VOICE ENROLLMENT & TEST` }),
        micControls
      ),
      el("div", { style: { fontSize: "12.5px", color: "var(--text-soft)" }, text: vpStatusText }),
      el("div", {
        className: "voice-quote",
        text: `Read aloud: "Hey ${agent}, check my system status and open Mission Control."`,
      })
    );

    if (state.voiceBusy) {
      voiceCard.appendChild(
        el(
          "div",
          null,
          el(
            "div",
            { className: "progress-track" },
            el("div", { className: "progress-fill", id: "voice-prog-fill", style: { width: `${state.voicePct}%` } })
          ),
          el("div", {
            className: "inline-feedback",
            id: "voice-countdown-lbl",
            style: { marginTop: "4px" },
            text: state.voiceCountdownText,
          })
        )
      );
    }

    voiceCard.appendChild(
      el(
        "div",
        { className: "btn-row" },
        el("button", {
          type: "button",
          className: "btn btn-accent-soft btn-sm",
          disabled: state.voiceBusy,
          text: state.stack.voice_enrolled ? "Add Voice Sample (6s)" : "Record Voice (6s)",
          onClick: () => runVoiceOp("enroll", 6),
        }),
        el("button", {
          type: "button",
          className: "btn btn-secondary btn-sm",
          disabled: state.voiceBusy,
          text: "Test My Voice (3s)",
          onClick: () => runVoiceOp("test", 3),
        }),
        el("button", {
          type: "button",
          className: "btn btn-secondary btn-sm",
          disabled: state.voiceBusy || !state.stack.has_sample_wav,
          text: "Play Sample",
          onClick: handlePlaySample,
        }),
        state.stack.voice_enrolled
          ? el("button", {
              type: "button",
              className: "btn btn-ghost btn-sm",
              disabled: state.voiceBusy,
              text: "Reset",
              onClick: handleResetVoice,
            })
          : null
      )
    );

    if (state.voiceFeedback.text) {
      voiceCard.appendChild(el("div", { className: `inline-feedback ${state.voiceFeedback.kind}`, text: state.voiceFeedback.text }));
    }

    // Voice Assistance Style & Vision Privacy (side-by-side glass cards for zero 1280x800 clipping)
    const styleList = el("div", { className: "prefs-stack" });
    for (const vs of VOICE_STYLES) {
      styleList.appendChild(
        el(
          "button",
          {
            type: "button",
            className: `select-card${state.agentMode === vs.id ? " is-selected" : ""}`,
            onClick: () => {
              state.agentMode = vs.id;
              render();
            },
          },
          el("div", { className: "select-card-title", text: vs.title }),
          el("div", { className: "select-card-desc", text: vs.desc })
        )
      );
    }

    const visGrid = el("div", { className: "grid-2" });
    for (const vl of VISION_LEVELS) {
      visGrid.appendChild(
        el(
          "button",
          {
            type: "button",
            className: `select-card${state.visionLevel === vl.id ? " is-selected" : ""}`,
            onClick: () => {
              state.visionLevel = vl.id;
              render();
            },
          },
          el("div", { className: "select-card-title", text: vl.title }),
          el("div", { className: "select-card-desc", text: vl.desc })
        )
      );
    }

    const prefsSplit = el(
      "div",
      { className: "prefs-split" },
      el("div", { className: "glass-card" }, el("div", { className: "card-kicker", text: "VOICE ASSISTANCE STYLE" }), styleList),
      el("div", { className: "glass-card" }, el("div", { className: "card-kicker", text: "VISION PRIVACY (TOP BAR ANYTIME)" }), visGrid)
    );

    return el(
      "section",
      { className: "stage-panel stage-compact" },
      el(
        "div",
        { className: "stage-header" },
        el("span", { className: "stage-eyebrow", text: "STEP 5 OF 7 · AI BRAIN, VOICE & PRIVACY" }),
        el("h1", { className: "stage-title", text: "On-Device AI Brain, Voice & Privacy" }),
        el("p", {
          className: "stage-subtitle",
          text: "Choose how your AI runs, optionally train your voice profile, and decide when voice or vision can activate.",
        })
      ),
      aiCard,
      voiceCard,
      prefsSplit
    );
  }

  async function handleAskLive() {
    if (state.aiBusy) return;
    state.aiBusy = true;
    state.aiReply = "Thinking locally on this device…";
    state.aiReplyKind = "";
    render();
    try {
      const res = await api("/api/ai/ask", {
        method: "POST",
        body: {
          prompt: state.aiPrompt,
          display_name: state.displayName,
          role: state.role,
          model_name: state.stack.model_name || "",
        },
      });
      state.aiReply = res.reply || (res.ok ? "Ready!" : "Local AI is in standby — click 'Wake Local AI' above.");
      state.aiReplyKind = res.ok ? "ok" : "warn";
    } catch (_e) {
      state.aiReply = "Could not reach local AI right now.";
      state.aiReplyKind = "warn";
    } finally {
      state.aiBusy = false;
      render();
    }
  }

  async function runVoiceOp(mode, durSec) {
    if (state.voiceBusy) return;
    state.voiceBusy = true;
    state.voiceMode = mode;
    state.voicePct = 2;
    const t0 = Date.now();
    state.voiceCountdownText = `${mode === "enroll" ? "Recording" : "Listening"}… ${durSec.toFixed(1)}s remaining`;
    state.voiceFeedback = { kind: "", text: "" };
    render();

    if (state.voiceTickTimer) clearInterval(state.voiceTickTimer);
    state.voiceTickTimer = setInterval(() => {
      const elapsed = (Date.now() - t0) / 1000;
      const pct = Math.min(98, Math.round((elapsed / durSec) * 100));
      const rem = Math.max(0, durSec - elapsed);
      state.voicePct = pct;
      state.voiceCountdownText = `${mode === "enroll" ? "Recording" : "Listening"}… ${rem.toFixed(1)}s remaining`;
      const fill = document.getElementById("voice-prog-fill");
      const lbl = document.getElementById("voice-countdown-lbl");
      if (fill) fill.style.width = `${pct}%`;
      if (lbl) lbl.textContent = state.voiceCountdownText;
    }, 100);

    try {
      const endpoint = mode === "enroll" ? "/api/voice/enroll" : "/api/voice/test";
      const res = await api(endpoint, { method: "POST", body: {} });
      if (res.stack) state.stack = res.stack;
      const passed = mode === "enroll" ? Boolean(res.ok) : Boolean(res.ok && res.passed);
      state.voiceFeedback = {
        kind: passed ? "ok" : res.ok ? "warn" : "err",
        text: `${passed ? "✓ " : "✕ "}${res.message || (passed ? "Voice check passed." : "Voice operation failed.")}`,
      };
    } catch (_e) {
      state.voiceFeedback = { kind: "err", text: "Voice capture interrupted." };
    } finally {
      if (state.voiceTickTimer) {
        clearInterval(state.voiceTickTimer);
        state.voiceTickTimer = null;
      }
      state.voiceBusy = false;
      render();
    }
  }

  async function handlePlaySample() {
    if (state.voiceBusy) return;
    state.voiceFeedback = { kind: "", text: "Playing back your recorded voice sample…" };
    render();
    const res = await api("/api/voice/play", { method: "POST", body: {} });
    state.voiceFeedback = { kind: res.ok ? "ok" : "err", text: res.message || "" };
    render();
  }

  async function handleResetVoice() {
    if (state.voiceBusy) return;
    const res = await api("/api/voice/reset", { method: "POST", body: {} });
    if (res.stack) state.stack = res.stack;
    state.voiceFeedback = { kind: "", text: res.message || "Voice profile cleared." };
    render();
  }

  // ===== STAGE 5: 30-SECOND INTERACTIVE TOUR =====
  function renderStage5() {
    const triedCount = state.triedTours.size;
    const grid = el("div", { className: "tour-grid" });

    for (const item of TOUR_CARDS) {
      const tried = state.triedTours.has(item.id);
      const note = state.tourMessages[item.id] || "";
      grid.appendChild(
        el(
          "div",
          { className: `tour-card${tried ? " is-tried" : ""}` },
          el(
            "div",
            null,
            el(
              "div",
              { className: "tour-head" },
              el("div", { className: "tour-title", text: item.title }),
              el("span", { className: "tour-kbd", text: item.kbd })
            ),
            el("p", { className: "tour-desc", style: { marginTop: "6px" }, text: item.desc })
          ),
          el(
            "div",
            { className: "tour-foot" },
            el("button", {
              type: "button",
              className: `btn ${tried ? "btn-secondary" : "btn-accent-soft"} btn-sm`,
              text: tried ? "Try Again" : item.cta,
              onClick: async () => {
                const res = await api("/api/tour/launch", { method: "POST", body: { id: item.id } });
                if (res.ok) {
                  state.triedTours.add(item.id);
                  state.tourMessages[item.id] = "✓ Tried live";
                } else {
                  state.tourMessages[item.id] = res.message || "Helper not installed";
                }
                render();
              },
            }),
            el("span", {
              className: tried ? "tour-check" : "inline-feedback",
              text: tried ? "✓ Completed" : note,
            })
          )
        )
      );
    }

    return el(
      "section",
      { className: "stage-panel" },
      el(
        "div",
        { className: "card-head-row" },
        el(
          "div",
          { className: "stage-header" },
          el("span", { className: "stage-eyebrow", text: "STEP 6 OF 7 · INTERACTIVE TOUR" }),
          el("h1", { className: "stage-title", text: "30-Second Interactive Tour" }),
          el("p", {
            className: "stage-subtitle",
            text: "Click any card to try your desktop controls live — nothing leaves this wizard.",
          })
        ),
        el("span", {
          className: `status-pill ${triedCount === TOUR_CARDS.length ? "ok" : "accent"}`,
          text: `${triedCount} of ${TOUR_CARDS.length} tried`,
        })
      ),
      grid
    );
  }

  // ===== STAGE 6: WELCOME HOME LAUNCH PAD =====
  function renderStage6() {
    const tier = getActiveTierObj();
    const roleObj = ROLE_CARDS.find((r) => r.id === state.role) || ROLE_CARDS[0];
    const vsObj = VOICE_STYLES.find((v) => v.id === state.agentMode) || VOICE_STYLES[1];
    const vlObj = VISION_LEVELS.find((v) => v.id === state.visionLevel) || VISION_LEVELS[1];

    const orgJoined = Boolean(state.orgEnrollment && state.orgEnrollment.enrolled);
    const cloudVal = orgJoined
      ? `Organization · ${state.orgEnrollment.org_name || state.orgEnrollment.org}`
      : state.stack.signed_in
      ? `Linked · ${state.stack.email || state.stack.username}`
      : "100% Local · No Account";
    const aiVal =
      state.inferenceMode === "local_gpu"
        ? "Local GPU (Private On-Device)"
        : state.inferenceMode === "byok"
        ? `BYOK (${state.byokProvider})`
        : "Local CPU · Bonsai-2 4B";
    const voiceVal = state.stack.voice_enrolled
      ? `Enrolled (${state.stack.voice_samples} sample${state.stack.voice_samples === 1 ? "" : "s"})`
      : "Open Mic (enroll anytime)";

    const summaryItems = [
      {
        label: "OS Experience",
        val: `${tier.glyph} ${tier.name}`,
        sub: `${state.layoutMode === "zen" ? "Zen Mode" : "Command Cockpit"} · ${state.bootProfile}`,
        editStep: 1,
      },
      {
        label: "Local Computer Account",
        val: state.displayName || state.system.username,
        sub: `${state.system.username}@${state.system.hostname} · ${roleObj.title} · ${state.timezone}`,
        editStep: 2,
      },
      {
        label: "Account & Organization",
        val: cloudVal,
        sub: orgJoined
          ? `${state.orgEnrollment.internal_domain || state.orgEnrollment.org} · ZeroAuthy SSO & awsettings GPO applied`
          : state.stack.signed_in
          ? "Stored securely in ~/.aither/auth.json"
          : "Zero cloud dependency",
        editStep: 3,
      },
      {
        label: "AI Brain",
        val: aiVal,
        sub: formatHardwareBadge(),
        editStep: 4,
      },
      {
        label: "Voice & Assistance",
        val: vsObj.title,
        sub: voiceVal,
        editStep: 4,
      },
      {
        label: "Vision Privacy",
        val: vlObj.title,
        sub: vlObj.desc,
        editStep: 4,
      },
    ];

    const grid = el("div", { className: "summary-grid" });
    for (const s of summaryItems) {
      grid.appendChild(
        el(
          "div",
          { className: "summary-card" },
          el(
            "div",
            null,
            el("div", { className: "summary-label", text: s.label }),
            el("div", { className: "summary-value", text: s.val }),
            el("div", { className: "summary-sub", text: s.sub })
          ),
          el("button", {
            type: "button",
            className: "btn btn-ghost btn-sm",
            text: "Edit",
            onClick: () => goToStep(s.editStep),
          })
        )
      );
    }

    const firstName = (state.displayName || "").trim().split(/\s+/)[0] || "";
    const welcomeHeading = firstName ? `Welcome Home, ${firstName}` : "Welcome Home";

    return el(
      "section",
      { className: "stage-panel" },
      el(
        "div",
        { className: "launch-hero" },
        el(
          "div",
          { className: "orb-wrap orb-wrap-sm" },
          el("div", { className: "orb-halo" }),
          el("div", { className: "orb-ring" }),
          el("div", { className: "orb-core", text: tier.glyph || "◈" })
        ),
        el("h1", { className: "stage-title", text: welcomeHeading }),
        el("p", {
          className: "stage-subtitle",
          text: `Your ${tier.name} desktop is configured and ready. Re-open Welcome & Guided Tour anytime from the Launcher.`,
        })
      ),
      grid,
      el(
        "div",
        { className: "launch-cta-wrap" },
        el("button", {
          type: "button",
          className: "btn btn-launch",
          disabled: state.finishing,
          text: state.finishing ? "Saving & Entering Desktop…" : tier.cta || `Enter ${tier.name} →`,
          onClick: () => finishSetup(false),
        }),
        state.isPureHomeOS && state.startingMode === "hearth"
          ? el("p", {
              className: "homeos-launch-note",
              text: "AitherOS, UprizeOS, and FAIRIES can be unlocked anytime later from Hearth Settings.",
            })
          : null
      )
    );
  }

  async function finishSetup(skipped) {
    if (state.finishing) return;
    state.finishing = true;
    stopDeviceTimers();
    renderDock();
    try {
      const res = await api("/api/finish", {
        method: "POST",
        body: {
          skipped: Boolean(skipped),
          display_name: state.displayName,
          role: state.role,
          avatar_accent: state.avatarAccent,
          timezone: state.timezone,
          account_mode:
            state.orgEnrollment && state.orgEnrollment.enrolled
              ? "organization"
              : state.stack.signed_in || state.accountPath === "link"
              ? "aitherium"
              : "local",
          inference_mode: state.inferenceMode,
          byok_provider: state.byokProvider,
          starting_mode: state.startingMode,
          boot_profile: state.bootProfile,
          agent_mode: state.agentMode,
          vision_level: state.visionLevel,
          layout_mode: state.layoutMode,
          mode_touched: state.modeTouched,
          layout_touched: state.layoutTouched,
          completed_steps: skipped
            ? Array.from(state.completedSteps)
            : Array.from(new Set([...Array.from(state.completedSteps), ...STAGE_IDS])),
          server_configured: Boolean(state.orgEnrollment && state.orgEnrollment.enrolled),
        },
      });
      if (!res.ok) {
        state.finishing = false;
        showToast(res.error || "Could not save setup", true);
        renderDock();
        return;
      }
      showToast("Setup complete — welcome to your desktop!");
    } catch (_e) {
      state.finishing = false;
      showToast("Could not contact local setup service", true);
      renderDock();
    }
  }

  // ===== INLINE WI-FI & SKIP MODALS =====
  let selectedWifiSsid = "";
  function restoreFocusAfterModal() {
    const prev = state.lastFocusedBeforeModal;
    state.lastFocusedBeforeModal = null;
    if (prev && typeof prev.focus === "function" && document.contains(prev)) {
      prev.focus();
    }
  }

  function openSkipModal() {
    const modal = document.getElementById("skip-modal");
    if (!modal || !modal.classList.contains("hidden")) return;
    state.lastFocusedBeforeModal = document.activeElement;
    modal.classList.remove("hidden");
    const cancelBtn = document.getElementById("btn-skip-cancel");
    if (cancelBtn) cancelBtn.focus();
  }

  function closeSkipModal() {
    const modal = document.getElementById("skip-modal");
    if (modal) modal.classList.add("hidden");
    restoreFocusAfterModal();
  }

  async function openWifiModal() {
    const modal = document.getElementById("wifi-modal");
    if (!modal) return;
    state.lastFocusedBeforeModal = document.activeElement;
    modal.classList.remove("hidden");
    selectedWifiSsid = "";
    const cbox = document.getElementById("wifi-connect-box");
    if (cbox) cbox.classList.add("hidden");
    const closeBtn = document.getElementById("btn-wifi-close");
    if (closeBtn) closeBtn.focus();
    await scanWifiNetworks();
  }

  function closeWifiModal() {
    const modal = document.getElementById("wifi-modal");
    if (modal) modal.classList.add("hidden");
    restoreFocusAfterModal();
  }

  async function scanWifiNetworks() {
    const listEl = document.getElementById("wifi-list");
    const statusEl = document.getElementById("wifi-modal-status");
    const fbEl = document.getElementById("wifi-feedback");
    if (!listEl) return;
    clearNode(listEl);
    listEl.appendChild(el("div", { className: "inline-feedback", text: "Scanning nearby Wi-Fi networks…" }));
    if (fbEl) fbEl.textContent = "";

    const res = await api("/api/wifi/scan");
    if (res.stack) state.stack = res.stack;
    if (statusEl) {
      statusEl.textContent = state.stack.net_connected ? `● Connected · ${state.stack.net_name}` : "○ Offline";
      statusEl.className = `status-pill ${state.stack.net_connected ? "ok" : "warn"}`;
    }
    clearNode(listEl);
    const nets = res.networks || [];
    if (!nets.length) {
      listEl.appendChild(
        el("div", {
          className: "inline-feedback",
          text: res.message || "No Wi-Fi networks found (Ethernet connected or Wi-Fi adapter disabled).",
        })
      );
      return;
    }
    for (const net of nets) {
      const row = el(
        "button",
        {
          type: "button",
          className: `wifi-row${net.active ? " is-active" : ""}`,
          onClick: () => {
            selectedWifiSsid = net.ssid;
            const targetEl = document.getElementById("wifi-target-ssid");
            const box = document.getElementById("wifi-connect-box");
            const pw = document.getElementById("wifi-pw-input");
            if (targetEl) targetEl.textContent = net.ssid;
            if (box) box.classList.remove("hidden");
            if (pw) {
              pw.value = "";
              pw.focus();
            }
          },
        },
        el("span", { text: `${net.active ? "● " : ""}${net.ssid}` }),
        el("span", {
          style: { fontSize: "11.5px", color: "var(--muted)" },
          text: `${net.security ? "🔒 " : ""}${net.signal}%`,
        })
      );
      listEl.appendChild(row);
    }
  }

  function render() {
    const viewport = document.getElementById("stage-viewport");
    if (!viewport) return;
    clearNode(viewport);
    let node;
    switch (state.step) {
      case 0:
        node = renderStage0();
        break;
      case 1:
        node = renderStage1();
        break;
      case 2:
        node = renderStage2();
        break;
      case 3:
        node = renderStage3();
        break;
      case 4:
        node = renderStage4();
        break;
      case 5:
        node = renderStage5();
        break;
      case 6:
      default:
        node = renderStage6();
        break;
    }
    if (state.navDir === "backward") {
      node.classList.add("enter-backward");
    }
    viewport.appendChild(node);
    viewport.scrollTop = 0;
    renderStepper();
    renderDock();
  }

  function wireStaticControls() {
    const backBtn = document.getElementById("btn-back");
    const nextBtn = document.getElementById("btn-next");
    const skipTop = document.getElementById("btn-skip-top");
    const skipModal = document.getElementById("skip-modal");
    const skipCancel = document.getElementById("btn-skip-cancel");
    const skipConfirm = document.getElementById("btn-skip-confirm");
    const wifiModalEl = document.getElementById("wifi-modal");
    const wifiPwInput = document.getElementById("wifi-pw-input");

    if (backBtn) backBtn.addEventListener("click", () => goToStep(state.step - 1));
    if (nextBtn) {
      nextBtn.addEventListener("click", () => {
        if (state.step >= STAGES.length - 1) {
          finishSetup(false);
        } else {
          goToStep(state.step + 1);
        }
      });
    }
    if (skipTop) {
      skipTop.addEventListener("click", openSkipModal);
    }
    if (skipCancel) {
      skipCancel.addEventListener("click", closeSkipModal);
    }
    if (skipConfirm) {
      skipConfirm.addEventListener("click", () => {
        closeSkipModal();
        finishSetup(true);
      });
    }
    if (skipModal) {
      skipModal.addEventListener("click", (e) => {
        if (e.target === skipModal) closeSkipModal();
      });
    }
    if (wifiModalEl) {
      wifiModalEl.addEventListener("click", (e) => {
        if (e.target === wifiModalEl) closeWifiModal();
      });
    }
    if (wifiPwInput) {
      wifiPwInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          const goBtn = document.getElementById("btn-wifi-connect-go");
          if (goBtn && !goBtn.disabled) goBtn.click();
        }
      });
    }

    // Wi-Fi modal buttons
    const wClose = document.getElementById("btn-wifi-close");
    const wRescan = document.getElementById("btn-wifi-rescan");
    const wSettings = document.getElementById("btn-wifi-settings");
    const wCancel = document.getElementById("btn-wifi-cancel-connect");
    const wGo = document.getElementById("btn-wifi-connect-go");

    if (wClose) wClose.addEventListener("click", closeWifiModal);
    if (wRescan) wRescan.addEventListener("click", scanWifiNetworks);
    if (wSettings) {
      wSettings.addEventListener("click", async () => {
        const res = await api("/api/wifi/settings", { method: "POST", body: {} });
        const fb = document.getElementById("wifi-feedback");
        if (fb) {
          fb.className = `inline-feedback ${res.ok ? "ok" : "err"}`;
          fb.textContent = res.message || "";
        }
      });
    }
    if (wCancel) {
      wCancel.addEventListener("click", () => {
        const box = document.getElementById("wifi-connect-box");
        if (box) box.classList.add("hidden");
      });
    }
    if (wGo) {
      wGo.addEventListener("click", async () => {
        if (!selectedWifiSsid) return;
        const pwInput = document.getElementById("wifi-pw-input");
        const fb = document.getElementById("wifi-feedback");
        const pw = pwInput ? pwInput.value : "";
        wGo.disabled = true;
        wGo.textContent = "Connecting…";
        const res = await api("/api/wifi/connect", {
          method: "POST",
          body: { ssid: selectedWifiSsid, password: pw },
        });
        if (pwInput) pwInput.value = "";
        wGo.disabled = false;
        wGo.textContent = "Connect";
        if (fb) {
          fb.className = `inline-feedback ${res.ok ? "ok" : "err"}`;
          fb.textContent = res.message || "";
        }
        if (res.ok) {
          await refreshLiveStatus(true);
          await scanWifiNetworks();
        }
      });
    }

    // Instant keyboard navigation: ArrowRight/ArrowLeft (or Alt+Arrows), Enter, Esc
    window.addEventListener("keydown", (e) => {
      const wifiModal = document.getElementById("wifi-modal");
      const sModal = document.getElementById("skip-modal");
      const wifiOpen = Boolean(wifiModal && !wifiModal.classList.contains("hidden"));
      const skipOpen = Boolean(sModal && !sModal.classList.contains("hidden"));

      if (e.key === "Escape") {
        e.preventDefault();
        if (wifiOpen) {
          closeWifiModal();
          return;
        }
        if (skipOpen) {
          closeSkipModal();
          return;
        }
        openSkipModal();
        return;
      }

      if (wifiOpen || skipOpen) return;

      const active = document.activeElement;
      const tag = active ? String(active.tagName || "").toUpperCase() : "";
      const isEditing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(active && active.isContentEditable);
      const isInteractive = isEditing || tag === "BUTTON" || tag === "A" || Boolean(active && active.getAttribute("role") === "radio");

      if ((e.key === "ArrowRight" && !isEditing && !e.ctrlKey && !e.metaKey) || (e.altKey && e.key === "ArrowRight")) {
        e.preventDefault();
        if (state.step < STAGES.length - 1) goToStep(state.step + 1);
      } else if ((e.key === "ArrowLeft" && !isEditing && !e.ctrlKey && !e.metaKey) || (e.altKey && e.key === "ArrowLeft")) {
        e.preventDefault();
        if (state.step > 0) goToStep(state.step - 1);
      } else if (e.key === "Enter" && !isInteractive && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        if (state.step >= STAGES.length - 1) {
          finishSetup(false);
        } else {
          goToStep(state.step + 1);
        }
      }
    });
  }

  async function boot() {
    wireStaticControls();
    try {
      const data = await api("/api/bootstrap");
      if (data && data.ok) {
        state.brand = data.brand || state.brand;
        state.edition = data.edition || state.edition;
        state.isPureHomeOS = Boolean(data.pure_homeos || (state.edition && state.edition.is_pure_homeos));
        state.system = data.system || state.system;
        state.tiers = data.tiers || [];
        state.bootProfiles = data.boot_profiles || [];
        state.stack = data.stack || state.stack;
        const prof = data.existing_profile || {};
        const inf = state.stack.inference || {};
        state.displayName = prof.display_name || data.default_display_name || state.system.username || "User";
        state.avatarAccent = prof.avatar_accent || (state.brand.is_garg ? "gold" : "amber");
        state.role = prof.role || "personal";
        state.timezone = prof.timezone || state.system.timezone || "UTC";
        state.startingMode = prof.starting_mode || (state.isPureHomeOS ? "hearth" : (data.current_starting_mode || "hearth"));
        state.bootProfile = prof.boot_profile || (state.isPureHomeOS ? "desktop" : (data.current_boot_profile || "desktop"));
        state.layoutMode = prof.layout_mode || data.current_layout || "command";
        state.agentMode = prof.agent_mode || "ondemand";
        state.visionLevel = prof.vision_level || "ondemand";
        state.inferenceMode = prof.inference_mode || inf.recommended || "local_cpu";
        const cfgByok = (inf.byok_providers || []).find((p) => p.configured);
        state.byokProvider = prof.byok_provider || (cfgByok ? cfgByok.id : "neon");
        state.accountPath =
          data.org_enrollment && data.org_enrollment.enrolled
            ? "join-org"
            : state.stack.signed_in
            ? "link"
            : "local";
        if (data.org_enrollment && data.org_enrollment.enrolled) {
          state.orgEnrollment = data.org_enrollment;
        }
        const ob = data.onboarding_state;
        if (ob && typeof ob === "object") {
          state.onboardingState = ob;
          if (Array.isArray(ob.completed_steps)) {
            ob.completed_steps.forEach((sid) => {
              const clean = String(sid || "").trim();
              if (!clean) return;
              state.completedSteps.add(clean);
              const idx = STAGE_IDS.indexOf(clean);
              if (idx >= 0) state.visited.add(idx);
            });
          }
          if (!prof.starting_mode && !data.current_starting_mode && ob.preferred_tier) {
            state.startingMode = ob.preferred_tier;
          }
        }
        if (typeof data.start_step === "number") {
          let resolvedStep = clampStep(data.start_step);
          if (resolvedStep === 0 && ob && !ob.completed_at && Array.isArray(ob.completed_steps) && ob.completed_steps.length > 0) {
            const firstUnanswered = STAGE_IDS.findIndex((sid) => !state.completedSteps.has(sid));
            if (firstUnanswered > 0) resolvedStep = clampStep(firstUnanswered);
          }
          state.step = resolvedStep;
          state.visited.add(state.step);
        }
      }
    } catch (_e) {
      showToast("Loading offline defaults…", true);
    }
    applyThemeFromTier(state.startingMode);
    render();
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
