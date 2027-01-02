"use strict";

/**
 * setup-wizard.cjs — "Set up Aither": first-time setup of an AitherOS/awnix machine as
 * ONE window. No terminal, no copied device code, no Linux password prompt by default.
 *
 *   preflight  aither-setup --status/--probe --json (read-only; the distro is not booted
 *              for this unless it is already running or the person clicked)
 *   signIn     the system browser, already logged in to idp.aitherium.com, bounces back
 *              to a loopback listener (desk-oidc.cjs); then two machine sessions are
 *              minted and approved with that bearer — desk@HOST (Windows adk) and
 *              awnix@HOST — and the OIDC token is dropped
 *   apply      maintenance lock + aw_ops claim; password hashed INSIDE awnix; seed and
 *              token over stdin; aither-setup --seed --json-progress; Windows auth.json
 *              (owner-only ACL); wsl --manage --set-default-user
 *   restart    fleet_host.py cycle (safe moment, data disk re-attached BEFORE tiers)
 *   verify     read-only rows: logged in as, default user, daemon, packs, backend
 *
 * Electron-free and dependency-injected; setup-wizard.test.cjs runs it end to end with a
 * fake IdP and a fake wsl.exe. The renderer never holds a token: this object lives in
 * the main process and only returns non-secret summaries.
 */

const EventEmitter = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const oidc = require("./desk-oidc.cjs");
const { Provisioner, ProvisionError, USER_RE, parseWslList } = require("./awnix-provision.cjs");

const MAINT_LOCK = path.join(os.homedir(), ".aither", "wsl-maintenance.lock");
const RENEW_BEFORE_MS = 7 * 24 * 3600 * 1000;
const BRAIN_PRESETS = ["flagship", "assistant", "engineer", "private"];
const COMPANION_IDS = ["vision", "voice", "image"];
const OS_TIERS = Object.freeze(["homeos", "aitheros", "uprizeos", "fairies"]);
const CREATE_ACCOUNT_URL = "https://app.aitherium.com/login?mode=register";
const DEFAULT_JOIN_SERVER_URL = "http://127.0.0.1:47940";
const JOIN_CODE_RE = /^UPRIZE-[A-Z0-9-]{4,48}$/;
const SAFE_ORG_SLUG_RE = /^[a-z0-9][a-z0-9-]{0,31}$/;
const MODEL_ID_RE = /^[a-z0-9][a-z0-9._-]{0,63}$/i;
const AWNIX_INSTALL_COMMAND = "irm https://aitherium.com/awnix.ps1 | iex";
const AWNIX_ALT_INSTALL_COMMAND = "irm https://a30.run/goodbye | iex";

function validateJoinServerUrl(rawUrl) {
  const s = String(rawUrl || "").trim().replace(/\/+$/, "");
  if (!s) return DEFAULT_JOIN_SERVER_URL;
  if (s.length > 512 || /[\r\n\0\s]/.test(s)) {
    throw new WizardError("invalid UprizeOS server URL", "bad_server_url");
  }
  let parsed;
  try {
    parsed = new URL(s);
  } catch {
    throw new WizardError("malformed UprizeOS server URL", "bad_server_url");
  }
  if (parsed.username || parsed.password) {
    throw new WizardError("server URL must not contain credentials", "bad_server_url");
  }
  const host = String(parsed.hostname || "").toLowerCase();
  if (!host) throw new WizardError("server URL must include a hostname", "bad_server_url");
  if (parsed.protocol === "https:") return parsed.origin + parsed.pathname.replace(/\/+$/, "");
  if (parsed.protocol === "http:") {
    const isLoopback = host === "127.0.0.1" || host === "localhost" || host === "::1" || host === "[::1]";
    if (isLoopback) return parsed.origin + parsed.pathname.replace(/\/+$/, "");
    throw new WizardError("remote UprizeOS server URLs must use https:// (http:// is allowed on loopback only)", "bad_server_url");
  }
  throw new WizardError("server URL must use https:// or loopback http://", "bad_server_url");
}

