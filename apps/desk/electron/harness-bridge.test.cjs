"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  getHarnessHealth,
  listUnifiedSessions,
  listSwarms,
  spawnSession,
  steerSession,
  interruptSession,
  pollSessionEvents,
  getSessionTail,
  dispatchPrompt,
  resolveDaemonList,
  laneForUrl,
  sessionDaemonMap,
} = require("./harness-bridge.cjs");

function jsonRes(status, data) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => data,
  };
}

function connRefused(msg = "fetch failed") {
  const err = new Error(msg);
  err.cause = { code: "ECONNREFUSED" };
  return err;
}

const noSleep = async () => {};

// ---------------------------------------------------------------------------
// 0. resolveDaemonList & laneForUrl
// ---------------------------------------------------------------------------

test("resolveDaemonList & laneForUrl: deduplicates defaults and maps lanes", () => {
  const prevUrl = process.env.AITHER_HARNESS_URL;
  delete process.env.AITHER_HARNESS_URL;
  try {
    assert.deepEqual(resolveDaemonList(), [
      "http://127.0.0.1:8362",
      "http://127.0.0.1:8363",
    ]);
    assert.deepEqual(resolveDaemonList({ daemon: "http://127.0.0.1:8363/" }), [
      "http://127.0.0.1:8363",
    ]);
    assert.deepEqual(
      resolveDaemonList({ daemons: ["http://127.0.0.1:8363/", "http://127.0.0.1:8362", "http://127.0.0.1:8363"] }),
      ["http://127.0.0.1:8363", "http://127.0.0.1:8362"],
    );
    assert.equal(laneForUrl("http://127.0.0.1:8363"), "win");
    assert.equal(laneForUrl("http://127.0.0.1:8362/"), "wsl");
    assert.equal(laneForUrl("http://127.0.0.1:9000"), "local");
    assert.equal(laneForUrl("http://d"), "local");
  } finally {
    if (prevUrl === undefined) delete process.env.AITHER_HARNESS_URL;
    else process.env.AITHER_HARNESS_URL = prevUrl;
  }
});

// ---------------------------------------------------------------------------
// 1. getHarnessHealth
// ---------------------------------------------------------------------------

test("getHarnessHealth: returns parsed health payload from primary daemon", async () => {
  const seen = [];
  const fetchImpl = async (url, init) => {
    seen.push({ url, method: init.method });
    return jsonRes(200, {
      service: "awdk-harness",
      harnesses_installed: ["awdk", "claude", "codex"],
      sessions: 4,
      swarm_capacity: { active: 1, max: 6 },
      well: true,
      note: "all systems nominal",
    });
  };

  const res = await getHarnessHealth({ daemon: "http://127.0.0.1:8362/", fallbackDaemons: [], fetchImpl });
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, "http://127.0.0.1:8362/health");
  assert.equal(seen[0].method, "GET");
  assert.deepEqual(res, {
    ok: true,
    url: "http://127.0.0.1:8362",
    service: "awdk-harness",
    harnesses_installed: ["awdk", "claude", "codex"],
    sessions: 4,
    swarm_capacity: { active: 1, max: 6 },
    well: true,
    daemons: [
      {
        url: "http://127.0.0.1:8362",
        lane: "wsl",
        ok: true,
        service: "awdk-harness",
        sessions: 4,
        harnesses_installed: ["awdk", "claude", "codex"],
        node_link: null,
        note: "all systems nominal",
      },
    ],
    note: "all systems nominal",
  });
});

