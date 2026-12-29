"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");

const REPO_ROOT = path.resolve(__dirname, "..", "..", "..");
const CONTRACT_PATH = path.join(REPO_ROOT, "packages", "shell-contract", "shell-contract.json");
const { createBridgeServer } = require("./bridge-server.cjs");

function requestServer(address, { path: reqPath, method = "GET", headers = {}, body = null }) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: address.address, port: address.port, path: reqPath, method, headers }, (res) => {
      let data = "";
      res.on("data", (chunk) => { data += chunk; });
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: data }));
    });
    req.on("error", reject);
    if (body != null) req.write(body);
    req.end();
  });
}

test("shell-contract.json is valid and aligns main.cjs, living-desktop-window.cjs, and retired unified fork", () => {
  const contract = JSON.parse(fs.readFileSync(CONTRACT_PATH, "utf8"));
  assert.equal(contract.version, "1.0.0");
  assert.equal(contract.layers.shell.canonical_electron_entry, "apps/desk/electron/main.cjs");
  assert.equal(contract.layers.shell.primary_bridge_port, 47931);
  assert.equal(contract.layers.shell.linux_overlay_unit, "awnix-shell-ui.service");
  assert.equal(contract.layers.runtime.awsh_port, 8362);
  assert.equal(contract.layers.runtime.user_daemon_unit, "aitherd-user.service");
  assert.equal(contract.layers.runtime.user_sock, "$XDG_RUNTIME_DIR/aither/user.sock");
  assert.equal(contract.layers.runtime.user_port_default, 10001);
  assert.equal(contract.layers.runtime.stt_unit, "awnix-stt.service");
  assert.equal(contract.layers.runtime.stt_sock, "$XDG_RUNTIME_DIR/aither/stt.sock");
  assert.deepEqual(contract.native_desktop_hosts, ["desk", "awnix"]);

  // Duplicate unified fork must stay retired (single canonical Electron entrypoint)
  assert.equal(fs.existsSync(path.join(REPO_ROOT, "apps/desk/electron/unified/unified-main.cjs")), false);
  assert.equal(fs.existsSync(path.join(REPO_ROOT, "apps/desk/src/unified/UnifiedApp.tsx")), false);

  // living-desktop-window.cjs must NOT force legacy ?shell=aither-desktop (which booted broken /desktop Terminal)
  const ldSrc = fs.readFileSync(path.join(__dirname, "living-desktop-window.cjs"), "utf8");
  assert.match(ldSrc, /const DESKTOP_APP_SHELL = "";/);
  assert.match(ldSrc, /url\.searchParams\.set\("host", nativeHostId\(\)\)/);
});

test("bridge-server /terminal/open and /cmd honor first-party *.aitherium.com origins with PNA and reject evil origins", async (context) => {
  const calls = [];
  const metas = [];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "t",
    terminalHandler: (opts) => { calls.push(["terminal", opts]); return { ok: true, windowId: 1 }; },
    cmdHandler: (req, meta) => { calls.push(["cmd", req]); metas.push(meta); return { ok: true, action: req.action || req.cmd }; },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  // First-party app.aitherium.com preflight + POST /terminal/open succeeds with PNA header
  const pre = await requestServer(address, {
    path: "/terminal/open",
    method: "OPTIONS",
    headers: { origin: "https://app.aitherium.com" },
  });
  assert.equal(pre.status, 204);
  assert.equal(pre.headers["access-control-allow-origin"], "https://app.aitherium.com");
  assert.equal(pre.headers["access-control-allow-private-network"], "true");

  const openTerm = await requestServer(address, {
    path: "/terminal/open",
    method: "POST",
    headers: { origin: "https://aitherium.com", "content-type": "application/json" },
    body: JSON.stringify({ harness: "awsh", cwd: "/tmp" }),
  });
  assert.equal(openTerm.status, 200);
  assert.equal(JSON.parse(openTerm.body).ok, true);

  const openFiles = await requestServer(address, {
    path: "/cmd",
    method: "POST",
    headers: {
      origin: "https://app.aitherium.com",
      referer: "https://app.aitherium.com/os?token=should-strip#frag",
      "user-agent": "ShellContractTest/1.0",
      "sec-fetch-site": "cross-site",
      "sec-fetch-mode": "cors",
      authorization: "Bearer never-log-this",
      "content-type": "application/json",
    },
    body: JSON.stringify({ action: "files", cmd: "files", source: "taskbar" }),
  });
  assert.equal(openFiles.status, 200);
  assert.equal(JSON.parse(openFiles.body).action, "files");
  assert.equal(metas.length, 1);
  assert.equal(metas[0].origin, "https://app.aitherium.com");
  assert.equal(metas[0].referer, "https://app.aitherium.com/os");
  assert.equal(metas[0].userAgent, "ShellContractTest/1.0");
  assert.equal(metas[0].secFetchSite, "cross-site");
  assert.equal(metas[0].secFetchMode, "cors");
  assert.equal(metas[0].source, "taskbar");
  assert.equal(JSON.stringify(metas[0]).includes("should-strip"), false);
  assert.equal(JSON.stringify(metas[0]).includes("never-log-this"), false);
  assert.deepEqual(calls[1][1], { action: "files", cmd: "files", url: "", cwd: "" });

  // Untrusted origin stays 403 fail-closed
  const evil = await requestServer(address, {
    path: "/cmd",
    method: "POST",
    headers: { origin: "https://evil.example", "content-type": "application/json" },
    body: JSON.stringify({ action: "files" }),
  });
  assert.equal(evil.status, 403);
  assert.equal(calls.length, 2);
});

test("D2: tier-profiles.json and os-control-contract.json define all 4 tiers and 4 host platforms", () => {
  const tierProfiles = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, "packages", "shell-contract", "tier-profiles.json"), "utf8"));
  const osContract = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, "packages", "shell-contract", "os-control-contract.json"), "utf8"));
  for (const tier of ["hearth", "aitheros", "uprizeos", "fairies"]) {
    assert.ok(tierProfiles.tiers[tier], `tier-profiles.json missing tier ${tier}`);
    assert.ok(tierProfiles.tiers[tier].ui_shell, `${tier} missing ui_shell`);
  }
  assert.ok(Array.isArray(tierProfiles.tiers.hearth.aliases) && tierProfiles.tiers.hearth.aliases.includes("homeos"));
  for (const plat of ["linux", "win32", "darwin", "web"]) {
    assert.ok(tierProfiles.platforms[plat], `tier-profiles.json missing platform ${plat}`);
  }
  assert.equal(osContract.schema, "aither.os_control.v1");
  assert.equal(osContract.read_back_required, true);
  assert.ok(osContract.domains.includes("shell"));
  assert.ok(Array.isArray(osContract.bridge_domains) && osContract.bridge_domains.includes("os.tier"));
});
