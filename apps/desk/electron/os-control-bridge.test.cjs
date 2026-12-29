"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const http = require("node:http");
const ocb = require("./os-control-bridge.cjs");
const { createModelRouter } = require("./model-router.cjs");
const { createContextEnvelope } = require("./context-envelope.cjs");

test("parseOsControlIntent deterministically parses all 10 OS-control domains and skips general prompts", () => {
  const cases = [
    ["Hey Aither, set volume to 45%", "audio", "set_volume"],
    ["mute the microphone", "audio", "mute_mic"],
    ["set brightness to 80%", "display", "set_brightness"],
    ["turn on night light", "display", "set_night_light"],
    ["turn wifi off", "connectivity", "wifi_off"],
    ["enable bluetooth", "connectivity", "bluetooth_on"],
    ["switch to performance mode", "power", "set_profile"],
    ["gpu sleep", "power", "gpu_sleep"],
    ["switch to homeos tier", "os.tier", "set_tier"],
    ["set layout mode to focus", "layout_mode", "set_layout"],
    ["switch to hearth theme", "theme", "set_theme"],
    ["set model routing mode to local only", "model_route", "set_routing_mode"],
    ["pin context", "context", "pin"],
    ["clear context", "context", "clear"],
    ["switch hotbar to skills code", "hotbar", "set_layer"],
    ["select hotbar slot 4", "hotbar", "select_slot"],
  ];

  for (const [utterance, domain, action] of cases) {
    const parsed = ocb.parseOsControlIntent(utterance);
    assert.ok(parsed, `should parse: ${utterance}`);
    assert.equal(parsed.domain, domain, utterance);
    assert.equal(parsed.action, action, utterance);
  }

  assert.equal(ocb.parseOsControlIntent("explain why the build failed in main.cjs"), null);
  assert.equal(ocb.parseOsControlIntent("write a poem about stars"), null);
});

test("controlled state store applies + reads back all 10 domains and detects read-back mismatch honestly", async () => {
  const store = ocb.createControlledOsStateStore();
  const bridge = ocb.createOsControlBridge({ controlledState: store });

  const utterances = [
    "set volume to 35%",
    "set brightness to 60%",
    "turn bluetooth off",
    "enable stay awake",
    "switch to uprizeos",
    "set layout mode to zen",
    "set theme to light",
    "set fusion preset to balanced",
    "pin context",
    "select hotbar slot 7",
  ];

  for (const u of utterances) {
    const res = await bridge.execute(u, { capture: "push-to-talk" });
    assert.equal(res.schema, "aither.os_control.v1");
    assert.equal(res.ok, true, u);
    assert.equal(res.applied, true, u);
    assert.equal(res.read_back_match, true, u);
    assert.ok(res.receipt_id, u);
    assert.ok(res.spoken_reply.length > 0, u);
  }

  // Undo last receipt (hotbar slot 7 -> restores slot 1)
  const undone = await bridge.undoLast();
  assert.equal(undone.ok, true);
  assert.equal(undone.verified_state.slot, 1);

  // Faulty read-back MUST return ok: false and read_back_match: false
  const faultyStore = ocb.createControlledOsStateStore({}, {
    onReadBack: (domain, snap) => (domain === "audio" ? { ...snap, volume: 99 } : snap),
  });
  const faultyBridge = ocb.createOsControlBridge({ controlledState: faultyStore });
  const bad = await faultyBridge.execute("set volume to 25%");
  assert.equal(bad.ok, false);
  assert.equal(bad.applied, true);
  assert.equal(bad.read_back_match, false);
  assert.equal(bad.receipt_id, null);
  assert.match(bad.spoken_reply, /did not match/);
});

test("open-mic safety gate blocks destructive/connectivity-off actions until confirmed", async () => {
  const store = ocb.createControlledOsStateStore();
  const bridge = ocb.createOsControlBridge({ controlledState: store });

  const gated = await bridge.execute("turn wifi off", { capture: "open-mic", confirmed: false, speakerVerified: false });
  assert.equal(gated.ok, false);
  assert.equal(gated.needs_confirmation, true);
  assert.equal(gated.applied, false);
  assert.equal(store.read("connectivity").wifi, true);

  const allowed = await bridge.execute("turn wifi off", { capture: "open-mic", speakerVerified: true });
  assert.equal(allowed.ok, true);
  assert.equal(allowed.read_back_match, true);
  assert.equal(store.read("connectivity").wifi, false);
});

