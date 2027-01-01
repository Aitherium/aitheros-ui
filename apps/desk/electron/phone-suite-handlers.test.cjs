"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const test = require("node:test");

const { ACTIONS, MAX_FILE_BODY, SUITE_ACTIONS } = require("./phone-link.cjs");
const { createSuiteHandlers, DEFAULT_SUITE_URLS } = require("./phone-suite-handlers.cjs");
const { createSecretsClient, MASK } = require("./secrets-client.cjs");

function startStubServer(handler) {
  const calls = [];
  const server = http.createServer((req, res) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      const raw = Buffer.concat(chunks);
      let json;
      try { json = raw.length ? JSON.parse(raw.toString("utf8")) : null; } catch { json = null; }
      const rec = { method: req.method, url: req.url, headers: req.headers, raw, json };
      calls.push(rec);
      handler(rec, res);
    });
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      resolve({
        url: `http://127.0.0.1:${port}`,
        calls,
        close: () => new Promise((r) => server.close(() => r())),
      });
    });
  });
}

async function getDeadUrl() {
  const srv = http.createServer();
  await new Promise((r) => srv.listen(0, "127.0.0.1", r));
  const { port } = srv.address();
  await new Promise((r) => srv.close(() => r()));
  return `http://127.0.0.1:${port}`;
}

test("all 12 Core 6 suite actions exist in ACTIONS, createSuiteHandlers, and main.cjs wiring", () => {
  const handlers = createSuiteHandlers();
  assert.equal(SUITE_ACTIONS.length, 12);
  for (const name of SUITE_ACTIONS) {
    assert.equal(ACTIONS.has(name), true, `${name} missing from ACTIONS`);
    assert.equal(typeof handlers[name], "function", `${name} missing from createSuiteHandlers`);
  }
  assert.deepEqual(Object.keys(handlers).sort(), [...SUITE_ACTIONS].sort());
  const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(mainSrc, /require\("\.\/phone-suite-handlers\.cjs"\)\.createSuiteHandlers\(\)/);
  assert.equal(DEFAULT_SUITE_URLS.aitherone, "http://127.0.0.1:8224");
  assert.equal(DEFAULT_SUITE_URLS.strata, "http://127.0.0.1:9445");
  assert.equal(DEFAULT_SUITE_URLS.nexus, "http://127.0.0.1:8225");
  assert.equal(DEFAULT_SUITE_URLS.artcraft, "http://127.0.0.1:12345");
});

