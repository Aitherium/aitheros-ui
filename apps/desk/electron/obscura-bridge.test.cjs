"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { Client } = require("@modelcontextprotocol/sdk/client/index.js");
const { StreamableHTTPClientTransport } = require("@modelcontextprotocol/sdk/client/streamableHttp.js");
const { createObscuraBridge, normalizeStorageState } = require("./obscura-bridge.cjs");
const { createSocialAutomation, parseCliJson } = require("./social-automation.cjs");
const { createChromeBridge } = require("./chrome-bridge.cjs");
const { createBridgeServer } = require("./bridge-server.cjs");
const { createDeskMcpHandler } = require("./mcp-server.cjs");

const EXTENSION = "chrome-extension://hlmfknhcfhjjngckfpacgleffckpmphe";

function startFakeObscura() {
  const calls = [];
  let cookies = [];
  let currentUrl = "about:blank";
  let currentTitle = "";

  const server = http.createServer((req, res) => {
    // Mirror real Obscura 0.2.9 behavior: reject browser extension origins!
    if (req.headers.origin && req.headers.origin.startsWith("chrome-extension://")) {
      res.writeHead(403, { "content-type": "text/plain" });
      res.end("origin not allowed");
      return;
    }
    let raw = "";
    req.on("data", (c) => { raw += c; });
    req.on("end", () => {
      const msg = JSON.parse(raw);
      const id = msg.id;
      let result = {};
      if (msg.method === "initialize") {
        result = { protocolVersion: "2024-11-05", serverInfo: { name: "obscura-mcp", version: "0.2.9" } };
      } else if (msg.method === "tools/list") {
        result = { tools: [{ name: "browser_navigate" }, { name: "browser_snapshot" }, { name: "browser_set_storage_state" }] };
      } else if (msg.method === "tools/call") {
        const name = msg.params.name;
        const args = msg.params.arguments || {};
        calls.push({ name, args });
        if (name === "browser_tab_list") {
          result = { content: [{ type: "text", text: `* tab-1 ${currentUrl} "${currentTitle}"` }] };
        } else if (name === "browser_get_cookies") {
          const lines = cookies.length ? cookies.map((c) => JSON.stringify(c)).join("\n") : "No cookies.";
          result = { content: [{ type: "text", text: lines }] };
        } else if (name === "browser_set_storage_state") {
          cookies = (args.state && args.state.cookies) || [];
          result = { content: [{ type: "text", text: `Imported ${cookies.length} cookie(s) and 0 origin(s).` }] };
        } else if (name === "browser_tab_new") {
          currentUrl = args.url || "about:blank";
          currentTitle = "Home / X";
          result = { content: [{ type: "text", text: `Opened tab-2 at ${currentUrl}` }] };
        } else if (name === "browser_tab_close") {
          result = { content: [{ type: "text", text: `Closed ${args.tab_id}` }] };
        } else if (name === "browser_navigate") {
          currentUrl = args.url || "about:blank";
          currentTitle = "Example Page";
          result = { content: [{ type: "text", text: `Navigated to ${currentUrl}` }] };
        } else if (name === "browser_snapshot") {
          result = { content: [{ type: "text", text: `URL: ${currentUrl}\nTitle: ${currentTitle}\n\nHello from Obscura\n\n1 interactive element(s) registered.` }] };
        } else if (name === "browser_links") {
          result = { content: [{ type: "text", text: JSON.stringify({ text: "Docs", href: "https://example.com/docs" }) }] };
        } else if (name === "browser_interactive_elements") {
          result = { content: [{ type: "text", text: 'ref=e1 button "Post"' }] };
        } else if (name === "browser_evaluate") {
          result = { content: [{ type: "text", text: JSON.stringify({ url: currentUrl, loggedIn: true, handle: "aitheros" }) }] };
        } else {
          result = { content: [{ type: "text", text: `ok:${name}` }] };
        }
      }
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ jsonrpc: "2.0", id, result }));
    });
  });

  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      resolve({
        url: `http://127.0.0.1:${port}`,
        calls,
        close: () => new Promise((r) => server.close(r)),
      });
    });
  });
}

function httpJson(port, { method = "GET", route, origin, body }) {
  return new Promise((resolve, reject) => {
    const data = body == null ? null : Buffer.from(JSON.stringify(body));
    const headers = { host: `127.0.0.1:${port}` };
    if (origin) headers.origin = origin;
    if (data) Object.assign(headers, { "content-type": "application/json", "content-length": data.length });
    const req = http.request({ host: "127.0.0.1", port, path: route, method, headers }, (res) => {
      let raw = "";
      res.on("data", (c) => { raw += c; });
      res.on("end", () => resolve({
        status: res.statusCode,
        headers: res.headers,
        body: raw ? JSON.parse(raw) : null,
      }));
    });
    req.on("error", reject);
    req.end(data);
  });
}

