"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const ce = require("./context-envelope.cjs");

test("aither.context.v1 maintains bounded <=6 recent_steps ring and <=4000 char summary", () => {
  let clock = 10_000;
  const env = ce.createContextEnvelope({
    sessionId: "sess-1",
    osTier: "hearth",
    workspaceId: "ws-home",
    now: () => clock,
  });

  const initial = env.snapshot();
  assert.equal(initial.schema, "aither.context.v1");
  assert.equal(initial.os_tier, "homeos");
  assert.equal(initial.scrubbed, true);

  env.update({
    host: { ok: true, app: "Code", title: "intent-bar.cjs", windowId: "0x42", backend: "wayland:hyprland" },
    activeVerb: "edit",
  });

  for (let i = 1; i <= 10; i += 1) {
    clock += 1000;
    env.recordStep({
      tool: `tool.${i}`,
      verb: `verb.${i}`,
      summary: `Step ${i}: ${"x".repeat(200)}`,
      ok: true,
      surface: "launcher",
    });
  }

  const snap = env.snapshot();
  assert.equal(snap.recent_steps.length, 6);
  assert.equal(snap.recent_steps[0].tool, "tool.5");
  assert.equal(snap.recent_steps[5].tool, "tool.10");

  const summary = env.formatSummary(ce.MAX_CONTEXT_CHARS);
  assert.ok(summary.length <= ce.MAX_CONTEXT_CHARS);
  assert.ok(env.formatSummary(220).length <= 220);
});

test("TTL expiration and session/tier/workspace isolation prevent stale or cross-context bleed", () => {
  let clock = 1_000_000;
  const env = ce.createContextEnvelope({
    sessionId: "s1",
    osTier: "aitheros",
    workspaceId: "w1",
    ttlMs: 5000,
    now: () => clock,
  });
  env.recordStep({ tool: "note.new", summary: "created note" });
  env.pin(true);
  assert.equal(env.snapshot().recent_steps.length, 1);
  assert.equal(env.snapshot().pinned, true);

  // Switching workspace isolates recent_steps and clears pin
  env.update({ workspaceId: "w2" });
  assert.equal(env.snapshot().workspace_id, "w2");
  assert.equal(env.snapshot().recent_steps.length, 0);
  assert.equal(env.snapshot().pinned, false);

  // Switching OS tier isolates state
  env.recordStep({ tool: "board.new", summary: "opened board" });
  env.update({ osTier: "uprizeos" });
  assert.equal(env.snapshot().os_tier, "uprizeos");
  assert.equal(env.snapshot().recent_steps.length, 0);

  // TTL expires old steps
  env.recordStep({ tool: "timer.start", summary: "5m timer" });
  assert.equal(env.snapshot().recent_steps.length, 1);
  clock += 6000;
  assert.equal(env.snapshot().recent_steps.length, 0);
});

test("secret scrubbing redacts tokens/passwords and sensitive fields enforce strict privacy", () => {
  const env = ce.createContextEnvelope();
  env.update({
    host: {
      ok: true,
      app: "terminal",
      title: "export token=" + "ghp_" + "1234567890abcdefghij1234567890",
      backend: "wayland:hyprland",
    },
  });
  assert.doesNotMatch(env.snapshot().active_window.title, /ghp_/);
  assert.match(env.snapshot().active_window.title, /\[REDACTED\]/);

  env.recordStep({
    tool: "agent.ask",
    summary: "Sent " + "sk-" + "ant-secretkey1234567890 with Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc12345678",
    args: { api_key: "sk-" + "proj-supersecret1234567890", text: "password=supersecretpass" },
  });
  const step = env.snapshot().recent_steps[0];
  assert.doesNotMatch(step.summary, /sk-ant-/);
  assert.doesNotMatch(step.summary, /eyJhbGci/);
  assert.match(step.summary, /\[REDACTED\]/);

  env.update({
    captured: { refused: "password", ctx: { app: "1Password", title: "Master Vault", sensitive: true } },
  });
  const sensitiveSnap = env.snapshot();
  assert.equal(sensitiveSnap.privacy_tier, "strict");
  assert.equal(sensitiveSnap.active_window.title, "");
  assert.equal(sensitiveSnap.active_window.backend, "refused:sensitive");
});

test("PEM private key bodies (alpha-only, lowercase, >512 chars, unclosed) are fully redacted across snapshot and formatSummary", () => {
  const alphaPem = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIEOWIBAAKCAQEAABCDEFGHIJKLMNO\n-----END RSA PRIVATE KEY-----";
  const lowerPem = "-----BEGIN " + "PRIVATE KEY-----\nabcdefghijklmnopqrstuvwxyzabcdef\n-----END PRIVATE KEY-----";
  const longBody = "A".repeat(620);
  const longUnclosedPem = `prefix ${"-----BEGIN " + "OPENSSH PRIVATE KEY-----"}\n${longBody}`;

  assert.doesNotMatch(ce.scrubText(alphaPem), /MIIEOWIBAAKCAQEA|END RSA PRIVATE KEY/);
  assert.doesNotMatch(ce.scrubText(lowerPem), /abcdefghijklmnopqrstuvwxyz|END PRIVATE KEY/);
  assert.doesNotMatch(ce.scrubText(longUnclosedPem), /AAAA/);
  assert.match(ce.scrubText(longUnclosedPem), /^prefix \[REDACTED\]/);

  const env = ce.createContextEnvelope();
  env.update({
    host: { ok: true, app: "Term", title: alphaPem, backend: "wayland:hyprland" },
    activeVerb: lowerPem,
  });
  const snap = env.snapshot();
  const sum = env.formatSummary();
  assert.doesNotMatch(JSON.stringify(snap), /MIIEOWIBAAKCAQEA|abcdefghijklmnopqrstuvwxyz|END RSA PRIVATE KEY|END PRIVATE KEY/);
  assert.doesNotMatch(sum, /MIIEOWIBAAKCAQEA|abcdefghijklmnopqrstuvwxyz|END RSA PRIVATE KEY|END PRIVATE KEY/);
});

test("resetForIsolation clears stale active_window across sessionId, osTier, workspaceId switches and clear()", () => {
  const env = ce.createContextEnvelope({ sessionId: "s1", osTier: "aitheros", workspaceId: "w1" });
  env.update({
    host: { ok: true, app: "Term", title: "secret-repo-A", windowId: "0xA", backend: "wayland:hyprland" },
  });
  assert.equal(env.snapshot().active_window.title, "secret-repo-A");

  env.update({ sessionId: "s2" });
  assert.deepEqual(env.snapshot().active_window, { id: "", title: "", app_id: "", backend: "" });

  env.update({ host: { ok: true, app: "Term", title: "secret-repo-B", windowId: "0xB", backend: "wayland:hyprland" } });
  env.update({ osTier: "homeos" });
  assert.deepEqual(env.snapshot().active_window, { id: "", title: "", app_id: "", backend: "" });

  env.update({ host: { ok: true, app: "Term", title: "secret-repo-C", windowId: "0xC", backend: "wayland:hyprland" } });
  env.update({ workspaceId: "w2" });
  assert.deepEqual(env.snapshot().active_window, { id: "", title: "", app_id: "", backend: "" });

  env.update({ host: { ok: true, app: "Term", title: "secret-project", windowId: "0xD", backend: "wayland:hyprland" } });
  env.clear();
  assert.deepEqual(env.snapshot().active_window, { id: "", title: "", app_id: "", backend: "" });
});
