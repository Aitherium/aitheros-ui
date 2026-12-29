"use strict";

/**
 * os-control-bridge.cjs -- deterministic voice-first & action-bar OS config/control
 * bridge (`aither.os_control.v1`) with real apply + immediate independent read-back,
 * open-mic safety confirmation gate, and bounded undoable receipt ring.
 *
 * Covers 10 domains:
 *   audio, display, connectivity, power, os.tier, layout_mode,
 *   theme, model_route, context, hotbar
 *
 * Pure Node (zero Electron imports; all transports injectable).
 */

const { execFile } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { AITHER_ALIASES_ALT, WAKE_GREETINGS_ALT } = require("../vendor/awkit-shell/shared/voice-wake.cjs");

const OS_CONTROL_SCHEMA = "aither.os_control.v1";
const OS_CONTROL_DOMAINS = Object.freeze([
  "audio",
  "display",
  "connectivity",
  "power",
  "os.tier",
  "layout_mode",
  "theme",
  "model_route",
  "context",
  "hotbar",
]);
const MAX_RECEIPTS = 20;

const DEFAULT_HOTBAR_MANIFEST = Object.freeze({
  layers: { apps_1: [], apps_2: [] },
  bank_order: [
    "dock1", "dock2", "apps_1", "apps_2", "skills_web", "skills_code",
    "skills_media", "input", "nav", "pillars", "spirits", "crew",
  ],
});

function loadHotbarManifest(fsImpl = fs) {
  const candidates = [
    path.resolve(__dirname, "..", "..", "packages", "awkit-shell", "shared", "hotbar-manifest.json"),
    path.resolve(__dirname, "..", "..", "..", "packages", "awkit-shell", "shared", "hotbar-manifest.json"),
  ];
  for (const p of candidates) {
    try {
      if (fsImpl.existsSync(p)) {
        const doc = JSON.parse(fsImpl.readFileSync(p, "utf8"));
        if (doc && typeof doc === "object") return doc;
      }
    } catch { /* fallback */ }
  }
  return DEFAULT_HOTBAR_MANIFEST;
}

const DEFAULT_RUN_CMD = (file, args, timeoutMs = 2500) =>
  new Promise((resolve, reject) => {
    execFile(
      file,
      args,
      { timeout: timeoutMs, windowsHide: true, maxBuffer: 512 * 1024 },
      (err, stdout, stderr) => {
        if (err) {
          const e = new Error(String((stderr || err.message || err)).trim());
          e.code = err.code;
          reject(e);
          return;
        }
        resolve(String(stdout || ""));
      },
    );
  });

const DEFAULT_UNIX_SEND = (sockPath, message, timeoutMs = 1500) =>
  new Promise((resolve, reject) => {
    if (!sockPath) {
      reject(new Error("no socket path"));
      return;
    }
    const client = net.createConnection({ path: sockPath });
    let data = "";
    let settled = false;
    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        client.destroy();
        reject(new Error("unix socket timeout"));
      }
    }, timeoutMs);
    if (timer.unref) timer.unref();

    client.on("connect", () => {
      client.write(`${String(message || "").trim()}\n`);
    });
    client.on("data", (chunk) => {
      data += chunk.toString("utf8");
      if (data.includes("\n")) {
        settled = true;
        clearTimeout(timer);
        client.end();
        resolve(data.trim());
      }
    });
    client.on("end", () => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        resolve(data.trim());
      }
    });
    client.on("error", (err) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(err);
      }
    });
  });

function stripWakeAndFillers(rawText) {
  let s = String(rawText || "").trim();
  if (!s) return "";
  const wakePrefixRe = new RegExp(
    `^(?:(?:${WAKE_GREETINGS_ALT})\\s+)?(?:${AITHER_ALIASES_ALT})[,:\\s-]+`,
    "i",
  );
  s = s.replace(wakePrefixRe, "").trim();
  s = s.replace(/^(?:please|can you|could you|would you|hey|ok|okay)\s+/i, "").trim();
  s = s.replace(/^(?:please|now)\s+/i, "").trim();
  s = s.replace(/[.!?]+$/, "").trim();
  return s;
}

function clampPct(n) {
  const num = Number(n);
  if (!Number.isFinite(num)) return 50;
  return Math.max(0, Math.min(100, Math.round(num)));
}

function parseHotbarSlotFromManifest(lower, manifest) {
  const layers = (manifest && manifest.layers) || {};
  const entries = [
    ...(Array.isArray(layers.apps_1) ? layers.apps_1 : []),
    ...(Array.isArray(layers.apps_2) ? layers.apps_2 : []),
  ];
  for (let i = 0; i < entries.length; i += 1) {
    const entry = entries[i];
    if (!entry) continue;
    const label = String(entry.label || "").toLowerCase();
    const match = String(entry.match || "").toLowerCase();
    const id = String(entry.id || "").toLowerCase().replace(/^slot_/, "");
    if (
      (label && lower.includes(label))
      || (match && lower.includes(match))
      || (id && new RegExp(`\\b${id}\\b`).test(lower))
    ) {
      const keyMatch = String(entry.key || "").match(/^F(\d+)$/i);
      const slot = keyMatch ? Number(keyMatch[1]) : (i % 10) + 1;
      return { slot, label: entry.label || id, id: entry.id };
    }
  }
  return null;
}

/**
 * Deterministic voice/command parser across all 10 OS-control domains.
 * Returns null for general questions or coding/agent turns so they pass through cleanly.
 */
