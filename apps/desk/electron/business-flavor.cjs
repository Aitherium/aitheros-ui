"use strict";

/**
 * business-flavor.cjs -- Aither Business Desk core for AitherDesk (`aither://business`).
 *
 * Parity 1:1 with `awdk/adk/business_flavor.py` and `awdk/adk/shell/claude_export_ingest.py`:
 *   - Hardware-adaptive Aither Local Model Family selection (AitherCore 3B / AitherBits 4B /
 *     AitherCore 8B / AitherCore 14B Spine v2.1 + business-ops LoRA / AitherZeal 35B / AitherApex)
 *   - aitherium .WORKFORCE Managed Agent Twin plans across 4 platforms of choice
 *     (desktop_self_hosted, office_box_awnix, self_hosted_cloud, aitherium_managed_cloud)
 *   - 100% local Switch-from-Claude importer (0 bytes cloud egress, automatic secret/SSN redaction)
 *   - Canonical openaw.org + app.aitherium.com + AitherOne workspace links
 *   - Atomic mode-0600 config persistence at ~/.aither/business-flavor.json
 *
 * Pure Node (no electron import at load) so every invariant runs under `node --test`.
 */

const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const FLAVOR_ID = "business-desk";
const FLAVOR_NAME = "Aither Business Desk";
const FLAVOR_VERSION = "1.0.0";

const PRIVACY_MODES = Object.freeze(["sovereign", "balanced", "managed"]);
const HOSTING_PLATFORMS = Object.freeze([
  "desktop_self_hosted",
  "office_box_awnix",
  "self_hosted_cloud",
  "aitherium_managed_cloud",
]);
const CLOUD_PROVIDERS = Object.freeze(["hetzner", "aws", "digitalocean", "gcp", "azure", "custom_vps"]);

const AITHER_LOCAL_MODEL_LADDER = Object.freeze([
  Object.freeze({
    id: "aithercore-3b",
    display_name: "AitherCore 3B (Everyday Laptop CPU)",
    min_ram_gb: 8,
    min_vram_gb: 0,
    size_gib: 1.2,
    runtime: "awzeal-core",
    lora_cartridge: "",
    plain_summary: "Runs quietly on any modern Windows/Mac office laptop with no dedicated GPU.",
  }),
  Object.freeze({
    id: "aitherbits-4b-v3",
    display_name: "AitherBits 4B Omni (Vision + Voice + Docs)",
    min_ram_gb: 8,
    min_vram_gb: 4,
    size_gib: 1.4,
    runtime: "awzeal-core",
    lora_cartridge: "",
    plain_summary: "Reads PDFs, invoices, screenshots, and voice notes privately on your computer.",
  }),
  Object.freeze({
    id: "aithercore-8b",
    display_name: "AitherCore 8B (Fast Office PC)",
    min_ram_gb: 16,
    min_vram_gb: 6,
    size_gib: 2.99,
    runtime: "awzeal-core",
    lora_cartridge: "",
    plain_summary: "Fast everyday drafting, inbox triage, and AitherOne document summaries.",
  }),
  Object.freeze({
    id: "aithercore-14b-spine-v2.1",
    display_name: "AitherCore 14B + Business Ops Expert",
    min_ram_gb: 16,
    min_vram_gb: 10,
    size_gib: 6.04,
    runtime: "awzeal-core",
    lora_cartridge: "aithercore/business-ops",
    plain_summary: "Recommended sovereign business brain with hot-swappable 122 MB Business Ops cartridge.",
  }),
  Object.freeze({
    id: "aitherzeal-35b",
    display_name: "AitherZeal 35B (Workstation / Office Box)",
    min_ram_gb: 32,
    min_vram_gb: 24,
    size_gib: 18.5,
    runtime: "awzeal-core",
    lora_cartridge: "aithercore/business-ops",
    plain_summary: "Workstation & Office Box flagship for heavy contracts, proposals, and team concurrency.",
  }),
  Object.freeze({
    id: "aitherapex-284b",
    display_name: "AitherApex 284B / 552B (Team Cluster / Managed Cloud)",
    min_ram_gb: 128,
    min_vram_gb: 96,
    size_gib: 121.0,
    runtime: "awzeal-3fs",
    lora_cartridge: "aithercore/business-ops",
    plain_summary: "Frontier-class open-weight sovereign model on DGX Spark, office rack, or aith.cloud.",
  }),
]);