test("getHarnessHealth: merges dual daemons (:8362 0 sessions + :8363 2 sessions)", async () => {
  const probed = [];
  const fetchImpl = async (url) => {
    probed.push(url);
    if (url === "http://127.0.0.1:8362/health") {
      return jsonRes(200, {
        service: "awsh-wsl",
        harnesses_installed: ["awdk", "claude"],
        sessions: 0,
        swarm_capacity: 2,
        well: true,
        node_link: { connected: false },
      });
    }
    if (url === "http://127.0.0.1:8363/health") {
      return jsonRes(200, {
        service: "awsh-win",
        harnesses_installed: ["claude", "codex", "gemini"],
        sessions: 2,
        swarm_capacity: 8,
        well: true,
        node_link: { connected: true, node: "win-rc" },
        note: "windows rc nominal",
      });
    }
    return jsonRes(404, { detail: "not found" });
  };

  const res = await getHarnessHealth({ daemon: "http://127.0.0.1:8362", fetchImpl });
  assert.deepEqual(probed.sort(), [
    "http://127.0.0.1:8362/health",
    "http://127.0.0.1:8363/health",
  ]);
  assert.equal(res.ok, true);
  assert.equal(res.url, "http://127.0.0.1:8363");
  assert.equal(res.service, "awsh-win");
  assert.equal(res.sessions, 2);
  assert.deepEqual(res.harnesses_installed, ["awdk", "claude", "codex", "gemini"]);
  assert.equal(res.swarm_capacity, 8);
  assert.equal(res.well, true);
  assert.equal(res.note, "windows rc nominal");
  assert.equal(res.daemons.length, 2);
  assert.deepEqual(
    res.daemons.map((d) => ({ url: d.url, lane: d.lane, ok: d.ok, sessions: d.sessions })),
    [
      { url: "http://127.0.0.1:8362", lane: "wsl", ok: true, sessions: 0 },
      { url: "http://127.0.0.1:8363", lane: "win", ok: true, sessions: 2 },
    ],
  );
});

test("getHarnessHealth: falls back to :8363 when primary :8362 is unreachable", async () => {
  const probed = [];
  const fetchImpl = async (url) => {
    probed.push(url);
    if (url.startsWith("http://127.0.0.1:8362")) throw connRefused("primary offline");
    if (url === "http://127.0.0.1:8363/health") {
      return jsonRes(200, {
        service: "awdk-rc",
        harnesses_installed: ["awdk"],
        sessions: 2,
        swarm_capacity: 4,
        well: true,
      });
    }
    return jsonRes(404, { detail: "not found" });
  };

  const res = await getHarnessHealth({ daemon: "http://127.0.0.1:8362", fetchImpl });
  assert.deepEqual(probed, [
    "http://127.0.0.1:8362/health",
    "http://127.0.0.1:8363/health",
  ]);
  assert.equal(res.ok, true);
  assert.equal(res.url, "http://127.0.0.1:8363");
  assert.equal(res.service, "awdk-rc");
  assert.deepEqual(res.harnesses_installed, ["awdk"]);
  assert.equal(res.sessions, 2);
  assert.equal(res.swarm_capacity, 4);
  assert.equal(res.well, true);
  assert.match(res.note, /healthy/);
});

test("getHarnessHealth: returns fail-closed state when primary and fallbacks fail", async () => {
  const probed = [];
  const fetchImpl = async (url) => {
    probed.push(url);
    throw connRefused("offline");
  };

  const res = await getHarnessHealth({
    daemon: "http://127.0.0.1:8362",
    fallbackDaemons: ["http://127.0.0.1:8363", "http://127.0.0.1:8362"],
    fetchImpl,
  });
  assert.deepEqual(probed, [
    "http://127.0.0.1:8362/health",
    "http://127.0.0.1:8363/health",
  ]);
  assert.equal(res.ok, false);
  assert.equal(res.url, "http://127.0.0.1:8362");
  assert.equal(res.service, null);
  assert.deepEqual(res.harnesses_installed, []);
  assert.equal(res.sessions, null);
  assert.equal(res.swarm_capacity, null);
  assert.equal(res.well, null);
  assert.match(res.note, /daemon unreachable \(ECONNREFUSED\)/);
});

test("getHarnessHealth: handles AbortError timeout without throwing", async () => {
  const fetchImpl = async (_url, { signal }) =>
    new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => {
        const e = new Error("aborted");
        e.name = "AbortError";
        reject(e);
      });
    });

  const res = await getHarnessHealth({
    daemon: "http://127.0.0.1:8362",
    fallbackDaemons: [],
    fetchImpl,
    timeoutMs: 25,
  });
  assert.equal(res.ok, false);
  assert.match(res.note, /did not answer within/);
});

// ---------------------------------------------------------------------------
// 2. listUnifiedSessions
// ---------------------------------------------------------------------------

