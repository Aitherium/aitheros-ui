"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const voiceSynth = require("./voice-synth.cjs");

function fakeHttpModule(handler) {
  const requests = [];
  const mod = {
    requests,
    request(opts, cb) {
      const req = new EventEmitter();
      const bodyChunks = [];
      let ended = false;
      req.write = (chunk) => { bodyChunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)); };
      req.destroy = () => {};
      req.end = () => {
        if (ended) return;
        ended = true;
        const bodyRaw = Buffer.concat(bodyChunks).toString("utf8");
        let parsed = null;
        try { parsed = JSON.parse(bodyRaw); } catch { /* ignore */ }
        requests.push({ opts, body: parsed });
        handler(opts, parsed, req, (status, headers, payload) => {
          const res = new EventEmitter();
          res.statusCode = status;
          res.headers = headers || {};
          cb(res);
          process.nextTick(() => {
            if (payload != null) res.emit("data", Buffer.isBuffer(payload) ? payload : Buffer.from(payload));
            res.emit("end");
          });
        });
      };
      return req;
    },
  };
  return mod;
}

test("voice-synth defaults to chatterbox:aither and :8084 with >= 35000ms timeout", () => {
  assert.equal(voiceSynth.DEFAULT_VOICE, "chatterbox:aither");
  assert.match(voiceSynth.DEFAULT_PRIMARY_TTS_URL, /^https:\/\/127\.0\.0\.1:8084\/voice\/synthesize/);
  assert.equal(voiceSynth.MIN_PRIMARY_TIMEOUT_MS >= 35_000, true);
});

test("synthesizeVoice posts chatterbox:aither + return_base64 to :8084 primary and preserves >=35000ms timeout", async () => {
  const httpsMod = fakeHttpModule((opts, body, _req, reply) => {
    reply(200, { "content-type": "application/json" }, JSON.stringify({
      audio_base64: Buffer.from("RIFFfake").toString("base64"),
      format: "wav",
      duration_ms: 420,
    }));
  });
  const res = await voiceSynth.synthesizeVoice("Build passed.", { httpsImpl: httpsMod, timeoutMs: 10_000 });
  assert.equal(res.ok, true);
  assert.equal(res.backend, "aithervoice");
  assert.equal(res.voice, "chatterbox:aither");
  assert.equal(res.timeoutMs, voiceSynth.MIN_PRIMARY_TIMEOUT_MS);
  assert.equal(res.dataUrl.startsWith("data:audio/wav;base64,"), true);
  assert.equal(httpsMod.requests.length, 1);
  assert.equal(httpsMod.requests[0].opts.timeout, voiceSynth.MIN_PRIMARY_TIMEOUT_MS);
  assert.deepEqual(httpsMod.requests[0].body, {
    text: "Build passed.",
    voice: "chatterbox:aither",
    return_base64: true,
  });
});

test("synthesizeVoice falls back to :8768 with X-Internal-Key from secrets env when :8084 fails", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "vs-sec-"));
  const envFile = path.join(tmpDir, "media-hub-secrets.env");
  fs.writeFileSync(envFile, 'AITHER_INTERNAL_SECRET="unit-test-key-xyz"\n', "utf8");
  try {
    const httpsMod = fakeHttpModule((_opts, _body, req) => {
      process.nextTick(() => req.emit("error", Object.assign(new Error("connect ECONNREFUSED"), { code: "ECONNREFUSED" })));
    });
    const httpMod = fakeHttpModule((_opts, _body, _req, reply) => {
      reply(200, { "content-type": "audio/wav" }, Buffer.from("RIFFsecondary"));
    });
    const res = await voiceSynth.synthesizeVoice("Alert ready.", {
      httpsImpl: httpsMod,
      httpImpl: httpMod,
      secretsPath: envFile,
      _testTimeoutMs: 50,
    });
    assert.equal(res.ok, true);
    assert.equal(res.backend, "voicecloner");
    assert.equal(httpMod.requests.length, 1);
    assert.equal(httpMod.requests[0].opts.headers["X-Internal-Key"], "unit-test-key-xyz");
    assert.equal(httpMod.requests[0].body.backend, "local");
    assert.equal(httpMod.requests[0].body.format, "wav");
    assert.equal(httpMod.requests[0].body.language, "en");
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("synthesizeVoice returns explicit offline telemetry when both services fail (and never leaks secret)", async () => {
  const httpsMod = fakeHttpModule((_opts, _body, req) => {
    process.nextTick(() => req.emit("error", Object.assign(new Error("ECONNREFUSED"), { code: "ECONNREFUSED" })));
  });
  const httpMod = fakeHttpModule((_opts, _body, _req, reply) => {
    reply(503, {}, "unavailable");
  });
  const secretVal = "do-not-leak-secret-123";
  const res = await voiceSynth.synthesizeVoice("Offline check.", {
    httpsImpl: httpsMod,
    httpImpl: httpMod,
    internalKey: secretVal,
    _testTimeoutMs: 50,
  });
  assert.equal(res.ok, false);
  assert.equal(res.offline, true);
  assert.equal(JSON.stringify(res).includes(secretVal), false);
});

test("createNarrationQueue plays cards strictly in FIFO order without blocking caller", async () => {
  const order = [];
  const q = voiceSynth.createNarrationQueue({
    synthesize: async (txt) => {
      await new Promise((r) => setTimeout(r, txt === "first" ? 30 : 5));
      order.push(`synth:${txt}`);
      return { ok: true, audioBase64: "QQ==", format: "wav", dataUrl: "data:audio/wav;base64,QQ==" };
    },
    play: async (_res, opts) => {
      order.push(`play:${opts.tag}`);
    },
  });
  const p1 = q.enqueue("first", { tag: "1" });
  const p2 = q.enqueue("second", { tag: "2" });
  assert.equal(q.pending(), 2);
  await Promise.all([p1, p2]);
  assert.equal(q.pending(), 0);
  assert.deepEqual(order, ["synth:first", "play:1", "synth:second", "play:2"]);
});
