"use strict";

// node --test setup-wizard.test.cjs -- "Set up Aither" end to end against a FAKE IdP
// (a real loopback HTTP server speaking AitherIdentity's OIDC + device contract) and a
// FAKE wsl.exe runner. Nothing touches a real distro, browser or account.

const test = require("node:test");
const assert = require("node:assert/strict");
const nodeCrypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const oidc = require("./desk-oidc.cjs");
const { Provisioner, WslRunner, LocalRunner, isAwnixHost, resolveSetupTarget, TOKEN_PATH, SEED_PATH, DESK_PRESENT } = require("./awnix-provision.cjs");
const { SetupWizard, buildSeed, mergeAuthStore, maintenanceLock, OS_TIERS, CREATE_ACCOUNT_URL, AWNIX_INSTALL_COMMAND, AWNIX_ALT_INSTALL_COMMAND, validateJoinServerUrl } = require("./setup-wizard.cjs");

const OIDC_TOKEN = "oidc-ACCESS-secret-3c1f9e";
const DESK_TOKEN = "desk-SESSION-secret-81aa20";
const AWNIX_TOKEN = "awnix-SESSION-secret-5d77b1";

function b64url(s) {
  return Buffer.from(s).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** A fake AitherIdentity. `mode`: ok | deny | badnonce. */
async function fakeIdp({ mode = "ok" } = {}) {
  const codes = new Map();
  const devices = new Map();
  const seen = { authorizeBearers: [], approved: [], deviceNames: [] };
  // get_current_user accepts an OIDC access token AND a device session token
  const issued = new Set([OIDC_TOKEN]);
  let nextToken = [DESK_TOKEN, AWNIX_TOKEN, "spare-token-xxxxxxxx"];
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, "http://x");
    const send = (code, body, headers = {}) => {
      res.writeHead(code, { "Content-Type": "application/json", ...headers });
      res.end(typeof body === "string" ? body : JSON.stringify(body));
    };
    let raw = "";
    for await (const c of req) raw += c;
    const p = url.pathname.replace(/^\/identity/, "");
    if (p === "/oidc/authorize") {
      const q = url.searchParams;
      if (q.get("client_id") !== "aitheros-desk" || q.get("code_challenge_method") !== "S256") return send(400, { detail: "bad" });
      if (mode === "deny") return send(302, "", { Location: `${q.get("redirect_uri")}?error=access_denied&state=${q.get("state")}` });
      const code = nodeCrypto.randomBytes(8).toString("hex");
      codes.set(code, { challenge: q.get("code_challenge"), redirect: q.get("redirect_uri"),
        nonce: mode === "badnonce" ? "other" : q.get("nonce") });
      return send(302, "", { Location: `${q.get("redirect_uri")}?code=${code}&state=${q.get("state")}` });
    }
    if (p === "/oidc/token") {
      const f = new URLSearchParams(raw);
      const c = codes.get(f.get("code"));
      codes.delete(f.get("code"));
      const ok = c && f.get("redirect_uri") === c.redirect
        && b64url(nodeCrypto.createHash("sha256").update(f.get("code_verifier") || "").digest()) === c.challenge;
      if (!ok) return send(400, { detail: "Invalid or expired authorization code" });
      const idt = `${b64url("{}")}.${b64url(JSON.stringify({ aud: "aitheros-desk", nonce: c.nonce,
        preferred_username: "david", email: "d@example.com", exp: Math.floor(Date.now() / 1000) + 600 }))}.sig`;
      return send(200, { access_token: OIDC_TOKEN, id_token: idt, token_type: "Bearer" });
    }
    if (p === "/auth/device/code") {
      const body = JSON.parse(raw || "{}");
      seen.deviceNames.push(body.client_name);
      const dc = nodeCrypto.randomBytes(8).toString("hex");
      const uc = `U${devices.size}-CODE`;
      devices.set(dc, { uc, status: "pending" });
      return send(200, { device_code: dc, user_code: uc, verification_uri: "https://idp/link",
        verification_uri_complete: `https://idp/link?user_code=${uc}`, expires_in: 900, interval: 1 });
    }
    if (p === "/auth/device/authorize") {
      seen.authorizeBearers.push(req.headers.authorization || "");
      if (!issued.has(String(req.headers.authorization || "").replace(/^Bearer /, ""))) return send(401, { detail: "no" });
      const uc = url.searchParams.get("user_code");
      for (const d of devices.values()) if (d.uc === uc) { d.status = "authorized"; seen.approved.push(uc); return send(200, { status: "authorized" }); }
      return send(404, { detail: "Invalid or expired code" });
    }
    if (p === "/auth/device/token") {
      const d = devices.get(JSON.parse(raw).device_code);
      if (!d) return send(400, { detail: "invalid_device_code" });
      if (d.status === "pending") return send(200, { status: "authorization_pending", interval: 1 });
      d.status = "consumed";
      const tok = nextToken.shift();
      issued.add(tok);
      return send(200, { status: "complete", access_token: tok, token_type: "bearer",
        expires_at: "2026-10-28T00:00:00", user: { username: "david", email: "d@example.com" } });
    }
    return send(404, { detail: "nope" });
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return { base: `http://127.0.0.1:${server.address().port}/identity`, seen, close: () => new Promise((r) => server.close(r)) };
}

/** The "browser": fetch the authorize URL, follow the 302 to the loopback like Chrome would. */
function fakeBrowser() {
  const opened = [];
  const open = async (url) => {
    opened.push(url);
    if (!url.includes("/oidc/authorize")) return;
    const r = await fetch(url, { redirect: "manual" });
    const loc = r.headers.get("location");
    if (loc) await fetch(loc);
  };
  return { open, opened };
}

/** A fake wsl.exe: records argv + stdin, answers the few commands the desk runs. */
function fakeRunner({ engineOk = true, caps = ["seed", "progress_json", "probe", "sudo_mode", "login_password"], failApply = null, hostList = null } = {}) {
  const calls = [];
  const runner = {
    kind: "wsl", distro: "awnix",
    async host(args) {
      calls.push({ host: true, cmd: args });
      if (args.includes("--list")) {
        return hostList || { code: 0, stdout: `${runner.distro}\n`, stderr: "" };
      }
      return { code: 0, stdout: "", stderr: "" };
    },
    async run(cmd, opts = {}) {
      calls.push({ cmd, input: opts.input, user: opts.user });
      const [c0, ...rest] = cmd;
      if (c0 === "test") return { code: 1, stdout: "", stderr: "" };
      if (c0 === "aither-setup" && rest[0] === "--status") {
        if (!engineOk) return { code: 127, stdout: "", stderr: "aither-setup: not found" };
        return { code: 0, stdout: `${JSON.stringify({ configured: false, caps })}\n`, stderr: "" };
      }
      if (c0 === "aither-setup" && rest[0] === "--probe") {
        return { code: 0, stdout: `${JSON.stringify({ caps, configured: false, data_mount: "/var/mnt/fleet-src",
          suggestion: { mode: "adopt", name: "david", adopt_home: "/var/mnt/fleet-src/home/david", uid: 1000, gid: 1000 } })}\n`, stderr: "" };
      }
      if (c0 === "openssl") return { code: 0, stdout: "$6$abc$HASHEDVALUE\n", stderr: "" };
      if (c0 === "install" || c0 === "rm") return { code: 0, stdout: "", stderr: "" };
      if (c0 === "aither-setup" && rest.includes("--seed")) {
        const lines = [
          { event: "phase", phase: "account" },
          { event: "step", step: "user", ok: true, note: "created user david" },
          // a buggy engine line that echoes the token: the desk must redact it
          { event: "step", step: "sign in", ok: true, note: `stored ${AWNIX_TOKEN}` },
        ];
        if (failApply) lines.push({ event: "error", message: failApply });
        else lines.push({ event: "done", user: "david", uid: 1000, sudo_mode: "password", needs_restart: true, restart_reasons: ["wsl.conf"] });
        for (const l of lines) opts.onStdoutLine?.(JSON.stringify(l));
        return { code: failApply ? 1 : 0, stdout: "", stderr: "" };
      }
      if (c0 === "whoami") return { code: 0, stdout: "david\n", stderr: "" };
      if (c0 === "id") return { code: 0, stdout: "1000\n", stderr: "" };
      if (c0 === "runuser" && cmd.includes("sudo")) return { code: 1, stdout: "", stderr: "a password is required" };
      if (c0 === "systemctl") return { code: 0, stdout: "active\n", stderr: "" };
      if (c0 === "runuser" && cmd.includes("adk")) return { code: 0, stdout: "Logged in as david\n", stderr: "" };
      if (c0 === "runuser") return { code: 0, stdout: "/usr/local/bin/awsh\n", stderr: "" };
      if (c0 === "cat" && String(rest[0]).endsWith("packs.json")) {
        return { code: 0, stdout: JSON.stringify({ capability_profiles: ["customer-core"], packs: ["aither-core"] }), stderr: "" };
      }
      if (c0 === "cat") return { code: 0, stdout: "AITHER_LLM_BACKEND=auto\n", stderr: "" };
      if (c0 === "findmnt") return { code: 0, stdout: "/dev/sdd[/home/david]\n", stderr: "" };
      return { code: 0, stdout: "", stderr: "" };
    },
  };
  return { runner, calls };
}

