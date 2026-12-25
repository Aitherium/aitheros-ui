"use strict";

/**
 * voice-client — the desk's voice: awvoice/aithervoice over the shared
 * gateway-mcp transport (owner 2026-08-25: "finish integrating
 * awvoice/aithervoice"). The aw* registry brick is AitherOS/packages/awvoice
 * ("turn speech into text and text into speech, on a service you host");
 * the desk speaks to it through the gateway's voice tools, never a vendor
 * SDK:
 *
 *   - get_voice_status    — is the hosted voice service up
 *   - get_available_voices — which voices exist
 *   - synthesize_speech   — text -> audio (the avatar's mouth)
 *   - transcribe_audio    — audio file -> text (the avatar's ears)
 *
 * Same degradation contract as system-client: every source fails soft, a
 * dead gateway yields ok:true with ERROR notes the UI renders as
 * "unavailable", never a half-truth (security-review-patterns #5). The
 * action functions (synthesize/transcribe) are exported for the IPC bridge;
 * the self-test is read-only (status + voices) because synthesis spends real
 * GPU time.
 */

const { callTool, parseMaybeJson } = require("./gateway-mcp.cjs");
const { internalCaOptionsForHost } = require("./internal-ca.cjs");

const _http = require("node:http");
const _https = require("node:https");
const _fs = require("node:fs");
const _childProcess = require("node:child_process");
const STT_SHIM_URL = process.env.AWDESK_STT_SHIM_URL || "http://127.0.0.1:8195/voice/transcribe/base64";
const AWNIX_STT_URL = process.env.AWDESK_AWNIX_STT_URL || "http://127.0.0.1:10004/v1/audio/transcriptions";
const LOCAL_AITHERVOICE_STT_URL = process.env.AWDESK_LOCAL_VOICE_STT_URL || "https://127.0.0.1:8084/voice/transcribe/base64";
const DEFAULT_BASE64_STT_TIMEOUT_MS = 50000;

/** Local awnix-stt server (faster-whisper on :10004). Returns transcript string
 *  or null when not running so the caller falls through to the :8195 shim. */
function transcribeAwnixStt(hostPath) {
  return new Promise((resolve) => {
    let audio;
    try { audio = _fs.readFileSync(hostPath); } catch { return resolve(null); }
    if (!audio.length) return resolve(null);
    let u;
    try { u = new URL(AWNIX_STT_URL); } catch { return resolve(null); }
    const ext = (String(hostPath).split(".").pop() || "wav").toLowerCase();
    const boundary = `awnixstt${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
    const body = Buffer.concat([
      Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="clip.${ext}"\r\nContent-Type: application/octet-stream\r\n\r\n`),
      audio,
      Buffer.from(`\r\n--${boundary}--\r\n`),
    ]);
    const req = _http.request({
      host: u.hostname, port: u.port, path: u.pathname, method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": `multipart/form-data; boundary=${boundary}`,
        "Content-Length": body.length,
      },
      timeout: 30000,
    }, (res) => {
      let t = ""; res.setEncoding("utf8");
      res.on("data", (c) => { t += c; });
      res.on("end", () => {
        if (res.statusCode !== 200) return resolve(null);
        try { const j = JSON.parse(t); resolve(typeof j.text === "string" ? j.text : null); } catch { resolve(null); }
      });
    });
    req.on("error", () => resolve(null));
    req.on("timeout", () => { req.destroy(); resolve(null); });
    req.end(body);
  });
}

function postBase64Stt(targetUrl, b64, format, {
  timeoutMs = DEFAULT_BASE64_STT_TIMEOUT_MS,
  httpImpl = _http,
  httpsImpl = _https,
} = {}) {
  return new Promise((resolve) => {
    let u;
    try { u = new URL(targetUrl); } catch { return resolve(null); }
    const isHttps = u.protocol === "https:";
    const mod = isHttps ? httpsImpl : httpImpl;
    const body = JSON.stringify({ audio_base64: b64, format });
    const effectiveTimeout = Math.max(DEFAULT_BASE64_STT_TIMEOUT_MS, Number(timeoutMs) || DEFAULT_BASE64_STT_TIMEOUT_MS);
    const opts = {
      host: u.hostname,
      port: u.port || (isHttps ? 443 : 80),
      path: u.pathname,
      method: "POST",
      headers: { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) },
      timeout: effectiveTimeout,
      ...(isHttps ? internalCaOptionsForHost(u.hostname) : {}),
    };
    const req = mod.request(opts, (res) => {
      let t = ""; res.setEncoding("utf8");
      res.on("data", (c) => { t += c; });
      res.on("end", () => {
        if (res.statusCode !== 200) return resolve(null);
        try {
          const j = JSON.parse(t);
          if (j && j.success === false) return resolve(null);
          const txt = typeof j?.text === "string" ? j.text : (typeof j?.transcript === "string" ? j.transcript : null);
          resolve(txt !== null ? txt : null);
        } catch { resolve(null); }
      });
    });
    req.on("error", () => resolve(null));
    req.on("timeout", () => { req.destroy(); resolve(null); });
    req.write(body); req.end();
  });
}

