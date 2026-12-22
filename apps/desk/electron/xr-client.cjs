"use strict";

/**
 * xr-client — Loopback client for the local `awxr` / `awnix-xr` Spatial XR &
 * Hand-Cam daemon (`http://127.0.0.1:9455`).
 *
 * Every method returns `{ ok: true, ... }` or `{ ok: false, error }` and never
 * throws, so AitherDesk renders an offline daemon as a clean state with a
 * recovery hint instead of crashing the panel.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const DEFAULT_XR_BASE = "http://127.0.0.1:9455";

function readXrToken(homeDir = os.homedir()) {
  for (const rel of [
    path.join(".config", "awxr", "xr-token"),
    path.join(".config", "awnix", "xr-token"),
  ]) {
    const file = path.join(homeDir, rel);
    try {
      if (fs.existsSync(file)) {
        const tok = fs.readFileSync(file, "utf8").trim();
        if (tok) return tok;
      }
    } catch {
      /* ignore unreadable token file */
    }
  }
  return "";
}

function resolveXrBase(env = process.env) {
  const raw = String((env && env.AWXR_URL) || DEFAULT_XR_BASE).trim().replace(/\/+$/, "");
  // Restrict to loopback/private hosts so renderer never steers main to an arbitrary external origin.
  try {
    const u = new URL(raw);
    const h = u.hostname.toLowerCase();
    if (h === "127.0.0.1" || h === "localhost" || h === "::1" || h.startsWith("100.")) {
      return `${u.protocol}//${u.host}`;
    }
  } catch {
    /* fallback below */
  }
  return DEFAULT_XR_BASE;
}

async function xrRequest(route, body = null, opts = {}) {
  const base = opts.base || resolveXrBase();
  const token = opts.token !== undefined ? opts.token : readXrToken();
  const fetchFn = opts.fetchImpl || globalThis.fetch;
  const timeoutMs = Number(opts.timeoutMs || (body === null ? 1500 : 3000));
  if (typeof fetchFn !== "function") {
    return { ok: false, error: "fetch unavailable in this Node runtime" };
  }
  const headers = { "Content-Type": "application/json" };
  if (token) headers["X-Aither-XR-Token"] = token;
  try {
    const res = await fetchFn(`${base}${route}`, {
      method: body === null ? "GET" : "POST",
      headers,
      body: body === null ? undefined : JSON.stringify(body),
      signal: typeof AbortSignal !== "undefined" && AbortSignal.timeout
        ? AbortSignal.timeout(timeoutMs)
        : undefined,
    });
    const text = await res.text();
    let data = null;
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
    if (!res.ok) {
      const msg = (data && (data.error || data.message)) || `HTTP ${res.status}`;
      return { ok: false, status: res.status, error: String(msg) };
    }
    if (!data || typeof data !== "object") {
      return { ok: false, error: `${route} did not return JSON` };
    }
    return data;
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error || "unreachable");
    return { ok: false, error: msg.slice(0, 240) };
  }
}

async function xrSnapshot(opts = {}) {
  const health = await xrRequest("/health", null, { ...opts, timeoutMs: opts.timeoutMs || 1200 });
  if (!health.ok) {
    return {
      ok: false,
      online: false,
      error: health.error || "awxr daemon offline on 127.0.0.1:9455",
      base: opts.base || resolveXrBase(),
    };
  }
  const [status, cam, hud] = await Promise.all([
    xrRequest("/api/xr/status", null, opts),
    xrRequest("/api/xr/cam", null, opts),
    xrRequest("/api/xr/hud", null, opts),
  ]);
  return {
    ok: true,
    online: true,
    base: opts.base || resolveXrBase(),
    service: String(health.service || "awxr"),
    port: Number(health.port || 9455),
    glasses_mode: Boolean(health.glasses_mode),
    status: status.ok ? status : null,
    cam: cam.ok ? cam : null,
    hud: hud.ok ? hud : null,
  };
}

async function xrCamToggle(args = {}, opts = {}) {
  const body = {};
  if (args && typeof args.device === "string" && args.device.trim()) body.device = args.device.trim();
  if (args && typeof args.mirror_x === "boolean") body.mirror_x = args.mirror_x;
  return xrRequest("/api/xr/cam/toggle", body, opts);
}

async function xrCamConfig(args = {}, opts = {}) {
  const body = {};
  if (args && typeof args.device === "string" && args.device.trim()) body.device = args.device.trim();
  if (args && typeof args.mirror_x === "boolean") body.mirror_x = args.mirror_x;
  return xrRequest("/api/xr/cam/config", body, opts);
}

async function xrDisplayMode(mode = "apply", opts = {}) {
  const clean = ["apply", "restore", "virtual-add", "virtual-remove"].includes(String(mode))
    ? String(mode)
    : "apply";
  return xrRequest("/api/xr/display", { mode: clean }, opts);
}

async function xrGesture(action, extra = {}, opts = {}) {
  const act = String(action || "").trim();
  if (!act) return { ok: false, error: "action required" };
  return xrRequest("/api/xr/gesture", { ...(extra && typeof extra === "object" ? extra : {}), action: act }, opts);
}

async function xrMacro(id, opts = {}) {
  const macroId = String(id || "").trim();
  if (!macroId) return { ok: false, error: "macro id required" };
  return xrRequest("/api/xr/macro", { id: macroId }, opts);
}

async function xrWhisper(text, extra = {}, opts = {}) {
  const clean = String(text || "").trim();
  if (!clean) return { ok: false, error: "whisper text required" };
  return xrRequest(
    "/api/xr/hud/whisper",
    {
      text: clean,
      agent: String((extra && extra.agent) || "aither"),
      speak: Boolean(extra && extra.speak),
    },
    opts,
  );
}

async function xrGlance(prompt = "", opts = {}) {
  return xrRequest(
    "/api/xr/glance",
    { prompt: String(prompt || "").trim() || "What am I looking at? Describe concisely.", agent: "aither" },
    opts,
  );
}

async function xrPairInfo(opts = {}) {
  return xrRequest("/api/xr/pair", null, opts);
}

async function xrAdbBridge(serial = "", opts = {}) {
  return xrRequest("/api/xr/adb-bridge", serial ? { serial: String(serial) } : {}, { ...opts, timeoutMs: 8000 });
}

module.exports = {
  DEFAULT_XR_BASE,
  readXrToken,
  resolveXrBase,
  xrRequest,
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
};