function tmpHome() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "setup-wizard-"));
}

async function wizardWith(opts = {}) {
  const idp = await fakeIdp(opts.idp);
  const browser = fakeBrowser();
  const { runner, calls } = fakeRunner(opts.runner);
  const logs = [];
  const home = tmpHome();
  const prov = new Provisioner({ runner, log: (m) => logs.push(m) });
  const wiz = new SetupWizard({
    provisioner: prov, runner, idp: idp.base, openExternal: browser.open, hostname: "WORKSTATION",
    homeDir: home, platform: "linux", sleep: () => Promise.resolve(), ports: opts.ports,
    loopbackTimeoutMs: opts.loopbackTimeoutMs ?? 5000, lock: maintenanceLock({ file: path.join(home, "maint.lock") }),
  });
  wiz.on("log", (m) => logs.push(m));
  return { idp, browser, runner, calls, logs, home, wiz, prov };
}

test("one click: loopback sign-in, two machine sessions, apply, verify -- and no token leaks", async () => {
  const w = await wizardWith();
  try {
    const pre = await w.wiz.preflight();
    assert.equal(pre.ready, true);
    assert.equal(pre.probe.suggestion.mode, "adopt");

    const who = await w.wiz.signIn();
    assert.equal(who.username, "david");
    assert.equal(who.via, "loopback");
    assert.equal(JSON.stringify(who).includes("SECRET"), false);
    assert.equal(JSON.stringify(who).includes("secret"), false);
    // the browser opened ONCE, on the IdP, with PKCE S256 and a fixed loopback port
    assert.equal(w.browser.opened.length, 1);
    const au = new URL(w.browser.opened[0]);
    assert.equal(au.searchParams.get("code_challenge_method"), "S256");
    assert.match(au.searchParams.get("redirect_uri"), /^http:\/\/127\.0\.0\.1:4894[0-4]\/callback$/);
    // both machines named, both approved with the OIDC bearer, nothing else approved
    assert.deepEqual(w.idp.seen.deviceNames, ["desk@WORKSTATION", "awnix@WORKSTATION"]);
    assert.deepEqual(w.idp.seen.approved, ["U0-CODE", "U1-CODE"]);

    const events = [];
    const answers = { mode: "adopt", name: "david", adoptHome: "/var/mnt/fleet-src/home/david", uid: 1000, gid: 1000,
      password: "correct horse battery", sudo: "password", packs: ["customer-core"], inference: { backend: "local" } };
    const res = await w.wiz.apply(answers, (e) => events.push(e));
    assert.equal(answers.password, "", "the plaintext must be dropped after hashing");
    assert.equal(res.user, "david");
    assert.equal(res.needsRestart, true);

    // the password crossed ONLY as stdin of openssl; the seed carries the hash
    const ossl = w.calls.find((c) => c.cmd[0] === "openssl");
    assert.deepEqual(ossl.cmd, ["openssl", "passwd", "-6", "-stdin"]);
    assert.equal(ossl.input, "correct horse battery\n");
    const seedCall = w.calls.find((c) => c.cmd[0] === "install" && c.cmd.at(-1) === SEED_PATH);
    const seed = JSON.parse(seedCall.input);
    assert.equal(seed.user.password_hash, "$6$abc$HASHEDVALUE");
    assert.equal(seed.user.password, undefined);
    assert.equal(seed.user.sudo, "password");
    assert.equal(seed.login.mode, "token_file");
    assert.equal(seed.user.adopt_home, "/var/mnt/fleet-src/home/david");
    const tokCall = w.calls.find((c) => c.cmd[0] === "install" && c.cmd.at(-1) === TOKEN_PATH);
    assert.deepEqual(tokCall.cmd.slice(0, 8), ["install", "-D", "-m", "600", "-o", "root", "-g", "root"]);
    assert.equal(JSON.parse(tokCall.input).access_token, AWNIX_TOKEN);
    assert.ok(w.calls.some((c) => c.cmd[0] === "install" && c.cmd.at(-1) === DESK_PRESENT));
    assert.ok(w.calls.some((c) => c.host && c.cmd.join(" ") === "--manage awnix --set-default-user david"));

    // Windows side: adk's AuthStore with the DESK session (not the awnix one)
    const auth = JSON.parse(fs.readFileSync(path.join(w.home, ".aither", "auth.json"), "utf8"));
    assert.equal(auth.version, 1);
    assert.equal(auth.profiles.portal.access_token, DESK_TOKEN);

    // THE invariant: no token in any argv, event, or log line -- ever
    const everyArgv = JSON.stringify(w.calls.map((c) => c.cmd));
    for (const t of [OIDC_TOKEN, DESK_TOKEN, AWNIX_TOKEN]) {
      assert.equal(everyArgv.includes(t), false, `token in argv: ${t}`);
      assert.equal(JSON.stringify(events).includes(t), false, `token in a progress event: ${t}`);
      assert.equal(w.logs.join("\n").includes(t), false, `token in a log line: ${t}`);
    }
    assert.ok(events.some((e) => e.event === "step" && e.note === "stored [redacted]"));
    // the OIDC bearer never went into awnix at all
    assert.equal(JSON.stringify(w.calls).includes(OIDC_TOKEN), false);
    // the maintenance lock is released after apply
    assert.equal(fs.existsSync(path.join(w.home, "maint.lock")), false);

    const rows = await w.wiz.verify();
    const byId = Object.fromEntries(rows.map((r) => [r.id, r]));
    assert.equal(byId["default-user"].ok, true);
    assert.equal(byId.uid.ok, true);
    assert.equal(byId.sudo.ok, true, "password sudo: sudo -n must FAIL");
    assert.equal(byId.daemon.ok, true);
    assert.equal(byId["signed-in"].ok, true);
    assert.equal(byId.packs.ok, true);
    assert.equal(byId["windows-auth"].ok, true);
    assert.equal(byId.backend.ok, null, "local backend is could-not-judge, never green");
  } finally {
    await w.idp.close();
  }
});

test("all loopback ports busy -> device flow opened in the browser, still no typing", async () => {
  const blocker = http.createServer(() => {});
  await new Promise((r) => blocker.listen(0, "127.0.0.1", r));
  const busy = blocker.address().port;
  const w = await wizardWith({ ports: [busy] });
  try {
    // The fake browser "approves" the device link by having the IdP mark it authorized.
    w.wiz.d.openExternal = async (url) => {
      w.browser.opened.push(url);
      const uc = new URL(url).searchParams.get("user_code");
      await fetch(`${w.idp.base}/auth/device/authorize?user_code=${uc}`, { method: "POST", headers: { Authorization: `Bearer ${OIDC_TOKEN}` } });
    };
    const fallbacks = [];
    w.wiz.on("signin-fallback", (e) => fallbacks.push(e.reason));
    const who = await w.wiz.signIn();
    assert.deepEqual(fallbacks, ["ports_busy"]);
    assert.equal(who.via, "device");
    assert.match(w.browser.opened[0], /\/link\?user_code=/);
  } finally {
    await w.idp.close();
    await new Promise((r) => blocker.close(r));
  }
});

