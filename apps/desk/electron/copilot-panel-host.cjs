"use strict";

/**
 * copilot-panel-host.cjs -- hosts and resolves the real awcopilot sidepanel UI
 * inside AitherBrowser across Linux (awnix :9446), Windows, and macOS (:47931).
 *
 * Pure Node (zero Electron dependencies) so resolution, static asset fencing,
 * and tab/page bridge payloads are asserted directly under `node --test`.
 */

const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const { awconnectDir } = require("./browser-extensions.cjs");

const MISSION_CONTROL_COPILOT_URL = "http://127.0.0.1:9446/copilot/sidepanel.html";
const MIME_TYPES = Object.freeze({
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".ico": "image/x-icon",
});

function isCopilotPanelUrl(url) {
  return /^http:\/\/127\.0\.0\.1:(9446|47931)\/copilot\//i.test(String(url || ""));
}

function probeHttpOk(url, timeoutMs = 800) {
  return new Promise((resolve) => {
    let req;
    try {
      req = http.request(url, { method: "HEAD", timeout: timeoutMs }, (res) => {
        res.resume();
        resolve(res.statusCode >= 200 && res.statusCode < 400);
      });
    } catch {
      return resolve(false);
    }
    req.on("timeout", () => { req.destroy(); resolve(false); });
    req.on("error", () => resolve(false));
    req.end();
  });
}

/**
 * Resolve the live awcopilot URL for AitherBrowser's right panel:
 *   1. Explicit env override DESK_AWCOPILOT_URL (must be loopback http://127.0.0.1:...)
 *   2. awnix-mission-control-server (http://127.0.0.1:9446/copilot/sidepanel.html)
 *   3. awdesk's own loopback bridge (http://127.0.0.1:<bridgePort>/copilot/sidepanel.html)
 *      whenever an unpacked awcopilot/awconnect bundle exists on disk (Win/Mac/Linux parity).
 */
async function resolveAwcopilotUrl({
  env = process.env,
  bridgePort = 47931,
  probe = probeHttpOk,
  bundleDir = null,
} = {}) {
  if (String((env && env.DESK_SIMPLE_PANEL) || "") === "1") return null;
  const override = String((env && env.DESK_AWCOPILOT_URL) || "").trim();
  if (/^http:\/\/127\.0\.0\.1:\d+\//i.test(override)) {
    if (await probe(override, 900)) return override;
  }
  if (await probe(MISSION_CONTROL_COPILOT_URL, 700)) {
    return MISSION_CONTROL_COPILOT_URL;
  }
  const dir = bundleDir != null ? bundleDir : awconnectDir({ env });
  if (dir && fs.existsSync(path.join(dir, "sidepanel.html"))) {
    const localUrl = `http://127.0.0.1:${Number(bridgePort) || 47931}/copilot/sidepanel.html`;
    if (await probe(localUrl, 700)) return localUrl;
  }
  return null;
}

/**
 * Standalone chrome.* fallback shim injected when awdesk serves sidepanel.html
 * directly (Windows/macOS/Linux without :9446). Preserves any real `window.chrome.tabs`
 * or `window.chrome.scripting` already installed by AitherBrowser's preload!
 */
