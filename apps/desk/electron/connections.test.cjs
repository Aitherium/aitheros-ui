"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { connections, LOCAL, RUNNABLE } = require("./connections.cjs");

const healthy = {
  [LOCAL.gateway]: { status: "healthy" },
  [LOCAL.adk]: { status: "healthy", version: "3.8.48", tools: { mode: "platform", registered: 18, catalogue: 1656 } },
  [LOCAL.awsh]: { ok: true, sessions: 2, harnesses_installed: ["claude", "gemini"] },
};
const fetchFrom = (table) => async (url) => {
  if (!(url in table)) throw new Error("ECONNREFUSED");
  return table[url];
};
const linked = async () => ({ ok: true, data: { linked: true, username: "david", role: "owner" } });

test("every link joined up -> every row ok, no actions but Sessions", async () => {
  const rows = await connections({ fetchJson: fetchFrom(healthy), linkStatus: linked, awconnect: { state: "installed" } });
  assert.deepEqual(rows.map((r) => r.id), ["account", "gateway", "adk", "awsh", "awconnect"]);
  for (const row of rows) assert.equal(row.ok, true, `${row.id}: ${row.detail}`);
  assert.deepEqual(rows.filter((r) => r.action).map((r) => r.action.id), ["console.open"]);
});

test("a running adk daemon on built-in tools only is not ok, and says why (measured 2026-10-03)", async () => {
  const why = "plaintext gateway http://127.0.0.1:8182 refused: any local user can bind a loopback port";
  const table = { ...healthy, [LOCAL.adk]: { status: "healthy", version: "3.8.48",
    tools: { mode: "builtin-only", registered: 0, last_error: why } } };
  const rows = await connections({ fetchJson: fetchFrom(table), linkStatus: linked, awconnect: { state: "installed" } });
  const adk = rows.find((r) => r.id === "adk");
  assert.equal(adk.ok, false);
  assert.match(adk.detail, /built-in tools only -- plaintext gateway/);
  // Owner 2026-10-05: a not-joined daemon offered NO fix from the desk. It now
  // points at the one installer this product has (local-stack.cjs), and the
  // label says Fix (running) vs Set up (down).
  assert.equal(adk.action.id, "local.install");
  assert.equal(adk.action.label, "Fix");
});

test("down daemons say so, and the adk/awsh rows open the local-stack installer", async () => {
  const rows = await connections({
    fetchJson: fetchFrom({}),
    linkStatus: async () => ({ ok: true, data: { linked: false, signed_in: true } }),
    awconnect: { state: "not_installed" },
  });
  const by = Object.fromEntries(rows.map((r) => [r.id, r]));
  assert.equal(by.account.ok, false);
  assert.equal(by.account.action.id, "link");
  assert.match(by.account.detail, /not linked/);
  for (const id of ["gateway", "adk", "awsh"]) {
    assert.equal(by[id].ok, false);
    assert.match(by[id].detail, /not answering/);
  }
  // A down daemon's row offers the desk's own setup door, and says so in the
  // detail -- never a dead end, never a shell command to copy.
  assert.equal(by.adk.action.id, "local.install");
  assert.equal(by.adk.action.label, "Set up");
  assert.match(by.adk.detail, /Set up installs it/);
  assert.equal(by.awsh.action.id, "local.install");
  assert.match(by.awsh.detail, /Set up installs it/);
  assert.equal(by.awconnect.action.id, "awconnect.setup");
  for (const row of rows) if (row.action) assert.ok(RUNNABLE.includes(row.action.id), row.action.id);
});

test("a throwing link check is a row, never a crash", async () => {
  const rows = await connections({ fetchJson: fetchFrom(healthy), linkStatus: async () => { throw new Error("adk missing"); } });
  assert.match(rows[0].detail, /could not check \(adk missing\)/);
});

test("honors AWNIX_AGENT_PORT / AWNIX_HARNESS_PORT env overrides for per-user :10001/:10002 stack", async () => {
  const prevAgent = process.env.AWNIX_AGENT_PORT;
  const prevHarness = process.env.AWNIX_HARNESS_PORT;
  process.env.AWNIX_AGENT_PORT = "10001";
  process.env.AWNIX_HARNESS_PORT = "10002";
  try {
    const table = {
      [LOCAL.gateway]: { status: "healthy" },
      "http://127.0.0.1:10001/health": { status: "healthy", version: "3.9.0", tools: { mode: "platform", registered: 18, catalogue: 1656 } },
      "http://127.0.0.1:10002/health": { ok: true, sessions: 1, harnesses_installed: ["claude"] },
    };
    const rows = await connections({ fetchJson: fetchFrom(table), linkStatus: linked, awconnect: { state: "installed" } });
    const by = Object.fromEntries(rows.map((r) => [r.id, r]));
    assert.equal(by.adk.ok, true, by.adk.detail);
    assert.equal(by.awsh.ok, true, by.awsh.detail);
  } finally {
    if (prevAgent === undefined) delete process.env.AWNIX_AGENT_PORT;
    else process.env.AWNIX_AGENT_PORT = prevAgent;
    if (prevHarness === undefined) delete process.env.AWNIX_HARNESS_PORT;
    else process.env.AWNIX_HARNESS_PORT = prevHarness;
  }
});

test("F51 falls back cleanly to awnix-hub :10003 and :10001/:10002 when legacy ports refuse", async () => {
  const table = {
    "http://127.0.0.1:10003/health": { status: "healthy" },
    "http://127.0.0.1:10001/health": { status: "ok", agent: "aither" },
    "http://127.0.0.1:10002/health": { ok: true, sessions: 1, harnesses_installed: ["claude"] },
  };
  const rows = await connections({
    fetchJson: fetchFrom(table),
    linkStatus: linked,
    awconnect: { state: "installed" },
    env: { AWNIX_HUB_PORT: "10003", AWNIX_AGENT_PORT: "10001", AWNIX_HARNESS_PORT: "10002" },
  });
  const by = Object.fromEntries(rows.map((r) => [r.id, r]));
  assert.equal(by.gateway.ok, true, by.gateway.detail);
  assert.equal(by.adk.ok, true, by.adk.detail);
  assert.equal(by.awsh.ok, true, by.awsh.detail);
});
