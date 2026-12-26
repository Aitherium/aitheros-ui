"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  candidates,
  internalCaBuffer,
  internalCaOptions,
  isInFleetHost,
  internalCaOptionsForHost,
} = require("./internal-ca.cjs");

test("the monorepo layout is tried BEFORE the flattened one, and no literal drive path is in the list", () => {
  const list = candidates({ AITHEROS_ROOT: path.join("X", "root") }, path.join("X", "home"));
  assert.equal(list[0], path.join("X", "root", "AitherOS", "Library", "Data", "tls", "ca-chain.pem"));
  assert.equal(list[1], path.join("X", "root", "Library", "Data", "tls", "ca-chain.pem"));
  assert.ok(list.every((p) => !/^[A-Z]:\\AitherOS-/.test(p)), `operator path leaked: ${list}`);
});

test("DESK_INTERNAL_CA wins, AITHEROS_DATA and ~/.aither follow", () => {
  const list = candidates(
    { DESK_INTERNAL_CA: "explicit.pem", AITHEROS_DATA: path.join("d", "data") },
    path.join("h", "ome"),
  );
  assert.deepEqual(list, [
    "explicit.pem",
    path.join("d", "data", "tls", "ca-chain.pem"),
    path.join("h", "ome", ".aither", "ca-chain.pem"),
  ]);
});

test("AITHER_LIBRARY is tried before a stale AITHEROS_DATA (the Registry row read UNABLE_TO_GET_ISSUER_CERT_LOCALLY)", () => {
  const list = candidates(
    { AITHER_LIBRARY: path.join("L", "Library"), AITHEROS_DATA: path.join("gone", "Data") },
    path.join("h", "ome"),
  );
  assert.deepEqual(list, [
    path.join("L", "Library", "Data", "tls", "ca-chain.pem"),
    path.join("gone", "Data", "tls", "ca-chain.pem"),
    path.join("h", "ome", ".aither", "ca-chain.pem"),
  ]);
});