function parseOsControlIntent(text, { hotbarManifest = loadHotbarManifest() } = {}) {
  const clean = stripWakeAndFillers(text);
  if (!clean) return null;
  const lower = clean.toLowerCase();

  // 1. os.tier (skip when explicitly targeting a theme)
  if (!/\btheme\b/.test(lower)
    && (/\b(?:switch|set|change|use|enter|enable)\b.*\b(?:homeos|home os|hearth|aitheros|aither os|uprizeos|uprize os|uprize|fairies)\b/i.test(lower)
      || /^(?:homeos|hearth|aitheros|uprizeos|fairies)(?:\s+mode|\s+tier)?$/i.test(lower))) {
    let tier = "aitheros";
    if (/\b(?:homeos|home os|hearth)\b/.test(lower)) tier = "homeos";
    else if (/\b(?:uprizeos|uprize os|uprize)\b/.test(lower)) tier = "uprizeos";
    else if (/\bfairies\b/.test(lower)) tier = "fairies";
    return { domain: "os.tier", action: "set_tier", params: { tier }, raw: clean, requiresConfirm: false };
  }

  // 2. layout_mode (never hijack explicit hotbar dock commands)
  if (!/\bhotbar\b/.test(lower) && (/\b(?:layout|mode|window mode|shell mode)\b/.test(lower)
    || /^(?:dock|docked|float|floating|focus mode|zen mode|exit zen)\b/.test(lower))) {
    let mode = null;
    if (/\b(?:dock|docked)\b/.test(lower)) mode = "dock";
    else if (/\b(?:float|floating)\b/.test(lower)) mode = "float";
    else if (/\bfocus\b/.test(lower)) mode = "focus";
    else if (/\bzen\b/.test(lower)) mode = /\b(?:off|exit|leave)\b/.test(lower) ? "dock" : "zen";
    if (mode) {
      return { domain: "layout_mode", action: "set_layout", params: { mode }, raw: clean, requiresConfirm: false };
    }
  }

  // 3. theme
  if (/\btheme\b/.test(lower) || /\b(?:dark mode|light mode|warm theme|hearth theme|high contrast|aither theme)\b/.test(lower)) {
    let theme = null;
    if (/\bdark\b/.test(lower)) theme = "dark";
    else if (/\blight\b/.test(lower)) theme = "light";
    else if (/\b(?:hearth|warm)\b/.test(lower)) theme = "hearth";
    else if (/\bhigh[- ]?contrast\b/.test(lower)) theme = "high_contrast";
    else if (/\baither\b/.test(lower)) theme = "aither";
    if (theme) {
      return { domain: "theme", action: "set_theme", params: { theme }, raw: clean, requiresConfirm: false };
    }
  }

  // 4. audio
  if (/\b(?:volume|mute|unmute|sound|audio|speaker|microphone|mic)\b/.test(lower)) {
    if (/\b(?:open|show)\b.*\b(?:audio|sound)\b/.test(lower)) {
      return { domain: "audio", action: "open_settings", params: { tab: "audio" }, raw: clean, requiresConfirm: false };
    }
    const isMic = /\b(?:mic|microphone)\b/.test(lower);
    if (/\bunmute\b/.test(lower)) {
      return { domain: "audio", action: isMic ? "unmute_mic" : "unmute", params: { muted: false, target: isMic ? "mic" : "sink" }, raw: clean, requiresConfirm: false };
    }
    if (/\bmute\b/.test(lower)) {
      return { domain: "audio", action: isMic ? "mute_mic" : "mute", params: { muted: true, target: isMic ? "mic" : "sink" }, raw: clean, requiresConfirm: false };
    }
    const pctMatch = lower.match(/\b(\d{1,3})\s*%?/);
    if (pctMatch && /\b(?:set|to|at|volume)\b/.test(lower)) {
      return { domain: "audio", action: "set_volume", params: { volume: clampPct(pctMatch[1]), muted: false }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:up|louder|raise|increase|turn up)\b/.test(lower)) {
      return { domain: "audio", action: "volume_up", params: { delta: 10 }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:down|quieter|lower|decrease|turn down)\b/.test(lower)) {
      return { domain: "audio", action: "volume_down", params: { delta: -10 }, raw: clean, requiresConfirm: false };
    }
  }

  // 5. display
  if (/\b(?:brightness|backlight|night ?light|blue light|display scale|screen scale|display settings)\b/.test(lower)) {
    if (/\b(?:open|show)\b.*\bdisplay\b/.test(lower)) {
      return { domain: "display", action: "open_settings", params: { tab: "display" }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:night ?light|blue light)\b/.test(lower)) {
      const enabled = !/\b(?:off|disable)\b/.test(lower);
      return { domain: "display", action: "set_night_light", params: { night_light: enabled }, raw: clean, requiresConfirm: false };
    }
    const scaleMatch = lower.match(/\bscale\b.*?(\d(?:\.\d+)?)/);
    if (scaleMatch) {
      const scale = Math.max(1, Math.min(3, Number(scaleMatch[1]) || 1));
      return { domain: "display", action: "set_scale", params: { scale }, raw: clean, requiresConfirm: false };
    }
    const pctMatch = lower.match(/\b(\d{1,3})\s*%?/);
    if (pctMatch) {
      return { domain: "display", action: "set_brightness", params: { brightness: clampPct(pctMatch[1]) }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:up|brighter|increase|raise)\b/.test(lower)) {
      return { domain: "display", action: "brightness_up", params: { delta: 10 }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:down|dimmer|dim|decrease|lower)\b/.test(lower)) {
      return { domain: "display", action: "brightness_down", params: { delta: -10 }, raw: clean, requiresConfirm: false };
    }
  }

  // 6. connectivity
  if (/\b(?:wi-?fi|wifi|bluetooth|tailscale|aithermesh|mesh)\b/.test(lower)) {
    const target = /\b(?:wi-?fi|wifi)\b/.test(lower)
      ? "wifi"
      : /\bbluetooth\b/.test(lower)
        ? "bluetooth"
        : "tailscale";
    if (/\b(?:open|show)\b/.test(lower) && target !== "tailscale") {
      return { domain: "connectivity", action: "open_settings", params: { tab: target }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:off|disable|disconnect|down)\b/.test(lower)) {
      return {
        domain: "connectivity",
        action: `${target}_off`,
        params: { target, enabled: false },
        raw: clean,
        requiresConfirm: true,
      };
    }
    if (/\b(?:on|enable|connect|up)\b/.test(lower)) {
      return {
        domain: "connectivity",
        action: `${target}_on`,
        params: { target, enabled: true },
        raw: clean,
        requiresConfirm: false,
      };
    }
  }

  // 7. power
  if (/\b(?:stay awake|keep awake|caffeine|power profile|power saver|power-saver|balanced power|performance mode|gpu sleep|wake gpu|gpu wake)\b/.test(lower)) {
    if (/\bgpu sleep\b/.test(lower)) {
      return { domain: "power", action: "gpu_sleep", params: { gpu_sleep: true }, raw: clean, requiresConfirm: true };
    }
    if (/\b(?:wake gpu|gpu wake)\b/.test(lower)) {
      return { domain: "power", action: "gpu_wake", params: { gpu_sleep: false }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:stay awake|keep awake|caffeine)\b/.test(lower)) {
      const enabled = !/\b(?:off|disable|stop)\b/.test(lower);
      return { domain: "power", action: "set_stay_awake", params: { stay_awake: enabled }, raw: clean, requiresConfirm: false };
    }
    if (/\bperformance\b/.test(lower)) {
      return { domain: "power", action: "set_profile", params: { profile: "performance" }, raw: clean, requiresConfirm: false };
    }
    if (/\bpower[- ]?saver\b/.test(lower)) {
      return { domain: "power", action: "set_profile", params: { profile: "power-saver" }, raw: clean, requiresConfirm: false };
    }
    if (/\bbalanced\b/.test(lower)) {
      return { domain: "power", action: "set_profile", params: { profile: "balanced" }, raw: clean, requiresConfirm: false };
    }
  }

  // 8. model_route
  if (/\b(?:model route|routing mode|model posture|fusion preset|sovereign mode|local only|local-only|local first|hybrid fusion|cloud primary)\b/.test(lower)
    || /\b(?:switch(?:\s+to)?|use|set|pick)\s+(?:a\s+|the\s+)?(?:(?:quick|fast|light)\s+)?(?:local\s+)?model\b/.test(lower)) {
    if (/\bsovereign\b/.test(lower)) {
      return { domain: "model_route", action: "set_fusion_preset", params: { fusion_preset: "sovereign" }, raw: clean, requiresConfirm: false };
    }
    if (/\bbalanced\b/.test(lower)) {
      return { domain: "model_route", action: "set_fusion_preset", params: { fusion_preset: "balanced" }, raw: clean, requiresConfirm: false };
    }
    if (/\bmax\b/.test(lower)) {
      return { domain: "model_route", action: "set_fusion_preset", params: { fusion_preset: "max" }, raw: clean, requiresConfirm: false };
    }
    if (/\blocal[- ]only\b/.test(lower)) {
      return { domain: "model_route", action: "set_routing_mode", params: { routing_mode: "local_only" }, raw: clean, requiresConfirm: false };
    }
    if (/\blocal[- ]first\b/.test(lower)) {
      return { domain: "model_route", action: "set_routing_mode", params: { routing_mode: "local_first" }, raw: clean, requiresConfirm: false };
    }
    if (/\bhybrid\b/.test(lower)) {
      return { domain: "model_route", action: "set_routing_mode", params: { routing_mode: "hybrid_fusion" }, raw: clean, requiresConfirm: false };
    }
    if (/\bcloud\b/.test(lower)) {
      return { domain: "model_route", action: "set_routing_mode", params: { routing_mode: "cloud_primary" }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:quick|fast|light)\s+local\s+model\b/.test(lower)) {
      return {
        domain: "model_route",
        action: "set_preferred_model",
        params: { preferred_model: "bonsai2-4b", routing_mode: "local_first" },
        raw: clean,
        requiresConfirm: false,
      };
    }
    if (/\blocal\s+model\b/.test(lower)) {
      return { domain: "model_route", action: "set_routing_mode", params: { routing_mode: "local_only" }, raw: clean, requiresConfirm: false };
    }
    const modelMatch = clean.match(/\b(?:switch|use|set|pick)\s+(?:to\s+)?(?:the\s+)?model\s+(?:to\s+)?([A-Za-z0-9._:/-]{2,64})/i);
    if (modelMatch) {
      return { domain: "model_route", action: "set_preferred_model", params: { preferred_model: modelMatch[1] }, raw: clean, requiresConfirm: false };
    }
  }

  // 9. context
  if (/\bcontext\b/.test(lower) && /\b(?:pin|unpin|clear|reset|flush)\b/.test(lower)) {
    if (/\bunpin\b/.test(lower)) {
      return { domain: "context", action: "unpin", params: { pinned: false }, raw: clean, requiresConfirm: false };
    }
    if (/\bpin\b/.test(lower)) {
      return { domain: "context", action: "pin", params: { pinned: true }, raw: clean, requiresConfirm: false };
    }
    return { domain: "context", action: "clear", params: { cleared: true }, raw: clean, requiresConfirm: false };
  }

  // 10. hotbar
  if (/\b(?:hotbar|deck|layer|slot)\b/.test(lower) || /\bf([1-9]|10)\b/.test(lower)) {
    const banks = Array.isArray(hotbarManifest?.bank_order) ? hotbarManifest.bank_order : DEFAULT_HOTBAR_MANIFEST.bank_order;
    const dockEdge = lower.match(/\bdock(?:\s+(?:the\s+)?hotbar)?\s+(?:to\s+)?(auto|bottom|top|left|right)\b/);
    if (/\bhotbar\b/.test(lower) && dockEdge) {
      return { domain: "hotbar", action: "set_dock", params: { dock: dockEdge[1] }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:next|cycle next)\b/.test(lower)) {
      return { domain: "hotbar", action: "cycle_next", params: { direction: "next" }, raw: clean, requiresConfirm: false };
    }
    if (/\b(?:prev|previous|cycle prev)\b/.test(lower)) {
      return { domain: "hotbar", action: "cycle_prev", params: { direction: "prev" }, raw: clean, requiresConfirm: false };
    }
    const slotNum = lower.match(/\b(?:slot|f)\s*([1-9]|10)\b/);
    if (slotNum) {
      return { domain: "hotbar", action: "select_slot", params: { slot: Number(slotNum[1]) }, raw: clean, requiresConfirm: false };
    }
    const layerNum = lower.match(/\b(?:layer|deck)\s*([1-6])\b/);
    if (layerNum) {
      const idx = Number(layerNum[1]) - 1;
      return { domain: "hotbar", action: "set_layer", params: { layer: banks[idx] || `layer_${layerNum[1]}`, layer_index: Number(layerNum[1]) }, raw: clean, requiresConfirm: false };
    }
    for (const bank of banks) {
      const spaced = bank.replace(/_/g, " ");
      if (lower.includes(bank) || lower.includes(spaced)) {
        return { domain: "hotbar", action: "set_layer", params: { layer: bank }, raw: clean, requiresConfirm: false };
      }
    }
    const namedSlot = parseHotbarSlotFromManifest(lower, hotbarManifest);
    if (namedSlot) {
      return { domain: "hotbar", action: "select_slot", params: { slot: namedSlot.slot, slot_id: namedSlot.id }, raw: clean, requiresConfirm: false };
    }
  }

  return null;
}