const WORKFORCE_DEPARTMENTS = Object.freeze([
  Object.freeze({
    id: "executive-ops",
    workforce_dept: ".DAO-COMPANY-BRAIN",
    business_title: "Executive Assistant & Morning Brief",
    agents: ["aither", "viviane"],
    packs: ["smb-ops-desk", "awdecide", "awrise"],
    aitherone_tab: "overview",
  }),
  Object.freeze({
    id: "docs-proposals",
    workforce_dept: ".PRODUCTS",
    business_title: "AitherOne Docs, Sheets & Proposals",
    agents: ["vera", "aither"],
    packs: ["openaw"],
    aitherone_tab: "proposals",
  }),
  Object.freeze({
    id: "inbox-leads",
    workforce_dept: ".INTEGRATIONS",
    business_title: "Inbox, Leads & CRM Follow-Up",
    agents: ["prospero", "hermes"],
    packs: ["smb-lead-response", "smb-customer-followup", "aither-mail", "salescompel"],
    aitherone_tab: "databases",
  }),
  Object.freeze({
    id: "invoices-orders",
    workforce_dept: ".DEPLOYMENT",
    business_title: "Invoices, Quotes & Order Intake",
    agents: ["plutus", "atlas"],
    packs: ["smb-invoicing", "smb-order-intake"],
    aitherone_tab: "sheets",
  }),
  Object.freeze({
    id: "research-strategy",
    workforce_dept: ".RESEARCH",
    business_title: "Market Research & Cited Briefs",
    agents: ["lyra", "vera"],
    packs: ["deep-research"],
    aitherone_tab: "notebooks",
  }),
  Object.freeze({
    id: "marketing-brand",
    workforce_dept: ".ELEMENT",
    business_title: "Marketing, Brand & Client Comms",
    agents: ["hera", "iris"],
    packs: ["openaw"],
    aitherone_tab: "slides",
  }),
  Object.freeze({
    id: "governance-shield",
    workforce_dept: "CODEOWNERS",
    business_title: "Privacy Shield & Audit Receipts",
    agents: ["athena", "themis"],
    packs: ["awdecide"],
    aitherone_tab: "overview",
  }),
]);

const PLATFORM_CATALOG = Object.freeze({
  desktop_self_hosted: Object.freeze({
    id: "desktop_self_hosted",
    label: "This Computer (Windows / Mac / Linux)",
    hosting_kind: "self_hosted",
    recommended: true,
    monthly_platform_usd: 0,
    cloud_egress_bytes: 0,
    data_residency: "100% on your PC or Mac (0 bytes sent to cloud)",
  }),
  office_box_awnix: Object.freeze({
    id: "office_box_awnix",
    label: "Office Box Appliance (awnix Mini-PC / LAN Server)",
    hosting_kind: "self_hosted",
    recommended: false,
    monthly_platform_usd: 149,
    cloud_egress_bytes: 0,
    data_residency: "On-premise office hardware behind your firewall (ZeroAuthy + AitherMesh)",
  }),
  self_hosted_cloud: Object.freeze({
    id: "self_hosted_cloud",
    label: "Your Own Cloud / VPS (Docker / Podman — Hetzner, AWS, GCP, Azure, DO)",
    hosting_kind: "self_hosted",
    recommended: false,
    monthly_platform_usd: 149,
    cloud_egress_bytes: 0,
    data_residency: "Inside your own cloud account locked with awwall egress rules",
  }),
  aitherium_managed_cloud: Object.freeze({
    id: "aitherium_managed_cloud",
    label: "Aitherium Managed Sovereign Twin (aith.cloud)",
    hosting_kind: "managed_cloud",
    recommended: false,
    monthly_platform_usd: 199,
    cloud_egress_bytes: null,
    data_residency: "Isolated tenant on aith.cloud synced via AitherComet (1-click export back to local)",
  }),
});