test("listUnifiedSessions: queries /sessions/unified and lifts actions", async () => {
  const prevToken = process.env.AITHER_HARNESS_TOKEN;
  process.env.AITHER_HARNESS_TOKEN = "test-unified-token";
  try {
    const fetchImpl = async (url, init) => {
      assert.match(url, /\/sessions\/unified$/);
      assert.equal(init.headers.Authorization, "Bearer test-unified-token");
      if (url.startsWith("http://127.0.0.1:8363")) {
        return jsonRes(200, { sessions: [] });
      }
      return jsonRes(200, {
        sessions: [
          {
            id: "sess-a",
            harness: "awdk",
            status: "working",
            title: "build bridge",
            actions: { message: true, interrupt: true, focus: false, input: false, why_not: { focus: "headless" } },
          },
        ],
      });
    };
    const res = await listUnifiedSessions({ daemon: "http://127.0.0.1:8362", fetchImpl });
    assert.equal(res.ok, true);
    assert.equal(res.sessions.length, 1);
    assert.equal(res.sessions[0].id, "sess-a");
    assert.equal(res.sessions[0].actions.message, true);
    assert.equal(res.sessions[0].actions.focus, false);
    assert.equal(res.sessions[0].why_not.focus, "headless");
    assert.equal(res.sessions[0].daemon_url, "http://127.0.0.1:8362");
    assert.equal(res.sessions[0].lane, "wsl");
  } finally {
    if (prevToken === undefined) delete process.env.AITHER_HARNESS_TOKEN;
    else process.env.AITHER_HARNESS_TOKEN = prevToken;
  }
});

test("listUnifiedSessions: merges dual daemons, tags lane/daemon_url, deduplicates by richer owner, and populates sessionDaemonMap", async () => {
  sessionDaemonMap.clear();
  const fetchImpl = async (url) => {
    if (url === "http://127.0.0.1:8362/sessions/unified") {
      return jsonRes(200, {
        sessions: [
          {
            id: "win-1",
            harness: "claude",
            status: "idle",
            source: "discovered",
            actions: { message: false, interrupt: false, focus: false, input: false },
          },
        ],
      });
    }
    if (url === "http://127.0.0.1:8363/sessions/unified") {
      return jsonRes(200, {
        sessions: [
          {
            id: "win-1",
            harness: "claude",
            status: "working",
            owned: true,
            title: "Win RC session 1",
            actions: { message: true, interrupt: true, focus: true, input: false },
          },
          {
            id: "win-2",
            harness: "codex",
            status: "waiting-input",
            title: "Win RC session 2",
            actions: { message: true, interrupt: true, focus: false, input: true },
          },
        ],
      });
    }
    return jsonRes(404, { detail: "unexpected" });
  };

  const res = await listUnifiedSessions({
    daemon: "http://127.0.0.1:8362",
    token: "dual-tok",
    fetchImpl,
  });
  assert.equal(res.ok, true);
  assert.equal(res.sessions.length, 2);

  const byId = new Map(res.sessions.map((s) => [s.id, s]));
  assert.equal(byId.get("win-1").daemon_url, "http://127.0.0.1:8363");
  assert.equal(byId.get("win-1").lane, "win");
  assert.equal(byId.get("win-1").status, "working");
  assert.equal(byId.get("win-1").actions.message, true);
  assert.equal(byId.get("win-2").daemon_url, "http://127.0.0.1:8363");
  assert.equal(byId.get("win-2").lane, "win");
  assert.equal(sessionDaemonMap.get("win-1"), "http://127.0.0.1:8363");
  assert.equal(sessionDaemonMap.get("win-2"), "http://127.0.0.1:8363");
});

// ---------------------------------------------------------------------------
// 3. listSwarms
// ---------------------------------------------------------------------------

test("listSwarms: queries GET /swarms with Bearer token and tags daemon_url & lane", async () => {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, init });
    return jsonRes(200, { swarms: [{ id: "sw-1", state: "running" }, { id: "sw-2", state: "done" }] });
  };

  const res = await listSwarms({
    daemon: "http://127.0.0.1:8362",
    fallbackDaemons: [],
    token: "tok-1",
    fetchImpl,
  });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://127.0.0.1:8362/swarms");
  assert.equal(calls[0].init.headers.Authorization, "Bearer tok-1");
  assert.equal(res.ok, true);
  assert.equal(res.swarms.length, 2);
  assert.equal(res.swarms[0].daemon_url, "http://127.0.0.1:8362");
  assert.equal(res.swarms[0].lane, "wsl");
  assert.equal(res.note, "2 swarm(s)");
});

