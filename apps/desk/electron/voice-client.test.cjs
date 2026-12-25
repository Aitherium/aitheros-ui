"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const { voiceSnapshot, listVoices, synthesize, transcribe, transcriptFromTool } = require("./voice-client.cjs");

function fakeCall(calls) {
  return async (name, args) => {
    calls.push({ name, args });
    if (name === "get_voice_status") {
      return JSON.stringify({ service: "aither-voice", healthy: true });
    }
    if (name === "get_available_voices") {
      return JSON.stringify({ voices: [{ id: "v1", name: "Aither" }] });
    }
    throw new Error(`unexpected tool ${name}`);
  };
}

test("voiceSnapshot aggregates status and voices", async () => {
  const calls = [];
  const snap = await voiceSnapshot(fakeCall(calls));
  assert.equal(snap.ok, true);
  assert.equal(snap.status.service, "aither-voice");
  assert.equal(snap.voices.voices.length, 1);
  assert.ok(snap.at > 0);
  assert.deepEqual(
    calls.map((c) => c.name),
    ["get_voice_status", "get_available_voices"],
  );
});

test("a failing source degrades to an ERROR note, not a failed snapshot", async () => {
  const snap = await voiceSnapshot(async (name) => {
    if (name === "get_voice_status") throw new Error("voice down");
    return JSON.stringify({ voices: [] });
  });
  assert.equal(snap.ok, true, "the snapshot survives one dead source");
  assert.match(snap.status.note, /voice down/);
});

test("a dead transport degrades every source to an ERROR note", async () => {
  const snap = await voiceSnapshot(async () => {
    throw new Error("no session bearer");
  });
  assert.equal(snap.ok, true);
  assert.match(snap.status.note, /no session bearer/);
  assert.match(snap.voices.note, /no session bearer/);
});

test("synthesize forwards text and optional voice", async () => {
  const calls = [];
  const result = await synthesize("hello", "v1", async (name, args) => {
    calls.push({ name, args });
    return JSON.stringify({ audio: "/data/audio/out.wav" });
  });
  assert.equal(result.audio, "/data/audio/out.wav");
  assert.deepEqual(calls[0], { name: "synthesize_speech", args: { text: "hello", voice: "v1" } });
});

test("listVoices parses prose-free json, falls back to a note", async () => {
  const ok = await listVoices(async () => JSON.stringify(["a", "b"]));
  assert.deepEqual(ok, ["a", "b"]);
  const prose = await listVoices(async () => "not json at all");
  assert.equal(typeof prose.note, "string");
});

// --- transcribeCloud: POST /api/voice/hear with the user's own login ---------------
const os = require("node:os");
const fsx = require("node:fs");
const pathx = require("node:path");
const { EventEmitter } = require("node:events");
const { transcribeCloud } = require("./voice-client.cjs");

function fakeHttp(status, body, seen) {
  return {
    request(url, opts, onRes) {
      const req = new EventEmitter();
      req.destroy = () => {};
      req.end = (buf) => {
        seen.push({ url, opts, body: buf });
        const res = new EventEmitter();
        res.statusCode = status;
        res.setEncoding = () => {};
        onRes(res);
        res.emit("data", body);
        res.emit("end");
      };
      return req;
    },
  };
}

function clip() {
  const p = pathx.join(os.tmpdir(), `vc-test-${process.pid}-${Math.random().toString(16).slice(2)}.wav`);
  fsx.writeFileSync(p, Buffer.from("RIFF....WAVEfmt "));
  return p;
}

test("transcribeCloud posts one multipart `audio` part with the bearer and returns the words", async () => {
  const seen = [];
  const p = clip();
  const text = await transcribeCloud(p, {
    base: "https://api.example.test/", token: "tok-1", request: fakeHttp(200, '{"text":"hello desk"}', seen),
  });
  fsx.unlinkSync(p);
  assert.equal(text, "hello desk");
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, "https://api.example.test/api/voice/hear");
  assert.equal(seen[0].opts.method, "POST");
  assert.equal(seen[0].opts.headers.Authorization, "Bearer tok-1");
  assert.match(seen[0].opts.headers["Content-Type"], /^multipart\/form-data; boundary=/);
  const body = seen[0].body.toString("latin1");
  assert.match(body, /name="audio"; filename="clip\.wav"/);
  assert.ok(body.includes("RIFF....WAVEfmt "));
  assert.equal(seen[0].opts.headers["Content-Length"], seen[0].body.length);
});

test("transcribeCloud: silence is an honest empty string, a refusal is null", async () => {
  const p = clip();
  assert.equal(await transcribeCloud(p, { token: "t", request: fakeHttp(200, '{"text":""}', []) }), "");
  assert.equal(await transcribeCloud(p, { token: "t", request: fakeHttp(401, '{"error":"x"}', []) }), null);
  assert.equal(await transcribeCloud(p, { token: "t", request: fakeHttp(503, "down", []) }), null);
  fsx.unlinkSync(p);
});

