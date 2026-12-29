"use strict";

/**
 * setup-window.cjs — the "Set up Aither" window (Start menu, tray, jump list, `--setup`).
 *
 * All logic lives in setup-wizard.cjs (tested without Electron); this file only wires
 * a sandboxed window to it. The renderer sees six verbs (setup-preload.cjs) and gets
 * back NON-secret summaries: tokens stay in this process, and the password the person
 * types crosses IPC once, is hashed inside awnix and is dropped here.
 */

const fs = require("node:fs");
const path = require("node:path");
const { execFile } = require("node:child_process");
const { BrowserWindow, ipcMain, shell } = require("electron");
const { resolveFleetDistro } = require("./fleet-distro.cjs");
const { createRunnerForPlatform, spawnRun, fallbackCycle, isAwnixHost, resolveSetupTarget, parseWslList } = require("./awnix-provision.cjs");
const { SetupWizard, maintenanceLock } = require("./setup-wizard.cjs");

const REPO_ROOT = process.env.AITHER_REPO_ROOT || process.env.AITHEROS_ROOT || process.env.AITHEROS_REPO_ROOT || "";
const REPO_TOOLS = process.env.AITHER_TOOLS_DIR || process.env.AITHER_REPO_TOOLS || (REPO_ROOT ? path.join(REPO_ROOT, "AitherOS", "dev", "tools") : "");
const FLEET_HOST_SCRIPT = process.env.AWDESK_FLEET_HOST_SCRIPT || (REPO_TOOLS ? path.join(REPO_TOOLS, "fleet_host.py") : "");
const AW_OPS_SCRIPT = REPO_TOOLS ? path.join(REPO_TOOLS, "aw_ops.py") : "";
const PYTHON = process.env.AWDESK_PYTHON || (process.platform === "win32" ? "python" : "python3");
const IDLE_POLL_MS = 60_000;
const IDLE_MAX_MS = 2 * 3600 * 1000;

let win = null;
let wizard = null;
let ipcWired = false;
let deps = {};

function send(channel, payload) {
  if (win && !win.isDestroyed()) win.webContents.send(channel, payload);
}

function execFileP(file, args, opts = {}) {
  return new Promise((resolve) => {
    execFile(file, args, { windowsHide: true, timeout: opts.timeoutMs || 120_000, maxBuffer: 8 << 20 },
      (err, stdout, stderr) => resolve({ code: err ? (typeof err.code === "number" ? err.code : 1) : 0,
        stdout: String(stdout || ""), stderr: String(stderr || "") }));
  });
}

/** Candidate directories that may contain aither-setup resources. */
function setupResourceDirs() {
  return [
    process.resourcesPath && path.join(process.resourcesPath, "aither-setup"),
    path.join(__dirname, "..", "vendor", "aither-setup"),
    path.join(__dirname, "..", "..", "standalone", "bootc"),
  ].filter(Boolean);
}

/** The engine this desk can push into an image that lacks a new-enough aither-setup. */
function engineSource() {
  for (const dir of setupResourceDirs()) {
    const script = path.join(dir, "aither-setup.py");
    const catalogue = path.join(dir, "aither-setup.json");
    if (fs.existsSync(script) && fs.existsSync(catalogue)) {
      return { script: fs.readFileSync(script, "utf8"), catalogue: fs.readFileSync(catalogue, "utf8") };
    }
  }
  return null;
}

/** Bundled aither-setup.json catalogue, even on platforms (e.g. packaged macOS) without aither-setup.py. */
function catalogueSource() {
  for (const dir of setupResourceDirs()) {
    const catalogue = path.join(dir, "aither-setup.json");
    if (fs.existsSync(catalogue)) {
      return fs.readFileSync(catalogue, "utf8");
    }
  }
  return null;
}

/** Maintenance lock + (on the owner's machine) an aw_ops claim other sessions read. */
function setupLock() {
  const m = maintenanceLock();
  let claimId = "";
  return {
    async acquire() {
      if (!(await m.acquire())) return false;
      if (AW_OPS_SCRIPT && fs.existsSync(AW_OPS_SCRIPT)) {
        const r = await execFileP(PYTHON, [AW_OPS_SCRIPT, "claim", "awnix-setup", "--ttl", "60", "--pid", String(process.pid)]);
        claimId = (r.stdout.match(/\b([0-9a-f]{6,})\b/) || [])[1] || "";
      }
      return true;
    },
    async release() {
      await m.release();
      if (claimId && AW_OPS_SCRIPT && fs.existsSync(AW_OPS_SCRIPT)) {
        await execFileP(PYTHON, [AW_OPS_SCRIPT, "release", claimId]);
      }
      claimId = "";
    },
  };
}

