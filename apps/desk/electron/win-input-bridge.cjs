"use strict";

/**
 * win-input-bridge.cjs — Sovereign Voice Dictation, Real-Time awzeal AI Polish & Voice Editing,
 * and Non-Focus-Stealing OS Input Injection for AitherOS Desktop (Windows 11 + Linux fallback).
 *
 * Parity with Aitherium/aitheros-ui desktop/linux/awnix-dictate & awnix-touch-keys:
 *   - Deterministic AitherOS lexicon corrections (awzeal, awzeal-nitrous, AitherOS, Aither, awnix, ...)
 *   - Real-time local awzeal LLM polish (:8098 / :10000 / :8000) with thinking disabled & critical priority
 *   - Voice editing commands:
 *       "select all and replace it with <text>" / "replace all with <text>"
 *       "replace <old> with <new>" / "change <old> to <new>"
 *       "delete last sentence" / "undo that" / "press enter" / "select all" / "copy that" / "paste that"
 *   - Clipboard-preserving paste & keystroke injection so hotbar / dictation / QWERTY never steal focus.
 */

const { execFile } = require("node:child_process");
const http = require("node:http");
const https = require("node:https");
const { internalCaOptionsForHost } = require("./internal-ca.cjs");

const LEXICON_FIXES = [
  [/\b(?:ausil|auzel|aw\s*zeal|a\s*zeal|ozil|osel)\b/gi, "awzeal"],
  [/(?<!awzeal-)\b(?:awzeal[\s-]+nitrous|ausil[\s-]+nitrous|nitrous)\b/gi, "awzeal-nitrous"],
  [/\b(?:aether\s*os|ether\s*os)\b/gi, "AitherOS"],
  [/\b(?:aether\s*zero)\b/gi, "AitherZero"],
  [/\b(?:aetherium|eigh-?therium)\b/gi, "Aitherium"],
  [/\b(?:aether)\b/gi, "Aither"],
  [/\b(?:on\s*nix|awn\s*ix|aw\s*nix|onix)\b/gi, "awnix"],
  [/\b(?:aw\s*desk)\b/gi, "awdesk"],
  [/\b(?:aw\s*copilot|aw\s*co-?pilot)\b/gi, "awcopilot"],
  [/\b(?:aw\s*git)\b/gi, "awgit"],
  [/\b(?:aw\s*rise)\b/gi, "awrise"],
  [/\b(?:aw\s*sh)\b/gi, "awsh"],
  [/\b(?:komodo)\b/gi, "Kimodo"],
  [/\b(?:like\s*and)\b/gi, "and"],
];

const HALLUCINATIONS = new Set([
  "thank you", "thank you.", "thanks.", "thanks for watching.", "thanks for watching!",
  "you", "you.", "bye.", "bye", "bye-bye.", "okay.", "ok.", "uh", "um", "hmm",
  "...", ".", ",", "subtitles by the amara.org community", "mbc news",
]);

const SPOKEN_PUNCTUATION = [
  [/\bnew\s+paragraph\b/gi, "\n\n"],
  [/\bnew\s+line\b/gi, "\n"],
  [/\bquestion\s+mark\b/gi, "?"],
  [/\bexclamation\s+(?:mark|point)\b/gi, "!"],
  [/\bsemi[\s-]?colon\b/gi, ";"],
  [/\bcolon\b/gi, ":"],
  [/\bcomma\b/gi, ","],
  [/\bperiod\b/gi, "."],
];

const SIMPLE_VOICE_KEYS = new Map([
  ["press enter", "enter"],
  ["hit enter", "enter"],
  ["send it", "enter"],
  ["send message", "enter"],
  ["backspace", "backspace"],
  ["delete that", "backspace"],
  ["undo", "undo"],
  ["undo that", "undo"],
  ["redo", "redo"],
  ["redo that", "redo"],
  ["select all", "select_all"],
  ["copy that", "copy"],
  ["copy", "copy"],
  ["paste that", "paste"],
  ["paste", "paste"],
  ["escape", "escape"],
  ["cancel", "escape"],
  ["press tab", "tab"],
  ["tab", "tab"],
]);

