"use strict";

/**
 * voice-synth.cjs — Sovereign TTS synthesis + ordered async narration queue for awdesk.
 *
 * Primary:   POST https://127.0.0.1:8084/voice/synthesize (Chatterbox-Turbo: chatterbox:aither)
 * Secondary: POST http://127.0.0.1:8768/v1/speech/synthesize (with X-Internal-Key when configured)
 * Fallback:  Windows System.Speech.Synthesis.SpeechSynthesizer (when sapiFallback: true)
 *            or explicit { ok: false, offline: true, error } telemetry.
 */

const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const http = require("node:http");
const https = require("node:https");
const { execFile } = require("node:child_process");
const { internalCaOptions } = require("./internal-ca.cjs");

const DEFAULT_VOICE = String(process.env.AITHER_VOICE || "chatterbox:aither").trim() || "chatterbox:aither";
const DEFAULT_PRIMARY_TTS_URL = String(process.env.AWDESK_TTS_PRIMARY_URL || "https://127.0.0.1:8084/voice/synthesize").trim();
const DEFAULT_SECONDARY_TTS_URL = String(process.env.AWDESK_TTS_SECONDARY_URL || "http://127.0.0.1:8768/v1/speech/synthesize").trim();
const MIN_PRIMARY_TIMEOUT_MS = 35_000;
const SECONDARY_TIMEOUT_MS = 25_000;

function readSecretsEnvKey(secretsPath = null) {
  const target = secretsPath || path.join(os.homedir(), ".aither", "media-hub-secrets.env");
  try {
    const raw = fs.readFileSync(target, "utf8");
    const want = ["AITHER_INTERNAL_SECRET", "AWDESK_VOICE_INTERNAL_KEY", "VOICE_INTERNAL_KEY"];
    for (const line of raw.split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#")) continue;
      const eq = trimmed.indexOf("=");
      if (eq <= 0) continue;
      const k = trimmed.slice(0, eq).trim().replace(/^export\s+/, "");
      if (!want.includes(k)) continue;
      let v = trimmed.slice(eq + 1).trim();
      if ((v.startsWith('"') && v.endsWith('"')) || (v.startsWith("'") && v.endsWith("'"))) {
        v = v.slice(1, -1);
      }
      if (v) return v;
    }
  } catch { /* missing or unreadable env file */ }
  return "";
}

function resolveInternalKey(opts = {}) {
  if (typeof opts.internalKey === "string" && opts.internalKey.trim()) return opts.internalKey.trim();
  const envKey = String(process.env.AITHER_INTERNAL_SECRET || process.env.AWDESK_VOICE_INTERNAL_KEY || "").trim();
  if (envKey) return envKey;
  return readSecretsEnvKey(opts.secretsPath || null);
}