const STANDALONE_SHIM_SCRIPT = `<script id="awdesk-copilot-chrome-shim">
(function(){
  if (typeof window === "undefined") return;
  var c = window.chrome = window.chrome || {};
  function mkEvent(){
    var ls = [];
    return {
      addListener: function(fn){ if (typeof fn === "function" && ls.indexOf(fn) < 0) ls.push(fn); },
      removeListener: function(fn){ var i = ls.indexOf(fn); if (i >= 0) ls.splice(i, 1); },
      hasListener: function(fn){ return ls.indexOf(fn) >= 0; },
      _emit: function(){ var a = arguments; ls.slice().forEach(function(fn){ try { fn.apply(null, a); } catch(_){} }); }
    };
  }
  function mkArea(storeObj, prefix, areaName, onChanged){
    function readKey(k){ try { var raw = storeObj.getItem(prefix + k); return raw === null ? undefined : JSON.parse(raw); } catch(_) { return undefined; } }
    return {
      get: function(keys, cb){
        var out = {};
        try {
          if (keys == null) {
            for (var i = 0; i < storeObj.length; i++) {
              var fk = storeObj.key(i);
              if (fk && fk.indexOf(prefix) === 0) { var sk = fk.slice(prefix.length); var v = readKey(sk); if (v !== undefined) out[sk] = v; }
            }
          } else if (typeof keys === "string") { var v1 = readKey(keys); if (v1 !== undefined) out[keys] = v1; }
          else if (Array.isArray(keys)) { keys.forEach(function(k){ var v2 = readKey(k); if (v2 !== undefined) out[k] = v2; }); }
          else if (typeof keys === "object") { Object.keys(keys).forEach(function(k){ var v3 = readKey(k); out[k] = v3 !== undefined ? v3 : keys[k]; }); }
        } catch(_) {}
        if (typeof cb === "function") { try { cb(out); } catch(_) {} }
        return Promise.resolve(out);
      },
      set: function(items, cb){
        var changes = {};
        try { Object.keys(items || {}).forEach(function(k){ var o = readKey(k); storeObj.setItem(prefix + k, JSON.stringify(items[k])); changes[k] = { oldValue: o, newValue: items[k] }; }); } catch(_) {}
        if (onChanged && Object.keys(changes).length) onChanged._emit(changes, areaName);
        if (typeof cb === "function") { try { cb(); } catch(_) {} }
        return Promise.resolve();
      },
      remove: function(keys, cb){
        var arr = Array.isArray(keys) ? keys : [keys];
        try { arr.forEach(function(k){ storeObj.removeItem(prefix + k); }); } catch(_) {}
        if (typeof cb === "function") { try { cb(); } catch(_) {} }
        return Promise.resolve();
      },
      clear: function(cb){
        try {
          var rm = [];
          for (var i = 0; i < storeObj.length; i++) { var fk = storeObj.key(i); if (fk && fk.indexOf(prefix) === 0) rm.push(fk); }
          rm.forEach(function(fk){ storeObj.removeItem(fk); });
        } catch(_) {}
        if (typeof cb === "function") { try { cb(); } catch(_) {} }
        return Promise.resolve();
      }
    };
  }
  if (!c.storage || !c.storage.local) {
    var onChanged = mkEvent();
    var localArea = mkArea(window.localStorage, "awdesk_copilot_local:", "local", onChanged);
    var sessArea = mkArea(window.sessionStorage, "awdesk_copilot_session:", "session", onChanged);
    c.storage = c.storage || {};
    c.storage.local = c.storage.local || localArea;
    c.storage.session = c.storage.session || sessArea;
    c.storage.sync = c.storage.sync || localArea;
    c.storage.onChanged = c.storage.onChanged || onChanged;
  }
  if (!c.runtime) c.runtime = {};
  if (!c.runtime.id) c.runtime.id = "awdesk-embedded-copilot";
  if (!c.runtime.getURL) c.runtime.getURL = function(p){ return "/copilot/" + String(p || "").replace(/^\\/+/, ""); };
  if (!c.runtime.getManifest) c.runtime.getManifest = function(){ return { name: "awcopilot", version: "5.2.0", manifest_version: 3 }; };
  if (!c.runtime.onMessage) c.runtime.onMessage = mkEvent();
  if (!c.runtime.sendMessage) c.runtime.sendMessage = function(_m, cb){ var r = { ok: false, standalone: true }; if (typeof cb === "function") cb(r); return Promise.resolve(r); };
  if (!c.windows) c.windows = { WINDOW_ID_CURRENT: -2, getCurrent: function(cb){ var w = { id: 1, focused: true }; if (typeof cb === "function") cb(w); return Promise.resolve(w); }, getAll: function(cb){ if (typeof cb === "function") cb([]); return Promise.resolve([]); }, onFocusChanged: mkEvent() };
  if (!c.permissions) c.permissions = { contains: function(_p, cb){ if (typeof cb === "function") cb(true); return Promise.resolve(true); }, request: function(_p, cb){ if (typeof cb === "function") cb(true); return Promise.resolve(true); }, remove: function(_p, cb){ if (typeof cb === "function") cb(false); return Promise.resolve(false); }, onAdded: mkEvent(), onRemoved: mkEvent() };
  if (!c.alarms) c.alarms = { create: function(){}, clear: function(){ return Promise.resolve(true); }, onAlarm: mkEvent() };
  if (!c.cookies) c.cookies = { get: function(){ return Promise.resolve(null); }, getAll: function(){ return Promise.resolve([]); } };
  if (!c.management) c.management = { getSelf: function(){ return Promise.resolve({ id: "awdesk-embedded-copilot", installType: "normal" }); } };
  (function hydrateSession(){
    function applySession(d){
      if (!d || typeof d !== "object" || !c.storage || !c.storage.local) return;
      var patch = {};
      if (d.adk_token) patch.awc_adk_token = d.adk_token;
      if (d.harness_token) patch.awc_harness_token = d.harness_token;
      if (d.token) patch.awc_auth = { user_bearer: d.token, expires_at: Date.now() + 86400000, source: "desk", user: d.user || {} };
      if (Object.keys(patch).length) c.storage.local.set(patch);
    }
    var ipcSession = (c.identity && typeof c.identity.aitherDeskSession === "function")
      ? function(){ return Promise.resolve(c.identity.aitherDeskSession()); }
      : (window.aitherShell && typeof window.aitherShell.deskSession === "function")
        ? function(){ return Promise.resolve(window.aitherShell.deskSession()); }
        : null;
    if (ipcSession) {
      ipcSession().then(applySession).catch(function(){});
      return;
    }
    var getBearer = function(){
      if (window.aitherShell && typeof window.aitherShell.harnessToken === "function") {
        return Promise.resolve(window.aitherShell.harnessToken())
          .then(function(t){ return String(t || "").trim(); })
          .catch(function(){ return ""; });
      }
      return new Promise(function(resolve){
        if (!c.storage || !c.storage.local || typeof c.storage.local.get !== "function") return resolve("");
        c.storage.local.get("awc_harness_token", function(items){
          resolve(String((items && items.awc_harness_token) || "").trim());
        });
      });
    };
    getBearer().then(function(tok){
      if (!tok) return null;
      return fetch("/api/copilot-session", {
        credentials: "same-origin",
        cache: "no-store",
        headers: { Authorization: "Bearer " + tok }
      }).then(function(r){ return r.ok ? r.json() : null; });
    }).then(applySession).catch(function(){});
  })();
})();
</script>`;

