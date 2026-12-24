"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { createSseParser, createTerminalClient, validId, HARNESS_ORDER } = require("./terminal-client.cjs");

function fakeFetch(routes) {
  const calls = [];
  const impl = async (url, init = {}) => {
    const u = new URL(url);
    const key = `${init.method || "GET"} ${u.pathname}`;
    calls.push({ key, body: init.body ? JSON.parse(init.body) : undefined, headers: init.headers });
    const r = routes[key];
    if (!r) return { ok: false, status: 404, json: async () => ({ detail: "nope" }) };
    return { ok: (r.status || 200) < 400, status: r.status || 200, json: async () => r.body };
  };
  return { impl, calls };
}

test("SSE parser: events across chunk boundaries, keepalives skipped", () => {
  const feed = createSseParser();
  assert.deepEqual(feed(": keepalive\n\nevent: text.delta\ndata: {\"seq\":3"), []);
  assert.deepEqual(feed(",\"text\":\"hi\"}\n\n"), [{ event: "text.delta", data: "{\"seq\":3,\"text\":\"hi\"}" }]);
  assert.deepEqual(feed("event: x\r\ndata: a\r\ndata: b\r\n\r\n"), [{ event: "x", data: "a\nb" }]);
});

test("the bearer goes to the daemon on every call and never into a result", async () => {
  const { impl, calls } = fakeFetch({ "GET /sessions": { body: { sessions: [{ id: "abc123", harness: "terminal", state: "ready" }] } } });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "SECRET" });
  const r = await c.list();
  assert.equal(r.ok, true);
  assert.equal(calls[0].headers.authorization, "Bearer SECRET");
  assert.doesNotMatch(JSON.stringify(r), /SECRET/);
  assert.equal(r.sessions[0].label, "Shell");
});

test("only terminal harnesses start; ids are validated before any request", async () => {
  const { impl, calls } = fakeFetch({ "POST /sessions": { body: { id: "s1", harness: "claude", state: "ready" } },
    "POST /sessions/s1/resize": { body: { resized: true } } });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  assert.equal((await c.create({ harness: "group" })).ok, false);
  const made = await c.create({ harness: "claude", cwd: "C:\\x", rows: 40, cols: 120 });
  assert.equal(made.ok, true);
  assert.deepEqual(calls.map((x) => x.key), ["POST /sessions", "POST /sessions/s1/resize"]);
  assert.deepEqual(calls[1].body, { rows: 40, cols: 120 });
  for (const bad of ["../x", "a/b", "", "x".repeat(200)]) {
    assert.equal(validId(bad), false);
    assert.equal((await c.input(bad, "ls")).ok, false);
  }
  assert.equal(calls.length, 2, "a bad id never reaches the daemon");
});

test("keystrokes are sent raw (no implied Enter); daemon errors come back as text", async () => {
  const { impl, calls } = fakeFetch({ "POST /sessions/s1/input": { status: 409, body: { detail: "session exited cannot accept input" } } });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  const r = await c.input("s1", "\u0003");
  assert.deepEqual(calls[0].body, { text: "\u0003", submit: false });
  assert.equal(r.ok, false);
  assert.match(r.error, /cannot accept input/);
});

test("harnesses: only what the daemon has installed, in menu order", async () => {
  const { impl } = fakeFetch({ "GET /health": { body: { harnesses_installed: ["gemini", "terminal", "group", "claude"] } } });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  const r = await c.harnesses();
  assert.deepEqual(r.harnesses.map((h) => h.id), ["terminal", "claude", "gemini"]);
  assert.ok(HARNESS_ORDER.every((h) => h !== "group"));
});

test("a dead daemon is an answer, not a throw", async () => {
  const c = createTerminalClient({ fetchImpl: async () => { throw new Error("ECONNREFUSED"); }, base: "http://d", token: "t" });
  const r = await c.list();
  assert.equal(r.ok, false);
  assert.match(r.error, /did not answer/);
});

