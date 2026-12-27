"use strict";

/**
 * awnix-provision.cjs — the desk's hands inside awnix for "Set up Aither".
 *
 * The ONE provisioning engine is aither-setup (.DEPLOYMENT/standalone/bootc/
 * aither-setup.py) driven by a seed; this module only moves data to it safely:
 *
 *   - every root action is an ARGV (`wsl.exe -d <distro> -u root --exec <argv>`, or
 *     `pkexec <argv>` on a Linux desktop). No shell string is ever built from input.
 *   - secrets travel on STDIN only: the password to `openssl passwd -6 -stdin` (only
 *     the crypt hash comes back), the machine token to `install -m600 /dev/stdin` on
 *     tmpfs (/run/aither-setup), which aither-setup shreds after storing it 0600.
 *   - `--json-progress` NDJSON is parsed line by line and every event is REDACTED
 *     against the token strings before it reaches a listener or a log.
 *
 * Electron-free; the runner is injected so awnix-provision.test.cjs drives it with a
 * fake wsl.exe.
 */

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { redact } = require("./desk-oidc.cjs");

const RUN_DIR = "/run/aither-setup";
const SEED_PATH = `${RUN_DIR}/seed.json`;
const TOKEN_PATH = `${RUN_DIR}/token`;
const DESK_PRESENT = `${RUN_DIR}/desk-present`;
/** Where the desk installs its own copy of the engine when the image's is too old. */
const DESK_ENGINE_DIR = "/usr/local/lib/aither-setup";
const DESK_ENGINE = `${DESK_ENGINE_DIR}/aither-setup`;
/** What the wizard needs from `aither-setup --status --json`.caps. */
const REQUIRED_CAPS = Object.freeze(["seed", "progress_json", "probe", "sudo_mode", "login_password"]);

class ProvisionError extends Error {
  constructor(message, detail = {}) {
    super(message);
    this.name = "ProvisionError";
    Object.assign(this, detail);
  }
}

/** Spawn helper: argv in, {code, stdout, stderr} out; stdin written then closed. */
function spawnRun(exe, args, { input, timeoutMs = 120_000, onStdoutLine, spawnImpl = spawn, env } = {}) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawnImpl(exe, args, { windowsHide: true, env: env || process.env, stdio: ["pipe", "pipe", "pipe"] });
    } catch (e) {
      resolve({ code: 127, stdout: "", stderr: String(e?.message || e) });
      return;
    }
    let stdout = "";
    let stderr = "";
    let partial = "";
    const t = setTimeout(() => {
      try { child.kill(); } catch { /* gone */ }
    }, timeoutMs);
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", (d) => {
      stdout += d;
      if (onStdoutLine) {
        partial += d;
        let i;
        while ((i = partial.indexOf("\n")) >= 0) {
          const line = partial.slice(0, i).replace(/\r$/, "");
          partial = partial.slice(i + 1);
          if (line.trim()) onStdoutLine(line);
        }
      }
    });
    child.stderr.on("data", (d) => { stderr += d; });
    child.on("error", (e) => { clearTimeout(t); resolve({ code: 127, stdout, stderr: stderr + String(e?.message || e) }); });
    child.on("close", (code) => {
      clearTimeout(t);
      if (onStdoutLine && partial.trim()) onStdoutLine(partial.replace(/\r$/, ""));
      resolve({ code: code ?? 1, stdout, stderr });
    });
    if (input !== undefined) child.stdin.end(input);
    else child.stdin.end();
  });
}

/** Windows: root inside the WSL distro. The Windows user who registered it already is root there. */
class WslRunner {
  constructor({ distro = "awnix", exe = "wsl.exe", spawnImpl = spawn } = {}) {
    this.distro = distro;
    this.exe = exe;
    this.spawnImpl = spawnImpl;
    this.kind = "wsl";
  }

  argv(cmd, { user = "root" } = {}) {
    return ["-d", this.distro, ...(user ? ["-u", user] : []), "--exec", ...cmd.map(String)];
  }

  run(cmd, opts = {}) {
    return spawnRun(this.exe, this.argv(cmd, opts), { ...opts, spawnImpl: this.spawnImpl });
  }

