"use strict";
/**
 * widget-rail-win.cjs — Live self-extending declarative taskbar widget rail for Windows Desk.
 *
 * Shares the exact ~/.config/aitheros/widgets.json schema with Linux `awnix-widget-rail`
 * and the `home-ops` awpack. Strictly declarative sources (zero arbitrary shell exec).
 */

const fs = require("fs");
const os = require("os");
const path = require("path");
const http = require("http");
const https = require("https");

const VALID_TONES = new Set(["green", "red", "gold", "warn", "crit", "cyan", "muted", "default"]);

function getConfigPath(override) {
  if (override) return path.resolve(override);
  const env = String(process.env.AITHER_WIDGETS_FILE || "").trim();
  if (env) return path.resolve(env);
  return path.join(os.homedir(), ".config", "aitheros", "widgets.json");
}

function loadConfig(cfgPath) {
  try {
    if (!fs.existsSync(cfgPath)) return { version: 1, widgets: [] };
    const data = JSON.parse(fs.readFileSync(cfgPath, "utf8"));
    if (data && typeof data === "object" && Array.isArray(data.widgets)) return data;
  } catch { /* fallback empty */ }
  return { version: 1, widgets: [] };
}

function extractJsonPath(obj, jp) {
  if (!jp) return obj;
  let cur = obj;
  for (const part of String(jp).split(".")) {
    if (cur && typeof cur === "object" && Object.prototype.hasOwnProperty.call(cur, part)) {
      cur = cur[part];
    } else if (Array.isArray(cur) && /^\d+$/.test(part) && Number(part) < cur.length) {
      cur = cur[Number(part)];
    } else {
      return undefined;
    }
  }
  return cur;
}

function fetchJson(urlStr, headers = {}, timeoutMs = 1500) {
  return new Promise((resolve, reject) => {
    let u;
    try { u = new URL(urlStr); } catch (e) { return reject(e); }
    const mod = u.protocol === "https:" ? https : http;
    const req = mod.request(u, { method: "GET", headers, timeout: timeoutMs }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (c) => { if (body.length < 65536) body += c; });
      res.on("end", () => {
        try { resolve(JSON.parse(body)); } catch (e) { reject(e); }
      });
    });
    req.on("timeout", () => { req.destroy(new Error("timeout")); });
    req.on("error", reject);
    req.end();
  });
}

function loadHaCreds() {
  let url = String(process.env.HA_URL || process.env.HOME_ASSISTANT_URL || "").trim();
  let tok = String(process.env.HA_TOKEN || process.env.HOME_ASSISTANT_TOKEN || "").trim();
  if (url && tok) return { url: url.replace(/\/+$/, ""), token: tok };
  const p = path.join(os.homedir(), ".config", "aitheros", "home_assistant.json");
  try {
    if (fs.existsSync(p)) {
      const d = JSON.parse(fs.readFileSync(p, "utf8"));
      url = url || String(d.url || "").trim();
      tok = tok || String(d.token || "").trim();
    }
  } catch { /* ignore */ }
  return { url: url.replace(/\/+$/, ""), token: tok };
}

function evalRules(val, rules, defaultTone) {
  let tone = VALID_TONES.has(defaultTone) ? defaultTone : "cyan";
  let prefix = "";
  const num = (val !== null && val !== undefined && typeof val !== "boolean" && !Number.isNaN(Number(val)))
    ? Number(val)
    : null;
  for (const r of (Array.isArray(rules) ? rules : [])) {
    if (!r || typeof r !== "object") continue;
    let matched = false;
    if ("eq" in r) {
      matched = String(val) === String(r.eq);
    } else if (num !== null) {
      const conds = [];
      if ("lt" in r) conds.push(num < Number(r.lt));
      if ("lte" in r) conds.push(num <= Number(r.lte));
      if ("gt" in r) conds.push(num > Number(r.gt));
      if ("gte" in r) conds.push(num >= Number(r.gte));
      matched = conds.length > 0 && conds.every(Boolean);
    }
    if (matched) {
      const cand = String(r.tone || tone).toLowerCase();
      if (VALID_TONES.has(cand)) tone = cand;
      if ("prefix" in r) prefix = String(r.prefix);
      break;
    }
  }
  return { tone, prefix };
}

function formatNum(val, precision, unit) {
  if (val === null || val === undefined) return "--";
  const n = Number(val);
  if (!Number.isNaN(n) && typeof val !== "boolean") {
    const s = Number.isInteger(precision)
      ? n.toFixed(precision)
      : (Number.isInteger(n) ? String(n) : n.toFixed(1));
    return `${s}${unit || ""}`;
  }
  return `${val}${unit || ""}`;
}

