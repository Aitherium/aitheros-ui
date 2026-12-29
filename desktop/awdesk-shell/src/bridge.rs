/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Full Electron-parity WebView2 JS Preload Shim (`window.aitherShell` + `window.aitherRadial`).

#[allow(dead_code)]
pub fn build_awdesk_init_script(window_role: &str, port: u16) -> String {
    format!(
        r#"(function() {{
  if (window.__aitherAwdeskRustShim) return;
  window.__aitherAwdeskRustShim = true;
  const BASE = "http://127.0.0.1:{port}";
  const ROLE = {role:?};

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

  window.aitherShell = {{
    run: (cmd, arg) => postNative("shell:run", {{ cmd: String(cmd || ""), arg }}),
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

    getExpeditions: async () => [],
    getExpeditionDetail: async () => null,
    expeditionGateRespond: async () => ({{ ok: false }}),
    expeditionSteer: async () => ({{ ok: false }}),
    expeditionAction: async () => ({{ ok: false }}),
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
    getAvatarUrl: async () => "https://aitherium.com/?app=fairies",
    getAvatarStageUrl: async () => "https://aitherium.com/?app=fairies",
    getHotbarManifest: () => apiGet("/api/hotbar/manifest", {{ apps: [] }}),
    getStratagems: async () => [],
    deployStratagem: async () => ({{ ok: false }}),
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
    getPageContext: () => apiGet("/api/browser/page-context", {{ ok: true, url: "", title: "", selection: "", text_excerpt: "" }}),
    getAdblockStatus: () => apiGet("/api/browser/adblock", {{ ok: true, enabled: true, blockedCount: 0 }}),
    getVoiceStatus: () => apiGet("/api/voice/status", {{ ok: false, offline: true }}),
    speak: (text, voice = "") => apiPost("/api/voice/speak", {{ text: String(text || ""), voice: voice || undefined }}, {{ ok: false }}),
    voiceCommand: (transcript) => apiPost("/api/voice/command", {{ transcript: String(transcript || "") }}, {{ ok: false, matched: false }}),
    getClipboard: () => apiGet("/api/clipboard", {{ ok: true, entries: [] }}),
    getPins: () => apiGet("/api/pins", {{ ok: true, pins: [] }}),
    getBoards: () => apiGet("/api/boards", {{ ok: true, boards: [] }}),
    getOobe: () => apiGet("/api/oobe", {{ ok: true, completed: false }}),
    getAvatarState: () => apiGet("/api/avatar/state", {{ ok: true, mode: "both", docked: false }}),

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

  if (ROLE === "avatar" && !window.deskBridge) {{
    const deskListeners = [];
    const emitDesk = (ev) => {{
      for (const fn of deskListeners.slice()) {{
        try {{ fn(ev); }} catch (_e) {{}}
      }}
    }};
    try {{
      const es = new EventSource(BASE + "/events");
      es.addEventListener("voice", (e) => {{
        try {{
          const d = JSON.parse(e.data || "{{}}");
          emitDesk({{ type: "voice", speaking: Boolean(d.speaking), text: String(d.text || d.spokenReply || "") }});
        }} catch (_e) {{}}
      }});
    }} catch (_e) {{}}
    window.deskBridge = {{
      getSnapshot: async () => ({{
        ok: true,
        runtime: "rust-wry",
        modelUrl: BASE + "/desk-vrm/assets/model-avreg-aither-v2.vrm",
        activeCharacter: "aither",
        voice: {{ activity: "idle", phase: "inactive", microphoneMuted: false, outputMuted: false }},
        beads: [],
        cards: []
      }}),
      hide: () => postNative("shell:run", {{ cmd: "fairy.toggle" }}),
      minimize: () => postNative("shell:run", {{ cmd: "fairy.toggle" }}),
      close: () => postNative("shell:run", {{ cmd: "fairy.toggle" }}),
      avatarContextMenu: () => postNative("radial:open", {{ page: 1 }}),
      openRadialMenu: () => postNative("radial:open", {{ page: 1 }}),
      startWindowDrag: () => postNative("avatar:drag-start", {{}}),
      moveWindowDrag: () => {{}},
      endWindowDrag: () => {{}},
      zoomAvatarWindow: (opts) => postNative("avatar:zoom", opts && typeof opts === "object" ? opts : {{}}),
      reportAvatarBoxes: (boxes) => postNative("avatar:boxes", {{ boxes: Array.isArray(boxes) ? boxes : [] }}),
      drawerAttach: async () => {{ postNative("avatar:dock", {{ docked: true }}); return {{ ok: true }}; }},
      drawerDetach: async () => {{ postNative("avatar:dock", {{ docked: false }}); return {{ ok: true }}; }},
      drawerToggle: async () => {{ postNative("shell:toggle-left-overlay", {{}}); return {{ ok: true }}; }},
      stageDrop: () => {{}},
      bodyBroken: () => {{}},
      stageSync: () => {{}},
      reportPick: () => {{}},
      // Dynamic Win32 cursor hit-test in ui_gui.rs owns click-through so the window
      // never locks itself permanently WS_EX_TRANSPARENT without mouse forwarding.
      setInteractive: () => {{}},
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
      voiceHeard: async (text) => apiPost("/api/voice/command", {{ transcript: String(text || "") }}, {{ ok: false }}),
      voiceListenState: () => {{}},
      deck: {{
        getState: async () => ({{ cards: [], beads: [] }}),
        open: () => postNative("radial:open", {{ page: 0 }}),
        close: () => {{}},
        action: async (name, arg) => {{ postNative("shell:run", {{ cmd: String(name || ""), arg }}); return {{ ok: true }}; }},
        commands: async () => [],
      }},
      gallery: {{ call: async () => ({{ ok: false }}) }},
      space: {{ get: async () => ({{}}), universe: async () => ({{}}), verb: async () => ({{}}), explore: async () => ({{}}) }}
    }};
    window.addEventListener("contextmenu", (e) => {{
      e.preventDefault();
      postNative("radial:open", {{ page: 1 }});
    }}, true);
  }}
}})();
"#,
        port = port,
        role = window_role,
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
        ] {
            assert!(js.contains(needle), "missing {needle}");
        }
    }
}
