"use strict";

/**
 * voice-session-router.cjs — awdesk's bridge into awdk's contextual voice router.
 *
 * Before spawning a fresh headless `claude -p` through CommandAgent on every spoken
 * sentence, awdesk asks the local harness daemon (`POST /voice/route`) whether the
 * utterance targets a live session (Antigravity, Claude Code, Codex, Gemini, daemon
 * PTY), asks for live status, switches/focuses a session, or answers an open decision
 * card.
 *
 * Fail-open fallback: if the daemon is down, unpaired, or returns `kind: "delegate"`,
 * this module returns `{ handled: false, fallback: true }` so awdesk seamlessly falls
 * through to CommandAgent (fleet verbs & general assistant) with zero regression.
 *
 * Pure/injectable: no Electron imports, testable with `node electron/voice-session-router.test.cjs`.
 */

const { DAEMON, harnessToken } = require("./sessions-client.cjs");

const DEFAULT_TIMEOUT_MS = 4000;

function createVoiceSessionRouter({
  daemonUrl = DAEMON,
  getToken = harnessToken,
  fetchImpl = globalThis.fetch,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  osControlBridge = null,
  intentBar = null,
  allowIntentFallback = false,
} = {}) {
  const base = String(daemonUrl || DAEMON).replace(/\/+$/, "");

  function isHandledIntentBarResult(barRes) {
    return Boolean(
      barRes
      && barRes.ok
      && (
        Boolean(barRes.os_control)
        || Number(barRes.steps) > 0
        || Boolean(barRes.pending)
        || (Array.isArray(barRes.ran) && barRes.ran.length > 0)
      ),
    );
  }

  async function daemonPost(pathname, body) {
    const token = typeof getToken === "function" ? String(getToken() || "").trim() : "";
    if (!token) return { ok: false, fallback: true, reason: "no-harness-token" };
    if (typeof fetchImpl !== "function") return { ok: false, fallback: true, reason: "no-fetch" };

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetchImpl(`${base}${pathname}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(body || {}),
        signal: controller.signal,
      });
      if (!res.ok) {
        return { ok: false, fallback: true, reason: `daemon-${res.status}` };
      }
      const data = await res.json().catch(() => null);
      if (!data || typeof data !== "object") {
        return { ok: false, fallback: true, reason: "invalid-json" };
      }
      return { ok: true, data };
    } catch (error) {
      const reason = error && error.name === "AbortError" ? "timeout" : "daemon-unreachable";
      return { ok: false, fallback: true, reason };
    } finally {
      clearTimeout(timer);
    }
  }

  async function routeUtterance(
    text,
    {
      surface = "awdesk",
      capture = "push-to-talk",
      speakerVerified = false,
      mediaPlaying = false,
      context = {},
    } = {},
  ) {
    const clean = String(text || "").trim();
    if (!clean) {
      return { handled: false, fallback: false, ok: false, kind: "error", spokenReply: "", reason: "empty" };
    }
    if (osControlBridge && typeof osControlBridge.parseOsControlIntent === "function") {
      const parsed = osControlBridge.parseOsControlIntent(clean);
      if (parsed) {
        const ctrl = await osControlBridge.executeIntent(parsed, { capture, speakerVerified, context });
        return {
          handled: true,
          fallback: false,
          ok: Boolean(ctrl && ctrl.ok),
          kind: ctrl && ctrl.needs_confirmation ? "needs_confirmation" : "os_control",
          spokenReply: String((ctrl && ctrl.spoken_reply) || ""),
          displayReply: String((ctrl && ctrl.display_reply) || (ctrl && ctrl.spoken_reply) || ""),
          targetSession: null,
          activeTarget: null,
          candidates: [],
          osControl: ctrl,
          actionResult: ctrl,
          reason: ctrl && ctrl.needs_confirmation ? "needs_confirmation" : "os-control",
          raw: ctrl,
        };
      }
    }
    const resp = await daemonPost("/voice/route", {
      text: clean,
      surface,
      capture,
      speaker_verified: Boolean(speakerVerified),
      media_playing: Boolean(mediaPlaying),
      context: context && typeof context === "object" ? context : {},
    });
    if (!resp.ok) {
      if (allowIntentFallback && intentBar) {
        const barRes = typeof intentBar.intentVoice === "function"
          ? await intentBar.intentVoice(clean, { surface, context, capture, speakerVerified })
          : await intentBar.intent(clean, { surface, context, capture, speakerVerified });
        if (isHandledIntentBarResult(barRes)) {
          return {
            handled: true,
            fallback: false,
            ok: true,
            kind: "intent_bar",
            spokenReply: String(barRes.spokenReply || barRes.say || "Done."),
            displayReply: String(barRes.displayReply || barRes.say || "Done."),
            targetSession: null,
            activeTarget: null,
            candidates: [],
            actionResult: barRes,
            reason: "intent-bar",
            raw: barRes,
          };
        }
      }
      return { handled: false, fallback: true, ok: false, kind: "delegate", spokenReply: "", reason: resp.reason };
    }
    const d = resp.data;
    if (d.kind === "delegate") {
      if (allowIntentFallback && intentBar) {
        const barRes = typeof intentBar.intentVoice === "function"
          ? await intentBar.intentVoice(clean, { surface, context, capture, speakerVerified })
          : await intentBar.intent(clean, { surface, context, capture, speakerVerified });
        if (isHandledIntentBarResult(barRes)) {
          return {
            handled: true,
            fallback: false,
            ok: true,
            kind: "intent_bar",
            spokenReply: String(barRes.spokenReply || barRes.say || "Done."),
            displayReply: String(barRes.displayReply || barRes.say || "Done."),
            targetSession: null,
            activeTarget: d.active_target || null,
            candidates: [],
            actionResult: barRes,
            reason: "intent-bar",
            raw: barRes,
          };
        }
      }
      return {
        handled: false,
        fallback: true,
        ok: true,
        kind: "delegate",
        spokenReply: "",
        displayReply: "",
        activeTarget: d.active_target || null,
        reason: d.reason || "delegate",
        raw: d,
      };
    }
    return {
      handled: true,
      fallback: false,
      ok: d.ok !== false,
      kind: String(d.kind || "unknown"),
      spokenReply: String(d.spoken_reply || ""),
      displayReply: String(d.display_reply || d.spoken_reply || ""),
      targetSession: d.target_session || null,
      activeTarget: d.active_target || null,
      candidates: Array.isArray(d.candidates) ? d.candidates : [],
      actionResult: d.action_result || null,
      reason: String(d.reason || ""),
      raw: d,
    };
  }

  async function getActiveTarget() {
    const token = typeof getToken === "function" ? String(getToken() || "").trim() : "";
    if (!token || typeof fetchImpl !== "function") return null;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetchImpl(`${base}/voice/active-target`, {
        headers: { Authorization: `Bearer ${token}` },
        signal: controller.signal,
      });
      if (!res.ok) return null;
      const body = await res.json().catch(() => null);
      return (body && body.active_target) || null;
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
    }
  }

  async function setActiveTarget(target) {
    if (!target || target.clear || !target.sessionId) {
      const r = await daemonPost("/voice/active-target", { clear: true, surface: "awdesk" });
      return r.ok ? null : undefined;
    }
    const r = await daemonPost("/voice/active-target", {
      session_id: String(target.sessionId),
      title: String(target.title || ""),
      harness: String(target.harness || ""),
      cwd: String(target.cwd || ""),
      surface: String(target.surface || "awdesk"),
    });
    return r.ok ? (r.data && r.data.active_target) || null : undefined;
  }

  return { routeUtterance, getActiveTarget, setActiveTarget };
}

module.exports = { createVoiceSessionRouter, DEFAULT_TIMEOUT_MS };