const SECRET_PATTERNS = [
  ["anthropic_key", /\bsk-ant-[A-Za-z0-9_-]{12,}\b/g],
  ["openai_key", /\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}\b/g],
  ["aws_access_key", /\bAKIA[0-9A-Z]{16}\b/g],
  ["github_token", /\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b/g],
  ["stripe_key", /\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b/g],
  ["private_key_pem", /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g],
  ["ssn", /\b\d{3}-\d{2}-\d{4}\b/g],
];

const SENSITIVE_ENV_KEY_RE = /(KEY|TOKEN|SECRET|PASS|AUTH|CREDENTIAL|COOKIE|BEARER)/i;

function resolveAitherHome(explicitHome, env = process.env) {
  if (explicitHome) return path.resolve(String(explicitHome));
  if (env && env.AITHER_HOME && String(env.AITHER_HOME).trim()) {
    return path.resolve(String(env.AITHER_HOME).trim());
  }
  return path.join(os.homedir(), ".aither");
}

function isBusinessFlavorActive(env = process.env, argv = process.argv, explicitHome = null) {
  const rawEnv = String((env && env.AWDESK_FLAVOR) || "").trim().toLowerCase();
  if (rawEnv === "business" || rawEnv === "business-desk") return true;
  if (Array.isArray(argv) && argv.some((a) => a === "--flavor=business" || a === "--flavor=business-desk")) {
    return true;
  }
  const cfgPath = path.join(resolveAitherHome(explicitHome, env), "business-flavor.json");
  try {
    if (fs.existsSync(cfgPath)) {
      const parsed = JSON.parse(fs.readFileSync(cfgPath, "utf8"));
      return Boolean(parsed && parsed.enabled && parsed.flavor_id === FLAVOR_ID);
    }
  } catch {
    // ignore corrupt/unreadable config
  }
  return false;
}