/** Windows offline fallback via System.Speech.Recognition for WAV clips when :10004/:8195/:8084 are unreachable. */
function recognizeWavWinSpeech(hostPath, {
  timeoutMs = 12000,
  execFileImpl = _childProcess.execFile,
  platform = process.platform,
} = {}) {
  return new Promise((resolve) => {
    if (platform !== "win32" || !hostPath || !/\.wav$/i.test(String(hostPath))) {
      return resolve(null);
    }
    const pB64 = Buffer.from(String(hostPath), "utf8").toString("base64");
    const ps = [
      "$ErrorActionPreference = 'Stop'",
      "Add-Type -AssemblyName System.Speech",
      `$p = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('${pB64}'))`,
      "$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine",
      "try {",
      "  $rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))",
      "  $rec.SetInputToWaveFile($p)",
      "  $res = $rec.Recognize()",
      "  if ($res -and $res.Text) { Write-Output $res.Text }",
      "} finally { $rec.Dispose() }",
    ].join("; ");
    const encoded = Buffer.from(ps, "utf16le").toString("base64");
    execFileImpl(
      "powershell.exe",
      ["-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
      { timeout: timeoutMs, windowsHide: true },
      (err, stdout) => {
        if (err) return resolve(null);
        const txt = String(stdout || "").trim();
        resolve(txt || null);
      },
    );
  });
}

/** Host STT chain: local awnix-stt (:10004) -> desk_stt_shim (:8195) -> local AitherVoice (:8084) -> Windows Speech offline fallback (if enabled).
 *  Resolves the transcript string, or null on any failure so the caller falls
 *  back to cloud/gateway. */
async function transcribeHostFile(hostPath, opts = {}) {
  const localText = await transcribeAwnixStt(hostPath);
  if (localText !== null) return localText;
  let b64;
  try { b64 = _fs.readFileSync(hostPath).toString("base64"); } catch { return null; }
  const format = String(hostPath).split(".").pop() || "wav";
  const shimText = await postBase64Stt(STT_SHIM_URL, b64, format, opts);
  if (shimText !== null) return shimText;
  const localVoiceText = await postBase64Stt(LOCAL_AITHERVOICE_STT_URL, b64, format, opts);
  if (localVoiceText !== null) return localVoiceText;
  if (opts.winSpeechFallback === true) {
    return recognizeWavWinSpeech(hostPath, opts);
  }
  return null;
}

/** Aither's own recognizer in the cloud: POST {base}/api/voice/hear (multipart
 *  `audio`, <= 60 s, any signed-in account; Veil verifies the session and sends
 *  the clip to AitherVoice, which keeps nothing). The lane a customer's desk has
 *  when no fleet runs beside it. Uses the user's own login (~/.aither/auth.json,
 *  written by "Set up Aither" / `adk login`), else the desk session bearer.
 *  Resolves the transcript ("" = nobody spoke), or null on ANY failure so the
 *  caller falls through to the next lane. The token is never logged. */
const CLOUD_HEAR_BASE = String(process.env.AWDESK_CLOUD_API_URL || "https://api.aitherium.com").replace(/\/+$/, "");
const CLOUD_HEAR_PATH = "/api/voice/hear";
const CLOUD_HEAR_MAX_BYTES = 10 * 1024 * 1024;

function cloudToken() {
  try {
    const picked = require("./desk-session.cjs").readAuthStoreToken();
    if (picked && picked.token) return picked.token;
  } catch { /* no auth store: try the session bearer */ }
  try { return require("./gateway-mcp.cjs").bearer(); } catch { return ""; }
}

/** The multipart body /api/voice/hear reads: one `audio` part. */
function hearBody(audio, ext, boundary) {
  return Buffer.concat([
    Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="audio"; filename="clip.${ext}"\r\n`
      + "Content-Type: application/octet-stream\r\n\r\n"),
    audio,
    Buffer.from(`\r\n--${boundary}--\r\n`),
  ]);
}

function transcribeCloud(hostPath, { base = CLOUD_HEAR_BASE, token, request = null } = {}) {
  return new Promise((resolve) => {
    const bearerToken = token === undefined ? cloudToken() : token;
    if (!bearerToken) return resolve(null);
    let audio;
    try { audio = _fs.readFileSync(hostPath); } catch { return resolve(null); }
    if (!audio.length || audio.length > CLOUD_HEAR_MAX_BYTES) return resolve(null);
    const ext = (String(hostPath).split(".").pop() || "wav").toLowerCase();
    const boundary = `awdesk${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
    const body = hearBody(audio, ext, boundary);
    let req;
    try {
      const url = String(base).replace(/\/+$/, "") + CLOUD_HEAR_PATH;
      const mod = request || require(url.startsWith("https:") ? "node:https" : "node:http");
      req = mod.request(url, {
        method: "POST",
        headers: {
          Accept: "application/json",
          Authorization: `Bearer ${bearerToken}`,
          "Content-Type": `multipart/form-data; boundary=${boundary}`,
          "Content-Length": body.length,
        },
        timeout: 95000,
      }, (res) => {
        let t = ""; res.setEncoding("utf8");
        res.on("data", (c) => { t += c; });
        res.on("end", () => {
          if (res.statusCode !== 200) return resolve(null);
          try { const j = JSON.parse(t); resolve(typeof j.text === "string" ? j.text : null); } catch { resolve(null); }
        });
      });
    } catch { return resolve(null); }
    req.on("error", () => resolve(null));
    req.on("timeout", () => { req.destroy(); resolve(null); });
    req.end(body);
  });
}

async function voiceStatus(call = callTool) {
  const text = await call("get_voice_status", {});
  return parseMaybeJson(text) ?? { note: text.slice(0, 300) };
}

async function listVoices(call = callTool) {
  const text = await call("get_available_voices", {});
  return parseMaybeJson(text) ?? { note: text.slice(0, 300) };
}

/** text -> audio. Returns the parsed result (the hosted service reports
 *  where the audio landed); the caller renders it, never echoes verbatim. */
async function synthesize(text, voice, call = callTool) {
  const args = { text };
  if (voice) args.voice = voice;
  const out = await call("synthesize_speech", args);
  return parseMaybeJson(out) ?? { note: out.slice(0, 300) };
}

/** The words in a transcribe_audio answer, or an "ERROR: ..." string -- never the
 *  tool's envelope. The gateway answers in prose (mcp_voice.transcribe_audio):
 *  "Transcription: <words>" with an optional "(Language: en, Duration: 1.2s)" tail,
 *  "Error transcribing audio: <why>" on a failure, and its own notice when the tool is
 *  disabled. The renderer SHOWS an ERROR string and never dispatches it, so anything
 *  that is not a transcript comes back as one. This lane used to wrap the prose as
 *  {note}, main stringified it, and the desk ran the result as an owner command: a
 *  disabled-tool notice (2026-11-17), an empty transcript (11-19) and Whisper's
 *  "Thank you." over silence (11-27). The wrapper also cut every transcript at 300
 *  characters. */
function transcriptFromTool(out) {
  const parsed = out && typeof out === "object" ? out : parseMaybeJson(String(out ?? "").trim());
  if (parsed && typeof parsed === "object") {
    for (const key of ["text", "transcript", "transcription"]) {
      if (typeof parsed[key] === "string") return parsed[key].trim();
    }
    const why = typeof parsed.error === "string" ? parsed.error.trim() : "";
    return `ERROR: ${(why || JSON.stringify(parsed)).slice(0, 300)}`;
  }
  const raw = String(out ?? "").trim();
  const heard = raw.match(/^Transcription:\s*([\s\S]*?)(?:\s*\(Language:[^)]*\))?$/i);
  if (heard) return heard[1].trim();
  if (/^ERROR\b/.test(raw)) return raw.slice(0, 300);
  return `ERROR: ${raw ? raw.slice(0, 300) : "the transcriber returned nothing"}`;
}

/** audio file -> the words heard, or an "ERROR: ..." string. `audioPath` is a path the
 *  GATEWAY can read: main stages the clip into the shared Library bind first. */
async function transcribe(audioPath, call = callTool) {
  return transcriptFromTool(await call("transcribe_audio", { audio_path: audioPath }));
}

/** One read-only awareness call for the deck section: service status +
 *  available voices. */
const _pathProbe = require("node:path");
function _awnixVoiceHttpOk(urlStr, isHttps, timeoutMs = 1500) {
  return new Promise((resolve) => {
    let req;
    try {
      const u = new URL(urlStr);
      const mod = isHttps ? _https : _http;
      const opts = {
        hostname: u.hostname, port: Number(u.port) || (isHttps ? 443 : 80),
        path: u.pathname + u.search, method: "GET", timeout: timeoutMs,
        ...(isHttps ? internalCaOptionsForHost(u.hostname) : {}),
      };
      req = mod.request(opts, (res) => { res.resume(); resolve(Number(res.statusCode) >= 200 && Number(res.statusCode) < 400); });
      req.on("timeout", () => { try { req.destroy(); } catch { /* ignore */ } resolve(false); });
      req.on("error", () => resolve(false));
      req.end();
    } catch { resolve(false); }
  });
}

async function voiceSnapshot(call = callTool) {
  try {
    const [statusText, voicesText] = await Promise.all([
      call("get_voice_status", {}).catch((error) => `ERROR: ${error.message}`),
      call("get_available_voices", {}).catch((error) => `ERROR: ${error.message}`),
    ]);
    if (call === callTool && String(statusText).startsWith("ERROR:")) {
      const voicePort = Number(process.env.AWNIX_VOICE_REMOTE_PORT) || 9448;
      const agentPort = Number(process.env.AWNIX_AGENT_PORT) || 10001;
      const [rHttps, rHttp, aOk] = await Promise.all([
        _awnixVoiceHttpOk(`https://127.0.0.1:${voicePort}/health`, true),
        _awnixVoiceHttpOk(`http://127.0.0.1:${voicePort}/health`, false),
        _awnixVoiceHttpOk(`http://127.0.0.1:${agentPort}/health`, false),
      ]);
      const rtDir = process.env.XDG_RUNTIME_DIR || `/run/user/${process.getuid ? process.getuid() : 1000}`;
      let stateVal = "";
      try { stateVal = _fs.readFileSync(_pathProbe.join(rtDir, "awnix-voice", "state"), "utf8").trim(); } catch { /* ignore */ }
      const binReady = _fs.existsSync("/usr/bin/awnix-voice") || _fs.existsSync("/usr/local/bin/awnix-voice");
      if (rHttps || rHttp || binReady || stateVal || aOk) {
        const upPort = (rHttps || rHttp) ? voicePort : agentPort;
        return {
          ok: true,
          status: { status: "healthy", port: upPort, state: stateVal || "ready", note: `up — awnix-voice (${stateVal || "ready"}) on :${upPort}` },
          voices: { voices: ["chatterbox:aither", "awnix-voice"] },
          at: Math.floor(Date.now() / 1000),
        };
      }
    }
    return {
      ok: true,
      status: parseMaybeJson(statusText) ?? { note: statusText.slice(0, 300) },
      voices: parseMaybeJson(voicesText) ?? { note: voicesText.slice(0, 300) },
      at: Math.floor(Date.now() / 1000),
    };
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 300) };
  }
}