test("listSwarms: fans out across dual daemons and merges swarms", async () => {
  const fetchImpl = async (url) => {
    if (url === "http://127.0.0.1:8362/swarms") {
      return jsonRes(200, { swarms: [{ id: "sw-wsl", state: "idle" }] });
    }
    if (url === "http://127.0.0.1:8363/swarms") {
      return jsonRes(200, { swarms: [{ id: "sw-win", state: "running" }] });
    }
    return jsonRes(404, {});
  };

  const res = await listSwarms({ daemon: "http://127.0.0.1:8362", token: "tok-2", fetchImpl });
  assert.equal(res.ok, true);
  assert.equal(res.swarms.length, 2);
  assert.deepEqual(
    res.swarms.map((s) => ({ id: s.id, daemon_url: s.daemon_url, lane: s.lane })),
    [
      { id: "sw-wsl", daemon_url: "http://127.0.0.1:8362", lane: "wsl" },
      { id: "sw-win", daemon_url: "http://127.0.0.1:8363", lane: "win" },
    ],
  );
});

test("listSwarms: fails closed on missing token, 401, and network error", async () => {
  const noTok = await listSwarms({
    token: "",
    fetchImpl: async () => { throw new Error("must not call fetch"); },
  });
  assert.equal(noTok.ok, false);
  assert.deepEqual(noTok.swarms, []);
  assert.match(noTok.note, /harness_token/);

  const unauth = await listSwarms({
    daemon: "http://d",
    token: "bad",
    fetchImpl: async () => jsonRes(401, { detail: "invalid token" }),
  });
  assert.equal(unauth.ok, false);
  assert.match(unauth.note, /refused the token \(401\)/);

  const down = await listSwarms({
    daemon: "http://d",
    token: "ok",
    fetchImpl: async () => { throw connRefused(); },
  });
  assert.equal(down.ok, false);
  assert.match(down.note, /daemon unreachable/);
});

// ---------------------------------------------------------------------------
// 4. spawnSession
// ---------------------------------------------------------------------------

test("spawnSession: creates session and submits prompt when non-empty", async () => {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, method: init.method, headers: init.headers, body: init.body ? JSON.parse(init.body) : null });
    if (url.endsWith("/sessions")) {
      return jsonRes(200, { id: "sess-42", harness: "awdk", agent: "atlas" });
    }
    if (url.endsWith("/sessions/sess-42/submit")) {
      return jsonRes(200, { ok: true, turn: 1 });
    }
    return jsonRes(404, { detail: "unexpected" });
  };

  const res = await spawnSession({
    harness: "awdk",
    agent: "atlas",
    skill: "gauntlet",
    prompt: "verify build",
    cwd: "D:/aitheros-ui",
    title: "Bridge QA",
    modelProfile: "fusion-auto",
    daemon: "http://127.0.0.1:8362",
    token: "sec",
    fetchImpl,
  });

  assert.equal(res.ok, true);
  assert.equal(res.sessionId, "sess-42");
  assert.equal(res.session.agent, "atlas");
  assert.equal(res.submitted, true);
  assert.equal(res.error, null);

  assert.equal(calls.length, 2);
  assert.equal(calls[0].method, "POST");
  assert.equal(calls[0].url, "http://127.0.0.1:8362/sessions");
  assert.equal(calls[0].headers.Authorization, "Bearer sec");
  assert.deepEqual(calls[0].body, {
    harness: "awdk",
    owner: "desk",
    agent: "atlas",
    skill: "gauntlet",
    skill_arguments: "verify build",
    cwd: "D:/aitheros-ui",
    title: "Bridge QA",
    model_profile: "fusion-auto",
  });
  assert.equal(calls[1].url, "http://127.0.0.1:8362/sessions/sess-42/submit");
  assert.deepEqual(calls[1].body, { text: "verify build", submit: true });
});

test("spawnSession: skips /submit when prompt is empty", async () => {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, method: init.method });
    return jsonRes(200, { id: "sess-empty" });
  };

  const res = await spawnSession({
    daemon: "http://d",
    token: "sec",
    prompt: "   ",
    fetchImpl,
  });

  assert.equal(res.ok, true);
  assert.equal(res.sessionId, "sess-empty");
  assert.equal(res.submitted, false);
  assert.equal(res.error, null);
  assert.equal(calls.length, 1);
});

test("spawnSession: reports submit failure while preserving created sessionId", async () => {
  const fetchImpl = async (url) => {
    if (url.endsWith("/sessions")) return jsonRes(200, { id: "sess-99" });
    return jsonRes(409, { detail: "session busy" });
  };

  const res = await spawnSession({
    daemon: "http://d",
    token: "sec",
    prompt: "hello",
    fetchImpl,
  });
  assert.equal(res.ok, false);
  assert.equal(res.sessionId, "sess-99");
  assert.equal(res.submitted, false);
  assert.match(res.error, /refused the turn \(409\): session busy/);
});