function postJson(urlString, bodyObj, {
  headers = {},
  timeoutMs = MIN_PRIMARY_TIMEOUT_MS,
  httpImpl = http,
  httpsImpl = https,
  caOptions = null,
} = {}) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (val) => {
      if (settled) return;
      settled = true;
      resolve(val);
    };
    let u;
    try {
      u = new URL(urlString);
    } catch {
      finish({ ok: false, error: "invalid url" });
      return;
    }
    const isHttps = u.protocol === "https:";
    const mod = isHttps ? httpsImpl : httpImpl;
    const body = Buffer.from(JSON.stringify(bodyObj), "utf8");
    const caOpts = isHttps ? (caOptions || internalCaOptions()) : {};
    const isLoopback = u.hostname === "127.0.0.1" || u.hostname === "localhost";
    const reqOpts = {
      hostname: u.hostname,
      port: u.port || (isHttps ? 443 : 80),
      path: `${u.pathname}${u.search}`,
      method: "POST",
      timeout: timeoutMs,
      ...caOpts,
      headers: {
        "Content-Type": "application/json",
        "Content-Length": body.length,
        ...headers,
      },
    };
    if (isHttps && isLoopback && !reqOpts.ca && reqOpts.rejectUnauthorized === undefined) {
      reqOpts.rejectUnauthorized = false;
    }
    const req = mod.request(reqOpts, (res) => {
      const chunks = [];
      res.on("data", (d) => chunks.push(Buffer.isBuffer(d) ? d : Buffer.from(d)));
      res.on("end", () => {
        const buf = Buffer.concat(chunks);
        const status = Number(res.statusCode || 0);
        const contentType = String((res.headers && res.headers["content-type"]) || "").toLowerCase();
        if (status < 200 || status >= 300) {
          finish({ ok: false, status, error: `HTTP ${status}` });
          return;
        }
        if (contentType.includes("audio/") || contentType.includes("octet-stream")) {
          if (!buf.length) {
            finish({ ok: false, status, error: "empty audio body" });
            return;
          }
          const fmt = contentType.includes("mpeg") || contentType.includes("mp3") ? "mp3" : "wav";
          const b64 = buf.toString("base64");
          finish({
            ok: true,
            status,
            format: fmt,
            audioBase64: b64,
            dataUrl: `data:audio/${fmt};base64,${b64}`,
            durationMs: null,
          });
          return;
        }
        let parsed;
        try {
          parsed = JSON.parse(buf.toString("utf8"));
        } catch {
          finish({ ok: false, status, error: "invalid json response" });
          return;
        }
        const rawDataUrl = typeof parsed?.data_url === "string" ? parsed.data_url.trim() : "";
        let audioBase64 = String(parsed?.audio_base64 || parsed?.wav_base64 || parsed?.audio || "").trim();
        let format = String(parsed?.format || "wav").trim().toLowerCase() || "wav";
        if (!audioBase64 && rawDataUrl.startsWith("data:audio/")) {
          const m = /^data:audio\/([a-z0-9+.-]+);base64,(.+)$/i.exec(rawDataUrl);
          if (m) {
            format = m[1].toLowerCase();
            audioBase64 = m[2].trim();
          }
        }
        if (!audioBase64) {
          finish({ ok: false, status, error: String(parsed?.error || "missing audio_base64") });
          return;
        }
        finish({
          ok: true,
          status,
          format,
          audioBase64,
          dataUrl: rawDataUrl || `data:audio/${format};base64,${audioBase64}`,
          durationMs: Number.isFinite(Number(parsed?.duration_ms)) ? Number(parsed.duration_ms) : null,
        });
      });
    });
    req.on("timeout", () => {
      try { req.destroy(); } catch { /* ignore */ }
      finish({ ok: false, error: `timeout after ${timeoutMs}ms` });
    });
    req.on("error", (err) => {
      finish({ ok: false, error: String(err?.code || err?.message || "request error") });
    });
    req.write(body);
    req.end();
  });
}

function speakWindowsSapi(text, {
  timeoutMs = 15_000,
  rate = 1,
  execFileImpl = execFile,
  platform = process.platform,
} = {}) {
  return new Promise((resolve) => {
    if (platform !== "win32") {
      resolve({ ok: false, offline: true, error: "sapi unavailable off win32" });
      return;
    }
    const clean = String(text || "").trim();
    if (!clean) {
      resolve({ ok: false, offline: false, error: "empty text" });
      return;
    }
    const textB64 = Buffer.from(clean, "utf8").toString("base64");
    const r = Math.max(-5, Math.min(5, Math.round(Number(rate) || 0)));
    const ps = [
      "$ErrorActionPreference = 'Stop'",
      "Add-Type -AssemblyName System.Speech",
      `$t = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('${textB64}'))`,
      "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
      `$s.Rate = ${r}`,
      "$s.Speak($t)",
      "$s.Dispose()",
    ].join("; ");
    const encoded = Buffer.from(ps, "utf16le").toString("base64");
    const psExe = "powershell.exe";
    execFileImpl(
      psExe,
      ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
      { timeout: timeoutMs, windowsHide: true },
      (err) => {
        if (err) {
          resolve({ ok: false, offline: true, error: String(err.message || err) });
          return;
        }
        resolve({ ok: true, backend: "win-sapi", voice: "System.Speech", spoken: true, audioBase64: "", dataUrl: "" });
      },
    );
  });
}

/**
 * Synthesize spoken audio for `text`.
 * Always tries primary :8084 (`chatterbox:aither`), then secondary :8768 if an
 * internal secret key is present, then optional Windows SAPI fallback.
 */