class WizardError extends Error {
  constructor(message, code = "wizard") {
    super(message);
    this.name = "WizardError";
    this.code = code;
  }
}

/** adk's AuthStore shape (v1/v2 non-clobbering): preserves sibling profiles & entitlements. */
function mergeAuthStore(existingText, tokenBody, endpoint) {
  let store;
  try { store = JSON.parse(existingText || ""); } catch { store = null; }
  if (!store || typeof store !== "object" || Array.isArray(store) || (store.version !== 1 && store.version !== 2)) {
    store = { version: 1, profiles: {} };
  }
  store.profiles = store.profiles && typeof store.profiles === "object" ? store.profiles : {};
  const user = tokenBody.user || {};
  store.profiles.portal = {
    ...(store.profiles.portal && typeof store.profiles.portal === "object" ? store.profiles.portal : {}),
    endpoint, genesis_url: user.genesis_url || "", token_type: tokenBody.token_type || "bearer",
    access_token: tokenBody.access_token, expires_at: tokenBody.expires_at || "", user,
  };
  store.active_profile = "portal";
  return `${JSON.stringify(store, null, 2)}\n`;
}

const ONBOARDING_STATE_FILE = path.join(os.homedir(), ".aither", "onboarding-state.v1.json");
const FORBIDDEN_ONBOARDING_KEYS = new Set(["access_token", "refresh_token", "device_code", "password", "secret"]);

function sanitizeOnboardingState(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new WizardError("onboarding state must be a JSON object", "bad_onboarding_state");
  }
  const checkForbidden = (obj) => {
    if (!obj || typeof obj !== "object") return;
    for (const [k, v] of Object.entries(obj)) {
      if (FORBIDDEN_ONBOARDING_KEYS.has(k)) {
        throw new WizardError(`forbidden secret key in onboarding state: ${k}`, "secret_in_onboarding_state");
      }
      if (v && typeof v === "object") checkForbidden(v);
    }
  };
  checkForbidden(raw);
  const tier = OS_TIERS.includes(raw.tier) ? raw.tier : "homeos";
  const mode = ["local_only", "hybrid", "cloud"].includes(raw.mode) ? raw.mode : "local_only";
  const surface = ["linux", "desktop", "android", "web"].includes(raw.surface) ? raw.surface : "desktop";
  const defaultStage = { status: "pending", updated_at: null };
  const stagesIn = raw.stages && typeof raw.stages === "object" ? raw.stages : {};
  return {
    schema_version: 1,
    surface,
    tier,
    mode,
    stages: {
      welcome: stagesIn.welcome || defaultStage,
      tier_choice: stagesIn.tier_choice || defaultStage,
      network_or_local: stagesIn.network_or_local || defaultStage,
      pairing: stagesIn.pairing || defaultStage,
      model_or_voice: stagesIn.model_or_voice || defaultStage,
      ready: stagesIn.ready || defaultStage,
    },
    pairing: raw.pairing && typeof raw.pairing === "object" ? raw.pairing : { method: "none", paired_device_ids: [] },
    resume_token_id: typeof raw.resume_token_id === "string" ? raw.resume_token_id.slice(0, 64) : "",
    completed_at: raw.completed_at || null,
    skipped: Boolean(raw.skipped),
  };
}

function readOnboardingState({ file = ONBOARDING_STATE_FILE, fsImpl = fs } = {}) {
  try {
    const parsed = JSON.parse(fsImpl.readFileSync(file, "utf8"));
    return sanitizeOnboardingState(parsed);
  } catch {
    return null;
  }
}