test("each handler proxies to the exact expected loopback path, query, method, and body", async () => {
  const sendJson = (res, status, body) => {
    res.writeHead(status, { "content-type": "application/json" });
    res.end(JSON.stringify(body));
  };

  const aitherone = await startStubServer((rec, res) => {
    if (rec.method === "GET" && rec.url === "/health") return sendJson(res, 200, { ok: true });
    if (rec.method === "GET" && rec.url.startsWith("/api/one/docs")) {
      return sendJson(res, 200, { ok: true, project: "garg", docs: [{ id: "doc_1", title: "Bridge Plan" }] });
    }
    if (rec.method === "POST" && rec.url === "/api/one/docs") {
      return sendJson(res, 201, { ok: true, doc: { id: "doc_2", ...rec.json } });
    }
    if (rec.method === "POST" && rec.url === "/api/artcraft/generate") {
      return sendJson(res, 200, { ok: true, source: "iris-live", asset_id: "img_1" });
    }
    return sendJson(res, 404, { error: "not found" });
  });

  const strata = await startStubServer((rec, res) => {
    if (rec.method === "GET" && rec.url === "/health") return sendJson(res, 200, { ok: true });
    if (rec.method === "GET" && rec.url.startsWith("/api/objects")) {
      return sendJson(res, 200, { ok: true, workspace: "aitherium", objects: [{ key: "plans/a.pdf", name: "a.pdf" }] });
    }
    if (rec.method === "POST" && rec.url.startsWith("/api/upload")) {
      return sendJson(res, 200, { ok: true, path: "/drive/photo.png", msg: "Dropped photo.png" });
    }
    return sendJson(res, 404, { error: "not found" });
  });

  const nexus = await startStubServer((rec, res) => {
    if (rec.method === "GET" && rec.url === "/health") return sendJson(res, 200, { ok: true });
    if (rec.method === "GET" && rec.url.startsWith("/api/search")) {
      return sendJson(res, 200, { ok: true, results: [{ id: "n1", title: "Match" }] });
    }
    if (rec.method === "GET" && rec.url.startsWith("/api/nexus/memories")) {
      return sendJson(res, 200, { ok: true, memories: [{ id: "n0", title: "Latest" }] });
    }
    if (rec.method === "POST" && rec.url === "/api/nexus/ingest") {
      return sendJson(res, 200, { ok: true, memory: { id: "n2", ...rec.json } });
    }
    return sendJson(res, 404, { error: "not found" });
  });

  const artcraft = await startStubServer((rec, res) => {
    if (rec.method === "GET" && rec.url === "/v1/aither/status") {
      return sendJson(res, 200, { ok: true, mode: "sovereign_local", service: "aither-artcraft-bridge" });
    }
    if (rec.method === "GET" && rec.url === "/v1/omni_gen/models/image") {
      return sendJson(res, 200, { models: [{ model: "flux_1_dev" }, { model: "flux_1_schnell" }] });
    }
    if (rec.method === "POST" && rec.url === "/v1/omni_gen/generate/image") {
      return sendJson(res, 200, { success: true, inference_job_token: "job_abc" });
    }
    return sendJson(res, 404, { error: "not found" });
  });

  const relay = await startStubServer((rec, res) => {
    if (rec.method === "GET" && rec.url === "/api/relay/v1/channels") {
      return sendJson(res, 200, { channels: ["#general", "#agents"] });
    }
    if (rec.method === "GET" && rec.url.startsWith("/api/relay/v1/channels/")) {
      return sendJson(res, 200, { messages: [{ nick: "alice", content: "Hi" }] });
    }
    if (rec.method === "POST" && rec.url.startsWith("/api/relay/v1/channels/")) {
      return sendJson(res, 200, { ok: true, posted: rec.json });
    }
    return sendJson(res, 404, { detail: "not found" });
  });

  const secretsClient = createSecretsClient({
    call: async (tool) => {
      if (tool === "list_secrets") return JSON.stringify({ secrets: ["OPENAI_KEY"] });
      if (tool === "workspace_secrets_list") return JSON.stringify({ keys: {} });
      return JSON.stringify([]);
    },
  });

  const handlers = createSuiteHandlers({
    urls: { aitherone: aitherone.url, strata: strata.url, nexus: nexus.url, artcraft: artcraft.url },
    secretsClient,
    relayOpts: { relayUrl: `${relay.url}/api/relay/v1`, token: "relay-tok", nick: "david" },
  });

  try {
    // 1. suite.status
    const st = await handlers["suite.status"]();
    assert.equal(st.ok, true);
    assert.equal(st.services.aitherone.online, true);
    assert.equal(st.services.strata.online, true);
    assert.equal(st.services.nexus.online, true);
    assert.equal(st.services.lockbox.online, true);
    assert.equal(st.services.lockbox.metadata_only, true);
    assert.equal(st.services.relay.online, true);
    assert.equal(st.services.artcraft.online, true);

    // 2. aitherone.docs
    const docs = await handlers["aitherone.docs"]({ project: "garg", q: "bridge" });
    assert.equal(docs.ok, true);
    assert.equal(docs.docs[0].id, "doc_1");
    assert.equal(aitherone.calls.at(-1).url, "/api/one/docs?project=garg&q=bridge");

    // 3. aitherone.create
    const created = await handlers["aitherone.create"]({ title: "Field Note", content_md: "# Hi", project: "garg" });
    assert.equal(created.ok, true);
    assert.equal(aitherone.calls.at(-1).method, "POST");
    assert.equal(aitherone.calls.at(-1).url, "/api/one/docs");
    assert.deepEqual(aitherone.calls.at(-1).json, { title: "Field Note", content_md: "# Hi", project: "garg" });

    // 4. strata.list
    const objs = await handlers["strata.list"]({ q: "plans", workspace: "aitherium" });
    assert.equal(objs.ok, true);
    assert.equal(objs.objects.length, 1);
    assert.equal(strata.calls.at(-1).url, "/api/objects?q=plans&workspace=aitherium");

    // 5. strata.upload (binary via content_b64 + safeFileName sanitization)
    const pngBytes = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a]);
    const up = await handlers["strata.upload"]({
      filename: "../photo.png",
      content_b64: pngBytes.toString("base64"),
      tier: "warm",
    });
    assert.equal(up.ok, true);
    assert.equal(up.bytes, pngBytes.length);
    assert.equal(up.tier, "warm");
    const upCall = strata.calls.at(-1);
    assert.equal(upCall.method, "POST");
    assert.equal(upCall.url, "/api/upload?name=__photo.png&tier=warm");
    assert.deepEqual(upCall.raw, pngBytes);

    // 6a. nexus.search with q -> /api/search?q=...&limit=...
    const ns = await handlers["nexus.search"]({ q: "bridge", limit: 7 });
    assert.equal(ns.ok, true);
    assert.equal(ns.results[0].id, "n1");
    assert.equal(nexus.calls.at(-1).url, "/api/search?q=bridge&limit=7");

    // 6b. nexus.search with empty q -> /api/nexus/memories?limit=...
    const nm = await handlers["nexus.search"]({ q: "", limit: 12 });
    assert.equal(nm.ok, true);
    assert.equal(nm.memories[0].id, "n0");
    assert.equal(nexus.calls.at(-1).url, "/api/nexus/memories?limit=12");

    // 7. nexus.ingest
    const ni = await handlers["nexus.ingest"]({
      title: "Site inspection",
      content: "Pier 4 checked",
      source: "awmobile",
      tier: "L2",
      tags: ["field", "pier4"],
    });
    assert.equal(ni.ok, true);
    assert.equal(nexus.calls.at(-1).method, "POST");
    assert.equal(nexus.calls.at(-1).url, "/api/nexus/ingest");
    assert.deepEqual(nexus.calls.at(-1).json, {
      title: "Site inspection",
      content: "Pier 4 checked",
      source: "awmobile",
      tier: "L2",
      tags: ["field", "pier4"],
    });

    // 9. relay.messages
    const rm = await handlers["relay.messages"]({ channel: "general", limit: 15 });
    assert.equal(rm.ok, true);
    assert.equal(rm.channel, "#general");
    assert.equal(rm.messages.length, 1);
    assert.equal(relay.calls.at(-1).url, "/api/relay/v1/channels/%23general/messages?limit=15");

    // 10. relay.send
    const rs = await handlers["relay.send"]({ channel: "#agents", content: "Status green" });
    assert.equal(rs.ok, true);
    assert.equal(relay.calls.at(-1).method, "POST");
    assert.equal(relay.calls.at(-1).url, "/api/relay/v1/channels/%23agents/messages");
    assert.deepEqual(relay.calls.at(-1).json, { nick: "david", content: "Status green" });

    // 11. artcraft.status
    const as = await handlers["artcraft.status"]();
    assert.equal(as.ok, true);
    assert.equal(as.online, true);
    assert.equal(as.model_count, 2);
    assert.equal(as.status.service, "aither-artcraft-bridge");

    // 12a. artcraft.generate via AitherOne (:8224/api/artcraft/generate)
    const ag1 = await handlers["artcraft.generate"]({ prompt: "steel truss bridge", target: "doc", image_b64: "AAAA" });
    assert.equal(ag1.ok, true);
    assert.equal(ag1.via, "aitherone");
    assert.equal(aitherone.calls.at(-1).url, "/api/artcraft/generate");
    assert.equal(aitherone.calls.at(-1).json.image_b64, "AAAA");

    // 12b. artcraft.generate direct to :12345 bridge when via="bridge"
    const ag2 = await handlers["artcraft.generate"]({ prompt: "sunset render", target: "studio", via: "bridge" });
    assert.equal(ag2.ok, true);
    assert.equal(ag2.via, "artcraft-bridge");
    assert.equal(artcraft.calls.at(-1).url, "/v1/omni_gen/generate/image");
  } finally {
    await Promise.all([aitherone.close(), strata.close(), nexus.close(), artcraft.close(), relay.close()]);
  }
});

