"use strict";

/**
 * encasing-shell.cjs — Cross-platform Switchable Encasing OS Shell & Multi-Ring Fairy Radial Constellation.
 *
 * Parity across Windows 11 & Linux (awnix):
 *   - Windows (win32): spawns borderless Aitherium Obsidian Left Rail (236px) & Right awconnect Sidecar (328px)
 *     and registers BOTH via Win32 SHAppBarMessage (win-appbar.cjs) so Windows natively reserves the work area
 *     around your real desktop windows (Chrome, Antigravity, VS Code, Terminal, Games). One hotkey
 *     (Ctrl+Alt+Shift+A) or clicking "⇄ Desktop" calls ABM_REMOVE and restores full-bleed Windows desktop.
 *   - Linux (awnix): delegates Encasing Shell to ~/.local/bin/awnix-shell-mode (Gtk4LayerShell exclusive zones)
 *     and Radial Constellation to ~/.local/bin/awnix-radial if present, else runs the native Electron transparent
 *     Multi-Ring Fairy Radial Constellation directly.
 */

const { execFile, spawn } = require("node:child_process");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const { createWinAppBar, ABE_LEFT, ABE_TOP, ABE_RIGHT, ABE_BOTTOM } = require("./win-appbar.cjs");
const { createLinuxHyprAdapter } = require("./platform/linux-hypr-adapter.cjs");
const { createInputController } = require("./win-input-bridge.cjs");
const fleetPower = require("./fleet-power.cjs");
const winFx = require("./window-fx-win.cjs");
const orbVision = require("./orb-vision.cjs");
const voiceSynth = require("./voice-synth.cjs");
const shellTelemetry = require("./shell-telemetry.cjs");
const harnessBridge = require("./harness-bridge.cjs");
const awCli = require("./aw-cli.cjs");
const { internalCaOptionsForHost } = require("./internal-ca.cjs");
const bgHibernation = require("./background-hibernation.cjs");

function spawnDetached(bin, args, opts = {}) {
  if (process.env.AWNIX_HEADLESS_TEST_GUARD === "1") {
    return { pid: 0, unref() {}, on() {}, kill() {} };
  }
  try {
    const child = spawn(bin, args, { detached: true, stdio: "ignore", ...opts });
    if (child && typeof child.on === "function") child.on("error", () => {});
    if (child && typeof child.unref === "function") child.unref();
    return child;
  } catch {
    return null;
  }
}

function resolveAwkitSurface(filename, { surfacesDir = process.env.AWKIT_SHELL_SURFACES_DIR } = {}) {
  const clean = path.basename(String(filename || ""));
  const candidates = [];
  if (surfacesDir) candidates.push(path.join(String(surfacesDir), clean));
  candidates.push(
    path.join(__dirname, "..", "vendor", "awkit-shell", "surfaces", clean),
    path.join(__dirname, "..", "..", "..", "packages", "awkit-shell", "surfaces", clean),
    path.join(__dirname, "..", "..", "aitheros-ui", "packages", "awkit-shell", "surfaces", clean),
    path.join(__dirname, clean),
  );
  for (const p of candidates) {
    try {
      if (p && fs.existsSync(p)) return p;
    } catch { /* try next */ }
  }
  return path.join(__dirname, clean);
}

function loadAwkitShared(filename) {
  const clean = path.basename(String(filename || ""));
  const candidates = [
    path.join(__dirname, "..", "vendor", "awkit-shell", "shared", clean),
    path.join(__dirname, "..", "..", "..", "packages", "awkit-shell", "shared", clean),
    path.join(__dirname, "..", "..", "aitheros-ui", "packages", "awkit-shell", "shared", clean),
    path.join(__dirname, "shared", clean),
  ];
  for (const p of candidates) {
    try {
      if (p && fs.existsSync(p)) return require(p);
    } catch { /* try next */ }
  }
  return null;
}

const workspaceSync = loadAwkitShared("workspace-sync.js");

function loadAwkitClassifier() {
  const candidates = [
    path.join(__dirname, "..", "vendor", "awkit-shell", "shared", "window-classifier.js"),
    path.join(__dirname, "..", "..", "..", "packages", "awkit-shell", "shared", "window-classifier.js"),
    path.join(__dirname, "..", "..", "aitheros-ui", "packages", "awkit-shell", "shared", "window-classifier.js"),
  ];
  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) return require(p);
    } catch { /* try next */ }
  }
  return {
    isRegularBrowser: (w) => /google chrome|chromium|microsoft edge|firefox|brave/i.test(`${w?.className || ""} ${w?.process || ""} ${w?.title || ""}`),
    isNativeAntigravity: (w) => !/google chrome|chromium|microsoft edge|firefox|brave/i.test(`${w?.className || ""} ${w?.process || ""} ${w?.title || ""}`) && /antigravity/i.test(`${w?.className || ""} ${w?.process || ""} ${w?.title || ""}`),
  };
}

const awkitClassifier = loadAwkitClassifier();

function isUnifiedLinuxShellEnabled() {
  if (process.env.AWKIT_UNIFIED_SHELL === "1") return true;
  try {
    return fs.existsSync(path.join(os.homedir(), ".config", "awnix", "unified-shell"));
  } catch {
    return false;
  }
}

const TOPBAR_HEIGHT = 30;
const HOSTED_APP_PARTITION = "persist:living-desktop";
const WEB_APP_PARTITION = "persist:aither-browser";

function isAitheriumHostedUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ""));
    if (u.protocol !== "https:") return false;
    const host = u.hostname.toLowerCase();
    return host === "aitherium.com" || host.endsWith(".aitherium.com");
  } catch {
    return false;
  }
}

function isAitheriumLoginUrl(rawUrl) {
  if (!isAitheriumHostedUrl(rawUrl)) return false;
  try {
    const u = new URL(String(rawUrl || ""));
    const p = u.pathname.toLowerCase();
    return p === "/login" || p.startsWith("/login/")
      || p === "/auth/login" || p.startsWith("/auth/login/")
      || p === "/signin" || p.startsWith("/signin/")
      || p === "/sign-in" || p.startsWith("/sign-in/")
      || p === "/auth/signin" || p.startsWith("/auth/signin/")
      || p === "/oidc/authorize" || p.startsWith("/oidc/authorize/");
  } catch {
    return false;
  }
}

function isFirstVisitReturnBounce(navUrl, targetUrl) {
  if (!isAitheriumHostedUrl(navUrl) || !isAitheriumHostedUrl(targetUrl)) return false;
  try {
    const nav = new URL(String(navUrl));
    const tgt = new URL(String(targetUrl));
    return nav.pathname === "/" && nav.searchParams.has("returnUrl") && tgt.pathname !== "/";
  } catch {
    return false;
  }
}

const SEED_DESK_CONSENT_JS = `(() => {
  try {
    if (localStorage.getItem("aitheros-consent-declined")) return false;
    const hideToast = () => {
      try {
        const aside = document.querySelector('aside[role="dialog"][aria-labelledby="consent-card-title"]');
        if (aside && aside.style) aside.style.display = "none";
        if (document.body && document.body.style && document.body.style.paddingBottom) {
          document.body.style.paddingBottom = "";
        }
      } catch { /* ignore */ }
    };
    if (!localStorage.getItem("aitheros-consent")) {
      localStorage.setItem("aitheros-consent", JSON.stringify({
        version: "1.0",
        accepted: true,
        timestamp: new Date().toISOString(),
        userAgent: (typeof navigator !== "undefined" && navigator.userAgent) || "",
        source: "desk-shell",
      }));
      try {
        if (typeof window !== "undefined" && typeof Event === "function") {
          window.dispatchEvent(new Event("aitheros-consent-accepted"));
        }
      } catch { /* ignore */ }
      hideToast();
      return true;
    }
    hideToast();
  } catch { /* ignore */ }
  return false;
})()`;

function partitionForAppUrl(rawUrl) {
  return isAitheriumHostedUrl(rawUrl) ? HOSTED_APP_PARTITION : WEB_APP_PARTITION;
}

/**
 * Fail-soft SSO handoff URL upgrade for launching first-party *.aitherium.com URLs in
 * an external browser (Chrome/Edge popout or browser.open). Mints a single-use 60s
 * ticket from idp.aitherium.com/auth/handoff/mint using the desktop's ~/.aither/auth.json
 * bearer and returns app.aitherium.com/api/auth/local-handoff?ticket=...&return=...
 */
async function mintExternalHandoffUrl(targetUrl, {
  readToken = null,
  fetchImpl = globalThis.fetch,
  idpBase = "https://idp.aitherium.com",
  handoffHost = "https://app.aitherium.com",
  timeoutMs = 1500,
} = {}) {
  const raw = String(targetUrl || "").trim();
  if (!raw || !isAitheriumHostedUrl(raw) || isAitheriumLoginUrl(raw)) return raw;
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return raw;
  }
  if (parsed.pathname.toLowerCase().startsWith("/api/auth/")) return raw;
  if (typeof fetchImpl !== "function") return raw;

  const deskSession = require("./desk-session.cjs");
  const expectedTenant = deskSession.expectedTenantForUrl(raw);
  const candidateTokens = [];
  try {
    if (typeof readToken === "function") {
      const res = await readToken({ expectedTenant, targetUrl: raw });
      const tok = typeof res === "string" ? res.trim() : String(res?.token || "").trim();
      if (tok) candidateTokens.push(tok);
    } else {
      const list = deskSession.readAuthStoreTokens?.({ expectedTenant }) || [];
      for (const item of list) {
        if (item && item.token) candidateTokens.push(String(item.token).trim());
      }
    }
  } catch {
    /* ignore */
  }
  if (candidateTokens.length === 0) return raw;

  for (const token of candidateTokens) {
    const ctl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
    try {
      const res = await fetchImpl(`${String(idpBase).replace(/\/+$/, "")}/auth/handoff/mint`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          Accept: "application/json",
          "User-Agent": "AitherDesk/1.0",
        },
        body: JSON.stringify({
          client: "awdesk-shell",
          audience: parsed.origin,
          ...(expectedTenant ? { expected_tenant: expectedTenant } : {}),
        }),
        signal: ctl ? ctl.signal : undefined,
      });
      if (!res || !res.ok) continue;
      const data = await res.json().catch(() => null);
      const ticket = typeof data?.ticket === "string" ? data.ticket.trim() : "";
      if (!ticket) continue;
      const targetHandoffHost = expectedTenant ? parsed.origin : String(handoffHost).replace(/\/+$/, "");
      return `${targetHandoffHost}/api/auth/local-handoff?ticket=${encodeURIComponent(ticket)}&return=${encodeURIComponent(raw)}`;
    } catch {
      /* try next candidate */
    } finally {
      if (timer) clearTimeout(timer);
    }
  }
  return raw;
}
const WINSTRIP_HEIGHT = 30;
const LEFT_WIDTH = 236;
const LEFT_MINI_WIDTH = 8;
const RIGHT_WIDTH = 416;
const HOTBAR_WIDTH = 860;
const HOTBAR_HEIGHT = 60;
const DICTATE_WIDTH = 560;
const DICTATE_HEIGHT = 44;
const QWERTY_WIDTH = 820;
const QWERTY_HEIGHT = 248;
const BUBBLE_WIDTH = 420;
const BUBBLE_HEIGHT = 270;

function runCmdAsync(file, args, timeout = 2500) {
  return new Promise((resolve) => {
    execFile(file, args, { timeout, windowsHide: true }, (err, stdout) => {
      resolve(err ? "" : String(stdout || "").trim());
    });
  });
}

function fetchJson(url, timeoutMs = 3500) {
  return new Promise((resolve) => {
    try {
      const mod = url.startsWith("https:") ? https : http;
      const req = mod.get(url, { timeout: timeoutMs, headers: { Accept: "application/json", "User-Agent": "awdesk-shell/1.0" } }, (res) => {
        let body = "";
        res.on("data", (c) => { body += c; });
        res.on("end", () => {
          try { resolve(JSON.parse(body)); } catch { resolve({ error: "bad_json", hosts: [] }); }
        });
      });
      req.on("timeout", () => { req.destroy(); resolve({ error: "timeout", hosts: [] }); });
      req.on("error", (e) => resolve({ error: String(e.message || e), hosts: [] }));
    } catch (e) {
      resolve({ error: String(e.message || e), hosts: [] });
    }
  });
}

function postJson(url, payload, headers = {}, timeoutMs = 18000) {
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const mod = u.protocol === "https:" ? https : http;
    const body = Buffer.from(JSON.stringify(payload), "utf8");
    const reqOpts = {
      hostname: u.hostname,
      port: u.port || (u.protocol === "https:" ? 443 : 80),
      path: u.pathname + u.search,
      method: "POST",
      timeout: timeoutMs,
      headers: { "Content-Type": "application/json", "Content-Length": body.length, ...headers },
    };
    if (u.protocol === "https:") {
      Object.assign(reqOpts, internalCaOptionsForHost(u.hostname));
    }
    const req = mod.request(reqOpts, (res) => {
      let out = "";
      res.on("data", (c) => { out += c; });
      res.on("end", () => {
        try { resolve(JSON.parse(out)); } catch { resolve({ raw: out }); }
      });
    });
    req.on("timeout", () => { req.destroy(); reject(new Error("timeout")); });
    req.on("error", reject);
    req.write(body);
    req.end();
  });
}

function readHostTelemetry(opts) {
  return shellTelemetry.readHostTelemetry(opts);
}

const avatarPortraitDataCache = new Map();

function findAvatarPortraitDataUrl(rootDir) {
  const key = String(rootDir || "");
  if (avatarPortraitDataCache.has(key)) return avatarPortraitDataCache.get(key);
  const candidates = [
    path.join(key, "characters", "aither-v2", "preview.png"),
    path.join(os.homedir(), ".aither", "characters", "aither-v2", "preview.png"),
    path.join(os.homedir(), ".aither", "characters", "aither", "preview.png"),
    path.join(key, "characters", "aither", "preview.png"),
    path.join(key, "build", "icon.png"),
  ];
  for (const c of candidates) {
    try {
      if (c && fs.existsSync(c)) {
        const buf = fs.readFileSync(c);
        if (buf && buf.length > 0) {
          const ext = path.extname(c).toLowerCase();
          const mime = (ext === ".jpg" || ext === ".jpeg") ? "image/jpeg" : (ext === ".webp" ? "image/webp" : "image/png");
          const dataUrl = `data:${mime};base64,${buf.toString("base64")}`;
          avatarPortraitDataCache.set(key, dataUrl);
          return dataUrl;
        }
      }
    } catch { /* ignore */ }
  }
  avatarPortraitDataCache.set(key, "");
  return "";
}

function findAvatarPortrait(rootDir) {
  const candidates = [
    path.join(os.homedir(), ".local", "share", "awnix", "avatars", "aither-portrait.png"),
    path.join(os.homedir(), ".aither", "characters", "aither", "preview.png"),
    path.join(rootDir, "characters", "aither-v2", "preview.png"),
    path.join(rootDir, "characters", "aither", "preview.png"),
    path.join(rootDir, "build", "icon.png"),
  ];
  for (const c of candidates) {
    try {
      if (fs.existsSync(c)) return pathToFileURL(c).href;
    } catch { /* ignore */ }
  }
  return "";
}

function findAvatarStageUrl(rootDir) {
  const distIndex = path.join(rootDir, "dist", "index.html");
  try {
    if (!fs.existsSync(distIndex)) return "";
  } catch {
    return "";
  }
  const url = new URL(pathToFileURL(distIndex).href);
  const vrmCandidates = [
    path.join(os.homedir(), ".aither", "characters", "aither-v2", "model.vrm"),
    path.join(os.homedir(), ".aither", "characters", "aither", "model.vrm"),
    path.join(rootDir, "characters", "aither-v2", "model.vrm"),
    path.join(rootDir, "characters", "aither", "model.vrm"),
  ];
  for (const v of vrmCandidates) {
    try {
      if (fs.existsSync(v)) {
        url.searchParams.set("solo", pathToFileURL(v).href);
        break;
      }
    } catch { /* ignore */ }
  }
  return url.href;
}

const DEFAULT_THEME = Object.freeze({
  bg_deep: "#111214",
  bg_base: "#111214",
  bg_surface: "#16181c",
  bg_elevated: "#1f2228",
  fg: "#e6e8ec",
  fg_dim: "#9096a2",
  muted: "#656c78",
  border: "rgba(255, 255, 255, 0.08)",
  accent_primary: "#6ea8fe",
  accent_secondary: "#9096a2",
  accent: "#6ea8fe",
  accent_alt: "#9096a2",
});

const THEME_CORE_KEYS = Object.freeze([
  "bg_deep",
  "bg_base",
  "bg_surface",
  "bg_elevated",
  "fg",
  "fg_dim",
  "muted",
  "border",
]);

function normalizeThemePayload(raw, base = DEFAULT_THEME) {
  const b = base && typeof base === "object" ? base : DEFAULT_THEME;
  const r = raw && typeof raw === "object" ? raw : {};

  const pickStr = (obj, keys) => {
    for (const k of keys) {
      if (typeof obj[k] === "string" && obj[k].trim()) return obj[k].trim();
    }
    return "";
  };

  const baseAccent = pickStr(b, ["accent_primary", "accent"]) || DEFAULT_THEME.accent_primary;
  const baseAccentAlt = pickStr(b, ["accent_secondary", "accent_alt", "accentSecondary"]) || DEFAULT_THEME.accent_secondary;

  const hasRawPrimary = typeof r.accent_primary === "string" && r.accent_primary.trim();
  const hasRawAccent = typeof r.accent === "string" && r.accent.trim();
  let primary = baseAccent;
  if (hasRawPrimary && !hasRawAccent) {
    primary = r.accent_primary.trim();
  } else if (hasRawAccent && !hasRawPrimary) {
    primary = r.accent.trim();
  } else if (hasRawPrimary && hasRawAccent) {
    primary = r.source === "desk" ? r.accent_primary.trim() : r.accent.trim();
  }

  const hasRawSecondary = typeof r.accent_secondary === "string" && r.accent_secondary.trim();
  const hasRawAlt = typeof r.accent_alt === "string" && r.accent_alt.trim();
  const hasRawCamelAlt = typeof r.accentSecondary === "string" && r.accentSecondary.trim();
  let secondary = baseAccentAlt;
  if (hasRawSecondary && !hasRawAlt) {
    secondary = r.accent_secondary.trim();
  } else if (hasRawAlt && !hasRawSecondary) {
    secondary = r.accent_alt.trim();
  } else if (hasRawSecondary && hasRawAlt) {
    secondary = r.source === "desk" ? r.accent_secondary.trim() : r.accent_alt.trim();
  } else if (hasRawCamelAlt) {
    secondary = r.accentSecondary.trim();
  }

  const out = {};
  for (const k of THEME_CORE_KEYS) {
    const val = typeof b[k] === "string" && b[k].trim() ? b[k].trim() : DEFAULT_THEME[k];
    out[k] = val;
  }
  const coreAliases = {
    bg_base: ["bg_base", "bg", "background"],
    bg_deep: ["bg_deep", "bgDeep"],
    bg_surface: ["bg_surface", "surface"],
    bg_elevated: ["bg_elevated", "elevated"],
    fg: ["fg", "text", "text_primary"],
    fg_dim: ["fg_dim", "text_secondary"],
    muted: ["muted", "text_muted", "fg_muted"],
    border: ["border", "border_default"],
  };
  for (const [canon, aliases] of Object.entries(coreAliases)) {
    const v = pickStr(r, aliases);
    if (v) out[canon] = v;
  }

  out.accent_primary = primary;
  out.accent_secondary = secondary;
  out.accent = primary;
  out.accent_alt = secondary;

  for (const metaKey of ["name", "preset", "id"]) {
    const v = r[metaKey] !== undefined ? r[metaKey] : b[metaKey];
    if (typeof v === "string" && v.trim()) out[metaKey] = v.trim();
  }
  for (const numKey of ["opacity", "radius"]) {
    const v = r[numKey] !== undefined ? r[numKey] : b[numKey];
    if (typeof v === "number" && Number.isFinite(v)) out[numKey] = v;
  }
  if (typeof r.is_light === "boolean") out.is_light = r.is_light;
  else if (typeof b.is_light === "boolean") out.is_light = b.is_light;

  return out;
}

function toAwnixLiveTheme(theme, { source = "desk", updatedAt } = {}) {
  const norm = normalizeThemePayload(theme);
  const ts = typeof updatedAt === "number" && Number.isFinite(updatedAt) ? updatedAt : Date.now() / 1000;
  const payload = {
    updated_at: ts,
    source,
    accent: norm.accent,
    accent_alt: norm.accent_alt,
    accent_primary: norm.accent_primary,
    accent_secondary: norm.accent_secondary,
  };
  for (const k of THEME_CORE_KEYS) {
    payload[k] = norm[k];
  }
  if (norm.preset) payload.preset = norm.preset;
  if (norm.name) payload.name = norm.name;
  if (typeof norm.opacity === "number") payload.opacity = norm.opacity;
  if (typeof norm.radius === "number") payload.radius = norm.radius;
  return payload;
}

function readThemeTimestampMs(parsed, filePath) {
  if (parsed && typeof parsed === "object") {
    if (typeof parsed.updated_at === "number" && Number.isFinite(parsed.updated_at)) {
      return parsed.updated_at > 1e12 ? parsed.updated_at : parsed.updated_at * 1000;
    }
    if (typeof parsed.updated_at === "string" && parsed.updated_at.trim()) {
      const ms = Date.parse(parsed.updated_at);
      if (!Number.isNaN(ms)) return ms;
    }
  }
  try {
    return fs.statSync(filePath).mtimeMs || 0;
  } catch {
    return 0;
  }
}

function writeJsonAtomic(filePath, data) {
  const dir = path.dirname(filePath);
  fs.mkdirSync(dir, { recursive: true });
  const tmpPath = path.join(dir, `.${path.basename(filePath)}.tmp-${process.pid}-${Date.now()}`);
  try {
    fs.writeFileSync(tmpPath, JSON.stringify(data, null, 2) + "\n", "utf8");
    fs.renameSync(tmpPath, filePath);
  } catch (err) {
    try { fs.unlinkSync(tmpPath); } catch { /* ignore */ }
    throw err;
  }
}

function detectAudioFormat(buf, declaredFormat = "") {
  const b = Buffer.isBuffer(buf) ? buf : Buffer.alloc(0);
  if (b.length >= 4 && b.subarray(0, 4).toString("ascii") === "RIFF") return "wav";
  if (b.length >= 3 && b.subarray(0, 3).toString("ascii") === "ID3") return "mp3";
  if (b.length >= 2 && b[0] === 0xff && (b[1] === 0xfb || b[1] === 0xf3 || b[1] === 0xf2 || (b[1] & 0xe0) === 0xe0)) return "mp3";
  const fmt = String(declaredFormat || "").trim().toLowerCase();
  if (fmt === "mp3" || fmt === "mpeg") return "mp3";
  if (fmt === "wav" || fmt === "wave") return "wav";
  return "wav";
}

function normalizeLayoutMode(raw) {
  const mode = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (mode === "zen" || mode === "minimal") return "zen";
  if (mode === "command" || mode === "desktop") return "command";
  return "";
}

function normalizeUiShell(raw) {
  const s = String(raw || "").trim().toLowerCase();
  if (s === "hearth" || s === "homeos" || s === "home" || s === "family" || s === "seed" || s === "aither-hearth") return "hearth";
  if (s === "uprizeos" || s === "uprize" || s === "enterprise" || s === "business" || s === "activity" || s === "spatial") return "uprizeos";
  if (s === "fairies" || s === "fairiesos" || s === "fairies.space" || s === "hpc" || s === "cluster" || s === "dual-plane" || s === "supercomputer" || s === "server" || s === "server-os" || s === "awnix-hpc") return "fairies";
  return "aitheros";
}

function clampWindowRectToWorkArea({
  workArea,
  desiredWidth = 420,
  desiredHeight = 680,
  topReserved = 0,
  minWidth = 240,
  minHeight = 240,
  align = "center",
  margin = 12,
  bottomMargin = 24,
} = {}) {
  const wa = workArea && typeof workArea === "object"
    ? workArea
    : { x: 0, y: 0, width: 1600, height: 960 };
  const waX = Number.isFinite(Number(wa.x)) ? Number(wa.x) : 0;
  const waY = Number.isFinite(Number(wa.y)) ? Number(wa.y) : 0;
  const waW = Math.max(260, Number(wa.width) || 1600);
  const waH = Math.max(260, Number(wa.height) || 960);
  const topRes = Math.max(0, Number(topReserved) || 0);

  const maxW = Math.max(240, waW - margin * 2);
  const w = Math.min(Math.max(Math.min(minWidth, maxW), Number(desiredWidth) || minWidth), maxW);

  const maxH = Math.max(240, waH - topRes - 24);
  const h = Math.min(Math.max(Math.min(minHeight, maxH), Number(desiredHeight) || minHeight), maxH);

  const minX = waX + margin;
  const maxX = Math.max(minX, waX + waW - w - margin);
  const rawX = align === "bottom-right"
    ? (waX + waW - w - 24)
    : Math.round(waX + (waW - w) / 2);
  const x = Math.max(minX, Math.min(maxX, rawX));

  const minY = waY + topRes;
  const maxY = Math.max(minY, waY + waH - h - 12);
  const rawY = align === "bottom-right"
    ? (waY + waH - h - bottomMargin)
    : Math.round(waY + topRes + (waH - topRes - h) / 2);
  const y = Math.max(minY, Math.min(maxY, rawY));

  return { x, y, width: w, height: h };
}

function isLinuxZenLayout(cfg) {
  if (!cfg || typeof cfg !== "object") return false;
  const mode = typeof cfg.layout_mode === "string" ? cfg.layout_mode.trim().toLowerCase() : "";
  if (mode === "minimal" || mode === "zen") return true;
  if (mode === "desktop" || mode === "command") return false;
  const mods = cfg.modules && typeof cfg.modules === "object" ? cfg.modules : {};
  return !mods.left_rail && !mods.bottom_dock && !mods.mmo_hotbar;
}

function findLinuxBinary(binName, { homeDir = os.homedir(), pathEnv = process.env.PATH || "", fsImpl = fs } = {}) {
  const name = String(binName || "").trim();
  if (!name) return "";
  const candidates = [path.join(homeDir, ".local", "bin", name)];
  for (const dir of String(pathEnv || "").split(path.delimiter)) {
    if (dir) candidates.push(path.join(dir, name));
  }
  for (const p of candidates) {
    try {
      if (fsImpl.existsSync(p) && fsImpl.statSync(p).isFile()) return p;
    } catch { /* ignore */ }
  }
  return "";
}

function createEncasingShell({
  electron,
  rootDir = path.join(__dirname, ".."),
  runCommand = () => {},
  getNeedsYou = () => [],
  answerCard = () => false,
  dispatchCardWork = null,
  getInputState = () => ({ mouse_mode: "browse" }),
  cycleMouseMode = () => {},
  speakAloud = () => {},
  openBrowser = null,
  openUrl = () => {},
  onStateChange = () => {},
  onThemeChange = null,
  onReadContext = null,
  onBeforeShowBubble = null,
  switchVirtualDesktop = null,
  newVirtualDesktop = null,
  getRecordingState = () => ({ recording: false, active: false, state: "idle" }),
  stopRecording = () => ({ ok: false }),
  pauseRecording = () => ({ ok: false }),
  snoozeCard = null,
  shouldAutoSpeak = () => true,
  visionWatchToggle = null,
  narrate = null,
  readTelemetry = null,
  spawnAudio = null,
  resolveAwcopilotExtId = null,
  ensureDesktopSession = null,
  handoffFetch = null,
  loadLauncher = null,
  winAppBar = null,
  linuxAdapter = null,
  modelRouter = null,
  osControlBridge = null,
  quotaClient = null,
  edgeSwarmClient = null,
  platform = process.platform,
  homeDir = os.homedir(),
  statePath = path.join(os.homedir(), ".aither", "encasing-shell-state.json"),
  themePath = path.join(os.homedir(), ".aither", "darkglass-theme.json"),
  liveThemePath = path.join(os.homedir(), ".config", "awnix", "theme", "darkglass-live.json"),
  watchDebounceMs = 50,
} = {}) {
  const { BrowserWindow, WebContentsView, ipcMain, screen, shell, clipboard, Menu, globalShortcut, powerSaveBlocker } = electron || {};
  const router = typeof modelRouter === "function" ? modelRouter() : (modelRouter || require("./model-router.cjs").createModelRouter());
  const resolveOsControlBridge = () => (typeof osControlBridge === "function" ? osControlBridge() : osControlBridge);
  const edgeSwarm = edgeSwarmClient || require("./edge-swarm-client.cjs").createEdgeSwarmClient({
    getRoutingMode: () => router.getSnapshot().routing_mode,
  });
  let lazyQuota = null;
  const resolveQuota = () => {
    if (typeof quotaClient === "function") return quotaClient();
    if (quotaClient) return quotaClient;
    if (!lazyQuota) lazyQuota = require("./spend-client.cjs").createUnifiedQuotaClient({ modelRouter: router });
    return lazyQuota;
  };
  const appBar = winAppBar || createWinAppBar({ platform });
  const hyprAdapter = linuxAdapter || (platform === "linux" ? createLinuxHyprAdapter() : null);
  const winOps = {
    isSupported: () => Boolean(hyprAdapter || appBar.isSupported()),
    listWindows: () => (hyprAdapter ? hyprAdapter.listWindows() : appBar.listWindows()),
    focusWindow: (hwnd) => (hyprAdapter ? hyprAdapter.focusWindow(hwnd) : appBar.focusWindow(hwnd)),
    closeWindow: (hwnd) => (hyprAdapter ? hyprAdapter.closeWindow(hwnd) : appBar.closeWindow(hwnd)),
    minimizeWindow: (hwnd) => (hyprAdapter ? hyprAdapter.minimizeWindow(hwnd) : appBar.minimizeWindow(hwnd)),
    maximizeWindow: (hwnd) => (hyprAdapter ? hyprAdapter.maximizeWindow(hwnd) : appBar.maximizeWindow(hwnd)),
    controlActiveWindow: (act) => (hyprAdapter ? hyprAdapter.controlActiveWindow(act) : appBar.controlActiveWindow(act)),
  };
  const telemetryReader = typeof readTelemetry === "function" ? readTelemetry : () => shellTelemetry.readHostTelemetry();
  const audioSpawner = typeof spawnAudio === "function" ? spawnAudio : spawn;
  const listWindowsCached = (opts) => shellTelemetry.readWindowList(() => winOps.listWindows(), opts);
  const activeDispatchCmds = new Set();
  const snoozedCards = new Map();
  const pruneSnoozedCards = (now = Date.now()) => {
    for (const [k, exp] of snoozedCards.entries()) {
      if (!Number.isFinite(exp) || exp <= now) snoozedCards.delete(k);
    }
  };

  let topWin = null;
  let winStripWin = null;
  let leftWin = null;
  let rightWin = null;
  let rightWinMode = "";
  let rightDocked = true;
  let missionCtrlWin = null;
  const appWindows = new Map();
  let radialWin = null;
  let lastGpuLabel = "";
  let lastGpuAt = 0;
  let gpuRefreshPending = null;
  let lastRadialShowAt = 0;
  let lastRadialBoundsKey = "";
  let launcherWin = null;
  let stratagemWin = null;
  let lastStratagemShowAt = 0;
  let stratagemShortcutsRegistered = false;
  let calendarWin = null;
  let expeditionWin = null;
  let hotbarWin = null;
  let installedAppsCache = { ts: 0, apps: [] };
  let installedAppsPending = null;
  let tenantWin = null;
  let homeOsWin = null;
  let uprizeWin = null;
  let dictateWin = null;
  let qwertyWin = null;
  let bubbleWin = null;
  let osdWin = null;
  let osdTimer = null;
  let bubbleCardId = "";
  let bubbleCardShownAt = 0;
  let bubbleCardMisses = 0;
  let bubblePersistent = false;
  let bubbleReconcileTimer = null;
  let readAloudProc = null;
  let stayAwakeBlockerId = null;
  let leftMinimized = false;
  let autoHideLeft = false;
  let leftOverlay = false;
  let autoHideRight = false;
  let leftHovered = false;
  let rightHovered = false;
  let leftHideAt = 0;
  let rightHideAt = 0;
  let hoverTimer = null;
  let active = false;
  let ipcWired = false;
  let layoutMode = "command";
  let uiShell = "aitheros";
  let pinPaused = false;
  let preZenShellState = null;
  const pinSettleTimers = new Set();
  let layoutTransitionQueue = Promise.resolve();

  function runLayoutTransition(fn) {
    const next = layoutTransitionQueue.then(() => fn(), () => fn());
    layoutTransitionQueue = next.catch(() => {});
    return next;
  }

  function loadSavedShellState() {
    try {
      if (fs.existsSync(statePath)) {
        const parsed = JSON.parse(fs.readFileSync(statePath, "utf8"));
        if (parsed && typeof parsed === "object") return parsed;
      }
    } catch { /* ignore */ }
    return { active: false, rightOpen: false, hotbarOpen: true, autoHideLeft: false, leftOverlay: false, autoHideRight: false, layout_mode: "command", ui_shell: "aitheros" };
  }

  function saveShellState() {
    try {
      fs.mkdirSync(path.dirname(statePath), { recursive: true });
      const doc = {
        active: Boolean(active),
        rightOpen: Boolean(rightWin && !rightWin.isDestroyed()),
        hotbarOpen: Boolean(hotbarWin && !hotbarWin.isDestroyed()),
        autoHideLeft: Boolean(autoHideLeft),
        leftOverlay: Boolean(leftOverlay),
        autoHideRight: Boolean(autoHideRight),
        layout_mode: layoutMode,
        ui_shell: uiShell,
        updated_at: new Date().toISOString(),
      };
      if (layoutMode === "zen" && preZenShellState) {
        doc.preZen = preZenShellState;
      }
      fs.writeFileSync(statePath, JSON.stringify(doc, null, 2), "utf8");
    } catch { /* ignore */ }
  }

  function isStayAwakeActive() {
    if (stayAwakeBlockerId === null) return false;
    try {
      if (powerSaveBlocker && typeof powerSaveBlocker.isStarted === "function") {
        return Boolean(powerSaveBlocker.isStarted(stayAwakeBlockerId));
      }
    } catch { /* ignore */ }
    return true;
  }

  function stopStayAwake({ silent = false } = {}) {
    if (stayAwakeBlockerId === null) return false;
    const id = stayAwakeBlockerId;
    stayAwakeBlockerId = null;
    try {
      if (powerSaveBlocker && typeof powerSaveBlocker.stop === "function") {
        if (typeof powerSaveBlocker.isStarted !== "function" || powerSaveBlocker.isStarted(id)) {
          powerSaveBlocker.stop(id);
        }
      }
    } catch { /* ignore */ }
    if (!silent) {
      showOsd("Stay Awake: OFF", 2400, { sub: "Normal sleep restored", source: "fleet-power" });
    }
    return true;
  }

  function toggleStayAwake() {
    if (isStayAwakeActive()) {
      stopStayAwake({ silent: false });
      return { ok: true, active: false };
    }
    if (!powerSaveBlocker || typeof powerSaveBlocker.start !== "function") {
      showOsd("Stay Awake unavailable", 2200, { sub: "powerSaveBlocker not supported", source: "fleet-power" });
      return { ok: false, active: false };
    }
    try {
      stayAwakeBlockerId = powerSaveBlocker.start("prevent-app-suspension");
      showOsd("Stay Awake: ON", 2600, { sub: "Keeping workstation online", source: "fleet-power" });
      return { ok: true, active: true, id: stayAwakeBlockerId };
    } catch {
      stayAwakeBlockerId = null;
      return { ok: false, active: false };
    }
  }

  function getState() {
    return {
      active: Boolean(active || (leftWin && !leftWin.isDestroyed()) || (topWin && !topWin.isDestroyed())),
      topBarOpen: Boolean(topWin && !topWin.isDestroyed()),
      winStripOpen: Boolean(winStripWin && !winStripWin.isDestroyed()),
      leftOpen: Boolean(leftWin && !leftWin.isDestroyed()),
      rightOpen: Boolean(rightWin && !rightWin.isDestroyed()),
      hotbarOpen: Boolean(hotbarWin && !hotbarWin.isDestroyed()),
      autoHideLeft: Boolean(autoHideLeft),
      leftOverlay: Boolean(leftOverlay),
      leftMode: leftOverlay ? "overlay" : "push",
      autoHideRight: Boolean(autoHideRight),
      layoutMode,
      layout_mode: layoutMode,
      uiShell,
      ui_shell: uiShell,
      zen: layoutMode === "zen",
      stayAwake: isStayAwakeActive(),
      platform: process.platform,
      appBarSupported: Boolean(appBar.isSupported()),
    };
  }

  function notifyState() {
    saveShellState();
    const st = getState();
    try { onStateChange(st); } catch { /* ignore */ }
    for (const w of [leftWin, topWin, tenantWin, workspaceMenuWin]) {
      try {
        if (w && !w.isDestroyed()) w.webContents.send("aither-shell:shell-state", st);
      } catch { /* ignore */ }
    }
  }
  const inputCtrl = createInputController({
    clipboard,
    speakBubble: (text, durationMs, meta) => showBubble(text, durationMs, meta),
  });
  const notesPath = path.join(homeDir || os.homedir(), ".aither", "notes.md");
  const rolodexPath = path.join(homeDir || os.homedir(), ".aither", "rolodex.json");
  const ROLODEX_SCHEMA_VERSION = 16;
  const DEFAULT_DESK_ROLODEX = [
    { id: "darkmatters", title: "Dark Matters", subtitle: "The Lattice Realm — private RPG & 3D world (local :8799 or fleet)", kind: "app", target: "darkmatters", deck: "Play", favorite: true, openMode: "window", adminOnly: true, order: 0 },
    { id: "saga-studio", title: "Saga + World Studio", subtitle: "Worlds, Play, DarkMatter × Iris × Genie 4", kind: "app", target: "saga", deck: "Play", favorite: true, openMode: "window", order: 1 },
    { id: "hearth", title: "Hearth 3D", subtitle: "Home agent, spatial twin, Wi-Fi/IoT & decision cards", kind: "app", target: "hearth", deck: "Play", favorite: true, openMode: "window", order: 2 },
    { id: "gobbonet", title: "GobboNet", subtitle: "World channel, companion hub & Elysium", kind: "app", target: "gobbonet", deck: "Play", favorite: true, openMode: "window", order: 3 },
    { id: "mediaforge", title: "Iris Media Studio", subtitle: "Generate, Gallery, Characters, Film & Audio — local Iris (:9446/studio)", kind: "app", target: "mediaforge", deck: "Create", favorite: true, openMode: "window", adminOnly: true, order: 4 },
    { id: "iris-media-web", title: "Media Studio", subtitle: "Native Local Iris / Eusyra Media Studio & local checkpoints/LoRAs (:9446/studio)", kind: "app", target: "mediaforge", deck: "Create", favorite: true, openMode: "window", adminOnly: true, order: 5 },
    { id: "aitherone", title: "AitherOne", subtitle: "Unified docs, notebooks, knowledge, mail, CRM, slides & canvas (:8224)", kind: "app", target: "aitherone", deck: "Create", favorite: true, openMode: "window", order: 6 },
    { id: "artcraft", title: "ArtCraft Studio", subtitle: "Sovereign local 2D/3D AI creative studio (:9446/studio)", kind: "app", target: "artcraft", deck: "Create", favorite: true, openMode: "window", order: 7 },
    { id: "world-studio-web", title: "World Studio", subtitle: "Compile Saga bibles -> 3D + Genie 4 live worlds (:9446/studio)", kind: "app", target: "studio", deck: "Create", favorite: true, openMode: "window", order: 8 },
    { id: "ide-copilot", title: "Antigravity", subtitle: "Code, Terminal, Git, Models & Research on your device", kind: "app", target: "ide", deck: "Ops", favorite: true, openMode: "window", order: 9 },
    { id: "aeon-shell", title: "AEON · AWSH", subtitle: "Chat, Messenger, Company Room & Shell workbench", kind: "app", target: "terminal", deck: "Ops", favorite: true, openMode: "window", order: 10 },
    { id: "fusion-center", title: "Fusion Center", subtitle: "Native Local Aither Router presets, model tiers & spend policies (:9446/fusion)", kind: "app", target: "fusion", deck: "Ops", favorite: true, openMode: "window", adminOnly: true, order: 11 },
    { id: "swarm-board", title: "Swarm Board", subtitle: "Live multi-agent runs and coordination (:9446/swarm)", kind: "app", target: "swarm", deck: "Ops", favorite: true, openMode: "window", order: 12 },
    { id: "strata-files", title: "AitherStrata Files", subtitle: "Local, AitherMesh & Strata cloud file manager (:9445)", kind: "app", target: "strata", deck: "Ops", favorite: false, openMode: "window", order: 13 },
    { id: "ops-board", title: "Fleet Ops & GPUs", subtitle: "Native Fleet Ops, AitherZeal-35B, ComfyUI GPU leases & service health (:9446/ops)", kind: "app", target: "ops", deck: "Ops", favorite: false, openMode: "window", adminOnly: true, order: 14 },
    { id: "brain", title: "Brain & Models", subtitle: "Local inference ladder, VRAM fit & model planner (:9446/brain)", kind: "app", target: "brain", deck: "Ops", favorite: false, openMode: "window", order: 15 },
    { id: "openaw", title: "openAW.org", subtitle: "Open agentic collaboration & public/private projects", kind: "url", target: "https://www.openaw.org/", deck: "Ops", favorite: false, openMode: "tab", order: 16 },
    { id: "demos-hall", title: "Demos Hall", subtitle: "Living OS public demos & local AI", kind: "url", target: "https://demo.aitherium.com/", deck: "Play", favorite: false, openMode: "tab", order: 17 },
    { id: "obsidian-company-brain", title: "Obsidian Company Brain", subtitle: "Interactive Knowledge Graph Vault (People · Projects · Certs · Packs)", kind: "app", target: "obsidian", deck: "Ops", favorite: true, openMode: "window", order: 18 },
    { id: "gargtracker", title: "GargTracker & Resume Forge", subtitle: "Employee Certs, TC, 3-Source Epoch Rebuild & SF330 DOCX/PDF Resumes (:8792)", kind: "url", target: "http://127.0.0.1:8792/", deck: "Ops", favorite: true, openMode: "window", order: 19 },
    { id: "microsec", title: "Aither MicroSec", subtitle: "Mission Control → Security (:9446/?view=security) — zero-libc SOC, awseal signed rules, enforcement mode & patch sync", kind: "app", target: "microsec", deck: "Ops", favorite: true, openMode: "window", order: 20 },
    { id: "aither-chat", title: "AitherChat", subtitle: "Local-first AitherChat powered by awsh-agent (:10001/chat)", kind: "app", target: "chat", deck: "Ops", favorite: true, openMode: "window", order: 21 },
    { id: "decisions", title: "Decisions Inbox", subtitle: "Local-first Decision Cards Queue backed by awdesk (:47931 / :9446/decisions)", kind: "app", target: "decisions", deck: "Ops", favorite: true, openMode: "window", order: 22 },
    { id: "system-care", title: "System Care & Calm", subtitle: "Calm Mode cgroup softener, honest 3-state security posture & app orphans (:9443/#/care)", kind: "url", target: "http://127.0.0.1:9443/#/care", deck: "Ops", favorite: true, openMode: "window", order: 23 },
    { id: "aithermail", title: "AitherMail", subtitle: "Sovereign local email & Proton Mail Bridge (:8205)", kind: "url", target: "https://127.0.0.1:8205/", deck: "Ops", favorite: true, openMode: "window", order: 24 },
    { id: "awnode", title: "awnode & aw* Stack", subtitle: "Local hardware MCP gateway (:10003), adk, and native aw* bricks", kind: "app", target: "terminal", deck: "Ops", favorite: false, openMode: "window", order: 25 },
    { id: "awdive", title: "awdive Spatial", subtitle: "3D spatial workspace, voice & ambient desktop (:9452)", kind: "url", target: "http://127.0.0.1:9452/", deck: "Play", favorite: false, openMode: "window", order: 26 },
    { id: "awbeam", title: "awbeam Stream", subtitle: "Low-latency peer display streaming over AitherMesh", kind: "app", target: "terminal", deck: "Ops", favorite: false, openMode: "window", order: 27 },
    { id: "awcast", title: "awcast WebUI", subtitle: "Browser-viewable mesh stream receiver & cast studio", kind: "app", target: "terminal", deck: "Ops", favorite: false, openMode: "window", order: 28 },
    { id: "awcode", title: "AwCode IDE", subtitle: "Local-first agentic coding terminal backed by awcode / awsh", kind: "app", target: "ide", deck: "Ops", favorite: false, openMode: "window", order: 29 },
    { id: "salescompel", title: "SalesCompel CRM", subtitle: "Open-source Apache-2.0 sovereign CRM workspace", kind: "app", target: "salescompel", deck: "Ops", favorite: false, openMode: "window", order: 30 },
    { id: "zeroauthy", title: "ZeroAuthy IdP", subtitle: "Self-hosted Apache-2.0 OIDC, MFA & SSO identity provider", kind: "app", target: "zeroauthy", deck: "Ops", favorite: false, openMode: "window", order: 31 },
    { id: "wallets", title: "Agent Wallets", subtitle: "Per-agent budgets, kill-switch, approvals, Plutus P&L & SaaS revenue", kind: "app", target: "wallets", deck: "Ops", favorite: true, openMode: "window", adminOnly: true, order: 32 },
    { id: "aither-studio", title: "Aither Studio", subtitle: "Iris × Eusyra — Image, Video, Film, Audio & Creator Studio (iris.aitherium.com / iris.a30.run)", kind: "app", target: "aither-studio", deck: "Create", favorite: true, openMode: "window", order: 33 },
    { id: "aither-aac", title: "AitherAAC Voice Board", subtitle: "Free offline-first AAC voice board — touch, tremor hold, 1/2-switch scan & hands-free eye/head/mouth (:9470)", kind: "app", target: "aither-aac", deck: "Create", favorite: true, openMode: "window", order: 34 },
    { id: "awxr-studio", title: "AWXR 360° Studio", subtitle: "360° Camera Array, Hand Gestures, Jutsus & Mocap Studio (:9455)", kind: "app", target: "awxr-studio", deck: "Create", favorite: true, openMode: "window", order: 35 },
    { id: "aither-nexus", title: "AitherNexus", subtitle: "Tiered Memory (L1-L4), Semantic Search & Company Brain (:8225)", kind: "app", target: "nexus", deck: "Ops", favorite: true, openMode: "window", order: 36 },
    { id: "aither-lockbox", title: "Secrets & Lockbox", subtitle: "Platform Vault, Workspace Secrets & Personal Lockbox Directory", kind: "app", target: "lockbox", deck: "Ops", favorite: true, openMode: "window", order: 37 },
    { id: "aither-relay", title: "AitherRelay Messenger", subtitle: "Encrypted channels, buddies, DMs & agent coordination", kind: "app", target: "relay", deck: "Ops", favorite: true, openMode: "window", order: 38 },
    { id: "model-forge", title: "Model Forge", subtitle: "Local GGUF quantization, QAT pipelines, LoRA adapters & benchmarks (:8242)", kind: "url", target: "http://127.0.0.1:8242/", deck: "Ops", favorite: true, openMode: "window", order: 39 },
    { id: "remote-desktop", title: "Remote Desktop & Mesh", subtitle: "AitherMesh machines, screen sharing, awbeam & remote apps (:9449)", kind: "url", target: "http://127.0.0.1:9449/", deck: "Ops", favorite: true, openMode: "window", order: 40 },
    { id: "lyrawiki", title: "Lyra Wiki", subtitle: "Grounded knowledge wiki, citations & awbrain synthesis", kind: "url", target: "https://app.aitherium.com/workspace/wiki", deck: "Create", favorite: false, openMode: "tab", order: 41 },
    { id: "agent-notebooks", title: "Agent Notebooks", subtitle: "Interactive executable notebooks & replay logs", kind: "url", target: "https://app.aitherium.com/workspace/notebooks", deck: "Create", favorite: false, openMode: "tab", order: 42 },
    { id: "share-vault", title: "Share Vault", subtitle: "Verifiable awshare bundles & encrypted mesh handoffs", kind: "url", target: "https://app.aitherium.com/workspace/share", deck: "Ops", favorite: false, openMode: "tab", order: 43 },
    { id: "support-bug-report", title: "Support & Bug Report", subtitle: "Capture live diagnostics & submit issue report", kind: "url", target: "https://app.aitherium.com/support", deck: "Ops", favorite: false, openMode: "tab", order: 44 },
    { id: "sre-console", title: "SRE & Self-Maintenance", subtitle: "Local observability (awlog/awsvc/awcert/awdrift), awpatch & AitherZero playbooks (:9446/?view=sre)", kind: "app", target: "sre", deck: "Ops", favorite: true, openMode: "window", adminOnly: true, order: 45 },
  ];

  function migrateRolodexList(raw, ver = 1) {
    if (!Array.isArray(raw)) return DEFAULT_DESK_ROLODEX.map((x) => ({ ...x }));
    const seen = new Set();
    const out = [];
    for (let i = 0; i < raw.length && out.length < 120; i++) {
      const r = raw[i];
      if (!r || typeof r !== "object") continue;
      let id = String(r.id || `item-${i}`).trim().slice(0, 64);
      const title = String(r.title || "").trim().slice(0, 80);
      const target = String(r.target || "").trim().slice(0, 512);
      let nextTitle = title;
      if (id === "certtracker") {
        id = "gargtracker";
        if (nextTitle === "CertTracker & Resume Forge") nextTitle = "GargTracker & Resume Forge";
      }
      if (id === "ide-copilot" && /^copilot ide\b/i.test(nextTitle)) {
        nextTitle = "Antigravity";
      }
      if (!id || !nextTitle || !target || seen.has(id)) continue;
      seen.add(id);
      let nextSub = typeof r.subtitle === "string" ? r.subtitle.trim().slice(0, 140) : "";
      let nextTarget = target;
      let nextKind = r.kind === "url" ? "url" : "app";
      if (id === "mediaforge" || id === "iris-media-web" || (nextKind === "url" && /(?:mediaforge\.aitherium\.com|app\.aitherium\.com\/studio)/i.test(target))) {
        if (nextTitle === "Media Forge") nextTitle = "Iris Media Studio";
        if (!nextSub || /private image, video/i.test(nextSub)) nextSub = "Generate, Gallery, Characters, Film & Audio — local Iris (:9446/studio)";
        nextKind = "app";
        nextTarget = "mediaforge";
      }
      if (id === "fusion-center" || (nextKind === "url" && /app\.aitherium\.com\/settings\/fusion/i.test(target))) {
        nextKind = "app";
        nextTarget = "fusion";
      }
      if (id === "ops-board" || (nextKind === "url" && /app\.aitherium\.com\/workspace\/ops/i.test(target))) {
        nextKind = "app";
        nextTarget = "ops";
      }
      if (id === "awxr-studio" || id === "awxr" || (nextKind === "app" && (nextTarget === "awxr-studio" || nextTarget === "xr"))) {
        nextKind = "url";
        nextTarget = "http://127.0.0.1:9455/";
      }
      if (nextKind === "url" && /app\.aitherium\.com\/workspace\/chats/i.test(target)) {
        nextKind = "app";
        nextTarget = "chat";
      }
      if (nextKind === "url" && /app\.aitherium\.com\/(?:decisions|decide)/i.test(target)) {
        nextKind = "app";
        nextTarget = "decisions";
      }
      if (id === "artcraft" || /getartcraft\.com/i.test(target)) {
        nextTitle = "ArtCraft Studio";
        nextSub = "Sovereign local 2D/3D AI creative studio (Iris + ComfyUI)";
        nextKind = "app";
        nextTarget = "artcraft";
      }
      const deck = ["Play", "Create", "Ops", "Custom"].includes(r.deck) ? r.deck : "Custom";
      out.push({
        id, title: nextTitle, subtitle: nextSub, kind: nextKind, target: nextTarget, deck,
        favorite: Boolean(r.favorite ?? true),
        openMode: r.openMode === "tab" ? "tab" : "window",
        adminOnly: Boolean(r.adminOnly),
        order: out.length,
      });
    }
    if (ver < ROLODEX_SCHEMA_VERSION) {
      for (const d of DEFAULT_DESK_ROLODEX) {
        if (!seen.has(d.id)) { seen.add(d.id); out.push({ ...d, order: out.length }); }
      }
    }
    return out.map((x, idx) => ({ ...x, order: idx }));
  }

  function loadLocalRolodex() {
    try {
      if (fs.existsSync(rolodexPath)) {
        const parsed = JSON.parse(fs.readFileSync(rolodexPath, "utf8"));
        if (Array.isArray(parsed)) {
          const migrated = migrateRolodexList(parsed, 1);
          try {
            fs.mkdirSync(path.dirname(rolodexPath), { recursive: true });
            fs.writeFileSync(rolodexPath, JSON.stringify({ version: ROLODEX_SCHEMA_VERSION, items: migrated }, null, 2), "utf8");
          } catch { /* ignore */ }
          return migrated;
        }
        if (parsed && Array.isArray(parsed.items)) {
          const prevVer = Number(parsed.version) || 1;
          const migrated = migrateRolodexList(parsed.items, prevVer);
          if (prevVer < ROLODEX_SCHEMA_VERSION) {
            try {
              fs.mkdirSync(path.dirname(rolodexPath), { recursive: true });
              fs.writeFileSync(rolodexPath, JSON.stringify({ version: ROLODEX_SCHEMA_VERSION, items: migrated }, null, 2), "utf8");
            } catch { /* ignore */ }
          }
          return migrated;
        }
      }
    } catch { /* ignore */ }
    return DEFAULT_DESK_ROLODEX.map((x) => ({ ...x }));
  }

  function saveLocalRolodex(items) {
    const clean = migrateRolodexList(items, ROLODEX_SCHEMA_VERSION);
    try {
      fs.mkdirSync(path.dirname(rolodexPath), { recursive: true });
      fs.writeFileSync(rolodexPath, JSON.stringify({ version: ROLODEX_SCHEMA_VERSION, items: clean }, null, 2), "utf8");
    } catch { /* ignore */ }
    return clean;
  }

  function readCloudBearerToken() {
    try {
      const sess = typeof readDeskSession === "function" ? readDeskSession() : null;
      if (sess?.token) return String(sess.token).trim();
      if (sess?.accessToken) return String(sess.accessToken).trim();
    } catch { /* ignore */ }
    try {
      const baseHome = homeDir || os.homedir();
      const ap = path.join(baseHome, ".aither", "auth.json");
      if (fs.existsSync(ap)) {
        const ad = JSON.parse(fs.readFileSync(ap, "utf8"));
        const profs = ad?.profiles || {};
        const nowMs = Date.now();
        const isUsable = (p) => {
          if (!p || typeof p !== "object") return false;
          const t = String(p.access_token || "").trim();
          if (!t || t === "aither_root_local") return false;
          const tt = String(p.token_type || "").toLowerCase();
          if (tt === "local" || tt === "acta") return false;
          if (p.expires_at) {
            const expMs = Date.parse(String(p.expires_at));
            if (Number.isFinite(expMs) && expMs <= nowMs) return false;
          }
          return true;
        };
        const activeKey = String(ad?.active_profile || "");
        const ordered = [];
        if (activeKey && activeKey !== "local" && profs[activeKey]) ordered.push(activeKey);
        const others = Object.keys(profs)
          .filter((k) => k !== activeKey && k !== "local")
          .sort((a, b) => (Date.parse(String(profs[b]?.issued_at || "")) || 0) - (Date.parse(String(profs[a]?.issued_at || "")) || 0));
        ordered.push(...others);
        for (const k of ordered) {
          if (isUsable(profs[k])) return String(profs[k].access_token).trim();
        }
        if (ad?.access_token && String(ad.access_token).trim() !== "aither_root_local") {
          return String(ad.access_token).trim();
        }
      }
    } catch { /* ignore */ }
    return "";
  }

  function syncCloudRolodex(pushItems = null) {
    return new Promise((resolve) => {
      const tok = readCloudBearerToken();
      const fallback = pushItems ? saveLocalRolodex(pushItems) : loadLocalRolodex();
      if (!tok) { resolve({ ok: false, synced: false, items: fallback }); return; }
      const headers = {
        Authorization: `Bearer ${tok}`,
        Accept: "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) awdesk-rolodex/2.0",
      };
      if (pushItems) {
        const body = Buffer.from(JSON.stringify({
          preferences: { rolodex: { version: ROLODEX_SCHEMA_VERSION, items: fallback } },
        }), "utf8");
        const req = https.request({
          hostname: "app.aitherium.com", port: 443, path: "/api/settings/preferences", method: "PUT", timeout: 4500,
          headers: { ...headers, "Content-Type": "application/json", "Content-Length": body.length },
        }, (res) => {
          res.resume();
          resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, synced: res.statusCode >= 200 && res.statusCode < 300, items: fallback });
        });
        req.on("timeout", () => { req.destroy(); resolve({ ok: true, synced: false, items: fallback }); });
        req.on("error", () => resolve({ ok: true, synced: false, items: fallback }));
        req.write(body);
        req.end();
        return;
      }
      const req = https.request({
        hostname: "app.aitherium.com", port: 443, path: "/api/settings/preferences", method: "GET", timeout: 4500, headers,
      }, (res) => {
        let out = "";
        res.on("data", (c) => { out += c; });
        res.on("end", () => {
          try {
            const data = JSON.parse(out);
            const ns = data?.preferences?.rolodex;
            if (Array.isArray(ns) && ns.length) {
              const merged = saveLocalRolodex(migrateRolodexList(ns, 1));
              resolve({ ok: true, synced: true, items: merged });
              return;
            }
            if (ns && Array.isArray(ns.items) && ns.items.length) {
              const merged = saveLocalRolodex(migrateRolodexList(ns.items, Number(ns.version) || 1));
              resolve({ ok: true, synced: true, items: merged });
              return;
            }
          } catch { /* ignore */ }
          resolve({ ok: true, synced: res.statusCode >= 200 && res.statusCode < 300, items: fallback });
        });
      });
      req.on("timeout", () => { req.destroy(); resolve({ ok: true, synced: false, items: fallback }); });
      req.on("error", () => resolve({ ok: true, synced: false, items: fallback }));
      req.end();
    });
  }

  function readLocalShellPrefsSnapshot() {
    const ws = loadAitherWorkspaces({ homeDir });
    const saved = loadSavedShellState();
    const curTheme = loadSavedTheme();
    const updatedMs = Math.max(
      Date.parse(String(ws.activeRecord?.updated_at || "")) || 0,
      Date.parse(String(saved.updated_at || "")) || 0,
    );
    return {
      workspace_slug: String(ws.activeSlug || "aitherium"),
      workspace_name: String(ws.activeBrand || ws.active || "Aitherium"),
      layout_mode: normalizeLayoutMode(layoutMode || saved.layout_mode) || "command",
      ui_shell: normalizeUiShell(uiShell || saved.ui_shell),
      theme_preset: String(curTheme?.preset || curTheme?.id || "aither"),
      updated_at: updatedMs > 0 ? new Date(updatedMs).toISOString() : new Date().toISOString(),
    };
  }

  function applyCloudShellPrefs(remote, { applyLayout = false } = {}) {
    if (!remote || typeof remote !== "object") return { applied: false };
    const remoteMs = Date.parse(String(remote.updated_at || "")) || 0;
    const localSnap = readLocalShellPrefsSnapshot();
    const localMs = Date.parse(String(localSnap.updated_at || "")) || 0;
    if (remoteMs > 0 && localMs > 0 && remoteMs <= localMs) {
      return { applied: false, reason: "local_newer_or_equal" };
    }
    let changed = false;
    const nextWsName = String(remote.workspace_name || remote.workspace_slug || "").trim();
    const nextWsSlug = String(remote.workspace_slug || "").trim().toLowerCase();
    if (nextWsName && nextWsSlug && nextWsSlug !== localSnap.workspace_slug.toLowerCase()) {
      const updated = saveActiveWorkspace(nextWsName, { homeDir });
      try {
        const isPlatform = ["aitherium", "aither", "aitheros", "platform", "local"].includes(String(updated.activeSlug || "").toLowerCase());
        if (!isPlatform) {
          setTheme(WEAR_PALETTES.gold);
        } else if (!["aither", "hearth", "violet"].includes(String(loadSavedTheme()?.preset || "").toLowerCase())) {
          setTheme(WEAR_PALETTES.aither);
        }
      } catch { /* ignore */ }
      for (const w of [topWin, leftWin, hotbarWin]) {
        try { if (w && !w.isDestroyed()) w.webContents.send("aither-shell:workspace-changed", updated); } catch { /* ignore */ }
      }
      changed = true;
    }
    if (remote.ui_shell) {
      const nextShell = normalizeUiShell(remote.ui_shell);
      if (nextShell !== uiShell) {
        uiShell = nextShell;
        changed = true;
      }
    }
    if (remote.layout_mode) {
      const nextLayout = normalizeLayoutMode(remote.layout_mode);
      if (nextLayout && nextLayout !== layoutMode) {
        if (applyLayout) {
          void setLayout(nextLayout);
        } else {
          layoutMode = nextLayout;
        }
        changed = true;
      }
    }
    if (changed) notifyState();
    return { applied: changed, remote };
  }

  function writeLocalWorkspaceSyncState(patch = {}) {
    try {
      const syncFile = path.join(homeDir, ".config", "awnix", "workspace-sync.json");
      let prev = {};
      if (fs.existsSync(syncFile)) {
        const parsed = JSON.parse(fs.readFileSync(syncFile, "utf8"));
        if (parsed && typeof parsed === "object") prev = parsed;
      }
      const next = {
        schema_version: 1,
        ...prev,
        ...patch,
      };
      writeJsonWithFs(fs, syncFile, next);
    } catch { /* ignore */ }
  }

  function syncCloudShellPrefs(pushPatch = null, { fetchImpl = null, applyLayout = false } = {}) {
    if (!fetchImpl && (process.env.AITHER_TEST_OFFLINE === "1" || Boolean(process.env.NODE_TEST_CONTEXT))) {
      return Promise.resolve({ ok: false, synced: false, status: "local-only", reason: "offline_test" });
    }
    const reqFetch = fetchImpl || handoffFetch || null;
    const tok = readCloudBearerToken();
    if (!tok && !fetchImpl) {
      const nowIso = new Date().toISOString();
      writeLocalWorkspaceSyncState({ last_sync_status: "unauthenticated", error: null, updated_at: nowIso });
      return Promise.resolve({ ok: false, synced: false, status: "unauthenticated", reason: "no_token" });
    }
    const headers = {
      Authorization: `Bearer ${tok || "test-token"}`,
      Accept: "application/json",
      "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) awdesk-shell-sync/1.0",
    };
    const url = "https://app.aitherium.com/api/settings/preferences";
    const sanitizeSyncErr = (errMsg) => (workspaceSync?.sanitizeError
      ? workspaceSync.sanitizeError(errMsg, [tok])
      : String(errMsg || "Sync failed").slice(0, 240));
    const recordSuccess = () => {
      const nowIso = new Date().toISOString();
      writeLocalWorkspaceSyncState({
        last_sync_status: "online",
        last_synced_at: nowIso,
        pending_changes: false,
        error: null,
        updated_at: nowIso,
      });
    };
    const recordFailure = (errMsg, { pending = null } = {}) => {
      const nowIso = new Date().toISOString();
      const cleanErr = sanitizeSyncErr(errMsg);
      const patch = { last_sync_status: "error", error: cleanErr, updated_at: nowIso };
      if (pending !== null) patch.pending_changes = pending;
      writeLocalWorkspaceSyncState(patch);
      return cleanErr;
    };
    if (pushPatch && typeof pushPatch === "object") {
      const merged = {
        ...readLocalShellPrefsSnapshot(),
        ...pushPatch,
        updated_at: String(pushPatch.updated_at || new Date().toISOString()),
      };
      const payload = JSON.stringify({ preferences: { aither_shell: merged } });
      if (typeof reqFetch === "function") {
        return Promise.resolve(reqFetch(url, {
          method: "PUT",
          headers: { ...headers, "Content-Type": "application/json" },
          body: payload,
        })).then((res) => {
          const ok = Boolean(res && res.ok !== false && (!res.status || (res.status >= 200 && res.status < 300)));
          if (ok) {
            recordSuccess();
            return { ok: true, synced: true, status: "online", pushed: merged };
          }
          const cleanErr = recordFailure(`HTTP ${res?.status || "error"}`, { pending: true });
          return { ok: false, synced: false, status: "error", error: cleanErr };
        }).catch((err) => {
          const cleanErr = recordFailure(err?.message || "Sync request failed", { pending: true });
          return { ok: false, synced: false, status: "error", error: cleanErr };
        });
      }
      return new Promise((resolve) => {
        const body = Buffer.from(payload, "utf8");
        const req = https.request({
          hostname: "app.aitherium.com", port: 443, path: "/api/settings/preferences", method: "PUT", timeout: 4500,
          headers: { ...headers, "Content-Type": "application/json", "Content-Length": body.length },
        }, (res) => {
          res.resume();
          const ok = res.statusCode >= 200 && res.statusCode < 300;
          if (ok) {
            recordSuccess();
            resolve({ ok: true, synced: true, status: "online", pushed: merged });
          } else {
            const cleanErr = recordFailure(`HTTP ${res.statusCode}`, { pending: true });
            resolve({ ok: false, synced: false, status: "error", error: cleanErr });
          }
        });
        req.on("timeout", () => {
          req.destroy();
          const cleanErr = recordFailure("Sync request timed out", { pending: true });
          resolve({ ok: false, synced: false, status: "error", error: cleanErr });
        });
        req.on("error", (err) => {
          const cleanErr = recordFailure(err?.message || "Sync request error", { pending: true });
          resolve({ ok: false, synced: false, status: "error", error: cleanErr });
        });
        req.write(body);
        req.end();
      });
    }
    if (typeof reqFetch === "function") {
      return Promise.resolve(reqFetch(url, { method: "GET", headers }))
        .then(async (res) => {
          if (!res || (res.status && (res.status < 200 || res.status >= 300))) {
            const cleanErr = recordFailure(`HTTP ${res?.status || "error"}`);
            return { ok: false, synced: false, status: "error", error: cleanErr };
          }
          const data = typeof res.json === "function" ? await res.json() : res;
          const remote = data?.preferences?.aither_shell;
          if (remote && typeof remote === "object") {
            const resApply = applyCloudShellPrefs(remote, { applyLayout });
            recordSuccess();
            return { ok: true, synced: true, status: "online", ...resApply };
          }
          recordSuccess();
          return { ok: true, synced: true, status: "online", applied: false };
        })
        .catch((err) => {
          const cleanErr = recordFailure(err?.message || "Sync request failed");
          return { ok: false, synced: false, status: "error", error: cleanErr };
        });
    }
    return new Promise((resolve) => {
      const req = https.request({
        hostname: "app.aitherium.com", port: 443, path: "/api/settings/preferences", method: "GET", timeout: 4500, headers,
      }, (res) => {
        let out = "";
        res.on("data", (c) => { out += c; });
        res.on("end", () => {
          if (res.statusCode < 200 || res.statusCode >= 300) {
            const cleanErr = recordFailure(`HTTP ${res.statusCode}`);
            resolve({ ok: false, synced: false, status: "error", error: cleanErr });
            return;
          }
          try {
            const data = JSON.parse(out);
            const remote = data?.preferences?.aither_shell;
            if (remote && typeof remote === "object") {
              const resApply = applyCloudShellPrefs(remote, { applyLayout });
              recordSuccess();
              resolve({ ok: true, synced: true, status: "online", ...resApply });
              return;
            }
          } catch { /* ignore */ }
          recordSuccess();
          resolve({ ok: true, synced: true, status: "online", applied: false });
        });
      });
      req.on("timeout", () => {
        req.destroy();
        const cleanErr = recordFailure("Sync request timed out");
        resolve({ ok: false, synced: false, status: "error", error: cleanErr });
      });
      req.on("error", (err) => {
        const cleanErr = recordFailure(err?.message || "Sync request error");
        resolve({ ok: false, synced: false, status: "error", error: cleanErr });
      });
      req.end();
    });
  }

  function setUiShell(shellId, { pushCloud = true } = {}) {
    const next = normalizeUiShell(shellId);
    uiShell = next;
    try {
      const desktopCfgFile = path.join(homeDir, ".config", "awnix", "desktop.json");
      const cur = readJsonObjSafe(desktopCfgFile) || { schema: 3 };
      cur.ui_shell = next;
      cur.ui_mode = next === "uprizeos" ? "activity" : (next === "hearth" ? "hearth" : (next === "fairies" ? "fairies" : "power"));
      fs.mkdirSync(path.dirname(desktopCfgFile), { recursive: true });
      fs.writeFileSync(desktopCfgFile, JSON.stringify(cur, null, 2) + "\n", "utf8");
    } catch { /* ignore */ }
    if (platform === "linux" && !process.env.AITHER_TEST_OFFLINE && !process.env.NODE_TEST_CONTEXT) {
      try {
        const body = JSON.stringify({ stage: next });
        const req = http.request({
          hostname: "127.0.0.1",
          port: 47936,
          path: "/stage",
          method: "POST",
          headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) },
          timeout: 600,
        }, () => {});
        req.on("error", () => {});
        req.on("timeout", () => req.destroy());
        req.write(body);
        req.end();
      } catch { /* ignore */ }
    }
    try {
      if (next === "hearth") {
        setTheme(WEAR_PALETTES.hearth);
      } else if (next === "fairies") {
        setTheme(WEAR_PALETTES.fairies);
      } else if (["hearth", "fairies"].includes(String(loadSavedTheme()?.preset || "").toLowerCase())) {
        setTheme(WEAR_PALETTES.aither);
      }
    } catch { /* ignore */ }
    try {
      const delegatedToLinux = platform === "linux" && !isUnifiedLinuxShellEnabled() && fs.existsSync(path.join(homeDir, ".local", "bin", "awnix-shell-mode"));
      if (next === "hearth" && layoutMode !== "zen" && !delegatedToLinux && BrowserWindow && screen) {
        hideUprizeShell();
        openHomeOsShell();
      } else if (next === "uprizeos" && layoutMode !== "zen" && !delegatedToLinux && BrowserWindow && screen) {
        hideHomeOsShell();
        openUprizeShell();
      } else {
        hideHomeOsShell();
        hideUprizeShell();
      }
    } catch { /* ignore */ }
    notifyState();
    if (pushCloud) {
      void syncCloudShellPrefs({ ui_shell: next });
    }
    return getState();
  }
  let currentTheme = null;
  let themeWatcher = null;
  let themeWatchDir = "";
  let themeWatchTimer = null;

  function readThemeJsonSafe(filePath) {
    try {
      if (!filePath || !fs.existsSync(filePath)) return null;
      const parsed = JSON.parse(fs.readFileSync(filePath, "utf8"));
      return parsed && typeof parsed === "object" ? parsed : null;
    } catch {
      return null;
    }
  }

  function loadSavedTheme() {
    const deskRaw = readThemeJsonSafe(themePath);
    const liveRaw = platform === "linux" ? readThemeJsonSafe(liveThemePath) : null;
    const externalLive = liveRaw && liveRaw.source !== "desk" ? liveRaw : null;

    if (deskRaw && externalLive) {
      const deskTs = readThemeTimestampMs(deskRaw, themePath);
      const liveTs = readThemeTimestampMs(externalLive, liveThemePath);
      if (liveTs > deskTs || liveTs === deskTs) {
        currentTheme = normalizeThemePayload(externalLive, normalizeThemePayload(deskRaw));
        return currentTheme;
      }
      currentTheme = normalizeThemePayload(deskRaw);
      return currentTheme;
    }
    if (externalLive) {
      currentTheme = normalizeThemePayload(externalLive, currentTheme || DEFAULT_THEME);
      return currentTheme;
    }
    if (deskRaw) {
      currentTheme = normalizeThemePayload(deskRaw);
      return currentTheme;
    }
    if (currentTheme) return currentTheme;
    currentTheme = normalizeThemePayload(DEFAULT_THEME);
    return currentTheme;
  }

  function setTheme(partial = {}, { mirrorLive = true, source = "desk" } = {}) {
    const base = currentTheme || loadSavedTheme();
    const merged = normalizeThemePayload(partial && typeof partial === "object" ? partial : {}, base);
    currentTheme = merged;
    try {
      writeJsonAtomic(themePath, merged);
    } catch { /* ignore */ }
    if (mirrorLive && platform === "linux" && liveThemePath) {
      try {
        writeJsonAtomic(liveThemePath, toAwnixLiveTheme(merged, { source }));
      } catch { /* ignore */ }
    }
    broadcastTheme(merged);
    return merged;
  }

  function applyLiveThemeUpdate() {
    if (platform !== "linux" || !liveThemePath) return false;
    const liveRaw = readThemeJsonSafe(liveThemePath);
    if (!liveRaw || liveRaw.source === "desk") return false;
    const base = currentTheme || readThemeJsonSafe(themePath) || DEFAULT_THEME;
    const next = normalizeThemePayload(liveRaw, base);
    currentTheme = next;
    try {
      writeJsonAtomic(themePath, next);
    } catch { /* ignore */ }
    broadcastTheme(next);
    return true;
  }

  function stopThemeWatcher() {
    if (process.platform === "win32") { try { winFx.stopWinFxOverlay(); } catch { /* ignore */ } }
    if (themeWatchTimer) {
      clearTimeout(themeWatchTimer);
      themeWatchTimer = null;
    }
    if (themeWatcher) {
      try { themeWatcher.close(); } catch { /* ignore */ }
      themeWatcher = null;
    }
    themeWatchDir = "";
  }

  function findExistingWatchTarget(targetDir) {
    let cur = path.resolve(targetDir);
    while (cur) {
      try {
        if (fs.existsSync(cur) && fs.statSync(cur).isDirectory()) return cur;
      } catch { /* ignore */ }
      const parent = path.dirname(cur);
      if (!parent || parent === cur) break;
      cur = parent;
    }
    return "";
  }

  function attachThemeWatcher() {
    if (platform !== "linux" || !liveThemePath) return false;
    const targetDir = path.dirname(liveThemePath);
    const targetBase = path.basename(liveThemePath);
    const watchDir = findExistingWatchTarget(targetDir);
    if (!watchDir) return false;
    if (themeWatcher && themeWatchDir === watchDir) return true;

    if (themeWatcher) {
      try { themeWatcher.close(); } catch { /* ignore */ }
      themeWatcher = null;
    }
    themeWatchDir = watchDir;
    const watchingParentDir = path.resolve(watchDir) === path.resolve(targetDir);
    const recursiveWatch = !watchingParentDir && process.platform === "darwin";

    const scheduleCheck = () => {
      if (themeWatchTimer) clearTimeout(themeWatchTimer);
      themeWatchTimer = setTimeout(() => {
        themeWatchTimer = null;
        if (!watchingParentDir && !recursiveWatch && fs.existsSync(targetDir)) {
          attachThemeWatcher();
        }
        applyLiveThemeUpdate();
      }, Math.max(0, Number(watchDebounceMs) || 0));
      if (themeWatchTimer.unref) themeWatchTimer.unref();
    };

    try {
      const watchOpts = recursiveWatch ? { persistent: false, recursive: true } : { persistent: false };
      themeWatcher = fs.watch(watchDir, watchOpts, (_eventType, filename) => {
        if (watchingParentDir) {
          const fname = filename ? String(filename) : "";
          if (fname && fname !== targetBase && !fname.startsWith(`${targetBase}.`)) return;
        }
        scheduleCheck();
      });
      themeWatcher.on?.("error", () => {
        stopThemeWatcher();
      });
      if (themeWatcher.unref) themeWatcher.unref();
      return true;
    } catch {
      themeWatcher = null;
      themeWatchDir = "";
      return false;
    }
  }

  function startThemeWatcher() {
    if (process.platform === "win32") { try { winFx.startWinFxOverlay(); } catch { /* ignore */ } }
    if (platform !== "linux") return false;
    return attachThemeWatcher();
  }

  function loadHotbarManifest() {
    const candidates = [
      path.join(rootDir, "vendor", "hotbar-manifest.json"),
      path.join(__dirname, "..", "vendor", "hotbar-manifest.json"),
    ];
    for (const p of candidates) {
      try {
        if (fs.existsSync(p)) {
          const parsed = JSON.parse(fs.readFileSync(p, "utf8"));
          if (parsed && typeof parsed === "object" && parsed.layers) return parsed;
        }
      } catch { /* ignore */ }
    }
    return null;
  }

  function stopReadAloud() {
    if (!readAloudProc) return false;
    const p = readAloudProc;
    readAloudProc = null;
    try { p.kill(); } catch { /* ignore */ }
    return true;
  }

  function speakViaSapi(text) {
    if (!text) return false;
    if (process.platform === "darwin") {
      try {
        const child = spawn("say", [String(text)], { stdio: "ignore" });
        readAloudProc = child;
        child.on("exit", () => { if (readAloudProc === child) readAloudProc = null; });
        child.on("error", () => { if (readAloudProc === child) readAloudProc = null; });
        return true;
      } catch {
        return false;
      }
    }
    if (process.platform === "linux") {
      const spBin = findLinuxBinary("spd-say") || findLinuxBinary("espeak-ng") || findLinuxBinary("espeak");
      if (!spBin) return false;
      try {
        const child = spawn(spBin, [String(text)], { stdio: "ignore" });
        readAloudProc = child;
        child.on("exit", () => { if (readAloudProc === child) readAloudProc = null; });
        child.on("error", () => { if (readAloudProc === child) readAloudProc = null; });
        return true;
      } catch {
        return false;
      }
    }
    if (process.platform !== "win32") return false;
    try {
      const child = spawn(
        "powershell.exe",
        [
          "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command",
          "Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Speak($env:AITHER_READ_TEXT)",
        ],
        {
          stdio: "ignore",
          windowsHide: true,
          env: { ...process.env, AITHER_READ_TEXT: String(text) },
        },
      );
      readAloudProc = child;
      child.on("exit", () => { if (readAloudProc === child) readAloudProc = null; });
      child.on("error", () => { if (readAloudProc === child) readAloudProc = null; });
      return true;
    } catch {
      return false;
    }
  }

  function playSynthWav(synth) {
    return new Promise((resolve) => {
      if (!synth || !synth.ok || !synth.audioBase64) {
        resolve(false);
        return;
      }
      if (hyprAdapter && typeof hyprAdapter.playAudioBase64 === "function") {
        void Promise.resolve(hyprAdapter.playAudioBase64(synth.audioBase64, synth.format))
          .then((ok) => resolve(Boolean(ok)))
          .catch(() => resolve(false));
        return;
      }
      if (platform !== "win32" && platform !== "darwin" && platform !== "linux") {
        resolve(false);
        return;
      }
      try {
        const buf = Buffer.from(synth.audioBase64, "base64");
        if (!buf.length) {
          resolve(false);
          return;
        }
        const fmt = detectAudioFormat(buf, synth.format);
        const audioPath = path.join(os.tmpdir(), `aither-read-${process.pid}-${Date.now()}.${fmt}`);
        fs.writeFileSync(audioPath, buf);
        let child;
        if (platform === "darwin") {
          child = audioSpawner("afplay", [audioPath], { stdio: "ignore" });
        } else if (platform === "linux") {
          const player = findLinuxBinary("pw-play") || findLinuxBinary("paplay") || findLinuxBinary("aplay");
          if (!player) {
            try { if (fs.existsSync(audioPath)) fs.unlinkSync(audioPath); } catch { /* ignore */ }
            resolve(false);
            return;
          }
          child = audioSpawner(player, [audioPath], { stdio: "ignore" });
        } else {
          const psCommand = fmt === "mp3"
            ? [
              "$ErrorActionPreference = 'Stop'",
              "Add-Type -AssemblyName PresentationCore",
              "$p = New-Object System.Windows.Media.MediaPlayer",
              "try {",
              "  $p.Open([uri]$env:AITHER_AUDIO)",
              "  $deadline = (Get-Date).AddSeconds(6)",
              "  while (-not $p.NaturalDuration.HasTimeSpan -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 30 }",
              "  if (-not $p.NaturalDuration.HasTimeSpan) { throw 'Audio duration unavailable' }",
              "  $dur = $p.NaturalDuration.TimeSpan",
              "  $p.Play()",
              "  $playDeadline = (Get-Date).AddSeconds([Math]::Min(180, [Math]::Ceiling($dur.TotalSeconds) + 4))",
              "  while ($p.Position -lt $dur -and (Get-Date) -lt $playDeadline) { Start-Sleep -Milliseconds 60 }",
              "} finally {",
              "  try { $p.Close() } catch {}",
              "  Remove-Item -LiteralPath $env:AITHER_AUDIO -ErrorAction SilentlyContinue",
              "}",
            ].join("; ")
            : [
              "$ErrorActionPreference = 'Stop'",
              "$p = New-Object System.Media.SoundPlayer $env:AITHER_AUDIO",
              "try { $p.PlaySync() } finally { Remove-Item -LiteralPath $env:AITHER_AUDIO -ErrorAction SilentlyContinue }",
            ].join("; ");
          child = audioSpawner(
            "powershell.exe",
            ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", psCommand],
            {
              stdio: "ignore",
              windowsHide: true,
              env: { ...process.env, AITHER_AUDIO: audioPath },
            },
          );
        }
        readAloudProc = child;
        let settled = false;
        const finish = (ok) => {
          if (settled) return;
          settled = true;
          if (readAloudProc === child) readAloudProc = null;
          try { if (fs.existsSync(audioPath)) fs.unlinkSync(audioPath); } catch { /* ignore */ }
          resolve(Boolean(ok));
        };
        child.on("exit", (code) => finish(code === 0));
        child.on("error", () => finish(false));
      } catch {
        resolve(false);
      }
    });
  }

  const narrationQueue = voiceSynth.createNarrationQueue({
    synthesize: (text, opts = {}) => voiceSynth.synthesizeVoice(text, {
      voice: opts.voice || voiceSynth.DEFAULT_VOICE,
      timeoutMs: Math.max(voiceSynth.MIN_PRIMARY_TIMEOUT_MS, Number(opts.timeoutMs) || 35_000),
      sapiFallback: opts.sapiFallback !== false,
      ...opts,
    }),
    play: playSynthWav,
  });

  function enqueueBubbleNarration(text, opts = {}) {
    if (typeof narrate === "function") {
      try { return Promise.resolve(narrate(text, opts)); } catch { return Promise.resolve({ ok: false }); }
    }
    // In lightweight test mocks without an Electron app lifecycle, avoid live :8084 network calls.
    if (!electron?.app || typeof electron.app.whenReady !== "function" || process.env.AWDESK_DISABLE_VOICE_SYNTH === "1") {
      return Promise.resolve({ ok: false, skipped: true });
    }
    return narrationQueue.enqueue(text, {
      voice: opts.voice || "chatterbox:aither",
      sapiFallback: opts.sapiFallback !== false,
    });
  }

  async function toggleReadAloud() {
    if (stopReadAloud()) {
      showOsd("Stopped reading aloud.", 1500, { source: "read-aloud" });
      return;
    }
    let text;
    try { text = String(clipboard?.readText?.() || "").trim(); } catch { text = ""; }
    if (!text) {
      showOsd("Copy or highlight text first, then click Read.", 2400, { source: "read-aloud" });
      return;
    }
    const clean = text.replace(/\s+/g, " ").slice(0, 2400);
    showOsd("Reading aloud via Chatterbox…", 2200, { sub: "Click Read again to stop", source: "read-aloud" });
    const synth = await voiceSynth.synthesizeVoice(clean, {
      voice: "chatterbox:aither",
      timeoutMs: 35_000,
      sapiFallback: false,
    });
    if (synth && synth.ok && synth.audioBase64 && (platform === "win32" || platform === "darwin" || platform === "linux" || Boolean(hyprAdapter))) {
      const played = await playSynthWav(synth);
      if (played) return;
    }
    if (!speakViaSapi(clean)) {
      try { speakAloud(clean.slice(0, 320)); } catch { /* ignore */ }
    }
  }

  function broadcastTheme(palette) {
    for (const w of [topWin, winStripWin, leftWin, rightWin, hotbarWin, tenantWin, missionCtrlWin, calendarWin, launcherWin, stratagemWin, expeditionWin, bubbleWin]) {
      try { if (w && !w.isDestroyed()) w.webContents.send("aither-shell:theme", palette); } catch { /* ignore */ }
    }
    if (typeof onThemeChange === "function") {
      try { onThemeChange(palette); } catch { /* ignore */ }
    }
  }

  function readDeskSession() {
    const baseHome = homeDir || os.homedir();
    let bearerToken = "";
    try {
      const bearerPath = String(process.env.AITHER_SESSION_BEARER_FILE || "").trim()
        || path.join(baseHome, ".aither", "session-bearer");
      if (fs.existsSync(bearerPath)) {
        const raw = fs.readFileSync(bearerPath, "utf8").trim();
        if (raw && !/\s/.test(raw)) bearerToken = raw;
      }
    } catch { /* ignore */ }

    let authToken = "";
    let username = "";
    let email = "";
    let profile = "";
    let user = null;
    try {
      const authPath = path.join(baseHome, ".aither", "auth.json");
      if (fs.existsSync(authPath)) {
        const rawText = fs.readFileSync(authPath, "utf8");
        try {
          const deskSession = require("./desk-session.cjs");
          const picked = deskSession.pickAuthStoreToken?.(rawText);
          if (picked && picked.token) {
            authToken = picked.token;
            profile = picked.profile || "";
            username = picked.username || "";
          }
        } catch { /* fallback to direct parse */ }
        const parsed = JSON.parse(rawText);
        const profiles = parsed && typeof parsed.profiles === "object" && parsed.profiles ? parsed.profiles : {};
        const order = [profile, parsed?.active_profile, "portal", "cloud", ...Object.keys(profiles)].filter(Boolean);
        for (const name of order) {
          const p = profiles[name];
          if (!p || typeof p !== "object") continue;
          if (!authToken && typeof p.access_token === "string" && p.access_token.trim()) {
            const ep = String(p.endpoint || "").toLowerCase();
            if (ep.includes("aitherium.com")) {
              authToken = p.access_token.trim();
              profile = name;
            }
          }
          if (p.user && typeof p.user === "object") {
            user = p.user;
            if (!username) username = String(p.user.username || p.user.display_name || p.user.name || "");
            if (!email) email = String(p.user.email || "");
            if (!profile) profile = name;
            break;
          }
        }
      }
    } catch { /* ignore */ }

    const token = bearerToken || authToken;
    if (!token) return {};
    return {
      token,
      ...(username ? { username } : {}),
      ...(email ? { email } : {}),
      ...(profile ? { profile } : {}),
      ...(user ? { user } : {}),
      source: bearerToken ? "session-bearer" : "auth.json",
    };
  }

  let volCache = { ts: 0, data: { ok: false, volume: null, muted: false } };
  let volPending = null;

  async function readMasterVolume(force = false) {
    if (hyprAdapter && typeof hyprAdapter.readMasterVolume === "function") {
      const now = Date.now();
      if (!force && volCache.ts && (now - volCache.ts) < 1500) return volCache.data;
      if (volPending) return volPending;
      volPending = Promise.resolve(hyprAdapter.readMasterVolume())
        .then((data) => {
          if (data && data.ok) volCache = { ts: Date.now(), data };
          return data || volCache.data;
        })
        .catch(() => volCache.data);
      try { return await volPending; } finally { volPending = null; }
    }
    if (platform === "darwin") {
      const now = Date.now();
      if (!force && volCache.ts && (now - volCache.ts) < 1500) return volCache.data;
      if (volPending) return volPending;
      volPending = runCmdAsync("osascript", ["-e", "get volume settings"], 1500)
        .then((out) => {
          const vm = out.match(/output volume:(\d+)/i);
          const mm = out.match(/output muted:(true|false)/i);
          if (vm) {
            const data = {
              ok: true,
              volume: Math.max(0, Math.min(100, Number(vm[1]))),
              muted: Boolean(mm && mm[1].toLowerCase() === "true"),
            };
            volCache = { ts: Date.now(), data };
            return data;
          }
          return volCache.data;
        })
        .catch(() => volCache.data);
      try { return await volPending; } finally { volPending = null; }
    }
    if (platform !== "win32") return { ok: false, volume: null, muted: false };
    const now = Date.now();
    if (!force && volCache.ts && (now - volCache.ts) < 1500) return volCache.data;
    if (volPending) return volPending;
    volPending = (async () => {
      try {
        const systemAudio = require("./system-audio.cjs");
        const state = await Promise.race([
          systemAudio.getState(),
          new Promise((resolve) => setTimeout(() => resolve({ ok: false }), 2500)),
        ]);
        if (state && state.ok && state.render && typeof state.render.volume === "number") {
          const data = {
            ok: true,
            volume: Math.max(0, Math.min(100, Math.round(state.render.volume))),
            muted: Boolean(state.render.muted),
          };
          volCache = { ts: Date.now(), data };
          return data;
        }
      } catch { /* ignore */ }
      return volCache.data;
    })();
    try {
      return await volPending;
    } finally {
      volPending = null;
    }
  }

  function browserProfileMtime(localAppData, relDir) {
    if (!localAppData) return 0;
    const base = path.join(localAppData, relDir);
    let newest = 0;
    for (const rel of ["Local State", path.join("Default", "Preferences"), path.join("Default", "History")]) {
      try {
        const st = fs.statSync(path.join(base, rel));
        if (st && st.mtimeMs > newest) newest = st.mtimeMs;
      } catch { /* ignore */ }
    }
    return newest;
  }

  function findChromiumAppExe(runningWins = null) {
    if (process.platform !== "win32") return "";
    const localAppData = process.env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local");
    const firstExisting = (list) => {
      for (const p of list) {
        try { if (p && fs.existsSync(p)) return p; } catch { /* ignore */ }
      }
      return "";
    };
    const chromeExe = firstExisting([
      "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
      "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
      path.join(localAppData, "Google", "Chrome", "Application", "chrome.exe"),
    ]);
    const edgeExe = firstExisting([
      "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
      "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
    ]);
    if (!chromeExe) return edgeExe;
    if (!edgeExe) return chromeExe;

    // 1. Prefer whichever browser is currently running (and active if both are open)
    if (Array.isArray(runningWins) && runningWins.length) {
      const chromeRe = /google chrome/i;
      const edgeRe = /microsoft.{0,2}edge/i;
      const chromeWin = runningWins.find((w) => w && chromeRe.test(String(w.title || "")));
      const edgeWin = runningWins.find((w) => w && edgeRe.test(String(w.title || "")));
      if (chromeWin && !edgeWin) return chromeExe;
      if (edgeWin && !chromeWin) return edgeExe;
      if (chromeWin && edgeWin) {
        if (chromeWin.active && !edgeWin.active) return chromeExe;
        if (edgeWin.active && !chromeWin.active) return edgeExe;
      }
    }

    // 2. Fall back to whichever browser has the most recently active user profile
    const chromeMtime = browserProfileMtime(localAppData, path.join("Google", "Chrome", "User Data"));
    const edgeMtime = browserProfileMtime(localAppData, path.join("Microsoft", "Edge", "User Data"));
    if (chromeMtime > edgeMtime) return chromeExe;
    if (edgeMtime > chromeMtime) return edgeExe;
    return chromeExe || edgeExe;
  }

  function withEmbedParam(rawUrl) {
    try {
      const cleaned = /getartcraft\.com/i.test(String(rawUrl || ""))
        ? `http://127.0.0.1:${Number(process.env.AWNIX_MC_PORT || 9446)}/studio?tab=craft`
        : String(rawUrl || "");
      const u = new URL(cleaned);
      const host = u.hostname.toLowerCase();
      if (host === "aitherium.com" || host.endsWith(".aitherium.com")) {
        if (!u.searchParams.has("embed")) u.searchParams.set("embed", "1");
        if (!u.searchParams.has("desk")) u.searchParams.set("desk", "1");
      }
      return u.toString();
    } catch {
      return rawUrl;
    }
  }

  function deriveAppMeta(rawUrl, fallbackTitle = "", explicitKey = "") {
    let key = String(explicitKey || "").trim();
    let title = String(fallbackTitle || "").trim();
    try {
      const u = new URL(String(rawUrl || ""));
      const appParam = u.searchParams.get("app") || u.searchParams.get("tab") || u.searchParams.get("mode") || "";
      if (!key) {
        key = `${u.hostname}${u.pathname}${appParam ? `:${appParam}` : ""}`
          .toLowerCase()
          .replace(/[^a-z0-9._-]+/g, "-")
          .replace(/^-+|-+$/g, "")
          .slice(0, 64) || "aither-app";
      }
      if (!title) {
        if (appParam) title = `AitherOS · ${appParam.replace(/[-_]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())}`;
        else if (u.hostname.startsWith("mail.")) title = "AitherMail";
        else if (u.hostname.startsWith("relay.")) title = "AitherRelay";
        else if (u.hostname.startsWith("pulse.")) title = "Fleet Pulse";
        else if (u.hostname.startsWith("saga.")) title = "Saga Studio";
        else if (u.hostname.includes("openaw.org")) title = "openAW";
        else title = `AitherOS · ${u.pathname.replace(/^\/+/, "").split("/")[0] || u.hostname}`;
      }
    } catch {
      if (!key) key = "aither-app";
      if (!title) title = "AitherOS";
    }
    return { key, title };
  }

  const NATIVE_APP_DEDUP_FAIRY_CSS = [
    "[data-aither-fairy-dock], [data-fairy-swarm], [data-testid='fairy-dock'],",
    ".aither-fairy-dock, .fairy-swarm-overlay, .aither-fairy-fab, #aither-fairy-fab,",
    "[aria-label='Aither Fairy'], [aria-label='Aither Spirit'], [aria-label*='fairy swarm' i] {",
    "  display: none !important; visibility: hidden !important; pointer-events: none !important;",
    "}",
  ].join("\n");

  const hostedSessionPendingByScope = new Map();
  async function ensureHostedSession({ force = false, targetUrl = "" } = {}) {
    const deskSession = require("./desk-session.cjs");
    const expectedTenant = deskSession.expectedTenantForUrl(targetUrl);
    const scopeKey = expectedTenant || "__platform__";
    if (!force && hostedSessionPendingByScope.has(scopeKey)) {
      return hostedSessionPendingByScope.get(scopeKey);
    }
    const task = (async () => {
      // Platform hosts share living-desktop's synced session first; if it returns false
      // (e.g. stale state), fall through to direct multi-profile auth.json hydration.
      // Customer tenant hosts (e.g. tenant.aitherium.com) ALWAYS run strict tenant-matched
      // resolution below and NEVER accept an unchecked platform cookie (fail closed).
      if (!expectedTenant && typeof ensureDesktopSession === "function") {
        try {
          const ok = await ensureDesktopSession({ force });
          if (ok) return true;
        } catch {
          /* fall through to direct partition sync */
        }
      }
      const ses = electron?.session?.fromPartition?.(HOSTED_APP_PARTITION);
      if (!ses || !ses.cookies) return false;
      try {
        let cookieToken = "";
        try {
          const targetHost = targetUrl ? new URL(String(targetUrl)).hostname.toLowerCase() : "";
          const cookies = await ses.cookies.get(
            expectedTenant && targetHost
              ? { url: `https://${targetHost}`, name: deskSession.COOKIE_NAME }
              : { name: deskSession.COOKIE_NAME },
          );
          const hit = Array.isArray(cookies) && cookies.find((c) => {
            if (!c || !c.value || c.httpOnly === true) return false;
            const dom = String(c.domain || "").toLowerCase();
            if (expectedTenant && targetHost) {
              return dom === targetHost || dom === `.${targetHost}`;
            }
            return dom === deskSession.COOKIE_DOMAIN && (c.path || "/") === "/";
          });
          cookieToken = hit ? String(hit.value) : "";
        } catch { cookieToken = ""; }
        const verdict = await deskSession.resolveSession({
          cookieToken: force ? "" : cookieToken,
          authStores: () => deskSession.readAuthStoreTokens({ expectedTenant }),
          vault: async () => "",
          check: (t) => deskSession.checkToken(t),
          expectedTenant,
        });
        if (verdict.action === "set" && verdict.token) {
          const clearUrls = expectedTenant && targetUrl
            ? [new URL(String(targetUrl)).origin]
            : ["https://aitherium.com", "https://www.aitherium.com", "https://api.aitherium.com", "https://app.aitherium.com"];
          for (const u of clearUrls) {
            try { await ses.cookies.remove(u, deskSession.COOKIE_NAME); } catch { /* ignore */ }
            try { await ses.cookies.remove(u, "aither_signed_out"); } catch { /* ignore */ }
          }
          await ses.cookies.set(deskSession.cookieDetails(verdict.token, {
            expiresAt: verdict.expiresAt,
            targetUrl,
          }));
          return true;
        }
        return verdict.action === "keep";
      } catch {
        return false;
      }
    })();
    if (!force) {
      hostedSessionPendingByScope.set(scopeKey, task);
      task.finally(() => {
        if (hostedSessionPendingByScope.get(scopeKey) === task) {
          hostedSessionPendingByScope.delete(scopeKey);
        }
      });
    }
    return task;
  }

  function activeTopReservedPx(disp) {
    const wa = disp?.workArea || disp?.bounds || { x: 0, y: 0, width: 1600, height: 960 };
    const bounds = disp?.bounds || wa;
    let reserved = 0;
    if (topWin && !topWin.isDestroyed() && (!topWin.isVisible || topWin.isVisible())) {
      const topEnd = bounds.y + TOPBAR_HEIGHT;
      if (wa.y < topEnd) reserved = Math.max(reserved, topEnd - wa.y);
    }
    if (winStripWin && !winStripWin.isDestroyed() && (!winStripWin.isVisible || winStripWin.isVisible())) {
      const stripEnd = bounds.y + TOPBAR_HEIGHT + WINSTRIP_HEIGHT;
      if (wa.y < stripEnd) reserved = Math.max(reserved, stripEnd - wa.y);
    }
    return Math.max(0, reserved);
  }

  function openNativeAppWindow(url, matchRe = null, { width = 1280, height = 840, title = "", key = "" } = {}) {
    const targetUrl = withEmbedParam(url);
    const hosted = isAitheriumHostedUrl(targetUrl);
    const meta = deriveAppMeta(targetUrl, title, key);
    const appKey = meta.key;
    const appTitle = meta.title;

    // Singleton focus-or-create for our own native Obsidian Electron app windows
    const existing = appWindows.get(appKey);
    if (existing && existing.win && !existing.win.isDestroyed()) {
      try {
        if (existing.win.isMinimized()) existing.win.restore();
        existing.win.show();
        existing.win.focus();
        if (existing.view && !existing.view.webContents.isDestroyed()) {
          const curUrl = typeof existing.view.webContents.getURL === "function"
            ? String(existing.view.webContents.getURL() || "")
            : "";
          const bouncedToLogin = Boolean(existing.hosted && isAitheriumLoginUrl(curUrl) && !isAitheriumLoginUrl(targetUrl));
          if (existing.url !== targetUrl || bouncedToLogin) {
            existing.url = targetUrl;
            existing.authRetryDone = false;
            if (hosted) {
              void ensureHostedSession({ force: bouncedToLogin, targetUrl }).finally(() => {
                if (!existing.win.isDestroyed() && !existing.view.webContents.isDestroyed()) {
                  void existing.view.webContents.loadURL(targetUrl).catch(() => {});
                }
              });
            } else {
              void existing.view.webContents.loadURL(targetUrl).catch(() => {});
            }
          }
        }
        return existing.win;
      } catch { /* recreate below */ }
    }

    if (BrowserWindow && WebContentsView && screen) {
      wireIpc();
      const disp = screen.getPrimaryDisplay();
      const wa = disp.workArea || disp.bounds || { x: 0, y: 0, width: 1600, height: 960 };
      const topReserved = activeTopReservedPx(disp);
      const { x, y, width: w, height: h } = clampWindowRectToWorkArea({
        workArea: wa,
        desiredWidth: width,
        desiredHeight: height,
        topReserved,
        minWidth: 820,
        minHeight: 240,
        align: "center",
        margin: 20,
      });
      const win = new BrowserWindow({
        x, y, width: w, height: h,
        minWidth: Math.min(720, w), minHeight: Math.min(480, h),
        frame: false,
        resizable: true,
        movable: true,
        skipTaskbar: false,
        alwaysOnTop: false,
        title: appTitle,
        backgroundColor: "#07080B",
        webPreferences: {
          preload: path.join(__dirname, "encasing-shell-preload.cjs"),
          contextIsolation: true,
          nodeIntegration: false,
        },
      });
      const view = new WebContentsView({
        webPreferences: {
          partition: partitionForAppUrl(targetUrl),
          contextIsolation: true,
          nodeIntegration: false,
          sandbox: true,
        },
      });
      if (typeof view.setBackgroundColor === "function") {
        view.setBackgroundColor("#07080B");
      }
      const HEADER_H = 32;
      const layoutView = () => {
        if (win.isDestroyed()) return;
        const cb = win.getContentBounds();
        view.setBounds({
          x: 0,
          y: HEADER_H,
          width: Math.max(0, cb.width),
          height: Math.max(0, cb.height - HEADER_H),
        });
      };
      win.contentView.addChildView(view);
      layoutView();
      win.on("resize", layoutView);
      win.on("maximize", () => setTimeout(layoutView, 40));
      win.on("unmaximize", () => setTimeout(layoutView, 40));
      win.on("show", () => setTimeout(layoutView, 20));

      // Keep links inside native AitherOS windows for *.aitherium.com, external for third-party sites
      view.webContents.setWindowOpenHandler(({ url: childUrl }) => {
        const s = String(childUrl || "");
        if (/^https?:\/\/([^/]+\.)?aitherium\.com(\/|$)/i.test(s)) {
          openNativeAppWindow(s, null, { width: 1280, height: 840 });
          return { action: "deny" };
        }
        if (/^https?:\/\//i.test(s)) openExternalUrl(s);
        return { action: "deny" };
      });

      const seedHostedConsent = (hintUrl = "") => {
        if (!hosted || typeof view.webContents.executeJavaScript !== "function") return;
        try {
          const cur = String(
            hintUrl
            || (typeof view.webContents.getURL === "function" ? view.webContents.getURL() : "")
            || "",
          );
          if (isAitheriumHostedUrl(cur)) {
            void view.webContents.executeJavaScript(SEED_DESK_CONSENT_JS).catch(() => {});
          }
        } catch { /* ignore */ }
      };

      // Suppress duplicate web fairy widgets when Desk's native fairy orb is already running,
      // and proactively seed first-party consent on *.aitherium.com views (strictly honoring
      // any user aitheros-consent-declined choice).
      view.webContents.on("dom-ready", () => {
        try { void view.webContents.insertCSS(NATIVE_APP_DEDUP_FAIRY_CSS); } catch { /* ignore */ }
        seedHostedConsent();
      });
      view.webContents.on("page-title-updated", (_ev, pageTitle) => {
        if (win.isDestroyed()) return;
        const clean = String(pageTitle || "").trim();
        if (clean) {
          win.setTitle(clean);
          try {
            void win.webContents.executeJavaScript(
              `document.getElementById("appTitle") && (document.getElementById("appTitle").textContent = ${JSON.stringify(clean)})`,
            );
          } catch { /* ignore */ }
        }
      });

      const entry = { key: appKey, win, view, url: targetUrl, title: appTitle, hosted, authRetryDone: false, consentRetryDone: false };
      appWindows.set(appKey, entry);

      // One-shot login-bounce & first-visit consent self-heal for hosted *.aitherium.com windows:
      // 1) If a stale/missing cookie bounced to /login (HTTP redirect OR Next.js client router.replace),
      //    force-sync from ~/.aither/auth.json once and return to targetUrl.
      // 2) If FirstVisitGuard bounced a clean app origin to /?returnUrl=... before dom-ready seeded
      //    aitheros-consent, seed consent once and return directly to targetUrl.
      if (hosted) {
        const onHostedNav = (_ev, navUrl) => {
          if (!entry.consentRetryDone && isFirstVisitReturnBounce(navUrl, entry.url)) {
            entry.consentRetryDone = true;
            const seed = typeof view.webContents.executeJavaScript === "function"
              ? view.webContents.executeJavaScript(SEED_DESK_CONSENT_JS).catch(() => false)
              : Promise.resolve(false);
            void seed.finally(() => {
              if (!win.isDestroyed() && !view.webContents.isDestroyed()) {
                void view.webContents.loadURL(entry.url).catch(() => {});
              }
            });
            return;
          }
          if (!isAitheriumLoginUrl(navUrl) && isAitheriumHostedUrl(navUrl)) {
            seedHostedConsent(navUrl);
          }
          if (entry.authRetryDone) return;
          if (!isAitheriumLoginUrl(navUrl) || isAitheriumLoginUrl(entry.url)) return;
          entry.authRetryDone = true;
          void ensureHostedSession({ force: true, targetUrl: entry.url }).then((signedIn) => {
            if (signedIn && !win.isDestroyed() && !view.webContents.isDestroyed()) {
              void view.webContents.loadURL(entry.url).catch(() => {});
            }
          }).catch(() => {});
        };
        view.webContents.on("did-navigate", onHostedNav);
        view.webContents.on("did-redirect-navigation", onHostedNav);
        view.webContents.on("did-navigate-in-page", onHostedNav);
      }

      const renderLoadError = (code, desc, failedUrl) => {
        if (win.isDestroyed() || view.webContents.isDestroyed()) return;
        const safeDesc = String(desc || "Unable to load page").replace(/[<>&"]/g, "");
        const safeUrl = String(failedUrl || targetUrl).replace(/[<>&"]/g, "");
        const html = `<!doctype html><html><body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#07080B;color:#E2E8F0;font-family:system-ui,-apple-system,sans-serif"><div style="max-width:440px;padding:28px;border:1px solid #1E293B;border-radius:12px;background:#0C0E13"><div style="font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:#38BDF8;margin-bottom:8px">AitherOS · Connection Interrupted</div><div style="font-size:15px;font-weight:600;margin-bottom:8px">${safeDesc} (${Number(code) || 0})</div><div style="font-size:12px;color:#94A3B8;word-break:break-all;margin-bottom:18px">${safeUrl}</div><button onclick="location.href=${JSON.stringify(String(targetUrl))}" style="background:#38BDF8;color:#07080B;border:none;border-radius:8px;padding:8px 16px;font-weight:600;cursor:pointer">Retry</button></div></body></html>`;
        void view.webContents.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(html)}`).catch(() => {});
      };
      view.webContents.on("did-fail-load", (_ev, errorCode, errorDescription, validatedURL, isMainFrame) => {
        if (isMainFrame === false || errorCode === -3) return;
        renderLoadError(errorCode, errorDescription, validatedURL);
      });
      view.webContents.on("render-process-gone", (_ev, details) => {
        renderLoadError(-1, `Renderer exited (${details?.reason || "crashed"})`, targetUrl);
      });

      win.on("closed", () => {
        appWindows.delete(appKey);
        try { if (!view.webContents.isDestroyed()) view.webContents.close(); } catch { /* ignore */ }
      });

      void win.loadFile(path.join(__dirname, "encasing-shell-appframe.html"), {
        query: { key: appKey, title: appTitle, url: targetUrl },
      });
      if (hosted) {
        const sessionWithBudget = Promise.race([
          ensureHostedSession({ force: false, targetUrl }).catch(() => false),
          new Promise((resolve) => setTimeout(() => resolve(false), 3500)),
        ]);
        void sessionWithBudget.finally(() => {
          if (!win.isDestroyed() && !view.webContents.isDestroyed()) {
            void view.webContents.loadURL(targetUrl).catch(() => {});
          }
        });
      } else {
        void view.webContents.loadURL(targetUrl).catch(() => {});
      }
      return win;
    }

    // Fallback (headless tests or missing WebContentsView)
    const launch = (wins = null) => {
      const openFinal = (finalUrl) => {
        const exe = findChromiumAppExe(wins);
        if (exe) {
          try {
            spawn(exe, [`--app=${finalUrl}`, `--window-size=${width},${height}`], { detached: true, stdio: "ignore" }).unref();
            return;
          } catch { /* fallback */ }
        }
        openExternalUrl(finalUrl);
      };
      if (hosted) {
        void mintExternalHandoffUrl(targetUrl, { fetchImpl: handoffFetch || globalThis.fetch })
          .then(openFinal)
          .catch(() => openFinal(targetUrl));
      } else {
        openFinal(targetUrl);
      }
    };
    if (winOps.isSupported()) {
      void listWindowsCached().then((wins) => {
        const hit = matchRe && Array.isArray(wins) ? wins.find((w) => w && matchRe.test(String(w.title || ""))) : null;
        if (hit && hit.hwnd) void winOps.focusWindow(hit.hwnd);
        else launch(wins);
      }).catch(() => launch(null));
      return null;
    }
    launch(null);
    return null;
  }

  function openStandaloneApp(url, matchRe = null, opts = {}) {
    return openNativeAppWindow(url, matchRe, opts);
  }

  function closeMissionControl() {
    if (missionCtrlWin && !missionCtrlWin.isDestroyed()) {
      missionCtrlWin.close();
      missionCtrlWin = null;
    }
  }

  function toggleMissionControl(initialBlade = "") {
    if (!BrowserWindow || !screen) return;
    wireIpc();
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea || disp.bounds || { x: 0, y: 0, width: 1600, height: 960 };
    const topReserved = activeTopReservedPx(disp);
    const rect = clampWindowRectToWorkArea({
      workArea: wa,
      desiredWidth: Math.min(1040, Math.max(860, Math.round(wa.width * 0.66))),
      desiredHeight: Math.min(740, Math.max(600, Math.round(wa.height * 0.78))),
      topReserved,
      minWidth: 720,
      minHeight: 240,
      align: "center",
      margin: 12,
      bottomMargin: 12,
    });
    if (missionCtrlWin && !missionCtrlWin.isDestroyed()) {
      if (missionCtrlWin.isVisible() && !initialBlade) {
        missionCtrlWin.hide();
      } else {
        if (missionCtrlWin.isMinimized()) missionCtrlWin.restore();
        try { missionCtrlWin.setBounds(rect); } catch { /* ignore */ }
        missionCtrlWin.show();
        missionCtrlWin.focus();
      }
      return;
    }
    missionCtrlWin = new BrowserWindow({
      ...rect,
      minWidth: Math.min(820, rect.width),
      minHeight: Math.min(580, rect.height),
      frame: false,
      transparent: true,
      resizable: true,
      movable: true,
      skipTaskbar: false,
      alwaysOnTop: false,
      title: "AitherOS Mission Control",
      backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    const qs = initialBlade ? { blade: String(initialBlade) } : undefined;
    void missionCtrlWin.loadFile(resolveAwkitSurface("encasing-shell-mission-control.html"), qs ? { query: qs } : undefined);
    missionCtrlWin.once("ready-to-show", () => {
      try { missionCtrlWin?.show(); missionCtrlWin?.focus(); } catch { /* ignore */ }
    });
    missionCtrlWin.on("closed", () => { missionCtrlWin = null; });
  }

  function openExternalUrl(url) {
    if (typeof openUrl === "function") {
      try { openUrl(url); return; } catch { /* ignore */ }
    }
    shell?.openExternal?.(url);
  }

  async function listInstalledApps(force = false) {
    if (hyprAdapter && typeof hyprAdapter.listInstalledApps === "function") {
      const now = Date.now();
      if (!force && installedAppsCache.apps.length && (now - installedAppsCache.ts) < 300_000) {
        return installedAppsCache.apps;
      }
      try {
        const apps = await Promise.resolve(hyprAdapter.listInstalledApps());
        installedAppsCache = { ts: Date.now(), apps: Array.isArray(apps) ? apps : [] };
        return installedAppsCache.apps;
      } catch {
        return installedAppsCache.apps;
      }
    }
    if (platform !== "win32") return [];
    const now = Date.now();
    if (!force && installedAppsCache.apps.length && (now - installedAppsCache.ts) < 300_000) {
      return installedAppsCache.apps;
    }
    if (installedAppsPending) return installedAppsPending;
    installedAppsPending = (async () => {
      const byName = new Map();
      const skipRe = /^(uninstall|readme|help|manual|documentation|release notes|license|changelog|website|visit |register )/i;
      const walk = (dir, depth = 0) => {
        if (depth > 4) return;
        let entries;
        try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
        for (const ent of entries) {
          const full = path.join(dir, ent.name);
          if (ent.isDirectory()) { walk(full, depth + 1); continue; }
          if (!/\.(lnk|url|appref-ms)$/i.test(ent.name)) continue;
          const name = ent.name.replace(/\.(lnk|url|appref-ms)$/i, "").trim();
          if (!name || skipRe.test(name)) continue;
          const key = name.toLowerCase();
          if (!byName.has(key)) {
            byName.set(key, { name, kind: "lnk", target: full, sub: "Start Menu App" });
          }
        }
      };
      const dirs = [
        path.join(process.env.ProgramData || "C:\\ProgramData", "Microsoft", "Windows", "Start Menu", "Programs"),
        path.join(process.env.APPDATA || path.join(os.homedir(), "AppData", "Roaming"), "Microsoft", "Windows", "Start Menu", "Programs"),
        path.join(os.homedir(), "Desktop"),
        "C:\\Users\\Public\\Desktop",
      ];
      for (const d of dirs) walk(d, 0);
      try {
        const psOut = await runCmdAsync("powershell.exe", [
          "-NoProfile", "-Command",
          "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
        ], 4500);
        if (psOut) {
          const arr = JSON.parse(psOut);
          for (const row of (Array.isArray(arr) ? arr : [arr])) {
            const name = String(row?.Name || "").trim();
            const appId = String(row?.AppID || "").trim();
            if (!name || !appId || skipRe.test(name)) continue;
            const key = name.toLowerCase();
            if (!byName.has(key)) {
              byName.set(key, { name, kind: "uwp", target: appId, sub: "Windows App" });
            }
          }
        }
      } catch { /* keep Start Menu scan */ }
      const apps = Array.from(byName.values()).sort((a, b) => a.name.localeCompare(b.name));
      installedAppsCache = { ts: Date.now(), apps };
      installedAppsPending = null;
      return apps;
    })();
    return installedAppsPending;
  }

  function closeExpeditionInspector() {
    if (expeditionWin && !expeditionWin.isDestroyed()) {
      expeditionWin.close();
      expeditionWin = null;
    }
  }

  function openExpeditionInspector(expId = "") {
    if (!BrowserWindow || !screen) return;
    wireIpc();
    let cleanId = String(expId || "").trim();
    const m = cleanId.match(/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|mirror-[a-z0-9_-]+)/i);
    if (m) cleanId = m[1];
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea || disp.bounds || { x: 0, y: 0, width: 1600, height: 960 };
    const topReserved = activeTopReservedPx(disp);
    const rect = clampWindowRectToWorkArea({
      workArea: wa,
      desiredWidth: Math.min(1140, Math.max(820, Math.round(wa.width * 0.74))),
      desiredHeight: Math.min(760, Math.max(540, Math.round(wa.height * 0.78))),
      topReserved,
      minWidth: 720,
      minHeight: 240,
      align: "center",
      margin: 12,
      bottomMargin: 12,
    });
    if (expeditionWin && !expeditionWin.isDestroyed()) {
      try { expeditionWin.setBounds(rect); } catch { /* ignore */ }
      expeditionWin.show();
      expeditionWin.focus();
      if (cleanId) expeditionWin.webContents.send("aither-shell:tab", `__exp:${cleanId}`);
      return;
    }
    expeditionWin = new BrowserWindow({
      ...rect,
      minWidth: Math.min(720, rect.width),
      minHeight: Math.min(460, rect.height),
      frame: false, resizable: true, movable: true,
      skipTaskbar: false, alwaysOnTop: false,
      title: "AitherOS Expeditions", backgroundColor: "#06080E",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true, nodeIntegration: false,
      },
    });
    const qs = cleanId ? { id: cleanId } : {};
    expeditionWin.loadFile(path.join(__dirname, "encasing-shell-expedition.html"), { query: qs });
    expeditionWin.on("closed", () => { expeditionWin = null; });
  }

  function loadUiLauncher(filename) {
    if (typeof loadLauncher === "function") {
      try { return loadLauncher(filename); } catch { /* fall through */ }
    }
    const envUiDir = (process.env.AITHEROS_UI_DIR || "").trim();
    const candidates = [
      path.join(__dirname, "..", "..", "..", "desktop", "windows", filename),
      envUiDir ? path.join(envUiDir, "desktop", "windows", filename) : "",
      process.env.AITHER_UI_ROOT ? path.join(process.env.AITHER_UI_ROOT, "desktop", "windows", filename) : "",
    ].filter(Boolean);
    for (const p of candidates) {
      try {
        if (fs.existsSync(p)) return require(p);
      } catch { /* try next */ }
    }
    return null;
  }

  function localMcBase() {
    return `http://127.0.0.1:${Number(process.env.AWNIX_MC_PORT || 9446)}`;
  }

  function localStrataBase() {
    return `http://127.0.0.1:${Number(process.env.AWNIX_STRATA_PORT || process.env.STRATA_PORT || 9445)}`;
  }

  function localAitherOneBase() {
    return `http://127.0.0.1:${Number(process.env.AITHERONE_PORT || process.env.AITHER_ONE_PORT || 8224)}`;
  }

  function localNexusBase() {
    return `http://127.0.0.1:${Number(process.env.AITHER_NEXUS_PORT || process.env.AWNIX_NEXUS_PORT || process.env.NEXUS_PORT || 8225)}`;
  }

  function openLocalMissionControl(route, matchRe, opts = {}) {
    const cleanRoute = route && String(route).startsWith("/") ? String(route) : `/${String(route || "")}`;
    const localUrl = `${localMcBase()}${cleanRoute}`;
    const openFn = opts.standalone ? openStandaloneApp : openNativeAppWindow;
    const launcher = loadUiLauncher("mission-control-desktop.cjs");
    const waitMs = process.env.AITHER_TEST_OFFLINE === "1" ? 25 : 3500;
    if (launcher && typeof launcher.ensureMissionControlUrl === "function") {
      launcher.ensureMissionControlUrl({ waitMs, route: cleanRoute, fallbackUrl: localUrl }).then((url) => {
        openFn(url || localUrl, matchRe, opts);
      }).catch(() => {
        openFn(localUrl, matchRe, opts);
      });
      return;
    }
    openFn(localUrl, matchRe, opts);
  }

  function openLocalStrata(matchRe, opts = {}) {
    const localUrl = `${localStrataBase()}/`;
    const openFn = opts.standalone === false ? openNativeAppWindow : openStandaloneApp;
    const launcher = loadUiLauncher("strata-desktop.cjs");
    const waitMs = process.env.AITHER_TEST_OFFLINE === "1" ? 25 : 3500;
    if (launcher && typeof launcher.ensureStrataUrl === "function") {
      launcher.ensureStrataUrl({ waitMs, fallbackUrl: localUrl }).then((url) => {
        openFn(url || localUrl, matchRe, opts);
      }).catch(() => {
        openFn(localUrl, matchRe, opts);
      });
      return;
    }
    openFn(localUrl, matchRe, opts);
  }

  function openLocalAitherOne(matchRe, opts = {}) {
    const localUrl = `${localAitherOneBase()}/`;
    const openFn = opts.standalone === false ? openNativeAppWindow : openStandaloneApp;
    const launcher = loadUiLauncher("aitherone-desktop.cjs");
    const waitMs = process.env.AITHER_TEST_OFFLINE === "1" ? 25 : 3500;
    if (launcher && typeof launcher.ensureAitherOneUrl === "function") {
      launcher.ensureAitherOneUrl({ waitMs, fallbackUrl: localUrl }).then((url) => {
        openFn(url || localUrl, matchRe, opts);
      }).catch(() => {
        openFn(localUrl, matchRe, opts);
      });
      return;
    }
    openFn(localUrl, matchRe, opts);
  }

  function openLocalAac(route = "/", opts = {}) {
    const port = Number(process.env.AWNIX_AAC_PORT || 9470) || 9470;
    const cleanRoute = route && String(route).startsWith("/") ? String(route) : `/${String(route || "")}`;
    const localBase = `http://127.0.0.1:${port}`;
    const localUrl = `${localBase}${cleanRoute}`;
    const fallbackUrl = "https://app.aitherium.com/aac";
    const winOpts = {
      width: 1280,
      height: 860,
      title: "AitherAAC Voice Board",
      key: "aither-aac",
      standalone: true,
      ...opts,
    };
    const probeHealth = () => new Promise((resolve) => {
      try {
        const req = http.get(`${localBase}/health`, { timeout: 600 }, (res) => {
          res.resume();
          resolve(res.statusCode === 200);
        });
        req.on("error", () => resolve(false));
        req.on("timeout", () => { try { req.destroy(); } catch { /* ignore */ } resolve(false); });
      } catch {
        resolve(false);
      }
    });
    const tryStartDaemon = () => {
      try {
        const candidates = [
          path.join(os.homedir(), ".local", "bin", "awnix-aac"),
          path.resolve(__dirname, "..", "..", "..", "desktop", "linux", "awnix-aac"),
        ];
        const script = candidates.find((p) => { try { return fs.existsSync(p); } catch { return false; } });
        if (!script) return false;
        const py = process.platform === "win32" ? "python" : "python3";
        const child = spawn(py, [script, "--serve", "--port", String(port), "--no-open"], {
          detached: true,
          stdio: "ignore",
          windowsHide: true,
        });
        child.unref();
        return true;
      } catch {
        return false;
      }
    };
    probeHealth().then(async (alive) => {
      if (alive) {
        openStandaloneApp(localUrl, /aither.?aac|127\.0\.0\.1:9470/i, winOpts);
        return;
      }
      if (process.env.AITHER_TEST_OFFLINE !== "1" && tryStartDaemon()) {
        for (let i = 0; i < 12; i += 1) {
          await new Promise((r) => setTimeout(r, 150));
          if (await probeHealth()) {
            openStandaloneApp(localUrl, /aither.?aac|127\.0\.0\.1:9470/i, winOpts);
            return;
          }
        }
      }
      openNativeAppWindow(fallbackUrl, /aither.?aac/i, winOpts);
    }).catch(() => {
      openNativeAppWindow(fallbackUrl, /aither.?aac/i, winOpts);
    });
  }

  function openLocalNexus(matchRe, opts = {}) {
    const localUrl = `${localNexusBase()}/nexus`;
    const openFn = opts.standalone === false ? openNativeAppWindow : openStandaloneApp;
    const launcher = loadUiLauncher("nexus-desktop.cjs");
    const waitMs = process.env.AITHER_TEST_OFFLINE === "1" ? 25 : 3500;
    if (launcher && typeof launcher.ensureNexusUrl === "function") {
      launcher.ensureNexusUrl({ waitMs, fallbackUrl: localUrl }).then((url) => {
        openFn(url || localUrl, matchRe, opts);
      }).catch(() => {
        openFn(localUrl, matchRe, opts);
      });
      return;
    }
    openFn(localUrl, matchRe, opts);
  }

  function dispatchAction(cmd, arg) {
    if (!cmd) return;
    if (cmd === "radial.open") { toggleRadial(); return; }
    if (cmd === "rolodex.open" || cmd === "app.rolodex") { toggleLauncher({ mode: "rolodex" }); return; }
    if (cmd === "app.rolodex.web") { openStandaloneApp("https://aitherium.com/?app=rolodex", /rolodex/i, { width: 1240, height: 840 }); return; }
    if (cmd.startsWith("launcher.open:")) { toggleLauncher({ initialQuery: cmd.slice("launcher.open:".length) }); return; }
    if (cmd === "launcher.open" || cmd === "search.universal") { toggleLauncher(); return; }
    if (cmd === "launcher.close") { closeLauncher(); return; }
    if (cmd === "stratagem.toggle") { toggleStratagem(); return; }
    if (cmd === "stratagem.close") { closeStratagem(); return; }
    if (cmd === "app.lock" || cmd === "power.lock") {
      try { fleetPower.lock(); } catch { /* ignore */ }
      return;
    }
    if (cmd === "power.stay-awake") {
      toggleStayAwake();
      return;
    }
    if (cmd === "power.sleep") {
      try { fleetPower.sleep(); } catch { /* ignore */ }
      return;
    }
    if (cmd === "power.hibernate") {
      try { fleetPower.hibernate(); } catch { /* ignore */ }
      return;
    }
    if (cmd === "power.settings") {
      try { fleetPower.powerSettings({ openExternal: shell?.openExternal?.bind(shell) }); } catch { /* ignore */ }
      return;
    }
    if (cmd.startsWith("wol.wake:")) {
      const target = cmd.slice("wol.wake:".length).trim();
      if (target) {
        fleetPower.wakeHost(target).then((res) => {
          if (res?.ok) {
            showBubble(`Magic packet sent to ${res.target} (${res.mac})`, 3500, { title: "Wake-on-LAN", source: "fleet-power", persistent: false });
          } else {
            showBubble(res?.error || `Failed to wake ${target}`, 4000, { title: "Wake-on-LAN", source: "fleet-power", persistent: false });
          }
        }).catch(() => {});
      }
      return;
    }
    if (cmd === "power.menu") {
      try {
        if (Menu && typeof Menu.buildFromTemplate === "function") {
          const hosts = fleetPower.loadWolHosts();
          const stayAwakeOn = isStayAwakeActive();
          const template = [
            { label: "Lock Workstation", click: () => dispatchAction("power.lock") },
            {
              label: "Stay Awake (Keep Workstation Online)",
              type: "checkbox",
              checked: stayAwakeOn,
              click: () => dispatchAction("power.stay-awake"),
            },
            { label: "Sleep", click: () => dispatchAction("power.sleep") },
            { label: "Hibernate", click: () => dispatchAction("power.hibernate") },
            { label: "Power & Sleep Settings…", click: () => dispatchAction("power.settings") },
            { type: "separator" },
            { label: "Wake Fleet (WoL)", enabled: false },
            ...hosts.map((h) => ({
              label: `Wake ${h.name} (${h.mac})`,
              click: () => dispatchAction(`wol.wake:${h.name}`),
            })),
          ];
          const menu = Menu.buildFromTemplate(template);
          menu.popup();
        }
      } catch { /* ignore */ }
      return;
    }
    if (cmd === "calendar.close") { closeCalendar(); return; }
    if (cmd === "expedition.close") { closeExpeditionInspector(); return; }
    if (cmd === "app.launch") {
      if (!arg || typeof arg !== "object") return { ok: false, reason: "app.launch requires target object" };
      try {
        if (arg.kind === "uwp" && arg.target) {
          if (platform === "win32") {
            spawnDetached("explorer.exe", [`shell:AppsFolder\\${String(arg.target)}`]);
          } else {
            return { ok: false, reason: "UWP shell:AppsFolder launch is only available on win32" };
          }
        } else if (arg.target && /^https?:\/\//i.test(String(arg.target))) {
          openExternalUrl(String(arg.target));
        } else if (arg.target) {
          void shell?.openPath?.(String(arg.target));
        }
      } catch { /* ignore */ }
      return;
    }
    if (cmd === "shell.toggle") { void toggleShell(); return; }
    if (cmd === "shell.zen") { void setLayout("zen"); return; }
    if (cmd === "shell.layout-toggle") { void toggleZen(); return; }
    if (cmd === "shell.set-layout") { void setLayout(arg); return; }
    if (cmd.startsWith("shell.set-layout:")) { void setLayout(cmd.slice("shell.set-layout:".length)); return; }
    if (cmd === "shell.off") { void closeShell(); return; }
    if (cmd === "shell.minimize-left") { void toggleMinimizeLeft(); return; }
    if (cmd === "shell.autohide-left") { void toggleAutoHideLeft(); return; }
    if (cmd === "shell.left-overlay") { void toggleLeftOverlay(); return; }
    if (cmd === "shell.autohide-right") { void toggleAutoHideRight(); return; }
    if (cmd === "shell.mouse-cycle") { try { cycleMouseMode(); } catch { /* ignore */ } return; }
    if (cmd === "shell.hotbar") { void toggleHotbar(); return; }
    if (cmd === "tenant.open" || cmd === "tenant.show") { openTenantShell(); return; }
    if (cmd === "tenant.hide") { hideTenantShell(); return; }
    if (cmd === "homeos.open" || cmd === "homeos.show" || cmd === "app.hearth") { openHomeOsShell(); return; }
    if (cmd === "homeos.hide") { hideHomeOsShell(); return; }
    if (cmd === "uprizeos.open" || cmd === "uprizeos.show") { openUprizeShell(); return; }
    if (cmd === "uprizeos.hide") {
      hideUprizeShell();
      try {
        const focused = BrowserWindow?.getFocusedWindow?.();
        if (focused && !focused.isDestroyed()) {
          focused.hide();
          return;
        }
      } catch { /* ignore */ }
      hideTenantShell();
      return;
    }
    if (cmd === "app.shop") {
      openLocalMissionControl("/shop", /shop|store|127\.0\.0\.1:9446\/shop/i, { width: 1280, height: 840, title: "UprizeOS Shop & Packs", key: "shop" });
      return;
    }
    if (cmd === "a2ui.prompt") {
      const promptTxt = typeof arg === "string" ? arg.trim() : String((arg && arg.prompt) || "").trim();
      if (promptTxt) {
        openLocalMissionControl(`/?q=${encodeURIComponent(promptTxt)}`, /127\.0\.0\.1:9446/i, { width: 1240, height: 820, title: "Dynamic AI Window", key: "a2ui-prompt" });
      } else {
        openUprizeShell();
      }
      return;
    }
    if (cmd === "a2ui.salescompel" || cmd === "a2ui.zeroauthy" || cmd.startsWith("a2ui.")) {
      const appSlug = cmd.slice("a2ui.".length).trim().toLowerCase();
      if (appSlug) {
        if (platform === "linux") {
          const a2uiBin = findLinuxBinary("awnix-a2ui-host", { homeDir });
          if (a2uiBin && spawnDetached(a2uiBin, ["launch", "--app", appSlug])) return;
        }
        if (appSlug === "zeroauthy") {
          openNativeAppWindow("https://idp.aitherium.com/", /zeroauthy|idp\.aitherium/i, { width: 1200, height: 820, title: "ZeroAuthy IdP", key: "zeroauthy" });
          return;
        }
        if (appSlug === "salescompel") {
          openNativeAppWindow("https://app.aitherium.com/crm", /salescompel|crm/i, { width: 1280, height: 840, title: "SalesCompel CRM", key: "salescompel" });
          return;
        }
        openLocalMissionControl(`/?app=${encodeURIComponent(appSlug)}`, new RegExp(appSlug.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i"), {
          width: 1280,
          height: 840,
          title: `UprizeOS · ${appSlug}`,
          key: `a2ui-${appSlug}`,
          standalone: true,
        });
        return;
      }
    }
    if (
      cmd === "aw.settings.sync"
      || cmd === "aw.recover.list"
      || cmd === "aw.share.status"
      || cmd === "aw.doctor"
      || cmd === "aw.tunnel.status"
      || cmd === "aw.node.status"
      || cmd === "aw.sessions"
      || cmd === "aw.repl"
      || cmd === "aw.predict"
      || cmd === "aw.relay"
    ) {
      try {
        const verbMap = {
          "aw.settings.sync": ["aw-settings", ""],
          "aw.recover.list": ["aw-recover", String(arg || path.join(homeDir, ".aither", "snapshots"))],
          "aw.share.status": ["aw-share", String(arg || "")],
          "aw.doctor": ["aw-doctor", ""],
          "aw.tunnel.status": ["aw-tunnel", ""],
          "aw.node.status": ["aw-node", ""],
          "aw.sessions": ["aw-sessions", ""],
          "aw.repl": ["aw-repl", String(arg || "")],
          "aw.predict": ["aw-predict", ""],
          "aw.relay": ["aw-relay", String(arg || "")],
        };
        const [verb, verbArg] = verbMap[cmd];
        if (cmd === "aw.share.status" && !verbArg) {
          showBubble("Use `awshare publish <file>` or Alt+Space -> aw-share to publish/fetch verified bundles.", 4500, {
            title: "awshare · Verified Bundles",
            source: "aw-bot-stack",
            persistent: false,
            autoSpeak: false,
            sounds: false,
          });
          return;
        }
        void awCli.runAw(verb, verbArg).then((res) => {
          showBubble(String(res?.text || (res?.ok ? "Done." : "Unavailable.")), 5000, {
            title: res?.title || cmd,
            source: "aw-bot-stack",
            persistent: false,
            autoSpeak: false,
            sounds: false,
          });
        }).catch(() => {});
      } catch { /* ignore */ }
      return;
    }
    if (
      cmd === "aw.quiet.status"
      || cmd === "aw.quiet.scream"
      || cmd === "aw.quiet.sleep"
      || cmd === "aw.quiet.wake"
    ) {
      try {
        const subMap = {
          "aw.quiet.status": ["status"],
          "aw.quiet.scream": ["scream-check", "--since", "15m"],
          "aw.quiet.sleep": ["sleep", "all"],
          "aw.quiet.wake": ["wake", "all"],
        };
        const subArgs = subMap[cmd];
        const bin = process.platform === "win32" ? "wsl.exe" : "/usr/local/bin/aither-quiet";
        const argv = process.platform === "win32"
          ? ["-e", "/usr/local/bin/aither-quiet", ...subArgs]
          : subArgs;
        execFile(bin, argv, { timeout: 60000, windowsHide: true }, (err, stdout, stderr) => {
          const text = String(stdout || stderr || (err ? err.message : "Done.")).trim().slice(0, 600);
          showBubble(text || "Done.", 6000, {
            title: `aither-quiet · ${subArgs[0]}`,
            source: "aw-quiet",
            persistent: false,
            autoSpeak: false,
            sounds: false,
          });
        });
      } catch { /* ignore */ }
      return;
    }
    if (cmd === "shell.sidecar" || cmd === "shell.copilot") { void toggleRight("connect"); return; }
    if (cmd === "shell.relay" || cmd === "app.relay") { void openRight("relay"); return; }
    if (cmd === "shell.xr" || cmd === "shell.handcam") {
      const mode = cmd === "shell.handcam" ? "handcam" : "xr";
      const targetUrl = mode === "handcam"
        ? "https://app.aitherium.com/solo?app=xr&mode=handcam"
        : "https://app.aitherium.com/solo?app=xr";
      openNativeAppWindow(targetUrl, /app=xr/i, {
        width: 1180,
        height: 780,
        title: mode === "handcam" ? "Aither XR · 21-pt Hand Cam" : "Aither XR Spatial Hub",
        key: `xr-${mode}`,
      });
      return;
    }
    if (cmd === "app.business") {
      openNativeAppWindow("http://127.0.0.1:47931/business", /127\.0\.0\.1:47931\/business/i, {
        width: 1220,
        height: 820,
        title: "Aither Business Desk",
        key: "business-desk",
      });
      return;
    }
    if (cmd === "shell.capture-markup" || cmd === "capture.markup") {
      try { runCommand("snip.region"); } catch { /* ignore */ }
      return;
    }
    if (cmd === "shell.voice-route" || cmd === "voice.route") {
      const http = require("node:http");
      const payload = JSON.stringify({ action: "toggle", source: "awdesk-overlay", platform: process.platform });
      const req = http.request({
        hostname: "127.0.0.1",
        port: 8362,
        path: "/sessions/voice-route",
        method: "POST",
        timeout: 2500,
        headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(payload) },
      }, (res) => {
        res.resume();
        const ok = res.statusCode >= 200 && res.statusCode < 300;
        showBubble(
          ok ? "Voice routed via :8362 harness voice-router (Alt+V)." : `Voice router returned HTTP ${res.statusCode} — falling back to local Dictate.`,
          4000,
          { title: "Voice Router", source: "voice", persistent: false, autoSpeak: false, sounds: false },
        );
        if (!ok) { try { void openDictate("once"); } catch { /* ignore */ } }
      });
      req.on("error", () => {
        try { void openDictate("once"); } catch { /* ignore */ }
      });
      req.on("timeout", () => { req.destroy(); try { void openDictate("once"); } catch { /* ignore */ } });
      req.write(payload);
      req.end();
      return;
    }
    if (cmd === "shell.ops" || cmd === "shell.c2") { void openRight("ops"); return; }
    if (cmd === "shell.sidecar-close") { void closeRight(); return; }
    if (cmd === "shell.copilot") { void toggleRight("connect"); return; }
    if (cmd === "shell.spirits") { void openRight("spirits"); return; }
    if (cmd === "shell.system") { void openRight("system"); return; }
    if (cmd === "shell.swarm" || cmd === "app.swarm") {
      openLocalMissionControl("/swarm", /swarm|127\.0\.0\.1:9446\/swarm/i, { width: 1320, height: 860, title: "AitherOS Swarm C2", key: "swarm" });
      return;
    }
    if (cmd === "shell.awsh-sessions" || cmd === "shell.awsh-rc") {
      const sub = cmd === "shell.awsh-rc" ? "rc" : "sessions live";
      try {
        if (process.platform === "win32") {
          spawnDetached("wt.exe", ["new-tab", "powershell.exe", "-NoExit", "-Command", `awsh ${sub}`]);
        } else if (platform === "darwin") {
          spawnDetached("osascript", ["-e", `tell application "Terminal" to do script "awsh ${sub}"`]);
        } else {
          const awdeskBin = findLinuxBinary("awdesk", { homeDir });
          if (awdeskBin) {
            spawnDetached(awdeskBin, ["terminal", "--title", `awsh ${sub}`, "--cmd", `awsh ${sub}`]);
          } else {
            const termBin = findLinuxBinary("foot", { homeDir }) || findLinuxBinary("kitty", { homeDir }) || findLinuxBinary("xterm", { homeDir });
            if (termBin) {
              spawnDetached(termBin, ["-e", "bash", "-lc", `awsh ${sub}; exec bash`]);
            } else {
              runCommand("terminal.open", { title: `awsh ${sub}`, harness: "awsh" });
            }
          }
        }
      } catch { /* ignore */ }
      return;
    }
    if (cmd === "shell.fleet-checkin") {
      try {
        if (process.platform === "win32") {
          const psScript = path.join(rootDir, "..", "..", "desktop", "windows", "aither-windows-fleet-checkin.ps1");
          if (!fs.existsSync(psScript)) {
            showBubble("Windows fleet check-in script not installed on this device.", 4000, { title: "Fleet Check-In", source: "c2-ops", persistent: false, autoSpeak: false, sounds: false });
            return;
          }
          void runCmdAsync("powershell.exe", ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", psScript, "-Trigger", "manual"], 30000)
            .then((out) => showBubble(String(out || "Fleet check-in completed.").trim(), 5000, { title: "Fleet Check-In", source: "c2-ops", persistent: false, autoSpeak: false, sounds: false }))
            .catch(() => {});
        } else {
          const bin = findLinuxBinary("awnix-fleet-checkin", { homeDir });
          if (!bin) {
            showBubble("Fleet check-in CLI (awnix-fleet-checkin) is not installed on this host.", 4000, { title: "Fleet Check-In", source: "c2-ops", persistent: false, autoSpeak: false, sounds: false });
            return;
          }
          void runCmdAsync(bin, ["run", "--trigger", "manual"], 30000)
            .then((out) => showBubble(String(out || "Fleet check-in completed.").trim().slice(-240), 5000, { title: "Fleet Check-In", source: "c2-ops", persistent: false, autoSpeak: false, sounds: false }))
            .catch(() => {});
        }
      } catch { /* ignore */ }
      return;
    }
    if (
      cmd === "fusion.preset:sovereign" ||
      cmd === "fusion.preset:balanced" ||
      cmd === "fusion.preset:max" ||
      cmd.startsWith("fusion.preset:")
    ) {
      const preset = cmd.slice("fusion.preset:".length).trim().toLowerCase();
      if (["sovereign", "balanced", "max"].includes(preset)) {
        try { router.setPreference({ fusionPreset: preset }); } catch { /* ignore */ }
        const osc = resolveOsControlBridge();
        if (osc && typeof osc.executeIntent === "function") {
          try {
            void osc.executeIntent({
              domain: "model_route",
              action: "set",
              params: { fusion_preset: preset },
            }, { capture: "push-to-talk", confirmed: true, speakerVerified: true }).catch(() => {});
          } catch { /* ignore */ }
        }
        try {
          const { internalCaOptions } = require("./internal-ca.cjs");
          const payload = JSON.stringify({ preset });
          const req = https.request({
            hostname: "127.0.0.1",
            port: 8150,
            path: "/v1/fusion/policy",
            method: "PUT",
            ...internalCaOptions(),
            headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(payload) },
          }, (res) => {
            res.resume();
            showBubble(`Fusion preset switched to ${preset.toUpperCase()}.`, 4000, { title: "Fusion C2", source: "c2-ops", persistent: false, autoSpeak: false, sounds: false });
          });
          req.on("error", () => {});
          req.write(payload);
          req.end();
        } catch { /* offline safe */ }
      }
      return;
    }
    if (cmd === "shell.harness") { void openRight("harness"); return; }
    if (cmd === "shell.awstack") { void openRight("harness"); return; }
    if (cmd === "shell.model-posture") {
      if (Menu && typeof Menu.buildFromTemplate === "function") {
        try {
          const snap = router.getSnapshot();
          const healthEntries = Object.entries(snap.health || {});
          const routingModes = [
            ["local_only", "Local Only ($0 Sovereign)"],
            ["local_first", "Local First (Fast Fallback)"],
            ["hybrid_fusion", "Hybrid Fusion"],
            ["cloud_primary", "Cloud Primary"],
          ];
          const presets = [
            ["sovereign", "Fusion: Sovereign ($0)"],
            ["balanced", "Fusion: Balanced"],
            ["max", "Fusion: Max"],
          ];
          const template = [
            { label: "Model Posture & Routing", enabled: false },
            ...routingModes.map(([modeId, label]) => ({
              label,
              type: "radio",
              checked: snap.routing_mode === modeId,
              click: () => {
                router.setPreference({ routingMode: modeId });
                notifyState();
                showBubble(`Routing mode set to ${label}.`, 3000, { title: "Model Router", source: "model-router", persistent: false, autoSpeak: false, sounds: false });
              },
            })),
            { type: "separator" },
            ...presets.map(([presetId, label]) => ({
              label,
              type: "radio",
              checked: snap.fusion_preset === presetId,
              click: () => dispatchAction(`fusion.preset:${presetId}`),
            })),
            ...(healthEntries.length ? [
              { type: "separator" },
              { label: "Endpoint Health", enabled: false },
              ...healthEntries.map(([k, st]) => ({
                label: `${st.inCooldown ? "○" : "●"} ${k} (${st.emaMs != null ? `${Math.round(st.emaMs)}ms` : "ready"}${st.inCooldown ? ", cooldown" : ""})`,
                enabled: false,
              })),
            ] : []),
            { type: "separator" },
            { label: "Models: Status (what is running where)", click: () => { try { runCommand("models.status"); } catch { /* ignore */ } } },
            { label: "Full Mesh (DeepSeek split + drafter + gemma4)", click: () => { try { runCommand("models.full-mesh"); } catch { /* ignore */ } } },
            { label: "Pool Fast (DeepSeek max tok/s)", click: () => { try { runCommand("models.pool-fast"); } catch { /* ignore */ } } },
            { label: "Pool Lean (DeepSeek local + gemma4)", click: () => { try { runCommand("models.pool-lean"); } catch { /* ignore */ } } },
            { type: "separator" },
            { label: "Workspace & Model Settings…", click: () => openLocalMissionControl("/settings", /settings|127\.0\.0\.1:9446\/settings/i, { width: 1160, height: 800, title: "AitherOS Settings", key: "settings", standalone: true }) },
            { label: "Local GPU & System Telemetry", click: () => { void openRight("system"); } },
          ];
          const menu = Menu.buildFromTemplate(template);
          const popupWin = (topWin && !topWin.isDestroyed()) ? topWin : undefined;
          menu.popup(popupWin ? { window: popupWin } : {});
          return;
        } catch { /* fallback to settings */ }
      }
      openLocalMissionControl("/settings", /settings|127\.0\.0\.1:9446\/settings/i, { width: 1160, height: 800, title: "AitherOS Settings", key: "settings", standalone: true });
      return;
    }
    if (cmd === "console.open") {
      // Owner 2026-12-07: "Open Aither" launches AitherOne unified workspace — NEVER the public marketing page.
      cmd = "app.aitherone";
    }
    if (cmd === "browser.open") {
      // Native AitherBrowser inside AitherDesk first (Windows, Linux, macOS).
      // Only fall back to external Chrome/Chromium/OS browser when explicitly disabled or unavailable.
      const explicitUrl = (typeof arg === "string" && /^https?:\/\//i.test(arg.trim()))
        ? arg.trim()
        : (arg && typeof arg === "object" && typeof arg.url === "string" && /^https?:\/\//i.test(arg.url.trim())
          ? arg.url.trim()
          : "");
      if (typeof openBrowser === "function") {
        try {
          if (openBrowser(explicitUrl || null)) return;
        } catch { /* fall through to external fallback */ }
      }
      const osUrl = explicitUrl || "https://app.aitherium.com/os";
      const launchChromeOrExternal = (chromeExe) => {
        void mintExternalHandoffUrl(osUrl, { fetchImpl: handoffFetch || globalThis.fetch })
          .then((finalUrl) => {
            if (chromeExe) {
              try { spawn(chromeExe, [finalUrl], { detached: true, stdio: "ignore" }).unref(); return; } catch { /* fall through */ }
            }
            openExternalUrl(finalUrl);
          })
          .catch(() => {
            if (chromeExe) {
              try { spawn(chromeExe, [osUrl], { detached: true, stdio: "ignore" }).unref(); return; } catch { /* fall through */ }
            }
            openExternalUrl(osUrl);
          });
      };
      if (hyprAdapter && typeof hyprAdapter.openBrowser === "function") {
        void mintExternalHandoffUrl(osUrl, { fetchImpl: handoffFetch || globalThis.fetch })
          .then((finalUrl) => hyprAdapter.openBrowser(finalUrl))
          .catch(() => hyprAdapter.openBrowser(osUrl));
        return;
      }
      if (platform === "win32") {
        const chromePaths = [
          "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
          "C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe",
          path.join(process.env.LOCALAPPDATA || "", "Google", "Chrome", "Application", "chrome.exe"),
        ].filter((p) => { try { return Boolean(p) && fs.existsSync(p); } catch { return false; } });
        if (appBar.isSupported()) {
          void listWindowsCached().then((wins) => {
            const existing = Array.isArray(wins) ? wins.find((w) => w && /google chrome|chromium|brave/i.test(String(w.title || ""))) : null;
            if (existing && existing.hwnd) {
              void appBar.focusWindow(existing.hwnd);
            } else {
              launchChromeOrExternal(chromePaths[0] || "");
            }
          }).catch(() => {
            launchChromeOrExternal(chromePaths[0] || "");
          });
          return;
        }
        if (chromePaths[0]) {
          launchChromeOrExternal(chromePaths[0]);
          return;
        }
      }
      launchChromeOrExternal("");
      return;
    }
    if (cmd === "chat.open" || cmd === "spirit.aither" || cmd === "app.chat") {
      // Owner 2026-12-07: consolidate Chat directly into awcopilot Chat tab — never spawn duplicate embed-chat window.
      const focusTab = (arg && typeof arg === "object" && arg.focusTab) ? String(arg.focusTab) : "chat";
      const prefill = (arg && typeof arg === "object" && arg.prefill) ? String(arg.prefill) : "";
      void openRight("connect", { focusTab, prefill });
      return;
    }
    if (cmd === "app.messenger" || cmd === "messenger.open") {
      void openRight("connect", { focusTab: "messenger" });
      return;
    }
    if (cmd === "app.dreams" || cmd === "dreams.open") {
      openLocalMissionControl("/dreams", /dreams|127\.0\.0\.1:9446\/dreams/i, { width: 1420, height: 900, title: "Dreams · Daydream · Slumber · AitherSense", key: "dreams" });
      return;
    }
    if (cmd === "app.flamegraph") {
      openLocalMissionControl("/brain#flame", /flame|brain|127\.0\.0\.1:9446/i, { width: 1420, height: 900, title: "Six Pillars · FlameGraph", key: "flamegraph" });
      return;
    }
    if (cmd === "app.neurons") {
      openLocalMissionControl("/brain#neurons", /neurons|brain|127\.0\.0\.1:9446/i, { width: 1400, height: 900, title: "Six Pillars · Neurons", key: "neurons" });
      return;
    }
    if (cmd === "app.tasks") {
      openLocalMissionControl("/tasks", /tasks|127\.0\.0\.1:9446/i, { width: 1360, height: 880, title: "Mission Control · Tasks", key: "mc-tasks" });
      return;
    }
    if (cmd === "app.awgit") {
      openLocalMissionControl("/git", /git|127\.0\.0\.1:9446/i, { width: 1380, height: 880, title: "awGit · Semantic Version Control", key: "awgit" });
      return;
    }
    if (cmd === "app.calendar.web") {
      openLocalMissionControl("/calendar", /calendar|127\.0\.0\.1:9446/i, { width: 1320, height: 860, title: "Mission Control · Calendar", key: "mc-calendar" });
      return;
    }
    if (cmd === "brain.warm_kv" || cmd === "brain.compact" || cmd === "brain.prune_stale") {
      const actionMap = {
        "brain.warm_kv": "warm_kv",
        "brain.compact": "compact_history",
        "brain.prune_stale": "prune_stale",
      };
      const curateAction = actionMap[cmd];
      const mcPort = Number(process.env.AWNIX_MC_PORT || 9446);
      void postJson(`http://127.0.0.1:${mcPort}/api/cognitive/curate`, { action: curateAction }, {}, 6000)
        .then((res) => {
          const ok = res && res.ok !== false && !res.error;
          const msg = String(res?.message || res?.summary || res?.status || (ok ? `Brain curate (${curateAction}) completed.` : `Brain curate (${curateAction}) failed.`));
          showBubble(msg, 3500, { title: "Six Pillars Brain", source: "mission-control", category: "brain", persistent: false });
        })
        .catch((err) => {
          showBubble(`Brain curate (${curateAction}) unavailable: ${String(err?.message || err || "offline")}`, 4000, {
            title: "Six Pillars Brain",
            source: "mission-control",
            category: "brain",
            persistent: false,
          });
        });
      return;
    }
    if (cmd === "app.skills") {
      openLocalMissionControl("/skills", /skills|127\.0\.0\.1:9446\/skills/i, { width: 1360, height: 880, title: "AitherOS · Skills", key: "skills" });
      return;
    }
    if (cmd === "inbox.open" || cmd === "app.decisions") {
      openLocalMissionControl("/decisions", /decisions|inbox|127\.0\.0\.1:9446\/decisions/i, { width: 1120, height: 780, title: "AitherOS Decisions", key: "decisions", standalone: true });
      return;
    }
    if (cmd === "settings.open" || cmd === "app.profile") {
      openLocalMissionControl("/settings", /settings|127\.0\.0\.1:9446\/settings/i, { width: 1160, height: 800, title: "AitherOS Settings", key: "settings", standalone: true });
      return;
    }
    if (cmd === "shell.user-hub") {
      openLocalMissionControl("/settings", /settings|hub|127\.0\.0\.1:9446\/settings/i, { width: 1200, height: 820, title: "AitherOS · User Hub", key: "user-hub" });
      return;
    }
    if (cmd === "app.awsettings") {
      if (platform === "win32") {
        if (spawnDetached("wt.exe", ["powershell.exe", "-NoExit", "-Command", "awsettings status; Write-Host ''; awsettings domains"])) return;
      } else if (platform === "darwin") {
        if (spawnDetached("osascript", ["-e", "tell application \"Terminal\" to do script \"awsettings status; echo ''; awsettings domains\""])) return;
      } else {
        const awdeskBin = findLinuxBinary("awdesk", { homeDir });
        if (awdeskBin && spawnDetached(awdeskBin, ["terminal", "--title", "awsettings", "--cmd", "awsettings status; echo ''; awsettings domains"])) return;
      }
      try {
        void awCli.runAw("aw-settings", "").then((res) => {
          showBubble(String(res?.text || (res?.ok ? "awsettings ready." : "Opened settings.")), 4500, {
            title: "awsettings",
            source: "aw-bot-stack",
            persistent: false,
            autoSpeak: false,
            sounds: false,
          });
        }).catch(() => {});
      } catch { /* ignore */ }
      dispatchAction("settings.open");
      return;
    }
    if (cmd === "explorer.open") {
      if (platform === "win32") {
        try { require("./files-window.cjs").createFilesWindow(); return; } catch { /* fall through */ }
      } else if (process.platform === "darwin") {
        try { shell?.openPath?.(homeDir); return; } catch { /* fall through */ }
      } else {
        openStandaloneApp("http://127.0.0.1:9445/", /strata|127\.0\.0\.1:9445/i, { width: 1360, height: 880, title: "AitherStrata Files", key: "strata" });
        return;
      }
    }
    if (cmd === "terminal.pwsh") {
      if (platform === "win32") {
        if (spawnDetached("wt.exe", ["powershell.exe"])) return;
        if (spawnDetached("powershell.exe", [])) return;
      } else if (platform === "darwin") {
        const pwshMac = findLinuxBinary("pwsh", { homeDir });
        if (spawnDetached("osascript", ["-e", `tell application "Terminal" to do script "${pwshMac ? "pwsh" : "zsh"}"`])) return;
      } else {
        const awdeskBin = findLinuxBinary("awdesk", { homeDir });
        if (awdeskBin && spawnDetached(awdeskBin, ["terminal", "--pwsh"])) return;
      }
      return dispatchAction("terminal.open", arg);
    }
    if (cmd === "terminal.open") {
      if (process.platform === "win32") {
        const cleanLabel = (v) =>
          Array.from(String(v == null ? "" : v), (ch) => {
            const code = ch.charCodeAt(0);
            return code < 32 || code === 127 ? " " : ch;
          }).join("").trim().slice(0, 80);
        let wtArgs = ["-w", "0", "nt", "--title", "✦ awsh", "--suppressApplicationTitle"];
        if (typeof arg === "string" && cleanLabel(arg)) {
          const raw = cleanLabel(arg);
          const tabTitle = raw.startsWith("✦") ? raw : `✦ ${raw}`;
          wtArgs = ["-w", "0", "nt", "--title", tabTitle, "--suppressApplicationTitle", "powershell.exe"];
        } else if (arg && typeof arg === "object") {
          const title = cleanLabel(arg.title);
          const sessionId = cleanLabel(arg.sessionId);
          const harness = cleanLabel(arg.harness);
          const agent = cleanLabel(arg.agent);
          const cwd = typeof arg.cwd === "string" ? arg.cwd.trim() : "";
          let tabTitle = "✦ awsh";
          if (title) {
            tabTitle = title.startsWith("✦") ? title : `✦ ${title}`;
          } else if (sessionId) {
            const prefix = [harness || "awsh", agent].filter(Boolean).join("/");
            tabTitle = `✦ ${prefix} · ${sessionId.slice(0, 8)}`;
          } else if (harness || agent) {
            tabTitle = `✦ ${[harness || "awsh", agent].filter(Boolean).join(" · ")}`;
          } else if (cwd) {
            tabTitle = `✦ ${path.basename(cwd) || "awsh"}`;
          }
          wtArgs = ["-w", "0", "nt", "--title", tabTitle, "--suppressApplicationTitle", ...(cwd ? ["-d", cwd] : []), "powershell.exe"];
        }
        if (spawnDetached("wt.exe", wtArgs)) return;
      } else if (platform === "darwin") {
        if (arg && typeof arg === "object" && String(arg.harness || "").toLowerCase() === "awsh") {
          if (spawnDetached("osascript", ["-e", "tell application \"Terminal\" to do script \"awsh\""])) return;
        } else if (spawnDetached("open", ["-a", "Terminal"])) {
          return;
        }
      } else if (hyprAdapter && typeof hyprAdapter.openTerminal === "function") {
        if (hyprAdapter.openTerminal()) return;
      } else {
        const awdeskBin = findLinuxBinary("awdesk", { homeDir });
        if (awdeskBin) {
          const isAwsh = Boolean(arg && typeof arg === "object" && String(arg.harness || "").toLowerCase() === "awsh");
          try { spawn(awdeskBin, isAwsh ? ["terminal", "--awsh"] : ["terminal"], { detached: true, stdio: "ignore" }).unref(); return; } catch { /* fall through */ }
        }
      }
    }
    if (cmd === "app.pillars" || cmd === "app.brain") {
      openLocalMissionControl("/brain", /six pillars|127\.0\.0\.1:9446|brain/i, { width: 1380, height: 880, title: "Six Pillars Cognitive Spine", key: "pillars" });
      return;
    }
    if (cmd === "app.aitherone") {
      openLocalAitherOne(/aitherone|127\.0\.0\.1:8224/i, { width: 1440, height: 920, title: "AitherOne", key: "aitherone" });
      return;
    }
    if (cmd === "app.strata" || cmd === "files.open" || cmd === "strata.open") {
      openLocalStrata(/strata|127\.0\.0\.1:9445/i, { width: 1360, height: 880, title: "AitherStrata Files", key: "strata" });
      return;
    }
    if (cmd === "app.nexus") {
      openLocalNexus(/nexus|127\.0\.0\.1:8225/i, { width: 1380, height: 880, title: "AitherNexus", key: "nexus" });
      return;
    }
    if (cmd === "app.secrets" || cmd === "app.lockbox") {
      try {
        const res = runCommand("secrets.open");
        if (!res || !res.unhandled) return;
      } catch { /* fallback below */ }
      openStandaloneApp("https://app.aitherium.com/workspace/secrets", /secrets|lockbox/i, { width: 1120, height: 780, title: "Aither Secrets & Lockbox", key: "lockbox" });
      return;
    }
    if (cmd === "app.agy") {
      if (winOps.isSupported()) {
        void listWindowsCached().then((wins) => {
          const hit = Array.isArray(wins)
            ? wins.find((w) => w && awkitClassifier.isNativeAntigravity(w))
            : null;
          if (hit && hit.hwnd) void winOps.focusWindow(hit.hwnd);
          else toggleLauncher();
        }).catch(() => toggleLauncher());
        return;
      }
      toggleLauncher();
      return;
    }
    if (cmd === "app.cmdctr") { toggleMissionControl(); return; }
    if (cmd === "app.beadspace" || cmd === "app.aither-beadspace") { toggleBeadspaceWindow(); return; }
    if (cmd === "app.cmdctr.close") { closeMissionControl(); return; }
    if (cmd === "app.cmdctr.web" || cmd === "app.ops") {
      openLocalMissionControl("/ops", /mission control|ops|127\.0\.0\.1:9446\/ops/i, { width: 1360, height: 880, title: "Mission Control · Ops", key: "ops" });
      return;
    }
    if (cmd === "app.openaw" || cmd.startsWith("app.openaw:")) {
      let openawUrl = "https://www.openaw.org/";
      try {
        const homeDir = os.homedir();
        const explicitSlug = cmd.startsWith("app.openaw:") ? cmd.slice("app.openaw:".length).trim().toLowerCase() : "";
        const oawFile = path.join(homeDir, ".aither", "openaw.json");
        const wsFile = path.join(homeDir, ".aither", "active-workspace.json");
        const oawCfg = fs.existsSync(oawFile) ? JSON.parse(fs.readFileSync(oawFile, "utf8")) : {};
        const wsCfg = fs.existsSync(wsFile) ? JSON.parse(fs.readFileSync(wsFile, "utf8")) : {};
        const origin = String(oawCfg.origin || "https://www.openaw.org").replace(/\/+$/, "");
        const tenantMap = (oawCfg.tenant_world_map && typeof oawCfg.tenant_world_map === "object") ? oawCfg.tenant_world_map : {};
        const activeSlug = explicitSlug || (wsCfg.tenant_id && tenantMap[wsCfg.tenant_id]) || oawCfg.active_world || "";
        if (/^https?:\/\//i.test(origin)) {
          openawUrl = activeSlug && /^[a-z0-9][a-z0-9_-]{0,63}$/.test(activeSlug)
            ? `${origin}/#p=${encodeURIComponent(activeSlug)}`
            : `${origin}/`;
        }
      } catch { /* fallback to default openaw.org */ }
      openNativeAppWindow(openawUrl, /openaw/i, { width: 1280, height: 840, title: "openAW", key: "openaw" });
      return;
    }
    if (cmd === "app.ctrlctr") {
      openLocalMissionControl("/settings", /settings|127\.0\.0\.1:9446\/settings/i, { width: 1160, height: 800, title: "AitherOS Settings", key: "settings" });
      return;
    }
    if (cmd === "app.audio") { try { runCommand("audio.settings"); } catch { /* ignore */ } return; }
    if (cmd === "app.notes") { try { runCommand("note.new"); } catch { /* ignore */ } return; }
    if (cmd === "app.clip") { toggleLauncher(); return; }
    if (cmd === "agent.do") {
      try { void Promise.resolve(onReadContext?.({ fly: true, reason: "agent.do" })).catch(() => {}); } catch { /* ignore */ }
      void toggleRight("connect");
      return;
    }
    if (cmd === "app.read" || cmd === "read.aloud") {
      try { void Promise.resolve(onReadContext?.({ fly: true, reason: "read.aloud" })).catch(() => {}); } catch { /* ignore */ }
      void toggleReadAloud();
      return;
    }
    if (cmd === "app.magnify") {
      if (platform === "win32") {
        const magExe = path.join(process.env.WINDIR || "C:\\Windows", "System32", "Magnify.exe");
        try {
          if (shell && typeof shell.openPath === "function") {
            void Promise.resolve(shell.openPath(magExe)).then((err) => {
              if (err) {
                spawnDetached("cmd.exe", ["/c", "start", "", "magnify.exe"], { windowsHide: true });
              }
            });
            return;
          }
          spawnDetached("cmd.exe", ["/c", "start", "", "magnify.exe"], { windowsHide: true });
          return;
        } catch { /* ignore */ }
      } else if (platform === "darwin") {
        openExternalUrl("x-apple.systempreferences:com.apple.Accessibility-Settings.extension?Zoom");
        return;
      } else {
        const magBin = findLinuxBinary("awnix-magnify", { homeDir });
        if (magBin && spawnDetached(magBin, ["toggle"])) return;
        const ccBin = findLinuxBinary("awnix-control-center", { homeDir });
        if (ccBin && spawnDetached(ccBin, ["--tab", "display"])) return;
      }
      try { runCommand("snip.region"); } catch { /* ignore */ }
      return;
    }
    if (cmd === "app.calendar") { toggleCalendar(); return; }
    if (cmd === "app.mail") { openStandaloneApp("https://mail.aitherium.com/", /aithermail|mail\.aitherium/i, { width: 1260, height: 840 }); return; }
    if (cmd === "app.artcraft" || cmd === "app.draw") {
      const launcher = loadUiLauncher("artcraft-desktop.cjs");
      if (launcher && typeof launcher.launchOrResolveArtCraft === "function" && process.env.AITHER_TEST_OFFLINE !== "1") {
        launcher.launchOrResolveArtCraft({ preferNative: cmd === "app.artcraft" }).then((res) => {
          if (res && res.launchedNative) return;
          openLocalMissionControl("/studio?tab=craft", /artcraft|studio|127\.0\.0\.1:9446\/studio/i, { width: 1380, height: 880, title: "ArtCraft · Image Studio", key: "artcraft" });
        }).catch(() => {
          openLocalMissionControl("/studio?tab=craft", /artcraft|studio|127\.0\.0\.1:9446\/studio/i, { width: 1380, height: 880, title: "ArtCraft · Image Studio", key: "artcraft" });
        });
        return;
      }
      openLocalMissionControl("/studio?tab=craft", /artcraft|studio|127\.0\.0\.1:9446\/studio/i, { width: 1380, height: 880, title: "ArtCraft · Image Studio", key: "artcraft" });
      return;
    }
    if (cmd === "app.pulse") { toggleMissionControl("pulse"); return; }
    if (cmd === "app.pulse.web") { openNativeAppWindow("https://pulse.aitherium.com/", /fleet pulse|pulse\.aitherium/i, { width: 1320, height: 860, title: "Fleet Pulse", key: "pulse-web" }); return; }
    if (cmd === "app.darkmatters") { openNativeAppWindow("https://aitherium.com/?app=darkmatters", /dark.?matters/i, { width: 1400, height: 900, title: "Dark Matters", key: "darkmatters" }); return; }
    if (cmd === "app.mediaforge" || cmd === "app.studio") {
      openLocalMissionControl("/studio", /media|iris|studio|127\.0\.0\.1:9446\/studio/i, { width: 1380, height: 880, title: "Iris Media Studio", key: "mediaforge" });
      return;
    }
    if (cmd === "app.eusyra") {
      openLocalMissionControl("/studio?tab=eusyra", /eusyra|studio|127\.0\.0\.1:9446\/studio/i, { width: 1360, height: 880, title: "Eusyra Studio", key: "eusyra" });
      return;
    }
    if (cmd === "app.iris") {
      openLocalMissionControl("/studio", /iris|studio|127\.0\.0\.1:9446\/studio/i, { width: 1380, height: 880, title: "Iris Studio", key: "iris" });
      return;
    }
    if (cmd === "app.fusion") {
      openLocalMissionControl("/fusion", /fusion|router|127\.0\.0\.1:9446\/fusion/i, { width: 1320, height: 860, title: "Aither Fusion Center", key: "fusion" });
      return;
    }
    if (cmd === "app.saga") { openStandaloneApp("https://saga.aitherium.com/?view=creative", /saga/i, { width: 1360, height: 880 }); return; }
    if (cmd === "rolodex.launch") {
      if (!arg || typeof arg !== "object") return { ok: false, reason: "rolodex.launch requires target object" };
      const kind = String(arg.kind || "app");
      const target = String(arg.target || "").trim();
      if (!target) return { ok: false, reason: "rolodex.launch missing target" };
      if (kind === "url") {
        if (target.startsWith("/")) {
          openLocalMissionControl(target, new RegExp(String(arg.title || "aither").replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i"), { width: 1340, height: 870, standalone: true });
          return;
        }
        openStandaloneApp(target, new RegExp(String(arg.title || "aither").replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i"), { width: 1340, height: 870 });
        return;
      }
      const t = target.toLowerCase();
      if (t === "darkmatters") { dispatchAction("app.darkmatters"); return; }
      if (t === "mediaforge" || t === "studio" || t === "media-studio") { dispatchAction("app.mediaforge"); return; }
      if (t === "aitherone") { dispatchAction("app.aitherone"); return; }
      if (t === "nexus" || t === "knowledge") { dispatchAction("app.nexus"); return; }
      if (t === "secrets" || t === "lockbox") { dispatchAction("app.lockbox"); return; }
      if (t === "relay" || t === "messenger") { dispatchAction("app.relay"); return; }
      if (t === "artcraft") { dispatchAction("app.artcraft"); return; }
      if (t === "saga") { dispatchAction("app.saga"); return; }
      if (t === "terminal") { dispatchAction("terminal.open"); return; }
      if (t === "strata" || t === "storage") { dispatchAction("files.open"); return; }
      if (t === "swarm") { dispatchAction("shell.swarm"); return; }
      if (t === "fusion" || t === "fusion-center") { dispatchAction("app.fusion"); return; }
      if (t === "ops" || t === "ops-board") { dispatchAction("app.ops"); return; }
      if (t === "brain") { dispatchAction("app.brain"); return; }
      if (t === "dreams") { dispatchAction("app.dreams"); return; }
      if (t === "decisions") { dispatchAction("app.decisions"); return; }
      if (t === "chat" || t === "aither-chat") { dispatchAction("chat.open"); return; }
      if (t === "skills") { dispatchAction("app.skills"); return; }
      if (t === "settings") { dispatchAction("settings.open"); return; }
      if (t === "gargtracker" || t === "certtracker") { dispatchAction("app.gargtracker"); return; }
      if (t === "obsidian") { dispatchAction("app.obsidian"); return; }
      if (t === "microsec") { dispatchAction("app.microsec"); return; }
      if (t === "sre" || t === "sre-console") { dispatchAction("app.sre"); return; }
      if (t === "wallets" || t === "agent-wallets") { dispatchAction("app.wallets"); return; }
      if (t === "aither-studio") { dispatchAction("app.aither-studio"); return; }
      if (t === "aither-aac" || t === "aac") { dispatchAction("app.aither-aac"); return; }
      if (t === "awxr-studio" || t === "awxr" || t === "360-studio") { dispatchAction("app.awxr-studio"); return; }
      openLocalMissionControl(`/?app=${encodeURIComponent(t)}`, new RegExp(t, "i"), { width: 1320, height: 860, standalone: true });
      return;
    }
    if (cmd === "app.tenant") { openTenantShell(); return; }
    if (cmd === "app.gargtracker" || cmd === "app.certtracker") { openStandaloneApp("http://127.0.0.1:8792/", /gargtracker|certtracker|resume forge/i, { width: 1320, height: 860, title: "GargTracker & Resume Forge" }); return; }
    if (cmd === "app.microsec") {
      openLocalMissionControl("/?view=security", /microsec|security|127\.0\.0\.1:9446/i, {
        width: 1320,
        height: 860,
        title: "Aither MicroSec",
        key: "microsec",
        standalone: true,
      });
      return;
    }
    if (cmd === "app.sre" || cmd === "app.sre-console") {
      openLocalMissionControl("/?view=sre", /sre|observability|127\.0\.0\.1:9446/i, {
        width: 1360,
        height: 880,
        title: "SRE & Self-Maintenance",
        key: "sre",
        standalone: true,
      });
      return;
    }
    if (cmd === "app.wallets" || cmd === "app.agent-wallets") {
      openNativeAppWindow("https://app.aitherium.com/admin/wallets", /wallet|agent.?wallet/i, {
        width: 1320,
        height: 860,
        title: "Agent Wallets",
        key: "wallets",
      });
      return;
    }
    if (cmd === "app.aither-studio") {
      openNativeAppWindow("https://iris.aitherium.com/studio?mode=media", /aither.?studio|iris.*studio/i, {
        width: 1380,
        height: 880,
        title: "Aither Studio (Iris × Eusyra)",
        key: "aither-studio",
      });
      return;
    }
    if (cmd === "app.aither-aac" || cmd === "app.aac") {
      openLocalAac("/");
      return;
    }
    if (cmd === "app.awxr-studio" || cmd === "app.awxr") {
      const xrPort = Number(process.env.AWNIX_XR_PORT || 9455) || 9455;
      openStandaloneApp(`http://127.0.0.1:${xrPort}/?tab=array`, /awxr|127\.0\.0\.1:9455/i, {
        width: 1380,
        height: 880,
        title: "AWXR 360° Studio",
        key: "awxr-studio",
        standalone: true,
      });
      return;
    }
    if (cmd === "app.obsidian") {
      const vaultPath = String(process.env.AITHER_OBSIDIAN_VAULT || "").trim();
      openExternalUrl(vaultPath ? `obsidian://open?path=${encodeURIComponent(vaultPath)}` : "obsidian://open");
      return;
    }
    if (cmd === "app.music") { openStandaloneApp("https://music.youtube.com/", /youtube music/i, { width: 1180, height: 800 }); return; }
    if (cmd === "app.bluetooth") {
      if (platform === "win32") {
        openExternalUrl("ms-settings:bluetooth");
        return;
      }
      if (platform === "darwin") {
        openExternalUrl("x-apple.systempreferences:com.apple.BluetoothSettings");
        return;
      }
      const ccBin = findLinuxBinary("awnix-control-center", { homeDir });
      if (ccBin && spawnDetached(ccBin, ["--tab", "bluetooth"])) return;
      toggleMeshWindow();
      return;
    }
    if (cmd === "app.mesh" || cmd === "app.network") { toggleMeshWindow(); return; }
    if (cmd === "app.network-settings") {
      if (platform === "win32") {
        openExternalUrl("ms-settings:network");
        return;
      }
      if (platform === "darwin") {
        openExternalUrl("x-apple.systempreferences:com.apple.Network-Settings.extension");
        return;
      }
      const ccBin = findLinuxBinary("awnix-control-center", { homeDir });
      if (ccBin && spawnDetached(ccBin, ["--tab", "wifi"])) return;
      toggleMeshWindow();
      return;
    }
    if (cmd === "media.playpause") { void inputCtrl.sendKey("media_play_pause"); return; }
    if (cmd === "app.expeditions") { openExpeditionInspector(""); return; }
    if (cmd === "expedition.open") {
      openExpeditionInspector(typeof arg === "string" ? arg : "");
      return;
    }
    if (cmd === "input.dictate") { void openDictate("once"); return; }
    if (cmd === "input.dictate-loop") { void openDictate("continuous"); return; }
    if (cmd === "input.dictate-close") { closeDictate(); return; }
    if (cmd === "input.qwerty") { void toggleQwerty(); return; }
    if (cmd === "bubble.close") { closeBubble(); return; }
    if (cmd === "bubble.resize") { resizeBubbleWindow(arg || {}); return; }
    if (cmd === "bubble.snooze") {
      const cid = (arg && typeof arg === "object" && arg.cardId) ? String(arg.cardId).trim() : "";
      const mins = Math.max(1, Number(arg && typeof arg === "object" ? arg.minutes : 15) || 15);
      const now = Date.now();
      pruneSnoozedCards(now);
      if (cid) {
        snoozedCards.set(cid, now + mins * 60_000);
        if (typeof snoozeCard === "function") {
          try { void Promise.resolve(snoozeCard(cid, mins)).catch(() => {}); } catch { /* ignore */ }
        }
      }
      closeBubble();
      return;
    }
    if (cmd === "voice.speak") {
      const text = typeof arg === "string" ? arg.trim() : String((arg && arg.text) || "").trim();
      const voice = (arg && typeof arg === "object" && arg.voice) ? String(arg.voice) : "chatterbox:aither";
      if (text) void enqueueBubbleNarration(text, { voice, sapiFallback: true });
      return;
    }
    if (cmd === "open.url") {
      const target = typeof arg === "string" ? arg.trim() : String((arg && arg.url) || "").trim();
      if (/^https?:\/\//i.test(target)) openExternalUrl(target);
      return;
    }
    if (cmd === "talk.toggle" || cmd === "voice.talk") {
      if (!activeDispatchCmds.has("voice.talk")) {
        activeDispatchCmds.add("voice.talk");
        try { runCommand("voice.talk"); } catch { /* ignore */ }
        finally { activeDispatchCmds.delete("voice.talk"); }
      }
      return;
    }
    if (cmd === "orb.ask-screen") {
      if (!activeDispatchCmds.has("orb.ask-screen")) {
        activeDispatchCmds.add("orb.ask-screen");
        try { runCommand("orb.ask-screen"); } catch { /* ignore */ }
        finally { activeDispatchCmds.delete("orb.ask-screen"); }
      }
      return;
    }
    if (cmd === "avatar.both") {
      if (!activeDispatchCmds.has("display.mode.both")) {
        activeDispatchCmds.add("display.mode.both");
        try { runCommand("display.mode.both"); } catch { /* ignore */ }
        finally { activeDispatchCmds.delete("display.mode.both"); }
      }
      return;
    }
    if (cmd === "record.stop") {
      void Promise.resolve(stopRecording()).then(() => broadcastRecordingState()).catch(() => {});
      return;
    }
    if (cmd === "record.pause") {
      void Promise.resolve(pauseRecording()).then(() => broadcastRecordingState()).catch(() => {});
      return;
    }
    if (cmd === "winstrip.compact") { return; }
    if (cmd === "window.active.minimize") {
      shellTelemetry.invalidateWindowList();
      void (arg ? winOps.minimizeWindow(arg) : winOps.controlActiveWindow("minimize"));
      return;
    }
    if (cmd === "window.active.maximize") {
      shellTelemetry.invalidateWindowList();
      void (arg ? winOps.maximizeWindow(arg) : winOps.controlActiveWindow("maximize"));
      return;
    }
    if (cmd === "window.active.close") {
      shellTelemetry.invalidateWindowList();
      void (arg ? winOps.closeWindow(arg) : winOps.controlActiveWindow("close"));
      return;
    }
    if (cmd === "input.type" && typeof arg === "string") { void inputCtrl.injectText(arg); return; }
    if (cmd.startsWith("input.key.")) { void inputCtrl.sendKey(cmd.slice("input.key.".length)); return; }
    if (cmd.startsWith("input.layer.")) { void openHotbarOnLayer(cmd.slice("input.layer.".length)); return; }
    const spiritMap = SPIRIT_URLS;
    if (spiritMap[cmd]) {
      const label = cmd.replace(/^spirit\./i, "").replace(/^\w/, (c) => c.toUpperCase());
      openNativeAppWindow(spiritMap[cmd], new RegExp(label, "i"), { width: 1340, height: 860, title: `AitherOS · ${label}`, key: cmd });
      return;
    }
    if (activeDispatchCmds.has(cmd)) {
      console.warn(`[encasing-shell] unhandled re-entrant command: ${cmd}`);
      return { ok: false, unhandled: true, cmd };
    }
    activeDispatchCmds.add(cmd);
    try {
      return runCommand(cmd, arg);
    } catch (err) {
      return { ok: false, error: String(err?.message || err || "command failed"), cmd };
    } finally {
      activeDispatchCmds.delete(cmd);
    }
  }

  function broadcastRecordingState() {
    try {
      const st = getRecordingState();
      if (topWin && !topWin.isDestroyed()) topWin.webContents.send("aither-shell:recording-state", st);
    } catch { /* ignore */ }
  }

  function wireIpc() {
    startThemeWatcher();
    if (ipcWired || !ipcMain) return;
    ipcWired = true;

    ipcMain.on("aither-shell:run", (_e, { cmd, arg } = {}) => dispatchAction(cmd, arg));
    ipcMain.on("aither-radial:run", (_e, cmd) => {
      closeRadial();
      dispatchAction(cmd);
    });
    ipcMain.on("aither-radial:close", () => closeRadial());

    ipcMain.handle("aither-shell:dictate-submit", async (_e, { wavB64, aiPolish = true, format = "wav" } = {}) => {
      const t0 = Date.now();
      try {
        const wavBuf = Buffer.from(String(wavB64 || ""), "base64");
        if (wavBuf.length < 256) {
          console.warn(`[dictate] rejected tiny audio buffer (${wavBuf.length}B, format=${format})`);
          return { ok: false, error: "No mic audio captured" };
        }
        const raw = await inputCtrl.transcribeWavBuffer(wavBuf, { format });
        const sttMs = Date.now() - t0;
        if (!raw) {
          console.warn(`[dictate] empty transcript (${wavBuf.length}B, ${sttMs}ms, format=${format})`);
          return { ok: false, error: "No speech detected" };
        }
        const res = await inputCtrl.executeDictationTranscript(raw, { aiPolish });
        const totalMs = Date.now() - t0;
        console.log(`[dictate] ok=${Boolean(res?.ok)} bytes=${wavBuf.length} sttMs=${sttMs} totalMs=${totalMs} kind=${res?.kind || ""} text=${JSON.stringify(String(res?.text || raw).slice(0, 80))}`);
        try {
          writeJsonAtomic(path.join(os.homedir(), ".aither", "desk-dictate-last.json"), {
            at: new Date().toISOString(),
            bytes: wavBuf.length,
            format,
            sttMs,
            totalMs,
            raw: String(raw).slice(0, 200),
            result: res,
          });
        } catch { /* non-fatal */ }
        return res;
      } catch (err) {
        console.error("[dictate] submit failed:", err);
        return { ok: false, error: String(err?.message || err) };
      }
    });

    ipcMain.handle("aither-shell:telemetry", async () => {
      const t = await Promise.resolve(telemetryReader());
      for (const w of [topWin, rightWin]) {
        try { if (w && !w.isDestroyed()) w.webContents.send("aither-shell:telemetry-update", t); } catch { /* ignore */ }
      }
      return t;
    });
    ipcMain.handle("aither-shell:volume", (_e, force) => readMasterVolume(Boolean(force)));
    ipcMain.handle("aither-shell:get-state", () => getState());
    ipcMain.handle("aither-shell:set-layout", async (_e, mode) => {
      const st = await setLayout(mode);
      void syncCloudShellPrefs({ layout_mode: st.layout_mode });
      return st;
    });
    ipcMain.handle("aither-shell:set-ui-shell", async (_e, shellId) => {
      setUiShell(shellId, { pushCloud: false });
      if (layoutMode === "zen") {
        await setLayout("command");
      }
      const next = getState();
      void syncCloudShellPrefs({ ui_shell: next.ui_shell, layout_mode: next.layout_mode });
      return next;
    });
    ipcMain.handle("aither-shell:sync-shell-prefs", (_e, patch) => syncCloudShellPrefs(patch || null, { applyLayout: true }));
    ipcMain.handle("aither-shell:toggle-zen", async () => {
      const st = await toggleZen();
      void syncCloudShellPrefs({ layout_mode: st.layout_mode });
      return st;
    });
    ipcMain.handle("aither-shell:toggle-left-overlay", () => toggleLeftOverlay());
    ipcMain.handle("aither-shell:set-left-overlay", (_e, enabled) => setLeftOverlay(Boolean(enabled)));
    ipcMain.handle("aither-shell:recording-state", () => {
      try { return getRecordingState(); } catch { return { recording: false, active: false, state: "idle" }; }
    });
    ipcMain.handle("aither-shell:recording-stop", async () => {
      try {
        const res = await Promise.resolve(stopRecording());
        broadcastRecordingState();
        return res;
      } catch {
        return { ok: false };
      }
    });
    ipcMain.handle("aither-shell:user-hub", () => {
      dispatchAction("shell.user-hub");
      return { ok: true };
    });
    ipcMain.handle("aither-shell:vision-watch", () => {
      if (typeof visionWatchToggle === "function") {
        try { return visionWatchToggle(); } catch { /* fallback */ }
      }
      dispatchAction("orb.ask-screen");
      return { ok: true };
    });
    const getVirtualDesktopsCached = (force = false) =>
      shellTelemetry.readVirtualDesktops(
        hyprAdapter && typeof hyprAdapter.readVirtualDesktops === "function"
          ? () => hyprAdapter.readVirtualDesktops()
          : readVirtualDesktopsWin32,
        { force },
      );
    ipcMain.handle("aither-shell:virtual-desktops", (_e, force) => getVirtualDesktopsCached(Boolean(force)));
    ipcMain.handle("aither-shell:switch-desktop", async (_e, targetIdx) => {
      const target = Math.max(1, Number(targetIdx) || 1);
      if (hyprAdapter && typeof hyprAdapter.switchDesktop === "function") {
        shellTelemetry.invalidateVirtualDesktops();
        await hyprAdapter.switchDesktop(target);
        return getVirtualDesktopsCached(true);
      }
      const cur = await getVirtualDesktopsCached(true);
      const curOneBased = (cur?.activeIndex || 0) + 1;
      const delta = target - curOneBased;
      if (delta === 0) return cur;
      const steps = Math.min(12, Math.abs(delta));
      let sent = false;
      try {
        if (typeof switchVirtualDesktop === "function") sent = Boolean(switchVirtualDesktop(delta));
      } catch { sent = false; }
      if (!sent) {
        await sendWinCtrlArrowWin32(delta > 0 ? "right" : "left", steps);
      }
      await new Promise((r) => setTimeout(r, Math.max(220, steps * 165 + 140)));
      shellTelemetry.invalidateVirtualDesktops();
      void pushWindowsToStrip(true);
      return getVirtualDesktopsCached(true);
    });
    ipcMain.handle("aither-shell:new-desktop", async () => {
      if (hyprAdapter && typeof hyprAdapter.newDesktop === "function") {
        shellTelemetry.invalidateVirtualDesktops();
        await hyprAdapter.newDesktop();
        return getVirtualDesktopsCached(true);
      }
      let sent = false;
      try {
        if (typeof newVirtualDesktop === "function") sent = Boolean(newVirtualDesktop());
      } catch { sent = false; }
      if (!sent) await sendWinCtrlD();
      await new Promise((r) => setTimeout(r, 260));
      shellTelemetry.invalidateVirtualDesktops();
      void pushWindowsToStrip(true);
      return getVirtualDesktopsCached(true);
    });
    const getDetectedWorkspaceHint = async () => {
      try {
        const ctxPath = path.join(os.homedir(), ".aither", "fairy-active-context.json");
        if (fs.existsSync(ctxPath)) {
          const parsed = JSON.parse(fs.readFileSync(ctxPath, "utf8"));
          if (parsed && (parsed.title || parsed.app)) return `${parsed.app || ""} ${parsed.title || ""}`;
        }
      } catch { /* ignore */ }
      try {
        const wins = await listWindowsCached();
        if (Array.isArray(wins) && wins.length) {
          return wins.slice(0, 6).map((w) => `${w.process || ""} ${w.title || ""}`).join(" ");
        }
      } catch { /* ignore */ }
      return "";
    };
    const broadcastWorkspace = (ws) => {
      for (const w of [topWin, leftWin, hotbarWin, workspaceMenuWin]) {
        try { if (w && !w.isDestroyed()) w.webContents.send("aither-shell:workspace-changed", ws); } catch { /* ignore */ }
      }
    };
    ipcMain.handle("aither-shell:workspaces", async () => {
      const hint = await getDetectedWorkspaceHint();
      return loadAitherWorkspaces({ detectedHint: hint });
    });
    ipcMain.handle("aither-shell:mesh-status", async () => {
      const mesh = { installed: false, backend_state: "Unknown", self: null, peers: [], health: [] };
      const runCmd = (bin, args, timeout = 4500) => new Promise((resolve) => {
        execFile(bin, args, { timeout, windowsHide: true }, (err, stdout) => resolve(err ? "" : String(stdout || "")));
      });
      let rawTs = await runCmd("tailscale", ["status", "--json"]);
      if (!rawTs && process.platform === "win32") {
        rawTs = await runCmd("wsl.exe", ["-d", "awnix", "-u", "root", "--", "podman", "exec", "aitheros-mesh-subnet-router", "tailscale", "status", "--json"], 6000);
      }
      if (rawTs) {
        try {
          const ts = JSON.parse(rawTs);
          mesh.installed = true;
          mesh.backend_state = String(ts.BackendState || "Running");
          mesh.health = Array.isArray(ts.Health) ? ts.Health.map(String) : [];
          const s = ts.Self || {};
          const sips = Array.isArray(s.TailscaleIPs) ? s.TailscaleIPs.map(String) : [];
          mesh.self = {
            hostname: String(s.HostName || os.hostname()),
            ip4: sips.find((x) => x.includes(".")) || sips[0] || "",
            os: String(s.OS || process.platform),
            online: s.Online !== false,
            tags: Array.isArray(s.Tags) ? s.Tags.map(String) : [],
          };
          const peers = [];
          for (const p of Object.values(ts.Peer || {})) {
            const pips = Array.isArray(p.TailscaleIPs) ? p.TailscaleIPs.map(String) : [];
            const ip4 = pips.find((x) => x.includes(".")) || pips[0] || "";
            const online = Boolean(p.Online);
            const cur = String(p.CurAddr || "");
            const rel = String(p.Relay || "");
            peers.push({
              hostname: String(p.HostName || "peer"),
              ip4,
              os: String(p.OS || ""),
              online,
              relay: rel,
              link_mode: !online ? "offline" : (cur ? "direct" : (rel ? "relay" : "idle")),
              rx_bytes: Number(p.RxBytes || 0),
              tx_bytes: Number(p.TxBytes || 0),
              tags: Array.isArray(p.Tags) ? p.Tags.map(String) : [],
            });
          }
          peers.sort((a, b) => Number(b.online) - Number(a.online) || a.hostname.localeCompare(b.hostname));
          mesh.peers = peers;
        } catch { /* ignore */ }
      }
      const interfaces = [];
      const nis = os.networkInterfaces();
      for (const [name, list] of Object.entries(nis || {})) {
        if (!Array.isArray(list)) continue;
        const addrs = list.filter((a) => !a.internal).map((a) => a.cidr || a.address);
        if (addrs.length) interfaces.push({ name, state: "UP", addrs });
      }
      const wsInfo = loadAitherWorkspaces();
      return {
        ok: true,
        host: os.hostname(),
        workspace: wsInfo.active || "Aitherium",
        tenant_id: wsInfo.activeRecord?.tenant_id || "tnt_aitherium",
        brand: wsInfo.activeBrand || wsInfo.active || "Aitherium",
        accent: wsInfo.activeRecord?.accent || "#6EA8FE",
        mesh,
        interfaces,
      };
    });
    ipcMain.handle("aither-shell:mesh-ping", async (_e, target) => {
      const ip = String(target || "").trim();
      if (!/^[a-zA-Z0-9._:-]+$/.test(ip)) return { ok: false, error: "Invalid target" };
      const bin = process.platform === "win32" ? "ping.exe" : "ping";
      const args = process.platform === "win32"
        ? ["-n", "1", "-w", "2000", ip]
        : (process.platform === "darwin" ? ["-c", "1", "-W", "2000", ip] : ["-c", "1", "-W", "2", ip]);
      return new Promise((resolve) => {
        execFile(bin, args, { timeout: 4000, windowsHide: true }, (err, stdout, stderr) => {
          const raw = String(stdout || stderr || "").trim();
          const m = raw.match(/time[=<]\s*([0-9.]+)\s*ms/i);
          resolve({ ok: !err, target: ip, rtt_ms: m ? Number(m[1]) : null, via: "icmp", raw: raw.slice(0, 220) });
        });
      });
    });
    ipcMain.handle("aither-shell:mesh-action", async (_e, action) => {
      const act = String(action || "").trim();
      if (act !== "ssh_sync" && act !== "join") return { ok: false, error: "Unsupported action" };
      const sub = act === "ssh_sync" ? "ssh-sync" : "join";
      const bin = process.platform === "win32" ? "wsl.exe" : "adk";
      const args = process.platform === "win32" ? ["-d", "awnix", "-u", "root", "--", "adk", "mesh", sub] : ["mesh", sub];
      return new Promise((resolve) => {
        execFile(bin, args, { timeout: 25000, windowsHide: true }, (err, stdout, stderr) => {
          resolve({ ok: !err, action: act, output: String((stdout || "") + "\n" + (stderr || "")).trim().slice(0, 800) });
        });
      });
    });
    const applyWorkspaceSideEffects = (ws) => {
      const slug = String(ws?.activeSlug || ws?.active || "").toLowerCase();
      const isCustom = Boolean(slug && !["aitherium", "aither", "aitheros", "platform", "local"].includes(slug));
      if (isCustom) {
        try { setTheme(WEAR_PALETTES.gold); } catch { /* ignore */ }
        openTenantShell();
      } else {
        hideTenantShell();
        try {
          const curTheme = loadSavedTheme();
          if (String(curTheme?.preset || curTheme?.id || "").toLowerCase() === "gold") {
            setTheme(WEAR_PALETTES.aither);
          }
        } catch { /* ignore */ }
      }
    };
    ipcMain.handle("aither-shell:set-workspace", async (_e, nameOrId) => {
      const hint = await getDetectedWorkspaceHint();
      const ws = saveActiveWorkspace(nameOrId, { detectedHint: hint });
      applyWorkspaceSideEffects(ws);
      broadcastWorkspace(ws);
      void syncCloudShellPrefs({ workspace_slug: ws.activeSlug, workspace_name: ws.activeBrand || ws.active });
      return ws;
    });
    const widgetsFile = path.join(homeDir, ".config", "aitheros", "widgets.json");
    const widgetsHistFile = path.join(homeDir, ".config", "aitheros", "widgets-history.json");
    const readWidgetRailItems = () => {
      try {
        if (!fs.existsSync(widgetsFile)) return [];
        const raw = JSON.parse(fs.readFileSync(widgetsFile, "utf8"));
        const items = Array.isArray(raw) ? raw : (Array.isArray(raw?.widgets) ? raw.widgets : (Array.isArray(raw?.items) ? raw.items : []));
        return items.filter((it) => it && typeof it === "object");
      } catch {
        return [];
      }
    };
    const loadWidgetRail = () => {
      for (const p of [
        path.join(rootDir, "..", "..", "desktop", "windows", "widget-rail-win.cjs"),
        path.join(__dirname, "..", "..", "..", "desktop", "windows", "widget-rail-win.cjs"),
      ]) {
        try { if (fs.existsSync(p)) return require(p); } catch { /* ignore */ }
      }
      return null;
    };
    const broadcastWidgets = (items) => {
      try {
        if (topWin && !topWin.isDestroyed()) topWin.webContents.send("aither-shell:widgets-changed", items);
      } catch { /* ignore */ }
    };
    ipcMain.handle("aither-shell:widgets-get", async () => {
      try {
        const mod = loadWidgetRail();
        if (mod && typeof mod.evaluateAll === "function") {
          const live = await mod.evaluateAll();
          if (Array.isArray(live)) return live;
        }
      } catch { /* fall back to local widget rail file */ }
      return readWidgetRailItems();
    });
    ipcMain.handle("aither-shell:widgets-undo", async () => {
      try {
        const mod = loadWidgetRail();
        if (mod && typeof mod.undoLastChange === "function") {
          const res = mod.undoLastChange();
          if (res && res.ok && typeof mod.evaluateAll === "function") {
            const items = await mod.evaluateAll();
            broadcastWidgets(items);
          }
          return res;
        }
        if (process.platform === "linux") {
          const wrBin = findLinuxBinary("awnix-widget-rail", { homeDir });
          if (wrBin) {
            return runCmdAsync(wrBin, ["undo"], 2500).then(() => {
              const items = readWidgetRailItems();
              broadcastWidgets(items);
              return { ok: true, widgets: items };
            });
          }
        }
        if (fs.existsSync(widgetsHistFile)) {
          const hist = JSON.parse(fs.readFileSync(widgetsHistFile, "utf8"));
          if (Array.isArray(hist) && hist.length > 0) {
            const prev = hist.pop();
            writeJsonAtomic(widgetsHistFile, hist);
            writeJsonAtomic(widgetsFile, prev);
            const items = readWidgetRailItems();
            broadcastWidgets(items);
            return { ok: true, widgets: items };
          }
        }
      } catch { /* ignore */ }
      const items = readWidgetRailItems();
      return { ok: true, unchanged: true, widgets: items };
    });
    ipcMain.on("aither-shell:workspace-menu-close", () => closeWorkspaceMenu());
    ipcMain.on("aither-shell:workspace-open-portal", (_e, url) => {
      const target = String(url || "").trim() || "https://app.aitherium.com";
      openStandaloneApp(target, /login|auth/i.test(target) ? /login|auth/i : null, {
        width: /login|auth/i.test(target) ? 1120 : 1280,
        height: /login|auth/i.test(target) ? 780 : 840,
        title: /login|auth/i.test(target) ? "Sign In · Aitherium" : "Aitherium Workspace",
      });
    });
    ipcMain.handle("aither-shell:workspace-menu", async () => {
      const hint = await getDetectedWorkspaceHint();
      const ws = loadAitherWorkspaces({ detectedHint: hint });
      if (BrowserWindow && screen) {
        toggleWorkspaceMenuWindow();
        return ws;
      }
      if (Menu && typeof Menu.buildFromTemplate === "function") {
        const portalUrl = ws.activeRecord?.portal_url || "https://app.aitherium.com";
        const isZen = layoutMode === "zen";
        const curShell = normalizeUiShell(uiShell);
        const template = [
          { label: `Active Workspace: ${ws.activeBrand || ws.active}`, enabled: false },
          { label: "Open Workspace Portal…", click: () => openStandaloneApp(portalUrl, null, { width: 1280, height: 840, title: ws.activeBrand || ws.active }) },
          { type: "separator" },
          ...ws.workspaces.map((item) => ({
            label: `${item.brand || item.name}${item.detected ? " (detected)" : ""}`,
            type: "radio",
            checked: item.slug === ws.activeSlug,
            click: () => {
              const updated = saveActiveWorkspace(item.name, { detectedHint: hint });
              applyWorkspaceSideEffects(updated);
              broadcastWorkspace(updated);
              void syncCloudShellPrefs({ workspace_slug: updated.activeSlug, workspace_name: updated.activeBrand || updated.active });
            },
          })),
          { type: "separator" },
          { label: "Desktop Modes", enabled: false },
          { label: "✿ HomeOS (Family Calm)", type: "radio", checked: !isZen && curShell === "hearth", click: () => { setUiShell("hearth", { pushCloud: false }); if (layoutMode === "zen") void setLayout("command"); void syncCloudShellPrefs({ ui_shell: "hearth", layout_mode: "command" }); } },
          { label: "◈ AitherOS (Operator Workstation)", type: "radio", checked: !isZen && curShell === "aitheros", click: () => { setUiShell("aitheros", { pushCloud: false }); if (layoutMode === "zen") void setLayout("command"); void syncCloudShellPrefs({ ui_shell: "aitheros", layout_mode: "command" }); } },
          { label: "▲ UprizeOS (Enterprise & XR)", type: "radio", checked: !isZen && curShell === "uprizeos", click: () => { setUiShell("uprizeos", { pushCloud: false }); if (layoutMode === "zen") void setLayout("command"); void syncCloudShellPrefs({ ui_shell: "uprizeos", layout_mode: "command" }); } },
          { label: "✦ FAIRIES (Server & HPC Cluster)", type: "radio", checked: !isZen && curShell === "fairies", click: () => { setUiShell("fairies", { pushCloud: false }); if (layoutMode === "zen") void setLayout("command"); void syncCloudShellPrefs({ ui_shell: "fairies", layout_mode: "command" }); } },
          { label: "✦ Zen Mode (Ctrl+Shift+A)", type: "radio", checked: isZen, click: () => void setLayout("zen").then(() => syncCloudShellPrefs({ layout_mode: "zen" })) },
          { type: "separator" },
          { label: "↻ Sync Workspace & Mode Across Fleet", click: () => void syncCloudShellPrefs(null, { applyLayout: true }) },
          { label: "Sign In / Switch Account…", click: () => openStandaloneApp("https://app.aitherium.com/login", /login|auth/i, { width: 1120, height: 780, title: "Sign In · Aitherium" }) },
          { label: "Workspace Settings…", click: () => dispatchAction("settings.open") },
        ];
        Menu.buildFromTemplate(template).popup();
      }
      return ws;
    });
    ipcMain.handle("aither-shell:power-status", () => fleetPower.getPowerStatus());
    ipcMain.handle("aither-shell:wol-wake", (_e, target) => {
      if (target && typeof target === "object") {
        return fleetPower.wakeHost(target.target || target.name || target.mac || "", {
          broadcast: target.broadcast,
          port: target.port,
        });
      }
      return fleetPower.wakeHost(String(target || ""));
    });
    ipcMain.handle("aither-shell:desk-session", (event) => {
      try {
        const senderUrl = String(event?.senderFrame?.url || event?.sender?.getURL?.() || "");
        if (senderUrl && !/^(chrome-extension|file):\/\//i.test(senderUrl)) return {};
        return readDeskSession();
      } catch {
        return {};
      }
    });
    ipcMain.handle("aither-shell:awcopilot-harness-token", async (event) => {
      try {
        const senderUrl = String(event?.senderFrame?.url || event?.sender?.getURL?.() || "");
        if (!/^chrome-extension:\/\//i.test(senderUrl)) return { ok: false, token: "" };
        const extHost = senderUrl.replace(/^chrome-extension:\/\//i, "").split("/")[0] || "";
        const tok = await ensureAwcopilotHarnessToken(extHost);
        return { ok: Boolean(tok), token: tok };
      } catch {
        return { ok: false, token: "" };
      }
    });
    ipcMain.handle("aither-shell:harness-health", async () => {
      try {
        return await harnessBridge.getHarnessHealth();
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:harness-sessions", async () => {
      try {
        return await harnessBridge.listUnifiedSessions();
      } catch (err) {
        return { ok: false, sessions: [], error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:harness-swarms", async () => {
      try {
        return await harnessBridge.listSwarms();
      } catch (err) {
        return { ok: false, swarms: [], error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:harness-spawn", async (_e, opts = {}) => {
      try {
        const safeOpts = opts && typeof opts === "object" ? opts : {};
        return await harnessBridge.spawnSession(safeOpts);
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:harness-steer", async (_e, payload = {}) => {
      try {
        const p = payload && typeof payload === "object" ? payload : {};
        const opts = {};
        if (p.submit !== undefined) opts.submit = Boolean(p.submit);
        if (p.daemon) opts.daemon = String(p.daemon);
        return await harnessBridge.steerSession(p.sessionId, p.text, Object.keys(opts).length ? opts : undefined);
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:harness-interrupt", async (_e, payload = {}) => {
      try {
        const isObj = Boolean(payload && typeof payload === "object");
        const sid = typeof payload === "string" ? payload : (isObj ? payload.sessionId : "");
        const opts = isObj && payload.daemon ? { daemon: String(payload.daemon) } : undefined;
        return await harnessBridge.interruptSession(sid, opts);
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:harness-events", async (_e, payload = {}) => {
      try {
        const p = payload && typeof payload === "object" ? payload : {};
        const opts = { since: Number(p.since) || 0 };
        if (p.daemon) opts.daemon = String(p.daemon);
        return await harnessBridge.pollSessionEvents(String(p.sessionId || ""), opts);
      } catch (err) {
        return { ok: false, events: [], error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:harness-tail", async (_e, payload = {}) => {
      try {
        const p = payload && typeof payload === "object" ? payload : {};
        return harnessBridge.getSessionTail(String(p.transcriptPath || ""), { maxLines: Number(p.maxLines) || 60 });
      } catch (err) {
        return { ok: false, lines: [], error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:harness-dispatch", async (_e, payload = {}) => {
      try {
        const p = payload && typeof payload === "object" ? payload : {};
        const { text = "", ...rest } = p;
        return await harnessBridge.dispatchPrompt(String(text || ""), rest);
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:aw-stack-probe", async () => {
      try {
        return await awCli.probeAwStack();
      } catch (err) {
        return { ok: false, tools: [], error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:aw-verb", async (_e, payload = {}) => {
      try {
        const p = payload && typeof payload === "object" ? payload : {};
        return await awCli.runAw(String(p.verb || ""), String(p.arg || ""));
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:relay", async (_e, payload = {}) => {
      try {
        const p = payload && typeof payload === "object" ? payload : {};
        const route = String(p.route || "").trim();
        if (!route.startsWith("/business/relay/")) {
          return { ok: false, error: "invalid relay route" };
        }
        const method = String(p.method || "GET").toUpperCase() === "POST" ? "POST" : "GET";
        let tok = String(process.env.AITHER_HARNESS_TOKEN || "").trim();
        if (!tok) {
          try { tok = fs.readFileSync(path.join(homeDir, ".aither", "harness_token"), "utf8").trim(); } catch { /* ignore */ }
        }
        const headers = { "Content-Type": "application/json" };
        if (tok) headers.Authorization = `Bearer ${tok}`;
        const port = Number(process.env.AITHER_DESK_PORT) || 47931;
        const res = await fetch(`http://127.0.0.1:${port}${route}`, {
          method,
          headers,
          body: method === "POST" && p.body !== undefined ? JSON.stringify(p.body) : undefined,
          signal: AbortSignal.timeout(4500),
        });
        const text = await res.text();
        try { return JSON.parse(text); } catch { return { ok: res.ok, status: res.status, raw: text.slice(0, 240) }; }
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:model-route-get", (_e, opts = {}) => {
      const snap = router.getSnapshot();
      const route = router.selectRoute(opts && typeof opts === "object" ? opts : {});
      return { ok: true, ...snap, route };
    });
    ipcMain.handle("aither-shell:model-route-set", (_e, patch = {}) => {
      const p = patch && typeof patch === "object" ? patch : {};
      const snap = router.setPreference(p);
      if (p.fusionPreset) {
        dispatchAction(`fusion.preset:${p.fusionPreset}`);
      }
      const route = router.selectRoute({});
      notifyState();
      return { ok: true, ...snap, route };
    });
    ipcMain.handle("aither-shell:quota-status", async (_e, opts = {}) => {
      try {
        return await resolveQuota().getStatus(opts && typeof opts === "object" ? opts : {});
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:edge-status", async () => {
      try {
        return await edgeSwarm.getEdgeStatus();
      } catch (err) {
        return { ok: false, workers: [], error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:edge-triage", async (_e, opts = {}) => {
      try {
        return await edgeSwarm.runEdgeTriage(opts && typeof opts === "object" ? opts : {});
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:swarm-telemetry", async () => {
      try {
        return await edgeSwarm.getSwarmTelemetry();
      } catch (err) {
        return { ok: false, lanes: {}, swarms: [], error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:swarm-dispatch", async (_e, opts = {}) => {
      try {
        return await edgeSwarm.dispatchSwarm(opts && typeof opts === "object" ? opts : {});
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:open-external", (_e, rawUrl) => {
      const target = String(rawUrl || "").trim();
      if (!/^https?:\/\//i.test(target)) return { ok: false, error: "invalid_url" };
      openExternalUrl(target);
      return { ok: true, url: target };
    });
    ipcMain.handle("aither-shell:pulse", () => fetchJson("https://pulse.aitherium.com/status", 3500));
    ipcMain.handle("aither-shell:input-state", () => { try { return getInputState(); } catch { return { mouse_mode: "browse" }; } });
    ipcMain.handle("aither-shell:list-windows", () => listWindowsCached());
    ipcMain.handle("aither-shell:focus-window", async (_e, hwnd) => {
      shellTelemetry.invalidateWindowList();
      if (!hyprAdapter) {
        const clean = String(hwnd || "").replace(/[^0-9]/g, "");
        if (clean && BrowserWindow && typeof BrowserWindow.getAllWindows === "function") {
          for (const w of BrowserWindow.getAllWindows()) {
            if (!w || w.isDestroyed()) continue;
            try {
              const wh = appBar.hwndFromBuffer(w.getNativeWindowHandle());
              if (wh === clean) {
                if (w.isMinimized()) w.restore();
                w.show();
                w.focus();
                break;
              }
            } catch { /* ignore */ }
          }
        }
      }
      return winOps.focusWindow(hwnd);
    });
    ipcMain.handle("aither-shell:close-window", (_e, hwnd) => {
      shellTelemetry.invalidateWindowList();
      return winOps.closeWindow(hwnd);
    });
    ipcMain.handle("aither-shell:minimize-window", (_e, hwnd) => {
      shellTelemetry.invalidateWindowList();
      return winOps.minimizeWindow(hwnd);
    });
    ipcMain.handle("aither-shell:maximize-window", (_e, hwnd) => {
      shellTelemetry.invalidateWindowList();
      return winOps.maximizeWindow(hwnd);
    });
    ipcMain.handle("aither-shell:control-active-window", (_e, { action, hwnd } = {}) => {
      shellTelemetry.invalidateWindowList();
      const act = String(action || "").trim().toLowerCase();
      if (hwnd) {
        if (act === "minimize") return winOps.minimizeWindow(hwnd);
        if (act === "maximize") return winOps.maximizeWindow(hwnd);
        if (act === "close") return winOps.closeWindow(hwnd);
      }
      return winOps.controlActiveWindow(act);
    });
    ipcMain.handle("aither-shell:app-window-ctl", (_e, { key, action } = {}) => {
      const entry = appWindows.get(String(key || ""));
      if (!entry || !entry.win || entry.win.isDestroyed()) return { ok: false };
      const { win, view } = entry;
      try {
        if (action === "close") { win.close(); return { ok: true }; }
        if (action === "minimize") { win.minimize(); return { ok: true }; }
        if (action === "maximize") {
          if (win.isMaximized()) win.unmaximize();
          else win.maximize();
          return { ok: true };
        }
        if (action === "reload" && view && !view.webContents.isDestroyed()) {
          const curUrl = typeof view.webContents.getURL === "function" ? String(view.webContents.getURL() || "") : "";
          if (entry.hosted && isAitheriumLoginUrl(curUrl) && !isAitheriumLoginUrl(entry.url)) {
            entry.authRetryDone = false;
            void ensureHostedSession({ force: true, targetUrl: entry.url }).finally(() => {
              if (!win.isDestroyed() && !view.webContents.isDestroyed()) {
                void view.webContents.loadURL(entry.url).catch(() => {});
              }
            });
          } else {
            view.webContents.reload();
          }
          return { ok: true };
        }
        if (action === "back" && view && !view.webContents.isDestroyed() && view.webContents.canGoBack()) {
          view.webContents.goBack();
          return { ok: true };
        }
        if (action === "popout") {
          const rawUrl = (view && !view.webContents.isDestroyed() && typeof view.webContents.getURL === "function"
            ? view.webContents.getURL() : "") || entry.url;
          const popUrl = (entry.hosted && isAitheriumLoginUrl(rawUrl) && !isAitheriumLoginUrl(entry.url))
            ? entry.url
            : rawUrl;
          if (popUrl) {
            if (isAitheriumHostedUrl(popUrl)) {
              void mintExternalHandoffUrl(popUrl, { fetchImpl: handoffFetch || globalThis.fetch })
                .then((finalUrl) => openExternalUrl(finalUrl))
                .catch(() => openExternalUrl(popUrl));
            } else {
              openExternalUrl(popUrl);
            }
          }
          return { ok: true };
        }
      } catch { /* ignore */ }
      return { ok: false };
    });
    ipcMain.handle("aither-shell:mc-snapshot", async () => {
      const [telem, pulse, exps] = await Promise.all([
        Promise.resolve().then(() => telemetryReader()).catch(() => ({})),
        fetchJson("https://pulse.aitherium.com/status", 2800).catch(() => ({})),
        fetchLiveGenesisExpeditions(8).catch(() => []),
      ]);
      const decisions = (() => {
        try {
          return (getNeedsYou() || []).map((c) => ({
            id: c.id || "",
            title: c.title || c.summary || String(c),
            summary: c.summary || c.title || "",
            source: c.source || c.status || "waiting",
            urgent: Boolean(c.urgent || /^(urgent|high|critical)$/i.test(String(c.priority || c.urgency || ""))),
            have: Number.isFinite(Number(c.have ?? c.quorum_have)) ? Number(c.have ?? c.quorum_have) : 0,
            need: Number.isFinite(Number(c.need ?? c.quorum_need)) ? Number(c.need ?? c.quorum_need) : 1,
            state: String(c.state || c.status || "pending"),
            mine: String(c.mine || ""),
            deniedBy: String(c.denied_by || c.deniedBy || ""),
            options: Array.isArray(c.options) ? c.options.map((o) => ({
              key: o.key,
              label: o.label || o.key,
              consequence: o.consequence || "",
              recommended: Boolean(o.recommended),
            })) : [],
          }));
        } catch { return []; }
      })();

      const vramUsed = Number(telem?.vramUsed || 0) / 1024;
      const vramTotal = Number(telem?.vramTot || 0) / 1024 || 32;
      const p = pulse && typeof pulse === "object" ? pulse : {};
      const hosts = Array.isArray(p.hosts) ? p.hosts : [];
      const gpuUnits = [];
      for (const h of hosts) {
        const units = Array.isArray(h?.units) ? h.units : (Array.isArray(h?.services) ? h.services : []);
        for (const u of units) {
          if (u && (u.memory_gib != null || u.model || /awzeal|comfy|llama|vllm|bonsai/i.test(String(u.unit || u.name || "")))) {
            gpuUnits.push({
              unit: String(u.unit || u.name || "unit"),
              state: String(u.state || u.status || u.now || "active"),
              memGib: u.memory_gib ?? u.mem_gib ?? u.vram_gib ?? null,
              model: String(u.model || u.model_served || ""),
              detail: String(u.doing || u.detail || ""),
            });
          }
        }
      }
      const rawAlerts = Array.isArray(p.alerts) ? p.alerts : (Array.isArray(p.todo) ? p.todo : []);
      const todo = rawAlerts.slice(0, 10).map((a) => {
        if (typeof a === "string") return { title: a, sub: "Fleet Pulse", crit: /crit|down|dead/i.test(a) };
        return {
          title: String(a.title || a.summary || a.name || "Alert"),
          sub: String(a.detail || a.fix || a.severity || "Fleet Pulse"),
          crit: /crit|error|down|dead/i.test(String(a.severity || a.level || a.title || "")),
          cmd: typeof a.cmd === "string" ? a.cmd : "",
        };
      });
      const servicesUp = Number(p.services_up ?? p.units_running ?? p.summary?.services_up ?? 0) || 0;
      const servicesTotal = Number(p.services_total ?? p.units_total ?? p.summary?.services_total ?? 0) || 0;
      const edgeUp = Number(p.edge_up ?? p.public_edge_up ?? p.summary?.edge_up ?? 0) || 0;
      const edgeTotal = Number(p.edge_total ?? p.public_edge_total ?? p.summary?.edge_total ?? 0) || 0;
      const alertsCount = Number(p.alerts_active ?? p.active_alerts ?? p.summary?.active_alerts ?? todo.length) || 0;
      const diskNote = String(p.disk_summary || p.disks_note || (p.min_free_gb != null ? `${p.min_free_gb} GB min free` : ""));
      const devicePolicy = readDevicePolicy({ homeDir });
      const meshTarget = readMeshTargetState({ homeDir });
      const workerLending = readWorkerLendingState({ homeDir });
      const hearthConsent = readHearthConsentState({ homeDir });
      return {
        gpuName: telem?.gpuName || "RTX 5090",
        gpuTemp: telem?.gpuTemp || 0,
        gpuUtil: telem?.gpuUtil || 0,
        vramUsed,
        vramTotal,
        posture: String(p.posture || p.model_posture || meshTarget.posture || "awzeal-fusion"),
        gpuUnits,
        servicesUp,
        servicesTotal,
        edgeUp,
        edgeTotal,
        alertsCount,
        diskNote,
        pulseSummary: p.ok ? "online" : (telem?.awshOk ? "local awsh ok" : "checking"),
        todo,
        decisions,
        expeditions: Array.isArray(exps) ? exps : [],
        meshTarget,
        workerLending,
        hearthConsent,
        devicePolicy,
        childRestricted: Boolean(devicePolicy.child_restricted),
        wearPalettes: WEAR_PALETTES,
        clusters: ANDROID_CLUSTERS,
        updatedLabel: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
      };
    });
    ipcMain.handle("aither-shell:mc-exec", async (_e, rawCmd) => {
      const cmd = String(rawCmd || "").trim();
      if (!cmd) return { ok: false, error: "empty command" };
      const parseKvOrJson = (rest) => {
        const t = String(rest || "").trim();
        if (!t) return { _args: [] };
        if (t.startsWith("{")) {
          try {
            const parsed = JSON.parse(t);
            if (parsed && typeof parsed === "object") return parsed;
          } catch { /* fall through */ }
        }
        const out = { _args: [] };
        for (const tok of t.split(/\s+/)) {
          const eq = tok.indexOf("=");
          if (eq > 0) {
            const k = tok.slice(0, eq).trim();
            const rawV = tok.slice(eq + 1).trim();
            if (rawV === "true" || rawV === "on" || rawV === "1") out[k] = true;
            else if (rawV === "false" || rawV === "off" || rawV === "0") out[k] = false;
            else if (/^-?\d+$/.test(rawV)) out[k] = Number(rawV);
            else out[k] = rawV;
          } else {
            out._args.push(tok);
          }
        }
        return out;
      };
      if (/^mesh\.target(?:\s|$)/i.test(cmd)) {
        const rest = cmd.replace(/^mesh\.target\s*/i, "");
        const parsed = parseKvOrJson(rest);
        const args = parsed._args || [];
        const target = parsed.target !== undefined ? parsed.target : (args[0] || undefined);
        const posture = parsed.posture !== undefined ? parsed.posture : (args[1] || undefined);
        if (!target && !posture) {
          const cur = readMeshTargetState({ homeDir });
          return { ok: true, meshTarget: cur, output: `mesh.target=${cur.target} posture=${cur.posture}` };
        }
        const res = writeMeshTargetState({ target, posture }, { homeDir });
        return {
          ok: Boolean(res.ok),
          meshTarget: res,
          ...(res.error ? { error: res.error } : {}),
          output: res.ok
            ? `Mesh target set to ${res.target} (${res.posture})`
            : (res.detail || res.error || "mesh.target failed"),
        };
      }
      if (/^worker\.set(?:\s|$)/i.test(cmd)) {
        const rest = cmd.replace(/^worker\.set\s*/i, "");
        const parsed = parseKvOrJson(rest);
        delete parsed._args;
        if (Object.keys(parsed).length === 0) {
          const cur = readWorkerLendingState({ homeDir });
          return {
            ok: true,
            workerLending: cur,
            output: `worker_on=${cur.worker_on} kv_lending=${cur.kv_lending} parallel=${cur.parallel}`,
          };
        }
        const res = writeWorkerLendingState(parsed, { homeDir });
        return {
          ok: Boolean(res.ok),
          workerLending: res,
          ...(res.error ? { error: res.error } : {}),
          output: res.ok
            ? `Worker=${res.worker_on ? "ON" : "OFF"} KV=${res.kv_lending ? "ON" : "OFF"} parallel=${res.parallel}`
            : (res.detail || res.error || "worker.set failed"),
        };
      }
      if (/^pair\.code(?:\s|$)/i.test(cmd)) {
        const rest = cmd.replace(/^pair\.code\s*/i, "").trim();
        if (!rest || /^status$/i.test(rest)) {
          return {
            ok: true,
            linkUrl: "https://app.aitherium.com/auth/device",
            output: "Ready: pass an 8-char code (ABCD-2345) or aither://link QR URL.",
          };
        }
        const res = await submitDevicePairCode(rest, {
          homeDir,
          fetchImpl: handoffFetch || globalThis.fetch,
          openExternal: (u) => openExternalUrl(u),
        });
        return {
          ok: Boolean(res.ok),
          ...res,
          output: res.detail || res.error || "pair.code done",
        };
      }
      if (/^hearth\.consent(?:\s|$)/i.test(cmd)) {
        const rest = cmd.replace(/^hearth\.consent\s*/i, "");
        const parsed = parseKvOrJson(rest);
        delete parsed._args;
        if (Object.keys(parsed).length === 0) {
          const cur = readHearthConsentState({ homeDir });
          return {
            ok: true,
            hearthConsent: cur,
            output: `calendar=${cur.calendar_read_only} mail=${cur.mail_read_only} voice=${cur.continuous_voice} wear=${cur.wear_style}`,
          };
        }
        const res = writeHearthConsentState(parsed, { homeDir });
        if (res.ok && parsed.wear_style && WEAR_PALETTES[String(parsed.wear_style).toLowerCase()]) {
          try { setTheme(WEAR_PALETTES[String(parsed.wear_style).toLowerCase()]); } catch { /* ignore */ }
        }
        return {
          ok: Boolean(res.ok),
          hearthConsent: res,
          ...(res.error ? { error: res.error } : {}),
          output: res.ok
            ? `Hearth consent updated (cal=${res.calendar_read_only}, mail=${res.mail_read_only}, voice=${res.continuous_voice}, style=${res.wear_style})`
            : (res.detail || res.error || "hearth.consent failed"),
        };
      }
      const runShell = (file, args, timeout = 8000) => new Promise((resolve) => {
        execFile(file, args, { timeout, windowsHide: true, maxBuffer: 256 * 1024 }, (err, stdout, stderr) => {
          const out = [String(stdout || "").trim(), String(stderr || "").trim()].filter(Boolean).join("\n");
          resolve({ ok: !err, output: out || (err ? String(err.message || err) : "(ok)") });
        });
      });
      if (/^gpu$/i.test(cmd)) {
        return runShell("nvidia-smi", [
          "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total,power.draw",
          "--format=csv,noheader",
        ], 4000);
      }
      if (/^(fleet|podman\s+ps|awtunnel\s+status|awsh\s+)/i.test(cmd)) {
        if (process.platform === "win32") {
          const linuxCmd = /^fleet$/i.test(cmd)
            ? "podman ps --format '{{.Names}}\\t{{.Status}}' | head -n 25"
            : cmd;
          return runShell("wsl.exe", ["-d", "awnix", "--", "bash", "-lc", linuxCmd], 9000);
        }
        return runShell("bash", ["-lc", /^fleet$/i.test(cmd) ? "podman ps --format '{{.Names}}\\t{{.Status}}' | head -n 25" : cmd], 9000);
      }
      if (process.platform === "win32") {
        return runShell("powershell.exe", ["-NoProfile", "-Command", cmd], 8000);
      }
      return runShell("bash", ["-lc", cmd], 8000);
    });
    ipcMain.handle("aither-shell:inbox", () => {
      try {
        const items = getNeedsYou() || [];
        reconcileBubbleWithInbox(items);
        return items.map((c) => ({
          id: c.id || "",
          title: c.title || c.summary || String(c),
          summary: c.summary || "",
          detail: c.detail || "",
          agent: c.agent || (c.source && typeof c.source === "object" ? c.source.agent : "") || "aither",
          source: typeof c.source === "string"
            ? c.source
            : ((c.source && (c.source.surface || c.source.agent || c.source.host)) || "awdesk"),
          host: String(c.host || (c.source && typeof c.source === "object" ? (c.source.host || c.source.node) : "") || ""),
          priority: String(c.priority || c.urgency || (c.urgent ? "high" : "normal")).toLowerCase(),
          urgency: String(c.urgency || c.priority || (c.urgent ? "high" : "normal")).toLowerCase(),
          facts: Array.isArray(c.facts) ? c.facts : [],
          links: Array.isArray(c.links) ? c.links : [],
          createdAt: c.createdAt || c.created_at || null,
          status: c.status || "waiting",
          urgent: Boolean(c.urgent || /^(urgent|high|critical)$/i.test(String(c.priority || c.urgency || ""))),
          have: Number.isFinite(Number(c.have ?? c.quorum_have)) ? Number(c.have ?? c.quorum_have) : 0,
          need: Number.isFinite(Number(c.need ?? c.quorum_need)) ? Number(c.need ?? c.quorum_need) : 1,
          state: String(c.state || c.status || "pending"),
          mine: String(c.mine || ""),
          deniedBy: String(c.denied_by || c.deniedBy || ""),
          options: Array.isArray(c.options) ? c.options.map((o) => ({
            key: o.key,
            label: o.label || o.key,
            consequence: o.consequence || "",
            recommended: Boolean(o.recommended),
          })) : [],
        }));
      } catch {
        return [];
      }
    });
    ipcMain.handle("aither-shell:answer-card", async (_e, { id, key } = {}) => {
      if (!id || !key) return { ok: false, error: "missing id or key" };
      try {
        const res = await Promise.resolve(answerCard(id, key));
        return { ok: Boolean(res && res !== false && res.ok !== false), result: res };
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:installed-apps", async () => {
      try { return await listInstalledApps(false); } catch { return []; }
    });
    ipcMain.handle("aither-shell:rolodex-get", async () => {
      try { return await syncCloudRolodex(null); } catch { return { ok: true, synced: false, items: loadLocalRolodex() }; }
    });
    ipcMain.handle("aither-shell:rolodex-save", async (_e, items) => {
      try { return await syncCloudRolodex(Array.isArray(items) ? items : []); } catch { return { ok: false, synced: false, items: loadLocalRolodex() }; }
    });
    ipcMain.handle("aither-shell:expedition-detail", async (_e, expeditionId) => {
      const id = String(expeditionId || "").trim();
      if (!id) return { ok: false, error: "missing expedition id" };
      let mcp;
      try { mcp = require("./gateway-mcp.cjs"); } catch { return { ok: false, error: "gateway unavailable" }; }
      try {
        const parse = (raw) => { try { return JSON.parse(String(raw || "{}")); } catch { return {}; } };
        const [stRaw, tkRaw, decRaw] = await Promise.all([
          mcp.callTool("expedition_status", { expedition_id: id }).catch(() => "{}"),
          mcp.callTool("expedition_tasks", { expedition_id: id }).catch(() => "{}"),
          mcp.callTool("expedition_decisions", { expedition_id: id }).catch(() => "{}"),
        ]);
        const status = parse(stRaw);
        const tasks = parse(tkRaw);
        const dec = parse(decRaw);
        const gates = Array.isArray(status?.pending_gates) ? status.pending_gates
          : Array.isArray(status?.gates) ? status.gates.filter((g) => String(g?.status || "").toLowerCase() === "pending")
          : Array.isArray(dec?.gates) ? dec.gates.filter((g) => String(g?.status || "").toLowerCase() === "pending")
          : Array.isArray(dec?.decisions) ? dec.decisions.filter((g) => String(g?.status || "").toLowerCase() === "pending")
          : [];
        return { ok: true, status, tasks, gates };
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:expedition-gate", async (_e, { gateId, approved, note } = {}) => {
      if (!gateId) return { ok: false, error: "missing gate id" };
      try {
        const mcp = require("./gateway-mcp.cjs");
        const raw = await mcp.callTool("expedition_gate_respond", { gate_id: String(gateId), approved: Boolean(approved), note: String(note || "") });
        return { ok: true, result: raw };
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:expedition-steer", async (_e, { id, instruction } = {}) => {
      if (!id || !instruction) return { ok: false, error: "missing id or instruction" };
      try {
        const mcp = require("./gateway-mcp.cjs");
        const raw = await mcp.callTool("expedition_steer", { expedition_id: String(id), instruction: String(instruction) });
        return { ok: true, result: raw };
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:expedition-action", async (_e, { id, action } = {}) => {
      if (!id) return { ok: false, error: "missing id" };
      const tool = action === "cancel" ? "expedition_cancel" : "expedition_execute";
      try {
        const mcp = require("./gateway-mcp.cjs");
        const raw = await mcp.callTool(tool, { expedition_id: String(id) });
        return { ok: true, result: raw };
      } catch (err) {
        return { ok: false, error: String(err?.message || err) };
      }
    });
    ipcMain.handle("aither-shell:expeditions", async () => {
      const out = [];
      // 1. Live Genesis Expeditions via shared gateway-mcp transport (127.0.0.1:8182)
      try {
        const live = await fetchLiveGenesisExpeditions(15);
        for (const item of live.slice(0, 6)) out.push(item);
      } catch { /* fallback to awsh + decisions */ }
      // 2. Live running awsh / harness sessions
      for (const url of ["http://127.0.0.1:8362/sessions", "http://127.0.0.1:10001/sessions"]) {
        const r = await fetchJson(url, 1200);
        const rows = Array.isArray(r?.sessions) ? r.sessions : Array.isArray(r) ? r : [];
        if (rows.length) {
          for (const s of rows.filter((x) => x && /^(running|active|working|busy|waiting)/i.test(String(x.status || x.state || ""))).slice(0, 3)) {
            out.push({
              kind: "run",
              id: String(s.id || s.session_id || "").slice(0, 12),
              title: String(s.title || s.name || s.task || s.harness || "Active run").slice(0, 72),
              status: String(s.status || s.state || "running"),
              ts: Number(s.updated_at || s.started_at || 0),
            });
          }
          break;
        }
      }
      // 3. Recently answered / kicked-off expeditions from ~/.aither/decisions
      try {
        const dir = path.join(os.homedir(), ".aither", "decisions");
        if (fs.existsSync(dir) && out.length < 8) {
          const files = fs.readdirSync(dir)
            .filter((f) => f.endsWith(".json"))
            .map((f) => {
              const p = path.join(dir, f);
              try { return { p, m: fs.statSync(p).mtimeMs }; } catch { return null; }
            })
            .filter(Boolean)
            .sort((a, b) => b.m - a.m)
            .slice(0, 20);
          for (const f of files) {
            try {
              const c = JSON.parse(fs.readFileSync(f.p, "utf8"));
              if (c && c.status === "answered" && c.answer && !/^(deny|dismiss|later|defer|cancel|stop|s)$/i.test(String(c.answer))) {
                out.push({
                  kind: "decision",
                  id: String(c.id || ""),
                  title: String(c.title || "Dispatched").slice(0, 72),
                  status: `✓ ${String(c.answer)}`,
                  ts: Number(c.answered_at || Math.floor(f.m / 1000)),
                });
                if (out.length >= 8) break;
              }
            } catch { /* skip corrupt */ }
          }
        }
      } catch { /* ignore */ }
      return out.slice(0, 8);
    });
    ipcMain.handle("aither-shell:avatar-url", () => findAvatarPortrait(rootDir));
    ipcMain.handle("aither-shell:avatar-stage-url", () => findAvatarStageUrl(rootDir));
    ipcMain.handle("aither-shell:hotbar-manifest", () => loadHotbarManifest());
    ipcMain.handle("aither-shell:stratagems", () => loadStratagems(rootDir));
    ipcMain.handle("encasing:stratagem-deploy", (_e, id) => deployStratagem(id));
    ipcMain.handle("encasing:card-fix", async (_e, { card, directive } = {}) => {
      try {
        if (typeof dispatchCardWork === "function") {
          return await dispatchCardWork(card || {}, String(directive || "Go fix this end-to-end."));
        }
        const fairyAttention = require("./fairy-attention.cjs");
        const commandHarness = require("./command-harness.cjs");
        const prompt = fairyAttention.buildCardWorkPrompt(card || {}, String(directive || "Go fix this end-to-end."));
        const res = await commandHarness.runHarnessCommand(prompt, {
          harness: process.env.AWDESK_COMMAND_HARNESS || "awdk",
          modelProfile: process.env.AWDESK_FUSION_PROFILE || undefined,
        });
        return { ...res, backend: "harness" };
      } catch (err) {
        return { ok: false, error: String((err && err.message) || err) };
      }
    });
    ipcMain.handle("aither-shell:theme-get", () => loadSavedTheme());
    ipcMain.handle("aither-shell:theme-set", (_e, partial = {}) => setTheme(partial));
    ipcMain.handle("aither-shell:notes-load", () => {
      try { return fs.existsSync(notesPath) ? fs.readFileSync(notesPath, "utf8") : ""; } catch { return ""; }
    });
    ipcMain.handle("aither-shell:notes-save", (_e, text) => {
      try {
        fs.mkdirSync(path.dirname(notesPath), { recursive: true });
        fs.writeFileSync(notesPath, String(text || ""), "utf8");
        return true;
      } catch { return false; }
    });
    ipcMain.handle("aither-shell:speak", async (_e, text = "") => {
      const spoken = String(text || "").trim().slice(0, 600);
      if (!spoken) return { ok: false, error: "empty_text" };
      try { speakAloud(spoken); } catch { /* ignore */ }
      return { ok: true };
    });
    ipcMain.handle("aither-shell:page-context", async () => {
      try {
        const focused = BrowserWindow.getFocusedWindow?.();
        const wc = focused && !focused.isDestroyed?.() ? focused.webContents : null;
        const url = wc ? String(wc.getURL?.() || "") : "";
        if (/^https?:\/\//i.test(url)) {
          return { title: String(wc.getTitle?.() || url), url };
        }
      } catch { /* ignore */ }
      return null;
    });
    ipcMain.handle("aither-shell:ask", async (_e, payload = {}) => {
      const {
        prompt = "",
        speak = false,
        imagePath = "",
        screenshotPath = "",
        image = "",
        imageDataUrl: rawImageDataUrl = "",
      } = (payload && typeof payload === "object" ? payload : {});
      const imgFile = String(imagePath || screenshotPath || image || "").trim();
      const inlineDataUrl = String(rawImageDataUrl || "").trim();
      if (imgFile || /^data:image\//i.test(inlineDataUrl)) {
        let reply = "";
        try {
          if (imgFile) {
            const vis = await orbVision.askViaLocalBonsai(imgFile, String(prompt || "What is on this screen?"), { timeoutMs: 45_000 });
            if (vis && vis.ok && vis.text) reply = String(vis.text).trim();
            else {
              const ladder = await orbVision.askVision(imgFile, String(prompt || "What is on this screen?"), { skipLocalBonsai: true });
              if (ladder && ladder.ok && ladder.text) reply = String(ladder.text).trim();
              else if (vis && vis.error) reply = `Vision unavailable: ${vis.error}`;
            }
          } else {
            const data = await postJson(orbVision.localBonsaiUrl(), {
              model: orbVision.visionModel() || "bonsai2.5-27b-5090",
              max_tokens: 400,
              temperature: 0.2,
              chat_template_kwargs: { enable_thinking: false },
              reasoning_budget: 0,
              messages: [{
                role: "user",
                content: [
                  { type: "text", text: String(prompt || "What is on this screen?") },
                  { type: "image_url", image_url: { url: inlineDataUrl } },
                ],
              }],
            }, { "X-Priority": "critical", "X-Caller-Priority": "0" }, 45_000);
            const msg = data?.choices?.[0]?.message?.content;
            if (msg) reply = String(msg).trim();
          }
        } catch (err) {
          reply = `Vision unavailable: ${String(err?.message || err || "offline")}`;
        }
        if (!reply) reply = "Local vision endpoint offline (:8098 bonsai2.5-27b-5090).";
        if (speak && reply && !reply.startsWith("Vision unavailable") && !reply.startsWith("Local vision")) {
          const spoken = reply.slice(0, 320);
          try { speakAloud(spoken); } catch { /* ignore */ }
          try { showBubble(spoken); } catch { /* ignore */ }
        }
        return reply;
      }

      let expContext = "";
      try {
        const live = await fetchLiveGenesisExpeditions(10);
        if (live.length) {
          expContext = "\n\nLIVE ACTIVE EXPEDITIONS (Genesis):\n" + live.slice(0, 6).map((e) =>
            `- [${e.id}] ${e.title} | status=${e.status} | owner=${e.owner || "local"} | pending_gates=${e.pending_gates || 0} | url=${e.url}`
          ).join("\n");
        }
      } catch { /* non-fatal */ }
      let reply = "";
      // On awnix Linux, prefer persistent awsh-agent (:10001/chat with X-Aither-Local-Token, failover :10011/chat) over stateless :10000
      if (platform === "linux") {
        const tokPath = path.join(os.homedir(), ".aither", "daemon-token");
        const localTok = fs.existsSync(tokPath) ? fs.readFileSync(tokPath, "utf8").trim() : "";
        const headers = localTok ? { "X-Aither-Local-Token": localTok } : {};
        for (const agentUrl of ["http://127.0.0.1:10001/chat", "http://127.0.0.1:10011/chat"]) {
          if (reply) break;
          try {
            const agentRes = await postJson(agentUrl, {
              message: prompt,
              session_id: "awkit-shell-copilot",
            }, headers, 45000);
            const ans = agentRes?.reply || agentRes?.response || agentRes?.text || agentRes?.message;
            if (typeof ans === "string" && ans.trim()) {
              reply = ans.trim();
              break;
            }
          } catch { /* fall through */ }
        }
      }
      const endpoints = [
        { url: "http://127.0.0.1:8126/v1/chat/completions", model: "aitherzeal-35b" },
        { url: "https://127.0.0.1:8150/v1/chat/completions", model: "aitherzeal-35b" },
        { url: "http://127.0.0.1:8150/v1/chat/completions", model: "aitherzeal-35b" },
        { url: "http://127.0.0.1:8098/v1/chat/completions", model: "bonsai2.5-27b-5090" },
        { url: "http://127.0.0.1:10000/v1/chat/completions", model: "default" },
      ];
      // Append configured mesh peer inference lanes from env / ~/.config/awnix/mesh.env / ~/.aither/mesh.json
      // (zero hardcoded private tailnet IPs — works standalone and on any AitherMesh fleet).
      const meshEnv = { ...process.env };
      try {
        const envPath = path.join(os.homedir(), ".config", "awnix", "mesh.env");
        if (fs.existsSync(envPath)) {
          for (const rawLine of fs.readFileSync(envPath, "utf8").split(/\r?\n/)) {
            const line = rawLine.trim();
            if (!line || line.startsWith("#")) continue;
            const eq = line.indexOf("=");
            if (eq > 0) {
              const k = line.slice(0, eq).trim();
              const v = line.slice(eq + 1).trim().replace(/^["']|["']$/g, "");
              if (k && v && !meshEnv[k]) meshEnv[k] = v;
            }
          }
        }
      } catch { /* non-fatal */ }
      const pushEndpoint = (rawUrl, model) => {
        const u = String(rawUrl || "").trim();
        if (!u) return;
        const normalized = /\/v1\/chat\/completions\/?$/i.test(u)
          ? u
          : `${u.replace(/\/+$/, "")}/v1/chat/completions`;
        if (!endpoints.some((e) => e.url === normalized)) {
          endpoints.push({ url: normalized, model: model || "default" });
        }
      };
      if (meshEnv.AWNIX_5090_LLM_URL) pushEndpoint(meshEnv.AWNIX_5090_LLM_URL, "aitherzeal-35b");
      else if (meshEnv.AWNIX_5090_HOST) pushEndpoint(`http://${meshEnv.AWNIX_5090_HOST}:8126`, "aitherzeal-35b");
      if (meshEnv.AWNIX_SPARK_LLM_URL) pushEndpoint(meshEnv.AWNIX_SPARK_LLM_URL, "aitherzeal-35b-engineer-mixed");
      else if (meshEnv.AWNIX_SPARK_HOST) pushEndpoint(`http://${meshEnv.AWNIX_SPARK_HOST}:8124`, "aitherzeal-35b-engineer-mixed");
      try {
        const meshJsonPath = path.join(os.homedir(), ".aither", "mesh.json");
        if (fs.existsSync(meshJsonPath)) {
          const meshCfg = JSON.parse(fs.readFileSync(meshJsonPath, "utf8"));
          if (meshCfg && typeof meshCfg === "object") {
            const epMap = meshCfg.endpoints && typeof meshCfg.endpoints === "object" ? meshCfg.endpoints : {};
            if (epMap.llm) pushEndpoint(epMap.llm, "default");
            if (epMap.inference) pushEndpoint(epMap.inference, "default");
            for (const peer of Array.isArray(meshCfg.peers) ? meshCfg.peers : []) {
              if (!peer || typeof peer !== "object") continue;
              const role = String(peer.role || "").toLowerCase();
              if (peer.url && (!role || /llm|inference|chat|compute|zeal/.test(role))) {
                pushEndpoint(peer.url, peer.model || "default");
              }
            }
          }
        }
      } catch { /* non-fatal */ }
      endpoints.push({ url: "http://127.0.0.1:8000/v1/chat/completions", model: "aither-orchestrator" });
      for (const ep of endpoints) {
        if (reply) break;
        try {
          const data = await postJson(ep.url, {
            model: ep.model,
            messages: [
              {
                role: "system",
                content:
                  "You are Aither in AitherOS awcopilot. Be concise, direct, and sharp (2-4 sentences). " +
                  "Atlas PM & Expeditions live at https://app.aitherium.com/solo?app=atlas-pm and https://app.aitherium.com/expeditions." +
                  expContext,
              },
              { role: "user", content: prompt },
            ],
            max_tokens: 260,
            temperature: 0.3,
            chat_template_kwargs: { enable_thinking: false },
            reasoning_budget: 0,
          }, { "X-Priority": "critical", "X-Caller-Priority": "0" }, 16000);
          const msg = data?.choices?.[0]?.message?.content;
          if (msg) { reply = String(msg).trim(); break; }
        } catch { /* ignore */ }
      }
      if (!reply) reply = "Local model endpoint offline — open AitherShell or check inference lane.";
      if (speak && reply && !reply.startsWith("Local model")) {
        const spoken = reply.slice(0, 320);
        try { speakAloud(spoken); } catch { /* ignore */ }
        try { showBubble(spoken); } catch { /* ignore */ }
      }
      return reply;
    });
  }

  function linuxDelegate(binName, args) {
    if (platform !== "linux") return false;
    if (isUnifiedLinuxShellEnabled()) return false;
    const p = path.join(os.homedir(), ".local", "bin", binName);
    if (!fs.existsSync(p)) return false;
    spawnDetached(p, args);
    return true;
  }

  function toPhysicalRect(win, dipRect, disp) {
    if (screen && typeof screen.dipToScreenRect === "function") {
      try {
        const pr = screen.dipToScreenRect(win, dipRect);
        return { left: pr.x, top: pr.y, right: pr.x + pr.width, bottom: pr.y + pr.height };
      } catch { /* fallback */ }
    }
    const sf = disp?.scaleFactor || 1;
    return {
      left: Math.round(dipRect.x * sf),
      top: Math.round(dipRect.y * sf),
      right: Math.round((dipRect.x + dipRect.width) * sf),
      bottom: Math.round((dipRect.y + dipRect.height) * sf),
    };
  }

  function railVerticalBand(disp) {
    const b = disp.bounds;
    const wa = disp.workArea || b;
    // When auto-hide is active, start Left Rail below the full-width Open-Window Strip so it never overlaps window pills
    const top = b.y + TOPBAR_HEIGHT + (autoHideLeft ? WINSTRIP_HEIGHT : 0);
    // Stop cleanly above BOTH the Windows taskbar (workArea) AND the MMO Hotbar without double-subtracting HOTBAR_HEIGHT.
    const hasHotbar = Boolean(hotbarWin && !hotbarWin.isDestroyed());
    let bottom = Math.min(b.y + b.height, wa.y + wa.height);
    if (hasHotbar) {
      bottom = Math.min(bottom, (wa.y + wa.height) - HOTBAR_HEIGHT - 4);
      try {
        const hb = hotbarWin.getBounds();
        if (hb && Number.isFinite(hb.y) && hb.y > top + 200) {
          bottom = Math.min(bottom, hb.y - 2);
        }
      } catch { /* ignore */ }
    }
    const height = Math.max(400, bottom - top);
    return { top, height };
  }

  async function openLeft({ reserveBottom = 0 } = {}) {
    if (leftWin && !leftWin.isDestroyed()) {
      if (!autoHideLeft) leftWin.show();
      return;
    }
    wireIpc();
    const disp = screen.getPrimaryDisplay();
    const band = railVerticalBand(disp);
    const h = Math.max(400, band.height - (Number(reserveBottom) || 0));
    const dipRect = { x: disp.bounds.x, y: band.top, width: LEFT_WIDTH, height: h };
    leftWin = new BrowserWindow({
      ...dipRect,
      show: !autoHideLeft,
      frame: false,
      resizable: false,
      movable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      title: "AitherOS Shell Rail",
      backgroundColor: "#07080B",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    leftWin.loadFile(resolveAwkitSurface("encasing-shell-left.html"));
    leftWin.on("moved", () => { if (appBar.isSupported() && !autoHideLeft && !pinPaused && layoutMode !== "zen") setTimeout(() => { void safePinAll(); }, 30); });
    leftWin.on("blur", () => {
      if (!autoHideLeft || !leftWin || leftWin.isDestroyed() || !leftWin.isVisible()) return;
      try {
        const pt = screen.getCursorScreenPoint();
        const d = screen.getPrimaryDisplay();
        if (pt.x > d.bounds.x + LEFT_WIDTH + 18) {
          leftHovered = false;
          leftHideAt = 0;
          leftWin.hide();
        }
      } catch { /* ignore */ }
    });
    leftWin.on("closed", () => { leftWin = null; });
    if (autoHideLeft) {
      ensureHoverWatcher();
    } else if (leftOverlay) {
      leftWin.setAlwaysOnTop(true, "screen-saver");
    } else if (appBar.isSupported()) {
      const phys = toPhysicalRect(leftWin, dipRect, disp);
      await appBar.registerWindow(leftWin, { edge: ABE_LEFT, ...phys });
      schedulePinSettle();
    }
  }

  let awcopilotExtId = "";
  let awcopilotPairPromise = null;
  const AWCOPILOT_HARNESS_TOKEN_FILE = path.join(os.homedir(), ".aither", "awdesk-awcopilot-harness-token");

  function readOwnerHarnessTokens() {
    const out = [];
    const candidates = [
      path.join(os.homedir(), ".aither", "harness_token"),
      // WSL2 mirror path if Windows desk talks to WSL2 awsh over wslrelay
      "\\\\wsl.localhost\\awnix\\root\\.aither\\harness_token",
    ];
    for (const p of candidates) {
      try {
        if (fs.existsSync(p)) {
          const v = fs.readFileSync(p, "utf8").trim();
          if (v && !out.includes(v)) out.push(v);
        }
      } catch { /* ignore */ }
    }
    return out;
  }

  async function postAwshJson(baseUrl, route, body, headers = {}, timeoutMs = 2000) {
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
    try {
      const r = await fetch(`${baseUrl}${route}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...headers },
        body: JSON.stringify(body || {}),
        signal: ctrl ? ctrl.signal : undefined,
      });
      const json = await r.json().catch(() => ({}));
      return { status: r.status, ok: r.ok, json };
    } catch {
      return { status: 0, ok: false, json: {} };
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function testAwshScopedToken(baseUrl, tok) {
    if (!tok) return false;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), 1400) : null;
    try {
      const r = await fetch(`${baseUrl}/decisions?status=open`, {
        method: "GET",
        headers: { Authorization: `Bearer ${tok}` },
        signal: ctrl ? ctrl.signal : undefined,
      });
      return r.status === 200;
    } catch {
      return false;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  /**
   * Keep awdesk's embedded awcopilot sidecar permanently paired with local awsh (:8362)
   * using ONLY a narrow awconnect-scoped token (never the owner root bearer).
   * Because awdesk already runs as the owner's desktop process, it completes the standard
   * /pair/start -> /pair/approve -> /pair/poll handshake once and caches the scoped token 0600.
   */
  async function ensureAwcopilotHarnessToken(extIdArg = "") {
    if (awcopilotPairPromise) return awcopilotPairPromise;
    awcopilotPairPromise = (async () => {
      const baseUrl = String(process.env.AITHER_HARNESS_URL || "http://127.0.0.1:8362").replace(/\/+$/, "");
      const extId = String(extIdArg || awcopilotExtId || "hlmfknhcfhjjngckfpacgleffckpmphe").trim();
      try {
        if (fs.existsSync(AWCOPILOT_HARNESS_TOKEN_FILE)) {
          const cached = fs.readFileSync(AWCOPILOT_HARNESS_TOKEN_FILE, "utf8").trim();
          if (cached && await testAwshScopedToken(baseUrl, cached)) return cached;
        }
      } catch { /* ignore */ }
      const ownerTokens = readOwnerHarnessTokens();
      if (!ownerTokens.length) return "";
      const origin = `chrome-extension://${extId}`;
      const started = await postAwshJson(baseUrl, "/pair/start", {}, { Origin: origin }, 2500);
      const pairId = started?.json?.pair_id;
      const code = started?.json?.code;
      if (!started.ok || !pairId || !code) return "";
      let approved = false;
      for (const ownerTok of ownerTokens) {
        const res = await postAwshJson(baseUrl, "/pair/approve", { code: String(code) }, { Authorization: `Bearer ${ownerTok}` }, 2500);
        if (res.ok) { approved = true; break; }
      }
      if (!approved) return "";
      const polled = await postAwshJson(baseUrl, "/pair/poll", { pair_id: String(pairId) }, { Origin: origin }, 2500);
      const minted = String(polled?.json?.token || "").trim();
      if (!polled.ok || !minted) return "";
      try {
        fs.mkdirSync(path.dirname(AWCOPILOT_HARNESS_TOKEN_FILE), { recursive: true });
        fs.writeFileSync(AWCOPILOT_HARNESS_TOKEN_FILE, minted + "\n", { encoding: "utf8", mode: 0o600 });
      } catch { /* ignore */ }
      return minted;
    })().finally(() => { awcopilotPairPromise = null; });
    return awcopilotPairPromise;
  }

  async function ensureAwcopilotExtension() {
    if (awcopilotExtId) return awcopilotExtId;
    const candidates = [
      path.join(os.homedir(), ".aither", "awcopilot", "current"),
      path.join(os.homedir(), ".aither", "awconnect", "current"),
    ];
    const ses = electron?.session?.defaultSession;
    if (!ses || typeof ses.loadExtension !== "function") return "";
    for (const dir of candidates) {
      if (!fs.existsSync(path.join(dir, "manifest.json"))) continue;
      try {
        const loaded = (ses.getAllExtensions?.() || []).find((e) => e && e.path && path.resolve(e.path).toLowerCase() === path.resolve(dir).toLowerCase());
        if (loaded && loaded.id) { awcopilotExtId = loaded.id; return awcopilotExtId; }
        const ext = await ses.loadExtension(dir, { allowFileAccess: true });
        if (ext && ext.id) { awcopilotExtId = ext.id; return awcopilotExtId; }
      } catch { /* fallback to built-in sidecar */ }
    }
    return "";
  }

  function focusAwcopilotTab(wc, tabName, prefill = "") {
    if (!wc || wc.isDestroyed() || (!tabName && !prefill)) return;
    const want = String(tabName || "").trim().toLowerCase();
    const prefillText = prefill ? String(prefill) : "";
    const js = `(function(){
      try {
        var want = ${JSON.stringify(want)};
        var prefill = ${JSON.stringify(prefillText)};
        if (want) {
          var tabs = Array.from(document.querySelectorAll('[role="tab"], button.awc-tab, nav button'));
          var hit = tabs.find(function(el){ return (el.textContent || '').trim().toLowerCase() === want; });
          if (hit) hit.click();
        }
        setTimeout(function(){
          var inp = document.querySelector('textarea, input[type="text"], [contenteditable="true"]');
          if (inp) {
            if (prefill) {
              if ('value' in inp) {
                inp.value = prefill;
                inp.dispatchEvent(new Event('input', { bubbles: true }));
              } else {
                inp.textContent = prefill;
              }
            }
            if (typeof inp.focus === 'function') inp.focus();
          }
        }, 80);
      } catch (e) {}
    })();`;
    try { void wc.executeJavaScript(js, true).catch(() => {}); } catch { /* ignore */ }
  }

  async function syncAitherCookiesToDefaultSession() {
    try {
      const sesApi = electron?.session;
      if (!sesApi || typeof sesApi.fromPartition !== "function" || !sesApi.defaultSession) return;
      const src = sesApi.fromPartition("persist:living-desktop");
      const dst = sesApi.defaultSession;
      if (!src?.cookies || !dst?.cookies) return;
      const cookies = await src.cookies.get({ domain: "aitherium.com" });
      for (const c of cookies || []) {
        if (!c || !c.name || !c.domain) continue;
        const host = String(c.domain).replace(/^\./, "");
        const url = `https://${host}${c.path || "/"}`;
        try {
          await dst.cookies.set({
            url,
            name: c.name,
            value: c.value,
            domain: c.domain,
            path: c.path || "/",
            secure: true,
            httpOnly: Boolean(c.httpOnly),
            sameSite: "no_restriction",
            expirationDate: c.expirationDate,
          });
        } catch { /* ignore individual cookie errors */ }
      }
    } catch { /* best-effort */ }
  }

  async function openRight(tab = "connect", opts = {}) {
    if (linuxDelegate("awnix-shell-mode", [tab === "connect" ? "copilot" : tab])) return;
    const focusTab = opts && opts.focusTab ? String(opts.focusTab) : (tab === "chat" ? "chat" : (tab === "ops" ? "c2 ops" : ""));
    const prefill = opts && opts.prefill ? String(opts.prefill) : "";
    const useRealCopilot = (tab === "connect" || tab === "chat" || tab === "ops");
    const extId = useRealCopilot
      ? (typeof resolveAwcopilotExtId === "function" ? String(await resolveAwcopilotExtId() || "") : await ensureAwcopilotExtension())
      : "";
    const desiredMode = (useRealCopilot && extId) ? "copilot" : "fallback";
    if (desiredMode === "copilot") {
      await syncAitherCookiesToDefaultSession();
    }
    const deliverFallbackTab = () => {
      if (!rightWin || rightWin.isDestroyed()) return;
      try { rightWin.webContents.send("aither-shell:tab", tab); } catch { /* ignore */ }
      if (typeof rightWin.webContents.executeJavaScript === "function") {
        const wantTab = JSON.stringify(String(tab || "system"));
        const prefillJs = prefill
          ? `var inp = document.querySelector('textarea, input[type="text"]'); if (inp) { inp.value = ${JSON.stringify(prefill)}; inp.dispatchEvent(new Event('input', { bubbles: true })); inp.focus(); }`
          : "";
        const js = `(function(){try{var b=document.querySelector('.tab[data-tab='+${wantTab}+']');if(b)b.click();${prefillJs}}catch(e){}})();`;
        try { void rightWin.webContents.executeJavaScript(js, true).catch(() => {}); } catch { /* ignore */ }
      }
    };
    if (rightWin && !rightWin.isDestroyed() && rightWinMode && rightWinMode !== desiredMode) {
      // Switching between extension sidepanel (awcopilot-preload) and local fallback drawer (encasing-shell-preload)
      // requires recreating the BrowserWindow so the right preload bridge matches the loaded HTML.
      if (appBar.isSupported()) {
        try { await appBar.unregisterWindow(rightWin); } catch { /* ignore */ }
      }
      try { rightWin.destroy(); } catch { try { rightWin.close(); } catch { /* ignore */ } }
      rightWin = null;
      rightWinMode = "";
    }
    if (rightWin && !rightWin.isDestroyed()) {
      rightWin.show();
      rightWin.focus();
      if (desiredMode === "copilot") {
        const target = `chrome-extension://${extId}/sidepanel.html`;
        const curUrl = typeof rightWin.webContents.getURL === "function" ? String(rightWin.webContents.getURL() || "") : "";
        if (curUrl !== target) {
          if (focusTab || prefill) {
            rightWin.webContents.once("did-finish-load", () => focusAwcopilotTab(rightWin?.webContents, focusTab || "chat", prefill));
          }
          void rightWin.loadURL(target);
        } else if (focusTab || prefill) {
          focusAwcopilotTab(rightWin.webContents, focusTab || "chat", prefill);
        }
      } else {
        const curUrl = typeof rightWin.webContents.getURL === "function" ? String(rightWin.webContents.getURL() || "") : "";
        const needsFallbackReload = curUrl.startsWith("chrome-extension://")
          || (Boolean(curUrl) && !curUrl.includes("encasing-shell-right.html"));
        if (needsFallbackReload) {
          rightWin.webContents.once("did-finish-load", deliverFallbackTab);
          void rightWin.loadFile(resolveAwkitSurface("encasing-shell-right.html"));
        } else {
          deliverFallbackTab();
        }
      }
      return;
    }
    wireIpc();
    if (desiredMode === "copilot") {
      // Pre-warm scoped awsh pairing token before sidepanel.html renders so Decisions/Agents never prompt "Pair with awsh"
      void ensureAwcopilotHarnessToken(extId).catch(() => {});
    }
    const disp = screen.getPrimaryDisplay();
    const b = disp.bounds;
    const band = railVerticalBand(disp);
    const topY = b.y + TOPBAR_HEIGHT + WINSTRIP_HEIGHT;
    const bottomY = band.top + band.height;
    const height = Math.max(400, bottomY - topY);
    const rx = b.x + b.width - RIGHT_WIDTH;
    rightDocked = true;
    rightWinMode = desiredMode;
    rightWin = new BrowserWindow({
      x: rx,
      y: topY,
      width: RIGHT_WIDTH,
      height,
      minWidth: 320,
      minHeight: 420,
      frame: false,
      resizable: true,
      movable: true,
      skipTaskbar: true,
      alwaysOnTop: true,
      title: "AitherOS awcopilot",
      backgroundColor: "#07080B",
      webPreferences: {
        preload: path.join(__dirname, desiredMode === "copilot" ? "awcopilot-preload.cjs" : "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    rightWin.on("moved", () => {
      if (!rightWin || rightWin.isDestroyed() || !appBar.isSupported()) return;
      try {
        const cur = rightWin.getBounds();
        const curDisp = screen.getDisplayMatching(cur) || screen.getPrimaryDisplay();
        const edgeX = curDisp.bounds.x + curDisp.bounds.width;
        const distFromRight = Math.abs((cur.x + cur.width) - edgeX);
        if (rightDocked && distFromRight > 32) {
          rightDocked = false;
          void appBar.unregisterWindow(rightWin);
        } else if (!rightDocked && distFromRight <= 24) {
          rightDocked = true;
          const phys = toPhysicalRect(rightWin, cur, curDisp);
          void appBar.registerWindow(rightWin, { edge: ABE_RIGHT, ...phys });
        }
      } catch { /* ignore */ }
    });
    if (desiredMode === "copilot") {
      rightWin.webContents.setWindowOpenHandler(({ url }) => {
        if (/^https?:\/\//i.test(String(url || ""))) openExternalUrl(url);
        return { action: "deny" };
      });
      if (focusTab || prefill) {
        rightWin.webContents.once("did-finish-load", () => {
          setTimeout(() => focusAwcopilotTab(rightWin?.webContents, focusTab || "chat", prefill), 180);
        });
      }
      void rightWin.loadURL(`chrome-extension://${extId}/sidepanel.html`);
    } else {
      rightWin.webContents.once("did-finish-load", deliverFallbackTab);
      rightWin.loadFile(resolveAwkitSurface("encasing-shell-right.html"));
    }
    rightWin.on("closed", () => { rightWin = null; rightWinMode = ""; });
    if (appBar.isSupported()) {
      const rightPhys = toPhysicalRect(rightWin, { x: rx, y: topY, width: RIGHT_WIDTH, height }, disp);
      await appBar.registerWindow(rightWin, {
        edge: ABE_RIGHT,
        ...rightPhys,
      });
      schedulePinSettle();
    }
  }

  async function closeRight() {
    if (rightWin && !rightWin.isDestroyed()) {
      await appBar.unregisterWindow(rightWin);
      rightWin.close();
      rightWin = null;
      rightWinMode = "";
    }
  }

  let pinTimer = null;

  function clearPinTimers() {
    for (const t of pinSettleTimers) {
      try { clearTimeout(t); } catch { /* ignore */ }
    }
    pinSettleTimers.clear();
    if (pinTimer) {
      try { clearInterval(pinTimer); } catch { /* ignore */ }
      pinTimer = null;
    }
  }

  function hasVisibleDockedAppBarWindows() {
    const isVis = (w) => Boolean(w && !w.isDestroyed() && (!w.isVisible || w.isVisible()));
    return isVis(leftWin) || isVis(hotbarWin) || isVis(winStripWin) || isVis(rightWin);
  }

  function safePinAll() {
    if (!appBar.isSupported() || pinPaused || layoutMode === "zen") {
      return Promise.resolve({ ok: true, skipped: true });
    }
    if (!hasVisibleDockedAppBarWindows() && !(topWin && !topWin.isDestroyed() && (!topWin.isVisible || topWin.isVisible()))) {
      return Promise.resolve({ ok: true, skipped: true });
    }
    return appBar.pinAll();
  }

  function schedulePinSettle() {
    if (!appBar.isSupported() || pinPaused || layoutMode === "zen") return;
    for (const ms of [80, 260, 650]) {
      const t = setTimeout(() => {
        pinSettleTimers.delete(t);
        void safePinAll();
      }, ms);
      if (t.unref) t.unref();
      pinSettleTimers.add(t);
    }
    if (!pinTimer) {
      // Guard against Chromium clamping frameless AppBar windows (bottom hotbar rides at 60Hz natively inside win-appbar.cjs)
      pinTimer = setInterval(() => {
        if (pinPaused || layoutMode === "zen") return;
        const isVis = (w) => Boolean(w && !w.isDestroyed() && (!w.isVisible || w.isVisible()));
        if (isVis(leftWin) || isVis(hotbarWin) || isVis(rightWin)) {
          void safePinAll();
        }
      }, 1500);
      if (pinTimer.unref) pinTimer.unref();
    }
  }

  async function openTopBar() {
    if (topWin && !topWin.isDestroyed()) { topWin.show(); return; }
    wireIpc();
    const disp = screen.getPrimaryDisplay();
    const dipRect = { x: disp.bounds.x, y: disp.bounds.y, width: disp.bounds.width, height: TOPBAR_HEIGHT };
    topWin = new BrowserWindow({
      ...dipRect,
      minHeight: TOPBAR_HEIGHT,
      maxHeight: TOPBAR_HEIGHT,
      useContentSize: true,
      thickFrame: false,
      frame: false,
      resizable: false,
      movable: false,
      focusable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      title: "AitherOS Top Bar",
      backgroundColor: "#07080B",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    topWin.setAlwaysOnTop(true, "floating");
    topWin.loadFile(resolveAwkitSurface("encasing-shell-topbar.html"));
    topWin.on("moved", () => { if (appBar.isSupported() && !pinPaused && layoutMode !== "zen") setTimeout(() => { void safePinAll(); }, 30); });
    topWin.on("closed", () => { topWin = null; });
    if (appBar.isSupported()) {
      const phys = toPhysicalRect(topWin, dipRect, disp);
      await appBar.registerWindow(topWin, { edge: ABE_TOP, ...phys });
      try { await appBar.refitWindows?.(); } catch { /* ignore */ }
    }
  }

  async function openWinStrip() {
    if (winStripWin && !winStripWin.isDestroyed()) { winStripWin.show(); return; }
    wireIpc();
    const disp = screen.getPrimaryDisplay();
    const reserveLeft = !autoHideLeft && !leftOverlay;
    const x = disp.bounds.x + (reserveLeft ? LEFT_WIDTH : 0);
    const y = disp.bounds.y + TOPBAR_HEIGHT;
    const w = Math.max(400, disp.bounds.width - (reserveLeft ? LEFT_WIDTH : 0));
    const dipRect = { x, y, width: w, height: WINSTRIP_HEIGHT };
    winStripWin = new BrowserWindow({
      ...dipRect,
      frame: false,
      resizable: false,
      movable: false,
      focusable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      title: "AitherOS Window Strip",
      backgroundColor: "#06080D",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    winStripWin.setAlwaysOnTop(true, "screen-saver");
    winStripWin.loadFile(resolveAwkitSurface("encasing-shell-winstrip.html"));
    winStripWin.on("moved", () => { if (appBar.isSupported() && !pinPaused && layoutMode !== "zen") setTimeout(() => { void safePinAll(); }, 30); });
    winStripWin.on("closed", () => { winStripWin = null; });
    if (appBar.isSupported()) {
      const phys = toPhysicalRect(winStripWin, dipRect, disp);
      await appBar.registerWindow(winStripWin, { edge: ABE_TOP, ...phys });
    }
  }

  async function closeTopBars() {
    if (winStripWin && !winStripWin.isDestroyed()) {
      await appBar.unregisterWindow(winStripWin);
      winStripWin.close();
      winStripWin = null;
    }
    if (topWin && !topWin.isDestroyed()) {
      await appBar.unregisterWindow(topWin);
      topWin.close();
      topWin = null;
    }
  }

  async function syncHyprShellMargins() {
    if (!hyprAdapter || typeof hyprAdapter.reserveShellMargins !== "function") return;
    if (!isUnifiedLinuxShellEnabled()) return;
    const topPx = (topWin && !topWin.isDestroyed() ? TOPBAR_HEIGHT : 0)
      + (winStripWin && !winStripWin.isDestroyed() ? WINSTRIP_HEIGHT : 0);
    const bottomPx = (hotbarWin && !hotbarWin.isDestroyed() ? HOTBAR_HEIGHT : 0);
    const leftPx = (leftWin && !leftWin.isDestroyed() && !autoHideLeft && !leftOverlay)
      ? (leftMinimized ? LEFT_MINI_WIDTH : LEFT_WIDTH)
      : 0;
    try {
      await hyprAdapter.reserveShellMargins({ top: topPx, bottom: bottomPx, left: leftPx, right: 0, physical: true });
    } catch { /* ignore */ }
  }

  async function openShellImpl({ withRight = false, withHotbar = true, withWinStrip = false } = {}) {
    if (linuxDelegate("awnix-shell-mode", ["on"])) { active = true; layoutMode = "command"; pinPaused = false; notifyState(); return getState(); }
    active = true;
    layoutMode = "command";
    pinPaused = false;
    preZenShellState = null;
    // AitherOS Action Bar / bottom hotbar is ON by default (opt-out via withHotbar: false);
    // open-window strip remains optional (Super+Space Launcher & Alt+Space Radial stay active).
    if (appBar.isSupported()) {
      try { await appBar.setTaskbarAutoHide(true); } catch { /* ignore */ }
    } else if (hyprAdapter && isUnifiedLinuxShellEnabled()) {
      try { await hyprAdapter.syncHyprWindowRules?.(); } catch { /* ignore */ }
    }
    await openTopBar();
    await new Promise((r) => setTimeout(r, 70));
    if (withHotbar) {
      await openHotbar({ dockBottom: true });
      await new Promise((r) => setTimeout(r, 70));
    }
    await openLeft({ reserveBottom: 0 });
    await new Promise((r) => setTimeout(r, 70));
    if (withWinStrip) {
      await openWinStrip();
    }
    if (withRight) await openRight("connect");
    if (appBar.isSupported()) {
      await new Promise((r) => setTimeout(r, 150));
      await appBar.refitWindows();
      schedulePinSettle();
    } else if (hyprAdapter && isUnifiedLinuxShellEnabled()) {
      await syncHyprShellMargins();
    }
    // Pre-warm installed Windows apps cache asynchronously so Super Launcher returns Steam/Discord/etc. in 0ms
    const appsWarmT = setTimeout(() => { void listInstalledApps(false); }, 1500);
    if (appsWarmT.unref) appsWarmT.unref();
    // Pre-warm hidden Radial Constellation & Stratagem Caller HUD so Alt+Space / Alt+Shift+Space open in <16ms
    const radialWarmT = setTimeout(() => { prewarmRadial(); prewarmStratagem(); }, 800);
    if (radialWarmT.unref) radialWarmT.unref();
    registerStratagemShortcuts();
    notifyState();
    return getState();
  }

  function openShell(opts = {}) {
    return runLayoutTransition(() => openShellImpl(opts));
  }

  async function closeShellImpl({ persist = true } = {}) {
    if (linuxDelegate("awnix-shell-mode", ["off"])) {
      active = false;
      layoutMode = "command";
      pinPaused = false;
      preZenShellState = null;
      if (persist) notifyState();
      return getState();
    }
    active = false;
    layoutMode = "command";
    pinPaused = false;
    preZenShellState = null;
    clearPinTimers();
    await closeTopBars();
    if (leftWin && !leftWin.isDestroyed()) {
      await appBar.unregisterWindow(leftWin);
      leftWin.close();
      leftWin = null;
    }
    await closeHotbar();
    await closeRight();
    if (appBar.isSupported()) {
      try { await appBar.setTaskbarAutoHide(false); } catch { /* ignore */ }
    } else if (hyprAdapter && isUnifiedLinuxShellEnabled()) {
      try { await hyprAdapter.clearShellMargins?.(); } catch { /* ignore */ }
    }
    if (persist) notifyState();
    return getState();
  }

  function closeShell(opts = {}) {
    return runLayoutTransition(() => closeShellImpl(opts));
  }

  async function enterZenModeImpl() {
    if (linuxDelegate("aither-desktop", ["set-layout", "zen"])) {
      layoutMode = "zen";
      active = true;
      pinPaused = true;
      clearPinTimers();
      notifyState();
      return getState();
    }
    if (layoutMode !== "zen" || !preZenShellState) {
      const anySideOrBottom = Boolean(
        (leftWin && !leftWin.isDestroyed())
        || (hotbarWin && !hotbarWin.isDestroyed())
        || (winStripWin && !winStripWin.isDestroyed())
        || (rightWin && !rightWin.isDestroyed()),
      );
      preZenShellState = {
        hadLeft: anySideOrBottom ? Boolean(leftWin && !leftWin.isDestroyed()) : true,
        hadHotbar: anySideOrBottom ? Boolean(hotbarWin && !hotbarWin.isDestroyed()) : true,
        hadWinStrip: Boolean(winStripWin && !winStripWin.isDestroyed()),
        hadRight: Boolean(rightWin && !rightWin.isDestroyed()),
        rightTab: "connect",
        autoHideLeft: Boolean(autoHideLeft),
        leftOverlay: Boolean(leftOverlay),
        autoHideRight: Boolean(autoHideRight),
      };
    }
    layoutMode = "zen";
    active = true;
    pinPaused = true;
    clearPinTimers();

    for (const w of [leftWin, hotbarWin, winStripWin, rightWin]) {
      if (w && !w.isDestroyed() && appBar.isSupported()) {
        try { await appBar.unregisterWindow(w); } catch { /* ignore */ }
      }
    }
    if (leftWin && !leftWin.isDestroyed()) {
      try { leftWin.hide?.(); } catch { /* ignore */ }
      try { leftWin.close(); } catch { /* ignore */ }
      leftWin = null;
    }
    if (hotbarWin && !hotbarWin.isDestroyed()) {
      try { hotbarWin.hide?.(); } catch { /* ignore */ }
      try { hotbarWin.close(); } catch { /* ignore */ }
      hotbarWin = null;
    }
    if (winStripWin && !winStripWin.isDestroyed()) {
      try { winStripWin.hide?.(); } catch { /* ignore */ }
      try { winStripWin.close(); } catch { /* ignore */ }
      winStripWin = null;
    }
    if (rightWin && !rightWin.isDestroyed()) {
      try { rightWin.hide?.(); } catch { /* ignore */ }
      try { rightWin.close(); } catch { /* ignore */ }
      rightWin = null;
      rightWinMode = "";
    }

    await openTopBar();
    if (appBar.isSupported()) {
      try { await appBar.setTaskbarAutoHide(false); } catch { /* ignore */ }
      try { await appBar.refitWindows?.(); } catch { /* ignore */ }
      // Windows Explorer updates SPI_GETWORKAREA asynchronously after ABM_REMOVE + taskbar unhide;
      // schedule follow-up refits so maximized windows expand cleanly full-bleed.
      for (const delayMs of [120, 380]) {
        const zenRefitTimer = setTimeout(() => {
          if (layoutMode === "zen" && appBar.isSupported()) {
            void appBar.refitWindows?.().catch(() => {});
          }
        }, delayMs);
        if (zenRefitTimer.unref) zenRefitTimer.unref();
      }
    } else if (hyprAdapter && isUnifiedLinuxShellEnabled()) {
      await syncHyprShellMargins();
    }
    notifyState();
    return getState();
  }

  async function exitZenModeImpl() {
    if (linuxDelegate("aither-desktop", ["set-layout", "command"])) {
      layoutMode = "command";
      active = true;
      pinPaused = false;
      notifyState();
      return getState();
    }
    const savedPre = preZenShellState;
    if (savedPre) {
      autoHideLeft = Boolean(savedPre.autoHideLeft);
      leftOverlay = Boolean(savedPre.leftOverlay);
      autoHideRight = Boolean(savedPre.autoHideRight);
    }
    layoutMode = "command";
    active = true;

    const wantHotbar = savedPre ? savedPre.hadHotbar !== false : true;
    const wantLeft = savedPre ? savedPre.hadLeft !== false : true;
    const wantWinStrip = savedPre ? savedPre.hadWinStrip !== false : true;
    const wantRight = Boolean(savedPre && savedPre.hadRight);

    try {
      if (appBar.isSupported()) {
        try { await appBar.setTaskbarAutoHide(wantHotbar); } catch { /* ignore */ }
      } else if (hyprAdapter && isUnifiedLinuxShellEnabled()) {
        try { await hyprAdapter.syncHyprWindowRules?.(); } catch { /* ignore */ }
      }

      await openTopBar();
      if (wantHotbar) await openHotbar({ dockBottom: true });
      if (wantLeft) await openLeft({ reserveBottom: 0 });
      if (wantWinStrip) await openWinStrip();
      if (wantRight) await openRight(savedPre?.rightTab || "connect");
      if (wantLeft && autoHideLeft) await setAutoHideLeft(true);
      if (wantRight && autoHideRight) await setAutoHideRight(true);
    } finally {
      preZenShellState = null;
      pinPaused = false;
    }
    if (appBar.isSupported()) {
      try { await appBar.refitWindows?.(); } catch { /* ignore */ }
      for (const delayMs of [150, 420]) {
        const cmdRefitTimer = setTimeout(() => {
          if (layoutMode === "command" && active && appBar.isSupported()) {
            void appBar.refitWindows?.().catch(() => {});
          }
        }, delayMs);
        if (cmdRefitTimer.unref) cmdRefitTimer.unref();
      }
      schedulePinSettle();
    } else if (hyprAdapter && isUnifiedLinuxShellEnabled()) {
      await syncHyprShellMargins();
    }
    notifyState();
    return getState();
  }

  async function setLayoutImpl(mode) {
    const norm = normalizeLayoutMode(mode);
    if (norm === "zen") return enterZenModeImpl();
    if (norm === "command") return exitZenModeImpl();
    return getState();
  }

  function setLayout(mode) {
    return runLayoutTransition(() => setLayoutImpl(mode));
  }

  function toggleZen() {
    return runLayoutTransition(() => setLayoutImpl(layoutMode === "zen" ? "command" : "zen"));
  }

  function ensureHoverWatcher() {
    if (hoverTimer || !screen) return;
    hoverTimer = setInterval(() => {
      if (!autoHideLeft && !autoHideRight) return;
      let pt;
      try { pt = screen.getCursorScreenPoint(); } catch { return; }
      const disp = screen.getPrimaryDisplay();
      const b = disp.bounds;
      const now = Date.now();
      if (autoHideLeft && leftWin && !leftWin.isDestroyed()) {
        const band = railVerticalBand(disp);
        const inVertBand = pt.y >= band.top && pt.y <= band.top + band.height;
        const onLeftEdge = pt.x <= b.x + 6 && inVertBand;
        const insideLeft = pt.x >= b.x && pt.x <= b.x + LEFT_WIDTH + 18 && inVertBand;
        if (onLeftEdge) {
          leftHideAt = 0;
          if (!leftHovered || !leftWin.isVisible()) {
            leftHovered = true;
            leftWin.setBounds({ x: b.x, y: band.top, width: LEFT_WIDTH, height: band.height });
            leftWin.setAlwaysOnTop(true, "screen-saver");
            leftWin.webContents.send("aither-shell:tab", "__left_max");
            leftWin.showInactive?.();
            if (!leftWin.isVisible()) leftWin.show();
          }
        } else if ((leftHovered || leftWin.isVisible()) && !insideLeft) {
          if (!leftHideAt) leftHideAt = now + 280;
          if (now >= leftHideAt) {
            leftHovered = false;
            leftHideAt = 0;
            leftWin.hide();
          }
        } else {
          leftHideAt = 0;
        }
      }
      if (autoHideRight && rightWin && !rightWin.isDestroyed()) {
        const band = railVerticalBand(disp);
        const topY = b.y + TOPBAR_HEIGHT + WINSTRIP_HEIGHT;
        const height = Math.max(400, (band.top + band.height) - topY);
        const rightEdge = b.x + b.width;
        const insideRight = pt.x >= rightEdge - RIGHT_WIDTH - 18 && pt.x <= rightEdge && pt.y >= topY && pt.y <= topY + height;
        if (pt.x >= rightEdge - 6 && pt.y >= topY && pt.y <= topY + height) {
          rightHideAt = 0;
          if (!rightHovered || !rightWin.isVisible()) {
            rightHovered = true;
            rightWin.setBounds({ x: rightEdge - RIGHT_WIDTH, y: topY, width: RIGHT_WIDTH, height });
            rightWin.setAlwaysOnTop(true, "screen-saver");
            rightWin.webContents.send("aither-shell:tab", "__right_max");
            rightWin.showInactive?.();
            if (!rightWin.isVisible()) rightWin.show();
          }
        } else if ((rightHovered || rightWin.isVisible()) && !insideRight) {
          if (!rightHideAt) rightHideAt = now + 280;
          if (now >= rightHideAt) {
            rightHovered = false;
            rightHideAt = 0;
            rightWin.hide();
          }
        } else {
          rightHideAt = 0;
        }
      }
    }, 110);
    if (hoverTimer.unref) hoverTimer.unref();
  }

  async function setAutoHideLeft(enabled) {
    autoHideLeft = Boolean(enabled);
    leftHovered = false;
    leftHideAt = 0;
    if (leftWin && !leftWin.isDestroyed()) {
      const disp = screen.getPrimaryDisplay();
      const band = railVerticalBand(disp);
      if (autoHideLeft) {
        if (appBar.isSupported()) {
          await appBar.unregisterWindow(leftWin);
          await appBar.refitWindows();
        } else {
          await syncHyprShellMargins();
        }
        leftWin.hide();
        if (winStripWin && !winStripWin.isDestroyed()) {
          const sr = { x: disp.bounds.x, y: disp.bounds.y + TOPBAR_HEIGHT, width: disp.bounds.width, height: WINSTRIP_HEIGHT };
          winStripWin.setBounds(sr);
          if (appBar.isSupported()) {
            await appBar.unregisterWindow(winStripWin);
            await appBar.registerWindow(winStripWin, { edge: ABE_TOP, ...toPhysicalRect(winStripWin, sr, disp) });
            await appBar.refitWindows();
          }
        }
        ensureHoverWatcher();
      } else {
        const dipRect = { x: disp.bounds.x, y: band.top, width: LEFT_WIDTH, height: band.height };
        leftWin.setBounds(dipRect);
        leftWin.webContents.send("aither-shell:tab", "__left_max");
        leftWin.show();
        if (leftOverlay) {
          leftWin.setAlwaysOnTop(true, "screen-saver");
          if (appBar.isSupported()) {
            await appBar.unregisterWindow(leftWin);
            await appBar.refitWindows();
          } else {
            await syncHyprShellMargins();
          }
        } else if (appBar.isSupported()) {
          const phys = toPhysicalRect(leftWin, dipRect, disp);
          await appBar.registerWindow(leftWin, { edge: ABE_LEFT, ...phys });
          if (winStripWin && !winStripWin.isDestroyed()) {
            const sr = { x: disp.bounds.x + LEFT_WIDTH, y: disp.bounds.y + TOPBAR_HEIGHT, width: disp.bounds.width - LEFT_WIDTH, height: WINSTRIP_HEIGHT };
            await appBar.unregisterWindow(winStripWin);
            await appBar.registerWindow(winStripWin, { edge: ABE_TOP, ...toPhysicalRect(winStripWin, sr, disp) });
          }
          await appBar.refitWindows();
          schedulePinSettle();
        } else {
          if (winStripWin && !winStripWin.isDestroyed()) {
            winStripWin.setBounds({ x: disp.bounds.x + LEFT_WIDTH, y: disp.bounds.y + TOPBAR_HEIGHT, width: disp.bounds.width - LEFT_WIDTH, height: WINSTRIP_HEIGHT });
          }
          await syncHyprShellMargins();
        }
      }
    }
    notifyState();
    return getState();
  }

  async function toggleAutoHideLeft() {
    return setAutoHideLeft(!autoHideLeft);
  }

  async function setLeftOverlay(enabled) {
    leftOverlay = Boolean(enabled);
    if (leftWin && !leftWin.isDestroyed() && !autoHideLeft) {
      const disp = screen.getPrimaryDisplay();
      const band = railVerticalBand(disp);
      if (leftOverlay) {
        if (appBar.isSupported()) {
          await appBar.unregisterWindow(leftWin);
        }
        leftWin.setAlwaysOnTop(true, "screen-saver");
        leftWin.show();
        if (winStripWin && !winStripWin.isDestroyed()) {
          const sr = { x: disp.bounds.x, y: disp.bounds.y + TOPBAR_HEIGHT, width: disp.bounds.width, height: WINSTRIP_HEIGHT };
          winStripWin.setBounds(sr);
          if (appBar.isSupported()) {
            await appBar.unregisterWindow(winStripWin);
            await appBar.registerWindow(winStripWin, { edge: ABE_TOP, ...toPhysicalRect(winStripWin, sr, disp) });
          }
        }
        if (appBar.isSupported()) await appBar.refitWindows();
        else await syncHyprShellMargins();
      } else {
        const dipRect = { x: disp.bounds.x, y: band.top, width: LEFT_WIDTH, height: band.height };
        leftWin.setBounds(dipRect);
        leftWin.webContents.send("aither-shell:tab", "__left_max");
        leftWin.show();
        if (appBar.isSupported()) {
          const phys = toPhysicalRect(leftWin, dipRect, disp);
          await appBar.registerWindow(leftWin, { edge: ABE_LEFT, ...phys });
          if (winStripWin && !winStripWin.isDestroyed()) {
            const sr = { x: disp.bounds.x + LEFT_WIDTH, y: disp.bounds.y + TOPBAR_HEIGHT, width: disp.bounds.width - LEFT_WIDTH, height: WINSTRIP_HEIGHT };
            await appBar.unregisterWindow(winStripWin);
            await appBar.registerWindow(winStripWin, { edge: ABE_TOP, ...toPhysicalRect(winStripWin, sr, disp) });
          }
          await appBar.refitWindows();
          schedulePinSettle();
        } else {
          if (winStripWin && !winStripWin.isDestroyed()) {
            winStripWin.setBounds({ x: disp.bounds.x + LEFT_WIDTH, y: disp.bounds.y + TOPBAR_HEIGHT, width: disp.bounds.width - LEFT_WIDTH, height: WINSTRIP_HEIGHT });
          }
          await syncHyprShellMargins();
        }
      }
    }
    notifyState();
    return getState();
  }

  async function toggleLeftOverlay() {
    return setLeftOverlay(!leftOverlay);
  }

  async function setAutoHideRight(enabled) {
    autoHideRight = Boolean(enabled);
    rightHovered = false;
    rightHideAt = 0;
    if (rightWin && !rightWin.isDestroyed()) {
      const disp = screen.getPrimaryDisplay();
      const band = railVerticalBand(disp);
      const topY = disp.bounds.y + TOPBAR_HEIGHT + WINSTRIP_HEIGHT;
      const height = Math.max(400, (band.top + band.height) - topY);
      const rightEdge = disp.bounds.x + disp.bounds.width;
      if (autoHideRight) {
        if (appBar.isSupported()) {
          await appBar.unregisterWindow(rightWin);
          await appBar.refitWindows();
        }
        rightWin.hide();
        ensureHoverWatcher();
      } else {
        const dipRect = { x: rightEdge - RIGHT_WIDTH, y: topY, width: RIGHT_WIDTH, height };
        rightWin.setBounds(dipRect);
        rightWin.webContents.send("aither-shell:tab", "__right_max");
        rightWin.show();
        if (appBar.isSupported()) {
          const phys = toPhysicalRect(rightWin, dipRect, disp);
          await appBar.registerWindow(rightWin, { edge: ABE_RIGHT, ...phys });
          await appBar.refitWindows();
          schedulePinSettle();
        }
      }
    }
    notifyState();
    return getState();
  }

  async function toggleAutoHideRight() {
    return setAutoHideRight(!autoHideRight);
  }

  function restoreSavedState() {
    return runLayoutTransition(async () => {
      const unifiedLinux = platform === "linux" && isUnifiedLinuxShellEnabled();
      if (platform === "linux") startThemeWatcher();
      if (platform !== "win32" && !unifiedLinux) return getState();
      const hasSavedFile = fs.existsSync(statePath);
      const saved = loadSavedShellState();
      autoHideLeft = Boolean(saved.autoHideLeft);
      leftOverlay = Boolean(saved.leftOverlay);
      autoHideRight = Boolean(saved.autoHideRight);
      const diskDesk = readJsonObjSafe(path.join(homeDir, ".config", "awnix", "desktop.json")) || {};
      uiShell = normalizeUiShell(saved.ui_shell || saved.uiShell || diskDesk.ui_shell);
      const savedLayout = normalizeLayoutMode(saved.layout_mode || saved.layoutMode) || "command";
      const shouldOpenShell = hasSavedFile ? Boolean(saved.active) : unifiedLinux;
      if (process.env.AITHER_TEST_OFFLINE !== "1" && !process.env.NODE_TEST_CONTEXT) {
        setTimeout(() => { void syncCloudShellPrefs(null, { applyLayout: true }); }, 2500).unref?.();
      }
      if (savedLayout === "zen" && shouldOpenShell) {
        preZenShellState = (saved.preZen && typeof saved.preZen === "object") ? saved.preZen : null;
        await enterZenModeImpl();
        return getState();
      }
      layoutMode = "command";
      pinPaused = false;
      if (shouldOpenShell) {
        await openShellImpl({
          withRight: Boolean(saved.rightOpen),
          withHotbar: saved.hotbarOpen !== false,
          withWinStrip: Boolean(saved.winStripOpen),
        });
        if (autoHideLeft) await setAutoHideLeft(true);
        if (autoHideRight && saved.rightOpen) await setAutoHideRight(true);
      } else if (saved.hotbarOpen) {
        await openHotbar({ dockBottom: true });
        await syncHyprShellMargins();
        notifyState();
      }
      return getState();
    });
  }

  function toggleShell() {
    return runLayoutTransition(async () => {
      if (linuxDelegate("awnix-shell-mode", ["toggle"])) { active = !active; notifyState(); return getState(); }
      if (active || (leftWin && !leftWin.isDestroyed()) || (topWin && !topWin.isDestroyed())) {
        const st = await closeShellImpl();
        try {
          showOsd("AitherOS Shell hidden", 2800, {
            sub: "Ctrl+Alt+Shift+A to restore",
            source: "encasing-shell",
          });
        } catch { /* ignore */ }
        return st;
      }
      return openShellImpl();
    });
  }

  async function toggleRight(tab = "connect") {
    if (linuxDelegate("awnix-shell-mode", ["copilot"])) return;
    if (rightWin && !rightWin.isDestroyed()) await closeRight();
    else await openRight(tab);
  }

  function closeRadial() {
    if (radialWin && !radialWin.isDestroyed()) {
      radialWin.hide();
    }
  }

  function ensureRadialWindow(b) {
    const boundsKey = `${b.x},${b.y},${b.width},${b.height}`;
    if (!radialWin || radialWin.isDestroyed()) {
      radialWin = new BrowserWindow({
        x: b.x,
        y: b.y,
        width: b.width,
        height: b.height,
        show: false,
        transparent: true,
        frame: false,
        resizable: false,
        movable: false,
        skipTaskbar: true,
        alwaysOnTop: true,
        hasShadow: false,
        focusable: true,
        title: "Aither Radial Constellation",
        backgroundColor: "#00000000",
        webPreferences: {
          preload: path.join(__dirname, "radial-constellation-preload.cjs"),
          contextIsolation: true,
          nodeIntegration: false,
        },
      });
      lastRadialBoundsKey = boundsKey;
      radialWin.setAlwaysOnTop(true, "screen-saver");
      radialWin.loadFile(resolveAwkitSurface("radial-constellation.html"));
      radialWin.on("blur", () => {
        if (Date.now() - lastRadialShowAt < 180) return;
        if (radialWin && !radialWin.isDestroyed() && radialWin.isVisible()) {
          radialWin.hide();
        }
      });
      radialWin.on("closed", () => {
        radialWin = null;
        lastRadialBoundsKey = "";
      });
    } else if (boundsKey !== lastRadialBoundsKey) {
      radialWin.setBounds(b);
      lastRadialBoundsKey = boundsKey;
    }
    return radialWin;
  }

  function refreshRadialTelemetryAsync() {
    if (Date.now() - lastGpuAt < 5000 && lastGpuLabel) return;
    if (gpuRefreshPending) return;
    gpuRefreshPending = Promise.resolve()
      .then(() => telemetryReader())
      .then((telem) => {
        if (!telem) return;
        const label = telem.vramTot
          ? `${telem.gpuName || "GPU"} ${telem.vramUsed}/${telem.vramTot}M · ${telem.gpuUtil}%`
          : "";
        lastGpuLabel = label;
        lastGpuAt = Date.now();
        if (radialWin && !radialWin.isDestroyed() && radialWin.isVisible()) {
          radialWin.webContents.send("aither-radial:state", {
            telemetryOnly: true,
            gpuLabel: lastGpuLabel,
          });
        }
      })
      .catch(() => { /* non-fatal */ })
      .finally(() => { gpuRefreshPending = null; });
  }

  function prewarmRadial() {
    if ((platform === "linux" && !isUnifiedLinuxShellEnabled()) || !BrowserWindow || !screen) return;
    try {
      wireIpc();
      const disp = screen.getPrimaryDisplay();
      if (disp && disp.bounds) ensureRadialWindow(disp.bounds);
      refreshRadialTelemetryAsync();
    } catch { /* ignore */ }
  }

  function toggleRadial(initialTier = -1) {
    if (linuxDelegate("awnix-radial", [])) return;
    wireIpc();
    if (radialWin && !radialWin.isDestroyed() && radialWin.isVisible()) {
      radialWin.hide();
      return;
    }
    const cursor = screen.getCursorScreenPoint();
    const disp = screen.getDisplayNearestPoint(cursor);
    const b = disp.bounds;
    const cursorX = Math.round(cursor.x - b.x);
    const cursorY = Math.round(cursor.y - b.y);
    ensureRadialWindow(b);

    const sendState = () => {
      radialWin?.webContents.send("aither-radial:state", {
        shellActive: active || Boolean(leftWin && !leftWin.isDestroyed()),
        gpuLabel: lastGpuLabel,
        initialTier,
        cursorX,
        cursorY,
      });
    };
    if (radialWin.webContents.isLoading?.()) radialWin.webContents.once("did-finish-load", sendState);
    else sendState();
    lastRadialShowAt = Date.now();
    radialWin.show();
    radialWin.focus();
    refreshRadialTelemetryAsync();
  }

  async function toggleMinimizeLeft() {
    if (!leftWin || leftWin.isDestroyed()) return;
    leftMinimized = !leftMinimized;
    const w = leftMinimized ? LEFT_MINI_WIDTH : LEFT_WIDTH;
    const disp = screen.getPrimaryDisplay();
    const band = railVerticalBand(disp);
    const dipRect = { x: disp.bounds.x, y: band.top, width: w, height: band.height };
    leftWin.setBounds(dipRect);
    leftWin.webContents.send("aither-shell:tab", leftMinimized ? "__left_min" : "__left_max");
    if (appBar.isSupported()) {
      const phys = toPhysicalRect(leftWin, dipRect, disp);
      await appBar.registerWindow(leftWin, { edge: ABE_LEFT, ...phys });
      await appBar.refitWindows();
    } else {
      await syncHyprShellMargins();
    }
  }

  async function closeHotbar() {
    if (hotbarWin && !hotbarWin.isDestroyed()) {
      await appBar.unregisterWindow(hotbarWin);
      hotbarWin.close();
      hotbarWin = null;
    }
  }

  async function openHotbar({ dockBottom = true } = {}) {
    wireIpc();
    if (hotbarWin && !hotbarWin.isDestroyed()) {
      hotbarWin.show();
      return;
    }
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea || disp.bounds;
    const isUnifiedLinux = platform === "linux" && isUnifiedLinuxShellEnabled();
    const docked = Boolean(dockBottom && (appBar.isSupported() || isUnifiedLinux));
    const w = docked ? disp.bounds.width : Math.min(HOTBAR_WIDTH, Math.max(460, wa.width - 40));
    const x = docked ? disp.bounds.x : wa.x + Math.round((wa.width - w) / 2);
    const y = docked ? ((isUnifiedLinux ? (disp.bounds.y + disp.bounds.height) : (wa.y + wa.height)) - HOTBAR_HEIGHT) : (wa.y + wa.height - HOTBAR_HEIGHT - 8);
    const dipRect = { x, y, width: w, height: HOTBAR_HEIGHT };
    hotbarWin = new BrowserWindow({
      ...dipRect,
      frame: false,
      transparent: !docked,
      resizable: true,
      minHeight: HOTBAR_HEIGHT,
      movable: !docked,
      focusable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      hasShadow: false,
      title: "AitherOS 2D MMO Hotbar",
      backgroundColor: docked ? "#07080B" : "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    hotbarWin.setAlwaysOnTop(true, "screen-saver");
    hotbarWin.loadFile(resolveAwkitSurface("encasing-shell-hotbar.html"));
    hotbarWin.on("moved", () => { if (appBar.isSupported() && docked && !pinPaused && layoutMode !== "zen") setTimeout(() => { void safePinAll(); }, 30); });
    hotbarWin.on("closed", () => { hotbarWin = null; });
    if (docked && appBar.isSupported()) {
      const phys = toPhysicalRect(hotbarWin, dipRect, disp);
      await appBar.registerWindow(hotbarWin, { edge: ABE_BOTTOM, ...phys });
      schedulePinSettle();
    } else if (isUnifiedLinux) {
      await syncHyprShellMargins();
    }
  }

  async function toggleHotbar() {
    wireIpc();
    if (hotbarWin && !hotbarWin.isDestroyed()) {
      await closeHotbar();
      notifyState();
      return;
    }
    await openHotbar({ dockBottom: true });
    notifyState();
  }

  async function openHotbarOnLayer(layerName = "input") {
    if (!hotbarWin || hotbarWin.isDestroyed()) {
      await toggleHotbar();
    }
    const send = () => {
      try { hotbarWin?.webContents.send("aither-shell:hotbar-layer", layerName); } catch { /* ignore */ }
    };
    if (hotbarWin?.webContents.isLoading()) hotbarWin.webContents.once("did-finish-load", send);
    else send();
  }

  function closeDictate() {
    if (dictateWin && !dictateWin.isDestroyed()) {
      dictateWin.close();
      dictateWin = null;
    }
  }

  async function openDictate(mode = "once") {
    let effectiveMode = String(mode || "once");
    if (effectiveMode === "once" && !(dictateWin && !dictateWin.isDestroyed())) {
      try {
        const hc = readHearthConsentState({ homeDir });
        if (hc.continuous_voice && !hc.child_restricted) effectiveMode = "continuous";
      } catch { /* ignore */ }
    }
    if (linuxDelegate("awnix-dictate", [effectiveMode === "continuous" ? "continuous" : "toggle"])) return;
    wireIpc();
    if (dictateWin && !dictateWin.isDestroyed()) {
      if (effectiveMode === "once") {
        closeDictate();
        return;
      }
      dictateWin.webContents.send("aither-shell:dictate-mode", effectiveMode);
      return;
    }
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea;
    const w = Math.min(DICTATE_WIDTH, Math.max(360, wa.width - 40));
    const x = wa.x + Math.round((wa.width - w) / 2);
    const y = wa.y + 18; // Top-center: NEVER overlaps bottom hotbar or chat input!
    dictateWin = new BrowserWindow({
      x,
      y,
      width: w,
      height: DICTATE_HEIGHT,
      frame: false,
      transparent: true,
      resizable: false,
      movable: true,
      focusable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      hasShadow: false,
      title: "AitherOS Voice Dictation",
      backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
        backgroundThrottling: true,
      },
    });
    bgHibernation.attachWindowHibernation(dictateWin, { allowUnthrottledVisible: true });
    dictateWin.setAlwaysOnTop(true, "screen-saver");
    dictateWin.loadFile(path.join(__dirname, "encasing-shell-dictate.html"), {
      query: { mode: effectiveMode },
    });
    dictateWin.on("closed", () => { dictateWin = null; });
  }

  async function toggleQwerty() {
    if (linuxDelegate("awnix-touch-keys", ["full"])) return;
    wireIpc();
    closeMissionControl();
    closeWorkspaceMenu();
    for (const entry of Array.from(appWindows.values())) {
      try { if (entry?.win && !entry.win.isDestroyed()) entry.win.close(); } catch { /* ignore */ }
    }
    appWindows.clear();
    if (qwertyWin && !qwertyWin.isDestroyed()) {
      qwertyWin.close();
      qwertyWin = null;
      return;
    }
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea;
    const w = Math.min(QWERTY_WIDTH, Math.max(540, wa.width - 40));
    const x = wa.x + Math.round((wa.width - w) / 2);
    const y = wa.y + wa.height - HOTBAR_HEIGHT - QWERTY_HEIGHT - 16;
    qwertyWin = new BrowserWindow({
      x,
      y,
      width: w,
      height: QWERTY_HEIGHT,
      frame: false,
      transparent: true,
      resizable: false,
      movable: true,
      focusable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      hasShadow: false,
      title: "AitherOS Touch Keyboard",
      backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    qwertyWin.setAlwaysOnTop(true, "screen-saver");
    qwertyWin.loadFile(path.join(__dirname, "encasing-shell-qwerty.html"));
    qwertyWin.on("closed", () => { qwertyWin = null; });
  }

  let bubbleAutoCloseTimer = null;

  function clearBubbleAutoClose() {
    if (bubbleAutoCloseTimer) {
      clearTimeout(bubbleAutoCloseTimer);
      bubbleAutoCloseTimer = null;
    }
  }

  function clearBubbleReconcile() {
    if (bubbleReconcileTimer) {
      clearInterval(bubbleReconcileTimer);
      bubbleReconcileTimer = null;
    }
  }

  function closeOsd() {
    if (osdTimer) {
      clearTimeout(osdTimer);
      osdTimer = null;
    }
    if (osdWin && !osdWin.isDestroyed()) {
      osdWin.close();
      osdWin = null;
    }
  }

  function isEphemeralOsdMeta(text, durationMs = 0, meta = {}) {
    const m = meta && typeof meta === "object" ? meta : {};
    const src = String(m.source || "").trim().toLowerCase();
    const kind = String(m.kind || m.surface || "").trim().toLowerCase();
    if (kind === "osd" || src === "input-gesture" || src === "osd") return true;
    const hasCard = Boolean(String(m.cardId || m.card_id || "").trim());
    const hasOpts = Array.isArray(m.options) && m.options.length > 0;
    const hasFacts = Array.isArray(m.facts) && m.facts.length > 0;
    if (hasCard || hasOpts || hasFacts || kind === "decision_card" || m.interactive === true || m.persistent === true) {
      return false;
    }
    if (m.persistent === false && Number(durationMs) > 0 && Number(durationMs) <= 4500 && !String(text || "").includes("?")) {
      if (["fleet-power", "read-aloud", "encasing-shell", "shell-toggle"].includes(src)) return true;
    }
    return false;
  }

  function showOsd(text, durationMs = 1600, meta = {}) {
    const cleanText = String(typeof text === "string" ? text : (text?.text || "")).trim();
    if (!cleanText || !BrowserWindow || !screen) return { ok: false };
    const m = meta && typeof meta === "object" ? meta : {};
    const ms = Math.max(900, Math.min(4500, Number(durationMs) || 1600));
    const sub = String(m.sub || "").trim();
    const payload = {
      text: cleanText,
      sub,
      durationMs: ms,
      tone: String(m.tone || m.priority || "").trim(),
      source: String(m.source || "osd").trim(),
    };
    const estWidth = Math.max(220, Math.min(480, Math.round((cleanText.length + sub.length) * 8 + 68)));
    const estHeight = 42;
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea || disp.bounds;
    const x = Math.round(wa.x + (wa.width - estWidth) / 2);
    const y = Math.max(wa.y + 10, disp.bounds.y + TOPBAR_HEIGHT + 10);

    if (osdTimer) {
      clearTimeout(osdTimer);
      osdTimer = null;
    }
    const armHide = () => {
      osdTimer = setTimeout(() => {
        osdTimer = null;
        if (osdWin && !osdWin.isDestroyed()) {
          osdWin.close();
          osdWin = null;
        }
      }, ms);
      if (osdTimer.unref) osdTimer.unref();
    };

    if (osdWin && !osdWin.isDestroyed()) {
      try { osdWin.setBounds({ x, y, width: estWidth, height: estHeight }, false); } catch { /* ignore */ }
      osdWin.showInactive?.();
      osdWin.webContents.send("aither-shell:osd", payload);
      armHide();
      return { ok: true, surface: "osd" };
    }

    osdWin = new BrowserWindow({
      x,
      y,
      width: estWidth,
      height: estHeight,
      show: false,
      frame: false,
      transparent: true,
      resizable: false,
      movable: false,
      focusable: false,
      skipTaskbar: true,
      alwaysOnTop: true,
      hasShadow: false,
      title: "AitherOS HUD",
      backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    osdWin.setAlwaysOnTop?.(true, "screen-saver");
    osdWin.setIgnoreMouseEvents?.(true);
    osdWin.webContents.once("did-finish-load", () => {
      if (!osdWin || osdWin.isDestroyed()) return;
      osdWin.webContents.send("aither-shell:osd", payload);
      osdWin.showInactive?.();
      armHide();
    });
    osdWin.loadFile(resolveAwkitSurface("encasing-shell-osd.html"));
    osdWin.on("closed", () => {
      if (osdTimer) { clearTimeout(osdTimer); osdTimer = null; }
      osdWin = null;
    });
    return { ok: true, surface: "osd" };
  }

  function resizeBubbleWindow(dims = {}) {
    if (!bubbleWin || bubbleWin.isDestroyed() || !screen) return;
    try {
      const b = bubbleWin.getBounds();
      const disp = (typeof screen.getDisplayMatching === "function" ? screen.getDisplayMatching(b) : null) || screen.getPrimaryDisplay();
      const wa = disp.workArea || disp.bounds;
      const maxW = Math.min(600, Math.max(440, Math.floor(wa.width * 0.46)));
      const maxH = Math.max(460, Math.floor(wa.height * 0.80));
      const reqW = Number(dims?.width);
      const reqH = Number(dims?.height);
      const targetW = Number.isFinite(reqW) && reqW > 0
        ? Math.round(Math.min(maxW, Math.max(420, reqW)))
        : b.width;
      const targetH = Number.isFinite(reqH) && reqH > 0
        ? Math.round(Math.min(maxH, Math.max(BUBBLE_HEIGHT, reqH)))
        : b.height;
      const rightEdge = Math.min(wa.x + wa.width - 16, b.x + b.width);
      const newX = Math.round(Math.max(wa.x + 12, rightEdge - targetW));
      const newY = Math.round(Math.max(wa.y + 12, Math.min(b.y, wa.y + wa.height - targetH - 12)));
      if (
        Math.abs(targetW - b.width) >= 4
        || Math.abs(targetH - b.height) >= 4
        || Math.abs(newX - b.x) >= 4
        || Math.abs(newY - b.y) >= 4
      ) {
        bubbleWin.setBounds({ x: newX, y: newY, width: targetW, height: targetH }, false);
      }
    } catch { /* ignore */ }
  }

  function closeBubble() {
    clearBubbleAutoClose();
    clearBubbleReconcile();
    bubbleCardId = "";
    bubbleCardShownAt = 0;
    bubbleCardMisses = 0;
    bubblePersistent = false;
    if (bubbleWin && !bubbleWin.isDestroyed()) {
      bubbleWin.close();
      bubbleWin = null;
    }
  }

  function closeBubbleIfUnpinned() {
    if (!bubbleWin || bubbleWin.isDestroyed()) return false;
    if (bubblePersistent || bubbleCardId) return false;
    closeBubble();
    return true;
  }

  function reconcileBubbleWithInbox(items, { now = Date.now(), requiredMisses = 2, graceMs = 3000 } = {}) {
    if (!bubbleWin || bubbleWin.isDestroyed() || !bubbleCardId) {
      bubbleCardMisses = 0;
      return false;
    }
    if (!Array.isArray(items)) return false;
    if (bubbleCardShownAt && (now - bubbleCardShownAt) < graceMs) return false;
    const stillOpen = items.some((c) => c && String(c.id || c.cardId || "").trim() === bubbleCardId);
    if (stillOpen) {
      bubbleCardMisses = 0;
      return false;
    }
    bubbleCardMisses += 1;
    if (bubbleCardMisses < Math.max(1, Number(requiredMisses) || 2)) return false;
    const resolvedId = bubbleCardId;
    bubbleCardId = "";
    bubbleCardMisses = 0;
    bubblePersistent = false;
    clearBubbleReconcile();
    try {
      bubbleWin.webContents.send("aither-shell:bubble-resolved", {
        cardId: resolvedId,
        reason: "Answered on another device",
      });
    } catch { /* ignore */ }
    clearBubbleAutoClose();
    bubbleAutoCloseTimer = setTimeout(() => {
      bubbleAutoCloseTimer = null;
      if (bubbleWin && !bubbleWin.isDestroyed()) closeBubble();
    }, 1500);
    if (bubbleAutoCloseTimer.unref) bubbleAutoCloseTimer.unref();
    return true;
  }

  function ensureBubbleReconcileLoop() {
    clearBubbleReconcile();
    if (!bubbleCardId || typeof getNeedsYou !== "function") return;
    bubbleReconcileTimer = setInterval(() => {
      if (!bubbleWin || bubbleWin.isDestroyed() || !bubbleCardId) {
        clearBubbleReconcile();
        return;
      }
      try {
        const items = getNeedsYou();
        if (Array.isArray(items)) reconcileBubbleWithInbox(items);
      } catch { /* ignore */ }
    }, 6000);
    if (bubbleReconcileTimer.unref) bubbleReconcileTimer.unref();
  }

  function showBubble(text, durationMs = 0, meta = {}) {
    const rawText = typeof text === "string" ? text : (text && typeof text === "object" ? String(text.text || "") : "");
    const cleanText = rawText.trim();
    if (!cleanText || !BrowserWindow || !screen) return;
    const m = meta && typeof meta === "object" ? meta : (text && typeof text === "object" ? text : {});
    if (isEphemeralOsdMeta(cleanText, durationMs, m)) {
      return showOsd(cleanText, durationMs || 1600, m);
    }
    // On awnix Linux Hyprland (real Electron runtime), native GTK4 LayerShell `awnix-fairy-voice`
    // owns interactive fairy action cards. Opening a second XWayland "Aither Fairy Action Card"
    // stacks directly underneath Layer 3 (`awnix-fairy-bubble`), swallowing clicks and duplicating cards.
    const nativeFairyBubbleActive = (
      process.platform === "linux"
      && Boolean(process.env.HYPRLAND_INSTANCE_SIGNATURE)
      && process.env.AWNIX_NATIVE_FAIRY_BUBBLE !== "0"
      && (Boolean(process.versions && process.versions.electron) || process.env.AWNIX_NATIVE_FAIRY_BUBBLE === "1")
    );
    if (nativeFairyBubbleActive && m.forceElectronBubble !== true) {
      wireIpc();
      try { closeBubble(); } catch { /* ignore */ }
      return { ok: true, delegated: "awnix-fairy-voice", cardId: String(m.cardId || m.card_id || "").trim() };
    }
    const options = Array.isArray(m.options) ? m.options.slice(0, 6) : [];
    const facts = Array.isArray(m.facts) ? m.facts.slice(0, 8) : [];
    const links = Array.isArray(m.links) ? m.links.slice(0, 4) : [];
    const cardId = String(m.cardId || m.card_id || "").trim();
    const now = Date.now();
    pruneSnoozedCards(now);
    if (cardId && m.force !== true && snoozedCards.has(cardId) && snoozedCards.get(cardId) > now) {
      return { ok: true, snoozed: true, cardId };
    }
    if (typeof onBeforeShowBubble === "function") {
      try { onBeforeShowBubble({ cardId, source: m.source || "" }); } catch { /* ignore */ }
    }
    wireIpc();
    clearBubbleAutoClose();
    const txt = cleanText;
    const persistent = m.persistent !== undefined
      ? Boolean(m.persistent)
      : Boolean(cardId || options.length > 0 || m.kind === "decision_card" || txt.includes("?"));
    bubbleCardId = cardId;
    bubbleCardShownAt = now;
    bubbleCardMisses = 0;
    bubblePersistent = persistent;
    const portraitDataUrl = String(m.portraitDataUrl || m.portrait || "").trim() || findAvatarPortraitDataUrl(rootDir);
    const priority = String(m.priority || (cardId ? "high" : "normal")).trim().toLowerCase();
    const importance = m.importance !== undefined ? m.importance : (cardId ? "high" : "normal");
    const category = String(m.category || m.kind || (cardId ? "decision" : "notice")).trim();
    const threadUrl = String(m.threadUrl || m.thread_url || (links[0]?.url || "")).trim();
    const voice = String(m.voice || voiceSynth.DEFAULT_VOICE || "chatterbox:aither").trim();
    const payload = {
      text: txt,
      durationMs: Number(durationMs) || 0,
      agent: String(m.agent || "aither").trim().toLowerCase() || "aither",
      source: String(m.source || (cardId ? "decision-card" : "awdesk")).trim(),
      category,
      priority,
      importance,
      host: String(m.host || os.hostname() || "local").trim(),
      cardId,
      title: String(m.title || "").trim(),
      summary: String(m.summary || "").trim(),
      facts,
      options,
      links,
      threadUrl,
      portraitDataUrl,
      voice,
      persistent,
    };
    const isActionableVoice = Boolean(m.autoSpeak || cardId || options.length > 0 || m.kind === "decision_card" || priority === "high" || priority === "critical");
    if (isActionableVoice && m.sounds !== false && m.autoSpeak !== false && shouldAutoSpeak()) {
      const spokenText = payload.summary || payload.title || txt;
      enqueueBubbleNarration(spokenText, {
        voice,
        agent: payload.agent,
        kind: category,
        priority,
      });
    }
    const armFallbackClose = () => {
      if (persistent) return;
      const fallbackMs = Math.max(16000, (Number(durationMs) || 0) + 15000);
      bubbleAutoCloseTimer = setTimeout(() => {
        bubbleAutoCloseTimer = null;
        if (bubbleWin && !bubbleWin.isDestroyed() && !bubbleWin.isFocused?.()) {
          closeBubble();
        }
      }, fallbackMs);
      if (bubbleAutoCloseTimer.unref) bubbleAutoCloseTimer.unref();
    };
    const computeAdaptiveBubbleSize = (p, workArea) => {
      const waW = Number(workArea?.width) || 1920;
      const waH = Number(workArea?.height) || 1080;
      const maxW = Math.min(600, Math.max(440, Math.floor(waW * 0.46)));
      const maxH = Math.max(460, Math.floor(waH * 0.78));
      const tLen = String(p.title || "").length;
      const bodyLen = String(p.text || "").length;
      const sumLen = (p.summary && p.summary !== p.text) ? String(p.summary).length : 0;
      const fList = Array.isArray(p.facts) ? p.facts : [];
      const lList = Array.isArray(p.links) ? p.links : [];
      const oList = Array.isArray(p.options) ? p.options : [];
      const factsChars = fList.reduce((acc, f) => acc + String(f || "").length + 18, 0);
      const totalChars = tLen + bodyLen + sumLen + factsChars;
      const wantW = totalChars > 420 ? 540 : totalChars > 220 ? 500 : totalChars > 120 ? 460 : Math.max(BUBBLE_WIDTH, 430);
      const width = Math.min(maxW, Math.max(420, wantW));
      const charsPerLine = Math.max(44, Math.floor((width - 68) / 7.2));
      const bodyLines = Math.max(1, Math.ceil(bodyLen / charsPerLine)) + (String(p.text || "").match(/\n/g) || []).length;
      const sumLines = sumLen ? Math.ceil(sumLen / charsPerLine) : 0;
      const factLines = fList.reduce((acc, f) => acc + Math.max(1, Math.ceil(String(f || "").length / charsPerLine)), 0);
      const optRows = oList.length ? Math.ceil(oList.length / 2) : 0;
      const estH = 215
        + (tLen ? 28 : 0)
        + bodyLines * 20
        + (sumLines + factLines + lList.length) * 18
        + (optRows ? optRows * 36 + 10 : 0);
      const height = Math.min(maxH, Math.max(BUBBLE_HEIGHT, estH));
      return { width, height };
    };
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea || disp.bounds;
    const { width: needWidth, height: needHeight } = computeAdaptiveBubbleSize(payload, wa);
    if (bubbleWin && !bubbleWin.isDestroyed()) {
      resizeBubbleWindow({ width: needWidth, height: needHeight });
      bubbleWin.showInactive?.();
      bubbleWin.webContents.send("aither-shell:bubble", payload);
      armFallbackClose();
      ensureBubbleReconcileLoop();
      return;
    }
    const band = railVerticalBand(disp);
    const x = Math.max(wa.x + 12, wa.x + wa.width - needWidth - 20);
    const y = Math.max(wa.y + 18, Math.min(band.top + 12, wa.y + wa.height - needHeight - 12));
    bubbleWin = new BrowserWindow({
      x,
      y,
      width: needWidth,
      height: needHeight,
      show: false,
      frame: false,
      transparent: true,
      resizable: true,
      movable: true,
      focusable: true,
      skipTaskbar: true,
      alwaysOnTop: true,
      hasShadow: false,
      title: "Aither Fairy Action Card",
      backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    bubbleWin.setAlwaysOnTop(true, "screen-saver");
    bubbleWin.webContents.once("did-finish-load", () => {
      if (!bubbleWin || bubbleWin.isDestroyed()) return;
      bubbleWin.webContents.send("aither-shell:bubble", payload);
      bubbleWin.showInactive?.();
      armFallbackClose();
      ensureBubbleReconcileLoop();
    });
    bubbleWin.loadFile(resolveAwkitSurface("encasing-shell-bubble.html"));
    bubbleWin.on("closed", () => {
      clearBubbleAutoClose();
      clearBubbleReconcile();
      bubbleCardId = "";
      bubbleCardShownAt = 0;
      bubbleCardMisses = 0;
      bubblePersistent = false;
      bubbleWin = null;
    });
  }

  function closeCalendar() {
    if (calendarWin && !calendarWin.isDestroyed()) {
      calendarWin.close();
      calendarWin = null;
    }
  }

  function toggleCalendar() {
    if (!BrowserWindow || !screen) return;
    if (calendarWin && !calendarWin.isDestroyed()) {
      closeCalendar();
      return;
    }
    wireIpc();
    const disp = screen.getPrimaryDisplay();
    const b = disp.bounds;
    const w = 316;
    const h = 346;
    const x = Math.round(b.x + (b.width - w) / 2);
    const y = b.y + TOPBAR_HEIGHT + 6;
    calendarWin = new BrowserWindow({
      x, y, width: w, height: h,
      frame: false, transparent: true, resizable: false, movable: false,
      skipTaskbar: true, alwaysOnTop: true, hasShadow: false, focusable: true,
      title: "AitherOS Calendar", backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true, nodeIntegration: false,
      },
    });
    calendarWin.setAlwaysOnTop(true, "screen-saver");
    calendarWin.loadFile(path.join(__dirname, "encasing-shell-calendar.html"));
    calendarWin.once("ready-to-show", () => { try { calendarWin?.show(); calendarWin?.focus(); } catch { /* ignore */ } });
    calendarWin.on("blur", () => { setTimeout(() => closeCalendar(), 100); });
    calendarWin.on("closed", () => { calendarWin = null; });
  }

  let workspaceMenuWin = null;
  function closeWorkspaceMenu() {
    if (workspaceMenuWin && !workspaceMenuWin.isDestroyed()) {
      try { workspaceMenuWin.close(); } catch { /* ignore */ }
    }
    workspaceMenuWin = null;
  }
  function toggleWorkspaceMenuWindow() {
    if (!BrowserWindow || !screen) return;
    if (workspaceMenuWin && !workspaceMenuWin.isDestroyed()) {
      closeWorkspaceMenu();
      return;
    }
    const disp = screen.getPrimaryDisplay();
    const b = disp.bounds;
    const wa = disp.workArea || b;
    const w = Math.min(344, Math.max(260, wa.width - 16));
    const h = Math.min(548, Math.max(320, wa.height - TOPBAR_HEIGHT - 16));
    const x = b.x + 6;
    const y = b.y + TOPBAR_HEIGHT + 4;
    workspaceMenuWin = new BrowserWindow({
      x, y, width: w, height: h,
      frame: false, transparent: true, resizable: false, movable: false,
      skipTaskbar: true, alwaysOnTop: true, hasShadow: false, focusable: true,
      title: "Aitherium Workspace Switcher", backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true, nodeIntegration: false,
      },
    });
    workspaceMenuWin.setAlwaysOnTop(true, "screen-saver");
    workspaceMenuWin.loadFile(resolveAwkitSurface("encasing-shell-workspace-menu.html"));
    workspaceMenuWin.once("ready-to-show", () => { try { workspaceMenuWin?.show(); workspaceMenuWin?.focus(); } catch { /* ignore */ } });
    workspaceMenuWin.on("blur", () => { setTimeout(() => closeWorkspaceMenu(), 120); });
    workspaceMenuWin.on("closed", () => { workspaceMenuWin = null; });
  }

  let meshWin = null;
  function toggleMeshWindow() {
    if (!BrowserWindow || !screen) return;
    if (meshWin && !meshWin.isDestroyed()) {
      if (meshWin.isVisible()) { meshWin.hide(); return; }
      meshWin.show(); meshWin.focus(); return;
    }
    const disp = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = disp.workArea || disp.bounds;
    const w = Math.min(1080, Math.max(820, Math.round(wa.width * 0.72)));
    const h = Math.min(720, Math.max(560, Math.round(wa.height * 0.78)));
    meshWin = new BrowserWindow({
      x: Math.round(wa.x + (wa.width - w) / 2),
      y: Math.round(wa.y + (wa.height - h) / 2),
      width: w, height: h,
      frame: false, resizable: true, movable: true,
      title: "AitherMesh & Network Manager",
      backgroundColor: "#07080B",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true, nodeIntegration: false,
      },
    });
    meshWin.loadFile(resolveAwkitSurface("encasing-shell-mesh.html"));
    meshWin.on("closed", () => { meshWin = null; });
  }

  let beadspaceWin = null;
  function toggleBeadspaceWindow() {
    if (!BrowserWindow || !screen) return;
    if (beadspaceWin && !beadspaceWin.isDestroyed()) {
      if (beadspaceWin.isVisible()) { beadspaceWin.hide(); return; }
      if (beadspaceWin.isMinimized()) beadspaceWin.restore();
      beadspaceWin.show();
      beadspaceWin.focus();
      return;
    }
    const disp = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = disp.workArea || disp.bounds || { x: 0, y: 0, width: 1600, height: 960 };
    const w = Math.min(1440, Math.max(1020, Math.round(wa.width * 0.82)));
    const h = Math.min(900, Math.max(680, Math.round(wa.height * 0.84)));
    beadspaceWin = new BrowserWindow({
      x: Math.round(wa.x + (wa.width - w) / 2),
      y: Math.round(wa.y + (wa.height - h) / 2),
      width: w, height: h,
      minWidth: 860, minHeight: 560,
      show: false,
      frame: true,
      autoHideMenuBar: true,
      resizable: true,
      movable: true,
      skipTaskbar: false,
      title: "AitherOS × BeadSpace",
      backgroundColor: "#07080B",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    const beadspaceSurface = resolveAwkitSurface("aither-beadspace.html");
    beadspaceWin.loadFile(beadspaceSurface);
    beadspaceWin.once("ready-to-show", () => {
      try { beadspaceWin?.show(); beadspaceWin?.focus(); } catch { /* ignore */ }
    });
    beadspaceWin.on("closed", () => { beadspaceWin = null; });
  }

  function closeStratagem() {
    if (stratagemWin && !stratagemWin.isDestroyed()) {
      stratagemWin.hide();
    }
  }

  function ensureStratagemWindow() {
    if (!BrowserWindow || !screen) return null;
    if (stratagemWin && !stratagemWin.isDestroyed()) return stratagemWin;
    const disp = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = disp.workArea || disp.bounds;
    const w = 680;
    const h = 430;
    const x = Math.round(wa.x + (wa.width - w) / 2);
    const y = Math.round(wa.y + (wa.height - h) / 2);
    stratagemWin = new BrowserWindow({
      x, y, width: w, height: h,
      show: false,
      frame: false,
      transparent: true,
      resizable: false,
      movable: true,
      skipTaskbar: true,
      alwaysOnTop: true,
      hasShadow: false,
      focusable: true,
      title: "AitherOS Stratagem Caller",
      backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    stratagemWin.setAlwaysOnTop(true, "screen-saver");
    stratagemWin.loadFile(path.join(__dirname, "encasing-shell-stratagem.html"));
    stratagemWin.on("blur", () => {
      if (Date.now() - lastStratagemShowAt < 180) return;
      if (stratagemWin && !stratagemWin.isDestroyed() && stratagemWin.isVisible()) {
        stratagemWin.hide();
      }
    });
    stratagemWin.on("closed", () => { stratagemWin = null; });
    return stratagemWin;
  }

  function prewarmStratagem() {
    if ((platform === "linux" && !isUnifiedLinuxShellEnabled()) || !BrowserWindow || !screen) return;
    try {
      wireIpc();
      ensureStratagemWindow();
    } catch { /* ignore */ }
  }

  function registerStratagemShortcuts() {
    if (stratagemShortcutsRegistered || !globalShortcut || typeof globalShortcut.register !== "function") return;
    stratagemShortcutsRegistered = true;
    for (const acc of ["Alt+Shift+Space", "CommandOrControl+Alt+G"]) {
      try { globalShortcut.register(acc, () => toggleStratagem()); } catch { /* ignore */ }
    }
  }

  function unregisterStratagemShortcuts() {
    if (!stratagemShortcutsRegistered || !globalShortcut || typeof globalShortcut.unregister !== "function") return;
    stratagemShortcutsRegistered = false;
    for (const acc of ["Alt+Shift+Space", "CommandOrControl+Alt+G"]) {
      try { globalShortcut.unregister(acc); } catch { /* ignore */ }
    }
  }

  function toggleStratagem(bank = "command") {
    if (linuxDelegate("awnix-stratagem", [])) return;
    wireIpc();
    if (stratagemWin && !stratagemWin.isDestroyed() && stratagemWin.isVisible()) {
      stratagemWin.hide();
      return;
    }
    const win = ensureStratagemWindow();
    if (!win) return;
    const disp = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = disp.workArea || disp.bounds;
    const w = 680;
    const h = 430;
    const x = Math.round(wa.x + (wa.width - w) / 2);
    const y = Math.round(wa.y + (wa.height - h) / 2);
    try { win.setBounds({ x, y, width: w, height: h }); } catch { /* ignore */ }
    const sendSt = () => {
      try { win.webContents.send("aither-shell:stratagem-state", { bank }); } catch { /* ignore */ }
    };
    if (win.webContents.isLoading?.()) win.webContents.once("did-finish-load", sendSt);
    else sendSt();
    lastStratagemShowAt = Date.now();
    win.show();
    win.focus();
  }

  function deployStratagem(id) {
    const cleanId = String(id || "").trim();
    const mapped = STRATAGEM_WIN_COMMANDS[cleanId];
    if (!mapped) return { ok: false, error: `unknown stratagem: ${cleanId}` };
    dispatchAction(mapped);
    return { ok: true, id: cleanId, cmd: mapped };
  }

  function closeLauncher() {
    if (launcherWin && !launcherWin.isDestroyed()) {
      launcherWin.close();
      launcherWin = null;
    }
  }

  function toggleLauncher(opts = {}) {
    if (!BrowserWindow || !screen) return;
    const wantMode = String(opts?.mode || "");
    const wantQ = String(opts?.initialQuery || "");
    if (launcherWin && !launcherWin.isDestroyed()) {
      if (wantMode || wantQ) {
        launcherWin.show();
        launcherWin.focus();
        launcherWin.webContents.send("aither-shell:tab", wantMode ? `__mode:${wantMode}` : `__q:${wantQ}`);
        return;
      }
      closeLauncher();
      return;
    }
    wireIpc();
    const disp = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = disp.workArea;
    const w = Math.min(980, Math.max(780, Math.round(wa.width * 0.64)));
    const h = Math.min(600, Math.max(500, Math.round(wa.height * 0.68)));
    const x = Math.round(wa.x + (wa.width - w) / 2);
    const y = Math.round(wa.y + (wa.height - h) / 2);
    launcherWin = new BrowserWindow({
      x, y, width: w, height: h,
      frame: false, transparent: true, resizable: false, movable: true,
      skipTaskbar: true, alwaysOnTop: true, hasShadow: false, focusable: true,
      title: "Aither Launcher", backgroundColor: "#00000000",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true, nodeIntegration: false,
      },
    });
    launcherWin.setAlwaysOnTop(true, "screen-saver");
    const query = {};
    if (wantMode) query.mode = wantMode;
    if (wantQ) query.q = wantQ;
    launcherWin.loadFile(resolveAwkitSurface("encasing-shell-launcher.html"), Object.keys(query).length ? { query } : undefined);
    launcherWin.once("ready-to-show", () => { try { launcherWin?.show(); launcherWin?.focus(); } catch { /* ignore */ } });
    launcherWin.on("blur", () => { setTimeout(() => closeLauncher(), 120); });
    launcherWin.on("closed", () => { launcherWin = null; });
  }

  function openTenantShell() {
    wireIpc();
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea || disp.bounds || { x: 0, y: 0, width: 1600, height: 960 };
    const topReserved = activeTopReservedPx(disp);
    const rect = clampWindowRectToWorkArea({
      workArea: wa,
      desiredWidth: 420,
      desiredHeight: 680,
      topReserved,
      minWidth: 320,
      minHeight: 240,
      align: "bottom-right",
      margin: 12,
      bottomMargin: 24,
    });
    if (tenantWin && !tenantWin.isDestroyed()) {
      try { tenantWin.setBounds(rect); } catch { /* ignore */ }
      tenantWin.show();
      tenantWin.focus();
      return;
    }
    tenantWin = new BrowserWindow({
      ...rect,
      frame: false,
      resizable: true,
      alwaysOnTop: false,
      backgroundColor: "#07080B",
      title: "Aither Workspace",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    tenantWin.loadFile(resolveAwkitSurface("tenant-shell.html"));
    tenantWin.on("closed", () => { tenantWin = null; });
  }

  function hideTenantShell() {
    if (tenantWin && !tenantWin.isDestroyed()) tenantWin.hide();
  }

  function openHomeOsShell() {
    wireIpc();
    if (!BrowserWindow || !screen) return;
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea || disp.bounds || { x: 0, y: 0, width: 1600, height: 960 };
    const topReserved = activeTopReservedPx(disp);
    const rect = clampWindowRectToWorkArea({
      workArea: wa,
      desiredWidth: 520,
      desiredHeight: 680,
      topReserved,
      minWidth: 360,
      minHeight: 320,
      align: "center",
      margin: 12,
      bottomMargin: 24,
    });
    if (homeOsWin && !homeOsWin.isDestroyed()) {
      try { homeOsWin.setBounds(rect); } catch { /* ignore */ }
      homeOsWin.show();
      homeOsWin.focus();
      return;
    }
    homeOsWin = new BrowserWindow({
      ...rect,
      frame: false,
      resizable: true,
      alwaysOnTop: false,
      backgroundColor: "#0A0604",
      title: "HomeOS · Sovereign Seed",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    homeOsWin.loadFile(resolveAwkitSurface("homeos-shell.html"));
    homeOsWin.on("closed", () => { homeOsWin = null; });
  }

  function hideHomeOsShell() {
    if (homeOsWin && !homeOsWin.isDestroyed()) homeOsWin.hide();
  }

  function openUprizeShell() {
    wireIpc();
    if (!BrowserWindow || !screen) return;
    const disp = screen.getPrimaryDisplay();
    const wa = disp.workArea || disp.bounds || { x: 0, y: 0, width: 1600, height: 960 };
    const topReserved = activeTopReservedPx(disp);
    const rect = clampWindowRectToWorkArea({
      workArea: wa,
      desiredWidth: 480,
      desiredHeight: 700,
      topReserved,
      minWidth: 360,
      minHeight: 320,
      align: "bottom-right",
      margin: 12,
      bottomMargin: 24,
    });
    if (uprizeWin && !uprizeWin.isDestroyed()) {
      try { uprizeWin.setBounds(rect); } catch { /* ignore */ }
      uprizeWin.show();
      uprizeWin.focus();
      return;
    }
    uprizeWin = new BrowserWindow({
      ...rect,
      frame: false,
      resizable: true,
      alwaysOnTop: false,
      backgroundColor: "#080A0C",
      title: "UprizeOS — Native Desktop Shell",
      webPreferences: {
        preload: path.join(__dirname, "encasing-shell-preload.cjs"),
        contextIsolation: true,
        nodeIntegration: false,
      },
    });
    uprizeWin.loadFile(resolveAwkitSurface("uprizeos-shell.html"));
    uprizeWin.on("closed", () => { uprizeWin = null; });
  }

  function hideUprizeShell() {
    if (uprizeWin && !uprizeWin.isDestroyed()) uprizeWin.hide();
  }

  async function shutdown() {
    // Preserve active=true in encasing-shell-state.json across graceful quit / relaunch.
    await layoutTransitionQueue.catch(() => {});
    await closeShellImpl({ persist: false });
    if (hotbarWin && !hotbarWin.isDestroyed()) {
      hotbarWin.close();
      hotbarWin = null;
    }
    if (tenantWin && !tenantWin.isDestroyed()) {
      tenantWin.close();
      tenantWin = null;
    }
    if (homeOsWin && !homeOsWin.isDestroyed()) {
      homeOsWin.close();
      homeOsWin = null;
    }
    if (uprizeWin && !uprizeWin.isDestroyed()) {
      uprizeWin.close();
      uprizeWin = null;
    }
    if (radialWin && !radialWin.isDestroyed()) {
      radialWin.close();
      radialWin = null;
    }
    closeDictate();
    closeBubble();
    closeCalendar();
    stopReadAloud();
    stopStayAwake({ silent: true });
    stopThemeWatcher();
    clearPinTimers();
    if (hoverTimer) { clearInterval(hoverTimer); hoverTimer = null; }
    unregisterStratagemShortcuts();
    if (stratagemWin && !stratagemWin.isDestroyed()) {
      stratagemWin.close();
      stratagemWin = null;
    }
    closeMissionControl();
    closeWorkspaceMenu();
    for (const entry of Array.from(appWindows.values())) {
      try { if (entry?.win && !entry.win.isDestroyed()) entry.win.close(); } catch { /* ignore */ }
    }
    appWindows.clear();
    closeOsd();
    closeBubble();
    if (qwertyWin && !qwertyWin.isDestroyed()) {
      qwertyWin.close();
      qwertyWin = null;
    }
    await appBar.unregisterAll();
  }

  if (platform === "linux" && ipcMain) {
    startThemeWatcher();
  }

  async function pushWindowsToStrip(force = false) {
    if (!winStripWin || winStripWin.isDestroyed()) return;
    try {
      const wins = await listWindowsCached({ force });
      if (winStripWin && !winStripWin.isDestroyed()) {
        winStripWin.webContents.send("aither-shell:windows-changed", wins);
      }
    } catch { /* ignore */ }
  }

  function notifyVirtualDesktopsChanged() {
    shellTelemetry.invalidateVirtualDesktops();
    const reader = hyprAdapter && typeof hyprAdapter.readVirtualDesktops === "function"
      ? () => hyprAdapter.readVirtualDesktops()
      : readVirtualDesktopsWin32;
    const vdTimer = setTimeout(() => {
      void shellTelemetry.readVirtualDesktops(reader, { force: true }).then((vd) => {
        if (topWin && !topWin.isDestroyed()) {
          try { topWin.webContents.send("aither-shell:virtual-desktops-changed", vd); } catch { /* ignore */ }
        }
      }).catch(() => {});
      void pushWindowsToStrip(true);
    }, 180);
    if (vdTimer.unref) vdTimer.unref();
  }

  return {
    openShell,
    closeShell,
    toggleShell,
    setLayout,
    toggleZen,
    setUiShell,
    syncCloudShellPrefs,
    dispatchAction,
    restoreSavedState,
    getState,
    isUnifiedLinuxShellEnabled,
    notifyVirtualDesktopsChanged,
    toggleMinimizeLeft,
    setAutoHideLeft,
    toggleAutoHideLeft,
    setLeftOverlay,
    toggleLeftOverlay,
    setAutoHideRight,
    toggleAutoHideRight,
    openHotbar,
    closeHotbar,
    toggleHotbar,
    openHotbarOnLayer,
    openDictate,
    closeDictate,
    toggleQwerty,
    showOsd,
    closeOsd,
    isEphemeralOsdMeta,
    showBubble,
    closeBubble,
    closeBubbleIfUnpinned,
    reconcileBubbleWithInbox,
    openNativeAppWindow,
    toggleMissionControl,
    closeMissionControl,
    openTenantShell,
    hideTenantShell,
    openHomeOsShell,
    hideHomeOsShell,
    openUprizeShell,
    hideUprizeShell,
    openRight,
    closeRight,
    toggleRight,
    toggleRadial,
    closeRadial,
    toggleStratagem,
    closeStratagem,
    deployStratagem,
    toggleLauncher,
    closeLauncher,
    toggleCalendar,
    closeCalendar,
    playSynthWav,
    toggleStayAwake,
    isStayAwakeActive,
    shutdown,
    getTheme: loadSavedTheme,
    setTheme,
    startThemeWatcher,
    stopThemeWatcher,
    applyLiveThemeUpdate,
    isActive: () => active || Boolean(leftWin && !leftWin.isDestroyed()) || Boolean(topWin && !topWin.isDestroyed()),
  };
}

const SPIRIT_URLS = Object.freeze({
  "spirit.atlas": "https://app.aitherium.com/solo?app=atlas-pm",
  "spirit.demiurge": "https://app.aitherium.com/solo?app=demi",
  "spirit.lyra": "https://app.aitherium.com/solo?app=lyra",
  "spirit.iris": "https://app.aitherium.com/solo?app=image-studio",
  "spirit.vera": "https://app.aitherium.com/solo?app=vera",
  "spirit.saga": "https://app.aitherium.com/solo?app=saga",
  "spirit.hera": "https://app.aitherium.com/solo?app=hera",
  "spirit.athena": "https://app.aitherium.com/solo?app=athena",
  "spirit.apollo": "https://app.aitherium.com/solo?app=apollo",
  "spirit.chaos": "https://app.aitherium.com/solo?app=chaos",
  "spirit.prometheus": "https://app.aitherium.com/solo?app=prometheus",
  "spirit.genesis": "https://app.aitherium.com/solo?app=genesis",
  "spirit.scribe": "https://app.aitherium.com/solo?app=scribe",
  "spirit.terra": "https://app.aitherium.com/solo?app=terra",
  "spirit.ignis": "https://app.aitherium.com/solo?app=ignis",
  "spirit.hydra": "https://app.aitherium.com/solo?app=hydra",
  "spirit.aeros": "https://app.aitherium.com/solo?app=aeros",
});

function shapeGenesisExpeditions(rawList) {
  const rows = Array.isArray(rawList) ? rawList : [];
  const isAlertNoise = (e) => {
    const owner = String(e?.owner || "").toLowerCase();
    const title = String(e?.title || "");
    return owner === "discord:capture" || title.startsWith("atlas:task_");
  };
  // Put owner-driven expeditions (e.g. hackathons/projects) ahead of routine alert captures
  const sorted = rows.slice().sort((a, b) => {
    const na = isAlertNoise(a) ? 1 : 0;
    const nb = isAlertNoise(b) ? 1 : 0;
    if (na !== nb) return na - nb;
    return String(b?.updated_at || "").localeCompare(String(a?.updated_at || ""));
  });
  return sorted.map((e) => {
    const fullId = String(e?.id || "").trim();
    const gates = Number(e?.pending_gates || 0) || 0;
    const st = String(e?.status || "active");
    const rawTitle = String(e?.title || fullId || "Expedition").replace(/\s+/g, " ").trim();
    const cleanTitle = rawTitle
      .replace(/^(?:atlas:)?task_[a-z0-9_-]+(?::run_[a-z0-9_-]+)?\s*[-:—|]*\s*/i, "")
      .replace(/^\[awrise:[^\]]+\]\s*/i, "")
      .replace(/^Investigate:\s*[-—]*\s*(?:NEW|FIXED|ALERT|WARN)?\s*:?\s*/i, "")
      .replace(/^\s*[-:—|]+\s*/, "")
      .trim() || rawTitle;
    return {
      kind: "expedition",
      id: fullId.slice(0, 8),
      fullId,
      owner: String(e?.owner || ""),
      title: cleanTitle.slice(0, 76),
      status: gates > 0 ? `${st} · ${gates} gate${gates > 1 ? "s" : ""}` : st,
      pending_gates: gates,
      url: fullId ? `https://app.aitherium.com/expeditions/${encodeURIComponent(fullId)}` : "https://app.aitherium.com/expeditions",
      ts: Date.parse(e?.updated_at || "") || 0,
    };
  });
}

async function fetchLiveGenesisExpeditions(limit = 15) {
  let mcp;
  try { mcp = require("./gateway-mcp.cjs"); } catch { return []; }
  if (!mcp || typeof mcp.callTool !== "function") return [];
  const text = await Promise.race([
    mcp.callTool("expedition_list", { status: "active", limit }),
    new Promise((resolve) => setTimeout(() => resolve(""), 2200)),
  ]);
  if (!text) return [];
  const parsed = typeof mcp.parseMaybeJson === "function" ? mcp.parseMaybeJson(text) : null;
  const rows = Array.isArray(parsed?.expeditions) ? parsed.expeditions : [];
  return shapeGenesisExpeditions(rows);
}

function parseVirtualDesktopsRegistry(rawJson) {
  const fallback = { desktops: [{ index: 1, guid: "", name: "Desktop 1" }], activeIndex: 0, count: 1 };
  if (!rawJson) return fallback;
  try {
    const parsed = typeof rawJson === "string" ? JSON.parse(rawJson) : rawJson;
    const rawList = Array.isArray(parsed?.desktops) ? parsed.desktops : [];
    if (!rawList.length) return fallback;
    const desktops = rawList.map((d, idx) => ({
      index: idx + 1,
      guid: String(d?.guid || ""),
      name: String(d?.name || "").trim() || `Desktop ${idx + 1}`,
    }));
    const curGuid = String(parsed?.current || "").toLowerCase();
    let activeIndex = desktops.findIndex((d) => d.guid && d.guid.toLowerCase() === curGuid);
    if (activeIndex < 0) {
      const idxNum = Number(parsed?.activeIndex);
      activeIndex = Number.isInteger(idxNum) && idxNum >= 0 && idxNum < desktops.length ? idxNum : 0;
    }
    return { desktops, activeIndex, count: desktops.length };
  } catch {
    return fallback;
  }
}

const DEFAULT_AITHER_WORKSPACES = Object.freeze(["Aitherium", "Garg", "Eusyra", "Wesyn"]);

const CANONICAL_WORKSPACE_PRESETS = Object.freeze({
  aitherium: {
    id: "aitherium",
    name: "Aitherium",
    brand: "Aitherium",
    brand_subtitle: "AitherOS",
    slug: "aitherium",
    tenant_id: "tnt_aitherium",
    portal_url: "https://app.aitherium.com",
    api_base_url: "https://api.aitherium.com",
    oidc_issuer: "https://idp.aitherium.com",
    accent: "#6ea8fe",
    theme: "aitherium-obsidian",
    tier: "prime",
  },
  eusyra: {
    id: "eusyra",
    name: "Eusyra",
    brand: "Eusyra",
    brand_subtitle: "Eusyra Studio",
    slug: "eusyra",
    tenant_id: "tnt_eusyra",
    portal_url: "https://eusyra.aitherium.com",
    api_base_url: "https://api.aitherium.com",
    oidc_issuer: "https://idp.aitherium.com",
    accent: "#A855F7",
    theme: "aitherium-obsidian",
    tier: "studio",
  },
  wesyn: {
    id: "wesyn",
    name: "Wesyn",
    brand: "Wesyn",
    brand_subtitle: "Wesyn",
    slug: "wesyn",
    tenant_id: "tnt_wesyn",
    portal_url: "https://wesyn.aitherium.com",
    api_base_url: "https://api.aitherium.com",
    oidc_issuer: "https://idp.aitherium.com",
    accent: "#22C55E",
    theme: "aitherium-obsidian",
    tier: "tenant",
  },
});

const WORKSPACE_DETECT_RULES = Object.freeze([
  { re: /\bgarg\b/i, name: "Garg" },
  { re: /\beusyra\b/i, name: "Eusyra" },
  { re: /\bwesyn\b/i, name: "Wesyn" },
  { re: /\baitheros-ui\b/i, name: "aitheros-ui" },
  { re: /\b(?:awdesk|d:\\desk|\/desk)\b/i, name: "Desk" },
  { re: /\b(?:aitherium|aitheros)\b/i, name: "Aitherium" },
]);

function detectWorkspaceFromText(text) {
  const s = String(text || "").trim();
  if (!s) return "";
  for (const rule of WORKSPACE_DETECT_RULES) {
    if (rule.re.test(s)) return rule.name;
  }
  return "";
}

function slugifyWorkspace(name) {
  return String(name || "").trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "aitherium";
}

function buildCanonicalWorkspaceRecord(raw, extra = {}) {
  const rawObj = raw && typeof raw === "object" ? raw : {};
  const extObj = extra && typeof extra === "object" ? extra : {};
  const rawName = typeof raw === "string"
    ? raw.trim()
    : String(rawObj.name || rawObj.label || rawObj.brand || rawObj.slug || rawObj.id || "").trim();
  const slug = slugifyWorkspace(extObj.slug || rawObj.slug || rawName || "aitherium");
  const preset = CANONICAL_WORKSPACE_PRESETS[slug] || {};
  const name = rawName || preset.name || slug;
  const id = String(extObj.id || rawObj.id || preset.id || slug).trim();
  const brand = String(extObj.brand || rawObj.brand || preset.brand || name).trim();
  const brand_subtitle = String(extObj.brand_subtitle || rawObj.brand_subtitle || preset.brand_subtitle || (slug === "aitherium" ? "AitherOS" : brand)).trim();
  const tenant_id = String(
    extObj.tenant_id || rawObj.tenant_id || rawObj.tenant || preset.tenant_id || (slug === "aitherium" ? "tnt_aitherium" : `tnt_${slug.replace(/-/g, "_")}`),
  ).trim();
  const portalFromHost = rawObj.host ? `https://${String(rawObj.host).trim().replace(/^https?:\/\//i, "").replace(/\/+$/, "")}` : "";
  const portal_url = String(
    extObj.portal_url || rawObj.portal_url || portalFromHost || preset.portal_url || (slug === "aitherium" ? "https://app.aitherium.com" : `https://${slug}.aitherium.com`),
  ).trim();
  const api_base_url = String(extObj.api_base_url || rawObj.api_base_url || preset.api_base_url || "https://api.aitherium.com").trim();
  const oidc_issuer = String(extObj.oidc_issuer || rawObj.oidc_issuer || preset.oidc_issuer || "https://idp.aitherium.com").trim();
  const accent = String(extObj.accent || rawObj.accent || preset.accent || "#6ea8fe").trim();
  const theme = String(
    extObj.theme || (typeof rawObj.theme === "string" ? rawObj.theme : "") || preset.theme || "aitherium-obsidian",
  ).trim();
  const tier = String(extObj.tier || rawObj.tier || preset.tier || "prime").trim();
  return {
    schema_version: 1,
    id,
    name,
    brand,
    brand_subtitle,
    slug,
    tenant_id,
    portal_url,
    api_base_url,
    oidc_issuer,
    accent,
    theme,
    tier,
    updated_at: String(extObj.updated_at || rawObj.updated_at || new Date().toISOString()),
  };
}

function writeJsonWithFs(fsImpl, filePath, data) {
  const dir = path.dirname(filePath);
  fsImpl.mkdirSync(dir, { recursive: true });
  const body = JSON.stringify(data, null, 2) + "\n";
  if (typeof fsImpl.renameSync === "function") {
    const tmpPath = path.join(dir, `.${path.basename(filePath)}.tmp-${process.pid}-${Date.now()}`);
    try {
      fsImpl.writeFileSync(tmpPath, body, "utf8");
      fsImpl.renameSync(tmpPath, filePath);
      return;
    } catch {
      try { fsImpl.unlinkSync?.(tmpPath); } catch { /* ignore */ }
    }
  }
  fsImpl.writeFileSync(filePath, body, "utf8");
}

function loadAitherWorkspaces({ homeDir = os.homedir(), fsImpl = fs, detectedHint = "" } = {}) {
  const aitherDir = path.join(homeDir, ".aither");
  const bySlug = new Map();
  const order = [];
  const add = (raw, extra = {}) => {
    const name = typeof raw === "string"
      ? raw.trim()
      : String(raw?.name || raw?.label || raw?.slug || raw?.id || (raw?.host ? String(raw.host).split(".")[0] : "") || "").trim();
    if (!name) return;
    const rawObj = typeof raw === "object" && raw ? raw : {};
    const slug = slugifyWorkspace(rawObj.slug || (rawObj.tenant_id ? String(rawObj.tenant_id).replace(/^tnt_/, "") : "") || name);
    const id = rawObj.id ? String(rawObj.id).trim() : slug;
    if (!bySlug.has(slug)) order.push(slug);
    const prev = bySlug.get(slug) || {};
    const mergedMeta = buildCanonicalWorkspaceRecord(
      {
        ...prev,
        ...rawObj,
        id: prev.id || id,
        name: extra.preferMeta ? (rawObj.name || prev.name || name) : (prev.name || name),
        slug,
      },
      extra.preferMeta ? rawObj : prev,
    );
    bySlug.set(slug, {
      ...mergedMeta,
      detected: Boolean(prev.detected || extra.detected),
    });
  };

  let userLabel = "";
  let authDoc = null;
  const loadErrors = [];
  try {
    const authFile = path.join(aitherDir, "auth.json");
    if (fsImpl.existsSync(authFile)) {
      const auth = JSON.parse(fsImpl.readFileSync(authFile, "utf8"));
      authDoc = auth && typeof auth === "object" ? auth : null;
      if (Array.isArray(auth?.workspaces)) {
        for (const w of auth.workspaces) add(w);
      }
      if (auth?.workspace) add(auth.workspace);
      if (auth?.tenant_name) add(auth.tenant_name);
      const profiles = auth && typeof auth.profiles === "object" && auth.profiles ? auth.profiles : {};
      const profOrder = [auth?.active_profile, "api.aitherium.com", "idp.aitherium.com", "portal", "cloud", ...Object.keys(profiles)]
        .filter((k, idx, arr) => typeof k === "string" && k && k !== "local" && arr.indexOf(k) === idx);
      for (const name of profOrder) {
        const u = profiles[name]?.user;
        if (u && typeof u === "object") {
          const lbl = String(u.display_name || u.username || u.name || "").trim();
          if (lbl && lbl.toLowerCase() !== "root") { userLabel = lbl; break; }
        }
      }
    }
  } catch (err) {
    loadErrors.push(`auth.json: ${err?.message || "parse error"}`);
  }

  try {
    const wsFile = path.join(aitherDir, "workspaces.json");
    if (fsImpl.existsSync(wsFile)) {
      const parsed = JSON.parse(fsImpl.readFileSync(wsFile, "utf8"));
      const list = Array.isArray(parsed) ? parsed : (Array.isArray(parsed?.workspaces) ? parsed.workspaces : []);
      for (const w of list) add(w);
    }
  } catch { /* ignore */ }

  for (const def of DEFAULT_AITHER_WORKSPACES) add(def);

  const detected = detectWorkspaceFromText(detectedHint);
  if (detected) add(detected, { detected: true });

  const readJsonIfExists = (p, { trackErrors = false } = {}) => {
    try {
      if (fsImpl.existsSync(p)) {
        const parsed = JSON.parse(fsImpl.readFileSync(p, "utf8"));
        return parsed && typeof parsed === "object" ? parsed : null;
      }
    } catch (err) {
      if (trackErrors) loadErrors.push(`${path.basename(p)}: ${err?.message || "parse error"}`);
    }
    return null;
  };

  // Precedence: ~/.aither/workspace.json <-> ~/.config/awnix/workspace.json (by updated_at) > ~/.aither/active-workspace.json > ~/.aither/desk-tenant.json > ~/.config/awnix/desktop.json
  const unifiedWs = readJsonIfExists(path.join(aitherDir, "workspace.json"), { trackErrors: true });
  const cfgWs = readJsonIfExists(path.join(homeDir, ".config", "awnix", "workspace.json"), { trackErrors: true });
  const syncDoc = readJsonIfExists(path.join(homeDir, ".config", "awnix", "workspace-sync.json"), { trackErrors: true });
  const legacyActive = readJsonIfExists(path.join(aitherDir, "active-workspace.json"));
  const deskTenant = readJsonIfExists(path.join(aitherDir, "desk-tenant.json"));
  const linuxDesktopCfg = readJsonIfExists(path.join(homeDir, ".config", "awnix", "desktop.json"));
  const wsPrimary = workspaceSync?.pickAuthoritativeWorkspaceDoc
    ? workspaceSync.pickAuthoritativeWorkspaceDoc(unifiedWs, cfgWs).doc
    : (unifiedWs || cfgWs);

  const isLegacyPlatformAither = (rawObj) => {
    if (!rawObj || typeof rawObj !== "object") return false;
    const nm = String(rawObj.name || rawObj.brand || rawObj.id || "").trim().toLowerCase();
    const sl = String(rawObj.slug || "").trim().toLowerCase();
    const tid = String(rawObj.tenant_id || rawObj.tenant || "").trim().toLowerCase();
    const hasCustomTenant = Boolean((tid && tid !== "tnt_aitherium") || (sl && sl !== "aither" && sl !== "aitherium"));
    return !hasCustomTenant && (nm === "aither" || sl === "aither");
  };
  const normalizeLegacyWorkspaceObj = (rawObj) => {
    if (!isLegacyPlatformAither(rawObj)) return rawObj;
    return {
      ...rawObj,
      id: "aitherium",
      name: "Aitherium",
      brand: "Aitherium",
      slug: "aitherium",
      tenant_id: "tnt_aitherium",
    };
  };
  const stripEmptyFields = (obj) => {
    if (!obj || typeof obj !== "object") return {};
    const out = {};
    for (const [k, v] of Object.entries(obj)) {
      if (v !== undefined && v !== null && v !== "") out[k] = v;
    }
    return out;
  };
  const isSameWorkspaceHint = (a, b) => {
    if (!a || !b) return false;
    const normA = normalizeLegacyWorkspaceObj(a);
    const normB = normalizeLegacyWorkspaceObj(b);
    const sa = slugifyWorkspace(normA.slug || normA.name || normA.id);
    const sb = slugifyWorkspace(normB.slug || normB.name || normB.id);
    return sa === sb;
  };

  let savedActive = "";
  let authoritativeRaw = null;
  if (wsPrimary && (wsPrimary.name || wsPrimary.slug || wsPrimary.id || wsPrimary.brand)) {
    const normUnified = normalizeLegacyWorkspaceObj(wsPrimary);
    savedActive = String(normUnified.name || normUnified.slug || normUnified.id || normUnified.brand).trim();
    authoritativeRaw = {
      ...(deskTenant && isSameWorkspaceHint(deskTenant, normUnified) ? stripEmptyFields(deskTenant) : {}),
      ...(legacyActive && isSameWorkspaceHint(legacyActive, normUnified) ? stripEmptyFields(normalizeLegacyWorkspaceObj(legacyActive)) : {}),
      ...stripEmptyFields(normUnified),
    };
    add(authoritativeRaw, { preferMeta: true });
  } else if (legacyActive && (legacyActive.name || legacyActive.slug || legacyActive.id)) {
    const normLegacy = normalizeLegacyWorkspaceObj(legacyActive);
    savedActive = String(normLegacy.name || normLegacy.slug || normLegacy.id).trim();
    authoritativeRaw = {
      ...(deskTenant && isSameWorkspaceHint(deskTenant, normLegacy) ? stripEmptyFields(deskTenant) : {}),
      ...stripEmptyFields(normLegacy),
    };
    add(authoritativeRaw, { preferMeta: true });
  } else if (deskTenant && (deskTenant.name || deskTenant.tenant_id || deskTenant.host)) {
    const tenantSlug = deskTenant.slug
      || (deskTenant.tenant_id ? String(deskTenant.tenant_id).replace(/^tnt_/, "") : "")
      || (deskTenant.host ? String(deskTenant.host).split(".")[0] : "");
    savedActive = String(deskTenant.name || tenantSlug).trim();
    const tenantNorm = normalizeLegacyWorkspaceObj({
      ...deskTenant,
      name: tenantSlug === "garg" ? "Garg" : String(deskTenant.name || tenantSlug).trim(),
      brand: String(deskTenant.brand || deskTenant.name || tenantSlug).trim(),
      slug: slugifyWorkspace(tenantSlug || deskTenant.name),
    });
    authoritativeRaw = stripEmptyFields(tenantNorm);
    add(tenantNorm, { preferMeta: true });
  } else if (linuxDesktopCfg && (linuxDesktopCfg.brand || linuxDesktopCfg.tenant)) {
    const cfgTenant = String(linuxDesktopCfg.tenant || "").replace(/^tnt_/, "");
    savedActive = String(cfgTenant || linuxDesktopCfg.brand || "").trim();
    if (savedActive && !/^(aither|aitheros)$/i.test(savedActive)) {
      authoritativeRaw = stripEmptyFields(linuxDesktopCfg);
      add({ ...linuxDesktopCfg, name: savedActive }, { preferMeta: true });
    }
  }

  const workspaces = order.map((slug) => bySlug.get(slug));
  const findWs = (q) => {
    if (!q) return null;
    const ql = q.toLowerCase();
    return workspaces.find((w) => w.name.toLowerCase() === ql || w.slug === ql || w.id.toLowerCase() === ql || (w.brand && w.brand.toLowerCase() === ql)) || null;
  };
  const activeObj = findWs(savedActive) || findWs(detected) || workspaces[0] || buildCanonicalWorkspaceRecord("Aitherium");
  const activeRecord = buildCanonicalWorkspaceRecord(activeObj, authoritativeRaw || {});

  const syncEnvelope = workspaceSync?.buildWorkspaceSyncEnvelope
    ? workspaceSync.buildWorkspaceSyncEnvelope({
      errors: loadErrors,
      authDoc,
      aitherDoc: unifiedWs,
      cfgDoc: cfgWs,
      syncDoc,
      activeWorkspace: activeRecord,
      workspaces,
      portalUrl: activeRecord.portal_url,
    })
    : {
      status: authDoc ? "local-only" : "unauthenticated",
      authenticated: Boolean(authDoc),
      user_label: userLabel,
      active_workspace: activeRecord,
      workspaces,
      portal_url: activeRecord.portal_url,
      last_synced_at: null,
      pending_changes: false,
      error: loadErrors.length ? loadErrors.join("; ") : null,
    };

  return {
    ok: true,
    active: activeObj.name,
    activeId: activeObj.id,
    activeSlug: activeObj.slug,
    activeBrand: activeRecord.brand,
    activeRecord,
    workspace: activeRecord,
    detected: detected || null,
    ...(userLabel ? { userLabel } : {}),
    ...syncEnvelope,
    workspaces,
  };
}

function saveActiveWorkspace(nameOrId, { homeDir = os.homedir(), fsImpl = fs, detectedHint = "", overrides = null } = {}) {
  const inputObj = nameOrId && typeof nameOrId === "object" ? nameOrId : null;
  const rawClean = inputObj
    ? String(inputObj.name || inputObj.brand || inputObj.slug || inputObj.id || "").trim()
    : String(nameOrId || "").trim();
  const hasCustomInputTenant = Boolean(inputObj && inputObj.tenant_id && inputObj.tenant_id !== "tnt_aitherium");
  const clean = (!hasCustomInputTenant && /^aither$/i.test(rawClean)) ? "Aitherium" : rawClean;
  const current = loadAitherWorkspaces({ homeDir, fsImpl, detectedHint });
  const match = current.workspaces.find(
    (w) => w.name.toLowerCase() === clean.toLowerCase()
      || w.slug === clean.toLowerCase()
      || w.id.toLowerCase() === clean.toLowerCase()
      || (w.brand && w.brand.toLowerCase() === clean.toLowerCase()),
  ) || (clean ? buildCanonicalWorkspaceRecord(inputObj || clean) : null);
  if (!match) return current;

  const extra = {
    ...(inputObj || {}),
    ...(overrides && typeof overrides === "object" ? overrides : {}),
  };
  delete extra.layout_mode;
  delete extra.top_bar_mode;
  const nowIso = new Date().toISOString();
  const record = buildCanonicalWorkspaceRecord(match, { ...extra, updated_at: nowIso });
  // Ensure layout_mode never lives in workspace.json
  delete record.layout_mode;

  const aitherDir = path.join(homeDir, ".aither");
  const awnixDir = path.join(homeDir, ".config", "awnix");
  const workspaceFile = path.join(aitherDir, "workspace.json");
  const cfgWorkspaceFile = path.join(awnixDir, "workspace.json");
  const syncStateFile = path.join(awnixDir, "workspace-sync.json");
  const activeFile = path.join(aitherDir, "active-workspace.json");
  const tenantFile = path.join(aitherDir, "desk-tenant.json");
  const desktopCfgFile = path.join(awnixDir, "desktop.json");

  try {
    writeJsonWithFs(fsImpl, workspaceFile, record);
  } catch { /* ignore */ }

  try {
    writeJsonWithFs(fsImpl, cfgWorkspaceFile, record);
  } catch { /* ignore */ }

  try {
    let prevSync = {};
    if (fsImpl.existsSync(syncStateFile)) {
      const parsed = JSON.parse(fsImpl.readFileSync(syncStateFile, "utf8"));
      if (parsed && typeof parsed === "object") prevSync = parsed;
    }
    writeJsonWithFs(fsImpl, syncStateFile, {
      schema_version: 1,
      ...prevSync,
      active_slug: record.slug,
      last_sync_status: prevSync.last_sync_status || "local-only",
      pending_changes: true,
      error: null,
      updated_at: nowIso,
    });
  } catch { /* ignore */ }

  try {
    writeJsonWithFs(fsImpl, activeFile, {
      id: record.id,
      name: record.name,
      brand: record.brand,
      slug: record.slug,
      tenant_id: record.tenant_id,
      portal_url: record.portal_url,
      api_base_url: record.api_base_url,
      oidc_issuer: record.oidc_issuer,
      accent: record.accent,
      updatedAt: nowIso,
    });
  } catch { /* ignore */ }

  try {
    const isTenantScoped = Boolean(record.slug !== "aitherium" && record.tenant_id && record.tenant_id !== "tnt_aitherium");
    if (isTenantScoped) {
      let host = `${record.slug}.aitherium.com`;
      let origin = record.portal_url;
      try {
        const u = new URL(record.portal_url);
        host = u.hostname;
        origin = u.origin;
      } catch { /* keep default host */ }
      let existingTenant = {};
      try {
        if (fsImpl.existsSync(tenantFile)) {
          const parsed = JSON.parse(fsImpl.readFileSync(tenantFile, "utf8"));
          if (parsed && typeof parsed === "object" && (!parsed.host || parsed.host === host || parsed.tenant_id === record.tenant_id)) {
            existingTenant = parsed;
          }
        }
      } catch { /* ignore */ }
      writeJsonWithFs(fsImpl, tenantFile, {
        ...existingTenant,
        host,
        origin,
        name: record.brand || record.name,
        brand: record.brand,
        brand_subtitle: record.brand_subtitle,
        slug: record.slug,
        tenant_id: record.tenant_id,
        portal_url: record.portal_url,
        api_base_url: record.api_base_url,
        oidc_issuer: record.oidc_issuer,
        accent: record.accent,
        source: "workspace-switcher",
        updated_at: nowIso,
      });
    } else if (fsImpl.existsSync(tenantFile)) {
      try {
        const prevTenant = JSON.parse(fsImpl.readFileSync(tenantFile, "utf8"));
        if (prevTenant && (prevTenant.source === "workspace-switcher" || prevTenant.source === "owner-switch" || prevTenant.tenant_id === "tnt_aitherium")) {
          fsImpl.unlinkSync?.(tenantFile);
        }
      } catch { /* ignore */ }
    }
  } catch { /* ignore */ }

  try {
    if (fsImpl.existsSync(desktopCfgFile)) {
      const prevCfg = JSON.parse(fsImpl.readFileSync(desktopCfgFile, "utf8"));
      if (prevCfg && typeof prevCfg === "object") {
        // Preserve device-local layout_mode and top_bar_mode!
        const nextCfg = {
          ...prevCfg,
          brand: record.brand,
          brand_subtitle: record.brand_subtitle,
          tenant: record.tenant_id,
          portal_url: record.portal_url,
          accent: record.accent,
          theme: record.theme,
        };
        writeJsonWithFs(fsImpl, desktopCfgFile, nextCfg);
      }
    }
  } catch { /* ignore */ }

  return loadAitherWorkspaces({ homeDir, fsImpl, detectedHint });
}

function readVirtualDesktopsWin32() {
  if (process.platform !== "win32") {
    return Promise.resolve(parseVirtualDesktopsRegistry(null));
  }
  const ps = [
    "$p = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\VirtualDesktops'",
    "try {",
    "  $k = Get-ItemProperty -Path $p -ErrorAction Stop",
    "  $ids = $k.VirtualDesktopIDs",
    "  $cur = $k.CurrentVirtualDesktop",
    "  $curGuid = if ($cur -and $cur.Length -eq 16) { ([guid][byte[]]$cur).ToString('B').ToUpper() } else { '' }",
    "  $list = @()",
    "  if ($ids -and $ids.Length -ge 16) {",
    "    for ($i = 0; $i -le ($ids.Length - 16); $i += 16) {",
    "      $g = ([guid][byte[]]$ids[$i..($i+15)]).ToString('B').ToUpper()",
    "      $nm = ''",
    "      try { $nm = (Get-ItemProperty -Path \"$p\\Desktops\\$g\" -Name Name -ErrorAction Stop).Name } catch {}",
    "      $list += @{ guid = $g; name = [string]$nm }",
    "    }",
    "  }",
    "  @{ desktops = $list; current = $curGuid } | ConvertTo-Json -Compress -Depth 4",
    "} catch { '{\"desktops\":[]}' }",
  ].join("\n");
  return runCmdAsync("powershell.exe", ["-NoProfile", "-Command", ps], 2500)
    .then((out) => parseVirtualDesktopsRegistry(out))
    .catch(() => parseVirtualDesktopsRegistry(null));
}

function sendWinCtrlArrowWin32(dir, steps = 1) {
  if (process.platform !== "win32") return Promise.resolve(false);
  const vk = dir === "left" ? "0x25" : "0x27";
  const n = Math.max(1, Math.min(12, Number(steps) || 1));
  const ps = [
    "Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class AwVds { [DllImport(\"user32.dll\")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra); }'",
    `$ext = [UIntPtr]::new(0x41495448); for ($i=0; $i -lt ${n}; $i++) { [AwVds]::keybd_event(0x5B,0,1,$ext); [AwVds]::keybd_event(0xA2,0,0,$ext); Start-Sleep -Milliseconds 16; [AwVds]::keybd_event(${vk},0,1,$ext); Start-Sleep -Milliseconds 24; [AwVds]::keybd_event(${vk},0,3,$ext); Start-Sleep -Milliseconds 16; [AwVds]::keybd_event(0xA2,0,2,$ext); [AwVds]::keybd_event(0x5B,0,3,$ext); if ($i + 1 -lt ${n}) { Start-Sleep -Milliseconds 135 } }`,
  ].join("; ");
  return runCmdAsync("powershell.exe", ["-NoProfile", "-Command", ps], 3500).then(() => true).catch(() => false);
}

function sendWinCtrlD() {
  if (process.platform !== "win32") return Promise.resolve(false);
  const ps = [
    "Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class AwVdk { [DllImport(\"user32.dll\")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra); }'",
    "$ext = [UIntPtr]::new(0x41495448); [AwVdk]::keybd_event(0x5B,0,1,$ext); [AwVdk]::keybd_event(0xA2,0,0,$ext); Start-Sleep -Milliseconds 16; [AwVdk]::keybd_event(0x44,0,0,$ext); Start-Sleep -Milliseconds 24; [AwVdk]::keybd_event(0x44,0,2,$ext); Start-Sleep -Milliseconds 16; [AwVdk]::keybd_event(0xA2,0,2,$ext); [AwVdk]::keybd_event(0x5B,0,3,$ext)",
  ].join("; ");
  return runCmdAsync("powershell.exe", ["-NoProfile", "-Command", ps], 2500).then(() => true).catch(() => false);
}

const STRATAGEM_WIN_COMMANDS = Object.freeze({
  call_aitherchat: "spirit.aither",
  call_council: "app.cmdctr",
  call_copilot: "shell.sidecar",
  call_dictate: "input.dictate",
  call_agent_do: "agent.do",
  call_pillars: "app.pillars",
  call_decisions: "inbox.open",
  call_radial: "radial.open",
  call_palette: "launcher.open",
  call_strata: "files.open",
  call_read_aloud: "read.aloud",
  call_magnify: "app.magnify",
  call_screenshot: "snip.region",
  call_lock: "power.lock",
  spirit_aither: "spirit.aither",
  spirit_atlas: "spirit.atlas",
  spirit_demiurge: "spirit.demiurge",
  spirit_lyra: "spirit.lyra",
  spirit_iris: "spirit.iris",
  spirit_vera: "spirit.vera",
  spirit_saga: "spirit.saga",
  spirit_hera: "spirit.hera",
  spirit_pulse: "app.pulse",
  spirit_posture: "shell.model-posture",
  tac_dock: "shell.autohide-left",
  tac_recall: "shell.toggle",
  tac_snap_l: "input.key.desktop_prev",
  tac_snap_r: "input.key.desktop_next",
  tac_fs_iso: "input.key.f11",
  tac_layout: "shell.hotbar",
  tac_scrubber: "launcher.open",
  cap_record: "record.region",
  cap_snip: "snip.region",
  cap_vision: "orb.ask-screen",
  cap_magnify: "app.magnify",
  cap_read: "read.aloud",
  cap_clip: "app.clip",
});

function loadStratagems(rootDir = path.join(__dirname, "..")) {
  const candidates = [
    path.join(rootDir, "vendor", "stratagems.json"),
    path.join(__dirname, "..", "vendor", "stratagems.json"),
  ];
  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) {
        const parsed = JSON.parse(fs.readFileSync(p, "utf8"));
        if (parsed && Array.isArray(parsed.stratagems)) return parsed;
      }
    } catch { /* ignore */ }
  }
  return { version: 1, banks: [], stratagems: [] };
}

const MESH_TARGETS = Object.freeze(["auto", "server", "pc", "laptop", "workstation", "phone"]);
const MESH_POSTURES = Object.freeze(["fleet-multi", "heavy-moe", "creator", "quiet"]);
const ANDROID_CLUSTERS = Object.freeze(["Home", "Agents", "Make", "Community", "You", "Fleet", "Market", "More"]);
const WEAR_PALETTES = Object.freeze({
  aither: { name: "Aither", preset: "aither", bg_base: "#111214", bg_surface: "#16181c", accent_primary: "#6ea8fe", accent_secondary: "#9096a2" },
  hearth: { name: "Hearth", preset: "hearth", bg_base: "#0A0604", bg_surface: "#140C08", accent_primary: "#FF8950", accent_secondary: "#F59E0B" },
  violet: { name: "Violet", preset: "violet", bg_base: "#090812", bg_surface: "#110f1f", accent_primary: "#907AE9", accent_secondary: "#38BDF8" },
  gold: { name: "Obsidian Gold", preset: "gold", bg_base: "#0D1117", bg_surface: "#111827", accent_primary: "#F4B740", accent_secondary: "#3B82F6" },
  fairies: { name: "FAIRIES", preset: "fairies", bg_base: "#0B0D12", bg_surface: "#121620", accent_primary: "#F4B740", accent_secondary: "#38BDF8" },
});

function readJsonObjSafe(filePath, fsImpl = fs) {
  try {
    if (filePath && fsImpl.existsSync(filePath)) {
      const parsed = JSON.parse(fsImpl.readFileSync(filePath, "utf8"));
      if (parsed && typeof parsed === "object") return parsed;
    }
  } catch { /* ignore */ }
  return {};
}

function normalizeMeshTarget(raw, fallback = "auto") {
  const s = String(raw || "").trim().toLowerCase();
  if (MESH_TARGETS.includes(s)) return s;
  if (s === "gpu-server" || s === "gpu") return "server";
  if (s === "desktop") return "pc";
  if (s === "local" || s === "device" || s === "this-phone" || s === "this-device") return "phone";
  if (fallback === "" || fallback === null) return "";
  return MESH_TARGETS.includes(fallback) ? fallback : "auto";
}

function readDevicePolicy({ homeDir = os.homedir(), fsImpl = fs } = {}) {
  const aitherDir = path.join(homeDir, ".aither");
  const consent = readJsonObjSafe(path.join(aitherDir, "hearth-consent.json"), fsImpl);
  const devPol = readJsonObjSafe(path.join(aitherDir, "device-policy.json"), fsImpl);
  const auth = readJsonObjSafe(path.join(aitherDir, "auth.json"), fsImpl);
  const deskCfg = readJsonObjSafe(path.join(homeDir, ".config", "awnix", "desktop.json"), fsImpl);

  let profileKind = String(consent.profile_kind || devPol.profile_kind || deskCfg.profile_kind || "").trim().toLowerCase();
  if (!profileKind) {
    const profName = String(auth.active_profile || "");
    const prof = (auth.profiles && typeof auth.profiles === "object") ? (auth.profiles[profName] || {}) : {};
    const user = (prof && typeof prof.user === "object") ? prof.user : {};
    profileKind = String(prof.profile_kind || user.profile_kind || auth.profile_kind || "owner").trim().toLowerCase();
  }
  const childDevice = Boolean(
    consent.child_device || devPol.child_device || deskCfg.child_device || auth.child_device || profileKind === "child",
  );
  return {
    child_device: childDevice,
    profile_kind: childDevice ? "child" : (profileKind || "owner"),
    child_restricted: Boolean(childDevice || profileKind === "child"),
  };
}

function readMeshTargetState({ homeDir = os.homedir(), fsImpl = fs } = {}) {
  const raw = readJsonObjSafe(path.join(homeDir, ".aither", "mesh-target.json"), fsImpl);
  const target = normalizeMeshTarget(raw.target || "auto", "auto");
  const rawPosture = String(raw.posture || "fleet-multi").trim().toLowerCase();
  const posture = MESH_POSTURES.includes(rawPosture) ? rawPosture : "fleet-multi";
  return {
    schema_version: 1,
    target,
    posture,
    updated_at: String(raw.updated_at || ""),
  };
}

function writeMeshTargetState({ target, posture } = {}, { homeDir = os.homedir(), fsImpl = fs } = {}) {
  const pol = readDevicePolicy({ homeDir, fsImpl });
  const cur = readMeshTargetState({ homeDir, fsImpl });
  if (pol.child_restricted) {
    return {
      ok: false,
      error: "child_device_restricted",
      detail: "Mesh target and posture switching are disabled on a child/lite device.",
      ...cur,
    };
  }
  let nextTarget = cur.target;
  if (target !== undefined && target !== null) {
    const rawTarget = String(target).trim();
    if (!rawTarget) {
      return { ok: false, error: "invalid mesh target: empty", ...cur };
    }
    const cand = normalizeMeshTarget(rawTarget, "");
    if (!cand || !MESH_TARGETS.includes(cand)) {
      return { ok: false, error: `invalid mesh target: ${target}`, ...cur };
    }
    nextTarget = cand;
  }
  let nextPosture = cur.posture;
  if (posture !== undefined && posture !== null && String(posture).trim() !== "") {
    const candP = String(posture).trim().toLowerCase();
    if (!MESH_POSTURES.includes(candP)) {
      return { ok: false, error: `invalid posture: ${posture}`, ...cur };
    }
    nextPosture = candP;
  }
  const doc = {
    schema_version: 1,
    target: nextTarget,
    posture: nextPosture,
    updated_at: new Date().toISOString(),
  };
  writeJsonWithFs(fsImpl, path.join(homeDir, ".aither", "mesh-target.json"), doc);
  return { ok: true, ...doc };
}

function readWorkerLendingState({ homeDir = os.homedir(), fsImpl = fs } = {}) {
  const raw = readJsonObjSafe(path.join(homeDir, ".aither", "worker-lending.json"), fsImpl);
  const pol = readDevicePolicy({ homeDir, fsImpl });
  const parNum = Number(raw.parallel);
  const parallel = Number.isFinite(parNum) ? Math.max(1, Math.min(4, Math.round(parNum))) : 1;
  return {
    schema_version: 1,
    worker_on: Boolean(raw.worker_on) && !pol.child_restricted,
    kv_lending: Boolean(raw.kv_lending) && !pol.child_restricted,
    only_charging: raw.only_charging === undefined ? true : Boolean(raw.only_charging),
    only_wifi: raw.only_wifi === undefined ? true : Boolean(raw.only_wifi),
    parallel,
    child_restricted: pol.child_restricted,
    updated_at: String(raw.updated_at || ""),
  };
}

function writeWorkerLendingState(updates = {}, { homeDir = os.homedir(), fsImpl = fs } = {}) {
  const pol = readDevicePolicy({ homeDir, fsImpl });
  const cur = readWorkerLendingState({ homeDir, fsImpl });
  if (pol.child_restricted) {
    return {
      ok: false,
      error: "child_device_restricted",
      detail: "Worker and KVHolder lending are disabled on a child/lite device.",
      ...cur,
    };
  }
  const u = updates && typeof updates === "object" ? updates : {};
  const parRaw = u.parallel !== undefined ? Number(u.parallel) : cur.parallel;
  const parallel = Number.isFinite(parRaw) ? Math.max(1, Math.min(4, Math.round(parRaw))) : cur.parallel;
  const doc = {
    schema_version: 1,
    worker_on: u.worker_on !== undefined ? Boolean(u.worker_on) : cur.worker_on,
    kv_lending: u.kv_lending !== undefined ? Boolean(u.kv_lending) : cur.kv_lending,
    only_charging: u.only_charging !== undefined ? Boolean(u.only_charging) : cur.only_charging,
    only_wifi: u.only_wifi !== undefined ? Boolean(u.only_wifi) : cur.only_wifi,
    parallel,
    updated_at: new Date().toISOString(),
  };
  writeJsonWithFs(fsImpl, path.join(homeDir, ".aither", "worker-lending.json"), doc);
  return { ok: true, child_restricted: false, ...doc };
}

function readHearthConsentState({ homeDir = os.homedir(), fsImpl = fs } = {}) {
  const raw = readJsonObjSafe(path.join(homeDir, ".aither", "hearth-consent.json"), fsImpl);
  const pol = readDevicePolicy({ homeDir, fsImpl });
  const styleRaw = String(raw.wear_style || "aither").trim().toLowerCase();
  const wear_style = Object.prototype.hasOwnProperty.call(WEAR_PALETTES, styleRaw) ? styleRaw : "aither";
  return {
    schema_version: 1,
    child_device: pol.child_device,
    profile_kind: pol.profile_kind,
    child_restricted: pol.child_restricted,
    calendar_read_only: pol.child_restricted ? false : Boolean(raw.calendar_read_only),
    mail_read_only: pol.child_restricted ? false : Boolean(raw.mail_read_only),
    continuous_voice: pol.child_restricted ? false : Boolean(raw.continuous_voice),
    wear_style,
    updated_at: String(raw.updated_at || ""),
  };
}

function writeHearthConsentState(updates = {}, { homeDir = os.homedir(), fsImpl = fs } = {}) {
  const filePath = path.join(homeDir, ".aither", "hearth-consent.json");
  const raw = readJsonObjSafe(filePath, fsImpl);
  const pol = readDevicePolicy({ homeDir, fsImpl });
  const cur = readHearthConsentState({ homeDir, fsImpl });
  const u = updates && typeof updates === "object" ? updates : {};
  const existingRestricted = Boolean(
    pol.child_restricted
    || cur.child_restricted
    || raw.child_device
    || String(raw.profile_kind || "").trim().toLowerCase() === "child",
  );
  const attemptsClearChild = u.child_device === false
    || (u.profile_kind !== undefined && String(u.profile_kind).trim().toLowerCase() !== "child");
  if (existingRestricted && (attemptsClearChild || u.calendar_read_only === true || u.mail_read_only === true || u.continuous_voice === true)) {
    return {
      ok: false,
      error: "child_device_restricted",
      detail: "Child/lite device restrictions cannot be cleared or bypassed.",
      ...cur,
    };
  }
  const nextChild = existingRestricted ? true : (u.child_device !== undefined ? Boolean(u.child_device) : cur.child_device);
  const nextKind = nextChild ? "child" : String(u.profile_kind || cur.profile_kind || "owner").trim().toLowerCase();
  const restricted = nextChild || nextKind === "child";
  if (restricted && (u.calendar_read_only === true || u.mail_read_only === true || u.continuous_voice === true)) {
    return {
      ok: false,
      error: "child_device_restricted",
      detail: "Calendar, Mail, and continuous assistant switches are disabled on a child/lite device.",
      ...cur,
    };
  }
  const styleCand = String(u.wear_style || cur.wear_style || "aither").trim().toLowerCase();
  const wear_style = Object.prototype.hasOwnProperty.call(WEAR_PALETTES, styleCand) ? styleCand : cur.wear_style;
  const doc = {
    schema_version: 1,
    child_device: nextChild,
    profile_kind: nextKind,
    calendar_read_only: restricted ? false : (u.calendar_read_only !== undefined ? Boolean(u.calendar_read_only) : Boolean(raw.calendar_read_only)),
    mail_read_only: restricted ? false : (u.mail_read_only !== undefined ? Boolean(u.mail_read_only) : Boolean(raw.mail_read_only)),
    continuous_voice: restricted ? false : (u.continuous_voice !== undefined ? Boolean(u.continuous_voice) : Boolean(raw.continuous_voice)),
    wear_style,
    updated_at: new Date().toISOString(),
  };
  writeJsonWithFs(fsImpl, filePath, doc);
  return { ok: true, child_restricted: restricted, ...doc };
}

function normalizePairCode(raw) {
  const s = String(raw || "").trim();
  if (!s) return null;
  if (s.includes("://")) {
    try {
      const u = new URL(s);
      const scheme = u.protocol.replace(/:$/, "").toLowerCase();
      const host = u.hostname.toLowerCase();
      const p = (u.pathname || "/").replace(/\/+$/, "") || "/";
      if (scheme === "aither") {
        if (host !== "link") return null;
      } else if (scheme === "https") {
        if (u.port) return null;
        if (!(host === "aitherium.com" || host.endsWith(".aitherium.com"))) return null;
        if (p !== "/auth/device" && p !== "/link") return null;
      } else {
        return null;
      }
      const cand = u.searchParams.get("user_code") || u.searchParams.get("code") || "";
      return normalizePairCode(cand);
    } catch {
      return null;
    }
  }
  const cleaned = s.replace(/[-\s\u2011\u2013]/g, "").toUpperCase();
  if (!/^[A-Z0-9]{8}$/.test(cleaned)) return null;
  return `${cleaned.slice(0, 4)}-${cleaned.slice(4)}`;
}

function buildDeviceLinkUrl(code) {
  const norm = normalizePairCode(code);
  return norm ? `https://app.aitherium.com/auth/device?code=${norm}` : "";
}

async function submitDevicePairCode(raw, {
  homeDir = os.homedir(),
  fsImpl = fs,
  fetchImpl = globalThis.fetch,
  openExternal = null,
} = {}) {
  const pol = readDevicePolicy({ homeDir, fsImpl });
  if (pol.child_restricted) {
    return {
      ok: false,
      error: "child_device_restricted",
      detail: "A grown-up in your family links new devices. Ask them to approve the code.",
    };
  }
  const code = normalizePairCode(raw);
  if (!code) {
    return { ok: false, error: "invalid_code", detail: "Enter an 8-character device code like ABCD-2345." };
  }
  const linkUrl = buildDeviceLinkUrl(code);
  let token = "";
  try {
    const auth = readJsonObjSafe(path.join(homeDir, ".aither", "auth.json"), fsImpl);
    const profs = auth.profiles && typeof auth.profiles === "object" ? auth.profiles : {};
    for (const k of [auth.active_profile, "api.aitherium.com", "idp.aitherium.com", "portal", ...Object.keys(profs)]) {
      if (!k || k === "local") continue;
      const t = String(profs[k]?.access_token || profs[k]?.token || "").trim();
      if (t) { token = t; break; }
    }
    if (!token) token = String(auth.access_token || auth.token || "").trim();
  } catch { /* ignore */ }

  if (token && typeof fetchImpl === "function") {
    try {
      const res = await fetchImpl("https://app.aitherium.com/api/auth/device-authorize", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ user_code: code }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data?.status === "authorized") {
        const clientName = String(data.client_name || "The device").trim();
        return { ok: true, code, linkUrl, clientName, detail: `${clientName} is signed in.` };
      }
      if (res.status === 400 || res.status === 404) {
        return { ok: false, code, linkUrl, error: `http_${res.status}`, detail: "Code wrong or expired." };
      }
      if (res.status === 401) {
        return { ok: false, code, linkUrl, error: "unauthorized", detail: "Sign in to Aither first." };
      }
      if (res.status === 403) {
        return { ok: false, code, linkUrl, error: "forbidden", detail: String(data?.detail || "Forbidden.") };
      }
    } catch (err) {
      return { ok: false, code, linkUrl, error: "network_error", detail: String(err?.message || err) };
    }
  }
  if (typeof openExternal === "function") {
    try { openExternal(linkUrl); } catch { /* ignore */ }
  }
  return { ok: true, code, linkUrl, handedOff: true, detail: `Opened device link for ${code}.` };
}

module.exports = {
  LEFT_WIDTH,
  LEFT_MINI_WIDTH,
  RIGHT_WIDTH,
  HOSTED_APP_PARTITION,
  WEB_APP_PARTITION,
  DEFAULT_THEME,
  SPIRIT_URLS,
  STRATAGEM_WIN_COMMANDS,
  MESH_TARGETS,
  MESH_POSTURES,
  ANDROID_CLUSTERS,
  WEAR_PALETTES,
  normalizeMeshTarget,
  readDevicePolicy,
  readMeshTargetState,
  writeMeshTargetState,
  readWorkerLendingState,
  writeWorkerLendingState,
  readHearthConsentState,
  writeHearthConsentState,
  normalizePairCode,
  buildDeviceLinkUrl,
  submitDevicePairCode,
  isAitheriumHostedUrl,
  isAitheriumLoginUrl,
  isFirstVisitReturnBounce,
  SEED_DESK_CONSENT_JS,
  partitionForAppUrl,
  mintExternalHandoffUrl,
  parseVirtualDesktopsRegistry,
  detectWorkspaceFromText,
  loadAitherWorkspaces,
  saveActiveWorkspace,
  normalizeThemePayload,
  toAwnixLiveTheme,
  readThemeTimestampMs,
  normalizeLayoutMode,
  normalizeUiShell,
  clampWindowRectToWorkArea,
  isLinuxZenLayout,
  findLinuxBinary,
  buildCanonicalWorkspaceRecord,
  loadStratagems,
  shapeGenesisExpeditions,
  findAvatarPortraitDataUrl,
  detectAudioFormat,
  readHostTelemetry,
  resolveAwkitSurface,
  isUnifiedLinuxShellEnabled,
  createEncasingShell,
};