test("spawnSession: fails closed on missing token or daemon 400", async () => {
  const noTok = await spawnSession({ token: "", fetchImpl: async () => { throw new Error("nope"); } });
  assert.equal(noTok.ok, false);
  assert.match(noTok.error, /harness_token/);

  const badReq = await spawnSession({
    daemon: "http://d",
    token: "sec",
    agent: "unknown",
    fetchImpl: async () => jsonRes(400, { detail: "unknown agent" }),
  });
  assert.equal(badReq.ok, false);
  assert.equal(badReq.sessionId, null);
  assert.match(badReq.error, /refused the session \(400\): unknown agent/);
});

// ---------------------------------------------------------------------------
// 5. steerSession
// ---------------------------------------------------------------------------

test("steerSession: posts text and submit flag to /sessions/:id/submit", async () => {
  let captured = null;
  const fetchImpl = async (url, init) => {
    captured = { url, method: init.method, headers: init.headers, body: JSON.parse(init.body) };
    return jsonRes(200, { ok: true });
  };

  const res = await steerSession("sess-7", "focus on tests", {
    submit: false,
    daemon: "http://d",
    token: "t7",
    fetchImpl,
  });
  assert.deepEqual(res, { ok: true, sessionId: "sess-7", error: null });
  assert.equal(captured.url, "http://d/sessions/sess-7/submit");
  assert.equal(captured.method, "POST");
  assert.equal(captured.headers.Authorization, "Bearer t7");
  assert.deepEqual(captured.body, { text: "focus on tests", submit: false });
});

test("steerSession: validates inputs and fails closed on HTTP/network errors", async () => {
  const noId = await steerSession("", "hi", { token: "t", fetchImpl: async () => jsonRes(200, {}) });
  assert.equal(noId.ok, false);
  assert.match(noId.error, /sessionId is required/);

  const noText = await steerSession("sess-7", "", { token: "t", fetchImpl: async () => jsonRes(200, {}) });
  assert.equal(noText.ok, false);
  assert.match(noText.error, /text is required/);

  const refused = await steerSession("sess-7", "go", {
    daemon: "http://d",
    token: "t",
    fetchImpl: async () => jsonRes(404, { detail: "no such session" }),
  });
  assert.equal(refused.ok, false);
  assert.match(refused.error, /refused steer \(404\): no such session/);
});

// ---------------------------------------------------------------------------
// 6. interruptSession
// ---------------------------------------------------------------------------

test("interruptSession: posts to /sessions/:id/interrupt with Bearer token", async () => {
  let captured = null;
  const fetchImpl = async (url, init) => {
    captured = { url, method: init.method, headers: init.headers };
    return jsonRes(200, { ok: true });
  };

  const res = await interruptSession("sess-8", { daemon: "http://d", token: "t8", fetchImpl });
  assert.deepEqual(res, { ok: true, sessionId: "sess-8", error: null });
  assert.equal(captured.url, "http://d/sessions/sess-8/interrupt");
  assert.equal(captured.method, "POST");
  assert.equal(captured.headers.Authorization, "Bearer t8");
});

test("interruptSession: fails closed on missing id, missing token, and unreachable daemon", async () => {
  const noId = await interruptSession("", { token: "t", fetchImpl: async () => jsonRes(200, {}) });
  assert.equal(noId.ok, false);
  assert.match(noId.error, /sessionId is required/);

  const noTok = await interruptSession("sess-8", { token: "", fetchImpl: async () => jsonRes(200, {}) });
  assert.equal(noTok.ok, false);
  assert.match(noTok.error, /harness_token/);

  const down = await interruptSession("sess-8", {
    daemon: "http://d",
    token: "t",
    fetchImpl: async () => { throw connRefused(); },
  });
  assert.equal(down.ok, false);
  assert.match(down.error, /daemon unreachable/);
});