test("lockbox.list strips every planted secret value even from leaky clients, hints, and error messages", async () => {
  const PLANTED = [
    "sk-live-PLANTED-MOBILE-0001",
    "ghp_" + "PLANTEDMOBILETOKEN00000000000000",
    "hunter2-PLANTED-MOBILE-PASS",
    "-----BEGIN " + "PRIVATE KEY-----MOBILE-PLANTED",
  ];
  // Simulate a completely broken/leaky client bypassing secrets-client's own sanitizer
  const brokenLeakyClient = {
    list: async () => ({
      at: "2026-12-26T18:00:00Z",
      failed: 1,
      sources: [
        {
          id: "platform",
          label: "Platform vault",
          tool: "list_secrets",
          ok: true,
          entries: [
            {
              name: "OPENAI_API_KEY",
              value: PLANTED[0],
              secret: PLANTED[1],
              plaintext: PLANTED[2],
              hint: `sk-live-PLANTED-MOBILE-0001`,
              description: "Primary key",
              tags: ["ai", { value: PLANTED[3] }],
            },
          ],
        },
        {
          id: "workspace",
          label: "Workspace",
          tool: "workspace_secrets_list",
          ok: false,
          error: `HTTP 500: {"value":"${PLANTED[2]}","token":"${PLANTED[0]}"} ${PLANTED[1]}`,
        },
      ],
    }),
  };

  const handlers = createSuiteHandlers({ secretsClient: brokenLeakyClient });
  const res = await handlers["lockbox.list"]();
  assert.equal(res.ok, true);
  assert.equal(res.metadata_only, true);
  assert.equal(res.entries.length, 1);
  assert.equal(res.entries[0].name, "OPENAI_API_KEY");
  assert.equal(res.entries[0].hint, `${MASK}0001`);
  assert.deepEqual(res.entries[0].tags, ["ai"]);

  const wire = JSON.stringify(res);
  for (const secret of PLANTED) {
    assert.ok(!wire.includes(secret), `planted secret leaked: ${secret.slice(0, 14)}`);
  }
  assert.doesNotMatch(wire, /"(value|secret|plaintext|token)"\s*:/);

  // Query filter only matches metadata
  const filtered = await handlers["lockbox.list"]({ q: "openai" });
  assert.equal(filtered.entries.length, 1);
  const miss = await handlers["lockbox.list"]({ q: "nonexistent" });
  assert.equal(miss.entries.length, 0);
});