test("real local HTTP mock server verifies :47936 /os/control + fallback /config & /theme round-trips", async () => {
  const state = { os_tier: "aitheros", ui_shell: "aitheros", layout_mode: "dock", theme: "dark", volume: 50 };
  let ignoreThemeWrites = false;

  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : {};
      res.setHeader("Content-Type", "application/json");

      if (req.url === "/os/control" && req.method === "POST") {
        if (body.domain === "audio" && body.action === "set_volume") {
          state.volume = body.params.volume;
          res.end(JSON.stringify({ ok: true, applied: true }));
          return;
        }
        res.statusCode = 404;
        res.end(JSON.stringify({ error: "not implemented" }));
        return;
      }
      if (req.url.startsWith("/os/state") && req.method === "GET") {
        res.end(JSON.stringify({ ok: true, state: { volume: state.volume, muted: false } }));
        return;
      }
      if (req.url === "/config" && req.method === "POST") {
        Object.assign(state, body);
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      if (req.url === "/theme" && req.method === "POST") {
        if (!ignoreThemeWrites && body.theme) state.theme = body.theme;
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      if (req.url === "/status" || req.url === "/config") {
        res.end(JSON.stringify({ ok: true, ...state }));
        return;
      }
      res.statusCode = 404;
      res.end("{}");
    });
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const baseUrl = `http://127.0.0.1:${port}`;

  try {
    const bridge = ocb.createOsControlBridge({ desktopControlUrl: baseUrl });

    const volRes = await bridge.execute("set volume to 42%");
    assert.equal(volRes.ok, true);
    assert.equal(volRes.transport, "aither-desktop:/os/control");
    assert.equal(volRes.verified_state.volume, 42);
    assert.equal(volRes.read_back_match, true);

    // Fallback when /os/control returns 404 -> uses /config + /status read-back
    const tierRes = await bridge.execute("switch to homeos");
    assert.equal(tierRes.ok, true);
    assert.equal(tierRes.transport, "aither-desktop:/config");
    assert.equal(tierRes.verified_state.tier, "homeos");
    assert.equal(tierRes.read_back_match, true);

    // Theme mismatch when server ignores POST /theme
    ignoreThemeWrites = true;
    const themeFail = await bridge.execute("set theme to light");
    assert.equal(themeFail.ok, false);
    assert.equal(themeFail.read_back_match, false);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});

test("regression: parser edge cases, relative :47936 read-back + undo, hotbar CLI cycle, strict gpu_sleep, and complete undoLast", async () => {
  // 1. Parser edge cases: dock hotbar to left, switch the model to X, use quick local model
  const dock = ocb.parseOsControlIntent("dock hotbar to left");
  assert.deepEqual({ domain: dock.domain, action: dock.action, params: dock.params }, {
    domain: "hotbar", action: "set_dock", params: { dock: "left" },
  });

  const switchModel = ocb.parseOsControlIntent("switch the model to bonsai2-4b");
  assert.equal(switchModel.domain, "model_route");
  assert.equal(switchModel.action, "set_preferred_model");
  assert.equal(switchModel.params.preferred_model, "bonsai2-4b");

  for (const phrase of ["use quick local model", "use a fast local model", "pick quick local model"]) {
    const parsed = ocb.parseOsControlIntent(phrase);
    assert.ok(parsed, `should parse: ${phrase}`);
    assert.equal(parsed.domain, "model_route", phrase);
    assert.equal(parsed.params.preferred_model, "bonsai2-4b", phrase);
  }

  // 2. Relative volume_up over :47936 /os/control + /os/state and HTTP undoLast()
  const httpState = { volume: 35, muted: false };
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : {};
      res.setHeader("Content-Type", "application/json");
      if (req.url === "/os/control" && req.method === "POST") {
        const prev = { ...httpState };
        if (body.domain === "audio" && body.action === "volume_up") {
          httpState.volume = Math.min(100, httpState.volume + (body.params?.delta ?? 10));
          res.end(JSON.stringify({ ok: true, applied: true, previous: prev }));
          return;
        }
        if (body.domain === "audio" && body.action === "set_volume") {
          httpState.volume = body.params.volume;
          res.end(JSON.stringify({ ok: true, applied: true, previous: prev }));
          return;
        }
      }
      if (req.url.startsWith("/os/state") && req.method === "GET") {
        res.end(JSON.stringify({ ok: true, state: { ...httpState } }));
        return;
      }
      res.statusCode = 404;
      res.end("{}");
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    const httpBridge = ocb.createOsControlBridge({ desktopControlUrl: `http://127.0.0.1:${port}` });
    const volUp = await httpBridge.execute("turn volume up");
    assert.equal(volUp.ok, true);
    assert.equal(volUp.read_back_match, true);
    assert.equal(volUp.verified_state.volume, 45);

    const undoneHttp = await httpBridge.undoLast();
    assert.equal(undoneHttp.ok, true);
    assert.equal(undoneHttp.verified_state.volume, 35);
    assert.equal(httpState.volume, 35);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }

  // 3. Hotbar CLI cycle_next pre-reads status and verifies slot increment
  let hotbarSlot = 2;
  const hbBridge = ocb.createOsControlBridge({
    desktopControlUrl: "",
    runCmd: async (file, args) => {
      assert.equal(file, "awnix-mmo-hotbar");
      if (args[0] === "cycle-next") {
        hotbarSlot = (hotbarSlot % 10) + 1;
        return "ok";
      }
      if (args[0] === "status") {
        return JSON.stringify({ layer: "apps_1", slot: hotbarSlot, dock: "auto" });
      }
      throw new Error(`unexpected ${args.join(" ")}`);
    },
  });
  const hbRes = await hbBridge.execute("hotbar cycle next");
  assert.equal(hbRes.ok, true);
  assert.equal(hbRes.read_back_match, true);
  assert.equal(hbRes.verified_state.slot, 3);

  // 4. Strict gpu_sleep read-back via bridgeBase: omitting boolean gpu_sleep fails read_back_match
  const strictGpuBridge = ocb.createOsControlBridge({
    desktopControlUrl: "",
    deskBridgeUrl: "http://127.0.0.1:47931",
    fetchImpl: async (url) => {
      if (url.endsWith("/fleet/gpu-sleep")) return { ok: true, status: 200, json: async () => ({ ok: true }) };
      if (url.endsWith("/fleet/status")) return { ok: true, status: 200, json: async () => ({ ok: true }) };
      return { ok: false, status: 404, json: async () => ({}) };
    },
  });
  const gpuRes = await strictGpuBridge.execute("gpu sleep");
  assert.equal(gpuRes.ok, false);
  assert.equal(gpuRes.read_back_match, false);

  // 5. undoLast() restores model_route.preferred_model, display.scale, and power.gpu_sleep
  const store = ocb.createControlledOsStateStore({
    model_route: { routing_mode: "local_first", fusion_preset: "sovereign", preferred_model: "aithercore-14b-mixed" },
    display: { brightness: 75, night_light: false, scale: 1.5 },
    power: { stay_awake: false, profile: "balanced", gpu_sleep: false },
  });
  const undoBridge = ocb.createOsControlBridge({ controlledState: store });

  await undoBridge.execute("use model bonsai2-4b");
  assert.equal(store.read("model_route").preferred_model, "bonsai2-4b");
  const uModel = await undoBridge.undoLast();
  assert.equal(uModel.ok, true);
  assert.equal(uModel.verified_state.preferred_model, "aithercore-14b-mixed");

  await undoBridge.execute("set display scale 2");
  assert.equal(store.read("display").scale, 2);
  const uScale = await undoBridge.undoLast();
  assert.equal(uScale.ok, true);
  assert.equal(uScale.verified_state.scale, 1.5);

  await undoBridge.execute("gpu sleep");
  assert.equal(store.read("power").gpu_sleep, true);
  const uGpu = await undoBridge.undoLast();
  assert.equal(uGpu.ok, true);
  assert.equal(uGpu.verified_state.gpu_sleep, false);
});