test("a denied or forged sign-in is refused", async () => {
  for (const mode of ["deny", "badnonce"]) {
    const w = await wizardWith({ idp: { mode } });
    try {
      await assert.rejects(w.wiz.signIn(), (e) => e instanceof oidc.SignInError);
      assert.equal(w.wiz.sessions, null);
      assert.deepEqual(w.idp.seen.approved, [], "no machine session may be approved");
    } finally {
      await w.idp.close();
    }
  }
});

test("the loopback listener answers only /callback with the right state and Host", async () => {
  const lb = await oidc.listenLoopback({ ports: [0] });
  try {
    const p = lb.waitForCode({ state: "S1", timeoutMs: 3000 });
    const base = `http://127.0.0.1:${lb.port}`;
    assert.equal((await fetch(`${base}/other?code=x&state=S1`)).status, 404);
    assert.equal((await fetch(`${base}/callback?code=x&state=WRONG`)).status, 400);
    const r = await new Promise((resolve) => {
      http.get({ host: "127.0.0.1", port: lb.port, path: "/callback?code=x&state=S1", headers: { Host: "evil.example:80" } },
        (res) => { res.resume(); resolve(res.statusCode); });
    });
    assert.equal(r, 404, "a rebinding Host header is refused");
    const ok = await fetch(`${base}/callback?code=THECODE&state=S1`);
    assert.equal(ok.status, 200);
    assert.match(await ok.text(), /return to AitherOS/);
    assert.equal(await p, "THECODE");
  } finally {
    await lb.close();
  }
});

test("an engine error surfaces as a failed apply and the lock is released", async () => {
  const w = await wizardWith({ runner: { failApply: "/var/mnt/fleet-src is not mounted" } });
  try {
    await w.wiz.signIn();
    await assert.rejects(w.wiz.apply({ mode: "create", name: "david", password: "longenough1", sudo: "password" }),
      /not mounted/);
    assert.equal(fs.existsSync(path.join(w.home, "maint.lock")), false);
    assert.ok(w.calls.some((c) => c.cmd[0] === "rm" && c.cmd.includes(TOKEN_PATH)), "tmpfs token removed on failure");
  } finally {
    await w.idp.close();
  }
});

test("an old image is detected before anything runs", async () => {
  const w = await wizardWith({ runner: { caps: ["seed"] } });
  try {
    const pre = await w.wiz.preflight();
    assert.equal(pre.ready, false);
    assert.ok(pre.status.missingCaps.includes("progress_json"));
    assert.equal(w.calls.some((c) => c.cmd.includes("--seed")), false);
  } finally {
    await w.idp.close();
  }
});

test("buildSeed: password sudo needs a password; NOPASSWD and locked are explicit opt-ins", () => {
  assert.throws(() => buildSeed({ mode: "create", name: "alice" }), /set a password/);
  assert.throws(() => buildSeed({ mode: "create", name: "alice", locked: true }), /passwordless/);
  assert.throws(() => buildSeed({ mode: "create", name: "Bad Name", sudo: "nopasswd" }), /user name/);
  assert.throws(() => buildSeed({ mode: "adopt", name: "david", adoptHome: "/x/home/david" }), /set a password/,
    "adopting a home whose ACCOUNT does not exist yet has no password to keep");
  const keep = buildSeed({ mode: "adopt", name: "david", adoptHome: "/var/mnt/fleet-src/home/david", uid: 1000, gid: 1000,
    accountExists: true });
  assert.equal(keep.user.login_password, "keep");
  assert.equal(keep.user.sudo, "password");
  assert.equal(keep.user.adopt_gid, 1000);
  const locked = buildSeed({ mode: "create", name: "alice", sudo: "nopasswd", locked: true });
  assert.equal(locked.user.login_password, "locked");
  const hashed = buildSeed({ mode: "create", name: "alice" }, { passwordHash: "$6$x$y" });
  assert.equal(hashed.user.password_hash, "$6$x$y");
  assert.equal(hashed.capability_packs[0], "aither-core");
  assert.throws(() => buildSeed({ name: "a", sudo: "nopasswd", inference: { backend: "mesh", url: "javascript:x" } }), /http/);
});

test("mergeAuthStore keeps other profiles and writes adk's shape", () => {
  const prev = JSON.stringify({ version: 1, active_profile: "other", profiles: { other: { access_token: "o" } } });
  const out = JSON.parse(mergeAuthStore(prev, { access_token: "t", user: { username: "d" } }, "https://idp/identity"));
  assert.equal(out.active_profile, "portal");
  assert.equal(out.profiles.other.access_token, "o");
  assert.equal(out.profiles.portal.access_token, "t");
});

test("WslRunner builds argv with --exec and never a shell string", () => {
  const r = new WslRunner({ distro: "awnix" });
  assert.deepEqual(r.argv(["aither-setup", "--probe", "--json"]), ["-d", "awnix", "-u", "root", "--exec", "aither-setup", "--probe", "--json"]);
  assert.deepEqual(r.argv(["whoami"], { user: null }), ["-d", "awnix", "--exec", "whoami"]);
});

test("renewal is due 7 days before expiry", () => {
  const now = Date.parse("2026-10-01T00:00:00Z");
  assert.equal(SetupWizard.needsRenewal("2026-10-05T00:00:00Z", now), true);
  assert.equal(SetupWizard.needsRenewal("2026-10-20T00:00:00Z", now), false);
  assert.equal(SetupWizard.needsRenewal("", now), false);
});

test("maintenance lock refuses while fresh and only removes its own", async () => {
  const home = tmpHome();
  const file = path.join(home, "l");
  fs.writeFileSync(file, "{}");
  const a = maintenanceLock({ file });
  assert.equal(await a.acquire(), false);
  await a.release();
  assert.ok(fs.existsSync(file), "a lock we did not take is never removed");
  fs.unlinkSync(file);
  assert.equal(await a.acquire(), true);
  await a.release();
  assert.equal(fs.existsSync(file), false);
});

test("the door is everywhere: Start menu, tray, palette, jump list, --setup", () => {
  const reg = require("./command-registry.cjs");
  const cmd = reg.byId("setup.open");
  assert.ok(cmd, "no setup.open command");
  // Off the tray since 2026-10-03; it offers itself once (setup-auto-offered.json)
  // and is otherwise the palette, the jump list, the Start menu and --setup.
  for (const s of ["palette", "jumplist"]) assert.ok(cmd.surfaces.includes(s), s);
  const main = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  assert.match(main, /case "setup\.open":/);
  assert.match(main, /argv\.includes\("--setup"\)/);
  const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "package.json"), "utf8"));
  assert.equal(pkg.build.nsis.include, "build/installer.nsh");
  const nsh = fs.readFileSync(path.join(__dirname, "..", "build", "installer.nsh"), "utf8");
  assert.ok(nsh.includes('"$SMPROGRAMS\\Set up AitherOS.lnk" "$INSTDIR\\${APP_EXECUTABLE_FILENAME}" "--setup"'),
    "the Start-menu shortcut must launch the desk with --setup");
  assert.ok(pkg.build.win.extraResources.some((r) => r.to === "aither-setup/aither-setup.py"));
});