  /** Windows-side wsl.exe verbs (not inside the distro). */
  host(args, opts = {}) {
    return spawnRun(this.exe, args.map(String), { ...opts, spawnImpl: this.spawnImpl });
  }
}

/** Linux desktop: one native polkit prompt (pkexec) is the OS's own admin consent. */
class LocalRunner {
  constructor({ spawnImpl = spawn, elevate = "pkexec" } = {}) {
    this.spawnImpl = spawnImpl;
    this.elevate = elevate;
    this.kind = "local";
  }

  run(cmd, opts = {}) {
    const { user = "root" } = opts;
    const c = cmd.map(String);
    if (user === "root") return spawnRun(this.elevate, c, { ...opts, spawnImpl: this.spawnImpl });
    return spawnRun(c[0], c.slice(1), { ...opts, spawnImpl: this.spawnImpl });
  }

  host() {
    return Promise.resolve({ code: 0, stdout: "", stderr: "" });
  }
}

function defaultWhich(bin, env = process.env) {
  const dirs = [
    ...String(env.PATH || "/usr/local/bin:/usr/bin:/bin").split(path.delimiter),
    DESK_ENGINE_DIR,
  ].filter(Boolean);
  for (const dir of dirs) {
    const full = path.join(dir, bin);
    try {
      fs.accessSync(full, fs.constants.X_OK);
      return full;
    } catch { /* next */ }
  }
  return "";
}

function defaultMacCatalogue() {
  return {
    default: ["aither-core"],
    profiles: [
      { id: "aither-core", title: "Aither Core: Aither agent, core tools, core skills, local secrets vault" },
    ],
    raw: {
      default_capability_profiles: ["aither-core"],
      capability_profiles: {
        "aither-core": {
          title: "Aither Core: Aither agent, core tools, core skills, local secrets vault",
          packs: ["aither-core", "core-tools", "core-skills", "secrets-pack"],
        },
      },
    },
  };
}

/** macOS: local user-space configuration under ~/.aither and ~/.config/aither (no Linux root/WSL). */
class DarwinRunner {
  constructor({ homeDir, fsImpl = fs, user, hostname, arch = process.arch, which = defaultWhich, catalogue = null } = {}) {
    this.kind = "darwin";
    this.homeDir = homeDir || os.homedir();
    this.fsImpl = fsImpl;
    const rawUser = user || (() => { try { return os.userInfo().username; } catch { return "user"; } })();
    const cleanUser = String(rawUser || "user").toLowerCase().replace(/[^a-z0-9_-]/g, "").slice(0, 32);
    this.user = /^[a-z_]/.test(cleanUser) ? cleanUser : "user";
    this.hostname = hostname || os.hostname();
    this.arch = arch;
    this.which = which;
    this.catalogue = catalogue;
  }

  run() {
    return Promise.resolve({ code: 0, stdout: "", stderr: "" });
  }

  host() {
    return Promise.resolve({ code: 0, stdout: "", stderr: "" });
  }
}

function createRunnerForPlatform(platform = process.platform, opts = {}) {
  if (platform === "win32") return new WslRunner({ distro: opts.distro || "awnix", ...opts });
  if (platform === "linux") return new LocalRunner(opts);
  if (platform === "darwin") return new DarwinRunner(opts);
  return null;
}