test("external: only DISCOVERED Claude Code tabs, never a daemon's own or another harness", async () => {
  const { impl } = fakeFetch({ "GET /sessions/unified": { body: { sessions: [
    { id: "ext-1", origin: "discovered", harness: "claude", name: "repo dev 10:01", cwd: "C:\r", status: "idle", last_activity_at: 5 },
    { id: "own-1", origin: "daemon", harness: "claude", title: "mine" },
    { id: "ext-g", origin: "discovered", harness: "gemini" },
    { id: "bad id!", origin: "discovered", harness: "claude" },
  ] } } });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  const r = await c.external();
  assert.equal(r.ok, true);
  assert.deepEqual(r.sessions, [{ id: "ext-1", label: "repo dev 10:01", cwd: "C:\r", status: "idle", lastActivityAt: 5 }]);
});

test("unified: one directory split by origin -- daemon attaches, discovered resumes", async () => {
  const { impl } = fakeFetch({ "GET /sessions/unified": { body: { sessions: [
    // The exact wire shape of adk daemon._unified_row: last_activity_at, no created_at.
    { id: "d-1", origin: "daemon", harness: "terminal", name: "shell", status: "idle", last_activity_at: 7, cwd: "C:\\w" },
    { id: "ext-1", origin: "discovered", harness: "claude", name: "repo dev 10:01", cwd: "C:\\r", status: "idle", last_activity_at: 5 },
    { id: "bad id!", origin: "daemon", harness: "terminal", title: "nope" },
  ] } } });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  const r = await c.unified();
  assert.equal(r.ok, true);
  assert.deepEqual(r.sessions.map((s) => s.id), ["d-1"]);
  assert.equal(r.sessions[0].label, "shell");
  // Read from the field the endpoint actually sends (a dead created_at left every
  // daemon row at 0 and the picker unordered).
  assert.equal(r.sessions[0].lastActivityAt, 7);
  assert.equal("createdAt" in r.sessions[0], false, "a unified row never carries created_at");
  assert.deepEqual(r.external, [{ id: "ext-1", label: "repo dev 10:01", cwd: "C:\\r", status: "idle", lastActivityAt: 5 }]);
});

test("resume: a claude-tty pty session carrying the old id, sized like a new tab", async () => {
  const { impl, calls } = fakeFetch({
    "POST /sessions": { body: { id: "new1", harness: "claude-tty", state: "ready" } },
    "POST /sessions/new1/resize": { body: {} },
  });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  const r = await c.resume("ext-1", { cwd: "C:\r" });
  assert.equal(r.ok, true);
  assert.equal(r.session.id, "new1");
  assert.deepEqual(calls[0].body, { harness: "claude-tty", resume_session_id: "ext-1", cwd: "C:\r", title: "" });
  assert.equal((await c.resume("../x")).ok, false);
});

/** terminal-dock-model.js is a page script (the package is ESM, so no require): load it as the page does. */
function dockModel() {
  const vm = require("node:vm");
  const fs = require("node:fs");
  const path = require("node:path");
  const self = {};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "terminal-dock-model.js"), "utf8"), { self });
  return self.TerminalDockModel;
}

test("dock model: the strip mirrors the daemon, running first, without reshuffling", () => {
  const model = dockModel();
  const rows = [
    { id: "b", state: "exited", createdAt: 1 },
    { id: "c", state: "ready", createdAt: 3 },
    { id: "a", state: "running", createdAt: 2 },
  ];
  assert.deepEqual(model.stripOrder(rows, []).map((s) => s.id), ["a", "c"], "an exited session nobody shows drops out");
  assert.deepEqual(model.stripOrder(rows, new Set(["b"])).map((s) => s.id), ["a", "c", "b"], "a shown exited tab stays, last");
  assert.equal(model.runningCount(rows), 2);
  assert.equal(model.summary(rows), "2 running");
  assert.equal(model.summary([]), "no sessions");
  assert.equal(model.summary(rows, { daemonUp: false }), "awsh daemon offline");
});

test("dock model: a re-read reports what changed, and nothing when nothing did", () => {
  const model = dockModel();
  const prev = [{ id: "a", state: "running", label: "Shell" }, { id: "b", state: "running", label: "Claude" }];
  assert.equal(model.diffSessions(prev, prev.map((s) => ({ ...s }))).same, true);
  const d = model.diffSessions(prev, [{ id: "a", state: "exited", label: "Shell" }, { id: "n", state: "running", label: "new" }]);
  // JSON: the arrays come from the vm realm, and deepEqual compares prototypes.
  assert.deepEqual(JSON.parse(JSON.stringify([d.added, d.changed, d.removed, d.same])), [["n"], ["a"], ["b"], false]);
});

