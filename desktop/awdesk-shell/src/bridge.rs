/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at https://mozilla.org/MPL/2.0/. */

//! Full `window.aitherShell` + `window.aitherRadial` preload compatibility shim
//! injected into every WebView2 window via `wry::WebViewBuilder::with_initialization_script`.

pub fn build_awdesk_init_script(window_role: &str, port: u16) -> String {
    let role_json = serde_json::to_string(window_role).unwrap_or_else(|_| "\"topbar\"".to_string());

    format!(
        r#"(function () {{
  if (window.__awdeskRustInit) return;
  window.__awdeskRustInit = true;

  var _seq = 0;
  var _pending = new Map();
  var _listeners = new Map();

  function on(channel, cb) {{
    if (typeof cb !== "function") return function () {{}};
    if (!_listeners.has(channel)) _listeners.set(channel, new Set());
    _listeners.get(channel).add(cb);
    return function () {{
      var set = _listeners.get(channel);
      if (set) set.delete(cb);
    }};
  }}

  function invoke(cmd, payload) {{
    return new Promise(function (resolve) {{
      var id = ++_seq;
      _pending.set(id, resolve);
      try {{
        if (window.ipc && typeof window.ipc.postMessage === "function") {{
          window.ipc.postMessage(JSON.stringify({{
            id: id,
            role: {role_json},
            cmd: cmd,
            payload: payload === undefined ? {{}} : payload
          }}));
        }} else {{
          _pending.delete(id);
          resolve({{ ok: false, error: "ipc_unavailable" }});
        }}
      }} catch (e) {{
        _pending.delete(id);
        resolve({{ ok: false, error: String(e) }});
      }}
    }});
  }}

  function send(cmd, payload) {{
    try {{
      if (window.ipc && typeof window.ipc.postMessage === "function") {{
        window.ipc.postMessage(JSON.stringify({{
          id: 0,
          role: {role_json},
          cmd: cmd,
          payload: payload === undefined ? {{}} : payload
        }}));
      }}
    }} catch (_e) {{}}
  }}

  window.__awdeskResolve = function (id, result) {{
    var fn = _pending.get(id);
    if (fn) {{
      _pending.delete(id);
      try {{ fn(result); }} catch (_e) {{}}
    }}
  }};

  window.__awdeskEmit = function (channel, data) {{
    var set = _listeners.get(channel);
    if (!set) return;
    set.forEach(function (cb) {{
      try {{ cb(data); }} catch (_e) {{}}
    }});
  }};

  window.aitherShellRuntime = "rust-wry";
  window.awdeskPort = {port};

  window.aitherRadial = Object.freeze({{
    onState: function (cb) {{ return on("radial:state", cb); }},
    run: function (cmd) {{ send("aither-shell:run", {{ cmd: String(cmd || "") }}); }},
    close: function () {{ send("radial:close", {{}}); }},
  }});

  window.aitherShell = Object.freeze({{
    run: function (cmd, arg) {{ send("aither-shell:run", {{ cmd: String(cmd || ""), arg: arg }}); }},
    ask: function (prompt, speak, opts) {{
      return invoke("aither-shell:ask", Object.assign({{ prompt: String(prompt || ""), speak: Boolean(speak) }}, opts || {{}}));
    }},
    dictateSubmit: function (wavB64, aiPolish, format) {{
      return invoke("aither-shell:dictate-submit", {{ wavB64: String(wavB64 || ""), aiPolish: aiPolish !== false, format: String(format || "wav") }});
    }},
    getTelemetry: function () {{ return invoke("aither-shell:telemetry"); }},
    onTelemetry: function (cb) {{ return on("aither-shell:telemetry-update", cb); }},
    getVolume: function (force) {{ return invoke("aither-shell:volume", {{ force: Boolean(force) }}); }},
    getPowerStatus: function () {{ return invoke("aither-shell:power-status"); }},
    wakeHost: function (target) {{ return invoke("aither-shell:wol-wake", {{ target: target }}); }},
    getRecordingState: function () {{ return invoke("aither-shell:recording-state"); }},
    stopRecording: function () {{ return invoke("aither-shell:recording-stop"); }},
    onRecordingState: function (cb) {{ return on("aither-shell:recording-state", cb); }},
    openUserHub: function () {{ return invoke("aither-shell:user-hub"); }},
    toggleVisionWatch: function () {{ return invoke("aither-shell:vision-watch"); }},
    getShellState: function () {{ return invoke("aither-shell:get-state"); }},
    setLayout: function (mode) {{ return invoke("aither-shell:set-layout", {{ mode: String(mode || "") }}); }},
    setUiShell: function (shellId) {{ return invoke("aither-shell:set-ui-shell", {{ shellId: String(shellId || "") }}); }},
    syncCloudShellPrefs: function (patch) {{ return invoke("aither-shell:sync-shell-prefs", {{ patch: patch || null }}); }},
    toggleZen: function () {{ return invoke("aither-shell:toggle-zen"); }},
    toggleLeftOverlay: function () {{ return invoke("aither-shell:toggle-left-overlay"); }},
    setLeftOverlay: function (enabled) {{ return invoke("aither-shell:set-left-overlay", {{ enabled: Boolean(enabled) }}); }},
    onShellState: function (cb) {{ return on("aither-shell:shell-state", cb); }},
    getVirtualDesktops: function (force) {{ return invoke("aither-shell:virtual-desktops", {{ force: Boolean(force) }}); }},
    switchDesktop: function (index) {{ return invoke("aither-shell:switch-desktop", {{ index: Number(index) || 1 }}); }},
    newDesktop: function () {{ return invoke("aither-shell:new-desktop"); }},
    onVirtualDesktopsChanged: function (cb) {{ return on("aither-shell:virtual-desktops-changed", cb); }},
    getWorkspaces: function () {{ return invoke("aither-shell:workspaces"); }},
    setWorkspace: function (nameOrId) {{ return invoke("aither-shell:set-workspace", {{ nameOrId: String(nameOrId || "") }}); }},
    openWorkspaceMenu: function () {{ return invoke("aither-shell:workspace-menu"); }},
    closeWorkspaceMenu: function () {{ send("aither-shell:workspace-menu-close", {{}}); }},
    openWorkspacePortal: function (url) {{ send("aither-shell:workspace-open-portal", {{ url: String(url || "") }}); }},
    onWorkspaceChanged: function (cb) {{ return on("aither-shell:workspace-changed", cb); }},
    getPulse: function () {{ return invoke("aither-shell:pulse"); }},
    getInbox: function () {{ return invoke("aither-shell:inbox"); }},
    answerCard: function (id, key) {{ return invoke("aither-shell:answer-card", {{ id: String(id || ""), key: String(key || "") }}); }},
    getExpeditions: function () {{ return invoke("aither-shell:expeditions"); }},
    getExpeditionDetail: function (id) {{ return invoke("aither-shell:expedition-detail", {{ id: String(id || "") }}); }},
    expeditionGateRespond: function (gateId, approved, note) {{ return invoke("aither-shell:expedition-gate", {{ gateId: String(gateId || ""), approved: Boolean(approved), note: String(note || "") }}); }},
    expeditionSteer: function (id, instruction) {{ return invoke("aither-shell:expedition-steer", {{ id: String(id || ""), instruction: String(instruction || "") }}); }},
    expeditionAction: function (id, action) {{ return invoke("aither-shell:expedition-action", {{ id: String(id || ""), action: String(action || "") }}); }},
    getInstalledApps: function () {{ return invoke("aither-shell:installed-apps"); }},
    getInputState: function () {{ return invoke("aither-shell:input-state"); }},
    listWindows: function () {{ return invoke("aither-shell:list-windows"); }},
    focusWindow: function (hwnd) {{ return invoke("aither-shell:focus-window", {{ hwnd: String(hwnd || "") }}); }},
    closeWindow: function (hwnd) {{ return invoke("aither-shell:close-window", {{ hwnd: String(hwnd || "") }}); }},
    minimizeWindow: function (hwnd) {{ return invoke("aither-shell:minimize-window", {{ hwnd: String(hwnd || "") }}); }},
    maximizeWindow: function (hwnd) {{ return invoke("aither-shell:maximize-window", {{ hwnd: String(hwnd || "") }}); }},
    controlActiveWindow: function (action, hwnd) {{ return invoke("aither-shell:control-active-window", {{ action: String(action || ""), hwnd: String(hwnd || "") }}); }},
    onWindowsChanged: function (cb) {{ return on("aither-shell:windows-changed", cb); }},
    loadNotes: function () {{ return invoke("aither-shell:notes-load"); }},
    saveNotes: function (text) {{ return invoke("aither-shell:notes-save", {{ text: String(text || "") }}); }},
    getRolodex: function () {{ return invoke("aither-shell:rolodex-get"); }},
    saveRolodex: function (items) {{ return invoke("aither-shell:rolodex-save", {{ items: Array.isArray(items) ? items : [] }}); }},
    getAvatarUrl: function () {{ return invoke("aither-shell:avatar-url"); }},
    getAvatarStageUrl: function () {{ return invoke("aither-shell:avatar-stage-url"); }},
    getHotbarManifest: function () {{ return invoke("aither-shell:hotbar-manifest"); }},
    getStratagems: function () {{ return invoke("aither-shell:stratagems"); }},
    deployStratagem: function (id) {{ return invoke("encasing:stratagem-deploy", {{ id: String(id || "") }}); }},
    fixCard: function (card, directive) {{ return invoke("encasing:card-fix", {{ card: card || {{}}, directive: String(directive || "") }}); }},
    onStratagemState: function (cb) {{ return on("aither-shell:stratagem-state", cb); }},
    getTheme: function () {{ return invoke("aither-shell:theme-get"); }},
    setTheme: function (palette) {{ return invoke("aither-shell:theme-set", palette || {{}}); }},
    onTheme: function (cb) {{ return on("aither-shell:theme", cb); }},
    onTab: function (cb) {{ return on("aither-shell:tab", cb); }},
    onDictateMode: function (cb) {{ return on("aither-shell:dictate-mode", cb); }},
    onBubble: function (cb) {{ return on("aither-shell:bubble", cb); }},
    onBubbleResolved: function (cb) {{ return on("aither-shell:bubble-resolved", cb); }},
    onOsd: function (cb) {{ return on("aither-shell:osd", cb); }},
    onHotbarLayer: function (cb) {{ return on("aither-shell:hotbar-layer", cb); }},
    getMeshStatus: function () {{ return invoke("aither-shell:mesh-status"); }},
    pingMeshPeer: function (target) {{ return invoke("aither-shell:mesh-ping", {{ target: String(target || "") }}); }},
    runMeshAction: function (action) {{ return invoke("aither-shell:mesh-action", {{ action: String(action || "") }}); }},
    onWinFxEvent: function (cb) {{ return on("aither-shell:winfx-event", cb); }},
    appWindowControl: function (key, action) {{ return invoke("aither-shell:app-window-ctl", {{ key: String(key || ""), action: String(action || "") }}); }},
    mcSnapshot: function () {{ return invoke("aither-shell:mc-snapshot"); }},
    mcExec: function (cmd) {{ return invoke("aither-shell:mc-exec", {{ cmd: String(cmd || "") }}); }},
    setMeshTarget: function (target, posture) {{ return invoke("aither-shell:mc-exec", {{ cmd: posture ? ("mesh.target " + target + " " + posture) : ("mesh.target " + target) }}); }},
    setWorkerLending: function (opts) {{ return invoke("aither-shell:mc-exec", {{ cmd: "worker.set " + JSON.stringify(opts || {{}}) }}); }},
    submitPairCode: function (codeOrUrl) {{ return invoke("aither-shell:mc-exec", {{ cmd: "pair.code " + String(codeOrUrl || "") }}); }},
    setHearthConsent: function (opts) {{ return invoke("aither-shell:mc-exec", {{ cmd: "hearth.consent " + JSON.stringify(opts || {{}}) }}); }},
    getHarnessHealth: function () {{ return invoke("aither-shell:harness-health"); }},
    listHarnessSessions: function () {{ return invoke("aither-shell:harness-sessions"); }},
    listSwarms: function () {{ return invoke("aither-shell:harness-swarms"); }},
    spawnHarnessSession: function (opts) {{ return invoke("aither-shell:harness-spawn", opts || {{}}); }},
    steerHarnessSession: function (sessionId, text, daemon) {{ return invoke("aither-shell:harness-steer", {{ sessionId: String(sessionId || ""), text: String(text || ""), daemon: daemon || "" }}); }},
    interruptHarnessSession: function (sessionId, daemon) {{ return invoke("aither-shell:harness-interrupt", {{ sessionId: String(sessionId || ""), daemon: daemon || "" }}); }},
    pollHarnessEvents: function (sessionId, since, daemon) {{ return invoke("aither-shell:harness-events", {{ sessionId: String(sessionId || ""), since: Number(since) || 0, daemon: daemon || "" }}); }},
    tailHarnessSession: function (transcriptPath, maxLines) {{ return invoke("aither-shell:harness-tail", {{ transcriptPath: String(transcriptPath || ""), maxLines: Number(maxLines) || 60 }}); }},
    dispatchHarnessPrompt: function (text, opts) {{ return invoke("aither-shell:harness-dispatch", Object.assign({{ text: String(text || "") }}, opts || {{}})); }},
    probeAwStack: function () {{ return invoke("aither-shell:aw-stack-probe"); }},
    runAwVerb: function (verb, arg) {{ return invoke("aither-shell:aw-verb", {{ verb: String(verb || ""), arg: String(arg || "") }}); }},
    relayRequest: function (route, opts) {{ return invoke("aither-shell:relay", {{ route: String(route || ""), method: String((opts && opts.method) || "GET").toUpperCase(), body: opts ? opts.body : undefined }}); }},
  }});
}})();"#
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn awdesk_init_script_exposes_aither_shell_and_radial() {
        let js = build_awdesk_init_script("radial", 47931);
        assert!(js.contains("window.aitherShell = Object.freeze"));
        assert!(js.contains("window.aitherRadial = Object.freeze"));
        assert!(js.contains("getTelemetry"));
        assert!(js.contains("answerCard"));
        assert!(js.contains("onState"));
    }
}
