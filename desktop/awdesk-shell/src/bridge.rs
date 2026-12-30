/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Full Electron-parity WebView2 JS Preload Shim (`window.aitherShell`, `window.aitherRadial`, `window.deskBridge`, `window.chrome` MV3 shim, and `aither-host/1`).

#[allow(dead_code)]
pub fn build_awdesk_init_script(window_role: &str, port: u16) -> String {
    build_awdesk_init_script_with_cap(window_role, port, None)
}

#[allow(dead_code)]
pub fn build_awdesk_init_script_with_cap(
    window_role: &str,
    port: u16,
    sidecar_cap: Option<&str>,
) -> String {
    let cap_lit = if matches!(window_role, "right" | "browser-sidecar") {
        sidecar_cap.unwrap_or("")
    } else {
        ""
    };
    format!(
        r##"(function() {{
  if (window.__aitherAwdeskRustShim) return;
  window.__aitherAwdeskRustShim = true;
  const BASE = "http://127.0.0.1:{port}";
  const ROLE = {role:?};
  const SIDECAR_CAP = {cap_lit:?};

  // Must run BEFORE Three.js / R3F creates any WebGL context so gl.readPixels works reliably.
  if (ROLE === "avatar") {{
    try {{
      // Clear any stale vertical offset / oversized persisted transform that would clip Aither's head
      const rawLayout = window.localStorage && window.localStorage.getItem("desk.avatar-layout.v1");
      if (rawLayout) {{
        const parsed = JSON.parse(rawLayout);
        const s0 = parsed && parsed.slot0;
        if (s0 && ((Array.isArray(s0.position) && (Math.abs(Number(s0.position[1]) || 0) > 0.05 || Math.abs(Number(s0.position[0]) || 0) > 0.35)) || Number(s0.scale || 1) > 1.05)) {{
          delete parsed.slot0;
          window.localStorage.setItem("desk.avatar-layout.v1", JSON.stringify(parsed));
        }}
      }}
    }} catch (_e) {{}}
    try {{
      const origGetContext = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function(kind, attrs) {{
        if (kind === "webgl" || kind === "webgl2" || kind === "experimental-webgl") {{
          const next = Object.assign({{}}, attrs || {{}}, {{ alpha: true, preserveDrawingBuffer: true }});
          return origGetContext.call(this, kind, next);
        }}
        return origGetContext.call(this, kind, attrs);
      }};
    }} catch (_e) {{}}
  }}

  const listeners = Object.create(null);
  function addListener(ch, cb) {{
    if (typeof cb !== "function") return () => {{}};
    (listeners[ch] = listeners[ch] || []).push(cb);
    return () => {{
      const arr = listeners[ch];
      if (!arr) return;
      const idx = arr.indexOf(cb);
      if (idx >= 0) arr.splice(idx, 1);
    }};
  }}
  window.__aitherDispatch = function(ch, payload) {{
    const arr = listeners[ch];
    if (!arr) return;
    for (const fn of arr.slice()) {{
      try {{ fn(payload); }} catch (e) {{ console.error("[awdesk-rust]", ch, e); }}
    }}
  }};

  function postNative(type, payload) {{
    try {{
      if (window.ipc && typeof window.ipc.postMessage === "function") {{
        window.ipc.postMessage(JSON.stringify({{ type, role: ROLE, ...(payload || {{}}) }}));
      }}
    }} catch (_e) {{}}
  }}

  async function apiGet(path, fallback) {{
    try {{
      const r = await fetch(BASE + path, {{ cache: "no-store" }});
      if (!r.ok) return fallback;
      return await r.json();
    }} catch (_e) {{
      return fallback;
    }}
  }}

  async function apiPost(path, body, fallback) {{
    try {{
      const r = await fetch(BASE + path, {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify(body || {{}})
      }});
      if (!r.ok) return fallback;
      return await r.json();
    }} catch (_e) {{
      return fallback;
    }}
  }}

  function isPrivateContext() {{
    return window.__aitherTabProfile === "private" || window.__aitherPrivate === true;
  }}

  function isTrustedHostOrigin(originStr) {{
    try {{
      if (!originStr || originStr === "null") return false;
      const u = new URL(String(originStr));
      if (u.protocol !== "http:" && u.protocol !== "https:") return false;
      const h = (u.hostname || "").toLowerCase();
      if (h === "127.0.0.1" || h === "localhost" || h === "::1" || h === "[::1]") return true;
      return (
        h === "aitherium.com" || h.endsWith(".aitherium.com") ||
        h === "aitherium.io" || h.endsWith(".aitherium.io") ||
        h === "a30.run" || h.endsWith(".a30.run") ||
        h === "aith.cloud" || h.endsWith(".aith.cloud")
      );
    }} catch (_e) {{
      return false;
    }}
  }}

  window.__aitherHostProtocol = "aither-host/1";
  window.__aitherIsTrustedHostOrigin = isTrustedHostOrigin;

  // Mathematical DPI & layout telemetry reporter (350ms debounced settle)
  let _metricsTimer = null;
  function postWebviewMetrics() {{
    try {{
      fetch(BASE + "/api/debug/webview-metrics", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify({{
          role: ROLE,
          innerWidth: Number(window.innerWidth) || 0,
          innerHeight: Number(window.innerHeight) || 0,
          devicePixelRatio: Number(window.devicePixelRatio) || 1
        }}),
        keepalive: true
      }}).catch(() => {{}});
    }} catch (_e) {{}}
  }}
  function scheduleWebviewMetrics() {{
    if (_metricsTimer) clearTimeout(_metricsTimer);
    _metricsTimer = setTimeout(postWebviewMetrics, 350);
  }}
  window.addEventListener("DOMContentLoaded", scheduleWebviewMetrics);
  window.addEventListener("load", scheduleWebviewMetrics);
  window.addEventListener("resize", scheduleWebviewMetrics);
  scheduleWebviewMetrics();

  window.aitherShell = {{
    run: (cmd, arg) => {{
      const c = String(cmd || "");
      if (window.ipc && typeof window.ipc.postMessage === "function") {{
        postNative("shell:run", {{ cmd: c, arg }});
      }} else {{
        void apiPost("/commands/run", {{ cmd: c, arg }}, {{ ok: false }});
      }}
    }},
    ask: (prompt, speak, opts) => apiPost("/api/ask", {{
      prompt: String(prompt || ""),
      speak: Boolean(speak),
      ...(opts && typeof opts === "object" ? opts : {{}})
    }}, {{ ok: false, reply: "Offline" }}),
    dictateSubmit: async () => ({{ ok: false, error: "Voice dictation active via :8362" }}),

    getTelemetry: (force = false) => apiGet("/api/telemetry" + (force ? "?force=1" : ""), {{}}),
    onTelemetry: (cb) => addListener("telemetry-update", cb),
    getVolume: (force = false) => apiGet("/api/volume" + (force ? "?force=1" : ""), {{ ok: false, volume: null, muted: false }}),
    getPowerStatus: () => apiGet("/api/power", {{ ok: true, stayAwake: false, wolHosts: [] }}),
    wakeHost: (target) => apiPost("/api/power/wol", {{ target: String(target || "") }}, {{ ok: false }}),
    getRecordingState: () => apiGet("/api/recording", {{ recording: false, paused: false, state: "idle" }}),
    startRecording: (mode = "screen") => apiPost("/api/recording/start", {{ mode: String(mode || "screen") }}, {{ ok: false, recording: false }}),
    stopRecording: () => apiPost("/api/recording/stop", {{}}, {{ ok: false, recording: false }}),
    onRecordingState: (cb) => addListener("recording-state", cb),
    openUserHub: async () => {{ postNative("shell:run", {{ cmd: "shell.user-hub" }}); return {{ ok: true }}; }},
    toggleVisionWatch: async () => {{ postNative("shell:run", {{ cmd: "snip.region" }}); return {{ ok: true }}; }},

    getShellState: () => apiGet("/api/shell/state", {{ layout_mode: "zen", ui_shell: "aitheros", zen: true }}),
    setLayout: async (mode) => {{
      const st = await apiPost("/api/shell/state", {{ layout_mode: String(mode || "zen") }}, {{}});
      postNative("shell:set-layout", {{ mode: String(mode || "zen") }});
      return st;
    }},
    setUiShell: async (shellId) => {{
      const st = await apiPost("/api/shell/state", {{ ui_shell: String(shellId || "aitheros"), layout_mode: "command" }}, {{}});
      postNative("shell:set-ui-shell", {{ shellId: String(shellId || "aitheros") }});
      return st;
    }},
    syncCloudShellPrefs: async () => ({{ ok: true }}),
    toggleZen: async () => {{
      const cur = await apiGet("/api/shell/state", {{ layout_mode: "zen" }});
      const next = (cur.layout_mode === "zen") ? "command" : "zen";
      const st = await apiPost("/api/shell/state", {{ layout_mode: next }}, {{}});
      postNative("shell:set-layout", {{ mode: next }});
      return st;
    }},
    toggleLeftOverlay: async () => {{
      postNative("shell:toggle-left-overlay", {{}});
      return apiGet("/api/shell/state", {{}});
    }},
    setLeftOverlay: async (enabled) => {{
      const st = await apiPost("/api/shell/state", {{ leftOverlay: Boolean(enabled) }}, {{}});
      postNative("shell:state-sync", {{}});
      return st;
    }},
    onShellState: (cb) => addListener("shell-state", cb),

    getVirtualDesktops: (force = false) => apiGet("/api/virtual-desktops" + (force ? "?force=1" : ""), {{ desktops: [{{ index: 1, name: "Desktop 1" }}], activeIndex: 0, count: 1 }}),
    switchDesktop: (index) => apiPost("/api/virtual-desktops/switch", {{ index: Number(index) || 1 }}, null),
    newDesktop: () => apiPost("/api/virtual-desktops/new", {{}}, null),
    onVirtualDesktopsChanged: (cb) => addListener("virtual-desktops-changed", cb),

    getWorkspaces: () => apiGet("/api/workspaces", {{ active: "Aitherium", activeBrand: "Aitherium", activeSlug: "aitherium", userLabel: "David", workspaces: [] }}),
    setWorkspace: async (nameOrId) => {{
      const ws = await apiPost("/api/workspaces/set", {{ name: String(nameOrId || "") }}, {{}});
      postNative("shell:workspace-changed", {{ workspace: ws }});
      return ws;
    }},
    openWorkspaceMenu: async () => {{ postNative("shell:workspace-menu", {{}}); return {{ ok: true }}; }},
    closeWorkspaceMenu: () => postNative("shell:workspace-menu-close", {{}}),
    openWorkspacePortal: (url) => postNative("shell:open-url", {{ url: String(url || "https://app.aitherium.com") }}),
    openExternal: (url) => postNative("shell:open-url", {{ url: String(url || "") }}),
    openUrl: (url) => postNative("shell:open-url", {{ url: String(url || "") }}),
    onWorkspaceChanged: (cb) => addListener("workspace-changed", cb),

    getPulse: () => apiGet("/api/pulse", {{ hosts: [] }}),
    getInbox: () => apiGet("/api/inbox", []),
    answerCard: async (id, key) => {{
      const res = await apiPost("/decisions/" + encodeURIComponent(String(id || "")) + "/answer", {{ key: String(key || "") }}, {{ ok: false }});
      postNative("shell:inbox-refresh", {{ id: String(id || ""), key: String(key || "") }});
      return res;
    }},
    fixCard: async (card, directive) => apiPost("/api/ask", {{ prompt: "Fix decision card " + JSON.stringify(card || {{}}) + " Directive: " + String(directive || "") }}, {{ ok: false }}),

    getWidgets: () => apiGet("/api/widgets", []),
    undoWidget: async () => ({{ ok: true }}),
    onWidgetsChanged: (cb) => addListener("widgets-changed", cb),

    getExpeditions: async () => {{
      const r = await apiGet("/api/expeditions", []);
      return Array.isArray(r) ? r : (Array.isArray(r && r.expeditions) ? r.expeditions : []);
    }},
    getExpeditionDetail: (id) => apiGet("/api/expeditions/" + encodeURIComponent(String(id || "")), null),
    expeditionGateRespond: (id, key, note = "") => apiPost("/api/expeditions/" + encodeURIComponent(String(id || "")) + "/gate", {{ key: String(key || ""), note: String(note || "") }}, {{ ok: false }}),
    expeditionSteer: (id, text) => apiPost("/api/expeditions/" + encodeURIComponent(String(id || "")) + "/steer", {{ text: String(text || "") }}, {{ ok: false }}),
    expeditionAction: (id, action) => apiPost("/api/expeditions/" + encodeURIComponent(String(id || "")) + "/action", {{ action: String(action || "") }}, {{ ok: false }}),
    getInstalledApps: () => apiGet("/api/installed-apps", []),

    getInputState: () => apiGet("/api/input-state", {{ mouse_mode: "off" }}),
    listWindows: () => apiGet("/api/windows", []),
    focusWindow: (hwnd) => apiPost("/api/windows/control", {{ hwnd: String(hwnd || ""), action: "focus" }}, {{ ok: false }}),
    closeWindow: (hwnd) => apiPost("/api/windows/control", {{ hwnd: String(hwnd || ""), action: "close" }}, {{ ok: false }}),
    minimizeWindow: (hwnd) => apiPost("/api/windows/control", {{ hwnd: String(hwnd || ""), action: "minimize" }}, {{ ok: false }}),
    maximizeWindow: (hwnd) => apiPost("/api/windows/control", {{ hwnd: String(hwnd || ""), action: "maximize" }}, {{ ok: false }}),
    controlActiveWindow: (action, hwnd = "") => apiPost("/api/windows/control", {{ hwnd: String(hwnd || ""), action: String(action || "focus") }}, {{ ok: false }}),
    onWindowsChanged: (cb) => addListener("windows-changed", cb),

    loadNotes: async () => (await apiGet("/api/notes", {{ text: "" }})).text || "",
    saveNotes: async (text) => (await apiPost("/api/notes", {{ text: String(text || "") }}, {{ ok: false }})).ok,
    getRolodex: () => apiGet("/api/rolodex", []),
    saveRolodex: async (items) => (await apiPost("/api/rolodex", {{ items: Array.isArray(items) ? items : [] }}, {{ ok: false }})).ok,
    getAvatarUrl: async () => BASE + "/api/avatar/preview",
    getAvatarStageUrl: async () => {{
      const st = await apiGet("/api/avatar/state", null);
      return (st && st.deskVrmAvailable)
        ? (BASE + "/desk-vrm/index.html?model=" + encodeURIComponent(BASE + "/desk-vrm/assets/model-avreg-aither-v2.vrm"))
        : (BASE + "/avatar");
    }},
    getHotbarManifest: () => apiGet("/api/hotbar/manifest", {{ apps: [] }}),
    getStratagems: async () => {{
      const r = await apiGet("/api/stratagems", []);
      return Array.isArray(r) ? r : (Array.isArray(r && r.stratagems) ? r.stratagems : []);
    }},
    deployStratagem: (id, opts = {{}}) => apiPost("/api/stratagems/deploy", {{ id: String(id || ""), ...(opts && typeof opts === "object" ? opts : {{}}) }}, {{ ok: false }}),
    onStratagemState: (cb) => addListener("stratagem-state", cb),

    getTheme: () => apiGet("/api/theme", {{}}),
    setTheme: async (palette) => {{
      const next = await apiPost("/api/theme", palette || {{}}, {{}});
      postNative("shell:theme-changed", {{ palette: next }});
      return next;
    }},
    onTheme: (cb) => addListener("theme", cb),
    onTab: (cb) => addListener("tab", cb),
    onDictateMode: (cb) => addListener("dictate-mode", cb),
    onBubble: (cb) => addListener("bubble", cb),
    onBubbleResolved: (cb) => addListener("bubble-resolved", cb),
    onOsd: (cb) => addListener("osd", cb),
    onHotbarLayer: (cb) => addListener("hotbar-layer", cb),
    onWinFxEvent: (cb) => addListener("winfx-event", cb),

    getMeshStatus: (force = false) => apiGet("/api/mesh/status" + (force ? "?force=1" : ""), {{ installed: false, peers: [] }}),
    pingMeshPeer: (target) => apiPost("/api/mesh/ping", {{ target: String(target || "") }}, {{ ok: false }}),
    runMeshAction: (action) => apiPost("/api/mesh/action", {{ action: String(action || "") }}, {{ ok: false }}),
    appWindowControl: async () => ({{ ok: true }}),

    searchCommandCenter: (q = "") => apiGet("/api/search?q=" + encodeURIComponent(String(q || "")), {{ ok: true, results: [] }}),
    getPageContext: () => isPrivateContext()
      ? Promise.resolve({{ ok: true, private: true, url: "", title: "", selection: "", text_excerpt: "" }})
      : apiGet("/api/browser/page-context", {{ ok: true, url: "", title: "", selection: "", text_excerpt: "" }}),
    getAdblockStatus: () => apiGet("/api/browser/adblock", {{ ok: true, enabled: true, blockedCount: 0 }}),
    getVoiceStatus: () => apiGet("/api/voice/status", {{ ok: false, offline: true }}),
    speak: (text, voice = "") => apiPost("/api/voice/speak", {{ text: String(text || ""), voice: voice || undefined }}, {{ ok: false }}),
    voiceCommand: (transcript) => apiPost("/api/voice/command", {{ transcript: String(transcript || "") }}, {{ ok: false, matched: false }}),
    getClipboard: () => apiGet("/api/clipboard", {{ ok: true, entries: [] }}),
    getPins: () => apiGet("/api/pins", {{ ok: true, pins: [] }}),
    getBoards: () => apiGet("/api/boards", {{ ok: true, boards: [] }}),
    getOobe: () => apiGet("/api/oobe", {{ ok: true, completed: false }}),
    getAvatarState: () => apiGet("/api/avatar/state", {{ ok: true, mode: "both", docked: false }}),

    // Right Sidecar Model Routing, Quota, Edge Workers & Swarm Dispatch (encasing-shell-right.html)
    getModelRoute: () => apiGet("/api/model-route", {{ ok: true, routingMode: "auto", fusionPreset: "sovereign", health: {{}} }}),
    setModelRoute: (opts = {{}}) => apiPost("/api/model-route", opts && typeof opts === "object" ? opts : {{}}, {{ ok: false }}),
    getQuotaStatus: () => apiGet("/api/quota", {{ ok: true, local: {{ requests: 0, tokens: 0 }}, cloud: {{ ok: false, reason: "sovereign" }} }}),
    getEdgeStatus: () => apiGet("/api/edge/status", {{ ok: false, workers: [] }}),
    runEdgeTriage: (opts = {{}}) => apiPost("/api/edge/triage", opts && typeof opts === "object" ? opts : {{}}, {{ ok: false }}),
    getSwarmTelemetry: () => apiGet("/api/swarm/telemetry", {{ ok: false, lanes: {{}} }}),
    dispatchSwarm: (opts = {{}}) => apiPost("/api/swarm/dispatch", opts && typeof opts === "object" ? opts : {{}}, {{ ok: false }}),

    mcSnapshot: () => apiGet("/api/mc/snapshot", {{ ok: true }}),
    mcExec: (cmd) => apiPost("/api/mc/exec", {{ cmd: String(cmd || "") }}, {{ ok: false }}),
    setMeshTarget: (t, p = "") => apiPost("/api/mc/exec", {{ cmd: p ? `mesh.target ${{t}} ${{p}}` : `mesh.target ${{t}}` }}, {{ ok: false }}),
    setWorkerLending: (o = {{}}) => apiPost("/api/mc/exec", {{ cmd: "worker.set " + JSON.stringify(o) }}, {{ ok: false }}),
    submitPairCode: (c = "") => apiPost("/api/mc/exec", {{ cmd: "pair.code " + String(c) }}, {{ ok: false }}),
    setHearthConsent: (o = {{}}) => apiPost("/api/mc/exec", {{ cmd: "hearth.consent " + JSON.stringify(o) }}, {{ ok: false }}),

    getHarnessHealth: () => apiGet("/api/harness/health", {{ ok: false, sessions: 0, daemons: [] }}),
    listHarnessSessions: () => apiGet("/api/harness/sessions", {{ ok: false, sessions: [] }}),
    listSwarms: () => apiGet("/api/harness/swarms", {{ ok: false, swarms: [] }}),
    spawnHarnessSession: (opts) => apiPost("/api/harness/spawn", opts || {{}}, {{ ok: false }}),
    steerHarnessSession: (sessionId, text, daemon = "") => apiPost("/api/harness/steer", {{ sessionId, text, daemon }}, {{ ok: false }}),
    interruptHarnessSession: (sessionId, daemon = "") => apiPost("/api/harness/interrupt", {{ sessionId, daemon }}, {{ ok: false }}),
    pollHarnessEvents: async () => ({{ ok: true, events: [] }}),
    tailHarnessSession: async () => ({{ ok: true, lines: [] }}),
    dispatchHarnessPrompt: (text, opts = {{}}) => apiPost("/api/ask", {{ prompt: text, ...opts }}, {{ ok: false }}),
    probeAwStack: () => apiGet("/api/mc/snapshot", {{ ok: true }}),
    runAwVerb: (verb, arg = "") => apiPost("/api/ask", {{ prompt: String(verb) + " " + String(arg) }}, {{ ok: false }}),
    relayRequest: async (route, opts = {{}}) => {{
      const r = String(route || "");
      const m = String((opts && opts.method) || "GET").toUpperCase();
      return m === "GET" ? apiGet(r, {{ ok: false }}) : apiPost(r, opts.body || {{}}, {{ ok: false }});
    }}
  }};

  window.aitherRadial = {{
    onState: (cb) => addListener("radial:state", cb),
    run: (cmd) => postNative("radial:run", {{ cmd: String(cmd || "") }}),
    close: () => postNative("radial:close", {{}})
  }};

  const _origWindowClose = typeof window.close === "function" ? window.close.bind(window) : null;
  window.close = function() {{
    postNative("panel:close", {{}});
    if (_origWindowClose) {{
      try {{ _origWindowClose(); }} catch (_e) {{}}
    }}
  }};

  // ── Frameless Window Dragging Everywhere (WebView2 ignores -webkit-app-region: drag) ──
  if (ROLE !== "avatar" && ROLE !== "fairy") {{
    const INTERACTIVE_SEL = 'button, a, input, select, textarea, [data-cmd], .icon-btn, .tab, .d-opt, [role="button"], [contenteditable="true"]';
    let titleDragOrigin = null;
    document.addEventListener("mousedown", (e) => {{
      if (e.button !== 0 || !e.target || typeof e.target.closest !== "function") return;
      const dragRegion = e.target.closest('[data-drag-region], .av-hdr, .hdr, .mc-hdr');
      if (!dragRegion) return;
      const hit = e.target.closest(INTERACTIVE_SEL);
      if (hit && !hit.classList.contains("av-title")) return;
      if (hit && hit.classList.contains("av-title")) {{
        titleDragOrigin = {{ x: e.screenX, y: e.screenY }};
        return;
      }}
      e.preventDefault();
      postNative("panel:drag-start", {{}});
    }}, true);
    document.addEventListener("mousemove", (e) => {{
      if (!titleDragOrigin) return;
      if ((e.buttons & 1) === 0) {{
        titleDragOrigin = null;
        return;
      }}
      if (Math.hypot(e.screenX - titleDragOrigin.x, e.screenY - titleDragOrigin.y) >= 4) {{
        titleDragOrigin = null;
        postNative("panel:drag-start", {{}});
      }}
    }}, true);
    document.addEventListener("mouseup", () => {{ titleDragOrigin = null; }}, true);
  }}

  // ── Real awconnect v5.2.2 chrome.* MV3 WebView2 Shim + Host Top Bar ──
  const isAwconnectExt = (typeof location !== "undefined" && String(location.pathname || "").startsWith("/awconnect-ext/"));
  if (ROLE === "right" || ROLE === "browser-sidecar" || isAwconnectExt) {{
    if (!window.chrome || !window.chrome.runtime || !window.chrome.storage) {{
      const makeEvent = () => {{
        const subs = new Set();
        return {{
          addListener: (fn) => {{ if (typeof fn === "function") subs.add(fn); }},
          removeListener: (fn) => {{ subs.delete(fn); }},
          hasListener: (fn) => subs.has(fn),
          _emit: (...args) => {{
            for (const fn of [...subs]) {{
              try {{ fn(...args); }} catch (_e) {{}}
            }}
          }}
        }};
      }};
      const mv3Call = (fn, cb) => {{
        const p = Promise.resolve().then(fn);
        if (typeof cb === "function") p.then((v) => cb(v)).catch(() => cb(undefined));
        return p;
      }};
      const storageOnChanged = makeEvent();
      const memLocalStore = Object.create(null);
      const sessionMap = new Map();

      function makeStorageArea(areaName) {{
        const isLocal = areaName === "local";
        const getVal = (k) => (isLocal ? memLocalStore[k] : sessionMap.get(k));
        const setVal = (k, v) => {{
          if (isLocal) memLocalStore[k] = v;
          else sessionMap.set(k, v);
        }};
        const delVal = (k) => {{
          if (isLocal) delete memLocalStore[k];
          else sessionMap.delete(k);
        }};
        return {{
          get: (keys, cb) => mv3Call(async () => {{
            if (keys == null) {{
              if (isLocal) return Object.assign(Object.create(null), memLocalStore);
              const out = Object.create(null);
              for (const [k, v] of sessionMap.entries()) out[k] = v;
              return out;
            }}
            const res = Object.create(null);
            if (typeof keys === "string") {{
              const v = getVal(keys);
              if (v !== undefined) res[keys] = v;
            }} else if (Array.isArray(keys)) {{
              for (const k of keys) {{
                const v = getVal(String(k));
                if (v !== undefined) res[String(k)] = v;
              }}
            }} else if (typeof keys === "object") {{
              for (const [k, def] of Object.entries(keys)) {{
                const v = getVal(k);
                res[k] = v !== undefined ? v : def;
              }}
            }}
            return res;
          }}, cb),
          set: (items, cb) => mv3Call(async () => {{
            const changes = Object.create(null);
            if (items && typeof items === "object") {{
              for (const [k, v] of Object.entries(items)) {{
                const oldValue = getVal(k);
                setVal(k, v);
                changes[k] = {{ oldValue, newValue: v }};
              }}
              if (Object.keys(changes).length) storageOnChanged._emit(changes, areaName);
            }}
          }}, cb),
          remove: (keys, cb) => mv3Call(async () => {{
            const arr = Array.isArray(keys) ? keys : [keys];
            const changes = Object.create(null);
            for (const k of arr) {{
              const sk = String(k);
              const oldValue = getVal(sk);
              delVal(sk);
              if (oldValue !== undefined) changes[sk] = {{ oldValue }};
            }}
            if (Object.keys(changes).length) storageOnChanged._emit(changes, areaName);
          }}, cb),
          clear: (cb) => mv3Call(async () => {{
            if (isLocal) {{
              for (const k of Object.keys(memLocalStore)) delete memLocalStore[k];
            }} else {{
              sessionMap.clear();
            }}
          }}, cb)
        }};
      }}

      const onMessageEvt = makeEvent();
      const onAlarmEvt = makeEvent();
      const alarmsMap = new Map();
      let cachedLocalSessionRecord = null;
      let localSessionPromise = null;

      async function refreshLocalSession() {{
        if (!SIDECAR_CAP || (ROLE !== "right" && ROLE !== "browser-sidecar")) return null;
        try {{
          const r = await fetch(BASE + "/api/awconnect/local-session", {{
            method: "GET",
            headers: {{ "X-Aither-Sidecar-Cap": SIDECAR_CAP }},
            cache: "no-store"
          }});
          if (!r.ok) return null;
          const res = await r.json();
          if (res && res.ok && res.record && typeof res.record === "object") {{
            const rec = res.record;
            cachedLocalSessionRecord = rec;
            const prev = memLocalStore["awc_auth"];
            memLocalStore["awc_auth"] = rec;
            storageOnChanged._emit({{ awc_auth: {{ oldValue: prev, newValue: rec }} }}, "local");
            return rec;
          }}
        }} catch (_e) {{}}
        return null;
      }}

      if (SIDECAR_CAP && (ROLE === "right" || ROLE === "browser-sidecar")) {{
        localSessionPromise = refreshLocalSession();
      }}

      window.chrome = Object.assign(window.chrome || {{}}, {{
        runtime: {{
          id: "awconnect-local",
          lastError: null,
          getURL: (p = "") => BASE + "/awconnect-ext/" + String(p || "").replace(/^\/+/, ""),
          getManifest: () => ({{
            manifest_version: 3,
            name: "awconnect",
            version: "5.2.2",
            permissions: ["storage", "tabs", "scripting", "alarms", "cookies", "identity", "management"]
          }}),
          reload: () => location.reload(),
          onMessage: onMessageEvt,
          sendMessage: (msg, optsOrCb, maybeCb) => {{
            const cb = typeof optsOrCb === "function" ? optsOrCb : maybeCb;
            return mv3Call(async () => {{
              if (msg && typeof msg === "object") {{
                const op = msg.op || msg.type || "";
                if (op === "awcopilot:sso-token") {{
                  if (!SIDECAR_CAP || (ROLE !== "right" && ROLE !== "browser-sidecar")) {{
                    return {{ ok: false, token: null, record: null }};
                  }}
                  let rec = cachedLocalSessionRecord || memLocalStore["awc_auth"] || null;
                  if (!rec && localSessionPromise) rec = await localSessionPromise;
                  const tok = (rec && typeof rec.user_bearer === "string") ? rec.user_bearer : "";
                  return {{
                    ok: Boolean(tok),
                    token: tok || null,
                    record: rec || null
                  }};
                }}
                if (op === "probe-node") return {{ ok: true, online: true, baseUrl: BASE }};
                if (op === "identity") {{
                  const st = await apiGet("/api/awconnect/status", null);
                  return {{ ok: true, identity: (st && st.sharedAuth && st.sharedAuth.identity) || null }};
                }}
                if (op === "token") return {{ ok: true, token: null }};
                if (op === "thread-get") return {{ ok: true, threadId: "" }};
                if (op === "get-status" || op === "ping") return await apiGet("/api/awconnect/status", {{ ok: true, online: true }});
              }}
              return {{ ok: true }};
            }}, cb);
          }}
        }},
        storage: {{
          local: makeStorageArea("local"),
          session: makeStorageArea("session"),
          onChanged: storageOnChanged
        }},
        tabs: {{
          query: (_info, cb) => mv3Call(async () => {{
            const res = await apiGet("/api/browser/tabs", null);
            const raw = Array.isArray(res) ? res : (Array.isArray(res && res.tabs) ? res.tabs : []);
            if (!raw.length) {{
              return [{{ id: 1, url: BASE + "/aither-page/start", title: "AitherBrowser", active: true, windowId: 1, index: 0 }}];
            }}
            return raw.map((t, idx) => ({{
              id: Number(t.id || (idx + 1)),
              url: String(t.url || ""),
              title: String(t.title || t.url || "Tab"),
              active: Boolean(t.active),
              windowId: 1,
              index: idx
            }}));
          }}, cb),
          create: (props, cb) => mv3Call(async () => {{
            const u = String((props && props.url) || "aither://start");
            const r = await apiPost("/api/browser/open", {{ url: u, profile: "human" }}, {{ ok: true }});
            return {{ id: Number((r && r.id) || Date.now()), url: u, active: true, windowId: 1 }};
          }}, cb),
          remove: (tabIds, cb) => mv3Call(async () => {{
            const arr = Array.isArray(tabIds) ? tabIds : [tabIds];
            for (const id of arr) await apiPost("/api/browser/close", {{ id }}, {{ ok: false }});
          }}, cb),
          captureVisibleTab: (_winId, _opts, cb) => mv3Call(async () => "", cb),
          onUpdated: makeEvent(),
          onActivated: makeEvent(),
          onRemoved: makeEvent()
        }},
        scripting: {{
          executeScript: (_opts, cb) => mv3Call(async () => [], cb),
          getRegisteredContentScripts: (_filter, cb) => mv3Call(async () => [], cb),
          registerContentScripts: (_scripts, cb) => mv3Call(async () => undefined, cb),
          unregisterContentScripts: (_filter, cb) => mv3Call(async () => undefined, cb)
        }},
        windows: {{
          getCurrent: (_opts, cb) => mv3Call(async () => ({{ id: 1, focused: true, type: "normal" }}), typeof _opts === "function" ? _opts : cb),
          getLastFocused: (_opts, cb) => mv3Call(async () => ({{ id: 1, focused: true, type: "normal" }}), typeof _opts === "function" ? _opts : cb),
          getAll: (_opts, cb) => mv3Call(async () => [{{ id: 1, focused: true, type: "normal" }}], typeof _opts === "function" ? _opts : cb),
          create: (opts, cb) => mv3Call(async () => {{
            if (opts && opts.url) await apiPost("/api/browser/open", {{ url: String(opts.url), profile: "human" }}, {{}});
            return {{ id: 1, focused: true }};
          }}, cb),
          update: (_id, _info, cb) => mv3Call(async () => ({{ id: 1, focused: true }}), cb),
          onFocusChanged: makeEvent()
        }},
        alarms: {{
          create: (name, info) => {{
            const key = String(name || "default");
            if (alarmsMap.has(key)) clearTimeout(alarmsMap.get(key));
            const delayMs = Math.max(50, Number((info && info.delayInMinutes) || 1) * 60000);
            const tid = setTimeout(() => onAlarmEvt._emit({{ name: key, scheduledTime: Date.now() }}), delayMs);
            alarmsMap.set(key, tid);
          }},
          clear: (name, cb) => mv3Call(async () => {{
            const key = String(name || "default");
            if (alarmsMap.has(key)) {{ clearTimeout(alarmsMap.get(key)); alarmsMap.delete(key); return true; }}
            return false;
          }}, cb),
          clearAll: (cb) => mv3Call(async () => {{
            for (const tid of alarmsMap.values()) clearTimeout(tid);
            alarmsMap.clear();
            return true;
          }}, cb),
          get: (name, cb) => mv3Call(async () => alarmsMap.has(String(name || "default")) ? {{ name: String(name || "default") }} : undefined, cb),
          getAll: (cb) => mv3Call(async () => [...alarmsMap.keys()].map((name) => ({{ name }})), cb),
          onAlarm: onAlarmEvt
        }},
        cookies: {{
          get: (_details, cb) => mv3Call(async () => null, cb),
          getAll: (_details, cb) => mv3Call(async () => [], cb),
          set: (_details, cb) => mv3Call(async () => null, cb),
          remove: (_details, cb) => mv3Call(async () => null, cb),
          onChanged: makeEvent()
        }},
        identity: {{
          getProfileUserInfo: (_opts, cb) => mv3Call(async () => ({{ email: "", id: "" }}), typeof _opts === "function" ? _opts : cb),
          getAuthToken: (_details, cb) => mv3Call(async () => undefined, cb),
          aitherDeskSession: () => mv3Call(async () => {{
            if (!SIDECAR_CAP || (ROLE !== "right" && ROLE !== "browser-sidecar")) {{
              return {{ token: null }};
            }}
            let rec = cachedLocalSessionRecord || memLocalStore["awc_auth"] || null;
            if (!rec) {{
              rec = await (localSessionPromise || refreshLocalSession());
            }}
            if (!rec || typeof rec !== "object") return {{ token: null }};
            const tok = (typeof rec.user_bearer === "string" && rec.user_bearer.trim())
              ? rec.user_bearer
              : (typeof rec.access_token === "string" ? rec.access_token : "");
            return tok ? {{ ...rec, token: tok, record: rec }} : {{ token: null }};
          }})
        }},
        management: {{
          getSelf: (cb) => mv3Call(async () => ({{ id: "awconnect-local", name: "awconnect", version: "5.2.2", enabled: true }}), cb)
        }},
        permissions: {{
          contains: (_perms, cb) => mv3Call(async () => true, cb),
          request: (_perms, cb) => mv3Call(async () => true, cb),
          remove: (_perms, cb) => mv3Call(async () => true, cb),
          getAll: (cb) => mv3Call(async () => ({{ permissions: ["storage", "tabs", "scripting", "alarms"], origins: ["http://127.0.0.1/*"] }}), cb),
          onAdded: makeEvent(),
          onRemoved: makeEvent()
        }}
      }});
    }}

    if (isAwconnectExt) {{
      const mountAwconnectHostBar = () => {{
        if (!document.body) return;
        const isBrowserSidecar = ROLE === "browser-sidecar";
        const barH = isBrowserSidecar ? 0 : 28;

        // Override sidepanel.html's .awc-app (height 100vh) and #root (min-height 100vh)
        // so the composer at the bottom is NEVER clipped off by the host bar or viewport edge.
        if (!document.getElementById("aither-awc-host-fix")) {{
          const st = document.createElement("style");
          st.id = "aither-awc-host-fix";
          st.textContent = [
            "html, body {{ height: 100% !important; min-height: 0 !important; max-height: 100% !important; overflow: hidden !important; margin: 0 !important; padding: 0 !important; background: #07080B !important; }}",
            "body {{ display: flex !important; flex-direction: column !important; border-left: 1px solid #26324A !important; box-sizing: border-box !important; }}",
            "#root {{ flex: 1 1 0 !important; min-height: 0 !important; height: auto !important; max-height: " + (barH > 0 ? ("calc(100vh - " + barH + "px)") : "100%") + " !important; overflow: hidden !important; display: flex !important; flex-direction: column !important; }}",
            "#root > .awc-app, .awc-app {{ height: 100% !important; max-height: 100% !important; min-height: 0 !important; flex: 1 1 0 !important; overflow: hidden !important; }}",
            "#aither-awc-autohide-btn.active {{ color: #38BDF8 !important; border-color: rgba(56,189,248,0.65) !important; background: rgba(56,189,248,0.14) !important; }}",
          ].join("\n");
          (document.head || document.documentElement).appendChild(st);
        }}

        // Rewrite openAW iframes inside awcopilot Messenger through our host-pinned local frame proxy
        // so X-Frame-Options / frame-ancestors never blocks openAW inside WebView2.
        if (!window.__aitherOpenAwIframeRewriter) {{
          window.__aitherOpenAwIframeRewriter = true;
          const rewriteOpenAwUrl = (raw) => {{
            try {{
              const u = new URL(String(raw || ""), location.href);
              const h = (u.hostname || "").toLowerCase();
              if ((u.protocol === "https:" || u.protocol === "http:") && (h === "www.openaw.org" || h === "openaw.org")) {{
                return BASE + "/api/openaw-frame" + (u.pathname || "/") + (u.search || "");
              }}
            }} catch (_e) {{}}
            return null;
          }};
          const fixIframe = (el) => {{
            if (!el || el.tagName !== "IFRAME") return;
            const cur = el.getAttribute("src") || "";
            const next = rewriteOpenAwUrl(cur);
            if (next && cur !== next) el.setAttribute("src", next);
          }};
          try {{
            const desc = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, "src");
            if (desc && desc.set) {{
              Object.defineProperty(HTMLIFrameElement.prototype, "src", {{
                configurable: true,
                get: desc.get,
                set: function(v) {{
                  const next = rewriteOpenAwUrl(v);
                  return desc.set.call(this, next || v);
                }}
              }});
            }}
          }} catch (_e) {{}}
          try {{
            document.querySelectorAll("iframe").forEach(fixIframe);
            const mo = new MutationObserver((muts) => {{
              for (const m of muts) {{
                if (m.type === "attributes" && m.target && m.target.tagName === "IFRAME") fixIframe(m.target);
                if (m.addedNodes) {{
                  m.addedNodes.forEach((n) => {{
                    if (n && n.tagName === "IFRAME") fixIframe(n);
                    else if (n && n.querySelectorAll) n.querySelectorAll("iframe").forEach(fixIframe);
                  }});
                }}
              }}
            }});
            mo.observe(document.documentElement, {{ childList: true, subtree: true, attributes: true, attributeFilter: ["src"] }});
          }} catch (_e) {{}}
        }}

        if (isBrowserSidecar || document.getElementById("aither-awc-hostbar")) return;

        const bar = document.createElement("div");
        bar.id = "aither-awc-hostbar";
        bar.setAttribute("data-drag-region", "1");
        bar.style.cssText = "height:28px;min-height:28px;flex:0 0 28px;display:flex;align-items:center;gap:6px;padding:0 8px 0 10px;background:#0C0E13;border-bottom:1px solid #1C2333;color:#E2E8F0;font:600 11px/1 Inter,'Segoe UI',system-ui,sans-serif;user-select:none;cursor:grab;";

        const dot = document.createElement("span");
        dot.textContent = "✦";
        dot.style.cssText = "color:#38BDF8;font-size:10.5px;pointer-events:none;";

        const title = document.createElement("span");
        title.textContent = "awcopilot";
        title.style.cssText = "flex:1;letter-spacing:0.02em;pointer-events:none;";

        const autoBtn = document.createElement("button");
        autoBtn.id = "aither-awc-autohide-btn";
        autoBtn.type = "button";
        autoBtn.className = "icon-btn";
        autoBtn.textContent = "Tab Drawer";
        autoBtn.title = "Toggle Drawable Tab vs Pinned AppBar";
        autoBtn.style.cssText = "all:unset;cursor:pointer;height:20px;padding:0 8px;border-radius:6px;font:600 10.5px/20px Inter,'Segoe UI',sans-serif;color:#94A3B8;background:#101521;border:1px solid #1E2738;";
        const syncAutoBtn = (shellSt) => {{
          if (!shellSt || typeof shellSt !== "object") return;
          const on = Boolean(shellSt.autoHideRight);
          autoBtn.classList.toggle("active", on);
          autoBtn.textContent = on ? "Tab Drawer" : "Pinned";
          autoBtn.style.color = on ? "#38BDF8" : "#94A3B8";
          autoBtn.style.borderColor = on ? "rgba(56,189,248,0.45)" : "#1E2738";
          autoBtn.style.background = on ? "rgba(56,189,248,0.12)" : "#101521";
          autoBtn.title = on
            ? "Drawable Tab mode (click or pull right edge tab to open/close — zero hover auto-open) — click to pin"
            : "Pinned AppBar — click to switch to Drawable Tab mode";
        }};
        autoBtn.addEventListener("click", (ev) => {{
          ev.stopPropagation();
          window.aitherShell.run("shell.autohide-right");
        }});
        window.aitherShell.onShellState(syncAutoBtn);
        window.aitherShell.getShellState().then(syncAutoBtn).catch(() => {{}});

        const closeBtn = document.createElement("button");
        closeBtn.type = "button";
        closeBtn.className = "icon-btn";
        closeBtn.textContent = "✕";
        closeBtn.title = "Close Sidecar";
        closeBtn.style.cssText = "all:unset;cursor:pointer;width:22px;height:20px;border-radius:6px;text-align:center;font:700 11px/20px Inter,'Segoe UI',sans-serif;color:#94A3B8;background:#101521;border:1px solid #1E2738;";
        closeBtn.addEventListener("click", (ev) => {{
          ev.stopPropagation();
          window.aitherShell.run("shell.sidecar-close");
        }});

        bar.append(dot, title, autoBtn, closeBtn);
        document.body.prepend(bar);

        // Wire Left Rail / Top Bar tab commands (Cards -> Decisions, Chat -> Chat, Relay -> Messenger, Harness -> C2 Ops)
        // directly to the real awcopilot sidepanel tab buttons!
        if (!window.__aitherAwcTabListener) {{
          window.__aitherAwcTabListener = true;
          const TAB_MAP = {{
            inbox: "decisions",
            decisions: "decisions",
            connect: "chat",
            chat: "chat",
            relay: "messenger",
            messenger: "messenger",
            harness: "c2 ops",
            c2: "c2 ops",
            ops: "c2 ops",
            system: "c2 ops",
          }};
          window.aitherShell.onTab((tabName) => {{
            const wanted = TAB_MAP[String(tabName || "").trim().toLowerCase()];
            if (!wanted) return;
            const tryClick = () => {{
              const btns = Array.from(document.querySelectorAll("button, [role='tab']"));
              const hit = btns.find((b) => String(b.textContent || "").trim().toLowerCase() === wanted);
              if (hit) {{ hit.click(); return true; }}
              return false;
            }};
            if (!tryClick()) setTimeout(tryClick, 250);
          }});
        }}
      }};
      if (document.readyState === "loading") {{
        document.addEventListener("DOMContentLoaded", mountAwconnectHostBar, {{ once: true }});
      }} else {{
        mountAwconnectHostBar();
      }}
    }}
  }}

  // ── aither-host/1 Protocol Bridge (trusted Aitherium & loopback surfaces only) ──
  const HOST_ALLOWED_CMDS = new Set([
    "awsh.open", "browser.open", "inbox.open", "chat.open",
    "radial.open", "command-center.open", "mission-control",
    "settings.open", "terminal.open"
  ]);
  const HOST_ALLOWED_DAEMON_PREFIXES = [
    "/health", "/api/shell/state", "/api/telemetry", "/api/inbox",
    "/decisions", "/api/harness/", "/api/avatar/", "/api/model-route"
  ];
  window.addEventListener("message", async (ev) => {{
    const msg = ev && ev.data;
    if (!msg || typeof msg !== "object" || typeof msg.__aither !== "string") return;
    if (isPrivateContext() || !isTrustedHostOrigin(ev.origin)) return;
    const replyTarget = ev.source;
    if (!replyTarget || typeof replyTarget.postMessage !== "function") return;
    const reply = (payload) => {{
      try {{ replyTarget.postMessage(payload, ev.origin); }} catch (_e) {{}}
    }};

    switch (msg.__aither) {{
      case "os-hello":
      case "os-ready":
        reply({{
          __aither: "host-hello",
          protocol: "aither-host/1",
          host: "awdesk-shell",
          planes: ["handshake", "context", "identity", "token", "node", "daemon", "command", "desk", "thread"],
          chrome: {{ taskbar: "host" }}
        }});
        break;
      case "os-page-context-request": {{
        const ctx = await apiGet("/api/browser/page-context", null);
        reply({{ __aither: "os-page-context", context: ctx }});
        break;
      }}
      case "os-identity-request": {{
        const awc = await apiGet("/api/awconnect/status", null);
        const ident = (awc && awc.sharedAuth && awc.sharedAuth.identity) ? awc.sharedAuth.identity : null;
        reply({{ __aither: "os-identity", identity: ident }});
        break;
      }}
      case "os-token-request":
        // Never expose raw ~/.aither/auth.json secret tokens across postMessage in awdesk-shell
        reply({{ __aither: "os-token", token: null }});
        break;
      case "os-node-probe":
        reply({{ __aither: "os-local-node", node: {{ online: true, baseUrl: BASE }} }});
        break;
      case "os-daemon-call": {{
        const reqId = msg.reqId;
        const p = String(msg.path || "");
        const method = String(msg.method || "GET").toUpperCase();
        const allowed = HOST_ALLOWED_DAEMON_PREFIXES.some((pfx) => p.startsWith(pfx)) && !p.includes("..");
        if (!allowed) {{
          reply({{ __aither: "os-daemon-result", reqId, ok: false, status: 403, error: "route_not_allowlisted" }});
          break;
        }}
        const data = method === "POST" ? await apiPost(p, msg.body || {{}}, null) : await apiGet(p, null);
        reply({{ __aither: "os-daemon-result", reqId, ok: Boolean(data), status: data ? 200 : 502, data, baseUrl: BASE }});
        break;
      }}
      case "os-command": {{
        const id = String(msg.id || "");
        if (HOST_ALLOWED_CMDS.has(id)) {{
          postNative("shell:run", {{ cmd: id === "awsh.open" ? "terminal.open" : id, arg: msg.args }});
        }}
        break;
      }}
    }}
  }});

  if (ROLE === "avatar" && !window.deskBridge) {{
    const MODEL_URL = BASE + "/desk-vrm/assets/model-avreg-aither-v2.vrm";
    const deskListeners = [];
    let cachedWaitingCount = 0;
    let lastDragStartedAt = 0;
    let lastInteractive = null;
    let lastBoxesSig = "";
    let hasAppReportedBoxes = false;
    let lastAppBoxesAt = 0;
    let lastValidAppBoxes = [];

    const emitDesk = (ev) => {{
      for (const fn of deskListeners.slice()) {{
        try {{ fn(ev); }} catch (_e) {{}}
      }}
    }};

    async function refreshWaitingCount() {{
      try {{
        const arr = await apiGet("/api/inbox", []);
        if (Array.isArray(arr)) cachedWaitingCount = arr.length;
      }} catch (_e) {{}}
    }}
    refreshWaitingCount();

    try {{
      const es = new EventSource(BASE + "/events");
      es.addEventListener("voice", (e) => {{
        try {{
          const d = JSON.parse(e.data || "{{}}");
          const rawAmp = typeof d.level === "number" ? d.level : (typeof d.amplitude === "number" ? d.amplitude : null);
          const speaking = d.speaking === false ? false : Boolean(d.speaking || d.active || Number(rawAmp || 0) > 0.05 || (d.text && String(d.text).trim().length > 0));
          if (d.audioBase64) {{
            emitDesk({{ type: "speak", slotId: "slot0", audioBase64: d.audioBase64 }});
          }}
          if (d.viseme && typeof d.viseme === "object") {{
            emitDesk({{ type: "viseme", slotId: "slot0", weights: d.viseme, ttlMs: Number(d.ttlMs) || 180 }});
          }}
          if (rawAmp !== null) {{
            emitDesk({{ type: "audio-level", slotId: "slot0", level: rawAmp }});
          }}
          if (d.speaking === false) {{
            emitDesk({{ type: "stop-speech", slotId: "slot0" }});
          }}
          emitDesk({{
            type: "voice",
            speaking,
            level: Number(rawAmp !== null ? rawAmp : (speaking ? 0.75 : 0)),
            audioUrl: d.audioUrl || "",
            text: String(d.text || d.spokenReply || "")
          }});
        }} catch (_e) {{}}
      }});
      es.addEventListener("decision", (e) => {{
        try {{
          const d = JSON.parse(e.data || "{{}}");
          if (typeof d.waiting === "number") cachedWaitingCount = d.waiting;
          else if (typeof d.count === "number") cachedWaitingCount = d.count;
          else refreshWaitingCount();
          emitDesk({{ type: "decisions-changed", openCount: cachedWaitingCount }});
        }} catch (_e) {{
          refreshWaitingCount();
        }}
      }});
      es.addEventListener("avatar", (e) => {{
        try {{
          const d = JSON.parse(e.data || "{{}}");
          emitDesk({{ type: "avatar", ...d }});
        }} catch (_e) {{}}
      }});
      es.addEventListener("command", (e) => {{
        try {{
          const d = JSON.parse(e.data || "{{}}");
          emitDesk({{ type: "command", ...d }});
        }} catch (_e) {{}}
      }});
    }} catch (_e) {{}}

    window.deskBridge = {{
      getSnapshot: async () => ({{
        type: "state",
        state: {{
          phase: "active",
          activity: "idle",
          microphoneMuted: false,
          outputMuted: false,
          avatar: {{ modelUrl: MODEL_URL, activeCharacter: "aither" }}
        }},
        ok: true,
        runtime: "rust-wry",
        modelUrl: MODEL_URL,
        activeCharacter: "aither",
        voice: {{ activity: "idle", phase: "active", microphoneMuted: false, outputMuted: false }},
        beads: [],
        cards: []
      }}),
      runCommand: async (id, arg) => {{
        postNative("shell:run", {{ cmd: String(id || ""), arg }});
        return {{ ok: true }};
      }},
      hide: () => postNative("shell:run", {{ cmd: "avatar.toggle" }}),
      minimize: () => postNative("shell:run", {{ cmd: "avatar.toggle" }}),
      close: () => postNative("shell:run", {{ cmd: "avatar.toggle" }}),
      avatarContextMenu: () => postNative("radial:open", {{ page: 1 }}),
      openRadialMenu: () => postNative("radial:open", {{ page: 1 }}),
      startWindowDrag: (mode = "move") => {{
        lastDragStartedAt = Date.now();
        postNative("avatar:drag-start", {{ mode: mode === "resize" ? "resize" : "move" }});
      }},
      moveWindowDrag: () => {{}},
      endWindowDrag: () => {{}},
      zoomAvatarWindow: (opts) => postNative("avatar:zoom", opts && typeof opts === "object" ? opts : {{}}),
      reportAvatarBoxes: (boxes) => {{
        const arr = Array.isArray(boxes)
          ? boxes.filter((b) => b && Number(b.w) > 2 && Number(b.h) > 2)
          : [];
        if (arr.length > 0) {{
          hasAppReportedBoxes = true;
          lastAppBoxesAt = Date.now();
          lastValidAppBoxes = arr;
          lastBoxesSig = JSON.stringify(arr);
          postNative("avatar:boxes", {{ boxes: arr }});
        }}
      }},
      drawerAttach: async () => {{ postNative("avatar:dock", {{ docked: true }}); return {{ ok: true }}; }},
      drawerDetach: async () => {{ postNative("avatar:dock", {{ docked: false }}); postNative("shell:run", {{ cmd: "avatar.drawer.detach" }}); return {{ ok: true }}; }},
      drawerToggle: async () => {{ postNative("shell:run", {{ cmd: "avatar.drawer.toggle" }}); return {{ ok: true }}; }},
      stageDrop: () => {{}},
      bodyBroken: () => {{}},
      stageSync: () => {{}},
      reportPick: () => {{}},
      setInteractive: (interactive) => {{
        const flag = Boolean(interactive);
        if (flag !== lastInteractive) {{
          lastInteractive = flag;
          postNative("avatar:interactive", {{ interactive: flag }});
        }}
      }},
      reportFrame: () => {{}},
      reportWebglLost: () => {{}},
      subscribe: (cb) => {{
        if (typeof cb === "function") deskListeners.push(cb);
        return () => {{
          const i = deskListeners.indexOf(cb);
          if (i >= 0) deskListeners.splice(i, 1);
        }};
      }},
      getMicDeviceId: async () => "",
      voiceTranscribe: async () => "",
      voiceHeard: (text, provenance) => apiPost("/api/voice/command", {{
        transcript: String(text || ""),
        provenance: provenance && typeof provenance === "object" ? provenance : null
      }}, {{ ok: false }}),
      voiceListenState: (state) => postNative("avatar:voice-listen-state", {{ state: String(state || "") }}),
      deck: {{
        getState: async () => {{
          const cards = await apiGet("/api/inbox", []);
          const arr = Array.isArray(cards) ? cards : [];
          cachedWaitingCount = arr.length;
          return {{ cards: arr, beads: [], openCount: arr.length }};
        }},
        open: () => postNative("shell:run", {{ cmd: "inbox.open" }}),
        close: () => postNative("shell:run", {{ cmd: "bubble.close" }}),
        answer: (id, choice) => apiPost("/decisions/" + encodeURIComponent(String(id || "")) + "/answer", {{ key: String(choice || "") }}, {{ ok: false }}),
        credential: (id, value) => apiPost("/decisions/" + encodeURIComponent(String(id || "")) + "/answer", {{ key: "credential", value: String(value || "") }}, {{ ok: false }}),
        steer: (id, text) => apiPost("/api/ask", {{ prompt: "Steer card " + String(id || "") + ": " + String(text || "") }}, {{ ok: false }}),
        session: async () => ({{ ok: false }}),
        sessionAct: async () => ({{ ok: false }}),
        openUrl: (url) => postNative("shell:open-url", {{ url: String(url || "") }}),
        openFile: async () => ({{ ok: false }}),
        action: async (name, arg) => {{ postNative("shell:run", {{ cmd: String(name || ""), arg }}); return {{ ok: true }}; }},
        commands: async () => [],
        marketBrowse: async () => ({{ ok: true, listings: [] }}),
        marketInstall: async () => ({{ ok: false }}),
        avatarLibrary: () => apiGet("/api/avatar/list", {{ ok: true, avatars: [] }}),
        vroidBrowse: async () => ({{ ok: true, items: [] }}),
        avatarInstall: async () => ({{ ok: false }}),
        relayThread: async () => ({{ ok: true, messages: [] }}),
        characterThumb: async () => null,
        saveCharacterThumb: async () => ({{ ok: true }}),
        saveCharacterFullBody: async () => ({{ ok: true }}),
        saveCharacterTurntable: async () => ({{ ok: true }})
      }},
      gallery: {{ call: async () => ({{ ok: false }}) }},
      space: {{ get: async () => ({{}}), universe: async () => ({{}}), verb: async () => ({{}}), explore: async () => ({{}}) }},
      system: {{
        snapshot: () => apiGet("/api/telemetry", {{ ok: false }}),
        voice: () => apiGet("/api/voice/status", {{ ok: false }}),
        vision: async () => ({{ ok: true }}),
        desktop: () => apiGet("/api/shell/state", {{ ok: true }}),
        connect: () => apiGet("/api/awconnect/status", {{ ok: false }})
      }},
      atlas: {{
        board: async () => ({{ ok: true, cards: [] }}),
        digest: async () => ({{ ok: false }})
      }},
      xr: {{ snapshot: async () => ({{ ok: false }}) }},
      discuss: async () => ({{ ok: false }}),
      fileDropped: async () => ({{ ok: false, reason: "unsupported" }}),
      fileShare: async () => ({{ ok: false, reason: "unsupported" }})
    }};

    // ── Per-pixel WebGL gl.readPixels Hit-Tester, Post-Render rAF 16x24 Silhouette Reporter, Drag, Click & Zoom ──
    const GRID_COLS = 16;
    const GRID_ROWS = 28;
    const SCAN_W = 36;
    const SCAN_H = 60;
    let fallbackScanCanvas = null;
    let fallbackScanCtx = null;
    let cachedAlphaGrid = null;
    let cachedCanvasRect = null;
    let contextLostBound = new WeakSet();

    // Lightweight 3s liveness heartbeat so ui_gui.rs can auto-heal WebView2 RESULT_CODE_KILLED
    postNative("avatar:alive", {{}});
    setInterval(() => {{ postNative("avatar:alive", {{}}); }}, 3000);

    function findPrimaryCanvas() {{
      const canvases = document.querySelectorAll("canvas");
      for (const c of canvases) {{
        const r = c.getBoundingClientRect();
        if (r.width >= 32 && r.height >= 32) {{
          if (!contextLostBound.has(c)) {{
            contextLostBound.add(c);
            c.addEventListener("webglcontextlost", (ev) => {{
              try {{ ev.preventDefault(); }} catch (_e) {{}}
              setTimeout(() => {{ try {{ location.reload(); }} catch (_e) {{}} }}, 1800);
            }}, false);
          }}
          return c;
        }}
      }}
      return null;
    }}

    function isPixelOpaqueAt(clientX, clientY) {{
      const topEl = document.elementFromPoint(clientX, clientY);
      if (topEl && topEl.closest && topEl.closest("button, select, input, a, [role='button']")) {{
        return true;
      }}
      if (cachedAlphaGrid && cachedCanvasRect && cachedCanvasRect.width > 8 && cachedCanvasRect.height > 8) {{
        const r = cachedCanvasRect;
        if (clientX < r.left || clientX > r.right || clientY < r.top || clientY > r.bottom) return false;
        const gx = Math.min(SCAN_W - 1, Math.max(0, Math.floor(((clientX - r.left) / r.width) * SCAN_W)));
        const gy = Math.min(SCAN_H - 1, Math.max(0, Math.floor(((clientY - r.top) / r.height) * SCAN_H)));
        for (let dy = -1; dy <= 1; dy++) {{
          for (let dx = -1; dx <= 1; dx++) {{
            const nx = gx + dx;
            const ny = gy + dy;
            if (nx >= 0 && nx < SCAN_W && ny >= 0 && ny < SCAN_H) {{
              if (cachedAlphaGrid[(ny * SCAN_W + nx) * 4 + 3] > 12) return true;
            }}
          }}
        }}
        return false;
      }}
      const cvs = findPrimaryCanvas();
      if (!cvs) return false;
      const r = cvs.getBoundingClientRect();
      return clientX >= r.left && clientX <= r.right && clientY >= r.top && clientY <= r.bottom;
    }}

    function scanAndReportAvatarBoxes() {{
      if (hasAppReportedBoxes && (Date.now() - lastAppBoxesAt < 2000) && lastValidAppBoxes.length > 0) {{
        return;
      }}
      const boxes = [];
      const cvs = findPrimaryCanvas();
      if (cvs) {{
        const r = cvs.getBoundingClientRect();
        cachedCanvasRect = r;
        // Downsample to 36x60 (8.6 KB) via 2D canvas instead of full-res 1.9 MB gl.readPixels stalls
        // that starve Chromium's GPU process and trigger RESULT_CODE_KILLED under heavy VRAM load.
        if (r.width > 8 && r.height > 8 && cvs.width > 0 && cvs.height > 0) {{
          try {{
            if (!fallbackScanCanvas) {{
              fallbackScanCanvas = document.createElement("canvas");
              fallbackScanCanvas.width = SCAN_W;
              fallbackScanCanvas.height = SCAN_H;
              fallbackScanCtx = fallbackScanCanvas.getContext("2d", {{ willReadFrequently: true }});
            }}
            if (fallbackScanCtx) {{
              fallbackScanCtx.clearRect(0, 0, SCAN_W, SCAN_H);
              fallbackScanCtx.drawImage(cvs, 0, 0, SCAN_W, SCAN_H);
              const imgData = fallbackScanCtx.getImageData(0, 0, SCAN_W, SCAN_H).data;
              cachedAlphaGrid = imgData;
              for (let row = 0; row < GRID_ROWS; row++) {{
                const sy = Math.min(SCAN_H - 1, Math.floor(((row + 0.5) / GRID_ROWS) * SCAN_H));
                let minCol = SCAN_W;
                let maxCol = -1;
                for (let col = 0; col < SCAN_W; col++) {{
                  if (imgData[(sy * SCAN_W + col) * 4 + 3] > 12) {{
                    if (col < minCol) minCol = col;
                    if (col > maxCol) maxCol = col;
                  }}
                }}
                if (maxCol >= minCol) {{
                  boxes.push({{
                    x: Math.round(r.left + (minCol / SCAN_W) * r.width),
                    y: Math.round(r.top + (row / GRID_ROWS) * r.height),
                    w: Math.max(10, Math.round(((maxCol - minCol + 1) / SCAN_W) * r.width)),
                    h: Math.max(10, Math.ceil(r.height / GRID_ROWS))
                  }});
                }}
              }}
            }}
          }} catch (_e) {{}}
        }}
      }}
      // Include visible interactive HUD controls (dock button, model pill, mode chip)
      document.querySelectorAll("button, select").forEach((el) => {{
        const cs = getComputedStyle(el);
        if (cs.display === "none" || cs.visibility === "hidden" || Number(cs.opacity) === 0) return;
        const br = el.getBoundingClientRect();
        if (br.width >= 6 && br.height >= 6 && br.width < window.innerWidth * 0.9) {{
          boxes.push({{ x: Math.round(br.left), y: Math.round(br.top), w: Math.round(br.width), h: Math.round(br.height) }});
        }}
      }});
      if (boxes.length === 0) {{
        return;
      }}
      const sig = JSON.stringify(boxes);
      if (sig !== lastBoxesSig) {{
        lastBoxesSig = sig;
        postNative("avatar:boxes", {{ boxes }});
      }}
    }}

    // Wrap requestAnimationFrame at a calm 650ms cadence so WebGL stays smooth and zero GPU stalls occur.
    try {{
      const origRAF = window.requestAnimationFrame.bind(window);
      let lastRafScanAt = 0;
      window.requestAnimationFrame = function(cb) {{
        return origRAF(function(ts) {{
          try {{
            return cb(ts);
          }} finally {{
            if (ts - lastRafScanAt >= 650) {{
              lastRafScanAt = ts;
              try {{ scanAndReportAvatarBoxes(); }} catch (_e) {{}}
            }}
          }}
        }});
      }};
    }} catch (_e) {{}}

    let ptrDown = null;
    let ptrDragged = false;
    let rightDown = null;

    window.addEventListener("mousemove", (e) => {{
      window.deskBridge.setInteractive(isPixelOpaqueAt(e.clientX, e.clientY));
      if (ptrDown && !ptrDragged && Math.hypot(e.screenX - ptrDown.x, e.screenY - ptrDown.y) > 4) {{
        ptrDragged = true;
        ptrDown = null;
        if (Date.now() - lastDragStartedAt > 200) {{
          lastDragStartedAt = Date.now();
          postNative("avatar:drag-start", {{ mode: "move" }});
        }}
      }}
    }}, true);

    const beginPrimaryDown = (e) => {{
      if (e.button === 0) {{
        const onControl = e.target && e.target.closest && e.target.closest("button, select, input, a, [role='button']");
        if (onControl) {{
          ptrDown = null;
          ptrDragged = false;
          return;
        }}
        if (isPixelOpaqueAt(e.clientX, e.clientY)) {{
          ptrDown = {{ x: e.screenX, y: e.screenY }};
          ptrDragged = false;
        }} else {{
          ptrDown = null;
        }}
      }} else if (e.button === 2) {{
        rightDown = {{ x: e.screenX, y: e.screenY }};
      }}
    }};

    window.addEventListener("mousedown", beginPrimaryDown, true);
    window.addEventListener("pointerdown", (e) => {{
      if (!ptrDown && e.button === 0) beginPrimaryDown(e);
      if (e.button === 2) rightDown = {{ x: e.screenX, y: e.screenY }};
    }}, true);

    window.addEventListener("pointermove", (e) => {{
      if (!ptrDown || ptrDragged) return;
      if (Math.hypot(e.screenX - ptrDown.x, e.screenY - ptrDown.y) > 4) {{
        ptrDragged = true;
        ptrDown = null;
        if (Date.now() - lastDragStartedAt > 200) {{
          lastDragStartedAt = Date.now();
          postNative("avatar:drag-start", {{ mode: "move" }});
        }}
      }}
    }}, true);

    const finishPrimaryUp = (e) => {{
      if (e.button === 0 && ptrDown) {{
        const wasDrag = ptrDragged || (Date.now() - lastDragStartedAt < 450);
        ptrDown = null;
        ptrDragged = false;
        if (!wasDrag && isPixelOpaqueAt(e.clientX, e.clientY)) {{
          postNative("shell:run", {{ cmd: cachedWaitingCount > 0 ? "inbox.open" : "chat.open" }});
        }}
      }}
      if (e.button === 0) {{
        ptrDown = null;
        ptrDragged = false;
      }}
    }};
    window.addEventListener("mouseup", finishPrimaryUp, true);
    window.addEventListener("pointerup", finishPrimaryUp, true);

    window.addEventListener("pointercancel", () => {{ ptrDown = null; ptrDragged = false; }}, true);
    window.addEventListener("blur", () => {{ ptrDown = null; ptrDragged = false; rightDown = null; }});

    window.addEventListener("wheel", (e) => {{
      if (isPixelOpaqueAt(e.clientX, e.clientY) || e.ctrlKey) {{
        if (e.ctrlKey) e.preventDefault();
        postNative("avatar:zoom", {{ delta: -Number(e.deltaY || 0), deltaY: Number(e.deltaY || 0), pinch: Boolean(e.ctrlKey) }});
      }}
    }}, {{ capture: false, passive: false }});

    window.addEventListener("contextmenu", (e) => {{
      e.preventDefault();
      const moved = rightDown
        ? Math.hypot(e.screenX - rightDown.x, e.screenY - rightDown.y)
        : 0;
      rightDown = null;
      if (moved < 6) {{
        postNative("radial:open", {{ page: 1 }});
      }}
    }}, true);
  }}
}})();
"##,
        port = port,
        role = window_role,
        cap_lit = cap_lit,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn awdesk_init_script_exposes_full_electron_preload_surface() {
        let js = build_awdesk_init_script("topbar", 47931);
        for needle in [
            "window.aitherShell",
            "window.aitherRadial",
            "getVirtualDesktops",
            "getHarnessHealth",
            "listHarnessSessions",
            "openWorkspaceMenu",
            "getInstalledApps",
            "getMeshStatus",
            "wakeHost",
            "onBubble",
            "onOsd",
            "getModelRoute",
            "setModelRoute",
            "getQuotaStatus",
            "getEdgeStatus",
            "runEdgeTriage",
            "getSwarmTelemetry",
            "dispatchSwarm",
            "getExpeditions",
            "/api/avatar/preview",
            "/api/debug/webview-metrics",
            "devicePixelRatio",
            "panel:drag-start",
            "data-drag-region",
            "aither-host/1",
            "host-hello",
            "os-hello",
            "isPrivateContext",
            "isTrustedHostOrigin",
        ] {
            assert!(js.contains(needle), "missing {needle}");
        }
    }

    #[test]
    fn awdesk_right_sidecar_exposes_mv3_chrome_shim_and_hostbar() {
        let js_right = build_awdesk_init_script_with_cap("right", 47931, Some("testcap123"));
        let js_browser_sidecar =
            build_awdesk_init_script_with_cap("browser-sidecar", 47931, Some("testcap123"));
        for js in [&js_right, &js_browser_sidecar] {
            for needle in [
                "window.chrome",
                "awconnect-local",
                "/awconnect-ext/",
                "/api/awconnect/local-session",
                "X-Aither-Sidecar-Cap",
                "memLocalStore",
                "aitherDeskSession",
                "testcap123",
                "storage: {",
                "tabs: {",
                "scripting: {",
                "alarms: {",
                "cookies: {",
                "identity: {",
                "permissions: {",
                "aither-awc-hostbar",
                "shell.autohide-right",
                "shell.sidecar-close",
            ] {
                assert!(js.contains(needle), "missing right chrome shim token: {needle}");
            }
        }

        // Capability token MUST NEVER be injected into non-sidecar roles or when None
        for other_role in ["topbar", "left", "avatar", "browser-chrome", "browser-tab"] {
            let js_other =
                build_awdesk_init_script_with_cap(other_role, 47931, Some("testcap123"));
            assert!(
                !js_other.contains("testcap123"),
                "sidecar cap leaked into role {other_role}"
            );
            assert!(js_other.contains("const SIDECAR_CAP = \"\";"));
        }
        let js_none = build_awdesk_init_script("right", 47931);
        assert!(js_none.contains("const SIDECAR_CAP = \"\";"));

        // OPSEC: zero token persistence in localStorage or BroadcastChannel
        for all_js in [js_right, js_browser_sidecar, js_none] {
            for forbidden in [
                "BroadcastChannel",
                "localStorage.setItem(\"aither_auth_token\"",
                "awcopilot:awc_auth",
                "__awc_mv3_local_",
            ] {
                assert!(
                    !all_js.contains(forbidden),
                    "forbidden OPSEC pattern present: {forbidden}"
                );
            }
        }
    }

    #[test]
    fn awdesk_avatar_init_script_exposes_desk_bridge_and_pixel_hit_test() {
        let js = build_awdesk_init_script("avatar", 47931);
        for needle in [
            "window.deskBridge",
            "preserveDrawingBuffer: true",
            "requestAnimationFrame",
            "SCAN_W = 36",
            "GRID_ROWS = 28",
            "getImageData",
            "avatar:alive",
            "webglcontextlost",
            "getSnapshot",
            "runCommand",
            "reportAvatarBoxes",
            "avatar:boxes",
            "avatar:interactive",
            "avatar:zoom",
            "avatar:drag-start",
            "radial:open",
            "inbox.open",
            "chat.open",
            "setInteractive",
            "voiceListenState",
            "voiceHeard",
            "isPixelOpaqueAt",
            "scanAndReportAvatarBoxes",
            "hasAppReportedBoxes",
            "lastValidAppBoxes",
            "deltaY",
        ] {
            assert!(js.contains(needle), "missing avatar bridge token: {needle}");
        }
    }
}