test("the setup page is sandboxed, names no colour and never asks for a token", () => {
  const html = fs.readFileSync(path.join(__dirname, "setup-window.html"), "utf8");
  const style = (html.match(/<style>[\s\S]*?<\/style>/) || [""])[0];
  assert.deepEqual(style.match(/#[0-9a-fA-F]{3,8}\b/g) || [], []);
  assert.match(html, /Content-Security-Policy" content="default-src 'none'/);
  assert.doesNotMatch(html, /innerHTML/);
  assert.doesNotMatch(html, /access_token|device_code/);
  const win = fs.readFileSync(path.join(__dirname, "setup-window.cjs"), "utf8");
  assert.match(win, /contextIsolation: true, nodeIntegration: false, sandbox: true/);
  assert.match(win, /setWindowOpenHandler\(\(\) => \(\{ action: "deny" \}\)\)/);
});

// ---- review fixes (2026-09-28) -------------------------------------------------------
const { fallbackCycle, MOUNT_ASSERT, ATTACH_TASK } = require("./awnix-provision.cjs");

function scriptedRunner(results) {
  const calls = [];
  const next = (key) => {
    const r = results[key];
    return typeof r === "function" ? r() : (r || { code: 0, stdout: "", stderr: "" });
  };
  return {
    calls, kind: "wsl", distro: "awnix",
    run: async (cmd) => { calls.push({ in: true, cmd }); return next(cmd[0] === "sh" ? "assert" : cmd[0]); },
    host: async (args) => { calls.push({ host: true, cmd: args }); return next("host"); },
  };
}
function scriptedExec(results) {
  const calls = [];
  return { calls, fn: async (exe, args) => { calls.push([exe, ...args]); return results[args[0]] || { code: 0, stdout: "", stderr: "" }; } };
}

test("fallback restart with the data-disk task: end -> terminate -> run task -> assert mounts", async () => {
  const runner = scriptedRunner({});
  const ex = scriptedExec({});
  const order = [];
  const origRun = runner.run; const origHost = runner.host; const origExec = ex.fn;
  runner.run = async (c) => { order.push(c[0] === "sh" ? "assert" : c[0]); return origRun(c); };
  runner.host = async (a) => { order.push(a[0]); return origHost(a); };
  const exec = async (e, a) => { order.push(a[0]); return origExec(e, a); };
  const r = await fallbackCycle({ runner, execFile: exec });
  assert.equal(r.ok, true);
  assert.equal(r.dataDisk, true);
  assert.deepEqual(order, ["/query", "/end", "--terminate", "/run", "assert"]);
  assert.ok(MOUNT_ASSERT.includes("mountpoint -q $d") && MOUNT_ASSERT.includes("/var/lib/containers"));
  assert.ok(ex.calls.every((c) => c.includes(ATTACH_TASK)));
});

test("fallback restart: data disk missing after boot is a FAILED restart, never ok", async () => {
  const runner = scriptedRunner({ assert: { code: 42, stdout: "", stderr: "" } });
  const ex = scriptedExec({});
  const r = await fallbackCycle({ runner, execFile: ex.fn });
  assert.equal(r.ok, false);
  assert.equal(r.dataDisk, false);
  assert.match(r.error, /data disk is not mounted/);
});

test("fallback restart: the attach task will not start -> refuse before booting awnix", async () => {
  const runner = scriptedRunner({});
  const ex = scriptedExec({ "/run": { code: 1, stdout: "", stderr: "denied" } });
  const r = await fallbackCycle({ runner, execFile: ex.fn });
  assert.equal(r.ok, false);
  assert.equal(runner.calls.some((c) => c.in), false, "awnix must not be booted without its data disk");
});

test("fallback restart without the task (a customer): terminate + boot, no attach step", async () => {
  const runner = scriptedRunner({ systemctl: { code: 0, stdout: "running\n", stderr: "" } });
  const ex = scriptedExec({ "/query": { code: 1, stdout: "", stderr: "not found" } });
  const r = await fallbackCycle({ runner, execFile: ex.fn });
  assert.equal(r.ok, true);
  assert.equal(ex.calls.some((c) => c.includes("/run") || c.includes("/end")), false);
  assert.equal(runner.calls.some((c) => c.cmd[0] === "sh"), false);
});

test("a failed apply keeps desk-present (the [oobe] terminal must not start its own setup)", async () => {
  const calls = [];
  const runner = {
    kind: "wsl", distro: "awnix",
    run: async (cmd) => {
      calls.push(cmd);
      if (cmd[0] === "openssl") return { code: 0, stdout: "$6$abc$HASHEDVALUE\n", stderr: "" };
      if (cmd.includes("--seed")) return { code: 1, stdout: JSON.stringify({ event: "error", message: "boom" }) + "\n", stderr: "" };
      return { code: 0, stdout: "", stderr: "" };
    },
    host: async () => ({ code: 0, stdout: "", stderr: "" }),
  };
  const prov = new Provisioner({ runner });
  const wiz = new SetupWizard({ runner, provisioner: prov });
  wiz.sessions = { desk: { access_token: "d-token-12345678" }, awnix: { access_token: "a-token-12345678" } };
  await assert.rejects(wiz.apply({ name: "david", password: "correct horse", sudo: "password" }));
  const rms = calls.filter((c) => c[0] === "rm");
  assert.ok(rms.length > 0, "staging must be cleared");
  assert.equal(rms.some((c) => c.includes(DESK_PRESENT)), false, "desk-present removed by a failed apply");
  assert.ok(rms.some((c) => c.includes(TOKEN_PATH)), "the one-shot token must be removed");
});

test("buildSeed carries validated local brain preset, model id, and companions", () => {
  const s = buildSeed({
    name: "david", sudo: "nopasswd", locked: true,
    inference: { backend: "local", preset: "assistant", model: "loyal-6gb", companions: ["vision", "voice", "vision", "bogus"] },
  });
  assert.deepEqual(s.inference, {
    backend: "local", preset: "assistant", model: "loyal-6gb", companions: ["vision", "voice"],
  });
  // Omitted preset/companions keeps legacy shape intact
  const legacy = buildSeed({ name: "david", sudo: "nopasswd", locked: true, inference: { backend: "local" } });
  assert.deepEqual(legacy.inference, { backend: "local" });
  // Unknown preset or malformed model id throws WizardError
  assert.throws(() => buildSeed({ name: "david", sudo: "nopasswd", locked: true, inference: { backend: "local", preset: "galaxy-brain" } }), /unknown brain preset/);
  assert.throws(() => buildSeed({ name: "david", sudo: "nopasswd", locked: true, inference: { backend: "local", model: "../bad" } }), /invalid model id/);
  // setup-window.html carries the preset picker without innerHTML
  const html = fs.readFileSync(path.join(__dirname, "setup-window.html"), "utf8");
  assert.match(html, /local-brain-box/);
  assert.match(html, /value="flagship"/);
  assert.match(html, /value="assistant"/);
  assert.doesNotMatch(html, /innerHTML/);
});

// ---- AUI-03 / AUI-06 / AUI-07: Offline skip-login, macOS DarwinRunner, Auth Order & Packaging ----
const { DarwinRunner, createRunnerForPlatform } = require("./awnix-provision.cjs");
const { resolveAuthProfile, WizardError } = require("./setup-wizard.cjs");

test("apply without sign-in still rejects with not_signed_in unless explicitly skipped", async () => {
  const runner = scriptedRunner({});
  const wiz = new SetupWizard({ runner, homeDir: tmpHome() });
  await assert.rejects(
    wiz.apply({ mode: "create", name: "alice", password: "longenough1", sudo: "password" }),
    (err) => err instanceof WizardError && err.code === "not_signed_in"
  );
});

test("offline / skip-login flow passes login.mode=skip without writing auth.json or TOKEN_PATH", async () => {
  const staged = {};
  const runner = {
    kind: "wsl", distro: "awnix",
    run: async (cmd, opts = {}) => {
      if (cmd[0] === "openssl") return { code: 0, stdout: "$6$salt$HASHEDVALUE\n", stderr: "" };
      if (cmd[0] === "install") {
        staged[cmd[cmd.length - 1]] = opts.input;
        return { code: 0, stdout: "", stderr: "" };
      }
      if (cmd.includes("--seed")) {
        const done = { event: "done", user: "alice", uid: 1000, sudo_mode: "password", signed_in: false, needs_restart: false, restart_reasons: [] };
        if (opts.onStdoutLine) opts.onStdoutLine(JSON.stringify(done));
        return { code: 0, stdout: JSON.stringify(done) + "\n", stderr: "" };
      }
      if (cmd[0] === "id") return { code: 0, stdout: "1000\n", stderr: "" };
      if (cmd[0] === "cat" && cmd[1].endsWith("packs.json")) return { code: 0, stdout: JSON.stringify({ capability_profiles: ["aither-core"], packs: ["aither-core"] }), stderr: "" };
      if (cmd[0] === "cat" && cmd[1].endsWith("agent.env")) return { code: 0, stdout: "AITHER_LLM_BACKEND=local\n", stderr: "" };
      return { code: 0, stdout: "active\n", stderr: "" };
    },
    host: async () => ({ code: 0, stdout: "", stderr: "" }),
  };

  for (const mode of ["flag", "loginMode", "method"]) {
    const h = tmpHome();
    for (const k of Object.keys(staged)) delete staged[k];
    const wiz = new SetupWizard({ runner, homeDir: h, platform: "linux" });
    if (mode === "method") {
      const ident = wiz.skipSignIn();
      assert.equal(ident.skipped, true);
    }
    const ans = {
      mode: "create", name: "alice", password: "longenough1", sudo: "password",
      inference: { backend: "local" },
      ...(mode === "flag" ? { skipLogin: true } : {}),
      ...(mode === "loginMode" ? { loginMode: "skip" } : {}),
    };
    const res = await wiz.apply(ans);
    assert.equal(res.skippedLogin, true);
    const seed = JSON.parse(staged["/run/aither-setup/seed.json"]);
    assert.deepEqual(seed.login, { mode: "skip" });
    assert.deepEqual(seed.capability_packs, ["aither-core"]);
    assert.equal(staged[TOKEN_PATH], undefined, "TOKEN_PATH must never be written on skip-login");
    assert.equal(fs.existsSync(path.join(h, ".aither", "auth.json")), false, "auth.json must not be created when skipped");
    const rows = await wiz.verify();
    const authRow = rows.find((r) => r.id === "windows-auth");
    assert.ok(authRow);
    assert.equal(authRow.ok, null);
    assert.match(authRow.detail, /skipped/i);
  }
});

test("createRunnerForPlatform and macOS DarwinRunner offline & signed-in local-config flows", async () => {
  assert.ok(createRunnerForPlatform("darwin") instanceof DarwinRunner);
  assert.ok(createRunnerForPlatform("linux") instanceof LocalRunner);
  assert.ok(createRunnerForPlatform("win32") instanceof WslRunner);
  assert.equal(createRunnerForPlatform("freebsd"), null);

  // 1. macOS offline (skip-login) flow
  const macHome = tmpHome();
  const catJson = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "vendor", "aither-setup", "aither-setup.json"), "utf8"));
  const runner = new DarwinRunner({
    homeDir: macHome,
    user: "alice",
    hostname: "macbook.local",
    arch: "arm64",
    which: (cmd) => (cmd === "awsh" ? "/usr/local/bin/awsh" : ""),
    catalogue: {
      default: catJson.default_capability_profiles,
      profiles: Object.entries(catJson.capability_profiles).map(([id, v]) => ({ id, title: v.title })),
      raw: catJson,
    },
  });
  const wiz = new SetupWizard({ runner, homeDir: macHome, platform: "darwin" });
  const pre = await wiz.preflight();
  assert.equal(pre.ready, true);
  assert.equal(pre.probe.platform, "darwin");
  assert.equal(pre.probe.gpu, true);
  assert.equal(pre.probe.suggestion.mode, "local");

  const applied = await wiz.apply({
    mode: "local", name: "alice", skipLogin: true, packs: ["aither-core"],
    inference: { backend: "local", preset: "flagship" },
  });
  assert.equal(applied.needsRestart, false);
  assert.equal(applied.skippedLogin, true);

  const envFile = path.join(macHome, ".config", "aither", "agent.env");
  const packsFile = path.join(macHome, ".aither", "packs.json");
  const setupFile = path.join(macHome, ".aither", "setup.json");
  for (const f of [envFile, packsFile, setupFile]) {
    assert.equal(fs.existsSync(f), true, `missing ${f}`);
    if (process.platform !== "win32") {
      assert.equal(fs.statSync(f).mode & 0o777, 0o600);
    }
  }
  assert.equal(fs.existsSync(path.join(macHome, ".aither", "auth.json")), false);
  const packsDoc = JSON.parse(fs.readFileSync(packsFile, "utf8"));
  assert.deepEqual(packsDoc.packs, ["aither-core", "core-tools", "core-skills", "secrets-pack"]);
  const setupDoc = JSON.parse(fs.readFileSync(setupFile, "utf8"));
  assert.equal(setupDoc.platform, "darwin");
  assert.equal(setupDoc.signed_in, false);
  assert.equal(setupDoc.needs_restart, false);

  const rows = await wiz.verify();
  const byId = Object.fromEntries(rows.map((r) => [r.id, r]));
  assert.equal(byId.setup.ok, true);
  assert.equal(byId.packs.ok, true);
  assert.equal(byId.awsh.ok, true);
  assert.equal(byId["windows-auth"].ok, null);

  // 2. macOS signed-in flow writes 0600 ~/.aither/auth.json
  const macHome2 = tmpHome();
  const runner2 = new DarwinRunner({ homeDir: macHome2, user: "alice", hostname: "macbook.local", arch: "arm64", which: () => "" });
  const wiz2 = new SetupWizard({ runner: runner2, homeDir: macHome2, platform: "darwin" });
  wiz2.sessions = {
    desk: { access_token: "tok_mac_desk_12345678", user: { username: "alice" } },
    awnix: { access_token: "tok_mac_awnix_12345678", user: { username: "alice" } },
  };
  await wiz2.apply({ mode: "local", name: "alice", packs: ["aither-core"], inference: { backend: "local" } });
  const authPath = path.join(macHome2, ".aither", "auth.json");
  assert.equal(fs.existsSync(authPath), true);
  if (process.platform !== "win32") {
    assert.equal(fs.statSync(authPath).mode & 0o777, 0o600);
  }
  const rows2 = await wiz2.verify();
  assert.equal(rows2.find((r) => r.id === "windows-auth").ok, true);
});