/**
 * Explicit controlled state store for headless/offline CI & showcase verification.
 * Applies mutations to an isolated state object and reads back independently
 * (supporting optional `onReadBack` fault injection to verify mismatch honesty).
 */
function createControlledOsStateStore(initial = {}, { onReadBack = null } = {}) {
  const state = {
    audio: { volume: 60, muted: false, mic_muted: false, ...(initial.audio || {}) },
    display: { brightness: 75, night_light: false, scale: 1.0, ...(initial.display || {}) },
    connectivity: { wifi: true, bluetooth: true, tailscale: true, ...(initial.connectivity || {}) },
    power: { stay_awake: false, profile: "balanced", gpu_sleep: false, ...(initial.power || {}) },
    "os.tier": { tier: "aitheros", ...(initial["os.tier"] || {}) },
    layout_mode: { mode: "dock", ...(initial.layout_mode || {}) },
    theme: { theme: "dark", ...(initial.theme || {}) },
    model_route: { routing_mode: "local_first", fusion_preset: "sovereign", preferred_model: "", ...(initial.model_route || {}) },
    context: { pinned: false, cleared: false, recent_count: 0, ...(initial.context || {}) },
    hotbar: { layer: "apps_1", slot: 1, dock: "auto", ...(initial.hotbar || {}) },
  };

  function apply(intent) {
    const { domain, action, params = {} } = intent;
    const prev = { ...(state[domain] || {}) };
    if (domain === "audio") {
      if (action === "set_volume") {
        state.audio.volume = clampPct(params.volume);
        state.audio.muted = false;
      } else if (action === "volume_up" || action === "volume_down") {
        state.audio.volume = clampPct(state.audio.volume + (Number(params.delta) || 0));
      } else if (action === "mute") state.audio.muted = true;
      else if (action === "unmute") state.audio.muted = false;
      else if (action === "mute_mic") state.audio.mic_muted = true;
      else if (action === "unmute_mic") state.audio.mic_muted = false;
      else if (action === "open_settings") state.audio.settings_tab = "audio";
    } else if (domain === "display") {
      if (action === "set_brightness") state.display.brightness = clampPct(params.brightness);
      else if (action === "brightness_up" || action === "brightness_down") {
        state.display.brightness = clampPct(state.display.brightness + (Number(params.delta) || 0));
      } else if (action === "set_night_light") state.display.night_light = Boolean(params.night_light);
      else if (action === "set_scale") state.display.scale = Number(params.scale) || 1;
      else if (action === "open_settings") state.display.settings_tab = "display";
    } else if (domain === "connectivity") {
      if (params.target && typeof params.enabled === "boolean") {
        state.connectivity[params.target] = params.enabled;
      } else if (action === "open_settings") {
        state.connectivity.settings_tab = params.tab || "wifi";
      }
    } else if (domain === "power") {
      if (action === "set_stay_awake") state.power.stay_awake = Boolean(params.stay_awake);
      else if (action === "set_profile") state.power.profile = String(params.profile || "balanced");
      else if (action === "gpu_sleep") state.power.gpu_sleep = true;
      else if (action === "gpu_wake") state.power.gpu_sleep = false;
    } else if (domain === "os.tier") {
      state["os.tier"].tier = String(params.tier || "aitheros");
    } else if (domain === "layout_mode") {
      state.layout_mode.mode = String(params.mode || "dock");
    } else if (domain === "theme") {
      state.theme.theme = String(params.theme || "dark");
    } else if (domain === "model_route") {
      if (params.routing_mode) state.model_route.routing_mode = String(params.routing_mode);
      if (params.fusion_preset) state.model_route.fusion_preset = String(params.fusion_preset);
      if (params.preferred_model !== undefined) state.model_route.preferred_model = String(params.preferred_model);
    } else if (domain === "context") {
      if (action === "pin") { state.context.pinned = true; state.context.cleared = false; }
      else if (action === "unpin") { state.context.pinned = false; }
      else if (action === "clear") { state.context.pinned = false; state.context.cleared = true; state.context.recent_count = 0; }
    } else if (domain === "hotbar") {
      if (params.layer) state.hotbar.layer = String(params.layer);
      if (params.slot) state.hotbar.slot = Number(params.slot);
      if (params.dock) state.hotbar.dock = String(params.dock);
      if (action === "cycle_next") state.hotbar.slot = (state.hotbar.slot % 10) + 1;
      if (action === "cycle_prev") state.hotbar.slot = ((state.hotbar.slot + 8) % 10) + 1;
    }
    return { applied: true, previous: prev, expected: computeExpected(domain, action, params, prev) };
  }

  function computeExpected(domain, action, params, prev) {
    if (domain === "audio") {
      if (action === "set_volume") return { volume: clampPct(params.volume), muted: false };
      if (action === "volume_up" || action === "volume_down") return { volume: clampPct((prev.volume ?? 60) + (Number(params.delta) || 0)) };
      if (action === "mute") return { muted: true };
      if (action === "unmute") return { muted: false };
      if (action === "mute_mic") return { mic_muted: true };
      if (action === "unmute_mic") return { mic_muted: false };
      if (action === "open_settings") return { settings_tab: "audio" };
    }
    if (domain === "display") {
      if (action === "set_brightness") return { brightness: clampPct(params.brightness) };
      if (action === "brightness_up" || action === "brightness_down") return { brightness: clampPct((prev.brightness ?? 75) + (Number(params.delta) || 0)) };
      if (action === "set_night_light") return { night_light: Boolean(params.night_light) };
      if (action === "set_scale") return { scale: Number(params.scale) || 1 };
      if (action === "open_settings") return { settings_tab: "display" };
    }
    if (domain === "connectivity") {
      if (params.target && typeof params.enabled === "boolean") return { [params.target]: params.enabled };
      if (action === "open_settings") return { settings_tab: params.tab || "wifi" };
    }
    if (domain === "power") {
      if (action === "set_stay_awake") return { stay_awake: Boolean(params.stay_awake) };
      if (action === "set_profile") return { profile: String(params.profile || "balanced") };
      if (action === "gpu_sleep") return { gpu_sleep: true };
      if (action === "gpu_wake") return { gpu_sleep: false };
    }
    if (domain === "os.tier") return { tier: String(params.tier || "aitheros") };
    if (domain === "layout_mode") return { mode: String(params.mode || "dock") };
    if (domain === "theme") return { theme: String(params.theme || "dark") };
    if (domain === "model_route") {
      const out = {};
      if (params.routing_mode) out.routing_mode = String(params.routing_mode);
      if (params.fusion_preset) out.fusion_preset = String(params.fusion_preset);
      if (params.preferred_model !== undefined) out.preferred_model = String(params.preferred_model);
      return out;
    }
    if (domain === "context") {
      if (action === "pin") return { pinned: true };
      if (action === "unpin") return { pinned: false };
      if (action === "clear") return { pinned: false, recent_count: 0 };
    }
    if (domain === "hotbar") {
      const out = {};
      if (params.layer) out.layer = String(params.layer);
      if (params.slot) out.slot = Number(params.slot);
      if (params.dock) out.dock = String(params.dock);
      if (action === "cycle_next") out.slot = ((prev.slot ?? 1) % 10) + 1;
      if (action === "cycle_prev") out.slot = (((prev.slot ?? 1) + 8) % 10) + 1;
      return out;
    }
    return {};
  }

  function read(domain) {
    const snap = { ...(state[domain] || {}) };
    return typeof onReadBack === "function" ? onReadBack(domain, snap) : snap;
  }

  function snapshotAll() {
    const out = {};
    for (const d of OS_CONTROL_DOMAINS) out[d] = { ...state[d] };
    return out;
  }

  return { apply, read, snapshotAll };
}