function writeOnboardingState(state, { file = ONBOARDING_STATE_FILE, fsImpl = fs } = {}) {
  const clean = sanitizeOnboardingState(state);
  fsImpl.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.tmp`;
  fsImpl.writeFileSync(tmp, `${JSON.stringify(clean, null, 2)}\n`, { mode: 0o600 });
  if (typeof fsImpl.renameSync === "function") {
    fsImpl.renameSync(tmp, file);
  } else {
    fsImpl.writeFileSync(file, `${JSON.stringify(clean, null, 2)}\n`, { mode: 0o600 });
  }
  return clean;
}

const AUTH_PROFILE_ORDER = Object.freeze(["portal", "cloud", "local"]);

function resolveAuthProfile(storeOrText, { allowLocal = true } = {}) {
  let store = storeOrText;
  if (typeof storeOrText === "string") {
    try { store = JSON.parse(storeOrText); } catch { return null; }
  }
  if (!store || typeof store !== "object") return null;
  const profiles = store.profiles && typeof store.profiles === "object" ? store.profiles : {};
  const order = [];
  for (const name of [store.active_profile, ...AUTH_PROFILE_ORDER, ...Object.keys(profiles)]) {
    if (typeof name === "string" && name && !order.includes(name)) order.push(name);
  }
  for (const name of order) {
    if (!allowLocal && name === "local") continue;
    const profile = profiles[name];
    if (!profile || typeof profile !== "object") continue;
    const accessToken = typeof profile.access_token === "string" ? profile.access_token.trim() : "";
    if (accessToken) return { name, profile, accessToken };
  }
  return null;
}

/**
 * Build the seed aither-setup reads (plan_from_seed). Pure: validates the answers and
 * never carries a plaintext password (the hash is passed in).
 */
function buildSeed(answers, { passwordHash = null, hostname = "" } = {}) {
  const a = answers || {};
  const name = String(a.name || "").trim();
  if (!USER_RE.test(name)) throw new WizardError("choose a user name: lowercase letters, digits, - and _", "bad_name");
  const isLocalMac = a.mode === "local";
  const sudo = (isLocalMac || a.sudo === "nopasswd") ? "nopasswd" : "password";
  let loginPassword;
  if (isLocalMac) {
    loginPassword = "keep";
  } else if (a.locked) {
    if (sudo !== "nopasswd") throw new WizardError("no Linux password is only possible with passwordless sudo", "locked_needs_nopasswd");
    loginPassword = "locked";
  } else if (passwordHash) {
    loginPassword = "hash";
  } else if (a.accountExists || a.reconfigure) {
    loginPassword = "keep";
  } else if (sudo === "password") {
    throw new WizardError("set a password: sudo will ask for it", "password_required");
  } else {
    loginPassword = "keep";
  }
  const user = { name, sudo, login_password: loginPassword };
  if (passwordHash) user.password_hash = passwordHash;
  if (a.mode === "adopt" && a.adoptHome) {
    user.adopt_home = a.adoptHome;
    if (Number.isInteger(a.uid)) user.uid = a.uid;
    if (Number.isInteger(a.gid)) user.adopt_gid = a.gid;
  }
  const inference = { backend: ["local", "mesh", "cloud"].includes(a.inference?.backend) ? a.inference.backend : "local" };
  if (inference.backend === "mesh" && a.inference.url) {
    if (!/^https?:\/\/[^\s'"]+$/.test(a.inference.url)) throw new WizardError("the mesh URL must be http(s)", "bad_url");
    inference.url = a.inference.url;
  }
  if (inference.backend === "local" && a.inference) {
    if (a.inference.preset !== undefined && a.inference.preset !== "") {
      const preset = String(a.inference.preset).trim();
      if (!BRAIN_PRESETS.includes(preset)) throw new WizardError(`unknown brain preset: ${preset}`, "bad_preset");
      inference.preset = preset;
    }
    if (a.inference.model !== undefined && a.inference.model !== "") {
      const model = String(a.inference.model).trim();
      if (!MODEL_ID_RE.test(model)) throw new WizardError(`invalid model id: ${model}`, "bad_model");
      inference.model = model;
    }
    if (Array.isArray(a.inference.companions)) {
      const clean = [...new Set(a.inference.companions.map((c) => String(c).trim()).filter((c) => COMPANION_IDS.includes(c)))];
      inference.companions = clean;
    }
  }
  const skipLogin = Boolean(a.skipLogin || a.loginMode === "skip");
  const restoreDefault = skipLogin ? Boolean(a.restore === true) : a.restore !== false;
  const seed = {
    user, login: { mode: "skip" }, restore: restoreDefault,
    daemon: { enable: a.daemon !== false, identity: "aither" },
    capability_packs: Array.isArray(a.packs) && a.packs.length ? a.packs.map(String) : ["aither-core"],
    agent_packs: Array.isArray(a.agentPacks) ? a.agentPacks.map(String) : [],
    inference, awsh_login: a.awsh !== false, hostname,
  };
  if (a.osTier !== undefined && a.osTier !== null && String(a.osTier).trim() !== "") {
    const osTier = String(a.osTier).trim().toLowerCase();
    if (!OS_TIERS.includes(osTier)) throw new WizardError(`unknown OS experience tier: ${osTier}`, "bad_os_tier");
    seed.os_tier = osTier;
  }
  if (a.reconfigure) seed.reconfigure = true;
  return seed;
}

class SetupWizard extends EventEmitter {
  /**
   * deps: runner (WslRunner|LocalRunner), openExternal(url), fetchImpl, idp, hostname,
   * platform, homeDir, fsImpl, execFile(exe,args) for icacls, cycle(mode) for the
   * restart, lock {acquire(), release()}, engineSource() => {script, catalogue}|null.
   */
  constructor(deps = {}) {
    super();
    this.d = {
      idp: oidc.DEFAULT_IDP, hostname: os.hostname(), platform: process.platform,
      homeDir: os.homedir(), fsImpl: fs, fetchImpl: globalThis.fetch, ...deps,
    };
    this.prov = deps.provisioner || new Provisioner({ runner: deps.runner, log: (m) => this.emit("log", m) });
    this.identity = null;          // non-secret claims only
    this.sessions = null;          // {desk, awnix} device-token bodies (main process only)
    this.orgEnrollment = null;     // non-secret UprizeOS organization enrollment summary
    this.skippedLogin = false;
    this.lastApply = null;
  }

  host() {
    return String(this.d.hostname || "this-pc").split(".")[0].slice(0, 40);
  }

  async preflight() {
    if (this.prov.runner && this.prov.runner.kind === "wsl" && typeof this.prov.runner.host === "function") {
      const list = await this.prov.runner.host(["--list", "--quiet"], { timeoutMs: 20_000 });
      const cleanOut = String(list.stdout || "").replace(/[\0\uFEFF\uFFFD]/g, "");
      const cleanErr = String(list.stderr || "").replace(/[\0\uFEFF\uFFFD]/g, "");
      const combined = `${cleanErr}\n${cleanOut}`;
      const distros = parseWslList(list.stdout);
      const noDistrosMsg = /no installed distributions/i.test(combined);
      const wslMissing = !noDistrosMsg && (
        list.code === 127
        || /not found|ENOENT|not recognized|not installed|0x8007019e|enable.*virtual machine|wsl.*not enabled/i.test(combined)
        || (list.code !== 0 && distros.length === 0)
      );
      const targetDistro = this.prov.runner.distro || "awnix";
      const distroMissing = !wslMissing && !distros.includes(targetDistro);
      if (wslMissing || distroMissing) {
        return {
          ready: false,
          wslMissing,
          distroMissing,
          distro: targetDistro,
          canInstallEngine: false,
          installCommand: AWNIX_INSTALL_COMMAND,
          altInstallCommand: AWNIX_ALT_INSTALL_COMMAND,
          status: { ok: false, installed: false, caps: [], missingCaps: [] },
          message: wslMissing
            ? "Windows Subsystem for Linux (WSL2) is not available on this PC yet. Run the installer in PowerShell to install WSL2 and awnix, then click Check again."
            : `The '${targetDistro}' WSL2 distro is not installed on this PC yet. Run the installer in PowerShell to install awnix, then click Check again.`,
        };
      }
    }
    await this.prov.resolveEngine();
    let status = await this.prov.status();
    if (!status.ok || status.missingCaps.length) {
      return { ready: false, wslMissing: false, distroMissing: false, status,
        canInstallEngine: Boolean(this.d.engineSource && this.d.engineSource()),
        message: status.installed ? "This awnix image's setup engine is too old for the wizard."
          : "This awnix image has no setup engine (aither-setup)." };
    }
    const probe = await this.prov.probe();
    // Tell a waiting WSL [oobe] terminal (aither-setup-wait) that this window is doing
    // the setup, so it asks nothing. Removed when the window closes (setup-window.cjs).
    if (!status.configured) await this.prov.markDeskPresent(true).catch(() => {});
    return { ready: true, status, probe };
  }

  async installEngine() {
    const src = this.d.engineSource && this.d.engineSource();
    if (!src) throw new WizardError("this desk carries no setup engine to install", "no_engine");
    await this.prov.installEngine(src);
    return this.preflight();
  }

  /** Browser sign-in + both machine sessions. Returns the non-secret identity. */
  async signIn({ prompt = "" } = {}) {
    const common = { idp: this.d.idp, openExternal: this.d.openExternal, fetchImpl: this.d.fetchImpl };
    let got;
    try {
      got = await oidc.signInLoopback({ ...common, prompt, ports: this.d.ports, timeoutMs: this.d.loopbackTimeoutMs,
        createServer: this.d.createServer });
    } catch (e) {
      if (!(e instanceof oidc.SignInError) || !["ports_busy", "timeout"].includes(e.code)) throw e;
      if (prompt === "none") throw new WizardError("your Aitherium browser session has ended: sign in again", "reauth");
      this.emit("signin-fallback", { reason: e.code });
      got = await oidc.signInDevice({ ...common, hostname: this.host(), sleep: this.d.sleep, now: this.d.now });
    }
    let bearer = got.accessToken;
    try {
      const mint = (clientName) => oidc.mintMachineSession({ ...common, accessToken: bearer, clientName,
        sleep: this.d.sleep, now: this.d.now });
      const desk = await mint(`desk@${this.host()}`);
      const awnix = await mint(`awnix@${this.host()}`);
      this.sessions = { desk, awnix };
      this.skippedLogin = false;
      this.prov.addSecrets(oidc.secretsOf(desk, awnix, bearer));
    } finally {
      bearer = null;
      got.accessToken = null;
    }
    const c = got.claims || {};
    const u = this.sessions.awnix.user || {};
    this.identity = {
      username: u.username || c.preferred_username || "", email: u.email || c.email || "",
      suggestedName: String(u.username || c.preferred_username || "").toLowerCase().replace(/[^a-z0-9_-]/g, "").slice(0, 32),
      via: got.via, expiresAt: this.sessions.awnix.expires_at || "",
    };
    return this.identity;
  }

  /** Explicit offline / local-only opt-out of Aitherium sign-in. */
  skipSignIn() {
    this.sessions = null;
    this.skippedLogin = true;
    this.identity = { username: "", email: "", suggestedName: "", via: "skip", skipped: true };
    return this.identity;
  }

  /** Open the pinned Aitherium account registration page in the system browser. */
  async createAccount() {
    if (typeof this.d.openExternal !== "function") {
      throw new WizardError("cannot open browser on this host", "no_browser");
    }
    await this.d.openExternal(CREATE_ACCOUNT_URL);
    return { opened: true, url: CREATE_ACCOUNT_URL };
  }

  /** Verify a signed UprizeOS Join Code, install org internal CA cert, and persist awsettings GPO. */
  async joinOrg(opts = {}) {
    const rawCode = String(opts?.code || "").trim().toUpperCase();
    if (!JOIN_CODE_RE.test(rawCode)) {
      throw new WizardError("enter a valid UprizeOS Join Code (e.g. UPRIZE-ACME-XXXX-XXXX)", "bad_join_code");
    }
    const baseUrl = validateJoinServerUrl(opts?.serverUrl ?? opts?.server_url ?? DEFAULT_JOIN_SERVER_URL);
    if (typeof this.d.fetchImpl !== "function") {
      throw new WizardError("HTTP client unavailable on this host", "no_fetch");
    }
    let user = "user";
    try { user = os.userInfo().username || "user"; } catch { /* fallback */ }
    let resp;
    try {
      resp = await this.d.fetchImpl(`${baseUrl}/api/server/join-codes/verify`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          code: rawCode,
          hostname: this.host(),
          os_name: this.d.platform,
          user,
        }),
      });
    } catch (err) {
      throw new WizardError(`could not reach UprizeOS server at ${baseUrl}: ${err?.message || err}`, "join_unreachable");
    }
    let data;
    try { data = await resp.json(); } catch { data = {}; }
    if (!resp.ok || !data || !data.ok || !data.verified) {
      throw new WizardError(String(data?.error || `server rejected join code (HTTP ${resp.status})`), "join_rejected");
    }
    const orgSlug = String(data.org || "").trim().toLowerCase();
    if (!SAFE_ORG_SLUG_RE.test(orgSlug)) {
      throw new WizardError("server returned an invalid organization identifier", "join_invalid_org");
    }
    const orgName = String(data.org_name || orgSlug).trim().slice(0, 120);
    const internalDomain = String(data.internal_domain || `${orgSlug}.internal`).trim().toLowerCase();
    const oidcUrl = String(data.zeroauthy_oidc_url || `https://auth.${internalDomain}/.well-known/openid-configuration`).trim();
    const oidcIssuer = String(data.zeroauthy_issuer || `https://auth.${internalDomain}`).trim();
    const caPem = String(data.org_ca_pem || "").trim();
    const gpo = data.gpo && typeof data.gpo === "object" ? data.gpo : {};

    const f = this.d.fsImpl;
    const cfgDir = path.join(this.d.homeDir, ".config", "awnix");
    let caPath = "";
    if (caPem) {
      const trustDir = path.join(cfgDir, "org-trust");
      caPath = path.join(trustDir, `${orgSlug}-ca.crt`);
      f.mkdirSync(trustDir, { recursive: true });
      const tmpCa = `${caPath}.tmp`;
      f.writeFileSync(tmpCa, `${caPem}\n`, { encoding: "utf8", mode: 0o644 });
      f.renameSync(tmpCa, caPath);
    }

    const gpoPath = path.join(cfgDir, "org-gpo.json");
    const enrolledAt = new Date().toISOString();
    f.mkdirSync(cfgDir, { recursive: true });
    const gpoDoc = {
      schema: "awsettings.org-gpo.v1",
      enrolled: true,
      org: orgSlug,
      org_name: orgName,
      internal_domain: internalDomain,
      server_url: baseUrl,
      zeroauthy_issuer: oidcIssuer,
      zeroauthy_oidc_url: oidcUrl,
      ca_cert_path: caPath,
      ca_fingerprint_sha256: String(data.org_ca_fingerprint || ""),
      include_mesh: Boolean(data.include_mesh),
      gpo,
      enrolled_at: enrolledAt,
    };
    const tmpGpo = `${gpoPath}.tmp`;
    f.writeFileSync(tmpGpo, `${JSON.stringify(gpoDoc, null, 2)}\n`, { encoding: "utf8", mode: 0o600 });
    f.renameSync(tmpGpo, gpoPath);
    if (this.d.platform !== "win32") {
      try { f.chmodSync(gpoPath, 0o600); } catch { /* best effort */ }
    }

    this.orgEnrollment = {
      enrolled: true,
      org: orgSlug,
      orgName,
      internalDomain,
      serverUrl: baseUrl,
      zeroauthyOidcUrl: oidcUrl,
      zeroauthyIssuer: oidcIssuer,
      caCertPath: caPath,
      gpoPath,
      gpo,
      enrolledAt,
    };
    this.skippedLogin = true;
    this.identity = { username: "", email: "", suggestedName: "", via: "org-join", org: orgSlug, orgName };
    return { ...this.orgEnrollment };
  }

  /** %USERPROFILE%\.aither\auth.json for adk/awsettings/AitherConnect on Windows. */
  async writeWindowsAuth(tokenBody) {
    const f = this.d.fsImpl;
    const dir = path.join(this.d.homeDir, ".aither");
    const file = path.join(dir, "auth.json");
    f.mkdirSync(dir, { recursive: true });
    let existing = "";
    try { existing = f.readFileSync(file, "utf8"); } catch { /* first login */ }
    const tmp = `${file}.setup.tmp`;
    f.writeFileSync(tmp, mergeAuthStore(existing, tokenBody, this.d.idp), { encoding: "utf8", mode: 0o600 });
    f.renameSync(tmp, file);
    if (this.d.platform === "win32" && this.d.execFile) {
      const who = process.env.USERNAME || os.userInfo().username;
      const r = await this.d.execFile("icacls", [file, "/inheritance:r", "/grant:r", `${who}:F`]);
      if (r && r.code !== 0) this.emit("log", `icacls on auth.json exited ${r.code}`);
    } else {
      try { f.chmodSync(file, 0o600); } catch { /* best effort */ }
    }
    return file;
  }

  /** WSL default user without a restart: wsl --manage, then the HKCU Lxss fallback. */
  async setDefaultUser(name, uid = 1000) {
    const runner = this.prov.runner;
    if (runner.kind !== "wsl") return { ok: true, via: "n/a" };
    const r = await runner.host(["--manage", runner.distro, "--set-default-user", name], { timeoutMs: 60_000 });
    if (r.code === 0) return { ok: true, via: "wsl --manage" };
    if (this.d.setDefaultUidFallback) {
      const ok = await this.d.setDefaultUidFallback(runner.distro, uid);
      if (ok) return { ok: true, via: "HKCU Lxss DefaultUid" };
    }
    return { ok: false, via: "wsl.conf (after restart)" };
  }

  /**
   * Apply. `answers.password` is used once to hash inside awnix and then dropped from
   * the answers object; the renderer must not keep it either.
   */
  async apply(answers, onEvent = () => {}) {
    const a = answers || {};
    const skipLogin = Boolean(a.skipLogin || a.loginMode === "skip" || this.skippedLogin);
    if (!this.sessions && !skipLogin) throw new WizardError("sign in first", "not_signed_in");
    const lock = this.d.lock;
    const held = lock ? await lock.acquire() : true;
    if (!held) throw new WizardError("another setup or fleet maintenance is running; try again when it finishes", "locked");
    try {
      let passwordHash = null;
      if (a.password && this.prov.runner.kind !== "darwin") {
        onEvent({ event: "phase", phase: "password" });
        passwordHash = await this.prov.hashPassword(a.password);
      }
      if (answers && typeof answers === "object") answers.password = "";
      const seed = buildSeed({ ...a, skipLogin }, { passwordHash, hostname: "" });
      onEvent({ event: "phase", phase: "engine" });
      const awnixToken = skipLogin ? null : this.sessions.awnix;
      const done = await this.prov.apply(seed, awnixToken, onEvent);
      onEvent({ event: "phase", phase: "windows" });
      if (!skipLogin && this.sessions?.desk) {
        const authFile = await this.writeWindowsAuth(this.sessions.desk);
        onEvent({ event: "step", step: "windows sign-in", ok: true, note: `${authFile} (owner-only)` });
      } else {
        onEvent({ event: "step", step: "windows sign-in", ok: null, note: "skipped (local-only / offline mode)" });
      }
      const du = await this.setDefaultUser(seed.user.name, seed.user.uid || 1000);
      onEvent({ event: "step", step: "default login", ok: du.ok, note: `${seed.user.name} via ${du.via}` });
      this.lastApply = {
        user: seed.user.name, sudoMode: seed.user.sudo, adoptHome: seed.user.adopt_home || "",
        uid: seed.user.uid || 1000, skippedLogin: skipLogin, platform: this.d.platform,
        ...(seed.os_tier ? { osTier: seed.os_tier } : {}),
        needsRestart: Boolean(done.needs_restart) || !du.ok,
        restartReasons: [...(done.restart_reasons || []), ...(du.ok ? [] : ["default user needs a restart"])],
      };
      return { ...this.lastApply };
    } finally {
      // Seed + token go now. desk-present stays until the window closes: a failed apply
      // shows "try again" here, and the [oobe] terminal must not start its own setup.
      await this.prov.clearStaging().catch(() => {});
      if (lock) await lock.release();
    }
  }

  async restart(mode = "idle") {
    if (!this.d.cycle) throw new WizardError("no restart runner in this desk", "no_cycle");
    return this.d.cycle(mode);
  }

  async verify() {
    const la = this.lastApply;
    if (!la) throw new WizardError("nothing applied yet", "not_applied");
    const rows = await this.prov.verify(la);
    if (la.skippedLogin) {
      rows.push({
        id: "windows-auth",
        label: "signed in locally (adk, awsettings, AitherConnect)",
        ok: null,
        detail: "skipped (local-only / offline mode)",
      });
    } else {
      const auth = path.join(this.d.homeDir, ".aither", "auth.json");
      let ok;
      try { ok = Boolean(resolveAuthProfile(this.d.fsImpl.readFileSync(auth, "utf8"))); } catch { ok = false; }
      rows.push({ id: "windows-auth", label: "signed in on Windows (adk, awsettings, AitherConnect)", ok, detail: ok ? auth : "missing" });
    }
    return rows;
  }

  /** Silent re-mint (prompt=none) when a machine session is within 7 days of expiry. */
  static needsRenewal(expiresAt, now = Date.now()) {
    const t = Date.parse(expiresAt || "");
    return Number.isFinite(t) && t - now < RENEW_BEFORE_MS;
  }

  async renew() {
    await this.signIn({ prompt: "none" });
    await this.prov.renewToken(this.sessions.awnix);
    await this.writeWindowsAuth(this.sessions.desk);
    return { renewed: true, expiresAt: this.identity.expiresAt };
  }
}

