"use strict";

/**
 * connections — is every piece of the Aither world on this machine actually joined up?
 *
 * Owner, 2026-10-03: integrate the desk with "aitherium.com/aitheros online/aitherdesktop
 * + awconnect + awsh/awdk/awnode". Each of those already works on its own; what the owner
 * could not see was WHICH of them is connected right now. Measured the same day: the adk
 * daemon answered healthy with `gateway_connected: false` -- running, and joined to
 * nothing -- and nothing on the desk said so.
 *
 * One row per link, with an action where the desk can fix it. Electron-free: `fetchJson`,
 * `linkStatus` and the awconnect status are injected so the verdicts are unit-tested.
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const LOCAL = Object.freeze({
  gateway: "http://127.0.0.1:8182/health", // awnode / AitherOS MCP gateway
  adk: "http://127.0.0.1:9001/health", // awdk daemon
  awsh: "http://127.0.0.1:8362/health", // awsh harness daemon
});

function readAwnixHubToken(env = process.env) {
  if (env.AW_HUB_TOKEN) return String(env.AW_HUB_TOKEN).trim();
  const base = env.AW_HUB_HOME || path.join(env.HOME || env.USERPROFILE || os.homedir(), ".aither", "aw-hub");
  try {
    return fs.readFileSync(path.join(base, "token"), "utf8").trim();
  } catch {
    return "";
  }
}

function readHubUrl(env = process.env) {
  const port = (env.AWNIX_HUB_PORT || "").trim();
  if (/^\d+$/.test(port)) return `http://127.0.0.1:${port}`;
  return null;
}

function readDaemonUrl(env = process.env) {
  const explicit = (env.ADK_DAEMON_URL || env.AITHER_ADK_URL || "").trim().replace(/\/+$/, "");
  if (explicit) return explicit;
  const home = env.HOME || env.USERPROFILE || os.homedir();
  try {
    const raw = fs.readFileSync(path.join(home, ".aither", "daemon.json"), "utf8");
    const u = String(JSON.parse(raw).url || "").trim().replace(/\/+$/, "");
    if (/^http:\/\/127\.0\.0\.1:\d+$/.test(u)) return u;
  } catch { /* absent */ }
  const port = (env.AWNIX_AGENT_PORT || "").trim();
  if (/^\d+$/.test(port)) return `http://127.0.0.1:${port}`;
  return null;
}

function readHarnessUrl(env = process.env) {
  const explicit = (env.AITHER_HARNESS_URL || "").trim().replace(/\/+$/, "");
  if (explicit) return explicit;
  const port = (env.AWNIX_HARNESS_PORT || "").trim();
  if (/^\d+$/.test(port)) return `http://127.0.0.1:${port}`;
  return null;
}

function portOf(url, fallback) {
  try { return String(new URL(url).port || fallback); } catch { return String(fallback); }
}

async function probeFirst(fetchJson, urls) {
  let firstErr = null;
  for (const url of urls) {
    const res = await probe(fetchJson, url);
    if (res.ok) return { ...res, url };
    if (!firstErr) firstErr = { ...res, url };
  }
  return firstErr;
}

