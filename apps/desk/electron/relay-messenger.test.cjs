"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const relayMessenger = require("./relay-messenger.cjs");
const businessWindow = require("./business-window.cjs");
const { createBridgeServer } = require("./bridge-server.cjs");

function createMockRelayServer() {
  const state = {
    channels: [
      { name: "#general", topic: "All hands", here: 3 },
      { name: "#company", topic: "Company Room", here: 2 },
      { name: "#agents", topic: "AI Staff", here: 5 },
    ],
    messages: {
      "#general": [{ nick: "alice", content: "Welcome!", is_agent: false }],
    },
    dms: {
      alice: [{ from_nick: "alice", to_nick: "david", content: "Ping on Q4", is_agent: false }],
      vera: [{ from_nick: "vera", to_nick: "david", content: "Proposal ready", is_agent: true }],
    },
    presencePosts: [],
    forumCategories: [
      { id: "general", name: "General", description: "Announcements" },
      { id: "ideas", name: "Ideas", description: "Workflow ideas" },
    ],
    forumThreads: {
      general: [{ id: "t-1", category_id: "general", title: "Launch SOP", author: "alice", replies: 1 }],
    },
    forumPosts: {
      "t-1": [{ id: "p-1", thread_id: "t-1", author: "alice", content: "Stay sovereign.", is_agent: false }],
    },
  };

  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    const p = url.pathname;
    const send = (code, body) => {
      res.writeHead(code, { "content-type": "application/json" });
      res.end(JSON.stringify(body));
    };
    const readBody = () =>
      new Promise((resolve) => {
        const chunks = [];
        req.on("data", (c) => chunks.push(c));
        req.on("end", () => {
          try { resolve(JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}")); } catch { resolve({}); }
        });
      });

    if (req.method === "GET") {
      if (p === "/api/relay/v1/channels") return send(200, { channels: state.channels });
      if (p === "/api/relay/v1/presence") {
        return send(200, {
          users: [
            { nick: "alice", status: "online", is_agent: false },
            { nick: "vera", status: "online", is_agent: true },
          ],
        });
      }
      if (p === "/api/relay/v1/dms/partners") {
        return send(200, {
          partners: [
            { nick: "alice", online: true, is_agent: false, unread: 1 },
            { nick: "vera", online: true, is_agent: true, unread: 2 },
          ],
        });
      }
      const dmMatch = /^\/api\/relay\/v1\/dms\/([^/]+)$/.exec(p);
      if (dmMatch) return send(200, { messages: state.dms[decodeURIComponent(dmMatch[1])] || [] });
      const chMatch = /^\/api\/relay\/v1\/channels\/([^/]+)\/messages$/.exec(p);
      if (chMatch) return send(200, { messages: state.messages[decodeURIComponent(chMatch[1])] || [] });
      if (p === "/api/relay/v1/forum/categories") return send(200, { categories: state.forumCategories });
      const catMatch = /^\/api\/relay\/v1\/forum\/categories\/([^/]+)\/threads$/.exec(p);
      if (catMatch) return send(200, { threads: state.forumThreads[decodeURIComponent(catMatch[1])] || [] });
      const thMatch = /^\/api\/relay\/v1\/forum\/threads\/([^/]+)$/.exec(p);
      if (thMatch) {
        const tid = decodeURIComponent(thMatch[1]);
        return send(200, { thread: { id: tid, title: "Launch SOP" }, posts: state.forumPosts[tid] || [] });
      }
      return send(404, { detail: `not found: ${p}` });
    }

    if (req.method === "POST") {
      readBody().then((body) => {
        if (p === "/api/relay/v1/presence") {
          state.presencePosts.push(body);
          return send(200, { ok: true });
        }
        const chMatch = /^\/api\/relay\/v1\/channels\/([^/]+)\/messages$/.exec(p);
        if (chMatch) {
          const ch = decodeURIComponent(chMatch[1]);
          state.messages[ch] = state.messages[ch] || [];
          state.messages[ch].push(body);
          return send(200, { ok: true, channel: ch });
        }
        if (p === "/api/relay/v1/dms") {
          const target = body.to_nick;
          state.dms[target] = state.dms[target] || [];
          state.dms[target].push({ from_nick: "david", ...body });
          return send(200, { ok: true, to_nick: target });
        }
        if (p === "/api/relay/v1/forum/threads") {
          const tid = `t-${Object.keys(state.forumPosts).length + 1}`;
          state.forumThreads[body.category_id] = state.forumThreads[body.category_id] || [];
          state.forumThreads[body.category_id].push({ id: tid, ...body, replies: 0 });
          state.forumPosts[tid] = [{ id: "p-1", thread_id: tid, author: body.author, content: body.content, is_agent: false }];
          return send(200, { id: tid });
        }
        const replyMatch = /^\/api\/relay\/v1\/forum\/threads\/([^/]+)\/posts$/.exec(p);
        if (replyMatch) {
          const tid = decodeURIComponent(replyMatch[1]);
          state.forumPosts[tid] = state.forumPosts[tid] || [];
          state.forumPosts[tid].push(body);
          return send(200, { ok: true });
        }
        if (p === "/v1/chat") {
          return send(200, { reply: `AitherChat reply: ${body.message}` });
        }
        return send(404, { detail: `not found: ${p}` });
      });
    }
  });

  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({
        server,
        state,
        relayUrl: `http://127.0.0.1:${addr.port}/api/relay/v1`,
        genesisUrl: `http://127.0.0.1:${addr.port}`,
        close: () => new Promise((r) => server.close(() => r())),
      });
    });
  });
}