/** The fleet maintenance lock fleet_host.py and Fleet Control honour (fresh = < 6 h). */
function maintenanceLock({ file = MAINT_LOCK, fsImpl = fs, now = Date.now } = {}) {
  let mine = false;
  return {
    async acquire() {
      try {
        const st = fsImpl.statSync(file);
        if (now() - st.mtimeMs < 6 * 3600 * 1000) return false;
      } catch { /* absent */ }
      fsImpl.mkdirSync(path.dirname(file), { recursive: true });
      fsImpl.writeFileSync(file, JSON.stringify({ owner: "awdesk-setup", pid: process.pid, at: new Date(now()).toISOString() }));
      mine = true;
      return true;
    },
    async release() {
      if (!mine) return;
      mine = false;
      try { fsImpl.unlinkSync(file); } catch { /* gone */ }
    },
  };
}

module.exports = {
  SetupWizard, WizardError, ProvisionError, buildSeed, mergeAuthStore, resolveAuthProfile,
  AUTH_PROFILE_ORDER, maintenanceLock, MAINT_LOCK, BRAIN_PRESETS, COMPANION_IDS, OS_TIERS,
  CREATE_ACCOUNT_URL, DEFAULT_JOIN_SERVER_URL, JOIN_CODE_RE, validateJoinServerUrl,
  AWNIX_INSTALL_COMMAND, AWNIX_ALT_INSTALL_COMMAND,
  ONBOARDING_STATE_FILE, sanitizeOnboardingState, readOnboardingState, writeOnboardingState,
};