test("regression (iter 3): switch to model <name>, strict GET /os/state read-back, and undoLast across all direct adapters", async () => {
  // 1. Parser: "switch to model <name>" & "switch to the model <name>"
  for (const phrase of ["switch to model bonsai2-27b", "switch to the model bonsai2-27b"]) {
    const parsed = ocb.parseOsControlIntent(phrase);
    assert.ok(parsed, `should parse: ${phrase}`);
    assert.equal(parsed.domain, "model_route", phrase);
    assert.equal(parsed.action, "set_preferred_model", phrase);
    assert.equal(parsed.params.preferred_model, "bonsai2-27b", phrase);
  }

  // 2. POST /os/control self-reporting verified_state when GET /os/state returns 500 MUST fail read-back
  const selfReportBridge = ocb.createOsControlBridge({
    desktopControlUrl: "http://127.0.0.1:47936",
    fetchImpl: async (url, init = {}) => {
      if (url.includes("/os/control") && init.method === "POST") {
        return {
          ok: true,
          status: 200,
          json: async () => ({ ok: true, applied: true, verified_state: { volume: 42, muted: false } }),
        };
      }
      if (url.includes("/os/state")) {
        return { ok: false, status: 500, json: async () => ({ error: "internal error" }) };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    },
  });
  const selfReportRes = await selfReportBridge.execute("set volume to 42%");
  assert.equal(selfReportRes.ok, false);
  assert.equal(selfReportRes.read_back_match, false);
  assert.deepEqual(selfReportRes.verified_state, {});
  assert.equal(selfReportRes.receipt_id, null);

  // 3. Non-relative POST /os/control omitting `previous` pre-reads GET /os/state so undoLast() works
  const httpNonRelState = { volume: 55, muted: false };
  const nonRelBridge = ocb.createOsControlBridge({
    desktopControlUrl: "http://127.0.0.1:47936",
    fetchImpl: async (url, init = {}) => {
      if (url.includes("/os/control") && init.method === "POST") {
        const body = JSON.parse(init.body || "{}");
        if (body.domain === "audio" && body.action === "set_volume") {
          httpNonRelState.volume = body.params.volume;
          httpNonRelState.muted = false;
          return { ok: true, status: 200, json: async () => ({ ok: true, applied: true }) };
        }
      }
      if (url.includes("/os/state") && init.method === "GET") {
        return { ok: true, status: 200, json: async () => ({ ok: true, state: { ...httpNonRelState } }) };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    },
  });
  const setNonRel = await nonRelBridge.execute("set volume to 20%");
  assert.equal(setNonRel.ok, true);
  assert.equal(httpNonRelState.volume, 20);
  const undoNonRel = await nonRelBridge.undoLast();
  assert.equal(undoNonRel.ok, true);
  assert.equal(undoNonRel.verified_state.volume, 55);
  assert.equal(httpNonRelState.volume, 55);

  // 4. Direct adapter: modelRouter undoLast()
  const router = createModelRouter({ routingMode: "hybrid_fusion", fusionPreset: "sovereign", preferredModel: "" });
  const mrBridge = ocb.createOsControlBridge({ desktopControlUrl: "", modelRouter: router });
  const mrSet = await mrBridge.execute("switch to model bonsai2-27b");
  assert.equal(mrSet.ok, true);
  assert.equal(mrSet.transport, "model-router");
  assert.equal(router.getSnapshot().preferred_model, "bonsai2-27b");
  const mrUndo = await mrBridge.undoLast();
  assert.equal(mrUndo.ok, true);
  assert.equal(mrUndo.verified_state.preferred_model, "");
  assert.equal(router.getSnapshot().preferred_model, "");

  // 5. Direct adapter: audioBridge undoLast() (set_volume + mute_mic)
  const audioState = { render: { volume: 40, muted: true }, capture: { muted: false } };
  const ab = {
    getState: async () => ({
      render: { ...audioState.render },
      capture: { ...audioState.capture },
    }),
    setVolume: async (v) => {
      audioState.render.volume = v;
      audioState.render.muted = false;
    },
    adjustVolume: async (d) => {
      audioState.render.volume = Math.max(0, Math.min(100, audioState.render.volume + d));
    },
    setMute: async (m) => {
      audioState.render.muted = Boolean(m);
    },
    setMicMute: async (m) => {
      audioState.capture.muted = Boolean(m);
    },
  };
  const abBridge = ocb.createOsControlBridge({ desktopControlUrl: "", audioBridge: ab });
  const abVol = await abBridge.execute("set volume to 75%");
  assert.equal(abVol.ok, true);
  assert.equal(abVol.transport, "audio-bridge");
  const abVolUndo = await abBridge.undoLast();
  assert.equal(abVolUndo.ok, true);
  assert.equal(audioState.render.volume, 40);
  assert.equal(audioState.render.muted, true);

  const abMic = await abBridge.execute("mute microphone");
  assert.equal(abMic.ok, true);
  const abMicUndo = await abBridge.undoLast();
  assert.equal(abMicUndo.ok, true);
  assert.equal(audioState.capture.muted, false);

  // 6. Direct adapter: contextBridge undoLast() (pin / unpin)
  const env = createContextEnvelope({ sessionId: "s-ctx", osTier: "aitheros", workspaceId: "ws-1" });
  const ctxBridge = ocb.createOsControlBridge({ desktopControlUrl: "", contextBridge: env });
  const ctxPin = await ctxBridge.execute("pin context");
  assert.equal(ctxPin.ok, true);
  assert.equal(ctxPin.transport, "context-envelope");
  assert.equal(env.snapshot().pinned, true);
  const ctxUndo = await ctxBridge.undoLast();
  assert.equal(ctxUndo.ok, true);
  assert.equal(ctxUndo.verified_state.pinned, false);
  assert.equal(env.snapshot().pinned, false);

  // 7. Direct adapter: encasing-shell (shellBridge) undoLast() across os.tier, layout_mode, theme, stay_awake, hotbar
  const shellState = { uiShell: "aitheros", layoutMode: "dock", theme: "dark", stayAwake: false, hotbarLayer: "apps_1" };
  const shellBridge = {
    getState: () => ({ ...shellState }),
    getTheme: () => ({ theme: shellState.theme }),
    isStayAwakeActive: () => shellState.stayAwake,
    setUiShell: (s) => { shellState.uiShell = s; },
    setLayout: (m) => { shellState.layoutMode = m; },
    setTheme: (t) => { shellState.theme = t; },
    toggleStayAwake: () => { shellState.stayAwake = !shellState.stayAwake; },
    openHotbarOnLayer: (l) => { shellState.hotbarLayer = l; },
  };
  const shBridge = ocb.createOsControlBridge({ desktopControlUrl: "", shellBridge });

  assert.equal((await shBridge.execute("switch to homeos")).ok, true);
  assert.equal(shellState.uiShell, "hearth");
  const uShellTier = await shBridge.undoLast();
  assert.equal(uShellTier.ok, true);
  assert.equal(uShellTier.verified_state.tier, "aitheros");

  assert.equal((await shBridge.execute("set layout mode to zen")).ok, true);
  assert.equal(shellState.layoutMode, "zen");
  const uShellLayout = await shBridge.undoLast();
  assert.equal(uShellLayout.ok, true);
  assert.equal(uShellLayout.verified_state.mode, "dock");

  assert.equal((await shBridge.execute("set theme to light")).ok, true);
  assert.equal(shellState.theme, "light");
  const uShellTheme = await shBridge.undoLast();
  assert.equal(uShellTheme.ok, true);
  assert.equal(uShellTheme.verified_state.theme, "dark");

  assert.equal((await shBridge.execute("enable stay awake")).ok, true);
  assert.equal(shellState.stayAwake, true);
  const uShellAwake = await shBridge.undoLast();
  assert.equal(uShellAwake.ok, true);
  assert.equal(uShellAwake.verified_state.stay_awake, false);

  assert.equal((await shBridge.execute("switch hotbar to skills code")).ok, true);
  assert.equal(shellState.hotbarLayer, "skills_code");
  const uShellHotbar = await shBridge.undoLast();
  assert.equal(uShellHotbar.ok, true);
  assert.equal(uShellHotbar.verified_state.layer, "apps_1");

  // 8. Direct adapter: awnix-mmo-hotbar set_dock & select_slot undoLast()
  const hbState = { layer: "apps_1", slot: 2, dock: "auto" };
  const hbBridge = ocb.createOsControlBridge({
    desktopControlUrl: "",
    runCmd: async (file, args) => {
      assert.equal(file, "awnix-mmo-hotbar");
      if (args[0] === "status") return JSON.stringify({ ...hbState });
      if (args[0] === "dock") { hbState.dock = args[1]; return "ok"; }
      if (args[0] === "slot") { hbState.slot = Number(args[1]); return "ok"; }
      if (args[0] === "layer") { hbState.layer = args[1]; return "ok"; }
      throw new Error(`unexpected ${args.join(" ")}`);
    },
  });
  const dockRes = await hbBridge.execute("dock hotbar to left");
  assert.equal(dockRes.ok, true);
  assert.equal(hbState.dock, "left");
  const dockUndo = await hbBridge.undoLast();
  assert.equal(dockUndo.ok, true);
  assert.equal(dockUndo.verified_state.dock, "auto");
  assert.equal(hbState.dock, "auto");

  const slotRes = await hbBridge.execute("select hotbar slot 6");
  assert.equal(slotRes.ok, true);
  assert.equal(hbState.slot, 6);
  const slotUndo = await hbBridge.undoLast();
  assert.equal(slotUndo.ok, true);
  assert.equal(slotUndo.verified_state.slot, 2);
  assert.equal(hbState.slot, 2);

  // 9. Direct adapter: aither-desktop:/config & /theme undoLast()
  const cfgState = { os_tier: "aitheros", ui_shell: "aitheros", layout_mode: "dock", theme: "dark" };
  const cfgBridge = ocb.createOsControlBridge({
    desktopControlUrl: "http://127.0.0.1:47936",
    fetchImpl: async (url, init = {}) => {
      if (url.endsWith("/os/control")) return { ok: false, status: 404, json: async () => ({}) };
      if (url.endsWith("/config") && init.method === "POST") {
        Object.assign(cfgState, JSON.parse(init.body || "{}"));
        return { ok: true, status: 200, json: async () => ({ ok: true }) };
      }
      if (url.endsWith("/theme") && init.method === "POST") {
        Object.assign(cfgState, JSON.parse(init.body || "{}"));
        return { ok: true, status: 200, json: async () => ({ ok: true }) };
      }
      if (url.endsWith("/status") || url.endsWith("/config")) {
        return { ok: true, status: 200, json: async () => ({ ok: true, ...cfgState }) };
      }
      return { ok: false, status: 404, json: async () => ({}) };
    },
  });
  const cfgTierRes = await cfgBridge.execute("switch to homeos");
  assert.equal(cfgTierRes.ok, true);
  assert.equal(cfgTierRes.transport, "aither-desktop:/config");
  assert.equal(cfgState.os_tier, "homeos");
  const cfgTierUndo = await cfgBridge.undoLast();
  assert.equal(cfgTierUndo.ok, true);
  assert.equal(cfgTierUndo.verified_state.tier, "aitheros");
  assert.equal(cfgState.os_tier, "aitheros");

  const cfgThemeRes = await cfgBridge.execute("set theme to light");
  assert.equal(cfgThemeRes.ok, true);
  assert.equal(cfgThemeRes.transport, "aither-desktop:/theme");
  assert.equal(cfgState.theme, "light");
  const cfgThemeUndo = await cfgBridge.undoLast();
  assert.equal(cfgThemeUndo.ok, true);
  assert.equal(cfgThemeUndo.verified_state.theme, "dark");
  assert.equal(cfgState.theme, "dark");
});

test("regression (iter 4): context clear returns honest non-undoable error and POST/GET /theme fallback verifies + undoes", async () => {
  // 1. contextBridge: pin/unpin undo works, clear refuses undo honestly without mutating pinned
  const env = createContextEnvelope({ sessionId: "s-iter4", osTier: "aitheros", workspaceId: "ws-iter4" });
  env.recordStep({ verb: "open_file", target: "main.cjs" });
  env.recordStep({ verb: "run_test", target: "desk" });
  env.pin(true);
  const ctxBridge = ocb.createOsControlBridge({ desktopControlUrl: "", contextBridge: env });

  const unpinRes = await ctxBridge.execute("unpin context");
  assert.equal(unpinRes.ok, true);
  assert.equal(env.snapshot().pinned, false);
  const unpinUndo = await ctxBridge.undoLast();
  assert.equal(unpinUndo.ok, true);
  assert.equal(unpinUndo.verified_state.pinned, true);
  assert.equal(env.snapshot().pinned, true);

  const clearRes = await ctxBridge.execute("clear context");
  assert.equal(clearRes.ok, true);
  assert.equal(clearRes.transport, "context-envelope");
  assert.equal(env.snapshot().recent_steps.length, 0);
  assert.equal(env.snapshot().pinned, false);

  const clearUndo = await ctxBridge.undoLast();
  assert.equal(clearUndo.ok, false);
  assert.match(String(clearUndo.error || ""), /cannot be undone/i);
  assert.equal(clearUndo.receipt_id, clearRes.receipt_id);
  assert.equal(env.snapshot().pinned, false);
  assert.equal(env.snapshot().recent_steps.length, 0);

  // 2. controlledState: clear refuses undo honestly without mutating state
  const store = ocb.createControlledOsStateStore({
    context: { pinned: false, cleared: false, recent_count: 3 },
  });
  const ctrlBridge = ocb.createOsControlBridge({ controlledState: store });
  const ctrlClear = await ctrlBridge.execute("clear context");
  assert.equal(ctrlClear.ok, true);
  assert.equal(store.read("context").cleared, true);
  assert.equal(store.read("context").recent_count, 0);

  const ctrlUndo = await ctrlBridge.undoLast();
  assert.equal(ctrlUndo.ok, false);
  assert.match(String(ctrlUndo.error || ""), /cannot be undone/i);
  assert.equal(ctrlUndo.receipt_id, ctrlClear.receipt_id);
  assert.deepEqual(store.read("context"), { pinned: false, cleared: true, recent_count: 0 });

  // 3. Ephemeral HTTP server with POST /theme + GET /theme (while /status and /config omit theme)
  let themeValue = "dark";
  let failGetTheme = false;
  let useIdShape = false;
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : {};
      res.setHeader("Content-Type", "application/json");
      if (req.url === "/status" && req.method === "GET") {
        res.end(JSON.stringify({ ok: true, service: "aither-desktop", os_tier: "aitheros" }));
        return;
      }
      if (req.url === "/config" && req.method === "GET") {
        res.end(JSON.stringify({ ok: true, layout_mode: "dock" }));
        return;
      }
      if (req.url === "/theme" && req.method === "POST") {
        if (body.theme) themeValue = String(body.theme);
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      if (req.url === "/theme" && req.method === "GET") {
        if (failGetTheme) {
          res.statusCode = 404;
          res.end(JSON.stringify({ error: "theme missing" }));
          return;
        }
        res.end(JSON.stringify(useIdShape ? { ok: true, id: themeValue, name: themeValue } : { ok: true, theme: themeValue }));
        return;
      }
      res.statusCode = 404;
      res.end("{}");
    });
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    const themeBridge = ocb.createOsControlBridge({ desktopControlUrl: `http://127.0.0.1:${port}` });
    const setLight = await themeBridge.execute("set theme to light");
    assert.equal(setLight.ok, true);
    assert.equal(setLight.read_back_match, true);
    assert.equal(setLight.transport, "aither-desktop:/theme");
    assert.equal(setLight.verified_state.theme, "light");
    assert.equal(themeValue, "light");

    const undoLight = await themeBridge.undoLast();
    assert.equal(undoLight.ok, true);
    assert.equal(undoLight.verified_state.theme, "dark");
    assert.equal(themeValue, "dark");

    // Also verify GET /theme returning { id, name } without .theme works
    useIdShape = true;
    const setLightId = await themeBridge.execute("set theme to light");
    assert.equal(setLightId.ok, true);
    assert.equal(setLightId.read_back_match, true);
    assert.equal(setLightId.verified_state.theme, "light");

    // And failing GET /theme when /status + /config omit theme fails read-back honestly
    failGetTheme = true;
    const setDarkFail = await themeBridge.execute("set theme to dark");
    assert.equal(setDarkFail.ok, false);
    assert.equal(setDarkFail.read_back_match, false);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});

test("D2: aither-desktop dict theme {theme:{preset:'hearth'}} reads back even when /status has unrelated id", async () => {
  const http = require("node:http");
  let currentTheme = { preset: "aither", accent_primary: "#6ea8fe" };
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      if (req.url === "/status" && req.method === "GET") {
        // /status carries an unrelated node id and omits theme -> must still fetch /theme!
        res.end(JSON.stringify({ ok: true, id: "awnix0-desktop", ui_shell: "aitheros" }));
        return;
      }
      if (req.url === "/config" && req.method === "GET") {
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      if (req.url === "/theme" && req.method === "POST") {
        const body = JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}");
        currentTheme = { preset: String(body.theme || body.preset || "hearth") };
        res.end(JSON.stringify({ ok: true }));
        return;
      }
      if (req.url === "/theme" && req.method === "GET") {
        res.end(JSON.stringify({ theme: currentTheme, presets: ["aither", "hearth"] }));
        return;
      }
      res.statusCode = 404;
      res.end("{}");
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    const bridge = ocb.createOsControlBridge({ desktopControlUrl: `http://127.0.0.1:${port}` });
    const res = await bridge.execute("set theme to hearth");
    assert.equal(res.ok, true);
    assert.equal(res.read_back_match, true);
    assert.equal(res.verified_state.theme, "hearth");
    assert.equal(currentTheme.preset, "hearth");
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});
