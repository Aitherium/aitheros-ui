"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {
  DEFAULT_LLM_ENDPOINTS,
  DEFAULT_STT_ENDPOINTS,
  applyLexiconAndSpacing,
  isHallucination,
  parseDictation,
  aiPolishText,
  deleteLastSentenceFrom,
  applyExactReplace,
} = require("./win-input-bridge.cjs");

test("applyLexiconAndSpacing fixes AitherOS / awzeal-nitrous without double prefix", () => {
  const first = applyLexiconAndSpacing("using Ausil Nitrous on AetherOS from scratch.I love it");
  assert.equal(first, "using awzeal-nitrous on AitherOS from scratch. I love it");
  // Idempotent on second pass (never awzeal-awzeal-nitrous)
  assert.equal(applyLexiconAndSpacing(first), first);
  assert.equal(applyLexiconAndSpacing("run aw copilot on on nix with komodo"), "run awcopilot on awnix with Kimodo");
});

test("isHallucination filters silent Whisper artifacts", () => {
  assert.equal(isHallucination("Thank you."), true);
  assert.equal(isHallucination("Subtitles by the Amara.org community"), true);
  assert.equal(isHallucination("Ship AitherOS parity"), false);
});

test("parseDictation handles voice navigation, select-all replace, inline edit, and trailing enter", () => {
  assert.deepEqual(parseDictation("Hey Aither, press enter."), { kind: "key", key: "enter" });
  assert.deepEqual(parseDictation("undo that"), { kind: "key", key: "undo" });
  assert.deepEqual(parseDictation("delete last sentence."), { kind: "delete_last_sentence" });
  assert.deepEqual(
    parseDictation("Hey, select all that text and replace it with hello AetherOS"),
    { kind: "replace_all", text: "hello AitherOS" },
  );
  assert.deepEqual(
    parseDictation("replace Ausil with Nitrous"),
    { kind: "edit_replace", oldText: "awzeal", newText: "awzeal-nitrous" },
  );
  assert.deepEqual(
    parseDictation("rewrite that to be punchier"),
    { kind: "ai_rewrite", instruction: "be punchier" },
  );
  assert.deepEqual(
    parseDictation("deploy awnix now and press enter"),
    { kind: "text", text: "deploy awnix now", pressEnter: true },
  );
});

test("deleteLastSentenceFrom & applyExactReplace edit existing text cleanly", () => {
  assert.equal(deleteLastSentenceFrom("First sentence. Second sentence."), "First sentence.");
  assert.equal(deleteLastSentenceFrom("Only one"), "");
  assert.equal(applyExactReplace("Hello world on Linux", "linux", "AitherOS"), "Hello world on AitherOS");
  assert.equal(applyExactReplace("Hello world", "missing", "x"), null);
});

test("aiPolishText uses local awzeal endpoint and falls back cleanly when offline", async () => {
  const polished = await aiPolishText("using Ausil Nitrous on AetherOS", {
    endpoints: [{ url: "http://127.0.0.1:8098/v1/chat/completions", model: "bonsai2-27b" }],
    postJson: async () => ({
      choices: [{ message: { content: "Using awzeal-nitrous on AitherOS." } }],
    }),
  });
  assert.equal(polished, "Using awzeal-nitrous on AitherOS.");

  const fallback = await aiPolishText("using Ausil Nitrous on AetherOS.hi", {
    endpoints: [{ url: "http://127.0.0.1:8098/v1/chat/completions", model: "bonsai2-27b" }],
    postJson: async () => { throw new Error("offline"); },
  });
  assert.equal(fallback, "using awzeal-nitrous on AitherOS.hi");
});

test("Windows voice dictation defaults target fast local awzeal CUDA Whisper (:8098) & aitherzeal-35b (:8126)", () => {
  assert.equal(DEFAULT_STT_ENDPOINTS[0], "http://127.0.0.1:8098/v1/audio/transcriptions");
  assert.equal(DEFAULT_LLM_ENDPOINTS[0].url, "http://127.0.0.1:8126/v1/chat/completions");
  assert.equal(DEFAULT_LLM_ENDPOINTS[0].model, "aitherzeal-35b");
});

test("encasing-shell-dictate uses MediaRecorder + AnalyserNode (zero ScriptProcessorNode) and main sets autoplay-policy", () => {
  const html = fs.readFileSync(path.join(__dirname, "encasing-shell-dictate.html"), "utf8");
  assert.match(html, /new MediaRecorder/);
  assert.match(html, /createAnalyser/);
  assert.match(html, /recGen/);
  assert.doesNotMatch(html, /createScriptProcessor/);

  const mainJs = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(mainJs, /appendSwitch\("autoplay-policy",\s*"no-user-gesture-required"\)/);

  const shellJs = fs.readFileSync(path.join(__dirname, "encasing-shell.cjs"), "utf8");
  assert.match(shellJs, /backgroundThrottling:\s*false|allowUnthrottledVisible:\s*true/);
});

test("transcribeWavBufferWithStatus falls back to Windows System.Speech.Recognition or returns honest offline status", async () => {
  const { transcribeWavBuffer, transcribeWavBufferWithStatus } = require("./win-input-bridge.cjs");
  const fakeWav = Buffer.alloc(64, 0);
  fakeWav.write("RIFF", 0, "ascii");

  const winHit = await transcribeWavBufferWithStatus(fakeWav, {
    endpoints: [],
    skip8084: true,
    skipCloud: true,
    speechFallback: async () => "fallback windows speech",
  });
  assert.equal(winHit.ok, true);
  assert.equal(winHit.backend, "win-speech");
  assert.equal(winHit.text, "fallback windows speech");

  const offline = await transcribeWavBufferWithStatus(fakeWav, {
    endpoints: [],
    skip8084: true,
    skipCloud: true,
    speechFallback: async () => null,
  });
  assert.equal(offline.ok, false);
  assert.equal(offline.offline, true);
  assert.equal(offline.text, "");

  const plainStr = await transcribeWavBuffer(fakeWav, {
    endpoints: [],
    skip8084: true,
    skipCloud: true,
    speechFallback: async () => "plain string ok",
  });
  assert.equal(plainStr, "plain string ok");
});

test("transcribeWavBufferWithStatus returns valid empty-string silence from :8084 immediately without calling transcribeCloud or SAPI", async () => {
  const { EventEmitter } = require("node:events");
  const { transcribeWavBufferWithStatus } = require("./win-input-bridge.cjs");
  const fakeWav = Buffer.alloc(64, 0);
  fakeWav.write("RIFF", 0, "ascii");

  let cloudCalls = 0;
  let sapiCalls = 0;
  const fakeHttps = {
    request(_opts, cb) {
      const req = new EventEmitter();
      req.write = () => {};
      req.destroy = () => {};
      req.end = () => {
        const res = new EventEmitter();
        res.statusCode = 200;
        cb(res);
        process.nextTick(() => {
          res.emit("data", Buffer.from(JSON.stringify({ text: "" })));
          res.emit("end");
        });
      };
      return req;
    },
  };

  const res = await transcribeWavBufferWithStatus(fakeWav, {
    endpoints: [],
    httpsImpl: fakeHttps,
    cloudFn: async () => { cloudCalls += 1; return "should not run"; },
    speechFallback: async () => { sapiCalls += 1; return "should not run"; },
  });
  assert.deepEqual(res, { ok: true, offline: false, text: "", backend: "aithervoice:8084" });
  assert.equal(cloudCalls, 0, "valid HTTP 200 silence must NOT fall through to transcribeCloud");
  assert.equal(sapiCalls, 0, "valid HTTP 200 silence must NOT fall through to Windows SAPI");
});