test("dock model: resume offers external tabs not already ours, newest first", () => {
  const model = dockModel();
  const ext = [{ id: "x", lastActivityAt: 1 }, { id: "y", lastActivityAt: 9 }, { id: "mine", lastActivityAt: 99 }];
  assert.deepEqual(model.resumeChoices(ext, [{ id: "mine" }]).map((s) => s.id), ["y", "x"]);
  assert.equal(model.resumeChoices(ext, [], 1).length, 1);
});

test("nodes: rows the menu can open, an unopenable target dropped, an old daemon is no section", async () => {
  const { impl } = fakeFetch({ "GET /nodes": { body: { nodes: [
    { name: "dgx", target: "dgx", host: "100.64.0.38", user: "wzns", online: true, os: "linux", source: "ssh_config+tailnet" },
    { name: "evil", target: "-oProxyCommand=calc.exe", online: true },
    { name: "nas", target: "root@nas.lan:2222", online: null },
  ] } } });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  const r = await c.nodes();
  assert.equal(r.ok, true);
  assert.deepEqual(r.nodes.map((n) => [n.name, n.target, n.online]), [["dgx", "dgx", true], ["nas", "root@nas.lan:2222", null]]);
  const old = createTerminalClient({ fetchImpl: fakeFetch({}).impl, base: "http://d", token: "t" });
  assert.deepEqual(await old.nodes(), { ok: true, nodes: [] });
});

test("create node: the target rides to the daemon, a bad one never leaves the desk", async () => {
  const { impl, calls } = fakeFetch({
    "POST /sessions": { body: { id: "n1", harness: "node", title: "dgx", state: "ready" } },
    "POST /sessions/n1/resize": { body: { ok: true } },
  });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  const r = await c.create({ harness: "node", target: "wzns@100.64.0.38", title: "dgx" });
  assert.equal(r.ok, true);
  assert.equal(r.session.label, "dgx");
  assert.deepEqual(calls[0].body, { harness: "node", cwd: "", title: "dgx", target: "wzns@100.64.0.38" });
  for (const bad of ["", "-oProxyCommand=calc.exe", "host;rm -rf /", "a b", 42, "host:0", "host:65536", "host:99999"]) {
    const before = calls.length;
    const refused = await c.create({ harness: "node", target: bad });
    assert.equal(refused.ok, false);
    assert.equal(calls.length, before, `no daemon call for ${JSON.stringify(bad)}`);
  }
  const edge = await c.create({ harness: "node", target: "root@10.0.0.39:65535" });
  assert.equal(edge.ok, true);
  // Every other harness keeps its old body: no target field appears.
  await c.create({ harness: "terminal" });
  assert.equal("target" in calls[calls.length - 2].body, false);
});

test("tabRow preserves owner and transport; autostart never hijacks background awrise/http-stream wakes", async () => {
  const { impl } = fakeFetch({ "GET /sessions": { body: { sessions: [
    { id: "wake1", harness: "awdk", transport: "http-stream", state: "idle", title: "fix wake: worldmodel-dream-sync", owner: "awrise" },
    { id: "wake2", harness: "awdk", transport: "http-stream", state: "idle", title: "[awrise:foo] run", owner: "" },
    { id: "sh1", harness: "terminal", transport: "pty", state: "idle", title: "Shell", owner: "" },
  ] } } });
  const c = createTerminalClient({ fetchImpl: impl, base: "http://d", token: "t" });
  const r = await c.list();
  assert.equal(r.ok, true);
  assert.equal(r.sessions[0].owner, "awrise");
  assert.equal(r.sessions[0].transport, "http-stream");

  const model = dockModel();
  assert.equal(model.isNonPtySession(r.sessions[0]), true);
  assert.equal(model.isBackgroundSession(r.sessions[0]), true);
  assert.equal(model.isBackgroundSession(r.sessions[1]), true);
  assert.equal(model.isNonPtySession(r.sessions[2]), false);
  assert.equal(model.isBackgroundSession(r.sessions[2]), false);

  // When only background/non-PTY sessions exist, autostart returns null so AitherShell spawns a fresh shell.
  assert.equal(model.pickAutostartSession(r.sessions.slice(0, 2)), null);
  // When an interactive PTY shell exists alongside background wakes, autostart picks the PTY shell.
  assert.equal(model.pickAutostartSession(r.sessions).id, "sh1");
});