test("transcribeCloud never dials without a token or a readable clip", async () => {
  const seen = [];
  const p = clip();
  assert.equal(await transcribeCloud(p, { token: "", request: fakeHttp(200, '{"text":"x"}', seen) }), null);
  fsx.unlinkSync(p);
  assert.equal(await transcribeCloud(p, { token: "t", request: fakeHttp(200, '{"text":"x"}', seen) }), null);
  assert.equal(seen.length, 0);
});

// The gateway lane's answers, as mcp_voice.transcribe_audio writes them. Before the fix
// each came back wrapped as {note} and the desk ran the JSON as an owner command.
test("transcribe hands back the words, never the tool's envelope", async () => {
  const clip = "/app/AitherOS/Library/clip.wav";
  const cases = [
    ["Transcription: Thank you.", "Thank you."],
    ["Transcription: open the whiteboard\n\n(Language: en, Duration: 1.2s)", "open the whiteboard"],
    ["Transcription: hello\n\n(Language: en)", "hello"],
    ["Transcription: ", ""],
    [JSON.stringify({ text: " open the whiteboard ", language: "en" }), "open the whiteboard"],
  ];
  for (const [answer, words] of cases) {
    const calls = [];
    const got = await transcribe(clip, async (name, args) => {
      calls.push({ name, args });
      return answer;
    });
    assert.equal(got, words, JSON.stringify(answer));
    assert.deepEqual(calls, [{ name: "transcribe_audio", args: { audio_path: clip } }]);
  }
});

test("anything that is not a transcript is an ERROR string the renderer shows", () => {
  const answers = [
    "Error transcribing audio: model not loaded",
    "Tool 'transcribe_audio' (module: mcp_voice) requires Genesis and is disabled in standalone mode.",
    JSON.stringify({ error: "voice down" }),
    JSON.stringify({ note: "Transcription: Thank you." }),
    "ERROR: gateway timed out",
    "",
    null,
  ];
  for (const answer of answers) {
    assert.match(transcriptFromTool(answer), /^ERROR: /, String(answer));
  }
  assert.equal(transcriptFromTool(JSON.stringify({ error: "voice down" })), "ERROR: voice down");
});

test("a long transcript is not cut at 300 characters", () => {
  const words = Array.from({ length: 120 }, (_, i) => `word${i}`).join(" ");
  assert.ok(words.length > 300);
  assert.equal(transcriptFromTool(`Transcription: ${words}`), words);
});

test("postBase64Stt preserves >= 50000 ms timeout for :8084 local AitherVoice fallback", async () => {
  const { EventEmitter } = require("node:events");
  const {
    DEFAULT_BASE64_STT_TIMEOUT_MS,
    LOCAL_AITHERVOICE_STT_URL,
    postBase64Stt,
  } = require("./voice-client.cjs");

  assert.equal(DEFAULT_BASE64_STT_TIMEOUT_MS >= 50000, true);
  assert.match(LOCAL_AITHERVOICE_STT_URL, /^https:\/\/127\.0\.0\.1:8084\/voice\/transcribe\/base64/);

  const seenOpts = [];
  const fakeHttps = {
    request(opts, cb) {
      seenOpts.push(opts);
      const req = new EventEmitter();
      req.write = () => {};
      req.destroy = () => {};
      req.end = () => {
        const res = new EventEmitter();
        res.statusCode = 200;
        res.setEncoding = () => {};
        cb(res);
        process.nextTick(() => {
          res.emit("data", JSON.stringify({ success: true, text: "hello from 8084" }));
          res.emit("end");
        });
      };
      return req;
    },
  };
  const fs = require("node:fs");
  const os = require("node:os");
  const path = require("node:path");
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "vc-ca-"));
  const caPath = path.join(tmpDir, "ca.pem");
  fs.writeFileSync(caPath, "-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n");
  const prevCa = process.env.DESK_INTERNAL_CA;
  process.env.DESK_INTERNAL_CA = caPath;
  try {
    const got = await postBase64Stt(LOCAL_AITHERVOICE_STT_URL, "UklGRg==", "wav", { httpsImpl: fakeHttps });
    assert.equal(got, "hello from 8084");
    assert.equal(seenOpts.length, 1);
    assert.equal(seenOpts[0].timeout >= 50000, true, "postBase64Stt timeout must remain >= 50000ms");
    assert.notEqual(seenOpts[0].rejectUnauthorized, false, "TLS verification must never be disabled");
    assert.ok(Buffer.isBuffer(seenOpts[0].ca), "internal CA bundle must be wired into HTTPS request options");
  } finally {
    if (prevCa === undefined) delete process.env.DESK_INTERNAL_CA;
    else process.env.DESK_INTERNAL_CA = prevCa;
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