/** The safe restart: fleet_host.py cycle when this machine has it, else fallbackCycle (same order). */
function makeCycle(runner) {
  return async (mode = "idle") => {
    if (runner.kind !== "wsl") return { ok: true, note: "nothing to restart on this platform" };
    if (FLEET_HOST_SCRIPT && fs.existsSync(FLEET_HOST_SCRIPT)) {
      const started = Date.now();
      for (;;) {
        const r = await execFileP(PYTHON, [FLEET_HOST_SCRIPT, "cycle", "--execute", "--json"], { timeoutMs: 1_800_000 });
        let res;
        try { res = JSON.parse(r.stdout); } catch { res = null; }
        if (res && res.refused && mode === "idle" && Date.now() - started < IDLE_MAX_MS) {
          send("desk:setup-progress", { event: "phase", phase: "waiting", note: `waiting for a safe moment: ${res.error}` });
          await new Promise((ok) => setTimeout(ok, IDLE_POLL_MS));
          continue;
        }
        if (!res) return { ok: false, error: (r.stderr || r.stdout).trim().slice(-300) || `exit ${r.code}` };
        return { ok: Boolean(res.ok), refused: Boolean(res.refused), error: res.error || "", fallback: res.fallback || "" };
      }
    }
    // No fleet_host.py here: the same ordering (attach task -> assert data mounts).
    return fallbackCycle({ runner, execFile: execFileP });
  };
}

function makeRunner() {
  const engine = engineSource();
  const catText = (engine && engine.catalogue) || catalogueSource();
  let catalogue = null;
  if (catText) {
    try {
      const doc = JSON.parse(catText);
      const defList = Array.isArray(doc.default_capability_profiles) && doc.default_capability_profiles.length
        ? doc.default_capability_profiles
        : ["aither-core"];
      catalogue = {
        default: defList,
        profiles: Object.entries(doc.capability_profiles || {}).map(([id, v]) => ({ id, title: v.title || id })),
        raw: doc,
      };
    } catch { /* fallback inside DarwinRunner */ }
  }
  if (process.platform === "linux" && !isAwnixHost()) return null;
  return createRunnerForPlatform(process.platform, {
    distro: process.platform === "win32" ? resolveFleetDistro().name : undefined,
    catalogue,
  });
}

function getWizard() {
  if (wizard) return wizard;
  const runner = makeRunner();
  if (!runner) return null;
  wizard = new SetupWizard({
    runner, openExternal: (url) => shell.openExternal(url), execFile: execFileP,
    cycle: makeCycle(runner), lock: setupLock(), engineSource,
    setDefaultUidFallback: deps.setDefaultUidFallback,
  });
  wizard.on("log", (m) => console.log("[setup]", m));
  wizard.on("signin-fallback", (e) => send("desk:setup-progress", { event: "signin-fallback", reason: e.reason }));
  return wizard;
}

function mine(event) {
  return Boolean(win && !win.isDestroyed() && event && event.sender === win.webContents);
}

/** Wrap a verb so the renderer gets {ok, value} or {ok:false, error} -- never a stack. */
function verb(fn) {
  return async (event, ...args) => {
    if (!mine(event)) {
      return { ok: false, error: "unauthorized ipc sender", code: "forbidden_sender" };
    }
    try {
      return { ok: true, value: await fn(...args) };
    } catch (e) {
      return { ok: false, error: String(e?.message || e), code: e?.code || "" };
    }
  };
}

