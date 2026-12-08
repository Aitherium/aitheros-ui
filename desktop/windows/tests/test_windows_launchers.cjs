"use strict";

/**
 * test_windows_launchers.cjs — Verification suite for Windows local-first desktop launchers:
 *   1. `node --check` syntax validation for aitherone-desktop.cjs, strata-desktop.cjs, and this test
 *   2. Module exports, port/URL defaults, and server script resolution
 *   3. URL tab formatting (`buildAitherOneUrl` + `ensureAitherOneUrl({ tab })`)
 *   4. Fallback URL handling when local server cannot start (default & custom `fallbackUrl`)
 *   5. Live `ensureAitherOneUrl()` and `ensureStrataUrl()` smoke checks + `/health` JSON verification
 */

const assert = require("assert");
const http = require("http");
const path = require("path");
const { execFileSync } = require("child_process");

const WIN_DIR = path.resolve(__dirname, "..");
const AITHERONE_FILE = path.join(WIN_DIR, "aitherone-desktop.cjs");
const STRATA_FILE = path.join(WIN_DIR, "strata-desktop.cjs");
const SELF_FILE = __filename;

function httpGetJson(url, timeoutMs = 2000) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      let body = "";
      res.setEncoding("utf8");
      res.on("data", (chunk) => { body += chunk; });
      res.on("end", () => {
        try {
          resolve({ statusCode: res.statusCode, json: JSON.parse(body) });
        } catch (err) {
          reject(new Error(`Invalid JSON from ${url}: ${body.slice(0, 200)}`));
        }
      });
    });
    req.on("timeout", () => {
      req.destroy(new Error(`Timeout fetching ${url}`));
    });
    req.on("error", reject);
  });
}

