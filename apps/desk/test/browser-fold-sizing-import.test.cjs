"use strict";

const assert = require("node:assert/strict");
const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const { DatabaseSync } = require("node:sqlite");
const test = require("node:test");

const edgeImport = require("../electron/browser-edge-import.cjs");
const { createChuzzBridge } = require("../electron/chuzz-bridge.cjs");
const { createProtonBridge, extractPassCliLogins } = require("../electron/proton-bridge.cjs");
const browserWindow = require("../electron/browser-window.cjs");
const { createBridgeServer } = require("../electron/bridge-server.cjs");

function encryptV10(plaintext, { hostKey = "" } = {}) {
  const key = nodeCrypto.pbkdf2Sync("peanuts", "saltysalt", 1, 16, "sha1");
  const iv = Buffer.alloc(16, 0x20);
  const body = hostKey
    ? Buffer.concat([nodeCrypto.createHash("sha256").update(hostKey, "utf8").digest(), Buffer.from(plaintext, "utf8")])
    : Buffer.from(plaintext, "utf8");
  const cipher = nodeCrypto.createCipheriv("aes-128-cbc", key, iv);
  return Buffer.concat([Buffer.from("v10", "ascii"), cipher.update(body), cipher.final()]);
}

test("Chromium v10 decryption handles plain cookies, Chromium >=130 host_key hash prefix, and rejects v11", () => {
  const encPlain = encryptV10("session-abc-123");
  assert.equal(edgeImport.decryptLinuxV10Value(encPlain), "session-abc-123");

  const encPrefixed = encryptV10("discord-token-xyz", { hostKey: ".discord.com" });
  assert.equal(edgeImport.decryptLinuxV10Value(encPrefixed, { hostKey: ".discord.com" }), "discord-token-xyz");

  assert.equal(edgeImport.decryptLinuxV10Value(Buffer.from("v11xxxx")), null);
});