function normalizeSlug(raw) {
  const s = String(raw || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  return s || "my-business";
}

function redactSensitiveText(text) {
  if (!text) return { text: "", redactions: 0 };
  let out = String(text);
  let redactions = 0;
  for (const [label, pat] of SECRET_PATTERNS) {
    out = out.replace(pat, () => {
      redactions += 1;
      return `[REDACTED:${label}]`;
    });
  }
  return { text: out, redactions };
}

function detectHostHardware(env = process.env) {
  let ramGb = Math.round((os.totalmem() / (1024 ** 3)) * 10) / 10;
  let vramGb = 0;
  let gpuName = "";

  if (env && env.AITHER_DETECTED_RAM_GB) {
    const n = Number(env.AITHER_DETECTED_RAM_GB);
    if (Number.isFinite(n) && n > 0) ramGb = n;
  }
  if (env && env.AITHER_DETECTED_VRAM_GB) {
    const n = Number(env.AITHER_DETECTED_VRAM_GB);
    if (Number.isFinite(n) && n >= 0) vramGb = n;
  }
  if (env && env.AITHER_DETECTED_GPU_NAME) {
    gpuName = String(env.AITHER_DETECTED_GPU_NAME).trim();
  }
  if (!vramGb && process.platform === "darwin" && process.arch === "arm64") {
    vramGb = Math.round(ramGb * 0.65 * 10) / 10;
    gpuName = gpuName || "Apple Silicon Unified Memory";
  }

  return {
    os: process.platform,
    arch: process.arch,
    ram_gb: ramGb,
    vram_gb: vramGb,
    gpu_name: gpuName,
    has_gpu: vramGb >= 4,
  };
}

function selectLocalModelPosture({ ramGb = null, vramGb = null, gpuName = "", env = process.env } = {}) {
  const hw = detectHostHardware(env);
  const effRam = ramGb == null ? hw.ram_gb : Number(ramGb);
  const effVram = vramGb == null ? hw.vram_gb : Number(vramGb);
  const effGpu = String(gpuName || hw.gpu_name || "").trim();

  let chosen = null;
  for (const spec of AITHER_LOCAL_MODEL_LADDER) {
    if (effRam >= spec.min_ram_gb && effVram >= spec.min_vram_gb) {
      chosen = spec;
    }
  }

  if (!chosen) {
    return {
      can_run_local: false,
      recommended_hosting: "aitherium_managed_cloud",
      model: { ...AITHER_LOCAL_MODEL_LADDER[0] },
      lora_cartridge: "",
      hardware: { ram_gb: effRam, vram_gb: effVram, gpu_name: effGpu },
      plain_english: `This computer has ${Math.round(effRam)} GB RAM. Pair instantly with an Office Box or Aitherium Managed Cloud Twin.`,
      ladder: AITHER_LOCAL_MODEL_LADDER.map((m) => ({ ...m })),
    };
  }

  return {
    can_run_local: true,
    recommended_hosting: "desktop_self_hosted",
    model: { ...chosen },
    lora_cartridge: chosen.lora_cartridge || "aithercore/business-ops",
    hardware: { ram_gb: effRam, vram_gb: effVram, gpu_name: effGpu || (effVram < 4 ? "Integrated / CPU" : "Local GPU") },
    plain_english: `Your computer can run ${chosen.display_name} privately at $0/month (${chosen.size_gib.toFixed(1)} GB download, 0 bytes sent to cloud).`,
    ladder: AITHER_LOCAL_MODEL_LADDER.map((m) => ({ ...m })),
  };
}

function buildWorkspaceLinks({ businessName = "My Business", workspaceSlug = "", deskPort = 47931 } = {}) {
  const slug = normalizeSlug(workspaceSlug || businessName);
  return {
    workspace_slug: slug,
    business_name: businessName || "My Business",
    openaw_org: {
      business_hub: "https://www.openaw.org/business",
      aitherone_workspace: `https://www.openaw.org/one?project=${slug}`,
      start_track_smb: "https://www.openaw.org/start#smb",
    },
    aitherium: {
      business_landing: "https://aitherium.com/business",
      veil_business_copilot: `https://app.aitherium.com/?app=awcopilot&flavor=business&workspace=${slug}`,
      veil_aitherone: `https://app.aitherium.com/workspace/one?workspace=${slug}`,
      workforce_twins: `https://workforce.aitherium.com/?workspace=${slug}`,
    },
    local_desk: {
      business_home: "aither://business/",
      bridge_status: `http://127.0.0.1:${deskPort}/business/status`,
    },
  };
}

function defaultConfig() {
  return {
    flavor_id: FLAVOR_ID,
    enabled: true,
    business_name: "My Business",
    workspace_slug: "my-business",
    privacy_mode: "sovereign",
    hosting_platform: "desktop_self_hosted",
    cloud_provider: "hetzner",
    team_seats: 1,
    current_claude_plan: "claude_team",
    hide_developer_surfaces: true,
    opencopilot_shield_enabled: true,
    enabled_departments: WORKFORCE_DEPARTMENTS.map((d) => d.id),
    onboarding_completed: false,
    claude_import_summary: {},
    updated_at: new Date().toISOString(),
  };
}

function loadConfig({ aitherHome = null, env = process.env } = {}) {
  const filePath = path.join(resolveAitherHome(aitherHome, env), "business-flavor.json");
  if (!fs.existsSync(filePath)) return defaultConfig();
  try {
    const parsed = JSON.parse(fs.readFileSync(filePath, "utf8"));
    if (parsed && typeof parsed === "object") {
      return { ...defaultConfig(), ...parsed, flavor_id: FLAVOR_ID };
    }
  } catch {
    // fall back cleanly
  }
  return defaultConfig();
}

function saveConfig(cfg, { aitherHome = null, env = process.env } = {}) {
  const dir = resolveAitherHome(aitherHome, env);
  fs.mkdirSync(dir, { recursive: true });
  const dest = path.join(dir, "business-flavor.json");
  const tmp = path.join(dir, `.business-flavor-${process.pid}-${Date.now()}.tmp`);
  const payload = { ...cfg, flavor_id: FLAVOR_ID, updated_at: new Date().toISOString() };
  fs.writeFileSync(tmp, JSON.stringify(payload, null, 2) + "\n", { mode: 0o600 });
  fs.renameSync(tmp, dest);
  try {
    fs.chmodSync(dest, 0o600);
  } catch {
    // Windows chmod no-op
  }
  return { path: dest, config: payload };
}

function buildTwinDeploymentPlan({
  platformId = "desktop_self_hosted",
  businessName = "My Business",
  workspaceSlug = "",
  departments = null,
  privacyMode = "sovereign",
  cloudProvider = "hetzner",
  ramGb = null,
  vramGb = null,
  env = process.env,
} = {}) {
  if (!PLATFORM_CATALOG[platformId]) {
    throw new Error(`Unknown hosting platform '${platformId}'; expected one of ${HOSTING_PLATFORMS.join(", ")}`);
  }
  if (!PRIVACY_MODES.includes(privacyMode)) {
    throw new Error(`Unknown privacy_mode '${privacyMode}'; expected one of ${PRIVACY_MODES.join(", ")}`);
  }

  const slug = normalizeSlug(workspaceSlug || businessName);
  const deptIds = Array.isArray(departments) && departments.length > 0
    ? departments
    : WORKFORCE_DEPARTMENTS.map((d) => d.id);
  const deptObjs = WORKFORCE_DEPARTMENTS.filter((d) => deptIds.includes(d.id));
  const activeDepts = deptObjs.length > 0 ? deptObjs : [...WORKFORCE_DEPARTMENTS];

  const agentRoster = [];
  const requiredPacks = ["business-desk"];
  for (const d of activeDepts) {
    for (const a of d.agents) if (!agentRoster.includes(a)) agentRoster.push(a);
    for (const p of d.packs) if (!requiredPacks.includes(p)) requiredPacks.push(p);
  }

  const modelPosture = selectLocalModelPosture({ ramGb, vramGb, env });
  const platform = { ...PLATFORM_CATALOG[platformId] };
  const workspaces = buildWorkspaceLinks({ businessName, workspaceSlug: slug });
  const provider = CLOUD_PROVIDERS.includes(cloudProvider) ? cloudProvider : "hetzner";

  return {
    schema_version: "1.0.0",
    flavor_id: FLAVOR_ID,
    flavor_name: FLAVOR_NAME,
    business_name: businessName || "My Business",
    workspace_slug: slug,
    privacy_mode: privacyMode,
    cloud_provider: provider,
    zero_anthropic: true,
    opencopilot_shield_enabled: true,
    platform,
    local_model_posture: modelPosture,
    workforce_twins: {
      brand: "aitherium .WORKFORCE",
      department_count: activeDepts.length,
      departments: activeDepts.map((d) => ({ ...d })),
      agent_roster: agentRoster,
      required_packs: requiredPacks,
    },
    workspaces,
    generated_at: new Date().toISOString(),
  };
}

function getBusinessStatus({ aitherHome = null, env = process.env, ramGb = null, vramGb = null } = {}) {
  const cfg = loadConfig({ aitherHome, env });
  const plan = buildTwinDeploymentPlan({
    platformId: cfg.hosting_platform,
    businessName: cfg.business_name,
    workspaceSlug: cfg.workspace_slug,
    departments: cfg.enabled_departments,
    privacyMode: cfg.privacy_mode,
    cloudProvider: cfg.cloud_provider,
    ramGb,
    vramGb,
    env,
  });
  const claudePerSeat = cfg.current_claude_plan === "claude_pro" ? 20 : cfg.current_claude_plan === "claude_max_5x" ? 100 : cfg.current_claude_plan === "claude_max_20x" ? 200 : 30;
  const seats = Math.max(1, Number(cfg.team_seats) || 1);
  const claudeMonthly = seats * claudePerSeat;
  const aitherMonthly = plan.platform.monthly_platform_usd;
  const savedMonthly = Math.max(0, claudeMonthly - aitherMonthly);

  return {
    ok: true,
    flavor_id: FLAVOR_ID,
    flavor_name: FLAVOR_NAME,
    version: FLAVOR_VERSION,
    config: cfg,
    local_model_posture: plan.local_model_posture,
    workforce_twins: plan.workforce_twins,
    platform: plan.platform,
    workspaces: plan.workspaces,
    available_platforms: Object.values(PLATFORM_CATALOG).map((p) => ({ ...p })),
    claude_savings: {
      seats,
      claude_monthly_usd: claudeMonthly,
      aither_monthly_usd: aitherMonthly,
      monthly_savings_usd: savedMonthly,
      annual_savings_usd: savedMonthly * 12,
    },
    cloud_egress_bytes: cfg.privacy_mode === "sovereign" ? 0 : null,
  };
}

function configureBusiness(patch = {}, { aitherHome = null, env = process.env } = {}) {
  const cfg = loadConfig({ aitherHome, env });
  if (typeof patch.business_name === "string" && patch.business_name.trim()) {
    cfg.business_name = patch.business_name.trim();
    if (!patch.workspace_slug) cfg.workspace_slug = normalizeSlug(cfg.business_name);
  }
  if (typeof patch.workspace_slug === "string" && patch.workspace_slug.trim()) {
    cfg.workspace_slug = normalizeSlug(patch.workspace_slug);
  }
  if (patch.privacy_mode != null) {
    const pm = String(patch.privacy_mode).trim().toLowerCase();
    if (!PRIVACY_MODES.includes(pm)) {
      throw new Error(`Invalid privacy_mode '${patch.privacy_mode}'`);
    }
    cfg.privacy_mode = pm;
  }
  if (patch.hosting_platform != null) {
    const hp = String(patch.hosting_platform).trim().toLowerCase();
    if (!PLATFORM_CATALOG[hp]) {
      throw new Error(`Invalid hosting_platform '${patch.hosting_platform}'`);
    }
    cfg.hosting_platform = hp;
  }
  if (patch.cloud_provider != null) {
    const cp = String(patch.cloud_provider).trim().toLowerCase();
    if (!CLOUD_PROVIDERS.includes(cp)) {
      throw new Error(`Invalid cloud_provider '${patch.cloud_provider}'`);
    }
    cfg.cloud_provider = cp;
  }
  if (patch.team_seats != null) {
    cfg.team_seats = Math.max(1, Math.min(10000, Number(patch.team_seats) || 1));
  }
  if (typeof patch.current_claude_plan === "string" && patch.current_claude_plan.trim()) {
    cfg.current_claude_plan = patch.current_claude_plan.trim();
  }
  if (Array.isArray(patch.enabled_departments) && patch.enabled_departments.length > 0) {
    const valid = patch.enabled_departments.filter((id) => WORKFORCE_DEPARTMENTS.some((d) => d.id === id));
    if (valid.length === 0) throw new Error("enabled_departments must contain at least one valid department id");
    cfg.enabled_departments = valid;
  }
  if (typeof patch.onboarding_completed === "boolean") {
    cfg.onboarding_completed = patch.onboarding_completed;
  }
  if (typeof patch.hide_developer_surfaces === "boolean") {
    cfg.hide_developer_surfaces = patch.hide_developer_surfaces;
  }

  const saved = saveConfig(cfg, { aitherHome, env });
  return { ...getBusinessStatus({ aitherHome, env }), config_path: saved.path };
}

function migrateClaudeInline(payload = {}, { aitherHome = null, env = process.env } = {}) {
  const home = resolveAitherHome(aitherHome, env);
  const brainDir = path.join(home, "company-brain", "imported-from-claude");
  fs.mkdirSync(brainDir, { recursive: true });

  const written = [];
  const mcpConnectors = [];
  let projectsImported = 0;
  let conversationsImported = 0;
  let instructionsImported = 0;
  let secretsRedacted = 0;

  const writeDoc = (collection, slug, title, kind, markdown) => {
    const dir = path.join(brainDir, collection);
    fs.mkdirSync(dir, { recursive: true });
    const file = path.join(dir, `${slug}.md`);
    fs.writeFileSync(file, markdown, "utf8");
    const sha = nodeCrypto.createHash("sha256").update(markdown, "utf8").digest("hex").slice(0, 16);
    written.push({ kind, collection, title, path: file, sha256_short: sha });
  };

  if (Array.isArray(payload.projects)) {
    payload.projects.forEach((proj, idx) => {
      if (!proj || typeof proj !== "object") return;
      const title = String(proj.name || proj.title || `Claude Project ${idx + 1}`).trim();
      const desc = redactSensitiveText(String(proj.description || ""));
      const tpl = redactSensitiveText(String(proj.prompt_template || proj.custom_instructions || ""));
      secretsRedacted += desc.redactions + tpl.redactions;
      if (tpl.text.trim()) instructionsImported += 1;
      const md = [
        `# ${title}`,
        "",
        "*Imported privately from Claude Projects into Company Brain & AitherOne.*",
        desc.text.trim() ? `\n## Overview\n\n${desc.text.trim()}` : "",
        tpl.text.trim() ? `\n## Operating Instructions\n\n${tpl.text.trim()}` : "",
        "",
      ].join("\n");
      writeDoc("proposals_and_sops", `project-${normalizeSlug(title)}`, title, "project", md);
      projectsImported += 1;
    });
  }

  if (Array.isArray(payload.conversations)) {
    payload.conversations.slice(0, 500).forEach((conv, idx) => {
      if (!conv || typeof conv !== "object") return;
      const msgs = Array.isArray(conv.chat_messages) ? conv.chat_messages : Array.isArray(conv.messages) ? conv.messages : [];
      if (msgs.length === 0) return;
      const title = String(conv.name || conv.title || `Conversation ${idx + 1}`).trim();
      const lines = [`# ${title}`, "", "*Imported privately from Claude chat history.*", ""];
      for (const m of msgs) {
        if (!m || typeof m !== "object") continue;
        const txt = typeof m.text === "string" ? m.text : typeof m.content === "string" ? m.content : "";
        if (!txt.trim()) continue;
        const clean = redactSensitiveText(txt.trim());
        secretsRedacted += clean.redactions;
        const who = /^(human|user)$/i.test(String(m.sender || m.role || "user")) ? "Owner" : "Prior Assistant";
        lines.push(`**${who}:** ${clean.text}`, "");
      }
      writeDoc("docs_and_notes", `chat-${String(idx + 1).padStart(3, "0")}-${normalizeSlug(title)}`, title, "conversation", lines.join("\n"));
      conversationsImported += 1;
    });
  }

  if (typeof payload.claude_md === "string" && payload.claude_md.trim()) {
    const clean = redactSensitiveText(payload.claude_md.trim());
    secretsRedacted += clean.redactions;
    instructionsImported += 1;
    writeDoc(
      "company_brain",
      "claude-md-rules",
      "Business Rules (from CLAUDE.md)",
      "claude_md",
      `# Business Rules (Migrated from CLAUDE.md)\n\n${clean.text}\n`,
    );
  }

  if (payload.desktop_config && typeof payload.desktop_config === "object" && payload.desktop_config.mcpServers) {
    for (const [name, cfg] of Object.entries(payload.desktop_config.mcpServers)) {
      if (!cfg || typeof cfg !== "object") continue;
      const safeEnv = {};
      if (cfg.env && typeof cfg.env === "object") {
        for (const [k, v] of Object.entries(cfg.env)) {
          if (SENSITIVE_ENV_KEY_RE.test(k)) {
            safeEnv[k] = `vault:aither-secrets/${normalizeSlug(name)}/${k.toLowerCase()}`;
            secretsRedacted += 1;
          } else {
            const clean = redactSensitiveText(String(v));
            secretsRedacted += clean.redactions;
            safeEnv[k] = clean.text;
          }
        }
      }
      mcpConnectors.push({
        name,
        command: String(cfg.command || ""),
        args: Array.isArray(cfg.args) ? cfg.args.map((a) => redactSensitiveText(String(a)).text) : [],
        env: safeEnv,
      });
    }
  }

  if (written.length === 0 && mcpConnectors.length === 0) {
    throw new Error("Provide projects, conversations, desktop_config, or claude_md to import.");
  }

  let mcpBridgePath = "";
  if (mcpConnectors.length > 0) {
    mcpBridgePath = path.join(home, "imported-claude-mcp.json");
    fs.writeFileSync(
      mcpBridgePath,
      JSON.stringify({ schema_version: "1.0.0", cloud_egress_bytes: 0, connectors: mcpConnectors }, null, 2) + "\n",
      { mode: 0o600 },
    );
  }

  const aitheroneDir = path.join(home, "aitherone");
  fs.mkdirSync(aitheroneDir, { recursive: true });
  const indexPath = path.join(aitheroneDir, "claude-import-index.json");
  const cfg = loadConfig({ aitherHome, env });
  const businessName = String(payload.business_name || cfg.business_name || "My Business").trim();
  const migratedAt = new Date().toISOString();
  fs.writeFileSync(
    indexPath,
    JSON.stringify(
      {
        schema_version: "1.0.0",
        business_name: businessName,
        workspace_slug: cfg.workspace_slug,
        imported_at: migratedAt,
        cloud_egress_bytes: 0,
        documents: written,
        mcp_connectors_count: mcpConnectors.length,
      },
      null,
      2,
    ) + "\n",
    "utf8",
  );

  cfg.claude_import_summary = {
    last_migrated_at: migratedAt,
    projects_imported: projectsImported,
    conversations_imported: conversationsImported,
    instructions_imported: instructionsImported,
    mcp_connectors_imported: mcpConnectors.length,
    secrets_redacted: secretsRedacted,
    documents_written: written.length,
  };
  saveConfig(cfg, { aitherHome, env });

  return {
    ok: true,
    cloud_egress_bytes: 0,
    business_name: businessName,
    brain_output_dir: brainDir,
    aitherone_index_path: indexPath,
    mcp_bridge_path: mcpBridgePath,
    projects_imported: projectsImported,
    conversations_imported: conversationsImported,
    instructions_imported: instructionsImported,
    mcp_connectors_imported: mcpConnectors.length,
    secrets_redacted: secretsRedacted,
    documents_written: written,
  };
}

module.exports = {
  AITHER_LOCAL_MODEL_LADDER,
  CLOUD_PROVIDERS,
  FLAVOR_ID,
  FLAVOR_NAME,
  FLAVOR_VERSION,
  HOSTING_PLATFORMS,
  PLATFORM_CATALOG,
  PRIVACY_MODES,
  WORKFORCE_DEPARTMENTS,
  buildTwinDeploymentPlan,
  buildWorkspaceLinks,
  configureBusiness,
  detectHostHardware,
  getBusinessStatus,
  isBusinessFlavorActive,
  loadConfig,
  migrateClaudeInline,
  normalizeSlug,
  redactSensitiveText,
  resolveAitherHome,
  saveConfig,
  selectLocalModelPosture,
};