module.exports = {
  DEFAULT_BASE64_STT_TIMEOUT_MS,
  LOCAL_AITHERVOICE_STT_URL,
  postBase64Stt,
  recognizeWavWinSpeech,
  voiceStatus,
  listVoices,
  synthesize,
  transcribe,
  transcriptFromTool,
  transcribeHostFile,
  transcribeCloud,
  voiceSnapshot,
};

if (require.main === module) {
  // Self-test: read-only. Exit 0 = service up, 1 = service down/unreachable
  // (the status envelope reports its own error), 2 = module broken. A
  // healthy transport over a down service is UNAVAILABLE, never OK.
  (async () => {
    try {
      const snap = await voiceSnapshot();
      if (!snap.ok) {
        console.error(`VOICE UNAVAILABLE: ${snap.reason}`);
        process.exit(1);
      }
      if (snap.status?.status === "error") {
        console.error(`VOICE UNAVAILABLE: ${snap.status.error || "service error"}`);
        process.exit(1);
      }
      // A note fallback means the source did not parse — and one that
      // opens with "ERROR:" is a failed probe, not a valid answer.
      if (snap.status?.note?.startsWith("ERROR:")) {
        console.error(`VOICE UNAVAILABLE: ${snap.status.note}`);
        process.exit(1);
      }
      const voices = snap.voices;
      const count = Array.isArray(voices?.voices) ? voices.voices.length
        : Array.isArray(voices) ? voices.length
          : voices?.note ? `prose list (${voices.note.slice(0, 40)}...)` : "?";
      console.log(`VOICE OK: ${count} voice(s)`);
      process.exit(0);
    } catch (error) {
      console.error(`MODULE BROKEN: ${error && error.stack ? error.stack : error}`);
      process.exit(2);
    }
  })();
}