test("strata.upload enforces MAX_FILE_BODY and rejects bad filenames", async () => {
  const handlers = createSuiteHandlers({ maxFileBytes: 16 });
  assert.equal((await handlers["strata.upload"]({ filename: "..", content: "ok" })).ok, false);
  assert.equal((await handlers["strata.upload"]({ filename: "CON", content: "ok" })).ok, false);
  assert.equal((await handlers["strata.upload"]({ filename: "a.txt", content: "" })).ok, false);
  const tooBigText = await handlers["strata.upload"]({ filename: "big.txt", content: "x".repeat(17) });
  assert.equal(tooBigText.ok, false);
  assert.equal(tooBigText.status, 413);
  const tooBigB64 = await handlers["strata.upload"]({
    filename: "big.bin",
    content_b64: Buffer.alloc(17, 1).toString("base64"),
  });
  assert.equal(tooBigB64.ok, false);
  assert.equal(tooBigB64.status, 413);
  assert.equal(MAX_FILE_BODY, 24 * 1024 * 1024);
});

test("every handler fails soft when local desktop services are offline (and artcraft.generate falls back to :12345)", async () => {
  const dead = await getDeadUrl();
  const artcraftOnly = await startStubServer((rec, res) => {
    res.writeHead(200, { "content-type": "application/json" });
    res.end(JSON.stringify({ success: true, inference_job_token: "fallback_job_1" }));
  });

  const offlineHandlers = createSuiteHandlers({
    urls: { aitherone: dead, strata: dead, nexus: dead, artcraft: dead },
    secretsClient: { list: async () => { throw new Error("vault offline"); } },
    relayOpts: { relayUrl: `${dead}/api/relay/v1`, token: "", nick: "david" },
    timeoutMs: 500,
    probeTimeoutMs: 500,
    generateTimeoutMs: 500,
  });

  try {
    const st = await offlineHandlers["suite.status"]();
    assert.equal(st.ok, true);
    for (const [k, v] of Object.entries(st.services)) {
      assert.equal(v.online, false, `${k} should report offline`);
    }

    const r1 = await offlineHandlers["aitherone.docs"]();
    assert.equal(r1.ok, false);
    assert.equal(r1.offline, true);
    assert.deepEqual(r1.docs, []);

    const r2 = await offlineHandlers["aitherone.create"]({ title: "Offline Note" });
    assert.equal(r2.ok, false);
    assert.equal(r2.offline, true);

    const r3 = await offlineHandlers["strata.list"]();
    assert.equal(r3.ok, false);
    assert.equal(r3.offline, true);
    assert.deepEqual(r3.objects, []);

    const r4 = await offlineHandlers["strata.upload"]({ filename: "note.txt", content: "hi" });
    assert.equal(r4.ok, false);
    assert.equal(r4.offline, true);

    const r5 = await offlineHandlers["nexus.search"]({ q: "test" });
    assert.equal(r5.ok, false);
    assert.equal(r5.offline, true);
    assert.deepEqual(r5.results, []);

    const r6 = await offlineHandlers["nexus.ingest"]({ title: "T", content: "C" });
    assert.equal(r6.ok, false);
    assert.equal(r6.offline, true);

    const r7 = await offlineHandlers["lockbox.list"]();
    assert.equal(r7.ok, false);
    assert.equal(r7.metadata_only, true);
    assert.deepEqual(r7.entries, []);

    const r8 = await offlineHandlers["relay.messages"]({ channel: "#general" });
    assert.equal(r8.ok, false);
    assert.equal(r8.offline, true);

    const r9 = await offlineHandlers["relay.send"]({ channel: "#general", content: "hello" });
    assert.equal(r9.ok, false);
    assert.equal(r9.offline, true);

    const r10 = await offlineHandlers["artcraft.status"]();
    assert.equal(r10.ok, false);
    assert.equal(r10.online, false);
    assert.equal(r10.offline, true);

    const r11 = await offlineHandlers["artcraft.generate"]({ prompt: "test" });
    assert.equal(r11.ok, false);
    assert.equal(r11.offline, true);

    // Fallback test: AitherOne (:8224) is offline, ArtCraft bridge (:12345) is online -> succeeds via bridge
    const fallbackHandlers = createSuiteHandlers({
      urls: { aitherone: dead, strata: dead, nexus: dead, artcraft: artcraftOnly.url },
      timeoutMs: 500,
      generateTimeoutMs: 1000,
    });
    const fb = await fallbackHandlers["artcraft.generate"]({ prompt: "neon pagoda", target: "studio" });
    assert.equal(fb.ok, true);
    assert.equal(fb.via, "artcraft-bridge");
    assert.equal(fb.inference_job_token, "fallback_job_1");
  } finally {
    await artcraftOnly.close();
  }
});