test("resolveAuthProfile obeys Interface Contract §1 order (active_profile -> portal -> cloud -> local -> URL-keyed)", () => {
  const store = {
    version: 1,
    active_profile: "custom",
    profiles: {
      "api.aitherium.com": { access_token: "tok_url" },
      local: { access_token: "tok_local" },
      cloud: { access_token: "tok_cloud" },
      portal: { access_token: "tok_portal" },
      custom: { access_token: "tok_custom" },
    },
  };
  assert.equal(resolveAuthProfile(store).name, "custom");

  delete store.profiles.custom;
  assert.equal(resolveAuthProfile(store).name, "portal");

  delete store.profiles.portal;
  assert.equal(resolveAuthProfile(store).name, "cloud");

  delete store.profiles.cloud;
  assert.equal(resolveAuthProfile(store).name, "local");
  assert.equal(resolveAuthProfile(store, { allowLocal: false }).name, "api.aitherium.com");
});

test("packaging, pack slugs, offline UI copy, license alignment, and setup-window portability", () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "package.json"), "utf8"));
  assert.equal(pkg.license, "LicenseRef-MITNC-1.0");
  assert.ok(pkg.build.linux.extraResources.some((r) => r.to === "aither-setup/aither-setup.py"));
  assert.ok(pkg.build.linux.extraResources.some((r) => r.to === "aither-setup/aither-setup.json"));
  assert.ok(pkg.build.mac.extraResources.some((r) => r.to === "aither-setup/aither-setup.json"));

  const seed = buildSeed({ name: "alice", sudo: "nopasswd", locked: true });
  assert.deepEqual(seed.capability_packs, ["aither-core"]);

  const html = fs.readFileSync(path.join(__dirname, "setup-window.html"), "utf8");
  assert.match(html, /Skip sign-in \(Local-Only\)/);
  assert.match(html, /api\.skipSignIn/);
  assert.doesNotMatch(html, /customer-core/);

  const preloadSrc = fs.readFileSync(path.join(__dirname, "setup-preload.cjs"), "utf8");
  assert.match(preloadSrc, /skipSignIn:\s*\(\)\s*=>\s*ipcRenderer\.invoke\("desk:setup-skip-signin"\)/);

  const winSrc = fs.readFileSync(path.join(__dirname, "setup-window.cjs"), "utf8");
  assert.doesNotMatch(winSrc, /AitherOS-Fresh/);
  assert.match(winSrc, /function catalogueSource\(/);

  const setupPyPath = path.join(__dirname, "..", "vendor", "aither-setup", "aither-setup.py");
  if (process.platform !== "win32") {
    assert.ok((fs.statSync(setupPyPath).mode & 0o111) !== 0, "vendored aither-setup.py must be executable");
  }

  const themePkg = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "..", "packages", "awkit-theme", "package.json"), "utf8"));
  assert.equal(themePkg.license, "LicenseRef-MITNC-1.0");
  assert.equal(themePkg.exports["./awkit-vars.css"], "./awkit-vars.css");
  assert.equal(themePkg.exports["."], "./ThemeProvider.tsx");
});