async function defaultFetchJson(url, timeoutMs = 3000, headers = {}) {
  const res = await fetch(url, { headers, signal: AbortSignal.timeout(timeoutMs) });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function probe(fetchJson, url, headers) {
  try {
    return { ok: true, data: await (headers ? fetchJson(url, 3000, headers) : fetchJson(url)) };
  } catch (error) {
    return { ok: false, error: String((error && error.message) || error) };
  }
}

async function probeFirstWithHeaders(fetchJson, urls, headersForUrl) {
  let firstErr = null;
  for (const url of urls) {
    const hdrs = typeof headersForUrl === "function" ? headersForUrl(url) : undefined;
    const res = await probe(fetchJson, url, hdrs);
    if (res.ok) return { ...res, url };
    if (!firstErr) firstErr = { ...res, url };
  }
  return firstErr;
}

/** Build every row. Never throws: a probe that fails IS the answer for its row. */
async function connections({ fetchJson = defaultFetchJson, linkStatus, awconnect, workspace, env = process.env } = {}) {
  const hubHint = readHubUrl(env);
  const hubToken = readAwnixHubToken(env);
  const hubHeaders = hubToken ? { "X-Aw-Hub-Token": hubToken } : undefined;
  const gwCandidates = [...new Set([
    ...(hubHint ? [`${hubHint}/health`] : []),
    LOCAL.gateway,
    "http://127.0.0.1:10003/health",
  ])];
  const adkHint = readDaemonUrl(env);
  const awshHint = readHarnessUrl(env);
  const adkCandidates = [...new Set([
    ...(adkHint ? [`${adkHint}/health`] : []),
    LOCAL.adk,
    "http://127.0.0.1:10001/health",
  ])];
  const awshCandidates = [...new Set([
    ...(awshHint ? [`${awshHint}/health`] : []),
    LOCAL.awsh,
    "http://127.0.0.1:10002/health",
  ])];

  const [gateway, adk, awsh, link] = await Promise.all([
    probeFirstWithHeaders(fetchJson, gwCandidates, (u) => (u !== LOCAL.gateway ? hubHeaders : undefined)),
    probeFirst(fetchJson, adkCandidates),
    probeFirst(fetchJson, awshCandidates),
    linkStatus ? linkStatus().catch((e) => ({ ok: false, error: String(e && e.message ? e.message : e) }))
      : Promise.resolve({ ok: false, error: "not checked" }),
  ]);
  const gwPort = portOf(gateway.url, 8182);
  const adkPort = portOf(adk.url, 9001);
  const awshPort = portOf(awsh.url, 8362);
  const rows = [];

  const ld = (link && link.ok && link.data) || {};
  rows.push({
    id: "account", label: "aitherium.com account",
    ok: Boolean(ld.linked),
    detail: !link || !link.ok ? `could not check (${(link && link.error) || "adk link"})`
      : ld.linked ? `linked as ${ld.username || "you"}${ld.role ? ` (${ld.role})` : ""}`
        : ld.signed_in ? "signed in on this machine, not linked to aitherium.com" : "not linked",
    action: ld.linked ? null : { id: "link", label: "Link" },
  });

  const gwOk = Boolean(gateway.ok && gateway.data && (gateway.data.status === "healthy" || gateway.data.status === "ok" || gateway.data.ok === true));
  rows.push({
    id: "gateway", label: "AitherOS gateway (awnode / MCP)",
    ok: gwOk,
    detail: gateway.ok ? `${gateway.data.status || "answered"} on :${gwPort}` : `not answering on :${gwPort} (${gateway.error})`,
    action: null,
  });

  // The daemon's PLATFORM-TOOL attach is `tools` (mode/registered/last_error), not
  // `gateway_connected` -- that one is the opt-in cloud agent registry.
  const tools = (adk.ok && adk.data && adk.data.tools) || {};
  const adkAwnixHealthy = adk.url !== LOCAL.adk && adk.ok && adk.data && (adk.data.status === "ok" || adk.data.status === "healthy" || adk.data.ok === true);
  const adkJoined = (adk.ok && tools.mode !== "builtin-only" && Number(tools.registered || 0) > 0) || Boolean(adkAwnixHealthy);
  // A down (or un-attached) daemon points at the ONE door this product already has
  // for exactly this: "Install the full local stack" (local-stack.cjs -- desk
  // sign-in, setup code, install.sh, nothing typed). Owner 2026-10-05: the row said
  // "not answering on :9001" and offered no way to fix it from the desk.
  rows.push({
    id: "adk", label: "awdk daemon",
    ok: Boolean(adkJoined),
    detail: !adk.ok ? `not answering on :${adkPort} (${adk.error}) — Set up installs it on this computer`
      : adkJoined ? `v${adk.data.version || "?"}, ${tools.registered} platform tools from the gateway`
        : `v${adk.data.version || "?"} running with built-in tools only`
          + (tools.last_error ? ` -- ${String(tools.last_error).slice(0, 160)}` : ""),
    action: adkJoined ? null : { id: "local.install", label: adk.ok ? "Fix" : "Set up" },
  });

  const awshUp = Boolean(awsh.ok && awsh.data && awsh.data.ok === true);
  rows.push({
    id: "awsh", label: "awsh harness daemon",
    ok: awshUp,
    detail: awsh.ok ? `${(awsh.data.harnesses_installed || []).length} harnesses, ${awsh.data.sessions ?? 0} sessions on :${awshPort}`
      : `not answering on :${awshPort} (${awsh.error}) — Set up installs it on this computer`,
    action: awshUp ? { id: "console.open", label: "Sessions" }
      : { id: "local.install", label: "Set up" },
  });

  const state = awconnect && awconnect.state;
  rows.push({
    id: "awconnect", label: "awconnect browser extension",
    ok: state === "installed",
    detail: state ? state.replace(/_/g, " ") : "not checked yet",
    action: state === "installed" ? null : { id: "awconnect.setup", label: state ? "Fix" : "Check" },
  });

  const owner = workspaceRow(workspace);
  if (owner) rows.splice(1, 0, owner);

  return rows;
}

/** The platform owner's workspace row (desk-tenant-auto "Open a workspace"): which host
 *  this Desk is on, and a button that opens the picker. null for anyone else -- a
 *  customer's Desk has no workspace switch. `workspace` = {tenantId, tenant}. */
function workspaceRow(workspace) {
  if (!workspace || workspace.tenantId !== "platform") return null;
  const tenant = workspace.tenant;
  return {
    id: "workspace", label: "Workspace",
    ok: true,
    detail: tenant && tenant.host
      ? `${tenant.name || tenant.host} (${tenant.host})${tenant.ownerSwitch ? " — opened as owner" : ""}`
      : "Aitherium (platform)",
    action: { id: "workspace.pick", label: tenant && tenant.ownerSwitch ? "Switch" : "Open a workspace" },
  };
}

/** Action ids the Settings page may ask main to run. */
const RUNNABLE = Object.freeze(["link", "awconnect.setup", "console.open", "local.install", "workspace.pick"]);

module.exports = { connections, workspaceRow, LOCAL, RUNNABLE };