async function run() {
  let passed = 0;
  function ok(label) {
    passed += 1;
    console.log(`PASS [${passed}]: ${label}`);
  }

  // 1. Syntax checks via `node --check`
  for (const file of [AITHERONE_FILE, STRATA_FILE, SELF_FILE]) {
    execFileSync(process.execPath, ["--check", file], { stdio: "pipe" });
    ok(`node --check ${path.basename(file)}`);
  }

  // 2. Load modules and verify constants/exports/script resolution
  const aitherone = require(AITHERONE_FILE);
  const strata = require(STRATA_FILE);

  assert.strictEqual(aitherone.AITHERONE_PORT, Number(process.env.AITHERONE_PORT || process.env.AITHER_ONE_PORT || 8224));
  assert.strictEqual(aitherone.AITHERONE_LOCAL_URL, `http://127.0.0.1:${aitherone.AITHERONE_PORT}/`);
  assert.strictEqual(aitherone.AITHERONE_HEALTH_URL, `http://127.0.0.1:${aitherone.AITHERONE_PORT}/health`);
  assert.strictEqual(aitherone.AITHERONE_REMOTE_FALLBACK, "https://one.aitherium.com/");
  assert.strictEqual(typeof aitherone.buildAitherOneUrl, "function");
  assert.strictEqual(typeof aitherone.ensureAitherOneUrl, "function");
  assert.ok(aitherone.resolveServerScript(), "resolveServerScript() must find awnix-aitherone-server");
  ok("aitherone-desktop.cjs exports & script resolution");

  assert.strictEqual(strata.STRATA_PORT, Number(process.env.AWNIX_STRATA_PORT || process.env.STRATA_PORT || 9445));
  assert.strictEqual(strata.STRATA_LOCAL_URL, `http://127.0.0.1:${strata.STRATA_PORT}/`);
  assert.strictEqual(strata.STRATA_HEALTH_URL, `http://127.0.0.1:${strata.STRATA_PORT}/health`);
  assert.strictEqual(strata.STRATA_REMOTE_FALLBACK, "https://app.aitherium.com/workspace/storage");
  assert.strictEqual(typeof strata.ensureStrataUrl, "function");
  assert.ok(strata.resolveServerScript(), "resolveServerScript() must find awnix-strata-server");
  ok("strata-desktop.cjs exports & script resolution");

  // 3. URL tab formatting unit tests
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/"),
    "http://127.0.0.1:8224/"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", ""),
    "http://127.0.0.1:8224/"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", "   "),
    "http://127.0.0.1:8224/"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", "docs"),
    "http://127.0.0.1:8224/?tab=docs"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", "  sheets  "),
    "http://127.0.0.1:8224/?tab=sheets"
  );
  assert.strictEqual(
    aitherone.buildAitherOneUrl("http://127.0.0.1:8224/?view=compact", "slides"),
    "http://127.0.0.1:8224/?view=compact&tab=slides"
  );
  const encodedUrl = new URL(aitherone.buildAitherOneUrl("http://127.0.0.1:8224/", "mail & chat"));
  assert.strictEqual(encodedUrl.searchParams.get("tab"), "mail & chat");
  ok("buildAitherOneUrl() tab formatting & encoding");

  // 4. Fallback URL tests in isolated child process with empty PATH and unused ports
  const fallbackScript = `
    (async () => {
      const a = require(${JSON.stringify(AITHERONE_FILE)});
      const s = require(${JSON.stringify(STRATA_FILE)});
      const r1 = await a.ensureAitherOneUrl({ waitMs: 100 });
      const r2 = await a.ensureAitherOneUrl({ waitMs: 100, tab: "docs", fallbackUrl: "https://custom.aitherium.com/one" });
      const r3 = await s.ensureStrataUrl({ waitMs: 100 });
      const r4 = await s.ensureStrataUrl({ waitMs: 100, fallbackUrl: "https://custom.aitherium.com/strata" });
      console.log(JSON.stringify({ r1, r2, r3, r4 }));
    })().catch((e) => { console.error(e); process.exit(1); });
  `;
  const fbOut = execFileSync(process.execPath, ["-e", fallbackScript], {
    env: {
      PATH: "",
      AITHERONE_PORT: "19424",
      AWNIX_STRATA_PORT: "19445",
    },
    encoding: "utf8",
  }).trim();
  const fb = JSON.parse(fbOut);
  assert.strictEqual(fb.r1, "https://one.aitherium.com/");
  assert.strictEqual(fb.r2, "https://custom.aitherium.com/one");
  assert.strictEqual(fb.r3, "https://app.aitherium.com/workspace/storage");
  assert.strictEqual(fb.r4, "https://custom.aitherium.com/strata");
  ok("remote fallback (default & custom fallbackUrl) for AitherOne and Strata");

  // 5. Live smoke checks: ensureAitherOneUrl() and ensureStrataUrl()
  const liveOneUrl = await aitherone.ensureAitherOneUrl({ waitMs: 5000 });
  assert.strictEqual(liveOneUrl, aitherone.AITHERONE_LOCAL_URL, `Expected local AitherOne URL, got ${liveOneUrl}`);
  assert.strictEqual(await aitherone.probeHealth(1000), true, "AitherOne health probe must succeed");
  const oneHealth = await httpGetJson(aitherone.AITHERONE_HEALTH_URL);
  assert.strictEqual(oneHealth.statusCode, 200);
  assert.strictEqual(oneHealth.json.ok, true);
  ok(`live ensureAitherOneUrl() -> ${liveOneUrl} (/health ok=true)`);

  const liveOneTabUrl = await aitherone.ensureAitherOneUrl({
    waitMs: 3500,
    tab: "docs",
    fallbackUrl: "https://fallback.example/one",
  });
  assert.strictEqual(liveOneTabUrl, `${aitherone.AITHERONE_LOCAL_URL}?tab=docs`);
  ok(`live ensureAitherOneUrl({ tab: "docs" }) -> ${liveOneTabUrl}`);

  const liveStrataUrl = await strata.ensureStrataUrl({ waitMs: 5000 });
  assert.strictEqual(liveStrataUrl, strata.STRATA_LOCAL_URL, `Expected local Strata URL, got ${liveStrataUrl}`);
  assert.strictEqual(await strata.probeHealth(1000), true, "Strata health probe must succeed");
  const strataHealth = await httpGetJson(strata.STRATA_HEALTH_URL);
  assert.strictEqual(strataHealth.statusCode, 200);
  assert.strictEqual(strataHealth.json.ok, true);
  assert.strictEqual(strataHealth.json.service, "awnix-strata-server");
  ok(`live ensureStrataUrl() -> ${liveStrataUrl} (/health ok=true, service=awnix-strata-server)`);

  console.log(`\nALL ${passed} TESTS PASSED`);
}

run().catch((err) => {
  console.error("TEST FAILED:", err && err.stack ? err.stack : err);
  process.exit(1);
});