test("importFromChromium imports Bookmarks, History, v10 Cookies, v10 Logins and syncs Obscura", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aither-chromium-import-test-"));
  try {
    // 1. Bookmarks
    fs.writeFileSync(path.join(tmp, "Bookmarks"), JSON.stringify({
      roots: {
        bookmark_bar: {
          name: "Bookmarks bar",
          children: [{ type: "url", name: "Aitherium", url: "https://aitherium.com/" }],
        },
      },
    }));

    // 2. History SQLite
    const histDb = new DatabaseSync(path.join(tmp, "History"));
    histDb.exec("CREATE TABLE urls (url TEXT, title TEXT, visit_count INTEGER, last_visit_time INTEGER, hidden INTEGER)");
    const futureMicros = BigInt((Date.now() + 86400_000 + edgeImport.CHROMIUM_EPOCH_OFFSET_MS) * 1000);
    histDb.prepare("INSERT INTO urls VALUES (?, ?, ?, ?, 0)").run("https://mail.proton.me/", "Proton Mail", 5, futureMicros);
    histDb.close();

    // 3. Cookies SQLite (with Chromium >=130 32-byte host_key hash prefix)
    const ckDb = new DatabaseSync(path.join(tmp, "Cookies"));
    ckDb.exec(
      "CREATE TABLE cookies (host_key TEXT, name TEXT, value TEXT, encrypted_value BLOB, path TEXT, "
      + "expires_utc INTEGER, is_secure INTEGER, is_httponly INTEGER, samesite INTEGER, last_access_utc INTEGER)",
    );
    ckDb.prepare("INSERT INTO cookies VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)").run(
      ".discord.com",
      "__dcfduid",
      "",
      encryptV10("ckval123", { hostKey: ".discord.com" }),
      "/",
      futureMicros,
      1,
      1,
      1,
      futureMicros,
    );
    ckDb.close();

    // 4. Login Data SQLite
    const ldDb = new DatabaseSync(path.join(tmp, "Login Data"));
    ldDb.exec("CREATE TABLE logins (origin_url TEXT, username_value TEXT, password_value BLOB, blacklisted_by_user INTEGER)");
    ldDb.prepare("INSERT INTO logins VALUES (?, ?, ?, 0)").run(
      "https://github.com/login",
      "waizns",
      encryptV10("test-secret-pw"),
    );
    ldDb.close();

    const importedLib = { bookmarks: [], history: [] };
    const setCookies = [];
    const savedVault = [];
    let syncedObscura = null;

    const res = await edgeImport.importFromChromium({
      profileDir: tmp,
      library: {
        importEntries: async ({ bookmarks, history }) => {
          importedLib.bookmarks = bookmarks;
          importedLib.history = history;
          return { bookmarks: bookmarks.length, history: history.length };
        },
      },
      electronSession: {
        cookies: {
          set: async (c) => { setCookies.push(c); },
          flushStore: async () => {},
        },
      },
      vault: {
        list: () => savedVault,
        add: async (row) => { savedVault.push(row); return { ok: true }; },
      },
      obscuraBridge: {
        syncSession: async (state) => { syncedObscura = state; return { ok: true }; },
      },
      importCookies: true,
      importPasswords: true,
      syncObscura: true,
    });

    assert.equal(res.ok, true);
    assert.equal(res.bookmarks, 1);
    assert.equal(res.history, 1);
    assert.equal(res.cookiesImported, 1);
    assert.equal(res.domains, 1);
    assert.equal(res.passwordsImported, 1);
    assert.equal(res.obscuraSynced, true);
    assert.equal(setCookies[0].name, "__dcfduid");
    assert.equal(setCookies[0].value, "ckval123");
    assert.equal(savedVault[0].origin, "https://github.com");
    assert.equal(savedVault[0].username, "waizns");
    assert.equal(savedVault[0].password, "test-secret-pw");
    assert.equal(syncedObscura.cookies.length, 1);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("chuzz-bridge status, openUrl (reentry guarded), and renderUrl work without Electron", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aither-chuzz-test-"));
  try {
    const fakeGui = path.join(tmp, "chuzz-gui");
    const fakeHeadless = path.join(tmp, "chuzz-headless");
    fs.writeFileSync(fakeGui, "#!/bin/sh\nexit 0\n", { mode: 0o755 });
    fs.writeFileSync(fakeHeadless, "#!/bin/sh\nexit 0\n", { mode: 0o755 });

    let spawned = null;
    const bridge = createChuzzBridge({
      env: { CHUZZ_GUI_BIN: fakeGui, CHUZZ_HEADLESS_BIN: fakeHeadless, PATH: "" },
      home: tmp,
      spawnImpl: (bin, args, opts) => {
        spawned = { bin, args, opts };
        return { pid: 4242, unref() {} };
      },
      execFileImpl: (bin, args, _opts, cb) => cb(null, "rendered hello world", ""),
    });

    const st = bridge.status();
    assert.equal(st.ok, true);
    assert.equal(st.installed, true);
    assert.equal(st.binaries.gui, fakeGui);

    const bad = bridge.openUrl("file:///etc/passwd");
    assert.equal(bad.ok, false);

    const opened = bridge.openUrl("https://aitherium.com/", { compareEngines: true });
    assert.equal(opened.ok, true);
    assert.equal(opened.pid, 4242);
    assert.equal(spawned.opts.env.AWNIX_BROWSER_REENTRY, "1");
    assert.deepEqual(spawned.args, ["--compare-engines", "https://aitherium.com/"]);

    const ren = await bridge.renderUrl("https://aitherium.com/");
    assert.equal(ren.ok, true);
    assert.equal(ren.content, "rendered hello world");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("proton-bridge reports AitherMail + Proton Bridge + pass-cli status and syncs logins", async () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aither-proton-test-"));
  try {
    const fakeCli = path.join(tmp, "pass-cli");
    fs.writeFileSync(fakeCli, "#!/bin/sh\nexit 0\n", { mode: 0o755 });

    const bridge = createProtonBridge({
      env: { PROTON_PASS_CLI: fakeCli, PATH: "" },
      home: tmp,
      probeMailImpl: async () => ({ ok: true, healthy: true, service: "Mail", status: 200 }),
      probeTcpImpl: async (_h, port) => port === 1143,
      execFileImpl: (_bin, args, _opts, cb) => {
        if (args[0] === "--version") return cb(null, "Proton Pass CLI 2.8.2\n", "");
        if (args[0] === "info") return cb(null, "Logged in as david@proton.me\n", "");
        if (args[0] === "item") {
          return cb(null, JSON.stringify([{
            content: { login: { email: "david@aitherium.com", password: "pw-1", urls: ["https://aitherium.com/login"] } },
          }]), "");
        }
        return cb(null, "", "");
      },
    });

    const st = await bridge.status();
    assert.equal(st.ok, true);
    assert.equal(st.aitherMail.healthy, true);
    assert.equal(st.protonBridge.imap1143, true);
    assert.equal(st.protonPass.authenticated, true);

    const vaultRows = [];
    const synced = await bridge.syncPassToVault({
      vault: {
        list: () => vaultRows,
        add: async (r) => { vaultRows.push(r); return { ok: true }; },
      },
    });
    assert.equal(synced.ok, true);
    assert.equal(synced.imported, 1);
    assert.equal(vaultRows[0].origin, "https://aitherium.com");

    const parsed = extractPassCliLogins({ items: [{ login: { username: "u", password: "p", urls: ["example.com"] } }] });
    assert.equal(parsed[0].origin, "https://example.com");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("browser-window HiDPI zoom, Hyprland avatar-hidden check, and terminal menu hygiene", () => {
  assert.equal(browserWindow.defaultBrowserZoom({ platform: "linux", displayWidth: 2560, scaleFactor: 1 }), 1.25);
  assert.equal(browserWindow.defaultBrowserZoom({ platform: "linux", displayWidth: 1920, scaleFactor: 1 }), 1.0);
  assert.equal(browserWindow.defaultBrowserZoom({ platform: "win32", displayWidth: 2560, scaleFactor: 1 }), 1.0);

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aither-hypr-rule-"));
  try {
    const confDir = path.join(tmp, ".config", "hypr", "conf.d");
    fs.mkdirSync(confDir, { recursive: true });
    fs.writeFileSync(
      path.join(confDir, "72-desk-avatar-clickthrough.conf"),
      "windowrulev2 = workspace special:desk-nudge-muted silent, class:^(desk|Desk)$, title:^(Aither|AitherOS)$\n",
    );
    assert.equal(browserWindow.isAvatarHiddenByOs({ platform: "linux", home: tmp, env: {} }), true);
    assert.equal(browserWindow.isAvatarHiddenByOs({ platform: "linux", home: tmp, env: { AWDESK_FORCE_DOCKED_AVATAR: "1" } }), false);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }

  const termHtml = fs.readFileSync(path.join(__dirname, "../electron/terminal.html"), "utf8");
  assert.match(termHtml, /#menu\s*\{[^}]*max-height:\s*calc\(100vh\s*-\s*48px\)[^}]*overflow-y:\s*auto/s);
  const termJs = fs.readFileSync(path.join(__dirname, "../electron/terminal-page.js"), "utf8");
  assert.match(termJs, /~\/dev\/my-app/);
  assert.match(termJs, /More Aither modes/);
});

test("bridge-server serves unified /browser/engines, /chuzz/status, /proton/status, /browser/rails, /browser/import-chromium", async (t) => {
  let railsCall = null;
  const server = createBridgeServer({
    port: 0,
    wslHost: false,
    chuzzBridge: {
      status: () => ({ ok: true, engine: "chuzz", installed: true, running: false }),
      openUrl: (url) => ({ ok: true, url }),
      renderUrl: async (url) => ({ ok: true, url, content: "ok" }),
    },
    protonBridge: {
      status: async () => ({ ok: true, aitherMail: { healthy: true }, protonPass: { installed: true, authenticated: false } }),
      serviceUrl: (svc) => `https://${svc}.proton.me`,
    },
    browserStack: {
      engines: async () => ({ ok: true, aitherbrowser: { open: true }, obscura: { ok: true }, chuzz: { ok: true }, proton: { ok: true } }),
      browse: async ({ url, engine }) => ({ ok: true, url, engine: engine || "obscura" }),
      find: async ({ query }) => ({ ok: true, query, results: [] }),
      decide: async ({ title }) => ({ ok: true, queued: true, title }),
      rails: (opts) => { railsCall = opts; return { ok: true, ...opts }; },
      importChromium: async () => ({ ok: true, bookmarks: 7, history: 5389, cookiesImported: 2000, passwordsImported: 17 }),
      syncProtonPass: async () => ({ ok: false, needsLogin: true }),
    },
  });
  const addr = await server.listen();
  t.after(() => server.close());
  const port = addr.port;

  const reqJson = (method, p, body) => new Promise((resolve, reject) => {
    const data = body ? Buffer.from(JSON.stringify(body)) : null;
    const req = http.request({
      host: "127.0.0.1", port, path: p, method,
      headers: data ? { "Content-Type": "application/json", "Content-Length": data.length } : {},
    }, (res) => {
      let raw = "";
      res.on("data", (c) => { raw += c; });
      res.on("end", () => resolve({ status: res.statusCode, json: JSON.parse(raw || "{}") }));
    });
    req.on("error", reject);
    if (data) req.write(data);
    req.end();
  });

  const eng = await reqJson("GET", "/browser/engines");
  assert.equal(eng.status, 200);
  assert.equal(eng.json.chuzz.ok, true);
  assert.equal(eng.json.proton.ok, true);

  const ch = await reqJson("GET", "/chuzz/status");
  assert.equal(ch.status, 200);
  assert.equal(ch.json.installed, true);

  const pr = await reqJson("GET", "/proton/status");
  assert.equal(pr.status, 200);
  assert.equal(pr.json.aitherMail.healthy, true);

  const rl = await reqJson("POST", "/browser/rails", { shellMode: "command" });
  assert.equal(rl.status, 200);
  assert.equal(railsCall.shellMode, "command");

  const imp = await reqJson("POST", "/browser/import-chromium", { importCookies: true });
  assert.equal(imp.status, 200);
  assert.equal(imp.json.passwordsImported, 17);
});