test("steerSession & interruptSession: auto-route to :8363 via sessionDaemonMap and allow explicit opts.daemon override", async () => {
  sessionDaemonMap.clear();
  // Seed sessionDaemonMap via listUnifiedSessions
  await listUnifiedSessions({
    daemon: "http://127.0.0.1:8362",
    token: "tok",
    fetchImpl: async (url) => {
      if (url.startsWith("http://127.0.0.1:8363")) {
        return jsonRes(200, { sessions: [{ id: "win-routed-1", status: "working" }] });
      }
      return jsonRes(200, { sessions: [] });
    },
  });

  const routedUrls = [];
  const fetchImpl = async (url) => {
    routedUrls.push(url);
    return jsonRes(200, { ok: true });
  };

  const steerRes = await steerSession("win-routed-1", "continue", { token: "tok", fetchImpl });
  assert.equal(steerRes.ok, true);
  assert.equal(routedUrls[0], "http://127.0.0.1:8363/sessions/win-routed-1/submit");

  const intRes = await interruptSession("win-routed-1", { token: "tok", fetchImpl });
  assert.equal(intRes.ok, true);
  assert.equal(routedUrls[1], "http://127.0.0.1:8363/sessions/win-routed-1/interrupt");

  // Explicit opts.daemon overrides sessionDaemonMap
  const overrideRes = await steerSession("win-routed-1", "override", {
    daemon: "http://127.0.0.1:8362",
    token: "tok",
    fetchImpl,
  });
  assert.equal(overrideRes.ok, true);
  assert.equal(routedUrls[2], "http://127.0.0.1:8362/sessions/win-routed-1/submit");
});

// ---------------------------------------------------------------------------
// 6b. pollSessionEvents
// ---------------------------------------------------------------------------

test("pollSessionEvents: returns incremental events, advances cursor, and routes via sessionDaemonMap", async () => {
  sessionDaemonMap.set("win-ev-1", "http://127.0.0.1:8363");
  const seen = [];
  const fetchImpl = async (url, init) => {
    seen.push({ url, method: init.method, auth: init.headers.Authorization });
    if (url.endsWith("since=0")) {
      return jsonRes(200, {
        state: "running",
        events: [
          { seq: 1, kind: "text.delta", text: "Hello " },
          { seq: 2, kind: "text.delta", text: "world" },
        ],
      });
    }
    if (url.endsWith("since=2")) {
      return jsonRes(200, {
        state: "idle",
        cursor: 5,
        events: [{ seq: 3, kind: "turn.completed" }],
      });
    }
    return jsonRes(404, { detail: "unexpected" });
  };

  const first = await pollSessionEvents("win-ev-1", { since: 0, token: "ev-tok", fetchImpl });
  assert.equal(first.ok, true);
  assert.equal(first.sessionId, "win-ev-1");
  assert.equal(first.daemon_url, "http://127.0.0.1:8363");
  assert.equal(first.state, "running");
  assert.equal(first.cursor, 2);
  assert.equal(first.events.length, 2);
  assert.equal(first.error, null);
  assert.equal(seen[0].url, "http://127.0.0.1:8363/sessions/win-ev-1/events?since=0");
  assert.equal(seen[0].method, "GET");
  assert.equal(seen[0].auth, "Bearer ev-tok");

  const second = await pollSessionEvents("win-ev-1", { since: first.cursor, token: "ev-tok", fetchImpl });
  assert.equal(second.ok, true);
  assert.equal(second.state, "idle");
  assert.equal(second.cursor, 5);
  assert.equal(second.events.length, 1);
  assert.equal(seen[1].url, "http://127.0.0.1:8363/sessions/win-ev-1/events?since=2");
});

test("pollSessionEvents: fails closed on missing id, missing token, HTTP error, and network error", async () => {
  const noId = await pollSessionEvents("", { token: "t", fetchImpl: async () => jsonRes(200, {}) });
  assert.equal(noId.ok, false);
  assert.equal(noId.sessionId, null);
  assert.deepEqual(noId.events, []);
  assert.match(noId.error, /sessionId is required/);

  const noTok = await pollSessionEvents("sess-e", { token: "", fetchImpl: async () => jsonRes(200, {}) });
  assert.equal(noTok.ok, false);
  assert.match(noTok.error, /harness_token/);

  const httpErr = await pollSessionEvents("sess-e", {
    since: 4,
    daemon: "http://127.0.0.1:8363",
    token: "t",
    fetchImpl: async () => jsonRes(404, { detail: "session gone" }),
  });
  assert.equal(httpErr.ok, false);
  assert.equal(httpErr.daemon_url, "http://127.0.0.1:8363");
  assert.equal(httpErr.cursor, 4);
  assert.deepEqual(httpErr.events, []);
  assert.match(httpErr.error, /refused events \(404\): session gone/);

  const netErr = await pollSessionEvents("sess-e", {
    since: 7,
    daemon: "http://127.0.0.1:8363",
    token: "t",
    fetchImpl: async () => { throw connRefused("rc down"); },
  });
  assert.equal(netErr.ok, false);
  assert.equal(netErr.cursor, 7);
  assert.deepEqual(netErr.events, []);
  assert.match(netErr.error, /daemon unreachable/);
});