function valuesMatchExpected(expected, actual) {
  if (!expected || typeof expected !== "object") return false;
  if (!actual || typeof actual !== "object") return false;
  const keys = Object.keys(expected);
  if (!keys.length) return false;
  for (const k of keys) {
    const exp = expected[k];
    const act = actual[k];
    if (typeof exp === "number" && typeof act === "number") {
      if (Math.abs(exp - act) > 0.05) return false;
    } else if (exp !== act) {
      return false;
    }
  }
  return true;
}

function formatReply(domain, action, verified, ok, readBackMatch) {
  if (!ok || !readBackMatch) {
    return {
      spoken: `Could not verify ${domain} ${action}: read-back did not match.`,
      display: `${domain}.${action} failed read-back verification`,
    };
  }
  if (domain === "audio") {
    if (action === "mute" || action === "mute_mic") return { spoken: `${action === "mute_mic" ? "Microphone" : "Audio"} muted.`, display: `audio: muted` };
    if (action === "unmute" || action === "unmute_mic") return { spoken: `${action === "mute_mic" ? "Microphone" : "Audio"} unmuted.`, display: `audio: unmuted` };
    if (verified.volume != null) return { spoken: `Volume is ${verified.volume} percent.`, display: `volume: ${verified.volume}%` };
  }
  if (domain === "display") {
    if (verified.brightness != null && action.includes("brightness")) return { spoken: `Brightness set to ${verified.brightness} percent.`, display: `brightness: ${verified.brightness}%` };
    if (action === "set_night_light") return { spoken: `Night light ${verified.night_light ? "on" : "off"}.`, display: `night light: ${verified.night_light ? "on" : "off"}` };
    if (action === "set_scale") return { spoken: `Display scale set to ${verified.scale}.`, display: `scale: ${verified.scale}` };
  }
  if (domain === "connectivity") {
    const k = Object.keys(verified).find((x) => ["wifi", "bluetooth", "tailscale"].includes(x));
    if (k) return { spoken: `${k} is now ${verified[k] ? "on" : "off"}.`, display: `${k}: ${verified[k] ? "on" : "off"}` };
  }
  if (domain === "power") {
    if (action === "set_stay_awake") return { spoken: `Stay awake ${verified.stay_awake ? "enabled" : "disabled"}.`, display: `stay awake: ${verified.stay_awake ? "on" : "off"}` };
    if (action === "set_profile") return { spoken: `Power profile set to ${verified.profile}.`, display: `power profile: ${verified.profile}` };
    if (action === "gpu_sleep" || action === "gpu_wake") return { spoken: `GPU sleep ${verified.gpu_sleep ? "enabled" : "disabled"}.`, display: `gpu_sleep: ${verified.gpu_sleep}` };
  }
  if (domain === "os.tier") return { spoken: `Switched OS tier to ${verified.tier}.`, display: `os.tier: ${verified.tier}` };
  if (domain === "layout_mode") return { spoken: `Layout mode set to ${verified.mode}.`, display: `layout_mode: ${verified.mode}` };
  if (domain === "theme") return { spoken: `Theme set to ${verified.theme}.`, display: `theme: ${verified.theme}` };
  if (domain === "model_route") {
    const val = verified.fusion_preset || verified.routing_mode || verified.preferred_model || "updated";
    return { spoken: `Model routing updated (${val}).`, display: `model_route: ${val}` };
  }
  if (domain === "context") {
    return {
      spoken: action === "clear" ? "Context cleared." : `Context ${verified.pinned ? "pinned" : "unpinned"}.`,
      display: `context: ${action}`,
    };
  }
  if (domain === "hotbar") {
    const detail = verified.layer || (verified.slot != null ? `slot ${verified.slot}` : verified.dock || action);
    return { spoken: `Hotbar set to ${detail}.`, display: `hotbar: ${detail}` };
  }
  return { spoken: `${domain} updated.`, display: `${domain}.${action} verified` };
}