test("normalizeStorageState maps Chrome cookies + origins to Obscura 0.2.9 wire schema", () => {
  const out = normalizeStorageState({
    cookies: [
      { name: "auth_token", value: "tok", domain: ".x.com", httpOnly: true, sameSite: "no_restriction", expirationDate: 1999999999.7 },
      { name: "other", value: "skip", domain: ".example.com" },
    ],
    origins: [
      { origin: "https://x.com", localStorage: [{ name: "k", value: "v" }], sessionStorage: { s: "1" } },
      { origin: "https://example.com", localStorage: { nope: "1" } },
    ],
  }, { domainFilter: "x.com" });

  assert.equal(out.cookies.length, 1);
  assert.equal(out.cookies[0].http_only, true);
  assert.equal(out.cookies[0].same_site, "None");
  assert.equal(out.cookies[0].expires, 1999999999);
  assert.equal(out.origins.length, 1);
  assert.deepEqual(out.origins[0].localStorage, [["k", "v"]]);
  assert.deepEqual(out.origins[0].sessionStorage, [["s", "1"]]);
});

test("obscura-bridge syncs sessions, writes 0600 local X state, and backs browserFallback", async (t) => {
  const fake = await startFakeObscura();
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-obscura-"));
  const sessionFile = path.join(tmpDir, "x_session_state.json");
  t.after(async () => {
    await fake.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  const bridge = createObscuraBridge({ baseUrl: fake.url, sessionFile });

  const synced = await bridge.syncSession({
    cookies: [
      { name: "auth_token", value: "secret-auth", domain: ".x.com", httpOnly: true },
      { name: "ct0", value: "secret-ct0", domain: ".x.com" },
    ],
  }, { domainFilter: "x.com", verifyUrl: "https://x.com/home" });

  assert.equal(synced.ok, true);
  assert.equal(synced.cookiesImported, 2);
  assert.equal(synced.savedLocal, true);
  assert.equal(synced.verified, true);
  assert.equal(synced.loggedIn, true);
  assert.equal(synced.handle, "aitheros");
  assert.equal(fs.existsSync(sessionFile), true);

  const st = await bridge.status();
  assert.equal(st.reachable, true);
  assert.equal(st.hasXSession, true);
  assert.equal(st.cookieDomains["x.com"], 2);
  // Ensure raw cookie values NEVER appear in status output.
  assert.equal(JSON.stringify(st).includes("secret-auth"), false);

  // Allowlist check
  const denied = await bridge.call("browser_get_cookies", {});
  assert.equal(denied.ok, false);

  // browserFallback navigation + read + snapshot
  const opened = await bridge.browserFallback("open", { url: "https://example.com" });
  assert.equal(opened.ok, true);
  const read = await bridge.browserFallback("read", {});
  assert.equal(read.ok, true);
  assert.equal(read.text, "Hello from Obscura");
  assert.equal(read.links[0].href, "https://example.com/docs");
  const snap = await bridge.browserFallback("snapshot", {});
  assert.equal(snap.ok, true);
  assert.equal(snap.elements[0].ref, "e1");
});

test("bridge-server + mcp-server expose Obscura, Chrome export_session, and X/GrokBot tools end-to-end", async (t) => {
  const fake = await startFakeObscura();
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-e2e-"));
  const sessionFile = path.join(tmpDir, "x_session_state.json");

  const chromeBridge = createChromeBridge();
  const obscuraBridge = createObscuraBridge({ baseUrl: fake.url, sessionFile });
  const fakeSocialCalls = [];
  const socialAutomation = {
    status: async () => ({ ok: true, engine: "obscura", grokbot: { ok: true } }),
    engage: async (b) => { fakeSocialCalls.push(["engage", b]); return { ok: true, dry_run: b.dry_run !== false }; },
    compose: async (b) => { fakeSocialCalls.push(["compose", b]); return { ok: true, text: `Draft about ${b.topic}` }; },
    post: async (b) => { fakeSocialCalls.push(["post", b]); return { ok: true, dry_run: b.dry_run !== false }; },
    grokStatus: async () => ({ ok: true, backends: { local_llm: true } }),
    grokResearch: async (b) => ({ ok: true, query: b.query, posts: [] }),
    grokAsk: async (b) => ({ ok: true, text: `Grok says: ${b.prompt}` }),
    grokWebhook: async (b) => ({ ok: true, event: b.event }),
    grokInbound: async (b, sig) => ({ ok: Boolean(sig), status: sig ? 200 : 401 }),
    grokConfig: async (b) => ({ ok: true, saved: b }),
  };

  const base = { onAnimation: () => true, onWindowAction: () => true, getStatus: () => ({ windowVisible: true }) };
  const server = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: null,
    chromeBridge,
    obscuraBridge,
    socialAutomation,
    mcpHandler: createDeskMcpHandler({
      ...base,
      onChrome: (a, args) => chromeBridge.call(a, args),
      onObscura: obscuraBridge,
      onSocial: socialAutomation,
    }),
  });
  const { port } = await server.listen();
  const client = new Client({ name: "obscura-e2e-test", version: "1.0.0" });
  t.after(async () => {
    await client.close();
    await server.close();
    await fake.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });
  await client.connect(new StreamableHTTPClientTransport(new URL(`http://127.0.0.1:${port}/mcp`)));

  // 1. All new MCP tools are registered
  const toolNames = (await client.listTools()).tools.map((x) => x.name);
  for (const name of [
    "chrome_export_session",
    "obscura_status",
    "obscura_call",
    "obscura_sync_from_chrome",
    "x_status",
    "x_engage_feed",
    "x_compose_post",
    "x_post_now",
    "grok_status",
    "grok_research",
    "grok_ask",
    "grok_webhook_send",
  ]) {
    assert.ok(toolNames.includes(name), `missing MCP tool ${name}`);
  }

  // 2. Origin security: hostile website gets 403; awcopilot extension gets 200 + CORS header
  const blocked = await httpJson(port, { route: "/obscura/status", origin: "https://evil.example" });
  assert.equal(blocked.status, 403);
  const chromeSt = await httpJson(port, { route: "/chrome/status", origin: EXTENSION });
  assert.equal(chromeSt.status, 200);
  assert.equal(chromeSt.body.ok, true);
  assert.equal(typeof chromeSt.body.connected, "boolean");
  const preflight = await httpJson(port, { method: "OPTIONS", route: "/social/engage", origin: EXTENSION });
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers["access-control-allow-origin"], EXTENSION);

  // 3. End-to-end sync-from-chrome: MCP tool -> chromeBridge -> fake awcopilot -> Obscura!
  const syncPromise = client.callTool({
    name: "obscura_sync_from_chrome",
    arguments: { domain: "x.com", verify_url: "https://x.com/home" },
  });
  const poll = await httpJson(port, { method: "POST", route: "/chrome/next", origin: EXTENSION, body: {} });
  assert.equal(poll.status, 200);
  assert.equal(poll.body.action, "export_session");
  assert.equal(poll.body.args.domain, "x.com");

  const answer = await httpJson(port, {
    method: "POST",
    route: "/chrome/result",
    origin: EXTENSION,
    body: {
      id: poll.body.id,
      result: {
        ok: true,
        state: {
          cookies: [
            { name: "auth_token", value: "chrome-auth", domain: ".x.com", httpOnly: true },
            { name: "ct0", value: "chrome-ct0", domain: ".x.com" },
          ],
          origins: [],
        },
      },
    },
  });
  assert.equal(answer.status, 200);
  const syncOut = JSON.parse((await syncPromise).content[0].text);
  assert.equal(syncOut.ok, true);
  assert.equal(syncOut.cookiesImported, 2);
  assert.equal(syncOut.handle, "aitheros");

  // 4. Social HTTP routes + MCP tools
  const composed = await httpJson(port, {
    method: "POST",
    route: "/social/compose",
    origin: EXTENSION,
    body: { topic: "obscura" },
  });
  assert.equal(composed.status, 200);
  assert.equal(composed.body.text, "Draft about obscura");

  const askOut = JSON.parse((await client.callTool({ name: "grok_ask", arguments: { prompt: "ping" } })).content[0].text);
  assert.equal(askOut.text, "Grok says: ping");
});

test("social-automation pipes payload over stdin JSON and parses pure or trailing JSON", async () => {
  assert.deepEqual(parseCliJson('noisy log\n{"ok": true, "n": 1}'), { ok: true, n: 1 });
  let capturedStdin = "";
  const fakeExec = (_bin, args, _opts, cb) => {
    const stdin = { end: (s) => { capturedStdin = String(s || ""); } };
    setImmediate(() => cb(null, JSON.stringify({ ok: true, action: args[2] }), ""));
    return { stdin };
  };
  const social = createSocialAutomation({ execFile: fakeExec, pyRoot: os.tmpdir() });
  const res = await social.engage({ max_actions: 2 });
  assert.equal(res.ok, true);
  assert.equal(res.action, "engage");
  const sent = JSON.parse(capturedStdin);
  assert.equal(sent.dry_run, true, "engage must default dry_run=true");
  assert.equal(sent.max_actions, 2);
});