test("UI-02: preflight detects wslMissing and distroMissing without offering installEngine", async () => {
  // 1. WSL executable missing (code 127 / ENOENT)
  {
    const w = await wizardWith({ runner: { hostList: { code: 127, stdout: "", stderr: "spawn wsl.exe ENOENT" } } });
    try {
      const pre = await w.wiz.preflight();
      assert.equal(pre.ready, false);
      assert.equal(pre.wslMissing, true);
      assert.equal(pre.distroMissing, false);
      assert.equal(pre.canInstallEngine, false);
      assert.equal(pre.installCommand, AWNIX_INSTALL_COMMAND);
      assert.equal(pre.altInstallCommand, AWNIX_ALT_INSTALL_COMMAND);
      assert.equal(w.calls.some((c) => !c.host), false, "must not probe inside distro when WSL is missing");
    } finally {
      await w.idp.close();
    }
  }
  // 2. WSL present with UTF-16LE NUL bytes listing Ubuntu only (awnix missing)
  {
    const utf16Ubuntu = "Ubuntu\r\n".split("").join("\0") + "\0";
    const w = await wizardWith({ runner: { hostList: { code: 0, stdout: utf16Ubuntu, stderr: "" } } });
    try {
      const pre = await w.wiz.preflight();
      assert.equal(pre.ready, false);
      assert.equal(pre.wslMissing, false);
      assert.equal(pre.distroMissing, true);
      assert.equal(pre.distro, "awnix");
      assert.equal(pre.canInstallEngine, false);
      assert.equal(pre.installCommand, "irm https://aitherium.com/awnix.ps1 | iex");
      assert.equal(pre.altInstallCommand, "irm https://a30.run/goodbye | iex");
      assert.equal(w.calls.some((c) => !c.host), false, "must not run inside missing distro");
    } finally {
      await w.idp.close();
    }
  }
  // 3. WSL reports "no installed distributions" (exits non-zero) -> distroMissing, not wslMissing
  {
    const w = await wizardWith({
      runner: { hostList: { code: 1, stdout: "", stderr: "Windows Subsystem for Linux has no installed distributions." } },
    });
    try {
      const pre = await w.wiz.preflight();
      assert.equal(pre.ready, false);
      assert.equal(pre.wslMissing, false);
      assert.equal(pre.distroMissing, true);
      assert.equal(pre.canInstallEngine, false);
    } finally {
      await w.idp.close();
    }
  }
  // 4. UTF-16LE NUL-padded awnix listing succeeds
  {
    const utf16Awnix = "awnix\r\n".split("").join("\0") + "\0";
    const w = await wizardWith({ runner: { hostList: { code: 0, stdout: utf16Awnix, stderr: "" } } });
    try {
      const pre = await w.wiz.preflight();
      assert.equal(pre.ready, true);
    } finally {
      await w.idp.close();
    }
  }
});

test("UI-02: setup-window.html inspects installEngine result and uses canonical aitherium.com URLs", () => {
  const html = fs.readFileSync(path.join(__dirname, "setup-window.html"), "utf8");
  assert.match(html, /const ir = await api\.installEngine\(\)/);
  assert.match(html, /if \(!ir \|\| !ir\.ok\)/);
  assert.match(html, /https:\/\/aitherium\.com\/awnix\.ps1/);
  assert.doesNotMatch(html, /get\.aitherium\.com\/awnix\.ps1/);
});

test("UI-04: isAwnixHost and resolveSetupTarget route macOS and standard Linux to local-stack", () => {
  const fakeFs = (content) => ({
    readFileSync: () => {
      if (content === null) throw new Error("ENOENT");
      return content;
    },
  });
  assert.equal(isAwnixHost({ platform: "darwin", fsImpl: fakeFs("ID=awnix\n"), which: () => "/usr/bin/aither-setup" }), false);
  assert.equal(isAwnixHost({ platform: "win32", fsImpl: fakeFs("ID=awnix\n"), which: () => "/usr/bin/aither-setup" }), false);
  assert.equal(isAwnixHost({ platform: "linux", fsImpl: fakeFs('ID=ubuntu\nNAME="Ubuntu"\n'), which: () => "" }), false);
  assert.equal(isAwnixHost({ platform: "linux", fsImpl: fakeFs('ID=fedora\nVARIANT_ID=workstation\n'), which: () => "" }), false);
  assert.equal(isAwnixHost({ platform: "linux", fsImpl: fakeFs('ID=arch\n'), which: () => "" }), false);
  assert.equal(isAwnixHost({ platform: "linux", fsImpl: fakeFs('ID=awnix\nNAME="awnix"\n'), which: () => "" }), true);
  assert.equal(isAwnixHost({ platform: "linux", fsImpl: fakeFs('ID=fedora\nVARIANT_ID=awnix\n'), which: () => "" }), true);
  assert.equal(isAwnixHost({ platform: "linux", fsImpl: fakeFs(null), which: (b) => (b === "aither-setup" ? "/usr/bin/aither-setup" : "") }), true);

  assert.equal(resolveSetupTarget({ platform: "win32" }), "setup-wizard");
  assert.equal(resolveSetupTarget({ platform: "darwin" }), "local-stack");
  assert.equal(resolveSetupTarget({ platform: "linux", isAwnix: false }), "local-stack");
  assert.equal(resolveSetupTarget({ platform: "linux", isAwnix: true }), "setup-wizard");
});

test("UI-04: LocalRunner avoids pkexec for read-only preflight probes and Linux build bundles vendor/aither-setup", async () => {
  const seenExes = [];
  const spawnImpl = (exe, args) => {
    seenExes.push({ exe, args });
    const EventEmitter = require("node:events");
    const { PassThrough } = require("node:stream");
    const child = new EventEmitter();
    child.stdout = new PassThrough();
    child.stderr = new PassThrough();
    child.stdin = new PassThrough();
    setImmediate(() => {
      if (exe === "aither-setup" && args[0] === "--status") {
        child.stdout.write(JSON.stringify({ configured: false, caps: ["seed", "progress_json", "probe", "sudo_mode", "login_password"] }) + "\n");
      } else if (exe === "aither-setup" && args[0] === "--probe") {
        child.stdout.write(JSON.stringify({ configured: false, suggestion: { mode: "create" } }) + "\n");
      } else if (exe === "openssl" && args[0] === "passwd") {
        child.stdout.write("$6$testsalt$HASHEDPW\n");
      }
      child.stdout.end();
      child.stderr.end();
      child.emit("close", exe === "test" ? 1 : 0);
    });
    return child;
  };
  const runner = new LocalRunner({ spawnImpl });
  const prov = new Provisioner({ runner });
  await prov.resolveEngine();
  const st = await prov.status();
  assert.equal(st.ok, true);
  const pr = await prov.probe();
  assert.equal(pr.configured, false);
  const hashed = await prov.hashPassword("correct horse battery");
  assert.equal(hashed, "$6$testsalt$HASHEDPW");
  assert.equal(seenExes.some((c) => c.exe === "pkexec"), false, "read-only preflight probes and hashPassword must never invoke pkexec");

  const pkg = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "package.json"), "utf8"));
  assert.ok(pkg.build.linux.extraResources.some((r) => r.to === "aither-setup/aither-setup.py"));
  assert.ok(pkg.build.linux.extraResources.some((r) => r.to === "aither-setup/aither-setup.json"));

  const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const localStackInit = mainSrc.indexOf("localStack = createLocalStackWindow(");
  const setupDispatch = mainSrc.indexOf('if (process.argv.includes("--setup")) runCommand("setup.open")');
  assert.ok(localStackInit > 0 && setupDispatch > localStackInit, "--setup must dispatch after localStack is initialized");
});