test("the first READABLE candidate is returned; none readable -> undefined / {}", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-ca-"));
  try {
    const chain = path.join(dir, "AitherOS", "Library", "Data", "tls");
    fs.mkdirSync(chain, { recursive: true });
    fs.writeFileSync(path.join(chain, "ca-chain.pem"), "PEM");
    const env = { DESK_INTERNAL_CA: path.join(dir, "missing.pem"), AITHEROS_ROOT: dir };
    assert.equal(internalCaBuffer(env, dir).toString(), "PEM");
    assert.equal(internalCaOptions(env, dir).ca.toString(), "PEM");
    assert.equal(internalCaBuffer({}, dir), undefined);
    assert.deepEqual(internalCaOptions({}, dir), {});
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("UI-08: zero non-test apps/desk/electron/*.cjs files disable TLS verification with rejectUnauthorized: false", () => {
  const dir = __dirname;
  const files = fs.readdirSync(dir).filter((f) => f.endsWith(".cjs") && !f.endsWith(".test.cjs"));
  const offenders = [];
  for (const file of files) {
    const lines = fs.readFileSync(path.join(dir, file), "utf8").split(/\r?\n/);
    lines.forEach((line, idx) => {
      const trimmed = line.trim();
      if (trimmed.startsWith("//") || trimmed.startsWith("*")) return;
      if (/rejectUnauthorized\s*[:=]\s*false\b/.test(line)) {
        offenders.push(`${file}:${idx + 1}: ${trimmed}`);
      }
    });
  }
  assert.deepEqual(offenders, [], `Found forbidden TLS bypasses:\n${offenders.join("\n")}`);
});

test("UI-08: real HTTPS server with self-signed cert fails closed without CA and succeeds with DESK_INTERNAL_CA", async (t) => {
  const { execFileSync } = require("node:child_process");
  const https = require("node:https");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-tls-live-"));
  const keyPath = path.join(dir, "key.pem");
  const certPath = path.join(dir, "cert.pem");
  try {
    try {
      execFileSync("openssl", [
        "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", keyPath, "-out", certPath, "-days", "1",
        "-subj", "/CN=127.0.0.1",
        "-addext", "subjectAltName=IP:127.0.0.1",
      ], { stdio: "pipe" });
    } catch {
      t.skip("openssl not available to generate ephemeral test cert");
      return;
    }
    const server = https.createServer(
      { key: fs.readFileSync(keyPath), cert: fs.readFileSync(certPath) },
      (_req, res) => { res.writeHead(200); res.end("ok"); },
    );
    await new Promise((r) => server.listen(0, "127.0.0.1", r));
    const port = server.address().port;
    const reqOnce = (opts) => new Promise((resolve, reject) => {
      const req = https.request({ hostname: "127.0.0.1", port, path: "/", method: "GET", ...opts }, (res) => {
        let body = "";
        res.on("data", (c) => { body += c; });
        res.on("end", () => resolve({ status: res.statusCode, body }));
      });
      req.on("error", reject);
      req.end();
    });
    try {
      // Without internal CA, self-signed cert MUST fail closed
      await assert.rejects(reqOnce(internalCaOptions({}, dir)), /self-signed|DEPTH_ZERO_SELF_SIGNED_CERT|CERT/i);
      // With DESK_INTERNAL_CA pointing to the internal CA cert, verification succeeds
      const ok = await reqOnce(internalCaOptions({ DESK_INTERNAL_CA: certPath }, dir));
      assert.equal(ok.status, 200);
      assert.equal(ok.body, "ok");
    } finally {
      await new Promise((r) => server.close(r));
    }
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("UI-08: internalCaOptionsForHost scopes internal CA strictly to in-fleet/loopback/mesh hosts", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-ca-host-"));
  try {
    const caPath = path.join(dir, "ca.pem");
    fs.writeFileSync(caPath, "INTERNAL-CA-PEM");
    const env = { DESK_INTERNAL_CA: caPath };

    // Public / malformed hosts MUST NOT receive { ca } (otherwise Node replaces Mozilla root CAs)
    for (const pub of [
      "relay.aitherium.com",
      "api.github.com",
      "example.com",
      "aitheros-evil.com",
      "aitheros-ui.vercel.app",
      "localhost%2e.evil.com",
      "aitheros-pulse%2eevil.com",
      "evil%2eexample.com",
      "fe80:evil.com",
      "fd00:evil.com",
      "localhost..",
      ".local",
      "1.1.1.1",
      "::ffff:1.1.1.1",
      "0::ffff:1.1.1.1",
      "::ffff:0101:0101",
      "100.63.255.254",
      "100.128.0.1",
      "172.32.0.1",
      "2606:4700::1",
    ]) {
      assert.equal(isInFleetHost(pub), false, `expected public host ${pub}`);
      assert.deepEqual(internalCaOptionsForHost(pub, env, dir), {}, `must return {} for ${pub}`);
      assert.deepEqual(internalCaOptionsForHost(pub, { env, home: dir }), {}, `opts form must return {} for ${pub}`);
    }

    // In-fleet / loopback / RFC 1918 / RFC 6598 CGNAT / RFC 4291 IPv6 hosts MUST receive { ca }
    for (const fleet of [
      "127.0.0.1",
      "localhost",
      "localhost.",
      "sub.localhost",
      "::1",
      "[::1]",
      "0::1",
      "0:0::1",
      "::0:1",
      "0000::0001",
      "0:0:0:0:0:0:0:1",
      "::ffff:127.0.0.1",
      "[::ffff:127.0.0.1]",
      "0::ffff:127.0.0.1",
      "::0:ffff:127.0.0.1",
      "::ffff:7f00:1",
      "0::ffff:7f00:1",
      "::ffff:10.0.0.1",
      "0::ffff:10.0.0.1",
      "::ffff:100.64.0.5",
      "0::ffff:100.64.0.5",
      "fe80::1%eth0",
      "fd00::1",
      "aitheros-mcp",
      "aitheros-pulse",
      "aitheros-gateway.fleet",
      "spark",
      "node.local",
      "foo.local.",
      "service.internal",
      "host.lan",
      "100.64.0.2",
      "100.127.255.254",
      "10.0.0.5",
      "172.16.0.5",
      "192.168.1.5",
      "169.254.1.1",
    ]) {
      assert.equal(isInFleetHost(fleet), true, `expected in-fleet host ${fleet}`);
      const got = internalCaOptionsForHost(fleet, env, dir);
      assert.ok(Buffer.isBuffer(got.ca), `expected { ca } Buffer for ${fleet}`);
      assert.equal(got.ca.toString(), "INTERNAL-CA-PEM");
      const gotOpts = internalCaOptionsForHost(fleet, { env, home: dir });
      assert.equal(gotOpts.ca.toString(), "INTERNAL-CA-PEM");
    }
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