function createOsControlBridge({
  fetchImpl = globalThis.fetch,
  desktopControlUrl = "http://127.0.0.1:47936",
  deskBridgeUrl = "http://127.0.0.1:47931",
  runtimeDir = process.env.XDG_RUNTIME_DIR || os.tmpdir(),
  controlCenterSock = "",
  hotbarSock = "",
  runCmd = DEFAULT_RUN_CMD,
  unixSend = DEFAULT_UNIX_SEND,
  fsImpl = fs,
  homeDir = os.homedir(),
  platform = process.platform,
  now = Date.now,
  audioBridge = null,
  shellBridge = null,
  modelRouter = null,
  contextBridge = null,
  controlledState = null,
  hotbarManifest = loadHotbarManifest(fsImpl),
} = {}) {
  const ccSock = controlCenterSock || path.join(runtimeDir, "awnix-control-center.sock");
  const hbSock = hotbarSock || path.join(runtimeDir, "awnix-mmo-hotbar.sock");
  const desktopBase = String(desktopControlUrl || "").replace(/\/+$/, "");
  const bridgeBase = String(deskBridgeUrl || "").replace(/\/+$/, "");
  const receipts = [];

  async function fetchJson(url, init = {}) {
    if (typeof fetchImpl !== "function") return null;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 2000);
    if (timer.unref) timer.unref();
    try {
      const res = await fetchImpl(url, { ...init, signal: controller.signal });
      const data = await res.json().catch(() => null);
      return { ok: Boolean(res && res.ok), status: res ? res.status : 0, data };
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
    }
  }

  async function tryDesktopOsEndpoint(intent) {
    if (!desktopBase || typeof fetchImpl !== "function") return null;
    let preState = null;
    const preRes = await fetchJson(`${desktopBase}/os/state?domain=${encodeURIComponent(intent.domain)}`, {
      method: "GET",
    });
    if (preRes && preRes.ok && preRes.data && typeof preRes.data === "object") {
      const rawPre = preRes.data.state || preRes.data[intent.domain] || preRes.data;
      if (rawPre && typeof rawPre === "object") preState = rawPre;
    }
    const postRes = await fetchJson(`${desktopBase}/os/control`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain: intent.domain, action: intent.action, params: intent.params || {} }),
    });
    if (!postRes || postRes.status === 404 || postRes.status === 405 || !postRes.ok) return null;
    const readRes = await fetchJson(`${desktopBase}/os/state?domain=${encodeURIComponent(intent.domain)}`, {
      method: "GET",
    });
    const hasIndependentRead = Boolean(readRes && readRes.ok && readRes.data && typeof readRes.data === "object");
    const rawVerified = hasIndependentRead
      ? (readRes.data.state || readRes.data[intent.domain] || readRes.data)
      : null;
    const verified = (rawVerified && typeof rawVerified === "object") ? rawVerified : {};
    const postPrev = postRes.data?.previous && typeof postRes.data.previous === "object" && Object.keys(postRes.data.previous).length
      ? postRes.data.previous
      : null;
    const prevObj = postPrev || preState;
    const prev = prevObj || {};
    const expected = expectedFromIntent(intent, prev);
    const match = hasIndependentRead && valuesMatchExpected(expected, verified);
    return {
      applied: Boolean(postRes.data?.applied !== false),
      verified,
      readBackMatch: match,
      transport: "aither-desktop:/os/control",
      previous: prevObj || null,
    };
  }

  function expectedFromIntent(intent, prev = {}) {
    const { domain, action, params = {} } = intent;
    if (domain === "audio") {
      if (action === "set_volume") return { volume: clampPct(params.volume), muted: false };
      if (action === "volume_up" || action === "volume_down") {
        if (typeof prev.volume === "number") return { volume: clampPct(prev.volume + (Number(params.delta) || 0)) };
        return {};
      }
      if (action === "mute") return { muted: true };
      if (action === "unmute") return { muted: false };
      if (action === "mute_mic") return { mic_muted: true };
      if (action === "unmute_mic") return { mic_muted: false };
      if (action === "open_settings") return { settings_tab: "audio" };
    }
    if (domain === "display") {
      if (action === "set_brightness") return { brightness: clampPct(params.brightness) };
      if (action === "brightness_up" || action === "brightness_down") {
        if (typeof prev.brightness === "number") return { brightness: clampPct(prev.brightness + (Number(params.delta) || 0)) };
        return {};
      }
      if (action === "set_night_light") return { night_light: Boolean(params.night_light) };
      if (action === "set_scale") return { scale: Number(params.scale) || 1 };
      if (action === "open_settings") return { settings_tab: "display" };
    }
    if (domain === "connectivity") {
      if (params.target && typeof params.enabled === "boolean") return { [params.target]: params.enabled };
      if (action === "open_settings") return { settings_tab: params.tab || "wifi" };
    }
    if (domain === "power") {
      if (action === "set_stay_awake") return { stay_awake: Boolean(params.stay_awake) };
      if (action === "set_profile") return { profile: String(params.profile) };
      if (action === "gpu_sleep") return { gpu_sleep: true };
      if (action === "gpu_wake") return { gpu_sleep: false };
    }
    if (domain === "os.tier") return { tier: String(params.tier) };
    if (domain === "layout_mode") return { mode: String(params.mode) };
    if (domain === "theme") return { theme: String(params.theme) };
    if (domain === "model_route") {
      const out = {};
      if (params.routing_mode) out.routing_mode = String(params.routing_mode);
      if (params.fusion_preset) out.fusion_preset = String(params.fusion_preset);
      if (params.preferred_model !== undefined) out.preferred_model = String(params.preferred_model);
      return out;
    }
    if (domain === "context") {
      if (action === "pin") return { pinned: true };
      if (action === "unpin") return { pinned: false };
      if (action === "clear") return { pinned: false, recent_count: 0 };
    }
    if (domain === "hotbar") {
      const out = {};
      if (params.layer) out.layer = String(params.layer);
      if (params.slot) out.slot = Number(params.slot);
      if (params.dock) out.dock = String(params.dock);
      if ((action === "cycle_next" || params.direction === "next") && prev.slot != null && Number.isFinite(Number(prev.slot))) {
        out.slot = ((Number(prev.slot) % 10) + 1);
      }
      if ((action === "cycle_prev" || params.direction === "prev") && prev.slot != null && Number.isFinite(Number(prev.slot))) {
        out.slot = (((Number(prev.slot) + 8) % 10) + 1);
      }
      return out;
    }
    return {};
  }

  function writeJsonFile(filePath, patch) {
    let doc = {};
    try {
      if (fsImpl.existsSync(filePath)) doc = JSON.parse(fsImpl.readFileSync(filePath, "utf8")) || {};
    } catch { doc = {}; }
    const next = { ...doc, ...patch };
    fsImpl.mkdirSync(path.dirname(filePath), { recursive: true });
    fsImpl.writeFileSync(filePath, JSON.stringify(next, null, 2));
    return JSON.parse(fsImpl.readFileSync(filePath, "utf8"));
  }

  async function applyNativeAndReadBack(intent) {
    const { domain, action, params = {} } = intent;

    // 1. Controlled state store (explicit headless/test store)
    if (controlledState) {
      const res = controlledState.apply(intent);
      const verified = controlledState.read(domain);
      const match = valuesMatchExpected(res.expected, verified);
      return {
        applied: Boolean(res.applied),
        verified,
        readBackMatch: match,
        transport: "controlled-state",
        previous: res.previous,
      };
    }

    // 2. Try unified :47936/os/control + /os/state if server exposes it
    const unified = await tryDesktopOsEndpoint(intent);
    if (unified) return unified;

    // 3. Domain-specific real adapters + independent read-back
    if (domain === "os.tier" || domain === "layout_mode" || domain === "theme") {
      const patch = domain === "os.tier"
        ? { ui_shell: params.tier === "homeos" ? "hearth" : params.tier, os_tier: params.tier }
        : domain === "layout_mode"
          ? { layout_mode: params.mode }
          : { theme: params.theme };

      let via = "config-file";
      let httpVerified = null;
      let previous = null;
      if (desktopBase && typeof fetchImpl === "function") {
        const ep = domain === "theme" ? "/theme" : "/config";
        const preSt = await fetchJson(`${desktopBase}/status`, { method: "GET" });
        const preCfg = await fetchJson(`${desktopBase}/config`, { method: "GET" });
        let preTheme = null;
        if (domain === "theme" && !(preSt?.ok && preSt.data?.theme) && !(preCfg?.ok && preCfg.data?.theme)) {
          preTheme = await fetchJson(`${desktopBase}/theme`, { method: "GET" });
        }
        const preMerged = {
          ...(preCfg?.ok && preCfg.data ? preCfg.data : {}),
          ...(preSt?.ok && preSt.data ? preSt.data : {}),
          ...(preTheme?.ok && preTheme.data ? preTheme.data : {}),
        };
        const post = await fetchJson(`${desktopBase}${ep}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(patch),
        });
        if (post && post.ok) {
          via = `aither-desktop:${ep}`;
          const extractThemeId = (val) => {
            if (val && typeof val === "object") {
              return String(val.preset || val.id || val.name || "").trim();
            }
            return val;
          };
          if (domain === "os.tier") {
            const rawPrevTier = preMerged.os_tier || preMerged.ui_shell || preMerged.ui_mode;
            if (rawPrevTier) previous = { tier: rawPrevTier === "hearth" ? "homeos" : rawPrevTier };
          } else if (domain === "layout_mode") {
            const rawPrevMode = preMerged.layout_mode || preMerged.layoutMode;
            if (rawPrevMode) previous = { mode: rawPrevMode };
          } else {
            const rawPrevTheme = extractThemeId(preMerged.theme ?? preMerged.id);
            if (rawPrevTheme) previous = { theme: rawPrevTheme };
          }
          const st = await fetchJson(`${desktopBase}/status`, { method: "GET" });
          const cfg = await fetchJson(`${desktopBase}/config`, { method: "GET" });
          let merged = { ...(cfg?.ok && cfg.data ? cfg.data : {}), ...(st?.ok && st.data ? st.data : {}) };
          if (domain === "theme" && merged.theme == null) {
            const themeRes = await fetchJson(`${desktopBase}/theme`, { method: "GET" });
            if (themeRes?.ok && themeRes.data && typeof themeRes.data === "object") {
              merged = { ...merged, ...themeRes.data };
            }
          }
          if (domain === "os.tier") {
            const rawTier = merged.os_tier || merged.ui_shell || merged.ui_mode;
            httpVerified = { tier: rawTier === "hearth" ? "homeos" : rawTier };
          } else if (domain === "layout_mode") {
            httpVerified = { mode: merged.layout_mode || merged.layoutMode };
          } else {
            const rawTheme = extractThemeId(merged.theme ?? merged.id);
            httpVerified = rawTheme !== undefined && rawTheme !== "" ? { theme: rawTheme } : {};
          }
        }
      }

      if (!httpVerified && shellBridge) {
        via = "encasing-shell";
        if (domain === "os.tier" && typeof shellBridge.setUiShell === "function") {
          const prevState = typeof shellBridge.getState === "function" ? shellBridge.getState() : {};
          const rawPrevTier = prevState.uiShell === "hearth" ? "homeos" : (prevState.uiShell || prevState.ui_shell || prevState.osTier || prevState.os_tier);
          if (rawPrevTier) previous = { tier: rawPrevTier };
          await shellBridge.setUiShell(params.tier === "homeos" ? "hearth" : params.tier);
          const s = shellBridge.getState ? shellBridge.getState() : {};
          const rawTier = s.uiShell === "hearth" ? "homeos" : (s.uiShell || s.ui_shell || s.osTier || s.os_tier);
          httpVerified = { tier: rawTier };
        } else if (domain === "layout_mode" && typeof shellBridge.setLayout === "function") {
          const prevState = typeof shellBridge.getState === "function" ? shellBridge.getState() : {};
          const rawPrevMode = prevState.layoutMode || prevState.layout_mode;
          if (rawPrevMode) previous = { mode: rawPrevMode };
          await shellBridge.setLayout(params.mode);
          const s = shellBridge.getState ? shellBridge.getState() : {};
          httpVerified = { mode: s.layoutMode || s.layout_mode };
        } else if (domain === "theme" && typeof shellBridge.setTheme === "function") {
          const prevTheme = typeof shellBridge.getTheme === "function" ? shellBridge.getTheme() : null;
          const rawPrevTheme = typeof prevTheme === "string" ? prevTheme : (prevTheme && (prevTheme.preset || prevTheme.theme || prevTheme.id || prevTheme.name));
          if (rawPrevTheme) previous = { theme: rawPrevTheme };
          await shellBridge.setTheme(params.theme);
          const t = shellBridge.getTheme ? shellBridge.getTheme() : {};
          httpVerified = { theme: typeof t === "string" ? t : (t.preset || t.theme || t.id || t.name) };
        }
      }

      if (!httpVerified) {
        const tierPath = path.join(homeDir, ".aither", "os-tier.json");
        const deskPath = path.join(homeDir, ".config", "awnix", "desktop.json");
        if (domain === "os.tier") {
          const readBack = writeJsonFile(tierPath, { tier: params.tier, os_tier: params.tier });
          writeJsonFile(deskPath, patch);
          httpVerified = { tier: readBack.os_tier || readBack.tier };
        } else {
          const readBack = writeJsonFile(deskPath, patch);
          httpVerified = domain === "layout_mode"
            ? { mode: readBack.layout_mode }
            : { theme: readBack.theme };
        }
      }

      const expected = expectedFromIntent(intent);
      return {
        applied: true,
        verified: httpVerified,
        readBackMatch: valuesMatchExpected(expected, httpVerified),
        transport: via,
        previous,
      };
    }

    if (domain === "model_route") {
      if (modelRouter) {
        const prevSnap = typeof modelRouter.getSnapshot === "function" ? modelRouter.getSnapshot() : null;
        const previous = prevSnap
          ? {
            routing_mode: prevSnap.routing_mode,
            fusion_preset: prevSnap.fusion_preset,
            preferred_model: prevSnap.preferred_model,
          }
          : null;
        const patch = {};
        if (params.routing_mode) patch.routingMode = params.routing_mode;
        if (params.fusion_preset) patch.fusionPreset = params.fusion_preset;
        if (params.preferred_model !== undefined) patch.preferredModel = params.preferred_model;
        modelRouter.setPreference(patch);
        const snap = modelRouter.getSnapshot();
        const verified = {
          routing_mode: snap.routing_mode,
          fusion_preset: snap.fusion_preset,
          preferred_model: snap.preferred_model,
        };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected(expectedFromIntent(intent), verified),
          transport: "model-router",
          previous,
        };
      }
      const backendsFile = path.join(homeDir, ".aither", "backends.json");
      const patch = {};
      if (params.routing_mode) patch.routing_mode = params.routing_mode;
      if (params.fusion_preset) patch.fusion_preset = params.fusion_preset;
      if (params.preferred_model !== undefined) patch.preferred_model = params.preferred_model;
      const readBack = writeJsonFile(backendsFile, patch);
      return {
        applied: true,
        verified: readBack,
        readBackMatch: valuesMatchExpected(expectedFromIntent(intent), readBack),
        transport: "backends-json",
      };
    }

    if (domain === "context") {
      if (contextBridge) {
        const prevSnap = typeof contextBridge.snapshot === "function" ? contextBridge.snapshot() : null;
        const previous = prevSnap
          ? {
            pinned: Boolean(prevSnap.pinned),
            recent_count: Array.isArray(prevSnap.recent_steps) ? prevSnap.recent_steps.length : 0,
          }
          : null;
        if (action === "pin") contextBridge.pin(true);
        else if (action === "unpin") contextBridge.pin(false);
        else contextBridge.clear();
        const snap = contextBridge.snapshot();
        const verified = { pinned: Boolean(snap.pinned), recent_count: (snap.recent_steps || []).length };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected(expectedFromIntent(intent), verified),
          transport: "context-envelope",
          previous,
        };
      }
      return {
        applied: false,
        verified: {},
        readBackMatch: false,
        transport: "context-envelope:unavailable",
      };
    }

    if (domain === "audio") {
      if (audioBridge) {
        const prev = typeof audioBridge.getState === "function" ? await audioBridge.getState() : {};
        const prevRender = (prev && prev.render) || prev || {};
        const prevMicMuted = prev && prev.capture ? prev.capture.muted : prev?.mic_muted;
        const prevObj = {};
        if (prevRender.volume !== undefined) prevObj.volume = prevRender.volume;
        if (typeof prevRender.muted === "boolean") prevObj.muted = prevRender.muted;
        if (typeof prevMicMuted === "boolean") prevObj.mic_muted = prevMicMuted;
        const previous = Object.keys(prevObj).length ? prevObj : null;
        if (action === "set_volume") await audioBridge.setVolume(params.volume);
        else if (action === "volume_up" || action === "volume_down") await audioBridge.adjustVolume(params.delta);
        else if (action === "mute" || action === "unmute") await audioBridge.setMute(params.muted);
        else if (action === "mute_mic" || action === "unmute_mic") await audioBridge.setMicMute?.(params.muted);
        const after = await audioBridge.getState();
        const render = (after && after.render) || after || {};
        const afterMicMuted = after && after.capture ? after.capture.muted : after?.mic_muted;
        const verified = { volume: render.volume, muted: render.muted, mic_muted: afterMicMuted };
        const expected = expectedFromIntent(intent, { volume: prevRender.volume });
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected(expected, verified),
          transport: "audio-bridge",
          previous,
        };
      }
      if (action === "open_settings") {
        const reply = await unixSend(ccSock, "show audio");
        return {
          applied: /^ok/i.test(reply),
          verified: { settings_tab: /^ok/i.test(reply) ? "audio" : "" },
          readBackMatch: /^ok/i.test(reply),
          transport: "control-center.sock",
        };
      }
      if (platform === "linux") {
        const target = params.target === "mic" ? "@DEFAULT_AUDIO_SOURCE@" : "@DEFAULT_AUDIO_SINK@";
        const parseWpctl = (out) => {
          const m = String(out || "").match(/Volume:\s*([0-9.]+)(?:\s*\[MUTED\])?/i);
          if (!m) return null;
          return { volume: Math.round(Number(m[1]) * 100), muted: /\[MUTED\]/i.test(out) };
        };
        const beforeOut = await runCmd("wpctl", ["get-volume", target]);
        const before = parseWpctl(beforeOut) || { volume: 50, muted: false };
        if (action === "set_volume") {
          await runCmd("wpctl", ["set-volume", target, `${clampPct(params.volume)}%`]);
          await runCmd("wpctl", ["set-mute", target, "0"]);
        } else if (action === "volume_up" || action === "volume_down") {
          const sign = params.delta >= 0 ? "+" : "-";
          await runCmd("wpctl", ["set-volume", target, `${Math.abs(params.delta)}%${sign}`]);
        } else if (action === "mute" || action === "mute_mic") {
          await runCmd("wpctl", ["set-mute", target, "1"]);
        } else if (action === "unmute" || action === "unmute_mic") {
          await runCmd("wpctl", ["set-mute", target, "0"]);
        }
        const afterOut = await runCmd("wpctl", ["get-volume", target]);
        const after = parseWpctl(afterOut);
        const verified = params.target === "mic" ? { mic_muted: after?.muted } : (after || {});
        const expected = expectedFromIntent(intent, before);
        return {
          applied: Boolean(after),
          verified,
          readBackMatch: Boolean(after) && valuesMatchExpected(expected, verified),
          transport: "wpctl",
        };
      }
    }

    if (domain === "display") {
      if (action === "open_settings") {
        const reply = await unixSend(ccSock, "show display");
        return {
          applied: /^ok/i.test(reply),
          verified: { settings_tab: /^ok/i.test(reply) ? "display" : "" },
          readBackMatch: /^ok/i.test(reply),
          transport: "control-center.sock",
        };
      }
      if (action === "set_brightness" || action === "brightness_up" || action === "brightness_down") {
        const parseBright = (out) => {
          const parts = String(out || "").trim().split(",");
          if (parts.length >= 4) {
            const pct = Number(String(parts[3]).replace("%", ""));
            if (Number.isFinite(pct)) return { brightness: pct };
          }
          return null;
        };
        const before = parseBright(await runCmd("brightnessctl", ["-m"])) || { brightness: 75 };
        const targetPct = action === "set_brightness"
          ? clampPct(params.brightness)
          : clampPct(before.brightness + (Number(params.delta) || 0));
        await runCmd("brightnessctl", ["set", `${targetPct}%`]);
        const after = parseBright(await runCmd("brightnessctl", ["-m"]));
        return {
          applied: Boolean(after),
          verified: after || {},
          readBackMatch: Boolean(after) && valuesMatchExpected({ brightness: targetPct }, after),
          transport: "brightnessctl",
        };
      }
    }

    if (domain === "connectivity") {
      if (action === "open_settings") {
        const reply = await unixSend(ccSock, `show ${params.tab || "wifi"}`);
        return {
          applied: /^ok/i.test(reply),
          verified: { settings_tab: /^ok/i.test(reply) ? (params.tab || "wifi") : "" },
          readBackMatch: /^ok/i.test(reply),
          transport: "control-center.sock",
        };
      }
      if (params.target === "wifi") {
        await runCmd("nmcli", ["radio", "wifi", params.enabled ? "on" : "off"]);
        const out = String(await runCmd("nmcli", ["radio", "wifi"])).trim().toLowerCase();
        const verified = { wifi: out === "enabled" };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected({ wifi: params.enabled }, verified),
          transport: "nmcli",
        };
      }
      if (params.target === "bluetooth") {
        await runCmd("bluetoothctl", ["power", params.enabled ? "on" : "off"]);
        const out = String(await runCmd("bluetoothctl", ["show"]));
        const verified = { bluetooth: /Powered:\s*yes/i.test(out) };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected({ bluetooth: params.enabled }, verified),
          transport: "bluetoothctl",
        };
      }
      if (params.target === "tailscale") {
        await runCmd("tailscale", [params.enabled ? "up" : "down"]);
        const out = JSON.parse(await runCmd("tailscale", ["status", "--json"]));
        const verified = { tailscale: out && out.BackendState === "Running" };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected({ tailscale: params.enabled }, verified),
          transport: "tailscale",
        };
      }
    }

    if (domain === "power") {
      if (action === "set_stay_awake" && shellBridge && typeof shellBridge.toggleStayAwake === "function") {
        const cur = Boolean(shellBridge.isStayAwakeActive && shellBridge.isStayAwakeActive());
        if (cur !== Boolean(params.stay_awake)) shellBridge.toggleStayAwake();
        const nowAwake = Boolean(shellBridge.isStayAwakeActive && shellBridge.isStayAwakeActive());
        const verified = { stay_awake: nowAwake };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected({ stay_awake: Boolean(params.stay_awake) }, verified),
          transport: "encasing-shell",
          previous: { stay_awake: cur },
        };
      }
      if (action === "set_profile") {
        await runCmd("powerprofilesctl", ["set", params.profile]);
        const active = String(await runCmd("powerprofilesctl", ["get"])).trim();
        const verified = { profile: active };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected({ profile: params.profile }, verified),
          transport: "powerprofilesctl",
        };
      }
      if ((action === "gpu_sleep" || action === "gpu_wake") && bridgeBase) {
        const ep = action === "gpu_sleep" ? "/fleet/gpu-sleep" : "/fleet/gpu-wake";
        const post = await fetchJson(`${bridgeBase}${ep}`, { method: "POST" });
        const st = await fetchJson(`${bridgeBase}/fleet/status`, { method: "GET" });
        const hasGpuSleep = Boolean(st && st.ok && st.data && typeof st.data.gpu_sleep === "boolean");
        const verified = hasGpuSleep ? { gpu_sleep: st.data.gpu_sleep } : {};
        return {
          applied: Boolean(post && post.ok),
          verified,
          readBackMatch: Boolean(post && post.ok) && hasGpuSleep && valuesMatchExpected(expectedFromIntent(intent), verified),
          transport: `bridge:${ep}`,
        };
      }
    }

    if (domain === "hotbar") {
      if (shellBridge && typeof shellBridge.openHotbarOnLayer === "function" && params.layer) {
        const prevShellState = typeof shellBridge.getState === "function" ? shellBridge.getState() : {};
        const prevLayer = prevShellState.hotbarLayer || prevShellState.hotbar_layer || prevShellState.layer || "";
        await shellBridge.openHotbarOnLayer(params.layer);
        const s = shellBridge.getState ? shellBridge.getState() : {};
        const verified = { layer: s.hotbarLayer || s.hotbar_layer || s.layer || params.layer };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected({ layer: params.layer }, verified),
          transport: "encasing-shell",
          previous: prevLayer ? { layer: prevLayer } : null,
        };
      }
      const cmdArgs = action === "set_layer"
        ? ["layer", String(params.layer_index || params.layer)]
        : action === "select_slot"
          ? ["slot", String(params.slot)]
          : action === "set_dock"
            ? ["dock", String(params.dock)]
            : action === "cycle_next"
              ? ["cycle-next"]
              : ["cycle-prev"];
      let prevHotbar = {};
      try {
        const beforeRaw = await runCmd("awnix-mmo-hotbar", ["status"]);
        const beforeDoc = JSON.parse(beforeRaw);
        if (beforeDoc && typeof beforeDoc === "object") {
          if (beforeDoc.layer || beforeDoc.bank) prevHotbar.layer = beforeDoc.layer || beforeDoc.bank;
          if (beforeDoc.slot != null && Number.isFinite(Number(beforeDoc.slot))) prevHotbar.slot = Number(beforeDoc.slot);
          if (beforeDoc.dock_mode || beforeDoc.dock) prevHotbar.dock = beforeDoc.dock_mode || beforeDoc.dock;
        }
      } catch { /* proceed without pre-read */ }
      try {
        await runCmd("awnix-mmo-hotbar", cmdArgs);
        const statusRaw = await runCmd("awnix-mmo-hotbar", ["status"]);
        const doc = JSON.parse(statusRaw);
        const verified = {
          layer: doc.layer || doc.bank,
          slot: doc.slot != null ? Number(doc.slot) : undefined,
          dock: doc.dock_mode || doc.dock,
        };
        return {
          applied: true,
          verified,
          readBackMatch: valuesMatchExpected(expectedFromIntent(intent, prevHotbar), verified),
          transport: "awnix-mmo-hotbar",
          previous: Object.keys(prevHotbar).length ? prevHotbar : null,
        };
      } catch {
        const sockReply = await unixSend(hbSock, cmdArgs.join(" ")).catch(() => "");
        return {
          applied: Boolean(sockReply),
          verified: {},
          readBackMatch: false,
          transport: "awnix-mmo-hotbar.sock",
        };
      }
    }

    return {
      applied: false,
      verified: {},
      readBackMatch: false,
      transport: `${domain}:unavailable`,
    };
  }

  async function executeIntent(parsed, { capture = "push-to-talk", confirmed = false, speakerVerified = false, recordReceipt = true } = {}) {
    if (!parsed || !OS_CONTROL_DOMAINS.includes(parsed.domain)) {
      return {
        schema: OS_CONTROL_SCHEMA,
        ok: false,
        domain: parsed?.domain || "unknown",
        action: parsed?.action || "unknown",
        applied: false,
        verified_state: {},
        read_back_match: false,
        receipt_id: null,
        spoken_reply: "Unsupported OS control command.",
        display_reply: "Unsupported OS control command",
        transport: "none",
        timestamp: new Date(now()).toISOString(),
      };
    }

    const timestamp = new Date(now()).toISOString();
    if (capture === "open-mic" && parsed.requiresConfirm && !confirmed && !speakerVerified) {
      return {
        schema: OS_CONTROL_SCHEMA,
        ok: false,
        domain: parsed.domain,
        action: parsed.action,
        applied: false,
        verified_state: {},
        read_back_match: false,
        receipt_id: null,
        needs_confirmation: true,
        spoken_reply: "Please confirm with push-to-talk before changing connectivity or power.",
        display_reply: `Confirmation required: ${parsed.domain}.${parsed.action}`,
        transport: "safety-gate",
        timestamp,
      };
    }

    let execResult;
    try {
      execResult = await applyNativeAndReadBack(parsed);
    } catch (err) {
      execResult = {
        applied: false,
        verified: { error: String(err?.message || err) },
        readBackMatch: false,
        transport: "error",
      };
    }

    const ok = Boolean(execResult.applied && execResult.readBackMatch);
    const receiptId = `rcpt_${randomBytes(6).toString("hex")}`;
    const reply = formatReply(parsed.domain, parsed.action, execResult.verified, ok, execResult.readBackMatch);

    if (ok && recordReceipt) {
      receipts.push({
        receipt_id: receiptId,
        domain: parsed.domain,
        action: parsed.action,
        params: parsed.params || {},
        previous: execResult.previous || null,
        after: execResult.verified,
        transport: execResult.transport || "unknown",
        at: timestamp,
      });
      if (receipts.length > MAX_RECEIPTS) receipts.splice(0, receipts.length - MAX_RECEIPTS);
    }

    return {
      schema: OS_CONTROL_SCHEMA,
      ok,
      domain: parsed.domain,
      action: parsed.action,
      applied: Boolean(execResult.applied),
      verified_state: execResult.verified || {},
      read_back_match: Boolean(execResult.readBackMatch),
      receipt_id: ok ? receiptId : null,
      spoken_reply: reply.spoken,
      display_reply: reply.display,
      transport: execResult.transport || "unknown",
      needs_confirmation: false,
      timestamp,
    };
  }

  async function execute(textOrIntent, opts = {}) {
    const parsed = typeof textOrIntent === "string"
      ? parseOsControlIntent(textOrIntent, { hotbarManifest })
      : textOrIntent;
    if (!parsed) return null;
    return executeIntent(parsed, opts);
  }

  function buildUndoIntents(last) {
    const prev = last.previous || {};
    const after = last.after || {};
    const intents = [];
    if (last.domain === "audio") {
      if (prev.volume != null && (prev.volume !== after.volume || ["set_volume", "volume_up", "volume_down"].includes(last.action))) {
        intents.push({ domain: "audio", action: "set_volume", params: { volume: prev.volume } });
      }
      if (typeof prev.muted === "boolean" && (prev.muted !== after.muted || ["mute", "unmute"].includes(last.action))) {
        intents.push({ domain: "audio", action: prev.muted ? "mute" : "unmute", params: { muted: prev.muted } });
      }
      if (typeof prev.mic_muted === "boolean" && (prev.mic_muted !== after.mic_muted || ["mute_mic", "unmute_mic"].includes(last.action))) {
        intents.push({ domain: "audio", action: prev.mic_muted ? "mute_mic" : "unmute_mic", params: { muted: prev.mic_muted } });
      }
    } else if (last.domain === "display") {
      if (prev.brightness != null && (prev.brightness !== after.brightness || ["set_brightness", "brightness_up", "brightness_down"].includes(last.action))) {
        intents.push({ domain: "display", action: "set_brightness", params: { brightness: prev.brightness } });
      }
      if (typeof prev.night_light === "boolean" && (prev.night_light !== after.night_light || last.action === "set_night_light")) {
        intents.push({ domain: "display", action: "set_night_light", params: { night_light: prev.night_light } });
      }
      if (prev.scale != null && (prev.scale !== after.scale || last.action === "set_scale")) {
        intents.push({ domain: "display", action: "set_scale", params: { scale: prev.scale } });
      }
    } else if (last.domain === "connectivity") {
      for (const t of ["wifi", "bluetooth", "tailscale"]) {
        if (typeof prev[t] === "boolean" && (prev[t] !== after[t] || last.action === `${t}_on` || last.action === `${t}_off`)) {
          intents.push({ domain: "connectivity", action: `${t}_${prev[t] ? "on" : "off"}`, params: { target: t, enabled: prev[t] } });
        }
      }
    } else if (last.domain === "power") {
      if (typeof prev.stay_awake === "boolean" && (prev.stay_awake !== after.stay_awake || last.action === "set_stay_awake")) {
        intents.push({ domain: "power", action: "set_stay_awake", params: { stay_awake: prev.stay_awake } });
      }
      if (prev.profile && (prev.profile !== after.profile || last.action === "set_profile")) {
        intents.push({ domain: "power", action: "set_profile", params: { profile: prev.profile } });
      }
      if (typeof prev.gpu_sleep === "boolean" && (prev.gpu_sleep !== after.gpu_sleep || last.action === "gpu_sleep" || last.action === "gpu_wake")) {
        intents.push({ domain: "power", action: prev.gpu_sleep ? "gpu_sleep" : "gpu_wake", params: { gpu_sleep: prev.gpu_sleep } });
      }
    } else if (last.domain === "os.tier" && prev.tier) {
      intents.push({ domain: "os.tier", action: "set_tier", params: { tier: prev.tier } });
    } else if (last.domain === "theme" && prev.theme) {
      intents.push({ domain: "theme", action: "set_theme", params: { theme: prev.theme } });
    } else if (last.domain === "layout_mode" && prev.mode) {
      intents.push({ domain: "layout_mode", action: "set_layout", params: { mode: prev.mode } });
    } else if (last.domain === "model_route") {
      if (prev.routing_mode && (prev.routing_mode !== after.routing_mode || last.action === "set_routing_mode")) {
        intents.push({ domain: "model_route", action: "set_routing_mode", params: { routing_mode: prev.routing_mode } });
      }
      if (prev.fusion_preset && (prev.fusion_preset !== after.fusion_preset || last.action === "set_fusion_preset")) {
        intents.push({ domain: "model_route", action: "set_fusion_preset", params: { fusion_preset: prev.fusion_preset } });
      }
      if (prev.preferred_model !== undefined && (prev.preferred_model !== after.preferred_model || last.action === "set_preferred_model")) {
        intents.push({ domain: "model_route", action: "set_preferred_model", params: { preferred_model: prev.preferred_model } });
      }
    } else if (last.domain === "context") {
      if (last.action === "clear") return [];
      intents.push({ domain: "context", action: prev.pinned ? "pin" : "unpin", params: { pinned: Boolean(prev.pinned) } });
    } else if (last.domain === "hotbar") {
      if (prev.layer && (prev.layer !== after.layer || last.action === "set_layer")) {
        intents.push({ domain: "hotbar", action: "set_layer", params: { layer: prev.layer } });
      }
      if (prev.slot != null && (prev.slot !== after.slot || ["select_slot", "cycle_next", "cycle_prev"].includes(last.action))) {
        intents.push({ domain: "hotbar", action: "select_slot", params: { slot: prev.slot } });
      }
      if (prev.dock && (prev.dock !== after.dock || last.action === "set_dock")) {
        intents.push({ domain: "hotbar", action: "set_dock", params: { dock: prev.dock } });
      }
    }
    return intents;
  }

  async function undoLast() {
    const peek = receipts[receipts.length - 1];
    if (!peek) return { ok: false, error: "no receipt to undo" };
    if (peek.domain === "context" && peek.action === "clear") {
      return { ok: false, error: "context clear cannot be undone", receipt_id: peek.receipt_id };
    }
    const last = receipts.pop();
    if (!last.previous) return { ok: false, error: "previous state unavailable for undo", receipt_id: last.receipt_id };
    const undoIntents = buildUndoIntents(last);
    if (!undoIntents.length) {
      return { ok: false, error: "no restorable fields in previous state", receipt_id: last.receipt_id };
    }
    if (controlledState || String(last.transport || "").startsWith("aither-desktop:") || ["model-router", "context-envelope", "audio-bridge", "encasing-shell", "awnix-mmo-hotbar"].includes(last.transport)) {
      let allOk = true;
      let lastVerified = {};
      for (const ui of undoIntents) {
        const res = await executeIntent(ui, { capture: "push-to-talk", confirmed: true, speakerVerified: true, recordReceipt: false });
        if (!res || !res.ok) allOk = false;
        if (res && res.verified_state) lastVerified = { ...lastVerified, ...res.verified_state };
      }
      const verifiedState = controlledState ? controlledState.read(last.domain) : lastVerified;
      return allOk
        ? { ok: true, undone: last.receipt_id, verified_state: verifiedState }
        : { ok: false, undone: last.receipt_id, verified_state: verifiedState, error: `undo failed read-back on ${last.domain}` };
    }
    return { ok: false, error: `undo not implemented for transport on ${last.domain}`, receipt_id: last.receipt_id };
  }

  return {
    parseOsControlIntent: (t) => parseOsControlIntent(t, { hotbarManifest }),
    execute,
    executeIntent,
    latestReceipt: () => (receipts.length ? { ...receipts[receipts.length - 1] } : null),
    listReceipts: () => receipts.slice(),
    undoLast,
    getStateSnapshot: () => (controlledState ? controlledState.snapshotAll() : null),
  };
}

module.exports = {
  OS_CONTROL_SCHEMA,
  OS_CONTROL_DOMAINS,
  MAX_RECEIPTS,
  loadHotbarManifest,
  stripWakeAndFillers,
  parseOsControlIntent,
  createControlledOsStateStore,
  createOsControlBridge,
};