test("T5-B04: parseWslList strips UTF-16LE BOM/NUL/replacement chars and setup-window uses it", () => {
  const { parseWslList } = require("./awnix-provision.cjs");
  const utf16BomAsUtf8 = Buffer.concat([Buffer.from([0xFF, 0xFE]), Buffer.from("awnix\r\nUbuntu\r\n", "utf16le")]).toString("utf8");
  assert.deepEqual(parseWslList(utf16BomAsUtf8), ["awnix", "Ubuntu"]);
  assert.deepEqual(parseWslList("\uFEFFawnix\0\r\n  \r\n"), ["awnix"]);
  const winSrc = fs.readFileSync(path.join(__dirname, "setup-window.cjs"), "utf8");
  assert.match(winSrc, /parseWslList\(l\.stdout\)/);
});

test("T5-B05: Provisioner.verify never passes curl -k/--insecure and rejects invalid base URLs", async () => {
  const curlCalls = [];
  const runner = {
    kind: "local",
    async run(cmd) {
      if (cmd[0] === "curl") {
        curlCalls.push(cmd);
        return { code: 0, stdout: "200", stderr: "" };
      }
      if (cmd[0] === "cat" && cmd[1].endsWith("agent.env")) {
        return { code: 0, stdout: "AITHER_LLM_BASE_URL=https://api.aitherium.com/v1\n", stderr: "" };
      }
      if (cmd[0] === "id") return { code: 0, stdout: "1000\n", stderr: "" };
      if (cmd[0] === "systemctl") return { code: 0, stdout: "active\n", stderr: "" };
      return { code: 0, stdout: "", stderr: "" };
    },
  };
  const prov = new Provisioner({ runner });
  const rows = await prov.verify({ user: "alice", sudoMode: "nopasswd" });
  assert.equal(curlCalls.length, 1);
  assert.equal(curlCalls[0].some((a) => a === "-k" || a === "-sk" || a === "--insecure"), false);
  assert.ok(curlCalls[0].includes("--"), "curl must separate options from URL with --");
  const backendRow = rows.find((r) => r.id === "backend");
  assert.equal(backendRow.ok, true);

  // Crafted flag-injection URL must be rejected without calling curl
  const badCalls = [];
  const badRunner = {
    kind: "local",
    async run(cmd) {
      if (cmd[0] === "curl") badCalls.push(cmd);
      if (cmd[0] === "cat" && cmd[1].endsWith("agent.env")) {
        return { code: 0, stdout: "AITHER_LLM_BASE_URL=--config /etc/passwd\n", stderr: "" };
      }
      return { code: 0, stdout: "", stderr: "" };
    },
  };
  const badRows = await new Provisioner({ runner: badRunner }).verify({ user: "alice", sudoMode: "nopasswd" });
  assert.equal(badCalls.length, 0);
  assert.equal(badRows.find((r) => r.id === "backend").ok, false);
});

test("T5-B02: setup-window IPC handlers reject foreign event.sender across all desk:setup-* channels", async () => {
  const Module = require("node:module");
  const handles = new Map();
  const listeners = new Map();
  let closedCount = 0;
  let openedAwsh = 0;
  const ownWebContents = {
    id: "own-wc",
    send() {},
    setWindowOpenHandler() {},
    on() {},
  };
  const foreignWebContents = { id: "foreign-wc" };
  class FakeBrowserWindow {
    constructor() {
      this.webContents = ownWebContents;
      this._destroyed = false;
    }
    isDestroyed() { return this._destroyed; }
    show() {}
    focus() {}
    once() {}
    on() {}
    loadFile() { return Promise.resolve(); }
    close() { closedCount += 1; this._destroyed = true; }
  }
  const fakeElectron = {
    BrowserWindow: FakeBrowserWindow,
    ipcMain: {
      handle(ch, fn) { handles.set(ch, fn); },
      on(ch, fn) { listeners.set(ch, fn); },
    },
    shell: { openExternal() {} },
    app: { getPath: () => os.tmpdir() },
  };
  const origLoad = Module._load;
  const modPath = require.resolve("./setup-window.cjs");
  delete require.cache[modPath];
  Module._load = function patchedLoad(request, parent, isMain) {
    if (request === "electron") return fakeElectron;
    return origLoad.call(this, request, parent, isMain);
  };
  try {
    const setupWin = require("./setup-window.cjs");
    setupWin.createSetupWindow({ openAwsh: () => { openedAwsh += 1; } });
    const handleChannels = [
      "desk:setup-preflight",
      "desk:setup-install-engine",
      "desk:setup-signin",
      "desk:setup-skip-signin",
      "desk:setup-create-account",
      "setup:joinOrg",
      "desk:setup-apply",
      "desk:setup-restart",
      "desk:setup-verify",
    ];
    for (const ch of handleChannels) {
      assert.ok(handles.has(ch), `missing handler ${ch}`);
      const res = await handles.get(ch)({ sender: foreignWebContents });
      assert.equal(res.ok, false, `${ch} must reject foreign sender`);
      assert.equal(res.code, "forbidden_sender");
    }
    listeners.get("desk:setup-done")({ sender: foreignWebContents });
    listeners.get("desk:setup-close")({ sender: foreignWebContents });
    assert.equal(openedAwsh, 0, "foreign sender must not trigger openAwsh");
    assert.equal(closedCount, 0, "foreign sender must not close setup window");

    // Own webContents IS permitted
    listeners.get("desk:setup-done")({ sender: ownWebContents });
    assert.equal(openedAwsh, 1);
    assert.equal(closedCount, 1);
  } finally {
    Module._load = origLoad;
    delete require.cache[modPath];
  }
});

test("OOBE polish: createAccount opens pinned registration URL and ignores arbitrary args", async () => {
  const opened = [];
  const runner = scriptedRunner({});
  const wiz = new SetupWizard({
    runner,
    openExternal: async (url) => { opened.push(url); },
  });
  const res = await wiz.createAccount("https://evil.example/phish");
  assert.equal(CREATE_ACCOUNT_URL, "https://app.aitherium.com/login?mode=register");
  assert.deepEqual(opened, [CREATE_ACCOUNT_URL]);
  assert.deepEqual(res, { opened: true, url: CREATE_ACCOUNT_URL });

  const noBrowser = new SetupWizard({ runner });
  await assert.rejects(
    noBrowser.createAccount(),
    (err) => err instanceof WizardError && err.code === "no_browser",
  );
});

test("OOBE polish: buildSeed validates optional osTier and omits it when unspecified", () => {
  assert.deepEqual(OS_TIERS, ["homeos", "aitheros", "uprizeos", "fairies"]);

  const omitted = buildSeed({ name: "alice", sudo: "nopasswd", locked: true });
  assert.equal("os_tier" in omitted, false, "os_tier must be omitted when osTier is unspecified");

  const empty = buildSeed({ name: "alice", sudo: "nopasswd", locked: true, osTier: "" });
  assert.equal("os_tier" in empty, false, "os_tier must be omitted when osTier is blank");

  for (const tier of OS_TIERS) {
    const s = buildSeed({ name: "alice", sudo: "nopasswd", locked: true, osTier: tier });
    assert.equal(s.os_tier, tier);
  }

  const normalized = buildSeed({ name: "alice", sudo: "nopasswd", locked: true, osTier: "  HomeOS " });
  assert.equal(normalized.os_tier, "homeos");

  assert.throws(
    () => buildSeed({ name: "alice", sudo: "nopasswd", locked: true, osTier: "mystery-os" }),
    (err) => err instanceof WizardError && err.code === "bad_os_tier",
  );
});