async function evaluateWidget(w, now = new Date()) {
  const id = String(w.id || "widget");
  const label = String(w.label || id);
  const icon = String(w.icon || "◈");
  const src = (w.source && typeof w.source === "object") ? w.source : {};
  const kind = String(src.kind || "static").toLowerCase();
  const unit = String(src.unit || "");
  const precision = Number.isInteger(src.precision) ? src.precision : null;
  const defaultTone = String(w.tone || src.tone || "cyan").toLowerCase();

  let rawVal = null;
  let display = "";
  let err = "";

  if (kind === "static") {
    rawVal = ("value" in src) ? src.value : (src.text || label);
    display = String(src.text || rawVal);
  } else if (kind === "workday_progress") {
    const startH = Number(src.start_hour ?? 9);
    const endH = Number(src.end_hour ?? 17);
    const curH = now.getHours() + now.getMinutes() / 60;
    const pct = Math.max(0, Math.min(100, ((curH - startH) / Math.max(0.25, endH - startH)) * 100));
    rawVal = Math.round(pct * 10) / 10;
    const filled = Math.round((pct / 100) * 5);
    display = `${"▓".repeat(filled)}${"░".repeat(5 - filled)} ${Math.round(pct)}%`;
  } else if (kind === "file_json") {
    const rawP = String(src.path || "").replace(/^~(?=$|[\\/])/, os.homedir());
    const resolved = rawP ? path.resolve(rawP) : "";
    const home = path.resolve(os.homedir());
    const tmp = path.resolve(os.tmpdir());
    if (resolved && (resolved.startsWith(home) || resolved.startsWith(tmp)) && fs.existsSync(resolved)) {
      try {
        const doc = JSON.parse(fs.readFileSync(resolved, "utf8"));
        rawVal = extractJsonPath(doc, src.json_path || "");
        display = formatNum(rawVal, precision, unit);
      } catch (e) {
        err = String(e.message || e).slice(0, 60);
        display = "--";
      }
    } else {
      err = "file_not_found";
      display = "--";
    }
  } else if (kind === "http_json") {
    const url = String(src.url || "").trim();
    if (url.startsWith("http://127.0.0.1") || url.startsWith("http://localhost") || url.startsWith("https://")) {
      try {
        const doc = await fetchJson(url, { "User-Agent": "AitherWidgetRail/1.0", Accept: "application/json" });
        rawVal = extractJsonPath(doc, src.json_path || "");
        display = formatNum(rawVal, precision, unit);
      } catch (e) {
        err = String(e.message || e).slice(0, 60);
        display = "--";
      }
    } else {
      err = "disallowed_url";
      display = "--";
    }
  } else if (kind === "home_assistant") {
    const entityId = String(src.entity_id || "").trim();
    const { url, token } = loadHaCreds();
    if (url && token && entityId) {
      try {
        const doc = await fetchJson(`${url}/api/states/${encodeURIComponent(entityId)}`, {
          Authorization: `Bearer ${token}`,
          Accept: "application/json",
        });
        rawVal = doc && doc.state;
        const effUnit = unit || String((doc && doc.attributes && doc.attributes.unit_of_measurement) || "");
        display = formatNum(rawVal, precision, effUnit);
      } catch (e) {
        err = String(e.message || e).slice(0, 60);
        display = "--";
      }
    } else {
      err = "ha_unconfigured";
      display = "--";
    }
  } else {
    err = `unknown_kind:${kind}`;
    display = "--";
  }

  let { tone, prefix } = evalRules(rawVal, w.rules, defaultTone);
  if (err && tone !== "red" && tone !== "crit") tone = "muted";
  const text = `${icon} ${prefix}${display}`.trim();
  const tooltip = `${w.tooltip || `${label}: ${prefix}${display}`}${err ? ` (${err})` : ""}`;
  return { id, label, text, tone, tooltip, value: rawVal, error: err };
}

async function evaluateAll(overridePath) {
  const cfgPath = getConfigPath(overridePath);
  const data = loadConfig(cfgPath);
  const enabled = (data.widgets || []).filter((w) => w && typeof w === "object" && w.enabled !== false);
  const out = [];
  for (const w of enabled.slice(0, 4)) {
    out.push(await evaluateWidget(w));
  }
  return out;
}

function undoLastChange(overridePath) {
  const cfgPath = getConfigPath(overridePath);
  const hdir = path.join(path.dirname(cfgPath), "widgets.history");
  try {
    if (!fs.existsSync(hdir)) return { ok: false, error: "no_history_to_undo" };
    const snaps = fs.readdirSync(hdir).filter((f) => /^widgets-\d+\.json$/.test(f)).sort();
    if (!snaps.length) return { ok: false, error: "no_history_to_undo" };
    const latest = path.join(hdir, snaps[snaps.length - 1]);
    fs.copyFileSync(latest, cfgPath);
    fs.unlinkSync(latest);
    return { ok: true, restored: snaps[snaps.length - 1] };
  } catch (e) {
    return { ok: false, error: String(e.message || e) };
  }
}

function watchWidgets(onChange, overridePath) {
  const cfgPath = getConfigPath(overridePath);
  const dir = path.dirname(cfgPath);
  const base = path.basename(cfgPath);
  let timer = null;
  const trigger = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      evaluateAll(cfgPath).then((items) => onChange(items)).catch(() => {});
    }, 150);
  };
  let watcher = null;
  try {
    fs.mkdirSync(dir, { recursive: true });
    watcher = fs.watch(dir, (_evt, fname) => {
      if (!fname || fname === base) trigger();
    });
  } catch { /* fallback to polling only */ }
  return () => {
    if (timer) clearTimeout(timer);
    try { watcher && watcher.close(); } catch { /* ignore */ }
  };
}

module.exports = {
  getConfigPath,
  loadConfig,
  evaluateWidget,
  evaluateAll,
  undoLastChange,
  watchWidgets,
};