/** True only on an actual awnix Linux host (detected via /etc/os-release or aither-setup). */
function isAwnixHost({ platform = process.platform, osReleasePath = "/etc/os-release", which = defaultWhich, fsImpl = fs } = {}) {
  if (platform !== "linux") return false;
  try {
    const text = String(fsImpl.readFileSync(osReleasePath, "utf8") || "");
    if (/^(?:ID|VARIANT_ID)=["']?awnix["']?\s*$/im.test(text)) return true;
    if (/^NAME=.*awnix/im.test(text)) return true;
  } catch { /* no os-release */ }
  try {
    if (which && which("aither-setup")) return true;
  } catch { /* not on PATH */ }
  return false;
}

/**
 * Which setup experience `--setup` / `setup.open` should launch on this host:
 * - Windows: Windows WSL2 awnix setup wizard
 * - awnix Linux: native awnix setup wizard
 * - macOS & non-awnix Linux (Ubuntu/Fedora/Arch): POSIX local-stack installer (+ device-connect)
 */
function resolveSetupTarget({ platform = process.platform, isAwnix } = {}) {
  if (platform === "win32") return "setup-wizard";
  if (platform === "linux") {
    const awnix = typeof isAwnix === "boolean" ? isAwnix : isAwnixHost({ platform });
    return awnix ? "setup-wizard" : "local-stack";
  }
  return "local-stack";
}

function parseJsonOut(text) {
  const lines = String(text || "").split(/\r?\n/).filter((l) => l.trim());
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    try {
      return JSON.parse(lines[i]);
    } catch { /* not JSON */ }
  }
  return null;
}

const HASH_RE = /^\$(6|5|y|7)\$[^\s:]+$/;
const USER_RE = /^[a-z_][a-z0-9_-]{0,31}$/;

class Provisioner {
  constructor({ runner, engine = "aither-setup", log = () => {} } = {}) {
    if (!runner) throw new TypeError("runner is required");
    this.runner = runner;
    this.engine = engine;
    this.log = log;
    this.secrets = [];
  }

  /** Every later log line / event is redacted against these. */
  addSecrets(list) {
    for (const s of list || []) if (s && !this.secrets.includes(s)) this.secrets.push(s);
  }

  _log(msg) {
    this.log(redact(msg, this.secrets));
  }

  _probeOpts(extra = {}) {
    return this.runner.kind === "local" ? { user: null, ...extra } : extra;
  }

  /** Prefer an engine the desk installed (newer than the image's) when present. */
  async resolveEngine() {
    if (this.runner.kind === "darwin") {
      this.engine = "local-macos";
      return this.engine;
    }
    const r = await this.runner.run(["test", "-x", DESK_ENGINE], this._probeOpts());
    this.engine = r.code === 0 ? DESK_ENGINE : "aither-setup";
    return this.engine;
  }

  _readDarwinSetupState() {
    const f = this.runner.fsImpl || fs;
    const file = path.join(this.runner.homeDir, ".aither", "setup.json");
    try {
      return JSON.parse(f.readFileSync(file, "utf8"));
    } catch {
      return null;
    }
  }

  _writeDarwinFileAtomic(filePath, content) {
    const f = this.runner.fsImpl || fs;
    const dir = path.dirname(filePath);
    f.mkdirSync(dir, { recursive: true, mode: 0o700 });
    try { f.chmodSync(dir, 0o700); } catch { /* best effort */ }
    const tmp = `${filePath}.setup.tmp`;
    f.writeFileSync(tmp, content, { encoding: "utf8", mode: 0o600 });
    f.renameSync(tmp, filePath);
    try { f.chmodSync(filePath, 0o600); } catch { /* best effort */ }
  }

  async status() {
    if (this.runner.kind === "darwin") {
      const state = this._readDarwinSetupState();
      return {
        ok: true,
        installed: true,
        configured: Boolean(state),
        caps: [...REQUIRED_CAPS],
        missingCaps: [],
        state,
      };
    }
    const r = await this.runner.run([this.engine, "--status", "--json"], this._probeOpts({ timeoutMs: 60_000 }));
    const doc = r.code === 0 ? parseJsonOut(r.stdout) : null;
    if (!doc) {
      return { ok: false, installed: r.code !== 127 && !/not found|No such file/i.test(r.stderr + r.stdout),
        caps: [], missingCaps: [...REQUIRED_CAPS], error: redact((r.stderr || r.stdout).trim().slice(-300), this.secrets) };
    }
    const caps = Array.isArray(doc.caps) ? doc.caps : [];
    return { ok: true, installed: true, configured: Boolean(doc.configured), caps,
      missingCaps: REQUIRED_CAPS.filter((c) => !caps.includes(c)), state: doc.state || null };
  }

  async probe() {
    if (this.runner.kind === "darwin") {
      const state = this._readDarwinSetupState();
      const cat = this.runner.catalogue || defaultMacCatalogue();
      const catalogue = {
        default: Array.isArray(cat.default) && cat.default.length ? cat.default : ["aither-core"],
        profiles: Array.isArray(cat.profiles) && cat.profiles.length ? cat.profiles : defaultMacCatalogue().profiles,
      };
      return {
        version: 1,
        caps: [...REQUIRED_CAPS],
        configured: Boolean(state),
        platform: "darwin",
        wsl: false,
        hostname: this.runner.hostname,
        systemd: null,
        data_mount: null,
        uid1000: null,
        migrated_homes: [],
        gpu: this.runner.arch === "arm64",
        tools: { adk: Boolean(this.runner.which("adk")), awsh: Boolean(this.runner.which("awsh")) },
        suggestion: { mode: "local", name: this.runner.user },
        catalogue,
        mesh_url: process.env.AITHER_MESH_URL || process.env.AITHER_DGX_URL || "",
        state,
      };
    }
    const r = await this.runner.run([this.engine, "--probe", "--json"], this._probeOpts({ timeoutMs: 60_000 }));
    const doc = parseJsonOut(r.stdout);
    if (!doc || doc.error) throw new ProvisionError(`probe failed: ${doc?.error || r.stderr.trim().slice(-200) || `exit ${r.code}`}`);
    return doc;
  }

  /** Install the desk's bundled engine (script + catalogue) when the image lacks it. */
  async installEngine({ script, catalogue }) {
    if (this.runner.kind === "darwin") {
      this.engine = "local-macos";
      return this.engine;
    }
    if (!script || !catalogue) throw new ProvisionError("this desk carries no aither-setup to install");
    for (const [text, path, mode] of [[script, DESK_ENGINE, "755"], [catalogue, `${DESK_ENGINE_DIR}/aither-setup.json`, "644"]]) {
      const r = await this.runner.run(["install", "-D", "-m", mode, "-o", "root", "-g", "root", "/dev/stdin", path],
        { input: String(text).replace(/\r\n/g, "\n") });
      if (r.code !== 0) throw new ProvisionError(`installing ${path} failed: ${r.stderr.trim().slice(-200)}`);
    }
    this.engine = DESK_ENGINE;
    return this.engine;
  }

  /** The plaintext goes in on stdin and never comes back; only the crypt hash does. */
  async hashPassword(password) {
    if (this.runner.kind === "darwin") return null;
    const pw = String(password ?? "");
    if (pw.length < 8) throw new ProvisionError("the password needs at least 8 characters");
    if (/[\r\n]/.test(pw)) throw new ProvisionError("the password cannot contain a line break");
    const r = await this.runner.run(["openssl", "passwd", "-6", "-stdin"], this._probeOpts({ input: `${pw}\n`, timeoutMs: 30_000 }));
    const hash = r.stdout.trim().split(/\r?\n/).pop() || "";
    if (r.code !== 0 || !HASH_RE.test(hash)) throw new ProvisionError("hashing the password inside awnix failed");
    return hash;
  }

  /** Root-only 0600 file from stdin (tmpfs under /run). */
  async writeRootFile(path, text) {
    const r = await this.runner.run(["install", "-D", "-m", "600", "-o", "root", "-g", "root", "/dev/stdin", path],
      { input: text, timeoutMs: 30_000 });
    if (r.code !== 0) throw new ProvisionError(`writing ${path} failed: ${redact(r.stderr.trim().slice(-200), this.secrets)}`);
  }

  async markDeskPresent(on = true) {
    if (this.runner.kind === "darwin") return;
    if (on) await this.writeRootFile(DESK_PRESENT, "awdesk\n");
    else await this.runner.run(["rm", "-f", DESK_PRESENT, SEED_PATH, TOKEN_PATH]);
  }

  /** After an apply: the staged seed + token go; desk-present stays while the window is open. */
  async clearStaging() {
    if (this.runner.kind === "darwin") return;
    await this.runner.run(["rm", "-f", SEED_PATH, TOKEN_PATH]);
  }

  /**
   * Stage the seed + one-shot token, run the engine, stream redacted NDJSON events.
   * Resolves the `done` event; rejects with the engine's `error` event message.
   */
  async apply(seed, tokenBody, onEvent = () => {}) {
    if (!seed || !USER_RE.test(String(seed.user?.name || ""))) throw new ProvisionError("seed: invalid user name");
    if (seed.user.password) throw new ProvisionError("seed: plaintext password refused");
    if (tokenBody?.access_token) this.addSecrets([tokenBody.access_token]);

    if (this.runner.kind === "darwin") {
      const signedIn = Boolean(tokenBody?.access_token);
      const home = this.runner.homeDir;
      const hostShort = String(this.runner.hostname || "macos").split(".")[0].toLowerCase().replace(/[^a-z0-9_-]/g, "") || "macos";
      const userObj = tokenBody?.user || {};
      const tenant = String(userObj.tenant_slug || "aitherium").toLowerCase().replace(/[^a-z0-9_-]/g, "") || "aitherium";
      const uname = String(userObj.username || seed.user.name || "user").toLowerCase().replace(/[^a-z0-9_-]/g, "") || "user";
      const awmScope = `${tenant}:${uname}:${hostShort}`;

      onEvent({ event: "phase", phase: "account" });
      onEvent({ event: "step", step: "local profile", ok: true, note: `macOS user ${seed.user.name}` });

      onEvent({ event: "phase", phase: "agent" });
      const rawInf = seed.inference || { backend: "local" };
      const effInf = { ...rawInf };
      let infOk = true;
      let infNote = effInf.backend || "local";
      if (effInf.backend === "cloud" && !signedIn) {
        effInf.backend = "local";
        infOk = null;
        infNote = "cloud requested without sign-in; kept local";
      }
      const envLines = [
        `AITHERIDENTITY_URL=${tokenBody?.endpoint || "https://idp.aitherium.com"}`,
        `AWM_SCOPE=${awmScope}`,
        `AITHER_LLM_BACKEND=${effInf.backend || "local"}`,
      ];
      if (effInf.backend === "mesh" && effInf.url) {
        envLines.push(`AITHER_LLM_BASE_URL=${effInf.url}`);
        envLines.push(`AITHER_DGX_URL=${effInf.url}`);
      } else if (effInf.backend === "cloud" && signedIn) {
        envLines.push("AITHER_CLOUD_MODE=cloud");
      }
      if (effInf.preset) envLines.push(`AITHER_LOCAL_PRESET=${effInf.preset}`);
      if (effInf.model) envLines.push(`AITHER_LOCAL_MODEL=${effInf.model}`);
      if (Array.isArray(effInf.companions) && effInf.companions.length) {
        envLines.push(`AITHER_LOCAL_COMPANIONS=${effInf.companions.join(",")}`);
      }
      const envFile = path.join(home, ".config", "aither", "agent.env");
      this._writeDarwinFileAtomic(envFile, `${envLines.join("\n")}\n`);
      onEvent({ event: "step", step: "inference", ok: infOk, note: infNote });

      const catRaw = (this.runner.catalogue && this.runner.catalogue.raw) || defaultMacCatalogue().raw;
      const capMap = (catRaw && catRaw.capability_profiles) || {};
      const aliasMap = { "customer-core": "aither-core" };
      const requestedProfiles = Array.isArray(seed.capability_packs) && seed.capability_packs.length
        ? seed.capability_packs
        : ["aither-core"];
      const normProfiles = requestedProfiles.map((p) => aliasMap[p] || p);
      const resolvedPacks = [];
      for (const prof of normProfiles) {
        const entry = capMap[prof];
        const list = (entry && Array.isArray(entry.packs)) ? entry.packs : [prof];
        for (const pid of list) if (!resolvedPacks.includes(pid)) resolvedPacks.push(pid);
      }
      const packsDoc = {
        version: 1,
        source: "desk-setup-macos",
        capability_profiles: normProfiles,
        packs: resolvedPacks,
        agent_packs: Array.isArray(seed.agent_packs) ? seed.agent_packs : [],
        entitled_packs: Array.isArray(tokenBody?.packs) ? tokenBody.packs : [],
      };
      this._writeDarwinFileAtomic(path.join(home, ".aither", "packs.json"), `${JSON.stringify(packsDoc, null, 2)}\n`);
      onEvent({ event: "step", step: "capability packs", ok: true, note: `${normProfiles.join(", ")} (${resolvedPacks.length} packs)` });

      const setupDoc = {
        version: 1,
        platform: "darwin",
        completed_at: new Date().toISOString(),
        user: seed.user.name,
        signed_in: signedIn,
        inference: effInf.backend || "local",
        capability_profiles: normProfiles,
        agent_packs: Array.isArray(seed.agent_packs) ? seed.agent_packs : [],
        daemon: Boolean(seed.daemon?.enable),
        awsh_login: Boolean(seed.awsh_login),
        needs_restart: false,
        restart_reasons: [],
      };
      this._writeDarwinFileAtomic(path.join(home, ".aither", "setup.json"), `${JSON.stringify(setupDoc, null, 2)}\n`);

      const doneEv = {
        event: "done",
        user: seed.user.name,
        uid: null,
        sudo_mode: "n/a",
        signed_in: signedIn,
        inference: effInf.backend || "local",
        needs_restart: false,
        restart_reasons: [],
      };
      onEvent(doneEv);
      return doneEv;
    }

    await this.markDeskPresent(true);
    if (tokenBody?.access_token) {
      await this.writeRootFile(TOKEN_PATH, JSON.stringify(tokenBody));
      seed = { ...seed, login: { mode: "token_file", token_file: TOKEN_PATH } };
    }
    await this.writeRootFile(SEED_PATH, JSON.stringify(seed));
    const argv = [this.engine, "--seed", SEED_PATH, "--json-progress", ...(seed.reconfigure ? ["--reconfigure"] : [])];
    let done = null;
    let error = null;
    const r = await this.runner.run(argv, {
      timeoutMs: 1_800_000,
      onStdoutLine: (line) => {
        let ev;
        try {
          ev = JSON.parse(redact(line, this.secrets));
        } catch {
          this._log(`[setup] ${line}`);
          return;
        }
        if (ev.event === "done") done = ev;
        if (ev.event === "error") error = ev;
        onEvent(ev);
      },
    });
    // Whatever happened, no token stays on tmpfs (aither-setup shreds it on success).
    await this.runner.run(["rm", "-f", TOKEN_PATH]);
    if (error) throw new ProvisionError(error.message || "setup failed", { event: error });
    if (r.code !== 0 || !done) {
      throw new ProvisionError(`setup exited ${r.code}: ${redact(r.stderr.trim().slice(-400), this.secrets)}`);
    }
    return done;
  }

  async renewToken(tokenBody) {
    if (!tokenBody?.access_token) throw new ProvisionError("no token to renew with");
    this.addSecrets([tokenBody.access_token]);
    const r = await this.runner.run([this.engine, "--renew-token", "/dev/stdin", "--json"],
      { input: JSON.stringify(tokenBody), timeoutMs: 60_000 });
    const doc = parseJsonOut(r.stdout);
    if (r.code !== 0 || !doc?.renewed) throw new ProvisionError(`renew failed: ${redact(r.stderr.trim().slice(-200), this.secrets)}`);
    return doc;
  }

  /**
   * The Verify screen: each row is {id, label, ok: true|false|null, detail}. null = could
   * not judge (said so, never shown green). Reads only; no row changes anything.
   */
  async verify({ user, sudoMode, adoptHome = "", uid = 1000 }) {
    const rows = [];
    const add = (id, label, ok, detail = "") => rows.push({ id, label, ok, detail: redact(detail, this.secrets) });
    if (this.runner.kind === "darwin") {
      const f = this.runner.fsImpl || fs;
      const home = this.runner.homeDir;
      const setupPath = path.join(home, ".aither", "setup.json");
      let setupDoc = null;
      try { setupDoc = JSON.parse(f.readFileSync(setupPath, "utf8")); } catch { /* missing */ }
      add("setup", "local macOS setup config written", Boolean(setupDoc && setupDoc.platform === "darwin"),
        setupDoc ? setupPath : "setup.json missing");

      const packsPath = path.join(home, ".aither", "packs.json");
      let packs = null;
      try { packs = JSON.parse(f.readFileSync(packsPath, "utf8")); } catch { /* missing */ }
      add("packs", "capability packs recorded", Boolean(packs && Array.isArray(packs.packs) && packs.packs.length > 0),
        packs ? `${(packs.capability_profiles || []).join(", ")} (${(packs.packs || []).length} packs)` : "packs.json missing");

      const envPath = path.join(home, ".config", "aither", "agent.env");
      let envText = "";
      try { envText = f.readFileSync(envPath, "utf8"); } catch { /* missing */ }
      const backend = (envText.match(/^AITHER_LLM_BACKEND=(.*)$/m) || [])[1] || "";
      const base = (envText.match(/^AITHER_LLM_BASE_URL=(.*)$/m) || [])[1] || "";
      if (base) {
        add("backend", `inference backend configured (${base})`, null, "mesh endpoint judged at first use");
      } else {
        add("backend", `inference backend: ${backend || "unknown"}`, backend ? null : false,
          backend ? "local/auto: judged by the agent at first use" : "agent.env missing");
      }

      const awshPath = this.runner.which("awsh");
      add("awsh", "awsh on your login PATH", awshPath ? true : null, awshPath || "awsh not installed yet");
      return rows;
    }
    const run = (cmd, opts) => this.runner.run(cmd, { timeoutMs: 60_000, ...opts });
    if (this.runner.kind === "wsl") {
      const w = await run(["whoami"], { user: null });
      add("default-user", `awnix logs you in as ${user}`, w.code === 0 ? w.stdout.trim() === user : null, w.stdout.trim() || w.stderr.trim());
    }
    const id = await run(["id", "-u", user]);
    add("uid", `${user} is uid ${uid}`, id.code === 0 ? Number(id.stdout.trim()) === Number(uid) : false, id.stdout.trim());
    if (adoptHome) {
      const f = await run(["findmnt", "-no", "SOURCE", "--target", `/home/${user}`]);
      add("home", "your home is the migrated one on the data disk",
        f.code === 0 ? /fleet-src|\[\/home\//.test(f.stdout) || f.stdout.includes(adoptHome) : null, f.stdout.trim());
    }
    const s = await run(["runuser", "-u", user, "--", "sudo", "-n", "true"]);
    const passwordless = s.code === 0;
    add("sudo", sudoMode === "nopasswd" ? "sudo without a password (you chose this)" : "sudo asks for your password",
      sudoMode === "nopasswd" ? passwordless : !passwordless);
    const d = await run(["systemctl", "--user", `--machine=${user}@`, "is-active", "aither-agent.service"]);
    add("daemon", "your agent runs in the background", d.stdout.trim() === "active", d.stdout.trim());
    const a = await run(["runuser", "-u", user, "--", "env", `HOME=/home/${user}`, "adk", "whoami"]);
    add("signed-in", "signed in to Aitherium inside awnix", a.code === 0 ? !/not (logged|signed) in/i.test(a.stdout) : (a.code === 127 ? null : false),
      a.stdout.trim().split(/\r?\n/)[0] || "");
    const p = await run(["cat", `/home/${user}/.aither/packs.json`]);
    let packs = null;
    try { packs = JSON.parse(p.stdout); } catch { /* none */ }
    add("packs", "capability packs recorded", packs ? Array.isArray(packs.packs) && packs.packs.length > 0 : false,
      packs ? `${(packs.capability_profiles || []).join(", ")} (${(packs.packs || []).length} packs)` : "");
    const sh = await run(["runuser", "-l", user, "-c", "command -v awsh"]);
    add("awsh", "awsh on your login PATH", sh.code === 0 ? true : null, sh.stdout.trim() || "awsh not installed yet");
    const env = await run(["cat", `/home/${user}/.config/aither/agent.env`]);
    const backend = (env.stdout.match(/^AITHER_LLM_BACKEND=(.*)$/m) || [])[1] || "";
    const base = (env.stdout.match(/^AITHER_LLM_BASE_URL=(.*)$/m) || [])[1] || "";
    if (base) {
      const cleanBase = base.trim();
      if (!/^https?:\/\/[^\s'"]+$/i.test(cleanBase)) {
        add("backend", "inference backend URL invalid", false, "AITHER_LLM_BASE_URL must be an http(s) URL");
      } else {
        const c = await run(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}", "-m", "8", "--", `${cleanBase.replace(/\/+$/, "")}/models`]);
        const code = Number(c.stdout.trim());
        add("backend", `inference backend answers (${cleanBase})`, c.code === 0 ? code > 0 && code < 500 : null, `HTTP ${c.stdout.trim()}`);
      }
    } else {
      add("backend", `inference backend: ${backend || "unknown"}`, backend ? null : false,
        backend ? "local/auto: judged by the agent at first use" : "agent.env missing");
    }
    return rows;
  }
}

/** Parse `wsl.exe --list --quiet` output even when UTF-16LE BOM/NULs are decoded as UTF-8. */
function parseWslList(stdout) {
  return String(stdout || "")
    .replace(/[\0\uFEFF\uFFFD]/g, "")
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
}

/** fleet_host.py DEFAULT_ATTACH_TASK / DEFAULT_BIND_DIRS (the machine's data disk). */
const ATTACH_TASK = "AitherOS-AttachFleetData";
const DATA_DIRS = Object.freeze(["/var/lib/containers", "/etc/containers/systemd", "/etc/containers/networks",
  "/etc/aither", "/var/lib/aither"]);
const MOUNT_ASSERT_RC = 42;
/** Constant script (no input interpolated): all data dirs mounted, re-running the attach unit once if not. */
const MOUNT_ASSERT = `ok() { for d in ${DATA_DIRS.join(" ")}; do mountpoint -q $d || return 1; done; }; `
  + "systemctl is-system-running --wait >/dev/null 2>&1; ok && exit 0; "
  + "systemctl restart aither-attach-fleet-data.service 2>/dev/null; "
  + `for i in $(seq 60); do ok && exit 0; sleep 2; done; exit ${MOUNT_ASSERT_RC}`;

/**
 * The restart when this machine has no fleet_host.py (an installed desk away from the
 * repo). Same ordering as fleet_host.py cycle: when the data-disk task exists it is
 * ENDED, the distro terminated, the task RUN (it re-attaches the vhdx), and the data
 * mounts ASSERTED before this reports success. Without the task (a customer) it is a
 * plain terminate + boot. execFile(exe, args) -> {code, stdout, stderr}.
 */
async function fallbackCycle({ runner, execFile, attachTask = ATTACH_TASK }) {
  if (runner.kind !== "wsl") return { ok: true, note: "nothing to restart on this platform" };
  const q = await execFile("schtasks", ["/query", "/tn", attachTask]);
  const hasTask = q.code === 0;
  if (hasTask) await execFile("schtasks", ["/end", "/tn", attachTask]);   // best effort
  const t = await runner.host(["--terminate", runner.distro], { timeoutMs: 120_000 });
  if (t.code !== 0) return { ok: false, error: `wsl --terminate exited ${t.code}` };
  if (hasTask) {
    const r = await execFile("schtasks", ["/run", "/tn", attachTask]);
    if (r.code !== 0) return { ok: false, error: `could not start ${attachTask} (exit ${r.code}); awnix was not booted` };
    const m = await runner.run(["sh", "-c", MOUNT_ASSERT], { timeoutMs: 600_000 });
    if (m.code !== 0) {
      return { ok: false, dataDisk: false,
        error: "awnix restarted but the fleet data disk is not mounted; nothing was started on it" };
    }
    return { ok: true, dataDisk: true, note: "data disk re-attached and mounted" };
  }
  const b = await runner.run(["systemctl", "is-system-running", "--wait"], { timeoutMs: 300_000 });
  return { ok: ["running", "degraded"].includes(b.stdout.trim()), note: b.stdout.trim() };
}

module.exports = {
  ATTACH_TASK, DATA_DIRS, MOUNT_ASSERT, fallbackCycle,
  RUN_DIR, SEED_PATH, TOKEN_PATH, DESK_PRESENT, DESK_ENGINE, DESK_ENGINE_DIR, REQUIRED_CAPS,
  ProvisionError, spawnRun, WslRunner, LocalRunner, DarwinRunner, createRunnerForPlatform,
  Provisioner, parseJsonOut, parseWslList, HASH_RE, USER_RE, isAwnixHost, resolveSetupTarget,
};