// ---------------------------------------------------------------------------
// 7. getSessionTail
// ---------------------------------------------------------------------------

test("getSessionTail: tails a real transcript file and fails closed on missing path", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "harness-bridge-test-"));
  const file = path.join(tmpDir, "transcript.jsonl");
  try {
    fs.writeFileSync(file, '{"i":1}\n{"i":2}\n{"i":3}\n', "utf8");
    const res = getSessionTail(file, { maxLines: 2 });
    assert.equal(res.ok, true);
    assert.deepEqual(res.lines, ['{"i":2}', '{"i":3}']);
    assert.equal(res.truncated, true);

    const missing = getSessionTail("");
    assert.equal(missing.ok, false);
    assert.deepEqual(missing.lines, []);
    assert.match(missing.note, /no transcript_path/);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

// ---------------------------------------------------------------------------
// 8. dispatchPrompt
// ---------------------------------------------------------------------------

test("dispatchPrompt: returns routed='none' for plain prompts without forceHarness", async () => {
  let called = false;
  const res = await dispatchPrompt("email alice@example.com about /tmp", {
    fetchImpl: async () => { called = true; return jsonRes(200, {}); },
    token: "t",
  });
  assert.equal(called, false);
  assert.deepEqual(res, { ok: false, routed: "none", reason: "no-harness-address" });
});

test("dispatchPrompt: routes @agent and /skill prompts through runHarnessCommand", async () => {
  const fetchImpl = async (url) => {
    if (url.endsWith("/sessions")) return jsonRes(200, { id: "sess-dispatch-1" });
    if (url.endsWith("/submit")) return jsonRes(200, { ok: true });
    if (url.includes("/events?since=")) {
      return jsonRes(200, {
        state: "running",
        events: [
          { seq: 1, kind: "text.delta", text: "Dispatched OK." },
          { seq: 2, kind: "turn.completed" },
        ],
      });
    }
    return jsonRes(404, { detail: "unexpected" });
  };

  const byAgent = await dispatchPrompt("@atlas check fleet status", {
    daemon: "http://d",
    token: "t",
    fetchImpl,
    sleep: noSleep,
  });
  assert.equal(byAgent.ok, true);
  assert.equal(byAgent.routed, "harness");
  assert.equal(byAgent.reply, "Dispatched OK.");
  assert.equal(byAgent.session, "sess-dispatch-1");
  assert.deepEqual(byAgent.verdict, { ok: true, error: null });

  const bySkill = await dispatchPrompt("/skill gauntlet run smoke", {
    daemon: "http://d",
    token: "t",
    fetchImpl,
    sleep: noSleep,
  });
  assert.equal(bySkill.ok, true);
  assert.equal(bySkill.routed, "harness");
  assert.equal(bySkill.reply, "Dispatched OK.");
});

test("dispatchPrompt: routes plain prompts when opts.forceHarness is true", async () => {
  const fetchImpl = async (url) => {
    if (url.endsWith("/sessions")) return jsonRes(200, { id: "sess-force-1" });
    if (url.endsWith("/submit")) return jsonRes(200, { ok: true });
    if (url.includes("/events?since=")) {
      return jsonRes(200, {
        state: "running",
        events: [
          { seq: 1, kind: "text.delta", text: "Forced run complete." },
          { seq: 2, kind: "turn.completed" },
        ],
      });
    }
    return jsonRes(404, { detail: "unexpected" });
  };

  const res = await dispatchPrompt("summarize recent commits", {
    forceHarness: true,
    daemon: "http://d",
    token: "t",
    fetchImpl,
    sleep: noSleep,
  });
  assert.equal(res.ok, true);
  assert.equal(res.routed, "harness");
  assert.equal(res.reply, "Forced run complete.");
  assert.equal(res.session, "sess-force-1");
  assert.deepEqual(res.verdict, { ok: true, error: null });
});