const DEFAULT_LLM_ENDPOINTS = [
  { url: "http://127.0.0.1:8126/v1/chat/completions", model: "aitherzeal-35b" },
  { url: "http://127.0.0.1:8098/v1/chat/completions", model: "bonsai2-27b" },
  { url: "http://127.0.0.1:10000/v1/chat/completions", model: "bonsai-selfhost" },
  { url: "http://127.0.0.1:8000/v1/chat/completions", model: "aither-orchestrator" },
];

const DEFAULT_STT_ENDPOINTS = [
  "http://127.0.0.1:8098/v1/audio/transcriptions",
  "http://127.0.0.1:10004/v1/audio/transcriptions",
  "http://127.0.0.1:8195/v1/audio/transcriptions",
];

function applyLexiconAndSpacing(raw) {
  let s = String(raw || "").trim();
  if (!s) return "";
  for (const [pat, rep] of SPOKEN_PUNCTUATION) {
    s = s.replace(pat, rep);
  }
  for (const [pat, rep] of LEXICON_FIXES) {
    s = s.replace(pat, rep);
  }
  // Fix camel-joined dictation typos like "likeAnd" -> "and" or missing space after sentence punctuation
  s = s.replace(/([a-z])([.!?])([A-Z])/g, "$1$2 $3");
  s = s.replace(/\s+([,.;:!?])/g, "$1");
  s = s.replace(/[ \t]{2,}/g, " ");
  return s.trim();
}

function isHallucination(text) {
  const clean = String(text || "").trim().toLowerCase();
  return !clean || HALLUCINATIONS.has(clean);
}

/**
 * Parse a spoken dictation transcript into a structured action:
 *   - { kind: "empty" }
 *   - { kind: "key", key: "enter"|"backspace"|"undo"|"redo"|"select_all"|"copy"|"paste"|"escape"|"tab" }
 *   - { kind: "delete_last_sentence" }
 *   - { kind: "replace_all", text: "..." }
 *   - { kind: "edit_replace", oldText: "...", newText: "..." }
 *   - { kind: "ai_rewrite", instruction: "..." }
 *   - { kind: "text", text: "...", pressEnter: boolean }
 */