test("relay-messenger validates channels, nicks, ids, and AIM presence", () => {
  assert.equal(relayMessenger.normalizeChannel("general"), "#general");
  assert.equal(relayMessenger.validateNick("@vera"), "vera");
  assert.equal(relayMessenger.boardForChannel("#awdk-forum"), "awdk");
  assert.throws(() => relayMessenger.normalizeChannel("../bad"));
  assert.throws(() => relayMessenger.validateNick("bob/../../etc"));
  assert.throws(() => relayMessenger.validateId("../evil"));
});

test("relay-messenger supports AIM buddies, channels, human+agent DMs, forums & AitherChat", async () => {
  const mock = await createMockRelayServer();
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aither-desk-relay-"));
  const opts = {
    aitherHome: tmp,
    relayUrl: mock.relayUrl,
    genesisUrl: mock.genesisUrl,
    token: "tok",
    nick: "david",
  };
  try {
    const pres = await relayMessenger.setAimPresence({ status: "away", away_message: "In meeting" }, opts);
    assert.equal(pres.ok, true);
    assert.equal(pres.synced, true);
    assert.equal(relayMessenger.loadAimPresence(opts).away_message, "In meeting");

    const buddies = await relayMessenger.fetchBuddyList(opts);
    assert.equal(buddies.online, true);
    assert.deepEqual(buddies.people.map((p) => p.nick), ["alice"]);
    assert.deepEqual(buddies.agents.map((a) => a.nick), ["vera"]);
    assert.equal(buddies.channels.length, 3);
    assert.equal(buddies.forum_categories.length, 2);

    const sent = await relayMessenger.sendChannelMessage("#general", "Hello team", opts);
    assert.equal(sent.ok, true);
    const msgs = await relayMessenger.fetchChannelMessages("#general", opts);
    assert.equal(msgs.messages.length, 2);

    const dmHuman = await relayMessenger.sendDm("alice", "Approved Q4!", opts);
    assert.equal(dmHuman.ok, true);
    const dmAgent = await relayMessenger.sendDm("vera", "Ship proposal", opts);
    assert.equal(dmAgent.ok, true);
    const veraMsgs = await relayMessenger.fetchDmMessages("vera", opts);
    assert.equal(veraMsgs.messages.at(-1).content, "Ship proposal");

    const created = await relayMessenger.createForumThread(
      { category_id: "general", title: "Local-First Policy", content: "Zero cloud upload." },
      opts,
    );
    assert.equal(created.ok, true);
    const replied = await relayMessenger.replyForumThread("t-1", "Confirmed!", opts);
    assert.equal(replied.ok, true);
    const readTh = await relayMessenger.readForumThread("t-1", opts);
    assert.equal(readTh.posts.length, 2);

    const chat = await relayMessenger.sendAitherChat({ prompt: "Morning brief?" }, opts);
    assert.equal(chat.ok, true);
    assert.match(chat.reply, /Morning brief\?/);
  } finally {
    await mock.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("bridge-server mounts /business/relay/* behind bearer auth and business-window enforces aither://business IPC guard", async () => {
  const mock = await createMockRelayServer();
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aither-desk-bridge-relay-"));
  const relayOpts = {
    relayUrl: mock.relayUrl,
    genesisUrl: mock.genesisUrl,
    token: "relay-tok",
    nick: "david",
  };
  const bridge = createBridgeServer({
    port: 0,
    bridgeToken: "desk-secret-token",
    businessAitherHome: tmp,
    businessRelayOpts: relayOpts,
  });
  const { port } = await bridge.listen();
  const baseUrl = `http://127.0.0.1:${port}`;

  try {
    // Unauthenticated request to /business/relay/buddies MUST fail closed (401)
    const unauth = await fetch(`${baseUrl}/business/relay/buddies`);
    assert.equal(unauth.status, 401);

    // Authenticated GET /business/relay/buddies succeeds
    const authHeaders = { authorization: "Bearer desk-secret-token", "content-type": "application/json" };
    const buddiesRes = await fetch(`${baseUrl}/business/relay/buddies`, { headers: authHeaders });
    assert.equal(buddiesRes.status, 200);
    const buddies = await buddiesRes.json();
    assert.equal(buddies.online, true);
    assert.equal(buddies.agents[0].nick, "vera");

    // Authenticated POST /business/relay/dms sends human->agent DM
    const dmRes = await fetch(`${baseUrl}/business/relay/dms`, {
      method: "POST",
      headers: authHeaders,
      body: JSON.stringify({ partner: "vera", content: "Run morning digest" }),
    });
    assert.equal(dmRes.status, 200);
    assert.equal((await dmRes.json()).ok, true);

    // Authenticated POST /business/relay/aitherchat works
    const chatRes = await fetch(`${baseUrl}/business/relay/aitherchat`, {
      method: "POST",
      headers: authHeaders,
      body: JSON.stringify({ prompt: "Draft SOP" }),
    });
    assert.equal(chatRes.status, 200);
    assert.match((await chatRes.json()).reply, /Draft SOP/);

    // business-window IPC handlers reject non-aither://business origins
    const handlers = businessWindow.businessHandlers({ aitherHome: tmp, relayOpts });
    assert.throws(
      () => handlers["desk:business-relay-buddies"]({ sender: { getURL: () => "https://evil.example/" } }),
      /forbidden/,
    );
    const allowed = await handlers["desk:business-relay-buddies"]({
      sender: { getURL: () => "aither://business/" },
    });
    assert.equal(allowed.online, true);

    // business.html keeps strict CSP and includes Step 5 Messenger/Forums/DMs/AitherChat
    const html = fs.readFileSync(path.join(__dirname, "business.html"), "utf8");
    assert.match(html, /default-src 'none'/);
    assert.match(html, /Messenger · Forums · DMs · AitherChat/);
  } finally {
    await bridge.close();
    await mock.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("UI-08: relay-messenger omits internal { ca } for public relay.aitherium.com and injects it for 127.0.0.1", async () => {
  const EventEmitter = require("node:events");
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "relay-ca-scope-"));
  const caPath = path.join(tmp, "ca-chain.pem");
  fs.writeFileSync(caPath, "FAKE-INTERNAL-CA");
  const prevCa = process.env.DESK_INTERNAL_CA;
  process.env.DESK_INTERNAL_CA = caPath;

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
        cb(res);
        res.emit("data", Buffer.from(JSON.stringify({ ok: true })));
        res.emit("end");
      };
      return req;
    },
  };

  try {
    const pubRes = await relayMessenger.httpJson("GET", "https://relay.aitherium.com/api/relay/v1/channels", {
      httpsImpl: fakeHttps,
    });
    assert.equal(pubRes.ok, true);
    assert.equal(seenOpts[0].hostname, "relay.aitherium.com");
    assert.equal(seenOpts[0].ca, undefined, "public HTTPS relay must NOT override system root CAs with internal CA");

    const localRes = await relayMessenger.httpJson("GET", "https://127.0.0.1:8443/api/relay/v1/channels", {
      httpsImpl: fakeHttps,
    });
    assert.equal(localRes.ok, true);
    assert.equal(seenOpts[1].hostname, "127.0.0.1");
    assert.ok(Buffer.isBuffer(seenOpts[1].ca), "loopback HTTPS endpoint must receive internal { ca }");
    assert.equal(seenOpts[1].ca.toString(), "FAKE-INTERNAL-CA");
  } finally {
    if (prevCa === undefined) delete process.env.DESK_INTERNAL_CA;
    else process.env.DESK_INTERNAL_CA = prevCa;
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