/**
 * Safely resolve a `/copilot/<rel>` request inside the unpacked awcopilot dir.
 * Refuses path traversal outside rootDir.
 */
function resolveCopilotAsset(requestPath, { rootDir = awconnectDir(), fsImpl = fs } = {}) {
  if (!rootDir) return null;
  const rawUrl = String(requestPath || "");
  if (rawUrl.includes("\0")) return null;
  const cleanUrl = rawUrl.split("?")[0];
  if (!cleanUrl.startsWith("/copilot/")) return null;
  let rel = cleanUrl.slice("/copilot/".length);
  if (!rel || rel.endsWith("/")) rel += "sidepanel.html";
  try { rel = decodeURIComponent(rel); } catch { return null; }
  if (rel.includes("\0")) return null;
  const rootResolved = path.resolve(rootDir);
  const full = path.resolve(rootResolved, rel);
  if (full !== rootResolved && !full.startsWith(rootResolved + path.sep)) return null;
  try {
    const rootReal = typeof fsImpl.realpathSync === "function" ? fsImpl.realpathSync(rootResolved) : rootResolved;
    const fullReal = typeof fsImpl.realpathSync === "function" ? fsImpl.realpathSync(full) : full;
    if (fullReal !== rootReal && !fullReal.startsWith(rootReal + path.sep)) return null;
    const st = fsImpl.statSync(fullReal);
    if (!st.isFile()) return null;
    const ext = path.extname(fullReal).toLowerCase();
    const contentType = MIME_TYPES[ext] || "application/octet-stream";
    let body = fsImpl.readFileSync(fullReal);
    if (path.basename(fullReal) === "sidepanel.html") {
      const html = body.toString("utf8");
      const injected = html.includes("<head>")
        ? html.replace("<head>", `<head>\n${STANDALONE_SHIM_SCRIPT}`)
        : `${STANDALONE_SHIM_SCRIPT}\n${html}`;
      body = Buffer.from(injected, "utf8");
    }
    return { ok: true, file: fullReal, contentType, body };
  } catch {
    return null;
  }
}

/**
 * Shape AitherBrowser's tabs into Chrome `chrome.tabs.Tab` records for awcopilot.
 */
function formatChromeTabs(tabsList = [], { activeOnly = false } = {}) {
  const out = [];
  for (const t of Array.isArray(tabsList) ? tabsList : []) {
    if (!t || typeof t !== "object") continue;
    if (activeOnly && !t.active) continue;
    const id = Number(t.id);
    if (!Number.isFinite(id)) continue;
    out.push({
      id,
      windowId: 1,
      active: Boolean(t.active),
      highlighted: Boolean(t.active),
      pinned: Boolean(t.pinned),
      url: String(t.url || ""),
      title: String(t.title || t.url || "Tab"),
      status: t.loading ? "loading" : "complete",
    });
  }
  return out;
}

module.exports = {
  MISSION_CONTROL_COPILOT_URL,
  STANDALONE_SHIM_SCRIPT,
  formatChromeTabs,
  isCopilotPanelUrl,
  probeHttpOk,
  resolveAwcopilotUrl,
  resolveCopilotAsset,
};