function wireIpc() {
  if (ipcWired) return;
  ipcWired = true;
  const need = () => {
    const w = getWizard();
    if (!w) throw new Error("this platform has no Linux side to set up; sign in from the desk instead");
    return w;
  };
  ipcMain.handle("desk:setup-preflight", verb(() => need().preflight()));
  ipcMain.handle("desk:setup-install-engine", verb(() => need().installEngine()));
  ipcMain.handle("desk:setup-signin", verb(() => need().signIn()));
  ipcMain.handle("desk:setup-skip-signin", verb(() => need().skipSignIn()));
  ipcMain.handle("desk:setup-create-account", verb(() => need().createAccount()));
  ipcMain.handle("setup:joinOrg", verb((opts) => {
    const w = getWizard() || new SetupWizard({});
    return w.joinOrg(opts && typeof opts === "object" ? opts : {});
  }));
  ipcMain.handle("desk:setup-apply", verb(async (answers) => {
    const a = answers && typeof answers === "object" ? { ...answers } : {};
    try {
      return await need().apply(a, (ev) => send("desk:setup-progress", ev));
    } finally {
      a.password = "";
    }
  }));
  ipcMain.handle("desk:setup-restart", verb((mode) => need().restart(mode === "now" ? "now" : "idle")));
  ipcMain.handle("desk:setup-verify", verb(() => need().verify()));
  ipcMain.on("desk:setup-done", (event) => {
    if (!mine(event)) return;
    if (deps.openAwsh) deps.openAwsh();
    if (win && !win.isDestroyed()) win.close();
  });
  ipcMain.on("desk:setup-close", (event) => {
    if (!mine(event)) return;
    if (win && !win.isDestroyed()) win.close();
  });
}

function createSetupWindow(options = {}) {
  deps = { ...deps, ...options };
  wireIpc();
  if (win && !win.isDestroyed()) {
    win.show();
    win.focus();
    return win;
  }
  win = new BrowserWindow({
    width: 880, height: 740, minWidth: 640, minHeight: 580, show: false,
    title: "Welcome to AitherOS — Setup", backgroundColor: "#050507", autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "setup-preload.cjs"),
      contextIsolation: true, nodeIntegration: false, sandbox: true,
    },
  });
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (event) => event.preventDefault());
  win.once("ready-to-show", () => {
    win.show();
    win.focus();
  });
  win.on("closed", () => {
    win = null;
    // Never leave the WSL [oobe] terminal waiting on a desk that went away.
    if (wizard) void wizard.prov.markDeskPresent(false).catch(() => {});
  });
  void win.loadFile(path.join(__dirname, "setup-window.html"));
  return win;
}

/**
 * Startup hook: open the wizard by itself when awnix is registered, RUNNING (a status
 * read must never boot a stopped distro), has a new-enough engine and reports not set up.
 * AITHER_SETUP_AUTO=0 turns it off.
 */
/** Where "the setup already offered itself here" is remembered. Owner, 2026-10-03:
 *  "it is now having me set up aitheros all over again??" -- on a machine whose
 *  fleet was already serving, awnix still reports configured:false, so every desk
 *  start (and every restart) popped the wizard again. It offers itself ONCE; after
 *  that it is a palette / jump-list command the owner opens on purpose. */
function autoOfferMarker() {
  try {
    return path.join(require("electron").app.getPath("userData"), "setup-auto-offered.json");
  } catch {
    return null;
  }
}

function alreadyOffered() {
  const marker = autoOfferMarker();
  return Boolean(marker && require("node:fs").existsSync(marker));
}

function rememberOffered() {
  const marker = autoOfferMarker();
  if (!marker) return;
  try {
    require("node:fs").writeFileSync(marker, JSON.stringify({ offeredAt: new Date().toISOString() }));
  } catch (error) {
    console.warn("[desk] could not remember the setup offer:", error?.message || error);
  }
}

async function maybeAutoOpen(options = {}) {
  if (process.env.AITHER_SETUP_AUTO === "0" || process.platform !== "win32") return false;
  if (alreadyOffered()) return false;
  const distro = resolveFleetDistro().name;
  const l = await spawnRun("wsl.exe", ["-l", "--running", "--quiet"], { timeoutMs: 20_000 });
  const running = parseWslList(l.stdout);
  if (!running.includes(distro)) return false;
  const w = getWizard();
  if (!w) return false;
  await w.prov.resolveEngine();
  const st = await w.prov.status();
  if (!st.ok || st.missingCaps.length || st.configured) return false;
  rememberOffered();
  createSetupWindow(options);
  return true;
}

function isSetupWindowOpen() {
  return Boolean(win && !win.isDestroyed());
}

module.exports = { createSetupWindow, maybeAutoOpen, isSetupWindowOpen, engineSource, isAwnixHost, resolveSetupTarget };