test("OOBE polish: HTML, preload, and window security/UX contracts hold", () => {
  const html = fs.readFileSync(path.join(__dirname, "setup-window.html"), "utf8");
  const style = (html.match(/<style>[\s\S]*?<\/style>/) || [""])[0];
  assert.deepEqual(style.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "zero literal #hex colors in <style>");
  assert.doesNotMatch(html, /innerHTML/);
  assert.doesNotMatch(html, /access_token|device_code/);
  assert.match(html, /Content-Security-Policy" content="default-src 'none'/);

  // Welcome hero + 3 pillars + collapsible system details
  assert.match(html, /Welcome to AitherOS/);
  assert.match(html, /Private On-Device AI/);
  assert.match(html, /Voice &amp; Context Control/);
  assert.match(html, /4 OS Experiences/);
  assert.match(html, /<details class="sys-details"/);

  // Optional Aitherium account 3 choice cards
  assert.match(html, /Stay 100% Local \(No Account Needed\)/);
  assert.match(html, /Create Free Aitherium Account/);
  assert.match(html, /api\.createAccount/);
  assert.match(html, /Step 2: Once you verify your email in the browser, click Sign In with Aitherium below\./);

  // Account step: live avatar, display name, password strength meter, match pill, show/hide toggle
  assert.match(html, /id="acct-avatar"/);
  assert.match(html, /id="display-name"/);
  assert.match(html, /id="pw-strength"/);
  assert.match(html, /id="pw-match"/);
  assert.match(html, /id="pw-toggle"/);
  for (const label of ["Weak", "Fair", "Strong", "Great"]) {
    assert.ok(html.includes(label), `missing password strength label: ${label}`);
  }

  // 4 canonical OS experience tiers
  for (const tier of ["homeos", "aitheros", "uprizeos", "fairies"]) {
    assert.match(html, new RegExp(`name="osTier"\\s+value="${tier}"`), `missing osTier option ${tier}`);
  }

  // Preload & window contracts
  const preloadSrc = fs.readFileSync(path.join(__dirname, "setup-preload.cjs"), "utf8");
  assert.match(preloadSrc, /skipSignIn:\s*\(\)\s*=>\s*ipcRenderer\.invoke\("desk:setup-skip-signin"\)/);
  assert.match(preloadSrc, /createAccount:\s*\(\)\s*=>\s*ipcRenderer\.invoke\("desk:setup-create-account"\)/);

  const winSrc = fs.readFileSync(path.join(__dirname, "setup-window.cjs"), "utf8");
  assert.match(winSrc, /width:\s*880,\s*height:\s*740,\s*minWidth:\s*640,\s*minHeight:\s*580/);
  assert.match(winSrc, /ipcMain\.handle\("desk:setup-create-account",\s*verb\(/);

  // Spelling & LF line-ending check across all setup-* files
  for (const fname of ["setup-window.html", "setup-window.cjs", "setup-wizard.cjs", "setup-preload.cjs"]) {
    const raw = fs.readFileSync(path.join(__dirname, fname));
    assert.equal(raw.includes(Buffer.from("\r\n")), false, `CRLF found in ${fname}`);
    assert.doesNotMatch(raw.toString("utf8"), /\baether/i, `forbidden spelling in ${fname}`);
  }
});

test("UprizeOS 1-Code Join Organization: URL validation, IPC contract, CA/GPO persistence, and UI tokens/CSP", async () => {
  // 1. Strict HTTPS / loopback-HTTP URL validation
  assert.equal(validateJoinServerUrl("https://server.acme.internal/"), "https://server.acme.internal");
  assert.equal(validateJoinServerUrl("http://127.0.0.1:47940/"), "http://127.0.0.1:47940");
  assert.equal(validateJoinServerUrl("http://localhost:47940"), "http://localhost:47940");
  assert.throws(() => validateJoinServerUrl("http://evil.example.com:47940"), (e) => e.code === "bad_server_url");
  assert.throws(() => validateJoinServerUrl("javascript:alert(1)"), (e) => e.code === "bad_server_url");
  assert.throws(() => validateJoinServerUrl("https://user:pass@server.acme.internal"), (e) => e.code === "bad_server_url");

  // 2. End-to-end joinOrg against a fake UprizeOS Server loopback bridge
  const seenBodies = [];
  const srv = http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    if (req.method === "POST" && req.url === "/api/server/join-codes/verify") {
      const body = JSON.parse(raw || "{}");
      seenBodies.push(body);
      if (body.code === "UPRIZE-ACME-GOOD-1234") {
        res.writeHead(200, { "Content-Type": "application/json" });
        res.end(JSON.stringify({
          ok: true,
          verified: true,
          org: "acme",
          org_name: "Acme Corp",
          internal_domain: "acme.internal",
          org_ca_pem: "-----BEGIN CERTIFICATE-----\nMIIFAKECERTDATA\n-----END CERTIFICATE-----\n",
          org_ca_fingerprint: "deadbeef1234",
          zeroauthy_issuer: "https://auth.acme.internal",
          zeroauthy_oidc_url: "https://auth.acme.internal/.well-known/openid-configuration",
          gpo: { ai_routing_mode: "local_first", require_awdit: true, trust_org_ca: true, pinned_apps: ["crm-salescompel"] },
        }));
        return;
      }
      res.writeHead(400, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ ok: false, verified: false, error: "join code has been revoked" }));
      return;
    }
    res.writeHead(404);
    res.end("{}");
  });
  await new Promise((r) => srv.listen(0, "127.0.0.1", r));
  const serverUrl = `http://127.0.0.1:${srv.address().port}`;
  try {
    const home = tmpHome();
    const wiz = new SetupWizard({ runner: scriptedRunner({}), homeDir: home, platform: "linux", hostname: "eng-laptop" });

    // Invalid code format rejected client-side
    await assert.rejects(
      wiz.joinOrg({ code: "bad-code", serverUrl }),
      (e) => e instanceof WizardError && e.code === "bad_join_code",
    );

    // Revoked code rejected by server
    await assert.rejects(
      wiz.joinOrg({ code: "UPRIZE-ACME-REVK-0000", serverUrl }),
      (e) => e instanceof WizardError && e.code === "join_rejected" && /revoked/.test(e.message),
    );

    // Valid code persists CA cert + mode-0600 org-gpo.json & marks skippedLogin=true
    const res = await wiz.joinOrg({ code: "uprize-acme-good-1234", serverUrl });
    assert.equal(res.enrolled, true);
    assert.equal(res.org, "acme");
    assert.equal(res.orgName, "Acme Corp");
    assert.equal(res.internalDomain, "acme.internal");
    assert.equal(res.zeroauthyOidcUrl, "https://auth.acme.internal/.well-known/openid-configuration");
    assert.equal(wiz.skippedLogin, true);
    assert.equal(seenBodies.at(-1).hostname, "eng-laptop");

    const caFile = path.join(home, ".config", "awnix", "org-trust", "acme-ca.crt");
    const gpoFile = path.join(home, ".config", "awnix", "org-gpo.json");
    assert.equal(fs.existsSync(caFile), true);
    assert.match(fs.readFileSync(caFile, "utf8"), /BEGIN CERTIFICATE/);
    assert.equal(fs.existsSync(gpoFile), true);
    if (process.platform !== "win32") {
      assert.equal(fs.statSync(gpoFile).mode & 0o777, 0o600);
    }
    const gpoDoc = JSON.parse(fs.readFileSync(gpoFile, "utf8"));
    assert.equal(gpoDoc.org, "acme");
    assert.equal(gpoDoc.gpo.require_awdit, true);
  } finally {
    await new Promise((r) => srv.close(r));
  }

  // 3. UI & IPC contract checks (0 #hex, 0 innerHTML, strict CSP, setup:joinOrg wired)
  const html = fs.readFileSync(path.join(__dirname, "setup-window.html"), "utf8");
  const style = (html.match(/<style>[\s\S]*?<\/style>/) || [""])[0];
  assert.deepEqual(style.match(/#[0-9a-fA-F]{3,8}\b/g) || [], [], "zero literal #hex colors in <style>");
  assert.doesNotMatch(html, /innerHTML/);
  assert.match(html, /id="join-org-panel"/);
  assert.match(html, /Join an Organization \(UprizeOS Server\)/);
  assert.match(html, /api\.joinOrg/);

  const preloadSrc = fs.readFileSync(path.join(__dirname, "setup-preload.cjs"), "utf8");
  assert.match(preloadSrc, /joinOrg:.*ipcRenderer\.invoke\("setup:joinOrg"/);

  const winSrc = fs.readFileSync(path.join(__dirname, "setup-window.cjs"), "utf8");
  assert.match(winSrc, /ipcMain\.handle\("setup:joinOrg",\s*verb\(/);
});
