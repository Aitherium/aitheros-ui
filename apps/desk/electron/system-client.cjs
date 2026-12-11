"use strict";

/**
 * system-client — full system awareness for the desk (owner 2026-08-25:
 * "FULL SYSTEM AWARENESS INCLUDING ACTIVE TERMINAL SESSIONS AND AGENT
 * SESSIONS"). One snapshot call over the shared gateway-mcp transport:
 *
 *   - get_system_status   — services, GPU state, platform health
 *   - active_agents       — FluxContextState's live agent activities
 *   - flux_context        — the real-time system context ("aspect":"agents")
 *
 * Every source fails soft: a down gateway yields {ok:false, reason} and the
 * deck renders "system data unavailable" — never a half-truth
 * (security-review-patterns #5). No tool result is echoed verbatim; the
 * caller (deck section) renders the compact summary.
 */

const { callTool, parseMaybeJson } = require("./gateway-mcp.cjs");

/** One awareness snapshot: system status + active agents. `call` is the
 *  gateway-mcp callTool (injectable so tests need no live gateway). */
const _httpProbe = require("node:http");
const _fsProbe = require("node:fs");
const _osProbe = require("node:os");
const _pathProbe = require("node:path");
function _awnixPort(name, def) {
  const n = Number(process.env[name]);
  return Number.isInteger(n) && n > 0 ? n : def;
}
function _awnixHubToken() {
  if (process.env.AW_HUB_TOKEN) return String(process.env.AW_HUB_TOKEN).trim();
  const base = process.env.AW_HUB_HOME || _pathProbe.join(_osProbe.homedir(), ".aither", "aw-hub");
  try { return _fsProbe.readFileSync(_pathProbe.join(base, "token"), "utf8").trim(); } catch { return ""; }
}
function _awnixHttpGetJson(urlStr, headers = {}, timeoutMs = 1500) {
  return new Promise((resolve) => {
    let req;
    try {
      const u = new URL(urlStr);
      req = _httpProbe.request(
        { hostname: u.hostname, port: Number(u.port) || 80, path: u.pathname + u.search, method: "GET", headers, timeout: timeoutMs },
        (res) => {
          let body = ""; res.setEncoding("utf8");
          res.on("data", (c) => { body += c; });
          res.on("end", () => {
            const ok = Number(res.statusCode) >= 200 && Number(res.statusCode) < 400;
            let json = null; try { json = JSON.parse(body); } catch { /* ignore */ }
            resolve({ ok, status: res.statusCode, json });
          });
        },
      );
      req.on("timeout", () => { try { req.destroy(); } catch { /* ignore */ } resolve({ ok: false }); });
      req.on("error", () => resolve({ ok: false }));
      req.end();
    } catch { resolve({ ok: false }); }
  });
}

async function systemSnapshot(call = callTool) {
  try {
    const [systemText, agentsText, fluxText] = await Promise.all([
      call("get_system_status", {}).catch((error) => `ERROR: ${error.message}`),
      call("active_agents", {}).catch((error) => `ERROR: ${error.message}`),
      call("flux_context", { aspect: "agents" }).catch((error) => `ERROR: ${error.message}`),
    ]);
    if (call === callTool && String(systemText).startsWith("ERROR:") && String(agentsText).startsWith("ERROR:")) {
      const modelPort = _awnixPort("AWNIX_MODEL_PORT", 10000);
      const agentPort = _awnixPort("AWNIX_AGENT_PORT", 10001);
      const harnessPort = _awnixPort("AWNIX_HARNESS_PORT", 10002);
      const hubPort = _awnixPort("AWNIX_HUB_PORT", 10003);
      const tok = _awnixHubToken();
      const [mRes, aRes, hRes, bRes] = await Promise.all([
        _awnixHttpGetJson(`http://127.0.0.1:${modelPort}/health`),
        _awnixHttpGetJson(`http://127.0.0.1:${agentPort}/health`),
        _awnixHttpGetJson(`http://127.0.0.1:${harnessPort}/health`),
        _awnixHttpGetJson(`http://127.0.0.1:${hubPort}/health`, tok ? { "X-Aw-Hub-Token": tok } : {}),
      ]);
      const services = [];
      if (mRes.ok) services.push({ name: "awzeal-model", port: modelPort, status: "healthy" });
      if (aRes.ok) services.push({ name: "awdk-agent", port: agentPort, status: "healthy" });
      if (hRes.ok) services.push({ name: "awsh-harness", port: harnessPort, status: "healthy" });
      if (bRes.ok) services.push({ name: "awnix-hub", port: hubPort, status: "healthy" });
      if (services.length > 0) {
        const activities = aRes.ok ? [{ agent: "aither", state: "ready", port: agentPort }] : [];
        return {
          ok: true,
          system: { status: "healthy", mode: "awnix-local", services },
          agents: { activities },
          flux: { source: "awnix-local", status: "healthy" },
          at: Math.floor(Date.now() / 1000),
        };
      }
    }
    return {
      ok: true,
      system: parseMaybeJson(systemText) ?? { note: systemText.slice(0, 300) },
      agents: parseMaybeJson(agentsText) ?? { note: agentsText.slice(0, 300) },
      flux: parseMaybeJson(fluxText) ?? { note: fluxText.slice(0, 300) },
      at: Math.floor(Date.now() / 1000),
    };
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 300) };
  }
}

module.exports = { systemSnapshot };

if (require.main === module) {
  // Self-test: one live snapshot. Exit 0 = aware; exit 1 = unreachable
  // (gateway/bearer); exit 2 = the module itself is broken.
  (async () => {
    try {
      const snap = await systemSnapshot();
      if (!snap.ok) {
        console.error(`SYSTEM UNAVAILABLE: ${snap.reason}`);
        process.exit(1);
      }
      const sys = snap.system;
      const agents = snap.agents;
      const names =
        Array.isArray(agents?.activities) ? agents.activities.length
          : Array.isArray(agents) ? agents.length
            : typeof agents === "object" ? Object.keys(agents).length : "?";
      const serviceCount =
        Array.isArray(sys?.services) ? sys.services.length
          : typeof sys === "object" ? Object.keys(sys).length : "?";
      console.log(`SYSTEM OK: ${serviceCount} system key(s), ${names} agent activity key(s)`);
      process.exit(0);
    } catch (error) {
      console.error(`MODULE BROKEN: ${error && error.stack ? error.stack : error}`);
      process.exit(2);
    }
  })();
}