function parseDictation(raw) {
  const original = String(raw || "").trim();
  if (isHallucination(original)) return { kind: "empty" };

  // Strip optional polite wake prefix from canonical awkit-shell voice-wake-manifest.json
  const { AITHER_ALIASES_ALT, WAKE_GREETINGS_ALT } = require("../vendor/awkit-shell/shared/voice-wake.cjs");
  const wakePrefixRe = new RegExp(`^(?:(?:${WAKE_GREETINGS_ALT})(?:\\s+(?:${AITHER_ALIASES_ALT}))?|(?:${AITHER_ALIASES_ALT}))[,\\s]+`, "i");
  const stripped = original.replace(wakePrefixRe, "").trim();
  const norm = stripped.toLowerCase().replace(/[.!?]+$/g, "").trim();

  if (SIMPLE_VOICE_KEYS.has(norm)) {
    return { kind: "key", key: SIMPLE_VOICE_KEYS.get(norm) };
  }
  if (/^(?:delete|remove|erase)\s+(?:the\s+)?last\s+sentence$/.test(norm)) {
    return { kind: "delete_last_sentence" };
  }

  // "select all (that text) and replace (it) with <X>" / "replace all with <X>" / "clear and type <X>"
  let m = stripped.match(/^(?:select\s+all(?:\s+(?:of\s+)?(?:that|the)\s+text)?\s*(?:and\s+)?replace(?:\s+it)?\s+with|replace\s+(?:all|everything)(?:\s+text)?\s+with|clear(?:\s+all)?\s+and\s+(?:type|write|put))\s+(.+)$/i);
  if (m && m[1].trim()) {
    return { kind: "replace_all", text: applyLexiconAndSpacing(m[1]) };
  }

  // "replace <OLD> with <NEW>" / "change <OLD> to <NEW>"
  m = stripped.match(/^(?:replace|change)\s+["“']?(.+?)["”']?\s+(?:with|to)\s+["“']?(.+?)["”']?[.!?]*$/i);
  if (m && m[1].trim() && m[2].trim()) {
    return {
      kind: "edit_replace",
      oldText: applyLexiconAndSpacing(m[1]),
      newText: applyLexiconAndSpacing(m[2]),
    };
  }

  // "ai rewrite <instruction>" / "rewrite that <instruction>"
  m = stripped.match(/^(?:ai\s+rewrite|rewrite\s+(?:that|this|all)(?:\s+to)?|polish\s+(?:that|this))\s*(.*)$/i);
  if (m) {
    return { kind: "ai_rewrite", instruction: (m[1] || "Fix grammar, punctuation, and clarity.").trim() };
  }

  // Check trailing "and press enter" / "press enter" / "and send"
  let pressEnter = false;
  let body = original;
  const enterTail = body.match(/^(.*?)[,\s]+(?:and\s+)?(?:press\s+enter|hit\s+enter|send\s+it)[.!?]*$/i);
  if (enterTail && enterTail[1].trim()) {
    body = enterTail[1].trim();
    pressEnter = true;
  }

  const cleaned = applyLexiconAndSpacing(body);
  if (isHallucination(cleaned)) return { kind: "empty" };
  return { kind: "text", text: cleaned, pressEnter };
}

function postJsonHttp(url, payload, headers = {}, timeoutMs = 4500) {
  return new Promise((resolve, reject) => {
    const u = new URL(url);
    const mod = u.protocol === "https:" ? https : http;
    const body = Buffer.from(JSON.stringify(payload), "utf8");
    const req = mod.request({
      hostname: u.hostname,
      port: u.port || (u.protocol === "https:" ? 443 : 80),
      path: u.pathname + u.search,
      method: "POST",
      timeout: timeoutMs,
      headers: { "Content-Type": "application/json", "Content-Length": body.length, ...headers },
    }, (res) => {
      let out = "";
      res.on("data", (c) => { out += c; });
      res.on("end", () => {
        if (res.statusCode >= 400) return reject(new Error(`HTTP ${res.statusCode}`));
        try { resolve(JSON.parse(out)); } catch (e) { reject(e); }
      });
    });
    req.on("timeout", () => { req.destroy(); reject(new Error("timeout")); });
    req.on("error", reject);
    req.write(body);
    req.end();
  });
}

async function aiPolishText(raw, { endpoints = DEFAULT_LLM_ENDPOINTS, postJson = postJsonHttp, timeoutMs = 3800 } = {}) {
  const pre = applyLexiconAndSpacing(raw);
  if (!pre) return "";
  const deadline = Date.now() + Math.max(800, Number(timeoutMs) || 3800);
  for (const ep of endpoints) {
    const remaining = deadline - Date.now();
    if (remaining < 400) break;
    try {
      const data = await postJson(ep.url, {
        model: ep.model,
        messages: [
          {
            role: "system",
            content:
              "You clean up live voice dictation in real time. Fix punctuation, capitalization, missing spaces after periods, and obvious STT mishears while preserving the speaker's exact meaning and tone. Keep exact product spellings: Aither, AitherOS, AitherZero, Aitherium, awzeal, awzeal-nitrous, awnix, awdesk, awcopilot, awgit, awsh, Kimodo. Output ONLY the cleaned text with zero commentary or quotes.",
          },
          { role: "user", content: pre },
        ],
        max_tokens: Math.min(360, Math.max(64, Math.ceil(pre.length * 0.6) + 48)),
        temperature: 0.1,
        priority: "interactive",
        chat_template_kwargs: { enable_thinking: false },
        reasoning_budget: 0,
      }, { "X-Priority": "critical", "X-Caller-Priority": "0" }, remaining);
      let out = String(data?.choices?.[0]?.message?.content || "").trim();
      out = out.replace(/^["'`]+|["'`]+$/g, "").trim();
      if (out && out.length <= Math.max(pre.length * 2.5, pre.length + 80)) {
        return applyLexiconAndSpacing(out);
      }
    } catch { /* try next local endpoint */ }
  }
  return pre;
}

async function aiEditExistingText(existing, instruction, { endpoints = DEFAULT_LLM_ENDPOINTS, postJson = postJsonHttp, timeoutMs = 5000 } = {}) {
  const src = String(existing || "");
  if (!src.trim()) return "";
  for (const ep of endpoints) {
    try {
      const data = await postJson(ep.url, {
        model: ep.model,
        messages: [
          {
            role: "system",
            content:
              "Apply the user's voice editing instruction to the existing text. Preserve exact AitherOS spellings (Aither, AitherOS, awzeal, awzeal-nitrous, awnix, awdesk, awcopilot). Output ONLY the resulting edited text with no explanation.",
          },
          { role: "user", content: `EXISTING TEXT:\n${src}\n\nVOICE EDIT INSTRUCTION:\n${instruction}` },
        ],
        max_tokens: Math.min(600, Math.max(96, Math.ceil(src.length * 0.6) + 80)),
        temperature: 0.1,
        chat_template_kwargs: { enable_thinking: false },
        reasoning_budget: 0,
      }, { "X-Priority": "critical", "X-Caller-Priority": "0" }, timeoutMs);
      const out = String(data?.choices?.[0]?.message?.content || "").trim();
      if (out) return applyLexiconAndSpacing(out);
    } catch { /* try next */ }
  }
  return src;
}

function deleteLastSentenceFrom(text) {
  const s = String(text || "").trimEnd();
  if (!s) return "";
  // Strip trailing punctuation then find previous sentence boundary
  const trimmed = s.replace(/[.!?]+$/, "");
  const m = trimmed.match(/^([\s\S]*[.!?\n])\s*[^.!?\n]+$/);
  return m ? m[1].trimEnd() : "";
}

function applyExactReplace(existing, oldText, newText) {
  const src = String(existing || "");
  if (!src || !oldText) return null;
  const esc = oldText.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const re = new RegExp(esc, "i");
  if (!re.test(src)) return null;
  return src.replace(re, newText);
}

/**
 * Multipart WAV/WebM upload to sovereign local STT (:8098 awzeal CUDA Whisper -> :10004 -> :8195 -> :8084 AitherVoice -> cloud -> Windows SpeechRecognition).
 */
async function transcribeWavBufferWithStatus(wavBuf, {
  endpoints = DEFAULT_STT_ENDPOINTS,
  timeoutMs = 25000,
  format = "wav",
  skip8084 = false,
  skipCloud = false,
  winSpeechFallback = true,
  speechFallback = null,
  httpsImpl = https,
  cloudFn = null,
} = {}) {
  if (!Buffer.isBuffer(wavBuf) || wavBuf.length < 44) {
    return { ok: false, offline: false, text: "", error: "empty audio buffer" };
  }
  const fmt = String(format || "wav").toLowerCase() === "webm" ? "webm" : "wav";
  const mime = fmt === "webm" ? "audio/webm" : "audio/wav";
  const boundary = "----AitherDictate" + Math.random().toString(16).slice(2);
  const head = Buffer.from(
    `--${boundary}\r\n` +
    `Content-Disposition: form-data; name="file"; filename="dictate.${fmt}"\r\n` +
    `Content-Type: ${mime}\r\n\r\n`,
    "utf8",
  );
  const mid = Buffer.from(
    `\r\n--${boundary}\r\n` +
    `Content-Disposition: form-data; name="model"\r\n\r\n` +
    `whisper-1\r\n--${boundary}--\r\n`,
    "utf8",
  );
  const payload = Buffer.concat([head, wavBuf, mid]);

  // Direct multipart endpoints (only send wav to raw whisper endpoints; :8084 accepts both wav & webm)
  if (fmt === "wav") {
    for (const url of endpoints) {
      try {
        const text = await new Promise((resolve, reject) => {
          const u = new URL(url);
          const isHttps = u.protocol === "https:";
          const mod = isHttps ? https : http;
          const opts = {
            hostname: u.hostname,
            port: u.port || (isHttps ? 443 : 80),
            path: u.pathname + u.search,
            method: "POST",
            timeout: Math.min(timeoutMs, 10000),
            headers: {
              "Content-Type": `multipart/form-data; boundary=${boundary}`,
              "Content-Length": payload.length,
            },
            ...(isHttps ? internalCaOptionsForHost(u.hostname) : {}),
          };
          const req = mod.request(opts, (res) => {
            let out = "";
            res.on("data", (c) => { out += c; });
            res.on("end", () => {
              if (res.statusCode >= 400) return reject(new Error(`HTTP ${res.statusCode}`));
              try {
                const j = JSON.parse(out);
                resolve(String(j.text || j.transcript || "").trim());
              } catch {
                resolve(String(out || "").trim());
              }
            });
          });
          req.on("timeout", () => { req.destroy(); reject(new Error("timeout")); });
          req.on("error", reject);
          req.write(payload);
          req.end();
        });
        if (text) return { ok: true, offline: false, text, backend: url };
      } catch { /* try next STT endpoint */ }
    }
  }
  // Fallback to local AitherVoice base64 transcribe endpoint (parity with voice-client.cjs, >= 50s for cold whisper load)
  if (!skip8084) {
    try {
      const b64 = wavBuf.toString("base64");
      const data = await new Promise((resolve, reject) => {
        const body = Buffer.from(JSON.stringify({ audio_base64: b64, format: fmt }), "utf8");
        const req = httpsImpl.request({
          hostname: "127.0.0.1",
          port: 8084,
          path: "/voice/transcribe/base64",
          method: "POST",
          ...internalCaOptionsForHost("127.0.0.1"),
          timeout: Math.max(Number(timeoutMs) || 0, 50000),
          headers: { "Content-Type": "application/json", "Content-Length": body.length },
        }, (res) => {
          let out = "";
          res.on("data", (c) => { out += c; });
          res.on("end", () => {
            if (res.statusCode >= 400) return reject(new Error(`HTTP ${res.statusCode}`));
            try { resolve(JSON.parse(out)); } catch { resolve({ text: out }); }
          });
        });
        req.on("timeout", () => { req.destroy(); reject(new Error("timeout")); });
        req.on("error", reject);
        req.write(body);
        req.end();
      });
      const rawText = typeof data?.text === "string"
        ? data.text
        : (typeof data?.transcript === "string" ? data.transcript : null);
      if (rawText !== null && data?.success !== false) {
        return { ok: true, offline: false, text: rawText.trim(), backend: "aithervoice:8084" };
      }
    } catch { /* ignore */ }
  }
  // Cloud & Windows System.Speech.Recognition fallbacks
  const fs = require("node:fs");
  const os = require("node:os");
  const path = require("node:path");
  const { transcribeCloud, recognizeWavWinSpeech } = require("./voice-client.cjs");
  const tmp = path.join(os.tmpdir(), `desk-dictate-${Date.now()}-${Math.random().toString(16).slice(2)}.${fmt}`);
  try {
    fs.writeFileSync(tmp, wavBuf);
    if (!skipCloud) {
      try {
        const cloudText = await (typeof cloudFn === "function" ? cloudFn(tmp) : transcribeCloud(tmp));
        if (cloudText && cloudText.trim()) {
          return { ok: true, offline: false, text: cloudText.trim(), backend: "cloud" };
        }
      } catch { /* ignore */ }
    }
    if (winSpeechFallback && fmt === "wav") {
      try {
        const winText = typeof speechFallback === "function"
          ? await speechFallback(tmp, { format: fmt, timeoutMs })
          : await recognizeWavWinSpeech(tmp, { timeoutMs: Math.min(timeoutMs, 12000) });
        if (winText && String(winText).trim()) {
          return { ok: true, offline: false, text: String(winText).trim(), backend: "win-speech" };
        }
      } catch { /* ignore */ }
    }
  } catch { /* ignore */ } finally {
    try { fs.unlinkSync(tmp); } catch { /* ignore */ }
  }
  return { ok: false, offline: true, text: "", error: "STT endpoints unreachable and offline speech unavailable" };
}

async function transcribeWavBuffer(wavBuf, opts = {}) {
  const res = await transcribeWavBufferWithStatus(wavBuf, opts);
  return res.text || "";
}

const WIN_SENDKEYS_MAP = {
  enter: "{ENTER}",
  return: "{ENTER}",
  backspace: "{BACKSPACE}",
  esc: "{ESC}",
  escape: "{ESC}",
  tab: "{TAB}",
  space: " ",
  left: "{LEFT}",
  up: "{UP}",
  down: "{DOWN}",
  right: "{RIGHT}",
  home: "{HOME}",
  end: "{END}",
  pgup: "{PGUP}",
  pgdn: "{PGDN}",
  copy: "^c",
  paste: "^v",
  undo: "^z",
  redo: "^y",
  select_all: "^a",
  cut: "^x",
};

function sendKeysWin32(keysSpec) {
  return new Promise((resolve) => {
    if (process.platform !== "win32") return resolve(false);
    const escaped = String(keysSpec || "").replace(/'/g, "''");
    const ps =
      `Add-Type -AssemblyName System.Windows.Forms; ` +
      `[System.Windows.Forms.SendKeys]::SendWait('${escaped}')`;
    execFile("powershell.exe", ["-NoProfile", "-WindowStyle", "Hidden", "-Command", ps], {
      timeout: 3500,
      windowsHide: true,
    }, (err) => resolve(!err));
  });
}

function sendKeyOs(keyName) {
  const k = String(keyName || "").toLowerCase();
  if (process.platform === "win32") {
    const spec = WIN_SENDKEYS_MAP[k];
    if (!spec) return Promise.resolve(false);
    return sendKeysWin32(spec);
  }
  return Promise.resolve(false);
}

/**
 * Clipboard-preserving paste of arbitrary UTF-8 text into the currently focused OS app.
 */
async function injectTextOs(text, { clipboard, pressEnter = false } = {}) {
  const s = String(text || "");
  if (!s) return false;
  if (process.platform !== "win32" || !clipboard) return false;
  let prev = "";
  try { prev = clipboard.readText(); } catch { /* ignore */ }
  try {
    clipboard.writeText(s);
    await new Promise((r) => setTimeout(r, 35));
    await sendKeysWin32("^v");
    if (pressEnter) {
      await new Promise((r) => setTimeout(r, 50));
      await sendKeysWin32("{ENTER}");
    }
    setTimeout(() => {
      try { if (prev) clipboard.writeText(prev); } catch { /* ignore */ }
    }, 650);
    return true;
  } catch {
    return false;
  }
}

async function readFocusedFieldOs({ clipboard } = {}) {
  if (process.platform !== "win32" || !clipboard) return "";
  let prev = "";
  try { prev = clipboard.readText(); } catch { /* ignore */ }
  const sentinel = `__AITHER_READ_${Date.now()}__`;
  try {
    clipboard.writeText(sentinel);
    await sendKeysWin32("^a");
    await new Promise((r) => setTimeout(r, 40));
    await sendKeysWin32("^c");
    await new Promise((r) => setTimeout(r, 70));
    const got = clipboard.readText();
    if (prev) clipboard.writeText(prev);
    return got === sentinel ? "" : String(got || "");
  } catch {
    try { if (prev) clipboard.writeText(prev); } catch { /* ignore */ }
    return "";
  }
}

function createInputController({ clipboard, speakBubble } = {}) {
  let lastInjectAt = 0;

  async function executeDictationTranscript(rawTranscript, { aiPolish = true } = {}) {
    const parsed = parseDictation(rawTranscript);
    if (parsed.kind === "empty") return { ok: false, kind: "empty", text: "" };

    if (parsed.kind === "key") {
      await sendKeyOs(parsed.key);
      return { ok: true, kind: "key", key: parsed.key };
    }

    if (parsed.kind === "replace_all") {
      const cleaned = aiPolish ? await aiPolishText(parsed.text) : parsed.text;
      await sendKeyOs("select_all");
      await new Promise((r) => setTimeout(r, 35));
      await injectTextOs(cleaned, { clipboard, pressEnter: false });
      lastInjectAt = Date.now();
      return { ok: true, kind: "replace_all", text: cleaned };
    }

    if (parsed.kind === "delete_last_sentence") {
      const existing = await readFocusedFieldOs({ clipboard });
      if (existing) {
        const next = deleteLastSentenceFrom(existing);
        await sendKeyOs("select_all");
        await new Promise((r) => setTimeout(r, 30));
        if (next) await injectTextOs(next, { clipboard });
        else await sendKeyOs("backspace");
        return { ok: true, kind: "delete_last_sentence", text: next };
      }
      await sendKeyOs("undo");
      return { ok: true, kind: "delete_last_sentence", text: "" };
    }

    if (parsed.kind === "edit_replace") {
      const existing = await readFocusedFieldOs({ clipboard });
      if (!existing) return { ok: false, kind: "edit_replace", error: "focused field empty" };
      let updated = applyExactReplace(existing, parsed.oldText, parsed.newText);
      if (updated === null) {
        updated = await aiEditExistingText(existing, `Replace "${parsed.oldText}" with "${parsed.newText}".`);
      }
      if (updated && updated !== existing) {
        await sendKeyOs("select_all");
        await new Promise((r) => setTimeout(r, 30));
        await injectTextOs(updated, { clipboard });
        lastInjectAt = Date.now();
        return { ok: true, kind: "edit_replace", text: updated };
      }
      return { ok: false, kind: "edit_replace", error: "no change" };
    }

    if (parsed.kind === "ai_rewrite") {
      const existing = await readFocusedFieldOs({ clipboard });
      if (!existing) return { ok: false, kind: "ai_rewrite", error: "focused field empty" };
      const updated = await aiEditExistingText(existing, parsed.instruction);
      if (updated) {
        await sendKeyOs("select_all");
        await new Promise((r) => setTimeout(r, 30));
        await injectTextOs(updated, { clipboard });
        lastInjectAt = Date.now();
        return { ok: true, kind: "ai_rewrite", text: updated };
      }
      return { ok: false, kind: "ai_rewrite", error: "rewrite offline" };
    }

    // Normal dictation text: real-time awzeal polish + auto-leading-space within 45s
    const polished = aiPolish ? await aiPolishText(parsed.text) : parsed.text;
    const needsLeadSpace = (Date.now() - lastInjectAt) < 45000 && polished && !/^[\s,.;:!?]/.test(polished);
    const toInject = (needsLeadSpace ? " " : "") + polished;
    await injectTextOs(toInject, { clipboard, pressEnter: parsed.pressEnter });
    lastInjectAt = Date.now();
    if (typeof speakBubble === "function" && parsed.pressEnter) {
      speakBubble("Sent.", 1200);
    }
    return { ok: true, kind: "text", text: polished, pressEnter: parsed.pressEnter };
  }

  return {
    sendKey: sendKeyOs,
    injectText: (txt, opts = {}) => injectTextOs(txt, { clipboard, ...opts }),
    transcribeWavBuffer,
    executeDictationTranscript,
  };
}

module.exports = {
  LEXICON_FIXES,
  DEFAULT_LLM_ENDPOINTS,
  DEFAULT_STT_ENDPOINTS,
  applyLexiconAndSpacing,
  isHallucination,
  parseDictation,
  aiPolishText,
  aiEditExistingText,
  deleteLastSentenceFrom,
  applyExactReplace,
  transcribeWavBuffer,
  transcribeWavBufferWithStatus,
  sendKeyOs,
  injectTextOs,
  createInputController,
};
