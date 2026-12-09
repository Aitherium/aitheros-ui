"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const { visionSnapshot, askImage, compareImages } = require("./vision-client.cjs");

test("visionSnapshot reports the hosted service status", async () => {
  const calls = [];
  const snap = await visionSnapshot(async (name, args) => {
    calls.push({ name, args });
    return JSON.stringify({ model: "gemma4", loaded: true });
  });
  assert.equal(snap.ok, true);
  assert.equal(snap.status.model, "gemma4");
  assert.ok(snap.at > 0);
  assert.deepEqual(calls.map((c) => c.name), ["get_vision_status"]);
});

test("a dead transport degrades to an ERROR note, never a throw", async () => {
  const snap = await visionSnapshot(async () => {
    throw new Error("gateway down");
  });
  assert.equal(snap.ok, true);
  assert.match(snap.status.note, /gateway down/);
});

test("askImage forwards the path and question", async () => {
  const calls = [];
  const result = await askImage("C:\\shots\\x.png", "what is this?", async (name, args) => {
    calls.push({ name, args });
    return JSON.stringify({ answer: "a screenshot" });
  });
  assert.equal(result.answer, "a screenshot");
  assert.deepEqual(calls[0], {
    name: "ask_about_image",
    args: { image_path: "C:\\shots\\x.png", question: "what is this?" },
  });
});

test("compareImages forwards both paths", async () => {
  const calls = [];
  const result = await compareImages("a.png", "b.png", async (name, args) => {
    calls.push({ name, args });
    return JSON.stringify({ same: false });
  });
  assert.equal(result.same, false);
  assert.deepEqual(calls[0].args, { image_path1: "a.png", image_path2: "b.png" });
});

test("visionSnapshot reports text-only :10000 as unavailable even when :10001 is healthy", async () => {
  const http = require("node:http");
  let modelVision = false;

  const modelSrv = http.createServer((_req, res) => {
    const body = JSON.stringify(
      modelVision
        ? { status: "ok", model: "current.gguf", vision: true, mmproj: "current-mmproj.gguf" }
        : { status: "ok", model: "current.gguf", vision: false, mmproj: null },
    );
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(body);
  });
  const agentSrv = http.createServer((_req, res) => {
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ status: "healthy", version: "3.8.108" }));
  });

  await new Promise((resolve) => modelSrv.listen(0, "127.0.0.1", resolve));
  await new Promise((resolve) => agentSrv.listen(0, "127.0.0.1", resolve));
  const mPort = modelSrv.address().port;
  const aPort = agentSrv.address().port;

  const saved = {
    AWNIX_MODEL_PORT: process.env.AWNIX_MODEL_PORT,
    AWNIX_AGENT_PORT: process.env.AWNIX_AGENT_PORT,
    AWDESK_GATEWAY_URL: process.env.AWDESK_GATEWAY_URL,
    AWDESK_CLOUD_GATEWAY_URL: process.env.AWDESK_CLOUD_GATEWAY_URL,
  };
  try {
    process.env.AWNIX_MODEL_PORT = String(mPort);
    process.env.AWNIX_AGENT_PORT = String(aPort);
    process.env.AWDESK_GATEWAY_URL = "http://127.0.0.1:1";
    process.env.AWDESK_CLOUD_GATEWAY_URL = "off";

    delete require.cache[require.resolve("./gateway-mcp.cjs")];
    delete require.cache[require.resolve("./vision-client.cjs")];
    const { visionSnapshot: freshVisionSnapshot } = require("./vision-client.cjs");

    const snapTextOnly = await freshVisionSnapshot();
    assert.equal(snapTextOnly.ok, true);
    assert.equal(snapTextOnly.status.status, "unavailable");
    assert.equal(snapTextOnly.status.vision, false);
    assert.match(snapTextOnly.status.error, /text-only/);

    modelVision = true;
    const snapMmproj = await freshVisionSnapshot();
    assert.equal(snapMmproj.ok, true);
    assert.equal(snapMmproj.status.status, "healthy");
    assert.equal(snapMmproj.status.vision, true);
  } finally {
    for (const [k, v] of Object.entries(saved)) {
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
    delete require.cache[require.resolve("./gateway-mcp.cjs")];
    delete require.cache[require.resolve("./vision-client.cjs")];
    await new Promise((resolve) => modelSrv.close(resolve));
    await new Promise((resolve) => agentSrv.close(resolve));
  }
});
