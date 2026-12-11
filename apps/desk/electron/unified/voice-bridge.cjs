"use strict";

/**
 * voice-bridge.cjs -- Sovereign local voice bridge for Unified AitherBrowser.
 *
 * Defaults to Chatterbox-Turbo (`chatterbox:aither`) on local AitherVoice
 * (`https://127.0.0.1:8084/voice/synthesize`) via `../voice-synth.cjs` (with
 * :8768 secondary fallback) and the host STT shim (:8195), degrading honestly to
 * `{ ok: false, offline: true }` when no local voice service is running.
 */

const voiceSynth = require("../voice-synth.cjs");

const DEFAULT_AWVOICE_BASE = process.env.AWVOICE_URL || "https://127.0.0.1:8084";
const DEFAULT_TTS_URL = process.env.AWDESK_TTS_PRIMARY_URL || "https://127.0.0.1:8084/voice/synthesize";
const DEFAULT_STT_SHIM_URL = process.env.AWDESK_STT_SHIM_URL || "http://127.0.0.1:8195/voice/transcribe/base64";
const DEFAULT_VOICE = process.env.AITHER_VOICE || "chatterbox:aither";

function createVoiceBridge({
  awvoiceBase = DEFAULT_AWVOICE_BASE,
  ttsUrl = "",
  sttShimUrl = DEFAULT_STT_SHIM_URL,
  defaultVoice = DEFAULT_VOICE,
  fetchImpl,
  synthImpl = null,
} = {}) {
  const hasCustomFetch = typeof fetchImpl === "function";
  const fetcher = hasCustomFetch ? fetchImpl : globalThis.fetch;
  const base = String(awvoiceBase || DEFAULT_AWVOICE_BASE).replace(/\/+$/, "");
  const synthesizeUrl = String(ttsUrl || (awvoiceBase !== DEFAULT_AWVOICE_BASE ? `${base}/voice/synthesize` : DEFAULT_TTS_URL));

  async function status() {
    if (typeof fetcher !== "function") {
      return { ok: false, offline: true, endpoint: base };
    }
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), 1500);
    if (typeof timer.unref === "function") timer.unref();
    try {
      const res = await fetcher(`${base}/health`, { signal: ac.signal });
      return { ok: res.ok, offline: !res.ok, endpoint: base, status: res.status };
    } catch {
      return { ok: false, offline: true, endpoint: base };
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * Synthesize speech via Chatterbox-Turbo (`chatterbox:aither` on :8084 `/voice/synthesize`,
   * backed by `voice-synth.cjs` when using default transport, or injected `fetchImpl` in tests).
   */
  async function speak(text, voice = defaultVoice) {
    const clean = String(text || "").trim().slice(0, 1200);
    const chosenVoice = String(voice || defaultVoice || DEFAULT_VOICE).trim() || DEFAULT_VOICE;
    if (!clean) return { ok: false, error: "empty text" };

    if (typeof synthImpl === "function") {
      const out = await synthImpl(clean, { voice: chosenVoice, primaryUrl: synthesizeUrl });
      if (out && out.ok) {
        return {
          ok: true,
          offline: false,
          voice: out.voice || chosenVoice,
          mime: `audio/${out.format || "wav"}`,
          audioDataUrl: out.dataUrl || `data:audio/${out.format || "wav"};base64,${out.audioBase64}`,
        };
      }
      return {
        ok: false,
        offline: true,
        fallbackBrowserSpeech: true,
        voice: chosenVoice,
        error: String(out?.error || "voice offline"),
      };
    }

    if (!hasCustomFetch) {
      const out = await voiceSynth.synthesizeVoice(clean, {
        voice: chosenVoice,
        primaryUrl: synthesizeUrl,
        timeoutMs: voiceSynth.MIN_PRIMARY_TIMEOUT_MS,
      });
      if (out.ok) {
        return {
          ok: true,
          offline: false,
          backend: out.backend,
          voice: out.voice,
          mime: `audio/${out.format || "wav"}`,
          audioDataUrl: out.dataUrl,
        };
      }
      return {
        ok: false,
        offline: true,
        fallbackBrowserSpeech: true,
        voice: chosenVoice,
        error: out.error,
      };
    }

    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), 35000);
    if (typeof timer.unref === "function") timer.unref();
    try {
      const res = await fetcher(synthesizeUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: clean,
          voice: chosenVoice,
          return_base64: true,
        }),
        signal: ac.signal,
      });
      if (!res.ok) {
        return { ok: false, offline: true, fallbackBrowserSpeech: true, status: res.status };
      }
      const rawCt = String(res.headers?.get?.("content-type") || "").toLowerCase();
      if (rawCt.includes("application/json")) {
        const data = await res.json();
        const b64 = String(data?.audio_base64 || data?.wav_base64 || data?.audio || "").trim();
        const fmt = String(data?.format || "wav").trim().toLowerCase() || "wav";
        if (!b64) return { ok: false, offline: true, fallbackBrowserSpeech: true };
        return {
          ok: true,
          offline: false,
          voice: chosenVoice,
          mime: `audio/${fmt}`,
          audioDataUrl: data?.data_url || `data:audio/${fmt};base64,${b64}`,
        };
      }
      const mime = (rawCt || "audio/wav").split(";")[0];
      const buf = Buffer.from(await res.arrayBuffer());
      if (buf.length === 0) {
        return { ok: false, offline: true, fallbackBrowserSpeech: true };
      }
      return {
        ok: true,
        offline: false,
        voice: chosenVoice,
        mime,
        audioDataUrl: `data:${mime};base64,${buf.toString("base64")}`,
      };
    } catch (err) {
      return {
        ok: false,
        offline: true,
        fallbackBrowserSpeech: true,
        error: String(err?.message || err),
      };
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * Transcribe a base64 audio clip via local host STT shim (:8195) or awvoice.
   */
  async function transcribeBase64(audioBase64, format = "webm") {
    const b64 = String(audioBase64 || "").trim();
    if (!b64) return { ok: false, error: "empty audio" };
    if (typeof fetcher !== "function") {
      return { ok: false, offline: true };
    }
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), 20000);
    if (typeof timer.unref === "function") timer.unref();
    try {
      const res = await fetcher(sttShimUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ audio_base64: b64, format: String(format || "webm") }),
        signal: ac.signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (data && typeof data.text === "string") {
        return { ok: true, offline: false, text: data.text.trim() };
      }
      return { ok: false, offline: true };
    } catch (err) {
      return { ok: false, offline: true, error: String(err?.message || err) };
    } finally {
      clearTimeout(timer);
    }
  }

  return { status, speak, transcribeBase64 };
}

module.exports = {
  DEFAULT_AWVOICE_BASE,
  DEFAULT_TTS_URL,
  DEFAULT_STT_SHIM_URL,
  DEFAULT_VOICE,
  createVoiceBridge,
};