async function synthesizeVoice(text, opts = {}) {
  const clean = String(text || "").trim();
  if (!clean) {
    return { ok: false, offline: false, voice: DEFAULT_VOICE, error: "empty text", attempts: [] };
  }
  const voice = String(opts.voice || DEFAULT_VOICE).trim() || DEFAULT_VOICE;
  const primaryTimeoutMs = opts._testTimeoutMs != null
    ? Math.max(10, Number(opts._testTimeoutMs))
    : Math.max(MIN_PRIMARY_TIMEOUT_MS, Number(opts.timeoutMs) || MIN_PRIMARY_TIMEOUT_MS);
  const primaryUrl = String(opts.primaryUrl || DEFAULT_PRIMARY_TTS_URL);
  const secondaryUrl = String(opts.secondaryUrl || DEFAULT_SECONDARY_TTS_URL);
  const attempts = [];

  const primary = await postJson(
    primaryUrl,
    { text: clean, voice, return_base64: true },
    {
      timeoutMs: primaryTimeoutMs,
      httpImpl: opts.httpImpl || http,
      httpsImpl: opts.httpsImpl || https,
      caOptions: opts.caOptions || null,
    },
  );
  if (primary.ok) {
    return {
      ok: true,
      backend: "aithervoice",
      voice,
      format: primary.format,
      audioBase64: primary.audioBase64,
      dataUrl: primary.dataUrl,
      durationMs: primary.durationMs,
      timeoutMs: primaryTimeoutMs,
    };
  }
  attempts.push({ backend: "aithervoice", url: primaryUrl, error: primary.error || "failed" });

  const internalKey = resolveInternalKey(opts);
  if (internalKey && opts.skipSecondary !== true) {
    const secondaryTimeoutMs = opts._testTimeoutMs != null
      ? Math.max(10, Number(opts._testTimeoutMs))
      : SECONDARY_TIMEOUT_MS;
    const secondary = await postJson(
      secondaryUrl,
      {
        text: clean,
        voice,
        backend: "local",
        format: "wav",
        language: String(opts.language || "en"),
      },
      {
        headers: { "X-Internal-Key": internalKey },
        timeoutMs: secondaryTimeoutMs,
        httpImpl: opts.httpImpl || http,
        httpsImpl: opts.httpsImpl || https,
        caOptions: opts.caOptions || null,
      },
    );
    if (secondary.ok) {
      return {
        ok: true,
        backend: "voicecloner",
        voice,
        format: secondary.format,
        audioBase64: secondary.audioBase64,
        dataUrl: secondary.dataUrl,
        durationMs: secondary.durationMs,
      };
    }
    attempts.push({ backend: "voicecloner", url: secondaryUrl, error: secondary.error || "failed" });
  }

  if (opts.sapiFallback === true) {
    const sapiFn = opts.sapiSpeak || speakWindowsSapi;
    const sapi = await sapiFn(clean, {
      timeoutMs: Number(opts.sapiTimeoutMs || 15_000),
      rate: opts.rate,
      execFileImpl: opts.execFileImpl,
      platform: opts.platform,
    });
    if (sapi && sapi.ok) return sapi;
    attempts.push({ backend: "win-sapi", error: (sapi && sapi.error) || "sapi failed" });
  }

  const lastErr = attempts.length ? attempts.map((a) => `${a.backend}:${a.error}`).join("; ") : "voice offline";
  return {
    ok: false,
    offline: true,
    voice,
    error: lastErr,
    attempts,
  };
}

/**
 * Ordered async narration queue: synthesizes & hands audio off sequentially
 * without ever blocking the main UI or IPC event loop.
 */
function createNarrationQueue({
  synthesize = synthesizeVoice,
  play = null,
  maxQueue = 16,
} = {}) {
  let tail = Promise.resolve();
  let queued = 0;

  function enqueue(text, opts = {}) {
    const clean = String(text || "").trim();
    if (!clean) return Promise.resolve({ ok: false, error: "empty text" });
    if (queued >= maxQueue) {
      return Promise.resolve({ ok: false, skipped: true, reason: "narration queue full" });
    }
    queued += 1;
    const playFn = typeof opts.play === "function" ? opts.play : play;
    const run = async () => {
      try {
        const res = await synthesize(clean, opts);
        if (res && res.ok && !res.spoken && typeof playFn === "function") {
          await playFn(res, opts);
        }
        return res;
      } catch (err) {
        return { ok: false, offline: true, error: String(err?.message || err || "narration error") };
      } finally {
        queued = Math.max(0, queued - 1);
      }
    };
    const next = tail.then(run, run);
    tail = next.catch(() => {});
    return next;
  }

  return {
    enqueue,
    pending: () => queued,
  };
}

const defaultQueue = createNarrationQueue();

function enqueueNarration(text, opts = {}) {
  return defaultQueue.enqueue(text, opts);
}

module.exports = {
  DEFAULT_VOICE,
  DEFAULT_PRIMARY_TTS_URL,
  DEFAULT_SECONDARY_TTS_URL,
  MIN_PRIMARY_TIMEOUT_MS,
  resolveInternalKey,
  synthesizeVoice,
  speakWindowsSapi,
  createNarrationQueue,
  enqueueNarration,
};
